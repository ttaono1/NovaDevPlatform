"""
开发自测 / 提测门禁 API（/api/v1/tm/self-tests）

核心能力（v2.6 M3）：
- 三端提测交付物（Web URL/分支、Android APK/包名、iOS IPA/TestFlight）结构化记录；
- 支持从用例库选入、从动态/静态回归集导入、手工快捷录入，以及 AI 基于需求/改动一键生成冒烟自测清单；
- 开发逐项勾选（自动流转 pending -> in_progress）并提交提测，严禁匿名免登录可写外链；
- 测试负责人一键验收通过（可选同时自动创建对应平台测试轮次并继承交付物与清单用例）或打回（累计打回次数 + 站内/飞书提醒）。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.core.event_bus import event_bus
from app.models.execution_suite import ExecutionSuite
from app.models.project import Project
from app.models.suite_case import SuiteCase
from app.models.test_case import TestCase
from app.models.user import User
from app.models.version import Version
from app.modules.projects.facade import get_projects_map
from app.modules.test_management.api.execution_suites import _build_snapshot_fields, _next_suite_id
from app.modules.test_management.events import (
    SelfTestAssignedEvent,
    SelfTestRejectedEvent,
    SelfTestSubmittedEvent,
)
from app.modules.test_management.models import (
    TMCaseSet,
    TMSelfTest,
    TMSelfTestItem,
    TMTestPlan,
)
from app.modules.test_management.service import next_atomic_seq, resolve_case_set_preview

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Self Tests"])

VALID_SELF_TEST_STATUSES = {"pending", "in_progress", "submitted", "accepted", "rejected", "abandoned"}
VALID_ITEM_RESULTS = {"untested", "pass", "fail", "na"}


def _user_perms(user: User) -> set[str]:
    perms: set[str] = set()
    for g in getattr(user, "groups", []) or []:
        for p in getattr(g, "permissions", []) or []:
            if getattr(p, "code", None):
                perms.add(p.code)
    for p in getattr(user, "direct_permissions", []) or []:
        if getattr(p, "code", None):
            perms.add(p.code)
    return perms


def _has_any_perm(user: User, *perm_codes: str) -> bool:
    if user.is_superuser:
        return True
    perms = _user_perms(user)
    return any(p in perms for p in perm_codes)


def _require_self_test_perm(
    user: User,
    *perms: str,
    allow_assignee: bool = False,
    assignee_ids: list[str] | None = None,
) -> None:
    if user.is_superuser:
        return
    if allow_assignee and assignee_ids and str(user.id) in [str(x) for x in assignee_ids]:
        return
    if not _has_any_perm(user, *perms):
        raise HTTPException(status_code=403, detail=f"缺少权限: {perms[0] if perms else 'case:self_test'}")


async def _validate_self_test_fks(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    project_id: UUID | None = None,
    plan_id: UUID | None = None,
    suite_id: UUID | None = None,
    version_id: UUID | None = None,
    assignee_uuids: list[UUID] | None = None,
) -> list[UUID]:
    if project_id is not None:
        ok = (
            await db.execute(
                select(Project.id).where(
                    Project.id == project_id,
                    Project.tenant_id == tenant_id,
                    Project.is_deleted == False,  # noqa: E712
                )
            )
        ).scalar_one_or_none()
        if ok is None:
            raise HTTPException(status_code=404, detail="所属项目不存在或无权访问")
    if plan_id is not None:
        ok = (
            await db.execute(
                select(TMTestPlan.id).where(
                    TMTestPlan.id == plan_id,
                    TMTestPlan.tenant_id == tenant_id,
                    TMTestPlan.is_deleted == False,  # noqa: E712
                )
            )
        ).scalar_one_or_none()
        if ok is None:
            raise HTTPException(status_code=404, detail="关联测试计划不存在或无权访问")
    if suite_id is not None:
        ok = (
            await db.execute(
                select(ExecutionSuite.id).where(
                    ExecutionSuite.id == suite_id,
                    ExecutionSuite.tenant_id == tenant_id,
                    ExecutionSuite.is_deleted == False,  # noqa: E712
                )
            )
        ).scalar_one_or_none()
        if ok is None:
            raise HTTPException(status_code=404, detail="关联测试轮次不存在或无权访问")
    if version_id is not None:
        ok = (
            await db.execute(
                select(Version.id).where(Version.id == version_id, Version.tenant_id == tenant_id)
            )
        ).scalar_one_or_none()
        if ok is None:
            raise HTTPException(status_code=404, detail="关联版本不存在或无权访问")
    valid_assignees: list[UUID] = []
    if assignee_uuids:
        found = set(
            (
                await db.execute(
                    select(User.id).where(User.id.in_(assignee_uuids), User.tenant_id == tenant_id)
                )
            )
            .scalars()
            .all()
        )
        valid_assignees = [u for u in assignee_uuids if u in found]
    return valid_assignees


class ManualChecklistItemIn(BaseModel):
    title: str = Field(..., min_length=1, max_length=240)
    steps: Optional[str] = None
    expected: Optional[str] = None
    priority: str = Field(default="P1")


class SelfTestCreateReq(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    project_id: Optional[UUID] = None
    plan_id: Optional[UUID] = None
    suite_id: Optional[UUID] = None
    version_id: Optional[UUID] = None
    requirement_ids: list[str] = Field(default_factory=list)
    platform_type: str = Field(default="web")
    delivery_artifact_json: Optional[dict[str, Any]] = None
    assignee_ids: list[str] = Field(default_factory=list)
    build_ref: Optional[str] = None
    submit_note: Optional[str] = None
    case_ids: list[UUID] = Field(default_factory=list)
    case_set_id: Optional[UUID] = None
    manual_items: list[ManualChecklistItemIn] = Field(default_factory=list)
    auto_include_req_cases: bool = True


class SelfTestUpdateReq(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=200)
    project_id: Optional[UUID] = None
    plan_id: Optional[UUID] = None
    version_id: Optional[UUID] = None
    requirement_ids: Optional[list[str]] = None
    platform_type: Optional[str] = None
    delivery_artifact_json: Optional[dict[str, Any]] = None
    assignee_ids: Optional[list[str]] = None
    build_ref: Optional[str] = None
    submit_note: Optional[str] = None


class SelfTestItemsAddReq(BaseModel):
    case_ids: list[UUID] = Field(default_factory=list)
    case_set_id: Optional[UUID] = None
    manual_items: list[ManualChecklistItemIn] = Field(default_factory=list)
    auto_include_req_cases: bool = True


class SelfTestItemUpdateReq(BaseModel):
    result: Optional[str] = None
    remarks: Optional[str] = None
    attachments: Optional[list[Any]] = None
    snap_title: Optional[str] = None
    snap_steps: Optional[str] = None
    snap_expected: Optional[str] = None
    snap_priority: Optional[str] = None


class SelfTestSubmitReq(BaseModel):
    build_ref: Optional[str] = None
    delivery_artifact_json: Optional[dict[str, Any]] = None
    submit_note: Optional[str] = None
    allow_partial: bool = False


class SelfTestAcceptReq(BaseModel):
    create_suite: bool = True
    suite_name: Optional[str] = None
    owner_id: Optional[UUID] = None


class SelfTestRejectReq(BaseModel):
    reject_reason: str = Field(..., min_length=1, max_length=2000)


class AIChecklistGenerateReq(BaseModel):
    requirement_text: str = Field(default="")
    change_summary: str = Field(default="")
    platform_type: str = Field(default="web")
    doc_id: Optional[UUID] = None
    count: int = Field(default=10, ge=3, le=20)
    model_id: Optional[str] = None


async def _get_self_test_or_404(db: AsyncSession, self_test_id: UUID, tenant_id: UUID, *, with_items: bool = True) -> TMSelfTest:
    stmt = select(TMSelfTest).where(
        TMSelfTest.id == self_test_id,
        TMSelfTest.tenant_id == tenant_id,
        TMSelfTest.is_deleted == False,  # noqa: E712
    )
    if with_items:
        stmt = stmt.options(selectinload(TMSelfTest.items))
    obj = (await db.execute(stmt)).scalar_one_or_none()
    if obj is None:
        raise HTTPException(status_code=404, detail="开发自测单不存在")
    return obj


async def _load_users_map(db: AsyncSession, tenant_id: UUID, user_ids: set[UUID]) -> dict[UUID, dict[str, Any]]:
    if not user_ids:
        return {}
    rows = (
        await db.execute(select(User).where(User.id.in_(list(user_ids)), User.tenant_id == tenant_id))
    ).scalars().all()
    return {
        u.id: {
            "id": str(u.id),
            "username": u.username,
            "full_name": u.full_name or u.username,
        }
        for u in rows
    }


def _parse_uuids(raw_list: list[str] | None) -> list[UUID]:
    out: list[UUID] = []
    for x in raw_list or []:
        try:
            u = UUID(str(x))
            if u not in out:
                out.append(u)
        except ValueError:
            continue
    return out


async def _append_items_to_self_test(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    self_test: TMSelfTest,
    case_ids: list[UUID],
    case_set_id: UUID | None,
    manual_items: list[ManualChecklistItemIn],
    start_order: int = 0,
) -> int:
    final_case_ids: list[UUID] = list(case_ids)
    if case_set_id:
        cs = (
            await db.execute(
                select(TMCaseSet).where(
                    TMCaseSet.id == case_set_id,
                    TMCaseSet.tenant_id == tenant_id,
                    TMCaseSet.is_deleted == False,  # noqa: E712
                )
            )
        ).scalar_one_or_none()
        if cs:
            preview = await resolve_case_set_preview(
                db,
                tenant_id=tenant_id,
                case_set=cs,
                target_platform=self_test.platform_type,
            )
            for s in preview.get("case_ids") or []:
                try:
                    final_case_ids.append(UUID(s))
                except ValueError:
                    continue

    order = start_order
    added = 0
    if final_case_ids:
        tcs = list(
            (
                await db.execute(
                    select(TestCase).where(
                        TestCase.id.in_(final_case_ids),
                        TestCase.tenant_id == tenant_id,
                        TestCase.is_deleted == False,  # noqa: E712
                    )
                )
            )
            .scalars()
            .all()
        )
        tc_map = {c.id: c for c in tcs}
        seen: set[UUID] = set()
        for cid in final_case_ids:
            if cid in seen or cid not in tc_map:
                continue
            seen.add(cid)
            tc = tc_map[cid]
            order += 1
            db.add(
                TMSelfTestItem(
                    tenant_id=tenant_id,
                    self_test_id=self_test.id,
                    case_id=tc.id,
                    sort_order=order,
                    snap_title=tc.title[:240],
                    snap_steps=tc.steps,
                    snap_steps_json=tc.steps_json,
                    snap_expected=tc.expected_result,
                    snap_priority=tc.priority or "P1",
                    result="untested",
                )
            )
            added += 1

    for mi in manual_items:
        order += 1
        db.add(
            TMSelfTestItem(
                tenant_id=tenant_id,
                self_test_id=self_test.id,
                case_id=None,
                sort_order=order,
                snap_title=mi.title.strip()[:240],
                snap_steps=mi.steps,
                snap_expected=mi.expected,
                snap_priority=mi.priority or "P1",
                result="untested",
            )
        )
        added += 1

    return added


def _serialize_item(item: TMSelfTestItem, user_map: dict[UUID, dict[str, Any]]) -> dict[str, Any]:
    return {
        "id": str(item.id),
        "self_test_id": str(item.self_test_id),
        "case_id": str(item.case_id) if item.case_id else None,
        "sort_order": item.sort_order,
        "snap_title": item.snap_title,
        "snap_steps": item.snap_steps,
        "snap_steps_json": item.snap_steps_json,
        "snap_expected": item.snap_expected,
        "snap_priority": item.snap_priority or "P1",
        "result": item.result or "untested",
        "executor_id": str(item.executor_id) if item.executor_id else None,
        "executor": user_map.get(item.executor_id) if item.executor_id else None,
        "remarks": item.remarks,
        "attachments": item.attachments or [],
        "executed_at": item.executed_at.isoformat() if item.executed_at else None,
    }


def _compute_item_stats(items: list[TMSelfTestItem]) -> dict[str, Any]:
    total = len(items)
    passed = sum(1 for i in items if i.result == "pass")
    failed = sum(1 for i in items if i.result == "fail")
    na = sum(1 for i in items if i.result == "na")
    untested = sum(1 for i in items if (i.result or "untested") == "untested")
    done = total - untested
    return {
        "total": total,
        "passed": passed,
        "failed": failed,
        "na": na,
        "untested": untested,
        "done": done,
        "completion_rate": round((done / total) * 100, 1) if total > 0 else 0.0,
    }


def _serialize_self_test(
    st: TMSelfTest,
    *,
    items: list[TMSelfTestItem],
    user_map: dict[UUID, dict[str, Any]],
    proj_name: str = "",
    plan_info: dict[str, Any] | None = None,
    include_items: bool = False,
) -> dict[str, Any]:
    assignee_uuids = _parse_uuids(st.assignee_ids)
    data: dict[str, Any] = {
        "id": str(st.id),
        "self_test_code": st.self_test_code,
        "seq": st.seq,
        "name": st.name,
        "project_id": str(st.project_id) if st.project_id else None,
        "project_name": proj_name,
        "plan_id": str(st.plan_id) if st.plan_id else None,
        "plan": plan_info,
        "suite_id": str(st.suite_id) if st.suite_id else None,
        "version_id": str(st.version_id) if st.version_id else None,
        "requirement_ids": list(getattr(st, "requirement_ids", None) or []),
        "platform_type": st.platform_type or "web",
        "delivery_artifact_json": st.delivery_artifact_json or {},
        "status": st.status,
        "assignee_ids": [str(u) for u in assignee_uuids],
        "assignees": [user_map[u] for u in assignee_uuids if u in user_map],
        "build_ref": st.build_ref,
        "submit_note": st.submit_note,
        "reject_reason": st.reject_reason,
        "reject_count": int(st.reject_count or 0),
        "submitted_at": st.submitted_at.isoformat() if st.submitted_at else None,
        "accepted_at": st.accepted_at.isoformat() if st.accepted_at else None,
        "created_by_id": str(st.created_by_id) if st.created_by_id else None,
        "creator": user_map.get(st.created_by_id) if st.created_by_id else None,
        "created_at": st.created_at.isoformat() if st.created_at else None,
        "updated_at": st.updated_at.isoformat() if st.updated_at else None,
        "statistics": _compute_item_stats(items),
    }
    if include_items:
        sorted_items = sorted(items, key=lambda x: (x.sort_order or 0, x.created_at or datetime.min.replace(tzinfo=timezone.utc)))
        data["items"] = [_serialize_item(it, user_map) for it in sorted_items]
    return data


@router.get("")
async def list_self_tests(
    project_id: Optional[UUID] = Query(None),
    plan_id: Optional[UUID] = Query(None),
    status: Optional[str] = Query(None),
    platform_type: Optional[str] = Query(None),
    mine_only: bool = Query(False),
    search: Optional[str] = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """获取开发自测单列表"""
    perms = _user_perms(current_user)
    has_full_view = (
        current_user.is_superuser
        or "case:self_test:view" in perms
        or "case:self_test:review" in perms
        or "case:self_test:submit" in perms
        or "case:suite:view" in perms
    )
    tid = current_user.tenant_id
    from app.modules.projects.facade import get_visible_project_ids

    visible_pids = await get_visible_project_ids(db, current_user, module="test_management", action="read")
    conds = [TMSelfTest.tenant_id == tid, TMSelfTest.is_deleted == False]  # noqa: E712
    if visible_pids is not None:
        conds.append(
            (TMSelfTest.project_id.is_(None)) | (TMSelfTest.project_id.in_(visible_pids))
            if visible_pids
            else TMSelfTest.project_id.is_(None)
        )
    if project_id:
        if visible_pids is not None and project_id not in visible_pids:
            return {"items": [], "total": 0}
        conds.append(TMSelfTest.project_id == project_id)
    if plan_id:
        conds.append(TMSelfTest.plan_id == plan_id)
    if status:
        conds.append(TMSelfTest.status == status)
    if platform_type:
        conds.append(TMSelfTest.platform_type == platform_type)
    if search:
        kw = f"%{search.strip()}%"
        conds.append((TMSelfTest.name.ilike(kw)) | (TMSelfTest.build_ref.ilike(kw)))

    rows = list(
        (
            await db.execute(
                select(TMSelfTest)
                .where(and_(*conds))
                .options(selectinload(TMSelfTest.items))
                .order_by(TMSelfTest.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    uid_str = str(current_user.id)
    if mine_only or not has_full_view:
        rows = [
            r
            for r in rows
            if uid_str in [str(x) for x in (r.assignee_ids or [])] or r.created_by_id == current_user.id
        ]

    total = len(rows)
    page_rows = rows[skip : skip + limit]

    pids = list({r.project_id for r in page_rows if r.project_id})
    pmap = await get_projects_map(db, tid, pids) if pids else {}
    plan_ids = list({r.plan_id for r in page_rows if r.plan_id})
    plan_map: dict[UUID, dict[str, Any]] = {}
    if plan_ids:
        prows = (
            await db.execute(select(TMTestPlan).where(TMTestPlan.id.in_(plan_ids), TMTestPlan.tenant_id == tid))
        ).scalars().all()
        plan_map = {p.id: {"id": str(p.id), "plan_code": p.plan_code, "name": p.name} for p in prows}

    uids: set[UUID] = set()
    for r in page_rows:
        if r.created_by_id:
            uids.add(r.created_by_id)
        for u in _parse_uuids(r.assignee_ids):
            uids.add(u)
    umap = await _load_users_map(db, tid, uids)

    return {
        "total": total,
        "items": [
            _serialize_self_test(
                r,
                items=list(r.items or []),
                user_map=umap,
                proj_name=pmap[r.project_id].name if (r.project_id and r.project_id in pmap) else "",
                plan_info=plan_map.get(r.plan_id) if r.plan_id else None,
                include_items=False,
            )
            for r in page_rows
        ],
    }


@router.post("/ai-generate-checklist")
async def ai_generate_self_test_checklist(
    req: AIChecklistGenerateReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """AI 一键生成 8-15 条开发提测冒烟自测清单（支持读取需求文档或改动描述，LLM 不可用时平滑规则兜底）"""
    _require_self_test_perm(current_user, "case:self_test:edit", "case:suite:edit")

    doc_excerpt = ""
    if req.doc_id:
        from app.models.requirement_document import RequirementDocument
        from app.models.vector_store import DocumentChunk

        doc = (
            await db.execute(
                select(RequirementDocument).where(
                    RequirementDocument.id == req.doc_id,
                    RequirementDocument.tenant_id == current_user.tenant_id,
                    RequirementDocument.is_deleted == False,  # noqa: E712
                )
            )
        ).scalar_one_or_none()
        if doc:
            chunks = (
                await db.execute(
                    select(DocumentChunk.content)
                    .where(DocumentChunk.document_id == doc.id)
                    .order_by(DocumentChunk.chunk_index.asc())
                    .limit(12)
                )
            ).scalars().all()
            excerpt_body = "\n".join(str(c or "") for c in chunks)[:4000]
            doc_excerpt = f"需求文档《{doc.name}》：\n{excerpt_body}"

    source_text = "\n\n".join(x for x in [doc_excerpt, req.requirement_text.strip(), req.change_summary.strip()] if x)
    if not source_text:
        raise HTTPException(status_code=400, detail="请至少填写需求描述、变更说明或选择关联需求文档")

    plat_label = {
        "web": "Web 前端",
        "android": "Android 客户端",
        "ios": "iOS 客户端",
        "api": "后端接口",
        "mixed": "多端联调",
    }.get(req.platform_type, req.platform_type)

    prompt = (
        f"你是一名资深测试架构师，请针对【{plat_label}】本次提测内容生成 {req.count} 条精炼的开发自测冒烟检查项。\n"
        f"要求：\n"
        f"1. 每条聚焦核心主路径、关键边界、异常兜底与交付物就绪检查，便于开发 5-15 分钟内逐项勾选；\n"
        f"2. 严格返回 JSON 数组，不要多余解释，格式：\n"
        f'[{{"title": "检查项标题", "steps": "简明操作步骤", "expected": "明确预期结果", "priority": "P0|P1|P2"}}]\n\n'
        f"本次提测背景：\n{source_text[:6000]}"
    )

    items: list[dict[str, Any]] = []
    used_model = ""
    try:
        from app.modules.test_management.api.test_report_ai import _resolve_default_model_id
        from app.services.ai.generator import TestCaseGenerator
        from app.services.ai.report_generator import _strip_markdown_fence

        model_id = req.model_id or await _resolve_default_model_id(db, current_user.tenant_id)
        gen = TestCaseGenerator()
        llm, mcfg = await gen._get_llm(model_id)
        used_model = (mcfg or {}).get("name") or (mcfg or {}).get("model") or ""
        resp = await llm.generate(
            messages=[{"role": "user", "content": prompt}],
            temperature=0.2,
            max_tokens=2400,
        )
        raw = _strip_markdown_fence(resp.content).strip()
        parsed = json.loads(raw)
        if isinstance(parsed, dict) and isinstance(parsed.get("items"), list):
            parsed = parsed["items"]
        if isinstance(parsed, list):
            for it in parsed[: req.count]:
                if isinstance(it, dict) and str(it.get("title") or "").strip():
                    items.append(
                        {
                            "title": str(it.get("title")).strip()[:200],
                            "steps": str(it.get("steps") or "").strip(),
                            "expected": str(it.get("expected") or "").strip(),
                            "priority": str(it.get("priority") or "P1").upper()[:4],
                        }
                    )
    except Exception as exc:
        logger.warning("AI 生成自测清单回退规则模板: %s", exc)

    if not items:
        # 规则兜底：保证无外部模型或网络抖动时也能立刻产出实用清单
        base_checks = [
            ("构建产物与版本信息校验", f"确认 {plat_label} 提测包/环境版本号、分支与提交 SHA 正确", "版本号一致、无脏代码与调试开关残留", "P0"),
            ("核心主流程正向冒烟", "按需求主路径完整执行一次新增/变更核心业务流程", "页面/接口无 5xx/崩溃，主数据落库正确", "P0"),
            ("关键权限与身份校验", "分别使用有权限与无权限账号访问本次改动入口", "鉴权严格生效，无越权访问或白屏", "P0"),
            ("表单与参数边界异常校验", "输入空值、超长字符、非法格式或重复快速提交", "前端与后端均有明确提示，不产生脏数据", "P1"),
            ("关联历史功能回归冒烟", "抽测与本次改动相邻的既有核心模块功能", "既有流程无样式错位、报错或性能明显退化", "P1"),
            ("异常弱网与错误提示检查", "模拟接口超时/错误返回场景观察交互表现", "优雅降级提示，支持重试，无控制台未捕获异常", "P1"),
            ("日志监控与敏感信息脱敏检查", "核对控制台/服务端日志输出", "无 Token/密码明文打印，无高频 Error 日志", "P2"),
            ("提测交付物与自测证据齐全", "填写交付物地址/包信息并附关键主流程通过截图", "测试拿到即可直接开展首轮验证", "P1"),
        ]
        items = [
            {"title": t, "steps": s, "expected": e, "priority": p}
            for t, s, e, p in base_checks[: req.count]
        ]

    return {"items": items, "model_name": used_model}


@router.post("", status_code=201)
async def create_self_test(
    req: SelfTestCreateReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """创建开发自测单（ST-001）并派发通知"""
    tid = current_user.tenant_id
    if req.project_id is not None:
        from app.modules.projects.facade import assert_project_collaborate_by_id

        await assert_project_collaborate_by_id(db, current_user, req.project_id)
    elif req.plan_id is None:
        _require_self_test_perm(current_user, "case:self_test:edit", "case:self_test:submit", "case:suite:edit")

    raw_assignees = _parse_uuids(req.assignee_ids)
    assignee_uuids = await _validate_self_test_fks(
        db,
        tenant_id=tid,
        project_id=req.project_id,
        plan_id=req.plan_id,
        suite_id=req.suite_id,
        version_id=req.version_id,
        assignee_uuids=raw_assignees,
    )

    project_id = req.project_id
    effective_plan_id = req.plan_id
    if project_id is None and effective_plan_id:
        plan = await db.get(TMTestPlan, effective_plan_id)
        if plan and plan.tenant_id == tid:
            project_id = plan.project_id
        if project_id is not None:
            from app.modules.projects.facade import assert_project_collaborate_by_id

            await assert_project_collaborate_by_id(db, current_user, project_id)
        else:
            _require_self_test_perm(current_user, "case:self_test:edit", "case:self_test:submit", "case:suite:edit")
    elif project_id is not None and effective_plan_id is None:
        # 自动匹配同项目（优先匹配同版本）的活跃测试计划，确保自测单自动出现在测试计划详情与测试负责人待办中
        cand_plans = list(
            (
                await db.execute(
                    select(TMTestPlan)
                    .where(
                        TMTestPlan.tenant_id == tid,
                        TMTestPlan.project_id == project_id,
                        TMTestPlan.is_deleted == False,  # noqa: E712
                        TMTestPlan.status.in_(("planned", "in_progress")),
                    )
                    .order_by(TMTestPlan.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        if req.version_id and cand_plans:
            ver_s = str(req.version_id)
            matched = next((p for p in cand_plans if ver_s in [str(v) for v in (p.version_ids or [])]), None)
            effective_plan_id = matched.id if matched else cand_plans[0].id
        elif cand_plans:
            effective_plan_id = cand_plans[0].id

    seq = await next_atomic_seq(
        db,
        "seq_tm_self_tests_seq",
        fallback_query=select(func.coalesce(func.max(TMSelfTest.seq), 0)).where(TMSelfTest.tenant_id == tid),
    )

    st = TMSelfTest(
        tenant_id=tid,
        seq=seq,
        project_id=project_id,
        plan_id=effective_plan_id,
        suite_id=req.suite_id,
        version_id=req.version_id,
        requirement_ids=[str(x) for x in (req.requirement_ids or [])],
        platform_type=(req.platform_type or "web").lower(),
        delivery_artifact_json=req.delivery_artifact_json or {},
        name=req.name.strip(),
        status="pending",
        assignee_ids=[str(u) for u in assignee_uuids],
        build_ref=req.build_ref,
        submit_note=req.submit_note,
        created_by_id=current_user.id,
    )
    db.add(st)
    await db.flush()

    init_case_ids = list(req.case_ids or [])
    if req.auto_include_req_cases and req.requirement_ids and not init_case_ids:
        req_uuids = _parse_uuids(req.requirement_ids)
        if req_uuids:
            req_tc_ids = (
                await db.execute(
                    select(TestCase.id).where(
                        TestCase.tenant_id == tid,
                        TestCase.is_deleted == False,  # noqa: E712
                        TestCase.status != "deprecated",
                        TestCase.requirement_id.in_(req_uuids),
                    )
                )
            ).scalars().all()
            init_case_ids.extend(req_tc_ids)

    await _append_items_to_self_test(
        db,
        tenant_id=tid,
        self_test=st,
        case_ids=init_case_ids,
        case_set_id=req.case_set_id,
        manual_items=req.manual_items,
        start_order=0,
    )
    await db.commit()

    if assignee_uuids:
        try:
            await event_bus.publish(
                SelfTestAssignedEvent(
                    tenant_id=tid,
                    self_test_id=st.id,
                    self_test_code=st.self_test_code,
                    name=st.name,
                    actor_id=current_user.id,
                    actor_name=current_user.full_name or current_user.username,
                    assignee_ids=tuple(assignee_uuids),
                )
            )
        except Exception as exc:
            logger.warning("发布 SelfTestAssignedEvent 失败: %s", exc)

    st = await _get_self_test_or_404(db, st.id, tid, with_items=True)
    umap = await _load_users_map(db, tid, set(assignee_uuids) | {current_user.id})
    return _serialize_self_test(st, items=list(st.items or []), user_map=umap, include_items=True)


@router.get("/{self_test_id}")
async def get_self_test_detail(
    self_test_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """获取开发自测单详情与完整检查项"""
    st = await _get_self_test_or_404(db, self_test_id, current_user.tenant_id, with_items=True)
    _require_self_test_perm(
        current_user,
        "case:self_test:view",
        "case:self_test:submit",
        "case:self_test:review",
        "case:self_test:edit",
        "case:suite:view",
        allow_assignee=True,
        assignee_ids=st.assignee_ids,
    )
    uids: set[UUID] = set(_parse_uuids(st.assignee_ids))
    if st.created_by_id:
        uids.add(st.created_by_id)
    for it in st.items or []:
        if it.executor_id:
            uids.add(it.executor_id)
    umap = await _load_users_map(db, current_user.tenant_id, uids)

    pmap = await get_projects_map(db, current_user.tenant_id, [st.project_id]) if st.project_id else {}
    proj_name = pmap[st.project_id].name if (st.project_id and st.project_id in pmap) else ""
    plan_info = None
    if st.plan_id:
        p = await db.get(TMTestPlan, st.plan_id)
        if p and p.tenant_id == current_user.tenant_id:
            plan_info = {"id": str(p.id), "plan_code": p.plan_code, "name": p.name}

    return _serialize_self_test(
        st,
        items=list(st.items or []),
        user_map=umap,
        proj_name=proj_name,
        plan_info=plan_info,
        include_items=True,
    )


@router.put("/{self_test_id}")
async def update_self_test(
    self_test_id: UUID,
    req: SelfTestUpdateReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """更新自测单基础信息与三端交付物"""
    st = await _get_self_test_or_404(db, self_test_id, current_user.tenant_id, with_items=True)
    _require_self_test_perm(
        current_user,
        "case:self_test:edit",
        "case:self_test:submit",
        "case:suite:edit",
        allow_assignee=True,
        assignee_ids=st.assignee_ids,
    )
    if st.status in ("accepted", "abandoned"):
        raise HTTPException(status_code=400, detail="已验收或已废弃的自测单不可修改")

    is_manager = _has_any_perm(current_user, "case:self_test:edit", "case:suite:edit")
    if is_manager:
        valid_assignees = await _validate_self_test_fks(
            db,
            tenant_id=current_user.tenant_id,
            project_id=req.project_id,
            plan_id=req.plan_id,
            version_id=req.version_id,
            assignee_uuids=_parse_uuids(req.assignee_ids) if req.assignee_ids is not None else None,
        )
        if req.name is not None:
            st.name = req.name.strip()
        if req.project_id is not None:
            st.project_id = req.project_id
        if req.plan_id is not None:
            st.plan_id = req.plan_id
        if req.version_id is not None:
            st.version_id = req.version_id
        if req.requirement_ids is not None:
            st.requirement_ids = [str(x) for x in req.requirement_ids]
        if req.platform_type is not None:
            st.platform_type = req.platform_type.lower()
        if req.assignee_ids is not None:
            st.assignee_ids = [str(u) for u in valid_assignees]

    # 交付物与提测备注允许指派开发与管理员共同维护（严禁通过 PUT 直接篡改 status）
    if req.delivery_artifact_json is not None:
        st.delivery_artifact_json = req.delivery_artifact_json
    if req.build_ref is not None:
        st.build_ref = req.build_ref
    if req.submit_note is not None:
        st.submit_note = req.submit_note
    await db.commit()
    return await get_self_test_detail(self_test_id, db, current_user)


@router.post("/{self_test_id}/items")
async def add_self_test_items(
    self_test_id: UUID,
    req: SelfTestItemsAddReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """向自测单追加检查项（支持选库、回归集或手工录入）"""
    st = await _get_self_test_or_404(db, self_test_id, current_user.tenant_id, with_items=True)
    _require_self_test_perm(current_user, "case:self_test:edit", "case:suite:edit")
    if st.status in ("accepted", "abandoned"):
        raise HTTPException(status_code=400, detail="已验收或已废弃的自测单不允许修改检查项")

    max_order = max((it.sort_order or 0 for it in (st.items or [])), default=0)
    added = await _append_items_to_self_test(
        db,
        tenant_id=current_user.tenant_id,
        self_test=st,
        case_ids=req.case_ids,
        case_set_id=req.case_set_id,
        manual_items=req.manual_items,
        start_order=max_order,
    )
    await db.commit()
    return {"added_count": added}


@router.put("/{self_test_id}/items/{item_id}")
async def update_self_test_item(
    self_test_id: UUID,
    item_id: UUID,
    req: SelfTestItemUpdateReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """开发逐项打勾（自动将 pending 推进为 in_progress）"""
    st = await _get_self_test_or_404(db, self_test_id, current_user.tenant_id, with_items=False)
    _require_self_test_perm(
        current_user,
        "case:self_test:submit",
        "case:suite:edit",
        allow_assignee=True,
        assignee_ids=st.assignee_ids,
    )
    if st.status in ("submitted", "accepted", "abandoned"):
        raise HTTPException(status_code=400, detail="已提测待验收或已终态的自测单不可修改检查项")

    it = (
        await db.execute(
            select(TMSelfTestItem).where(
                TMSelfTestItem.id == item_id,
                TMSelfTestItem.self_test_id == self_test_id,
                TMSelfTestItem.tenant_id == current_user.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if it is None:
        raise HTTPException(status_code=404, detail="自测检查项不存在")

    if req.result is not None:
        if req.result not in VALID_ITEM_RESULTS:
            raise HTTPException(status_code=400, detail=f"无效自测结果: {req.result}")
        it.result = req.result
        it.executor_id = current_user.id
        it.executed_at = datetime.now(timezone.utc)
        if st.status in ("pending", "rejected"):
            st.status = "in_progress"
    if req.remarks is not None:
        it.remarks = req.remarks
    if req.attachments is not None:
        it.attachments = req.attachments
    # 仅测试管理员可修改检查项标题与步骤定义，防止开发篡改验收标准
    if _has_any_perm(current_user, "case:self_test:edit", "case:suite:edit"):
        if req.snap_title is not None:
            it.snap_title = req.snap_title.strip()[:240]
        if req.snap_steps is not None:
            it.snap_steps = req.snap_steps
        if req.snap_expected is not None:
            it.snap_expected = req.snap_expected
        if req.snap_priority is not None:
            it.snap_priority = req.snap_priority

    await db.commit()
    umap = await _load_users_map(db, current_user.tenant_id, {current_user.id})
    return {
        "item": _serialize_item(it, umap),
        "self_test_status": st.status,
    }


@router.delete("/{self_test_id}/items/{item_id}")
async def delete_self_test_item(
    self_test_id: UUID,
    item_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """删除自测清单项"""
    st = await _get_self_test_or_404(db, self_test_id, current_user.tenant_id, with_items=False)
    _require_self_test_perm(current_user, "case:self_test:edit", "case:suite:edit")
    if st.status == "accepted":
        raise HTTPException(status_code=400, detail="已验收通过的自测单不可删除检查项")
    it = (
        await db.execute(
            select(TMSelfTestItem).where(
                TMSelfTestItem.id == item_id,
                TMSelfTestItem.self_test_id == self_test_id,
                TMSelfTestItem.tenant_id == current_user.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if it is None:
        raise HTTPException(status_code=404, detail="自测检查项不存在")
    await db.delete(it)
    await db.commit()
    return {"deleted": True}


@router.post("/{self_test_id}/submit")
async def submit_self_test(
    self_test_id: UUID,
    req: SelfTestSubmitReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """开发提交提测：更新交付物并通知测试负责人验收"""
    st = await _get_self_test_or_404(db, self_test_id, current_user.tenant_id, with_items=True)
    _require_self_test_perm(
        current_user,
        "case:self_test:submit",
        "case:suite:edit",
        allow_assignee=True,
        assignee_ids=st.assignee_ids,
    )
    if st.status in ("accepted", "abandoned"):
        raise HTTPException(status_code=400, detail="当前自测单不可重复提交")

    items = list(st.items or [])
    untested = sum(1 for i in items if (i.result or "untested") == "untested")
    if items and untested > 0 and not req.allow_partial:
        raise HTTPException(
            status_code=400,
            detail=f"尚有 {untested} 条自测项未完成勾选，请完成后再提测（或勾选允许带说明提测）",
        )

    if req.build_ref is not None:
        st.build_ref = req.build_ref
    if req.delivery_artifact_json is not None:
        st.delivery_artifact_json = req.delivery_artifact_json
    if req.submit_note is not None:
        st.submit_note = req.submit_note

    st.status = "submitted"
    st.submitted_at = datetime.now(timezone.utc)
    await db.commit()

    try:
        await event_bus.publish(
            SelfTestSubmittedEvent(
                tenant_id=current_user.tenant_id,
                self_test_id=st.id,
                self_test_code=st.self_test_code,
                name=st.name,
                actor_id=current_user.id,
                actor_name=current_user.full_name or current_user.username,
                creator_id=st.created_by_id,
            )
        )
    except Exception as exc:
        logger.warning("发布 SelfTestSubmittedEvent 失败: %s", exc)

    return await get_self_test_detail(self_test_id, db, current_user)


@router.post("/{self_test_id}/accept")
async def accept_self_test(
    self_test_id: UUID,
    req: SelfTestAcceptReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """测试负责人验收通过，可选自动生成测试轮次并完整继承交付物与检查项"""
    st = await _get_self_test_or_404(db, self_test_id, current_user.tenant_id, with_items=True)
    _require_self_test_perm(current_user, "case:self_test:review", "case:suite:edit")
    if st.status in ("accepted", "abandoned"):
        raise HTTPException(status_code=400, detail="已验收或已废弃的自测单无法重复验收")

    st.status = "accepted"
    st.accepted_at = datetime.now(timezone.utc)
    st.reject_reason = None

    created_suite_id: UUID | None = None
    if req.create_suite and st.suite_id is None:
        tid = current_user.tenant_id
        round_no = 1
        if st.plan_id:
            max_r = (
                await db.scalar(
                    select(func.coalesce(func.max(ExecutionSuite.round_no), 0)).where(
                        ExecutionSuite.tenant_id == tid,
                        ExecutionSuite.plan_id == st.plan_id,
                        ExecutionSuite.platform_type == st.platform_type,
                        ExecutionSuite.is_deleted == False,  # noqa: E712
                    )
                )
            ) or 0
            round_no = int(max_r) + 1

        next_sid = await _next_suite_id(db)
        suite_name = (req.suite_name or "").strip() or f"{st.name} · 第 {round_no} 轮"
        target_ctx = dict(st.delivery_artifact_json or {})
        if st.build_ref:
            target_ctx.setdefault("build_ref", st.build_ref)
        target_ctx["from_self_test_id"] = str(st.id)
        target_ctx["from_self_test_code"] = st.self_test_code

        suite = ExecutionSuite(
            tenant_id=tid,
            suite_id=next_sid,
            project_id=st.project_id,
            plan_id=st.plan_id,
            requirement_ids=list(getattr(st, "requirement_ids", None) or []),
            round_no=round_no,
            suite_kind="smoke" if st.plan_id else "standalone",
            platform_type=st.platform_type or "web",
            target_context_json=target_ctx,
            name=suite_name[:200],
            description=f"由开发自测单 {st.self_test_code} 验收通过自动创建",
            status="pending",
            owner_id=req.owner_id or current_user.id,
            responsible_person_id=req.owner_id or current_user.id,
            created_by_id=current_user.id,
        )
        if st.version_id:
            ver_obj = (
                await db.execute(select(Version).where(Version.id == st.version_id, Version.tenant_id == tid))
            ).scalar_one_or_none()
            if ver_obj:
                suite.versions = [ver_obj]
        db.add(suite)
        await db.flush()

        # 将自测单中的用例完整带入新建轮次（支持库内用例与手工检查项）
        case_ids = [it.case_id for it in (st.items or []) if it.case_id]
        tc_map: dict[UUID, TestCase] = {}
        if case_ids:
            tcs = (
                await db.execute(
                    select(TestCase).where(
                        TestCase.id.in_(case_ids),
                        TestCase.tenant_id == tid,
                        TestCase.is_deleted == False,  # noqa: E712
                    )
                )
            ).scalars().all()
            tc_map = {c.id: c for c in tcs}

        seen_cases: set[UUID] = set()
        for it in sorted(st.items or [], key=lambda x: x.sort_order or 0):
            if it.case_id and it.case_id in tc_map:
                if it.case_id in seen_cases:
                    continue
                seen_cases.add(it.case_id)
                db.add(
                    SuiteCase(
                        tenant_id=tid,
                        suite_id=suite.id,
                        case_id=it.case_id,
                        execution_status="not_executed",
                        **_build_snapshot_fields(tc_map[it.case_id]),
                    )
                )
            else:
                db.add(
                    SuiteCase(
                        tenant_id=tid,
                        suite_id=suite.id,
                        case_id=None,
                        execution_status="not_executed",
                        snap_case_number=f"{st.self_test_code}-{it.sort_order or 0:02d}",
                        snap_title=it.snap_title[:200],
                        snap_module="开发自测项",
                        snap_priority=it.snap_priority or "P1",
                        snap_steps=it.snap_steps,
                        snap_steps_json=it.snap_steps_json,
                        snap_expected=it.snap_expected,
                    )
                )
        st.suite_id = suite.id
        created_suite_id = suite.id

        # 同步推进计划状态（严格校验同租户）
        if st.plan_id:
            plan = (
                await db.execute(
                    select(TMTestPlan).where(
                        TMTestPlan.id == st.plan_id,
                        TMTestPlan.tenant_id == current_user.tenant_id,
                        TMTestPlan.is_deleted == False,  # noqa: E712
                    )
                )
            ).scalar_one_or_none()
            if plan and plan.status == "planned":
                plan.status = "in_progress"

    # 自测单验收通过后，自动将关联的业务需求 REQ 推进为 testing（测试中）
    from app.core.module_registry import module_registry

    if module_registry.is_enabled("work_items") and getattr(st, "requirement_ids", None):
        try:
            from app.modules.work_items.facade import advance_requirements_lifecycle

            await advance_requirements_lifecycle(
                db,
                tenant_id=current_user.tenant_id,
                project_id=st.project_id,
                requirement_ids=list(st.requirement_ids or []),
                target_stage="testing",
            )
        except Exception:
            pass

    await db.commit()
    detail = await get_self_test_detail(self_test_id, db, current_user)
    detail["created_suite_id"] = str(created_suite_id) if created_suite_id else None
    return detail


@router.post("/{self_test_id}/reject")
async def reject_self_test(
    self_test_id: UUID,
    req: SelfTestRejectReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """测试打回提测单（累计打回次数 + 通知开发整改）"""
    st = await _get_self_test_or_404(db, self_test_id, current_user.tenant_id, with_items=False)
    _require_self_test_perm(current_user, "case:self_test:review", "case:suite:edit")
    if st.status in ("accepted", "abandoned"):
        raise HTTPException(status_code=400, detail="已验收通过或已废弃的自测单不可打回")

    st.status = "rejected"
    st.reject_reason = req.reject_reason.strip()
    st.reject_count = int(st.reject_count or 0) + 1
    await db.commit()

    assignee_uuids = _parse_uuids(st.assignee_ids)
    if assignee_uuids:
        try:
            await event_bus.publish(
                SelfTestRejectedEvent(
                    tenant_id=current_user.tenant_id,
                    self_test_id=st.id,
                    self_test_code=st.self_test_code,
                    name=st.name,
                    reject_reason=st.reject_reason,
                    actor_id=current_user.id,
                    actor_name=current_user.full_name or current_user.username,
                    assignee_ids=tuple(assignee_uuids),
                )
            )
        except Exception as exc:
            logger.warning("发布 SelfTestRejectedEvent 失败: %s", exc)

    return await get_self_test_detail(self_test_id, db, current_user)


@router.delete("/{self_test_id}")
async def delete_self_test(
    self_test_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """软删除开发自测单"""
    st = await _get_self_test_or_404(db, self_test_id, current_user.tenant_id, with_items=False)
    _require_self_test_perm(current_user, "case:self_test:edit", "case:suite:edit")
    st.soft_delete()
    await db.commit()
    return {"deleted": True}
