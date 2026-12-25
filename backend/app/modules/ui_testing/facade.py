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


__all__ = ["get_ui_execution_summary", "create_defect_from_ui_failure"]
