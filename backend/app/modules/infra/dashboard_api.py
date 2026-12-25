"""
Dashboard 聚合 API（归属 infra 平台聚合壳，遵循 v2.3 定稿 J）

- 彻底消除对 Project / TestCase / TestExecution 业务 ORM 表的直接导入；
- `/stats` 与 `/recent-executions` 100% 兼容旧前端字段，按 ENABLED_MODULES 动态委托各启用域 Facade；
- `/widgets` 通过 `DashboardWidgetRegistry` 动态收集全部已启用模块注册的仪表盘卡片。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.core.module_registry import module_registry
from app.models.user import User
from app.modules.infra.dashboard_registry import dashboard_widget_registry

logger = logging.getLogger(__name__)
router = APIRouter()


class DashboardStats(BaseModel):
    project_count: int = 0
    case_count: int = 0
    execution_today: int = 0
    pass_rate: float = 0.0


class RecentExecution(BaseModel):
    id: str
    scenario_name: str
    status: str
    duration_ms: int = 0
    created_at: str


@router.get("/stats", response_model=DashboardStats)
async def get_dashboard_stats(
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """获取当前租户仪表盘汇总统计（按已启用模块动态聚合）"""
    tid = current_user.tenant_id
    project_count = 0
    case_count = 0
    execution_today = 0
    pass_rate = 0.0

    try:
        if module_registry.is_enabled("projects"):
            from app.modules.projects.facade import get_project_dashboard_stats

            proj_stats = await get_project_dashboard_stats(db, tenant_id=tid)
            project_count = int(proj_stats.get("project_count", 0))

        if module_registry.is_enabled("test_management"):
            from app.modules.test_management.facade import get_test_case_stats

            case_stats = await get_test_case_stats(db, tenant_id=tid)
            case_count = int(case_stats.get("case_count", 0))

        if module_registry.is_enabled("api_testing"):
            from app.modules.api_testing.facade import get_today_execution_stats

            exec_stats = await get_today_execution_stats(db, tenant_id=tid)
            execution_today = int(exec_stats.get("execution_today", 0))
            pass_rate = float(exec_stats.get("pass_rate", 0.0))
    except Exception as exc:
        logger.error("Dashboard stats aggregation error: %s", exc)

    return DashboardStats(
        project_count=project_count,
        case_count=case_count,
        execution_today=execution_today,
        pass_rate=pass_rate,
    )


@router.get("/recent-executions", response_model=list[RecentExecution])
async def get_recent_executions(
    limit: int = 10,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """获取当前租户最近执行记录（api_testing 启用时由其 Facade 提供）"""
    if not module_registry.is_enabled("api_testing"):
        return []
    try:
        from app.modules.api_testing.facade import get_recent_executions as fetch_recent

        items = await fetch_recent(db, tenant_id=current_user.tenant_id, limit=limit)
        return [RecentExecution(**item) for item in items]
    except Exception:
        return []


@router.get("/widgets")
async def get_dashboard_widgets(
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
) -> dict[str, Any]:
    """按已启用模块动态聚合仪表盘插件卡片（支持后期个人研发工作台无缝扩展）"""
    widgets = await dashboard_widget_registry.collect_widgets(db, tenant_id=current_user.tenant_id)
    return {"widgets": widgets}
