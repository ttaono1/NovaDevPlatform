"""
v2.3 项目管理与需求任务协同化繁为简回归单元测试：
- 双向 AST 模块红线校验（projects ↔ work_items 严禁越界导入对方私有 ORM 模型）
- 排期联动契约（ScheduleContainerMeta、批量起止日 Schema、延续迭代日期平移参数）
- 版本需求交付汇总、风险“跟进行动(action)”与实时感知内生阻塞路由校验
"""

from __future__ import annotations

import ast
import inspect
import unittest
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]


class TestV93PmWiSynergyV23(unittest.TestCase):
    def test_bilateral_ast_boundaries(self) -> None:
        projects_dir = BACKEND_ROOT / "app" / "modules" / "projects"
        forbidden_in_projects = (
            "app.modules.work_items.shared",
            "app.modules.work_items.requirements",
            "app.modules.work_items.tasks",
            "app.modules.work_items.defects",
        )
        for py_file in projects_dir.rglob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    for bad in forbidden_in_projects:
                        self.assertFalse(
                            node.module == bad or node.module.startswith(bad + "."),
                            f"projects 越界导入 work_items 私有实现: {py_file} -> {node.module}",
                        )

        wi_dir = BACKEND_ROOT / "app" / "modules" / "work_items"
        forbidden_in_wi = (
            "app.modules.projects.models",
            "app.modules.projects.service",
        )
        for py_file in wi_dir.rglob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    for bad in forbidden_in_wi:
                        self.assertFalse(
                            node.module == bad or node.module.startswith(bad + "."),
                            f"work_items 越界导入 projects 私有实现: {py_file} -> {node.module}",
                        )

    def test_v23_facade_and_schema_contracts(self) -> None:
        from app.modules.projects.api.risks import VALID_RISK_TYPES, router as risks_router
        from app.modules.projects.facade import ScheduleContainerMeta, get_schedule_container_meta
        from app.modules.projects.service import apply_template_to_project
        from app.modules.work_items.facade import (
            carryover_sprint_work_items,
            get_versions_requirement_summary,
            list_project_intrinsic_blockers,
        )
        from app.modules.work_items.shared.req_task_schemas import (
            RequirementBatchUpdate,
            TaskBatchUpdate,
        )
        from app.schemas.project import ProjectCreate
        from app.schemas.version import Version as VersionSchema

        # 1. ProjectCreate 支持 init_default_containers
        pc = ProjectCreate(name="Demo", code="DEMO_V23", init_default_containers=True)
        self.assertTrue(pc.init_default_containers)
        self.assertIn("init_default_containers", inspect.signature(apply_template_to_project).parameters)

        # 2. Version Schema 支持 requirement_metrics
        self.assertIn("requirement_metrics", VersionSchema.model_fields)

        # 3. 批量更新支持 planned_start / planned_end
        self.assertIn("planned_start", RequirementBatchUpdate.model_fields)
        self.assertIn("planned_end", RequirementBatchUpdate.model_fields)
        self.assertIn("planned_start", TaskBatchUpdate.model_fields)
        self.assertIn("planned_end", TaskBatchUpdate.model_fields)

        # 4. Facade 排期容器与迭代顺延签名
        meta = ScheduleContainerMeta(start_date="2026-12-30", end_date="2027-01-12")
        self.assertEqual(meta.start_date, "2026-12-30")
        self.assertTrue(callable(get_schedule_container_meta))
        self.assertTrue(callable(get_versions_requirement_summary))
        self.assertTrue(callable(list_project_intrinsic_blockers))
        carry_params = inspect.signature(carryover_sprint_work_items).parameters
        for expected_param in ("from_sprint_start", "from_sprint_end", "to_sprint_start", "to_sprint_end", "to_version_id"):
            self.assertIn(expected_param, carry_params)

        # 5. 风险动作类型与实时内生阻塞路由
        self.assertIn("action", VALID_RISK_TYPES)
        risk_paths = [r.path for r in risks_router.routes]
        self.assertIn("/{project_id}/intrinsic-blockers", risk_paths)

    def test_carryover_schedule_shift_preserves_custom_start(self) -> None:
        import uuid
        from datetime import date
        from types import SimpleNamespace
        from app.modules.work_items.facade import _apply_carryover_schedule_shift

        sp2_id = uuid.uuid4()
        v1_id = uuid.uuid4()
        v2_id = uuid.uuid4()

        # Case 1: 完全跟随旧迭代边界的工作项 -> 起止日与版本同步顺延到 Sprint 2
        following_item = SimpleNamespace(
            version_id=v1_id,
            planned_start=date(2026, 12, 1),
            planned_end=date(2026, 12, 14),
        )
        _apply_carryover_schedule_shift(
            following_item,
            to_sprint_id=sp2_id,
            from_sprint_start=date(2026, 12, 1),
            from_sprint_end=date(2026, 12, 14),
            from_version_id=v1_id,
            to_sprint_start=date(2026, 12, 15),
            to_sprint_end=date(2026, 12, 28),
            to_version_id=v2_id,
        )
        self.assertEqual(following_item.version_id, v2_id)
        self.assertEqual(following_item.planned_start, date(2026, 12, 15))
        self.assertEqual(following_item.planned_end, date(2026, 12, 28))

        # Case 2: 人工精调了开始日（迭代中途 12-05 开始），仅截止日跟随旧迭代 -> 顺延截止日，保留人工精调开始日
        custom_start_item = SimpleNamespace(
            version_id=v1_id,
            planned_start=date(2026, 12, 5),
            planned_end=date(2026, 12, 14),
        )
        _apply_carryover_schedule_shift(
            custom_start_item,
            to_sprint_id=sp2_id,
            from_sprint_start=date(2026, 12, 1),
            from_sprint_end=date(2026, 12, 14),
            from_version_id=v1_id,
            to_sprint_start=date(2026, 12, 15),
            to_sprint_end=date(2026, 12, 28),
            to_version_id=v2_id,
        )
        self.assertEqual(custom_start_item.planned_start, date(2026, 12, 5))
        self.assertEqual(custom_start_item.planned_end, date(2026, 12, 28))

        # Case 3: 人工精调了独立子区间截止日（12-10） -> 严格保护起止日不被覆盖
        custom_range_item = SimpleNamespace(
            version_id=v1_id,
            planned_start=date(2026, 12, 3),
            planned_end=date(2026, 12, 10),
        )
        _apply_carryover_schedule_shift(
            custom_range_item,
            to_sprint_id=sp2_id,
            from_sprint_start=date(2026, 12, 1),
            from_sprint_end=date(2026, 12, 14),
            from_version_id=v1_id,
            to_sprint_start=date(2026, 12, 15),
            to_sprint_end=date(2026, 12, 28),
            to_version_id=v2_id,
        )
        self.assertEqual(custom_range_item.planned_start, date(2026, 12, 3))
        self.assertEqual(custom_range_item.planned_end, date(2026, 12, 10))

    def test_ai_generate_accept_binds_requirement_id(self) -> None:
        ai_gen_file = BACKEND_ROOT / "app" / "modules" / "test_management" / "api" / "ai_generate.py"
        src = ai_gen_file.read_text(encoding="utf-8")
        self.assertIn("requirement_id=linked_req_uuid,", src)
        self.assertIn("requirement_id=linked_req_uuid_all,", src)


if __name__ == "__main__":
    unittest.main()
