"""测试管理域 AI 适配器（需求文档实体快照 + 需求文档知识源，由 test_management 自主注册）"""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.module_registry import module_registry
from app.models.execution_suite import ExecutionSuite
from app.models.requirement_document import RequirementDocument
from app.models.test_case import TestCase
from app.models.user import User
from app.modules.ai_platform.adapters.registry import (
    EntityContextProvider,
    EntityContextSnapshot,
    KnowledgeSourceProvider,
    domain_registry,
)
from app.modules.ai_platform.adapters.testops_tools import get_visible_projects
from app.modules.projects.facade import get_projects_map
from app.modules.test_management.models import TMTestPlan


def _extract_query_terms(query: str) -> list[str]:
    raw = str(query or "").strip()
    parts = [p.strip() for p in re.split(r"[\s,，。；;:/\\|]+", raw) if len(p.strip()) >= 2]
    if not parts and raw:
        parts = [raw]
    return parts[:6]


def _score_text_fields(terms: list[str], *, title: str = "", code: str = "", body: str = "") -> float:
    low_title = (title or "").lower()
    low_code = (code or "").lower()
    low_body = (body or "").lower()
    score = 0.0
    for t in terms:
        tl = t.lower()
        if tl in low_title:
            score += 4.0
        if tl in low_code:
            score += 3.0
        cnt = low_body.count(tl)
        if cnt:
            score += min(cnt, 5) * 1.0
    return score


async def _get_requirement_snapshot(db: AsyncSession, user: User, entity_id: str) -> EntityContextSnapshot:
    rid = uuid.UUID(str(entity_id))
    doc = (
        await db.execute(
            select(RequirementDocument).where(
                RequirementDocument.id == rid,
                RequirementDocument.tenant_id == user.tenant_id,
            )
        )
    ).scalars().first()
    if doc is None:
        raise ValueError(f"需求文档不存在: {entity_id}")

    proj_name = ""
    if doc.project_id:
        visible = await get_visible_projects(db, user)
        if not user.is_superuser and doc.project_id not in {p.id for p in visible}:
            raise PermissionError("无权访问该需求文档所属项目")
        proj_obj = next((p for p in visible if p.id == doc.project_id), None)
        proj_name = proj_obj.name if proj_obj else ""

    case_cnt = 0
    try:
        case_cnt = int(
            (
                await db.execute(select(func.count(TestCase.id)).where(TestCase.document_id == doc.id))
            ).scalar()
            or 0
        )
    except Exception:
        pass

    lines = [
        f"### 当前需求文档：{doc.name}",
        f"- **编码**：`{doc.code}` | **版本**：v{doc.version} | **已关联用例**：{case_cnt} 条",
    ]
    if proj_name:
        lines.append(f"- **所属项目**：{proj_name}")
    if doc.link:
        lines.append(f"- **文档链接**：{doc.link}")
    if doc.filename:
        lines.append(f"- **附件文件名**：{doc.filename}")

    return EntityContextSnapshot(
        entity_type="requirement",
        entity_id=str(doc.id),
        title=doc.name,
        project_id=str(doc.project_id) if doc.project_id else None,
        project_name=proj_name,
        url_path="/ai/documents",
        summary_md="\n".join(lines)[:2000],
        meta={"code": doc.code, "version": doc.version, "case_count": case_cnt},
    )


async def _render_requirement_dispatch(db: AsyncSession, tenant_id: uuid.UUID, entity_id: str) -> tuple[str, str]:
    try:
        rid = uuid.UUID(str(entity_id))
    except ValueError:
        return f"requirement:{entity_id}", f"- **requirement `{entity_id}`**"
    doc = (
        await db.execute(
            select(RequirementDocument).where(
                RequirementDocument.id == rid,
                RequirementDocument.tenant_id == tenant_id,
            )
        )
    ).scalars().first()
    if not doc:
        return f"requirement:{entity_id[:8]}", f"- 需求文档 ID: `{entity_id}`"
    block = (
        f"### 需求文档 [{doc.code}] {doc.name}\n"
        f"- 文档 ID: `{doc.id}` | 版本: v{doc.version}\n"
        + (f"- 文档链接: {doc.link}\n" if doc.link else "")
        + "- 请分析该需求的边界条件、潜在风险点，并给出研发拆解或测试覆盖建议。\n"
    )
    return f"[{doc.code}] {doc.name}", block


REQUIREMENT_PROVIDER = EntityContextProvider(
    entity_type="requirement",
    display_label="需求文档",
    get_snapshot=_get_requirement_snapshot,
    render_dispatch_prompt=_render_requirement_dispatch,
    url_path=lambda _eid: "/ai/documents",
)


async def _fetch_requirement_docs(db: AsyncSession, tenant_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(RequirementDocument)
            .where(RequirementDocument.tenant_id == tenant_id, RequirementDocument.is_deleted == False)  # noqa: E712
            .order_by(desc(RequirementDocument.updated_at))
            .limit(200)
        )
    ).scalars().all()
    return [
        {
            "entity_id": str(r.id),
            "project_id": str(r.project_id) if r.project_id else None,
            "title": r.name or r.filename or str(r.id)[:8],
            "body": f"{r.code or ''} {r.filename or ''} {r.link or ''}",
            "url_path": "/ai/documents",
        }
        for r in rows
    ]


async def _filter_visible_requirements(db: AsyncSession, user: User, ids: list[str]) -> set[str]:
    uuids = []
    for raw in ids:
        try:
            uuids.append(uuid.UUID(raw))
        except ValueError:
            continue
    if not uuids:
        return set()
    rows = (
        await db.execute(
            select(RequirementDocument.id, RequirementDocument.project_id).where(
                RequirementDocument.tenant_id == user.tenant_id,
                RequirementDocument.is_deleted == False,  # noqa: E712
                RequirementDocument.id.in_(uuids),
            )
        )
    ).all()
    if user.is_superuser:
        return {str(r[0]) for r in rows}
    vis_pids = {p.id for p in await get_visible_projects(db, user)}
    return {str(r[0]) for r in rows if r[1] is None or r[1] in vis_pids}


async def _search_requirements(
    db: AsyncSession,
    user: User,
    query: str,
    project_id: uuid.UUID | None,
    limit: int,
) -> list[dict[str, Any]]:
    terms = _extract_query_terms(query)
    if not terms:
        return []
    conds = []
    for t in terms:
        like = f"%{t}%"
        conds.extend(
            [
                RequirementDocument.name.ilike(like),
                RequirementDocument.code.ilike(like),
                RequirementDocument.filename.ilike(like),
            ]
        )
    stmt = select(RequirementDocument).where(
        RequirementDocument.tenant_id == user.tenant_id,
        RequirementDocument.is_deleted == False,  # noqa: E712
        RequirementDocument.is_folder == False,  # noqa: E712
        or_(*conds),
    )
    if project_id is not None:
        stmt = stmt.where(RequirementDocument.project_id == project_id)
    rows = (await db.execute(stmt.order_by(desc(RequirementDocument.updated_at)).limit(limit * 3))).scalars().all()
    out: list[dict[str, Any]] = []
    for r in rows:
        sc = _score_text_fields(terms, title=r.name or "", code=r.code or "", body=f"{r.filename or ''} {r.link or ''}")
        if sc <= 0:
            continue
        out.append(
            {
                "entity_id": str(r.id),
                "project_id": r.project_id,
                "title": f"[{r.code}] {r.name}" if r.code else (r.name or r.filename or str(r.id)[:8]),
                "snippet": f"文件：{r.filename or '-'} | 版本：v{r.version or 1} | 状态：{r.status}",
                "url_path": "/ai/documents",
                "score": sc,
                "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            }
        )
    out.sort(key=lambda x: x["score"], reverse=True)
    return out[:limit]


REQUIREMENT_KB_PROVIDER = KnowledgeSourceProvider(
    source_type="requirement",
    display_label="需求文档",
    description="平台内上传与维护的需求文档及版本记录",
    fetch_documents=_fetch_requirement_docs,
    filter_visible_ids=_filter_visible_requirements,
    search_documents=_search_requirements,
)


async def _get_suite_snapshot(db: AsyncSession, user: User, entity_id: str) -> EntityContextSnapshot:
    sid = uuid.UUID(str(entity_id))
    su = (
        await db.execute(
            select(ExecutionSuite).where(
                ExecutionSuite.id == sid,
                ExecutionSuite.tenant_id == user.tenant_id,
                ExecutionSuite.is_deleted == False,  # noqa: E712
            )
        )
    ).scalars().first()
    if su is None:
        raise ValueError(f"测试套件/轮次不存在: {entity_id}")
    proj_id = getattr(su, "project_id", None)
    proj_name = ""
    if proj_id:
        pmap = await get_projects_map(db, user.tenant_id, [proj_id])
        brief = pmap.get(proj_id)
        proj_name = brief.name if brief else ""
    title = getattr(su, "name", None) or f"套件 {str(su.id)[:8]}"
    lines = [
        f"### 测试轮次/套件：{title}",
        f"- **ID**：`{su.id}` | **端类型**：`{getattr(su, 'platform_type', 'web')}` | **状态**：`{su.status}`",
    ]
    if proj_name:
        lines.append(f"- **所属项目**：{proj_name}")
    return EntityContextSnapshot(
        entity_type="suite",
        entity_id=str(su.id),
        title=title,
        project_id=str(proj_id) if proj_id else None,
        project_name=proj_name,
        url_path=f"/testing/suites/{su.id}",
        summary_md="\n".join(lines)[:2000],
        meta={
            "platform_type": getattr(su, "platform_type", "web"),
            "status": su.status,
            "ai_dispatch_generation": int(getattr(su, "ai_dispatch_generation", 0) or 0),
        },
    )


async def _render_suite_dispatch(db: AsyncSession, tenant_id: uuid.UUID, entity_id: str) -> tuple[str, str]:
    try:
        sid = uuid.UUID(str(entity_id))
    except ValueError:
        return f"suite:{entity_id}", f"- **suite `{entity_id}`**"
    su = (
        await db.execute(
            select(ExecutionSuite).where(
                ExecutionSuite.id == sid,
                ExecutionSuite.tenant_id == tenant_id,
                ExecutionSuite.is_deleted == False,  # noqa: E712
            )
        )
    ).scalars().first()
    if not su:
        return f"suite:{entity_id[:8]}", f"- 测试轮次/套件 ID: `{entity_id}`"
    title = getattr(su, "name", None) or f"套件 {str(su.id)[:8]}"
    plat = getattr(su, "platform_type", "web") or "web"
    gen = int(getattr(su, "ai_dispatch_generation", 0) or 0)
    ctx = getattr(su, "target_context_json", None) or {}
    ctx_lines = []
    if isinstance(ctx, dict):
        if ctx.get("url"):
            ctx_lines.append(f"- 被测地址/包路径：`{ctx['url']}`")
        if ctx.get("build_ref"):
            ctx_lines.append(f"- 构建版本/分支：`{ctx['build_ref']}`")
        if ctx.get("test_account"):
            ctx_lines.append(f"- 测试账号/凭据：`{ctx['test_account']}`")
    block = (
        f"### 测试轮次/套件 {title} (`{su.id}`)\n"
        f"- 端类型：`{plat}` | 派发代次：`{gen}`\n"
        + ("\n".join(ctx_lines) + "\n" if ctx_lines else "")
        + f"- 请先调用 `mcp__novadev__get_suite_cases_for_ai(suite_id='{su.id}', only_queued=True)` 获取本次待执行用例，逐条真实测试并经 `mcp__novadev__upload_test_evidence` 上传截图/日志证据，再调用 `mcp__novadev__record_ai_test_result` 写回待人工复核结果（务必携带 `dispatch_generation={gen}`）；无法自动执行的用例请标 `unrunnable` 并写明原因。\n"
    )
    return title, block


async def _get_tm_plan_snapshot(db: AsyncSession, user: User, entity_id: str) -> EntityContextSnapshot:
    pid = uuid.UUID(str(entity_id))
    pl = (
        await db.execute(
            select(TMTestPlan).where(
                TMTestPlan.id == pid,
                TMTestPlan.tenant_id == user.tenant_id,
                TMTestPlan.is_deleted == False,  # noqa: E712
            )
        )
    ).scalars().first()
    if pl is None:
        raise ValueError(f"功能测试计划不存在: {entity_id}")
    proj_name = ""
    if pl.project_id:
        pmap = await get_projects_map(db, user.tenant_id, [pl.project_id])
        brief = pmap.get(pl.project_id)
        proj_name = brief.name if brief else ""
    return EntityContextSnapshot(
        entity_type="tm_plan",
        entity_id=str(pl.id),
        title=f"[{pl.plan_code}] {pl.name}",
        project_id=str(pl.project_id) if pl.project_id else None,
        project_name=proj_name,
        url_path=f"/testing/plans/{pl.id}",
        summary_md=f"### 功能测试计划 [{pl.plan_code}] {pl.name}\n- 状态：`{pl.status}`\n- 说明：{pl.description or '-'}",
        meta={"plan_code": pl.plan_code, "status": pl.status},
    )


async def _render_tm_plan_dispatch(db: AsyncSession, tenant_id: uuid.UUID, entity_id: str) -> tuple[str, str]:
    try:
        pid = uuid.UUID(str(entity_id))
    except ValueError:
        return f"tm_plan:{entity_id}", f"- **tm_plan `{entity_id}`**"
    pl = (
        await db.execute(
            select(TMTestPlan).where(
                TMTestPlan.id == pid,
                TMTestPlan.tenant_id == tenant_id,
                TMTestPlan.is_deleted == False,  # noqa: E712
            )
        )
    ).scalars().first()
    if not pl:
        return f"tm_plan:{entity_id[:8]}", f"- 功能测试计划 ID: `{entity_id}`"
    return f"[{pl.plan_code}] {pl.name}", f"### 功能测试计划 [{pl.plan_code}] {pl.name} (`{pl.id}`)\n- 请分析该测试计划的覆盖范围、风险点与回归建议。\n"


async def _get_test_case_snapshot(db: AsyncSession, user: User, entity_id: str) -> EntityContextSnapshot:
    cid = uuid.UUID(str(entity_id))
    tc = (
        await db.execute(
            select(TestCase).where(
                TestCase.id == cid,
                TestCase.tenant_id == user.tenant_id,
                TestCase.is_deleted == False,  # noqa: E712
            )
        )
    ).scalars().first()
    if tc is None:
        raise ValueError(f"测试用例不存在: {entity_id}")
    proj_name = ""
    if tc.project_id:
        pmap = await get_projects_map(db, user.tenant_id, [tc.project_id])
        brief = pmap.get(tc.project_id)
        proj_name = brief.name if brief else ""
    summary = (
        f"### 测试用例 [{tc.case_number}] {tc.title}\n"
        f"- **优先级**：`{tc.priority}` | **评审态**：`{tc.review_status}` | **适用端**：`{tc.platforms}`\n"
        f"- **模块**：{tc.module or '未分类'}\n"
        f"- **前置条件**：{tc.precondition or '无'}\n"
        f"- **步骤**：{(tc.steps or '')[:500]}\n"
        f"- **预期**：{(tc.expected_result or '')[:500]}"
    )
    return EntityContextSnapshot(
        entity_type="test_case",
        entity_id=str(tc.id),
        title=f"[{tc.case_number}] {tc.title}",
        project_id=str(tc.project_id) if tc.project_id else None,
        project_name=proj_name,
        url_path=f"/cases/list?caseId={tc.id}",
        summary_md=summary[:2000],
        meta={"case_number": tc.case_number, "priority": str(tc.priority), "review_status": tc.review_status},
    )


async def _render_test_case_dispatch(db: AsyncSession, tenant_id: uuid.UUID, entity_id: str) -> tuple[str, str]:
    try:
        cid = uuid.UUID(str(entity_id))
    except ValueError:
        return f"test_case:{entity_id}", f"- **test_case `{entity_id}`**"
    tc = (
        await db.execute(
            select(TestCase).where(
                TestCase.id == cid,
                TestCase.tenant_id == tenant_id,
                TestCase.is_deleted == False,  # noqa: E712
            )
        )
    ).scalars().first()
    if not tc:
        return f"test_case:{entity_id[:8]}", f"- 测试用例 ID: `{entity_id}`"
    return (
        f"[{tc.case_number}] {tc.title}",
        f"### 测试用例 [{tc.case_number}] {tc.title}\n- 适用端：{tc.platforms}\n- 步骤：{(tc.steps or '')[:400]}\n- 预期：{(tc.expected_result or '')[:400]}\n",
    )


async def _on_suite_dispatch_finished(
    db: AsyncSession,
    _creator_id: uuid.UUID,
    tenant_id: uuid.UUID,
    entity_id: str,
    _summary: str,
) -> None:
    """Claude 轮次派发终态回调：释放统一物理真机锁并收敛未回报的 queued/running 用例"""
    try:
        sid = uuid.UUID(str(entity_id))
    except ValueError:
        return
    from app.modules.test_management.facade import release_suite_ai_dispatch_resources

    await release_suite_ai_dispatch_resources(db, tenant_id=tenant_id, suite_id=sid)


SUITE_PROVIDER = EntityContextProvider(
    entity_type="suite",
    display_label="测试轮次/套件",
    aliases=("execution_suite",),
    get_snapshot=_get_suite_snapshot,
    render_dispatch_prompt=_render_suite_dispatch,
    on_dispatch_finished=_on_suite_dispatch_finished,
    url_path=lambda eid: f"/testing/suites/{eid}",
)

TM_PLAN_PROVIDER = EntityContextProvider(
    entity_type="tm_plan",
    display_label="功能测试计划",
    get_snapshot=_get_tm_plan_snapshot,
    render_dispatch_prompt=_render_tm_plan_dispatch,
    url_path=lambda eid: f"/testing/plans/{eid}",
)

TEST_CASE_PROVIDER = EntityContextProvider(
    entity_type="test_case",
    display_label="测试用例",
    get_snapshot=_get_test_case_snapshot,
    render_dispatch_prompt=_render_test_case_dispatch,
    url_path=lambda eid: f"/cases/list?caseId={eid}",
)


def register_test_management_ai_adapters() -> None:
    if not module_registry.is_enabled("ai_platform"):
        return
    domain_registry.register_entity_provider(REQUIREMENT_PROVIDER)
    domain_registry.register_entity_provider(SUITE_PROVIDER)
    domain_registry.register_entity_provider(TM_PLAN_PROVIDER)
    domain_registry.register_entity_provider(TEST_CASE_PROVIDER)
    domain_registry.register_kb_provider(REQUIREMENT_KB_PROVIDER)


__all__ = [
    "REQUIREMENT_PROVIDER",
    "SUITE_PROVIDER",
    "TM_PLAN_PROVIDER",
    "TEST_CASE_PROVIDER",
    "REQUIREMENT_KB_PROVIDER",
    "register_test_management_ai_adapters",
]
