"""只读脚本：打印某次执行里所有未匹配(actual_value为空)的设计节点完整信息，不像
inspect_latest_points.py那样只显示前5条——用来定位叠加高亮视图里具体某个虚线框
对应哪个设计节点、它的原始类型/颜色/位置是什么。"""
import argparse
import asyncio
import os
import sys
import uuid

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import select

from app.core.database import async_session_factory
from app.models.ui_design_comparison import UIComparisonExecution, UIComparisonPoint, UIDesignFrame


def _find_node(tree, node_id):
    if tree.get("id") == node_id:
        return tree
    for child in tree.get("children", []) or []:
        found = _find_node(child, node_id)
        if found:
            return found
    return None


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

        # JSONB 字段存 Python None 时落库成 JSON null(不是 SQL NULL)，直接在 SQL 里用
        # .is_(None) 查不出来——之前这版脚本就是踩了这个坑，查出来是空的不代表数据没有，
        # 改成全量拉出来在 Python 侧判断，规避 JSONB null 语义的坑。
        all_points = (await db.execute(
            select(UIComparisonPoint).where(UIComparisonPoint.execution_id == execution.id)
        )).scalars().all()
        # 只看 point_type 是 position/text 且 actual_value 为空的——这才是真正"未匹配设计节点"
        # 产生的点；visual_content/divider_presence 这两种类型无论匹不匹配 actual_value
        # 本来就恒为 None，不是"未匹配"信号，混进来会误导判断。
        points = [
            p for p in all_points
            if p.actual_value is None and p.point_type in ("position", "text")
        ]

        print(f"execution={execution.id} 全部测试点 {len(all_points)} 条，"
              f"未匹配(position/text 且 actual_value为空)的点 {len(points)} 条：\n")
        for p in points:
            node = _find_node(frame.layer_tree, p.design_layer_id) if frame.layer_tree else None
            print(f"- layer_name={p.design_layer_name!r} point_type={p.point_type} "
                  f"design_layer_id={p.design_layer_id}")
            print(f"  expected_value={p.expected_value}")
            if node:
                print(f"  原始节点: type={node.get('type')} name={node.get('name')!r} "
                      f"fillColor={node.get('fillColor')} visible={node.get('visible')} "
                      f"opacity={node.get('opacity')} "
                      f"childrenCount={len(node.get('children') or [])}")
            else:
                print("  (在 layer_tree 里没找到这个 id，可能是P1-A聚合出来的合成节点)")
            print()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--execution-id", default=None)
    args = parser.parse_args()
    asyncio.run(main(args.execution_id))
