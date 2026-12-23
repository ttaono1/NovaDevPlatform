"""
Master 侧 Host Agent WebSocket 接入与跨 Worker RPC/流多路复用中心（HostAgentHub）

支持：
1. 本进程直连快速路径 + Redis Pub/Sub 跨 Worker 转发兜底（兼容多 uvicorn worker 部署）：
   - Agent 建连时在 Redis 注册 `agent:owner:{server_id} -> hub_instance_id` (TTL 45s，心跳续期)
   - 订阅 `chan:agent:cmd:{server_id}` 接收其他 Worker 转发的 RPC / 控制帧，并将回执发往 `chan:agent:resp:{caller_instance_id}`
   - PTY 输出同步广播到本进程队列与 `chan:pty:out:{pty_id}`，任意 Worker 均可承接浏览器终端 WS
2. 同步请求/回执 RPC（`send_rpc`：建号、目录读写、Git Worktree、配置同步、Claude 进程控制）
3. PTY 实时字节流订阅（同时兼容二进制零膨胀帧 `[0x01][36B pty_id][raw bytes]` 与 JSON `pty.output` 帧）
4. Claude 会话台 `exec.event` 流式事件钩子（供 Step 5 会话运行时实时持久化与推送）
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import secrets
import uuid
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from fastapi import WebSocket
from sqlalchemy import update

from app.core.database import async_session_factory
from app.core.redis import redis_client
from app.modules.ai_platform.models.host import AIServer

logger = logging.getLogger(__name__)

ClaudeEventCallback = Callable[[uuid.UUID, dict[str, Any]], Awaitable[None]]
AgentConnectCallback = Callable[[uuid.UUID], Awaitable[None]]

# 二进制 PTY 数据帧前缀：1 字节帧类型 (0x01=PTY stdout/stdin) + 36 字节 UUID 字符串 + 原始字节载荷
BINARY_FRAME_PTY_DATA = 0x01
BINARY_PTY_ID_LEN = 36
AGENT_OWNER_TTL_SECONDS = 45


def encode_binary_pty_frame(pty_id: str, raw_bytes: bytes) -> bytes:
    pid_bytes = pty_id.encode("ascii")[:BINARY_PTY_ID_LEN].ljust(BINARY_PTY_ID_LEN, b" ")
    return bytes([BINARY_FRAME_PTY_DATA]) + pid_bytes + raw_bytes


def decode_binary_pty_frame(payload: bytes) -> tuple[str, bytes] | None:
    if len(payload) < 1 + BINARY_PTY_ID_LEN or payload[0] != BINARY_FRAME_PTY_DATA:
        return None
    pty_id = payload[1 : 1 + BINARY_PTY_ID_LEN].decode("ascii", errors="ignore").strip()
    return pty_id, payload[1 + BINARY_PTY_ID_LEN :]


class HostAgentHub:
    """管理所有在线执行机 Python Host Agent 的长连接、跨 Worker Redis 路由、RPC 调用与流分发"""

    def __init__(self) -> None:
        self._instance_id = f"hub_{secrets.token_hex(6)}"
        self._connections: dict[uuid.UUID, WebSocket] = {}
        self._pending_rpcs: dict[str, asyncio.Future] = {}
        self._pty_subscribers: dict[str, set[asyncio.Queue]] = {}
        self._claude_event_handlers: list[ClaudeEventCallback] = []
        self._agent_connect_handlers: list[AgentConnectCallback] = []
        self._background_tasks_by_session: dict[str, list[dict[str, Any]]] = {}
        self._resp_listener_task: asyncio.Task | None = None
        self._server_cmd_tasks: dict[uuid.UUID, asyncio.Task] = {}
        self._pty_redis_tasks: dict[str, asyncio.Task] = {}

    def register_claude_event_handler(self, cb: ClaudeEventCallback) -> None:
        self._claude_event_handlers.append(cb)

    def register_agent_connect_handler(self, cb: AgentConnectCallback) -> None:
        if cb not in self._agent_connect_handlers:
            self._agent_connect_handlers.append(cb)

    def is_online(self, server_id: uuid.UUID) -> bool:
        return server_id in self._connections

    async def is_online_async(self, server_id: uuid.UUID) -> bool:
        """多 Worker 感知在线状态：优先本进程连接，其次查 Redis `agent:owner:{server_id}`"""
        if server_id in self._connections:
            return True
        try:
            owner = await redis_client.get(f"agent:owner:{server_id}")
            return bool(owner)
        except Exception:
            return False

    def get_session_background_tasks(self, claude_session_id: str) -> list[dict[str, Any]]:
        return list(self._background_tasks_by_session.get(claude_session_id, []))

    async def get_session_background_tasks_async(self, claude_session_id: str) -> list[dict[str, Any]]:
        """跨容器安全读取进程级后台任务列表（优先 Redis，兜底本地内存）"""
        local = self._background_tasks_by_session.get(claude_session_id)
        if local is not None:
            return list(local)
        try:
            raw = await redis_client.get(f"ai_host:bg_tasks:{claude_session_id}")
            if raw:
                return list(json.loads(raw))
        except Exception:
            pass
        return []

    async def _sync_bg_tasks_to_redis(self, session_id: str, tasks: list[dict[str, Any]]) -> None:
        self._background_tasks_by_session[session_id] = list(tasks or [])
        try:
            await redis_client.set(
                f"ai_host:bg_tasks:{session_id}",
                json.dumps(list(tasks or []), ensure_ascii=False),
                ex=120,
            )
        except Exception:
            pass

    def subscribe_pty(self, pty_id: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=1024)
        self._pty_subscribers.setdefault(pty_id, set()).add(q)
        # 若 Redis 可用，自动启动跨 Worker PTY 订阅协程
        if pty_id not in self._pty_redis_tasks or self._pty_redis_tasks[pty_id].done():
            try:
                loop = asyncio.get_running_loop()
                self._pty_redis_tasks[pty_id] = loop.create_task(self._pty_redis_subscriber_loop(pty_id))
            except RuntimeError:
                pass
        return q

    def unsubscribe_pty(self, pty_id: str, q: asyncio.Queue) -> None:
        subs = self._pty_subscribers.get(pty_id)
        if subs:
            subs.discard(q)
            if not subs:
                self._pty_subscribers.pop(pty_id, None)
                t = self._pty_redis_tasks.pop(pty_id, None)
                if t and not t.done():
                    t.cancel()

    async def _ensure_resp_listener_ready(self) -> None:
        if not hasattr(self, "_resp_ready_event") or self._resp_ready_event is None:
            self._resp_ready_event = asyncio.Event()
        if self._resp_listener_task is None or self._resp_listener_task.done():
            self._resp_ready_event.clear()
            loop = asyncio.get_running_loop()
            self._resp_listener_task = loop.create_task(self._rpc_resp_subscriber_loop())
        try:
            await asyncio.wait_for(self._resp_ready_event.wait(), timeout=3.0)
        except asyncio.TimeoutError:
            pass

    async def _rpc_resp_subscriber_loop(self) -> None:
        """监听发回本 Worker 的跨进程 RPC 响应频道 `chan:agent:resp:{instance_id}`"""
        channel = f"chan:agent:resp:{self._instance_id}"
        pubsub = None
        try:
            pubsub = redis_client.pubsub()
            await pubsub.subscribe(channel)
            if hasattr(self, "_resp_ready_event") and self._resp_ready_event is not None:
                self._resp_ready_event.set()
            async for msg in pubsub.listen():
                if msg.get("type") != "message":
                    continue
                try:
                    frame = json.loads(msg["data"])
                    req_id = str(frame.get("req_id") or "")
                    fut = self._pending_rpcs.pop(req_id, None)
                    if fut and not fut.done():
                        if frame.get("ok", True):
                            fut.set_result(frame.get("data"))
                        else:
                            fut.set_exception(RuntimeError(str(frame.get("error") or "Host Agent RPC error")))
                except Exception:
                    continue
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.debug("HostAgentHub Redis resp 监听退化（单进程模式仍正常）: %s", exc)
        finally:
            if pubsub is not None:
                try:
                    await pubsub.unsubscribe(channel)
                    await pubsub.close()
                except Exception:
                    pass

    async def _server_cmd_subscriber_loop(self, server_id: uuid.UUID) -> None:
        """持有 Agent WS 连接的 Worker 订阅 `chan:agent:cmd:{server_id}`，代其他 Worker 下发指令"""
        channel = f"chan:agent:cmd:{server_id}"
        pubsub = None
        try:
            pubsub = redis_client.pubsub()
            await pubsub.subscribe(channel)
            async for msg in pubsub.listen():
                if msg.get("type") != "message":
                    continue
                ws = self._connections.get(server_id)
                if ws is None:
                    break
                try:
                    envelope = json.loads(msg["data"])
                    kind = envelope.get("kind")
                    if kind == "rpc":
                        req_id = envelope["req_id"]
                        caller_inst = envelope["caller_instance"]
                        action = envelope["action"]
                        payload = envelope["payload"]
                        timeout = float(envelope.get("timeout") or 30.0)
                        asyncio.create_task(
                            self._relay_cross_worker_rpc(server_id, req_id, caller_inst, action, payload, timeout)
                        )
                    elif kind == "fire":
                        await ws.send_text(json.dumps(envelope["frame"], ensure_ascii=False))
                    elif kind == "binary_pty":
                        raw = base64.b64decode(envelope["data_b64"])
                        await ws.send_bytes(encode_binary_pty_frame(envelope["pty_id"], raw))
                except Exception as exc:
                    logger.warning("跨 Worker Agent 指令转发异常 (server=%s): %s", server_id, exc)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.debug("HostAgentHub server cmd 监听退化 (server=%s): %s", server_id, exc)
        finally:
            if pubsub is not None:
                try:
                    await pubsub.unsubscribe(channel)
                    await pubsub.close()
                except Exception:
                    pass

    async def _relay_cross_worker_rpc(
        self,
        server_id: uuid.UUID,
        req_id: str,
        caller_instance: str,
        action: str,
        payload: dict[str, Any],
        timeout: float,
    ) -> None:
        resp_channel = f"chan:agent:resp:{caller_instance}"
        try:
            data = await self.send_rpc(server_id, action, payload, timeout=timeout)
            await redis_client.publish(
                resp_channel,
                json.dumps({"req_id": req_id, "ok": True, "data": data}, ensure_ascii=False),
            )
        except Exception as exc:
            try:
                await redis_client.publish(
                    resp_channel,
                    json.dumps({"req_id": req_id, "ok": False, "error": str(exc)}, ensure_ascii=False),
                )
            except Exception:
                pass

    async def _pty_redis_subscriber_loop(self, pty_id: str) -> None:
        """跨 Worker PTY 输出转发监听器"""
        channel = f"chan:pty:out:{pty_id}"
        pubsub = None
        try:
            pubsub = redis_client.pubsub()
            await pubsub.subscribe(channel)
            async for msg in pubsub.listen():
                if msg.get("type") != "message":
                    continue
                evt = json.loads(msg["data"])
                if evt.get("origin") == self._instance_id:
                    continue  # 本进程已在本地分发，防重复投递
                for q in list(self._pty_subscribers.get(pty_id, set())):
                    try:
                        q.put_nowait(evt)
                    except asyncio.QueueFull:
                        pass
        except asyncio.CancelledError:
            pass
        except Exception:
            pass
        finally:
            if pubsub is not None:
                try:
                    await pubsub.unsubscribe(channel)
                    await pubsub.close()
                except Exception:
                    pass

    async def _dispatch_pty_event(self, pty_id: str, evt: dict[str, Any]) -> None:
        for q in list(self._pty_subscribers.get(pty_id, set())):
            try:
                q.put_nowait(evt)
            except asyncio.QueueFull:
                pass
        try:
            await redis_client.publish(
                f"chan:pty:out:{pty_id}",
                json.dumps({**evt, "origin": self._instance_id}, ensure_ascii=False),
            )
        except Exception:
            pass

    async def attach_agent_ws(self, server_id: uuid.UUID, ws: WebSocket) -> None:
        old = self._connections.get(server_id)
        if old is not None:
            try:
                await old.close()
            except Exception:
                pass
        self._connections[server_id] = ws
        try:
            await redis_client.set(f"agent:owner:{server_id}", self._instance_id, ex=AGENT_OWNER_TTL_SECONDS)
        except Exception:
            pass

        cmd_task = asyncio.create_task(self._server_cmd_subscriber_loop(server_id))
        old_cmd = self._server_cmd_tasks.pop(server_id, None)
        if old_cmd and not old_cmd.done():
            old_cmd.cancel()
        self._server_cmd_tasks[server_id] = cmd_task
        logger.info("✅ Host Agent connected: server_id=%s (hub=%s)", server_id, self._instance_id)
        for cb in list(self._agent_connect_handlers):
            try:
                asyncio.create_task(cb(server_id))
            except Exception as exc:
                logger.warning("触发 agent_connect 回调失败 (server=%s): %s", server_id, exc)

        try:
            while True:
                ws_msg = await ws.receive()
                if ws_msg.get("type") == "websocket.disconnect":
                    break
                if ws_msg.get("bytes") is not None:
                    decoded = decode_binary_pty_frame(ws_msg["bytes"])
                    if decoded is not None:
                        pty_id, raw_bytes = decoded
                        await self._dispatch_pty_event(
                            pty_id,
                            {
                                "type": "output",
                                "data_b64": base64.b64encode(raw_bytes).decode("ascii"),
                            },
                        )
                    continue
                if ws_msg.get("text") is not None:
                    frame = json.loads(ws_msg["text"])
                    await self._handle_inbound_frame(server_id, frame)
        except Exception as exc:
            logger.info("🔌 Host Agent disconnected (server_id=%s): %s", server_id, exc)
        finally:
            if self._connections.get(server_id) is ws:
                self._connections.pop(server_id, None)
                t = self._server_cmd_tasks.pop(server_id, None)
                if t and not t.done():
                    t.cancel()
                try:
                    await redis_client.delete(f"agent:owner:{server_id}")
                except Exception:
                    pass
                async with async_session_factory() as db:
                    await db.execute(
                        update(AIServer).where(AIServer.id == server_id).values(status="offline")
                    )
                    await db.commit()

    async def _handle_inbound_frame(self, server_id: uuid.UUID, frame: dict[str, Any]) -> None:
        ftype = str(frame.get("type") or "")

        if ftype in ("hello", "heartbeat"):
            now = datetime.now(timezone.utc)
            try:
                await redis_client.set(f"agent:owner:{server_id}", self._instance_id, ex=AGENT_OWNER_TTL_SECONDS)
            except Exception:
                pass
            vals: dict[str, Any] = {
                "status": "online",
                "last_heartbeat_at": now,
            }
            if frame.get("agent_version"):
                vals["agent_version"] = str(frame["agent_version"])[:40]
            if frame.get("claude_cli_version") is not None:
                vals["claude_cli_version"] = str(frame["claude_cli_version"])[:40]
            if isinstance(frame.get("capabilities"), list):
                vals["capabilities"] = frame["capabilities"]
            if isinstance(frame.get("metrics"), dict):
                vals["metrics_snapshot"] = frame["metrics"]
            if isinstance(frame.get("background_tasks"), dict):
                for sid, tlist in frame["background_tasks"].items():
                    await self._sync_bg_tasks_to_redis(str(sid), list(tlist or []))

            async with async_session_factory() as db:
                await db.execute(update(AIServer).where(AIServer.id == server_id).values(**vals))
                await db.commit()
            return

        if ftype == "rpc.response":
            req_id = str(frame.get("req_id") or "")
            fut = self._pending_rpcs.pop(req_id, None)
            if fut and not fut.done():
                if frame.get("ok", True):
                    fut.set_result(frame.get("data"))
                else:
                    fut.set_exception(RuntimeError(str(frame.get("error") or "Host Agent RPC error")))
            return

        if ftype == "pty.output":
            pty_id = str(frame.get("pty_id") or "")
            data_b64 = frame.get("data_b64") or ""
            await self._dispatch_pty_event(pty_id, {"type": "output", "data_b64": data_b64})
            return

        if ftype == "pty.exit":
            pty_id = str(frame.get("pty_id") or "")
            await self._dispatch_pty_event(pty_id, {"type": "exit", "code": frame.get("code", 0)})
            return

        if ftype == "exec.event":
            sid = str(frame.get("session_id") or "")
            if isinstance(frame.get("background_tasks"), list) and sid:
                await self._sync_bg_tasks_to_redis(sid, frame["background_tasks"])
            for cb in self._claude_event_handlers:
                asyncio.create_task(cb(server_id, frame))
            return

    async def send_pty_input_bytes(self, server_id: uuid.UUID, pty_id: str, raw_bytes: bytes) -> None:
        """向执行机下发二进制 PTY 输入帧（支持跨 Worker 转发）"""
        ws = self._connections.get(server_id)
        if ws is not None:
            await ws.send_bytes(encode_binary_pty_frame(pty_id, raw_bytes))
            return
        if await self.is_online_async(server_id):
            await redis_client.publish(
                f"chan:agent:cmd:{server_id}",
                json.dumps(
                    {
                        "kind": "binary_pty",
                        "pty_id": pty_id,
                        "data_b64": base64.b64encode(raw_bytes).decode("ascii"),
                    }
                ),
            )
            return
        raise ConnectionError("目标执行服务器 Host Agent 当前离线")

    async def send_fire_and_forget(self, server_id: uuid.UUID, frame: dict[str, Any]) -> None:
        ws = self._connections.get(server_id)
        if ws is not None:
            await ws.send_text(json.dumps(frame, ensure_ascii=False))
            return
        if await self.is_online_async(server_id):
            await redis_client.publish(
                f"chan:agent:cmd:{server_id}",
                json.dumps({"kind": "fire", "frame": frame}, ensure_ascii=False),
            )
            return
        raise ConnectionError("目标执行服务器 Host Agent 当前离线")

    async def send_rpc(
        self,
        server_id: uuid.UUID,
        action: str,
        payload: dict[str, Any],
        timeout: float = 30.0,
    ) -> Any:
        ws = self._connections.get(server_id)
        if ws is not None:
            req_id = f"rpc_{secrets.token_hex(10)}"
            loop = asyncio.get_running_loop()
            fut = loop.create_future()
            self._pending_rpcs[req_id] = fut
            try:
                await ws.send_text(
                    json.dumps(
                        {"type": "rpc.request", "req_id": req_id, "action": action, "payload": payload},
                        ensure_ascii=False,
                    )
                )
                return await asyncio.wait_for(fut, timeout=timeout)
            finally:
                self._pending_rpcs.pop(req_id, None)

        # 跨 Worker Redis 转发兜底路径
        if not await self.is_online_async(server_id):
            raise ConnectionError("目标执行服务器 Host Agent 当前离线，请检查服务状态")

        await self._ensure_resp_listener_ready()
        req_id = f"xrpc_{secrets.token_hex(10)}"
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        self._pending_rpcs[req_id] = fut
        try:
            await redis_client.publish(
                f"chan:agent:cmd:{server_id}",
                json.dumps(
                    {
                        "kind": "rpc",
                        "req_id": req_id,
                        "caller_instance": self._instance_id,
                        "action": action,
                        "payload": payload,
                        "timeout": timeout,
                    },
                    ensure_ascii=False,
                ),
            )
            return await asyncio.wait_for(fut, timeout=timeout + 2.0)
        finally:
            self._pending_rpcs.pop(req_id, None)


host_agent_hub = HostAgentHub()
