"""
专项测试模块对外门面（specialized_testing Facade）

提供租户隔离的近期压测汇总查询，供仪表盘或测试管理聚合，严禁外部模块直接写表。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.specialized_test import SpecializedTestRun


async def get_recent_runs_summary(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    days: int = 7,
    recent_limit: int = 10,
) -> dict[str, Any]:
    """按租户统计近 N 天专项压测执行概览"""
    since = datetime.now(timezone.utc) - timedelta(days=max(1, days))

    rows = (
        await db.execute(
            select(
                SpecializedTestRun.test_type,
                SpecializedTestRun.status,
                func.count(SpecializedTestRun.id),
            )
            .where(
                SpecializedTestRun.tenant_id == tenant_id,
                SpecializedTestRun.started_at >= since,
            )
            .group_by(SpecializedTestRun.test_type, SpecializedTestRun.status)
        )
    ).all()

    by_type: dict[str, int] = {}
    by_status: dict[str, int] = {}
    total = 0
    for test_type, status, cnt in rows:
        n = int(cnt)
        total += n
        by_type[test_type] = by_type.get(test_type, 0) + n
        by_status[status] = by_status.get(status, 0) + n

    recent = (
        await db.execute(
            select(SpecializedTestRun)
            .where(SpecializedTestRun.tenant_id == tenant_id)
            .order_by(desc(SpecializedTestRun.started_at))
            .limit(max(1, min(recent_limit, 50)))
        )
    ).scalars().all()

    return {
        "days": days,
        "total": total,
        "by_type": by_type,
        "by_status": by_status,
        "recent_runs": [
            {
                "id": str(r.id),
                "test_type": r.test_type,
                "api_name": r.api_name,
                "env": r.env,
                "status": r.status,
                "success_rate": r.success_rate,
                "p95_ms": r.p95_ms,
                "started_at": r.started_at.isoformat() if r.started_at else None,
            }
            for r in recent
        ],
    }


__all__ = ["get_recent_runs_summary"]
