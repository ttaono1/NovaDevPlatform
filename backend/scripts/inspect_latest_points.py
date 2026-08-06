"""
只读脚本：拉最近一次 UI 比对执行的测试点，按 point_type x verdict 做交叉统计，
再列出每个 (point_type, verdict) 组合里 diff_value 最大的几条明细——用真实数据
定位警告/失败到底集中在哪类元素、什么量级的偏差，而不是凭感觉猜下一步该优化哪块。

用法：
    python scripts/inspect_latest_points.py [--execution-id <uuid>]
    不传 --execution-id 时默认取最近一次(按 created_at 倒序)的比对执行。
"""
import argparse
import asyncio
import os
import sys
import uuid
from collections import Counter, defaultdict

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import select

from app.core.database import async_session_factory
from app.models.ui_design_comparison import UIComparisonExecution, UIComparisonPoint


async def main(execution_id: str | None):
    async with async_session_factory() as db:
        if execution_id:
            execution = await db.get(UIComparisonExecution, uuid.UUID(execution_id))
        else:
            stmt = select(UIComparisonExecution).order_by(UIComparisonExecution.created_at.desc()).limit(1)
            execution = (await db.execute(stmt)).scalars().first()
        if not execution:
            raise SystemExit("没找到执行记录")

        points = (await db.execute(
            select(UIComparisonPoint).where(UIComparisonPoint.execution_id == execution.id)
        )).scalars().all()

        print(f"execution: id={execution.id} name={execution.name!r} status={execution.status} "
              f"summary={execution.summary} created_at={execution.created_at}")
        print(f"总测试点数: {len(points)}")
        print("=" * 70)

        cross = Counter((p.point_type, p.verdict) for p in points)
        print("point_type x verdict 交叉统计:")
        for (pt, v), count in sorted(cross.items(), key=lambda x: (x[0][0], x[0][1])):
            print(f"  {pt:<20} {v:<10} {count}")

        print("=" * 70)
        by_type_verdict = defaultdict(list)
        for p in points:
            if p.verdict in ("warning", "failed"):
                by_type_verdict[(p.point_type, p.verdict)].append(p)

        for (pt, v), plist in sorted(by_type_verdict.items(), key=lambda x: -len(x[1])):
            plist.sort(key=lambda p: (p.diff_value or 0), reverse=True)
            print(f"\n【{pt} / {v}】共 {len(plist)} 条，diff最大的前5条：")
            for p in plist[:5]:
                print(f"  layer={p.design_layer_name!r} diff={p.diff_value} "
                      f"expected={p.expected_value} actual={p.actual_value}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--execution-id", default=None)
    args = parser.parse_args()
    asyncio.run(main(args.execution_id))
