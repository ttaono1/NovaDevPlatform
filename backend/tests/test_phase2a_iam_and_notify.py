"""
Phase 2A（底座实用补强：IAM 认证安全与账号治理 + 全链路鉴权堵漏 + 独立多通道通知中心）专项验收单测
"""

from __future__ import annotations

import ast
import importlib.util
import inspect
import sys
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))


def _collect_imports(py_file: Path) -> set[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    mods: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                mods.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            mods.add(node.module)
    return mods


class _FakeAsyncRedis:
    """轻量异步内存 Redis 模拟，用于单测验证吊销/防爆破/去重逻辑"""

    def __init__(self) -> None:
        self._store: dict[str, tuple[str, float | None]] = {}

    def _evict_if_expired(self, key: str) -> None:
        item = self._store.get(key)
        if item and item[1] is not None and time.monotonic() >= item[1]:
            self._store.pop(key, None)

    async def set(self, key: str, value: str, *, nx: bool = False, ex: int | None = None):
        self._evict_if_expired(key)
        if nx and key in self._store:
            return False
        exp = time.monotonic() + ex if ex else None
        self._store[key] = (str(value), exp)
        return True

    async def get(self, key: str):
        self._evict_if_expired(key)
        item = self._store.get(key)
        return item[0] if item else None

    async def incr(self, key: str) -> int:
        self._evict_if_expired(key)
        cur = int(self._store[key][0]) if key in self._store else 0
        exp = self._store[key][1] if key in self._store else None
        cur += 1
        self._store[key] = (str(cur), exp)
        return cur

    async def expire(self, key: str, ex: int) -> bool:
        self._evict_if_expired(key)
        if key not in self._store:
            return False
        val, _ = self._store[key]
        self._store[key] = (val, time.monotonic() + ex)
        return True

    async def ttl(self, key: str) -> int:
        self._evict_if_expired(key)
        item = self._store.get(key)
        if not item:
            return -2
        if item[1] is None:
            return -1
        return max(0, int(item[1] - time.monotonic()))

    async def delete(self, *keys: str) -> int:
        removed = 0
        for k in keys:
            if k in self._store:
                del self._store[k]
                removed += 1
        return removed


class TestPhase2AIamAndNotifyBoundaries(unittest.TestCase):
    """边界与迁移合规校验"""

    def test_l0_iam_and_notification_center_zero_import_of_ai_or_l1(self):
        forbidden = (
            "app.modules.ai_platform",
            "app.modules.work_items",
            "app.modules.projects",
            "app.models.defect",
            "app.models.project",
            "app.models.test_case",
            "app.models.test_plan",
        )
        violations: list[str] = []
        for sub in ("iam", "notification_center"):
            root = BACKEND_ROOT / "app" / "modules" / sub
            for py_file in sorted(root.rglob("*.py")):
                rel = f"{sub}/{py_file.relative_to(root).as_posix()}"
                for mod in _collect_imports(py_file):
                    if any(mod == p or mod.startswith(p + ".") for p in forbidden):
                        violations.append(f"{rel} -> {mod}")
        self.assertEqual(violations, [], f"L0 模块违反零反向依赖红线: {violations}")

    def test_v83_migration_revision_and_tables(self):
        mig_path = BACKEND_ROOT / "alembic" / "versions" / "v83_iam_governance_notify.py"
        self.assertTrue(mig_path.exists())
        spec = importlib.util.spec_from_file_location("v83_iam_governance_notify", mig_path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertLessEqual(len(mod.revision), 32)
        self.assertEqual(mod.down_revision, "v82_work_item_links")

        from app.models.user import User
        from app.modules.iam.models import IAMDepartment, IAMLoginAudit, IAMUserIdentity
        from app.modules.notification_center.models import NotificationDeliveryLog

        for col in ("status", "must_change_password", "department_id", "job_title", "last_login_ip", "offboarded_at"):
            self.assertIn(col, User.__table__.c)
        self.assertEqual(IAMDepartment.__table__.name, "iam_departments")
        self.assertEqual(IAMUserIdentity.__table__.name, "iam_user_identities")
        self.assertEqual(IAMLoginAudit.__table__.name, "iam_login_audits")
        self.assertEqual(NotificationDeliveryLog.__table__.name, "notification_delivery_logs")

    def test_dashboard_settings_and_users_endpoints_all_require_auth(self):
        from fastapi.params import Depends
        from app.modules.config_center import settings_api
        from app.modules.iam import users_api as users
        from app.modules.infra import dashboard_api as dashboard

        def _has_current_user_dep(fn) -> bool:
            sig = inspect.signature(fn)
            for name, p in sig.parameters.items():
                if name == "current_user" and isinstance(p.default, Depends):
                    return True
            return False

        for fn in (dashboard.get_dashboard_stats, dashboard.get_recent_executions):
            self.assertTrue(_has_current_user_dep(fn), f"dashboard.{fn.__name__} 缺少登录鉴权")

        for fn in (
            settings_api.list_ai_models,
            settings_api.create_ai_model,
            settings_api.update_ai_model,
            settings_api.delete_ai_model,
            settings_api.test_ai_model,
            settings_api.set_default_generate,
            settings_api.set_default_review,
            settings_api.set_default_ui,
            settings_api.set_default_global,
            settings_api.list_prompts,
            settings_api.create_prompt,
            settings_api.update_prompt,
            settings_api.delete_prompt,
            settings_api.set_default_prompt,
            settings_api.list_notifications,
            settings_api.create_notification,
            settings_api.update_notification,
            settings_api.delete_notification,
            settings_api.test_notification,
        ):
            self.assertTrue(_has_current_user_dep(fn), f"settings_api.{fn.__name__} 缺少鉴权依赖")

        for fn in (users.list_users, users.get_user, users.update_user, users.delete_user):
            self.assertTrue(_has_current_user_dep(fn), f"users.{fn.__name__} 缺少鉴权依赖")

        # 回归防呆：PromptTemplate 已通过 v85_prompt_tenant_id 补齐 tenant_id 列并在 settings_api 启用租户隔离
        from app.models.prompt import PromptTemplate

        self.assertIn("tenant_id", PromptTemplate.__table__.c)
        settings_src = (
            BACKEND_ROOT / "app" / "modules" / "config_center" / "settings_api.py"
        ).read_text(encoding="utf-8")
        self.assertIn("PromptTemplate.tenant_id", settings_src)


class TestPhase2ASecurityAndMultiChannel(unittest.IsolatedAsyncioTestCase):
    """JWT 双令牌、Redis 吊销/防爆破、多通道通知去重、离职事件订阅与路由验收"""

    async def test_jwt_dual_tokens_and_redis_revocation_and_lockout(self):
        from jose import jwt
        from app.core.config import settings
        from app.core.security import create_access_token, create_refresh_token, decode_access_token, decode_token
        from app.modules.iam import token_store

        uid = uuid.uuid4()
        tid = uuid.uuid4()
        acc = create_access_token(uid, tenant_id=tid)
        ref = create_refresh_token(uid, tenant_id=tid)

        acc_payload = decode_access_token(acc)
        self.assertIsNotNone(acc_payload)
        self.assertEqual(acc_payload["typ"], "access")
        self.assertEqual(acc_payload["tid"], str(tid))
        self.assertTrue(acc_payload.get("jti"))

        # refresh token 不得当作 access token 使用
        self.assertIsNone(decode_access_token(ref))
        ref_payload = decode_token(ref, expected_type="refresh")
        self.assertIsNotNone(ref_payload)
        self.assertEqual(ref_payload["typ"], "refresh")

        # 兼容无 typ 字段的存量旧 JWT
        legacy_jwt = jwt.encode(
            {"sub": str(uid), "exp": int(time.time()) + 3600},
            settings.secret_key,
            algorithm=settings.algorithm,
        )
        self.assertIsNotNone(decode_access_token(legacy_jwt))
        self.assertIsNone(decode_token(legacy_jwt, expected_type="refresh"))

        # Redis 吊销 + 全量踢下线 + 防爆破锁定
        fake_redis = _FakeAsyncRedis()
        self.assertFalse(await token_store.is_jti_revoked(acc_payload["jti"], redis_client=fake_redis))
        await token_store.revoke_jti(acc_payload["jti"], ttl_seconds=600, redis_client=fake_redis)
        self.assertTrue(await token_store.is_jti_revoked(acc_payload["jti"], redis_client=fake_redis))

        # 踢下线水位线校验
        iat = acc_payload["iat"]
        await token_store.revoke_all_user_tokens(uid, now_ts=iat + 1, redis_client=fake_redis)
        self.assertTrue(await token_store.is_user_token_revoked(uid, iat, redis_client=fake_redis))
        self.assertFalse(await token_store.is_user_token_revoked(uid, iat + 5, redis_client=fake_redis))

        # 防爆破连续 5 次触发锁定，清空后解除
        for i in range(4):
            cnt, locked = await token_store.record_login_failure("alice", max_failures=5, lockout_minutes=15, redis_client=fake_redis)
            self.assertEqual(cnt, i + 1)
            self.assertFalse(locked)
        cnt, locked = await token_store.record_login_failure("alice", max_failures=5, lockout_minutes=15, redis_client=fake_redis)
        self.assertEqual(cnt, 5)
        self.assertTrue(locked)
        self.assertGreater(await token_store.check_login_locked("alice", redis_client=fake_redis), 0)

        await token_store.clear_login_failures("alice", redis_client=fake_redis)
        self.assertEqual(await token_store.check_login_locked("alice", redis_client=fake_redis), 0)

    async def test_notification_center_six_channels_renderers_and_dedup(self):
        from app.modules.notification_center.channels.dingtalk_webhook import render_dingtalk_markdown, sign_dingtalk_webhook
        from app.modules.notification_center.channels.email_smtp import parse_smtp_config, render_email_html
        from app.modules.notification_center.channels.wechat_webhook import render_wechat_markdown
        from app.modules.notification_center.facade import NotificationCenterFacade
        from app.modules.notification_center.types import NotificationField, NotificationMessage

        nc = NotificationCenterFacade()
        self.assertEqual(
            nc.list_channels(),
            ["dingtalk_webhook", "email", "feishu_dm", "feishu_webhook", "in_app", "wechat_webhook"],
        )

        msg = NotificationMessage(
            tenant_id=uuid.uuid4(),
            source="work_items",
            event_type="defect_created",
            title="支付回调 500 报错",
            summary="请尽快排查处理",
            fields=(NotificationField("严重程度", "P0"),),
            action_url="http://novadev.local/defects/1",
            recipients=(uuid.uuid4(),),
            channels=("mock_ch",),
            dedup_key="bug-500-created",
        )
        self.assertIn("P0", render_wechat_markdown(msg))
        self.assertIn("P0", render_dingtalk_markdown(msg))
        signed = sign_dingtalk_webhook("https://oapi.dingtalk.com/robot/send?access_token=abc", "SEC123")
        self.assertIn("&timestamp=", signed)
        self.assertIn("&sign=", signed)
        smtp_cfg = parse_smtp_config('{"host":"smtp.ex.com","port":465,"username":"bot@ex.com"}', "pwd123")
        self.assertEqual(smtp_cfg["password"], "pwd123")
        self.assertIn("支付回调 500 报错", render_email_html(msg))

        # 5 分钟 Redis 去重校验
        fake_redis = _FakeAsyncRedis()
        mock_provider = AsyncMock()
        mock_provider.send = AsyncMock(return_value=1)
        nc.register_channel_provider("mock_ch", mock_provider)

        with patch("app.core.redis.redis_manager.initialize", return_value=fake_redis):
            first = await nc.send(AsyncMock(), msg)
            second = await nc.send(AsyncMock(), msg)

        self.assertEqual(first["mock_ch"], 1)
        self.assertTrue(second["mock_ch"]["deduped"])
        mock_provider.send.assert_awaited_once()

    async def test_phase2a_routes_and_offboard_subscribers_registered(self):
        from app.core.event_bus import event_bus
        from app.main import create_app
        from app.modules.iam.events import UserOffboardedEvent

        app = create_app(enabled_modules="*", reset_registry=True)
        paths = set(app.openapi()["paths"].keys())
        for expected in (
            "/api/v1/auth/refresh",
            "/api/v1/auth/logout",
            "/api/v1/iam/profile",
            "/api/v1/iam/profile/audits",
            "/api/v1/iam/departments",
            "/api/v1/iam/identities/me",
            "/api/v1/iam/audits",
            "/api/v1/sys/users/{user_id}/reset-password",
            "/api/v1/sys/users/{user_id}/force-logout",
            "/api/v1/sys/users/{user_id}/offboard",
            "/api/v1/notifications/deliveries",
            "/api/v1/notifications/channels/supported",
        ):
            self.assertIn(expected, paths, f"缺少预期路由: {expected}")

        # work_items + ai_platform 均自动订阅了 UserOffboardedEvent
        self.assertGreaterEqual(event_bus.subscriber_count(UserOffboardedEvent), 2)


if __name__ == "__main__":
    unittest.main()
