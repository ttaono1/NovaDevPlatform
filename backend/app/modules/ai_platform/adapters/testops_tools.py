"""
平台统一业务数据工具集（由内置助手与 `/api/v1/mcp` Claude 会话台 100% 共享）

架构特性：
1. 进程内 SQLAlchemy async 直查（零 HTTP 往返损耗），每次调用强制校验当前 `User` 的项目可见性与 RBAC。
2. 粗粒度聚合查询防 N+1（`batch_project_overview`、`get_daily_report_data`、`get_execution_summary`）。
3. 跨层级 `JobWorkingMemory`：工具调用结果按归一化参数去重缓存 + 锚定实体（`project_id`/`defect_id`/`execution_id`）共享 + 引用自动收集。
4. 字节预算保护（单次工具返回 <= 14KB）防爆上下文。
5. 写操作全部生成 `AIIntent` 待人工确认草稿卡；测试结论复核接口带服务端硬闸门（403 拒绝 AI 自审）。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable
from zoneinfo import ZoneInfo

from sqlalchemy import desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.api_asset import ApiAsset
from app.models.case_execution import CaseExecutionRecord
from app.models.defect import Defect, DefectComment, DefectHistory, DefectModule
from app.models.environment import Environment
from app.models.execution_details import StepExecution
from app.models.project import Project
from app.models.requirement_document import RequirementDocument
from app.models.self_healing import SelfHealingAttempt
from app.models.test_case import TestCase
from app.models.test_execution import TestExecution
from app.models.test_plan import TestPlan
from app.models.test_scenario import TestScenario
from app.models.user import User
from app.models.version import Version
from app.modules.ai_platform.im.feishu_client import load_tenant_feishu_client
from app.modules.ai_platform.im.reminders import CLOSED_DEFECT_STATES, parse_defect_due_datetime
from app.modules.ai_platform.models.assistant import AIIntent, AIScopeMemory

SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
TOOL_RESULT_BYTE_BUDGET = 14 * 1024  # 14 KiB


@dataclass
class JobWorkingMemory:
    """单轮对话或 MCP 会话共享工作记忆（去重缓存 + 锚定实体 + 引用收集）"""

    anchored_project_id: uuid.UUID | None = None
    anchored_entities: dict[str, str] = field(default_factory=dict)
    tool_cache: dict[str, Any] = field(default_factory=dict)
    citations: list[dict[str, str]] = field(default_factory=list)
    created_intents: list[dict[str, Any]] = field(default_factory=list)
    conversation_id: uuid.UUID | None = None
    job_id: uuid.UUID | None = None
    surface: str = "assistant"  # "assistant" | "mcp"

    def cache_key(self, tool_name: str, args: dict[str, Any]) -> str:
        norm = json.dumps(args or {}, sort_keys=True, ensure_ascii=False)
        return f"{tool_name}:{hashlib.sha256(norm.encode('utf-8')).hexdigest()[:16]}"

    def add_citation(self, entity_type: str, entity_id: str, label: str, url: str) -> None:
        if not any(c["type"] == entity_type and c["id"] == entity_id for c in self.citations):
            self.citations.append({"type": entity_type, "id": entity_id, "label": label, "url": url})


@dataclass
class ToolDefinition:
    name: str
    description: str
    input_schema: dict[str, Any]
    default_policy: str  # "allow" | "ask" | "deny"
    is_write: bool
    handler: Callable[[AsyncSession, User, dict[str, Any], JobWorkingMemory], Awaitable[Any]]


async def get_visible_projects(db: AsyncSession, user: User) -> list[Project]:
    """实时查询当前用户有权限查看的项目列表（统一收敛至 projects.facade.get_visible_project_ids）"""
    from app.modules.projects.facade import apply_project_scope_filter, get_visible_project_ids

    visible_ids = await get_visible_project_ids(db, user, module="ai_platform", action="read")
    stmt = (
        select(Project)
        .where(Project.tenant_id == user.tenant_id)
        .options(
            selectinload(Project.project_managers),
            selectinload(Project.product_owners),
            selectinload(Project.dev_leads),
            selectinload(Project.test_leads),
        )
    )
    if hasattr(Project, "is_deleted"):
        stmt = stmt.where(Project.is_deleted.is_(False))
    if visible_ids is not None:
        if not visible_ids:
            return []
        stmt = stmt.where(Project.id.in_(visible_ids))
    return list((await db.execute(stmt)).scalars().all())


def _truncate_to_budget(result_obj: Any) -> str:
    raw = json.dumps(result_obj, ensure_ascii=False, default=str)
    encoded = raw.encode("utf-8")
    if len(encoded) <= TOOL_RESULT_BYTE_BUDGET:
        return raw
    clipped = encoded[: TOOL_RESULT_BYTE_BUDGET - 120].decode("utf-8", errors="ignore")
    return clipped + '\n... [结果已按 14KB 上下文预算截断，请缩小筛选范围查询明细]'


# ===================== 具体业务工具实现 =====================


async def _tool_list_my_projects(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    projs = await get_visible_projects(db, user)
    keyword = str(args.get("keyword") or "").strip().lower()
    if keyword:
        projs = [p for p in projs if keyword in (p.name or "").lower() or keyword in (getattr(p, "key", "") or "").lower()]
    items = [
        {
            "id": str(p.id),
            "name": p.name,
            "description": (p.description or "")[:120],
        }
        for p in projs[:50]
    ]
    if len(items) == 1 and mem.anchored_project_id is None:
        mem.anchored_project_id = uuid.UUID(items[0]["id"])
    return {"total": len(projs), "projects": items}


async def _tool_batch_project_overview(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    """一次查询返回所有可见项目的缺陷统计、P0/P1 未闭环数与近 7 天执行通过率（防 N+1）"""
    projs = await get_visible_projects(db, user)
    if args.get("project_id"):
        try:
            target_pid = uuid.UUID(str(args["project_id"]))
            projs = [p for p in projs if p.id == target_pid]
        except Exception:
            pass
    if not projs:
        return {"projects": []}

    proj_ids = [p.id for p in projs]
    proj_map = {p.id: p.name for p in projs}

    defects = (
        await db.execute(select(Defect).where(Defect.project_id.in_(proj_ids)))
    ).scalars().all()

    since_7d = datetime.now(timezone.utc) - timedelta(days=7)
    execs = (
        await db.execute(
            select(TestExecution.project_id, TestExecution.status, func.count(TestExecution.id))
            .where(TestExecution.project_id.in_(proj_ids), TestExecution.created_at >= since_7d)
            .group_by(TestExecution.project_id, TestExecution.status)
        )
    ).all()

    exec_stats: dict[uuid.UUID, dict[str, int]] = {pid: {"total": 0, "passed": 0, "failed": 0} for pid in proj_ids}
    for pid, st, cnt in execs:
        if pid in exec_stats:
            c = int(cnt or 0)
            exec_stats[pid]["total"] += c
            st_low = str(st or "").lower()
            if "pass" in st_low or "success" in st_low or "completed" in st_low:
                exec_stats[pid]["passed"] += c
            elif "fail" in st_low or "error" in st_low:
                exec_stats[pid]["failed"] += c

    defect_stats: dict[uuid.UUID, dict[str, int]] = {
        pid: {"open_total": 0, "open_p0_p1": 0, "closed_total": 0} for pid in proj_ids
    }
    for d in defects:
        st_clean = (d.status or "").strip()
        is_closed = st_clean in CLOSED_DEFECT_STATES or st_clean.lower() in CLOSED_DEFECT_STATES
        if is_closed:
            defect_stats[d.project_id]["closed_total"] += 1
        else:
            defect_stats[d.project_id]["open_total"] += 1
            if (d.severity or "").upper() in ("P0", "P1", "CRITICAL", "HIGH", "致命", "严重"):
                defect_stats[d.project_id]["open_p0_p1"] += 1

    overview = []
    for pid in proj_ids[:30]:
        es = exec_stats[pid]
        pass_rate = round(es["passed"] * 100.0 / es["total"], 1) if es["total"] > 0 else None
        overview.append(
            {
                "project_id": str(pid),
                "project_name": proj_map[pid],
                "defects": defect_stats[pid],
                "executions_7d": {**es, "pass_rate_pct": pass_rate},
            }
        )
    return {"projects": overview}


async def _tool_get_defect_stats_and_list(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    """支持按项目、责任人（`scope=person` 跨项目视角）、严重度、仅未关闭查询缺陷及统计"""
    projs = await get_visible_projects(db, user)
    visible_pids = {p.id for p in projs}
    if not visible_pids:
        return {"total": 0, "status_breakdown": {}, "items": []}

    stmt = (
        select(Defect)
        .where(Defect.project_id.in_(visible_pids))
        .options(selectinload(Defect.assignees))
        .order_by(desc(Defect.updated_at))
    )
    pid_arg = args.get("project_id") or (str(mem.anchored_project_id) if mem.anchored_project_id and not args.get("assignee_keyword") else None)
    if pid_arg:
        try:
            pid = uuid.UUID(str(pid_arg))
            if pid not in visible_pids:
                raise PermissionError("无权访问该项目缺陷数据")
            stmt = stmt.where(Defect.project_id == pid)
        except ValueError:
            pass

    if args.get("severity"):
        stmt = stmt.where(Defect.severity == str(args["severity"]).upper())

    rows = list((await db.execute(stmt.limit(300))).scalars().all())

    if args.get("only_open", True):
        rows = [
            d
            for d in rows
            if (d.status or "").strip() not in CLOSED_DEFECT_STATES
            and (d.status or "").strip().lower() not in CLOSED_DEFECT_STATES
        ]

    assignee_kw = str(args.get("assignee_keyword") or "").strip().lower()
    if args.get("only_mine"):
        rows = [d for d in rows if any(a.id == user.id for a in (d.assignees or []))]
    elif assignee_kw:
        rows = [
            d
            for d in rows
            if any(
                assignee_kw in (a.username or "").lower() or assignee_kw in (a.full_name or "").lower()
                for a in (d.assignees or [])
            )
        ]

    breakdown = dict(Counter(d.status or "未知" for d in rows))
    items = []
    for d in rows[:25]:
        code = d.defect_num or str(d.id)[:8]
        mem.add_citation("defect", str(d.id), f"{code} {d.title[:24]}", f"/defects/{d.id}")
        items.append(
            {
                "id": str(d.id),
                "defect_num": code,
                "title": d.title,
                "status": d.status,
                "severity": d.severity,
                "assignees": [a.full_name or a.username for a in (d.assignees or [])],
                "updated_at": d.updated_at.astimezone(SHANGHAI_TZ).strftime("%Y-%m-%d %H:%M") if d.updated_at else None,
            }
        )
    return {"matched_total": len(rows), "status_breakdown": breakdown, "items": items}


async def _tool_get_execution_summary(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    projs = await get_visible_projects(db, user)
    visible_pids = {p.id for p in projs}
    days = max(1, min(30, int(args.get("days") or 7)))
    since = datetime.now(timezone.utc) - timedelta(days=days)

    stmt = (
        select(TestExecution)
        .where(TestExecution.tenant_id == user.tenant_id, TestExecution.created_at >= since)
        .order_by(desc(TestExecution.created_at))
        .limit(50)
    )
    if args.get("project_id"):
        pid = uuid.UUID(str(args["project_id"]))
        if pid not in visible_pids:
            raise PermissionError("无权访问该项目测试执行记录")
        stmt = stmt.where(TestExecution.project_id == pid)
    elif not user.is_superuser:
        if visible_pids:
            stmt = stmt.where(or_(TestExecution.project_id.in_(visible_pids), TestExecution.project_id.is_(None)))
        else:
            stmt = stmt.where(TestExecution.project_id.is_(None))

    if args.get("plan_id"):
        stmt = stmt.where(TestExecution.plan_id == uuid.UUID(str(args["plan_id"])))

    rows = list((await db.execute(stmt)).scalars().all())
    status_cnt = dict(Counter(str(getattr(r, "status", "unknown")) for r in rows))
    recent = []
    for r in rows[:15]:
        mem.add_citation("execution", str(r.id), f"执行 {str(r.id)[:8]}", "/api-test/executions")
        recent.append(
            {
                "execution_id": str(r.id),
                "status": str(getattr(r, "status", "")),
                "trigger_source": getattr(r, "trigger_source", None),
                "trigger_by": getattr(r, "trigger_by", None),
                "total_steps": getattr(r, "total_steps", None),
                "passed_steps": getattr(r, "passed_steps", None),
                "failed_steps": getattr(r, "failed_steps", None),
                "created_at": r.created_at.astimezone(SHANGHAI_TZ).strftime("%Y-%m-%d %H:%M") if r.created_at else None,
            }
        )
    return {"window_days": days, "count": len(rows), "status_breakdown": status_cnt, "recent_executions": recent}


async def _tool_get_failed_steps_with_diagnosis(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    exec_id_str = str(args.get("execution_id") or "").strip()
    if not exec_id_str:
        raise ValueError("缺少 execution_id 参数")
    exec_id = uuid.UUID(exec_id_str)
    exec_row = (
        await db.execute(
            select(TestExecution).where(TestExecution.id == exec_id, TestExecution.tenant_id == user.tenant_id)
        )
    ).scalars().first()
    if not exec_row:
        raise ValueError("执行记录不存在")
    if not user.is_superuser and getattr(exec_row, "project_id", None):
        vis_pids = {p.id for p in await get_visible_projects(db, user)}
        if exec_row.project_id not in vis_pids:
            raise PermissionError("无权查看该私密项目的执行诊断")

    attempts = (
        await db.execute(
            select(SelfHealingAttempt)
            .where(SelfHealingAttempt.execution_id == exec_id)
            .order_by(desc(SelfHealingAttempt.created_at))
            .limit(5)
        )
    ).scalars().all()

    step_stmt = (
        select(StepExecution)
        .where(StepExecution.status.in_(["failed", "error", "FAILED", "ERROR"]))
        .order_by(desc(StepExecution.created_at))
        .limit(15)
    )
    if hasattr(StepExecution, "execution_id"):
        step_stmt = step_stmt.where(getattr(StepExecution, "execution_id") == exec_id)
    failed_steps = (await db.execute(step_stmt)).scalars().all()

    return {
        "execution_id": str(exec_id),
        "execution_status": str(getattr(exec_row, "status", "")),
        "self_healing_attempts": [
            {
                "attempt_id": str(a.id),
                "failure_type": a.failure_type,
                "status": a.status,
                "patch_json": a.patch_json,
            }
            for a in attempts
        ],
        "failed_steps_sample": [
            {
                "id": str(s.id),
                "name": getattr(s, "step_name", None) or getattr(s, "name", ""),
                "error_message": str(getattr(s, "error_message", "") or "")[:400],
            }
            for s in failed_steps
        ],
    }


async def _tool_get_daily_report_data(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    """一键聚合个人或指定项目的日报原始素材（今日新建、今日关闭、名下逾期与高优卡点、今日执行）"""
    projs = await get_visible_projects(db, user)
    visible_pids = {p.id for p in projs}
    now_local = datetime.now(timezone.utc).astimezone(SHANGHAI_TZ)
    day_start_utc = now_local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)

    if user.is_superuser:
        filters = [Defect.tenant_id == user.tenant_id]
    elif visible_pids:
        filters = [Defect.tenant_id == user.tenant_id, Defect.project_id.in_(visible_pids)]
    else:
        return {
            "date": now_local.strftime("%Y-%m-%d"),
            "operator": user.full_name or user.username,
            "created_today_count": 0,
            "created_today": [],
            "closed_today_count": 0,
            "closed_today": [],
            "open_p0_p1_blockers": [],
            "overdue_items": [],
            "executions_today_count": 0,
        }
    if args.get("project_id"):
        pid = uuid.UUID(str(args["project_id"]))
        if not user.is_superuser and pid not in visible_pids:
            raise PermissionError("无权访问该项目")
        filters = [Defect.tenant_id == user.tenant_id, Defect.project_id == pid]

    defects = (
        await db.execute(select(Defect).where(*filters).options(selectinload(Defect.assignees)))
    ).scalars().all()

    only_mine = bool(args.get("only_mine", False))
    if only_mine:
        defects = [
            d
            for d in defects
            if d.reporter_id == user.id or any(a.id == user.id for a in (d.assignees or []))
        ]

    created_today = []
    closed_today = []
    blocking_p0_p1 = []
    overdue_list = []

    for d in defects:
        code = d.defect_num or str(d.id)[:8]
        st_clean = (d.status or "").strip()
        is_closed = st_clean in CLOSED_DEFECT_STATES or st_clean.lower() in CLOSED_DEFECT_STATES
        if d.created_at and d.created_at >= day_start_utc:
            created_today.append({"num": code, "title": d.title, "severity": d.severity, "status": d.status})
        if is_closed and d.updated_at and d.updated_at >= day_start_utc:
            closed_today.append({"num": code, "title": d.title, "severity": d.severity})
        if not is_closed:
            if (d.severity or "").upper() in ("P0", "P1"):
                blocking_p0_p1.append({"num": code, "title": d.title, "severity": d.severity, "status": d.status})
            due_dt = parse_defect_due_datetime(d)
            if due_dt and now_local.date() > due_dt.astimezone(SHANGHAI_TZ).date():
                overdue_list.append({"num": code, "title": d.title, "status": d.status})

    exec_cnt = (
        await db.execute(
            select(func.count(TestExecution.id)).where(
                TestExecution.tenant_id == user.tenant_id,
                TestExecution.created_at >= day_start_utc,
            )
        )
    ).scalar_one()

    return {
        "date": now_local.strftime("%Y-%m-%d"),
        "operator": user.full_name or user.username,
        "created_today_count": len(created_today),
        "created_today": created_today[:20],
        "closed_today_count": len(closed_today),
        "closed_today": closed_today[:25],
        "open_p0_p1_blockers": blocking_p0_p1[:20],
        "overdue_items": overdue_list[:15],
        "executions_today_count": int(exec_cnt or 0),
    }


async def _tool_list_api_assets_and_scenarios(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    projs = await get_visible_projects(db, user)
    visible_pids = {p.id for p in projs}
    kw = str(args.get("keyword") or "").strip()

    asset_stmt = select(ApiAsset).where(ApiAsset.tenant_id == user.tenant_id).limit(20)
    scen_stmt = select(TestScenario).where(TestScenario.tenant_id == user.tenant_id).limit(15)
    plan_stmt = select(TestPlan).where(TestPlan.tenant_id == user.tenant_id).limit(15)
    if args.get("project_id"):
        pid = uuid.UUID(str(args["project_id"]))
        if not user.is_superuser and pid not in visible_pids:
            raise PermissionError("无权访问该项目资产")
        asset_stmt = asset_stmt.where(ApiAsset.project_id == pid)
        if hasattr(TestScenario, "project_id"):
            scen_stmt = scen_stmt.where(TestScenario.project_id == pid)
        if hasattr(TestPlan, "project_id"):
            plan_stmt = plan_stmt.where(TestPlan.project_id == pid)
    elif not user.is_superuser:
        if visible_pids:
            asset_stmt = asset_stmt.where(or_(ApiAsset.project_id.in_(visible_pids), ApiAsset.project_id.is_(None)))
            if hasattr(TestScenario, "project_id"):
                scen_stmt = scen_stmt.where(or_(TestScenario.project_id.in_(visible_pids), TestScenario.project_id.is_(None)))
            if hasattr(TestPlan, "project_id"):
                plan_stmt = plan_stmt.where(or_(TestPlan.project_id.in_(visible_pids), TestPlan.project_id.is_(None)))
        else:
            asset_stmt = asset_stmt.where(ApiAsset.project_id.is_(None))
            if hasattr(TestScenario, "project_id"):
                scen_stmt = scen_stmt.where(TestScenario.project_id.is_(None))
            if hasattr(TestPlan, "project_id"):
                plan_stmt = plan_stmt.where(TestPlan.project_id.is_(None))
    if kw:
        asset_stmt = asset_stmt.where(ApiAsset.name.ilike(f"%{kw}%"))
        scen_stmt = scen_stmt.where(TestScenario.name.ilike(f"%{kw}%"))
        plan_stmt = plan_stmt.where(TestPlan.name.ilike(f"%{kw}%"))

    assets = (await db.execute(asset_stmt)).scalars().all()
    scenarios = (await db.execute(scen_stmt)).scalars().all()
    plans = (await db.execute(plan_stmt)).scalars().all()
    return {
        "api_assets": [{"id": str(a.id), "name": a.name, "method": getattr(a, "method", ""), "path": getattr(a, "url", "")} for a in assets],
        "scenarios": [{"id": str(s.id), "name": s.name} for s in scenarios],
        "plans": [{"id": str(p.id), "name": p.name} for p in plans],
    }


async def _tool_search_knowledge_rag(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    """统一知识库混合检索（通过 DomainRegistry.KnowledgeSourceProvider 自动检索需求、缺陷经验、项目记忆、代码仓文档及未来项目 Wiki）"""
    from app.modules.ai_platform.knowledge.service import search_unified_knowledge

    query = str(args.get("query") or "").strip()
    if not query:
        return {"items": [], "citations": [], "vector_chunks": [], "sources_used": []}
    projs = await get_visible_projects(db, user)
    visible_pids = {p.id for p in projs}
    pid_filter = args.get("project_id") or (str(mem.anchored_project_id) if mem.anchored_project_id else None)
    pid_uuid: uuid.UUID | None = None
    if pid_filter:
        try:
            pid_uuid = uuid.UUID(str(pid_filter))
            if not user.is_superuser and pid_uuid not in visible_pids:
                raise PermissionError("无权检索该项目知识库")
        except ValueError:
            pid_uuid = None

    raw_sources = args.get("source_types")
    source_types = [str(x) for x in raw_sources] if isinstance(raw_sources, list) else None
    top_k = int(args.get("top_k") or 12)

    res = await search_unified_knowledge(
        db,
        user,
        query,
        project_id=pid_uuid,
        source_types=source_types,
        top_k=top_k,
        include_vector=True,
    )
    for c in (res.get("citations") or [])[:8]:
        mem.add_citation(c["source_type"], c["entity_id"], c["title"][:40], c["url_path"])
    return res


async def _tool_search_scope_memory(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    pid_str = str(args.get("project_id") or mem.anchored_project_id or "").strip()
    if not pid_str:
        return {"memories": [], "note": "未指定 project_id"}
    pid = uuid.UUID(pid_str)
    if not user.is_superuser:
        visible_pids = {p.id for p in await get_visible_projects(db, user)}
        if pid not in visible_pids:
            raise PermissionError("无权读取该私密项目的长期记忆")
    rows = (
        await db.execute(
            select(AIScopeMemory).where(
                AIScopeMemory.tenant_id == user.tenant_id,
                AIScopeMemory.project_id == pid,
                AIScopeMemory.enabled.is_(True),
            )
        )
    ).scalars().all()
    return {"memories": [{"title": r.title, "category": r.category, "content": r.content} for r in rows[:20]]}


async def _tool_read_feishu_doc(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    url = str(args.get("url") or "").strip()
    if not url:
        raise ValueError("缺少飞书文档 url 参数")
    cli = await load_tenant_feishu_client(db, user.tenant_id)
    if cli is None:
        raise RuntimeError("平台尚未启用飞书自建应用，无法调用 read_feishu_doc")
    return await cli.read_feishu_doc_by_url(db, user.id, url)


async def _tool_list_code_repos(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    """列出当前用户可见的项目只读代码仓库（优先按当前锚定 project_id 过滤）"""
    from app.modules.ai_platform.code_repo.service import get_visible_code_repos

    pid_raw = args.get("project_id") or (str(mem.anchored_project_id) if mem.anchored_project_id else None)
    pid = None
    if pid_raw:
        try:
            pid = uuid.UUID(str(pid_raw))
        except ValueError:
            pid = None
    repos = await get_visible_code_repos(db, user, project_id=pid)
    return {
        "count": len(repos),
        "repos": [
            {
                "repo_id": str(r.id),
                "name": r.name,
                "branch": r.branch,
                "project_id": str(r.project_id) if r.project_id else None,
                "description": r.description,
                "last_commit_sha": r.last_commit_sha,
            }
            for r in repos
        ],
    }


async def _prepare_code_repo_dir(db: AsyncSession, user: User, repo_id: str) -> Any:
    from app.modules.ai_platform.code_repo.service import ensure_repo_cloned, require_visible_code_repo

    repo = await require_visible_code_repo(db, user, repo_id)
    return await ensure_repo_cloned(db, user, repo, force_sync=False)


async def _tool_git_log(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    import asyncio
    from app.modules.ai_platform.code_repo.service import code_git_log

    repo_dir = await _prepare_code_repo_dir(db, user, str(args.get("repo_id") or ""))
    return await asyncio.to_thread(
        code_git_log,
        repo_dir,
        path=str(args.get("path") or ""),
        since=str(args.get("since") or ""),
        max_count=int(args.get("max") or 10),
    )


async def _tool_git_show(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    import asyncio
    from app.modules.ai_platform.code_repo.service import code_git_show

    repo_dir = await _prepare_code_repo_dir(db, user, str(args.get("repo_id") or ""))
    return await asyncio.to_thread(code_git_show, repo_dir, str(args.get("commit") or ""))


async def _tool_git_diff(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    import asyncio
    from app.modules.ai_platform.code_repo.service import code_git_diff

    repo_dir = await _prepare_code_repo_dir(db, user, str(args.get("repo_id") or ""))
    return await asyncio.to_thread(
        code_git_diff,
        repo_dir,
        str(args.get("base") or ""),
        str(args.get("head") or "HEAD"),
        str(args.get("path") or ""),
    )


async def _tool_code_read_file(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    import asyncio
    from app.modules.ai_platform.code_repo.service import code_read_file

    repo_dir = await _prepare_code_repo_dir(db, user, str(args.get("repo_id") or ""))
    return await asyncio.to_thread(
        code_read_file,
        repo_dir,
        str(args.get("path") or ""),
        start_line=int(args.get("start_line") or 1),
        limit=int(args.get("limit") or 120),
    )


async def _tool_grep_code(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    import asyncio
    from app.modules.ai_platform.code_repo.service import code_grep

    repo_dir = await _prepare_code_repo_dir(db, user, str(args.get("repo_id") or ""))
    return await asyncio.to_thread(
        code_grep,
        repo_dir,
        str(args.get("pattern") or ""),
        path=str(args.get("path") or ""),
        glob=str(args.get("glob") or ""),
        max_results=int(args.get("max_results") or 30),
    )


async def _tool_list_dir(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    import asyncio
    from app.modules.ai_platform.code_repo.service import code_list_dir

    repo_dir = await _prepare_code_repo_dir(db, user, str(args.get("repo_id") or ""))
    return await asyncio.to_thread(code_list_dir, repo_dir, str(args.get("path") or ""))


async def _tool_list_claude_sessions(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    """只读列出当前用户可提交的Claude 会话台 会话（含 Worktree 子会话与空闲状态）"""
    try:
        from app.modules.ai_platform.models.claude import AIClaudeSession

        rows = (
            await db.execute(
                select(AIClaudeSession)
                .where(
                    AIClaudeSession.tenant_id == user.tenant_id,
                    AIClaudeSession.owner_id == user.id,
                    AIClaudeSession.status != "archived",
                )
                .order_by(desc(AIClaudeSession.updated_at))
                .limit(30)
            )
        ).scalars().all()
        return {
            "sessions": [
                {
                    "id": str(s.id),
                    "title": s.title,
                    "work_dir": s.work_dir,
                    "status": s.status,
                    "worktree_branch": s.worktree_branch,
                    "can_dispatch": s.status == "idle",
                }
                for s in rows
            ]
        }
    except Exception:
        return {"sessions": [], "note": "当前尚无活跃的Claude 会话台 会话"}


# ===================== 写意图草稿与 AI 复核硬闸门工具 =====================


async def _create_pending_intent(
    db: AsyncSession,
    user: User,
    mem: JobWorkingMemory,
    *,
    intent_type: str,
    title: str,
    diff_preview: dict[str, Any],
    action_payload: dict[str, Any],
) -> dict[str, Any]:
    intent = AIIntent(
        tenant_id=user.tenant_id,
        conversation_id=mem.conversation_id,
        job_id=mem.job_id,
        creator_id=user.id,
        intent_type=intent_type,
        title=title,
        diff_preview=diff_preview,
        action_payload=action_payload,
        status="pending",
    )
    db.add(intent)
    await db.commit()
    await db.refresh(intent)
    card_data = {
        "intent_id": str(intent.id),
        "intent_type": intent.intent_type,
        "title": intent.title,
        "diff_preview": intent.diff_preview,
        "status": "pending",
        "draft_url": f"/ai/approvals?intent_id={intent.id}",
        "message": "已生成待确认写操作卡片，请用户在对话界面或审批中心确认后执行。",
    }
    mem.created_intents.append(card_data)
    return card_data


async def _tool_upload_defect_attachment(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    """将本地截图/日志（base64）安全上传至平台缺陷附件目录，并可选直接关联至已有缺陷"""
    import base64
    import os
    import re

    filename = str(args.get("filename") or "screenshot.png").strip()
    content_b64 = str(args.get("content_base64") or "").strip()
    if not content_b64:
        raise ValueError("缺少附件内容 content_base64")
    # 兼容 data:image/png;base64,... 前缀
    if "," in content_b64 and content_b64.lstrip().startswith("data:"):
        content_b64 = content_b64.split(",", 1)[1].strip()
    try:
        raw_bytes = base64.b64decode(content_b64)
    except Exception as exc:
        raise ValueError("content_base64 不是合法的 Base64 编码") from exc

    max_bytes = 15 * 1024 * 1024
    if len(raw_bytes) > max_bytes:
        raise ValueError(f"单附件超出 MCP 上传上限 15MB（当前 {len(raw_bytes) / 1024 / 1024:.2f}MB）")
    if len(raw_bytes) == 0:
        raise ValueError("附件内容为空")

    base_name, ext = os.path.splitext(os.path.basename(filename))
    safe_base = re.sub(r"[^\w\u4e00-\u9fa5.\-]", "_", base_name).strip("._") or "attachment"
    safe_ext = re.sub(r"[^a-zA-Z0-9.]", "", ext)[:12] or ".bin"
    month = datetime.now(SHANGHAI_TZ).strftime("%Y-%m")
    rel_dir = os.path.join("media", "defect-attachments", month)
    os.makedirs(rel_dir, exist_ok=True)
    new_name = f"{safe_base}_{uuid.uuid4().hex[:8]}{safe_ext}"
    full_path = os.path.join(rel_dir, new_name)
    with open(full_path, "wb") as fh:
        fh.write(raw_bytes)

    url = f"/media/defect-attachments/{month}/{new_name}"
    defect_id_str = str(args.get("defect_id") or "").strip()
    attached_to = None
    if defect_id_str:
        did = uuid.UUID(defect_id_str)
        d = (
            await db.execute(select(Defect).where(Defect.id == did, Defect.tenant_id == user.tenant_id))
        ).scalars().first()
        if not d:
            raise ValueError(f"未找到目标缺陷: {defect_id_str}")
        cur_atts = list(d.attachments or [])
        if url not in cur_atts:
            cur_atts.append(url)
            d.attachments = cur_atts
            await db.commit()
        attached_to = str(d.id)
        mem.add_citation("defect", str(d.id), f"{d.defect_num or str(d.id)[:8]} {d.title[:24]}", f"/defects/{d.id}")

    return {"url": url, "filename": new_name, "size": len(raw_bytes), "attached_defect_id": attached_to}


async def _tool_draft_create_defect(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    pid_str = str(args.get("project_id") or mem.anchored_project_id or "").strip()
    if not pid_str:
        raise ValueError("创建缺陷草稿必须指定合法的 project_id（请先调用 list_my_projects 获取真实项目 UUID）")
    try:
        pid_uuid = uuid.UUID(pid_str)
    except ValueError as exc:
        raise ValueError(
            f"project_id='{pid_str}' 不是有效的 UUID，请先调用 list_my_projects 获取真实项目 UUID 后重试"
        ) from exc
    visible = await get_visible_projects(db, user)
    visible_map = {pr.id: pr for pr in visible}
    if not user.is_superuser and pid_uuid not in visible_map:
        raise PermissionError(f"项目 {pid_str} 不存在或您无权限访问")
    proj_obj = visible_map.get(pid_uuid)
    project_name = proj_obj.name if proj_obj else ""
    pid_str = str(pid_uuid)
    title = str(args.get("title") or "").strip()
    if not title:
        raise ValueError("缺陷标题不能为空")
    severity = str(args.get("severity") or "P2").upper()
    desc_md = str(args.get("description") or "")
    raw_atts = args.get("attachments") or []
    attachments = [
        str(a).strip()
        for a in raw_atts
        if isinstance(a, str) and str(a).strip().startswith("/media/defect-attachments/")
    ]
    return await _create_pending_intent(
        db,
        user,
        mem,
        intent_type="create_defect",
        title=f"创建缺陷草稿：[{severity}] {title[:60]}",
        diff_preview={
            "project_id": pid_str,
            "project_name": project_name,
            "title": title,
            "severity": severity,
            "description": desc_md[:2000],
            "attachments": attachments,
        },
        action_payload={
            "project_id": pid_str,
            "project_name": project_name,
            "title": title,
            "severity": severity,
            "description": desc_md,
            "attachments": attachments,
        },
    )


async def _tool_draft_transition_defect(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    defect_id = str(args.get("defect_id") or "").strip()
    target_status = str(args.get("target_status") or "").strip()
    comment = str(args.get("comment") or "").strip()
    if not defect_id or not target_status:
        raise ValueError("缺少 defect_id 或 target_status")
    d = (
        await db.execute(select(Defect).where(Defect.id == uuid.UUID(defect_id), Defect.tenant_id == user.tenant_id))
    ).scalars().first()
    if not d:
        raise ValueError("目标缺陷不存在")
    return await _create_pending_intent(
        db,
        user,
        mem,
        intent_type="transition_defect",
        title=f"变更缺陷 {d.defect_num or defect_id[:8]} 状态：{d.status} → {target_status}",
        diff_preview={"defect_num": d.defect_num, "old_status": d.status, "new_status": target_status, "comment": comment},
        action_payload={"defect_id": defect_id, "target_status": target_status, "comment": comment},
    )


async def _tool_draft_trigger_test_plan(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    plan_id = str(args.get("plan_id") or "").strip()
    if not plan_id:
        raise ValueError("缺少 plan_id")
    plan = (
        await db.execute(select(TestPlan).where(TestPlan.id == uuid.UUID(plan_id), TestPlan.tenant_id == user.tenant_id))
    ).scalars().first()
    if not plan:
        raise ValueError("测试计划不存在")
    return await _create_pending_intent(
        db,
        user,
        mem,
        intent_type="trigger_test_plan",
        title=f"触发测试计划执行：{plan.name}",
        diff_preview={"plan_id": plan_id, "plan_name": plan.name, "env_id": args.get("environment_id")},
        action_payload={"plan_id": plan_id, "environment_id": args.get("environment_id")},
    )


async def _tool_propose_scope_memory(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    pid_str = str(args.get("project_id") or mem.anchored_project_id or "").strip()
    if not pid_str:
        raise ValueError("缺少 project_id")
    title = str(args.get("title") or "").strip()
    content = str(args.get("content") or "").strip()
    category = str(args.get("category") or "convention")
    return await _create_pending_intent(
        db,
        user,
        mem,
        intent_type="propose_scope_memory",
        title=f"新增项目长期记忆：{title}",
        diff_preview={"project_id": pid_str, "category": category, "title": title, "content": content},
        action_payload={"project_id": pid_str, "category": category, "title": title, "content": content},
    )


async def _tool_dispatch_work_items_to_claude(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    """AI 工具化派发草稿闸门（绝不直接执行，生成人工确认卡后落批次）"""
    entity_type = str(args.get("entity_type") or "defect")
    entity_ids = list(args.get("entity_ids") or [])
    session_id = str(args.get("session_id") or "").strip()
    strategy = str(args.get("strategy") or "merged")
    extra_prompt = str(args.get("extra_prompt") or "")
    if not entity_ids:
        raise ValueError("entity_ids 不能为空")
    return await _create_pending_intent(
        db,
        user,
        mem,
        intent_type="dispatch_claude_batch",
        title=f"派发 {len(entity_ids)} 项任务至Claude 会话台 自动执行（策略: {strategy}）",
        diff_preview={
            "entity_type": entity_type,
            "count": len(entity_ids),
            "entity_ids": entity_ids[:20],
            "session_id": session_id or "自动选择或新建 Worktree",
            "strategy": strategy,
            "extra_prompt": extra_prompt,
        },
        action_payload={
            "entity_type": entity_type,
            "entity_ids": entity_ids,
            "session_id": session_id,
            "strategy": strategy,
            "extra_prompt": extra_prompt,
        },
    )


def _assert_user_any_perm(user: User, *perm_codes: str) -> None:
    if user.is_superuser:
        return
    perms: set[str] = set()
    for g in getattr(user, "groups", []) or []:
        for p in getattr(g, "permissions", []) or []:
            if getattr(p, "code", None):
                perms.add(p.code)
    for p in getattr(user, "direct_permissions", []) or []:
        if getattr(p, "code", None):
            perms.add(p.code)
    if not any(c in perms for c in perm_codes):
        raise PermissionError(f"权限不足，需要以下任一权限: {', '.join(perm_codes)}")


async def _tool_record_ai_test_result(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    """
    AI 写入测试执行结论（真实持久化至 suite_cases + case_execution_records）：
    - 校验用户 case:suite:run 权限；
    - 校验 ai_dispatch_generation 防僵尸回包；
    - 支持 result='unrunnable' 标记不可执行转人工接管；
    - 强制落 source=ai, review_status=pending 复核闸门。
    """
    _assert_user_any_perm(user, "case:suite:run", "case:suite:edit")
    from app.modules.test_management.facade import record_ai_execution_result

    target_id = str(args.get("suite_case_id") or args.get("case_id") or "").strip()
    if not target_id:
        raise ValueError("必须提供 suite_case_id 或 case_id")
    suite_id = _parse_optional_uuid(args.get("suite_id"))
    gen_val = args.get("dispatch_generation")
    gen_int = int(gen_val) if gen_val is not None and str(gen_val).strip() != "" else None
    return await record_ai_execution_result(
        db,
        tenant_id=user.tenant_id,
        operator_id=user.id,
        suite_id=suite_id,
        target_id=target_id,
        result=str(args.get("result") or "pass"),
        notes=str(args.get("notes") or ""),
        step_results=args.get("step_results") if isinstance(args.get("step_results"), list) else None,
        attachments=args.get("attachments") if isinstance(args.get("attachments"), list) else None,
        ai_skip_reason=str(args.get("ai_skip_reason") or "").strip() or None,
        dispatch_generation=gen_int,
        ai_session_id=_parse_optional_uuid(args.get("ai_session_id")),
        ai_run_id=_parse_optional_uuid(args.get("ai_run_id")),
    )


async def _tool_get_suite_cases_for_ai(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    """拉取指定测试轮次/套件的待测用例快照及当前派发代次（支持 only_queued 精准获取本次派发范围）"""
    _assert_user_any_perm(user, "case:suite:view", "case:plan:view", "case:suite:run")
    from app.modules.test_management.facade import get_suite_cases_for_ai

    sid = _parse_optional_uuid(args.get("suite_id"))
    if sid is None:
        raise ValueError("必须提供合法的 suite_id")
    return await get_suite_cases_for_ai(
        db,
        tenant_id=user.tenant_id,
        suite_id=sid,
        only_unexecuted=bool(args.get("only_unexecuted", False)),
        only_queued=bool(args.get("only_queued", False)),
    )


async def _tool_upload_test_evidence(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    """为指定测试轮次用例项上传并挂载证据附件（支持 content_base64 图片 / content_text 日志落盘或已有安全 url）"""
    _assert_user_any_perm(user, "case:suite:run", "case:suite:edit")
    from app.modules.test_management.facade import save_and_attach_suite_case_evidence

    sc_id = _parse_optional_uuid(args.get("suite_case_id"))
    if sc_id is None:
        raise ValueError("必须提供合法的 suite_case_id")
    url = str(args.get("url") or "").strip() or None
    content_base64 = str(args.get("content_base64") or "").strip() or None
    content_text = args.get("content_text")
    if content_text is not None:
        content_text = str(content_text)
    filename = str(args.get("filename") or "").strip() or None
    name = str(args.get("name") or "").strip() or None
    if not url and not content_base64 and content_text is None:
        raise ValueError("必须提供 url、content_base64（图片base64）或 content_text（日志文本）之一")
    return await save_and_attach_suite_case_evidence(
        db,
        tenant_id=user.tenant_id,
        suite_case_id=sc_id,
        url=url,
        content_base64=content_base64,
        content_text=content_text,
        filename=filename,
        name=name,
        kind=str(args.get("kind") or ("log" if content_text is not None else "screenshot")),
    )


async def _tool_draft_create_test_round(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    """AI 草拟新建测试轮次提案（经 AIIntent 人工确认卡后落库，严禁无人确认直接建轮）"""
    _assert_user_any_perm(user, "case:suite:edit", "case:plan:edit")
    name = str(args.get("name") or "").strip()
    if not name:
        raise ValueError("必须提供测试轮次名称 name")
    plan_id = str(args.get("plan_id") or "").strip() or None
    project_id = str(args.get("project_id") or "").strip() or None
    platform_type = str(args.get("platform_type") or "web").strip().lower()
    suite_kind = str(args.get("suite_kind") or "regression").strip().lower()
    case_ids = [str(x).strip() for x in (args.get("case_ids") or []) if str(x).strip()]
    rationale = str(args.get("rationale") or "").strip()

    return await _create_pending_intent(
        db=db,
        user=user,
        mem=mem,
        intent_type="create_test_round",
        title=f"创建测试轮次：{name}（{len(case_ids)} 条用例）",
        diff_preview={
            "name": name,
            "plan_id": plan_id,
            "project_id": project_id,
            "platform_type": platform_type,
            "suite_kind": suite_kind,
            "case_count": len(case_ids),
            "rationale": rationale,
        },
        action_payload={
            "name": name,
            "plan_id": plan_id,
            "project_id": project_id,
            "platform_type": platform_type,
            "suite_kind": suite_kind,
            "case_ids": case_ids,
            "target_context_json": args.get("target_context_json"),
        },
    )


async def _tool_review_test_execution_gate(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    """服务端硬复核闸门：任何来自 AI 助手或 Claude MCP 的调用一律 403 拒绝！"""
    raise PermissionError("复核闸门硬性拦截（403）：测试执行结果的复核签收必须由测试人员在 Web 页面人工确认，严禁 AI 代人工复核！")


def _parse_optional_uuid(val: Any) -> uuid.UUID | None:
    s = str(val or "").strip()
    if not s:
        return None
    return uuid.UUID(s)


def _parse_uuid_list(vals: Any) -> list[uuid.UUID]:
    if not isinstance(vals, list):
        return []
    out: list[uuid.UUID] = []
    seen: set[uuid.UUID] = set()
    for v in vals:
        s = str(v or "").strip()
        if not s:
            continue
        u = uuid.UUID(s)
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


async def update_pending_intent(
    db: AsyncSession,
    user: User,
    intent: AIIntent,
    updates: dict[str, Any],
) -> AIIntent:
    """允许发起人或管理员在确认落库前修改待处理草稿字段，并同步刷新 diff_preview 与标题"""
    if intent.status != "pending":
        raise ValueError(f"该草稿已处于 {intent.status} 状态，仅待确认草稿支持编辑")
    if not isinstance(updates, dict):
        raise ValueError("更新内容必须为 JSON 对象")

    payload = dict(intent.action_payload or {})
    preview = dict(intent.diff_preview or {})
    projs = await get_visible_projects(db, user)
    visible_map = {pr.id: pr for pr in projs}

    if intent.intent_type == "create_defect":
        if "project_id" in updates:
            pid_str = str(updates.get("project_id") or "").strip()
            if not pid_str:
                raise ValueError("所属项目不能为空")
            try:
                pid_uuid = uuid.UUID(pid_str)
            except ValueError as exc:
                raise ValueError(f"project_id='{pid_str}' 不是合法的 UUID") from exc
            if not user.is_superuser and pid_uuid not in visible_map:
                raise PermissionError("无权选择目标项目")
            proj_obj = visible_map.get(pid_uuid)
            if proj_obj is None:
                proj_obj = (
                    await db.execute(select(Project).where(Project.id == pid_uuid, Project.tenant_id == user.tenant_id))
                ).scalars().first()
                if proj_obj is None:
                    raise ValueError("目标项目不存在")
            payload["project_id"] = str(pid_uuid)
            payload["project_name"] = proj_obj.name
        elif payload.get("project_id") and not payload.get("project_name"):
            try:
                pid_u = uuid.UUID(str(payload["project_id"]))
                if pid_u in visible_map:
                    payload["project_name"] = visible_map[pid_u].name
            except Exception:
                pass

        if "title" in updates:
            new_title = str(updates.get("title") or "").strip()
            if not new_title:
                raise ValueError("缺陷标题不能为空")
            payload["title"] = new_title

        if "severity" in updates:
            sev = str(updates.get("severity") or "P2").strip() or "P2"
            payload["severity"] = sev

        if "description" in updates:
            payload["description"] = str(updates.get("description") or "")

        if "root_cause" in updates:
            payload["root_cause"] = str(updates.get("root_cause") or "").strip() or None

        if "fix_suggestion" in updates:
            payload["fix_suggestion"] = str(updates.get("fix_suggestion") or "").strip() or None

        if "due_date" in updates:
            dd_raw = str(updates.get("due_date") or "").strip()
            if dd_raw:
                # 校验可解析
                parse_defect_due_datetime(dd_raw)
                payload["due_date"] = dd_raw
            else:
                payload["due_date"] = None

        if "module_id" in updates:
            mid = _parse_optional_uuid(updates.get("module_id"))
            if mid:
                mod = (
                    await db.execute(
                        select(DefectModule).where(DefectModule.id == mid, DefectModule.tenant_id == user.tenant_id)
                    )
                ).scalars().first()
                if not mod:
                    raise ValueError("所选缺陷模块不存在")
                payload["module_id"] = str(mid)
                payload["module_name"] = mod.name
            else:
                payload["module_id"] = None
                payload["module_name"] = ""

        if "affected_version_id" in updates:
            vid = _parse_optional_uuid(updates.get("affected_version_id"))
            if vid:
                ver = (
                    await db.execute(
                        select(Version).where(Version.id == vid, Version.tenant_id == user.tenant_id)
                    )
                ).scalars().first()
                if not ver:
                    raise ValueError("所选影响版本不存在")
                payload["affected_version_id"] = str(vid)
                payload["affected_version_name"] = ver.version_name or ver.version_number or str(vid)
            else:
                payload["affected_version_id"] = None
                payload["affected_version_name"] = ""

        for role_key, name_key in (
            ("assignee_ids", "assignee_names"),
            ("developer_ids", "developer_names"),
            ("tester_ids", "tester_names"),
        ):
            if role_key in updates:
                uids = _parse_uuid_list(updates.get(role_key))
                if uids:
                    u_rows = (
                        await db.execute(
                            select(User).where(User.id.in_(uids), User.tenant_id == user.tenant_id)
                        )
                    ).scalars().all()
                    u_map = {u.id: (u.full_name or u.username) for u in u_rows}
                    payload[role_key] = [str(u) for u in uids if u in u_map]
                    payload[name_key] = [u_map[u] for u in uids if u in u_map]
                else:
                    payload[role_key] = []
                    payload[name_key] = []

        if "attachments" in updates:
            raw_atts = updates.get("attachments") or []
            if not isinstance(raw_atts, list):
                raise ValueError("attachments 必须为列表")
            payload["attachments"] = [
                str(a).strip()
                for a in raw_atts
                if isinstance(a, str) and str(a).strip().startswith("/media/defect-attachments/")
            ]

        sev_show = payload.get("severity") or "P2"
        title_show = str(payload.get("title") or "").strip()
        intent.title = f"创建缺陷草稿：[{sev_show}] {title_show[:60]}"
        preview = {
            "project_id": payload.get("project_id"),
            "project_name": payload.get("project_name") or "",
            "title": title_show,
            "severity": sev_show,
            "module_id": payload.get("module_id"),
            "module_name": payload.get("module_name") or "",
            "affected_version_id": payload.get("affected_version_id"),
            "affected_version_name": payload.get("affected_version_name") or "",
            "assignee_ids": payload.get("assignee_ids") or [],
            "assignee_names": payload.get("assignee_names") or [],
            "developer_ids": payload.get("developer_ids") or [],
            "developer_names": payload.get("developer_names") or [],
            "tester_ids": payload.get("tester_ids") or [],
            "tester_names": payload.get("tester_names") or [],
            "due_date": payload.get("due_date"),
            "root_cause": payload.get("root_cause"),
            "fix_suggestion": payload.get("fix_suggestion"),
            "description": str(payload.get("description") or "")[:4000],
            "attachments": payload.get("attachments") or [],
        }

    elif intent.intent_type == "transition_defect":
        if "target_status" in updates:
            ts = str(updates.get("target_status") or "").strip()
            if not ts:
                raise ValueError("目标状态不能为空")
            payload["target_status"] = ts
            preview["new_status"] = ts
        if "comment" in updates:
            cmt = str(updates.get("comment") or "").strip()
            payload["comment"] = cmt
            preview["comment"] = cmt
        defect_num = preview.get("defect_num") or str(payload.get("defect_id") or "")[:8]
        old_st = preview.get("old_status") or "-"
        new_st = payload.get("target_status") or "-"
        intent.title = f"变更缺陷 {defect_num} 状态：{old_st} → {new_st}"

    elif intent.intent_type == "trigger_test_plan":
        if "environment_id" in updates:
            eid_raw = str(updates.get("environment_id") or "").strip()
            if eid_raw:
                eid = uuid.UUID(eid_raw)
                env_obj = (
                    await db.execute(select(Environment).where(Environment.id == eid))
                ).scalars().first()
                payload["environment_id"] = str(eid)
                preview["env_id"] = str(eid)
                preview["env_name"] = env_obj.name if env_obj else str(eid)
            else:
                payload["environment_id"] = None
                preview["env_id"] = None
                preview["env_name"] = ""

    elif intent.intent_type == "dispatch_claude_batch":
        if "strategy" in updates:
            st = str(updates.get("strategy") or "merged").strip()
            if st not in ("merged", "per_item"):
                raise ValueError("strategy 仅支持 merged 或 per_item")
            payload["strategy"] = st
            preview["strategy"] = st
        if "extra_prompt" in updates:
            ep = str(updates.get("extra_prompt") or "").strip()
            payload["extra_prompt"] = ep
            preview["extra_prompt"] = ep
        if "entity_ids" in updates and isinstance(updates.get("entity_ids"), list):
            eids = [str(x).strip() for x in updates["entity_ids"] if str(x).strip()]
            if not eids:
                raise ValueError("至少需要保留 1 个待派发条目")
            payload["entity_ids"] = eids
            preview["entity_ids"] = eids
            preview["count"] = len(eids)

    elif intent.intent_type == "propose_scope_memory":
        if "project_id" in updates:
            pid_uuid = uuid.UUID(str(updates.get("project_id") or "").strip())
            if not user.is_superuser and pid_uuid not in visible_map:
                raise PermissionError("无权选择目标项目")
            payload["project_id"] = str(pid_uuid)
            preview["project_id"] = str(pid_uuid)
            if pid_uuid in visible_map:
                payload["project_name"] = visible_map[pid_uuid].name
                preview["project_name"] = visible_map[pid_uuid].name
        if "category" in updates:
            cat = str(updates.get("category") or "convention").strip() or "convention"
            payload["category"] = cat
            preview["category"] = cat
        if "title" in updates:
            t = str(updates.get("title") or "").strip()
            if not t:
                raise ValueError("记忆标题不能为空")
            payload["title"] = t
            preview["title"] = t
            intent.title = f"新增项目长期记忆：{t}"
        if "content" in updates:
            c = str(updates.get("content") or "").strip()
            if not c:
                raise ValueError("记忆内容不能为空")
            payload["content"] = c
            preview["content"] = c
    elif intent.intent_type == "create_test_round":
        if "name" in updates:
            rn = str(updates.get("name") or "").strip()
            if not rn:
                raise ValueError("测试轮次名称不能为空")
            payload["name"] = rn
            preview["name"] = rn
        if "platform_type" in updates:
            pt = str(updates.get("platform_type") or "web").strip().lower()
            payload["platform_type"] = pt
            preview["platform_type"] = pt
        if "suite_kind" in updates:
            sk = str(updates.get("suite_kind") or "regression").strip().lower()
            payload["suite_kind"] = sk
            preview["suite_kind"] = sk
        if "case_ids" in updates and isinstance(updates.get("case_ids"), list):
            cids = [str(x).strip() for x in updates["case_ids"] if str(x).strip()]
            payload["case_ids"] = cids
            preview["case_count"] = len(cids)
        intent.title = f"创建测试轮次：{payload.get('name', '')}（{len(payload.get('case_ids') or [])} 条用例）"
    else:
        from app.modules.ai_platform.adapters.registry import domain_registry

        handler = domain_registry.get_draft_handler(intent.intent_type)
        if handler is None:
            raise ValueError(f"不支持编辑的草稿类型: {intent.intent_type}")
        intent = await handler.validate_and_merge(db, user, intent, updates or {})
        await db.flush()
        return intent

    intent.action_payload = payload
    intent.diff_preview = preview
    await db.flush()
    return intent


async def execute_confirmed_intent(db: AsyncSession, user: User, intent: AIIntent) -> dict[str, Any]:
    """当用户在 Web 或飞书卡片点击「确认执行」时，以确认人实时权限真正落库执行写意图"""
    if intent.status != "pending":
        raise ValueError(f"该意图卡片已处于 {intent.status} 状态，不可重复执行")

    p = intent.action_payload or {}
    projs = await get_visible_projects(db, user)
    visible_pids = {pr.id for pr in projs}
    pending_domain_events: list[Any] = []

    if intent.intent_type == "create_defect":
        from app.modules.work_items.defects.schemas import DefectCreate
        from app.modules.work_items.facade import create_defect as facade_create_defect

        pid = uuid.UUID(str(p["project_id"]))
        if not user.is_superuser and pid not in visible_pids:
            raise PermissionError("您没有目标项目的写缺陷权限")
        mod_id = _parse_optional_uuid(p.get("module_id"))
        ver_id = _parse_optional_uuid(p.get("affected_version_id"))
        due_dt = parse_defect_due_datetime(p.get("due_date")) if p.get("due_date") else None

        create_payload = DefectCreate(
            project_id=pid,
            module_id=mod_id,
            affected_version_id=ver_id,
            title=str(p.get("title") or "").strip() or "未命名缺陷",
            description=p.get("description") or "",
            severity=p.get("severity") or "P2",
            status="新建",
            root_cause=p.get("root_cause") or None,
            fix_suggestion=p.get("fix_suggestion") or None,
            due_date=due_dt,
            attachments=list(p.get("attachments") or []),
            assignee_ids=_parse_uuid_list(p.get("assignee_ids")),
            developer_ids=_parse_uuid_list(p.get("developer_ids")),
            tester_ids=_parse_uuid_list(p.get("tester_ids")),
        )
        d, evs = await facade_create_defect(
            db,
            user,
            create_payload,
            history_comment="由 AI 草稿确认创建",
            auto_commit=False,
        )
        pending_domain_events.extend(evs)
        res = {"defect_id": str(d.id), "defect_num": d.defect_num, "title": d.title}

    elif intent.intent_type == "transition_defect":
        from app.modules.work_items.facade import transition_defect as facade_transition_defect

        did = uuid.UUID(str(p["defect_id"]))
        existing_d = (
            await db.execute(select(Defect).where(Defect.id == did, Defect.tenant_id == user.tenant_id))
        ).scalars().first()
        if not existing_d:
            raise ValueError("缺陷不存在")
        old_st = existing_d.status
        target_st = str(p["target_status"]).strip()
        comment_text = str(p.get("comment") or "").strip()

        d, evs = await facade_transition_defect(
            db,
            user,
            did,
            target_st,
            comment=comment_text or "由 AI 草稿确认流转状态",
            add_comment_record=bool(comment_text),
            auto_commit=False,
        )
        if d is None:
            raise ValueError("缺陷不存在")
        pending_domain_events.extend(evs)
        res = {"defect_id": str(d.id), "defect_num": d.defect_num, "old_status": old_st, "new_status": d.status}

    elif intent.intent_type == "propose_scope_memory":
        pid = uuid.UUID(str(p["project_id"]))
        if not user.is_superuser and pid not in visible_pids:
            raise PermissionError("无权写入该项目记忆")
        sm = AIScopeMemory(
            tenant_id=user.tenant_id,
            project_id=pid,
            category=p.get("category") or "convention",
            title=p["title"],
            content=p["content"],
            created_by_id=user.id,
            enabled=True,
        )
        db.add(sm)
        await db.flush()
        res = {"memory_id": str(sm.id), "title": sm.title}

    elif intent.intent_type == "dispatch_claude_batch":
        # 对接 Step 5 Claude 批量任务创建核心（直接建批次交由 Watcher 自动执行）
        try:
            from app.modules.ai_platform.claude.batch_service import create_claude_batch_task_core

            batch = await create_claude_batch_task_core(
                db=db,
                creator=user,
                session_id=uuid.UUID(p["session_id"]) if p.get("session_id") else None,
                entity_type=p.get("entity_type") or "defect",
                entity_ids=[str(x) for x in (p.get("entity_ids") or [])],
                strategy=p.get("strategy") or "merged",
                extra_prompt=p.get("extra_prompt") or "",
            )
            res = {"batch_task_id": str(batch.id), "status": batch.status}
        except ImportError:
            res = {"queued_for_dispatch": True, "count": len(p.get("entity_ids") or [])}

    elif intent.intent_type == "trigger_test_plan":
        plan_id_str = str(p.get("plan_id") or "").strip()
        if not plan_id_str:
            raise ValueError("缺少测试计划 ID")
        plan_uuid = uuid.UUID(plan_id_str)
        from app.modules.api_testing.facade import prepare_plan_execution, schedule_plan_execution

        env_id_raw = str(p.get("environment_id") or "").strip() or None
        res, run_kwargs = await prepare_plan_execution(
            db,
            actor=user,
            plan_id=plan_uuid,
            environment_id_raw=env_id_raw,
            trigger_source="ai_draft",
        )
        intent.status = "executed"
        intent.confirmed_by_id = user.id
        intent.executed_result = res
        await db.commit()
        schedule_plan_execution(run_kwargs)
        return res
    elif intent.intent_type == "create_test_round":
        _assert_user_any_perm(user, "case:suite:edit", "case:plan:edit")
        pid_round = _parse_optional_uuid(p.get("project_id"))
        if pid_round is not None and not user.is_superuser and pid_round not in visible_pids:
            raise PermissionError("您没有目标项目的测试轮次创建权限")
        from app.modules.test_management.facade import create_round_from_ai_draft

        res = await create_round_from_ai_draft(
            db,
            actor=user,
            name=str(p.get("name") or "AI 精准测试轮次"),
            plan_id=_parse_optional_uuid(p.get("plan_id")),
            project_id=pid_round,
            platform_type=str(p.get("platform_type") or "web"),
            suite_kind=str(p.get("suite_kind") or "regression"),
            case_ids=_parse_uuid_list(p.get("case_ids") or []),
            target_context_json=p.get("target_context_json"),
            auto_commit=False,
        )
    else:
        from app.modules.ai_platform.adapters.registry import domain_registry

        handler = domain_registry.get_draft_handler(intent.intent_type)
        if handler is None:
            raise ValueError(f"未知的意图类型: {intent.intent_type}")
        res = await handler.execute_confirm(db, user, intent)

    intent.status = "executed"
    intent.confirmed_by_id = user.id
    intent.executed_result = res
    await db.commit()
    if pending_domain_events:
        from app.modules.work_items.facade import publish_pending_events

        await publish_pending_events(pending_domain_events)
    return res


# ===================== 现代项目管理域 6 个专属 MCP 工具 =====================


async def _resolve_visible_project_for_tool(
    db: AsyncSession, user: User, project_id_raw: Any, mem: JobWorkingMemory
) -> Project | None:
    pid: uuid.UUID | None = None
    if project_id_raw:
        try:
            pid = uuid.UUID(str(project_id_raw))
        except ValueError:
            return None
    elif mem.anchored_project_id:
        pid = mem.anchored_project_id
    if not pid:
        return None
    projs = await get_visible_projects(db, user)
    proj = next((p for p in projs if p.id == pid), None)
    if proj:
        mem.anchored_project_id = proj.id
    return proj


async def _tool_get_project_executive_brief(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    proj = await _resolve_visible_project_for_tool(db, user, args.get("project_id"), mem)
    if not proj:
        return {"error": "项目不存在或无权访问（请传有效 project_id）"}
    from app.modules.projects.service import get_project_executive_brief

    res = await get_project_executive_brief(
        db,
        project=proj,
        user=user,
        force_refresh=bool(args.get("refresh", False)),
        use_llm=False,
    )
    mem.add_citation("project", str(proj.id), proj.name, f"/management/projects/{proj.id}")
    return res


async def _tool_list_project_master_plan(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    proj = await _resolve_visible_project_for_tool(db, user, args.get("project_id"), mem)
    if not proj:
        return {"error": "项目不存在或无权访问（请传有效 project_id）"}
    from app.modules.projects.service import build_project_master_plan

    plan = await build_project_master_plan(db, project=proj)
    mem.add_citation("project", str(proj.id), f"{proj.name} 综合计划", f"/management/projects/{proj.id}?tab=plan")
    return plan


async def _tool_list_project_work_items(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    proj = await _resolve_visible_project_for_tool(db, user, args.get("project_id"), mem)
    if not proj:
        return {"error": "项目不存在或无权访问（请传有效 project_id）"}
    from app.modules.work_items.facade import list_project_work_items_brief

    sp_id = None
    if args.get("sprint_id"):
        try:
            sp_id = uuid.UUID(str(args["sprint_id"]))
        except ValueError:
            pass
    data = await list_project_work_items_brief(
        db,
        tenant_id=user.tenant_id,
        project_id=proj.id,
        item_type=args.get("item_type"),
        sprint_id=sp_id,
        limit=min(50, max(1, int(args.get("limit") or 30))),
    )
    mem.add_citation("project", str(proj.id), f"{proj.name} 工作项", f"/management/projects/{proj.id}?tab=work_items")
    return {"project_id": str(proj.id), "project_name": proj.name, **data}


async def _tool_create_project_risk(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    proj = await _resolve_visible_project_for_tool(db, user, args.get("project_id"), mem)
    if not proj:
        return {"error": "项目不存在或无权访问"}
    title = str(args.get("title") or "").strip()
    if not title:
        return {"error": "title 不能为空"}

    from datetime import date as _date
    from app.modules.projects.models import ProjectRisk
    from app.modules.projects.scope import assert_project_collaborate
    from app.modules.projects.service import record_project_activity, refresh_project_metrics_cache

    try:
        await assert_project_collaborate(db, user, proj)
    except Exception as exc:
        return {"error": getattr(exc, "detail", str(exc))}

    item_type = str(args.get("item_type") or "risk")
    if item_type not in ("risk", "blocker", "decision"):
        item_type = "risk"
    level = str(args.get("level") or "high")
    if level not in ("high", "medium", "low"):
        level = "medium"

    if bool(args.get("as_draft")) and mem.surface == "assistant":
        return await _create_pending_intent(
            db,
            user,
            mem,
            intent_type="project_risk_draft",
            title=f"登记项目风险：[{level.upper()}] {title[:50]}",
            action_payload={
                "project_id": str(proj.id),
                "item_type": item_type,
                "level": level,
                "title": title,
                "description": args.get("description"),
                "mitigation_plan": args.get("mitigation_plan"),
                "due_date": args.get("due_date"),
            },
            diff_preview={
                "project_name": proj.name,
                "item_type": item_type,
                "level": level,
                "title": title,
                "mitigation_plan": args.get("mitigation_plan"),
            },
        )

    due_val = None
    if args.get("due_date"):
        try:
            due_val = _date.fromisoformat(str(args["due_date"])[:10])
        except ValueError:
            pass
    risk = ProjectRisk(
        tenant_id=user.tenant_id,
        project_id=proj.id,
        item_type=item_type,
        title=title[:240],
        description=args.get("description"),
        level=level,
        status="open",
        owner_id=user.id,
        due_date=due_val,
        mitigation_plan=args.get("mitigation_plan"),
        created_by_id=user.id,
    )
    db.add(risk)
    await db.flush()
    await record_project_activity(
        db,
        tenant_id=user.tenant_id,
        project_id=proj.id,
        actor_id=user.id,
        action_type="risk_updated",
        target_type="risk",
        target_id=risk.id,
        summary=f"{user.full_name or user.username} 通过 AI 工具登记风险【{risk.title}】",
    )
    await refresh_project_metrics_cache(db, tenant_id=user.tenant_id, project_id=proj.id)
    await db.commit()
    mem.add_citation("project", str(proj.id), f"{proj.name} 风险台账", f"/management/projects/{proj.id}?tab=docs")
    return {
        "status": "created",
        "risk_id": str(risk.id),
        "project_id": str(proj.id),
        "title": risk.title,
        "level": risk.level,
        "item_type": risk.item_type,
    }


async def _tool_check_version_release_gate(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    vid_raw = args.get("version_id")
    if not vid_raw:
        return {"error": "version_id 不能为空"}
    try:
        vid = uuid.UUID(str(vid_raw))
    except ValueError:
        return {"error": "version_id 格式无效"}
    ver = (
        await db.execute(
            select(Version).where(
                Version.id == vid,
                Version.tenant_id == user.tenant_id,
                Version.is_deleted.is_(False),
            )
        )
    ).scalars().first()
    if not ver:
        return {"error": "版本不存在"}
    proj = await _resolve_visible_project_for_tool(db, user, ver.project_id, mem)
    if not proj:
        return {"error": "无权访问该版本所属项目"}
    from app.modules.projects.facade import check_release_gate

    res = await check_release_gate(db, tenant_id=user.tenant_id, version_id=ver.id)
    mem.add_citation("project", str(proj.id), f"{proj.name} 版本 {ver.version_number}", f"/management/projects/{proj.id}?tab=releases")
    return res


async def _tool_create_work_item_requirement_or_task(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    proj = await _resolve_visible_project_for_tool(db, user, args.get("project_id"), mem)
    if not proj:
        return {"error": "项目不存在或无权访问"}
    item_type = str(args.get("item_type") or "task").strip().lower()
    if item_type not in ("requirement", "task"):
        return {"error": "item_type 必须是 requirement 或 task"}
    title = str(args.get("title") or "").strip()
    if not title:
        return {"error": "title 不能为空"}

    def _opt_uuid(v: Any) -> uuid.UUID | None:
        if not v:
            return None
        try:
            return uuid.UUID(str(v))
        except ValueError:
            return None

    from app.modules.work_items.facade import create_requirement_or_task_via_facade

    try:
        res = await create_requirement_or_task_via_facade(
            db,
            actor=user,
            item_type=item_type,
            project_id=proj.id,
            title=title,
            description=args.get("description"),
            priority=str(args.get("priority") or "P1"),
            requirement_id=_opt_uuid(args.get("requirement_id")),
            sprint_id=_opt_uuid(args.get("sprint_id")),
            version_id=_opt_uuid(args.get("version_id")),
            platform_tag=args.get("platform_tag"),
            story_points=float(args["story_points"]) if args.get("story_points") is not None else 1.0,
            estimate_hours=float(args["estimate_hours"]) if args.get("estimate_hours") is not None else None,
            assignee_id=_opt_uuid(args.get("assignee_id")),
            auto_commit=True,
        )
    except Exception as exc:
        return {"error": getattr(exc, "detail", str(exc))}
    mem.add_citation("project", str(proj.id), f"{res['code']} {res['title']}", f"/management/projects/{proj.id}?tab=work_items")
    return {"status": "created", **res}


async def _tool_draft_project_plan_bootstrap(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    proj = await _resolve_visible_project_for_tool(db, user, args.get("project_id"), mem)
    if not proj:
        return {"error": "项目不存在或无权访问"}
    milestones = args.get("milestones") or []
    if not isinstance(milestones, list) or not milestones:
        return {"error": "milestones 列表不能为空"}
    return await _create_pending_intent(
        db,
        user,
        mem,
        intent_type="project_plan_bootstrap",
        title=f"初始化项目排期：{proj.name}（{len(milestones)} 个里程碑）",
        action_payload={
            "project_id": str(proj.id),
            "milestones": milestones[:20],
            "requirements": list(args.get("requirements") or [])[:30],
            "initial_sprint_name": args.get("initial_sprint_name"),
            "initial_sprint_goal": args.get("initial_sprint_goal"),
        },
        diff_preview={
            "project_name": proj.name,
            "milestones_count": len(milestones),
            "requirements_count": len(args.get("requirements") or []),
            "sprint_name": args.get("initial_sprint_name"),
        },
    )


async def _tool_draft_requirement_task_split(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    proj = await _resolve_visible_project_for_tool(db, user, args.get("project_id"), mem)
    if not proj:
        return {"error": "项目不存在或无权访问"}
    tasks = args.get("tasks") or []
    if not isinstance(tasks, list) or not tasks:
        return {"error": "tasks 列表不能为空"}
    return await _create_pending_intent(
        db,
        user,
        mem,
        intent_type="requirement_task_split",
        title=f"需求拆分任务草案：{proj.name}（{len(tasks)} 个子任务）",
        action_payload={
            "project_id": str(proj.id),
            "requirement_id": args.get("requirement_id"),
            "sprint_id": args.get("sprint_id"),
            "tasks": tasks[:25],
        },
        diff_preview={
            "project_name": proj.name,
            "requirement_id": args.get("requirement_id"),
            "tasks_count": len(tasks),
            "tasks": tasks[:10],
        },
    )


async def _tool_draft_project_pulse_update(
    db: AsyncSession, user: User, args: dict[str, Any], mem: JobWorkingMemory
) -> dict[str, Any]:
    proj = await _resolve_visible_project_for_tool(db, user, args.get("project_id"), mem)
    if not proj:
        return {"error": "项目不存在或无权访问"}
    title = str(args.get("title") or f"{proj.name} 本周项目进展").strip()
    hs = str(args.get("health_status") or "green")
    if hs not in ("green", "yellow", "red"):
        hs = "green"
    return await _create_pending_intent(
        db,
        user,
        mem,
        intent_type="project_pulse_update",
        title=f"发布项目脉冲：{title[:60]}",
        action_payload={
            "project_id": str(proj.id),
            "title": title,
            "health_status": hs,
            "content_md": str(args.get("content_md") or ""),
        },
        diff_preview={
            "project_name": proj.name,
            "title": title,
            "health_status": hs,
            "content_md": str(args.get("content_md") or "")[:600],
        },
    )


# ===================== 全局统一工具注册表 =====================


PLATFORM_TOOLS: dict[str, ToolDefinition] = {
    t.name: t
    for t in [
        ToolDefinition(
            name="list_my_projects",
            description="列出当前用户有权限访问的测试项目列表（支持关键词过滤）",
            input_schema={
                "type": "object",
                "properties": {"keyword": {"type": "string", "description": "可选项目名关键词"}},
            },
            default_policy="allow",
            is_write=False,
            handler=_tool_list_my_projects,
        ),
        ToolDefinition(
            name="batch_project_overview",
            description="一次性聚合获取所有可见项目的未闭环缺陷、P0/P1阻塞数与近7天执行通过率（防N+1首选）",
            input_schema={
                "type": "object",
                "properties": {"project_id": {"type": "string", "description": "可选限定单个项目UUID"}},
            },
            default_policy="allow",
            is_write=False,
            handler=_tool_batch_project_overview,
        ),
        ToolDefinition(
            name="get_defect_stats_and_list",
            description="查询项目或指定责任人的缺陷状态分布与列表（支持跨项目按人查询 scope=person）",
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "severity": {"type": "string", "description": "如 P0 / P1 / P2"},
                    "assignee_keyword": {"type": "string", "description": "按责任人姓名或账号跨项目检索"},
                    "only_mine": {"type": "boolean"},
                    "only_open": {"type": "boolean", "default": True},
                },
            },
            default_policy="allow",
            is_write=False,
            handler=_tool_get_defect_stats_and_list,
        ),
        ToolDefinition(
            name="get_execution_summary",
            description="查询近期接口/UI自动化测试执行统计、通过率分布与最近批次",
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "plan_id": {"type": "string"},
                    "days": {"type": "integer", "default": 7},
                },
            },
            default_policy="allow",
            is_write=False,
            handler=_tool_get_execution_summary,
        ),
        ToolDefinition(
            name="get_failed_steps_with_diagnosis",
            description="获取某次失败执行的报错步骤明细与 AI 自愈候选补丁根因诊断",
            input_schema={
                "type": "object",
                "properties": {"execution_id": {"type": "string"}},
                "required": ["execution_id"],
            },
            default_policy="allow",
            is_write=False,
            handler=_tool_get_failed_steps_with_diagnosis,
        ),
        ToolDefinition(
            name="get_daily_report_data",
            description="一键聚合今日新建/关闭缺陷、P0/P1卡点、逾期项与今日执行次数（生成日报必调）",
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "only_mine": {"type": "boolean", "default": False},
                },
            },
            default_policy="allow",
            is_write=False,
            handler=_tool_get_daily_report_data,
        ),
        ToolDefinition(
            name="list_api_assets_and_scenarios",
            description="检索接口资产、自动化测试场景与测试计划列表",
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "keyword": {"type": "string"},
                },
            },
            default_policy="allow",
            is_write=False,
            handler=_tool_list_api_assets_and_scenarios,
        ),
        ToolDefinition(
            name="search_knowledge_rag",
            description="检索平台需求文档与历史测试用例知识库",
            input_schema={
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
            default_policy="allow",
            is_write=False,
            handler=_tool_search_knowledge_rag,
        ),
        ToolDefinition(
            name="search_scope_memory",
            description="查询项目长期记忆（测试环境约定、特殊账号与业务规则）",
            input_schema={
                "type": "object",
                "properties": {"project_id": {"type": "string"}},
            },
            default_policy="allow",
            is_write=False,
            handler=_tool_search_scope_memory,
        ),
        ToolDefinition(
            name="read_feishu_doc",
            description="使用当前用户本人飞书OAuth授权读取飞书 docx/wiki/sheets/base 文档内容",
            input_schema={
                "type": "object",
                "properties": {"url": {"type": "string", "description": "飞书文档完整链接"}},
                "required": ["url"],
            },
            default_policy="allow",
            is_write=False,
            handler=_tool_read_feishu_doc,
        ),
        ToolDefinition(
            name="list_code_repos",
            description="列出当前用户及当前项目可见的只读代码仓库清单（含 repo_id、分支与最新提交）",
            input_schema={
                "type": "object",
                "properties": {"project_id": {"type": "string", "description": "可选：按项目 ID 过滤"}},
            },
            default_policy="allow",
            is_write=False,
            handler=_tool_list_code_repos,
        ),
        ToolDefinition(
            name="git_log",
            description="只读查看指定代码仓库的近期 Git 提交历史（倒序，最多 20 条）",
            input_schema={
                "type": "object",
                "properties": {
                    "repo_id": {"type": "string", "description": "代码仓库 UUID"},
                    "path": {"type": "string", "description": "可选：相对仓库根的子路径"},
                    "since": {"type": "string", "description": "可选：起始日期 YYYY-MM-DD"},
                    "max": {"type": "integer", "default": 10},
                },
                "required": ["repo_id"],
            },
            default_policy="allow",
            is_write=False,
            handler=_tool_git_log,
        ),
        ToolDefinition(
            name="git_show",
            description="只读查看指定 commit SHA 的提交详情与改动补丁（截断 8KB）",
            input_schema={
                "type": "object",
                "properties": {
                    "repo_id": {"type": "string"},
                    "commit": {"type": "string", "description": "7~40 位十六进制 commit SHA"},
                },
                "required": ["repo_id", "commit"],
            },
            default_policy="allow",
            is_write=False,
            handler=_tool_git_show,
        ),
        ToolDefinition(
            name="git_diff",
            description="只读对比代码仓库两个分支/提交之间的差异（截断 8KB）",
            input_schema={
                "type": "object",
                "properties": {
                    "repo_id": {"type": "string"},
                    "base": {"type": "string", "description": "基线引用，如 HEAD~3 或 commit SHA"},
                    "head": {"type": "string", "default": "HEAD"},
                    "path": {"type": "string", "description": "可选：限定相对路径"},
                },
                "required": ["repo_id", "base"],
            },
            default_policy="allow",
            is_write=False,
            handler=_tool_git_diff,
        ),
        ToolDefinition(
            name="read_file",
            description="只读按行切片读取代码仓库中的文本文件（带行号，单次最多 200 行）",
            input_schema={
                "type": "object",
                "properties": {
                    "repo_id": {"type": "string"},
                    "path": {"type": "string", "description": "相对仓库根的文件路径"},
                    "start_line": {"type": "integer", "default": 1},
                    "limit": {"type": "integer", "default": 120},
                },
                "required": ["repo_id", "path"],
            },
            default_policy="allow",
            is_write=False,
            handler=_tool_code_read_file,
        ),
        ToolDefinition(
            name="grep_code",
            description="在代码仓库中只读检索关键词/符号出现位置（最多返回 50 条）",
            input_schema={
                "type": "object",
                "properties": {
                    "repo_id": {"type": "string"},
                    "pattern": {"type": "string", "description": "检索字符串（<=200字符）"},
                    "path": {"type": "string", "description": "可选：限定子目录或文件"},
                    "glob": {"type": "string", "description": "可选：文件通配符，如 *.py"},
                    "max_results": {"type": "integer", "default": 30},
                },
                "required": ["repo_id", "pattern"],
            },
            default_policy="allow",
            is_write=False,
            handler=_tool_grep_code,
        ),
        ToolDefinition(
            name="list_dir",
            description="只读列出代码仓库指定目录的子文件与子目录清单",
            input_schema={
                "type": "object",
                "properties": {
                    "repo_id": {"type": "string"},
                    "path": {"type": "string", "default": "", "description": "相对仓库根的目录路径，留空列根目录"},
                },
                "required": ["repo_id"],
            },
            default_policy="allow",
            is_write=False,
            handler=_tool_list_dir,
        ),
        ToolDefinition(
            name="list_claude_sessions",
            description="列出当前用户可用的Claude 会话台 会话及空闲状态",
            input_schema={"type": "object", "properties": {}},
            default_policy="allow",
            is_write=False,
            handler=_tool_list_claude_sessions,
        ),
        ToolDefinition(
            name="upload_defect_attachment",
            description="上传截图或日志文件作为缺陷附件（返回 /media/defect-attachments/... URL，也可直接关联已有 defect_id）",
            input_schema={
                "type": "object",
                "properties": {
                    "filename": {"type": "string", "description": "原始文件名，如 ui_bug.png"},
                    "content_base64": {"type": "string", "description": "文件内容的 Base64 编码（上限 15MB）"},
                    "defect_id": {"type": "string", "description": "可选：直接关联到已有缺陷 UUID"},
                },
                "required": ["filename", "content_base64"],
            },
            default_policy="allow",
            is_write=True,
            handler=_tool_upload_defect_attachment,
        ),
        ToolDefinition(
            name="draft_create_defect",
            description="生成创建缺陷的人工确认草稿卡片（不直接写库，经用户确认后生效；支持附加已上传的 attachments URL 列表）",
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "title": {"type": "string"},
                    "severity": {"type": "string", "default": "P2"},
                    "description": {"type": "string"},
                    "attachments": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "已通过 upload_defect_attachment 上传返回的 /media/defect-attachments/... URL 列表",
                    },
                },
                "required": ["title"],
            },
            default_policy="ask",
            is_write=True,
            handler=_tool_draft_create_defect,
        ),
        ToolDefinition(
            name="draft_transition_defect",
            description="生成缺陷状态变更确认草稿卡片",
            input_schema={
                "type": "object",
                "properties": {
                    "defect_id": {"type": "string"},
                    "target_status": {"type": "string"},
                    "comment": {"type": "string"},
                },
                "required": ["defect_id", "target_status"],
            },
            default_policy="ask",
            is_write=True,
            handler=_tool_draft_transition_defect,
        ),
        ToolDefinition(
            name="draft_trigger_test_plan",
            description="生成触发自动化测试计划执行的确认草稿卡片",
            input_schema={
                "type": "object",
                "properties": {
                    "plan_id": {"type": "string"},
                    "environment_id": {"type": "string"},
                },
                "required": ["plan_id"],
            },
            default_policy="ask",
            is_write=True,
            handler=_tool_draft_trigger_test_plan,
        ),
        ToolDefinition(
            name="propose_scope_memory",
            description="提议新增项目长期记忆卡片（确认后入库）",
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "category": {"type": "string"},
                    "title": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["title", "content"],
            },
            default_policy="ask",
            is_write=True,
            handler=_tool_propose_scope_memory,
        ),
        ToolDefinition(
            name="dispatch_work_items_to_claude",
            description="生成将一组缺陷或失败执行任务派发给Claude 会话台 自动执行的确认草稿卡片",
            input_schema={
                "type": "object",
                "properties": {
                    "entity_type": {"type": "string", "enum": ["defect", "execution", "plan", "suite"]},
                    "entity_ids": {"type": "array", "items": {"type": "string"}},
                    "session_id": {"type": "string"},
                    "strategy": {"type": "string", "enum": ["merged", "per_item"], "default": "merged"},
                    "extra_prompt": {"type": "string"},
                },
                "required": ["entity_ids"],
            },
            default_policy="ask",
            is_write=True,
            handler=_tool_dispatch_work_items_to_claude,
        ),
        ToolDefinition(
            name="record_ai_test_result",
            description="以 AI 辅助身份真实持久化测试用例待复核结果（支持 unrunnable 转人工及 dispatch_generation 防僵尸回包，固定标记 source=ai, review_status=pending）",
            input_schema={
                "type": "object",
                "properties": {
                    "suite_id": {"type": "string", "description": "所属测试轮次/套件 UUID"},
                    "suite_case_id": {"type": "string", "description": "轮次用例项 UUID（优先传）"},
                    "case_id": {"type": "string", "description": "原始用例 UUID（可选）"},
                    "result": {"type": "string", "enum": ["pass", "fail", "blocked", "na", "unrunnable", "passed", "failed"]},
                    "notes": {"type": "string"},
                    "ai_skip_reason": {"type": "string", "description": "result=unrunnable 时必填不可执行原因"},
                    "dispatch_generation": {"type": "integer", "description": "本轮派发代次号"},
                    "step_results": {"type": "array", "items": {"type": "object"}},
                    "attachments": {"type": "array", "items": {"type": "object"}},
                },
                "required": ["result"],
            },
            default_policy="allow",
            is_write=True,
            handler=_tool_record_ai_test_result,
        ),
        ToolDefinition(
            name="get_suite_cases_for_ai",
            description="读取指定测试轮次/套件的用例快照列表、测试靶标上下文与当前派发代次（支持 only_queued=true 精准拉取本批派发用例）",
            input_schema={
                "type": "object",
                "properties": {
                    "suite_id": {"type": "string"},
                    "only_unexecuted": {"type": "boolean"},
                    "only_queued": {"type": "boolean", "description": "为 true 时仅返回本次派发处于 queued/running 的用例"},
                },
                "required": ["suite_id"],
            },
            default_policy="allow",
            is_write=False,
            handler=_tool_get_suite_cases_for_ai,
        ),
        ToolDefinition(
            name="upload_test_evidence",
            description="为指定测试轮次用例项上传并挂载执行证据（支持直接传 content_base64 截图或 content_text 日志文本自动落盘至平台存储，也支持传已有 /media/ 或 http(s):// URL）",
            input_schema={
                "type": "object",
                "properties": {
                    "suite_case_id": {"type": "string", "description": "轮次用例项 UUID"},
                    "filename": {"type": "string", "description": "文件名，如 case1.png 或 error.log"},
                    "content_base64": {"type": "string", "description": "截图/文件的 base64 编码内容（<=10MB）"},
                    "content_text": {"type": "string", "description": "日志或接口响应纯文本内容（自动保存为 .log/.txt）"},
                    "url": {"type": "string", "description": "已有平台 /media/ 或 http(s):// 证据地址（可选）"},
                    "name": {"type": "string", "description": "附件展示名称"},
                    "kind": {"type": "string", "enum": ["screenshot", "log", "video", "report"]},
                },
                "required": ["suite_case_id"],
            },
            default_policy="allow",
            is_write=True,
            handler=_tool_upload_test_evidence,
        ),
        ToolDefinition(
            name="draft_create_test_round",
            description="草拟创建测试轮次提案（经人工确认卡确认后落库，适用于按 Git 改动圈选精准测试轮或回归轮）",
            input_schema={
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "plan_id": {"type": "string"},
                    "project_id": {"type": "string"},
                    "platform_type": {"type": "string", "enum": ["web", "android", "ios", "api", "mixed"]},
                    "suite_kind": {"type": "string", "enum": ["smoke", "full", "regression", "standalone"]},
                    "case_ids": {"type": "array", "items": {"type": "string"}},
                    "rationale": {"type": "string"},
                },
                "required": ["name"],
            },
            default_policy="ask",
            is_write=True,
            handler=_tool_draft_create_test_round,
        ),
        ToolDefinition(
            name="review_test_execution",
            description="测试结论人工复核签收接口（服务端强制拒绝 AI 调用）",
            input_schema={
                "type": "object",
                "properties": {"execution_id": {"type": "string"}},
                "required": ["execution_id"],
            },
            default_policy="allow",
            is_write=True,
            handler=_tool_review_test_execution_gate,
        ),
        ToolDefinition(
            name="get_project_executive_brief",
            description="获取项目首屏 5 秒 AI 作战简报与确定性事实包（三线计划进度、红黄绿原因、TOP 阻塞与碰撞预警）",
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "description": "项目 UUID"},
                    "refresh": {"type": "boolean", "default": False},
                },
                "required": ["project_id"],
            },
            default_policy="allow",
            is_write=False,
            handler=_tool_get_project_executive_brief,
        ),
        ToolDefinition(
            name="list_project_master_plan",
            description="读取项目三轨树形综合计划（项目里程碑 DAG + 开发迭代/需求/任务 + 只读测试计划/轮次 + 窗口挤压碰撞）",
            input_schema={
                "type": "object",
                "properties": {"project_id": {"type": "string", "description": "项目 UUID"}},
                "required": ["project_id"],
            },
            default_policy="allow",
            is_write=False,
            handler=_tool_list_project_master_plan,
        ),
        ToolDefinition(
            name="list_project_work_items",
            description="查询指定项目下的需求（REQ）、研发任务（TASK）与缺陷（DTS）工作项摘要清单",
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "item_type": {"type": "string", "enum": ["all", "requirement", "task", "defect"], "default": "all"},
                    "sprint_id": {"type": "string"},
                    "limit": {"type": "integer", "default": 30},
                },
                "required": ["project_id"],
            },
            default_policy="allow",
            is_write=False,
            handler=_tool_list_project_work_items,
        ),
        ToolDefinition(
            name="create_project_risk",
            description="在项目 RAID 风险/阻塞/决策台账中登记一条风险或阻塞项（含审计记录与项目健康重算）",
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "item_type": {"type": "string", "enum": ["risk", "blocker", "decision"], "default": "risk"},
                    "level": {"type": "string", "enum": ["high", "medium", "low"], "default": "high"},
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "mitigation_plan": {"type": "string"},
                    "due_date": {"type": "string", "description": "YYYY-MM-DD"},
                    "as_draft": {"type": "boolean", "default": False},
                },
                "required": ["project_id", "title"],
            },
            default_policy="allow",
            is_write=True,
            handler=_tool_create_project_risk,
        ),
        ToolDefinition(
            name="check_version_release_gate",
            description="对指定版本执行统一发布质量门禁体检（融合手工测试、高危缺陷、AI 复核及已显式绑定的接口/UI 自动化通过率）",
            input_schema={
                "type": "object",
                "properties": {"version_id": {"type": "string", "description": "版本 UUID"}},
                "required": ["version_id"],
            },
            default_policy="allow",
            is_write=False,
            handler=_tool_check_version_release_gate,
        ),
        ToolDefinition(
            name="create_work_item_requirement_or_task",
            description="在指定项目下创建一条业务需求（REQ-xxx，基线锁定后自动标记范围变更）或研发执行任务（TASK-xxx）",
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "item_type": {"type": "string", "enum": ["requirement", "task"]},
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "priority": {"type": "string", "enum": ["P0", "P1", "P2", "P3"], "default": "P1"},
                    "requirement_id": {"type": "string", "description": "创建 task 时可选归属需求 UUID"},
                    "sprint_id": {"type": "string"},
                    "version_id": {"type": "string"},
                    "platform_tag": {"type": "string"},
                    "story_points": {"type": "number", "default": 1.0},
                    "estimate_hours": {"type": "number"},
                    "assignee_id": {"type": "string"},
                },
                "required": ["project_id", "item_type", "title"],
            },
            default_policy="allow",
            is_write=True,
            handler=_tool_create_work_item_requirement_or_task,
        ),
        ToolDefinition(
            name="draft_project_plan_bootstrap",
            description="生成项目排期初始化草案卡片（含 DAG 里程碑、初始需求与首个迭代，人工确认后落库）",
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "milestones": {"type": "array", "items": {"type": "object"}},
                    "requirements": {"type": "array", "items": {"type": "object"}},
                    "initial_sprint_name": {"type": "string"},
                    "initial_sprint_goal": {"type": "string"},
                },
                "required": ["project_id", "milestones"],
            },
            default_policy="ask",
            is_write=True,
            handler=_tool_draft_project_plan_bootstrap,
        ),
        ToolDefinition(
            name="draft_requirement_task_split",
            description="生成将需求拆分为多端研发子任务的草案卡片（人工确认后落库）",
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "requirement_id": {"type": "string"},
                    "sprint_id": {"type": "string"},
                    "tasks": {"type": "array", "items": {"type": "object"}},
                },
                "required": ["project_id", "tasks"],
            },
            default_policy="ask",
            is_write=True,
            handler=_tool_draft_requirement_task_split,
        ),
        ToolDefinition(
            name="draft_project_pulse_update",
            description="生成本周项目健康脉冲草稿卡片（人工确认后冻结指标快照并发布）",
            input_schema={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string"},
                    "title": {"type": "string"},
                    "health_status": {"type": "string", "enum": ["green", "yellow", "red"]},
                    "content_md": {"type": "string"},
                },
                "required": ["project_id", "title", "content_md"],
            },
            default_policy="ask",
            is_write=True,
            handler=_tool_draft_project_pulse_update,
        ),
    ]
}


def get_registered_tool_names() -> set[str]:
    return set(PLATFORM_TOOLS.keys()) | {"load_skill", "delegate"}


async def invoke_platform_tool(
    db: AsyncSession,
    *,
    user: User,
    tool_name: str,
    arguments: dict[str, Any],
    memory: JobWorkingMemory,
) -> str:
    """统一工具执行管线（含只读工具结果去重缓存、实时权限检查与 14KB 预算截断）"""
    tdef = PLATFORM_TOOLS.get(tool_name)
    if tdef is None:
        return json.dumps({"error": f"未知平台工具: {tool_name}"}, ensure_ascii=False)

    ck = memory.cache_key(tool_name, arguments)
    if not tdef.is_write and ck in memory.tool_cache:
        return memory.tool_cache[ck]

    result = await tdef.handler(db, user, arguments or {}, memory)
    rendered = _truncate_to_budget(result)
    if not tdef.is_write:
        memory.tool_cache[ck] = rendered
    return rendered
