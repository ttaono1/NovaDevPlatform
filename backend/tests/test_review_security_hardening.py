"""
全量模块化深度代码检视（7 高危 🔴 + 6 中危 🟡）专项回归验收单测
"""

from __future__ import annotations

import importlib.util
import inspect
import sys
import unittest
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_ROOT.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))


def _make_user(
    *,
    username: str = "tester",
    is_superuser: bool = False,
    permissions: list[str] | None = None,
    tenant_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=user_id or uuid.uuid4(),
        tenant_id=tenant_id or uuid.uuid4(),
        username=username,
        full_name=username,
        email=f"{username}@example.com",
        is_superuser=is_superuser,
        is_active=True,
        status="active",
        all_permissions=list(permissions or []),
        groups=[],
    )


class _FakeAsyncRedis:
    def __init__(self) -> None:
        self._store: dict[str, str] = {}

    async def set(self, key: str, value: str, *, ex: int | None = None) -> bool:
        self._store[key] = str(value)
        return True

    async def get(self, key: str):
        return self._store.get(key)


class TestReviewSecurityHardening(unittest.IsolatedAsyncioTestCase):
    # ==================== 🔴 #1 + 🟡 #6: IAM 提权与部门租户校验 ====================

    async def test_iam_blocks_privilege_escalation_and_cross_tenant_department(self):
        from fastapi import HTTPException
        from app.modules.iam import service as iam_service

        tid = uuid.uuid4()
        normal_admin = _make_user(username="mgr", is_superuser=False, permissions=["sys:user:edit"], tenant_id=tid)
        target_super = _make_user(username="super2", is_superuser=True, tenant_id=tid)
        target_normal = _make_user(username="dev1", is_superuser=False, tenant_id=tid)
        target_builtin = _make_user(username="admin", is_superuser=True, tenant_id=tid)
        super_actor = _make_user(username="root", is_superuser=True, tenant_id=tid)

        fake_db = MagicMock()
        empty_res = MagicMock()
        empty_res.scalars.return_value.first.return_value = None
        fake_db.execute = AsyncMock(return_value=empty_res)

        # 1. 非超管不能创建超管
        with self.assertRaises(HTTPException) as ctx:
            await iam_service.create_tenant_user(
                fake_db,
                actor=normal_admin,  # type: ignore[arg-type]
                username="evil_super",
                email="evil@example.com",
                password="Password123",
                is_superuser=True,
            )
        self.assertEqual(ctx.exception.status_code, 403)

        # 2. 非超管不能将普通用户或自己提升为超管
        with patch.object(iam_service, "get_tenant_user", new=AsyncMock(return_value=target_normal)):
            with self.assertRaises(HTTPException) as ctx2:
                await iam_service.update_tenant_user(
                    fake_db,
                    actor=normal_admin,  # type: ignore[arg-type]
                    user_id=target_normal.id,
                    update_data={"is_superuser": True},
                )
            self.assertEqual(ctx2.exception.status_code, 403)

        # 3. 非超管不能编辑 / 重置密码 / 踢下线 / 离职 / 删除超管或 admin
        for target in (target_super, target_builtin):
            with patch.object(iam_service, "get_tenant_user", new=AsyncMock(return_value=target)):
                with self.assertRaises(HTTPException) as c_upd:
                    await iam_service.update_tenant_user(
                        fake_db,
                        actor=normal_admin,  # type: ignore[arg-type]
                        user_id=target.id,
                        update_data={"full_name": "hacked"},
                    )
                self.assertEqual(c_upd.exception.status_code, 403)

                with self.assertRaises(HTTPException) as c_rst:
                    await iam_service.reset_user_password(
                        fake_db,
                        actor=normal_admin,  # type: ignore[arg-type]
                        user_id=target.id,
                        new_password="NewPassword123",
                    )
                self.assertEqual(c_rst.exception.status_code, 403)

                with self.assertRaises(HTTPException) as c_kick:
                    await iam_service.force_logout_user(
                        fake_db,
                        actor=normal_admin,  # type: ignore[arg-type]
                        user_id=target.id,
                    )
                self.assertEqual(c_kick.exception.status_code, 403)

                with self.assertRaises(HTTPException) as c_off:
                    await iam_service.offboard_user(
                        fake_db,
                        actor=normal_admin,  # type: ignore[arg-type]
                        user_id=target.id,
                    )
                self.assertEqual(c_off.exception.status_code, 403)

                with self.assertRaises(HTTPException) as c_del:
                    await iam_service.delete_tenant_user(
                        fake_db,
                        actor=normal_admin,  # type: ignore[arg-type]
                        user_id=target.id,
                    )
                self.assertEqual(c_del.exception.status_code, 403)

        # 4. 超管也不允许取消内置 admin 超管身份或停用 admin
        with patch.object(iam_service, "get_tenant_user", new=AsyncMock(return_value=target_builtin)):
            with self.assertRaises(HTTPException) as c_demote:
                await iam_service.update_tenant_user(
                    fake_db,
                    actor=super_actor,  # type: ignore[arg-type]
                    user_id=target_builtin.id,
                    update_data={"is_superuser": False},
                )
            self.assertEqual(c_demote.exception.status_code, 400)

        # 5. 🟡 #6: 绑定不存在或跨租户的 department_id 必须被拒绝
        with self.assertRaises(HTTPException) as c_dept:
            await iam_service.create_tenant_user(
                fake_db,
                actor=super_actor,  # type: ignore[arg-type]
                username="dept_user",
                email="dept@example.com",
                password="Password123",
                department_id=uuid.uuid4(),
            )
        self.assertEqual(c_dept.exception.status_code, 400)

    # ==================== 🔴 #2: config_center 读写分离与跨租户 KV 锁 ====================

    def test_config_center_read_write_rbac_and_tenant_scope_lock(self):
        from fastapi import HTTPException
        from app.modules.config_center.kv_service import _normalize_scope
        from app.modules.config_center.sections_api import _require_config_read, _require_config_write

        readonly_user = _make_user(permissions=["config:ai:view"])
        editor_user = _make_user(permissions=["config:ai:edit"])

        # 只读权限仅可读，不可写
        _require_config_read(readonly_user)  # type: ignore[arg-type]
        with self.assertRaises(HTTPException) as ctx:
            _require_config_write(readonly_user)  # type: ignore[arg-type]
        self.assertEqual(ctx.exception.status_code, 403)

        # 编辑权限可读可写
        _require_config_read(editor_user)  # type: ignore[arg-type]
        _require_config_write(editor_user)  # type: ignore[arg-type]

        # 非超管禁止跨租户覆写 tenant 级 KV
        my_tid = uuid.uuid4()
        other_tid = uuid.uuid4()
        self.assertEqual(_normalize_scope("tenant", None, my_tid, is_superuser=False), ("tenant", str(my_tid)))
        self.assertEqual(_normalize_scope("tenant", str(my_tid), my_tid, is_superuser=False), ("tenant", str(my_tid)))
        with self.assertRaises(PermissionError):
            _normalize_scope("tenant", str(other_tid), my_tid, is_superuser=False)

    # ==================== 🔴 #4: 离职交接事件站内信补齐 commit ====================

    async def test_offboard_handover_commits_after_notifications(self):
        from app.modules.iam.events import UserOffboardedEvent
        from app.modules.work_items.events import _on_user_offboarded_handover_defects

        tid = uuid.uuid4()
        off_uid = uuid.uuid4()
        handover_uid = uuid.uuid4()
        actor_uid = uuid.uuid4()

        fake_defect = SimpleNamespace(id=uuid.uuid4(), status="处理中", assignees=[SimpleNamespace(id=off_uid)])
        fake_handover_user = SimpleNamespace(id=handover_uid, full_name="接棒人", username="handover")

        def _make_mock_db():
            db = MagicMock()
            closed_res = MagicMock()
            closed_res.scalars.return_value.all.return_value = ["已关闭"]
            defects_res = MagicMock()
            defects_res.scalars.return_value.all.return_value = [fake_defect]
            db.execute = AsyncMock(side_effect=[closed_res, defects_res])
            db.get = AsyncMock(return_value=fake_handover_user)
            db.add = MagicMock()
            db.commit = AsyncMock()
            cm = AsyncMock()
            cm.__aenter__.return_value = db
            cm.__aexit__.return_value = None
            return db, cm

        # 分支 1：有交接人（转派 commit 1 次 + 通知 commit 1 次 = 2 次）
        db1, cm1 = _make_mock_db()
        with patch("app.modules.work_items.events.async_session_factory", return_value=cm1), patch(
            "app.modules.notification_center.facade.notification_center.send",
            new=AsyncMock(return_value={"in_app": 1}),
        ):
            await _on_user_offboarded_handover_defects(
                UserOffboardedEvent(
                    tenant_id=tid,
                    user_id=off_uid,
                    username="alice",
                    full_name="Alice",
                    actor_id=actor_uid,
                    actor_name="Admin",
                    handover_to_user_id=handover_uid,
                )
            )
        self.assertEqual(db1.commit.await_count, 2)

        # 分支 2：无交接人（管理员待转派提醒后 commit 1 次）
        db2, cm2 = _make_mock_db()
        with patch("app.modules.work_items.events.async_session_factory", return_value=cm2), patch(
            "app.modules.notification_center.facade.notification_center.send",
            new=AsyncMock(return_value={"in_app": 1}),
        ):
            await _on_user_offboarded_handover_defects(
                UserOffboardedEvent(
                    tenant_id=tid,
                    user_id=off_uid,
                    username="alice",
                    full_name="Alice",
                    actor_id=actor_uid,
                    actor_name="Admin",
                    handover_to_user_id=None,
                )
            )
        self.assertEqual(db2.commit.await_count, 1)

    # ==================== 🔴 #5 + 🔴 #6 + 🟡 #2: 缺陷 RBAC、关联 IDOR 与 Savepoint ====================

    def test_defect_crud_and_links_enforce_rbac_permissions(self):
        from fastapi.params import Depends
        from app.modules.work_items.defects.api import crud, links

        def _extract_dep_closure_perm(fn) -> str | None:
            sig = inspect.signature(fn)
            dep = sig.parameters["current_user"].default
            self.assertIsInstance(dep, Depends)
            dep_fn = dep.dependency
            if dep_fn and dep_fn.__closure__:
                for cell in dep_fn.__closure__:
                    val = cell.cell_contents
                    if isinstance(val, str) and val.startswith("defect:"):
                        return val
            return None

        for fn in (
            crud.create_defect,
            crud.update_defect,
            crud.batch_update_defects,
            crud.upload_defect_attachment,
            links.create_defect_link,
            links.remove_defect_link,
        ):
            self.assertEqual(_extract_dep_closure_perm(fn), "defect:list:edit", f"{fn.__name__} 缺少 defect:list:edit")

        self.assertEqual(_extract_dep_closure_perm(crud.delete_defect), "defect:list:delete")

    async def test_link_service_savepoint_and_scoped_delete_idor_guard(self):
        from sqlalchemy.exc import IntegrityError
        from app.modules.work_items.shared.link_service import create_link, delete_link

        tid = uuid.uuid4()
        did = uuid.uuid4()
        target_id = uuid.uuid4()
        existing_link = SimpleNamespace(id=uuid.uuid4())

        # 1. 🟡 #2: auto_commit=False 时 IntegrityError 只回滚 Savepoint，绝不调 db.rollback()
        nested_entered = False

        @asynccontextmanager
        async def _fake_nested():
            nonlocal nested_entered
            nested_entered = True
            yield

        first_res = MagicMock()
        first_res.scalars.return_value.first.return_value = None
        second_res = MagicMock()
        second_res.scalars.return_value.first.return_value = existing_link

        fake_db = MagicMock()
        fake_db.execute = AsyncMock(side_effect=[first_res, second_res])
        fake_db.begin_nested = _fake_nested
        fake_db.add = MagicMock()
        fake_db.flush = AsyncMock(side_effect=IntegrityError("dup", {}, Exception("unique")))
        fake_db.rollback = AsyncMock()
        fake_db.commit = AsyncMock()

        res = await create_link(
            fake_db,
            tenant_id=tid,
            source_type="defect",
            source_id=did,
            target_type="test_case",
            target_id=target_id,
            auto_commit=False,
        )
        self.assertTrue(nested_entered)
        self.assertIs(res, existing_link)
        fake_db.rollback.assert_not_awaited()
        fake_db.commit.assert_not_awaited()

        # 2. 🔴 #5: delete_link 传入 entity_type/entity_id 时在 SQL 中强制校验归属
        captured_stmt = []
        del_res = MagicMock()
        del_res.scalars.return_value.first.return_value = None

        async def _capture_exec(stmt):
            captured_stmt.append(str(stmt))
            return del_res

        fake_db2 = MagicMock()
        fake_db2.execute = _capture_exec
        deleted = await delete_link(
            fake_db2,
            tenant_id=tid,
            link_id=uuid.uuid4(),
            entity_type="defect",
            entity_id=did,
            auto_commit=False,
        )
        self.assertFalse(deleted)
        self.assertEqual(len(captured_stmt), 1)
        sql_text = captured_stmt[0]
        self.assertIn("source_type", sql_text)
        self.assertIn("source_id", sql_text)
        self.assertIn("target_type", sql_text)
        self.assertIn("target_id", sql_text)

    # ==================== 🔴 #7: v85 迁移 + prompts 隔离 + AI 模型 api_key 脱敏 ====================

    async def test_v85_prompt_tenant_isolation_and_ai_model_api_key_masking(self):
        from fastapi import HTTPException
        from app.models.config import AIModelConfig
        from app.models.prompt import PromptTemplate
        from app.modules.config_center import settings_api

        # 1. v85 迁移规范
        mig_path = BACKEND_ROOT / "alembic" / "versions" / "v85_prompt_tenant_id.py"
        self.assertTrue(mig_path.is_file())
        spec = importlib.util.spec_from_file_location("v85_mod", mig_path)
        mod = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        self.assertEqual(mod.revision, "v85_prompt_tenant_id")
        self.assertLessEqual(len(mod.revision), 32)
        self.assertEqual(mod.down_revision, "v84_config_center_kv_dict")
        self.assertIn("tenant_id", PromptTemplate.__table__.c)

        # 2. GET /ai-models 绝不返回明文 api_key
        tid = uuid.uuid4()
        model_row = AIModelConfig(
            id=uuid.uuid4(),
            tenant_id=tid,
            name="GPT",
            provider="openai",
            model="gpt-4o",
            api_key="sk-secret-real-key-9876",
            base_url="https://api.openai.com/v1",
            temperature=0.7,
            max_tokens=4096,
            is_default_generate=False,
            is_default_review=False,
            is_default_ui_automation=False,
            is_default_global=True,
            status="connected",
        )
        list_res = MagicMock()
        list_res.scalars.return_value.all.return_value = [model_row]
        db = MagicMock()
        db.execute = AsyncMock(return_value=list_res)

        regular_user = _make_user(username="qa", is_superuser=False, permissions=["ai:generate:view"], tenant_id=tid)
        ai_admin = _make_user(username="ai_adm", is_superuser=False, permissions=["config:ai:view"], tenant_id=tid)

        regular_items = await settings_api.list_ai_models(db=db, current_user=regular_user)  # type: ignore[arg-type]
        self.assertEqual(regular_items[0].api_key, "")

        admin_items = await settings_api.list_ai_models(db=db, current_user=ai_admin)  # type: ignore[arg-type]
        self.assertEqual(admin_items[0].api_key, "****9876")
        self.assertNotIn("secret-real-key", admin_items[0].api_key)
        # 确认 ORM 原对象未被原地污染
        self.assertEqual(model_row.api_key, "sk-secret-real-key-9876")

        # 3. PUT /ai-models 传入空串或脱敏占位时不覆盖原密钥
        upd_res = MagicMock()
        upd_res.scalars.return_value.first.return_value = model_row
        db_upd = MagicMock()
        db_upd.execute = AsyncMock(return_value=upd_res)
        db_upd.commit = AsyncMock()
        db_upd.refresh = AsyncMock()
        updated = await settings_api.update_ai_model(
            model_id=str(model_row.id),
            data=settings_api.AIModelConfigCreate(
                name="GPT-Renamed",
                provider="openai",
                model="gpt-4o",
                api_key="****9876",
                base_url="https://api.openai.com/v1",
            ),
            db=db_upd,
            current_user=ai_admin,  # type: ignore[arg-type]
        )
        self.assertEqual(model_row.api_key, "sk-secret-real-key-9876")
        self.assertEqual(updated.api_key, "****9876")

        # 4. prompts 跨租户拦截 & 系统内置禁止删除
        other_tid = uuid.uuid4()
        other_prompt = PromptTemplate(
            id=uuid.uuid4(),
            tenant_id=other_tid,
            name="Other",
            type="generate",
            content="abc",
            is_system=False,
            is_deleted=False,
            updated_at=datetime.now(timezone.utc),
        )
        sys_prompt = PromptTemplate(
            id=uuid.uuid4(),
            tenant_id=None,
            name="System",
            type="generate",
            content="sys",
            is_system=True,
            is_deleted=False,
            updated_at=datetime.now(timezone.utc),
        )
        prompt_editor = _make_user(permissions=["config:prompt:edit", "config:prompt:delete"], tenant_id=tid)

        db_p = MagicMock()
        db_p.get = AsyncMock(return_value=other_prompt)
        with self.assertRaises(HTTPException) as c_other:
            await settings_api.update_prompt(
                prompt_id=str(other_prompt.id),
                data=settings_api.PromptTemplateCreate(name="X", type="generate", content="Y"),
                db=db_p,
                current_user=prompt_editor,  # type: ignore[arg-type]
            )
        self.assertEqual(c_other.exception.status_code, 404)

        db_p.get = AsyncMock(return_value=sys_prompt)
        with self.assertRaises(HTTPException) as c_sys_del:
            await settings_api.delete_prompt(
                prompt_id=str(sys_prompt.id),
                db=db_p,
                current_user=prompt_editor,  # type: ignore[arg-type]
            )
        self.assertEqual(c_sys_del.exception.status_code, 400)

        with self.assertRaises(HTTPException) as c_sys_upd:
            await settings_api.update_prompt(
                prompt_id=str(sys_prompt.id),
                data=settings_api.PromptTemplateCreate(name="Hack", type="generate", content="Y"),
                db=db_p,
                current_user=prompt_editor,  # type: ignore[arg-type]
            )
        self.assertEqual(c_sys_upd.exception.status_code, 403)

    # ==================== 🟡 #1: 同秒重登 Token 吊销边界 ====================

    async def test_token_revocation_same_second_relogin_allowed(self):
        from app.modules.iam import token_store

        fake_redis = _FakeAsyncRedis()
        uid = uuid.uuid4()
        await token_store.revoke_all_user_tokens(uid, now_ts=1700000000, redis_client=fake_redis)
        # 吊销前 1 秒的旧令牌失效
        self.assertTrue(await token_store.is_user_token_revoked(uid, 1699999999, redis_client=fake_redis))
        # 同秒内重置密码后立刻重新登录的新令牌放行
        self.assertFalse(await token_store.is_user_token_revoked(uid, 1700000000, redis_client=fake_redis))

    # ==================== 🟡 #3: 批量缺陷飞书 1v1 填满 recipients ====================

    async def test_batch_defect_external_populates_deduped_recipients(self):
        from app.modules.work_items.defects.notifications import handle_defect_batch_external
        from app.modules.work_items.events import DefectBatchAssignedEvent, DefectBatchItemSnapshot

        tid = uuid.uuid4()
        u1 = uuid.uuid4()
        u2 = uuid.uuid4()
        ev = DefectBatchAssignedEvent(
            tenant_id=tid,
            actor_id=uuid.uuid4(),
            actor_name="Admin",
            action_label="批量指派",
            items=(
                DefectBatchItemSnapshot(
                    defect_id=uuid.uuid4(),
                    defect_num="BUG-1",
                    title="T1",
                    severity="P1",
                    old_status="新建",
                    new_status="处理中",
                    project_id=uuid.uuid4(),
                    assignee_ids=(u1, u2),
                    assignee_changed=True,
                ),
                DefectBatchItemSnapshot(
                    defect_id=uuid.uuid4(),
                    defect_num="BUG-2",
                    title="T2",
                    severity="P2",
                    old_status="新建",
                    new_status="处理中",
                    project_id=uuid.uuid4(),
                    assignee_ids=(u2,),
                    assignee_changed=True,
                ),
            ),
        )
        fake_db = MagicMock()
        fake_db.commit = AsyncMock()
        cm = AsyncMock()
        cm.__aenter__.return_value = fake_db
        cm.__aexit__.return_value = None

        captured = []

        async def _capture_send(_db, msg):
            captured.append(msg)
            return {"feishu_dm": 2}

        with patch("app.modules.work_items.defects.notifications.async_session_factory", return_value=cm), patch(
            "app.modules.work_items.defects.notifications.notification_center.send",
            new=_capture_send,
        ):
            await handle_defect_batch_external(ev)

        self.assertEqual(len(captured), 1)
        self.assertEqual(list(captured[0].recipients), [u1, u2])

    # ==================== 🟡 #6: metrics 路由将 PermissionError 转为 403 ====================

    async def test_defect_metrics_converts_permission_error_to_403(self):
        from fastapi import HTTPException
        from app.modules.work_items.defects.api import metrics as metrics_api

        actor = _make_user()
        pid = uuid.uuid4()
        with patch.object(
            metrics_api.metrics_svc,
            "get_metrics_summary",
            new=AsyncMock(side_effect=PermissionError("无项目查看权限")),
        ):
            with self.assertRaises(HTTPException) as ctx:
                await metrics_api.get_metrics_summary(
                    project_id=pid,
                    current_user=actor,  # type: ignore[arg-type]
                    db=MagicMock(),
                )
            self.assertEqual(ctx.exception.status_code, 403)

    # ==================== 🔴 #3 + 🟡 #4 + 🟡 #5: 前端回归静态核查 ====================

    def test_frontend_security_and_navigation_hardening(self):
        user_store_src = (REPO_ROOT / "frontend" / "src" / "stores" / "user.ts").read_text(encoding="utf-8")
        self.assertIn("authApi.logout(oldRefresh, oldToken)", user_store_src)

        api_src = (REPO_ROOT / "frontend" / "src" / "api" / "index.ts").read_text(encoding="utf-8")
        self.assertIn("Authorization: `Bearer ${accessToken}`", api_src)
        self.assertIn("store.setToken(nextAccess, nextRefresh)", api_src)

        router_src = (REPO_ROOT / "frontend" / "src" / "router" / "index.ts").read_text(encoding="utf-8")
        self.assertIn("await ensureModuleRegistryLoaded()", router_src)
        self.assertNotIn("'/settings/groups'", router_src)
        self.assertNotIn("path: '/ai'", router_src)
        self.assertNotIn("path: '/tools'", router_src)
        self.assertIn("path: '/sys/groups'", router_src)
        self.assertIn("path: '/ai/generate'", router_src)
        self.assertIn("path: '/tools/scripts'", router_src)

        layout_src = (REPO_ROOT / "frontend" / "src" / "layouts" / "MainLayout.vue").read_text(encoding="utf-8")
        self.assertIn("'/sys/users'", layout_src)
        self.assertIn("'/sys/groups'", layout_src)
        self.assertIn("'/profile'", layout_src)
        self.assertIn("path.startsWith('/api-test/specialized-test')) return 'cases'", layout_src)


if __name__ == "__main__":
    unittest.main()
