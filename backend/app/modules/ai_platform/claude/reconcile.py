"""
P2-2 Claude 会话服务重启 / 进程失联崩溃对账与 unknown 态人工解门禁（对标 ai-work claude_reconcile.go）

三条核心原则：
1. Host Agent 是运行状态的唯一权威：容器/服务重启或重连后，向 Agent 查询 `exec.state` 核对真实进程与日志。
2. 离线不等于失败：Agent 离线时不盲目改判 running 为 failed，等待重连后再对账。
3. 不可证明的结果统一落 `unknown` 态：自动解锁僵死会话与过期审批，但不静默重放后续写操作队列，待用户点击「确认解除异常」后再放行队列。
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import async_session_factory
from app.core.redis import redis_client
from app.models.user import User
from app.modules.ai_platform.claude.runtime import (
    dispatch_next_queued_run,
    resolve_session_access,
)
from app.modules.ai_platform.host.hub import host_agent_hub
from app.modules.ai_platform.models.claude import (
    AIClaudeApproval,
    AIClaudeRun,
    AIClaudeSession,
)

logger = logging.getLogger(__name__)


async def _acquire_reconcile_lock(server_id: uuid.UUID) -> bool:
    try:
        return bool(await redis_client.set(f"lock:cc_reconcile:{server_id}", "1", nx=True, ex=25))
    except Exception:
        return True


async def _release_reconcile_lock(server_id: uuid.UUID) -> None:
    try:
        await redis_client.delete(f"lock:cc_reconcile:{server_id}")
    except Exception:
        pass


async def _expire_run_pending_approvals(db: AsyncSession, run_id: uuid.UUID, note: str) -> int:
    rows = (
        await db.execute(
            select(AIClaudeApproval).where(
                AIClaudeApproval.run_id == run_id,
                AIClaudeApproval.status == "pending",
            )
        )
    ).scalars().all()
    now = datetime.now(timezone.utc)
    for row in rows:
        row.status = "expired"
        row.decision_note = note[:280]
        row.decided_at = now
    return len(rows)


async def reconcile_server_runs(server_id: uuid.UUID) -> dict[str, int]:
    """
    对指定执行机上的所有滞留 `running` 轮次及僵死 `running/waiting_approval` 会话执行权威对账。
    """
    summary = {
        "checked_runs": 0,
        "still_running": 0,
        "recovered_terminal": 0,
        "marked_unknown": 0,
        "unlocked_sessions": 0,
        "expired_approvals": 0,
    }
    if not await _acquire_reconcile_lock(server_id):
        return summary

    try:
        online = await host_agent_hub.is_online_async(server_id)
        async with async_session_factory() as db:
            sessions = (
                await db.execute(
                    select(AIClaudeSession).where(
                        AIClaudeSession.server_id == server_id,
                        AIClaudeSession.status != "archived",
                    )
                )
            ).scalars().all()
            if not sessions:
                return summary
            sess_map = {s.id: s for s in sessions}
            sids = list(sess_map.keys())

            running_runs = (
                await db.execute(
                    select(AIClaudeRun).where(
                        AIClaudeRun.session_id.in_(sids),
                        AIClaudeRun.status == "running",
                    )
                )
            ).scalars().all()

            active_running_sids: set[uuid.UUID] = set()
            sessions_to_dispatch: set[uuid.UUID] = set()
            now = datetime.now(timezone.utc)

            if online:
                for run in running_runs:
                    summary["checked_runs"] += 1
                    sess = sess_map.get(run.session_id)
                    if sess is None:
                        continue
                    try:
                        st = await host_agent_hub.send_rpc(
                            server_id,
                            "exec.state",
                            {"session_id": str(sess.id), "run_id": str(run.id)},
                            timeout=10.0,
                        )
                    except Exception as exc:
                        # 离线或瞬态超时：遵循原则 2，绝不盲目判失败，等下一轮重连对账
                        logger.debug("exec.state 暂不可达 (server=%s run=%s): %s", server_id, run.id, exc)
                        active_running_sids.add(sess.id)
                        continue

                    agent_status = str((st or {}).get("status") or "not_found")
                    if agent_status == "running":
                        summary["still_running"] += 1
                        active_running_sids.add(sess.id)
                        if st.get("process_epoch"):
                            run.process_epoch = str(st["process_epoch"])
                            sess.process_epoch = str(st["process_epoch"])
                    elif agent_status in ("completed", "failed"):
                        summary["recovered_terminal"] += 1
                        run.status = agent_status
                        if st.get("result_text") and not run.result_text:
                            run.result_text = str(st["result_text"])
                        if st.get("error"):
                            run.error_message = str(st["error"])[:480]
                        if st.get("input_tokens"):
                            run.input_tokens = int(st["input_tokens"])
                        if st.get("output_tokens"):
                            run.output_tokens = int(st["output_tokens"])
                        if st.get("cost_usd"):
                            run.cost_usd = float(st["cost_usd"])
                        run.finished_at = run.finished_at or now
                        summary["expired_approvals"] += await _expire_run_pending_approvals(
                            db, run.id, "服务对账：轮次已结束，自动清理残留审批"
                        )
                        if sess.status in ("running", "waiting_approval"):
                            sess.status = "idle"
                            summary["unlocked_sessions"] += 1
                        sessions_to_dispatch.add(sess.id)
                    else:
                        # not_found / unknown：进程在重启或异常中失联 -> 标 unknown 并释放卡死状态，等人工确认再放行队列
                        summary["marked_unknown"] += 1
                        run.status = "unknown"
                        run.error_message = (
                            str((st or {}).get("error") or "")
                            or "服务或执行机重启导致运行中进程失联，已标记为 unknown；请确认现场后点击「确认解除异常」恢复队列。"
                        )[:480]
                        run.finished_at = run.finished_at or now
                        summary["expired_approvals"] += await _expire_run_pending_approvals(
                            db, run.id, "服务对账：原执行进程已失联，待审批已失效"
                        )
                        if sess.status in ("running", "waiting_approval"):
                            sess.status = "idle"
                            summary["unlocked_sessions"] += 1
            else:
                for run in running_runs:
                    active_running_sids.add(run.session_id)

            # 兜底：若会话停在 running/waiting_approval 但根本没有任何 running 轮次，直接复位为 idle 防止永久假死
            for sess in sessions:
                if sess.status in ("running", "waiting_approval") and sess.id not in active_running_sids:
                    sess.status = "idle"
                    summary["unlocked_sessions"] += 1

            await db.commit()

            for sid in sessions_to_dispatch:
                try:
                    await dispatch_next_queued_run(db, sid)
                except Exception as exc:
                    logger.warning("对账后推进排队失败 (session=%s): %s", sid, exc)

        if summary["marked_unknown"] or summary["recovered_terminal"] or summary["unlocked_sessions"]:
            logger.info("🔧 Claude 崩溃对账完成 (server=%s): %s", server_id, summary)
        return summary
    finally:
        await _release_reconcile_lock(server_id)


async def resolve_unknown_run(
    db: AsyncSession,
    user: User,
    run_id: uuid.UUID,
    *,
    resolution: str = "acknowledged",
) -> dict[str, Any]:
    """人工确认 unknown 态异常轮次：写入 resolution、解锁会话并恢复后续排队指令。"""
    if resolution not in ("acknowledged", "aborted"):
        raise ValueError("resolution 仅允许 acknowledged 或 aborted")
    run = (
        await db.execute(
            select(AIClaudeRun).where(
                AIClaudeRun.id == run_id,
                AIClaudeRun.tenant_id == user.tenant_id,
            )
        )
    ).scalars().first()
    if run is None:
        raise ValueError("执行轮次不存在")

    sess, role = await resolve_session_access(db, user, run.session_id)
    if role not in ("owner", "operate"):
        raise PermissionError("仅会话 Owner 或可协作用户可确认解除异常")
    if run.status != "unknown":
        raise ValueError("当前轮次并非 unknown 异常状态，无需确认")

    now = datetime.now(timezone.utc)
    run.resolution = resolution
    run.resolved_at = now
    if sess.status in ("running", "waiting_approval"):
        sess.status = "idle"
    await _expire_run_pending_approvals(db, run.id, f"用户已确认解除 unknown 异常 ({resolution})")
    await db.commit()

    # 若会话已无其他未确认的 unknown 轮次，立即推进排队队列
    unresolved_left = (
        await db.execute(
            select(AIClaudeRun.id).where(
                AIClaudeRun.session_id == sess.id,
                AIClaudeRun.status == "unknown",
                AIClaudeRun.resolution.is_(None),
            )
        )
    ).scalars().first()
    dispatched = False
    if unresolved_left is None and sess.status == "idle":
        try:
            await dispatch_next_queued_run(db, sess.id)
            dispatched = True
        except Exception as exc:
            logger.warning("解除 unknown 后推进队列异常 (session=%s): %s", sess.id, exc)

    return {
        "resolved": True,
        "run_id": str(run.id),
        "session_id": str(sess.id),
        "resolution": resolution,
        "dispatched_queue": dispatched,
    }


async def reconcile_all_active_servers() -> dict[str, Any]:
    """扫描所有存在 running 轮次或 running/waiting_approval 会话的服务器并执行对账。"""
    async with async_session_factory() as db:
        srv_ids_1 = (
            await db.execute(
                select(AIClaudeSession.server_id)
                .join(AIClaudeRun, AIClaudeRun.session_id == AIClaudeSession.id)
                .where(AIClaudeRun.status == "running")
                .distinct()
            )
        ).scalars().all()
        srv_ids_2 = (
            await db.execute(
                select(AIClaudeSession.server_id)
                .where(AIClaudeSession.status.in_(("running", "waiting_approval")))
                .distinct()
            )
        ).scalars().all()
    targets = set(srv_ids_1) | set(srv_ids_2)
    results: dict[str, Any] = {}
    for sid in targets:
        try:
            results[str(sid)] = await reconcile_server_runs(sid)
        except Exception as exc:
            logger.warning("定时崩溃对账异常 (server=%s): %s", sid, exc)
    return results


async def claude_reconcile_loop(stop_event: asyncio.Event) -> None:
    """ai-worker 常驻巡检：启动 8 秒后首轮全量对账，随后每 60 秒巡检一次。"""
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=8.0)
        return
    except asyncio.TimeoutError:
        pass
    while not stop_event.is_set():
        try:
            await reconcile_all_active_servers()
        except Exception as exc:
            logger.warning("Claude 崩溃对账巡检异常: %s", exc)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=60.0)
        except asyncio.TimeoutError:
            pass


async def _on_host_agent_connected(server_id: uuid.UUID) -> None:
    await asyncio.sleep(1.5)
    try:
        await reconcile_server_runs(server_id)
    except Exception as exc:
        logger.warning("Host Agent 重连对账异常 (server=%s): %s", server_id, exc)


host_agent_hub.register_agent_connect_handler(_on_host_agent_connected)
