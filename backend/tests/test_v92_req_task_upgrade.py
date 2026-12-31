"""
v92 需求池与任务工作项增强单元测试（单头迁移、AST 模块红线、变更快照与 3 级任务 Schema 校验）
"""

from __future__ import annotations

import ast
import re
import unittest
from datetime import date
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]


class TestV92ReqTaskUpgrade(unittest.TestCase):
    def test_alembic_single_head_is_v92(self) -> None:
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
        self.assertIn("v92_req_task_rich_work_items", revs)

    def test_work_items_ast_boundaries_and_imports(self) -> None:
        modules_dir = BACKEND_ROOT / "app" / "modules" / "work_items"
        forbidden = (
            "app.modules.projects.models",
            "app.modules.test_management.models",
            "app.models.test_case",
            "app.models.suite_case",
        )
        for py_file in modules_dir.rglob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    for bad in forbidden:
                        self.assertFalse(
                            node.module == bad or node.module.startswith(bad + "."),
                            f"work_items 跨模块私有模型越界导入: {py_file} -> {node.module}",
                        )

    def test_v92_schemas_and_models_load_cleanly(self) -> None:
        from app.modules.work_items.requirements.api import (
            _cascade_sync_req_tasks,
            _validate_req_parent_and_doc,
            router as req_router,
        )
        from app.modules.work_items.shared.attachments_api import router as att_router
        from app.modules.work_items.shared.req_task_models import MAX_TASK_DEPTH
        from app.modules.work_items.shared.req_task_schemas import (
            RequirementChangeCreate,
            RequirementReviewRequest,
            WorklogCreate,
        )
        from app.modules.work_items.tasks.api import (
            _collect_descendant_tasks,
            router as task_router,
        )

        self.assertEqual(MAX_TASK_DEPTH, 3)
        self.assertTrue(callable(_validate_req_parent_and_doc))
        self.assertTrue(callable(_cascade_sync_req_tasks))
        self.assertTrue(callable(_collect_descendant_tasks))
        req_paths = [r.path for r in req_router.routes]
        self.assertIn("/export", req_paths)
        self.assertIn("/prd-docs", req_paths)
        # /export 与 /prd-docs 必须在 /{req_id} 之前注册，防止 FastAPI 误解析为 req_id
        self.assertLess(req_paths.index("/export"), req_paths.index("/{req_id}"))
        self.assertLess(req_paths.index("/prd-docs"), req_paths.index("/{req_id}"))
        self.assertIn("/{req_id}/review", req_paths)
        self.assertIn("/{req_id}/changes", req_paths)
        self.assertIn("/{req_id}/changes/{change_id}/decide", req_paths)

        task_paths = [r.path for r in task_router.routes]
        self.assertIn("/{task_id}/worklogs", task_paths)
        self.assertIn("/{task_id}/comments/{comment_id}", task_paths)
        self.assertIn("/attachments/upload", [r.path for r in att_router.routes])

        wl = WorklogCreate(work_date=date(2026, 12, 29), hours=4.5, note="核心联调")
        self.assertEqual(wl.hours, 4.5)
        ch = RequirementChangeCreate(change_type="scope", reason="客户新增指纹解锁要求", impact_hours=8.0, impact_days=1)
        self.assertTrue(ch.apply_immediately)
        rev = RequirementReviewRequest(review_status="approved", review_note="口径清晰通过")
        self.assertEqual(rev.review_status, "approved")


if __name__ == "__main__":
    unittest.main()
