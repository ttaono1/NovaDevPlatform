"""
接口自动化测试对外唯一门面（api_testing Facade + ExecutionProvider 协议）

设计规范（v2.3）：
1. 抽象 `ExecutionProvider` 协议，统一供 `infra` 仪表盘、`test_management` 质量报告、`ai_platform` 草稿执行调用；
2. `create_defect_from_api_failure` 严格经 `work_items.facade.create_defect(..., links=[...])` 提单并写关联，
   严禁直接导入缺陷 ORM 表或越权写表；
3. 当 `work_items` 未启用时优雅报错，零崩溃。
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.module_registry import module_registry
from app.models.test_execution import ExecutionStatus, TestExecution
from app.models.test_plan import TestPlan
from app.models.user import User


class ExecutionProvider(Protocol):
    """跨模块统一自动化执行查询与触发协议"""

    async def get_today_stats(self, db: AsyncSession, *, tenant_id: uuid.UUID) -> dict[str, Any]: ...
    async def get_recent(self, db: AsyncSession, *, tenant_id: uuid.UUID, limit: int = 10) -> list[dict[str, Any]]: ...
    async def get_summary(self, db: AsyncSession, *, tenant_id: uuid.UUID, days: int = 7) -> dict[str, Any]: ...


async def get_today_execution_stats(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
) -> dict[str, Any]:
    """获取当前租户今日执行数与历史完成通过率（供 Dashboard 与质量概览聚合）"""
    today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    execution_today = (
        await db.execute(
            select(func.count(TestExecution.id)).where(
                TestExecution.tenant_id == tenant_id,
                TestExecution.created_at >= today_start,
            )
        )
    ).scalar() or 0

    total = (
        await db.execute(
            select(func.count(TestExecution.id)).where(
                TestExecution.tenant_id == tenant_id,
                TestExecution.status.in_([ExecutionStatus.PASSED, ExecutionStatus.FAILED]),
            )
        )
    ).scalar() or 0
    if total > 0:
        passed = (
            await db.execute(
                select(func.count(TestExecution.id)).where(
                    TestExecution.tenant_id == tenant_id,
                    TestExecution.status == ExecutionStatus.PASSED,
                )
            )
        ).scalar() or 0
        pass_rate = round(passed / total * 100, 1)
    else:
        pass_rate = 0.0

    return {
        "execution_today": int(execution_today),
        "total_finished": int(total),
        "pass_rate": float(pass_rate),
    }


async def get_recent_executions(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """获取当前租户最近接口测试执行记录"""
    rows = (
        await db.execute(
            select(TestExecution)
            .where(TestExecution.tenant_id == tenant_id)
            .order_by(TestExecution.created_at.desc())
            .limit(min(max(limit, 1), 100))
        )
    ).scalars().all()
    return [
        {
            "id": str(e.id),
            "scenario_name": str(getattr(e, "scenario_id", "N/A")),
            "status": e.status.value if hasattr(e.status, "value") else str(e.status),
            "duration_ms": getattr(e, "duration_ms", 0) or 0,
            "created_at": e.created_at.isoformat() if e.created_at else "",
        }
        for e in rows
    ]


async def get_api_execution_summary(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    days: int = 7,
) -> dict[str, Any]:
    """按租户统计近 N 天接口测试执行概览（PlanSummaryProvider 兼容口径）"""
    since = datetime.now(timezone.utc) - timedelta(days=max(1, days))
    rows = (
        await db.execute(
            select(TestExecution.status, func.count(TestExecution.id))
            .where(
                TestExecution.tenant_id == tenant_id,
                TestExecution.created_at >= since,
            )
            .group_by(TestExecution.status)
        )
    ).all()
    by_status = {
        (st.value if hasattr(st, "value") else str(st)): int(cnt)
        for st, cnt in rows
    }
    total = sum(by_status.values())
    passed = by_status.get("passed", 0)
    failed = by_status.get("failed", 0)
    finished = passed + failed
    return {
        "module": "api_testing",
        "days": days,
        "total": total,
        "by_status": by_status,
        "pass_rate": round(passed / finished * 100, 1) if finished > 0 else 0.0,
    }


async def prepare_plan_execution(
    db: AsyncSession,
    actor: User,
    *,
    plan_id: uuid.UUID,
    environment_id_raw: str | None = None,
    trigger_source: str = "manual",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """
    准备一条待执行的测试计划记录（不自动 commit，供外部与草稿/审批在同一事务内落库）。
    返回 `(result_payload, async_run_kwargs)`，外层 commit 后再传给 `schedule_plan_execution(async_run_kwargs)`。
    """
    if not module_registry.is_enabled("api_testing"):
        raise RuntimeError("接口测试模块（api_testing）未启用，无法触发测试计划")

    plan = (
        await db.execute(
            select(TestPlan).where(
                TestPlan.id == plan_id,
                TestPlan.tenant_id == actor.tenant_id,
            )
        )
    ).scalars().first()
    if not plan:
        raise ValueError("目标测试计划不存在")

    from app.modules.api_testing.api.execution import (
        _resolve_execution_space,
        determine_test_mode,
        prepare_execution_environment,
    )

    plan_id_str = str(plan_id)
    environment_id = await prepare_execution_environment(db, actor, environment_id_raw, plan_id=plan_id_str)
    exc_id = uuid.uuid4()
    test_mode = await determine_test_mode(db, plan_id=plan_id_str)
    execution = TestExecution(
        id=exc_id,
        tenant_id=actor.tenant_id,
        plan_id=plan_id,
        status="pending",
        test_mode=test_mode,
        trigger_by=actor.username,
        trigger_source=trigger_source,
        environment_snapshot={},
        environment_id=environment_id,
        space=await _resolve_execution_space(db, None, plan_id),
    )
    db.add(execution)
    await db.flush()

    res = {
        "execution_id": str(exc_id),
        "plan_id": plan_id_str,
        "plan_name": plan.name,
        "environment_id": str(environment_id) if environment_id else None,
        "triggered_by": actor.username,
        "status": "pending",
    }
    run_kwargs = {
        "plan_id": plan_id_str,
        "execution_id": str(exc_id),
        "variables": {},
        "environment_id": environment_id,
        "refresh_token": False,
    }
    return res, run_kwargs


def schedule_plan_execution(run_kwargs: dict[str, Any]) -> asyncio.Task:
    """在主事务 commit 后异步拉起测试计划执行协程"""
    from app.modules.api_testing.api.execution import run_plan_async

    return asyncio.create_task(run_plan_async(**run_kwargs))


async def create_defect_from_api_failure(
    db: AsyncSession,
    actor: User,
    *,
    execution_id: uuid.UUID,
    project_id: uuid.UUID,
    title: str | None = None,
    description: str | None = None,
    severity: str = "P2",
) -> dict[str, Any]:
    """从接口测试执行失败记录一键创建关联缺陷（走 work_items.facade，零直写 defects 表）"""
    if not module_registry.is_enabled("work_items"):
        raise RuntimeError("work_items 模块未启用，无法从接口执行记录自动创建缺陷")

    execution = (
        await db.execute(
            select(TestExecution).where(
                TestExecution.id == execution_id,
                TestExecution.tenant_id == actor.tenant_id,
            )
        )
    ).scalars().first()
    if execution is None:
        raise LookupError("执行记录不存在或无权访问")

    status_str = execution.status.value if hasattr(execution.status, "value") else str(execution.status)
    auto_title = title or f"[接口测试失败] 执行 #{str(execution.id)[:8]} ({status_str})"
    auto_desc = description or (
        f"来源：接口自动化执行记录 `{execution.id}`\n"
        f"- 执行状态：{status_str}\n"
        f"- 触发方式：{getattr(execution, 'trigger_source', None) or 'manual'}\n"
        f"- 触发人：{getattr(execution, 'trigger_by', None) or actor.username}\n"
        f"- 失败统计：total={getattr(execution, 'total_steps', 0)}, failed={getattr(execution, 'failed_steps', 0)}"
    )

    from app.modules.work_items.defects.schemas import DefectCreate
    from app.modules.work_items.facade import LinkCreateSpec, create_defect

    defect, _ = await create_defect(
        db,
        actor=actor,
        data=DefectCreate(
            project_id=project_id,
            title=auto_title,
            description=auto_desc,
            severity=severity,
        ),
        history_comment=f"由接口测试执行记录（api_execution:{execution.id}）一键提单",
        links=[
            LinkCreateSpec(
                target_type="api_execution",
                target_id=str(execution.id),
                relation="triggered_by",
                target_title=auto_title,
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
        "execution_id": str(execution.id),
    }


class ApiExecutionProviderImpl:
    """api_testing 默认 ExecutionProvider 实现"""

    async def get_today_stats(self, db: AsyncSession, *, tenant_id: uuid.UUID) -> dict[str, Any]:
        return await get_today_execution_stats(db, tenant_id=tenant_id)

    async def get_recent(self, db: AsyncSession, *, tenant_id: uuid.UUID, limit: int = 10) -> list[dict[str, Any]]:
        return await get_recent_executions(db, tenant_id=tenant_id, limit=limit)

    async def get_summary(self, db: AsyncSession, *, tenant_id: uuid.UUID, days: int = 7) -> dict[str, Any]:
        return await get_api_execution_summary(db, tenant_id=tenant_id, days=days)


api_execution_provider = ApiExecutionProviderImpl()

__all__ = [
    "ExecutionProvider",
    "api_execution_provider",
    "get_today_execution_stats",
    "get_recent_executions",
    "get_api_execution_summary",
    "prepare_plan_execution",
    "schedule_plan_execution",
    "create_defect_from_api_failure",
]
