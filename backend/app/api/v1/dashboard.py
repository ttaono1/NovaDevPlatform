"""
Dashboard 统计 API
"""

from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_async_session
from app.models.project import Project
from app.models.test_case import TestCase
from app.models.test_execution import TestExecution, ExecutionStatus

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
):
    """获取仪表盘统计数据"""
    try:
        # 项目数
        result = await db.execute(
            select(func.count(Project.id)).where(Project.is_deleted == False)
        )
        project_count = result.scalar() or 0

        # 用例数
        result = await db.execute(
            select(func.count(TestCase.id)).where(TestCase.is_deleted == False)
        )
        case_count = result.scalar() or 0

        # 今日执行数
        from datetime import datetime, timezone
        today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        result = await db.execute(
            select(func.count(TestExecution.id))
            .where(TestExecution.created_at >= today_start)
        )
        execution_today = result.scalar() or 0

        # 通过率 (计算所有已完成记录中，结果为 'passed' 的比例)
        total_finished = await db.execute(
            select(func.count(TestExecution.id))
            .where(TestExecution.status.in_([ExecutionStatus.PASSED, ExecutionStatus.FAILED]))
        )
        total = total_finished.scalar() or 0
        if total > 0:
            passed = await db.execute(
                select(func.count(TestExecution.id))
                .where(TestExecution.status == ExecutionStatus.PASSED)
            )
            # 只有 status 为 PASSED 才被认为是通过
            pass_rate = round((passed.scalar() or 0) / total * 100, 1)
        else:
            pass_rate = 0.0

        return DashboardStats(
            project_count=project_count,
            case_count=case_count,
            execution_today=execution_today,
            pass_rate=pass_rate,
        )
    except Exception as e:
        import logging
        logging.getLogger(__name__).error(f"Dashboard stats error: {e}")
        return DashboardStats()


@router.get("/recent-executions", response_model=list[RecentExecution])
async def get_recent_executions(
    limit: int = 10,
    db: AsyncSession = Depends(get_async_session),
):
    """获取最近的执行记录"""
    try:
        result = await db.execute(
            select(TestExecution)
            .order_by(TestExecution.created_at.desc())
            .limit(limit)
        )
        executions = result.scalars().all()
        return [
            RecentExecution(
                id=str(e.id),
                scenario_name=str(getattr(e, "scenario_id", "N/A")),
                status=e.status.value if hasattr(e.status, "value") else str(e.status),
                duration_ms=getattr(e, "duration_ms", 0) or 0,
                created_at=e.created_at.isoformat() if e.created_at else "",
            )
            for e in executions
        ]
    except Exception:
        return []
