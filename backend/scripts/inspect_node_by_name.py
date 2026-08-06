"""只读脚本：按图层名字在设计稿树里查找节点(可能有多个同名)，打印每个匹配节点自身
+ 其直接父节点(如果能定位到)的结构，用来确认"这个设计节点到底包不包含装饰性内容
(分割线之类)，不是纯文字"。"""
import argparse
import asyncio
import os
import sys
import uuid

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.database import async_session_factory
from app.models.ui_design_comparison import UIComparisonExecution, UIDesignFrame


def _find_all(tree, name, parent=None, results=None):
    if results is None:
        results = []
    if tree.get("name") == name:
        results.append((tree, parent))
    for child in tree.get("children", []) or []:
        _find_all(child, name, tree, results)
    return results


def _print_node(node, indent=0, max_depth=3):
    if indent > max_depth:
        print("  " * indent + "...")
        return
    bbox = node.get("absoluteBoundingBox") or {}
    pad = "  " * indent
    print(f"{pad}- type={node.get('type')} name={node.get('name')!r} "
          f"fillColor={node.get('fillColor')} "
          f"bbox=({bbox.get('x')},{bbox.get('y')},{bbox.get('width')},{bbox.get('height')}) "
          f"characters={node.get('characters')!r} childrenCount={len(node.get('children') or [])}")
    for child in node.get("children", []) or []:
        _print_node(child, indent + 1, max_depth)


async def main(execution_id: str, name: str):
    async with async_session_factory() as db:
        execution = await db.get(UIComparisonExecution, uuid.UUID(execution_id))
        if not execution:
            raise SystemExit("没找到执行记录")
        frame = await db.get(UIDesignFrame, execution.design_frame_id)
        matches = _find_all(frame.layer_tree, name)
        print(f"名字={name!r} 共找到 {len(matches)} 个匹配节点\n")
        for node, parent in matches:
            print("===== 匹配节点自身 + 子树 =====")
            _print_node(node)
            if parent:
                print("\n----- 父节点(含所有兄弟节点，看是不是跟分割线之类的东西同组) -----")
                _print_node(parent, max_depth=1)
            print()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--execution-id", required=True)
    parser.add_argument("--name", required=True)
    args = parser.parse_args()
    asyncio.run(main(args.execution_id, args.name))
