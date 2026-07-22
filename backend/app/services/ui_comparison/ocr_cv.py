"""
二期：视觉比对模式(App 手动截图,没有 DOM 数据)。

用 EasyOCR 识别文字 + 像素包围盒,用 OpenCV 做简单的色块/轮廓检测顶替"非文字元素定位"。
产出统一转换成跟 DOM 快照同样的 elements 形状,这样 matcher.py/engine.py 完全不用区分
模式A/模式B,上层只在生成测试点时传 is_visual_mode=True 让字号等测试点打上"估算"标记。

字号是估算值：OCR 量出来的是文字包围盒的像素高度,不是浏览器算好的精确 font-size,
不同字体的 em-box/行高比例不一样,换算成"点数"天然有误差(见方案文档 §4 的估算值标注)。

优化说明（S3 + M3）：
  S3 - 提高 OCR 置信度阈值至 0.45，减少噪点误识别
  S3 - 提高轮廓检测最小面积至 1000，过滤线条/分割线等细碎噪音
  S3 - 新增宽高比过滤（比例极端的细长条/超宽横条直接跳过）
  M3 - 对候选轮廓块提取 ORB 特征描述子，匹配时结合特征相似度 + 位置距离加权
       ORB 不可用或特征不足时自动降级为纯位置最近邻（保持兼容性）
"""
import logging
from typing import Any, Optional

import cv2
import numpy as np

logger = logging.getLogger(__name__)

# 像素高度 -> 字号(pt) 的粗略换算系数:96dpi 下 1pt ≈ 1.333px,OCR 包围盒高度约等于字体em-box高度。
# 这是一个近似值,不是精确公式,見方案文档"字号估算值标注"说明。
_PX_TO_PT_FACTOR = 0.75

# S3: OCR 置信度阈值调回 0.25，防止状态栏小文字（如 9:41 / 100% / Mon Jun 5）因置信度在 0.3~0.4 间被误过滤
_OCR_CONFIDENCE_THRESHOLD = 0.25

# S3: 轮廓检测最小像素面积设为 300（约 17x17px 以上），可识别中小图标与背景色块
_MIN_CONTOUR_AREA = 300

# S3: 宽高比过滤——宽/高 > 25 或 < 0.04 的极端细长/超宽矩形认为是分割线/边框，跳过
_MAX_ASPECT_RATIO = 25.0
_MIN_ASPECT_RATIO = 0.04

_reader_cache: Optional[Any] = None


def _get_reader():
    """EasyOCR Reader 首次调用会自动下载识别模型(体积较大),复用同一个实例避免重复加载"""
    global _reader_cache
    if _reader_cache is None:
        import easyocr
        _reader_cache = easyocr.Reader(["ch_sim", "en"], gpu=False)
    return _reader_cache


def run_ocr(image_path: str) -> list[dict]:
    """识别截图里的文字,返回统一的 elements 形状(is_text 隐含为有 text 字段)"""
    reader = _get_reader()
    results = reader.readtext(image_path)  # [(bbox_4points, text, confidence), ...]

    elements = []
    for i, (bbox_points, text, confidence) in enumerate(results):
        # S3: 提高置信度阈值，减少低质量识别结果产生的噪点
        if not text.strip() or confidence < _OCR_CONFIDENCE_THRESHOLD:
            continue
        xs = [p[0] for p in bbox_points]
        ys = [p[1] for p in bbox_points]
        x, y = min(xs), min(ys)
        w, h = max(xs) - x, max(ys) - y
        estimated_font_size = round(h * _PX_TO_PT_FACTOR, 1)
        elements.append({
            "index": i,
            "text": text.strip(),
            "name": "",
            "rect": {"x": x, "y": y, "width": w, "height": h},
            "style": {"fontSize": estimated_font_size},
        })
    return elements


def _extract_orb_descriptor(img_bgr: np.ndarray) -> Optional[np.ndarray]:
    """
    M3: 从图像块中提取 ORB 特征描述子（归一化后的平均描述子向量）。
    ORB 特征对于尺寸极小的图像块可能没有足够的特征点，此时返回 None。
    """
    try:
        orb = cv2.ORB_create(nfeatures=50)
        gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
        kps, descs = orb.detectAndCompute(gray, None)
        if descs is None or len(descs) == 0:
            return None
        # 归一化平均描述子，作为该块的特征指纹
        mean_desc = descs.astype(np.float32).mean(axis=0)
        norm = np.linalg.norm(mean_desc)
        return mean_desc / norm if norm > 0 else mean_desc
    except Exception:
        return None


def extract_region_descriptor(img_bgr: np.ndarray, x: float, y: float, w: float, h: float) -> Optional[list]:
    """
    修复 M3 死代码：设计侧从参考图裁剪对应 bbox 区域提取 ORB 描述子（此前设计侧从未产出过）。
    坐标越界会被 clamp 到图像范围内；裁剪区域为空或提不出特征点时返回 None。
    """
    img_h, img_w = img_bgr.shape[:2]
    x0, y0 = max(0, int(x)), max(0, int(y))
    x1, y1 = min(img_w, int(x + w)), min(img_h, int(y + h))
    if x1 <= x0 or y1 <= y0:
        return None
    roi = img_bgr[y0:y1, x0:x1]
    desc = _extract_orb_descriptor(roi)
    return desc.tolist() if desc is not None else None


def detect_visual_blocks(image_path: str, min_area: int = _MIN_CONTOUR_AREA) -> list[dict]:
    """
    用轮廓检测粗略定位非文字的视觉块(按钮背景/卡片/色块),给 matcher 的"位置最近邻"兜底用。
    这不是精确的元素分割,只是 baseline。

    S3 优化：提高最小面积、加入宽高比过滤，减少线条/边框噪音。
    M3 优化：对每个轮廓块提取 ORB 特征描述子，存入 orb_descriptor 字段供 matcher 使用。
    """
    img = cv2.imread(image_path)
    if img is None:
        return []

    img_h, img_w = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 50, 150)
    edges = cv2.dilate(edges, None, iterations=2)
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    blocks = []
    for i, c in enumerate(contours):
        x, y, w, h = cv2.boundingRect(c)

        # S3: 面积过滤
        if w * h < min_area:
            continue

        # S3: 宽高比过滤——过于细长或过于扁平的矩形基本是分割线/边框噪音
        aspect_ratio = w / h if h > 0 else float("inf")
        if aspect_ratio > _MAX_ASPECT_RATIO or aspect_ratio < _MIN_ASPECT_RATIO:
            continue

        # S3: 过滤紧贴边缘的细边框（距图像边缘 < 2px 且宽度或高度 < 5px）
        if (x < 2 or y < 2 or x + w > img_w - 2 or y + h > img_h - 2) and (w < 5 or h < 5):
            continue

        # 取色：只在轮廓实际覆盖区域取平均色，排除背景像素干扰
        mask = np.zeros((h, w), dtype="uint8")
        cv2.drawContours(mask, [c - [x, y]], -1, 255, thickness=cv2.FILLED)
        roi = img[y:y + h, x:x + w]
        avg_color = cv2.mean(roi, mask=mask)  # BGR(A)

        # M3: 提取 ORB 特征描述子，供 matcher 做特征增强匹配
        orb_desc = _extract_orb_descriptor(roi)

        block = {
            "index": f"block_{i}",
            "text": "",
            "name": "",
            "rect": {"x": float(x), "y": float(y), "width": float(w), "height": float(h)},
            "style": {"color": f"rgb({int(avg_color[2])}, {int(avg_color[1])}, {int(avg_color[0])})"},
        }
        # M3: 只在有描述子时才附加（避免 None 污染数据结构）
        if orb_desc is not None:
            block["_orb_descriptor"] = orb_desc.tolist()

        blocks.append(block)
    return blocks


def build_visual_elements(image_path: str) -> list[dict]:
    """模式B的完整元素采集入口:OCR文字 + 轮廓色块,合并成 engine.run_comparison 需要的 actual_elements"""
    try:
        text_elements = run_ocr(image_path)
    except Exception:
        logger.exception("OCR 识别失败,视觉比对模式将只有色块检测结果")
        text_elements = []
    try:
        block_elements = detect_visual_blocks(image_path)
    except Exception:
        logger.exception("轮廓色块检测失败")
        block_elements = []
    return text_elements + block_elements
