"""
Phase 3（轻模块速迁：specialized_testing + ui_testing + 调度任务拆解）验收单测

覆盖要点：
1. AST 静态边界校验：`specialized_testing` 与 `ui_testing` 不越界直连缺陷表/AI中台，`scheduler.py` 零硬编码 UI/通知系统任务；
2. ENABLED_MODULES 开关真实生效：
   - 全量启用时：specialized-testing + 4 组 UI 路由均挂载，3 项定时任务经 ModuleRegistry 自注册；
   - 关闭 specialized_testing 时：无 `/api/v1/specialized-testing/*` 路由，其余模块正常；
   - 关闭 ui_testing 时：无 `/api/v1/ai/ui-test/*`、`/api/v1/ui-elements/*`、`/api/v1/ui-comparison/*`、`/api/v1/ui-automation/*` 路由，
     且调度器不注册 `system_ui_automation_orphan_sweep` / `system_ui_artifacts_cleanup`；
3. 存储路径回归校验：`ui_comparison.REFERENCE_IMAGE_DIR` / `SCREENSHOT_DIR` 精确指向 `backend/storage/*`；
4. 老路径 Shim 100% 兼容导出（含 `_resolve_llm` 与 `get_user_for_image`）；
5. `ui_testing.facade.create_defect_from_ui_failure` 在 `work_items` 关闭时安全拒绝。
"""

from __future__ import annotations

import ast
import os
import sys
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))


def _collect_imports(py_file: Path) -> set[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                modules.add(node.module)
    return modules


class _FakeAPScheduler:
    def __init__(self) -> None:
        self.jobs: dict[str, dict] = {}

    def add_job(self, func, **kwargs) -> None:
        job_id = kwargs.get("id") or getattr(func, "__name__", "anonymous")
        self.jobs[job_id] = {"func": func, **kwargs}


class _FakeSchedulerService:
    def __init__(self) -> None:
        self.scheduler = _FakeAPScheduler()


class TestPhase3ArchitectureAndPaths(unittest.TestCase):
    """架构边界、调度器解耦与比对产物路径回归校验"""

    def test_specialized_testing_boundary(self):
        root = BACKEND_ROOT / "app" / "modules" / "specialized_testing"
        forbidden = (
            "app.modules.work_items",
            "app.modules.ui_testing",
            "app.modules.ui_automation",
            "app.modules.ai_platform",
            "app.models.defect",
        )
        violations: list[str] = []
        for py_file in sorted(root.rglob("*.py")):
            rel = py_file.relative_to(root).as_posix()
            for mod in _collect_imports(py_file):
                if any(mod == p or mod.startswith(p + ".") for p in forbidden):
                    violations.append(f"{rel} -> {mod}")
        self.assertEqual(violations, [], f"specialized_testing 越界导入: {violations}")

    def test_ui_automation_is_merged_into_ui_testing(self):
        modules_root = BACKEND_ROOT / "app" / "modules"
        self.assertFalse((modules_root / "ui_automation").exists(), "冗余顶层目录 modules/ui_automation 应已并入 ui_testing/automation")
        self.assertTrue((modules_root / "ui_testing" / "automation" / "api.py").is_file())
        subdirs = {p.name for p in modules_root.iterdir() if p.is_dir() and p.name != "__pycache__"}
        self.assertEqual(
            subdirs,
            {
                "infra",
                "iam",
                "config_center",
                "notification_center",
                "projects",
                "work_items",
                "test_management",
                "api_testing",
                "ui_testing",
                "specialized_testing",
                "ai_platform",
            },
        )

    def test_ui_testing_never_imports_defect_orm_models(self):
        root = BACKEND_ROOT / "app" / "modules" / "ui_testing"
        forbidden = (
            "app.models.defect",
            "app.modules.work_items.defects.models",
            "app.modules.ai_platform",
        )
        violations: list[str] = []
        for py_file in sorted(root.rglob("*.py")):
            rel = py_file.relative_to(root).as_posix()
            for mod in _collect_imports(py_file):
                if any(mod == p or mod.startswith(p + ".") for p in forbidden):
                    violations.append(f"{rel} -> {mod}")
        self.assertEqual(violations, [], f"ui_testing 越界导入缺陷 ORM 或 AI 中台: {violations}")

    def test_scheduler_start_has_no_hardcoded_ui_or_notification_jobs(self):
        scheduler_src = (BACKEND_ROOT / "app" / "services" / "scheduler.py").read_text(encoding="utf-8")
        tree = ast.parse(scheduler_src)
        start_src = ""
        for node in ast.walk(tree):
            if isinstance(node, ast.AsyncFunctionDef) and node.name == "start":
                start_src = ast.get_source_segment(scheduler_src, node) or ""
                break
        self.assertTrue(start_src, "未找到 SchedulerService.start")
        for job_id in (
            "system_notification_cleanup",
            "system_ui_automation_orphan_sweep",
            "system_ui_artifacts_cleanup",
        ):
            self.assertNotIn(f"'{job_id}'", start_src)
            self.assertNotIn(f'"{job_id}"', start_src)

    def test_ui_comparison_storage_dirs_point_to_backend_storage(self):
        from app.modules.ui_testing.api import ui_comparison

        expected_ref = os.path.abspath(BACKEND_ROOT / "storage" / "ui_design_frames")
        expected_shot = os.path.abspath(BACKEND_ROOT / "storage" / "ui_comparison_screenshots")
        self.assertEqual(os.path.abspath(ui_comparison.REFERENCE_IMAGE_DIR), expected_ref)
        self.assertEqual(os.path.abspath(ui_comparison.SCREENSHOT_DIR), expected_shot)

    def test_canonical_phase3_routers_and_helpers_importable(self):
        from app.modules.specialized_testing import api as mod_spec
        from app.modules.ui_testing.api import (
            ui_comparison as mod_cmp,
            ui_elements as mod_el,
            ui_test as mod_ui_test,
        )

        self.assertIsNotNone(mod_spec.router)
        self.assertTrue(callable(mod_spec._resolve_llm))
        self.assertIsNotNone(mod_ui_test.router)
        self.assertIsNotNone(mod_el.router)
        self.assertIsNotNone(mod_cmp.router)
        self.assertTrue(callable(mod_cmp.get_user_for_image))


class TestPhase3ModuleToggleAndSchedulers(unittest.IsolatedAsyncioTestCase):
    """ENABLED_MODULES 路由隔离与定时任务自注册校验"""

    def tearDown(self) -> None:
        from fastapi import APIRouter
        from app.core.module_registry import module_registry
        from app.modules.registry_bootstrap import register_all_modules

        register_all_modules(enabled_modules="*", reset=True)
        module_registry.bootstrap_api(APIRouter())

    def test_all_enabled_mounts_phase3_routes_and_schedulers(self):
        from app.core.module_registry import module_registry
        from app.main import create_app

        app = create_app(enabled_modules="*")
        paths = set(app.openapi()["paths"].keys())

        self.assertTrue(any(p.startswith("/api/v1/specialized-testing") for p in paths))
        self.assertTrue(any(p.startswith("/api/v1/ai/ui-test") for p in paths))
        self.assertTrue(any(p.startswith("/api/v1/ui-elements") for p in paths))
        self.assertTrue(any(p.startswith("/api/v1/ui-comparison") for p in paths))
        self.assertTrue(any(p.startswith("/api/v1/ui-automation") for p in paths))

        fake_sched = _FakeSchedulerService()
        module_registry.bootstrap_schedulers(fake_sched)
        self.assertIn("system_notification_cleanup", fake_sched.scheduler.jobs)
        self.assertIn("system_ui_automation_orphan_sweep", fake_sched.scheduler.jobs)
        self.assertIn("system_ui_artifacts_cleanup", fake_sched.scheduler.jobs)
        self.assertIn("system_defect_todo_check", fake_sched.scheduler.jobs)

    def test_disable_specialized_testing_removes_its_routes_only(self):
        from app.main import create_app

        app = create_app(enabled_modules="infra,iam,config_center,notification_center,ui_testing")
        paths = set(app.openapi()["paths"].keys())

        self.assertFalse(any(p.startswith("/api/v1/specialized-testing") for p in paths))
        self.assertTrue(any(p.startswith("/api/v1/ui-comparison") for p in paths))
        self.assertTrue(any(p.startswith("/api/v1/ui-automation") for p in paths))

    def test_disable_ui_testing_removes_all_ui_routes_and_jobs(self):
        from app.core.module_registry import module_registry
        from app.main import create_app

        app = create_app(enabled_modules="infra,iam,config_center,notification_center,specialized_testing")
        paths = set(app.openapi()["paths"].keys())

        for prefix in (
            "/api/v1/ai/ui-test",
            "/api/v1/ui-elements",
            "/api/v1/ui-comparison",
            "/api/v1/ui-automation",
        ):
            self.assertFalse(
                any(p.startswith(prefix) for p in paths),
                f"关闭 ui_testing 后仍残留路由前缀: {prefix}",
            )
        self.assertTrue(any(p.startswith("/api/v1/specialized-testing") for p in paths))

        fake_sched = _FakeSchedulerService()
        module_registry.bootstrap_schedulers(fake_sched)
        self.assertIn("system_notification_cleanup", fake_sched.scheduler.jobs)
        self.assertNotIn("system_ui_automation_orphan_sweep", fake_sched.scheduler.jobs)
        self.assertNotIn("system_ui_artifacts_cleanup", fake_sched.scheduler.jobs)

    async def test_ui_facade_create_defect_guards_disabled_work_items(self):
        from app.modules.registry_bootstrap import register_all_modules
        from app.modules.ui_testing.facade import create_defect_from_ui_failure

        register_all_modules(enabled_modules="infra,iam,config_center,notification_center,ui_testing", reset=True)
        actor = SimpleNamespace(id=uuid.uuid4(), tenant_id=uuid.uuid4())
        with self.assertRaises(RuntimeError):
            await create_defect_from_ui_failure(
                db=None,  # type: ignore[arg-type]
                actor=actor,  # type: ignore[arg-type]
                project_id=uuid.uuid4(),
                title="UI 断言失败",
                description="按钮未找到",
                source_type="ui_comparison_execution",
                source_id=uuid.uuid4(),
            )


if __name__ == "__main__":
    unittest.main()
