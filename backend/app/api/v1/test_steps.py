"""
测试步骤管理 API

支持多态步骤类型：HTTP / MQTT / WAIT / SCRIPT / UI_ACTION
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_async_session
from app.models.test_step import TestStep
from app.schemas.test_step import StepCreate, StepRead, StepUpdate

router = APIRouter()


@router.get("", response_model=list[StepRead])
@router.get("/", response_model=list[StepRead], include_in_schema=False)
async def list_steps(
    scenario_id: UUID | None = None,
    db: AsyncSession = Depends(get_async_session),
):
    """获取步骤列表"""
    query = select(TestStep)
    if scenario_id:
        query = query.where(TestStep.scenario_id == scenario_id)
    query = query.order_by(TestStep.order_index.asc())
    result = await db.execute(query)
    return result.scalars().all()


@router.get("/{step_id}", response_model=StepRead)
async def get_step(
    step_id: UUID,
    db: AsyncSession = Depends(get_async_session),
):
    """获取步骤详情"""
    result = await db.execute(select(TestStep).where(TestStep.id == step_id))
    step = result.scalar_one_or_none()
    if not step:
        raise HTTPException(status_code=404, detail="测试步骤不存在")
    return step


@router.post("", response_model=StepRead, status_code=201)
@router.post("/", response_model=StepRead, status_code=201, include_in_schema=False)
async def create_step(
    data: StepCreate,
    db: AsyncSession = Depends(get_async_session),
):
    """创建测试步骤"""
    step = TestStep(**data.model_dump())
    db.add(step)
    await db.flush()
    return step


@router.put("/{step_id}", response_model=StepRead)
async def update_step(
    step_id: UUID,
    data: StepUpdate,
    db: AsyncSession = Depends(get_async_session),
):
    """更新测试步骤"""
    result = await db.execute(select(TestStep).where(TestStep.id == step_id))
    step = result.scalar_one_or_none()
    if not step:
        raise HTTPException(status_code=404, detail="测试步骤不存在")

    for key, value in data.model_dump(exclude_unset=True).items():
        setattr(step, key, value)
    await db.flush()
    return step


@router.delete("/{step_id}")
async def delete_step(
    step_id: UUID,
    db: AsyncSession = Depends(get_async_session),
):
    """删除测试步骤"""
    result = await db.execute(select(TestStep).where(TestStep.id == step_id))
    step = result.scalar_one_or_none()
    if not step:
        raise HTTPException(status_code=404, detail="测试步骤不存在")

    await db.delete(step)
    await db.flush()
    return {"message": "删除成功"}


from pydantic import BaseModel

class StepReorderRequest(BaseModel):
    scenario_id: UUID
    step_ids: list[UUID]

@router.post("/reorder")
async def reorder_steps(
    request: StepReorderRequest,
    db: AsyncSession = Depends(get_async_session),
):
    """重排步骤顺序"""
    for idx, step_id in enumerate(request.step_ids):
        result = await db.execute(select(TestStep).where(TestStep.id == step_id))
        step = result.scalar_one_or_none()
        if step:
            step.order_index = idx
    await db.flush()
    return {"message": "排序更新成功"}
