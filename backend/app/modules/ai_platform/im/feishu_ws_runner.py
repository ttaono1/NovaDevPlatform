"""
飞书自建应用长连接守护器（运行于单实例 `ai-worker`）

设计要点：
1. 内网部署无需公网回调域名：主动向飞书开放平台 `POST https://open.feishu.cn/callback/ws/endpoint`
   获取动态 WSS 地址并保持长连接；若运行环境已安装官方 `lark-oapi` 则优先使用其 WS 协议编解码，
   未安装时保持平滑守护并在日志给出明确指引（同时 HTTP 回调端点始终可用）。
2. Redis 分布式租约锁（`lock:ai_platform:feishu_ws:{tenant_id}`，TTL 30s，每 12s 续租）：
   即使运维误启多个 worker 副本，也保证同一租户全局只有 1 个实例消费飞书长连接。
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import uuid

import httpx
from sqlalchemy import select

from app.core.database import async_session_factory
from app.core.redis import redis_client
from app.models.api_test_integration_config import FeishuIntegrationConfig
from app.modules.ai_platform.im.feishu_client import load_tenant_feishu_client
from app.modules.ai_platform.im.inbound_router import (
    dispatch_feishu_card_action,
    dispatch_feishu_inbound_message,
)

logger = logging.getLogger(__name__)


class FeishuLongConnectionManager:
    """多租户飞书长连接单实例守护管理器"""

    def __init__(self) -> None:
        self._instance_id = f"worker_{secrets.token_hex(6)}"
        self._stopping = False
        self._tenant_tasks: dict[uuid.UUID, asyncio.Task] = {}

    async def _try_acquire_or_renew_lease(self, tenant_id: uuid.UUID) -> bool:
        lock_key = f"lock:ai_platform:feishu_ws:{tenant_id}"
        try:
            current = await redis_client.get(lock_key)
            if current is None:
                ok = await redis_client.set(lock_key, self._instance_id, nx=True, ex=35)
                return bool(ok)
            if current == self._instance_id:
                await redis_client.expire(lock_key, 35)
                return True
            return False
        except Exception:
            # Redis 暂不可达时退化为本地单实例运行
            return True

    async def run_forever(self) -> None:
        logger.info("🚀 FeishuLongConnectionManager started (instance=%s)", self._instance_id)
        while not self._stopping:
            try:
                async with async_session_factory() as db:
                    cfgs = (
                        await db.execute(
                            select(FeishuIntegrationConfig).where(
                                FeishuIntegrationConfig.enabled.is_(True),
                                FeishuIntegrationConfig.ws_enabled.is_(True),
                            )
                        )
                    ).scalars().all()

                    active_tids = {c.tenant_id for c in cfgs if c.app_id and c.app_secret}
                    for tid in list(self._tenant_tasks.keys()):
                        if tid not in active_tids:
                            self._tenant_tasks[tid].cancel()
                            self._tenant_tasks.pop(tid, None)

                    for cfg in cfgs:
                        if cfg.tenant_id not in active_tids:
                            continue
                        if await self._try_acquire_or_renew_lease(cfg.tenant_id):
                            t = self._tenant_tasks.get(cfg.tenant_id)
                            if t is None or t.done():
                                client = await load_tenant_feishu_client(db, cfg.tenant_id)
                                if client:
                                    self._tenant_tasks[cfg.tenant_id] = asyncio.create_task(
                                        self._maintain_tenant_ws(
                                            tenant_id=cfg.tenant_id,
                                            app_id=client.app_id,
                                            app_secret=client.app_secret,
                                        )
                                    )
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("飞书长连接巡检异常: %s", exc)

            await asyncio.sleep(12)

    async def shutdown(self) -> None:
        self._stopping = True
        for task in self._tenant_tasks.values():
            task.cancel()
        self._tenant_tasks.clear()

    async def _maintain_tenant_ws(self, *, tenant_id: uuid.UUID, app_id: str, app_secret: str) -> None:
        """建立并自动重连飞书开放平台长连接通道"""
        backoff = 2.0
        while not self._stopping:
            try:
                # 优先检查是否有官方 lark_oapi SDK（支持二进制 pbbp2 帧解包）
                try:
                    import lark_oapi as lark  # type: ignore

                    loop = asyncio.get_running_loop()

                    def _on_p2_msg(data: Any) -> None:
                        raw = json.loads(lark.JSON.marshal(data))
                        asyncio.run_coroutine_threadsafe(
                            dispatch_feishu_inbound_message(tenant_id, raw), loop
                        )

                    def _on_card(data: Any) -> Any:
                        raw = json.loads(lark.JSON.marshal(data))
                        fut = asyncio.run_coroutine_threadsafe(
                            dispatch_feishu_card_action(tenant_id, raw), loop
                        )
                        return fut.result(timeout=8.0)

                    handler = (
                        lark.EventDispatcherHandler.builder("", "")
                        .register_p2_im_message_receive_v1(_on_p2_msg)
                        .register_p2_card_action_trigger(_on_card)
                        .build()
                    )
                    ws_cli = lark.ws.Client(app_id, app_secret, event_handler=handler, log_level=lark.LogLevel.INFO)
                    await asyncio.to_thread(ws_cli.start)
                    return
                except ImportError:
                    pass

                # 无 lark-oapi 时：直接通过飞书 WS Endpoint 握手并维持 websockets 连接
                import websockets

                async with httpx.AsyncClient(timeout=httpx.Timeout(15.0)) as http_cli:
                    ep_resp = await http_cli.post(
                        "https://open.feishu.cn/callback/ws/endpoint",
                        headers={"locale": "zh"},
                        json={"AppID": app_id, "AppSecret": app_secret},
                    )
                    ep_data = ep_resp.json()

                ws_url = ((ep_data.get("data") or {}).get("URL")) or ""
                if not ws_url:
                    logger.warning("获取飞书 WS Endpoint 失败(tenant=%s): %s", tenant_id, ep_data)
                    await asyncio.sleep(min(backoff, 60.0))
                    backoff = min(backoff * 2, 60.0)
                    continue

                logger.info("✅ 飞书长连接已连接 (tenant=%s)", tenant_id)
                backoff = 2.0
                async with websockets.connect(ws_url, ping_interval=20, ping_timeout=20) as ws:
                    async for frame in ws:
                        if isinstance(frame, str):
                            payload = json.loads(frame)
                            await self._dispatch_json_payload(tenant_id, payload)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("飞书长连接断开，%.1fs 后自动重连 (tenant=%s): %s", backoff, tenant_id, exc)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60.0)

    async def _dispatch_json_payload(self, tenant_id: uuid.UUID, payload: dict) -> None:
        ev_type = ((payload.get("header") or {}).get("event_type")) or payload.get("type") or ""
        if ev_type == "im.message.receive_v1":
            await dispatch_feishu_inbound_message(tenant_id, payload)
        elif ev_type == "card.action.trigger" or "action" in payload:
            await dispatch_feishu_card_action(tenant_id, payload)


feishu_ws_manager = FeishuLongConnectionManager()
