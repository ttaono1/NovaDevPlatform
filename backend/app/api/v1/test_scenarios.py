"""
测试场景管理 API
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import get_async_session
from app.api.deps import get_current_active_user
from app.models.user import User
from app.models.test_scenario import TestScenario
from app.models.test_step import TestStep
from app.models.api_asset import ApiAsset
from app.models.environment import Environment
from app.schemas.test_scenario import TestScenarioCreate, TestScenarioRead, TestScenarioUpdate
from app.core.executor.runners import get_runner, ExecutionContext, StepStatus

router = APIRouter()

# 场景/计划只允许 baseline/test 两个空间(dev 仅存在于接口资产侧)
_ALLOWED_SPACES = {"baseline", "test"}


def _check_space(space: str) -> None:
    """校验 space 合法,非法值直接 400"""
    if space not in _ALLOWED_SPACES:
        raise HTTPException(status_code=400, detail="space 只能是 baseline 或 test")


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


def _attach_stats(scenario: TestScenario, steps: list[tuple]) -> TestScenarioRead:
    read = TestScenarioRead.model_validate(scenario)
    stats = _stats_from_steps(steps, scenario.data_table)
    return read.model_copy(update=stats)


@router.get("", response_model=list[TestScenarioRead])
async def list_scenarios(
    suite_id: UUID | None = None,
    project_id: UUID | None = None,
    category: str = Query("api", description="背景类别: api/ui"),
    space: str | None = Query(None, description="空间过滤: baseline/test"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """获取测试场景列表"""
    query = select(TestScenario).where(TestScenario.category == category)
    if suite_id:
        query = query.where(TestScenario.suite_id == suite_id)
    if project_id:
        query = query.where(TestScenario.project_id == project_id)
    if space:
        query = query.where(TestScenario.space == space)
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

    reads = [_attach_stats(s, steps_by_scenario.get(s.id, [])) for s in scenarios]
    for read, s in zip(reads, scenarios):
        if s.environment_id and s.environment_id in env_map:
            read.environment_name = env_map[s.environment_id]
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
    read = _attach_stats(scenario, steps)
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
    if data.enable_self_healing and not data.self_healing_model_id:
        raise HTTPException(status_code=400, detail="开启执行自愈需要先绑定AI模型")
    scenario = TestScenario(**data.model_dump(exclude={"steps"}))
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
            step = TestStep(
                **step_data.model_dump(exclude={"order_index"}),
                scenario_id=scenario.id,
                order_index=index,
            )
            db.add(step)
        await db.flush()

    await db.refresh(scenario, ["steps", "created_by", "updated_by"])
    return scenario


@router.post("/{scenario_id}/copy", response_model=TestScenarioRead, status_code=201)
async def copy_scenario(
    scenario_id: UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """复制测试场景（连同全部步骤一起复制为一个新场景）"""
    result = await db.execute(
        select(TestScenario)
        .options(selectinload(TestScenario.steps))
        .where(TestScenario.id == scenario_id)
    )
    source = result.scalar_one_or_none()
    if not source:
        raise HTTPException(status_code=404, detail="测试场景不存在")

    # 主键/时间戳/软删除状态/创建人不能照抄，其余列（含 tenant_id）原样复制
    scenario_exclude = {"id", "created_at", "updated_at", "created_by_id", "updated_by_id", "is_deleted", "deleted_at"}
    scenario_fields = {c.name for c in TestScenario.__table__.columns if c.name not in scenario_exclude}
    new_scenario = TestScenario(**{f: getattr(source, f) for f in scenario_fields})
    new_scenario.name = f"{source.name} (副本)"
    new_scenario.created_by_id = current_user.id
    new_scenario.updated_by_id = current_user.id
    db.add(new_scenario)
    await db.flush()

    step_exclude = {"id", "created_at", "updated_at", "scenario_id", "is_deleted", "deleted_at"}
    step_fields = {c.name for c in TestStep.__table__.columns if c.name not in step_exclude}
    for step in source.steps:
        new_step = TestStep(**{f: getattr(step, f) for f in step_fields}, scenario_id=new_scenario.id)
        db.add(new_step)
    if source.steps:
        await db.flush()

    await db.refresh(new_scenario, ["steps", "created_by", "updated_by"])
    steps = [(step.step_type, step.step_config) for step in new_scenario.steps]
    return _attach_stats(new_scenario, steps)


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

    updates = data.model_dump(exclude_unset=True)
    # 切换空间前先看现有步骤绑定的资产: 只要有一个资产属于别的空间,就不允许切
    if "space" in updates:
        new_space = updates["space"]
        _check_space(new_space)
        if new_space != scenario.space:
            asset_spaces = (
                await db.execute(
                    select(ApiAsset.space)
                    .join(TestStep, TestStep.asset_id == ApiAsset.id)
                    .where(TestStep.scenario_id == scenario_id)
                )
            ).scalars().all()
            if any(s != new_space for s in asset_spaces):
                raise HTTPException(
                    status_code=400,
                    detail="当前场景步骤包含其它空间的接口资产,不能切换空间",
                )

            from app.models.plan_item import PlanItem
            from app.models.test_plan import TestPlan
            plan_spaces = (
                await db.execute(
                    select(TestPlan.space)
                    .join(PlanItem, PlanItem.plan_id == TestPlan.id)
                    .where(PlanItem.item_type == "scenario", PlanItem.item_id == scenario_id)
                )
            ).scalars().all()
            if any(ps != new_space for ps in plan_spaces):
                raise HTTPException(
                    status_code=400,
                    detail="该场景已被其它空间的测试计划引用,不能切换空间",
                )
    # 按这次请求实际会变成的最终状态校验(不是只看这次传了什么),因为字段是部分更新——
    # 比如只传 enable_self_healing=true、不带 self_healing_model_id,要看场景原来是否
    # 已经绑定过模型,不能因为这次请求没传这个字段就放过校验
    final_enable_self_healing = updates.get("enable_self_healing", scenario.enable_self_healing)
    final_model_id = updates.get("self_healing_model_id", scenario.self_healing_model_id)
    if final_enable_self_healing and not final_model_id:
        raise HTTPException(status_code=400, detail="开启执行自愈需要先绑定AI模型")

    for key, value in updates.items():
        setattr(scenario, key, value)
    scenario.updated_by_id = current_user.id
    await db.flush()
    await db.refresh(scenario, ["steps", "created_by", "updated_by"])
    return scenario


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
