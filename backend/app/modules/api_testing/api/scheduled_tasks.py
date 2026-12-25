"""
定时任务 API

提供 ScheduledTask 的 CRUD + 启用/禁用 + 手动触发
"""

import uuid
import logging
from typing import Any

logger = logging.getLogger(__name__)

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.models.scheduled_task import ScheduledTask
from app.models.test_plan import TestPlan
from app.models.user import User
from app.schemas.scheduled_task import (
    ScheduledTaskCreate,
    ScheduledTaskRead,
    ScheduledTaskUpdate,
)
from app.services.api_test.space import require_space_write
from app.services.api_test.env_space import load_env, check_env_binding

router = APIRouter()


# ============== CRUD ==============

@router.get("", response_model=list[ScheduledTaskRead])
async def list_scheduled_tasks(
    plan_id: uuid.UUID | None = None,
    is_active: bool | None = None,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """获取定时任务列表"""
    query = select(ScheduledTask).where(ScheduledTask.is_deleted == False)

    if plan_id:
        query = query.where(ScheduledTask.plan_id == plan_id)
    if is_active is not None:
        query = query.where(ScheduledTask.is_active == is_active)

    query = query.order_by(ScheduledTask.created_at.desc())
    result = await db.execute(query)
    tasks = result.scalars().all()

    # 手动填充 plan_name 和 environment_name
    read_list = []
    
    # 获取相关的环境信息
    env_ids = [task.environment_id for task in tasks if task.environment_id]
    env_map = {}
    if env_ids:
        from app.models.environment import Environment
        env_query = select(Environment).where(Environment.id.in_(env_ids))
        env_result = await db.execute(env_query)
        envs = env_result.scalars().all()
        env_map = {env.id: env.name for env in envs}

    for task in tasks:
        data = ScheduledTaskRead.model_validate(task)
        if task.plan:
            data.plan_name = task.plan.name
            data.plan_space = task.plan.space
        if task.environment_id and task.environment_id in env_map:
            data.environment_name = env_map[task.environment_id]
        read_list.append(data)

    return read_list


@router.get("/{task_id}", response_model=ScheduledTaskRead)
async def get_scheduled_task(
    task_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """获取定时任务详情"""
    task = await db.get(ScheduledTask, task_id)
    if not task or task.is_deleted:
        raise HTTPException(status_code=404, detail="定时任务不存在")

    data = ScheduledTaskRead.model_validate(task)
    if task.plan:
        data.plan_name = task.plan.name
        data.plan_space = task.plan.space
    
    if task.environment_id:
        from app.models.environment import Environment
        env = await db.get(Environment, task.environment_id)
        if env:
            data.environment_name = env.name

    return data


@router.post("", response_model=ScheduledTaskRead)
async def create_scheduled_task(
    task_in: ScheduledTaskCreate,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """创建定时任务"""
    # 验证计划存在及写权限(UI 自动化计划豁免空间写校验)
    plan = await db.get(TestPlan, task_in.plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="测试计划不存在")
    if plan.plan_type != "ui":
        require_space_write(user, plan.space, plan.owner_id, allow_test_on_baseline=True)

    if task_in.environment_id:
        env = await load_env(db, task_in.environment_id)
        if not env:
            raise HTTPException(status_code=404, detail="执行环境不存在")
        check_env_binding(env, plan.space, plan.owner_id)

    task = ScheduledTask(
        **task_in.model_dump(),
        created_by_id=user.id,
    )
    db.add(task)
    await db.commit()
    await db.refresh(task)

    data = ScheduledTaskRead.model_validate(task)
    data.plan_name = plan.name
    data.plan_space = plan.space

    # 同步到调度器
    from app.services.scheduler import scheduler_service
    if task.is_active:
        scheduler_service.add_job(task)

    return data


@router.put("/{task_id}", response_model=ScheduledTaskRead)
async def update_scheduled_task(
    task_id: uuid.UUID,
    task_in: ScheduledTaskUpdate,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """更新定时任务"""
    task = await db.get(ScheduledTask, task_id)
    if not task or task.is_deleted:
        raise HTTPException(status_code=404, detail="定时任务不存在")

    plan = await db.get(TestPlan, task.plan_id)
    if plan and plan.plan_type != "ui":
        require_space_write(user, plan.space, plan.owner_id, allow_test_on_baseline=True)

    update_data = task_in.model_dump(exclude_unset=True)
    effective_plan = plan
    if "plan_id" in update_data and update_data["plan_id"] and update_data["plan_id"] != task.plan_id:
        new_plan = await db.get(TestPlan, update_data["plan_id"])
        if not new_plan:
            raise HTTPException(status_code=404, detail="测试计划不存在")
        if new_plan.plan_type != "ui":
            require_space_write(user, new_plan.space, new_plan.owner_id, allow_test_on_baseline=True)
        effective_plan = new_plan

    effective_env_id = update_data.get("environment_id", task.environment_id)
    if effective_env_id and effective_plan:
        env = await load_env(db, effective_env_id)
        if not env:
            raise HTTPException(status_code=404, detail="执行环境不存在")
        check_env_binding(env, effective_plan.space, effective_plan.owner_id)

    for field, value in update_data.items():
        setattr(task, field, value)
    task.updated_by_id = user.id

    db.add(task)
    await db.commit()
    await db.refresh(task)

    data = ScheduledTaskRead.model_validate(task)
    if task.plan:
        data.plan_name = task.plan.name
        data.plan_space = task.plan.space

    # 同步到调度器
    from app.services.scheduler import scheduler_service
    if task.is_deleted or not task.is_active:
        scheduler_service.remove_job(str(task.id))
    else:
        scheduler_service.add_job(task)

    return data


@router.delete("/{task_id}")
async def delete_scheduled_task(
    task_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """删除定时任务 (软删除)"""
    task = await db.get(ScheduledTask, task_id)
    if not task or task.is_deleted:
        raise HTTPException(status_code=404, detail="定时任务不存在")

    plan = await db.get(TestPlan, task.plan_id)
    if plan and plan.plan_type != "ui":
        require_space_write(user, plan.space, plan.owner_id, allow_test_on_baseline=True)

    task.is_deleted = True
    db.add(task)
    await db.commit()

    # 同步到调度器
    from app.services.scheduler import scheduler_service
    scheduler_service.remove_job(str(task.id))

    return {"message": "定时任务已删除"}


# ============== 操作接口 ==============

@router.post("/{task_id}/toggle")
async def toggle_scheduled_task(
    task_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """启用/禁用定时任务"""
    task = await db.get(ScheduledTask, task_id)
    if not task or task.is_deleted:
        raise HTTPException(status_code=404, detail="定时任务不存在")

    plan = await db.get(TestPlan, task.plan_id)
    if plan and plan.plan_type != "ui":
        require_space_write(user, plan.space, plan.owner_id, allow_test_on_baseline=True)

    task.is_active = not task.is_active
    db.add(task)
    await db.commit()

    # 同步到调度器
    from app.services.scheduler import scheduler_service
    if task.is_active:
        scheduler_service.add_job(task)
    else:
        scheduler_service.remove_job(str(task.id))

    return {
        "message": "已启用" if task.is_active else "已禁用",
        "is_active": task.is_active,
    }


@router.post("/{task_id}/trigger")
async def trigger_scheduled_task(
    task_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """手动触发定时任务 (立即执行一次)"""
    task = await db.get(ScheduledTask, task_id)
    if not task or task.is_deleted:
        raise HTTPException(status_code=404, detail="定时任务不存在")

    plan = await db.get(TestPlan, task.plan_id)
    if plan and plan.plan_type != "ui":
        require_space_write(user, plan.space, plan.owner_id, allow_test_on_baseline=True)

    # 导入执行函数
    from app.modules.api_testing.api.execution import run_plan_async, _resolve_execution_space
    from app.models.test_execution import TestExecution, ExecutionStatus
    from datetime import datetime, timezone

    # 创建执行记录
    from app.modules.api_testing.api.execution import determine_test_mode
    test_mode = await determine_test_mode(db, plan_id=task.plan_id)
    execution = TestExecution(
        plan_id=task.plan_id,
        environment_id=task.environment_id,
        trigger_by=user.username if user else "scheduler",
        trigger_source="manual",
        test_mode=test_mode,
        status=ExecutionStatus.PENDING,
        started_at=datetime.now(timezone.utc),
        environment_snapshot={},
        space=await _resolve_execution_space(db, None, task.plan_id),
    )
    db.add(execution)
    
    # 更新任务最后执行信息
    task.last_run_at = datetime.now(timezone.utc)
    if task.environment_id:
        from app.models.environment import Environment
        # 使用 select 确保查询成功
        env_result = await db.execute(select(Environment).where(Environment.id == task.environment_id))
        env = env_result.scalar_one_or_none()
        if env:
            task.last_run_env_name = env.name
            logger.info(f"✅ Recorded last_run_env_name: {env.name} for task {task.name}")
        else:
            logger.warning(f"⚠️ Environment {task.environment_id} not found for task {task.name}")
    else:
        task.last_run_env_name = None
    
    db.add(task)
    await db.commit()
    await db.refresh(execution)

    # 更新任务的最后执行时间
    task.last_run_at = datetime.now(timezone.utc)
    db.add(task)
    await db.commit()

    # 后台执行计划
    background_tasks.add_task(
        run_plan_async,
        plan_id=str(task.plan_id),
        execution_id=str(execution.id),
        variables={},
        environment_id=str(task.environment_id) if task.environment_id else None
    )

    return {
        "message": "已触发执行",
        "execution_id": str(execution.id),
    }
