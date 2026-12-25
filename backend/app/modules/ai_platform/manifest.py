"""AI 工程中台（ai_platform — L2）标准模块清单"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter

from app.core.module_registry import ModuleManifest, WorkerLoopFactory

logger = logging.getLogger(__name__)


def _register_routes(api_router: APIRouter) -> None:
    from app.modules.ai_platform.router import ai_platform_api_router, mcp_rpc_router

    api_router.include_router(ai_platform_api_router, prefix="/ai-platform")
    api_router.include_router(mcp_rpc_router)


async def _on_user_offboarded_revoke_ai_credentials(event: Any) -> None:
    """订阅 IAM UserOffboardedEvent：独立短事务吊销离职人员的网关 API Key 与 MCP Token"""
    from sqlalchemy import update

    from app.core.database import async_session_factory
    from app.modules.ai_platform.models.assistant import AIMcpToken
    from app.modules.ai_platform.models.gateway import AIGatewayKey

    async with async_session_factory() as db:
        gw_res = await db.execute(
            update(AIGatewayKey)
            .where(
                AIGatewayKey.tenant_id == event.tenant_id,
                AIGatewayKey.user_id == event.user_id,
                AIGatewayKey.is_active == True,  # noqa: E712
            )
            .values(is_active=False)
        )
        mcp_res = await db.execute(
            update(AIMcpToken)
            .where(
                AIMcpToken.tenant_id == event.tenant_id,
                AIMcpToken.user_id == event.user_id,
                AIMcpToken.is_active == True,  # noqa: E712
            )
            .values(is_active=False)
        )
        await db.commit()
        logger.info(
            "Revoked AI credentials for offboarded user %s: gateway_keys=%s, mcp_tokens=%s",
            event.username,
            gw_res.rowcount,
            mcp_res.rowcount,
        )


def _register_events(bus: Any) -> None:
    """
    注册 AI 中台事件订阅与增强通道：
    - 订阅 IAM UserOffboardedEvent 自动回收 API Key 与 MCP Token；
    - 覆盖增强飞书 1v1 交互卡片通道（L0 notification_center 已内置原生 feishu_dm 兜底）。
    """
    from app.modules.ai_platform.im.channel_provider import register_ai_platform_notification_channels
    from app.modules.iam.events import UserOffboardedEvent

    register_ai_platform_notification_channels()
    bus.subscribe(
        UserOffboardedEvent,
        _on_user_offboarded_revoke_ai_credentials,
        background=False,
        module_code="ai_platform",
    )


def _register_ai_adapters() -> None:
    """仅注册 AI 中台自有知识源（项目记忆/代码仓文档）与通用草稿；业务域适配器由各模块自主注册"""
    from app.modules.ai_platform.adapters.builtin_providers import register_ai_platform_builtin_providers

    register_ai_platform_builtin_providers()


def _build_due_reminder_loop() -> WorkerLoopFactory:
    async def _loop(stop_event: asyncio.Event) -> None:
        from app.modules.ai_platform.im.reminders import run_due_reminders_scan

        while not stop_event.is_set():
            try:
                sent = await run_due_reminders_scan()
                if sent:
                    logger.info("📌 本轮临近到期/逾期 1v1 私聊推送完成: %d 条", sent)
            except Exception as exc:
                logger.warning("逾期提醒扫描异常: %s", exc)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=900.0)
            except asyncio.TimeoutError:
                pass

    return _loop


def _build_daily_digest_loop() -> WorkerLoopFactory:
    async def _loop(stop_event: asyncio.Event) -> None:
        from app.modules.ai_platform.im.reminders import run_daily_personal_digest

        while not stop_event.is_set():
            try:
                sent = await run_daily_personal_digest(force=False)
                if sent:
                    logger.info("📊 今日个人任务状态私聊汇总推送完成: %d 人", sent)
            except Exception as exc:
                logger.warning("每日汇总巡检异常: %s", exc)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=60.0)
            except asyncio.TimeoutError:
                pass

    return _loop


def _register_worker_loops() -> list[tuple[str, WorkerLoopFactory]]:
    """收集 ai_platform 全部后台常驻协程（由 worker_main 通过 ModuleRegistry 纳管）"""
    try:
        import app.modules.ai_platform.assistant.engine  # noqa: F401
        import app.modules.ai_platform.claude.runtime  # noqa: F401
    except Exception as exc:
        logger.warning("飞书 AI 处理器模块注册失败: %s", exc)

    from app.modules.ai_platform.im.feishu_ws_runner import feishu_ws_manager

    async def _feishu_ws_loop(_stop_event: asyncio.Event) -> None:
        await feishu_ws_manager.run_forever()

    loops: list[tuple[str, WorkerLoopFactory]] = [
        ("feishu_ws", _feishu_ws_loop),
        ("due_reminders", _build_due_reminder_loop()),
        ("daily_digest", _build_daily_digest_loop()),
    ]
    for name, mod_path, attr in (
        ("claude_batch_watcher", "app.modules.ai_platform.claude.batch_watcher", "batch_watcher_loop"),
        ("terminal_cli_audit_sync", "app.modules.ai_platform.governance.cli_audit_sync", "terminal_cli_audit_sync_loop"),
        ("approval_expiry_guard", "app.modules.ai_platform.claude.runtime", "expire_stale_claude_approvals_loop"),
        ("claude_reconcile_loop", "app.modules.ai_platform.claude.reconcile", "claude_reconcile_loop"),
    ):
        try:
            mod = __import__(mod_path, fromlist=[attr])
            fn = getattr(mod, attr)
            loops.append((name, fn))
        except Exception as exc:
            logger.warning("AI 后台协程 %s 挂载失败: %s", name, exc)
    return loops


def _register_config_sections() -> list[dict[str, Any]]:
    return [
        {
            "key": "settings-ai-gateway",
            "module_code": "ai_platform",
            "title": "LLM 网关管理",
            "route": "/settings/ai-gateway",
            "permission": "config:ai:view",
            "order": 12,
        },
        {
            "key": "settings-ai-skills",
            "module_code": "ai_platform",
            "title": "Skill 与 Agent 配置",
            "route": "/settings/ai-skills",
            "permission": "config:ai:view",
            "order": 14,
        },
        {
            "key": "settings-ai-servers",
            "module_code": "ai_platform",
            "title": "执行服务器与审计",
            "route": "/settings/ai-servers",
            "permission": "config:ai:view",
            "order": 16,
        },
    ]


MODULE_MANIFEST = ModuleManifest(
    code="ai_platform",
    name="AI 工作台与智能中台",
    version="1.0.0",
    required=False,
    depends_on=("infra", "iam", "config_center"),
    optional_depends_on=("notification_center",),
    register_routes=_register_routes,
    register_events=_register_events,
    register_ai_adapters=_register_ai_adapters,
    register_worker_loops=_register_worker_loops,
    register_config_sections=_register_config_sections,
)

__all__ = ["MODULE_MANIFEST"]
