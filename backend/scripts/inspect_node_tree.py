"""只读脚本：打印某个设计节点(按id)的完整子树结构(type/fillColor/bbox/文字)，
用来看清楚"Clip path group"这类容器内部到底是什么形状构成的，判断定向搜索
(HoughCircles/颜色阈值)用不用得上。"""
import argparse
import asyncio
import os
import sys
import uuid

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.database import async_session_factory
from app.models.ui_design_comparison import UIComparisonExecution, UIDesignFrame


def _find_node(tree, node_id):
    if tree.get("id") == node_id:
        return tree
    for child in tree.get("children", []) or []:
        found = _find_node(child, node_id)
        if found:
            return found
    return None


def _print_tree(node, indent=0):
    bbox = node.get("absoluteBoundingBox") or {}
    pad = "  " * indent
    print(f"{pad}- type={node.get('type')} name={node.get('name')!r} "
          f"fillColor={node.get('fillColor')} "
          f"bbox=({bbox.get('x')},{bbox.get('y')},{bbox.get('width')},{bbox.get('height')}) "
          f"characters={node.get('characters')!r}")
    for child in node.get("children", []) or []:
        _print_tree(child, indent + 1)


async def main(execution_id: str, node_ids: list[str]):
    async with async_session_factory() as db:
        execution = await db.get(UIComparisonExecution, uuid.UUID(execution_id))
        if not execution:
            raise SystemExit("没找到执行记录")
        frame = await db.get(UIDesignFrame, execution.design_frame_id)
        for node_id in node_ids:
            node = _find_node(frame.layer_tree, node_id)
            print(f"\n===== node_id={node_id} =====")
            if not node:
                print("(没找到)")
                continue
            _print_tree(node)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--execution-id", required=True)
    parser.add_argument("--node-id", action="append", required=True, help="可传多次")
    args = parser.parse_args()
    asyncio.run(main(args.execution_id, args.node_id))
