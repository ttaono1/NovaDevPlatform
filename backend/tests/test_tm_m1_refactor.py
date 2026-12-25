"""
测试管理模块 v2.6 M1 重构验收单测（Phase 0 + Phase 1A + Phase 1B）

严格使用标准库 unittest.TestCase（零 pytest 依赖，零 LLM Token 消耗）：
1. AST 静态边界红线校验：
   - `test_management` 严禁直接导入 `app.models.defect` 或 `work_items.defects.models`（统一走 `work_items.facade`）
   - `test_management` 严禁直接导入 `ai_platform.models` 内部表
   - `execution_suites.py` 已迁入 `test_management`，`test_suites.py` 已迁入 `api_testing`
2. 模块归属与 DomainRegistry 零冲突校验：
   - `api_testing` 保留 `test_plan`（含 `plan` 别名）
   - `test_management` 拥有 `suite`（含 `execution_suite` 别名）、`tm_plan`、`test_case`、`requirement`
   - 关闭 `api_testing` 仅启 `test_management` 时 `/api/v1/execution-suites` 与 `/api/v1/tm/overview/*` 仍完整存活
   - 关闭 `test_management` 仅启 `api_testing` 时 `/api/v1/test-suites` 仍完整存活
3. Alembic 迁移链校验：`v86_test_mgmt_v2` 正确承接 `v85_prompt_tenant_id`，单 head 无分叉，revision <= 32 字符
4. 核心纯逻辑单测：
   - `CaseStepsCodec` 双向同步（structured steps_json <-> legacy steps/expected_result + 空输入保护）
   - 状态归一化 `normalize_execution_status` / `normalize_suite_status` / `normalize_case_lifecycle` / `normalize_review_status` / `normalize_platforms`
   - `ExecutionSuite.statistics` 执行率（execution_rate）与通过率（pass_rate）严格分离且未加载时不抛 DetachedInstanceError
   - RBAC 权限码 `case:list:review` / `case:plan:*` / `case:device:*` / `case:self_test:*` / `case:report:*` 注册完整
   - `work_item_links.VALID_RELATION_TYPES` 包含 `"automated_by"`
"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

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


class TestM1ArchitectureBoundaries(unittest.TestCase):
    """Phase 0 模块归属纠偏 + AST 静态边界红线"""

    def test_module_files_swapped_cleanly(self):
        tm_api = BACKEND_ROOT / "app" / "modules" / "test_management" / "api"
        at_api = BACKEND_ROOT / "app" / "modules" / "api_testing" / "api"

        self.assertTrue((tm_api / "execution_suites.py").exists(), "execution_suites.py 必须归属 test_management")
        self.assertFalse((tm_api / "test_suites.py").exists(), "api 测试套件 test_suites.py 不应留在 test_management")
        self.assertTrue((at_api / "test_suites.py").exists(), "test_suites.py 必须归属 api_testing")
        self.assertFalse((at_api / "execution_suites.py").exists(), "手工执行套件 execution_suites.py 不应留在 api_testing")
        self.assertTrue((tm_api / "overview.py").exists(), "三层行动概览 overview.py 必须存在")

    def test_test_management_zero_direct_defect_or_ai_orm_imports(self):
        root = BACKEND_ROOT / "app" / "modules" / "test_management"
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
        self.assertEqual(violations, [], f"test_management 越界导入缺陷或 AI 内部 ORM: {violations}")

    def test_v86_migration_revision_and_single_head_chain(self):
        versions_dir = BACKEND_ROOT / "alembic" / "versions"
        revs: dict[str, tuple[str | None, str]] = {}
        for py_file in sorted(versions_dir.glob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            rev: str | None = None
            down_rev: str | None = None
            for node in tree.body:
                target_name: str | None = None
                value_node = None
                if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                    target_name = node.targets[0].id
                    value_node = node.value
                elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                    target_name = node.target.id
                    value_node = node.value
                if target_name == "revision" and isinstance(value_node, ast.Constant):
                    rev = str(value_node.value)
                elif target_name == "down_revision" and isinstance(value_node, ast.Constant):
                    down_rev = None if value_node.value is None else str(value_node.value)
            if rev:
                self.assertLessEqual(len(rev), 32, f"Alembic revision 超过 32 字符: {rev}")
                revs[rev] = (down_rev, py_file.name)

        self.assertIn("v86_test_mgmt_v2", revs)
        self.assertEqual(revs["v86_test_mgmt_v2"][0], "v85_prompt_tenant_id")

        referenced = {down for down, _ in revs.values() if down is not None}
        heads = [r for r in revs if r not in referenced]
        self.assertEqual(heads, ["v86_test_mgmt_v2"], f"Alembic 出现多 head 分叉: {heads}")

    def test_rbac_permissions_registered_in_init_db(self):
        src = (BACKEND_ROOT / "app" / "core" / "init_db.py").read_text(encoding="utf-8")
        for code in (
            "case:list:review",
            "case:plan:view",
            "case:plan:edit",
            "case:plan:delete",
            "case:device:view",
            "case:device:manage",
            "case:self_test:view",
            "case:self_test:edit",
            "case:report:view",
            "case:report:edit",
            "case:report:publish",
        ):
            self.assertIn(f'"{code}"', src, f"init_db.py 缺失权限码: {code}")

    def test_work_item_link_relation_includes_automated_by(self):
        src = (BACKEND_ROOT / "app" / "modules" / "work_items" / "shared" / "link_service.py").read_text(
            encoding="utf-8"
        )
        self.assertIn('"automated_by"', src)


class TestM1CoreDomainLogic(unittest.TestCase):
    """Phase 1A/1B 纯逻辑单测（无需真实数据库连接）"""

    def test_case_steps_codec_bidirectional_sync(self):
        try:
            from app.modules.test_management.service import (
                CaseStepsCodec,
                normalize_case_lifecycle,
                normalize_platforms,
                normalize_review_status,
            )
        except ModuleNotFoundError as exc:
            self.skipTest(f"当前 Python 环境缺少第三方依赖（{exc.name}），跳过导入型测试")

        # 1. 结构化 steps_json -> 生成可读旧文本
        steps_in = [
            {"step_no": 1, "action": "打开登录页", "expected": "页面正常加载"},
            {"step_no": 2, "action": "输入正确账密点击登录", "expected": "跳转工作台首页"},
        ]
        sj, st, exp = CaseStepsCodec.sync_fields(steps_json=steps_in)
        self.assertEqual(len(sj), 2)
        self.assertEqual(sj[0]["step_no"], 1)
        self.assertIn("1. 打开登录页", st)
        self.assertIn("2. 跳转工作台首页", exp)

        # 2. 旧多行纯文本 -> 反解出 steps_json
        sj2, st2, exp2 = CaseStepsCodec.sync_fields(
            steps_json=None,
            steps="1. 进入支付页\n2. 选择支付宝付款",
            expected_result="1. 展示金额\n2. 跳转收银台",
        )
        self.assertEqual(len(sj2), 2)
        self.assertEqual(sj2[1]["action"], "选择支付宝付款")
        self.assertEqual(sj2[1]["expected"], "跳转收银台")
        self.assertTrue(st2 and exp2)

        # 3. 归一化守卫
        self.assertEqual(normalize_platforms(["Android", "WEB", "invalid", "web"]), ["android", "web"])
        self.assertEqual(normalize_platforms(None), ["web"])
        self.assertEqual(normalize_case_lifecycle("废弃"), "deprecated")
        self.assertEqual(normalize_case_lifecycle("invalid"), "deprecated")
        self.assertEqual(normalize_case_lifecycle("draft"), "active")
        self.assertEqual(normalize_review_status("已评审"), "approved")
        self.assertEqual(normalize_review_status("已驳回"), "rejected")
        self.assertEqual(normalize_review_status("待评审"), "pending")

    def test_execution_suite_status_and_rate_separation(self):
        try:
            from app.modules.test_management.facade import normalize_execution_status, normalize_suite_status
            from app.models.execution_suite import ExecutionSuite
        except ModuleNotFoundError as exc:
            self.skipTest(f"当前 Python 环境缺少第三方依赖（{exc.name}），跳过导入型测试")

        self.assertEqual(normalize_execution_status("pass"), "passed")
        self.assertEqual(normalize_execution_status("PASS"), "passed")
        self.assertEqual(normalize_execution_status("fail"), "failed")
        self.assertEqual(normalize_execution_status("block"), "blocked")
        self.assertEqual(normalize_execution_status("skip"), "skipped")
        self.assertEqual(normalize_execution_status("unexecuted"), "pending")
        self.assertEqual(normalize_suite_status("in_progress"), "running")
        self.assertEqual(normalize_suite_status("completed"), "closed")

        # 验证未加载 suite_cases 时访问 statistics 不会触发 lazy load 崩溃
        suite = ExecutionSuite(name="Demo Suite", status="running")
        stats = suite.statistics
        self.assertEqual(stats["total"], 0)
        self.assertIn("execution_rate", stats)
        self.assertIn("pass_rate", stats)

        # 注入内存计算统计，校验 execution_rate != pass_rate
        suite._computed_statistics = {
            "total": 10,
            "passed": 4,
            "failed": 2,
            "blocked": 1,
            "skipped": 1,
            "pending": 2,
            "executed": 8,
            "execution_rate": 80.0,
            "pass_rate": 40.0,
        }
        self.assertEqual(suite.statistics["execution_rate"], 80.0)
        self.assertEqual(suite.statistics["pass_rate"], 40.0)


class TestM1FastAPIRoutesAndDomainRegistry(unittest.TestCase):
    """验证模块隔离矩阵与 DomainRegistry 零碰撞"""

    def tearDown(self) -> None:
        try:
            from fastapi import APIRouter
            from app.core.module_registry import module_registry
            from app.modules.registry_bootstrap import register_all_modules

            register_all_modules(enabled_modules="*", reset=True)
            module_registry.bootstrap_api(APIRouter())
        except ModuleNotFoundError:
            pass

    def test_domain_registry_zero_collision_and_route_isolation(self):
        try:
            from app.main import create_app
            from app.modules.ai_platform.domain_registry import domain_registry
        except ModuleNotFoundError as exc:
            self.skipTest(f"当前 Python 环境缺少第三方依赖（{exc.name}），跳过 FastAPI 启动校验")

        # 1. 全量启动：test_plan(api_testing) 与 tm_plan/suite/test_case(test_management) 零覆盖
        app_full = create_app(enabled_modules="*")
        paths_full = set(app_full.openapi()["paths"].keys())
        self.assertIn("/api/v1/tm/overview/action-queue", paths_full)
        self.assertIn("/api/v1/tm/overview/delivery-radar", paths_full)
        self.assertIn("/api/v1/tm/overview/insights", paths_full)
        self.assertIn("/api/v1/test-cases/batch/paste", paths_full)
        self.assertIn("/api/v1/test-cases/from-defect", paths_full)
        self.assertIn("/api/v1/test-cases/case-sets", paths_full)
        self.assertIn("/api/v1/execution-suites", paths_full)
        self.assertIn("/api/v1/test-suites", paths_full)

        p_api_plan = domain_registry.get("test_plan")
        p_tm_plan = domain_registry.get("tm_plan")
        p_suite = domain_registry.get("suite")
        p_case = domain_registry.get("test_case")
        self.assertIsNotNone(p_api_plan)
        self.assertIsNotNone(p_tm_plan)
        self.assertIsNotNone(p_suite)
        self.assertIsNotNone(p_case)
        self.assertNotEqual(p_api_plan.entity_type, p_tm_plan.entity_type)
        self.assertEqual(domain_registry.get("execution_suite"), p_suite)

        # 2. 关闭 api_testing，仅开 test_management：/execution-suites 仍可用，/test-suites 卸载
        app_tm_only = create_app(enabled_modules="infra,iam,config_center,notification_center,projects,test_management")
        paths_tm = set(app_tm_only.openapi()["paths"].keys())
        self.assertTrue(any(p.startswith("/api/v1/execution-suites") for p in paths_tm))
        self.assertTrue(any(p.startswith("/api/v1/tm/overview") for p in paths_tm))
        self.assertFalse(any(p.startswith("/api/v1/test-suites") for p in paths_tm))

        # 3. 关闭 test_management，仅开 api_testing：/test-suites 仍可用，/execution-suites 卸载
        app_at_only = create_app(enabled_modules="infra,iam,config_center,notification_center,projects,api_testing")
        paths_at = set(app_at_only.openapi()["paths"].keys())
        self.assertTrue(any(p.startswith("/api/v1/test-suites") for p in paths_at))
        self.assertFalse(any(p.startswith("/api/v1/execution-suites") for p in paths_at))


if __name__ == "__main__":
    unittest.main()
