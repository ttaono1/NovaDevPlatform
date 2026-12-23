"""
终端 CLI 对话增量同步与自动过期清理服务（配合 host-agent `cli_audit.scan` RPC）。

防膨胀保障：
- 跳过所有已在 Web Claude 会话台入库的 `cli_session_id`
- 每个终端会话在 DB 中最多保留最近 100 条摘要消息（超出自动滚动淘汰旧消息）
- 所有消息正文入库前执行 `redact_sensitive_text` 敏感信息脱敏
- 每次同步自动清理超过 RETENTION_DAYS（默认 90 天）的历史终端 CLI 审计记录
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import redact_sensitive_text
from app.core.database import async_session_factory
from app.modules.ai_platform.host.hub import host_agent_hub
from app.modules.ai_platform.models.claude import AIClaudeSession
from app.modules.ai_platform.models.governance import AITerminalCliAudit
from app.modules.ai_platform.models.host import AIServer, AIUserHostMapping

logger = logging.getLogger(__name__)

MAX_STORED_MESSAGES_PER_SESSION = 100
TERMINAL_AUDIT_RETENTION_DAYS = 90
TERMINAL_AUDIT_SCAN_DAYS = 30


def _parse_iso_dt(ts: str | None, fallback_mtime: float) -> datetime:
    if ts:
        try:
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except Exception:
            pass
    if fallback_mtime > 0:
        return datetime.fromtimestamp(fallback_mtime, tz=timezone.utc)
    return datetime.now(timezone.utc)


async def sync_terminal_cli_audits(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID | None = None,
) -> dict[str, int]:
    """向所有在线执行机增量拉取终端 CLI 对话摘要并落盘，同时清理超期记录"""
    srv_stmt = select(AIServer).where(AIServer.enabled.is_(True))
    if tenant_id is not None:
        srv_stmt = srv_stmt.where(AIServer.tenant_id == tenant_id)
    servers = (await db.execute(srv_stmt)).scalars().all()

    synced_servers = 0
    synced_sessions = 0
    new_messages_total = 0

    for srv in servers:
        if not await host_agent_hub.is_online_async(srv.id):
            continue

        profiles = (
            await db.execute(
                select(AIUserHostMapping).where(
                    AIUserHostMapping.tenant_id == srv.tenant_id,
                    AIUserHostMapping.server_id == srv.id,
                    AIUserHostMapping.status == "active",
                )
            )
        ).scalars().all()
        if not profiles:
            continue

        # 按 linux_username 映射归属平台用户与 home_dir
        profile_by_linux: dict[str, AIUserHostMapping] = {}
        users_payload: list[dict[str, str]] = []
        for p in profiles:
            if p.linux_username and p.home_dir:
                profile_by_linux[p.linux_username] = p
                users_payload.append({"linux_username": p.linux_username, "home_dir": p.home_dir})

        if not users_payload:
            continue

        # 跳过 Web Claude 会话台已有的 current_cli_session_id，避免重复入库
        web_cli_ids = [
            r[0]
            for r in (
                await db.execute(
                    select(AIClaudeSession.current_cli_session_id).where(
                        AIClaudeSession.tenant_id == srv.tenant_id,
                        AIClaudeSession.server_id == srv.id,
                        AIClaudeSession.current_cli_session_id.isnot(None),
                    )
                )
            ).all()
            if r[0]
        ]

        # 读取该执行机已有增量游标
        existing_rows = (
            await db.execute(
                select(AITerminalCliAudit).where(
                    AITerminalCliAudit.tenant_id == srv.tenant_id,
                    AITerminalCliAudit.server_id == srv.id,
                )
            )
        ).scalars().all()
        existing_map: dict[str, AITerminalCliAudit] = {
            f"{r.linux_username}::{r.cli_session_id}": r for r in existing_rows
        }
        cursors = {
            k: {"offset": int(r.last_byte_offset or 0), "mtime": float(r.file_mtime or 0.0)}
            for k, r in existing_map.items()
        }

        try:
            resp = await host_agent_hub.send_rpc(
                srv.id,
                "cli_audit.scan",
                {
                    "users": users_payload,
                    "skip_session_ids": web_cli_ids,
                    "cursors": cursors,
                    "max_days": TERMINAL_AUDIT_SCAN_DAYS,
                },
                timeout=25.0,
            )
        except Exception as exc:
            logger.debug("执行机 %s 终端 CLI 审计扫描跳过: %s", srv.name, exc)
            continue

        synced_servers += 1
        sessions_data: list[dict[str, Any]] = (resp or {}).get("sessions") or []

        for item in sessions_data:
            linux_user = str(item.get("linux_username") or "")
            cli_sid = str(item.get("cli_session_id") or "")
            if not linux_user or not cli_sid:
                continue
            prof = profile_by_linux.get(linux_user)
            if not prof:
                continue

            key = f"{linux_user}::{cli_sid}"
            row = existing_map.get(key)
            delta_msgs = item.get("delta_messages") or []
            sanitized_delta: list[dict[str, Any]] = []
            for m in delta_msgs:
                sanitized_delta.append(
                    {
                        "id": str(m.get("id") or uuid.uuid4().hex[:12]),
                        "role": str(m.get("role") or "user"),
                        "content": redact_sensitive_text(str(m.get("content") or "")),
                        "tools": list(m.get("tools") or [])[:20],
                        "created_at": m.get("created_at"),
                    }
                )

            last_active = _parse_iso_dt(item.get("last_active_ts"), float(item.get("file_mtime") or 0.0))

            if row is None:
                if not sanitized_delta:
                    continue
                trimmed = sanitized_delta[-MAX_STORED_MESSAGES_PER_SESSION:]
                user_turns = sum(1 for m in trimmed if m.get("role") == "user")
                row = AITerminalCliAudit(
                    tenant_id=srv.tenant_id,
                    server_id=srv.id,
                    owner_id=prof.user_id,
                    linux_username=linux_user,
                    cli_session_id=cli_sid,
                    project_dir=str(item.get("project_dir") or "")[:300],
                    title=redact_sensitive_text(str(item.get("title") or "终端 CLI 会话"))[:240],
                    model=str(item.get("model") or "")[:100],
                    turns_count=max(user_turns, len(trimmed)),
                    last_byte_offset=int(item.get("new_offset") or 0),
                    file_mtime=float(item.get("file_mtime") or 0.0),
                    turns_summary=trimmed,
                    last_active_at=last_active,
                )
                db.add(row)
                existing_map[key] = row
                synced_sessions += 1
                new_messages_total += len(trimmed)
            else:
                existing_msgs = list(row.turns_summary or [])
                seen_ids = {str(m.get("id")) for m in existing_msgs}
                added = 0
                for m in sanitized_delta:
                    if m["id"] not in seen_ids:
                        existing_msgs.append(m)
                        seen_ids.add(m["id"])
                        added += 1
                if len(existing_msgs) > MAX_STORED_MESSAGES_PER_SESSION:
                    existing_msgs = existing_msgs[-MAX_STORED_MESSAGES_PER_SESSION:]
                row.turns_summary = existing_msgs
                row.turns_count = max(row.turns_count, len(existing_msgs))
                row.last_byte_offset = int(item.get("new_offset") or row.last_byte_offset)
                row.file_mtime = float(item.get("file_mtime") or row.file_mtime)
                if item.get("model"):
                    row.model = str(item["model"])[:100]
                if item.get("project_dir") and not row.project_dir:
                    row.project_dir = str(item["project_dir"])[:300]
                if last_active > row.last_active_at:
                    row.last_active_at = last_active
                synced_sessions += 1
                new_messages_total += added

    # 自动清理超过 90 天的历史终端 CLI 审计记录，保证数据库体积恒定可控
    prune_cutoff = datetime.now(timezone.utc) - timedelta(days=TERMINAL_AUDIT_RETENTION_DAYS)
    prune_stmt = delete(AITerminalCliAudit).where(AITerminalCliAudit.last_active_at < prune_cutoff)
    if tenant_id is not None:
        prune_stmt = prune_stmt.where(AITerminalCliAudit.tenant_id == tenant_id)
    pruned_res = await db.execute(prune_stmt)
    pruned_count = int(pruned_res.rowcount or 0)

    await db.commit()
    return {
        "synced_servers": synced_servers,
        "synced_sessions": synced_sessions,
        "new_messages": new_messages_total,
        "pruned_old_sessions": pruned_count,
    }


async def terminal_cli_audit_sync_loop(stop_event: asyncio.Event) -> None:
    """ai-worker 后台守护协程：每 5 分钟增量同步一次在线宿主机终端 CLI 对话摘要"""
    # 启动后稍等 20s 让 Host Agent 完成建连
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=20.0)
        return
    except asyncio.TimeoutError:
        pass

    while not stop_event.is_set():
        try:
            async with async_session_factory() as db:
                stat = await sync_terminal_cli_audits(db)
                if stat["new_messages"] or stat["pruned_old_sessions"]:
                    logger.info("🖥️ 终端 CLI 对话审计增量同步完成: %s", stat)
        except Exception as exc:
            logger.warning("终端 CLI 审计同步异常: %s", exc)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=300.0)  # 5 分钟
        except asyncio.TimeoutError:
            pass
