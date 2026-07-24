"""
只读诊断脚本：检查某次执行用的实际截图尺寸 vs 设计稿声明尺寸，算出实际生效的
scale/scale_y，跟"应该是多少"对比，定位是不是这次截图本身跟设计稿尺寸对不上。

用法：
    python scripts/inspect_scale_mismatch.py --execution-id <uuid>
    不传 --execution-id 时默认取最近一次。
"""
import argparse
import asyncio
import os
import sys
import uuid

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import select

from app.core.database import async_session_factory
from app.models.ui_design_comparison import UIComparisonExecution, UIDesignFrame


async def main(execution_id: str | None):
    async with async_session_factory() as db:
        if execution_id:
            execution = await db.get(UIComparisonExecution, uuid.UUID(execution_id))
        else:
            stmt = select(UIComparisonExecution).order_by(UIComparisonExecution.created_at.desc()).limit(1)
            execution = (await db.execute(stmt)).scalars().first()
        if not execution:
            raise SystemExit("没找到执行记录")

        frame = await db.get(UIDesignFrame, execution.design_frame_id)

        print(f"execution: id={execution.id} name={execution.name!r}")
        print(f"comparison_mode={execution.comparison_mode}")
        print(f"actual_screenshot_path={execution.actual_screenshot_path}")
        print(f"design_region={execution.design_region}")
        print(f"actual_region={execution.actual_region}")
        print(f"frame: design_width={frame.design_width} design_height={frame.design_height} "
              f"reference_image_path={frame.reference_image_path}")

        import cv2
        img = cv2.imread(execution.actual_screenshot_path) if execution.actual_screenshot_path else None
        if img is None:
            print("!! 实际截图读取失败")
        else:
            h, w = img.shape[:2]
            print(f"实际截图像素尺寸: width={w} height={h}")
            print(f"截图宽高比 width/height = {w/h:.4f}")
            print(f"设计稿宽高比 design_width/design_height = {frame.design_width/frame.design_height:.4f}")
            scale = w / frame.design_width if frame.design_width else None
            scale_y = h / frame.design_height if frame.design_height else None
            print(f"auto模式算出的 scale(按宽度)={scale}")
            print(f"auto模式算出的 scale_y(按高度)={scale_y}")
            if scale and scale_y:
                print(f"scale_y / scale 比值 = {scale_y/scale:.4f} (等于1说明宽高比完全一致；"
                      f"偏离1越多说明截图跟设计稿画板的宽高比差异越大)")

        ref_img = cv2.imread(frame.reference_image_path) if frame.reference_image_path and os.path.exists(frame.reference_image_path) else None
        if ref_img is not None:
            rh, rw = ref_img.shape[:2]
            print(f"设计参考图像素尺寸: width={rw} height={rh}")
            print(f"design_image_scale(按宽度)={rw/frame.design_width if frame.design_width else None}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--execution-id", default=None)
    args = parser.parse_args()
    asyncio.run(main(args.execution_id))
