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

# P1: 画板顶层子节点如果贴顶、且高度占画板总高度比例小于这个值，启发式判定为系统状态栏
# 容器(时间/电量/信号,是模拟器/设备自己画的,不是被测 App 内容)。engine.py 在过滤 actual
# 侧元素时也要用同一个比例，这里做成公开常量而不是模块私有，避免两边各写一份产生偏差。
STATUS_BAR_HEIGHT_RATIO = 0.05

# P3: hairline(分隔线/描边)判定——一个维度达到这个长度才认为是"有意义的分隔线"而不是
# 装饰碎片，另一个维度必须 < 3px(真正的细线宽度)
_MIN_HAIRLINE_LENGTH = 8

# M1: 文字精确匹配的最大允许距离（相对画板对角线比例）
# 超过此距离的相同文案不强行配对，防止页面两侧相同按钮文字互配
_TEXT_MATCH_MAX_DISTANCE_RATIO = 0.30

# M2/M3: 代价矩阵中 ORB 特征距离的权重（0~1）
# 0 = 纯位置距离; 1 = 纯特征距离; 默认 0.3 = 70%位置 + 30%特征
_ORB_FEATURE_WEIGHT = 0.3

# P1-B: 代价矩阵中 pHash 距离的权重。ORB 靠局部关键点，纯色块/简单几何图形关键点少、
# 容易失效；pHash 基于整体亮度分布的低频结构，对这类简单图标更稳，两路信号互补，
# 都命中时一起加权（见 _match_visual_hungarian）。
_PHASH_FEATURE_WEIGHT = 0.2

# 匈牙利算法代价矩阵里"超阈值/不允许配对"的惩罚值，M2(视觉)和文字匹配共用
_INF_COST = 1e6

# P0-2: 非文字元素宽高比一致性硬约束——位置距离在阈值内不代表形状对得上，比如一个正方形
# 图标被 Canny 误识别成横跨多个图标的长条色块时，中心点位置可能仍然落在阈值内，但宽高比
# 天差地别(比如 68x68 的圆被配到 154x33 的长条)。任一方向宽高比偏差超过这个倍数就不允许
# 配对，防止匈牙利算法"矬子里拔将军"选出一个形状明显不对的候选。
_MAX_ASPECT_MISMATCH = 2.5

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
    # P1-B: pHash 感知哈希，跟 ORB 并列供 matcher 做多特征加权匹配，可能为 None
    phash: Optional[list] = None
    # P3: 是否是 hairline(分隔线/描边,一个维度趋近于0、另一个维度有实际长度)。这类节点
    # 不套用常规的 size/color 数值比分,engine.py 会改用局部"存在性"检测(divider_presence)
    is_hairline: bool = False


@dataclass
class MatchedPair:
    design: FlatNode
    actual: Optional[FlatNode]
    match_method: str  # text_exact / text_fuzzy / position / hungarian / unmatched


def _localize(x: float, y: float, region: Optional[dict]) -> tuple[float, float]:
    if not region:
        return x, y
    return x - region.get("x", 0), y - region.get("y", 0)


_PURE_VECTOR_TYPES = {"VECTOR", "BOOLEAN_OPERATION", "GROUP"}


def _is_pure_vector_subtree(node: dict) -> bool:
    """
    P1-A: 递归判断一个节点的整个子树是否"纯矢量线稿"——自身和所有后代都是
    VECTOR/BOOLEAN_OPERATION/GROUP 类型、且没有任何一个节点带文字。命中的话，
    调用方会把整个子树收缩成一个 FlatNode，不再逐个展开子路径——图标线稿常见结构是
    一个 Group 下挂好几个 Vector 子路径，截图侧的 Canny/定向搜索根本不会把线稿再拆成
    好几个子路径去对应，逐个展开只会制造大量"未匹配"噪音。

    只按类型和文字判断，不看隐藏/透明度（那些由 _walk 自己在遍历时处理）。范围刻意收窄：
    只要子树里混进 ELLIPSE/RECTANGLE/TEXT/COMPONENT/INSTANCE 中任何一种就不触发，保持
    现状递归展开——之前有一版按类型整体过滤连大图标一起误伤过（见本函数下方注释），这次
    要求"整个子树都是纯矢量"才收缩，不会误伤单独的大图标节点。
    """
    if (node.get("characters") or "").strip():
        return False
    if node.get("type") not in _PURE_VECTOR_TYPES:
        return False
    children = node.get("children") or []
    return all(_is_pure_vector_subtree(child) for child in children)


def _subtree_has_fill(node: dict) -> bool:
    """
    子树里是否有任何节点带填充色。真正完全没有渲染内容的构造(比如纯几何辅助线/极少数
    没有任何色值的矢量)不该被当成"应该能在截图里独立找到"的可比对元素，见 _walk 里
    P1-A 收缩逻辑的调用处。

    注：像"Clip path group"这种从 SVG 导入的裁剪容器，实测内部往往同时混了"蒙版边界
    定义形状"(通常用黑色占位，不代表真实显示颜色)和"实际可见内容"(有真实颜色)两部分，
    두者都算"有fill"——所以这个函数只能排除真正空的构造，排不掉这种蒙版容器，它们该
    收缩还是会被收缩、正常参与比对。挑"该用哪个颜色代表这整块"是 _dominant_fill_color
    的事，两个函数职责不同。
    """
    if node.get("fillColor"):
        return True
    return any(_subtree_has_fill(child) for child in node.get("children") or [])


# 候选填充色两两差异超过这个欧氏距离(0-255量纲每通道)就认为"子树里混了明显不是同一种
# 显示颜色的东西"(比如SVG裁剪蒙版的黑色边界定义 vs 真实内容的白色，两者相距~441，
# 接近RGB空间理论最大值)，宁可放弃选代表色，也不要拿大概率选错的颜色去定向搜索——
# 实测选错颜色(比如误选黑色蒙版)会让搜索命中完全不相关的区域，比"没有颜色先验、
# 保持未匹配警告"更糟：从"安静的警告"变成"尺寸/颜色/内容三个维度一起明确报错"。
_COLOR_AMBIGUITY_THRESHOLD = 130.0


def _dominant_fill_color(node: dict) -> Optional[tuple]:
    """
    P1-A 收缩节点用：从子树里挑一个"代表色"，而不是像之前那样直接留空(color=None)。
    之前留空导致这类收缩后的图标节点没有颜色先验，完全没资格走 P0-4 定向搜索(见
    match_targeted 的门槛判断：is_hairline 或 (color is None and 不是ELLIPSE) 就跳过)，
    只能指望精度较弱的全局 Canny 兜底。

    策略：递归收集子树里所有带 fillColor 的节点。先检查这些候选色彼此是否"看起来像
    同一种东西"(两两距离都在 _COLOR_AMBIGUITY_THRESHOLD 以内)——如果是，按 bbox 面积
    取最大的那个当代表色；如果候选色之间差异悬殊(典型如 SVG 裁剪蒙版结构，边界定义用
    纯黑占位、真实内容是完全不同的颜色)，说明子树里混了"非真实显示颜色"的构造，返回
    None 更安全，交给全局 Canny 兜底，不强行猜一个可能严重误导定向搜索的颜色。
    """
    candidates: list[tuple[float, tuple]] = []

    def _collect(n: dict):
        fill = n.get("fillColor")
        if fill:
            bbox = n.get("absoluteBoundingBox") or {}
            area = bbox.get("width", 0) * bbox.get("height", 0)
            candidates.append((area, (fill["r"], fill["g"], fill["b"])))
        for child in n.get("children") or []:
            _collect(child)

    _collect(node)
    if not candidates:
        return None

    colors = [c for _, c in candidates]
    for i in range(len(colors)):
        for j in range(i + 1, len(colors)):
            dist = sum((a - b) ** 2 for a, b in zip(colors[i], colors[j])) ** 0.5
            if dist > _COLOR_AMBIGUITY_THRESHOLD:
                return None

    return max(candidates, key=lambda c: c[0])[1]


def flatten_design_tree(
    node: dict, offset_x: float = 0, offset_y: float = 0, region: Optional[dict] = None,
    frame_height: Optional[float] = None, frame_width: Optional[float] = None,
) -> list[FlatNode]:
    """
    展平 Figma 图层树(client.extract_layer_tree 提取出的精简结构)。
    offset_x/offset_y 是所属 Frame 自身 absoluteBoundingBox 的 x/y,用来把子节点坐标
    换算成"相对 Frame 左上角"(Figma 原始坐标是相对整个画布的绝对坐标)。

    S4 优化：
    - 面积过滤阈值从 60 提高到 150（约 12×12px 以下的碎片跳过）
    - 过滤高度/宽度 < 3px 的分割线/细边框

    修复（假阴性问题）：此前还有一条按 type 的整体过滤——只要节点是 VECTOR/BOOLEAN_OPERATION
    且无文字，不论尺寸大小一律丢弃。但大量图标（尤其钢笔工具/布尔运算画的、非组件库图标）在
    Figma 导出结构里正是顶层 VECTOR/BOOLEAN_OPERATION 节点，会被整体误伤——不是匹配不上，是
    这个设计节点从一开始就没有产出任何测试点，导致图标差异完全没有被比对出来。真正的装饰性碎片
    已经由下面的面积阈值 _MIN_VISUAL_NODE_AREA 过滤，不需要再叠加按类型的整体过滤。

    P1：frame_height 给定时(视觉模式且用户没有手动框选区域)，画板顶层子节点(depth==1)如果
    贴顶(rel_y≈0)、高度占画板总高度比例 < STATUS_BAR_HEIGHT_RATIO、类型是 FRAME/GROUP，
    启发式判定为系统状态栏容器(时间/电量/信号，是模拟器/设备自己画的，不是被测 App 内容)，
    整个子树直接跳过——避免这类跟被测 App 本身无关的系统差异把失败率拉高、掩盖真正问题。

    P3：新增 hairline(分隔线/描边)豁免——一个维度达到 _MIN_HAIRLINE_LENGTH、另一个维度
    < 3px 的节点(比如输入框旁的竖线分隔符)，不当装饰碎片过滤掉，而是标记 is_hairline=True
    保留下来，交给 engine.py 用专门的存在性检测处理，而不是套用不适用的 size/color 数值比分。

    修复：画板根节点自身、以及面积接近整个画板的背景/蒙层子节点，不再产出用于比对的
    FlatNode——这类元素铺满/接近铺满全屏，没有可以框定的"边界特征"，不管是 Canny 边缘
    检测还是颜色阈值搜索都无从判断"这一块"跟"背景"的分界在哪，强行当成独立可比对元素
    只会被匹配到不相关的小碎片上，实测能产生偏差破1000的离谱结果。只跳过它们自己，
    照常递归进子节点——背景容器内部真正的内容(图标/文字)该怎么比对还怎么比对。
    """
    result: list[FlatNode] = []

    # S4: 面积阈值从 60 提高到 150
    _MIN_VISUAL_NODE_AREA = 150  # 约 12×12px

    # 纯装饰的分割线/细边框类型（仍按尺寸单独过滤，见 is_thin_line）
    _DECORATIVE_TYPES = {"LINE", "VECTOR", "BOOLEAN_OPERATION"}

    # 子节点面积占画板总面积超过这个比例，判定为整页背景/蒙层，不产出它自己的比对点
    _FULL_PAGE_AREA_RATIO = 0.7
    _frame_area = (frame_width * frame_height) if (frame_width and frame_height) else None

    def _walk(n: dict, depth: int = 0):
        # 隐藏图层(Figma visible=false)或透明度为0的图层,在真实截图里根本不会渲染出来,
        # 拿去跟截图比对必然配不上——这不是"识别误差"，是这个图层压根不该参与比对。
        if n.get("visible") is False or n.get("opacity", 1) == 0:
            return

        # 画板根节点(depth==0)就是整个页面本身，"拿整个页面去截图里找整个页面"没有意义，
        # 只递归进子节点，不产出它自己的 FlatNode。
        if depth == 0:
            for child in n.get("children", []) or []:
                _walk(child, depth + 1)
            return

        bbox = n.get("absoluteBoundingBox") or {}
        rel_x = bbox.get("x", 0) - offset_x
        rel_y = bbox.get("y", 0) - offset_y
        w = bbox.get("width", 0)
        h = bbox.get("height", 0)

        # P1: 顶层子节点里疑似状态栏容器的，整体跳过（不递归进去）
        if depth == 1 and frame_height and n.get("type") in ("FRAME", "GROUP") \
                and abs(rel_y) < 2 and 0 < h <= frame_height * STATUS_BAR_HEIGHT_RATIO:
            return

        if region:
            # 只保留和框选区域有交集的节点
            if rel_x + w < region.get("x", 0) or rel_x > region.get("x", 0) + region.get("width", 0):
                return
            if rel_y + h < region.get("y", 0) or rel_y > region.get("y", 0) + region.get("height", 0):
                return
            lx, ly = _localize(rel_x, rel_y, region)
        else:
            lx, ly = rel_x, rel_y

        node_type = n.get("type", "")

        # 面积接近整个画板的背景/蒙层节点(比如半透明遮罩、页面背景矩形)——见函数文档字符串
        # 的说明，这类元素不该被当成独立可比对元素，但它的子节点(容器内部真正的内容)
        # 该怎么比对还怎么比对，所以这里只是标记、不 return，照常往下走到末尾的递归。
        is_full_page_bg = bool(_frame_area) and w * h >= _frame_area * _FULL_PAGE_AREA_RATIO

        # P1-A: 整个子树都是纯矢量线稿(见 _is_pure_vector_subtree)时，收缩成一个 FlatNode，
        # 不再递归展开每个子路径。只在"有子节点"时触发——叶子 VECTOR 节点没有可收缩的
        # 子树，维持原有的逐节点过滤逻辑(面积/细线阈值)不变。
        # 修复：子树里必须至少有一个节点带 fillColor 才收缩比对——像"Clip path group"这种
        # 纯裁剪蒙版容器，整个子树一个fill都没有，本身不会被独立渲染出来，之前会被当成
        # "应该能在截图里找到的图标"，实际截图里天然找不到任何东西对应，制造假的"缺失元素"
        # 警告。子树完全没有fill时直接跳过整个构造(return，不产出任何FlatNode)，不只是
        # 不收缩——里面的VECTOR子节点单独展开一样没有fill，一样是不可见的，没必要留着。
        if n.get("children") and _is_pure_vector_subtree(n):
            if not is_full_page_bg and _subtree_has_fill(n) and w * h >= _MIN_VISUAL_NODE_AREA:
                result.append(FlatNode(
                    node_id=n.get("id"), name=n.get("name", ""), text="",
                    x=lx, y=ly, width=w, height=h,
                    font_size=None, color=_dominant_fill_color(n), is_text=False, raw=n,
                ))
            return

        text = (n.get("characters") or "").strip()
        style = n.get("style") or {}
        fill = n.get("fillColor")
        # 修复：COMPONENT/INSTANCE 类型之前不管有没有自己的填充色、有没有子节点，一律
        # has_visual=True——但组件实例经常是纯包装容器(比如导航栏"01"这个INSTANCE，
        # 900x56 横跨全宽但自己没有fill，视觉内容完全来自"<"箭头图标+"账户"文字这两个
        # 子节点)，这类容器本身没有可见边界特征，要求它"必须在截图里独立被找到"必然落空，
        # 制造假的"缺失元素"警告。现在只有自己带fill、或者是叶子节点(没有子节点、自己就是
        # 视觉内容本身)时才当独立可比对元素；有子节点又没自己的fill时不产出这层的
        # FlatNode，但仍然正常递归进子节点——子节点该怎么比对还怎么比对，不受影响。
        is_bare_wrapper_instance = node_type in ("COMPONENT", "INSTANCE") and not fill and bool(n.get("children"))
        has_visual = bool(fill) or (
            node_type in ("TEXT", "RECTANGLE", "ELLIPSE", "VECTOR", "COMPONENT", "INSTANCE")
            and not is_bare_wrapper_instance
        )

        # P3: hairline 豁免——一边足够长、另一边很细，是"有意为之"的分隔线/描边，
        # 不当装饰碎片过滤（必须放在 is_tiny_decorative/is_thin_line 判断之前）
        is_hairline = (not text) and max(w, h) >= _MIN_HAIRLINE_LENGTH and min(w, h) < 3

        # S4: 面积小于阈值的碎片跳过（阈值从60提高到150）
        is_tiny_decorative = (not is_hairline) and (not text) and (w * h < _MIN_VISUAL_NODE_AREA)

        # S4: 纯装饰型节点（LINE/VECTOR 且无文字且高度/宽度 < 3px）跳过
        is_thin_line = (not is_hairline) and (not text) and node_type in _DECORATIVE_TYPES and (w < 3 or h < 3)

        if (text or has_visual) and w > 0 and h > 0 and not is_tiny_decorative and not is_thin_line and not is_full_page_bg:
            result.append(FlatNode(
                node_id=n.get("id"), name=n.get("name", ""), text=text,
                x=lx, y=ly, width=w, height=h,
                font_size=style.get("fontSize"),
                color=(fill["r"], fill["g"], fill["b"]) if fill else None,
                is_text=bool(text),
                raw=n,
                is_hairline=is_hairline,
            ))
        for child in n.get("children", []) or []:
            _walk(child, depth + 1)

    _walk(node, depth=0)
    return result


def flatten_actual_elements(
    elements: list[dict], region: Optional[dict] = None, scale: float = 1.0, scale_y: Optional[float] = None,
) -> list[FlatNode]:
    """
    展平实际元素列表(DOM快照或OCR/CV识别结果,统一约定为
    [{text, name, rect:{x,y,width,height}, style:{fontSize,color,...}}, ...] 这种形状)。
    坐标会先按 1/scale 缩回"设计单位"再参与匹配,匹配完之后打分时再各自换算,
    这样匹配阶段的距离阈值可以用统一的设计单位量纲判断,不受 scale 干扰。

    P0-1: scale_y 不提供时退化成等于 scale(等同修复前)。提供时 x/width 用 scale、
    y/height 用 scale_y 分开换算——此前统一用一个 scale(按截图宽度/设计稿宽度算),
    如果截图跟设计稿画板宽高比不一致(手动截图很常见),Y轴坐标会系统性跑偏。

    M3: 同时透传 ORB 特征描述子（来自 ocr_cv.detect_visual_blocks 产出的 _orb_descriptor 字段）
    P1-B: 同时透传 pHash（来自 ocr_cv.detect_visual_blocks 产出的 _phash 字段）
    """
    scale_y = scale_y if scale_y is not None else scale
    result: list[FlatNode] = []
    # 将实际截图框选区域换算到设计单位坐标
    norm_region = None
    if region and scale:
        norm_region = {
            "x": region.get("x", 0) / scale,
            "y": region.get("y", 0) / scale_y,
            "width": region.get("width", 0) / scale,
            "height": region.get("height", 0) / scale_y,
        }

    for i, el in enumerate(elements):
        rect = el.get("rect") or {}
        x, y = rect.get("x", 0) / scale, rect.get("y", 0) / scale_y
        w, h = rect.get("width", 0) / scale, rect.get("height", 0) / scale_y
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

        # M3/P1-B: 透传 ORB 描述子 + pHash
        orb_desc = el.get("_orb_descriptor")
        phash = el.get("_phash")

        result.append(FlatNode(
            node_id=str(el.get("index", i)), name=el.get("name", ""), text=text,
            x=x, y=y, width=w, height=h,
            font_size=font_size, color=color, is_text=bool(text), raw=el,
            orb_descriptor=orb_desc, phash=phash,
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

    P1-B: 同一块裁剪区域顺带提取 pHash，写入 node.phash，跟 ORB 并列供匹配用。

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
        node.phash = ocr_cv.extract_region_phash(reference_image, ix, iy, iw, ih)


def _phash_distance(hash_a: list, hash_b: list) -> float:
    """P1-B: pHash 汉明距离，归一化到 [0,1]（0=完全相同，1=完全不同）。调用方需保证两侧都不为 None。"""
    try:
        a = np.array(hash_a, dtype=bool)
        b = np.array(hash_b, dtype=bool)
        if a.shape != b.shape or a.size == 0:
            return 0.5
        return float(np.count_nonzero(a != b)) / a.size
    except Exception:
        return 0.5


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
    M2 + M3 + P1-B: 匈牙利算法全局最优配对非文字元素。
    代价矩阵 = (1 - 已命中特征权重之和) * 归一化位置+尺寸距离 + Σ(特征权重 * 特征距离)
    特征包括 ORB 余弦距离、pHash 汉明距离，只在两侧都有对应描述子时才混入。
    超阈值位置或宽高比不一致（P0-2）设为大惩罚（1e6），令匈牙利算法不选择它。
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

            # P0-2: 宽高比一致性硬约束。位置+尺寸欧氏距离在阈值内不代表形状对得上——
            # 比如一个正方形图标被 Canny 识别成横跨多个图标的长条色块，中心点可能仍在
            # 阈值内，但宽高比天差地别。这里不管距离多近，宽高比偏差超标直接拒绝配对。
            d_ratio = dn.width / dn.height if dn.height else 0
            a_ratio = an.width / an.height if an.height else 0
            if d_ratio and a_ratio:
                mismatch = max(d_ratio / a_ratio, a_ratio / d_ratio)
                if mismatch > _MAX_ASPECT_MISMATCH:
                    continue  # 形状差异过大，保持 INF，不参与匹配

            # 归一化到 [0, 1]
            norm_dist = min(dist / (threshold + 1e-9), 1.0)
            # M3/P1-B: 只有两侧都有真实描述子时才混入对应特征距离；任一侧缺失就跳过那一路
            # 信号，避免用中性值稀释本该 100% 权重的真实信号（修复此前的死权重问题）。
            # ORB 和 pHash 是两路独立、互补的视觉相似度信号，都命中时一起加权，只命中一路
            # 时单独按各自权重混入，未参与的特征不占权重（不会摊薄剩下信号的比重）。
            extra_cost, extra_weight = 0.0, 0.0
            if dn.orb_descriptor is not None and an.orb_descriptor is not None:
                extra_cost += _ORB_FEATURE_WEIGHT * _orb_cosine_distance(dn.orb_descriptor, an.orb_descriptor)
                extra_weight += _ORB_FEATURE_WEIGHT
            if dn.phash is not None and an.phash is not None:
                extra_cost += _PHASH_FEATURE_WEIGHT * _phash_distance(dn.phash, an.phash)
                extra_weight += _PHASH_FEATURE_WEIGHT
            cost = (1.0 - extra_weight) * norm_dist + extra_cost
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


def match_targeted(
    design_nodes: list[FlatNode],
    actual_img: Optional[np.ndarray],
    scale: float,
    scale_y: float,
    design_region: Optional[dict],
    actual_region: Optional[dict],
    ecc_dx: float = 0.0,
    ecc_dy: float = 0.0,
) -> tuple[list[MatchedPair], list[FlatNode]]:
    """
    P0-4：定向搜索——在跑现有的全局 Canny+匈牙利流程之前，先对每个非文字设计节点用它
    已知的位置/尺寸/颜色/形状(Figma type)信息，只在截图对应位置附近开窗口找目标
    (见 ocr_cv.detect_shape_in_window)。命中的直接产出高置信度配对；没命中的留给调用方
    (engine.run_comparison)传入原有的 match() 走 Hungarian/贪心兜底。

    这一步只依赖设计节点自身信息和实际截图像素，本身不消费 actual_nodes(Canny识别出的
    全局候选池)——调用方(engine.run_comparison)需要在拿到命中结果后，用
    remove_overlapping_actual 把跟命中区域重叠的残留候选从 actual_nodes 里摘掉，否则
    这些候选会在后续 match() 里被错配给别的设计节点，或者变成重复/误导性的
    extra_content 提示（"截图里多余的内容"），而这块区域其实已经被正确匹配了。

    ecc_dx/ecc_dy: P2-A ECC 全局配准求出的残余平移偏差(actual截图原生像素单位)，未开启
    /未收敛时恒为0，行为不变。加到搜索窗口中心，让定向搜索瞄准的位置更准。

    只在视觉模式且有实际截图时才有意义，DOM 模式或截图缺失时直接跳过(全部走原有流程)。
    """
    if actual_img is None:
        return [], design_nodes

    dox = design_region.get("x", 0) if design_region else 0
    doy = design_region.get("y", 0) if design_region else 0
    aox = (actual_region.get("x", 0) if actual_region else 0) + ecc_dx
    aoy = (actual_region.get("y", 0) if actual_region else 0) + ecc_dy
    img_h, img_w = actual_img.shape[:2]

    targeted_pairs: list[MatchedPair] = []
    remaining: list[FlatNode] = []

    for dn in design_nodes:
        shape_hint = (dn.raw or {}).get("type", "")
        # 没有颜色先验、又不是能靠形状先验(ELLIPSE用Hough)搜索的节点，定向搜索没有信号可用，
        # 直接留给原有流程
        if dn.is_text or dn.is_hairline or (dn.color is None and shape_hint != "ELLIPSE"):
            remaining.append(dn)
            continue

        cx = (dn.x + dn.width / 2 + dox) * scale + aox
        cy = (dn.y + dn.height / 2 + doy) * scale_y + aoy
        w_px = dn.width * scale
        h_px = dn.height * scale_y
        expected_bgr = (dn.color[2], dn.color[1], dn.color[0]) if dn.color else None

        hit = ocr_cv.detect_shape_in_window(actual_img, cx, cy, w_px, h_px, expected_bgr, shape_hint)
        if hit is None:
            remaining.append(dn)
            continue

        hx0, hy0 = max(0, int(hit["x"])), max(0, int(hit["y"]))
        hx1 = min(img_w, int(hit["x"] + hit["width"]))
        hy1 = min(img_h, int(hit["y"] + hit["height"]))
        mean_color_rgb = None
        if hx1 > hx0 and hy1 > hy0:
            patch = actual_img[hy0:hy1, hx0:hx1].reshape(-1, 3)
            b, g, r = patch.mean(axis=0)
            mean_color_rgb = (int(round(r)), int(round(g)), int(round(b)))

        orb_desc = ocr_cv.extract_region_descriptor(actual_img, hit["x"], hit["y"], hit["width"], hit["height"])

        an = FlatNode(
            node_id=f"targeted:{dn.node_id}", name=dn.name, text="",
            x=(hit["x"] - aox) / scale, y=(hit["y"] - aoy) / scale_y,
            width=hit["width"] / scale, height=hit["height"] / scale_y,
            color=mean_color_rgb, is_text=False, orb_descriptor=orb_desc,
        )
        targeted_pairs.append(MatchedPair(dn, an, "targeted_search"))

    return targeted_pairs, remaining


def _iou(a: FlatNode, b: FlatNode) -> float:
    """两个矩形的交并比(IoU)，坐标同量纲(设计单位)时直接可比"""
    ax0, ay0, ax1, ay1 = a.x, a.y, a.x + a.width, a.y + a.height
    bx0, by0, bx1, by1 = b.x, b.y, b.x + b.width, b.y + b.height
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax1, bx1), min(ay1, by1)
    iw, ih = max(0.0, ix1 - ix0), max(0.0, iy1 - iy0)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    union = a.width * a.height + b.width * b.height - inter
    return inter / union if union > 0 else 0.0


# P0-4 补丁：定向搜索命中区域跟残留 Canny 候选的重叠阈值，超过就认为是同一块区域
_TARGETED_OVERLAP_IOU_THRESHOLD = 0.3


def remove_overlapping_actual(actual_nodes: list[FlatNode], hit_nodes: list[FlatNode]) -> list[FlatNode]:
    """
    P0-4 补丁：match_targeted 直接在像素上找命中，不会消费 actual_nodes(Canny识别出的
    全局候选池)。如果不处理，池子里跟命中区域高度重叠的残留候选，要么在后续 match() 的
    匈牙利算法里被错配给附近其他还没解决的设计节点(新的误配来源)，要么变成一条重复/
    误导性的 extra_content 提示(明明已经被定向搜索正确匹配了，又被报成"截图里多余的
    内容")。这里按 IoU 阈值把这些残留候选摘掉，保持"一块实际区域只被消费一次"的语义，
    不影响 remaining_actual 驱动的反向比对(P0: 截图里设计稿没有的多余内容)本身。
    """
    if not hit_nodes:
        return actual_nodes
    return [
        a for a in actual_nodes
        if all(_iou(a, hit) < _TARGETED_OVERLAP_IOU_THRESHOLD for hit in hit_nodes)
    ]


def match(design_nodes: list[FlatNode], actual_nodes: list[FlatNode], frame_diagonal: float) -> tuple[list[MatchedPair], list[FlatNode]]:
    """
    核心匹配入口：文本全局最优（匈牙利）/贪心 -> 非文字全局最优（匈牙利）/贪心
    返回 (pairs, remaining_actual)：pairs 是每个设计节点对应的匹配结果（可能是 None），
    remaining_actual 是两轮匹配完之后剩下的、没有被任何设计节点消费的实际元素——这些是
    "设计稿里没有、截图里凭空多出来的内容"，此前一直在函数末尾被直接丢弃，导致算法只能
    检测"设计元素有没有被正确还原"，检测不出"实际界面多渲染了设计稿里没有的东西"这类问题
    （比如整块 UI 被换成另一种交互形态）。调用方(engine.run_comparison)现在会用它产出
    extra_content 测试点。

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
    return pairs, remaining_actual
