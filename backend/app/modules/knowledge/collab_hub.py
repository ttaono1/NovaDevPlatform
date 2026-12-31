"""
TipTap + Yjs 实时协同内核（`pycrdt` + Redis Pub/Sub + Redis WAL 单锁合并）

工程防坑全落地（对齐方案 3.1 + v3.6 补齐 4 项）：
1. 30 秒一次性 `collab-ticket`（`kbtkt_...`），禁止在 WebSocket URL 中拼长效 JWT；
2. 帧级权限强制：只读连接（`viewer`/`commenter`/保护锁/归档）仅接收下行同步与 Awareness，服务端直接丢弃其伪造的文档写帧；
3. 首次连接同步 = DB `yjs_state` + 未合并 Redis WAL 原子合并后下发，绝不丢最近 3 秒修改；
4. 防双写覆盖（Lost Update）：写增量追加 `RPUSH kb:collab:wal:{doc_id}`，每 3~5 秒或最后一人离房时抢 `SET kb:collab:flush_lock:{doc_id} NX EX 10` 单锁无损 `pycrdt.merge_updates` 落盘；
5. `collab_epoch` 代次防护：回滚 / 放弃草稿 / 源码覆盖时递增 `collab_epoch` 并广播 `{type:"epoch_reset"}`，防旧 IndexedDB 反扑；
6. 权限收回 / 员工离职实时广播 `permission_revoked` 断开或降级只读；
7. 定期压缩快照（`pycrdt.Doc` 重新 `get_update()` 瘦身）并在状态 > 2MB 时告警。
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import secrets
import time
import uuid
from dataclasses import dataclass
from typing import Any

from fastapi import WebSocket
from pycrdt import Doc as YDoc
from pycrdt import merge_updates
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import undefer

from app.core.redis import redis_client
from app.modules.knowledge.models import KbCollabState, KbDocument

logger = logging.getLogger(__name__)

TICKET_TTL_SECONDS = 30
WAL_FLUSH_INTERVAL = 4.0
YJS_WARN_BYTES = 2 * 1024 * 1024  # 2MB 膨胀告警线

# 进程内回退（Redis 不可用或单测环境无缝工作）
_LOCAL_TICKETS: dict[str, tuple[dict[str, Any], float]] = {}
_LOCAL_WAL: dict[str, list[bytes]] = {}


def _ticket_key(ticket: str) -> str:
    return f"kb:collab:ticket:{ticket}"


def _wal_key(doc_id: str) -> str:
    return f"kb:collab:wal:{doc_id}"


def _lock_key(doc_id: str) -> str:
    return f"kb:collab:flush_lock:{doc_id}"


def _pubsub_channel(doc_id: str) -> str:
    return f"kb:collab:live:{doc_id}"


def _global_revoke_channel() -> str:
    return "kb:collab:revoke:all"


async def issue_collab_ticket(
    *,
    doc_id: uuid.UUID,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    user_name: str,
    role: str,
    can_write: bool,
    epoch: int,
) -> dict[str, Any]:
    ticket = f"kbtkt_{secrets.token_urlsafe(24)}"
    payload = {
        "doc_id": str(doc_id),
        "tenant_id": str(tenant_id),
        "user_id": str(user_id),
        "user_name": user_name,
        "role": role,
        "can_write": bool(can_write),
        "epoch": int(epoch),
    }
    try:
        await asyncio.wait_for(redis_client.setex(_ticket_key(ticket), TICKET_TTL_SECONDS, json.dumps(payload)), timeout=0.5)
    except Exception:
        _LOCAL_TICKETS[ticket] = (payload, time.monotonic() + TICKET_TTL_SECONDS)
    return {"ticket": ticket, "expires_in": TICKET_TTL_SECONDS, "epoch": epoch, "can_write": can_write}


async def consume_collab_ticket(ticket: str) -> dict[str, Any] | None:
    if not ticket or not ticket.startswith("kbtkt_"):
        return None
    try:
        key = _ticket_key(ticket)
        raw = await asyncio.wait_for(redis_client.get(key), timeout=0.5)
        if raw:
            await asyncio.wait_for(redis_client.delete(key), timeout=0.5)
            return json.loads(raw)
    except Exception:
        pass
    entry = _LOCAL_TICKETS.pop(ticket, None)
    if not entry:
        return None
    payload, exp = entry
    if time.monotonic() > exp:
        return None
    return payload


def compact_yjs_updates(chunks: list[bytes]) -> bytes:
    """利用 pycrdt CRDT 交换律无损合并并压缩多段二进制增量"""
    valid = [c for c in chunks if c]
    if not valid:
        return b""
    try:
        merged = merge_updates(*valid) if len(valid) > 1 else valid[0]
        # 超过 512KB 时执行一次 Doc 重建压缩（GC 历史冗余墓碑）
        if len(merged) > 512 * 1024:
            ydoc = YDoc()
            ydoc.apply_update(merged)
            merged = ydoc.get_update()
        if len(merged) > YJS_WARN_BYTES:
            logger.warning("Knowledge Yjs state exceeds 2MB (%d bytes)", len(merged))
        return merged
    except Exception as exc:
        logger.warning("pycrdt merge fallback: %s", exc)
        return valid[-1]


async def append_wal(doc_id: str, update_bytes: bytes) -> None:
    if not update_bytes:
        return
    try:
        await asyncio.wait_for(redis_client.rpush(_wal_key(doc_id), base64.b64encode(update_bytes).decode("ascii")), timeout=0.5)
        await asyncio.wait_for(redis_client.expire(_wal_key(doc_id), 3600), timeout=0.5)
        return
    except Exception:
        pass
    _LOCAL_WAL.setdefault(doc_id, []).append(update_bytes)


async def peek_wal(doc_id: str) -> list[bytes]:
    try:
        raw_items = await asyncio.wait_for(redis_client.lrange(_wal_key(doc_id), 0, -1), timeout=0.5)
        if raw_items:
            return [base64.b64decode(x) for x in raw_items]
    except Exception:
        pass
    return list(_LOCAL_WAL.get(doc_id, []))


async def clear_wal(doc_id: str) -> None:
    try:
        await asyncio.wait_for(redis_client.delete(_wal_key(doc_id)), timeout=0.5)
    except Exception:
        pass
    _LOCAL_WAL.pop(doc_id, None)


async def flush_wal_to_db(db: AsyncSession, doc_id: uuid.UUID, last_editor_id: uuid.UUID | None = None) -> bool:
    """单锁原子排空 WAL 并合并写回 kb_collab_states（防多 Worker Lost Update）"""
    did = str(doc_id)
    locked = False
    r = None
    try:
        locked = bool(await asyncio.wait_for(redis_client.set(_lock_key(did), "1", nx=True, ex=10), timeout=0.5))
        if not locked:
            return False
        raw_items = await asyncio.wait_for(redis_client.lrange(_wal_key(did), 0, -1), timeout=0.5)
        wal_chunks = [base64.b64decode(x) for x in raw_items]
        r = redis_client
    except Exception:
        wal_chunks = list(_LOCAL_WAL.get(did, []))
        r = None

    if not wal_chunks:
        if r and locked:
            await r.delete(_lock_key(did))
        return False

    try:
        st = (
            await db.execute(
                select(KbCollabState)
                .where(KbCollabState.document_id == doc_id)
                .options(undefer(KbCollabState.yjs_state))
            )
        ).scalars().first()
        if st is None:
            doc = (await db.execute(select(KbDocument).where(KbDocument.id == doc_id))).scalars().first()
            if not doc:
                return False
            st = KbCollabState(tenant_id=doc.tenant_id, document_id=doc_id, collab_epoch=1)
            db.add(st)
        base = [st.yjs_state] if st.yjs_state else []
        st.yjs_state = compact_yjs_updates(base + wal_chunks)
        if last_editor_id:
            st.last_editor_id = last_editor_id
        await db.commit()
        if r:
            # 仅裁掉已合并的前 len(wal_chunks) 条，避免丢失落盘瞬间新进来的增量
            await r.ltrim(_wal_key(did), len(wal_chunks), -1)
        else:
            del _LOCAL_WAL[did][: len(wal_chunks)]
        return True
    finally:
        if r and locked:
            try:
                await r.delete(_lock_key(did))
            except Exception:
                pass


async def get_initial_merged_state(db: AsyncSession, doc_id: uuid.UUID) -> tuple[int, bytes]:
    """首次同步：DB yjs_state + 未合并 WAL 原子融合"""
    st = (
        await db.execute(
            select(KbCollabState)
            .where(KbCollabState.document_id == doc_id)
            .options(undefer(KbCollabState.yjs_state))
        )
    ).scalars().first()
    epoch = st.collab_epoch if st else 1
    chunks: list[bytes] = []
    if st and st.yjs_state:
        chunks.append(st.yjs_state)
    chunks.extend(await peek_wal(str(doc_id)))
    return epoch, compact_yjs_updates(chunks)


@dataclass
class CollabClient:
    ws: WebSocket
    conn_id: str
    doc_id: str
    tenant_id: str
    user_id: str
    user_name: str
    role: str
    can_write: bool
    color: str
    epoch: int = 1


class CollabHub:
    """进程内连接池 + Redis Pub/Sub 跨 Worker 同步中心"""

    def __init__(self) -> None:
        self._rooms: dict[str, dict[str, CollabClient]] = {}
        self._room_epochs: dict[str, int] = {}
        self._sub_tasks: dict[str, asyncio.Task] = {}
        self._flush_tasks: dict[str, asyncio.Task] = {}
        self._last_editor: dict[str, uuid.UUID] = {}
        self._revoke_task: asyncio.Task | None = None

    def get_room_epoch(self, doc_id: str, default: int = 1) -> int:
        return self._room_epochs.get(doc_id, default)

    def set_room_epoch(self, doc_id: str, epoch: int) -> None:
        cur = self._room_epochs.get(doc_id, 0)
        if epoch > cur:
            self._room_epochs[doc_id] = epoch

    def _ensure_revoke_listener(self) -> None:
        if self._revoke_task is None or self._revoke_task.done():
            self._revoke_task = asyncio.create_task(self._listen_global_revoke())

    def room_peers(self, doc_id: str) -> list[dict[str, Any]]:
        room = self._rooms.get(doc_id) or {}
        return [
            {
                "conn_id": c.conn_id,
                "user_id": c.user_id,
                "user_name": c.user_name,
                "role": c.role,
                "can_write": c.can_write,
                "color": c.color,
            }
            for c in room.values()
        ]

    def online_editor_count(self, doc_id: str) -> int:
        room = self._rooms.get(doc_id) or {}
        return len({c.user_id for c in room.values() if c.can_write})

    async def join(self, client: CollabClient) -> None:
        room = self._rooms.setdefault(client.doc_id, {})
        room[client.conn_id] = client
        self.set_room_epoch(client.doc_id, client.epoch)
        self._ensure_revoke_listener()
        if client.doc_id not in self._sub_tasks:
            self._sub_tasks[client.doc_id] = asyncio.create_task(self._listen_redis(client.doc_id))
        await self.broadcast_local(
            client.doc_id,
            {"type": "presence", "peers": self.room_peers(client.doc_id), "online_editors": self.online_editor_count(client.doc_id)},
        )

    async def leave(self, client: CollabClient, db_factory: Any = None) -> None:
        room = self._rooms.get(client.doc_id)
        if room:
            room.pop(client.conn_id, None)
            if room:
                await self.broadcast_local(
                    client.doc_id,
                    {"type": "presence", "peers": self.room_peers(client.doc_id), "online_editors": self.online_editor_count(client.doc_id)},
                )
            else:
                self._rooms.pop(client.doc_id, None)
                t = self._sub_tasks.pop(client.doc_id, None)
                if t:
                    t.cancel()
                ft = self._flush_tasks.pop(client.doc_id, None)
                if ft:
                    ft.cancel()
                # 最后一人离开：强制立即 flush WAL 落盘；若空间/文档为 auto 模式且存在未发布草稿，静默自动发布
                if db_factory is not None:
                    try:
                        async with db_factory() as db:
                            editor_id = self._last_editor.get(client.doc_id) or uuid.UUID(client.user_id)
                            await flush_wal_to_db(db, uuid.UUID(client.doc_id), editor_id)
                            await self._maybe_auto_publish_on_empty(db, uuid.UUID(client.doc_id), editor_id)
                    except Exception as exc:
                        logger.warning("Final WAL flush/auto-publish failed for %s: %s", client.doc_id, exc)

    async def _maybe_auto_publish_on_empty(self, db: AsyncSession, doc_id: uuid.UUID, editor_id: uuid.UUID) -> None:
        from app.models.user import User
        from app.modules.knowledge import service as svc
        from app.modules.knowledge.models import KbSpace

        doc = (
            await db.execute(
                select(KbDocument)
                .where(KbDocument.id == doc_id, KbDocument.is_deleted.is_(False))
                .options(undefer(KbDocument.content_json), undefer(KbDocument.content_md))
            )
        ).scalars().first()
        if not doc or doc.doc_type != "doc" or not doc.has_unpublished_changes:
            return
        sp = (await db.execute(select(KbSpace).where(KbSpace.id == doc.space_id, KbSpace.is_deleted.is_(False)))).scalars().first()
        if not sp or sp.is_archived or svc.effective_publish_mode(sp, doc) != "auto":
            return
        st = await svc._get_state(db, doc)
        if not st or (st.draft_content_json is None and st.draft_title is None):
            return
        editor = (await db.execute(select(User).where(User.id == editor_id))).scalars().first()
        if not editor:
            return
        try:
            await svc.publish_document(db, editor, doc.id, change_summary="自动发布（协同离开）", auto=True)
            await db.commit()
        except Exception as exc:
            await db.rollback()
            logger.debug("Auto-publish on room empty skipped for %s: %s", doc_id, exc)

    def schedule_flush(self, doc_id: str, editor_id: uuid.UUID, db_factory: Any) -> None:
        self._last_editor[doc_id] = editor_id
        existing = self._flush_tasks.get(doc_id)
        if existing and not existing.done():
            return

        async def _delayed() -> None:
            try:
                await asyncio.sleep(WAL_FLUSH_INTERVAL)
                async with db_factory() as db:
                    await flush_wal_to_db(db, uuid.UUID(doc_id), self._last_editor.get(doc_id))
            except asyncio.CancelledError:
                return
            except Exception as exc:
                logger.warning("Scheduled WAL flush failed for %s: %s", doc_id, exc)
            finally:
                if self._flush_tasks.get(doc_id) is asyncio.current_task():
                    self._flush_tasks.pop(doc_id, None)

        self._flush_tasks[doc_id] = asyncio.create_task(_delayed())

    async def broadcast_local(self, doc_id: str, msg: dict[str, Any], exclude_conn: str | None = None) -> None:
        room = self._rooms.get(doc_id)
        if not room:
            return
        text = json.dumps(msg, ensure_ascii=False)
        dead: list[str] = []
        for cid, cl in list(room.items()):
            if cid == exclude_conn:
                continue
            try:
                await cl.ws.send_text(text)
            except Exception:
                dead.append(cid)
        for cid in dead:
            room.pop(cid, None)

    async def publish_event(self, doc_id: str, msg: dict[str, Any], exclude_conn: str | None = None) -> None:
        """优先经 Redis Pub/Sub 跨 Worker 广播；Redis 不可用时退回本进程广播"""
        try:
            payload = dict(msg)
            if exclude_conn:
                payload["_origin_conn"] = exclude_conn
            await asyncio.wait_for(redis_client.publish(_pubsub_channel(doc_id), json.dumps(payload, ensure_ascii=False)), timeout=0.5)
            return
        except Exception:
            pass
        await self.broadcast_local(doc_id, msg, exclude_conn=exclude_conn)

    async def broadcast_epoch_reset(self, doc_id: uuid.UUID, new_epoch: int) -> None:
        did = str(doc_id)
        self._room_epochs[did] = int(new_epoch)
        await clear_wal(did)
        await self.publish_event(did, {"type": "epoch_reset", "epoch": int(new_epoch)})

    async def _kick_local(
        self,
        *,
        user_id: str | None = None,
        tenant_id: str | None = None,
        doc_id: str | None = None,
        reason: str = "权限已变更",
    ) -> None:
        targets = [doc_id] if doc_id else list(self._rooms.keys())
        for did in targets:
            room = self._rooms.get(did) or {}
            for cid, cl in list(room.items()):
                match_user = (user_id is not None and cl.user_id == user_id)
                match_tenant = (user_id is None and tenant_id is not None and cl.tenant_id == tenant_id)
                if match_user or match_tenant:
                    try:
                        await cl.ws.send_text(json.dumps({"type": "permission_revoked", "reason": reason}, ensure_ascii=False))
                        await cl.ws.close(code=4403, reason=reason)
                    except Exception:
                        pass
                    room.pop(cid, None)

    async def revoke_user_permission(self, user_id: uuid.UUID, doc_id: uuid.UUID | None = None, reason: str = "权限已变更") -> None:
        """权限收回 / 员工离职时实时踢出或通知降级（本进程 + 跨 Worker Redis 广播）"""
        uid = str(user_id)
        did = str(doc_id) if doc_id else None
        await self._kick_local(user_id=uid, doc_id=did, reason=reason)
        try:
            await asyncio.wait_for(
                redis_client.publish(
                    _global_revoke_channel(),
                    json.dumps({"user_id": uid, "doc_id": did, "reason": reason}, ensure_ascii=False),
                ),
                timeout=0.5,
            )
        except Exception:
            pass

    async def revoke_tenant_permission(self, tenant_id: uuid.UUID, doc_id: uuid.UUID | None = None, reason: str = "权限已变更") -> None:
        """租户级项目可见性变更时踢出该租户活跃协同连接（本进程 + 跨 Worker Redis 广播）"""
        tid = str(tenant_id)
        did = str(doc_id) if doc_id else None
        await self._kick_local(tenant_id=tid, doc_id=did, reason=reason)
        try:
            await asyncio.wait_for(
                redis_client.publish(
                    _global_revoke_channel(),
                    json.dumps({"tenant_id": tid, "doc_id": did, "reason": reason}, ensure_ascii=False),
                ),
                timeout=0.5,
            )
        except Exception:
            pass

    async def _listen_global_revoke(self) -> None:
        try:
            pubsub = redis_client.pubsub()
            await pubsub.subscribe(_global_revoke_channel())
            async for raw in pubsub.listen():
                if raw.get("type") != "message":
                    continue
                data = json.loads(raw["data"])
                await self._kick_local(
                    user_id=data.get("user_id"),
                    tenant_id=data.get("tenant_id"),
                    doc_id=data.get("doc_id"),
                    reason=data.get("reason") or "权限已变更",
                )
        except asyncio.CancelledError:
            return
        except Exception as exc:
            logger.debug("Global revoke redis listener stopped: %s", exc)

    async def _listen_redis(self, doc_id: str) -> None:
        try:
            pubsub = redis_client.pubsub()
            await pubsub.subscribe(_pubsub_channel(doc_id))
            async for raw in pubsub.listen():
                if raw.get("type") != "message":
                    continue
                data = json.loads(raw["data"])
                if data.get("type") == "epoch_reset" and data.get("epoch"):
                    self.set_room_epoch(doc_id, int(data["epoch"]))
                origin = data.pop("_origin_conn", None)
                await self.broadcast_local(doc_id, data, exclude_conn=origin)
        except asyncio.CancelledError:
            return
        except Exception as exc:
            logger.debug("Redis pubsub listener stopped for %s: %s", doc_id, exc)


collab_hub = CollabHub()
