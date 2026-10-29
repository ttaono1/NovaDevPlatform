"""
测试计划管理 API
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_async_session
from app.api.deps import get_current_active_user
from app.models.user import User
from app.models.test_plan import TestPlan
from app.models.plan_item import PlanItem
from app.models.test_scenario import TestScenario
from app.models.api_asset import ApiAsset
from app.models.environment import Environment
from app.schemas.test_plan import TestPlanCreate, TestPlanRead, TestPlanUpdate, PlanItemCreate, PlanItemRead

router = APIRouter()

# 场景/计划只允许 baseline/test 两个空间(dev 仅存在于接口资产侧)
_ALLOWED_SPACES = {"baseline", "test"}


def _check_space(space: str) -> None:
    """校验 space 合法,非法值直接 400"""
    if space not in _ALLOWED_SPACES:
        raise HTTPException(status_code=400, detail="space 只能是 baseline 或 test")


async def _is_perf_test_item(db: AsyncSession, item_type: str, item_id: UUID) -> bool:
    """判断一个计划项是不是压测场景。以场景自己的 is_perf_test 为准(不是 TestPlan.plan_type),
    单接口用例(item_type='single_api')恒为非压测。"""
    if item_type != "scenario":
        return False
    scenario = await db.get(TestScenario, item_id)
    return bool(scenario and scenario.is_perf_test)


async def _assert_plan_mode_consistent(db: AsyncSession, plan_id: UUID, new_item_type: str, new_item_id: UUID) -> None:
    """
    压测场景不能和其他任何项(普通/数据驱动场景、单接口用例)混在同一个计划里——
    计划里只要有一个场景是压测,这个计划的"模式"就该是纯压测,否则报表/统计口径
    (成功用例数 vs 压测请求数)说不清是哪一种。新加一项时校验它和计划里已有项是否兼容。
    """
    new_is_perf = await _is_perf_test_item(db, new_item_type, new_item_id)

    existing_items = (await db.execute(select(PlanItem).where(PlanItem.plan_id == plan_id))).scalars().all()
    existing_has_perf = False
    existing_has_non_perf = False
    for item in existing_items:
        if await _is_perf_test_item(db, item.item_type, item.item_id):
            existing_has_perf = True
        else:
            existing_has_non_perf = True

    if new_is_perf and existing_has_non_perf:
        raise HTTPException(
            status_code=400,
            detail="这个计划里已经有非压测的场景/单接口用例了,不能再加压测场景——压测场景必须单独放在一个计划里",
        )
    if not new_is_perf and existing_has_perf:
        raise HTTPException(
            status_code=400,
            detail="这个计划里已经有压测场景了,不能再加其他普通/数据驱动场景或单接口用例",
        )


@router.get("", response_model=list[TestPlanRead])
async def list_plans(
    project_id: UUID | None = None,
    status: str | None = None,
    space: str | None = Query(None, description="空间过滤: baseline/test"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """获取测试计划列表"""
    query = select(TestPlan)
    if project_id:
        query = query.where(TestPlan.project_id == project_id)
    if status:
        query = query.where(TestPlan.status == status)
    if space:
        query = query.where(TestPlan.space == space)
    query = query.order_by(TestPlan.updated_at.desc()).offset(skip).limit(limit)
    result = await db.execute(query)
    plans = result.scalars().all()
    # 批量查询环境名,填充 environment_name(未配置执行环境的计划保持 None)
    env_ids = [p.environment_id for p in plans if p.environment_id]
    env_map = {}
    if env_ids:
        env_result = await db.execute(select(Environment).where(Environment.id.in_(env_ids)))
        env_map = {e.id: e.name for e in env_result.scalars().all()}

    reads = []
    for p in plans:
        read = TestPlanRead.model_validate(p)
        if p.environment_id and p.environment_id in env_map:
            read.environment_name = env_map[p.environment_id]
        reads.append(read)
    return reads


@router.get("/{plan_id}", response_model=TestPlanRead)
async def get_plan(
    plan_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """获取测试计划详情"""
    stmt = select(TestPlan).where(TestPlan.id == plan_id).options(selectinload(TestPlan.items))
    result = await db.execute(stmt)
    plan = result.scalar_one_or_none()
    if not plan:
        raise HTTPException(status_code=404, detail="测试计划不存在")
    read = TestPlanRead.model_validate(plan)
    if plan.environment_id:
        env = await db.get(Environment, plan.environment_id)
        if env:
            read.environment_name = env.name
    return read


@router.post("", response_model=TestPlanRead, status_code=201)
async def create_plan(
    data: TestPlanCreate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """创建测试计划"""
    _check_space(data.space)
    plan_data = data.model_dump(exclude_unset=True)
    # 移除 items，因为 TestPlan 模型不能直接接受 dict 列表，必须先转换为 PlanItem 对象
    items_data = plan_data.pop("items", [])
    
    plan = TestPlan(**plan_data)
    plan.created_by_id = current_user.id
    plan.updated_by_id = current_user.id
    db.add(plan)
    await db.commit()
    await db.refresh(plan, ["items", "created_by", "updated_by"])
    return plan


@router.put("/{plan_id}", response_model=TestPlanRead)
async def update_plan(
    plan_id: UUID,
    data: TestPlanUpdate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """更新测试计划"""
    stmt = select(TestPlan).where(TestPlan.id == plan_id).options(selectinload(TestPlan.items))
    result = await db.execute(stmt)
    plan = result.scalar_one_or_none()
    if not plan:
        raise HTTPException(status_code=404, detail="测试计划不存在")

    updates = data.model_dump(exclude_unset=True)
    # 切换空间前先看现有计划项的归属空间: 只要有一项属于别的空间,就不允许切
    if "space" in updates:
        new_space = updates["space"]
        _check_space(new_space)
        if new_space != plan.space:
            scenario_item_ids = select(PlanItem.item_id).where(
                PlanItem.plan_id == plan_id, PlanItem.item_type == "scenario"
            )
            asset_item_ids = select(PlanItem.item_id).where(
                PlanItem.plan_id == plan_id, PlanItem.item_type == "single_api"
            )
            scenario_spaces = (
                await db.execute(
                    select(TestScenario.space).where(TestScenario.id.in_(scenario_item_ids))
                )
            ).scalars().all()
            asset_spaces = (
                await db.execute(
                    select(ApiAsset.space).where(ApiAsset.id.in_(asset_item_ids))
                )
            ).scalars().all()
            if any(s != new_space for s in [*scenario_spaces, *asset_spaces]):
                raise HTTPException(
                    status_code=400,
                    detail="当前空间下存在其它空间的数据,不能切换",
                )

    for key, value in updates.items():
        if key == "items": # 不允许直接通过该接口更新 items，应使用专门的计划项接口
            continue
        setattr(plan, key, value)
    plan.updated_by_id = current_user.id
    await db.commit()
    await db.refresh(plan, ["items", "created_by", "updated_by"])
    return plan

    current_user: User = Depends(get_current_active_user),

@router.delete("/{plan_id}")
async def delete_plan(
    plan_id: UUID,
    db: AsyncSession = Depends(get_async_session),
):
    """删除测试计划"""
    result = await db.execute(select(TestPlan).where(TestPlan.id == plan_id))
    plan = result.scalar_one_or_none()
    if not plan:
        raise HTTPException(status_code=404, detail="测试计划不存在")

    await db.delete(plan)
    await db.flush()
    return {"message": "删除成功"}


# ==================== 计划项编排 ====================

@router.get("/{plan_id}/items", response_model=list[PlanItemRead])
async def list_plan_items(
    plan_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """获取计划项列表"""
    query = select(PlanItem).where(PlanItem.plan_id == plan_id).order_by(PlanItem.order_index)
    result = await db.execute(query)
    return result.scalars().all()


@router.post("/{plan_id}/items", response_model=PlanItemRead, status_code=201)
async def create_plan_item(
    plan_id: UUID,
    data: PlanItemCreate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """添加单个计划项"""
    # 验证计划是否存在
    plan_result = await db.execute(select(TestPlan).where(TestPlan.id == plan_id))
    plan = plan_result.scalar_one_or_none()
    if not plan:
        raise HTTPException(status_code=404, detail="测试计划不存在")

    # 计划只能使用自己空间的数据: 单接口项看 ApiAsset.space, 场景项看 TestScenario.space
    if data.item_type == "single_api":
        asset = await db.get(ApiAsset, data.item_id)
        if not asset:
            raise HTTPException(status_code=404, detail="接口资产不存在")
        if asset.space != plan.space:
            raise HTTPException(
                status_code=400,
                detail=f"接口资产属于 {asset.space} 空间,不能加入 {plan.space} 空间的计划",
            )
    elif data.item_type == "scenario":
        scenario = await db.get(TestScenario, data.item_id)
        if not scenario:
            raise HTTPException(status_code=404, detail="测试场景不存在")
        if scenario.space != plan.space:
            raise HTTPException(
                status_code=400,
                detail=f"测试场景属于 {scenario.space} 空间,不能加入 {plan.space} 空间的计划",
            )

    await _assert_plan_mode_consistent(db, plan_id, data.item_type, data.item_id)

    item = PlanItem(plan_id=plan_id, **data.model_dump())
    db.add(item)
    await db.flush()
    return item


@router.delete("/{plan_id}/items/{item_id}")
async def delete_plan_item(
    plan_id: UUID,
    item_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """删除计划项"""
    result = await db.execute(
        select(PlanItem).where(PlanItem.plan_id == plan_id, PlanItem.id == item_id)
    )
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="计划项不存在")

    await db.delete(item)
    await db.flush()
    return {"message": "删除成功"}


from pydantic import BaseModel

class ReorderRequest(BaseModel):
    item_ids: list[UUID]

@router.post("/{plan_id}/items/reorder")
async def reorder_plan_items(
    plan_id: UUID,
    request: ReorderRequest,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """重新排序计划项"""
    result = await db.execute(select(PlanItem).where(PlanItem.plan_id == plan_id))
    items = result.scalars().all()
    
    item_map = {item.id: item for item in items}
    
    for index, item_id in enumerate(request.item_ids, start=1):
        if item_id in item_map:
            item_map[item_id].order_index = index

    await db.flush()
    return {"message": "排序已保存"}

