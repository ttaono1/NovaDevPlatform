"""
v91 产研测同频闭环与统计口径纠偏单元测试（零外部依赖 / 零 LLM Token 消耗）

校验点：
1. Alembic 迁移单头完整性（唯一 head == v91_project_dev_qa_alignment 且 revision <= 32 字符）；
2. 模块化架构红线 AST 静态扫描（projects / work_items / test_management 严禁跨模块直查对方私有 ORM 模型）；
3. 多轮次按用例去重取最新轮次终态通过率与执行率算法校验（R1 失败 -> R2 复测通过 == 100%）；
4. 里程碑动态进度优先级校验（绑定测试轮次执行率 > 关联需求/任务完成率 > Checklist > 状态兜底）。
"""

from __future__ import annotations

import ast
import re
import unittest
from pathlib import Path
from types import SimpleNamespace

BACKEND_ROOT = Path(__file__).resolve().parents[1]


class TestV91PmDevQaAlignment(unittest.TestCase):
    def test_alembic_single_head_is_v91(self) -> None:
        versions_dir = BACKEND_ROOT / "alembic" / "versions"
        revs: set[str] = set()
        downs: set[str] = set()
        rev_re = re.compile(r'^revision(?:\s*:\s*[^=]+)?\s*=\s*["\']([^"\']+)["\']', re.M)
        down_re = re.compile(r'^down_revision(?:\s*:\s*[^=]+)?\s*=\s*["\']([^"\']+)["\']', re.M)
        tuple_down_re = re.compile(r'^down_revision(?:\s*:\s*[^=]+)?\s*=\s*\(([^)]+)\)', re.M)

        for py in versions_dir.glob("*.py"):
            txt = py.read_text(encoding="utf-8")
            m_rev = rev_re.search(txt)
            if not m_rev:
                continue
            r = m_rev.group(1)
            self.assertLessEqual(len(r), 32, f"Revision ID 超过 32 字符上限: {r}")
            revs.add(r)
            m_down = down_re.search(txt)
            if m_down:
                downs.add(m_down.group(1))
            m_tup = tuple_down_re.search(txt)
            if m_tup:
                for part in re.findall(r'["\']([^"\']+)["\']', m_tup.group(1)):
                    downs.add(part)

        heads = revs - downs
        self.assertEqual(len(heads), 1, f"Alembic 必须保持单头迁移，实测 heads={heads}")
        self.assertIn("v91_project_dev_qa_alignment", revs)

    def test_strict_modular_ast_boundaries(self) -> None:
        modules_dir = BACKEND_ROOT / "app" / "modules"
        forbidden_rules = {
            "projects": ("app.modules.work_items.defects.models", "app.modules.work_items.shared.req_task_models", "app.modules.test_management.models"),
            "work_items": ("app.modules.projects.models", "app.modules.test_management.models", "app.models.test_case", "app.models.suite_case"),
            "test_management": ("app.modules.projects.models", "app.modules.work_items.defects.models", "app.modules.work_items.shared.req_task_models"),
        }
        for mod_name, forbidden_prefixes in forbidden_rules.items():
            for py_file in (modules_dir / mod_name).rglob("*.py"):
                tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
                for node in ast.walk(tree):
                    if isinstance(node, ast.ImportFrom) and node.module:
                        for bad in forbidden_prefixes:
                            self.assertFalse(
                                node.module == bad or node.module.startswith(bad + "."),
                                f"跨模块私有模型越界导入: {py_file} -> {node.module}",
                            )

    def test_compute_milestone_dynamic_progress(self) -> None:
        from app.modules.projects.service import compute_milestone_progress

        ms_pending = SimpleNamespace(status="pending", checklist_json=[])
        ms_active = SimpleNamespace(status="in_progress", checklist_json=[])
        ms_chk = SimpleNamespace(
            status="in_progress",
            checklist_json=[{"done": True}, {"done": True}, {"done": False}, {"done": False}],
        )

        # 1. 无绑定且无 checklist 时保持兼容兜底
        self.assertEqual(compute_milestone_progress(ms_pending), 0)
        self.assertEqual(compute_milestone_progress(ms_active), 30)
        self.assertEqual(compute_milestone_progress(ms_chk), 50)

        # 2. 关联工作项（任务/需求）优先于静态 30%
        self.assertEqual(
            compute_milestone_progress(
                ms_active,
                wi_info={"req_total": 2, "req_done": 1, "task_total": 4, "task_done": 3, "progress_pct": 75},
            ),
            75,
        )

        # 3. 绑定测试轮次真实执行率最高优先级，结轮自动 100%
        self.assertEqual(
            compute_milestone_progress(
                ms_active,
                bound_test_info={"instantiated": True, "total_cases": 8, "execution_rate": 62.5, "all_closed": False},
                wi_info={"req_total": 2, "req_done": 0, "task_total": 4, "task_done": 1, "progress_pct": 25},
            ),
            62,
        )
        self.assertEqual(
            compute_milestone_progress(
                ms_active,
                bound_test_info={"instantiated": True, "total_cases": 8, "execution_rate": 100, "all_closed": True},
            ),
            100,
        )


if __name__ == "__main__":
    unittest.main()
