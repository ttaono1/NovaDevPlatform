"""
基线匹配算法：Figma 图层树 vs 实际元素(DOM快照/OCR+CV识别结果,两者统一成同一种扁平结构)

策略：文本精确匹配优先 -> 文本相似度次优 -> 位置+尺寸最近邻兜底。

优化说明（S4 + M1 + M2 + M3集成）：
  S4 - 装饰性 Figma 图层过滤增强：面积阈值 60→150，过滤 LINE/VECTOR 纯装饰类型，
       过滤高度/宽度 < 3px 的纯装饰线条
  M1 - 文字精确匹配加位置约束（距离上限 = 画板对角线 30%），超阈值的相同文案
       不强行配对，防止跨页面配错
  M2 - 非文字元素改用匈牙利算法（scipy.optimize.linear_sum_assignment）做全局最优配对，
       代价矩阵 = 归一化位置+尺寸距离，超阈值设为大惩罚（不强制配对）
  M3 - 若候选轮廓块附带 ORB 特征描述子，则在代价矩阵中混入 ORB 特征余弦距离加权
"""
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from app.services.ui_comparison import ocr_cv
from app.services.ui_comparison.scorer import _string_similarity

# 位置+尺寸最近邻匹配的兜底阈值（相对画板对角线长度比例）
_POSITION_MATCH_THRESHOLD_RATIO = 0.08

# M1: 文字精确匹配的最大允许距离（相对画板对角线比例）
# 超过此距离的相同文案不强行配对，防止页面两侧相同按钮文字互配
_TEXT_MATCH_MAX_DISTANCE_RATIO = 0.30

# M2/M3: 代价矩阵中 ORB 特征距离的权重（0~1）
# 0 = 纯位置距离; 1 = 纯特征距离; 默认 0.3 = 70%位置 + 30%特征
_ORB_FEATURE_WEIGHT = 0.3

# 匈牙利算法代价矩阵里"超阈值/不允许配对"的惩罚值，M2(视觉)和文字匹配共用
_INF_COST = 1e6

# M2: 匈牙利算法不可用时的降级标志（scipy 未安装环境）
_HUNGARIAN_AVAILABLE = False
try:
    from scipy.optimize import linear_sum_assignment
    _HUNGARIAN_AVAILABLE = True
except ImportError:
    pass


@dataclass
class FlatNode:
    node_id: Optional[str]
    name: str
    text: str
    x: float
    y: float
    width: float
    height: float
    font_size: Optional[float] = None
    color: Optional[tuple] = None
    is_text: bool = False
    raw: dict = field(default_factory=dict)
    # M3: ORB 特征描述子（来自 ocr_cv.py 识别的块），可能为 None
    orb_descriptor: Optional[list] = None


@dataclass
class MatchedPair:
    design: FlatNode
    actual: Optional[FlatNode]
    match_method: str  # text_exact / text_fuzzy / position / hungarian / unmatched


def _localize(x: float, y: float, region: Optional[dict]) -> tuple[float, float]:
    if not region:
        return x, y
    return x - region.get("x", 0), y - region.get("y", 0)


def flatten_design_tree(node: dict, offset_x: float = 0, offset_y: float = 0, region: Optional[dict] = None) -> list[FlatNode]:
    """
    展平 Figma 图层树(client.extract_layer_tree 提取出的精简结构)。
    offset_x/offset_y 是所属 Frame 自身 absoluteBoundingBox 的 x/y,用来把子节点坐标
    换算成"相对 Frame 左上角"(Figma 原始坐标是相对整个画布的绝对坐标)。

    S4 优化：
    - 面积过滤阈值从 60 提高到 150（约 12×12px 以下的碎片跳过）
    - 过滤 type=LINE 或 type=VECTOR 且无文字的纯装饰节点（视觉模式下）
    - 过滤高度/宽度 < 3px 的分割线/细边框
    """
    result: list[FlatNode] = []

    # S4: 面积阈值从 60 提高到 150
    _MIN_VISUAL_NODE_AREA = 150  # 约 12×12px

    # S4: 这些 type 在无文字时基本是纯装饰，视觉比对中跳过
    _DECORATIVE_TYPES = {"LINE", "VECTOR", "BOOLEAN_OPERATION"}

    def _walk(n: dict):
        # 隐藏图层(Figma visible=false)或透明度为0的图层,在真实截图里根本不会渲染出来,
        # 拿去跟截图比对必然配不上——这不是"识别误差"，是这个图层压根不该参与比对。
        if n.get("visible") is False or n.get("opacity", 1) == 0:
            return

        bbox = n.get("absoluteBoundingBox") or {}
        rel_x = bbox.get("x", 0) - offset_x
        rel_y = bbox.get("y", 0) - offset_y
        w = bbox.get("width", 0)
        h = bbox.get("height", 0)

        if region:
            # 只保留和框选区域有交集的节点
            if rel_x + w < region.get("x", 0) or rel_x > region.get("x", 0) + region.get("width", 0):
                return
            if rel_y + h < region.get("y", 0) or rel_y > region.get("y", 0) + region.get("height", 0):
                return
            lx, ly = _localize(rel_x, rel_y, region)
        else:
            lx, ly = rel_x, rel_y

        text = (n.get("characters") or "").strip()
        style = n.get("style") or {}
        fill = n.get("fillColor")
        node_type = n.get("type", "")
        has_visual = bool(fill) or node_type in ("TEXT", "RECTANGLE", "ELLIPSE", "VECTOR", "COMPONENT", "INSTANCE")

        # S4: 面积小于阈值的碎片跳过（阈值从60提高到150）
        is_tiny_decorative = (not text) and (w * h < _MIN_VISUAL_NODE_AREA)

        # S4: 纯装饰型节点（LINE/VECTOR 且无文字且高度/宽度 < 3px）跳过
        is_thin_line = (not text) and node_type in _DECORATIVE_TYPES and (w < 3 or h < 3)

        # S4: VECTOR/BOOLEAN_OPERATION 无文字时在视觉模式下跳过（通常是图标路径碎片）
        is_decorative_vector = (not text) and node_type in ("VECTOR", "BOOLEAN_OPERATION")

        if (text or has_visual) and w > 0 and h > 0 and not is_tiny_decorative and not is_thin_line and not is_decorative_vector:
            result.append(FlatNode(
                node_id=n.get("id"), name=n.get("name", ""), text=text,
                x=lx, y=ly, width=w, height=h,
                font_size=style.get("fontSize"),
                color=(fill["r"], fill["g"], fill["b"]) if fill else None,
                is_text=bool(text),
                raw=n,
            ))
        for child in n.get("children", []) or []:
            _walk(child)

    _walk(node)
    return result


def flatten_actual_elements(elements: list[dict], region: Optional[dict] = None, scale: float = 1.0) -> list[FlatNode]:
    """
    展平实际元素列表(DOM快照或OCR/CV识别结果,统一约定为
    [{text, name, rect:{x,y,width,height}, style:{fontSize,color,...}}, ...] 这种形状)。
    坐标会先按 1/scale 缩回"设计单位"再参与匹配,匹配完之后打分时再各自换算,
    这样匹配阶段的距离阈值可以用统一的设计单位量纲判断,不受 scale 干扰。

    M3: 同时透传 ORB 特征描述子（来自 ocr_cv.detect_visual_blocks 产出的 _orb_descriptor 字段）
    """
    result: list[FlatNode] = []
    # 将实际截图框选区域换算到设计单位坐标
    norm_region = None
    if region and scale:
        norm_region = {
            "x": region.get("x", 0) / scale,
            "y": region.get("y", 0) / scale,
            "width": region.get("width", 0) / scale,
            "height": region.get("height", 0) / scale,
        }

    for i, el in enumerate(elements):
        rect = el.get("rect") or {}
        x, y = rect.get("x", 0) / scale, rect.get("y", 0) / scale
        w, h = rect.get("width", 0) / scale, rect.get("height", 0) / scale
        if norm_region:
            if x + w < norm_region.get("x", 0) or x > norm_region.get("x", 0) + norm_region.get("width", 0):
                continue
            if y + h < norm_region.get("y", 0) or y > norm_region.get("y", 0) + norm_region.get("height", 0):
                continue
            x, y = _localize(x, y, norm_region)
        text = (el.get("text") or "").strip()
        style = el.get("style") or {}
        color = _parse_css_color(style.get("color")) if style.get("color") else None
        font_size = style.get("fontSize")
        if font_size is not None:
            font_size = font_size / scale

        # M3: 透传 ORB 描述子
        orb_desc = el.get("_orb_descriptor")

        result.append(FlatNode(
            node_id=str(el.get("index", i)), name=el.get("name", ""), text=text,
            x=x, y=y, width=w, height=h,
            font_size=font_size, color=color, is_text=bool(text), raw=el,
            orb_descriptor=orb_desc,
        ))
    return result


def _parse_css_color(css: Optional[str]) -> Optional[tuple]:
    """'rgb(255, 0, 0)' / 'rgba(255,0,0,1)' -> (255,0,0);解析不了就放弃,不参与颜色比对"""
    if not css or not css.startswith("rgb"):
        return None
    try:
        nums = css[css.index("(") + 1: css.index(")")].split(",")
        return tuple(int(float(n.strip())) for n in nums[:3])
    except Exception:
        return None


def _position_size_distance(dn: FlatNode, an: FlatNode) -> float:
    """位置 + 尺寸的综合欧氏距离（设计单位）"""
    return ((an.x - dn.x) ** 2 + (an.y - dn.y) ** 2 +
            (an.width - dn.width) ** 2 + (an.height - dn.height) ** 2) ** 0.5


def attach_design_orb_descriptors(
    design_nodes: list["FlatNode"],
    reference_image: np.ndarray,
    image_scale: float,
    region: Optional[dict] = None,
) -> None:
    """
    修复 M3 死代码：此前设计侧节点从未产出过 ORB 描述子（只有截图侧
    ocr_cv.detect_visual_blocks 会写入），导致 _match_visual_hungarian 里的特征加权恒为
    中性值、形同虚设。这里对每个非文字设计节点，把 flatten_design_tree 产出的帧内/
    region 内相对坐标换算回参考图像素坐标后裁剪，提取真实 ORB 描述子。

    region 是 flatten_design_tree 用来做局部框选的同一个 dict（设计单位），需要加回去
    才能还原成"相对整个参考图"的坐标。
    """
    ox = region.get("x", 0) if region else 0
    oy = region.get("y", 0) if region else 0
    for node in design_nodes:
        if node.is_text:
            continue
        ix = (node.x + ox) * image_scale
        iy = (node.y + oy) * image_scale
        iw = node.width * image_scale
        ih = node.height * image_scale
        node.orb_descriptor = ocr_cv.extract_region_descriptor(reference_image, ix, iy, iw, ih)


def _orb_cosine_distance(desc_a: list, desc_b: list) -> float:
    """M3: ORB 特征余弦距离（0=完全相同, 1=完全不同）。调用方需保证两侧描述子都不为 None。"""
    try:
        a = np.array(desc_a, dtype=np.float32)
        b = np.array(desc_b, dtype=np.float32)
        dot = float(np.dot(a, b))
        return max(0.0, min(1.0, 1.0 - dot))
    except Exception:
        return 0.5


def _match_visual_greedy(
    visual_design: list[FlatNode],
    remaining_actual: list[FlatNode],
    threshold: float,
) -> list[MatchedPair]:
    """
    非文字元素贪心最近邻匹配（Hungarian 不可用时的降级方案）。
    """
    pairs: list[MatchedPair] = []
    for dn in sorted(visual_design, key=lambda n: n.width * n.height, reverse=True):
        candidates = [a for a in remaining_actual if not a.is_text]
        if not candidates:
            pairs.append(MatchedPair(dn, None, "unmatched"))
            continue
        best = min(candidates, key=lambda a: _position_size_distance(dn, a))
        if _position_size_distance(dn, best) <= threshold:
            remaining_actual.remove(best)
            pairs.append(MatchedPair(dn, best, "position"))
        else:
            pairs.append(MatchedPair(dn, None, "unmatched"))
    return pairs


def _match_visual_hungarian(
    visual_design: list[FlatNode],
    remaining_actual: list[FlatNode],
    threshold: float,
    frame_diagonal: float,
) -> list[MatchedPair]:
    """
    M2 + M3: 匈牙利算法全局最优配对非文字元素。
    代价矩阵 = (1 - ORB_WEIGHT) * 归一化位置+尺寸距离 + ORB_WEIGHT * ORB特征余弦距离
    超阈值位置设为大惩罚（1e6），令匈牙利算法不选择它。
    """
    visual_actual = [a for a in remaining_actual if not a.is_text]
    pairs: list[MatchedPair] = []

    if not visual_actual or not visual_design:
        return [MatchedPair(dn, None, "unmatched") for dn in visual_design]

    n_design = len(visual_design)
    n_actual = len(visual_actual)

    # 构建代价矩阵
    cost_matrix = np.full((n_design, n_actual), _INF_COST, dtype=np.float64)

    for i, dn in enumerate(visual_design):
        for j, an in enumerate(visual_actual):
            dist = _position_size_distance(dn, an)
            if dist > threshold:
                continue  # 超阈值保持 INF，不强制配对
            # 归一化到 [0, 1]
            norm_dist = min(dist / (threshold + 1e-9), 1.0)
            # M3: 只有两侧都有真实 ORB 描述子时才混入特征距离；任一侧缺失就用纯位置/
            # 尺寸距离，避免用中性值稀释本该 100% 权重的真实信号（修复此前的死权重问题）
            if dn.orb_descriptor is not None and an.orb_descriptor is not None:
                orb_dist = _orb_cosine_distance(dn.orb_descriptor, an.orb_descriptor)
                cost = (1.0 - _ORB_FEATURE_WEIGHT) * norm_dist + _ORB_FEATURE_WEIGHT * orb_dist
            else:
                cost = norm_dist
            cost_matrix[i, j] = cost

    row_ind, col_ind = linear_sum_assignment(cost_matrix)

    assigned_actual = set()
    pair_map: dict[int, MatchedPair] = {}
    for r, c in zip(row_ind, col_ind):
        if cost_matrix[r, c] < _INF_COST:
            assigned_actual.add(c)
            # 从 remaining_actual 中移除已配对的元素
            matched_an = visual_actual[c]
            if matched_an in remaining_actual:
                remaining_actual.remove(matched_an)
            pair_map[r] = MatchedPair(visual_design[r], matched_an, "hungarian")

    for i, dn in enumerate(visual_design):
        pairs.append(pair_map.get(i, MatchedPair(dn, None, "unmatched")))

    return pairs


def _match_text_greedy(
    text_design: list[FlatNode],
    remaining_actual: list[FlatNode],
    text_max_dist: float,
) -> list[MatchedPair]:
    """
    文字元素贪心最近邻匹配：精确匹配优先，模糊匹配兜底（Hungarian 不可用时的降级方案）。
    """
    pairs: list[MatchedPair] = []
    for dn in sorted(text_design, key=lambda n: n.width * n.height, reverse=True):
        # M1: 精确匹配候选还需满足距离约束
        candidates = [
            a for a in remaining_actual
            if a.is_text and a.text == dn.text
            and ((a.x - dn.x) ** 2 + (a.y - dn.y) ** 2) ** 0.5 <= text_max_dist
        ]
        if candidates:
            best = min(candidates, key=lambda a: (a.x - dn.x) ** 2 + (a.y - dn.y) ** 2)
            remaining_actual.remove(best)
            pairs.append(MatchedPair(dn, best, "text_exact"))
            continue

        fuzzy_candidates = [
            (a, _string_similarity(dn.text, a.text))
            for a in remaining_actual
            if a.is_text
            and ((a.x - dn.x) ** 2 + (a.y - dn.y) ** 2) ** 0.5 <= text_max_dist
        ]
        fuzzy_candidates = [c for c in fuzzy_candidates if c[1] >= 0.6]
        if fuzzy_candidates:
            best, _ = max(fuzzy_candidates, key=lambda c: c[1])
            remaining_actual.remove(best)
            pairs.append(MatchedPair(dn, best, "text_fuzzy"))
        else:
            pairs.append(MatchedPair(dn, None, "unmatched"))
    return pairs


def _match_text_hungarian(
    text_design: list[FlatNode],
    remaining_actual: list[FlatNode],
    text_max_dist: float,
) -> list[MatchedPair]:
    """
    文字元素全局最优配对（替代按面积贪心抢配）。当页面里有多个相同/相似文案彼此靠近时，
    贪心会因为处理顺序把大元素先抢到本该属于别人的最近候选，这里改用匈牙利算法统一求解。

    代价矩阵：
      - 文案完全相同 -> cost = 归一化位置距离（0~1）
      - 文案不同但编辑距离相似度 >= 0.6 -> cost = 1.0 + (1 - similarity) + norm_dist * 0.5，
        恒大于任何精确匹配的代价，保持"精确优先于模糊"的原有语义
      - 其余 -> INF，不强制配对
    """
    text_actual = [a for a in remaining_actual if a.is_text]
    pairs: list[MatchedPair] = []

    if not text_actual or not text_design:
        return [MatchedPair(dn, None, "unmatched") for dn in text_design]

    n_design = len(text_design)
    n_actual = len(text_actual)
    cost_matrix = np.full((n_design, n_actual), _INF_COST, dtype=np.float64)
    is_exact = np.zeros((n_design, n_actual), dtype=bool)

    for i, dn in enumerate(text_design):
        for j, an in enumerate(text_actual):
            dist = ((an.x - dn.x) ** 2 + (an.y - dn.y) ** 2) ** 0.5
            if dist > text_max_dist:
                continue
            norm_dist = min(dist / (text_max_dist + 1e-9), 1.0)
            if an.text == dn.text:
                cost_matrix[i, j] = norm_dist
                is_exact[i, j] = True
            else:
                similarity = _string_similarity(dn.text, an.text)
                if similarity >= 0.6:
                    cost_matrix[i, j] = 1.0 + (1.0 - similarity) + norm_dist * 0.5

    row_ind, col_ind = linear_sum_assignment(cost_matrix)

    pair_map: dict[int, MatchedPair] = {}
    for r, c in zip(row_ind, col_ind):
        if cost_matrix[r, c] < _INF_COST:
            matched_an = text_actual[c]
            if matched_an in remaining_actual:
                remaining_actual.remove(matched_an)
            pair_map[r] = MatchedPair(text_design[r], matched_an, "text_exact" if is_exact[r, c] else "text_fuzzy")

    for i, dn in enumerate(text_design):
        pairs.append(pair_map.get(i, MatchedPair(dn, None, "unmatched")))

    return pairs


def match(design_nodes: list[FlatNode], actual_nodes: list[FlatNode], frame_diagonal: float) -> list[MatchedPair]:
    """
    核心匹配入口：文本全局最优（匈牙利）/贪心 -> 非文字全局最优（匈牙利）/贪心
    返回每个设计节点对应的匹配结果（可能是 None）

    M1: 文字匹配加距离上限，超过画板对角线 30% 的相同文案不强行配对。
    M2: 文字和非文字元素都用匈牙利算法做全局最优配对（scipy 可用时），避免按面积
        贪心抢配导致的交叉误配；scipy 不可用时两者都降级为原有的贪心最近邻。
    M3: 若视觉块带有 ORB 描述子，在非文字元素的代价矩阵中混入特征距离权重。
    """
    remaining_actual = list(actual_nodes)
    pairs: list[MatchedPair] = []

    text_design = [n for n in design_nodes if n.is_text]
    visual_design = [n for n in design_nodes if not n.is_text]

    # M1: 文字精确/模糊匹配的最大允许距离
    text_max_dist = frame_diagonal * _TEXT_MATCH_MAX_DISTANCE_RATIO

    # 1) 文字元素：匈牙利算法全局最优（降级到贪心）
    if _HUNGARIAN_AVAILABLE and text_design:
        text_pairs = _match_text_hungarian(text_design, remaining_actual, text_max_dist)
    else:
        text_pairs = _match_text_greedy(text_design, remaining_actual, text_max_dist)
    pairs.extend(text_pairs)

    # 2) 非文字元素：M2 匈牙利算法（降级到贪心）
    threshold = frame_diagonal * _POSITION_MATCH_THRESHOLD_RATIO

    if _HUNGARIAN_AVAILABLE and visual_design:
        visual_pairs = _match_visual_hungarian(visual_design, remaining_actual, threshold, frame_diagonal)
    else:
        visual_pairs = _match_visual_greedy(visual_design, remaining_actual, threshold)

    pairs.extend(visual_pairs)
    return pairs
