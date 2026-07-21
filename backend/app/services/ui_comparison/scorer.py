"""
容差规则默认模板 + 单测试点打分 + 判定分级 + 整体相似度(SSIM)

一期基线版本：数值比对逻辑本身是精确的(减法+除法),不确定的只是"匹配对不对"(matcher.py 的活)。
"""
from typing import Literal, Optional

Verdict = Literal["passed", "warning", "failed"]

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
        # 未匹配设计节点占比超过此值时，追加一个整体 failed 测试点（宽松模式容忍度高）
        "unmatched_fail_ratio": 0.5,
        # 失败测试点占比不超过此值时，整体判定从 failed 降为 warning（宽松模式）
        "overall_fail_ratio_threshold": 0.4,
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
        # 标准模式：未匹配超过 35% 才算整体失败
        "unmatched_fail_ratio": 0.35,
        # 标准模式：失败点占比不超过 30% 时整体降为 warning
        "overall_fail_ratio_threshold": 0.3,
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
        # 严格模式：未匹配超过 20% 就算整体失败
        "unmatched_fail_ratio": 0.2,
        # 严格模式：失败点占比不超过 15% 时整体降为 warning
        "overall_fail_ratio_threshold": 0.15,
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


def score_position(expected_xy: tuple[float, float], actual_xy: tuple[float, float], rules: dict, is_visual: bool = False) -> tuple[float, Verdict]:
    """
    expected_xy/actual_xy 传入包围盒中心点坐标(而不是左上角)。用中心点比对能有效降低
    OCR/CV识别出的包围盒跟Figma精确包围盒之间"包围盒本身大小不同但视觉位置其实一致"
    这类误差的干扰——左上角坐标对包围盒的padding/尺寸差异更敏感，中心点更稳健。
    """
    ex, ey = expected_xy
    ax, ay = actual_xy
    diff = ((ex - ax) ** 2 + (ey - ay) ** 2) ** 0.5
    r = rules.get("position", DEFAULT_PROFILES["standard"]["position"])
    return diff, _numeric_verdict(diff, r["warn"], r["fail"], rules, is_visual)


def score_size(expected_wh: tuple[float, float], actual_wh: tuple[float, float], rules: dict, is_visual: bool = False) -> tuple[float, Verdict]:
    ew, eh = expected_wh
    aw, ah = actual_wh
    diff = max(abs(ew - aw), abs(eh - ah))
    r = rules.get("size", DEFAULT_PROFILES["standard"]["size"])
    return diff, _numeric_verdict(diff, r["warn"], r["fail"], rules, is_visual)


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


def score_color(expected_rgb: tuple[int, int, int], actual_rgb: tuple[int, int, int], rules: dict, is_visual: bool = False) -> tuple[float, Verdict]:
    """CIEDE2000 色差;colormath 装不上/算失败时退化成简单 RGB 欧式距离,不让整个比对因为这一项挂掉"""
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
    return diff, _numeric_verdict(diff, warn, fail, rules, is_visual)


def score_text(expected_text: str, actual_text: str, rules: dict) -> tuple[float, Verdict]:
    """字符串相似度(编辑距离归一化),100=完全一致"""
    expected_text = (expected_text or "").strip()
    actual_text = (actual_text or "").strip()
    if expected_text == actual_text:
        return 100.0, "passed"

    similarity = _string_similarity(expected_text, actual_text) * 100
    
    # P3: 如果属于动态内容（如时间、百分比、日期），文案差异只判为 warning 级别而非 failed
    if is_dynamic_content(expected_text):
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


def aggregate_verdict(verdicts: list[Verdict]) -> Verdict:
    """任一失败->失败;无失败有警告->警告;全通过->通过"""
    if any(v == "failed" for v in verdicts):
        return "failed"
    if any(v == "warning" for v in verdicts):
        return "warning"
    return "passed"
