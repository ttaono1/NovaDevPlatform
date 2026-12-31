"""TipTap + Yjs 实时协同一次性票据与 WebSocket 端点"""

from __future__ import annotations

import base64
import json
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.database import async_session_factory, get_async_session
from app.models.user import User
from app.modules.knowledge import service as svc
from app.modules.knowledge.collab_hub import (
    CollabClient,
    append_wal,
    collab_hub,
    consume_collab_ticket,
    get_initial_merged_state,
    issue_collab_ticket,
)
from app.modules.knowledge.permissions import can_edit

router = APIRouter()

_PALETTE = ("#2563eb", "#16a34a", "#d97706", "#db2777", "#7c3aed", "#0891b2", "#ea580c", "#4f46e5")


def _user_color(user_id: str) -> str:
    return _PALETTE[sum(ord(c) for c in user_id) % len(_PALETTE)]


@router.post("/docs/{doc_id}/collab-ticket")
async def create_collab_ticket(
    doc_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """签发 30 秒一次性 Yjs WebSocket 票据（禁止 URL 传长效 JWT）"""
    doc, sp, role = await svc.get_doc(db, user, doc_id)
    if doc.doc_type != "doc":
        raise HTTPException(status_code=400, detail="仅文档支持实时协同")
    st = await svc._get_state(db, doc)
    epoch = st.collab_epoch if st else 1
    can_write = can_edit(role) and not sp.is_archived and doc.source_type != "git_repo"
    data = await issue_collab_ticket(
        doc_id=doc.id,
        tenant_id=user.tenant_id,
        user_id=user.id,
        user_name=user.full_name or user.username,
        role=role,
        can_write=can_write,
        epoch=epoch,
    )
    data["peers"] = collab_hub.room_peers(str(doc.id))
    return data


@router.websocket("/ws/collab/{doc_id}")
async def collab_websocket(ws: WebSocket, doc_id: uuid.UUID, ticket: str = Query(...)):
    """Yjs 实时协同房间（帧级写权限拦截 + Redis WAL/PubSub + 断线最后一人强制落盘）"""
    payload = await consume_collab_ticket(ticket)
    if not payload or payload.get("doc_id") != str(doc_id):
        await ws.close(code=4401, reason="Invalid or expired collab ticket")
        return

    await ws.accept()
    conn_id = uuid.uuid4().hex
    client = CollabClient(
        ws=ws,
        conn_id=conn_id,
        doc_id=str(doc_id),
        tenant_id=str(payload.get("tenant_id") or ""),
        user_id=payload["user_id"],
        user_name=payload["user_name"],
        role=payload["role"],
        can_write=bool(payload.get("can_write")),
        color=_user_color(payload["user_id"]),
        epoch=int(payload.get("epoch") or 1),
    )

    try:
        async with async_session_factory() as db:
            epoch, merged_state = await get_initial_merged_state(db, doc_id)
        client.epoch = epoch
        await collab_hub.join(client)
        await ws.send_text(
            json.dumps(
                {
                    "type": "init",
                    "epoch": epoch,
                    "state_b64": base64.b64encode(merged_state).decode("ascii") if merged_state else "",
                    "can_write": client.can_write,
                    "peers": collab_hub.room_peers(client.doc_id),
                    "online_editors": collab_hub.online_editor_count(client.doc_id),
                },
                ensure_ascii=False,
            )
        )

        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            mtype = msg.get("type")
            if mtype == "ping":
                await ws.send_text('{"type":"pong"}')
            elif mtype == "awareness":
                await collab_hub.publish_event(
                    client.doc_id,
                    {
                        "type": "awareness",
                        "conn_id": conn_id,
                        "user_id": client.user_id,
                        "user_name": client.user_name,
                        "color": client.color,
                        "update_b64": msg.get("update_b64", ""),
                    },
                    exclude_conn=conn_id,
                )
            elif mtype == "yjs_update":
                # 服务端帧级权限强制：只读连接上行的写帧一律丢弃
                if not client.can_write:
                    await ws.send_text(json.dumps({"type": "write_rejected", "reason": "当前连接为只读权限"}, ensure_ascii=False))
                    continue
                # collab_epoch 代次强校验：拦截旧代次标签页推送的过期 CRDT 增量
                cur_epoch = collab_hub.get_room_epoch(client.doc_id, default=client.epoch)
                msg_epoch = msg.get("epoch")
                effective_client_epoch = int(msg_epoch) if msg_epoch is not None else client.epoch
                if effective_client_epoch < cur_epoch:
                    await ws.send_text(json.dumps({"type": "epoch_reset", "epoch": cur_epoch}, ensure_ascii=False))
                    continue
                if effective_client_epoch > client.epoch:
                    client.epoch = effective_client_epoch
                upd_b64 = msg.get("update_b64") or ""
                if not upd_b64:
                    continue
                try:
                    upd_bytes = base64.b64decode(upd_b64)
                except Exception:
                    continue
                await append_wal(client.doc_id, upd_bytes)
                collab_hub.schedule_flush(client.doc_id, uuid.UUID(client.user_id), async_session_factory)
                await collab_hub.publish_event(
                    client.doc_id,
                    {"type": "yjs_update", "conn_id": conn_id, "user_id": client.user_id, "epoch": cur_epoch, "update_b64": upd_b64},
                    exclude_conn=conn_id,
                )
    except WebSocketDisconnect:
        pass
    finally:
        await collab_hub.leave(client, db_factory=async_session_factory)
