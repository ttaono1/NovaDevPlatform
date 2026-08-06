"""
只读基准脚本：复刻 app/api/v1/ui_comparison.py::_run_comparison_task_direct 的读取+计算逻辑，
但不写库，纯粹重新跑一遍比对引擎，把结果 dump 成 JSON，供改动前后对比用。

用法：
    python scripts/benchmark_ui_comparison.py --execution-name "1.5-获取验证码成功 7/23 17:06" --out /tmp/before.json
    python scripts/benchmark_ui_comparison.py --execution-id <uuid> --out /tmp/after.json
"""
import argparse
import asyncio
import json
import os
import sys
import uuid
from typing import Optional

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import select

from app.core.database import async_session_factory
from app.models.ui_design_comparison import (
    UIComparisonExecution,
    UIComparisonProfile,
    UIDesignFrame,
)
from app.services.ui_comparison import engine, ocr_cv
from app.services.ui_comparison.scorer import DEFAULT_PROFILES


async def load_execution(db, execution_name: Optional[str] = None, execution_id: Optional[str] = None) -> UIComparisonExecution:
    if execution_id:
        execution = await db.get(UIComparisonExecution, uuid.UUID(execution_id))
        if not execution:
            raise SystemExit(f"未找到 execution_id={execution_id}")
        return execution
    stmt = (
        select(UIComparisonExecution)
        .where(UIComparisonExecution.name == execution_name)
        .order_by(UIComparisonExecution.created_at.desc())
        .limit(1)
    )
    result = await db.execute(stmt)
    execution = result.scalar_one_or_none()
    if not execution:
        raise SystemExit(f"未找到 name={execution_name!r} 的比对记录")
    return execution


async def run_benchmark(execution_name: Optional[str], execution_id: Optional[str], out_path: str):
    async with async_session_factory() as db:
        execution = await load_execution(db, execution_name, execution_id)
        frame = await db.get(UIDesignFrame, execution.design_frame_id)
        profile = await db.get(UIComparisonProfile, execution.profile_id) if execution.profile_id else None
        rules = profile.rules if profile else DEFAULT_PROFILES["standard"]

        # 复刻 ui_comparison.py:790-795 的 auto scale 计算（P0-1 之前是单值宽度比；
        # P0-1 落地后这里会同步改成 x/y 分开算，走同一份逻辑，方便前后基准可比）
        scale = 1.0
        scale_y = None
        if execution.comparison_mode == "visual" and execution.actual_screenshot_path:
            import cv2
            img = cv2.imread(execution.actual_screenshot_path)
            if img is not None and frame.design_width:
                scale = img.shape[1] / frame.design_width
                if frame.design_height:
                    scale_y = img.shape[0] / frame.design_height

        if execution.comparison_mode == "dom" and execution.actual_dom_snapshot:
            actual_elements = execution.actual_dom_snapshot.get("elements", [])
            is_visual = False
        else:
            actual_elements = ocr_cv.build_visual_elements(execution.actual_screenshot_path)
            is_visual = True

        design_scale = 1.0
        if frame.reference_image_path and os.path.exists(frame.reference_image_path):
            import cv2
            ref_img = cv2.imread(frame.reference_image_path)
            if ref_img is not None and frame.design_width:
                design_scale = ref_img.shape[1] / frame.design_width

        design_region = None
        if execution.design_region:
            if design_scale > 0:
                design_region = {
                    "x": execution.design_region.get("x", 0) / design_scale,
                    "y": execution.design_region.get("y", 0) / design_scale,
                    "width": execution.design_region.get("width", 0) / design_scale,
                    "height": execution.design_region.get("height", 0) / design_scale,
                }
            else:
                design_region = execution.design_region

        run_kwargs = dict(
            design_layer_tree=frame.layer_tree,
            design_frame_origin=(
                frame.layer_tree.get("absoluteBoundingBox", {}).get("x", 0),
                frame.layer_tree.get("absoluteBoundingBox", {}).get("y", 0),
            ),
            design_frame_size=(frame.design_width, frame.design_height),
            actual_elements=actual_elements,
            rules=rules,
            scale=scale,
            design_region=design_region,
            actual_region=execution.actual_region,
            is_visual_mode=is_visual,
            design_reference_image_path=frame.reference_image_path,
            design_image_scale=design_scale,
            actual_screenshot_path=execution.actual_screenshot_path,
        )
        # P0-1 落地前 engine.run_comparison 还没有 scale_y 形参，用 try/except 保持脚本
        # 在改动前后都能跑（改动前忽略 scale_y，改动后传进去）。
        try:
            result = engine.run_comparison(**run_kwargs, scale_y=scale_y)
        except TypeError:
            result = engine.run_comparison(**run_kwargs)

        dump = {
            "execution_id": str(execution.id),
            "execution_name": execution.name,
            "scale": scale,
            "scale_y": scale_y,
            "summary": result["summary"],
            "overall_verdict": result["overall_verdict"],
            "points": [
                {
                    "design_layer_id": p.get("design_layer_id"),
                    "design_layer_name": p.get("design_layer_name"),
                    "point_type": p.get("point_type"),
                    "expected_value": p.get("expected_value"),
                    "actual_value": p.get("actual_value"),
                    "diff_value": p.get("diff_value"),
                    "verdict": p.get("verdict"),
                }
                for p in result["points"]
            ],
        }

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(dump, f, ensure_ascii=False, indent=2)

    print(f"summary: {dump['summary']} overall={dump['overall_verdict']}")
    print(f"scale={scale} scale_y={scale_y}")
    print(f"写入 {out_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--execution-name", default=None)
    parser.add_argument("--execution-id", default=None)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    if not args.execution_name and not args.execution_id:
        raise SystemExit("必须提供 --execution-name 或 --execution-id")
    asyncio.run(run_benchmark(args.execution_name, args.execution_id, args.out))
