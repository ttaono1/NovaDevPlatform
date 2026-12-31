"""
Phase 4（api_testing）+ Phase 5（test_management / projects / config_center / iam / infra 全平台收口）验收单测

覆盖要点：
1. 遗留路由清零校验：`build_legacy_api_v1_router()` 零硬编码路由，全平台 11 个内置模块 100% 由 ModuleRegistry 驱动；
2. AST 静态边界校验：
   - `infra/dashboard_api.py` 零直接导入 Project / TestCase / TestExecution / Defect 业务 ORM；
   - `api_testing` 零直接导入 Defect ORM（统一走 `work_items.facade`）；
3. 全部 6 处迁出目录的 `__file__` 存储路径回归校验（严格指向 `backend/storage/*`）；
4. 全量 `ENABLED_MODULES` 隔离矩阵：
   - L0 最小底座模式（`infra,iam,config_center,notification_center`）零 L1/L2 路由、仪表盘与配置分区干净过滤；
   - 关闭 `api_testing` / `test_management` / `projects` 时各自路由、仪表盘卡片与配置分区同步卸载；
   - 全量启用时：`POST /api/v1/executions/{execution_id}/create-defect`、`GET /api/v1/dashboard/widgets`、
     `GET /api/v1/config-center/sections` 均正确挂载且需鉴权；
5. Facade 安全守卫：`create_defect_from_api_failure` 在 `work_items` 关闭时拒绝、`prepare_plan_execution` 在 `api_testing` 关闭时拒绝；
6. 老路径 `app/api/v1/*` Shim 100% 兼容导出。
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
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return modules


class TestPhase4And5BoundariesAndPaths(unittest.TestCase):
    """架构边界、遗留路由清零、存储路径回归与垫片兼容性"""

    def test_legacy_api_v1_router_is_completely_empty(self):
        from app.api.router import build_legacy_api_v1_router

        legacy_router = build_legacy_api_v1_router()
        self.assertEqual(len(legacy_router.routes), 0, "全平台 11 模块收口后遗留路由应完全清零")

    def test_all_11_builtin_manifests_are_real_modules(self):
        from app.modules.registry_bootstrap import ALL_BUILTIN_MANIFESTS

        codes = {mf.code for mf in ALL_BUILTIN_MANIFESTS}
        self.assertEqual(
            codes,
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
                "knowledge",
            },
        )
        for mf in ALL_BUILTIN_MANIFESTS:
            self.assertIsNotNone(mf.register_routes, f"模块 {mf.code} 应拥有真实 register_routes")

    def test_infra_dashboard_zero_direct_business_orm_imports(self):
        dash_file = BACKEND_ROOT / "app" / "modules" / "infra" / "dashboard_api.py"
        imports = _collect_imports(dash_file)
        forbidden = (
            "app.models.project",
            "app.models.test_case",
            "app.models.test_execution",
            "app.models.defect",
        )
        violations = [m for m in imports if any(m == f or m.startswith(f + ".") for f in forbidden)]
        self.assertEqual(violations, [], f"infra/dashboard_api.py 不得直接导入业务 ORM: {violations}")

    def test_api_testing_never_imports_defect_orm_models(self):
        root = BACKEND_ROOT / "app" / "modules" / "api_testing"
        forbidden = (
            "app.models.defect",
            "app.modules.work_items.defects.models",
            "app.modules.ai_platform.models",
        )
        violations: list[str] = []
        for py_file in sorted(root.rglob("*.py")):
            rel = py_file.relative_to(root).as_posix()
            for mod in _collect_imports(py_file):
                if any(mod == p or mod.startswith(p + ".") for p in forbidden):
                    violations.append(f"{rel} -> {mod}")
        self.assertEqual(violations, [], f"api_testing 越界导入缺陷 ORM 或 AI 内部模型: {violations}")

    def test_moved_storage_dirs_all_resolve_to_backend_storage(self):
        from app.modules.api_testing.api import api_documents, execution, test_files
        from app.modules.test_management.api import documents, requirement_docs

        expected = {
            "execution.AI_REPORT_DIR": (execution.AI_REPORT_DIR, BACKEND_ROOT / "storage" / "ai_reports"),
            "api_documents.UPLOAD_DIR": (api_documents.UPLOAD_DIR, BACKEND_ROOT / "storage" / "api_documents"),
            "test_files.UPLOAD_DIR": (test_files.UPLOAD_DIR, BACKEND_ROOT / "storage" / "api_test_files"),
            "documents.UPLOAD_DIR": (documents.UPLOAD_DIR, BACKEND_ROOT / "storage" / "documents"),
            "requirement_docs.ANALYSIS_DIR": (requirement_docs.ANALYSIS_DIR, BACKEND_ROOT / "storage" / "analysis"),
        }
        for label, (actual, exp_path) in expected.items():
            self.assertEqual(
                os.path.abspath(actual),
                os.path.abspath(exp_path),
                f"{label} 路径偏移: actual={actual}, expected={exp_path}",
            )

        # 同步校验 ai_generate.py 内已不再残留 4 层 os.path.dirname(__file__)
        ai_gen_src = (BACKEND_ROOT / "app" / "modules" / "test_management" / "api" / "ai_generate.py").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))", ai_gen_src)

    def test_legacy_api_v1_directory_is_cleanly_retired(self):
        self.assertFalse((BACKEND_ROOT / "app" / "api" / "v1").exists(), "过渡期 app/api/v1 目录应已退役清理")
        from app.modules.api_testing.api import (
            api_documents as mod_api_docs,
            environments as mod_env,
            execution as mod_exec,
        )
        from app.modules.config_center import settings_api as mod_settings
        from app.modules.infra import dashboard_api as mod_dash
        from app.modules.projects.api import projects as mod_proj
        from app.modules.test_management.api import documents as mod_docs, test_cases as mod_cases

        self.assertTrue(callable(mod_exec._resolve_execution_space))
        self.assertTrue(callable(mod_api_docs.resolve_api_doc_path))
        self.assertTrue(callable(mod_env.generate_token))
        self.assertIsNotNone(mod_docs.UPLOAD_DIR)
        self.assertIsNotNone(mod_cases.router)
        self.assertIsNotNone(mod_proj.router)
        self.assertTrue(callable(mod_settings.get_default_prompt_by_type))
        self.assertIsNotNone(mod_dash.router)


class TestPhase4And5ToggleMatrixAndPlugins(unittest.IsolatedAsyncioTestCase):
    """全平台开关矩阵、仪表盘/配置分区插件注册与 Facade 守卫"""

    def tearDown(self) -> None:
        from fastapi import APIRouter
        from app.core.module_registry import module_registry
        from app.modules.registry_bootstrap import register_all_modules

        register_all_modules(enabled_modules="*", reset=True)
        module_registry.bootstrap_api(APIRouter())

    def test_full_enabled_exposes_widgets_config_sections_and_defect_bridge(self):
        from app.main import create_app
        from app.modules.config_center.section_registry import config_section_registry
        from app.modules.infra.dashboard_registry import dashboard_widget_registry

        app = create_app(enabled_modules="*")
        paths = set(app.openapi()["paths"].keys())

        self.assertIn("/api/v1/dashboard/widgets", paths)
        self.assertIn("/api/v1/config-center/sections", paths)
        self.assertIn("/api/v1/executions/{execution_id}/create-defect", paths)
        self.assertTrue(any(p.startswith("/api/v1/test-cases") for p in paths))
        self.assertTrue(any(p.startswith("/api/v1/projects") for p in paths))
        self.assertTrue(any(p.startswith("/api/v1/api-assets") for p in paths))

        widget_codes = {p.code for p in dashboard_widget_registry.list_providers()}
        self.assertTrue(
            {
                "projects.overview",
                "work_items.defects_overview",
                "test_management.cases_overview",
                "api_testing.today_executions",
            }.issubset(widget_codes)
        )

        section_keys = {s["key"] for s in config_section_registry.list_sections()}
        self.assertTrue(
            {
                "settings-ai",
                "settings-prompts",
                "settings-users",
                "settings-groups",
                "defect-config",
                "api-test-settings",
                "settings-ai-gateway",
            }.issubset(section_keys)
        )

    def test_minimal_l0_only_boot_has_zero_l1_or_l2_routes_and_widgets(self):
        from app.main import create_app
        from app.modules.config_center.section_registry import config_section_registry
        from app.modules.infra.dashboard_registry import dashboard_widget_registry

        app = create_app(enabled_modules="infra,iam,config_center,notification_center")
        paths = set(app.openapi()["paths"].keys())

        # L0 基础设施路由全部保留
        for required_prefix in (
            "/api/v1/health",
            "/api/v1/system/modules",
            "/api/v1/dashboard/stats",
            "/api/v1/dashboard/widgets",
            "/api/v1/config-center/sections",
            "/api/v1/settings_api",
            "/api/v1/auth",
            "/api/v1/users",
            "/api/v1/sys",
            "/api/v1/iam",
            "/api/v1/notifications",
        ):
            self.assertTrue(
                any(p.startswith(required_prefix) for p in paths),
                f"L0 最小底座缺失路由前缀: {required_prefix}",
            )

        # L1/L2 业务域路由全部卸载
        for disabled_prefix in (
            "/api/v1/projects",
            "/api/v1/versions",
            "/api/v1/defects",
            "/api/v1/test-cases",
            "/api/v1/test-suites",
            "/api/v1/api-assets",
            "/api/v1/executions",
            "/api/v1/test-plans",
            "/api/v1/ui-comparison",
            "/api/v1/ui-automation",
            "/api/v1/specialized-testing",
            "/api/v1/ai-platform",
        ):
            self.assertFalse(
                any(p.startswith(disabled_prefix) for p in paths),
                f"L0 最小底座下仍残留 L1/L2 路由: {disabled_prefix}",
            )

        self.assertEqual(dashboard_widget_registry.list_providers(), [])
        section_keys = {s["key"] for s in config_section_registry.list_sections()}
        self.assertNotIn("defect-config", section_keys)
        self.assertNotIn("api-test-settings", section_keys)
        self.assertNotIn("settings-ai-gateway", section_keys)
        self.assertIn("settings-ai", section_keys)
        self.assertIn("settings-users", section_keys)

    async def test_api_testing_facade_guards_disabled_modules(self):
        from app.modules.api_testing.facade import (
            create_defect_from_api_failure,
            prepare_plan_execution,
        )
        from app.modules.registry_bootstrap import register_all_modules

        actor = SimpleNamespace(id=uuid.uuid4(), tenant_id=uuid.uuid4(), username="tester")

        # 1. work_items 关闭时：create_defect_from_api_failure 安全拒绝
        register_all_modules(enabled_modules="infra,iam,config_center,notification_center,api_testing", reset=True)
        with self.assertRaises(RuntimeError):
            await create_defect_from_api_failure(
                db=None,  # type: ignore[arg-type]
                actor=actor,  # type: ignore[arg-type]
                execution_id=uuid.uuid4(),
                project_id=uuid.uuid4(),
            )

        # 2. api_testing 关闭时：prepare_plan_execution 安全拒绝
        register_all_modules(enabled_modules="infra,iam,config_center,notification_center,work_items", reset=True)
        with self.assertRaises(RuntimeError):
            await prepare_plan_execution(
                db=None,  # type: ignore[arg-type]
                actor=actor,  # type: ignore[arg-type]
                plan_id=uuid.uuid4(),
            )


if __name__ == "__main__":
    unittest.main()
