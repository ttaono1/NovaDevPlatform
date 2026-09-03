"""
比对引擎主入口：把 matcher(配对) + scorer(打分) 串起来,产出 UIComparisonPoint 记录列表。

注：间距(spacing)测试点在基线版本里先不做——展平后丢失了兄弟节点关系,要在 matcher
里额外维护父子/兄弟结构才能算相邻间距,这属于"匹配算法精调"范畴,按用户要求放到后续
单独打磨,不在一期/二期基线里实现。
"""
import logging
from typing import Any, Optional

from app.services.ui_comparison import matcher, registration, scorer

logger = logging.getLogger(__name__)

# P0: 反向比对——remaining_actual 里非文字元素面积小于这个阈值的当噪音碎片跳过,
# 跟 matcher._MIN_VISUAL_NODE_AREA 保持同一口径,避免大量识别噪音被当成"多余内容"报出来
_EXTRA_CONTENT_MIN_AREA = 150

# P3: hairline(分隔线/描边)元素宽度趋近于0,裁不出可比较的图像块,沿细的那个维度各加这么多
# 设计单位的 padding,裁出一条能算边缘强度的窄条
_HAIRLINE_PAD = 6


def _crop_region(img: Any, x: float, y: float, w: float, h: float) -> Optional[Any]:
    """按像素坐标裁剪图像区域,坐标越界会被 clamp 到图像范围内,裁剪结果为空则返回 None"""
    img_h, img_w = img.shape[:2]
    x0, y0 = max(0, int(x)), max(0, int(y))
    x1, y1 = min(img_w, int(x + w)), min(img_h, int(y + h))
    if x1 <= x0 or y1 <= y0:
        return None
    return img[y0:y1, x0:x1]


def run_comparison(
    design_layer_tree: dict,
    design_frame_origin: tuple[float, float],
    design_frame_size: tuple[float, float],
    actual_elements: list[dict],
    rules: dict,
    scale: float = 1.0,
    scale_y: Optional[float] = None,
    design_region: Optional[dict] = None,
    actual_region: Optional[dict] = None,
    is_visual_mode: bool = False,
    design_reference_image_path: Optional[str] = None,
    design_image_scale: float = 1.0,
    actual_screenshot_path: Optional[str] = None,
) -> dict[str, Any]:
    """
    design_layer_tree: UIDesignFrame.layer_tree(单个Frame根节点,含children)
    design_frame_origin: Frame 自身 absoluteBoundingBox 的 (x, y),用来把子节点坐标转成相对坐标
    actual_elements: DOM快照的 elements 列表 或 OCR/CV 识别结果(统一形状,见 matcher.flatten_actual_elements)
    is_visual_mode: True=模式B(视觉比对),font_size 类测试点会标记 is_estimated=True
    scale/scale_y: P0-1 修复——实际截图坐标换算回设计单位时,x/y 分开算。此前只有一个 scale
        (按截图宽度/设计稿宽度算),Y轴换算复用同一个比例,如果截图跟设计稿画板宽高比不一致
        (手动截图很常见),Y轴坐标会系统性跑偏。scale_y 不提供时退化成等于 scale,行为等同修复前。
    design_reference_image_path/design_image_scale: 视觉模式下设计稿参考图路径 + 图像像素/
        设计单位的换算比例,用于给非文字设计节点提取真实 ORB 描述子(修复 M3 死代码问题,
        见 matcher.attach_design_orb_descriptors)。不提供时该步骤跳过,行为等同修复前。
    actual_screenshot_path: 视觉模式下实际截图路径,与 design_reference_image_path 配合,
        对匹配上的非文字节点做局部像素级相似度比对(见 scorer.score_visual_content)。
        修复的问题：position/size/color(均值) 这几个维度检测不出"同尺寸同位置但内容完全
        不同"的情况(比如图标换了图案但恰好大小、位置、平均色都接近),导致这类差异被算法
        判定为 passed。不提供该路径时该维度跳过。

    聚合判定策略（S1/S2优化）：
    - 未匹配的设计节点产出 warning（而非直接 failed），
      若未匹配比例超过 rules['unmatched_fail_ratio'] 则额外追加一个整体 failed 测试点。
    - 最终整体判定时，若失败测试点占比 <= rules['overall_fail_ratio_threshold']，
      则把 overall_verdict 从 failed 降为 warning，避免少量小元素误差拖垮整个页面。
    """
    ox, oy = design_frame_origin
    fw, fh = design_frame_size
    frame_diagonal = (fw ** 2 + fh ** 2) ** 0.5 or 1.0
    # P0-1: 不提供 scale_y 时退化成等于 scale，行为等同修复前（DOM 模式/旧调用方不受影响）
    scale_y = scale_y if scale_y is not None else scale

    # P1: 状态栏(时间/电量/信号)是模拟器/设备自己画的,不是被测 App 内容,不该计入比对——
    # 只在视觉模式且用户没有手动框选局部区域时启用这个启发式(框选了说明用户自己已经限定了
    # 比对范围,不需要再猜)。design 侧的判断逻辑在 flatten_design_tree 内部(需要看树结构里
    # "顶层子节点"这个信息);actual 侧没有树结构,直接按同样的高度比例在展平结果里过滤。
    apply_status_bar_filter = is_visual_mode and not design_region and not actual_region
    # 整页背景/蒙层跳过那条(见 flatten_design_tree 文档)也用同一个"没有手动框选区域"的
    # 判断门槛——用户手动框选局部区域时，"是不是接近整页"这个概念本身就不成立了，
    # 沿用跟状态栏过滤一样的开关，不需要再单独判断一次。
    design_nodes = matcher.flatten_design_tree(
        design_layer_tree, offset_x=ox, offset_y=oy, region=design_region,
        frame_height=fh if apply_status_bar_filter else None,
        frame_width=fw if apply_status_bar_filter else None,
    )
    actual_nodes = matcher.flatten_actual_elements(actual_elements, region=actual_region, scale=scale, scale_y=scale_y)
    if apply_status_bar_filter:
        actual_nodes = [a for a in actual_nodes if a.y >= fh * matcher.STATUS_BAR_HEIGHT_RATIO]

    ref_img = None
    actual_img = None
    if is_visual_mode and design_reference_image_path:
        try:
            import cv2
            ref_img = cv2.imread(design_reference_image_path)
            if ref_img is not None:
                matcher.attach_design_orb_descriptors(design_nodes, ref_img, design_image_scale, design_region)
        except Exception:
            logger.exception("设计侧 ORB 描述子提取失败，跳过特征加权，退化为纯位置/尺寸匹配")
            ref_img = None

    if is_visual_mode and actual_screenshot_path:
        try:
            import cv2
            actual_img = cv2.imread(actual_screenshot_path)
        except Exception:
            logger.exception("视觉内容比对：读取实际截图失败，跳过该维度")
            actual_img = None

    # P2-A: ECC 全局配准，求 P0-1 独立 x/y scale 之上残余的子像素平移偏差。收敛质量不够
    # (相关系数低于阈值/报错)时 registration.compute_ecc_offset 会返回 (0,0)，等同没做
    # 这一步，不影响 P0-1 已经算好的结果。
    ecc_dx, ecc_dy = 0.0, 0.0
    if is_visual_mode and ref_img is not None and actual_img is not None:
        ecc_dx, ecc_dy = registration.compute_ecc_offset(ref_img, actual_img, scale, scale_y, design_image_scale)

    # P0-4: 定向搜索先行——利用设计节点已知的位置/尺寸/颜色/形状信息，在截图对应位置附近
    # 开窗口直接找目标，命中的节点不再参与后面的全局 Canny+匈牙利匹配(那套流程对紧挨着的
    # 小图标容易合并识别错误，见 matcher.match_targeted 的说明)。没命中的节点原样交给
    # 下面的 matcher.match() 走原有流程兜底，行为不变。
    pairs: list = []
    if is_visual_mode and actual_img is not None:
        targeted_pairs, design_nodes = matcher.match_targeted(
            design_nodes, actual_img, scale, scale_y, design_region, actual_region,
            ecc_dx=ecc_dx, ecc_dy=ecc_dy,
        )
        pairs.extend(targeted_pairs)
        # P0-4 补丁：定向搜索命中的区域没有消费 actual_nodes(Canny候选池)，这里把跟命中
        # 区域重叠的残留候选摘掉，避免后面 fallback 匹配把它错配给别的设计节点，或者让
        # remaining_actual 里出现重复/误导性的 extra_content 提示(见 matcher.remove_overlapping_actual)
        hit_nodes = [p.actual for p in targeted_pairs if p.actual is not None]
        if hit_nodes:
            actual_nodes = matcher.remove_overlapping_actual(actual_nodes, hit_nodes)

    fallback_pairs, remaining_actual = matcher.match(design_nodes, actual_nodes, frame_diagonal)
    pairs.extend(fallback_pairs)

    # ── 读取聚合策略阈值 ──────────────────────────────────────────────────
    unmatched_fail_ratio = rules.get(
        "unmatched_fail_ratio",
        scorer.DEFAULT_PROFILES["standard"]["unmatched_fail_ratio"],
    )
    overall_fail_ratio_threshold = rules.get(
        "overall_fail_ratio_threshold",
        scorer.DEFAULT_PROFILES["standard"]["overall_fail_ratio_threshold"],
    )
    overall_pass_ratio_threshold = rules.get(
        "overall_pass_ratio_threshold",
        scorer.DEFAULT_PROFILES["standard"]["overall_pass_ratio_threshold"],
    )

    # ── 逐对打分 ─────────────────────────────────────────────────────────
    points: list[dict] = []
    unmatched_count = 0

    for pair in pairs:
        d = pair.design
        d_node_id = d.node_id[:95] if d.node_id else None
        d_name = d.name[:190] if d.name else None

        if pair.actual is None:
            unmatched_count += 1
            # S1: 未匹配节点产出 warning 而非 failed，减少假阳性
            points.append({
                "design_layer_id": d_node_id,
                "design_layer_name": d_name,
                "point_type": "text" if d.is_text else "position",
                "expected_value": {"text": d.text} if d.is_text else {"x": d.x, "y": d.y, "width": d.width, "height": d.height},
                "actual_value": None,
                "diff_value": None,
                "is_estimated": False,
                "verdict": "warning",  # 改为 warning，避免装饰性图层无法识别就判 failed
            })
            continue

        a = pair.actual

        # 设计稿/截图的框选偏移量,视觉内容比对(Fix B)和 P3 hairline 存在性检测都要用同一套
        # 坐标换算,提到前面算一次,避免重复。P2-A: actual 侧叠加 ECC 求出的残余平移偏差
        # (未收敛/未开启视觉模式时 ecc_dx/ecc_dy 恒为0，行为不变)。
        dox = design_region.get("x", 0) if design_region else 0
        doy = design_region.get("y", 0) if design_region else 0
        aox = (actual_region.get("x", 0) if actual_region else 0) + ecc_dx
        aoy = (actual_region.get("y", 0) if actual_region else 0) + ecc_dy

        # 用包围盒中心点比对位置,而不是左上角——OCR/CV识别出的包围盒跟Figma精确包围盒
        # 大小上难免有些出入(比如OCR框比设计稿文字框更紧凑),左上角坐标对这种"框大小不同
        # 但视觉位置其实对齐"的情况很敏感,中心点更稳健,能过滤掉这类无意义的噪音。
        d_center = (d.x + d.width / 2, d.y + d.height / 2)
        a_center = (a.x + a.width / 2, a.y + a.height / 2)
        pos_diff, pos_verdict = scorer.score_position(
            d_center, a_center, rules, is_visual=is_visual_mode, expected_wh=(d.width, d.height),
        )
        points.append({
            "design_layer_id": d_node_id, "design_layer_name": d_name, "point_type": "position",
            "expected_value": {"x": d.x, "y": d.y},
            # P2: 补上 actual 侧宽高,overlay_image 画标注框时能贴合实际识别到的元素轮廓,
            # 不用再退化成固定的 40x20 默认框。
            "actual_value": {"x": a.x, "y": a.y, "width": a.width, "height": a.height},
            "diff_value": pos_diff, "is_estimated": False, "verdict": pos_verdict,
        })

        if d.is_hairline:
            # P3: hairline(分隔线/描边,比如输入框旁的竖线分隔符)宽度趋近于0,套用常规的
            # size/color 数值比分没有意义——不存在有意义的"尺寸差"。改成局部"存在性"检测:
            # 沿细的那个维度加 padding 裁出一条窄带,比较设计稿/截图对应位置的边缘强度量级,
            # 而不是精确数值比对。跳过下面的 size/visual_content/text/font_size/color——
            # hairline 节点不是文字,也没有有意义的 font_size,直接用 continue 收尾这一对。
            if ref_img is not None and actual_img is not None:
                if d.width < d.height:
                    hx, hy, hw, hh = d.x - _HAIRLINE_PAD, d.y, d.width + 2 * _HAIRLINE_PAD, d.height
                else:
                    hx, hy, hw, hh = d.x, d.y - _HAIRLINE_PAD, d.width, d.height + 2 * _HAIRLINE_PAD
                d_crop = _crop_region(
                    ref_img,
                    (hx + dox) * design_image_scale, (hy + doy) * design_image_scale,
                    hw * design_image_scale, hh * design_image_scale,
                )
                a_crop = _crop_region(
                    actual_img,
                    hx * scale + aox, hy * scale + aoy,
                    hw * scale, hh * scale,
                )
                if d_crop is not None and a_crop is not None:
                    dp_diff, dp_verdict = scorer.score_divider_presence(d_crop, a_crop, rules)
                    points.append({
                        "design_layer_id": d_node_id, "design_layer_name": d_name, "point_type": "divider_presence",
                        "expected_value": None, "actual_value": None,
                        "diff_value": dp_diff, "is_estimated": False, "verdict": dp_verdict,
                    })
            continue

        size_diff, size_verdict = scorer.score_size((d.width, d.height), (a.width, a.height), rules, is_visual=is_visual_mode)
        points.append({
            "design_layer_id": d_node_id, "design_layer_name": d_name, "point_type": "size",
            "expected_value": {"width": d.width, "height": d.height}, "actual_value": {"width": a.width, "height": a.height},
            "diff_value": size_diff, "is_estimated": False, "verdict": size_verdict,
        })

        # 视觉内容比对：只对非文字节点做，文字内容已经由 OCR 文本比对(score_text)覆盖，
        # 像素比对反而会因为字体渲染的抗锯齿差异引入新的噪音。
        if not d.is_text and ref_img is not None and actual_img is not None:
            d_crop = _crop_region(
                ref_img,
                (d.x + dox) * design_image_scale, (d.y + doy) * design_image_scale,
                d.width * design_image_scale, d.height * design_image_scale,
            )
            a_crop = _crop_region(
                actual_img,
                a.x * scale + aox, a.y * scale + aoy,
                a.width * scale, a.height * scale,
            )
            if d_crop is not None and a_crop is not None:
                vc_diff, vc_verdict = scorer.score_visual_content(d_crop, a_crop, rules)
                points.append({
                    "design_layer_id": d_node_id, "design_layer_name": d_name, "point_type": "visual_content",
                    "expected_value": None, "actual_value": None,
                    "diff_value": vc_diff, "is_estimated": False, "verdict": vc_verdict,
                })

        if d.is_text:
            text_diff, text_verdict = scorer.score_text(d.text, a.text, rules)
            points.append({
                "design_layer_id": d_node_id, "design_layer_name": d_name, "point_type": "text",
                "expected_value": {"text": d.text}, "actual_value": {"text": a.text},
                "diff_value": text_diff, "is_estimated": False, "verdict": text_verdict,
            })

        if d.font_size is not None and a.font_size is not None:
            fs_diff, fs_verdict = scorer.score_font_size(d.font_size, a.font_size, rules, is_visual=is_visual_mode)
            points.append({
                "design_layer_id": d_node_id, "design_layer_name": d_name, "point_type": "font_size",
                "expected_value": {"font_size": d.font_size}, "actual_value": {"font_size": a.font_size},
                "diff_value": fs_diff, "is_estimated": is_visual_mode, "verdict": fs_verdict,
            })

        if d.color is not None and a.color is not None:
            color_diff, color_verdict = scorer.score_color(
                d.color, a.color, rules, is_visual=is_visual_mode, is_text=d.is_text,
            )
            points.append({
                "design_layer_id": d_node_id, "design_layer_name": d_name, "point_type": "color",
                "expected_value": {"rgb": list(d.color)}, "actual_value": {"rgb": list(a.color)},
                "diff_value": color_diff, "is_estimated": is_visual_mode, "verdict": color_verdict,
            })

    # ── P0: 反向比对——截图里设计稿没有的多余内容 ──────────────────────────
    # remaining_actual 是两轮匹配完之后剩下的、没被任何设计节点消费的实际元素。此前这批
    # 数据在 matcher.match() 里直接被丢弃，导致算法只能回答"设计元素有没有被正确还原"，
    # 回答不了"截图里是不是多渲染了设计稿没有的东西"——比如一整块 UI 被换成另一种交互
    # 形态（密码登录换成验证码登录）这类差异，设计侧对应节点顶多变成 unmatched→warning，
    # 截图侧多出来的内容完全没有痕迹。这里过滤掉噪音碎片（非文字面积太小/文字太短）后，
    # 对剩下"足够显著"的元素产出 extra_content 提示。verdict 先给 warning（不跟其它维度
    # 一样支持升级 failed）——这是全新的检测维度，先温和一点，观察一段时间再考虑要不要
    # 让严格模式下也能把它算进失败率。
    for a in remaining_actual:
        if a.is_text:
            if len((a.text or "").strip()) < 2:
                continue
        elif a.width * a.height < _EXTRA_CONTENT_MIN_AREA:
            continue
        points.append({
            "design_layer_id": None,
            "design_layer_name": f"__extra__:{(a.text or a.name or 'element')[:50]}",
            "point_type": "extra_content",
            "expected_value": None,
            "actual_value": {"x": a.x, "y": a.y, "width": a.width, "height": a.height, "text": a.text},
            "diff_value": None,
            "is_estimated": is_visual_mode,
            "verdict": "warning",
        })

    # ── S1: 未匹配比例过高时追加整体 failed 测试点 ───────────────────────
    total_design = len(pairs)
    if total_design > 0 and (unmatched_count / total_design) > unmatched_fail_ratio:
        points.append({
            "design_layer_id": None,
            "design_layer_name": "__unmatched_ratio__",
            "point_type": "unmatched_ratio",
            "expected_value": {"unmatched_fail_ratio": unmatched_fail_ratio},
            "actual_value": {"unmatched_ratio": round(unmatched_count / total_design, 3)},
            "diff_value": round(unmatched_count / total_design, 3),
            "is_estimated": False,
            "verdict": "failed",
        })

    # ── S2: 整体判定——失败率阈值化，避免少量误差拖垮整个页面 ─────────────
    # 审计缺口补充：原逻辑只看 failed 占比，一个 passed=0、warning 占绝大多数（比如
    # 全页几乎没有一处对得上，但大部分差异都还没大到 fail 阈值）的页面，failed 占比
    # 天然很小，会被误判成"轻微差异"。现在额外要求 passed 占比达到
    # overall_pass_ratio_threshold 才允许降级为 warning——两个条件必须同时满足，
    # 真正做到"大部分通过、只有少数失败"才软化，而不是单看失败点这一个维度。
    verdicts = [p["verdict"] for p in points]
    total_pts = len(verdicts)
    passed_count = sum(1 for v in verdicts if v == "passed")
    failed_count = sum(1 for v in verdicts if v == "failed")
    warning_count = sum(1 for v in verdicts if v == "warning")

    if total_pts == 0:
        overall = "passed"
    elif failed_count == 0:
        overall = "warning" if warning_count > 0 else "passed"
    else:
        fail_ratio = failed_count / total_pts
        pass_ratio = passed_count / total_pts
        if fail_ratio <= overall_fail_ratio_threshold and pass_ratio >= overall_pass_ratio_threshold:
            # 失败点占比在阈值内，且通过点占比也达标，整体从 failed 降为 warning
            overall = "warning"
        else:
            overall = "failed"

    summary = {
        "total": total_pts,
        "passed": sum(1 for v in verdicts if v == "passed"),
        "warning": warning_count,
        "failed": failed_count,
        "unmatched_design_nodes": unmatched_count,
        "unmatched_ratio": round(unmatched_count / total_design, 3) if total_design > 0 else 0.0,
        "fail_ratio": round(fail_ratio if total_pts > 0 and failed_count > 0 else 0.0, 3),
    }

    return {"points": points, "overall_verdict": overall, "summary": summary}
