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
from app.models.test_scenario import TestScenario
from app.models.api_asset import ApiAsset
from app.schemas.test_step import StepCreate, StepRead, StepUpdate

router = APIRouter()


async def _ensure_step_asset_space(db: AsyncSession, scenario_id: UUID, asset_id: UUID) -> None:
    """步骤绑定的接口资产必须与所属场景同空间: 场景 space 决定它能绑哪些资产"""
    scenario = await db.get(TestScenario, scenario_id)
    if not scenario:
        raise HTTPException(status_code=404, detail="测试场景不存在")
    asset = await db.get(ApiAsset, asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="接口资产不存在")
    if asset.space != scenario.space:
        raise HTTPException(
            status_code=400,
            detail=f"接口资产属于 {asset.space} 空间,与场景所在 {scenario.space} 空间不一致",
        )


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
    if data.asset_id:
        await _ensure_step_asset_space(db, data.scenario_id, data.asset_id)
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

    updates = data.model_dump(exclude_unset=True)
    # 只在这次请求显式绑定了资产时校验空间(不因历史遗留的不一致数据卡住无关字段的更新)
    if updates.get("asset_id") is not None:
        await _ensure_step_asset_space(db, step.scenario_id, updates["asset_id"])
    for key, value in updates.items():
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
