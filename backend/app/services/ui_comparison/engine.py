"""
比对引擎主入口：把 matcher(配对) + scorer(打分) 串起来,产出 UIComparisonPoint 记录列表。

注：间距(spacing)测试点在基线版本里先不做——展平后丢失了兄弟节点关系,要在 matcher
里额外维护父子/兄弟结构才能算相邻间距,这属于"匹配算法精调"范畴,按用户要求放到后续
单独打磨,不在一期/二期基线里实现。
"""
import logging
from typing import Any, Optional

from app.services.ui_comparison import matcher, scorer

logger = logging.getLogger(__name__)


def run_comparison(
    design_layer_tree: dict,
    design_frame_origin: tuple[float, float],
    design_frame_size: tuple[float, float],
    actual_elements: list[dict],
    rules: dict,
    scale: float = 1.0,
    design_region: Optional[dict] = None,
    actual_region: Optional[dict] = None,
    is_visual_mode: bool = False,
    design_reference_image_path: Optional[str] = None,
    design_image_scale: float = 1.0,
) -> dict[str, Any]:
    """
    design_layer_tree: UIDesignFrame.layer_tree(单个Frame根节点,含children)
    design_frame_origin: Frame 自身 absoluteBoundingBox 的 (x, y),用来把子节点坐标转成相对坐标
    actual_elements: DOM快照的 elements 列表 或 OCR/CV 识别结果(统一形状,见 matcher.flatten_actual_elements)
    is_visual_mode: True=模式B(视觉比对),font_size 类测试点会标记 is_estimated=True
    design_reference_image_path/design_image_scale: 视觉模式下设计稿参考图路径 + 图像像素/
        设计单位的换算比例,用于给非文字设计节点提取真实 ORB 描述子(修复 M3 死代码问题,
        见 matcher.attach_design_orb_descriptors)。不提供时该步骤跳过,行为等同修复前。

    聚合判定策略（S1/S2优化）：
    - 未匹配的设计节点产出 warning（而非直接 failed），
      若未匹配比例超过 rules['unmatched_fail_ratio'] 则额外追加一个整体 failed 测试点。
    - 最终整体判定时，若失败测试点占比 <= rules['overall_fail_ratio_threshold']，
      则把 overall_verdict 从 failed 降为 warning，避免少量小元素误差拖垮整个页面。
    """
    ox, oy = design_frame_origin
    fw, fh = design_frame_size
    frame_diagonal = (fw ** 2 + fh ** 2) ** 0.5 or 1.0

    design_nodes = matcher.flatten_design_tree(design_layer_tree, offset_x=ox, offset_y=oy, region=design_region)
    actual_nodes = matcher.flatten_actual_elements(actual_elements, region=actual_region, scale=scale)

    if is_visual_mode and design_reference_image_path:
        try:
            import cv2
            ref_img = cv2.imread(design_reference_image_path)
            if ref_img is not None:
                matcher.attach_design_orb_descriptors(design_nodes, ref_img, design_image_scale, design_region)
        except Exception:
            logger.exception("设计侧 ORB 描述子提取失败，跳过特征加权，退化为纯位置/尺寸匹配")

    pairs = matcher.match(design_nodes, actual_nodes, frame_diagonal)

    # ── 读取聚合策略阈值 ──────────────────────────────────────────────────
    unmatched_fail_ratio = rules.get(
        "unmatched_fail_ratio",
        scorer.DEFAULT_PROFILES["standard"]["unmatched_fail_ratio"],
    )
    overall_fail_ratio_threshold = rules.get(
        "overall_fail_ratio_threshold",
        scorer.DEFAULT_PROFILES["standard"]["overall_fail_ratio_threshold"],
    )

    # ── 逐对打分 ─────────────────────────────────────────────────────────
    points: list[dict] = []
    unmatched_count = 0

    for pair in pairs:
        d = pair.design
        if pair.actual is None:
            unmatched_count += 1
            # S1: 未匹配节点产出 warning 而非 failed，减少假阳性
            points.append({
                "design_layer_id": d.node_id,
                "design_layer_name": d.name,
                "point_type": "text" if d.is_text else "position",
                "expected_value": {"text": d.text} if d.is_text else {"x": d.x, "y": d.y, "width": d.width, "height": d.height},
                "actual_value": None,
                "diff_value": None,
                "is_estimated": False,
                "verdict": "warning",  # 改为 warning，避免装饰性图层无法识别就判 failed
            })
            continue

        a = pair.actual

        # 用包围盒中心点比对位置,而不是左上角——OCR/CV识别出的包围盒跟Figma精确包围盒
        # 大小上难免有些出入(比如OCR框比设计稿文字框更紧凑),左上角坐标对这种"框大小不同
        # 但视觉位置其实对齐"的情况很敏感,中心点更稳健,能过滤掉这类无意义的噪音。
        d_center = (d.x + d.width / 2, d.y + d.height / 2)
        a_center = (a.x + a.width / 2, a.y + a.height / 2)
        pos_diff, pos_verdict = scorer.score_position(d_center, a_center, rules, is_visual=is_visual_mode)
        points.append({
            "design_layer_id": d.node_id, "design_layer_name": d.name, "point_type": "position",
            "expected_value": {"x": d.x, "y": d.y}, "actual_value": {"x": a.x, "y": a.y},
            "diff_value": pos_diff, "is_estimated": False, "verdict": pos_verdict,
        })

        size_diff, size_verdict = scorer.score_size((d.width, d.height), (a.width, a.height), rules, is_visual=is_visual_mode)
        points.append({
            "design_layer_id": d.node_id, "design_layer_name": d.name, "point_type": "size",
            "expected_value": {"width": d.width, "height": d.height}, "actual_value": {"width": a.width, "height": a.height},
            "diff_value": size_diff, "is_estimated": False, "verdict": size_verdict,
        })

        if d.is_text:
            text_diff, text_verdict = scorer.score_text(d.text, a.text, rules)
            points.append({
                "design_layer_id": d.node_id, "design_layer_name": d.name, "point_type": "text",
                "expected_value": {"text": d.text}, "actual_value": {"text": a.text},
                "diff_value": text_diff, "is_estimated": False, "verdict": text_verdict,
            })

        if d.font_size is not None and a.font_size is not None:
            fs_diff, fs_verdict = scorer.score_font_size(d.font_size, a.font_size, rules, is_visual=is_visual_mode)
            points.append({
                "design_layer_id": d.node_id, "design_layer_name": d.name, "point_type": "font_size",
                "expected_value": {"font_size": d.font_size}, "actual_value": {"font_size": a.font_size},
                "diff_value": fs_diff, "is_estimated": is_visual_mode, "verdict": fs_verdict,
            })

        if d.color is not None and a.color is not None:
            color_diff, color_verdict = scorer.score_color(d.color, a.color, rules, is_visual=is_visual_mode)
            points.append({
                "design_layer_id": d.node_id, "design_layer_name": d.name, "point_type": "color",
                "expected_value": {"rgb": list(d.color)}, "actual_value": {"rgb": list(a.color)},
                "diff_value": color_diff, "is_estimated": is_visual_mode, "verdict": color_verdict,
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
    verdicts = [p["verdict"] for p in points]
    total_pts = len(verdicts)
    failed_count = sum(1 for v in verdicts if v == "failed")
    warning_count = sum(1 for v in verdicts if v == "warning")

    if total_pts == 0:
        overall = "passed"
    elif failed_count == 0:
        overall = "warning" if warning_count > 0 else "passed"
    else:
        fail_ratio = failed_count / total_pts
        if fail_ratio <= overall_fail_ratio_threshold:
            # 失败点占比在阈值内，整体从 failed 降为 warning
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
