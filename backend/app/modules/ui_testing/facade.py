"""
UI 自动化与视觉比对域对外门面（ui_testing Facade）

- 对外暴露租户隔离的 UI 执行概览（供测试管理 PlanSummary / 首页聚合）；
- 可选联动 work_items：在 UI 自动化/视觉比对失败时通过 work_items.facade 一键建缺陷并写入 work_item_links，
  当 work_items 关闭时优雅报错，严禁直接操作 defects 表。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.module_registry import module_registry
from app.models.ui_design_comparison import UIComparisonExecution
from app.models.ui_test import UITestTask
from app.models.user import User


async def get_ui_execution_summary(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    days: int = 7,
) -> dict[str, Any]:
    """按租户统计近 N 天 AI-UI 任务与 UI 视觉比对执行概览"""
    since = datetime.now(timezone.utc) - timedelta(days=max(1, days))

    task_rows = (
        await db.execute(
            select(UITestTask.status, func.count(UITestTask.id))
            .where(UITestTask.tenant_id == tenant_id, UITestTask.created_at >= since)
            .group_by(UITestTask.status)
        )
    ).all()
    task_by_status = {str(st): int(cnt) for st, cnt in task_rows}

    cmp_rows = (
        await db.execute(
            select(UIComparisonExecution.status, func.count(UIComparisonExecution.id))
            .where(
                UIComparisonExecution.tenant_id == tenant_id,
                UIComparisonExecution.created_at >= since,
            )
            .group_by(UIComparisonExecution.status)
        )
    ).all()
    cmp_by_status = {str(st): int(cnt) for st, cnt in cmp_rows}

    return {
        "days": days,
        "ui_tasks": {
            "total": sum(task_by_status.values()),
            "by_status": task_by_status,
        },
        "ui_comparisons": {
            "total": sum(cmp_by_status.values()),
            "by_status": cmp_by_status,
        },
    }


async def create_defect_from_ui_failure(
    db: AsyncSession,
    actor: User,
    *,
    project_id: uuid.UUID,
    title: str,
    description: str,
    source_type: str,
    source_id: str | uuid.UUID,
    severity: str = "P2",
    source_title: str | None = None,
) -> dict[str, Any]:
    """从 UI 执行失败或视觉比对差异创建关联缺陷（走 work_items.facade，零直写 defects 表）"""
    if not module_registry.is_enabled("work_items"):
        raise RuntimeError("work_items 模块未启用，无法从 UI 失败结果自动创建缺陷")

    from app.modules.work_items.defects.schemas import DefectCreate
    from app.modules.work_items.facade import LinkCreateSpec, create_defect

    defect, _ = await create_defect(
        db,
        actor=actor,
        data=DefectCreate(
            project_id=project_id,
            title=title,
            description=description,
            severity=severity,
        ),
        history_comment=f"由 UI 测试失败记录（{source_type}:{source_id}）自动提单",
        links=[
            LinkCreateSpec(
                target_type=source_type,
                target_id=str(source_id),
                relation="triggered_by",
                target_title=source_title or title,
                target_project_id=project_id,
            )
        ],
        auto_commit=True,
    )
    return {
        "defect_id": str(defect.id),
        "defect_num": defect.defect_num,
        "title": defect.title,
        "status": defect.status,
    }


async def list_selectable_ui_targets(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    visible_project_ids: set[uuid.UUID] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """供项目/版本「确定性可选绑定 UI 自动化任务/视觉比对」拉取可选清单"""
    from app.models.ui_design_comparison import UIComparisonTest

    tasks = list(
        (
            await db.execute(
                select(UITestTask)
                .where(UITestTask.tenant_id == tenant_id)
                .order_by(UITestTask.updated_at.desc())
                .limit(200)
            )
        )
        .scalars()
        .all()
    )
    cmp_stmt = (
        select(UIComparisonTest)
        .where(UIComparisonTest.tenant_id == tenant_id)
        .order_by(UIComparisonTest.updated_at.desc())
        .limit(200)
    )
    if visible_project_ids is not None:
        if visible_project_ids:
            cmp_stmt = cmp_stmt.where(
                (UIComparisonTest.project_id.is_(None)) | (UIComparisonTest.project_id.in_(visible_project_ids))
            )
        else:
            cmp_stmt = cmp_stmt.where(UIComparisonTest.project_id.is_(None))
    comparisons = list((await db.execute(cmp_stmt)).scalars().all())
    return {
        "ui_tasks": [
            {
                "id": str(t.id),
                "name": getattr(t, "name", None) or getattr(t, "title", None) or str(t.id)[:8],
                "status": str(t.status),
            }
            for t in tasks
        ],
        "ui_comparisons": [
            {
                "id": str(c.id),
                "name": getattr(c, "name", None) or str(c.id)[:8],
                "project_id": str(c.project_id) if getattr(c, "project_id", None) else None,
            }
            for c in comparisons
        ],
    }


async def get_ui_targets_latest_pass_rate(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    task_ids: list[str | uuid.UUID] | None = None,
    comparison_ids: list[str | uuid.UUID] | None = None,
) -> dict[str, Any]:
    """按显式绑定的确定性 UI 任务 / 视觉比对 ID 精准拉取最新执行通过率"""
    clean_tids: list[uuid.UUID] = []
    for raw in task_ids or []:
        try:
            clean_tids.append(raw if isinstance(raw, uuid.UUID) else uuid.UUID(str(raw)))
        except ValueError:
            continue
    clean_cids: list[uuid.UUID] = []
    for raw in comparison_ids or []:
        try:
            clean_cids.append(raw if isinstance(raw, uuid.UUID) else uuid.UUID(str(raw)))
        except ValueError:
            continue
    if not clean_tids and not clean_cids:
        return {"bound_count": 0, "executed_count": 0, "pass_rate": None, "items": []}

    items: list[dict[str, Any]] = []
    passed_cnt = 0
    executed_cnt = 0
    if clean_tids:
        tasks = list(
            (
                await db.execute(
                    select(UITestTask).where(UITestTask.tenant_id == tenant_id, UITestTask.id.in_(clean_tids))
                )
            )
            .scalars()
            .all()
        )
        for t in tasks:
            st = str(t.status or "").lower()
            is_done = st in ("passed", "completed", "success", "failed", "error")
            is_pass = st in ("passed", "completed", "success")
            if is_done:
                executed_cnt += 1
                if is_pass:
                    passed_cnt += 1
            items.append(
                {
                    "type": "ui_task",
                    "id": str(t.id),
                    "name": getattr(t, "name", None) or getattr(t, "title", None) or str(t.id)[:8],
                    "status": st,
                    "passed": is_pass if is_done else None,
                    "updated_at": t.updated_at.isoformat() if t.updated_at else None,
                }
            )
    if clean_cids:
        for cid in clean_cids:
            latest = (
                await db.execute(
                    select(UIComparisonExecution)
                    .where(
                        UIComparisonExecution.tenant_id == tenant_id,
                        UIComparisonExecution.comparison_test_id == cid,
                    )
                    .order_by(UIComparisonExecution.created_at.desc())
                    .limit(1)
                )
            ).scalars().first()
            if not latest:
                items.append({"type": "ui_comparison", "id": str(cid), "name": str(cid)[:8], "status": "never_run", "passed": None})
                continue
            st = str(latest.status or "").lower()
            is_pass = st in ("passed", "completed", "success")
            executed_cnt += 1
            if is_pass:
                passed_cnt += 1
            items.append(
                {
                    "type": "ui_comparison",
                    "id": str(cid),
                    "name": str(cid)[:8],
                    "status": st,
                    "passed": is_pass,
                    "updated_at": latest.created_at.isoformat() if latest.created_at else None,
                }
            )
    rate = round((passed_cnt / executed_cnt) * 100, 1) if executed_cnt > 0 else None
    return {
        "bound_count": len(items),
        "executed_count": executed_cnt,
        "pass_rate": rate,
        "items": items,
    }


__all__ = [
    "get_ui_execution_summary",
    "create_defect_from_ui_failure",
    "list_selectable_ui_targets",
    "get_ui_targets_latest_pass_rate",
]
