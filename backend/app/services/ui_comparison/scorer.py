"""
容差规则默认模板 + 单测试点打分 + 判定分级 + 整体相似度(SSIM)

一期基线版本：数值比对逻辑本身是精确的(减法+除法),不确定的只是"匹配对不对"(matcher.py 的活)。
"""
from typing import Literal, Optional

Verdict = Literal["passed", "warning", "failed"]

# P2-B: 文本节点色差额外容错倍数——OCR/CV 采样文字颜色容易连带采到文字边缘的抗锯齿
# 混合像素，比纯色块取色噪音更大
_TEXT_COLOR_AA_MULTIPLIER = 1.5

DEFAULT_PROFILES: dict[str, dict] = {
    "loose": {
        "position": {"warn": 4, "fail": 12},
        "size": {"warn": 4, "fail": 12},
        "font_size": {"warn": 1.0, "fail": 3.0},
        "text": {"warn": 80},
        "color": {"warn": 4, "fail": 10},
        "spacing": {"warn": 4, "fail": 12},
        "overall_similarity": {"warn": 90, "fail": 80},
        "visual_tolerance_multiplier": 2.5,
        # P2-B: 超过这个边长（设计单位）算"大元素"（卡片/背景容器），位置尺寸容差改按
        # 自身尺寸百分比算，而不是套用小图标那套绝对数值阈值
        "large_element_min_side": 120,
        "large_element_tolerance_pct": 0.10,
        # 未匹配设计节点占比超过此值时，追加一个整体 failed 测试点（宽松模式容忍度高）
        "unmatched_fail_ratio": 0.5,
        # 失败测试点占比不超过此值时，整体判定从 failed 降为 warning（宽松模式）
        "overall_fail_ratio_threshold": 0.4,
        # 且同时要求通过点占比不低于此值，才允许降级为 warning——避免"几乎全是 warning、
        # 几乎没有 passed"的页面因为 failed 占比小就被误判成"轻微差异"（宽松模式容忍度高）
        "overall_pass_ratio_threshold": 0.4,
        # 局部裁剪 SSIM 差值（100-相似度%），用于捕捉"位置尺寸对但内容不同"（如图标换了图案）
        "visual_content": {"warn": 20, "fail": 40},
        # hairline(分隔线/描边)存在性检测——边缘强度比设计参考图下降的百分比，宽松模式容忍度高
        "divider_presence": {"warn": 55, "fail": 85},
    },
    "standard": {
        "position": {"warn": 2, "fail": 6},
        "size": {"warn": 2, "fail": 6},
        "font_size": {"warn": 0.5, "fail": 1.5},
        "text": {"warn": 90},
        "color": {"warn": 2, "fail": 5},
        "spacing": {"warn": 2, "fail": 6},
        "overall_similarity": {"warn": 95, "fail": 90},
        "visual_tolerance_multiplier": 2.0,
        "large_element_min_side": 100,
        "large_element_tolerance_pct": 0.08,
        # 标准模式：未匹配超过 35% 才算整体失败
        "unmatched_fail_ratio": 0.35,
        # 标准模式：失败点占比不超过 30% 时整体降为 warning
        "overall_fail_ratio_threshold": 0.3,
        # 且同时要求通过点占比不低于 50%（标准模式）
        "overall_pass_ratio_threshold": 0.5,
        "visual_content": {"warn": 15, "fail": 30},
        "divider_presence": {"warn": 40, "fail": 70},
    },
    "strict": {
        "position": {"warn": 1, "fail": 3},
        "size": {"warn": 1, "fail": 3},
        "font_size": {"warn": 0.25, "fail": 0.75},
        "text": {"warn": 98},
        "color": {"warn": 1, "fail": 3},
        "spacing": {"warn": 1, "fail": 3},
        "overall_similarity": {"warn": 99, "fail": 96},
        "visual_tolerance_multiplier": 1.5,
        "large_element_min_side": 80,
        "large_element_tolerance_pct": 0.06,
        # 严格模式：未匹配超过 20% 就算整体失败
        "unmatched_fail_ratio": 0.2,
        # 严格模式：失败点占比不超过 15% 时整体降为 warning
        "overall_fail_ratio_threshold": 0.15,
        # 且同时要求通过点占比不低于 60%（严格模式要求最高）
        "overall_pass_ratio_threshold": 0.6,
        "visual_content": {"warn": 8, "fail": 20},
        "divider_presence": {"warn": 25, "fail": 55},
    },
}


def _numeric_verdict(diff: float, warn: float, fail: float, rules: Optional[dict] = None, is_visual: bool = False) -> Verdict:
    """
    越小越好的数值型测试点(位置/尺寸/颜色)通用判定。

    is_visual=True 时(模式B/OCR+CV视觉比对)，warn/fail 阈值会乘以 rules 里的
    visual_tolerance_multiplier(默认2.0)再判定——OCR文字包围盒、CV轮廓检测出来的
    位置/尺寸天然比DOM模式读到的精确坐标粗糙，用同一套阈值会把大量"识别误差"误判成
    "真的界面错了"，需要单独放宽。字号(estimated)和文字内容匹配不受这个倍数影响，
    它们各自已有独立的处理方式(is_estimated标记 / 模糊匹配阈值)。
    """
    multiplier = 1.0
    if is_visual and rules:
        multiplier = rules.get("visual_tolerance_multiplier", 2.0)
    warn, fail = warn * multiplier, fail * multiplier
    if diff <= warn:
        return "passed"
    if diff <= fail:
        return "warning"
    return "failed"


def _dynamic_tolerance(warn: float, fail: float, max_side: Optional[float], rules: dict) -> tuple[float, float]:
    """
    P2-B: 大元素（卡片/背景容器）位置尺寸容差按自身尺寸百分比放宽，小图标保持绝对数值
    容差不变。只取更宽松的那个（max），保证小元素完全不受影响——百分比换算出来的值
    在元素小于 large_element_min_side 时天然小于绝对阈值，取 max 后不生效。
    """
    if not max_side:
        return warn, fail
    min_side = rules.get("large_element_min_side")
    pct = rules.get("large_element_tolerance_pct")
    if not min_side or not pct or max_side < min_side:
        return warn, fail
    return max(warn, max_side * pct), max(fail, max_side * pct * 3)


def score_position(
    expected_xy: tuple[float, float], actual_xy: tuple[float, float], rules: dict, is_visual: bool = False,
    expected_wh: Optional[tuple[float, float]] = None,
) -> tuple[float, Verdict]:
    """
    expected_xy/actual_xy 传入包围盒中心点坐标(而不是左上角)。用中心点比对能有效降低
    OCR/CV识别出的包围盒跟Figma精确包围盒之间"包围盒本身大小不同但视觉位置其实一致"
    这类误差的干扰——左上角坐标对包围盒的padding/尺寸差异更敏感，中心点更稳健。

    expected_wh: P2-B 动态容差用，传入设计侧宽高以判断是否是"大元素"，不传则维持原有
    固定阈值行为。
    """
    ex, ey = expected_xy
    ax, ay = actual_xy
    diff = ((ex - ax) ** 2 + (ey - ay) ** 2) ** 0.5
    r = rules.get("position", DEFAULT_PROFILES["standard"]["position"])
    max_side = max(expected_wh) if expected_wh else None
    warn, fail = _dynamic_tolerance(r["warn"], r["fail"], max_side, rules)
    return diff, _numeric_verdict(diff, warn, fail, rules, is_visual)


def score_size(expected_wh: tuple[float, float], actual_wh: tuple[float, float], rules: dict, is_visual: bool = False) -> tuple[float, Verdict]:
    ew, eh = expected_wh
    aw, ah = actual_wh
    diff = max(abs(ew - aw), abs(eh - ah))
    r = rules.get("size", DEFAULT_PROFILES["standard"]["size"])
    warn, fail = _dynamic_tolerance(r["warn"], r["fail"], max(ew, eh), rules)
    return diff, _numeric_verdict(diff, warn, fail, rules, is_visual)


def score_font_size(expected_pt: float, actual_pt: float, rules: dict, is_visual: bool = False) -> tuple[float, Verdict]:
    """is_visual=True 时字号本身就是 OCR 估算值(is_estimated 会另外标记给前端)，
    这里同样放宽容差倍数，跟"这个数不完全可信"的估算属性保持一致，减少因估算误差产生的假阳性。"""
    diff = abs(expected_pt - actual_pt)
    r = rules.get("font_size", DEFAULT_PROFILES["standard"]["font_size"])
    return diff, _numeric_verdict(diff, r["warn"], r["fail"], rules, is_visual)


def score_spacing(expected_gap: float, actual_gap: float, rules: dict, is_visual: bool = False) -> tuple[float, Verdict]:
    diff = abs(expected_gap - actual_gap)
    r = rules.get("spacing", DEFAULT_PROFILES["standard"]["spacing"])
    return diff, _numeric_verdict(diff, r["warn"], r["fail"], rules, is_visual)


import re

# P3: 常见动态内容正则表达式：时间 (如 9:41, 18:30)、百分比 (如 100%, 85%)、星期月份日期 (如 Mon Jun 5, 2026-07-20)
_DYNAMIC_PATTERNS = [
    re.compile(r'^\d{1,2}:\d{2}$'),                      # 时间 9:41
    re.compile(r'^\d{1,3}%$'),                           # 百分比 100%
    re.compile(r'^[A-Za-z]{3}\s+[A-Za-z]{3}\s+\d{1,2}$'), # 星期月份日期 Mon Jun 5
    re.compile(r'^\d{4}[-/]\d{2}[-/]\d{2}.*$'),          # ISO 日期格式
]

def is_dynamic_content(text: str) -> bool:
    text = (text or "").strip()
    return any(p.match(text) for p in _DYNAMIC_PATTERNS)


def score_color(
    expected_rgb: tuple[int, int, int], actual_rgb: tuple[int, int, int], rules: dict, is_visual: bool = False,
    is_text: bool = False,
) -> tuple[float, Verdict]:
    """CIEDE2000 色差;colormath 装不上/算失败时退化成简单 RGB 欧式距离,不让整个比对因为这一项挂掉

    is_text: P2-B 文本节点色差额外容错——OCR/CV 采样文字颜色时容易连带采到文字边缘的
    抗锯齿混合像素(文字色跟背景色的过渡带)，比纯色块的取色噪音更大，需要单独放宽。
    """
    try:
        from colormath.color_objects import sRGBColor, LabColor
        from colormath.color_conversions import convert_color
        from colormath.color_diff import delta_e_cie2000

        c1 = convert_color(sRGBColor(*[v / 255 for v in expected_rgb]), LabColor)
        c2 = convert_color(sRGBColor(*[v / 255 for v in actual_rgb]), LabColor)
        diff = float(delta_e_cie2000(c1, c2))
    except Exception:
        diff = (sum((a - b) ** 2 for a, b in zip(expected_rgb, actual_rgb)) ** 0.5) / 4.4  # 粗略换算到接近ΔE量级

    r = rules.get("color", DEFAULT_PROFILES["standard"]["color"])
    warn, fail = r["warn"], r["fail"]
    # P1: 视觉模式下，由于 Canny 边缘取色容易混入背景/阴影/抗锯齿像素，ΔE 偏大非常普遍
    # 因此，我们在原有倍数基础上，为视觉模式的色差再放宽 1.8 倍
    if is_visual:
        warn, fail = warn * 1.8, fail * 1.8
    # P2-B: 文本节点再叠加一次抗锯齿容错倍数
    if is_text:
        warn, fail = warn * _TEXT_COLOR_AA_MULTIPLIER, fail * _TEXT_COLOR_AA_MULTIPLIER
    return diff, _numeric_verdict(diff, warn, fail, rules, is_visual)


def _normalize_whitespace(text: str) -> str:
    """连续空白折成一个空格 + 首尾去空白，处理"多识别/少识别一两个空格"这类噪音。"""
    return re.sub(r"\s+", " ", text or "").strip()


def score_text(expected_text: str, actual_text: str, rules: dict) -> tuple[float, Verdict]:
    """字符串相似度(编辑距离归一化),100=完全一致"""
    expected_norm = _normalize_whitespace(expected_text)
    actual_norm = _normalize_whitespace(actual_text)
    if expected_norm == actual_norm:
        return 100.0, "passed"

    similarity = _string_similarity(expected_norm, actual_norm) * 100
    # 实测发现 OCR 有时不是"空格数量识别有偏差"，而是整段词间空格全部漏识别(比如手机号
    # "135 7028 2083" 识别成 "13570282083")——折叠空格救不了这种情况，因为两边压根没有
    # 空格可折叠对齐。这里额外算一次"两边都去掉全部空格"的相似度，取更高的那个——只在
    # 差异真的只是空格有无时才会显著拉高分数，如果是真的文案不一样，去掉空格后依然对
    # 不上，不会把真问题误判掉。
    stripped_similarity = _string_similarity(
        expected_norm.replace(" ", ""), actual_norm.replace(" ", ""),
    ) * 100
    similarity = max(similarity, stripped_similarity)

    # P3: 如果属于动态内容（如时间、百分比、日期），文案差异只判为 warning 级别而非 failed
    if is_dynamic_content(expected_norm):
        return similarity, "warning"

    warn_threshold = rules.get("text", DEFAULT_PROFILES["standard"]["text"]).get("warn", 90)
    if similarity >= 100:
        return similarity, "passed"
    if similarity >= warn_threshold:
        return similarity, "warning"
    return similarity, "failed"


def _string_similarity(a: str, b: str) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    # 简单 Levenshtein 距离,字符串一般不长(UI文案),O(n*m)可接受
    m, n = len(a), len(b)
    dp = list(range(n + 1))
    for i in range(1, m + 1):
        prev = dp[0]
        dp[0] = i
        for j in range(1, n + 1):
            cur = dp[j]
            dp[j] = min(dp[j] + 1, dp[j - 1] + 1, prev + (0 if a[i - 1] == b[j - 1] else 1))
            prev = cur
    dist = dp[n]
    return 1 - dist / max(m, n)


def compute_ssim(image_path_a: str, image_path_b: str, region_a: Optional[dict] = None, region_b: Optional[dict] = None) -> float:
    """整体视觉相似度兜底指标,0-100。region 不为空时只裁剪该区域计算(局部区域比对)"""
    import cv2
    from skimage.metrics import structural_similarity as ssim

    img_a = cv2.imread(image_path_a)
    img_b = cv2.imread(image_path_b)
    if img_a is None or img_b is None:
        return 0.0

    def _crop(img, region):
        if not region:
            return img
        x, y, w, h = int(region["x"]), int(region["y"]), int(region["width"]), int(region["height"])
        return img[max(0, y):y + h, max(0, x):x + w]

    img_a = _crop(img_a, region_a)
    img_b = _crop(img_b, region_b)
    if img_a.size == 0 or img_b.size == 0:
        return 0.0

    h = min(img_a.shape[0], img_b.shape[0])
    w = min(img_a.shape[1], img_b.shape[1])
    if h < 7 or w < 7:
        return 0.0
    img_a = cv2.resize(img_a, (w, h))
    img_b = cv2.resize(img_b, (w, h))
    gray_a = cv2.cvtColor(img_a, cv2.COLOR_BGR2GRAY)
    gray_b = cv2.cvtColor(img_b, cv2.COLOR_BGR2GRAY)
    score, _ = ssim(gray_a, gray_b, full=True)
    return round(max(0.0, min(1.0, score)) * 100, 2)


def _letterbox_resize(img, size: tuple[int, int] = (64, 64)):
    """
    按原图宽高比缩放后居中贴到 size 画布上，不拉伸变形；空白处用图像自身的平均色填充
    （而不是纯黑/纯白，纯色边框在窄高比裁剪块上占比不小，会引入一圈两边都不属于内容
    本身的"假一致"或"假差异"，用各自的平均色至少让填充色贴近该裁剪块本身的背景基调）。
    """
    import cv2
    import numpy as np

    h, w = img.shape[:2]
    if h == 0 or w == 0:
        return np.zeros((size[1], size[0], 3), dtype=np.uint8)
    target_w, target_h = size
    scale = min(target_w / w, target_h / h)
    new_w, new_h = max(1, round(w * scale)), max(1, round(h * scale))
    resized = cv2.resize(img, (new_w, new_h), interpolation=cv2.INTER_CUBIC)
    pad_color = img.reshape(-1, img.shape[-1]).mean(axis=0)
    canvas = np.full((target_h, target_w, img.shape[-1]), pad_color, dtype=np.uint8)
    y0, x0 = (target_h - new_h) // 2, (target_w - new_w) // 2
    canvas[y0:y0 + new_h, x0:x0 + new_w] = resized
    return canvas


def score_visual_content(design_crop, actual_crop, rules: dict) -> tuple[float, Verdict]:
    """
    视觉模式下，对匹配上的非文字节点做局部像素级相似度比对（SSIM），弥补 position/size/
    color(均值) 这些维度检测不出"同尺寸同位置但内容完全不同"的问题（比如图标换了图案，
    但两者恰好尺寸、位置、平均色都接近，之前的算法会把这种情况判定为 passed）。

    design_crop/actual_crop 是已经裁剪好的 numpy 图像块(BGR)，不是路径。跟 compute_ssim
    不同——那边处理的是整张图/大范围裁剪，边长<7px 直接判0是合理的兜底；这里的输入本来就是
    图标级别的小裁剪块，不能照搬那套早退逻辑（否则绝大多数图标会被跳过），统一 resize 到
    固定尺寸后再比较。

    修复：之前直接 cv2.resize 到 64x64，不管原始宽高比强行拉伸——如果设计侧和实际侧裁剪框
    的宽高比不一样（比如尺寸判定本身有偏差，一个是9:1的窄条，另一个是4:1），拉伸量不同，
    两张图里同一个图形会被拉成不同形状，SSIM 天然对不齐，即使内容其实是对的也会被拉低。
    改成 _letterbox_resize：各自按自己的宽高比缩放、居中贴到 64x64 画布，不拉伸变形，
    只有内容本身的差异会体现在 SSIM 分数里，不再被"形状被拉伸成不一样"这种几何噪音污染。
    """
    import cv2
    from skimage.metrics import structural_similarity as ssim

    if design_crop is None or actual_crop is None or design_crop.size == 0 or actual_crop.size == 0:
        return 100.0, "failed"

    size = (64, 64)
    a = _letterbox_resize(design_crop, size)
    b = _letterbox_resize(actual_crop, size)
    gray_a = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY)
    gray_b = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY)
    score, _ = ssim(gray_a, gray_b, full=True)
    similarity = max(0.0, min(1.0, float(score))) * 100
    diff = round(100 - similarity, 2)

    r = rules.get("visual_content", DEFAULT_PROFILES["standard"]["visual_content"])
    return diff, _numeric_verdict(diff, r["warn"], r["fail"])


def score_divider_presence(design_crop, actual_crop, rules: dict) -> tuple[float, Verdict]:
    """
    P3: hairline(分隔线/描边，比如输入框旁边的竖线分隔符)宽度趋近于0，套用常规的
    position/size/color 数值比分没有意义——0宽度本身就没有"尺寸差"可言。这里改成粗粒度的
    "存在性"检测：分别算设计参考图和实际截图对应窄条区域的边缘强度(Laplacian方差)，量级
    差太多就认为"这条线在实际截图里消失了/变淡了"。

    用比值而不是绝对差判定，避免因为整体图像亮度/对比度不同而失真——只要实际截图那条窄带
    里的边缘强度相对设计参考图没有明显衰减，就认为线还在。

    design_crop/actual_crop 是已经裁剪好的 numpy 图像块(BGR)，裁剪范围是 engine.py 沿细的
    那个维度加了 padding 之后的窄条（不是精确的0宽度线本身，那样裁不出可分析的图像）。
    """
    import cv2

    if design_crop is None or actual_crop is None or design_crop.size == 0 or actual_crop.size == 0:
        return 100.0, "failed"

    def _edge_strength(img) -> float:
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
        return float(cv2.Laplacian(gray, cv2.CV_64F).var())

    d_strength = _edge_strength(design_crop)
    a_strength = _edge_strength(actual_crop)

    if d_strength < 1e-6:
        # 设计参考图这条线本身裁出来的窄带就量不出边缘强度(太小/太模糊)，没法做有意义的
        # 比较，直接判 passed，避免把测量噪音误判成"线消失了"。
        return 0.0, "passed"

    ratio = a_strength / d_strength
    diff = round(max(0.0, 1 - min(ratio, 1.0)) * 100, 2)

    r = rules.get("divider_presence", DEFAULT_PROFILES["standard"]["divider_presence"])
    return diff, _numeric_verdict(diff, r["warn"], r["fail"])


def aggregate_verdict(verdicts: list[Verdict]) -> Verdict:
    """任一失败->失败;无失败有警告->警告;全通过->通过"""
    if any(v == "failed" for v in verdicts):
        return "failed"
    if any(v == "warning" for v in verdicts):
        return "warning"
    return "passed"
