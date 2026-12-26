"""
任务直派 Claude 会话台与批量派发业务核心服务（DomainRegistry 驱动版）

通过 DomainRegistry 统一解耦实体渲染、派发联动（Fail-Soft）与终态幂等回写：
- 已内置支持：defect / test_plan（兼容别名 plan）/ execution / suite / project / requirement
- 后续新增 project_plan / wiki 等域时，只需在 adapters/domains/ 注册即可自动具备一键派发与回写能力。
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.modules.ai_platform.adapters.registry import domain_registry
from app.modules.ai_platform.claude.runtime import enqueue_and_dispatch_prompt, resolve_session_access
from app.modules.ai_platform.models.claude import (
    AIClaudeBatchItem,
    AIClaudeBatchTask,
    AIClaudeSession,
)

logger = logging.getLogger(__name__)


async def _render_entity_brief(
    db: AsyncSession, tenant_id: uuid.UUID, entity_type: str, entity_id: str
) -> tuple[str, str]:
    """委托 DomainRegistry 渲染实体结构化派发模板，返回 `(title, prompt_block)`"""
    provider = domain_registry.get_entity_provider(entity_type)
    if provider is not None:
        return await provider.render_dispatch_prompt(db, tenant_id, str(entity_id))
    return f"{entity_type}:{str(entity_id)[:8]}", f"- 实体 `{entity_type}` ID: `{entity_id}`"


async def render_batch_prompt(
    db: AsyncSession,
    tenant_id: uuid.UUID,
    items: list[AIClaudeBatchItem],
    extra_prompt: str = "",
) -> str:
    is_suite_exec = bool(items) and all(it.entity_type == "suite" for it in items)
    if is_suite_exec:
        blocks: list[str] = [
            "## NovaDev 测试轮次自动化执行任务",
            "你当前扮演自动化测试执行工程师（**不要修改业务代码仓库**）。请严格按照下方用例与测试环境逐条执行验证、上传真实截图/日志证据、并通过平台 MCP 工具逐条写回待人工复核结果；最后输出简洁的执行汇总报告：\n",
        ]
    else:
        blocks = [
            "## NovaDev 派发执行任务",
            "请逐项分析以下平台工作项，结合代码仓库定位根因、制定或实施修复方案，并在最后按条目编号汇总处理结论：\n",
        ]
    for idx, it in enumerate(items, 1):
        _, blk = await _render_entity_brief(db, tenant_id, it.entity_type, it.entity_id)
        blocks.append(f"#### ({idx}) {blk}")
    if extra_prompt.strip():
        blocks.append(f"\n### 派发人补充要求\n{extra_prompt.strip()}")
    return "\n".join(blocks)


async def create_claude_batch_task_core(
    *,
    db: AsyncSession,
    creator: User,
    session_id: uuid.UUID | None,
    entity_type: str,
    entity_ids: list[str],
    strategy: str = "merged",
    extra_prompt: str = "",
) -> AIClaudeBatchTask:
    """创建批量派发任务并（在目标会话空闲时）立即启动第一轮执行"""
    if not entity_ids:
        raise ValueError("至少需要选择一个待派发实体")
    if not domain_registry.is_supported_entity_type(entity_type):
        supported = ", ".join(domain_registry.supported_entity_tokens())
        raise ValueError(f"不支持的派发实体类型 '{entity_type}'（支持: {supported}）")
    canonical_type = domain_registry.normalize_entity_type(entity_type)
    provider = domain_registry.get_entity_provider(canonical_type)

    if strategy not in ("merged", "per_item"):
        strategy = "merged"

    sess: AIClaudeSession | None = None
    if session_id is not None:
        sess, role = await resolve_session_access(db, creator, session_id)
        if role == "view":
            raise PermissionError("只读分享者无权向该 Claude 会话派发任务")
    else:
        sess = (
            await db.execute(
                select(AIClaudeSession)
                .where(
                    AIClaudeSession.tenant_id == creator.tenant_id,
                    AIClaudeSession.owner_id == creator.id,
                    AIClaudeSession.status != "archived",
                )
                .order_by(desc(AIClaudeSession.updated_at))
                .limit(1)
            )
        ).scalars().first()
        if sess is None:
            raise ValueError("未找到可用的 Claude 会话台会话，请先创建一个会话")

    batch = AIClaudeBatchTask(
        id=uuid.uuid4(),
        tenant_id=creator.tenant_id,
        creator_id=creator.id,
        session_id=sess.id,
        strategy=strategy,
        status="queued",
        extra_prompt=extra_prompt,
        total_items=len(entity_ids),
    )
    db.add(batch)
    await db.flush()

    for raw_id in entity_ids:
        title, _ = await _render_entity_brief(db, creator.tenant_id, canonical_type, str(raw_id))
        item = AIClaudeBatchItem(
            tenant_id=creator.tenant_id,
            batch_task_id=batch.id,
            entity_type=canonical_type,
            entity_id=str(raw_id),
            entity_title=title[:240],
            status="queued",
        )
        db.add(item)
        if provider and provider.on_dispatch_started:
            await provider.on_dispatch_started(db, creator, str(raw_id), batch.id)

    await db.commit()

    # 尝试即时推进第一批（Watcher 也会在 3s 内兜底扫描）
    await try_advance_batch_task(db, batch.id)
    await db.refresh(batch)
    return batch


async def try_advance_batch_task(db: AsyncSession, batch_task_id: uuid.UUID) -> None:
    """将待执行的批量任务项提交至目标 Claude 会话"""
    batch = (await db.execute(select(AIClaudeBatchTask).where(AIClaudeBatchTask.id == batch_task_id))).scalars().first()
    if batch is None or batch.status in ("succeeded", "partial", "failed") or batch.session_id is None:
        return

    sess = (await db.execute(select(AIClaudeSession).where(AIClaudeSession.id == batch.session_id))).scalars().first()
    creator = (await db.execute(select(User).where(User.id == batch.creator_id))).scalars().first()
    if sess is None or creator is None:
        return

    if batch.active_run_id is not None:
        return

    queued_items = list(
        (
            await db.execute(
                select(AIClaudeBatchItem)
                .where(
                    AIClaudeBatchItem.batch_task_id == batch.id,
                    AIClaudeBatchItem.status == "queued",
                )
            )
        ).scalars().all()
    )
    if not queued_items:
        return

    target_items = queued_items if batch.strategy == "merged" else [queued_items[0]]
    prompt = await render_batch_prompt(db, batch.tenant_id, target_items, extra_prompt=batch.extra_prompt)
    run = await enqueue_and_dispatch_prompt(db, sess=sess, actor=creator, prompt=prompt, source="batch")

    batch.status = "running"
    batch.active_run_id = run.id
    for it in target_items:
        it.status = "running"
        it.run_id = run.id
        it.attempts = int(it.attempts or 0) + 1
    await db.commit()


async def writeback_batch_item_comment_idempotent(
    db: AsyncSession,
    creator_id: uuid.UUID,
    item: AIClaudeBatchItem,
    summary: str,
) -> None:
    """终态幂等回写处理结论（`commented=True` 防重，委托 DomainRegistry）"""
    if item.commented:
        return
    provider = domain_registry.get_entity_provider(item.entity_type)
    if provider and provider.on_dispatch_finished:
        await provider.on_dispatch_finished(db, creator_id, item.tenant_id, str(item.entity_id), summary)
    item.commented = True
    item.result_summary = summary[:4000]
