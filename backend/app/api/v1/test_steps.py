"""
测试步骤管理 API

支持多态步骤类型：HTTP / MQTT / WAIT / SCRIPT / UI_ACTION
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.models.test_step import TestStep
from app.models.test_scenario import TestScenario
from app.models.api_asset import ApiAsset
from app.models.user import User
from app.schemas.test_step import StepCreate, StepRead, StepUpdate
from app.services.api_test.space import require_space_write

router = APIRouter()


async def _ensure_step_asset_space(db: AsyncSession, scenario_id: UUID, asset_id: UUID) -> TestScenario:
    """步骤绑定的接口资产必须与所属场景同空间(dev 空间下必须同归属人): 场景 space 决定它能绑哪些资产"""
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
    if scenario.space == "dev" and asset.owner_id != scenario.owner_id:
        raise HTTPException(
            status_code=400,
            detail="开发空间场景只能引用归属人本人的接口资产",
        )
    return scenario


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
    current_user: User = Depends(get_current_active_user),
):
    """创建测试步骤"""
    scenario = await db.get(TestScenario, data.scenario_id)
    if not scenario:
        raise HTTPException(status_code=404, detail="测试场景不存在")
    if scenario.category != "ui":
        require_space_write(current_user, scenario.space, scenario.owner_id, allow_test_on_baseline=True)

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
    current_user: User = Depends(get_current_active_user),
):
    """更新测试步骤"""
    result = await db.execute(select(TestStep).where(TestStep.id == step_id))
    step = result.scalar_one_or_none()
    if not step:
        raise HTTPException(status_code=404, detail="测试步骤不存在")

    scenario = await db.get(TestScenario, step.scenario_id)
    if scenario and scenario.category != "ui":
        require_space_write(current_user, scenario.space, scenario.owner_id, allow_test_on_baseline=True)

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
    current_user: User = Depends(get_current_active_user),
):
    """删除测试步骤"""
    result = await db.execute(select(TestStep).where(TestStep.id == step_id))
    step = result.scalar_one_or_none()
    if not step:
        raise HTTPException(status_code=404, detail="测试步骤不存在")

    scenario = await db.get(TestScenario, step.scenario_id)
    if scenario and scenario.category != "ui":
        require_space_write(current_user, scenario.space, scenario.owner_id, allow_test_on_baseline=True)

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
    current_user: User = Depends(get_current_active_user),
):
    """重排步骤顺序"""
    scenario = await db.get(TestScenario, request.scenario_id)
    if scenario and scenario.category != "ui":
        require_space_write(current_user, scenario.space, scenario.owner_id, allow_test_on_baseline=True)

    for idx, step_id in enumerate(request.step_ids):
        result = await db.execute(
            select(TestStep).where(TestStep.id == step_id, TestStep.scenario_id == request.scenario_id)
        )
        step = result.scalar_one_or_none()
        if step:
            step.order_index = idx
    await db.flush()
    return {"message": "排序更新成功"}
