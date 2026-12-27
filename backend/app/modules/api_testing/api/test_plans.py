"""
测试计划管理 API
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, or_, delete as sql_delete
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_async_session
from app.api.deps import get_current_active_user, get_user_role
from app.models.user import User
from app.models.test_plan import TestPlan
from app.models.plan_item import PlanItem
from app.models.test_scenario import TestScenario
from app.models.test_step import TestStep
from app.models.api_asset import ApiAsset
from app.models.environment import Environment
from app.schemas.test_plan import (
    TestPlanCreate,
    TestPlanRead,
    TestPlanUpdate,
    PlanItemCreate,
    PlanItemRead,
    TestPlanCopyRequest,
    TestPlanMergeResponse,
)
from app.services.api_test.space import (
    require_space_write,
    can_write_space,
    get_or_create_default_folder,
)
from app.services.api_test.env_space import (
    load_env,
    check_env_binding,
    load_owner_names,
)

router = APIRouter()

_ALLOWED_SPACES = {"baseline", "dev", "test"}


def _check_space(space: str) -> None:
    """校验 space 合法,非法值直接 400"""
    if space not in _ALLOWED_SPACES:
        raise HTTPException(status_code=400, detail="space 只能是 baseline、dev 或 test")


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
    space: str | None = Query(None, description="空间过滤: baseline/dev/test"),
    owner: str | None = Query(None, description="dev 空间归属过滤: my=我的 / others=他人"),
    skip: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=500),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """获取测试计划列表"""
    from app.modules.projects.facade import apply_project_scope_filter, get_visible_project_ids

    visible_pids = await get_visible_project_ids(db, current_user, module="api_testing", action="read")
    query = select(TestPlan).where(TestPlan.tenant_id == current_user.tenant_id, TestPlan.is_deleted == False)  # noqa: E712
    query = apply_project_scope_filter(query, TestPlan.project_id, visible_pids)
    if project_id:
        if visible_pids is not None and project_id not in visible_pids:
            return []
        query = query.where(TestPlan.project_id == project_id)
    if status:
        query = query.where(TestPlan.status == status)
    if space:
        _check_space(space)
        query = query.where(TestPlan.space == space)
        if space == "dev" and owner == "my":
            query = query.where(TestPlan.owner_id == current_user.id)
        elif space == "dev" and owner == "others":
            query = query.where(or_(TestPlan.owner_id != current_user.id, TestPlan.owner_id.is_(None)))
    query = query.order_by(TestPlan.updated_at.desc()).offset(skip).limit(limit)
    result = await db.execute(query)
    plans = result.scalars().all()
    # 批量查询环境名,填充 environment_name(未配置执行环境的计划保持 None)
    env_ids = [p.environment_id for p in plans if p.environment_id]
    env_map = {}
    if env_ids:
        env_result = await db.execute(select(Environment).where(Environment.id.in_(env_ids)))
        env_map = {e.id: e.name for e in env_result.scalars().all()}

    owner_names = await load_owner_names(db, [p.owner_id for p in plans])

    reads = []
    for p in plans:
        can_edit = True if p.plan_type == "ui" else can_write_space(current_user, p.space, p.owner_id, allow_test_on_baseline=True)
        read = TestPlanRead.model_validate(p)
        read.owner_name = owner_names.get(p.owner_id)
        read.can_edit = can_edit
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
    from app.modules.projects.facade import assert_project_access

    stmt = (
        select(TestPlan)
        .where(
            TestPlan.id == plan_id,
            TestPlan.tenant_id == current_user.tenant_id,
            TestPlan.is_deleted == False,  # noqa: E712
        )
        .options(selectinload(TestPlan.items))
    )
    result = await db.execute(stmt)
    plan = result.scalar_one_or_none()
    if not plan:
        raise HTTPException(status_code=404, detail="测试计划不存在")
    try:
        await assert_project_access(db, current_user, plan.project_id, module="api_testing", action="read")
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    read = TestPlanRead.model_validate(plan)
    owner_names = await load_owner_names(db, [plan.owner_id])
    read.owner_name = owner_names.get(plan.owner_id)
    read.can_edit = True if plan.plan_type == "ui" else can_write_space(current_user, plan.space, plan.owner_id, allow_test_on_baseline=True)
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
    if data.plan_type != "ui":
        require_space_write(current_user, data.space, owner_id=current_user.id, allow_test_on_baseline=True)

    owner_id = current_user.id if (data.space == "dev" and data.plan_type != "ui") else None

    if data.environment_id:
        env = await load_env(db, data.environment_id)
        if not env:
            raise HTTPException(status_code=404, detail="执行环境不存在")
        if data.plan_type != "ui":
            check_env_binding(env, data.space, owner_id)

    plan_data = data.model_dump(exclude_unset=True)
    items_data = plan_data.pop("items", [])

    plan = TestPlan(**plan_data)
    plan.owner_id = owner_id
    plan.created_by_id = current_user.id
    plan.updated_by_id = current_user.id
    db.add(plan)
    await db.flush()

    if items_data:
        for idx, item in enumerate(items_data):
            if item.get("item_type") == "single_api":
                asset = await db.get(ApiAsset, item["item_id"])
                if not asset:
                    raise HTTPException(status_code=404, detail="接口资产不存在")
                if asset.space != plan.space:
                    raise HTTPException(status_code=400, detail=f"接口资产属于 {asset.space} 空间,不能加入 {plan.space} 空间的计划")
                if plan.space == "dev" and asset.owner_id != plan.owner_id:
                    raise HTTPException(status_code=400, detail="开发空间计划只能引用归属人本人的接口资产")
            elif item.get("item_type") == "scenario":
                scenario = await db.get(TestScenario, item["item_id"])
                if not scenario:
                    raise HTTPException(status_code=404, detail="测试场景不存在")
                if scenario.space != plan.space:
                    raise HTTPException(status_code=400, detail=f"测试场景属于 {scenario.space} 空间,不能加入 {plan.space} 空间的计划")
                if plan.space == "dev" and scenario.owner_id != plan.owner_id:
                    raise HTTPException(status_code=400, detail="开发空间计划只能引用归属人本人的场景")
            item_clean = {k: v for k, v in item.items() if k != "order_index"}
            pi = PlanItem(plan_id=plan.id, **item_clean, order_index=idx)
            db.add(pi)
        await db.flush()

    await db.commit()
    await db.refresh(plan, ["items", "created_by", "updated_by"])
    read = TestPlanRead.model_validate(plan)
    read.owner_name = current_user.username if plan.owner_id else None
    read.can_edit = True
    return read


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

    if plan.plan_type != "ui":
        require_space_write(current_user, plan.space, plan.owner_id, allow_test_on_baseline=True)

    updates = data.model_dump(exclude_unset=True)

    # 禁止通过 PUT 原地修改 space 或 owner_id
    if "space" in updates and updates["space"] != plan.space:
        raise HTTPException(status_code=400, detail="禁止直接修改空间，请使用跨空间复制或合入功能")
    updates.pop("space", None)
    updates.pop("owner_id", None)

    if updates.get("environment_id"):
        env = await load_env(db, updates["environment_id"])
        if not env:
            raise HTTPException(status_code=404, detail="执行环境不存在")
        if plan.plan_type != "ui":
            check_env_binding(env, plan.space, plan.owner_id)

    for key, value in updates.items():
        if key == "items":
            continue
        setattr(plan, key, value)
    plan.updated_by_id = current_user.id
    await db.commit()
    await db.refresh(plan, ["items", "created_by", "updated_by"])
    owner_names = await load_owner_names(db, [plan.owner_id])
    read = TestPlanRead.model_validate(plan)
    read.owner_name = owner_names.get(plan.owner_id)
    read.can_edit = True
    return read


@router.delete("/{plan_id}")
async def delete_plan(
    plan_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """删除测试计划"""
    result = await db.execute(select(TestPlan).where(TestPlan.id == plan_id))
    plan = result.scalar_one_or_none()
    if not plan:
        raise HTTPException(status_code=404, detail="测试计划不存在")

    if plan.plan_type != "ui":
        require_space_write(current_user, plan.space, plan.owner_id, allow_test_on_baseline=True)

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
    # 验证计划是否存在及写权限
    plan_result = await db.execute(select(TestPlan).where(TestPlan.id == plan_id))
    plan = plan_result.scalar_one_or_none()
    if not plan:
        raise HTTPException(status_code=404, detail="测试计划不存在")
    if plan.plan_type != "ui":
        require_space_write(current_user, plan.space, plan.owner_id, allow_test_on_baseline=True)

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
        if plan.space == "dev" and asset.owner_id != plan.owner_id:
            raise HTTPException(
                status_code=400,
                detail="开发空间计划只能引用归属人本人的接口资产",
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
        if plan.space == "dev" and scenario.owner_id != plan.owner_id:
            raise HTTPException(
                status_code=400,
                detail="开发空间计划只能引用归属人本人的场景",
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
    plan = await db.get(TestPlan, plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="测试计划不存在")
    if plan.plan_type != "ui":
        require_space_write(current_user, plan.space, plan.owner_id, allow_test_on_baseline=True)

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
    plan = await db.get(TestPlan, plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="测试计划不存在")
    if plan.plan_type != "ui":
        require_space_write(current_user, plan.space, plan.owner_id, allow_test_on_baseline=True)

    result = await db.execute(select(PlanItem).where(PlanItem.plan_id == plan_id))
    items = result.scalars().all()
    
    item_map = {item.id: item for item in items}
    
    for index, item_id in enumerate(request.item_ids, start=1):
        if item_id in item_map:
            item_map[item_id].order_index = index

    await db.flush()
    return {"message": "排序已保存"}


@router.post("/{plan_id}/copy", response_model=TestPlanRead, status_code=201)
async def copy_plan(
    plan_id: UUID,
    payload: TestPlanCopyRequest | None = None,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """测试计划跨空间复制"""
    result = await db.execute(
        select(TestPlan).options(selectinload(TestPlan.items)).where(TestPlan.id == plan_id)
    )
    source = result.scalar_one_or_none()
    if not source:
        raise HTTPException(status_code=404, detail="测试计划不存在")

    target_space = payload.target_space if payload else source.space
    _check_space(target_space)

    src_space = source.space or "baseline"
    target_name = (payload.name if payload and payload.name else f"{source.name} (副本)").strip()

    if src_space == "dev" and target_space == "test":
        raise HTTPException(status_code=400, detail="不支持从开发空间复制计划到测试空间")
    if src_space == "dev" and target_space == "baseline":
        raise HTTPException(status_code=400, detail="不支持从开发空间直接复制计划到基线")
    if src_space == "baseline" and target_space == "dev":
        raise HTTPException(status_code=400, detail="不支持从基线直接复制计划到开发空间")
    if src_space == "test" and target_space == "dev":
        raise HTTPException(status_code=400, detail="不支持从测试空间复制计划到开发空间")
    if src_space == "test" and target_space == "baseline":
        raise HTTPException(status_code=400, detail="测试空间计划合入基线请使用 /merge-to-baseline 接口")

    target_owner = current_user.id if (target_space == "dev" and source.plan_type != "ui") else None
    if source.plan_type != "ui":
        require_space_write(current_user, target_space, owner_id=target_owner, allow_test_on_baseline=True)

    plan_exclude = {
        "id", "created_at", "updated_at", "created_by_id", "updated_by_id",
        "is_deleted", "deleted_at", "source_plan_id", "owner_id",
    }
    plan_fields = {c.name for c in TestPlan.__table__.columns if c.name not in plan_exclude}

    new_plan = TestPlan(**{f: getattr(source, f) for f in plan_fields})
    new_plan.name = target_name
    new_plan.space = target_space
    new_plan.owner_id = target_owner
    new_plan.source_plan_id = None
    new_plan.created_by_id = current_user.id
    new_plan.updated_by_id = current_user.id

    asset_id_map: dict[UUID, UUID] = {}
    scenario_id_map: dict[UUID, UUID] = {}

    if src_space == "dev" and target_space == "dev":
        if source.owner_id == current_user.id:
            new_plan.owner_id = current_user.id
            new_plan.environment_id = source.environment_id
            new_plan.env_overrides = source.env_overrides
        else:
            new_plan.owner_id = current_user.id
            new_plan.environment_id = None
            new_plan.env_overrides = None
            def_folder = await get_or_create_default_folder(db, current_user.id)
            for item in source.items:
                if item.item_type == "single_api" and item.item_id not in asset_id_map:
                    sa = await db.get(ApiAsset, item.item_id)
                    if sa:
                        cloned_asset = ApiAsset(
                            name=sa.name, case_name=sa.case_name, case_type=sa.case_type,
                            version=sa.version, protocol_type=sa.protocol_type, config=sa.config,
                            description=sa.description, remark=sa.remark, tags=sa.tags,
                            project_id=sa.project_id, module_id=sa.module_id, service_id=sa.service_id,
                            space="dev", folder_id=def_folder.id, owner_id=current_user.id,
                            source_asset_id=sa.id, created_by_id=current_user.id,
                        )
                        db.add(cloned_asset)
                        await db.flush()
                        asset_id_map[sa.id] = cloned_asset.id
                elif item.item_type == "scenario" and item.item_id not in scenario_id_map:
                    sc = (await db.execute(select(TestScenario).options(selectinload(TestScenario.steps)).where(TestScenario.id == item.item_id))).scalar_one_or_none()
                    if sc:
                        # 级联克隆场景所引用的资产
                        for step in sc.steps:
                            if step.asset_id and step.asset_id not in asset_id_map:
                                sa = await db.get(ApiAsset, step.asset_id)
                                if sa:
                                    ca = ApiAsset(
                                        name=sa.name, case_name=sa.case_name, case_type=sa.case_type,
                                        version=sa.version, protocol_type=sa.protocol_type, config=sa.config,
                                        description=sa.description, remark=sa.remark, tags=sa.tags,
                                        project_id=sa.project_id, module_id=sa.module_id, service_id=sa.service_id,
                                        space="dev", folder_id=def_folder.id, owner_id=current_user.id,
                                        source_asset_id=sa.id, created_by_id=current_user.id,
                                    )
                                    db.add(ca)
                                    await db.flush()
                                    asset_id_map[sa.id] = ca.id
                        # 克隆场景
                        sc_exclude = {
                            "id", "created_at", "updated_at", "created_by_id", "updated_by_id",
                            "is_deleted", "deleted_at", "source_scenario_id", "owner_id",
                        }
                        sc_fields = {c.name for c in TestScenario.__table__.columns if c.name not in sc_exclude}
                        new_sc = TestScenario(**{f: getattr(sc, f) for f in sc_fields})
                        new_sc.name = f"{sc.name} (草稿)"
                        new_sc.space = "dev"
                        new_sc.owner_id = current_user.id
                        new_sc.source_scenario_id = None
                        new_sc.environment_id = None
                        new_sc.created_by_id = current_user.id
                        new_sc.updated_by_id = current_user.id
                        db.add(new_sc)
                        await db.flush()
                        # 克隆步骤
                        for step in sc.steps:
                            s_fields = {c.name for c in TestStep.__table__.columns if c.name not in {"id", "created_at", "updated_at", "scenario_id", "is_deleted", "deleted_at"}}
                            s_dict = {f: getattr(step, f) for f in s_fields}
                            if step.asset_id and step.asset_id in asset_id_map:
                                s_dict["asset_id"] = asset_id_map[step.asset_id]
                            db.add(TestStep(**s_dict, scenario_id=new_sc.id))
                        await db.flush()
                        scenario_id_map[sc.id] = new_sc.id

    elif src_space == "baseline" and target_space == "test":
        new_plan.owner_id = None
        new_plan.environment_id = None
        new_plan.env_overrides = None
        new_plan.source_plan_id = source.id
        for item in source.items:
            if item.item_type == "single_api" and item.item_id not in asset_id_map:
                sa = await db.get(ApiAsset, item.item_id)
                if sa:
                    existing_test_asset = (await db.execute(
                        select(ApiAsset).where(
                            ApiAsset.space == "test",
                            ApiAsset.source_asset_id == sa.id,
                            ApiAsset.is_deleted == False,
                        ).limit(1)
                    )).scalar_one_or_none()
                    if existing_test_asset:
                        asset_id_map[sa.id] = existing_test_asset.id
                    else:
                        ca = ApiAsset(
                            name=sa.name, case_name=sa.case_name, case_type=sa.case_type,
                            version=sa.version, protocol_type=sa.protocol_type, config=sa.config,
                            description=sa.description, remark=sa.remark, tags=sa.tags,
                            project_id=sa.project_id, module_id=sa.module_id, service_id=sa.service_id,
                            space="test", owner_id=None, source_asset_id=sa.id, created_by_id=current_user.id,
                        )
                        db.add(ca)
                        await db.flush()
                        asset_id_map[sa.id] = ca.id
            elif item.item_type == "scenario" and item.item_id not in scenario_id_map:
                sc = (await db.execute(select(TestScenario).options(selectinload(TestScenario.steps)).where(TestScenario.id == item.item_id))).scalar_one_or_none()
                if sc:
                    existing_test_sc = (await db.execute(
                        select(TestScenario).where(
                            TestScenario.space == "test",
                            TestScenario.source_scenario_id == sc.id,
                            TestScenario.is_deleted == False,
                        ).limit(1)
                    )).scalar_one_or_none()
                    if existing_test_sc:
                        scenario_id_map[sc.id] = existing_test_sc.id
                    else:
                        for step in sc.steps:
                            if step.asset_id and step.asset_id not in asset_id_map:
                                sa = await db.get(ApiAsset, step.asset_id)
                                if sa:
                                    eta = (await db.execute(select(ApiAsset).where(ApiAsset.space == "test", ApiAsset.source_asset_id == sa.id, ApiAsset.is_deleted == False).limit(1))).scalar_one_or_none()
                                    if eta:
                                        asset_id_map[sa.id] = eta.id
                                    else:
                                        ca = ApiAsset(
                                            name=sa.name, case_name=sa.case_name, case_type=sa.case_type,
                                            version=sa.version, protocol_type=sa.protocol_type, config=sa.config,
                                            description=sa.description, remark=sa.remark, tags=sa.tags,
                                            project_id=sa.project_id, module_id=sa.module_id, service_id=sa.service_id,
                                            space="test", owner_id=None, source_asset_id=sa.id, created_by_id=current_user.id,
                                        )
                                        db.add(ca)
                                        await db.flush()
                                        asset_id_map[sa.id] = ca.id
                        sc_exclude = {"id", "created_at", "updated_at", "created_by_id", "updated_by_id", "is_deleted", "deleted_at"}
                        sc_fields = {c.name for c in TestScenario.__table__.columns if c.name not in sc_exclude}
                        new_sc = TestScenario(**{f: getattr(sc, f) for f in sc_fields})
                        new_sc.name = f"{sc.name} (测试)"
                        new_sc.space = "test"
                        new_sc.owner_id = None
                        new_sc.source_scenario_id = sc.id
                        new_sc.environment_id = None
                        new_sc.created_by_id = current_user.id
                        new_sc.updated_by_id = current_user.id
                        db.add(new_sc)
                        await db.flush()
                        for step in sc.steps:
                            s_fields = {c.name for c in TestStep.__table__.columns if c.name not in {"id", "created_at", "updated_at", "scenario_id", "is_deleted", "deleted_at"}}
                            s_dict = {f: getattr(step, f) for f in s_fields}
                            if step.asset_id and step.asset_id in asset_id_map:
                                s_dict["asset_id"] = asset_id_map[step.asset_id]
                            db.add(TestStep(**s_dict, scenario_id=new_sc.id))
                        await db.flush()
                        scenario_id_map[sc.id] = new_sc.id

    db.add(new_plan)
    await db.flush()

    for item in source.items:
        new_item_id = item.item_id
        if item.item_type == "single_api" and item.item_id in asset_id_map:
            new_item_id = asset_id_map[item.item_id]
        elif item.item_type == "scenario" and item.item_id in scenario_id_map:
            new_item_id = scenario_id_map[item.item_id]
        db.add(PlanItem(
            plan_id=new_plan.id,
            item_type=item.item_type,
            item_id=new_item_id,
            order_index=item.order_index,
            is_enabled=item.is_enabled,
            override_variables=item.override_variables,
            execution_mode=item.execution_mode,
        ))

    await db.commit()
    await db.refresh(new_plan, ["items", "created_by", "updated_by"])
    read = TestPlanRead.model_validate(new_plan)
    read.owner_name = current_user.username if new_plan.owner_id else None
    read.can_edit = True
    return read


@router.post("/{plan_id}/merge-to-baseline", response_model=TestPlanMergeResponse)
async def merge_plan_to_baseline(
    plan_id: UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """测试空间 -> 基线空间计划合入"""
    if get_user_role(current_user) != "test":
        require_space_write(current_user, "baseline")

    result = await db.execute(
        select(TestPlan).options(selectinload(TestPlan.items)).where(TestPlan.id == plan_id)
    )
    source = result.scalar_one_or_none()
    if not source:
        raise HTTPException(status_code=404, detail="测试计划不存在")
    if source.space != "test":
        raise HTTPException(status_code=400, detail="只有测试空间的计划才能合入基线")

    # 1. 前置检查所有引用的接口资产(含单接口计划项和场景步骤引用的资产)是否已合入基线,
    #    并在同一事务内去重映射 old_asset_id -> baseline_asset_id
    asset_target_id_map: dict[UUID, UUID] = {}
    scenarios_to_merge: dict[UUID, TestScenario] = {}

    async def _resolve_baseline_asset(test_asset_id: UUID) -> UUID:
        if test_asset_id in asset_target_id_map:
            return asset_target_id_map[test_asset_id]
        asset = await db.get(ApiAsset, test_asset_id)
        if not asset or not asset.source_asset_id:
            raise HTTPException(
                status_code=400,
                detail=f"接口资产「{asset.name if asset else test_asset_id}」尚未合入基线，请先合入接口资产到基线",
            )
        base_asset = await db.get(ApiAsset, asset.source_asset_id)
        if not base_asset or base_asset.is_deleted or base_asset.space != "baseline":
            raise HTTPException(
                status_code=400,
                detail=f"接口资产「{asset.name}」引用的基线资产不存在，请先合入接口资产到基线",
            )
        asset_target_id_map[test_asset_id] = base_asset.id
        return base_asset.id

    item_target_id_map: dict[UUID, UUID] = {}
    for item in source.items:
        if item.item_type == "single_api":
            item_target_id_map[item.item_id] = await _resolve_baseline_asset(item.item_id)
        elif item.item_type == "scenario":
            if item.item_id not in scenarios_to_merge:
                sc = (await db.execute(
                    select(TestScenario)
                    .options(selectinload(TestScenario.steps))
                    .where(TestScenario.id == item.item_id)
                )).scalar_one_or_none()
                if not sc:
                    raise HTTPException(status_code=404, detail=f"计划项中的测试场景不存在: {item.item_id}")
                for step in sc.steps:
                    if step.asset_id:
                        await _resolve_baseline_asset(step.asset_id)
                scenarios_to_merge[item.item_id] = sc

    # 2. 级联将计划引用的测试场景合入基线(存在 source_scenario_id 则更新基线场景及步骤,不存在则新建并回写)
    step_exclude = {"id", "created_at", "updated_at", "scenario_id", "is_deleted", "deleted_at"}
    step_fields = {c.name for c in TestStep.__table__.columns if c.name not in step_exclude}
    for sc_id, sc in scenarios_to_merge.items():
        base_sc: TestScenario | None = None
        if sc.source_scenario_id:
            t_sc = await db.get(TestScenario, sc.source_scenario_id)
            if t_sc and t_sc.space == "baseline" and not t_sc.is_deleted:
                base_sc = t_sc
        if base_sc:
            base_sc.name = sc.name
            base_sc.description = sc.description
            base_sc.project_id = sc.project_id
            base_sc.module_id = sc.module_id
            base_sc.suite_id = sc.suite_id
            base_sc.status = sc.status
            base_sc.timeout_seconds = sc.timeout_seconds
            base_sc.retry_count = sc.retry_count
            base_sc.continue_on_failure = sc.continue_on_failure
            base_sc.category = sc.category
            base_sc.platform = sc.platform
            base_sc.device_requirement = sc.device_requirement
            base_sc.app_launch_policy = sc.app_launch_policy
            base_sc.variables = sc.variables
            base_sc.tags = sc.tags
            base_sc.data_table = sc.data_table
            base_sc.data_source_type = sc.data_source_type
            base_sc.setup_hooks = sc.setup_hooks
            base_sc.teardown_hooks = sc.teardown_hooks
            base_sc.is_perf_test = sc.is_perf_test
            base_sc.concurrency_count = sc.concurrency_count
            base_sc.perf_iteration_count = sc.perf_iteration_count
            base_sc.perf_stop_mode = sc.perf_stop_mode
            base_sc.ramp_up_seconds = sc.ramp_up_seconds
            base_sc.duration_seconds = sc.duration_seconds
            base_sc.perf_mode = sc.perf_mode
            base_sc.enable_self_healing = sc.enable_self_healing
            base_sc.self_healing_model_id = sc.self_healing_model_id
            base_sc.self_healing_prompt_content = sc.self_healing_prompt_content
            base_sc.environment_id = None
            base_sc.updated_by_id = current_user.id
            await db.execute(sql_delete(TestStep).where(TestStep.scenario_id == base_sc.id))
        else:
            base_sc = TestScenario(
                name=sc.name,
                description=sc.description,
                project_id=sc.project_id,
                module_id=sc.module_id,
                suite_id=sc.suite_id,
                environment_id=None,
                order_index=sc.order_index,
                status=sc.status,
                space="baseline",
                owner_id=None,
                timeout_seconds=sc.timeout_seconds,
                retry_count=sc.retry_count,
                continue_on_failure=sc.continue_on_failure,
                category=sc.category,
                platform=sc.platform,
                device_requirement=sc.device_requirement,
                app_launch_policy=sc.app_launch_policy,
                variables=sc.variables,
                tags=sc.tags,
                data_table=sc.data_table,
                data_source_type=sc.data_source_type,
                setup_hooks=sc.setup_hooks,
                teardown_hooks=sc.teardown_hooks,
                is_perf_test=sc.is_perf_test,
                concurrency_count=sc.concurrency_count,
                perf_iteration_count=sc.perf_iteration_count,
                perf_stop_mode=sc.perf_stop_mode,
                ramp_up_seconds=sc.ramp_up_seconds,
                duration_seconds=sc.duration_seconds,
                perf_mode=sc.perf_mode,
                enable_self_healing=sc.enable_self_healing,
                self_healing_model_id=sc.self_healing_model_id,
                self_healing_prompt_content=sc.self_healing_prompt_content,
                created_by_id=current_user.id,
                updated_by_id=current_user.id,
            )
            db.add(base_sc)
            await db.flush()
            sc.source_scenario_id = base_sc.id
        for step in sc.steps:
            step_dict = {f: getattr(step, f) for f in step_fields}
            if step.asset_id:
                step_dict["asset_id"] = asset_target_id_map.get(step.asset_id)
            db.add(TestStep(**step_dict, scenario_id=base_sc.id))
        await db.flush()
        item_target_id_map[sc_id] = base_sc.id

    # 2. 匹配基线计划
    target: TestPlan | None = None
    if source.source_plan_id:
        t = await db.get(TestPlan, source.source_plan_id)
        if t and t.space == "baseline" and not t.is_deleted:
            target = t

    action = "update" if target else "create"
    if target:
        target.name = source.name
        target.description = source.description
        target.project_id = source.project_id
        target.plan_type = source.plan_type
        target.status = source.status
        target.trigger_type = source.trigger_type
        target.cron_expression = source.cron_expression
        target.is_active = source.is_active
        target.environment_id = None
        target.env_overrides = None
        target.notify_config = source.notify_config
        target.concurrency = source.concurrency
        target.duration_seconds = source.duration_seconds
        target.enable_self_healing = source.enable_self_healing
        target.updated_by_id = current_user.id
        await db.execute(sql_delete(PlanItem).where(PlanItem.plan_id == target.id))
    else:
        target = TestPlan(
            name=source.name,
            description=source.description,
            plan_type=source.plan_type,
            status=source.status,
            trigger_type=source.trigger_type,
            cron_expression=source.cron_expression,
            is_active=source.is_active,
            environment_id=None,
            env_overrides=None,
            notify_config=source.notify_config,
            concurrency=source.concurrency,
            duration_seconds=source.duration_seconds,
            enable_self_healing=source.enable_self_healing,
            project_id=source.project_id,
            space="baseline",
            owner_id=None,
            created_by_id=current_user.id,
            updated_by_id=current_user.id,
        )
        db.add(target)
        await db.flush()
        source.source_plan_id = target.id

    for item in source.items:
        db.add(PlanItem(
            plan_id=target.id,
            item_type=item.item_type,
            item_id=item_target_id_map.get(item.item_id, item.item_id),
            order_index=item.order_index,
            is_enabled=item.is_enabled,
            override_variables=None,
            execution_mode=item.execution_mode,
        ))

    await db.commit()
    return TestPlanMergeResponse(
        plan_id=source.id,
        name=source.name,
        action=action,
        target_plan_id=target.id,
        baseline_name=target.name,
        reset_environment=True,
    )

