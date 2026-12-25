"""
Phase 5 深度收尾专项单测（覆盖第 2、3、4、5 项）：
1. config_center：v84_config_center_kv_dict 迁移规范、三级 KV 继承与加密脱敏、路由挂载；
2. AI 适配器全量下沉：各业务域按 ENABLED_MODULES 自主注册实体/知识源/草稿处理器，projects/ai_adapter 零直连 Defect ORM；
3. IAM 治理收尾：User.projects 为 lazy="noload"（消除每请求隐式查表）、注册模式（open/invite_only/closed）策略与 CSV 导出路由；
4. 垫片清理回归：backend/app/api/v1 与前端旧 src/api/* 垫片全部退役。
"""

from __future__ import annotations

import ast
import importlib.util
import sys
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_ROOT.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))


class TestPhase5DepthAndCleanup(unittest.IsolatedAsyncioTestCase):
    def tearDown(self) -> None:
        from fastapi import APIRouter
        from app.core.module_registry import module_registry
        from app.modules.ai_platform.adapters.registry import domain_registry
        from app.modules.registry_bootstrap import register_all_modules

        domain_registry.clear()
        register_all_modules(enabled_modules="*", reset=True)
        module_registry.bootstrap_api(APIRouter())

    def test_v84_migration_metadata_and_models(self):
        mig_path = BACKEND_ROOT / "alembic" / "versions" / "v84_config_center_kv_dict.py"
        self.assertTrue(mig_path.is_file())
        spec = importlib.util.spec_from_file_location("v84_mod", mig_path)
        mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        self.assertEqual(mod.revision, "v84_config_center_kv_dict")
        self.assertLessEqual(len(mod.revision), 32)
        self.assertEqual(mod.down_revision, "v83_iam_governance_notify")

        from app.modules.config_center.kv_models import ConfigDictionary, ConfigKVSetting

        self.assertEqual(ConfigKVSetting.__table__.name, "config_kv_settings")
        self.assertEqual(ConfigDictionary.__table__.name, "config_dictionaries")

    def test_user_projects_relationship_is_not_eager_and_shims_retired(self):
        from sqlalchemy.orm import class_mapper
        from app.models.user import User

        prop = class_mapper(User).relationships["projects"]
        self.assertNotEqual(prop.lazy, "selectin", "User.projects 不得使用 selectin 避免每请求额外扫 projects 表")

        self.assertFalse((BACKEND_ROOT / "app" / "api" / "v1").exists())
        fe_api_dir = REPO_ROOT / "frontend" / "src" / "api"
        remaining_ts = sorted(p.name for p in fe_api_dir.glob("*.ts"))
        self.assertEqual(remaining_ts, ["index.ts"], f"frontend/src/api 应仅保留 index.ts: {remaining_ts}")

    def test_projects_ai_adapter_never_imports_defect_orm(self):
        adapter_path = BACKEND_ROOT / "app" / "modules" / "projects" / "ai_adapter.py"
        tree = ast.parse(adapter_path.read_text(encoding="utf-8"))
        imports: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.add(node.module)
        self.assertFalse(any("models.defect" in m or "defects.models" in m for m in imports))

    def test_ai_adapters_self_register_strictly_by_enabled_modules(self):
        from fastapi import APIRouter
        from app.core.module_registry import module_registry
        from app.modules.ai_platform.adapters.registry import domain_registry
        from app.modules.registry_bootstrap import register_all_modules

        # 仅开 ai_platform（不开 projects / work_items / test_management / api_testing）
        domain_registry.clear()
        register_all_modules(
            enabled_modules="infra,iam,config_center,notification_center,ai_platform",
            reset=True,
        )
        module_registry.bootstrap_api(APIRouter())
        self.assertIsNone(domain_registry.get_entity_provider("project"))
        self.assertIsNone(domain_registry.get_entity_provider("defect"))
        self.assertIsNone(domain_registry.get_entity_provider("requirement"))
        self.assertIsNone(domain_registry.get_entity_provider("test_plan"))
        self.assertIsNotNone(domain_registry.get_kb_provider("scope_memory"))
        self.assertIsNotNone(domain_registry.get_kb_provider("code_repo"))

        # 全量开启时各域自主注册齐备
        domain_registry.clear()
        register_all_modules(enabled_modules="*", reset=True)
        module_registry.bootstrap_api(APIRouter())
        for etype in ("defect", "project", "requirement", "test_plan", "execution", "suite"):
            self.assertIsNotNone(domain_registry.get_entity_provider(etype), f"缺失实体适配器: {etype}")
        for kb_type in ("defect", "requirement", "scope_memory", "code_repo"):
            self.assertIsNotNone(domain_registry.get_kb_provider(kb_type), f"缺失知识源: {kb_type}")

    async def test_config_center_kv_three_level_inheritance_and_secret_masking(self):
        from app.core.security import encrypt_secret
        from app.modules.config_center.kv_models import ConfigKVSetting
        from app.modules.config_center.kv_service import SECRET_MASK, resolve_kv

        tid = uuid.uuid4()
        pid = uuid.uuid4()
        plat_row = ConfigKVSetting(scope_type="platform", scope_id="", key="iam.registration_mode", value_json="open", is_secret=False)
        tenant_row = ConfigKVSetting(scope_type="tenant", scope_id=str(tid), key="iam.registration_mode", value_json="invite_only", is_secret=False)
        proj_row = ConfigKVSetting(scope_type="project", scope_id=str(pid), key="iam.registration_mode", value_json="closed", is_secret=False)

        fake_result = MagicMock()
        fake_result.scalars.return_value.all.return_value = [plat_row, tenant_row, proj_row]
        fake_db = MagicMock()
        fake_db.execute = AsyncMock(return_value=fake_result)

        # project 优先覆盖 tenant 和 platform
        r_proj = await resolve_kv(fake_db, "iam.registration_mode", tenant_id=tid, project_id=pid)
        self.assertEqual(r_proj["value"], "closed")
        self.assertEqual(r_proj["matched_scope"], "project")

        # 不传 project_id 时命中 tenant
        r_ten = await resolve_kv(fake_db, "iam.registration_mode", tenant_id=tid)
        self.assertEqual(r_ten["value"], "invite_only")
        self.assertEqual(r_ten["matched_scope"], "tenant")

        # 敏感参数默认脱敏、reveal_secret=True 解密原值
        sec_row = ConfigKVSetting(
            scope_type="tenant",
            scope_id=str(tid),
            key="iam.invite_code",
            is_secret=True,
            encrypted_value=encrypt_secret("NOVA-2026"),
        )
        fake_result.scalars.return_value.all.return_value = [sec_row]
        r_masked = await resolve_kv(fake_db, "iam.invite_code", tenant_id=tid, reveal_secret=False)
        r_plain = await resolve_kv(fake_db, "iam.invite_code", tenant_id=tid, reveal_secret=True)
        self.assertEqual(r_masked["value"], SECRET_MASK)
        self.assertEqual(r_plain["value"], "NOVA-2026")

    async def test_iam_registration_policy_blocks_closed_and_bad_invite_code(self):
        from fastapi import HTTPException
        from app.modules.iam.auth_api import RegisterRequest, register

        req = SimpleNamespace(headers={}, client=SimpleNamespace(host="127.0.0.1"))
        payload = RegisterRequest(username="newuser", email="new@example.com", password="Password123!")

        with patch("app.modules.config_center.kv_service.get_effective_kv", new=AsyncMock(return_value="closed")):
            with self.assertRaises(HTTPException) as ctx:
                await register(request=req, payload=payload, db=MagicMock())  # type: ignore[arg-type]
            self.assertEqual(ctx.exception.status_code, 403)

        # invite_only 模式：错误邀请码必须被拒绝
        async def _fake_kv(_db, key, **_kwargs):
            if key == "iam.registration_mode":
                return "invite_only"
            if key == "iam.invite_code":
                return "SECRET-CODE"
            return None

        with patch("app.modules.config_center.kv_service.get_effective_kv", new=AsyncMock(side_effect=_fake_kv)):
            with self.assertRaises(HTTPException) as ctx2:
                await register(
                    request=req,
                    payload=RegisterRequest(
                        username="newuser",
                        email="new@example.com",
                        password="Password123!",
                        invite_code="WRONG",
                    ),
                    db=MagicMock(),  # type: ignore[arg-type]
                )
            self.assertEqual(ctx2.exception.status_code, 403)

    def test_new_phase5_routes_mounted(self):
        from app.main import create_app

        app = create_app(enabled_modules="*", reset_registry=True)
        paths = set(app.openapi()["paths"].keys())
        for p in (
            "/api/v1/config-center/sections",
            "/api/v1/config-center/modules",
            "/api/v1/config-center/kv",
            "/api/v1/config-center/kv/resolve",
            "/api/v1/config-center/dictionaries",
            "/api/v1/auth/registration-policy",
            "/api/v1/iam/users/export",
        ):
            self.assertIn(p, paths, f"缺失路由: {p}")


if __name__ == "__main__":
    unittest.main()
