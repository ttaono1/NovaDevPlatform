"""
测试用例库管理 API（v2.6 重构版）

完整涵盖：
- 严格租户隔离 + 软删除（不级联清空历史轮次快照）+ 全量 RBAC 权限校验；
- 解除 document_id 必填与 project_id 必填，支持公共/跨项目用例与公共模块树；
- CaseStepsCodec 单一真源双向同步 steps_json 与 steps/expected_result；
- 模块树 CRUD（含同项目域校验、祖先链环路检测与递归用例计数）；
- 动态/静态回归用例集（tm_case_sets）CRUD + 命中/跳过实时预览；
- 飞书/Excel RFC-4180 粘贴快录、沉浸式连续评审（驳回原因留痕 + 编辑自动重提复审 + 退出汇总通知）；
- 缺陷一键沉淀回归用例（严守模块化边界，经 work_items.facade 读取缺陷与写 work_item_links）。
"""

from __future__ import annotations

import io
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID

import pandas as pd
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import check_permission, get_current_active_user
from app.core.database import get_async_session
from app.core.module_registry import module_registry
from app.models.case_config import CaseModuleConfig, CaseStatusConfig
from app.models.case_execution import CaseExecutionRecord
from app.models.project import Project
from app.models.requirement_document import RequirementDocument
from app.models.test_case import TestCase
from app.models.user import User
from app.modules.test_management.models import TMCaseSet
from app.modules.test_management.service import (
    CaseStepsCodec,
    collect_module_descendant_ids,
    generate_case_number,
    normalize_case_lifecycle,
    normalize_platforms,
    normalize_review_status,
    resolve_case_set_preview,
    validate_module_parent_no_cycle,
)
from app.schemas.test_case import (
    BatchOperation,
    BatchPasteCreateReq,
    CaseModuleConfigCreate,
    CaseModuleConfigResponse,
    CaseModuleConfigUpdate,
    CaseSetCreateReq,
    CaseSetUpdateReq,
    CaseStatusConfigCreate,
    CaseStatusConfigResponse,
    ContinuousReviewItemReq,
    DefectToCaseReq,
    ReviewSummaryNotifyReq,
    TestCaseCreate,
    TestCaseListResponse,
    TestCaseResponse,
    TestCaseUpdate,
)

router = APIRouter(tags=["test-cases"])


def _base_case_options():
    return (
        selectinload(TestCase.created_by),
        selectinload(TestCase.updated_by),
        selectinload(TestCase.reviewed_by),
    )


async def _sync_module_fields(
    db: AsyncSession,
    *,
    tenant_id: UUID,
    module_id: UUID | None,
    module_name: str | None,
) -> tuple[UUID | None, str | None]:
    """保证 module_id 为真源且自动同步 module 名称展示缓存"""
    if module_id is not None:
        mod = (
            await db.execute(
                select(CaseModuleConfig).where(
                    CaseModuleConfig.id == module_id,
                    CaseModuleConfig.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if mod is None:
            raise HTTPException(status_code=404, detail="目标模块节点不存在")
        return mod.id, mod.module_name
    return None, (module_name.strip() if module_name else None)


# ============== Import & Export ==============


@router.get("/export/template")
async def download_template(
    _current_user: User = Depends(check_permission("case:list:view")),
):
    """下载测试用例导入模板（已补齐登录态与权限鉴权）"""
    df = pd.DataFrame(
        columns=["模块", "用例名称", "优先级", "适用端", "前置条件", "测试步骤", "预期结果", "用例类型"]
    )
    df.loc[0] = [
        "登录模块",
        "用户成功登录",
        "P0",
        "web,android,ios",
        "账号已注册",
        "1. 输入用户名与密码\n2. 点击登录按钮",
        "1. 校验通过\n2. 成功进入工作台首页",
        "功能测试",
    ]
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Sheet1")
    output.seek(0)
    headers = {"Content-Disposition": 'attachment; filename="test_case_template.xlsx"'}
    return StreamingResponse(
        output,
        headers=headers,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@router.get("/export")
async def export_cases(
    project_id: Optional[UUID] = Query(None, description="项目ID"),
    document_id: Optional[UUID] = Query(None, description="需求文档ID"),
    module_id: Optional[UUID] = Query(None, description="模块节点ID"),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:list:export")),
):
    """导出测试用例（严格租户隔离 + 项目可见性域隔离 + 排除已软删除）"""
    from app.modules.projects.facade import apply_project_scope_filter, get_visible_project_ids

    visible_pids = await get_visible_project_ids(db, current_user, module="test_management", action="read")
    conditions = [
        TestCase.tenant_id == current_user.tenant_id,
        TestCase.is_deleted == False,  # noqa: E712
    ]
    filename_prefix = "ALL"
    if project_id:
        if visible_pids is not None and project_id not in visible_pids:
            raise HTTPException(status_code=403, detail="无权导出该私密项目的测试用例")
        project = (
            await db.execute(
                select(Project).where(Project.id == project_id, Project.tenant_id == current_user.tenant_id)
            )
        ).scalar_one_or_none()
        if not project:
            raise HTTPException(status_code=404, detail="Project not found")
        filename_prefix = project.code
        conditions.append(TestCase.project_id == project_id)

    if document_id:
        conditions.append(TestCase.document_id == document_id)
    if module_id:
        desc_ids = await collect_module_descendant_ids(
            db, tenant_id=current_user.tenant_id, root_module_id=module_id
        )
        conditions.append(TestCase.module_id.in_(desc_ids))

    stmt_exp = select(TestCase).options(*_base_case_options()).where(and_(*conditions))
    stmt_exp = apply_project_scope_filter(stmt_exp, TestCase.project_id, visible_pids)
    result = await db.execute(stmt_exp.order_by(TestCase.case_number))
    cases = result.scalars().all()

    data = []
    for c in cases:
        data.append(
            {
                "用例编号": c.case_number,
                "模块": c.module or "",
                "用例名称": c.title,
                "优先级": str(c.priority.value if hasattr(c.priority, "value") else c.priority),
                "适用端": ",".join(c.platforms or ["web"]),
                "前置条件": c.precondition or "",
                "测试步骤": c.steps or "",
                "预期结果": c.expected_result or "",
                "生命周期": c.status,
                "评审状态": c.review_status,
                "创建人名": c.created_by.username if c.created_by else "",
                "更新人名": c.updated_by.username if c.updated_by else "",
                "更新时间": c.updated_at.strftime("%Y-%m-%d %H:%M:%S") if c.updated_at else "",
            }
        )

    df = pd.DataFrame(data)
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Cases")
    output.seek(0)
    filename = f"Cases_{filename_prefix}_{datetime.now().strftime('%Y%m%d%H%M%S')}.xlsx"
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    return StreamingResponse(
        output,
        headers=headers,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@router.post("/import")
async def import_cases(
    document_id: Optional[UUID] = Query(None, description="所属需求文档ID（可选）"),
    project_id: Optional[UUID] = Query(None, description="所属项目ID（可选）"),
    module_id: Optional[UUID] = Query(None, description="默认归属模块ID（可选）"),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:list:edit")),
):
    """从 Excel 导入测试用例（不再强绑需求文档，经 CaseStepsCodec 同步 steps_json）"""
    if not file.filename or not file.filename.lower().endswith((".xlsx", ".xls")):
        raise HTTPException(status_code=400, detail="仅支持 .xlsx / .xls Excel 文件")

    doc_code: str | None = None
    if document_id:
        doc_code = (
            await db.execute(
                select(RequirementDocument.code).where(
                    RequirementDocument.id == document_id,
                    RequirementDocument.tenant_id == current_user.tenant_id,
                )
            )
        ).scalar()
        if not doc_code:
            raise HTTPException(status_code=404, detail="Requirement Document not found")

    default_mod_id, default_mod_name = await _sync_module_fields(
        db, tenant_id=current_user.tenant_id, module_id=module_id, module_name=None
    )

    content = await file.read()
    df = pd.read_excel(io.BytesIO(content))
    for col in ("用例名称", "测试步骤", "预期结果"):
        if col not in df.columns:
            raise HTTPException(status_code=400, detail=f"缺少必要列: {col}")

    def _clean(val: Any) -> str:
        return str(val).strip() if pd.notna(val) else ""

    created_count = 0
    for _, row in df.iterrows():
        title = _clean(row.get("用例名称", ""))
        if not title:
            continue
        case_number = await generate_case_number(
            db, tenant_id=current_user.tenant_id, project_id=project_id, doc_code=doc_code
        )
        raw_steps = _clean(row.get("测试步骤", ""))
        raw_exp = _clean(row.get("预期结果", ""))
        steps_json, sync_steps, sync_exp = CaseStepsCodec.sync_fields(
            steps_json=None, steps=raw_steps, expected_result=raw_exp
        )
        raw_plats = _clean(row.get("适用端", ""))
        plats = normalize_platforms([p.strip() for p in raw_plats.replace("，", ",").split(",") if p.strip()]) if raw_plats else ["web"]
        row_mod = _clean(row.get("模块", "")) or default_mod_name
        raw_status = _clean(row.get("状态", ""))
        rev = normalize_review_status(raw_status) if raw_status else "pending"
        life = normalize_case_lifecycle(raw_status)

        db.add(
            TestCase(
                tenant_id=current_user.tenant_id,
                project_id=project_id,
                document_id=document_id,
                module_id=default_mod_id if not _clean(row.get("模块", "")) else None,
                module=row_mod,
                case_number=case_number,
                title=title[:200],
                priority=_clean(row.get("优先级", "P2")) or "P2",
                precondition=_clean(row.get("前置条件", "")) or None,
                steps=sync_steps,
                expected_result=sync_exp,
                steps_json=steps_json,
                platforms=plats,
                status=life,
                review_status=rev,
                case_type=_clean(row.get("用例类型", "功能测试")) or "功能测试",
                created_by_id=current_user.id,
            )
        )
        created_count += 1

    await db.commit()
    return {
        "message": f"成功导入 {created_count} 条测试用例",
        "count": created_count,
        "document_id": str(document_id) if document_id else None,
    }


# ============== Batch Paste & Defect-to-Case ==============


@router.post("/batch/paste", status_code=201)
async def batch_paste_create_cases(
    req: BatchPasteCreateReq,
    current_user: User = Depends(check_permission("case:list:edit")),
    db: AsyncSession = Depends(get_async_session),
):
    """飞书表格 / Excel Ctrl+V 多行粘贴快录（RFC-4180 解析结果批量入库）"""
    doc_code: str | None = None
    if req.document_id:
        doc_code = (
            await db.execute(
                select(RequirementDocument.code).where(
                    RequirementDocument.id == req.document_id,
                    RequirementDocument.tenant_id == current_user.tenant_id,
                )
            )
        ).scalar()
    default_mod_id, default_mod_name = await _sync_module_fields(
        db, tenant_id=current_user.tenant_id, module_id=req.module_id, module_name=None
    )
    default_plats = normalize_platforms(req.platforms)

    created_ids: list[str] = []
    for item in req.items:
        title = item.title.strip()
        if not title:
            continue
        case_number = await generate_case_number(
            db, tenant_id=current_user.tenant_id, project_id=req.project_id, doc_code=doc_code
        )
        steps_json, sync_steps, sync_exp = CaseStepsCodec.sync_fields(
            steps_json=item.steps_json,
            steps=item.steps,
            expected_result=item.expected_result,
        )
        tc = TestCase(
            tenant_id=current_user.tenant_id,
            project_id=req.project_id,
            document_id=req.document_id,
            module_id=default_mod_id if not item.module else None,
            module=item.module.strip() if item.module else default_mod_name,
            case_number=case_number,
            title=title[:200],
            priority=(item.priority or "P2").strip().upper(),
            precondition=item.precondition,
            steps=sync_steps,
            expected_result=sync_exp,
            steps_json=steps_json,
            platforms=normalize_platforms(item.platforms) if item.platforms else default_plats,
            status="active",
            review_status="pending",
            case_type=item.case_type or "功能测试",
            created_by_id=current_user.id,
        )
        db.add(tc)
        await db.flush()
        created_ids.append(str(tc.id))

    await db.commit()
    return {"count": len(created_ids), "ids": created_ids}


@router.post("/from-defect", response_model=TestCaseResponse, status_code=201)
async def create_regression_case_from_defect(
    req: DefectToCaseReq,
    current_user: User = Depends(check_permission("case:list:edit")),
    db: AsyncSession = Depends(get_async_session),
):
    """从缺陷一键沉淀回归用例（严格经 work_items.facade 读取缺陷并写 work_item_links）"""
    if not module_registry.is_enabled("work_items"):
        raise HTTPException(status_code=503, detail="工作项/缺陷模块未启用")

    from app.modules.work_items.facade import create_link, get_defect_brief

    brief = await get_defect_brief(db, tenant_id=current_user.tenant_id, defect_id=req.defect_id)
    if brief is None:
        raise HTTPException(status_code=404, detail="源缺陷不存在或无权访问")

    target_project_id = req.project_id or brief.project_id
    mod_id, mod_name = await _sync_module_fields(
        db, tenant_id=current_user.tenant_id, module_id=req.module_id, module_name=None
    )
    case_number = await generate_case_number(
        db, tenant_id=current_user.tenant_id, project_id=target_project_id, doc_code=None
    )
    steps_json, sync_steps, sync_exp = CaseStepsCodec.sync_fields(
        steps_json=req.steps_json,
        steps=req.steps or f"复现并验证缺陷 [{brief.defect_num}] {brief.title}",
        expected_result=req.expected_result or "缺陷已彻底修复且核心链路无回归问题",
    )
    tc = TestCase(
        tenant_id=current_user.tenant_id,
        project_id=target_project_id,
        module_id=mod_id,
        module=mod_name,
        case_number=case_number,
        title=(req.title or f"[回归] {brief.title}")[:200],
        priority=(req.priority or brief.severity or "P1").upper(),
        precondition=req.precondition or f"来源于缺陷 {brief.defect_num}",
        steps=sync_steps,
        expected_result=sync_exp,
        steps_json=steps_json,
        platforms=normalize_platforms(req.platforms),
        status="active",
        review_status="pending",
        case_type="功能测试",
        source_defect_id=brief.id,
        created_by_id=current_user.id,
    )
    db.add(tc)
    await db.flush()

    await create_link(
        db,
        tenant_id=current_user.tenant_id,
        source_type="test_case",
        source_id=tc.id,
        target_type="defect",
        target_id=brief.id,
        relation_type="generated_from",
        source_project_id=target_project_id,
        target_project_id=brief.project_id,
        target_meta={"defect_num": brief.defect_num, "title": brief.title, "status": brief.status},
        created_by_id=current_user.id,
        auto_commit=False,
    )
    await db.commit()

    stmt = select(TestCase).options(*_base_case_options()).where(TestCase.id == tc.id)
    return (await db.execute(stmt)).scalars().first()


# ============== Continuous Review Mode ==============


@router.post("/{case_id}/review", response_model=TestCaseResponse)
async def review_single_case(
    case_id: UUID,
    req: ContinuousReviewItemReq,
    current_user: User = Depends(check_permission("case:list:review")),
    db: AsyncSession = Depends(get_async_session),
):
    """沉浸式连续评审单条提交（记录评审人/时间/驳回理由）"""
    tc = (
        await db.execute(
            select(TestCase).where(
                TestCase.id == case_id,
                TestCase.tenant_id == current_user.tenant_id,
                TestCase.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if tc is None:
        raise HTTPException(status_code=404, detail="Test case not found")

    if req.review_status == "rejected" and not (req.review_comment or "").strip():
        raise HTTPException(status_code=400, detail="驳回用例时请填写驳回原因")

    tc.review_status = req.review_status
    tc.review_comment = (req.review_comment or "").strip() or None
    tc.reviewed_by_id = current_user.id
    tc.reviewed_at = datetime.now(timezone.utc)
    tc.updated_by_id = current_user.id
    await db.commit()

    stmt = select(TestCase).options(*_base_case_options()).where(TestCase.id == tc.id)
    return (await db.execute(stmt)).scalars().first()


@router.post("/review/notify-summary")
async def notify_review_summary(
    req: ReviewSummaryNotifyReq,
    current_user: User = Depends(check_permission("case:list:review")),
    db: AsyncSession = Depends(get_async_session),
):
    """连续评审结束时按作者合并发送 1 条汇总通知（杜绝逐条轰炸）"""
    all_ids = list(set(req.approved_ids) | set(req.rejected_ids))
    if not all_ids:
        return {"notified_authors": 0}

    cases = list(
        (
            await db.execute(
                select(TestCase).where(
                    TestCase.tenant_id == current_user.tenant_id,
                    TestCase.id.in_(all_ids),
                    TestCase.is_deleted == False,  # noqa: E712
                )
            )
        )
        .scalars()
        .all()
    )
    approved_set = set(req.approved_ids)
    rejected_set = set(req.rejected_ids)

    by_author: dict[UUID, dict[str, list[TestCase]]] = {}
    for c in cases:
        if not c.created_by_id or c.created_by_id == current_user.id:
            continue
        bucket = by_author.setdefault(c.created_by_id, {"approved": [], "rejected": []})
        if c.id in rejected_set:
            bucket["rejected"].append(c)
        elif c.id in approved_set:
            bucket["approved"].append(c)

    notified = 0
    if by_author:
        try:
            from app.modules.notification_center.facade import notification_center
            from app.modules.notification_center.types import NotificationMessage

            reviewer_name = current_user.full_name or current_user.username
            for author_id, bucket in by_author.items():
                app_cnt = len(bucket["approved"])
                rej_list = bucket["rejected"]
                rej_preview = "；".join(
                    f"[{c.case_number}] {c.title[:30]}（{c.review_comment or '待修改'}）"
                    for c in rej_list[:3]
                )
                summary = f"{reviewer_name} 完成了您的测试用例评审：通过 {app_cnt} 条，驳回 {len(rej_list)} 条。"
                if rej_preview:
                    summary += f" 驳回明细：{rej_preview}"
                await notification_center.send(
                    db,
                    NotificationMessage(
                        tenant_id=current_user.tenant_id,
                        source="test_management",
                        event_type="case_review_summary",
                        actor_id=current_user.id,
                        recipients=(author_id,),
                        title="测试用例评审结果汇总",
                        summary=summary,
                        channels=("in_app", "feishu_dm"),
                        link_type="test_case_list",
                        link_id="rejected" if rej_list else "all",
                    ),
                )
                notified += 1
        except Exception:
            pass
    return {"notified_authors": notified}


# ============== Dynamic / Static Case Sets (tm_case_sets) ==============


@router.get("/case-sets")
async def list_case_sets(
    project_id: Optional[UUID] = Query(None),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:list:view")),
):
    """获取回归用例集/保存视图列表（团队共享 + 个人私有）"""
    conditions = [
        TMCaseSet.tenant_id == current_user.tenant_id,
        TMCaseSet.is_deleted == False,  # noqa: E712
        or_(TMCaseSet.scope == "shared", TMCaseSet.created_by_id == current_user.id),
    ]
    if project_id:
        conditions.append(or_(TMCaseSet.project_id == project_id, TMCaseSet.project_id.is_(None)))
    rows = list(
        (await db.execute(select(TMCaseSet).where(and_(*conditions)).order_by(TMCaseSet.updated_at.desc())))
        .scalars()
        .all()
    )
    return [
        {
            "id": str(r.id),
            "name": r.name,
            "project_id": str(r.project_id) if r.project_id else None,
            "kind": r.kind,
            "filter_json": r.filter_json or {},
            "case_ids_json": r.case_ids_json or [],
            "scope": r.scope,
            "created_by_id": str(r.created_by_id) if r.created_by_id else None,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None,
        }
        for r in rows
    ]


@router.post("/case-sets", status_code=201)
async def create_case_set(
    req: CaseSetCreateReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:list:edit")),
):
    cs = TMCaseSet(
        tenant_id=current_user.tenant_id,
        project_id=req.project_id,
        name=req.name.strip(),
        kind=req.kind,
        filter_json=req.filter_json,
        case_ids_json=req.case_ids_json,
        scope=req.scope,
        created_by_id=current_user.id,
    )
    db.add(cs)
    await db.commit()
    await db.refresh(cs)
    return {
        "id": str(cs.id),
        "name": cs.name,
        "project_id": str(cs.project_id) if cs.project_id else None,
        "kind": cs.kind,
        "filter_json": cs.filter_json,
        "case_ids_json": cs.case_ids_json,
        "scope": cs.scope,
    }


@router.put("/case-sets/{set_id}")
async def update_case_set(
    set_id: UUID,
    req: CaseSetUpdateReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:list:edit")),
):
    cs = (
        await db.execute(
            select(TMCaseSet).where(
                TMCaseSet.id == set_id,
                TMCaseSet.tenant_id == current_user.tenant_id,
                TMCaseSet.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if cs is None:
        raise HTTPException(status_code=404, detail="回归用例集不存在")
    if cs.scope == "personal" and cs.created_by_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="无权编辑他人的私有回归集")
    for k, v in req.model_dump(exclude_unset=True).items():
        setattr(cs, k, v)
    await db.commit()
    return {"id": str(cs.id), "name": cs.name, "kind": cs.kind, "scope": cs.scope}


@router.delete("/case-sets/{set_id}", status_code=204)
async def delete_case_set(
    set_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:list:edit")),
):
    cs = (
        await db.execute(
            select(TMCaseSet).where(
                TMCaseSet.id == set_id,
                TMCaseSet.tenant_id == current_user.tenant_id,
                TMCaseSet.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if cs is None:
        raise HTTPException(status_code=404, detail="回归用例集不存在")
    if cs.scope == "personal" and cs.created_by_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="无权删除他人的私有回归集")
    cs.is_deleted = True
    cs.deleted_at = datetime.now(timezone.utc)
    await db.commit()


@router.get("/case-sets/{set_id}/preview")
async def preview_case_set(
    set_id: UUID,
    target_platform: Optional[str] = Query(None, description="目标端类型过滤（如 web/android/ios）"),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:list:view")),
):
    """v2.6 先看数再入轮：预览回归集命中数量与已跳过废弃/不适用端用例数"""
    cs = (
        await db.execute(
            select(TMCaseSet).where(
                TMCaseSet.id == set_id,
                TMCaseSet.tenant_id == current_user.tenant_id,
                TMCaseSet.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if cs is None:
        raise HTTPException(status_code=404, detail="回归用例集不存在")
    return await resolve_case_set_preview(
        db, tenant_id=current_user.tenant_id, case_set=cs, target_platform=target_platform
    )


# ============== Case Status Config ==============


@router.post("/configs/statuses", response_model=CaseStatusConfigResponse, status_code=201)
async def create_status_config(
    config_data: CaseStatusConfigCreate,
    current_user: User = Depends(check_permission("case:list:edit")),
    db: AsyncSession = Depends(get_async_session),
):
    config = CaseStatusConfig(tenant_id=current_user.tenant_id, **config_data.model_dump())
    db.add(config)
    await db.commit()
    await db.refresh(config)
    return config


@router.get("/configs/statuses", response_model=list[CaseStatusConfigResponse])
async def list_status_configs(
    project_id: Optional[UUID] = Query(None),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:list:view")),
):
    stmt = select(CaseStatusConfig).where(CaseStatusConfig.tenant_id == current_user.tenant_id)
    if project_id is not None:
        stmt = stmt.where(CaseStatusConfig.project_id == project_id)
    result = await db.execute(stmt.order_by(CaseStatusConfig.sort_order))
    return result.scalars().all()


# ============== Case Module Tree Config (nullable project_id + cycle check + recursive count) ==============


@router.post("/configs/modules", response_model=CaseModuleConfigResponse, status_code=201)
async def create_module_config(
    config_data: CaseModuleConfigCreate,
    current_user: User = Depends(check_permission("case:list:edit")),
    db: AsyncSession = Depends(get_async_session),
):
    await validate_module_parent_no_cycle(
        db,
        tenant_id=current_user.tenant_id,
        module_id=None,
        new_parent_id=config_data.parent_id,
        project_id=config_data.project_id,
    )
    config = CaseModuleConfig(tenant_id=current_user.tenant_id, **config_data.model_dump())
    db.add(config)
    await db.commit()
    await db.refresh(config)
    return CaseModuleConfigResponse(
        id=config.id,
        project_id=config.project_id,
        module_name=config.module_name,
        parent_id=config.parent_id,
        sort_order=config.sort_order,
        case_count=0,
        created_at=config.created_at,
    )


@router.get("/configs/modules", response_model=list[CaseModuleConfigResponse])
async def list_module_configs(
    project_id: Optional[UUID] = Query(None, description="为空则返回全部或仅公共模块树"),
    public_only: bool = Query(False, description="仅返回无项目归属的公共模块树"),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:list:view")),
):
    """获取树形模块配置并附带含子模块的递归用例计数"""
    stmt = select(CaseModuleConfig).where(CaseModuleConfig.tenant_id == current_user.tenant_id)
    if public_only:
        stmt = stmt.where(CaseModuleConfig.project_id.is_(None))
    elif project_id is not None:
        stmt = stmt.where(CaseModuleConfig.project_id == project_id)
    modules = list(
        (await db.execute(stmt.order_by(CaseModuleConfig.sort_order, CaseModuleConfig.created_at))).scalars().all()
    )

    # 统计每个节点直接挂载的未删除用例数，再自底向上递归累加
    count_stmt = (
        select(TestCase.module_id, func.count(TestCase.id))
        .where(
            TestCase.tenant_id == current_user.tenant_id,
            TestCase.is_deleted == False,  # noqa: E712
            TestCase.module_id.is_not(None),
        )
        .group_by(TestCase.module_id)
    )
    if public_only:
        count_stmt = count_stmt.where(TestCase.project_id.is_(None))
    elif project_id is not None:
        count_stmt = count_stmt.where(TestCase.project_id == project_id)

    direct_counts = {mid: int(cnt or 0) for mid, cnt in (await db.execute(count_stmt)).all()}
    children_map: dict[UUID | None, list[UUID]] = {}
    for m in modules:
        children_map.setdefault(m.parent_id, []).append(m.id)

    memo: dict[UUID, int] = {}

    def _subtree_count(mid: UUID, visiting: set[UUID]) -> int:
        if mid in memo:
            return memo[mid]
        if mid in visiting:
            return 0
        visiting.add(mid)
        total = direct_counts.get(mid, 0)
        for ch in children_map.get(mid, []):
            total += _subtree_count(ch, visiting)
        visiting.remove(mid)
        memo[mid] = total
        return total

    return [
        CaseModuleConfigResponse(
            id=m.id,
            project_id=m.project_id,
            module_name=m.module_name,
            parent_id=m.parent_id,
            sort_order=m.sort_order,
            case_count=_subtree_count(m.id, set()),
            created_at=m.created_at,
        )
        for m in modules
    ]


@router.put("/configs/modules/{module_id}", response_model=CaseModuleConfigResponse)
async def update_module_config(
    module_id: UUID,
    req: CaseModuleConfigUpdate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:list:edit")),
):
    mod = (
        await db.execute(
            select(CaseModuleConfig).where(
                CaseModuleConfig.id == module_id,
                CaseModuleConfig.tenant_id == current_user.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if mod is None:
        raise HTTPException(status_code=404, detail="模块不存在")

    data = req.model_dump(exclude_unset=True)
    if "parent_id" in data:
        await validate_module_parent_no_cycle(
            db,
            tenant_id=current_user.tenant_id,
            module_id=mod.id,
            new_parent_id=data["parent_id"],
            project_id=mod.project_id,
        )
    old_name = mod.module_name
    for k, v in data.items():
        setattr(mod, k, v)
    await db.flush()
    if mod.module_name != old_name:
        await db.execute(
            update(TestCase)
            .where(TestCase.tenant_id == current_user.tenant_id, TestCase.module_id == mod.id)
            .values(module=mod.module_name)
        )
    await db.commit()
    await db.refresh(mod)
    return CaseModuleConfigResponse(
        id=mod.id,
        project_id=mod.project_id,
        module_name=mod.module_name,
        parent_id=mod.parent_id,
        sort_order=mod.sort_order,
        case_count=0,
        created_at=mod.created_at,
    )


@router.delete("/configs/modules/{module_id}", status_code=204)
async def delete_module_config(
    module_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:list:delete")),
):
    """删除模块节点（其下用例自动归入未分类，不删用例）"""
    mod = (
        await db.execute(
            select(CaseModuleConfig).where(
                CaseModuleConfig.id == module_id,
                CaseModuleConfig.tenant_id == current_user.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if mod is None:
        raise HTTPException(status_code=404, detail="模块不存在")
    desc_ids = await collect_module_descendant_ids(db, tenant_id=current_user.tenant_id, root_module_id=mod.id)
    await db.execute(
        update(TestCase)
        .where(TestCase.tenant_id == current_user.tenant_id, TestCase.module_id.in_(desc_ids))
        .values(module_id=None)
    )
    await db.delete(mod)
    await db.commit()


# ============== TestCase CRUD ==============


@router.post("", response_model=TestCaseResponse, status_code=201)
async def create_test_case(
    case_data: TestCaseCreate,
    current_user: User = Depends(check_permission("case:list:edit")),
    db: AsyncSession = Depends(get_async_session),
):
    """创建测试用例（不再强绑需求文档/项目，经 CaseStepsCodec 同步结构化步骤）"""
    doc_code: str | None = None
    if case_data.document_id:
        doc_code = (
            await db.execute(
                select(RequirementDocument.code).where(
                    RequirementDocument.id == case_data.document_id,
                    RequirementDocument.tenant_id == current_user.tenant_id,
                )
            )
        ).scalar()
        if not doc_code:
            raise HTTPException(status_code=400, detail="Invalid Requirement Document ID")

    mod_id, mod_name = await _sync_module_fields(
        db,
        tenant_id=current_user.tenant_id,
        module_id=case_data.module_id,
        module_name=case_data.module,
    )
    case_number = await generate_case_number(
        db,
        tenant_id=current_user.tenant_id,
        project_id=case_data.project_id,
        doc_code=doc_code,
    )
    steps_json, sync_steps, sync_exp = CaseStepsCodec.sync_fields(
        steps_json=case_data.steps_json,
        steps=case_data.steps,
        expected_result=case_data.expected_result,
    )

    test_case = TestCase(
        tenant_id=current_user.tenant_id,
        project_id=case_data.project_id,
        document_id=case_data.document_id,
        requirement_id=case_data.requirement_id,
        module_id=mod_id,
        module=mod_name,
        case_number=case_number,
        title=case_data.title.strip(),
        precondition=case_data.precondition,
        steps=sync_steps,
        expected_result=sync_exp,
        steps_json=steps_json,
        priority=(case_data.priority or "P2").upper(),
        status=normalize_case_lifecycle(case_data.status),
        review_status=normalize_review_status(case_data.review_status),
        case_type=case_data.case_type or "功能测试",
        platforms=normalize_platforms(case_data.platforms),
        tags=list(case_data.tags or []),
        applicable_version=case_data.applicable_version,
        source_defect_id=case_data.source_defect_id,
        created_by_id=current_user.id,
    )
    db.add(test_case)
    await db.commit()

    stmt = select(TestCase).options(*_base_case_options()).where(TestCase.id == test_case.id)
    return (await db.execute(stmt)).scalars().first()


@router.get("", response_model=TestCaseListResponse)
async def list_test_cases(
    project_id: Optional[UUID] = Query(None, description="项目ID"),
    public_only: bool = Query(False, description="仅看无项目的公共用例"),
    status: Optional[str] = Query(None, description="生命周期状态筛选 (active/deprecated)"),
    review_status: Optional[str] = Query(None, description="评审状态筛选 (pending/approved/rejected)"),
    priority: Optional[str] = Query(None, description="优先级筛选 (逗号分隔如 P0,P1)"),
    platform: Optional[str] = Query(None, description="适用端筛选 (web/android/ios/api)"),
    module: Optional[str] = Query(None, description="模块名筛选"),
    module_id: Optional[UUID] = Query(None, description="模块节点ID筛选（默认递归包含子模块）"),
    unassigned_module: bool = Query(False, description="仅看未分类模块用例"),
    include_children: bool = Query(True, description="模块筛选是否包含子模块"),
    document_id: Optional[UUID] = Query(None, description="需求文档筛选"),
    requirement_id: Optional[UUID] = Query(None, description="关联业务需求 REQ 筛选"),
    source_defect_only: bool = Query(False, description="仅看缺陷反哺回归用例"),
    created_by_me: bool = Query(False, description="仅看我创建的"),
    case_set_id: Optional[UUID] = Query(None, description="按回归用例集筛选"),
    case_ids: Optional[list[UUID]] = Query(None, description="用例ID列表筛选"),
    search: Optional[str] = Query(None, description="搜索关键字"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=2000),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:list:view")),
):
    """获取测试用例列表（支持模块子树递归、多端筛选、高频胶囊、动态回归集与严格租户软删隔离）"""
    conditions = [
        TestCase.tenant_id == current_user.tenant_id,
        TestCase.is_deleted == False,  # noqa: E712
    ]
    if public_only:
        conditions.append(TestCase.project_id.is_(None))
    elif project_id:
        conditions.append(TestCase.project_id == project_id)

    if status:
        conditions.append(TestCase.status == normalize_case_lifecycle(status))
    if review_status:
        conditions.append(TestCase.review_status == normalize_review_status(review_status))
    if priority:
        p_list = [p.strip().upper() for p in priority.split(",") if p.strip()]
        if p_list:
            conditions.append(TestCase.priority.in_(p_list))
    if unassigned_module:
        conditions.append(TestCase.module_id.is_(None))
    elif module_id:
        if include_children:
            desc_ids = await collect_module_descendant_ids(
                db, tenant_id=current_user.tenant_id, root_module_id=module_id
            )
            conditions.append(TestCase.module_id.in_(desc_ids))
        else:
            conditions.append(TestCase.module_id == module_id)
    elif module:
        conditions.append(TestCase.module == module)

    if document_id:
        conditions.append(TestCase.document_id == document_id)
    if requirement_id:
        conditions.append(TestCase.requirement_id == requirement_id)
    if source_defect_only:
        conditions.append(TestCase.source_defect_id.is_not(None))
    if created_by_me:
        conditions.append(TestCase.created_by_id == current_user.id)
    if case_ids:
        conditions.append(TestCase.id.in_(case_ids))

    if case_set_id:
        cs = (
            await db.execute(
                select(TMCaseSet).where(
                    TMCaseSet.id == case_set_id,
                    TMCaseSet.tenant_id == current_user.tenant_id,
                    TMCaseSet.is_deleted == False,  # noqa: E712
                )
            )
        ).scalar_one_or_none()
        if cs is None:
            return TestCaseListResponse(total=0, items=[])
        preview = await resolve_case_set_preview(db, tenant_id=current_user.tenant_id, case_set=cs)
        resolved_uuids = [UUID(x) for x in preview["case_ids"]]
        if not resolved_uuids:
            return TestCaseListResponse(total=0, items=[])
        conditions.append(TestCase.id.in_(resolved_uuids))

    if platform:
        plat = platform.strip().lower()
        conditions.append(TestCase.platforms.contains([plat]))

    if search:
        search_kw = f"%{search}%"
        conditions.append(
            or_(
                TestCase.title.ilike(search_kw),
                TestCase.case_number.ilike(search_kw),
                TestCase.module.ilike(search_kw),
                TestCase.priority.ilike(search_kw),
                TestCase.expected_result.ilike(search_kw),
                TestCase.steps.ilike(search_kw),
                TestCase.precondition.ilike(search_kw),
            )
        )

    total = int((await db.scalar(select(func.count(TestCase.id)).where(and_(*conditions)))) or 0)
    items = list(
        (
            await db.execute(
                select(TestCase)
                .options(*_base_case_options())
                .where(and_(*conditions))
                .offset(skip)
                .limit(limit)
                .order_by(TestCase.updated_at.desc(), TestCase.case_number.desc())
            )
        )
        .scalars()
        .all()
    )
    return TestCaseListResponse(total=total, items=items)


@router.post("/batch/delete", status_code=204)
async def batch_delete_test_cases(
    data: BatchOperation,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:list:delete")),
):
    """批量软删除测试用例"""
    if not data.ids:
        return
    now = datetime.now(timezone.utc)
    await db.execute(
        update(TestCase)
        .where(
            TestCase.tenant_id == current_user.tenant_id,
            TestCase.id.in_(data.ids),
            TestCase.is_deleted == False,  # noqa: E712
        )
        .values(is_deleted=True, deleted_at=now, updated_by_id=current_user.id)
    )
    await db.commit()


@router.put("/batch/status", status_code=204)
@router.put("/batch/update", status_code=204)
async def batch_update_test_cases(
    data: BatchOperation,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:list:edit")),
):
    """批量更新用例状态/评审态/优先级/模块/适用端"""
    if not data.ids:
        return
    values: dict[str, Any] = {"updated_by_id": current_user.id}
    if data.status is not None:
        values["status"] = normalize_case_lifecycle(data.status)
    if data.review_status is not None:
        values["review_status"] = normalize_review_status(data.review_status)
        values["reviewed_by_id"] = current_user.id
        values["reviewed_at"] = datetime.now(timezone.utc)
        if data.review_comment is not None:
            values["review_comment"] = data.review_comment
    if data.priority is not None:
        values["priority"] = data.priority.upper()
    if data.platforms is not None:
        values["platforms"] = normalize_platforms(data.platforms)
    if data.module_id is not None:
        mod_id, mod_name = await _sync_module_fields(
            db, tenant_id=current_user.tenant_id, module_id=data.module_id, module_name=None
        )
        values["module_id"] = mod_id
        values["module"] = mod_name

    await db.execute(
        update(TestCase)
        .where(
            TestCase.tenant_id == current_user.tenant_id,
            TestCase.id.in_(data.ids),
            TestCase.is_deleted == False,  # noqa: E712
        )
        .values(**values)
    )
    await db.commit()


@router.get("/{case_id}", response_model=TestCaseResponse)
async def get_test_case(
    case_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:list:view")),
):
    stmt = (
        select(TestCase)
        .options(*_base_case_options())
        .where(
            TestCase.id == case_id,
            TestCase.tenant_id == current_user.tenant_id,
            TestCase.is_deleted == False,  # noqa: E712
        )
    )
    test_case = (await db.execute(stmt)).scalar_one_or_none()
    if not test_case:
        raise HTTPException(status_code=404, detail="Test case not found")
    return test_case


@router.get("/{case_id}/executions")
async def get_case_execution_history(
    case_id: UUID,
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:list:view")),
):
    """获取单条用例的历史执行记录（供 CaseDetailDrawer 执行历史 Tab 消费）"""
    rows = list(
        (
            await db.execute(
                select(CaseExecutionRecord)
                .options(selectinload(CaseExecutionRecord.executor), selectinload(CaseExecutionRecord.suite))
                .where(
                    CaseExecutionRecord.tenant_id == current_user.tenant_id,
                    CaseExecutionRecord.case_id == case_id,
                )
                .order_by(CaseExecutionRecord.executed_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": str(r.id),
            "suite_id": str(r.suite_id),
            "suite_name": r.suite.name if r.suite else "-",
            "result": r.result,
            "from_status": r.from_status,
            "to_status": r.to_status,
            "executor_name": r.executor_name,
            "comments": r.comments,
            "executed_at": r.executed_at.isoformat() if r.executed_at else None,
        }
        for r in rows
    ]


@router.get("/{case_id}/links")
async def get_case_links(
    case_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:list:view")),
):
    """获取用例关联的缺陷与自动化场景（经 work_items.facade 零越界查询）"""
    if not module_registry.is_enabled("work_items"):
        return []
    from app.modules.work_items.facade import list_by_links

    links = await list_by_links(db, current_user, entity_type="test_case", entity_id=case_id)
    return [
        {
            "id": str(lk.id),
            "source_type": lk.source_type,
            "source_id": lk.source_id,
            "relation_type": lk.relation_type,
            "target_type": lk.target_type,
            "target_id": lk.target_id,
            "target_meta": lk.target_meta or {},
            "created_at": lk.created_at.isoformat() if lk.created_at else None,
        }
        for lk in links
    ]


@router.put("/{case_id}", response_model=TestCaseResponse)
async def update_test_case(
    case_id: UUID,
    case_data: TestCaseUpdate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:list:edit")),
):
    """更新测试用例（同步 CaseStepsCodec、module_id、以及驳回态编辑后自动重置为 pending 复审）"""
    test_case = (
        await db.execute(
            select(TestCase).where(
                TestCase.id == case_id,
                TestCase.tenant_id == current_user.tenant_id,
                TestCase.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if not test_case:
        raise HTTPException(status_code=404, detail="Test case not found")

    update_data = case_data.model_dump(exclude_unset=True)

    # 若更改了步骤，统一经 CaseStepsCodec 同步真源
    if any(k in update_data for k in ("steps_json", "steps", "expected_result")):
        s_json, sync_steps, sync_exp = CaseStepsCodec.sync_fields(
            steps_json=update_data.get("steps_json") if "steps_json" in update_data else None,
            steps=update_data.get("steps", test_case.steps),
            expected_result=update_data.get("expected_result", test_case.expected_result),
        )
        update_data["steps_json"] = s_json
        update_data["steps"] = sync_steps
        update_data["expected_result"] = sync_exp

    if "module_id" in update_data:
        mod_id, mod_name = await _sync_module_fields(
            db,
            tenant_id=current_user.tenant_id,
            module_id=update_data["module_id"],
            module_name=update_data.get("module"),
        )
        update_data["module_id"] = mod_id
        update_data["module"] = mod_name
    if "platforms" in update_data and update_data["platforms"] is not None:
        update_data["platforms"] = normalize_platforms(update_data["platforms"])
    if "status" in update_data and update_data["status"] is not None:
        update_data["status"] = normalize_case_lifecycle(update_data["status"])

    # 编辑处于 rejected 态的内容字段且未显式指定新 review_status 时，自动重置为 pending 进入复审
    content_keys = {"title", "precondition", "steps", "expected_result", "steps_json", "priority", "platforms"}
    if (
        test_case.review_status == "rejected"
        and "review_status" not in update_data
        and any(k in update_data for k in content_keys)
    ):
        update_data["review_status"] = "pending"
    elif "review_status" in update_data and update_data["review_status"] is not None:
        update_data["review_status"] = normalize_review_status(update_data["review_status"])
        update_data["reviewed_by_id"] = current_user.id
        update_data["reviewed_at"] = datetime.now(timezone.utc)

    for key, value in update_data.items():
        setattr(test_case, key, value)
    test_case.updated_by_id = current_user.id
    await db.commit()

    stmt = select(TestCase).options(*_base_case_options()).where(TestCase.id == case_id)
    return (await db.execute(stmt)).scalars().first()


@router.delete("/{case_id}", status_code=204)
async def delete_test_case(
    case_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(check_permission("case:list:delete")),
):
    """软删除测试用例（绝不级联清空历史轮次快照）"""
    test_case = (
        await db.execute(
            select(TestCase).where(
                TestCase.id == case_id,
                TestCase.tenant_id == current_user.tenant_id,
                TestCase.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if not test_case:
        raise HTTPException(status_code=404, detail="Test case not found")
    test_case.is_deleted = True
    test_case.deleted_at = datetime.now(timezone.utc)
    test_case.updated_by_id = current_user.id
    await db.commit()
