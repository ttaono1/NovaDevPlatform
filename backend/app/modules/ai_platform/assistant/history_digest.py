"""
长会话自动滚动摘要压缩 + 候选项目记忆提炼（history_digest）

核心保障（v3 定稿）：
1. 绝不重名建表：复用 `ai_conversation_digests`（含 v78 扩列 `upto_message_id`、`compacted_count`）；
2. 跨 Worker 分布式锁：使用 Redis `SET NX EX 45` + Lua 校验令牌原子释放（Redis 不可用时降级进程内 `asyncio.Lock`）；
3. 精准游标与向后兼容：按 `(created_at, id)` 复合序切分已压缩消息，兼容老记录 `upto_message_id IS NULL`（回退 `upto_message_created_at`）；
4. 唯一确认通道与防噪音：仅 `scope_type == "project"` 会话提炼候选记忆，Prompt 传入已有 `AIScopeMemory` 标题列表去重（无长期价值则返回 `[]`），统一生成 `AIIntent(intent_type="propose_scope_memory")` 进草稿箱人工确认。
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import uuid
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from sqlalchemy import asc, desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import redis_client
from app.models.user import User
from app.modules.ai_platform.facade import ai_service
from app.modules.ai_platform.models.assistant import (
    AIConversation,
    AIConversationDigest,
    AIIntent,
    AIMessage,
    AIScopeMemory,
)

logger = logging.getLogger(__name__)

COMPACT_THRESHOLD = 40
KEEP_RECENT_WINDOW = 24
DIGEST_INPUT_MAX_CHARS = 18000
DIGEST_SUMMARY_MAX_CHARS = 1600
MAX_CANDIDATE_MEMORIES = 3
LOCK_TTL_SECONDS = 45

_LOCAL_LOCKS: dict[str, asyncio.Lock] = {}

_RELEASE_LUA = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
else
    return 0
end
"""


def _get_local_lock(conv_id: str) -> asyncio.Lock:
    lock = _LOCAL_LOCKS.get(conv_id)
    if lock is None:
        lock = asyncio.Lock()
        _LOCAL_LOCKS[conv_id] = lock
    return lock


@asynccontextmanager
async def _acquire_digest_lock(conv_id: str) -> AsyncIterator[bool]:
    """跨 Worker Redis 锁（Redis 不可用时安全降级进程内 asyncio.Lock）"""
    key = f"lock:ai_digest:{conv_id}"
    token = secrets.token_hex(12)
    acquired_redis = False
    use_local = False

    try:
        res = await redis_client.set(key, token, nx=True, ex=LOCK_TTL_SECONDS)
        if res:
            acquired_redis = True
        else:
            yield False
            return
    except Exception as exc:
        logger.debug("Redis 摘要锁不可用，降级为进程内锁: %s", exc)
        use_local = True

    if use_local:
        local = _get_local_lock(conv_id)
        if local.locked():
            yield False
            return
        async with local:
            yield True
        return

    try:
        yield True
    finally:
        if acquired_redis:
            try:
                await redis_client.eval(_RELEASE_LUA, 1, key, token)
            except Exception:
                pass


def split_messages_after_digest(
    all_msgs: list[AIMessage],
    latest_digest: AIConversationDigest | None,
) -> tuple[list[AIMessage], list[AIMessage]]:
    """按 `(created_at, id)` 复合序（兼容旧行 `upto_message_id IS NULL`）切分已压缩与未压缩消息"""
    if latest_digest is None:
        return [], list(all_msgs)

    cutoff_id = latest_digest.upto_message_id
    cutoff_ts = latest_digest.upto_message_created_at

    if cutoff_id is not None:
        for idx, m in enumerate(all_msgs):
            if m.id == cutoff_id:
                return list(all_msgs[: idx + 1]), list(all_msgs[idx + 1 :])

    # 兼容历史老记录（upto_message_id IS NULL 或消息已删除）
    compacted: list[AIMessage] = []
    uncompacted: list[AIMessage] = []
    for m in all_msgs:
        if m.created_at < cutoff_ts or (
            m.created_at == cutoff_ts and (cutoff_id is None or str(m.id) <= str(cutoff_id))
        ):
            compacted.append(m)
        else:
            uncompacted.append(m)
    return compacted, uncompacted


def _parse_digest_json(raw_text: str) -> tuple[str, list[dict[str, str]]]:
    """解析模型返回的结构化摘要 JSON；非 JSON 时安全退化为纯文本摘要 + 空记忆列表"""
    s = (raw_text or "").strip()
    if not s:
        return "", []
    # 剥离 ```json ... ``` 围栏
    if s.startswith("```"):
        lines = s.splitlines()
        if len(lines) >= 3 and lines[-1].strip().startswith("```"):
            s = "\n".join(lines[1:-1]).strip()
    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            summary = str(obj.get("summary") or "").strip()
            raw_mems = obj.get("memories") or []
            memories: list[dict[str, str]] = []
            if isinstance(raw_mems, list):
                for item in raw_mems[:MAX_CANDIDATE_MEMORIES]:
                    if not isinstance(item, dict):
                        continue
                    t = str(item.get("title") or "").strip()
                    c = str(item.get("content") or "").strip()
                    cat = str(item.get("category") or "convention").strip() or "convention"
                    if cat not in ("convention", "architecture", "pitfall", "business"):
                        cat = "convention"
                    if t and c:
                        memories.append({"category": cat, "title": t[:120], "content": c[:1200]})
            return summary[:DIGEST_SUMMARY_MAX_CHARS], memories
    except Exception:
        pass
    return (raw_text or "").strip()[:DIGEST_SUMMARY_MAX_CHARS], []


async def get_latest_conversation_digest(
    db: AsyncSession,
    conversation_id: uuid.UUID,
) -> AIConversationDigest | None:
    return (
        await db.execute(
            select(AIConversationDigest)
            .where(AIConversationDigest.conversation_id == conversation_id)
            .order_by(desc(AIConversationDigest.created_at), desc(AIConversationDigest.id))
            .limit(1)
        )
    ).scalars().first()


async def compact_conversation_history(
    db: AsyncSession,
    user: User,
    conv: AIConversation,
    *,
    force: bool = False,
) -> dict[str, Any]:
    """
    执行一次滚动摘要压缩（自动或手动触发）。
    - `force=False` 时仅在未压缩消息数 > COMPACT_THRESHOLD 时触发；
    - `force=True` 时只要未压缩消息数 > 6 即可手动压缩；
    - 仅 `conv.scope_type == "project"` 时提炼候选项目记忆并写入去重后的 `AIIntent(propose_scope_memory)`。
    """
    all_msgs = list(
        (
            await db.execute(
                select(AIMessage)
                .where(AIMessage.conversation_id == conv.id)
                .order_by(asc(AIMessage.created_at), asc(AIMessage.id))
            )
        ).scalars().all()
    )
    latest_digest = await get_latest_conversation_digest(db, conv.id)
    compacted_before, uncompacted = split_messages_after_digest(all_msgs, latest_digest)

    min_keep = 6 if force else KEEP_RECENT_WINDOW
    threshold = 8 if force else COMPACT_THRESHOLD
    if len(uncompacted) <= threshold or len(uncompacted) <= min_keep:
        return {
            "compacted": False,
            "reason": "below_threshold",
            "digest": latest_digest.to_dict() if latest_digest else None,
            "proposed_memories": 0,
        }

    async with _acquire_digest_lock(str(conv.id)) as locked:
        if not locked:
            return {
                "compacted": False,
                "reason": "locked_by_another_worker",
                "digest": latest_digest.to_dict() if latest_digest else None,
                "proposed_memories": 0,
            }

        # 获锁后复查最新摘要避免重复压缩
        latest_digest = await get_latest_conversation_digest(db, conv.id)
        compacted_before, uncompacted = split_messages_after_digest(all_msgs, latest_digest)
        if len(uncompacted) <= threshold or len(uncompacted) <= min_keep:
            return {
                "compacted": False,
                "reason": "already_compacted",
                "digest": latest_digest.to_dict() if latest_digest else None,
                "proposed_memories": 0,
            }

        to_compact = uncompacted[:-min_keep]
        if not to_compact:
            return {
                "compacted": False,
                "reason": "nothing_to_compact",
                "digest": latest_digest.to_dict() if latest_digest else None,
                "proposed_memories": 0,
            }

        # 组装待压缩片段（控制预算 <= 18KB）
        parts: list[str] = []
        used_chars = 0
        for m in reversed(to_compact):
            if m.role not in ("user", "assistant"):
                continue
            line = f"[{m.role}]: {(m.content or '')[:400]}"
            if used_chars + len(line) > DIGEST_INPUT_MAX_CHARS:
                break
            parts.append(line)
            used_chars += len(line)
        transcript = "\n".join(reversed(parts))

        is_project_scope = conv.scope_type == "project" and bool(conv.scope_id)
        existing_mem_titles: list[str] = []
        proj_uuid: uuid.UUID | None = None
        if is_project_scope:
            try:
                proj_uuid = uuid.UUID(str(conv.scope_id))
                m_rows = (
                    await db.execute(
                        select(AIScopeMemory.title)
                        .where(
                            AIScopeMemory.tenant_id == user.tenant_id,
                            AIScopeMemory.project_id == proj_uuid,
                        )
                        .limit(50)
                    )
                ).all()
                existing_mem_titles = [str(r[0]).strip() for r in m_rows if r[0]]
            except Exception:
                is_project_scope = False
                proj_uuid = None

        prev_block = f"【已有滚动摘要】\n{latest_digest.summary_md}\n\n" if latest_digest else ""
        if is_project_scope:
            existing_str = "、".join(existing_mem_titles) if existing_mem_titles else "（暂无）"
            sys_prompt = (
                "你是对话压缩器。请将「已有滚动摘要」与「新增早期对话」合并为一份简洁准确的中文滚动摘要，并可选提炼长期项目约定。\n"
                "严格按以下 JSON 格式输出（不要附加 Markdown 以外的解释）：\n"
                '{"summary": "<不超过 600 字的关键事实、锚定项目/缺陷编号、已达成结论>", "memories": [{"category": "convention|architecture|pitfall|business", "title": "...", "content": "..."}]}\n'
                f"注意：当前项目已有记忆标题为：{existing_str}。不要重复提炼已有记忆；如果没有明确、可长期复用的团队约定或架构避坑结论，memories 必须返回空数组 []。"
            )
        else:
            sys_prompt = (
                "你是对话压缩器。请将「已有滚动摘要」与「新增早期对话」合并为不超过 600 字的中文滚动摘要，保留关键事实、编号、结论与约束。\n"
                '严格按 JSON 输出：{"summary": "...", "memories": []}'
            )

        res = await asyncio.wait_for(
            ai_service.complete(
                messages=[
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": f"{prev_block}【新增早期对话】\n{transcript}"},
                ],
                max_tokens=900,
                user_id=user.id,
                tenant_id=user.tenant_id,
                source="assistant_digest",
                session_id=str(conv.id),
            ),
            timeout=30.0,
        )

        summary_text, candidate_mems = _parse_digest_json(res.content)
        if not summary_text:
            raise ValueError("模型未返回有效摘要内容")

        cutoff_msg = to_compact[-1]
        total_compacted = len(compacted_before) + len(to_compact)
        new_digest = AIConversationDigest(
            tenant_id=user.tenant_id,
            conversation_id=conv.id,
            upto_message_created_at=cutoff_msg.created_at,
            upto_message_id=cutoff_msg.id,
            compacted_count=total_compacted,
            summary_md=summary_text,
        )
        db.add(new_digest)

        proposed_count = 0
        if is_project_scope and proj_uuid is not None and candidate_mems:
            existing_lower = {t.lower() for t in existing_mem_titles}
            pending_intents = (
                await db.execute(
                    select(AIIntent)
                    .where(
                        AIIntent.tenant_id == user.tenant_id,
                        AIIntent.intent_type == "propose_scope_memory",
                        AIIntent.status == "pending",
                    )
                    .limit(50)
                )
            ).scalars().all()
            for pi in pending_intents:
                ap = pi.action_payload or {}
                if str(ap.get("project_id") or "") == str(proj_uuid) and ap.get("title"):
                    existing_lower.add(str(ap["title"]).strip().lower())

            for cm in candidate_mems[:MAX_CANDIDATE_MEMORIES]:
                t_low = cm["title"].strip().lower()
                if not t_low or t_low in existing_lower:
                    continue
                existing_lower.add(t_low)
                db.add(
                    AIIntent(
                        tenant_id=user.tenant_id,
                        conversation_id=conv.id,
                        creator_id=user.id,
                        intent_type="propose_scope_memory",
                        title=f"新增项目长期记忆：{cm['title']}",
                        diff_preview={
                            "project_id": str(proj_uuid),
                            "category": cm["category"],
                            "title": cm["title"],
                            "content": cm["content"],
                        },
                        action_payload={
                            "project_id": str(proj_uuid),
                            "category": cm["category"],
                            "title": cm["title"],
                            "content": cm["content"],
                        },
                        status="pending",
                    )
                )
                proposed_count += 1

        await db.commit()
        await db.refresh(new_digest)
        return {
            "compacted": True,
            "digest": new_digest.to_dict(),
            "proposed_memories": proposed_count,
        }


async def prepare_compacted_history(
    db: AsyncSession,
    user: User,
    conv: AIConversation,
) -> list[dict[str, Any]]:
    """供内置助手每轮对话调用：自动按阈值滚动压缩，失败时安全降级回放不丢消息"""
    try:
        await compact_conversation_history(db, user, conv, force=False)
    except Exception as exc:
        logger.warning("长对话自动滚动摘要降级跳过 (conv=%s): %s", conv.id, exc)

    all_msgs = list(
        (
            await db.execute(
                select(AIMessage)
                .where(AIMessage.conversation_id == conv.id)
                .order_by(asc(AIMessage.created_at), asc(AIMessage.id))
            )
        ).scalars().all()
    )
    latest_digest = await get_latest_conversation_digest(db, conv.id)
    _, uncompacted = split_messages_after_digest(all_msgs, latest_digest)

    # 若从未成功压缩且消息较多，依然安全保留最近窗口（绝不丢最新上下文）
    recent = uncompacted[-KEEP_RECENT_WINDOW:] if latest_digest is not None else all_msgs[-30:]

    history_out: list[dict[str, Any]] = []
    if latest_digest and latest_digest.summary_md:
        history_out.append(
            {
                "role": "system",
                "content": (
                    f"【本会话早期历史滚动摘要（已压缩 {latest_digest.compacted_count} 条早期消息，仅供背景参考，实时数据请以工具查询为准）】\n"
                    f"{latest_digest.summary_md}"
                ),
            }
        )
    for m in recent:
        if m.role in ("user", "assistant"):
            history_out.append({"role": m.role, "content": m.content})
    return history_out
