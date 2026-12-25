"""
测试场景管理 API
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import get_async_session
from app.api.deps import get_current_active_user, get_user_role
from app.models.user import User
from app.models.test_scenario import TestScenario
from app.models.test_step import TestStep
from app.models.api_asset import ApiAsset
from app.models.environment import Environment
from app.schemas.test_scenario import (
    TestScenarioCreate,
    TestScenarioRead,
    TestScenarioUpdate,
    TestScenarioCopyRequest,
    TestScenarioMergeResponse,
)
from app.core.executor.runners import get_runner, ExecutionContext, StepStatus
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
from sqlalchemy import or_

router = APIRouter()

_ALLOWED_SPACES = {"baseline", "dev", "test"}


def _check_space(space: str) -> None:
    """校验 space 合法,非法值直接 400"""
    if space not in _ALLOWED_SPACES:
        raise HTTPException(status_code=400, detail="space 只能是 baseline、dev 或 test")


def _interface_identity(step_type, step_config: dict | None) -> tuple | None:
    """
    从步骤类型 + 配置提取"接口身份"，用于跨用例去重；非接口步骤返回 None。

    - HTTP: 身份 = (method, url)
    - MQTT 发布 / 发布并订阅: 身份 = (broker, topic / pub_topic)
    脚本 / 等待 / 断言 / 订阅 / 等待消息等步骤本身不是"接口"，不参与接口数统计。
    """
    step_type = getattr(step_type, "value", step_type)
    config = step_config or {}
    if step_type == "http":
        method = str(config.get("method", "")).upper()
        url = str(config.get("url", "")).strip()
        if url:
            return ("http", method, url)
        return None
    if step_type == "mqtt_publish":
        broker = str(config.get("broker", "")).strip()
        topic = str(config.get("topic", "")).strip()
        if broker or topic:
            return ("mqtt", broker, topic)
        return None
    if step_type == "mqtt_pub_sub":
        broker = str(config.get("broker", "")).strip()
        topic = str(config.get("pub_topic", "")).strip()
        if broker or topic:
            return ("mqtt", broker, topic)
        return None
    return None


def _stats_from_steps(steps: list[tuple], data_table: list | None) -> dict:
    """
    接口数按"接口身份"去重：同一接口的多个用例(正向/逆向)只算一个接口，
    脚本/等待/断言等非接口步骤不计入接口数。
    用例数 = 步骤数 x 数据驱动行数(没配数据驱动就是步骤数本身)，语义保持不变。
    """
    step_count = len(steps)
    identities = set()
    for step_type, step_config in steps:
        ident = _interface_identity(step_type, step_config)
        if ident is not None:
            identities.add(ident)
    interface_count = len(identities)
    row_count = len(data_table) if data_table else 0
    estimated_case_count = step_count * max(1, row_count)
    return {
        "step_count": step_count,
        "interface_count": interface_count,
        "estimated_case_count": estimated_case_count,
    }


def _attach_stats(
    scenario: TestScenario,
    steps: list[tuple],
    owner_name: str | None = None,
    can_edit: bool = False,
) -> TestScenarioRead:
    read = TestScenarioRead.model_validate(scenario)
    read.owner_name = owner_name
    read.can_edit = can_edit
    stats = _stats_from_steps(steps, scenario.data_table)
    return read.model_copy(update=stats)


@router.get("", response_model=list[TestScenarioRead])
async def list_scenarios(
    suite_id: UUID | None = None,
    project_id: UUID | None = None,
    category: str = Query("api", description="背景类别: api/ui"),
    space: str | None = Query(None, description="空间过滤: baseline/dev/test"),
    owner: str | None = Query(None, description="dev 空间归属过滤: my=我的 / others=他人"),
    skip: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=500),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """获取测试场景列表(读全开,dev 空间支持我的/他人过滤)"""
    query = select(TestScenario).where(TestScenario.category == category)
    if suite_id:
        query = query.where(TestScenario.suite_id == suite_id)
    if project_id:
        query = query.where(TestScenario.project_id == project_id)
    if space:
        _check_space(space)
        query = query.where(TestScenario.space == space)
        if space == "dev" and owner == "my":
            query = query.where(TestScenario.owner_id == current_user.id)
        elif space == "dev" and owner == "others":
            query = query.where(or_(TestScenario.owner_id != current_user.id, TestScenario.owner_id.is_(None)))
    query = query.order_by(TestScenario.updated_at.desc()).offset(skip).limit(limit)
    result = await db.execute(query)
    scenarios = result.scalars().all()
    if not scenarios:
        return []

    scenario_ids = [s.id for s in scenarios]
    steps_result = await db.execute(
        select(TestStep.scenario_id, TestStep.step_type, TestStep.step_config).where(
            TestStep.scenario_id.in_(scenario_ids)
        )
    )
    steps_by_scenario: dict[UUID, list[tuple]] = {sid: [] for sid in scenario_ids}
    for scenario_id, step_type, step_config in steps_result.all():
        steps_by_scenario.setdefault(scenario_id, []).append((step_type, step_config))

    # 批量查询环境名,填充 environment_name(未配置执行环境的场景保持 None)
    env_ids = [s.environment_id for s in scenarios if s.environment_id]
    env_map = {}
    if env_ids:
        env_result = await db.execute(select(Environment).where(Environment.id.in_(env_ids)))
        env_map = {e.id: e.name for e in env_result.scalars().all()}

    owner_names = await load_owner_names(db, [s.owner_id for s in scenarios])

    reads = []
    for s in scenarios:
        can_edit = True if s.category == "ui" else can_write_space(current_user, s.space, s.owner_id, allow_test_on_baseline=True)
        read = _attach_stats(s, steps_by_scenario.get(s.id, []), owner_names.get(s.owner_id), can_edit)
        if s.environment_id and s.environment_id in env_map:
            read.environment_name = env_map[s.environment_id]
        reads.append(read)
    return reads


@router.get("/{scenario_id}", response_model=TestScenarioRead)
async def get_scenario(
    scenario_id: UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """获取场景详情（含步骤）"""
    result = await db.execute(
        select(TestScenario)
        .options(selectinload(TestScenario.steps))
        .where(TestScenario.id == scenario_id)
    )
    scenario = result.scalar_one_or_none()
    if not scenario:
        raise HTTPException(status_code=404, detail="测试场景不存在")
    steps = [(step.step_type, step.step_config) for step in scenario.steps]
    owner_names = await load_owner_names(db, [scenario.owner_id])
    can_edit = True if scenario.category == "ui" else can_write_space(current_user, scenario.space, scenario.owner_id, allow_test_on_baseline=True)
    read = _attach_stats(scenario, steps, owner_names.get(scenario.owner_id), can_edit)
    if scenario.environment_id:
        env = await db.get(Environment, scenario.environment_id)
        if env:
            read.environment_name = env.name
    return read


@router.post("", response_model=TestScenarioRead, status_code=201)
async def create_scenario(
    data: TestScenarioCreate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """创建测试场景（可选：随场景一次性批量创建步骤，见 TestScenarioCreate.steps 说明）"""
    _check_space(data.space)
    if data.category != "ui":
        require_space_write(current_user, data.space, owner_id=current_user.id, allow_test_on_baseline=True)

    owner_id = current_user.id if (data.space == "dev" and data.category != "ui") else None

    if data.environment_id:
        env = await load_env(db, data.environment_id)
        if not env:
            raise HTTPException(status_code=404, detail="执行环境不存在")
        if data.category != "ui":
            check_env_binding(env, data.space, owner_id)

    if data.enable_self_healing and not data.self_healing_model_id:
        raise HTTPException(status_code=400, detail="开启执行自愈需要先绑定AI模型")
    scenario = TestScenario(**data.model_dump(exclude={"steps"}))
    scenario.owner_id = owner_id
    scenario.created_by_id = current_user.id
    scenario.updated_by_id = current_user.id
    db.add(scenario)
    await db.flush()

    if data.steps:
        for index, step_data in enumerate(data.steps):
            if step_data.asset_id:
                asset = await db.get(ApiAsset, step_data.asset_id)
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
            step = TestStep(
                **step_data.model_dump(exclude={"order_index"}),
                scenario_id=scenario.id,
                order_index=index,
            )
            db.add(step)
        await db.flush()

    await db.refresh(scenario, ["steps", "created_by", "updated_by"])
    steps = [(s.step_type, s.step_config) for s in scenario.steps]
    return _attach_stats(scenario, steps, current_user.username if scenario.owner_id else None, True)


@router.post("/{scenario_id}/copy", response_model=TestScenarioRead, status_code=201)
async def copy_scenario(
    scenario_id: UUID,
    payload: TestScenarioCopyRequest | None = None,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """跨空间复制测试场景:
    - dev -> dev:
      - 本人复制 (source.owner_id == user.id): 直接复用本人原资产及环境
      - 复制他人 (source.owner_id != user.id): bundle-copy 个人资产到本人默认文件夹, 重置 environment_id
    - baseline -> test:
      - 拷贝基线场景至测试空间, 关联资产自动克隆或复用, 重置 environment_id, 记录 source_scenario_id
    """
    result = await db.execute(
        select(TestScenario)
        .options(selectinload(TestScenario.steps))
        .where(TestScenario.id == scenario_id)
    )
    source = result.scalar_one_or_none()
    if not source:
        raise HTTPException(status_code=404, detail="测试场景不存在")

    target_space = payload.target_space if payload else source.space
    _check_space(target_space)

    src_space = source.space or "baseline"
    target_name = (payload.name if payload and payload.name else f"{source.name} (副本)").strip()

    # 跨空间方向校验
    if src_space == "dev" and target_space == "test":
        raise HTTPException(status_code=400, detail="不支持从开发空间复制到测试空间：请先将接口资产合入/复制到测试空间后在测试空间编排")
    if src_space == "dev" and target_space == "baseline":
        raise HTTPException(status_code=400, detail="不支持从开发空间直接复制到基线：基线只接受测试空间合入")
    if src_space == "baseline" and target_space == "dev":
        raise HTTPException(status_code=400, detail="不支持从基线直接复制场景到开发空间：请在测试空间拷贝或将资产复制到开发空间")
    if src_space == "test" and target_space == "dev":
        raise HTTPException(status_code=400, detail="不支持从测试空间复制场景到开发空间")
    if src_space == "test" and target_space == "baseline":
        raise HTTPException(status_code=400, detail="测试空间场景合入基线请使用 /merge-to-baseline 接口")

    # 目标空间写权限校验(UI 自动化场景豁免空间写校验)
    target_owner = current_user.id if (target_space == "dev" and source.category != "ui") else None
    if source.category != "ui":
        require_space_write(current_user, target_space, owner_id=target_owner, allow_test_on_baseline=True)

    scenario_exclude = {
        "id", "created_at", "updated_at", "created_by_id", "updated_by_id",
        "is_deleted", "deleted_at", "source_scenario_id", "owner_id",
    }
    scenario_fields = {c.name for c in TestScenario.__table__.columns if c.name not in scenario_exclude}

    new_scenario = TestScenario(**{f: getattr(source, f) for f in scenario_fields})
    new_scenario.name = target_name
    new_scenario.space = target_space
    new_scenario.owner_id = target_owner
    new_scenario.source_scenario_id = None
    new_scenario.created_by_id = current_user.id
    new_scenario.updated_by_id = current_user.id

    asset_id_map: dict[UUID, UUID] = {}

    if src_space == "dev" and target_space == "dev":
        if source.owner_id == current_user.id:
            # 同人复制: 复用本人原资产及原环境
            new_scenario.owner_id = current_user.id
            new_scenario.environment_id = source.environment_id
        else:
            # 跨人复制: bundle-copy 他人 dev 资产到本人默认文件夹, 重置环境
            new_scenario.owner_id = current_user.id
            new_scenario.environment_id = None
            def_folder = await get_or_create_default_folder(db, current_user.id)
            for step in source.steps:
                if step.asset_id and step.asset_id not in asset_id_map:
                    sa = await db.get(ApiAsset, step.asset_id)
                    if sa:
                        cloned_asset = ApiAsset(
                            name=sa.name,
                            case_name=sa.case_name,
                            case_type=sa.case_type,
                            version=sa.version,
                            protocol_type=sa.protocol_type,
                            config=sa.config,
                            description=sa.description,
                            remark=sa.remark,
                            tags=sa.tags,
                            project_id=sa.project_id,
                            module_id=sa.module_id,
                            service_id=sa.service_id,
                            space="dev",
                            folder_id=def_folder.id,
                            owner_id=current_user.id,
                            source_asset_id=sa.id,
                            created_by_id=current_user.id,
                        )
                        db.add(cloned_asset)
                        await db.flush()
                        asset_id_map[sa.id] = cloned_asset.id

    elif src_space == "baseline" and target_space == "test":
        # 基线 -> 测试: 拷贝资产到 test(若 test 已有指向该基线资产的则复用), 重置环境, 设置 source_scenario_id
        new_scenario.owner_id = None
        new_scenario.environment_id = None
        new_scenario.source_scenario_id = source.id
        for step in source.steps:
            if step.asset_id and step.asset_id not in asset_id_map:
                sa = await db.get(ApiAsset, step.asset_id)
                if sa:
                    # 查找 test 空间是否已有对应 source_asset_id 的资产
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
                        cloned_asset = ApiAsset(
                            name=sa.name,
                            case_name=sa.case_name,
                            case_type=sa.case_type,
                            version=sa.version,
                            protocol_type=sa.protocol_type,
                            config=sa.config,
                            description=sa.description,
                            remark=sa.remark,
                            tags=sa.tags,
                            project_id=sa.project_id,
                            module_id=sa.module_id,
                            service_id=sa.service_id,
                            space="test",
                            owner_id=None,
                            source_asset_id=sa.id,
                            created_by_id=current_user.id,
                        )
                        db.add(cloned_asset)
                        await db.flush()
                        asset_id_map[sa.id] = cloned_asset.id

    db.add(new_scenario)
    await db.flush()

    step_exclude = {"id", "created_at", "updated_at", "scenario_id", "is_deleted", "deleted_at"}
    step_fields = {c.name for c in TestStep.__table__.columns if c.name not in step_exclude}
    for step in source.steps:
        step_dict = {f: getattr(step, f) for f in step_fields}
        if step.asset_id and step.asset_id in asset_id_map:
            step_dict["asset_id"] = asset_id_map[step.asset_id]
        new_step = TestStep(**step_dict, scenario_id=new_scenario.id)
        db.add(new_step)
    if source.steps:
        await db.flush()

    await db.commit()
    await db.refresh(new_scenario, ["steps", "created_by", "updated_by"])
    steps = [(step.step_type, step.step_config) for step in new_scenario.steps]
    return _attach_stats(new_scenario, steps, current_user.username if new_scenario.owner_id else None, True)


@router.post("/{scenario_id}/merge-to-baseline", response_model=TestScenarioMergeResponse)
async def merge_scenario_to_baseline(
    scenario_id: UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """测试空间 -> 基线空间场景合入:
    1. 前置检查: 场景引用的所有接口资产必须已合入基线
    2. 对象溯源: 匹配 source_scenario_id, 存在则更新基线场景, 不存在则新建并回写溯源
    3. 步骤同步: 步骤资产重写映射为基线资产 id
    4. 环境重置: 基线场景 environment_id 重置为 None
    """
    if get_user_role(current_user) != "test":
        require_space_write(current_user, "baseline")

    result = await db.execute(
        select(TestScenario)
        .options(selectinload(TestScenario.steps))
        .where(TestScenario.id == scenario_id)
    )
    source = result.scalar_one_or_none()
    if not source:
        raise HTTPException(status_code=404, detail="测试场景不存在")
    if source.space != "test":
        raise HTTPException(status_code=400, detail="只有测试空间的场景才能合入基线")

    # 1. 前置检查所有关联资产是否已合入基线
    step_asset_map: dict[UUID, UUID] = {}
    for step in source.steps:
        if step.asset_id and step.asset_id not in step_asset_map:
            asset = await db.get(ApiAsset, step.asset_id)
            if not asset:
                raise HTTPException(status_code=404, detail=f"步骤引用的资产不存在: {step.asset_id}")
            if not asset.source_asset_id:
                raise HTTPException(
                    status_code=400,
                    detail=f"接口资产「{asset.name}」尚未合入基线，请先合入接口资产到基线",
                )
            base_asset = await db.get(ApiAsset, asset.source_asset_id)
            if not base_asset or base_asset.is_deleted or base_asset.space != "baseline":
                raise HTTPException(
                    status_code=400,
                    detail=f"接口资产「{asset.name}」引用的基线资产不存在，请先合入接口资产到基线",
                )
            step_asset_map[asset.id] = base_asset.id

    # 2. 匹配基线目标场景
    target: TestScenario | None = None
    if source.source_scenario_id:
        t = await db.get(TestScenario, source.source_scenario_id)
        if t and t.space == "baseline" and not t.is_deleted:
            target = t

    action = "update" if target else "create"
    if target:
        target.name = source.name
        target.description = source.description
        target.project_id = source.project_id
        target.module_id = source.module_id
        target.suite_id = source.suite_id
        target.status = source.status
        target.timeout_seconds = source.timeout_seconds
        target.retry_count = source.retry_count
        target.continue_on_failure = source.continue_on_failure
        target.category = source.category
        target.platform = source.platform
        target.device_requirement = source.device_requirement
        target.app_launch_policy = source.app_launch_policy
        target.variables = source.variables
        target.tags = source.tags
        target.data_table = source.data_table
        target.data_source_type = source.data_source_type
        target.setup_hooks = source.setup_hooks
        target.teardown_hooks = source.teardown_hooks
        target.is_perf_test = source.is_perf_test
        target.concurrency_count = source.concurrency_count
        target.perf_iteration_count = source.perf_iteration_count
        target.perf_stop_mode = source.perf_stop_mode
        target.ramp_up_seconds = source.ramp_up_seconds
        target.duration_seconds = source.duration_seconds
        target.perf_mode = source.perf_mode
        target.enable_self_healing = source.enable_self_healing
        target.self_healing_model_id = source.self_healing_model_id
        target.self_healing_prompt_content = source.self_healing_prompt_content
        target.environment_id = None
        target.updated_by_id = current_user.id
        from sqlalchemy import delete as sql_delete
        await db.execute(sql_delete(TestStep).where(TestStep.scenario_id == target.id))
    else:
        target = TestScenario(
            name=source.name,
            description=source.description,
            project_id=source.project_id,
            module_id=source.module_id,
            suite_id=source.suite_id,
            environment_id=None,
            order_index=source.order_index,
            status=source.status,
            space="baseline",
            owner_id=None,
            timeout_seconds=source.timeout_seconds,
            retry_count=source.retry_count,
            continue_on_failure=source.continue_on_failure,
            category=source.category,
            platform=source.platform,
            device_requirement=source.device_requirement,
            app_launch_policy=source.app_launch_policy,
            variables=source.variables,
            tags=source.tags,
            data_table=source.data_table,
            data_source_type=source.data_source_type,
            setup_hooks=source.setup_hooks,
            teardown_hooks=source.teardown_hooks,
            is_perf_test=source.is_perf_test,
            concurrency_count=source.concurrency_count,
            perf_iteration_count=source.perf_iteration_count,
            perf_stop_mode=source.perf_stop_mode,
            ramp_up_seconds=source.ramp_up_seconds,
            duration_seconds=source.duration_seconds,
            perf_mode=source.perf_mode,
            enable_self_healing=source.enable_self_healing,
            self_healing_model_id=source.self_healing_model_id,
            self_healing_prompt_content=source.self_healing_prompt_content,
            created_by_id=current_user.id,
            updated_by_id=current_user.id,
        )
        db.add(target)
        await db.flush()
        source.source_scenario_id = target.id

    # 3. 步骤同步并映射资产
    step_exclude = {"id", "created_at", "updated_at", "scenario_id", "is_deleted", "deleted_at"}
    step_fields = {c.name for c in TestStep.__table__.columns if c.name not in step_exclude}
    for step in source.steps:
        step_dict = {f: getattr(step, f) for f in step_fields}
        if step.asset_id:
            step_dict["asset_id"] = step_asset_map.get(step.asset_id)
        db.add(TestStep(**step_dict, scenario_id=target.id))

    await db.commit()
    return TestScenarioMergeResponse(
        scenario_id=source.id,
        name=source.name,
        action=action,
        target_scenario_id=target.id,
        baseline_name=target.name,
        reset_environment=True,
    )


@router.put("/{scenario_id}", response_model=TestScenarioRead)
async def update_scenario(
    scenario_id: UUID,
    data: TestScenarioUpdate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """更新测试场景"""
    result = await db.execute(
        select(TestScenario).where(TestScenario.id == scenario_id)
    )
    scenario = result.scalar_one_or_none()
    if not scenario:
        raise HTTPException(status_code=404, detail="测试场景不存在")

    if scenario.category != "ui":
        require_space_write(current_user, scenario.space, scenario.owner_id, allow_test_on_baseline=True)

    updates = data.model_dump(exclude_unset=True)

    # 禁止通过 PUT 原地修改 space 或 owner_id
    if "space" in updates and updates["space"] != scenario.space:
        raise HTTPException(status_code=400, detail="禁止直接修改空间，请使用跨空间复制或合入功能")
    updates.pop("space", None)
    updates.pop("owner_id", None)

    if updates.get("environment_id"):
        env = await load_env(db, updates["environment_id"])
        if not env:
            raise HTTPException(status_code=404, detail="执行环境不存在")
        if scenario.category != "ui":
            check_env_binding(env, scenario.space, scenario.owner_id)

    final_enable_self_healing = updates.get("enable_self_healing", scenario.enable_self_healing)
    final_model_id = updates.get("self_healing_model_id", scenario.self_healing_model_id)
    if final_enable_self_healing and not final_model_id:
        raise HTTPException(status_code=400, detail="开启执行自愈需要先绑定AI模型")

    for key, value in updates.items():
        setattr(scenario, key, value)
    scenario.updated_by_id = current_user.id
    await db.flush()
    await db.refresh(scenario, ["steps", "created_by", "updated_by"])
    owner_names = await load_owner_names(db, [scenario.owner_id])
    steps = [(s.step_type, s.step_config) for s in scenario.steps]
    return _attach_stats(scenario, steps, owner_names.get(scenario.owner_id), True)


@router.delete("/{scenario_id}")
async def delete_scenario(
    scenario_id: UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """删除测试场景"""
    result = await db.execute(
        select(TestScenario).where(TestScenario.id == scenario_id)
    )
    scenario = result.scalar_one_or_none()
    if not scenario:
        raise HTTPException(status_code=404, detail="测试场景不存在")

    if scenario.category != "ui":
        require_space_write(current_user, scenario.space, scenario.owner_id, allow_test_on_baseline=True)

    await db.delete(scenario)
    await db.flush()
    return {"message": "删除成功"}


@router.post("/{scenario_id}/steps/{step_id}/execute")
async def execute_single_step(
    scenario_id: UUID,
    step_id: UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """单步调试执行指定的步骤"""
    from app.core.executor.runners import get_runner, StepStatus
    from app.core.executor.context import ExecutionContext

    scenario_res = await db.execute(select(TestScenario).where(TestScenario.id == scenario_id))
    scenario = scenario_res.scalar_one_or_none()
    if not scenario:
        raise HTTPException(status_code=404, detail="测试场景不存在")

    if scenario.category != "ui":
        require_space_write(current_user, scenario.space, scenario.owner_id, allow_test_on_baseline=True)

    step_res = await db.execute(select(TestStep).where(TestStep.id == step_id, TestStep.scenario_id == scenario_id))
    step = step_res.scalar_one_or_none()
    if not step:
        raise HTTPException(status_code=404, detail="测试步骤不存在")

    runner = get_runner(step.step_type)
    device_req = scenario.device_requirement or {}
    if not isinstance(device_req, dict):
        device_req = {}
    if not device_req.get("debug_visible"):
        device_req = {**device_req, "debug_visible": True}
        scenario.device_requirement = device_req
        await db.commit()

    context = ExecutionContext(scenario_id=str(scenario_id))

    try:
        result = await runner.execute(step_config=step.step_config or {}, context=context)
        resp_data = result.response_data or {}
        return {
            "success": result.status == StepStatus.PASSED,
            "status": result.status.value,
            "logs": resp_data.get("logs", []),
            "error_message": result.error_message,
            "response_data": resp_data,
            "elapsed_ms": getattr(result, "duration_ms", 0),
        }
    except Exception as e:
        return {
            "success": False,
            "status": "error",
            "logs": [],
            "error_message": str(e),
            "response_data": None,
            "elapsed_ms": 0,
        }


@router.post("/{scenario_id}/save-storage-state")
async def save_scenario_storage_state(
    scenario_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """把当前场景在 Worker 开启的浏览器的 Cookies 与 LocalStorage 存为 storage_state.json"""
    runner = get_runner("ui_action")
    context = ExecutionContext(scenario_id=str(scenario_id))
    try:
        result = await runner.execute(
            step_config={"action_hint": "save_storage_state", "instruction": "保存当前登录态"},
            context=context,
        )
        return {"success": True, "message": "已保存当前登录凭证 (Cookie/Token)"}
    except Exception as e:
        return {"success": False, "message": str(e)}
