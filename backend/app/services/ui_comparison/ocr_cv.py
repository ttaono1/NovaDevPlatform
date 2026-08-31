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

# P0-3: Canny 边缘膨胀迭代次数从 2 收紧到 1。膨胀是为了把断裂的边缘连成闭合轮廓，
# 但迭代次数越多，相邻元素的边缘也越容易被桥接、糊成一个大轮廓——紧挨着的多个小图标
# (比如一排第三方登录图标)最容易中招，被合并成一个横跨多个图标的色块。收紧之后单个
# 元素内部边缘断裂的风险略微上升，用 P0-4 的定向搜索兜底更精细的场景。
_DILATE_ITERATIONS = 1

# 取色前腐蚀内缩用的核，避开轮廓边缘的抗锯齿过渡像素（见 detect_visual_blocks 取色逻辑）
_COLOR_SAMPLE_ERODE_KERNEL = np.ones((5, 5), np.uint8)

_reader_cache: Optional[Any] = None


def _get_reader():
    """EasyOCR Reader 首次调用会自动下载识别模型(体积较大),复用同一个实例避免重复加载。
    增加 socket 超时处理，防止新服务器在没有离线模型且无法连接 GitHub 时卡死无限挂起。"""
    global _reader_cache
    if _reader_cache is None:
        import easyocr
        import socket
        default_timeout = socket.getdefaulttimeout()
        try:
            socket.setdefaulttimeout(15)
            _reader_cache = easyocr.Reader(["ch_sim", "en"], gpu=False, verbose=False)
        except Exception as e:
            logger.error(f"EasyOCR 模型初始化/网络下载失败: {e}")
            raise RuntimeError(
                f"EasyOCR 模型初始化失败 ({type(e).__name__}: {e})。"
                f"若服务器处于内网或无法访问外网(GitHub)，请手动将 craft_mlt_25k.pth (80MB) "
                f"和 zh_sim_g2.pth (21MB) 拷贝至服务器的 ~/.EasyOCR/model/ 目录。"
            ) from e
        finally:
            socket.setdefaulttimeout(default_timeout)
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


def _compute_phash(img_bgr: np.ndarray) -> Optional[np.ndarray]:
    """
    P1-B: 手写 average-hash（不引入 imagehash 依赖，venv 里没装这个库）。灰度化 -> 缩到
    8x8 -> 跟均值比较得到 64 位布尔向量。ORB 靠局部关键点，纯色块/简单几何图形关键点少、
    容易失效；pHash 基于整体亮度分布的低频结构，对这类简单图标更稳，两路信号互补。
    """
    try:
        if img_bgr.size == 0:
            return None
        gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
        small = cv2.resize(gray, (8, 8), interpolation=cv2.INTER_AREA)
        return (small > small.mean()).flatten()
    except Exception:
        return None


def extract_region_phash(img_bgr: np.ndarray, x: float, y: float, w: float, h: float) -> Optional[list]:
    """设计侧从参考图裁剪对应 bbox 区域算 pHash，跟 extract_region_descriptor(ORB) 并列使用。"""
    img_h, img_w = img_bgr.shape[:2]
    x0, y0 = max(0, int(x)), max(0, int(y))
    x1, y1 = min(img_w, int(x + w)), min(img_h, int(y + h))
    if x1 <= x0 or y1 <= y0:
        return None
    roi = img_bgr[y0:y1, x0:x1]
    hash_arr = _compute_phash(roi)
    return hash_arr.tolist() if hash_arr is not None else None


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


# P0-4: 颜色阈值搜索时，H/S/V 各自的容差范围（HSV, OpenCV 的 H 是 0-179）
_COLOR_SEARCH_H_TOL = 15
_COLOR_SEARCH_S_TOL = 60
_COLOR_SEARCH_V_TOL = 60
_MIN_COLOR_BLOB_AREA = 20


def _detect_circle_in_window(
    window: np.ndarray, expected_w: float, expected_h: float, expected_color_bgr: Optional[tuple],
) -> Optional[dict]:
    """在窗口内用 HoughCircles 找圆，多个候选时按"离窗口中心近 + 圆心颜色跟期望色接近"打分选最优。"""
    if window.shape[0] < 6 or window.shape[1] < 6:
        return None
    gray = cv2.cvtColor(window, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (5, 5), 0)
    expected_r = max(3.0, (expected_w + expected_h) / 4)
    # 实测发现找到的圆经常刚好卡在下限附近(比如期望68x68的Ellipse实际量出35.9x35.96，
    # 正好接近一半)——图标内部常有比外边界更锐利的线稿/装饰边缘，Hough在允许范围内偏向
    # 选中这类更清晰但偏小的内部圆，而不是真正的外边界。min_r 从 0.5 收紧到 0.65，
    # 减少候选池里这类偏小误检的比例。
    min_r = max(3, int(expected_r * 0.65))
    max_r = int(expected_r * 1.5) + 2

    circles = cv2.HoughCircles(
        gray, cv2.HOUGH_GRADIENT, dp=1.2, minDist=max(min_r, 10),
        param1=80, param2=25, minRadius=min_r, maxRadius=max_r,
    )
    if circles is None:
        return None

    win_h, win_w = window.shape[:2]
    win_cx, win_cy = win_w / 2, win_h / 2
    best = None
    best_score = None
    for ccx, ccy, r in circles[0]:
        color_dist = 0.0
        if expected_color_bgr is not None:
            sx0, sy0 = max(0, int(ccx - r * 0.4)), max(0, int(ccy - r * 0.4))
            sx1, sy1 = min(win_w, int(ccx + r * 0.4)), min(win_h, int(ccy + r * 0.4))
            if sx1 > sx0 and sy1 > sy0:
                patch = window[sy0:sy1, sx0:sx1].reshape(-1, 3)
                mean_color = patch.mean(axis=0)
                color_dist = float(np.linalg.norm(mean_color - np.array(expected_color_bgr, dtype=np.float64)))
        pos_dist = ((ccx - win_cx) ** 2 + (ccy - win_cy) ** 2) ** 0.5
        # 之前的打分完全没考虑"这个圆的半径离期望半径有多远"，只看位置+颜色，导致图标
        # 内部一个更清晰但明显偏小的圆，只要位置颜色凑巧对得上，也能赢过真正的外边界圆。
        # 加一个半径偏差项(像素量纲，跟 pos_dist 同量级)，让"大小也接近预期"参与竞争。
        radius_dist = abs(r - expected_r)
        score = pos_dist + color_dist * 0.5 + radius_dist
        if best_score is None or score < best_score:
            best_score, best = score, (float(ccx), float(ccy), float(r))

    if best is None:
        return None
    ccx, ccy, r = best
    return {"x": ccx - r, "y": ccy - r, "width": 2 * r, "height": 2 * r}


def _detect_color_blob_in_window(window: np.ndarray, expected_color_bgr: Optional[tuple]) -> Optional[dict]:
    """在窗口内做 HSV 颜色阈值分割，取最大连通域的外接框。没有期望色时直接放弃(没有先验可用)。"""
    if expected_color_bgr is None or window.shape[0] < 4 or window.shape[1] < 4:
        return None
    hsv = cv2.cvtColor(window, cv2.COLOR_BGR2HSV)
    expected_hsv = cv2.cvtColor(np.uint8([[expected_color_bgr]]), cv2.COLOR_BGR2HSV)[0][0]
    lower = np.array([
        max(0, int(expected_hsv[0]) - _COLOR_SEARCH_H_TOL),
        max(0, int(expected_hsv[1]) - _COLOR_SEARCH_S_TOL),
        max(0, int(expected_hsv[2]) - _COLOR_SEARCH_V_TOL),
    ])
    upper = np.array([
        min(179, int(expected_hsv[0]) + _COLOR_SEARCH_H_TOL),
        min(255, int(expected_hsv[1]) + _COLOR_SEARCH_S_TOL),
        min(255, int(expected_hsv[2]) + _COLOR_SEARCH_V_TOL),
    ])
    mask = cv2.inRange(hsv, lower, upper)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    best = max(contours, key=cv2.contourArea)
    if cv2.contourArea(best) < _MIN_COLOR_BLOB_AREA:
        return None
    x, y, w, h = cv2.boundingRect(best)
    return {"x": float(x), "y": float(y), "width": float(w), "height": float(h)}


def detect_shape_in_window(
    img_bgr: np.ndarray, cx: float, cy: float, w: float, h: float,
    expected_color_bgr: Optional[tuple], shape_hint: str = "",
    padding_ratio: float = 0.8,
) -> Optional[dict]:
    """
    P0-4: 定向局部搜索。不再对整张截图做一次性 Canny 全局分割再瞎猜配对，而是利用设计稿
    已知的预期位置(cx,cy,w,h，均为截图像素坐标，由调用方按 scale/scale_y 换算好)、期望
    颜色、Figma 节点类型(shape_hint)，只在预期位置附近开一个小窗口定向查找。

    紧挨着的多个小图标（比如一排第三方登录图标）用全图 Canny 容易被合并成一个跨越多个
    图标的色块；限定在单个节点自己的搜索窗口内，天然不会把邻居图标框进来。

    找不到返回 None，交由调用方回退到现有的全局 Canny 流程兜底。
    返回值坐标是"截图像素坐标"（不是窗口内相对坐标）。
    """
    img_h, img_w = img_bgr.shape[:2]
    pad_w, pad_h = w * padding_ratio, h * padding_ratio
    x0 = max(0, int(cx - w / 2 - pad_w))
    y0 = max(0, int(cy - h / 2 - pad_h))
    x1 = min(img_w, int(cx + w / 2 + pad_w))
    y1 = min(img_h, int(cy + h / 2 + pad_h))
    if x1 <= x0 or y1 <= y0:
        return None
    window = img_bgr[y0:y1, x0:x1]
    if window.size == 0:
        return None

    if shape_hint == "ELLIPSE":
        result = _detect_circle_in_window(window, w, h, expected_color_bgr)
        if result is None:
            # 圆检测失败时退化成颜色阈值兜底(比如图标不是正圆、或者渲染有厚描边导致
            # Hough 拟合不出理想圆)
            result = _detect_color_blob_in_window(window, expected_color_bgr)
    else:
        result = _detect_color_blob_in_window(window, expected_color_bgr)

    if result is None:
        return None
    result["x"] += x0
    result["y"] += y0
    return result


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
    edges = cv2.dilate(edges, None, iterations=_DILATE_ITERATIONS)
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
        # 腐蚀内缩几像素再取色，避开轮廓边缘的抗锯齿过渡像素——边缘像素是前景色和背景色
        # 混合出来的中间色，直接采样会把这些噪音像素也算进平均色，让色差比实际观感更大。
        # 腐蚀后 mask 如果整个被吃空了(元素本身很小/很细)，退化回腐蚀前的原始 mask，
        # 不能因为"避免边缘噪音"反而导致这个元素完全采不到颜色。
        eroded_mask = cv2.erode(mask, _COLOR_SAMPLE_ERODE_KERNEL)
        sample_mask = eroded_mask if cv2.countNonZero(eroded_mask) > 0 else mask
        roi = img[y:y + h, x:x + w]
        avg_color = cv2.mean(roi, mask=sample_mask)  # BGR(A)

        # M3: 提取 ORB 特征描述子，供 matcher 做特征增强匹配
        orb_desc = _extract_orb_descriptor(roi)
        # P1-B: 顺带算 pHash，跟 ORB 并列供 matcher 做多特征加权匹配
        phash = _compute_phash(roi)

        block = {
            "index": f"block_{i}",
            "text": "",
            "name": "",
            "rect": {"x": float(x), "y": float(y), "width": float(w), "height": float(h)},
            "style": {"color": f"rgb({int(avg_color[2])}, {int(avg_color[1])}, {int(avg_color[0])})"},
        }
        # M3/P1-B: 只在有描述子时才附加（避免 None 污染数据结构）
        if orb_desc is not None:
            block["_orb_descriptor"] = orb_desc.tolist()
        if phash is not None:
            block["_phash"] = phash.tolist()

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
