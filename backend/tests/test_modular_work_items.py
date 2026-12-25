"""
Phase 0（精简底座）+ Phase 1（work_items 工作项域 · 一期缺陷独立模块化）验收单测

覆盖 v2.3 §6.4 全部验收清单：
1. AST 静态架构边界校验（work_items 非 models 层禁直连 Project/Version 及 L1 业务模型；notification_center 严禁反向导入 ai_platform 或任意 L1 模型）；
2. ENABLED_MODULES 双入口隔离（main.py + worker_main.py）：
   - 关闭 work_items 时：零 SQLAlchemy mapper 报错、无 /defects 路由、无缺陷调度任务、Worker 零缺陷提醒源；
   - 关闭 ai_platform 时：零报错、无 /ai-platform & /gw 路由、无 feishu_dm 通道且 notification_center.send 安全跳过、Worker 零 ai_platform 协程；
3. DomainEventBus 工程规范：拒绝活 ORM 对象、单订阅故障隔离、publish_background + drain 优雅完成；
4. 写入口收敛校验：work_items.facade 显式 (db, actor, ...) 无 FastAPI Depends，testops_tools / inbound_router 均经由 facade 落库；
5. work_item_links 迁移合规、UUID/Commit SHA 规范化与 DefectDeletedEvent 自动清理悬空关联；
6. 老路径 Shim 100% 兼容导出校验。
"""

from __future__ import annotations

import ast
import asyncio
import importlib.util
import inspect
import sys
import unittest
import uuid
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))


def _collect_imports(py_file: Path) -> set[str]:
    """使用 AST 提取文件的所有静态 import 模块名（含 Import 与 ImportFrom）"""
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


class TestPhase0And1ArchitectureBoundaries(unittest.TestCase):
    """验收项 1：AST 静态架构依赖边界"""

    def test_work_items_non_models_never_import_project_or_l1_models(self):
        work_items_root = BACKEND_ROOT / "app" / "modules" / "work_items"
        forbidden_prefixes = (
            "app.models.project",
            "app.models.version",
            "app.models.test_case",
            "app.models.test_plan",
            "app.models.test_execution",
            "app.models.api_test",
            "app.models.ui_",
        )
        violations: list[str] = []
        for py_file in sorted(work_items_root.rglob("*.py")):
            rel = py_file.relative_to(work_items_root).as_posix()
            # v2.3 §6.4 明确规定：过渡期仅允许 defects/models.py 保留字符串 relationship 给 DefectRead
            if rel == "defects/models.py":
                continue
            for mod in _collect_imports(py_file):
                if any(mod == p or mod.startswith(p + ".") or mod.startswith(p) for p in forbidden_prefixes):
                    violations.append(f"{rel} -> {mod}")
        self.assertEqual(violations, [], f"work_items 出现越界模型导入: {violations}")

    def test_notification_center_zero_import_of_ai_platform_or_l1_domains(self):
        nc_root = BACKEND_ROOT / "app" / "modules" / "notification_center"
        forbidden_prefixes = (
            "app.modules.ai_platform",
            "app.modules.work_items",
            "app.modules.projects",
            "app.models.defect",
            "app.models.project",
            "app.models.version",
            "app.models.test_case",
            "app.models.test_plan",
        )
        violations: list[str] = []
        for py_file in sorted(nc_root.rglob("*.py")):
            rel = py_file.relative_to(nc_root).as_posix()
            for mod in _collect_imports(py_file):
                if any(mod == p or mod.startswith(p + ".") for p in forbidden_prefixes):
                    violations.append(f"{rel} -> {mod}")
        self.assertEqual(violations, [], f"notification_center 破坏 L0 零反向依赖红线: {violations}")


class TestDualEntrypointAndModuleToggle(unittest.IsolatedAsyncioTestCase):
    """验收项 2：main.py 与 worker_main.py 的 ENABLED_MODULES 双向关停隔离"""

    def tearDown(self) -> None:
        # 恢复默认全量模块状态，避免污染后续其他单测文件
        from fastapi import APIRouter
        from app.core.module_registry import module_registry
        from app.modules.registry_bootstrap import register_all_modules

        register_all_modules(enabled_modules="*", reset=True)
        module_registry.bootstrap_api(APIRouter())

    async def test_disable_work_items_isolates_routes_scheduler_and_worker(self):
        from app.core.module_registry import module_registry
        from app.main import create_app
        from app.modules.infra.system_api import list_enabled_modules
        from app.modules.notification_center.facade import notification_center
        from app.worker_main import bootstrap_worker_loops

        only_without_work_items = "infra,iam,config_center,notification_center,projects,ai_platform"
        app = create_app(enabled_modules=only_without_work_items, reset_registry=True)

        paths = set(app.openapi()["paths"].keys())
        self.assertIn("/api/v1/system/modules", paths)
        self.assertTrue(any(p.startswith("/api/v1/ai-platform") for p in paths))
        self.assertTrue(any(p.startswith("/gw") for p in paths))
        self.assertFalse(
            any(p.startswith("/api/v1/defects") for p in paths),
            f"关闭 work_items 后仍发现缺陷路由: {[p for p in paths if 'defect' in p]}",
        )

        # /api/v1/system/modules 口径校验
        sys_info = await list_enabled_modules()
        self.assertNotIn("work_items", sys_info.enabled_codes)
        self.assertIn("ai_platform", sys_info.enabled_codes)

        # 调度器不注册 system_defect_todo_check
        fake_sched = _FakeSchedulerService()
        module_registry.bootstrap_schedulers(fake_sched)
        self.assertNotIn("system_defect_todo_check", fake_sched.scheduler.jobs)

        # 提醒数据源不含缺陷，且 Worker 装配后仍保持零缺陷提醒源
        self.assertEqual(
            [s.source_code for s in notification_center.list_reminder_sources()],
            [],
        )
        worker_loops = bootstrap_worker_loops(enabled_modules=only_without_work_items, reset_registry=True)
        loop_names = {name for name, _ in worker_loops}
        self.assertIn("feishu_ws", loop_names)
        self.assertIn("due_reminders", loop_names)
        self.assertIn("daily_digest", loop_names)
        self.assertEqual(
            [s.source_code for s in notification_center.list_reminder_sources()],
            [],
        )

    async def test_disable_ai_platform_isolates_routes_worker_and_feishu_dm(self):
        from app.core.module_registry import module_registry
        from app.main import create_app
        from app.modules.infra.system_api import list_enabled_modules
        from app.modules.notification_center.facade import notification_center
        from app.modules.notification_center.types import NotificationMessage
        from app.worker_main import bootstrap_worker_loops

        only_without_ai = "infra,iam,config_center,notification_center,projects,work_items"
        app = create_app(enabled_modules=only_without_ai, reset_registry=True)

        paths = set(app.openapi()["paths"].keys())
        self.assertIn("/api/v1/system/modules", paths)
        self.assertIn("/api/v1/defects", paths)
        self.assertIn("/api/v1/defects/{defect_id}/links", paths)
        self.assertIn("/api/v1/defects/config/states", paths)
        self.assertFalse(any(p.startswith("/api/v1/ai-platform") for p in paths))
        self.assertFalse(any(p.startswith("/gw") for p in paths))

        sys_info = await list_enabled_modules()
        self.assertIn("work_items", sys_info.enabled_codes)
        self.assertNotIn("ai_platform", sys_info.enabled_codes)

        # Phase 2A 升级：飞书 1v1 通道已下沉至 L0 原生提供（关闭 ai_platform 时仍独立可用），未知通道安全降级跳过
        from app.modules.notification_center.channels.feishu_dm import NativeFeishuDmChannelProvider

        self.assertTrue(notification_center.has_channel_provider("feishu_dm"))
        self.assertIsInstance(notification_center._providers["feishu_dm"], NativeFeishuDmChannelProvider)
        res = await notification_center.send(
            AsyncMock(),
            NotificationMessage(
                tenant_id=uuid.uuid4(),
                source="defect",
                event_type="defect_created",
                title="test",
                summary="safe fallback",
                recipients=(uuid.uuid4(),),
                channels=("unregistered_custom_channel",),
            ),
        )
        self.assertTrue(res["unregistered_custom_channel"]["skipped"])

        # work_items 仍正常注册调度任务与提醒源
        fake_sched = _FakeSchedulerService()
        module_registry.bootstrap_schedulers(fake_sched)
        self.assertIn("system_defect_todo_check", fake_sched.scheduler.jobs)
        self.assertIn(
            "work_items.defects",
            [s.source_code for s in notification_center.list_reminder_sources()],
        )

        # 关闭 ai_platform 后 Worker 不启动任何 ai_platform 协程
        worker_loops = bootstrap_worker_loops(enabled_modules=only_without_ai, reset_registry=True)
        self.assertEqual(worker_loops, [])


class TestDomainEventBusContract(unittest.IsolatedAsyncioTestCase):
    """验收项 3：EventBus 纯快照校验、故障隔离与托管后台任务 drain"""

    async def test_rejects_live_orm_instances(self):
        from app.core.event_bus import DomainEventBus

        bus = DomainEventBus()
        fake_orm = SimpleNamespace(_sa_instance_state=object())

        @dataclass(frozen=True)
        class BadFieldEvent:
            obj: object

        @dataclass(frozen=True)
        class BadListEvent:
            items: tuple[object, ...]

        with self.assertRaises(TypeError):
            await bus.publish(fake_orm)
        with self.assertRaises(TypeError):
            await bus.publish(BadFieldEvent(obj=fake_orm))
        with self.assertRaises(TypeError):
            await bus.publish(BadListEvent(items=(fake_orm,)))

    async def test_fault_isolation_and_background_drain(self):
        from app.core.event_bus import DomainEventBus

        @dataclass(frozen=True)
        class SampleEvent:
            value: str

        bus = DomainEventBus()
        seen: list[str] = []

        async def broken_handler(_evt: SampleEvent) -> None:
            raise RuntimeError("boom")

        async def healthy_sync_handler(evt: SampleEvent) -> None:
            seen.append(f"sync:{evt.value}")

        async def slow_bg_handler(evt: SampleEvent) -> None:
            await asyncio.sleep(0.02)
            seen.append(f"bg:{evt.value}")

        bus.subscribe(SampleEvent, broken_handler, background=False)
        bus.subscribe(SampleEvent, healthy_sync_handler, background=False)
        bus.subscribe(SampleEvent, slow_bg_handler, background=True)

        await bus.publish(SampleEvent(value="ok"))
        self.assertIn("sync:ok", seen)
        # 后台任务在 publish 返回瞬间尚未完成，经 drain 后必然完成
        await bus.drain(timeout=2.0)
        self.assertIn("bg:ok", seen)


class TestFacadeWriteConsistencyAndLinks(unittest.IsolatedAsyncioTestCase):
    """验收项 4 & 5 & 6：写入口统一、work_item_links 合规与删除清理、Shim 零回归"""

    def test_work_items_facade_signatures_are_fastapi_agnostic(self):
        from fastapi.params import Depends
        from app.modules.work_items import facade

        for fn_name in (
            "create_defect",
            "update_defect",
            "transition_defect",
            "batch_update_defects",
            "delete_defect",
            "add_comment",
        ):
            fn = getattr(facade, fn_name)
            sig = inspect.signature(fn)
            params = list(sig.parameters.values())
            self.assertGreaterEqual(len(params), 2, f"{fn_name} 参数不足")
            self.assertEqual(params[0].name, "db", f"{fn_name} 首参应为 db")
            self.assertEqual(params[1].name, "actor", f"{fn_name} 次参应为 actor")
            self.assertIn("auto_commit", sig.parameters, f"{fn_name} 应支持 auto_commit")
            for p in params:
                self.assertNotIsInstance(
                    p.default,
                    Depends,
                    f"{fn_name} 参数 {p.name} 不得耦合 FastAPI Depends",
                )

    def test_ai_and_feishu_write_paths_delegate_to_work_items_facade(self):
        testops_src = (
            BACKEND_ROOT / "app" / "modules" / "ai_platform" / "adapters" / "testops_tools.py"
        ).read_text(encoding="utf-8")
        inbound_src = (
            BACKEND_ROOT / "app" / "modules" / "ai_platform" / "im" / "inbound_router.py"
        ).read_text(encoding="utf-8")

        self.assertIn("from app.modules.work_items.facade import", testops_src)
        self.assertIn("create_defect(", testops_src)
        self.assertIn("transition_defect(", testops_src)
        self.assertNotIn("db.add(Defect(", testops_src)

        self.assertIn("from app.modules.work_items.facade import", inbound_src)
        self.assertIn("transition_defect(", inbound_src)
        self.assertNotIn("field_name=\"status\"", inbound_src)

    def test_work_item_links_schema_migration_and_id_normalization(self):
        from app.modules.work_items.shared.link_models import WorkItemLink
        from app.modules.work_items.shared.link_service import normalize_entity_id

        table = WorkItemLink.__table__
        self.assertEqual(table.name, "work_item_links")
        self.assertEqual(table.c.source_id.type.length, 128)
        self.assertEqual(table.c.target_id.type.length, 128)
        self.assertIn("source_project_id", table.c)
        self.assertIn("target_project_id", table.c)
        constraint_names = {c.name for c in table.constraints if c.name}
        self.assertIn("uq_work_item_links", constraint_names)
        index_names = {idx.name for idx in table.indexes}
        self.assertIn("ix_work_item_links_source", index_names)
        self.assertIn("ix_work_item_links_target", index_names)

        # Alembic 迁移文件校验（revision <= 32 字符且衔接 v81）
        mig_path = BACKEND_ROOT / "alembic" / "versions" / "v82_work_item_links.py"
        self.assertTrue(mig_path.exists())
        spec = importlib.util.spec_from_file_location("v82_work_item_links", mig_path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertLessEqual(len(mod.revision), 32)
        self.assertEqual(mod.down_revision, "v81_defect_comment_audit")

        # ID 规范化校验：UUID 转小写，Commit SHA 原样保留
        raw_uuid = "550E8400-E29B-41D4-A716-446655440000"
        self.assertEqual(normalize_entity_id(raw_uuid), raw_uuid.lower())
        sha = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
        self.assertEqual(normalize_entity_id(f"  {sha}  "), sha)
        with self.assertRaises(ValueError):
            normalize_entity_id("   ")

    async def test_defect_deleted_event_cleans_up_dangling_links(self):
        from app.core.event_bus import DomainEventBus
        from app.modules.work_items.events import DefectDeletedEvent, _on_defect_deleted_cleanup_links

        tid = uuid.uuid4()
        did = uuid.uuid4()
        mock_db = AsyncMock()
        mock_cm = AsyncMock()
        mock_cm.__aenter__.return_value = mock_db
        mock_cm.__aexit__.return_value = None

        bus = DomainEventBus()
        bus.subscribe(DefectDeletedEvent, _on_defect_deleted_cleanup_links, background=False)

        with patch("app.modules.work_items.events.async_session_factory", return_value=mock_cm), patch(
            "app.modules.work_items.shared.link_service.cleanup_links_for_entity",
            new=AsyncMock(return_value=2),
        ) as mock_cleanup:
            await bus.publish(DefectDeletedEvent(tenant_id=tid, defect_id=did, defect_num="BUG-001"))
            mock_cleanup.assert_awaited_once_with(
                mock_db,
                tenant_id=tid,
                entity_type="defect",
                entity_id=did,
                auto_commit=True,
            )

    def test_backward_compatible_shims_match_canonical_objects(self):
        from app.api.v1 import defect_config as legacy_cfg_api, defects as legacy_defects_api
        from app.domains.ai_adapters import defect_adapter as legacy_defect_adapter
        from app.domains.ai_adapters import kb_providers as legacy_kb
        from app.models import api_test_integration_config as legacy_feishu_cfg
        from app.models import defect as legacy_defect_models
        from app.modules.config_center import models as canonical_cfg_models
        from app.modules.work_items import ai_adapter as canonical_ai_adapter
        from app.modules.work_items.defects import api as canonical_defect_api
        from app.modules.work_items.defects import models as canonical_defect_models
        from app.modules.work_items.defects import schemas as canonical_defect_schemas
        from app.schemas import defect as legacy_defect_schemas

        self.assertIs(legacy_defect_models.Defect, canonical_defect_models.Defect)
        self.assertIs(legacy_defect_models.DefectComment, canonical_defect_models.DefectComment)
        self.assertIs(legacy_defect_schemas.DefectRead, canonical_defect_schemas.DefectRead)
        self.assertIs(
            legacy_feishu_cfg.FeishuIntegrationConfig,
            canonical_cfg_models.FeishuIntegrationConfig,
        )
        self.assertIs(legacy_defect_adapter.DEFECT_PROVIDER, canonical_ai_adapter.DEFECT_PROVIDER)
        self.assertIs(legacy_kb.DEFECT_KB_PROVIDER, canonical_ai_adapter.DEFECT_KB_PROVIDER)
        self.assertIs(legacy_defects_api.router, canonical_defect_api.defects_router)
        self.assertIs(legacy_cfg_api.router, canonical_defect_api.config_router)


if __name__ == "__main__":
    unittest.main()
