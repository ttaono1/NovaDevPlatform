"""
执行管理 API

提供：
- REST API: POST /execute 启动执行
- WebSocket: /ws/{execution_id} 实时日志推送
"""

import asyncio
import time
import json
import base64
import re
import urllib
import urllib.parse
import uuid
import os
import secrets
import shutil
from datetime import datetime, timezone
from typing import Optional, Dict, Any, Callable, List
from contextlib import asynccontextmanager
import hmac
import hashlib

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, HTTPException, Depends, BackgroundTasks
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_async_session, async_session_factory
from app.core.executor.context import ExecutionContext, ScriptRequest, ScriptResponse
from app.core.executor.script_utils import install_script_dependencies
from app.core.executor.engine import ScenarioExecutor, ExecutionEngine
from app.models import TestScenario, TestStep, TestExecution, ApiAsset, Project, Environment, EnvironmentVariable, TestPlan, PlanItem
from app.models.execution_details import ScenarioExecution, IterationExecution, StepExecution
from app.models.ai_report import AiReport
from app.models.self_healing import SelfHealingAttempt, AiPatchDecision, ScenarioRevision
from app.core.executor.runners import StepStatus
from app.core.report_sanitizer import sanitize_report_data, cap_report_data_for_ai
from app.services.ai.report_generator import generate_html_report
from app.services.executor import self_healing
from app.api.deps import get_current_active_user, verify_cicd_api_key
from app.models.user import User

_BACKEND_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
AI_REPORT_DIR = os.path.join(_BACKEND_ROOT, "storage", "ai_reports")
os.makedirs(AI_REPORT_DIR, exist_ok=True)


def safe_uuid(val: Any) -> Optional[uuid.UUID]:
    """安全转换 UUID，处理 api-xxx 前缀"""
    if not val:
        return None
    try:
        if isinstance(val, uuid.UUID):
            return val
        s_val = str(val)
        if s_val.startswith("api-"):
            s_val = s_val[4:]
        return uuid.UUID(s_val)
    except (ValueError, TypeError):
        return None


router = APIRouter(tags=["executions"])


# ============== Pydantic 模型 ==============

class ExecuteRequest(BaseModel):
    """执行请求"""
    scenario_id: Optional[str] = None
    plan_id: Optional[str] = None
    environment_id: Optional[str] = None
    variables: Dict[str, Any] = Field(default_factory=dict)
    refresh_token: bool = False


class PlanExecuteRequest(BaseModel):
    """测试计划执行请求"""
    environment_id: Optional[str] = None
    variables: Dict[str, Any] = Field(default_factory=dict)
    refresh_token: bool = False


class ExecuteResponse(BaseModel):
    """执行响应"""
    execution_id: str
    status: str
    message: str


class DebuggerRequest(BaseModel):
    """调试请求"""
    protocol_type: str = Field(..., description="http/mqtt/websocket")
    config: Dict[str, Any] = Field(..., description="完整的请求配置")
    env_id: Optional[str] = None
    asset_id: Optional[str] = None
    space: Optional[str] = None
    variables: Dict[str, Any] = Field(default_factory=dict)
    pre_script: Optional[str] = Field(None, description="前置脚本")
    post_script: Optional[str] = Field(None, description="后置脚本")
    assertions: List[Dict[str, Any]] = Field(default_factory=list, description="断言规则")
    extractors: List[Dict[str, Any]] = Field(default_factory=list, description="变量提取器")


class DebuggerResponse(BaseModel):
    """调试响应"""
    status: str
    duration_ms: int
    request: Optional[Dict[str, Any]] = Field(None, description="实际发送的请求参数(已完成变量替换)")
    response: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    assertion_results: List[Dict[str, Any]] = Field(default_factory=list, description="断言结果")
    extracted_variables: Dict[str, Any] = Field(default_factory=dict, description="提取的变量")
    resolved_variables: Dict[str, Any] = Field(default_factory=dict, description="本次调试生效的变量快照(供定位替换结果)")
    script_variables: Dict[str, Any] = Field(default_factory=dict, description="脚本输出/修改的变量(区别于提取器提取)")
    logs: List[str] = Field(default_factory=list, description="脚本 print() 输出日志")


class LogMessage(BaseModel):
    """日志消息"""
    type: str  # log, status, step_result, complete
    data: Dict[str, Any]
    timestamp: str


# ============== 辅助方法 ==============

async def get_active_env_id(db: AsyncSession, space: str = "baseline", owner_id=None) -> str | None:
    """
    取「同空间(dev 同归属人)」下当前激活的非全局环境 id,作为未指定环境时的兜底。

    原先这里直接返回激活环境的变量字典(且不分空间),兜底变量不经过环境解析链路,
    加密变量无法在快照里打码,也会跨空间串用;改为返回环境 id,统一走环境解析。
    """
    try:
        stmt = select(Environment.id).where(
            Environment.is_active == True,  # noqa: E712
            Environment.is_global == False,  # noqa: E712
            Environment.is_deleted == False,  # noqa: E712
            Environment.space == (space or "baseline"),
        )
        if space == "dev":
            stmt = stmt.where(Environment.owner_id == owner_id)
        env_id = (await db.execute(stmt.order_by(Environment.updated_at.desc()).limit(1))).scalar()
        return str(env_id) if env_id else None
    except Exception as e:
        print(f"DEBUG: 获取激活环境失败: {e}")
        return None


async def resolve_execution_environment_id(db: AsyncSession, environment_id, scenario_id=None, plan_id=None):
    """解析最终执行环境:显式传入 > 场景/计划自配 > None(交由激活环境兜底)。

    统一返回 str | None。"""
    if environment_id:
        return environment_id if isinstance(environment_id, str) else str(environment_id)
    if scenario_id:
        sc = await db.get(TestScenario, scenario_id)
        if sc and sc.environment_id:
            return str(sc.environment_id)
    if plan_id:
        pl = await db.get(TestPlan, plan_id)
        if pl and pl.environment_id:
            return str(pl.environment_id)
    return None


async def prepare_execution_environment(
    db: AsyncSession, user: User | None, requested_env_id, scenario_id=None, plan_id=None, fallback_active: bool = True,
) -> str | None:
    """解析执行环境并做三空间边界校验(见隔离方案 4.2 A1):

    1. 显式传入 > 场景/计划自配 > 同空间激活环境兜底;
    2. 环境必须与场景/计划同空间(dev 下同归属人)——UI 类别不参与三空间隔离,跳过;
    3. 执行者对含加密变量的环境(及其空间全局环境)必须有值可见权限,user=None(系统触发)放行。
    """
    from app.services.api_test.env_space import (
        load_env, get_global_env, check_env_binding, check_env_usable,
    )
    obj_space, obj_owner, isolated = "baseline", None, True
    if scenario_id:
        sc = await db.get(TestScenario, scenario_id)
        if sc:
            obj_space, obj_owner = sc.space or "baseline", sc.owner_id
            isolated = (sc.category or "api") != "ui"
    elif plan_id:
        pl = await db.get(TestPlan, plan_id)
        if pl:
            obj_space, obj_owner = pl.space or "baseline", pl.owner_id
            isolated = str(getattr(pl.plan_type, "value", pl.plan_type)) != "ui"

    environment_id = await resolve_execution_environment_id(db, requested_env_id, scenario_id, plan_id)
    if not environment_id and fallback_active:
        environment_id = await get_active_env_id(db, obj_space, obj_owner)

    env = await load_env(db, environment_id)
    if environment_id and env is None:
        raise HTTPException(status_code=404, detail="执行环境不存在")
    if env is not None and isolated:
        check_env_binding(env, obj_space, obj_owner)
    global_env = await get_global_env(
        db, env.space if env else obj_space, env.owner_id if env else obj_owner,
    )
    check_env_usable(user, env, global_env)
    return str(env.id) if env else None


# ============== WebSocket 连接管理器 ==============

class ConnectionManager:
    """
    WebSocket 连接管理器
    
    管理所有活跃的 WebSocket 连接，支持按 execution_id 分组
    """
    
    def __init__(self):
        # execution_id -> List[WebSocket]
        self.active_connections: Dict[str, List[WebSocket]] = {}
        # 日志缓存：保留最近 N 条日志，供后连接的客户端获取
        self.log_cache: Dict[str, List[LogMessage]] = {}
        self.cache_size = 100
    
    async def connect(self, websocket: WebSocket, execution_id: str):
        """接受 WebSocket 连接"""
        await websocket.accept()
        
        if execution_id not in self.active_connections:
            self.active_connections[execution_id] = []
            self.log_cache[execution_id] = []
        
        self.active_connections[execution_id].append(websocket)
        
        # 发送缓存的日志
        for log in self.log_cache.get(execution_id, []):
            try:
                await websocket.send_json(log.model_dump())
            except Exception:
                pass
    
    def disconnect(self, websocket: WebSocket, execution_id: str):
        """断开 WebSocket 连接"""
        if execution_id in self.active_connections:
            if websocket in self.active_connections[execution_id]:
                self.active_connections[execution_id].remove(websocket)
            
            # 清理空列表
            if not self.active_connections[execution_id]:
                del self.active_connections[execution_id]
    
    async def broadcast(self, execution_id: str, message: LogMessage):
        """广播消息到所有连接"""
        # 缓存日志
        if execution_id not in self.log_cache:
            self.log_cache[execution_id] = []
        
        self.log_cache[execution_id].append(message)
        
        # 保留最近 N 条
        if len(self.log_cache[execution_id]) > self.cache_size:
            self.log_cache[execution_id] = self.log_cache[execution_id][-self.cache_size:]
        
        # 广播到所有连接
        if execution_id in self.active_connections:
            disconnected = []
            for websocket in self.active_connections[execution_id]:
                try:
                    await websocket.send_json(message.model_dump())
                except Exception:
                    disconnected.append(websocket)
            
            # 清理断开的连接
            for ws in disconnected:
                self.disconnect(ws, execution_id)
    
    def clear_cache(self, execution_id: str):
        """清理日志缓存"""
        if execution_id in self.log_cache:
            del self.log_cache[execution_id]


# 全局连接管理器
manager = ConnectionManager()


@router.get("/list")
async def list_executions(
    plan_id: Optional[str] = None,
    scenario_id: Optional[str] = None,
    status: Optional[str] = None,
    category: Optional[str] = None,
    skip: int = 0,
    limit: int = 20,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """
    获取执行记录列表(分页)。返回 {items, total, status_counts}——status_counts 是
    不受 status 筛选影响的全量分状态计数(仅受 plan_id/scenario_id/category 筛选影响),
    用于页面顶部统计卡片,避免卡片数字随分页变化(卡片要看的是全部记录的总览,不是当前页
    这20条)。

    scenario_id: 按单个场景筛选——只覆盖单场景直接触发的执行
    (TestExecution.scenario_id 直接指向该场景)；给"自动化用例管理"页面左侧列表的
    "最近执行状态"、右侧"查看执行记录"联动用。

    category: 按场景类别筛选("api"/"ui")——给"UI 自动化测试"模块的执行记录页用,
    同样只覆盖单场景直接触发的执行；通过测试计划(plan_id)触发、计划里混了 UI 场景的
    情况不在这两个筛选范围内，一期还没有"把 UI 场景加进计划"这个功能，暂不需要处理。
    """
    from sqlalchemy import select, func
    from sqlalchemy.orm import selectinload

    filters = []
    if plan_id:
        filters.append(TestExecution.plan_id == plan_id)
    if scenario_id:
        filters.append(TestExecution.scenario_id == scenario_id)
    if status:
        filters.append(TestExecution.status == status)
    if category:
        from sqlalchemy import or_
        # UI 类：只看 scenario.category == 'ui'
        # api 类： scenario.category == 'api'，或者是计划级创建（scenario_id 为空，这类执行只连接 API 测试计划）
        if category == 'api':
            filters.append(or_(
                TestExecution.scenario_id == None,  # 计划级执行，含混合场景的计划
                TestExecution.scenario.has(TestScenario.category == 'api')
            ))
        else:
            filters.append(TestExecution.scenario.has(TestScenario.category == category))

    query = select(TestExecution).options(
        selectinload(TestExecution.plan),
        selectinload(TestExecution.scenario),
        selectinload(TestExecution.environment)
    )
    for f in filters:
        query = query.where(f)
    query = query.order_by(TestExecution.created_at.desc()).offset(skip).limit(limit)

    count_query = select(func.count()).select_from(TestExecution)
    for f in filters:
        count_query = count_query.where(f)
    total = (await db.execute(count_query)).scalar_one()

    status_counts_query = select(TestExecution.status, func.count()).group_by(TestExecution.status)
    if plan_id:
        status_counts_query = status_counts_query.where(TestExecution.plan_id == plan_id)
    if scenario_id:
        status_counts_query = status_counts_query.where(TestExecution.scenario_id == scenario_id)
    if category:
        from sqlalchemy import or_
        if category == 'api':
            status_counts_query = status_counts_query.where(or_(
                TestExecution.scenario_id == None,
                TestExecution.scenario.has(TestScenario.category == 'api')
            ))
        else:
            status_counts_query = status_counts_query.where(
                TestExecution.scenario.has(TestScenario.category == category)
            )
    status_rows = (await db.execute(status_counts_query)).all()
    status_counts = {(s.value if hasattr(s, "value") else s): c for s, c in status_rows}

    result = await db.execute(query)
    executions = result.scalars().all()

    # 列表页要显示"这条执行记录是否已经生成过 AI 报告"的标记，批量查一次
    # ai_reports 表按 execution_id 建 map，不要在下面的循环里挨条查（每页最多 20 条
    # 还好，但这是列表接口，N+1 是要避免的坏习惯）。
    ai_report_status_map: dict[str, str] = {}
    manual_override_count_map: dict[str, int] = {}
    if executions:
        exec_ids = [e.id for e in executions]
        ai_report_rows = (
            await db.execute(
                select(AiReport.execution_id, AiReport.status).where(
                    AiReport.execution_id.in_(exec_ids)
                )
            )
        ).all()
        ai_report_status_map = {str(eid): status for eid, status in ai_report_rows}

        manual_rows = (
            await db.execute(
                select(ScenarioExecution.execution_id, func.count(StepExecution.id))
                .join(IterationExecution, IterationExecution.scenario_execution_id == ScenarioExecution.id)
                .join(StepExecution, StepExecution.iteration_execution_id == IterationExecution.id)
                .where(
                    ScenarioExecution.execution_id.in_(exec_ids),
                    StepExecution.manually_debugged.is_(True),
                )
                .group_by(ScenarioExecution.execution_id)
            )
        ).all()
        manual_override_count_map = {str(eid): int(cnt) for eid, cnt in manual_rows}

    items = [
        {
            "id": str(e.id),
            "plan_id": str(e.plan_id) if e.plan_id else None,
            "space": e.space,
            "plan_name": e.plan.name if e.plan else None,
            "scenario_id": str(e.scenario_id) if e.scenario_id else None,
            "scenario_name": e.scenario.name if e.scenario else None,
            "status": e.status.value if hasattr(e.status, 'value') else e.status,
            "started_at": e.started_at.isoformat() if e.started_at else None,
            "finished_at": e.finished_at.isoformat() if e.finished_at else None,
            "duration_ms": e.duration_ms,
            "total_steps": e.total_steps,
            "passed_steps": e.passed_steps,
            "failed_steps": e.failed_steps,
            "total_scenarios": e.total_scenarios,
            "passed_scenarios": e.passed_scenarios,
            "failed_scenarios": e.failed_scenarios,
            "test_mode": e.test_mode,
            "avg_iteration_duration_ms": e.avg_iteration_duration_ms,
            "trigger_by": e.trigger_by,
            "trigger_source": e.trigger_source,
            "environment_name": e.environment.name if e.environment else None,
            "error_message": e.error_message,
            "scheduled_task_id": str(e.scheduled_task_id) if e.scheduled_task_id else None,
            # None=从没生成过；pending/generating/completed/failed 见 AiReport.status
            "ai_report_status": ai_report_status_map.get(str(e.id)),
            "has_manual_override": manual_override_count_map.get(str(e.id), 0) > 0 or bool((e.report_data or {}).get("has_manual_override", False)),
            "manual_override_count": manual_override_count_map.get(str(e.id), (e.report_data or {}).get("manual_override_count", 0)),
        }
        for e in executions
    ]
    return {"items": items, "total": total, "status_counts": status_counts}

# ============== 日志回调工厂 ==============

def create_log_callback(execution_id: str) -> Callable:
    """
    创建日志回调函数
    
    Runner 执行时调用此回调，将日志推送到 WebSocket
    """
    async def log_callback(
        level: str,
        message: str,
        step_id: Optional[str] = None,
        step_name: Optional[str] = None,
        extra: Optional[Dict[str, Any]] = None
    ):
        log_msg = LogMessage(
            type="log",
            data={
                "level": level,
                "message": message,
                "step_id": step_id,
                "step_name": step_name,
                **(extra or {})
            },
            timestamp=datetime.utcnow().isoformat()
        )
        await manager.broadcast(execution_id, log_msg)
    
    return log_callback


def create_status_callback(execution_id: str) -> Callable:
    """创建状态变更回调"""
    async def status_callback(status: str, extra: Optional[Dict[str, Any]] = None):
        msg = LogMessage(
            type="status",
            data={"status": status, **(extra or {})},
            timestamp=datetime.utcnow().isoformat()
        )
        await manager.broadcast(execution_id, msg)
    
    return status_callback


def create_step_result_callback(execution_id: str) -> Callable:
    """创建步骤结果回调"""
    async def step_result_callback(
        step_id: str,
        step_name: str,
        status: str,
        duration_ms: int,
        response: Optional[Dict[str, Any]] = None,
        error: Optional[str] = None
    ):
        msg = LogMessage(
            type="step_result",
            data={
                "step_id": step_id,
                "step_name": step_name,
                "status": status,
                "duration_ms": duration_ms,
                "response": response,
                "error": error
            },
            timestamp=datetime.utcnow().isoformat()
        )
        await manager.broadcast(execution_id, msg)
    
    return step_result_callback


# ============== 异步执行任务 ==============

async def run_scenario_async(
    scenario_id: str,
    execution_id: str,
    variables: Dict[str, Any],
    environment_id: str | None = None,
    refresh_token: bool = False,
):
    """
    异步执行场景 (已重构：使用统一引擎 + 4层数据持久化)
    """
    from sqlalchemy import update, select
    from sqlalchemy.orm import selectinload

    log_callback = create_log_callback(execution_id)
    status_callback = create_status_callback(execution_id)
    step_result_callback = create_step_result_callback(execution_id)
    
    # 持久化上下文状态
    current_scenario_exec_id = None
    # 压测模式下多个迭代真正并发执行,各自的 iteration_start/step_end/iteration_end
    # 事件会交替触发——不能用单个共享变量记"当前"迭代execution id(会被后触发的
    # 别的迭代覆盖,导致断言记录/终态状态串到别的迭代头上,自己那条永远停在running)。
    # 按 iteration_index 分开记录,每个迭代读写自己的那一份。
    iteration_exec_ids: Dict[int, uuid.UUID] = {}
    # 审计缺口补充：device_id 只记第一次成功占用的那台（sticky 逻辑保证同一场景内
    # 后续步骤复用同一个 Agent/设备，不会变，记一次就够，避免每步都多写一次库）
    device_id_recorded = False

    # 0. 立即更新 TestExecution 状态为 running
    async with async_session_factory() as session:
        await session.execute(
            update(TestExecution)
            .where(TestExecution.id == uuid.UUID(execution_id))
            .values(status="running", started_at=datetime.now(timezone.utc))
        )
        await session.commit()

    async def engine_status_callback(event_type: str, data: Dict[str, Any]):
        nonlocal current_scenario_exec_id, device_id_recorded
        
        async with async_session_factory() as session:
            try:
                if event_type == "scenario_start":
                    # 1. 创建场景执行记录
                    scenario_exec = ScenarioExecution(
                        execution_id=uuid.UUID(execution_id),
                        scenario_id=uuid.UUID(data["scenario_id"]),
                        scenario_name=data.get("scenario_name"),
                        status="running",
                        iteration_count=0 # 初始为0
                    )
                    session.add(scenario_exec)
                    await session.commit()
                    await session.refresh(scenario_exec)
                    current_scenario_exec_id = scenario_exec.id
                    
                    await log_callback("info", f"开始执行场景: {data['scenario_name']}")
                    await status_callback("running")

                elif event_type == "iteration_start":
                    # 2. 创建迭代执行记录
                    iteration_exec = IterationExecution(
                        scenario_execution_id=current_scenario_exec_id,
                        iteration_index=data["iteration_index"],
                        data_row=data["data_row"],
                        status="running"
                    )
                    session.add(iteration_exec)
                    await session.commit()
                    await session.refresh(iteration_exec)
                    iteration_exec_ids[data["iteration_index"]] = iteration_exec.id

                    if data["data_row"]:
                        await log_callback("info", f"开始迭代 [{data['iteration_index']}], 数据: {data['data_row']}")
                    else:
                        await log_callback("info", f"开始执行步骤...")

                elif event_type == "step_end":
                    # 3. 创建步骤执行记录
                    step_exec = StepExecution(
                        iteration_execution_id=iteration_exec_ids.get(data.get("iteration_index")),
                        step_id=data.get("step_id"),
                        step_name=data.get("step_name") or f"Unnamed {data.get('step_type', 'UNKNOWN').upper()} Step",
                        step_type=data.get("step_type", "http"),
                        status=data["status"],
                        duration_ms=data["duration_ms"],
                        error_message=data.get("error_message"),
                        request_data=data.get("request_data"),
                        response_data=data.get("response_data"),
                        extracted_vars=data.get("extracted_vars"),
                        assertions_result=data.get("assertions_result"),
                        created_at=data.get("completed_at") or datetime.now(timezone.utc),
                    )
                    session.add(step_exec)
                    await session.commit()

                    # 审计缺口补充：UI 步骤第一次成功占用设备后，把 device_id 顺手记到
                    # TestExecution 上（UIActionRunner 把它塞进 response_data.device_id，
                    # 见 app/modules/ui_automation/runner.py）——可观测性字段，不是业务
                    # 关键路径，更新失败不影响执行本身
                    if not device_id_recorded and data.get("step_type") == "ui_action":
                        claimed_device_id = (data.get("response_data") or {}).get("device_id")
                        if claimed_device_id:
                            try:
                                await session.execute(
                                    update(TestExecution)
                                    .where(TestExecution.id == uuid.UUID(execution_id))
                                    .values(device_id=uuid.UUID(claimed_device_id))
                                )
                                await session.commit()
                                device_id_recorded = True
                            except Exception as device_id_err:
                                print(f"WARN: 记录 TestExecution.device_id 失败 (execution_id={execution_id}): {device_id_err}，不影响执行本身")

                    # 发送 WebSocket 实时结果
                    await step_result_callback(
                        step_id=data["step_id"],
                        step_name=data["step_name"],
                        status=data["status"],
                        duration_ms=data["duration_ms"],
                        error=data.get("error_message")
                    )
                    
                    status_icon = "✓" if data["status"] == "passed" else "✗"
                    await log_callback("info" if data["status"] == "passed" else "error", 
                                     f"{status_icon} 步骤 [{data['step_name']}] 执行{data['status']} ({data['duration_ms']}ms)")

                elif event_type == "iteration_end":
                    # 4. 更新迭代状态
                    iter_exec_id = iteration_exec_ids.get(data.get("iteration_index"))
                    if iter_exec_id:
                        await session.execute(
                            update(IterationExecution)
                            .where(IterationExecution.id == iter_exec_id)
                            .values(
                                status=data["status"],
                                duration_ms=data["duration_ms"],
                                error_message=data.get("error_message")
                            )
                        )
                        await session.commit()

                elif event_type == "scenario_end":
                    # 5. 更新场景执行状态
                    if current_scenario_exec_id:
                        await session.execute(
                            update(ScenarioExecution)
                            .where(ScenarioExecution.id == current_scenario_exec_id)
                            .values(
                                status=data["status"], 
                                duration_ms=data["duration_ms"],
                                iteration_count=data.get("iteration_count", 0),
                                error_message=data.get("error_message")
                            )
                        )
                        await session.commit()
                        
                        await log_callback("info", f"场景执行结束，状态: {data['status']}, 总耗时: {data['duration_ms']}ms")
                        await status_callback(data["status"])

            except Exception as e:
                import traceback
                print(f"Error in engine_status_callback: {e}")
                traceback.print_exc()

    try:
        async with async_session_factory() as session:
            from sqlalchemy import select
            from sqlalchemy.orm import selectinload
            from app.models.environment import Environment

            # ─── 变量优先级合并 ───────────────────────────────────────
            # 优先级(从低到高): 全局公共环境变量 < 指定环境变量 < 调用方传入 variables
            # 全局环境按 (space, owner_id) 精确匹配:有指定环境取该环境所在空间的全局环境,
            # 没指定环境取场景自身空间(dev 为场景归属人)的全局环境。
            from app.services.api_test.env_space import MASK, load_env, resolve_env_context, mask_snapshot
            sc_row = await session.get(TestScenario, uuid.UUID(str(scenario_id)))
            spec_env = await load_env(session, environment_id)
            _g_env, merged_vars, encrypted_keys = await resolve_env_context(
                session, spec_env,
                space=(sc_row.space if sc_row else "baseline"),
                owner_id=(sc_row.owner_id if sc_row else None),
            )
            merged_vars = dict(merged_vars)

            # (3) 合并调用方传入变量(忽略未改动的 **** 占位符) + 过期/缺失/按需自动刷新 Token
            await _merge_frontend_vars_and_auto_token(
                session=session,
                env=spec_env,
                merged_vars=merged_vars,
                frontend_vars=variables,
                mask=MASK,
                force_refresh=refresh_token,
                log_callback=log_callback,
            )

            # 更新 variables 为最终合并结果，并同步快照(快照里的加密变量打码,防历史执行详情泄露明文)
            variables = merged_vars
            from sqlalchemy import update as sql_update
            await session.execute(
                sql_update(TestExecution)
                .where(TestExecution.id == uuid.UUID(execution_id))
                .values(
                    environment_snapshot=mask_snapshot(variables, encrypted_keys),
                    environment_id=environment_id
                )
            )
            await session.commit()

            # 加载场景及所有配置
            result = await session.execute(
                select(TestScenario)
                .options(selectinload(TestScenario.steps))
                .where(TestScenario.id == scenario_id)
            )
            scenario = result.scalar_one_or_none()
            
            if not scenario:
                await log_callback("error", f"场景 {scenario_id} 不存在")
                await status_callback("error")
                return

            # 转换为引擎格式
            steps_config = []
            for s in sorted(scenario.steps, key=lambda x: x.order_index):
                # 合并 element_id 到 step_config，方便 Runner 获取
                config = {**(s.step_config or {})}
                if hasattr(s, "element_id") and s.element_id:
                    config["element_id"] = str(s.element_id)
                
                steps_config.append({
                    "id": str(s.id),
                    "name": s.name,
                    "step_type": s.step_type,
                    "step_config": config,
                    "extractors": s.extractors,
                    "assertions": s.assertions,
                    "pre_script": s.pre_script,
                    "post_script": s.post_script,
                    "is_enabled": s.is_enabled,
                    "is_run_once": s.is_run_once,
                    "timeout_seconds": s.timeout_seconds
                })

            # 使用重构后的 ScenarioExecutor
            executor = ScenarioExecutor()
            context = ExecutionContext(global_vars=variables)

            
            scenario_result = await executor.execute_scenario(
                scenario_id=str(scenario.id),
                scenario_name=scenario.name,
                steps=steps_config,
                context=context,
                variables=scenario.variables,
                data_table=scenario.data_table,
                setup_hooks=scenario.setup_hooks,
                teardown_hooks=scenario.teardown_hooks,
                continue_on_failure=scenario.continue_on_failure,
                is_perf_test=scenario.is_perf_test,
                concurrency_count=scenario.concurrency_count,
                perf_iteration_count=scenario.perf_iteration_count,
                perf_stop_mode=scenario.perf_stop_mode,
                ramp_up_seconds=scenario.ramp_up_seconds,
                duration_seconds=scenario.duration_seconds,
                perf_mode=scenario.perf_mode,
                on_status_change=engine_status_callback,
                # 审计缺口补充：场景整体超时（TestScenario.timeout_seconds 早就存在这个
                # 字段，只是之前没被读取/强制执行），超过之后不再启动新步骤
                execution_timeout_seconds=scenario.timeout_seconds,
            )

            # 场景执行完毕后，更新父执行级别 TestExecution 的汇总状态
            # 注意：on_status_change 里的 scenario_end 只是更新了 ScenarioExecution
            # 我们还需要根据所有场景的整体情况更新 TestExecution
            # 或者由于目前是一次执行一个场景，可以直接更新
            # 实际上 executor.execute_scenario 会返回整个结果，我们也可以用那个
            # 但这里我们主要依赖回调来异步更新
            iteration_durations = [
                ir.duration_ms for ir in scenario_result.iteration_results if ir.duration_ms is not None
            ]
            avg_iteration_duration_ms = (
                round(sum(iteration_durations) / len(iteration_durations)) if iteration_durations else None
            )
            # 按接口聚合的耗时/成功率统计,供测试报告(尤其是压测报告)直接读，
            # 不用每次现查 step_executions 全表
            step_stats = ExecutionEngine.compute_step_stats([scenario_result])
            overall_perf_stats = ExecutionEngine.compute_overall_perf_stats([scenario_result])
            case_stats = ExecutionEngine.compute_case_stats([scenario_result])
            # 数据驱动模式下实际用过的数据行(不是场景当前配置里的 data_table——场景配置
            # 后续可能被改动，报告要展示的是"这次执行当时真正跑过的数据范围")
            data_rows = [ir.data_row for ir in scenario_result.iteration_results if ir.data_row]
            await session.execute(
                update(TestExecution)
                .where(TestExecution.id == uuid.UUID(execution_id))
                .values(
                    status=context.scenario_vars.get("_final_status", scenario_result.status.value),
                    finished_at=datetime.utcnow(),
                    duration_ms=scenario_result.duration_ms,
                    total_scenarios=1,
                    passed_scenarios=1 if scenario_result.status.value == "passed" else 0,
                    failed_scenarios=1 if scenario_result.status.value != "passed" else 0,
                    total_steps=scenario_result.total_steps,
                    passed_steps=scenario_result.passed_steps,
                    failed_steps=scenario_result.failed_steps,
                    avg_iteration_duration_ms=avg_iteration_duration_ms,
                    report_data={
                        "step_stats": step_stats,
                        "overall_perf_stats": overall_perf_stats,
                        "concurrency_samples": scenario_result.concurrency_samples,
                        "data_rows": data_rows,
                        **case_stats,
                    },
                )
            )
            await session.commit()
            # 实际上 executor.execute_scenario 会返回整个结果，我们也可以用那个
            # 但这里我们主要依赖回调来异步更新

            # 执行自愈钩子:场景开启了 enable_self_healing 且本次执行未全部通过时,
            # 异步触发AI诊断(不阻塞当前函数返回,不影响执行记录本身的落库)。
            # scenario 变量在本函数上方(536-541行)已加载,直接读 scenario.enable_self_healing。
            # model_id 直接读场景自身绑定的 self_healing_model_id——开启自愈时保存场景已经
            # 强制要求绑定过模型(见 test_scenarios.py 的校验),这里理论上不会是 None,
            # 但历史数据/绕过校验的边缘情况下兜底跳过,而不是让后台任务传 None 给 AI 调用炸掉。
            if scenario.enable_self_healing and scenario_result.status != StepStatus.PASSED:
                if scenario.self_healing_model_id:
                    asyncio.create_task(run_self_healing_diagnosis_async(
                        execution_id, str(scenario.id),
                        model_id=str(scenario.self_healing_model_id),
                        prompt_content=scenario.self_healing_prompt_content,
                    ))
                else:
                    print(f"场景 {scenario.id} 开启了自愈但未绑定AI模型,跳过本次自动诊断: execution_id={execution_id}")

    except Exception as e:
        error_msg = f"场景执行异常: {str(e)}"
        await log_callback("error", error_msg)
        await status_callback("error", {"error": error_msg})
        
        # 更新数据库中的 TestExecution 状态
        async with async_session_factory() as session:
            await session.execute(
                update(TestExecution)
                .where(TestExecution.id == uuid.UUID(execution_id))
                .values(status="error", error_message=error_msg, finished_at=datetime.utcnow())
            )
            await session.commit()


def _get_runner(step_type: str):
    """
    根据步骤类型获取 Runner
    """
    from app.core.executor.runners import get_runner
    from app.services.ui.runner import UIRunner
    
    if step_type == "ui":
        return UIRunner()
    
    try:
        return get_runner(step_type)
    except ValueError:
        return None


# ============== REST API ==============

def _is_jwt_expired(token_val: Any) -> bool:
    if not (isinstance(token_val, str) and token_val.count(".") == 2):
        return False
    try:
        seg = token_val.split(".")[1]
        seg += "=" * (-len(seg) % 4)
        jwt_payload = json.loads(base64.urlsafe_b64decode(seg))
        exp_ts = jwt_payload.get("exp")
        return isinstance(exp_ts, (int, float)) and exp_ts <= time.time() + 10
    except Exception:
        return False


def _ensure_token_aliases(vars_map: Dict[str, Any], preferred_var: str | None = None) -> None:
    """兼容 {{token}} 与 {{auth_token}} 两种常见命名互为别名兜底。"""
    if preferred_var and preferred_var in vars_map:
        val = vars_map[preferred_var]
        if preferred_var == "auth_token" and not vars_map.get("token"):
            vars_map["token"] = val
        elif preferred_var == "token" and not vars_map.get("auth_token"):
            vars_map["auth_token"] = val
    if vars_map.get("auth_token") and not vars_map.get("token"):
        vars_map["token"] = vars_map["auth_token"]
    elif vars_map.get("token") and not vars_map.get("auth_token"):
        vars_map["auth_token"] = vars_map["token"]


async def _auto_refresh_expired_jwt(
    db: AsyncSession,
    env: Any,
    user: User | None,
    merged_env_vars: Dict[str, Any],
    frontend_vars: Optional[Dict[str, Any]],
    mask: str,
    force: bool = False,
) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """
    若环境配置了自动登录，且符合以下任一条件，自动执行登录取 Token 并回写：
    1. 显式指定 force=True（例如勾选执行前刷新 Token）
    2. 环境内目标 Token 为空/占位符，或 JWT 已过期（未被前端手动替换为其他有效新值）
    """
    if env is None or not getattr(env, "auth_config", None):
        return None, None, None
    target_var = (env.auth_config or {}).get("target_variable") or "token"
    env_tok = merged_env_vars.get(target_var)
    cur_tok = (frontend_vars or {}).get(target_var) if frontend_vars else None

    if not force:
        # 若调用方显式传入了与环境原值不同且未过期的 Token（例如人工填入临时 Token），尊重该覆盖
        if cur_tok and cur_tok not in (env_tok, mask) and not _is_jwt_expired(cur_tok):
            return None, None, None
        needs_refresh = (not env_tok or env_tok == mask or _is_jwt_expired(env_tok))
        if not needs_refresh:
            return None, None, None

    try:
        from app.modules.api_testing.api.environments import refresh_saved_env_token
        tok_var, new_tok, _ = await refresh_saved_env_token(db=db, env=env, user=user)
        if tok_var and new_tok:
            action = "按需刷新" if force else "检测到环境 Token 缺失或已过期，已自动刷新"
            return tok_var, new_tok, f"[auto-token] {action} ({tok_var})"
    except Exception as tok_exc:
        return target_var, None, f"[auto-token] 自动刷新 {target_var} 失败: {getattr(tok_exc, 'detail', None) or tok_exc}"
    return None, None, None


async def _merge_frontend_vars_and_auto_token(
    session: AsyncSession,
    env: Any,
    merged_vars: Dict[str, Any],
    frontend_vars: Optional[Dict[str, Any]],
    mask: str,
    force_refresh: bool = False,
    log_callback=None,
) -> None:
    """合并调用方传入变量(跳过 **** 打码)、按需/自动刷新过期 Token，并同步 token/auth_token 别名。"""
    if frontend_vars:
        for k, v in frontend_vars.items():
            if v == mask and k in merged_vars:
                continue
            merged_vars[k] = v

    tok_var, new_tok, tok_log = await _auto_refresh_expired_jwt(
        db=session,
        env=env,
        user=None,
        merged_env_vars=merged_vars,
        frontend_vars=frontend_vars,
        mask=mask,
        force=force_refresh,
    )
    if tok_var and new_tok:
        merged_vars[tok_var] = new_tok
        if tok_var == "auth_token":
            merged_vars["token"] = new_tok
        elif tok_var == "token":
            merged_vars["auth_token"] = new_tok
    if tok_log and log_callback:
        try:
            await log_callback("info" if new_tok else "warning", tok_log)
        except Exception:
            pass
    _ensure_token_aliases(merged_vars, tok_var)


@router.post("/debugger/execute", response_model=DebuggerResponse)
async def debug_execute(
    request_data: DebuggerRequest,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """
    单接口调试执行
    
    同步返回执行结果（不走后台任务，不生成 Execution 记录）
    支持前置脚本、后置脚本、断言、变量提取
    """
    import time
    import io
    import sys
    from app.core.executor.runners import get_runner, StepStatus
    from app.core.executor.context import ExecutionContext
    from app.services.api_test.env_space import (
        MASK, load_env, resolve_env_context, check_env_binding, check_env_usable,
    )
    
    start_time = time.perf_counter()
    context = ExecutionContext()
    script_logs: List[str] = []

    def _capture_print(*args, **kwargs):
        """捕获脚本中的 print() 输出"""
        sep = kwargs.get('sep', ' ')
        end = kwargs.get('end', '\n')
        line = sep.join(str(a) for a in args)
        script_logs.append(line)
        # 同时输出到 stdout 方便服务端调试
        print(*args, **kwargs)

    # 解析调试环境与三空间边界校验
    asset_obj = None
    if request_data.asset_id:
        aid = safe_uuid(request_data.asset_id)
        if aid:
            asset_obj = await db.get(ApiAsset, aid)
    env = await load_env(db, request_data.env_id) if request_data.env_id else None
    if request_data.env_id and env is None:
        raise HTTPException(status_code=404, detail="所选执行环境不存在或已被删除")

    has_space_ctx = bool(env is not None or asset_obj is not None or request_data.space)
    merged_env_vars: dict[str, str] = {}
    if has_space_ctx:
        ctx_space = (asset_obj.space if asset_obj else request_data.space) or (env.space if env else "baseline")
        ctx_owner = (env.owner_id if env and env.space == "dev" else (user.id if ctx_space == "dev" else None))
        if env is not None and (asset_obj is not None or request_data.space):
            if env.space != ctx_space:
                raise HTTPException(status_code=400, detail=f"不能使用 {env.space} 空间的环境调试 {ctx_space} 空间的接口")
            if ctx_space == "dev" and env.owner_id not in {user.id, getattr(asset_obj, "owner_id", None)}:
                raise HTTPException(status_code=400, detail="开发空间调试只能使用本人或资产归属人的开发环境")
        global_env, merged_env_vars, _ = await resolve_env_context(db, env, ctx_space, ctx_owner)
        check_env_usable(user, env, global_env)

    for k, v in merged_env_vars.items():
        context.set(k, v, scope="global")
    # 兼容 {{token}} 与 {{auth_token}} 两种常用环境变量命名
    if "auth_token" in merged_env_vars and "token" not in merged_env_vars:
        context.set("token", merged_env_vars["auth_token"], scope="global")
    elif "token" in merged_env_vars and "auth_token" not in merged_env_vars:
        context.set("auth_token", merged_env_vars["token"], scope="global")

    # 注入前端传入变量(忽略未改动的打码占位符避免覆盖服务端真实值)
    if request_data.variables:
        for k, v in request_data.variables.items():
            if v == MASK and k in merged_env_vars:
                continue
            context.set(k, v, scope="global")

    _tok_var, _new_tok, _tok_log = await _auto_refresh_expired_jwt(
        db=db, env=env, user=user, merged_env_vars=merged_env_vars,
        frontend_vars=request_data.variables, mask=MASK,
    )
    if _tok_var and _new_tok:
        context.set(_tok_var, _new_tok, scope="global")
    if _tok_log:
        script_logs.append(_tok_log)

    # 包装 Request 对象供脚本使用
    variables_dict = context.variables
    req_wrapper = ScriptRequest(request_data.config, ctx=context, variables=variables_dict)
    
    # 构建脚本执行环境，注入常用库及 print 捕获
    script_env = {
        "variables": variables_dict,
        "request": req_wrapper,
        "ctx": context,
        "time": time,
        "uuid": uuid,
        "hmac": hmac,
        "hashlib": hashlib,
        "json": json,
        "base64": base64,
        "urllib": urllib,
        "quote": urllib.parse.quote,
        "urlparse": urllib.parse.urlparse,
        "print": _capture_print,
    }
    
    # 尝试注入 Crypto (pycryptodome)
    try:
        from Crypto.PublicKey import RSA
        from Crypto.Cipher import PKCS1_v1_5
        script_env["RSA"] = RSA
        script_env["PKCS1_v1_5"] = PKCS1_v1_5
        # 也把整个 Crypto 注入，方便用户 from Crypto... import
        import Crypto
        script_env["Crypto"] = Crypto
    except ImportError:
        pass

    def _build_substituted_request_preview() -> Dict[str, Any]:
        cfg = dict(request_data.config or {})
        resolved_url = context.substitute(cfg.get("url", ""))
        if isinstance(resolved_url, str) and resolved_url.startswith("/"):
            base_url = (
                context.get("base_url")
                or context.get("BASE_URL")
                or context.get("domain")
                or context.get("host")
                or context.get("api_base_url")
                or ""
            )
            if isinstance(base_url, str) and base_url.strip():
                resolved_url = base_url.strip().rstrip("/") + resolved_url
        preview: Dict[str, Any] = {
            "method": str(cfg.get("method", "GET")).upper(),
            "url": resolved_url,
            "headers": context.substitute_dict(cfg.get("headers") or {}) if isinstance(cfg.get("headers"), dict) else {},
            "params": context.substitute_dict(cfg.get("params") or {}) if isinstance(cfg.get("params"), dict) else {},
            "body_type": cfg.get("body_type", "json"),
        }
        raw_body = cfg.get("body")
        if isinstance(raw_body, dict):
            preview["body"] = context.substitute_dict(raw_body)
        elif isinstance(raw_body, str):
            preview["body"] = context.substitute(raw_body)
        else:
            preview["body"] = raw_body
        return preview

    script_vars: Dict[str, Any] = {}

    def _sync_script_vars():
        vars_snapshot = script_env.get("variables")
        if isinstance(vars_snapshot, dict):
            for k, v in vars_snapshot.items():
                if context.global_vars.get(k) != v or k in context.extracted_vars:
                    context.set(k, v, scope="extracted")
                    script_vars[k] = v
        script_env["variables"] = context.variables

    def _script_error_hint(script_text: str, exc: BaseException) -> str:
        """脚本异常时生成可定位的提示：出错行号/源码 + 脚本读取却为空的变量 + 当前环境/空间。

        典型场景：脚本里 `secret_key = variables.get("secret_key")` 拿到 None，
        后续 `secret_key.encode()` 抛 'NoneType' has no attribute 'encode'——
        真实原因是当前所选环境(或所在空间)里没有该变量，而不是代码本身有问题。
        """
        import re as _re
        import traceback as _tb

        parts: List[str] = []
        line_no = None
        tb_obj = getattr(exc, "__traceback__", None)
        if tb_obj is not None:
            for entry in _tb.extract_tb(tb_obj):
                if entry.filename == "<string>":
                    line_no = entry.lineno
        if line_no:
            src_lines = (script_text or "").split("\n")
            src = src_lines[line_no - 1].strip() if 0 < line_no <= len(src_lines) else ""
            parts.append(f"出错位置: 第 {line_no} 行 `{src}`")

        names = set(_re.findall(r"variables\.get\(\s*[\"']([^\"']+)[\"']", script_text or ""))
        names |= set(_re.findall(r"variables\[\s*[\"']([^\"']+)[\"']\s*\](?!\s*=[^=])", script_text or ""))
        ctx_vars = context.variables
        missing = sorted(n for n in names if ctx_vars.get(n) is None)
        if missing:
            env_label = (
                f"{env.name}({env.space})" if env is not None
                else "未选择环境（仅全局公共环境变量生效）"
            )
            parts.append(
                f"脚本读取的变量当前为空/不存在: {', '.join(missing)}；"
                f"当前环境: {env_label}。请确认已选择包含这些变量的环境，"
                f"且该变量在当前空间的环境里有值（跨空间复制时加密变量可能只复制了变量名）"
            )
        return "；".join(parts)

    try:
        # 1. 前置脚本
        if request_data.pre_script:
            # 自动安装依赖
            install_script_dependencies(request_data.pre_script)
            try:
                exec(request_data.pre_script, script_env)
                # 脚本可能修改了请求对象，同步回请求配置
                request_data.config.update(req_wrapper.to_dict())
                _sync_script_vars()
            except Exception as e:
                import traceback
                _sync_script_vars()
                script_logs.append(f"[ERROR] {traceback.format_exc()}")
                hint = _script_error_hint(request_data.pre_script, e)
                if hint:
                    script_logs.append(f"[提示] {hint}")
                return DebuggerResponse(
                    status="failed",
                    error=f"前置脚本执行错误: {str(e)}" + (f"（{hint}）" if hint else ""),
                    duration_ms=int((time.perf_counter() - start_time) * 1000),
                    request=_build_substituted_request_preview(),
                    extracted_variables=context.extracted_vars,
                    resolved_variables=context.variables,
                    script_variables=script_vars,
                    logs=script_logs,
                )

        # 2. 发送请求
        # MQTT 协议按 config.type 字段分发到对应的 step_type
        if request_data.protocol_type == "mqtt":
            step_type = request_data.config.get("type", "mqtt_publish")
            runner = get_runner(step_type)
        else:
            runner_type = "http" if request_data.protocol_type == "http" else request_data.protocol_type
            runner = get_runner(runner_type)

        step_result = await runner.execute(
            step_config=request_data.config,
            context=context,
            assertions=request_data.assertions,
            extractors=request_data.extractors,
        )

        # 3. 后置脚本
        if request_data.post_script and step_result.status != StepStatus.ERROR:
            # 自动安装依赖
            install_script_dependencies(request_data.post_script)
            resp_data = step_result.response_data or {}
            resp_wrapper = ScriptResponse(resp_data)
            script_env["response"] = resp_wrapper
            script_env["variables"] = context.variables
            try:
                exec(request_data.post_script, script_env)
                # 后置脚本也可能修改了变量
                _sync_script_vars()
            except Exception as e:
                import traceback
                import sys
                script_logs.append(f"[ERROR] {traceback.format_exc()}")
                # 提取脚本内出错行号，与场景执行路径(engine.py)保持一致
                exc_type, exc_value, exc_tb = sys.exc_info()
                line_num = "unknown"
                for entry in traceback.extract_tb(exc_tb):
                    if entry.filename == "<string>":
                        line_num = entry.lineno
                        break
                # 后置脚本失败要显式标记为失败并给出带行号的错误，
                # 避免前端仍显示"成功"、误以为后置脚本没有执行
                script_err = f"[脚本错误]\n后置脚本执行失败: (Line {line_num}) {str(e)}"
                if step_result.error_message:
                    step_result.error_message = f"{script_err}\n\n{step_result.error_message}"
                else:
                    step_result.error_message = script_err
                step_result.status = StepStatus.FAILED

        duration_ms = int((time.perf_counter() - start_time) * 1000)
        # 判断整体状态：请求通过 + 断言全通过 才算 success
        is_passed = step_result.status == StepStatus.PASSED
        return DebuggerResponse(
            status="success" if is_passed else "failed",
            duration_ms=duration_ms,
            request=step_result.request_data or _build_substituted_request_preview(),
            response=step_result.response_data or None,
            assertion_results=step_result.assertions_result,
            extracted_variables=context.extracted_vars,
            resolved_variables=context.variables,
            script_variables=script_vars,
            error=step_result.error_message,
            logs=script_logs
        )

    except Exception as e:
        import traceback
        script_logs.append(f"[ERROR] {traceback.format_exc()}")
        return DebuggerResponse(
            status="failed",
            error=str(e),
            duration_ms=int((time.perf_counter() - start_time) * 1000),
            request=_build_substituted_request_preview(),
            extracted_variables=context.extracted_vars,
            resolved_variables=context.variables,
            script_variables=script_vars,
            logs=script_logs
        )


# ============== MQTT 调试专用 WebSocket 网关 ==============

@router.websocket("/debugger/mqtt/ws")
async def mqtt_debugger_ws(websocket: WebSocket):
    """
    MQTT 接口调试 WebSocket 网关

    每个 WebSocket 连接对应一个独立的 MQTT 调试会话：
    - 前端发送指令：connect / subscribe / publish / disconnect
    - 后端实时推送：连接状态 / 收到的消息 / 发布确认 / 错误信息

    消息格式 (JSON):
      前端->后端:
        {"action":"connect","broker":"mqtt://...","client_id":"...","username":"...","password":"..."}
        {"action":"subscribe","topic":"...","qos":1}
        {"action":"publish","topic":"...","payload":"...","qos":1,"retain":false}
        {"action":"disconnect"}
      后端->前端:
        {"type":"status","connected":true/false,"message":"..."}
        {"type":"message","topic":"...","payload":"...","qos":0,"time":"..."}
        {"type":"published","topic":"...","status":"success"}
        {"type":"error","message":"..."}
    """
    from app.core.executor.runners import MqttClientPool, MqttClientWrapper, MqttMessage

    await websocket.accept()

    # 每个调试会话维护独立的客户端，不复用全局连接池（避免 ClientID 冲突）
    session_key = uuid.uuid4().hex
    session_pool = MqttClientPool()
    session_client: Optional[MqttClientWrapper] = None
    session_variables: dict = {}

    async def push(data: dict):
        """安全推送消息到前端"""
        try:
            await websocket.send_json(data)
        except Exception:
            pass

    async def on_mqtt_message(msg: MqttMessage):
        """MQTT 消息推送到前端"""
        payload_str = msg.payload
        if isinstance(payload_str, (dict, list)):
            payload_str = json.dumps(payload_str, ensure_ascii=False)
        elif not isinstance(payload_str, str):
            payload_str = str(payload_str)
        await push({
            "type": "message",
            "topic": msg.topic,
            "payload": payload_str,
            "qos": msg.qos,
            "time": datetime.utcnow().strftime("%H:%M:%S"),
        })

    async def on_mqtt_status(connected: bool, message: str):
        """MQTT 连接状态推送到前端"""
        await push({
            "type": "status",
            "connected": connected,
            "message": message,
        })

    # 注册消息推送回调
    session_pool.register_ws_callback(session_key, on_mqtt_message)

    try:
        await push({"type": "status", "connected": False, "message": "调试会话已启动，请连接 Broker"})

        while True:
            try:
                raw = await websocket.receive_text()
            except WebSocketDisconnect:
                break

            try:
                cmd = json.loads(raw)
            except json.JSONDecodeError:
                await push({"type": "error", "message": "无效的 JSON 指令"})
                continue

            action = cmd.get("action", "")

            # ---- connect ----
            # ---- connect ----
            if action == "connect":
                # Execute pre-script if present
                pre_script = cmd.get("pre_script")
                variables = cmd.get("variables") or {}
                session_variables.update(variables)
                script_logs = []
                
                def _capture_print_ws(*args, **kwargs):
                    sep = kwargs.get('sep', ' ')
                    end = kwargs.get('end', '\n')
                    line = sep.join(str(a) for a in args)
                    script_logs.append(line)
                
                from app.core.executor.context import ExecutionContext
                context = ExecutionContext()
                for k, v in session_variables.items():
                    context.set(k, v, scope="global")
                
                if pre_script:
                    install_script_dependencies(pre_script)
                    step_config = {
                        "broker": cmd.get("broker", ""),
                        "client_id": cmd.get("client_id", ""),
                        "username": cmd.get("username", ""),
                        "password": cmd.get("password", ""),
                    }
                    req_wrapper = ScriptRequest(step_config, ctx=context, variables=context.variables)
                    script_env = {
                        "variables": context.variables,
                        "request": req_wrapper,
                        "ctx": context,
                        "time": time,
                        "uuid": uuid,
                        "hmac": hmac,
                        "hashlib": hashlib,
                        "json": json,
                        "base64": base64,
                        "urllib": urllib,
                        "quote": urllib.parse.quote,
                        "urlparse": urllib.parse.urlparse,
                        "print": _capture_print_ws,
                    }
                    try:
                        from Crypto.PublicKey import RSA
                        from Crypto.Cipher import PKCS1_v1_5
                        script_env["RSA"] = RSA
                        script_env["PKCS1_v1_5"] = PKCS1_v1_5
                        import Crypto
                        script_env["Crypto"] = Crypto
                    except ImportError:
                        pass
                    
                    try:
                        exec(pre_script, script_env)
                        vars_snapshot = script_env.get("variables")
                        if isinstance(vars_snapshot, dict):
                            for k, v in vars_snapshot.items():
                                context.set(k, v, scope="extracted")
                                session_variables[k] = v
                        step_config.update(req_wrapper.to_dict())
                        cmd["broker"] = step_config.get("broker")
                        cmd["client_id"] = step_config.get("client_id")
                        cmd["username"] = step_config.get("username")
                        cmd["password"] = step_config.get("password")
                    except Exception as e:
                        import traceback
                        script_logs.append(f"[ERROR] {traceback.format_exc()}")
                        await push({
                            "type": "status",
                            "connected": False,
                            "message": f"前置脚本执行错误: {str(e)}",
                            "logs": script_logs,
                        })
                        continue

                broker = context.substitute(cmd.get("broker", "")).strip()
                client_id = context.substitute(cmd.get("client_id", ""))
                username = context.substitute(cmd.get("username", "")) if cmd.get("username") else None
                password = context.substitute(cmd.get("password", "")) if cmd.get("password") else None
                
                await push({
                    "type": "script_executed",
                    "logs": script_logs,
                    "extracted_variables": context.extracted_vars,
                    "evaluated": {
                        "broker": broker,
                        "client_id": client_id,
                        "username": username,
                        "password": password,
                    }
                })

                if not broker:
                    await push({"type": "error", "message": "Broker 地址不能为空"})
                    continue
                # 若已有旧连接，先断开
                if session_client and session_client.is_connected:
                    try:
                        await session_client.disconnect()
                    except Exception:
                        pass
                try:
                    client_id = client_id or f"aitops-debug-{uuid.uuid4().hex[:8]}"
                    
                    # 构造 TLS/mTLS 配置
                    tls_config = {}
                    if cmd.get("ca_cert_id") or cmd.get("client_cert_id") or cmd.get("client_key_id") or cmd.get("tls_insecure"):
                        if cmd.get("ca_cert_id"):
                            tls_config["ca_cert_id"] = cmd["ca_cert_id"]
                        if cmd.get("client_cert_id"):
                            tls_config["client_cert_id"] = cmd["client_cert_id"]
                        if cmd.get("client_key_id"):
                            tls_config["client_key_id"] = cmd["client_key_id"]
                        if cmd.get("tls_insecure"):
                            tls_config["insecure"] = True

                    session_client = MqttClientWrapper(
                        pool=session_pool,
                        broker=broker,
                        client_id=client_id,
                        username=username,
                        password=password,
                        tls_config=tls_config or None,
                        status_callback=on_mqtt_status,
                    )
                    # connect 会阻塞直到 MQTT 握手完成或超时，状态回调会自动推送 connected=True
                    await session_client.connect()
                except Exception as e:
                    err_str = str(e)
                    friendly_msg = f"连接失败: {err_str}"
                    if "CERTIFICATE_VERIFY_FAILED" in err_str:
                        friendly_msg = "连接失败：SSL证书验证失败。如果使用的是自签名/私有证书，请尝试展开下方「TLS / mTLS 证书配置」并开启「跳过证书验证 (Insecure)」配置。"
                    elif "ConnectionRefusedError" in err_str or "connection refused" in err_str.lower() or "errno 111" in err_str.lower():
                        friendly_msg = "连接失败：Broker 拒绝了连接，请检查主机名和端口号是否正确，或服务是否正常开启。"
                    elif "TimeoutError" in err_str or "timeout" in err_str.lower():
                        friendly_msg = "连接失败：连接超时，请检查网络是否能够连通 Broker 端口。"
                    elif "gaierror" in err_str or "name or service not known" in err_str.lower():
                        friendly_msg = "连接失败：DNS 域名解析失败，请检查 Broker 域名是否正确。"
                    elif "CONNACK" in err_str:
                        friendly_msg = f"连接失败：MQTT Broker 拒绝连接 (可能用户名密码错误或 Client ID 冲突)。错误详情: {err_str}"
                    elif "证书加载失败" in err_str:
                        friendly_msg = f"连接失败：加载 TLS/mTLS 证书文件失败，请确保所选证书在系统证书管理中有效。错误详情: {err_str}"

                    await push({"type": "status", "connected": False, "message": friendly_msg})

            # ---- subscribe ----
            elif action == "subscribe":
                if not session_client or not session_client.is_connected:
                    await push({"type": "error", "message": "请先连接 Broker"})
                    continue
                variables = cmd.get("variables") or {}
                session_variables.update(variables)
                from app.core.executor.context import ExecutionContext
                context = ExecutionContext()
                for k, v in session_variables.items():
                    context.set(k, v, scope="global")
                
                raw_topic = cmd.get("topic", "").strip()
                topic = context.substitute(raw_topic).strip()
                if not topic:
                    await push({"type": "error", "message": "Topic 不能为空"})
                    continue
                qos = int(cmd.get("qos", 1))
                try:
                    await session_client.subscribe(topic, qos=qos)
                    await push({
                        "type": "subscribed",
                        "topic": topic,
                        "message": f"已订阅 {topic}",
                    })
                except Exception as e:
                    await push({"type": "error", "message": f"订阅失败: {e}"})

            # ---- unsubscribe ----
            elif action == "unsubscribe":
                if not session_client or not session_client.is_connected:
                    await push({"type": "error", "message": "请先连接 Broker"})
                    continue
                variables = cmd.get("variables") or {}
                session_variables.update(variables)
                from app.core.executor.context import ExecutionContext
                context = ExecutionContext()
                for k, v in session_variables.items():
                    context.set(k, v, scope="global")
                
                raw_topic = cmd.get("topic", "").strip()
                topic = context.substitute(raw_topic).strip()
                if not topic:
                    await push({"type": "error", "message": "Topic 不能为空"})
                    continue
                try:
                    await session_client.unsubscribe(topic)
                    await push({
                        "type": "unsubscribed",
                        "topic": topic,
                        "message": f"已取消订阅 {topic}",
                    })
                except Exception as e:
                    await push({"type": "error", "message": f"取消订阅失败: {e}"})

            # ---- publish ----
            elif action == "publish":
                if not session_client or not session_client.is_connected:
                    await push({"type": "error", "message": "请先连接 Broker"})
                    continue
                
                pre_script = cmd.get("pre_script")
                post_script = cmd.get("post_script")
                assertions = cmd.get("assertions")
                extractors = cmd.get("extractors")
                variables = cmd.get("variables") or {}
                session_variables.update(variables)
                script_logs = []
                
                def _capture_print_ws(*args, **kwargs):
                    sep = kwargs.get('sep', ' ')
                    end = kwargs.get('end', '\n')
                    line = sep.join(str(a) for a in args)
                    script_logs.append(line)
                
                from app.core.executor.context import ExecutionContext
                context = ExecutionContext()
                for k, v in session_variables.items():
                    context.set(k, v, scope="global")

                topic = cmd.get("topic", "").strip()
                raw_payload = cmd.get("payload", "")

                # 1. 前置脚本
                if pre_script:
                    install_script_dependencies(pre_script)
                    step_config = {
                        "topic": topic,
                        "payload": raw_payload,
                        "qos": cmd.get("qos", 1),
                        "retain": cmd.get("retain", False),
                    }
                    req_wrapper = ScriptRequest(step_config, ctx=context, variables=context.variables)
                    script_env = {
                        "variables": context.variables,
                        "request": req_wrapper,
                        "ctx": context,
                        "time": time,
                        "uuid": uuid,
                        "hmac": hmac,
                        "hashlib": hashlib,
                        "json": json,
                        "base64": base64,
                        "urllib": urllib,
                        "quote": urllib.parse.quote,
                        "urlparse": urllib.parse.urlparse,
                        "print": _capture_print_ws,
                    }
                    try:
                        from Crypto.PublicKey import RSA
                        from Crypto.Cipher import PKCS1_v1_5
                        script_env["RSA"] = RSA
                        script_env["PKCS1_v1_5"] = PKCS1_v1_5
                        import Crypto
                        script_env["Crypto"] = Crypto
                    except ImportError:
                        pass
                    
                    try:
                        exec(pre_script, script_env)
                        vars_snapshot = script_env.get("variables")
                        if isinstance(vars_snapshot, dict):
                            for k, v in vars_snapshot.items():
                                context.set(k, v, scope="extracted")
                                session_variables[k] = v
                        step_config.update(req_wrapper.to_dict())
                        topic = step_config.get("topic", topic)
                        raw_payload = step_config.get("payload", raw_payload)
                    except Exception as e:
                        import traceback
                        script_logs.append(f"[ERROR] {traceback.format_exc()}")
                        await push({
                            "type": "error",
                            "message": f"前置脚本执行错误: {str(e)}",
                            "logs": script_logs,
                        })
                        continue

                # Replace placeholders
                topic = context.substitute(topic).strip()
                raw_payload = context.substitute(raw_payload)

                if not topic:
                    await push({"type": "error", "message": "Topic 不能为空"})
                    continue

                # 尝试解析为 JSON
                try:
                    payload = json.loads(raw_payload)
                except (json.JSONDecodeError, TypeError):
                    payload = raw_payload
                
                qos = int(cmd.get("qos", 1))
                retain = bool(cmd.get("retain", False))
                
                try:
                    # Publish the message
                    start_publish_time = time.perf_counter()
                    await session_client.publish(topic, payload, qos=qos, retain=retain)
                    duration_ms = int((time.perf_counter() - start_publish_time) * 1000)
                    
                    # We treat the published message as the response_data for assertions and extractors
                    response_data = {
                        "status_code": 200,
                        "body": payload,
                        "headers": {
                            "topic": topic,
                            "qos": qos,
                            "retain": retain
                        }
                    }

                    # Run assertions & extractors
                    assertion_results = []
                    all_passed = True
                    if assertions:
                        from app.core.executor.runners import BaseRunner
                        class DummyRunner(BaseRunner):
                            async def execute(self, *args, **kwargs):
                                pass
                        dummy = DummyRunner()
                        all_passed, assertion_results = dummy._run_assertions(assertions, response_data)

                    # Run variable extraction
                    if extractors:
                        from app.core.executor.context import VariableExtractor
                        ext = VariableExtractor()
                        for extractor_config in extractors:
                            if not extractor_config.get("enabled", True):
                                continue
                            name = extractor_config.get("name")
                            expr = extractor_config.get("expression")
                            ext_type = extractor_config.get("type", "jsonpath")
                            source = extractor_config.get("source", "body")
                            
                            val = None
                            if source == "body":
                                if ext_type == "jsonpath":
                                    val = ext.extract_jsonpath(payload, expr)
                                elif ext_type == "regex":
                                    val = ext.extract_regex(str(payload), expr)
                            
                            if val is not None:
                                context.set(name, val, scope="extracted")

                    # 3. 后置脚本
                    if post_script:
                        install_script_dependencies(post_script)
                        resp_wrapper = ScriptResponse(response_data)
                        script_env["response"] = resp_wrapper
                        script_env["variables"] = context.variables
                        try:
                            exec(post_script, script_env)
                            vars_snapshot = script_env.get("variables")
                            if isinstance(vars_snapshot, dict):
                                for k, v in vars_snapshot.items():
                                    context.set(k, v, scope="extracted")
                        except Exception as e:
                            import traceback
                            script_logs.append(f"[ERROR] {traceback.format_exc()}")
                            script_logs.append(f"后置脚本执行错误: {str(e)}")

                    await push({
                        "type": "published",
                        "topic": topic,
                        "payload": payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False),
                        "status": "success" if all_passed else "failed",
                        "message": f"消息已发布到 {topic}",
                        "logs": script_logs,
                        "assertion_results": assertion_results,
                        "extracted_variables": context.extracted_vars,
                    })

                except Exception as e:
                    await push({
                        "type": "error",
                        "message": f"发布失败: {e}",
                        "logs": script_logs,
                    })

            # ---- disconnect ----
            elif action == "disconnect":
                if session_client:
                    try:
                        await session_client.disconnect()
                    except Exception:
                        pass
                    session_client = None
                await push({"type": "status", "connected": False, "message": "已主动断开连接"})

            else:
                await push({"type": "error", "message": f"未知指令: {action}"})

    except WebSocketDisconnect:
        pass
    except Exception as e:
        try:
            await push({"type": "error", "message": f"会话异常: {e}"})
        except Exception:
            pass
    finally:
        # 清理：断开 MQTT 连接、注销推送回调
        session_pool.unregister_ws_callback(session_key)
        if session_client:
            try:
                await session_client.disconnect()
            except Exception:
                pass
        try:
            await session_pool.close_all()
        except Exception:
            pass


class BatchDebugRequest(BaseModel):
    """批量调试请求"""
    asset_ids: List[str] = Field(..., description="资产 ID 列表")
    env_id: Optional[str] = None
    space: Optional[str] = None
    variables: Dict[str, Any] = Field(default_factory=dict, description="环境变量")


class BatchDebugItemResult(BaseModel):
    """单个资产调试结果"""
    asset_id: str
    asset_name: str
    case_name: Optional[str] = None
    status: str  # success / failed / error
    status_code: Optional[int] = None
    duration_ms: int = 0
    error: Optional[str] = None


class BatchDebugResponse(BaseModel):
    """批量调试响应"""
    total: int
    passed: int
    failed: int
    results: List[BatchDebugItemResult]


@router.post("/debugger/batch", response_model=BatchDebugResponse)
async def batch_debug_execute(
    request: BatchDebugRequest,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """
    批量调试接口资产

    逐个调试给定的资产列表，返回每个资产的调试结果并支持脚本/断言执行
    """
    import copy
    import time
    import hmac
    import hashlib
    import json
    import base64
    import urllib
    import urllib.parse
    from app.core.executor.runners import get_runner, StepStatus
    from app.core.executor.context import ExecutionContext, ScriptRequest, ScriptResponse
    from sqlalchemy import select
    from app.models.api_asset import ApiAsset
    from app.services.api_test.env_space import (
        MASK, load_env, resolve_env_context, check_env_binding, check_env_usable,
    )

    results: List[BatchDebugItemResult] = []
    passed = 0

    # 加载所有资产
    stmt = select(ApiAsset).where(ApiAsset.id.in_([uuid.UUID(aid) for aid in request.asset_ids]))
    db_result = await db.execute(stmt)
    assets_map = {str(a.id): a for a in db_result.scalars().all()}

    env = await load_env(db, request.env_id) if request.env_id else None
    if request.env_id and env is None:
        raise HTTPException(status_code=404, detail="执行环境不存在")
    first_asset = next((assets_map.get(aid) for aid in request.asset_ids if aid in assets_map), None)
    ctx_space = (request.space or (first_asset.space if first_asset else (env.space if env else "baseline"))) or "baseline"
    # 校验批量调试中的所有资产均属于同一空间
    for aid in request.asset_ids:
        a = assets_map.get(aid)
        if a and (a.space or "baseline") != ctx_space:
            raise HTTPException(
                status_code=400,
                detail=f"接口资产「{a.name}」属于 {a.space} 空间，与当前批量调试空间({ctx_space})不一致",
            )
    ctx_owner = (env.owner_id if env and env.space == "dev" else (user.id if ctx_space == "dev" else None))
    if env is not None and (first_asset is not None or request.space):
        if env.space != ctx_space:
            raise HTTPException(status_code=400, detail=f"不能使用 {env.space} 空间的环境调试 {ctx_space} 空间的接口")
        allowed_owners = {user.id} | {a.owner_id for a in assets_map.values() if a.owner_id}
        if ctx_space == "dev" and env.owner_id not in allowed_owners:
            raise HTTPException(status_code=400, detail="开发空间调试只能使用本人或资产归属人的开发环境")
    global_env, merged_env_vars, _ = await resolve_env_context(db, env, ctx_space, ctx_owner)
    check_env_usable(user, env, global_env)

    _b_tok_var, _b_new_tok, _ = await _auto_refresh_expired_jwt(
        db=db, env=env, user=user, merged_env_vars=merged_env_vars,
        frontend_vars=request.variables, mask=MASK,
    )
    if _b_tok_var and _b_new_tok:
        merged_env_vars[_b_tok_var] = _b_new_tok
        if request.variables and _b_tok_var in request.variables:
            request.variables[_b_tok_var] = _b_new_tok

    for asset_id in request.asset_ids:
        asset = assets_map.get(asset_id)
        if not asset:
            results.append(BatchDebugItemResult(
                asset_id=asset_id, asset_name="未找到", case_name=None,
                status="error", duration_ms=0, error="资产不存在"
            ))
            continue

        start_time = time.perf_counter()
        script_logs: List[str] = []

        def _capture_print(*args, **kwargs):
            sep = kwargs.get('sep', ' ')
            line = sep.join(str(a) for a in args)
            script_logs.append(line)

        try:
            cfg = copy.deepcopy(asset.config or {})
            # 与单条调试(debug_execute)对齐:单条调试把 json body 作为原始字符串下发,
            # 而保存资产时前端 handleSaveAsset 把它 JSON.parse 成了 dict,导致前置脚本里
            # 对 request.body 做字符串操作(如 .strip())在批量调试里撞上 dict。这里统一回字符串。
            if cfg.get("body_type") == "json" and isinstance(cfg.get("body"), dict):
                cfg["body"] = json.dumps(cfg["body"], ensure_ascii=False)
            pre_script = cfg.get("pre_script")
            post_script = cfg.get("post_script")
            assertions = cfg.get("assertions", [])
            extractors = cfg.get("extractors", [])
            
            # 协议类型映射
            protocol_val = asset.protocol_type.value if hasattr(asset.protocol_type, "value") else str(asset.protocol_type)

            context = ExecutionContext()
            for k, v in merged_env_vars.items():
                context.set(k, v, scope="global")
            if request.variables:
                for k, v in request.variables.items():
                    if v == MASK and k in merged_env_vars:
                        continue
                    context.set(k, v, scope="global")

            variables_dict = context.variables
            req_wrapper = ScriptRequest(cfg, ctx=context, variables=variables_dict)

            script_env = {
                "variables": variables_dict,
                "request": req_wrapper,
                "ctx": context,
                "time": time,
                "uuid": uuid,
                "hmac": hmac,
                "hashlib": hashlib,
                "json": json,
                "base64": base64,
                "urllib": urllib,
                "quote": urllib.parse.quote,
                "urlparse": urllib.parse.urlparse,
                "print": _capture_print,
            }

            try:
                from Crypto.PublicKey import RSA
                from Crypto.Cipher import PKCS1_v1_5
                script_env["RSA"] = RSA
                script_env["PKCS1_v1_5"] = PKCS1_v1_5
                import Crypto
                script_env["Crypto"] = Crypto
            except ImportError:
                pass

            # 1. 执行前置脚本
            if pre_script:
                install_script_dependencies(pre_script)
                try:
                    exec(pre_script, script_env)
                    # 同步回请求配置和变量到 context
                    cfg.update(req_wrapper.to_dict())
                    vars_snapshot = script_env.get("variables")
                    if isinstance(vars_snapshot, dict):
                        for k, v in vars_snapshot.items():
                            context.set(k, v, scope="extracted")
                    script_env["variables"] = context.variables
                except Exception as e:
                    import traceback
                    import sys
                    script_logs.append(f"[ERROR] {traceback.format_exc()}")
                    # 提取脚本内出错行号，与单条调试(debug_execute)/场景执行(engine.py)保持一致
                    exc_type, exc_value, exc_tb = sys.exc_info()
                    line_num = "unknown"
                    for entry in traceback.extract_tb(exc_tb):
                        if entry.filename == "<string>":
                            line_num = entry.lineno
                            break
                    # 前置脚本失败要显式给出带行号的错误，避免前端把脚本错误误判成请求失败
                    results.append(BatchDebugItemResult(
                        asset_id=asset_id,
                        asset_name=asset.name,
                        case_name=asset.case_name,
                        status="error",
                        status_code=None,
                        duration_ms=int((time.perf_counter() - start_time) * 1000),
                        error=f"[脚本错误]\n前置脚本执行失败: (Line {line_num}) {str(e)}"
                    ))
                    continue

            # 2. 执行网络请求
            if protocol_val == "mqtt":
                step_type = cfg.get("type", "mqtt_publish")
                runner = get_runner(step_type)
            else:
                runner_type = "http" if protocol_val == "http" else protocol_val
                runner = get_runner(runner_type)

            step_result = await runner.execute(
                step_config=cfg,
                context=context,
                assertions=assertions,
                extractors=extractors,
            )

            # 3. 执行后置脚本
            if post_script and step_result.status != StepStatus.ERROR:
                install_script_dependencies(post_script)
                resp_data = step_result.response_data or {}
                resp_wrapper = ScriptResponse(resp_data)
                script_env["response"] = resp_wrapper
                script_env["variables"] = context.variables
                try:
                    exec(post_script, script_env)
                    vars_snapshot = script_env.get("variables")
                    if isinstance(vars_snapshot, dict):
                        for k, v in vars_snapshot.items():
                            context.set(k, v, scope="extracted")
                except Exception as e:
                    step_result.error_message = (step_result.error_message or "") + f"\n后置脚本执行错误: {str(e)}"

            duration_ms = int((time.perf_counter() - start_time) * 1000)
            status_code = step_result.response_data.get("status_code") if step_result.response_data else None
            is_passed = step_result.status == StepStatus.PASSED

            results.append(BatchDebugItemResult(
                asset_id=asset_id,
                asset_name=asset.name,
                case_name=asset.case_name,
                status="success" if is_passed else "failed",
                status_code=status_code,
                duration_ms=duration_ms,
                error=step_result.error_message
            ))
            if is_passed:
                passed += 1

        except Exception as e:
            duration_ms = int((time.perf_counter() - start_time) * 1000)
            results.append(BatchDebugItemResult(
                asset_id=asset_id,
                asset_name=asset.name,
                case_name=asset.case_name if asset else None,
                status="error",
                duration_ms=duration_ms,
                error=str(e)
            ))

    return BatchDebugResponse(
        total=len(results),
        passed=passed,
        failed=len(results) - passed,
        results=results
    )

async def determine_test_mode(
    db: AsyncSession,
    scenario_id: str | uuid.UUID | None = None,
    plan_id: str | uuid.UUID | None = None,
) -> str:
    """
    在触发执行的那一刻,按当时读到的场景(或计划里的场景)配置判定 test_mode,
    永久快照到 TestExecution 上,后续场景配置被改动不影响历史记录的展示。

    判定优先级: 只要涉及的场景里有一个是压测(is_perf_test),整体就算 perf_test；
    其次只要有一个配了 data_table 就算 data_driven；否则 normal。

    以场景自己的 is_perf_test 为准，不看 TestPlan.plan_type(那是计划级别独立的一套
    历史字段，仅 LOAD 类型能用自己的 concurrency/duration_seconds，和场景级压测配置
    没有关联，这次不采用它做判定依据)。

    计划里压测场景不能和其他任何项(普通/数据驱动场景、单接口用例)混在一起——这里
    作为触发执行前的最后一道校验(创建计划项时已经校验过一次，这里是兜底，防止
    数据通过其它路径变得不一致)，混了就直接拒绝执行，不强行给个"总体算哪种模式"的结果。
    """
    if scenario_id:
        scenario = await db.get(TestScenario, scenario_id)
        if not scenario:
            return "normal"
        if scenario.is_perf_test:
            return "perf_test"
        if scenario.data_table:
            return "data_driven"
        return "normal"

    if plan_id:
        items = (await db.execute(select(PlanItem).where(PlanItem.plan_id == plan_id))).scalars().all()
        scenario_item_ids = [item.item_id for item in items if item.item_type == "scenario"]
        scenarios = []
        if scenario_item_ids:
            scenarios = (
                await db.execute(select(TestScenario).where(TestScenario.id.in_(scenario_item_ids)))
            ).scalars().all()

        has_perf = any(s.is_perf_test for s in scenarios)
        has_non_perf_scenario = any(not s.is_perf_test for s in scenarios)
        has_single_api = any(item.item_type == "single_api" for item in items)

        if has_perf and (has_non_perf_scenario or has_single_api):
            raise HTTPException(
                status_code=400,
                detail="这个计划里压测场景和其他普通/数据驱动场景或单接口用例混在一起了,无法确定执行模式,请把压测场景单独放到一个计划里再执行",
            )

        if has_perf:
            return "perf_test"
        if any(s.data_table for s in scenarios):
            return "data_driven"
        return "normal"

    return "normal"


async def _resolve_execution_space(db: AsyncSession, scenario_id=None, plan_id=None) -> str:
    """执行记录 space 快照:优先场景空间,其次计划空间,都无则 baseline。"""
    if scenario_id:
        scenario = await db.get(TestScenario, scenario_id)
        if scenario:
            return scenario.space
    if plan_id:
        plan = await db.get(TestPlan, plan_id)
        if plan:
            return plan.space
    return "baseline"


@router.post("/execute", response_model=ExecuteResponse)
async def execute_scenario(
    request: ExecuteRequest,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session)
):
    """
    执行场景
    如果 request.variables 为空，尝试自动加载当前激活的环境变量
    """
    if not request.scenario_id and not request.plan_id:
        raise HTTPException(status_code=400, detail="必须提供 scenario_id 或 plan_id")

    environment_id = await prepare_execution_environment(
        db, user, request.environment_id,
        scenario_id=request.scenario_id, plan_id=request.plan_id,
    )

    variables = request.variables

    # 1. 创建执行记录
    exc_id = uuid.uuid4()
    test_mode = await determine_test_mode(db, scenario_id=request.scenario_id, plan_id=request.plan_id)

    # 审计缺口补充：platform 快照只在单场景直接触发时取（plan_id 触发可能涉及多个
    # 场景、platform 未必统一，取不到就留空，不强行拼一个可能误导的值）
    execution_platform = None
    if request.scenario_id:
        scenario_for_platform = await db.get(TestScenario, request.scenario_id)
        execution_platform = scenario_for_platform.platform if scenario_for_platform else None

    execution_space = await _resolve_execution_space(db, request.scenario_id, request.plan_id)

    execution = TestExecution(
        id=exc_id,
        scenario_id=request.scenario_id,
        plan_id=request.plan_id,
        status="pending",
        started_at=datetime.now(timezone.utc),
        trigger_by=user.username if user else "system",
        trigger_source="manual",
        test_mode=test_mode,
        total_steps=0,
        passed_steps=0,
        failed_steps=0,
        environment_snapshot=variables,
        environment_id=environment_id,
        platform=execution_platform,
        space=execution_space,
    )
    
    db.add(execution)
    await db.commit()
    
    # 2. 添加后台任务
    if request.scenario_id:
        background_tasks.add_task(
            run_scenario_async,
            scenario_id=request.scenario_id,
            execution_id=str(exc_id),
            variables=variables,
            environment_id=environment_id,
            refresh_token=request.refresh_token,
        )
    elif request.plan_id:
        background_tasks.add_task(
            run_plan_async,
            plan_id=request.plan_id,
            execution_id=str(exc_id),
            variables=variables,
            environment_id=environment_id,
            refresh_token=request.refresh_token,
        )
    
    # 3. 立即返回
    return ExecuteResponse(
        execution_id=str(exc_id),
        status="pending",
        message="执行已启动，请通过 WebSocket 连接获取实时日志"
    )


@router.get("/{execution_id}")
async def get_execution(
    execution_id: str,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session)
):
    """获取执行详情"""
    from sqlalchemy import select
    
    result = await db.execute(
        select(TestExecution).where(TestExecution.id == execution_id)
    )
    execution = result.scalar_one_or_none()
    
    if not execution:
        raise HTTPException(status_code=404, detail="执行记录不存在")
    
    return execution.to_dict()


async def rebuild_execution_report(db: AsyncSession, execution_id: str | uuid.UUID) -> dict[str, Any] | None:
    """
    基于 step_executions 表实时重算执行统计与报告数据(用于人工调试改写/还原步骤结果后同步)。
    级联重算四层状态: StepExecution -> IterationExecution -> ScenarioExecution -> TestExecution,
    并对齐 ExecutionEngine.compute_step_stats / compute_overall_perf_stats 的百分位数口径。
    case_count / interface_count 不受单步状态翻转影响,保持原值不动。
    """
    from sqlalchemy.orm.attributes import flag_modified

    exec_uuid = uuid.UUID(str(execution_id))
    execution = await db.get(TestExecution, exec_uuid)
    if not execution:
        return None

    scen_rows = (
        await db.execute(
            select(ScenarioExecution)
            .where(ScenarioExecution.execution_id == exec_uuid)
            .order_by(ScenarioExecution.order_index.asc(), ScenarioExecution.created_at.asc())
        )
    ).scalars().all()

    scen_ids = [s.id for s in scen_rows]
    iter_rows: list[IterationExecution] = []
    if scen_ids:
        iter_rows = (
            await db.execute(
                select(IterationExecution)
                .where(IterationExecution.scenario_execution_id.in_(scen_ids))
                .order_by(IterationExecution.iteration_index.asc(), IterationExecution.created_at.asc())
            )
        ).scalars().all()

    iter_ids = [i.id for i in iter_rows]
    step_rows: list[StepExecution] = []
    if iter_ids:
        step_rows = (
            await db.execute(
                select(StepExecution)
                .where(StepExecution.iteration_execution_id.in_(iter_ids))
                .order_by(StepExecution.created_at.asc())
            )
        ).scalars().all()

    def _status_str(val: Any) -> str:
        return val.value if hasattr(val, "value") else str(val or "pending")

    steps_by_iter: dict[uuid.UUID, list[StepExecution]] = {}
    for st in step_rows:
        steps_by_iter.setdefault(st.iteration_execution_id, []).append(st)

    iters_by_scen: dict[uuid.UUID, list[IterationExecution]] = {}
    for it in iter_rows:
        iters_by_scen.setdefault(it.scenario_execution_id, []).append(it)
        it_steps = steps_by_iter.get(it.id, [])
        if it_steps:
            it_passed = all(_status_str(s.status) == "passed" for s in it_steps)
            it.status = "passed" if it_passed else "failed"
            if it_passed:
                it.error_message = None
            else:
                it.error_message = next(
                    (s.error_message for s in it_steps if _status_str(s.status) != "passed" and s.error_message),
                    it.error_message,
                )

    for sc in scen_rows:
        sc_iters = iters_by_scen.get(sc.id, [])
        sc_steps = [s for it in sc_iters for s in steps_by_iter.get(it.id, [])]
        if sc_steps:
            sc_passed = all(_status_str(s.status) == "passed" for s in sc_steps)
            sc.status = "passed" if sc_passed else "failed"
            if sc_passed:
                sc.error_message = None
            else:
                sc.error_message = next(
                    (s.error_message for s in sc_steps if _status_str(s.status) != "passed" and s.error_message),
                    sc.error_message,
                )

    report_data = dict(execution.report_data or {})
    old_step_stats_map: dict[str, dict[str, Any]] = {}
    for old_st in report_data.get("step_stats", []) or []:
        k = str(old_st.get("step_id") or old_st.get("step_name") or "unknown")
        old_step_stats_map[k] = old_st

    total_wall_ms = sum((sc.duration_ms or 0) for sc in scen_rows) or (execution.duration_ms or 0)
    groups: dict[str, dict[str, Any]] = {}
    for st in step_rows:
        sid_str = str(st.step_id) if st.step_id else None
        key = sid_str or st.step_name or "unknown"
        old_entry = old_step_stats_map.get(key)
        inferred_wall_ms = None
        if old_entry and old_entry.get("tps") and old_entry.get("count"):
            try:
                inferred_wall_ms = round((old_entry["count"] / old_entry["tps"]) * 1000)
            except Exception:
                inferred_wall_ms = None
        g = groups.setdefault(key, {
            "step_id": sid_str,
            "step_name": st.step_name,
            "durations": [],
            "passed": 0,
            "failed": 0,
            "manually_debugged_count": 0,
            "ttfb_list": [],
            "ttc_list": [],
            "token_speed_list": [],
            "wall_ms": inferred_wall_ms,
        })
        dur = st.duration_ms or 0
        g["durations"].append(dur)
        if _status_str(st.status) == "passed":
            g["passed"] += 1
        else:
            g["failed"] += 1
        if bool(st.manually_debugged):
            g["manually_debugged_count"] += 1
        resp_data = st.response_data or {}
        if isinstance(resp_data, dict) and resp_data.get("ttfb_ms") is not None:
            g["ttfb_list"].append(resp_data["ttfb_ms"])
            g["ttc_list"].append(resp_data.get("ttc_ms", dur))
            if resp_data.get("token_speed") is not None:
                g["token_speed_list"].append(resp_data["token_speed"])

    new_step_stats: list[dict[str, Any]] = []
    for g in groups.values():
        durations = sorted(g["durations"])
        count = len(durations)
        wall_ms = g["wall_ms"] if g["wall_ms"] else total_wall_ms
        wall_seconds = wall_ms / 1000 if wall_ms else 0
        is_stream = bool(g["ttfb_list"])
        entry: dict[str, Any] = {
            "step_id": g["step_id"],
            "step_name": g["step_name"],
            "is_stream": is_stream,
            "count": count,
            "passed": g["passed"],
            "failed": g["failed"],
            "manually_debugged": g["manually_debugged_count"] > 0,
            "manually_debugged_count": g["manually_debugged_count"],
            "success_rate": round(g["passed"] / count * 100, 2) if count else 0,
            "tps": round(count / wall_seconds, 2) if wall_seconds > 0 else 0,
            "avg_ms": round(sum(durations) / count) if count else 0,
            "min_ms": durations[0] if durations else 0,
            "max_ms": durations[-1] if durations else 0,
            "p90_ms": ExecutionEngine._percentile(durations, 90),
            "p95_ms": ExecutionEngine._percentile(durations, 95),
            "p99_ms": ExecutionEngine._percentile(durations, 99),
        }
        if is_stream:
            ttfb_sorted = sorted(g["ttfb_list"])
            entry["avg_ttfb_ms"] = round(sum(ttfb_sorted) / len(ttfb_sorted))
            entry["p95_ttfb_ms"] = ExecutionEngine._percentile(ttfb_sorted, 95)
            entry["avg_ttc_ms"] = round(sum(g["ttc_list"]) / len(g["ttc_list"])) if g["ttc_list"] else None
            entry["avg_token_speed"] = (
                round(sum(g["token_speed_list"]) / len(g["token_speed_list"]), 2)
                if g["token_speed_list"] else None
            )
        new_step_stats.append(entry)

    all_durations = sorted([(s.duration_ms or 0) for s in step_rows])
    total_steps = len(step_rows)
    passed_steps = sum(1 for s in step_rows if _status_str(s.status) == "passed")
    failed_steps = total_steps - passed_steps
    manual_override_count = sum(1 for s in step_rows if bool(s.manually_debugged))
    has_manual_override = manual_override_count > 0

    wall_seconds_overall = total_wall_ms / 1000 if total_wall_ms else 0
    new_overall_perf_stats = {
        "total_requests": total_steps,
        "passed": passed_steps,
        "failed": failed_steps,
        "success_rate": round(passed_steps / total_steps * 100, 2) if total_steps else 0,
        "tps": round(total_steps / wall_seconds_overall, 2) if wall_seconds_overall > 0 else 0,
        "avg_ms": round(sum(all_durations) / total_steps) if total_steps else 0,
        "min_ms": all_durations[0] if all_durations else 0,
        "max_ms": all_durations[-1] if all_durations else 0,
        "p90_ms": ExecutionEngine._percentile(all_durations, 90),
        "p95_ms": ExecutionEngine._percentile(all_durations, 95),
        "p99_ms": ExecutionEngine._percentile(all_durations, 99),
    }

    total_scenarios = len(scen_rows) or execution.total_scenarios
    passed_scenarios = sum(1 for sc in scen_rows if _status_str(sc.status) == "passed") if scen_rows else execution.passed_scenarios
    failed_scenarios = (total_scenarios - passed_scenarios) if scen_rows else execution.failed_scenarios

    execution.total_steps = total_steps
    execution.passed_steps = passed_steps
    execution.failed_steps = failed_steps
    execution.total_scenarios = total_scenarios
    execution.passed_scenarios = passed_scenarios
    execution.failed_scenarios = failed_scenarios
    if total_steps > 0:
        execution.status = "passed" if failed_steps == 0 else "failed"
        if failed_steps == 0:
            execution.error_message = None

    report_data["step_stats"] = new_step_stats
    report_data["overall_perf_stats"] = new_overall_perf_stats
    report_data["has_manual_override"] = has_manual_override
    report_data["manual_override_count"] = manual_override_count
    if isinstance(report_data.get("summary"), dict):
        report_data["summary"].update({
            "total_scenarios": total_scenarios,
            "passed_scenarios": passed_scenarios,
            "failed_scenarios": failed_scenarios,
            "total_steps": total_steps,
            "passed_steps": passed_steps,
            "failed_steps": failed_steps,
            "pass_rate": round(passed_steps / total_steps * 100, 2) if total_steps > 0 else 0,
            "has_manual_override": has_manual_override,
            "manual_override_count": manual_override_count,
        })
    execution.report_data = report_data
    flag_modified(execution, "report_data")
    await db.flush()
    return await build_execution_report_data(db, str(execution.id))


async def build_execution_report_data(db: AsyncSession, execution_id: str) -> dict[str, Any] | None:
    """
    测试报告:域名 + 开始/结束时间 + 总用例数/通过率 + 按接口统计(含P90/95/99)。
    压测模式额外算 TPS/RT 趋势(按秒分桶查 step_executions 的完成时间)，
    和执行时采样好的并发数趋势(report_data.concurrency_samples)对齐合并成一条时间轴。
    数据驱动模式额外带上这次执行实际用过的数据行(report_data.data_rows)。

    抽成独立函数(不依赖 FastAPI Depends)是因为 AI 报告后台生成任务用的是独立
    async_session_factory() session,不经过 FastAPI 请求依赖注入,需要能直接传 db 调用。
    返回 None 表示 execution_id 不存在。
    """
    result = await db.execute(
        select(TestExecution)
        .options(
            selectinload(TestExecution.environment),
            selectinload(TestExecution.plan),
            selectinload(TestExecution.scenario),
        )
        .where(TestExecution.id == uuid.UUID(execution_id))
    )
    execution = result.scalar_one_or_none()
    if not execution:
        return None

    env_snapshot = execution.environment_snapshot or {}
    # 域名没有专门的结构化字段,约定从环境变量快照里按常见 key 名取
    domain = (
        env_snapshot.get("base_url") or env_snapshot.get("domain")
        or env_snapshot.get("host") or env_snapshot.get("api_base_url")
    )

    report_data = execution.report_data or {}

    trend: list[dict[str, Any]] = []
    if execution.test_mode == "perf_test" and execution.started_at:
        rows = (await db.execute(
            select(StepExecution.created_at, StepExecution.duration_ms)
            .join(IterationExecution, StepExecution.iteration_execution_id == IterationExecution.id)
            .join(ScenarioExecution, IterationExecution.scenario_execution_id == ScenarioExecution.id)
            .where(ScenarioExecution.execution_id == uuid.UUID(execution_id))
        )).all()

        buckets: dict[int, dict[str, int]] = {}
        for created_at, duration_ms in rows:
            t = int((created_at - execution.started_at).total_seconds())
            b = buckets.setdefault(t, {"count": 0, "total_ms": 0})
            b["count"] += 1
            b["total_ms"] += duration_ms or 0

        concurrency_by_t = {
            int(round(s["t"])): s["concurrency"] for s in report_data.get("concurrency_samples", [])
        }
        max_t = max([*buckets.keys(), *concurrency_by_t.keys()], default=-1)
        last_concurrency = 0
        for t in range(0, max_t + 1):
            b = buckets.get(t, {"count": 0, "total_ms": 0})
            if t in concurrency_by_t:
                last_concurrency = concurrency_by_t[t]
            trend.append({
                "t": t,
                "tps": b["count"],
                "rt_avg_ms": round(b["total_ms"] / b["count"]) if b["count"] else 0,
                "concurrency": last_concurrency,
            })

    # 报告标题:场景执行 -> 场景名;计划执行 -> 计划名 + 场景数/单接口用例数
    # (计划可以同时包含场景和单接口用例,数量需要分开写清楚,不能笼统写"N项")
    if execution.scenario_id:
        report_title = execution.scenario.name if execution.scenario else "未知场景"
        title_detail = None
    elif execution.plan_id:
        report_title = execution.plan.name if execution.plan else "未知计划"
        items = (
            await db.execute(select(PlanItem).where(PlanItem.plan_id == execution.plan_id))
        ).scalars().all()
        scenario_count = sum(1 for item in items if item.item_type == "scenario")
        single_api_count = sum(1 for item in items if item.item_type == "single_api")
        title_detail = f"包含 {scenario_count} 个场景、{single_api_count} 个单接口用例"
    else:
        report_title = "未知"
        title_detail = None

    # 失败根因:step_stats 只有聚合的失败次数,没有"为什么失败"。这里把非 passed 的
    # step 的 error_message/assertions_result(具体哪个断言、期望值vs实际值)取出来,
    # 按"接口名+错误信息+失败断言"去重(压测/DDT模式同一个原因可能重复失败几十上百次,
    # 不去重的话报告数据会被灌满重复内容),每种失败模式只保留一条 + 出现次数。
    failure_rows = (await db.execute(
        select(StepExecution.step_name, StepExecution.status, StepExecution.error_message, StepExecution.assertions_result)
        .join(IterationExecution, StepExecution.iteration_execution_id == IterationExecution.id)
        .join(ScenarioExecution, IterationExecution.scenario_execution_id == ScenarioExecution.id)
        .where(ScenarioExecution.execution_id == uuid.UUID(execution_id), StepExecution.status != "passed")
    )).all()

    failure_groups: dict[str, dict[str, Any]] = {}
    for step_name, step_status, error_message, assertions_result in failure_rows:
        failed_assertions = [a for a in (assertions_result or []) if not a.get("passed", True)]
        key = json.dumps([step_name, step_status, error_message, failed_assertions], sort_keys=True, ensure_ascii=False)
        if key not in failure_groups:
            failure_groups[key] = {
                "step_name": step_name,
                "status": step_status,
                "error_message": error_message,
                "failed_assertions": failed_assertions,
                "occurrence_count": 0,
            }
        failure_groups[key]["occurrence_count"] += 1

    # 人工调试修改过的步骤明细(报告页展示「人工改过」标记与明细用)
    manual_rows = (await db.execute(
        select(StepExecution, User.username, User.full_name)
        .join(IterationExecution, StepExecution.iteration_execution_id == IterationExecution.id)
        .join(ScenarioExecution, IterationExecution.scenario_execution_id == ScenarioExecution.id)
        .outerjoin(User, User.id == StepExecution.debugged_by_id)
        .where(
            ScenarioExecution.execution_id == uuid.UUID(execution_id),
            StepExecution.manually_debugged.is_(True),
        )
        .order_by(StepExecution.debugged_at.desc().nullslast(), StepExecution.created_at.asc())
    )).all()

    manual_overrides: list[dict[str, Any]] = []
    manual_by_step_key: dict[str, int] = {}
    for st, u_name, u_full in manual_rows:
        sid_str = str(st.step_id) if st.step_id else None
        s_key = sid_str or st.step_name or "unknown"
        manual_by_step_key[s_key] = manual_by_step_key.get(s_key, 0) + 1
        manual_overrides.append({
            "step_execution_id": str(st.id),
            "step_id": sid_str,
            "step_name": st.step_name,
            "status": st.status.value if hasattr(st.status, "value") else st.status,
            "original_status": st.original_status,
            "original_error_message": st.original_error_message,
            "debugged_by_id": str(st.debugged_by_id) if st.debugged_by_id else None,
            "debugged_by_name": (u_full or u_name) if (u_full or u_name) else None,
            "debugged_at": st.debugged_at.isoformat() if st.debugged_at else None,
        })

    step_stats_out: list[dict[str, Any]] = []
    for st_entry in (report_data.get("step_stats", []) or []):
        entry_copy = dict(st_entry)
        s_key = str(entry_copy.get("step_id") or entry_copy.get("step_name") or "unknown")
        cnt = manual_by_step_key.get(s_key, entry_copy.get("manually_debugged_count", 0))
        entry_copy["manually_debugged"] = bool(cnt > 0 or entry_copy.get("manually_debugged"))
        entry_copy["manually_debugged_count"] = cnt
        step_stats_out.append(entry_copy)

    return {
        "id": str(execution.id),
        "report_title": report_title,
        "report_title_detail": title_detail,
        "test_mode": execution.test_mode,
        # 压测模式(link/individual):跟 report_title 一样直接读关联场景的当前配置,
        # 不做执行时快照——场景执行完之后一般不会再改压测模式,足够report展示用
        "perf_mode": execution.scenario.perf_mode if execution.scenario_id and execution.scenario else None,
        "status": execution.status,
        "domain": domain,
        "environment_name": execution.environment.name if execution.environment else None,
        "started_at": execution.started_at.isoformat() if execution.started_at else None,
        "finished_at": execution.finished_at.isoformat() if execution.finished_at else None,
        "duration_ms": execution.duration_ms,
        "total_steps": execution.total_steps,
        "passed_steps": execution.passed_steps,
        "failed_steps": execution.failed_steps,
        "pass_rate": round(execution.passed_steps / execution.total_steps * 100, 2) if execution.total_steps else 0,
        "avg_iteration_duration_ms": execution.avg_iteration_duration_ms,
        # 按用例(接口步骤)/接口URL去重的数量,不受 DDT 多行数据、压测多轮迭代影响；
        # 老执行记录的 report_data 里没有这两个字段,前端拿到 None 时自行回退到 total_steps
        "case_count": report_data.get("case_count"),
        "interface_count": report_data.get("interface_count"),
        "step_stats": step_stats_out,
        "overall_perf_stats": report_data.get("overall_perf_stats"),
        "data_rows": report_data.get("data_rows", []),
        "trend": trend,
        "failures": list(failure_groups.values()),
        "has_manual_override": len(manual_overrides) > 0 or bool(report_data.get("has_manual_override", False)),
        "manual_override_count": len(manual_overrides) or int(report_data.get("manual_override_count", 0)),
        "manual_overrides": manual_overrides,
    }


@router.get("/{execution_id}/report")
async def get_execution_report(
    execution_id: str,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    data = await build_execution_report_data(db, execution_id)
    if data is None:
        raise HTTPException(status_code=404, detail="执行记录不存在")
    return data


class AiReportGenerateRequest(BaseModel):
    model_id: str
    prompt_content: str


async def build_ai_report_display_name(db: AsyncSession, execution_id: str) -> str:
    """
    统一"接口测试报告"命名规则:接口测试报告_对应场景或计划名称_日期时分秒_任务ID前5位
    （各段之间用下划线分隔，避免几段文字连在一起分不清边界）。
    下载文件名(download_ai_report)和在线查看网页标题(写进HTML的<title>)都调这一个
    函数,保证两处看到的名字完全一致,不是各自拼一遍容易走样。
    """
    result = await db.execute(
        select(TestExecution)
        .options(selectinload(TestExecution.scenario), selectinload(TestExecution.plan))
        .where(TestExecution.id == uuid.UUID(execution_id))
    )
    execution = result.scalar_one_or_none()
    if not execution:
        return f"接口测试报告_{execution_id[:5]}"

    if execution.scenario_id:
        name_part = execution.scenario.name if execution.scenario else "未知场景"
    elif execution.plan_id:
        name_part = execution.plan.name if execution.plan else "未知计划"
    else:
        name_part = "未知任务"
    # 场景/计划名称是用户随便起的,可能带文件名非法字符(比如 / \ : 等),清理成下划线,
    # 避免下载文件名/HTML title里混入这些字符
    safe_name_part = re.sub(r'[\\/:*?"<>|]', "_", name_part)

    dt = execution.started_at or execution.created_at or datetime.utcnow()
    date_str = dt.strftime("%Y%m%d%H%M%S")
    short_id = execution_id[:5]

    return f"接口测试报告_{safe_name_part}_{date_str}_{short_id}"


def _inject_report_title(html: str, display_name: str) -> str:
    """
    AI生成的HTML报告正文里可能带<title>也可能不带,统一改成 build_ai_report_display_name
    算出来的名字——在线查看(分享链接直接返回文件,浏览器标签页标题读的就是这个<title>)
    跟下载文件名用同一个名字,不会对不上。
    """
    escaped = display_name.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    if re.search(r"<title>.*?</title>", html, flags=re.IGNORECASE | re.DOTALL):
        return re.sub(r"<title>.*?</title>", f"<title>{escaped}</title>", html, count=1, flags=re.IGNORECASE | re.DOTALL)
    if re.search(r"<head[^>]*>", html, flags=re.IGNORECASE):
        return re.sub(r"(<head[^>]*>)", rf"\1<title>{escaped}</title>", html, count=1, flags=re.IGNORECASE)
    # 连<head>都没有(极端情况,AI没按标准HTML文档格式输出),直接在最前面拼一个极简head
    return f"<head><title>{escaped}</title></head>{html}"


async def generate_ai_report_async(ai_report_id: str, execution_id: str, model_id: str, prompt_content: str):
    """后台任务:独立 session,不经过 FastAPI 请求依赖注入(避免占用请求周期,LLM调用可能耗时超过
    gunicorn worker 120秒超时,必须异步跑,不能同步等待返回给前端)。"""
    async with async_session_factory() as session:
        ai_report = await session.get(AiReport, uuid.UUID(ai_report_id))
        if not ai_report:
            return
        ai_report.status = "generating"
        ai_report.started_at = datetime.utcnow()
        await session.commit()

        try:
            report_data = await build_execution_report_data(session, execution_id)
            sanitized = sanitize_report_data(report_data or {})
            capped = cap_report_data_for_ai(sanitized)
            html = await generate_html_report(prompt_content, capped, model_id)
            display_name = await build_ai_report_display_name(session, execution_id)
            html = _inject_report_title(html, display_name)
            file_path = os.path.join(AI_REPORT_DIR, f"{ai_report_id}.html")
            with open(file_path, "w", encoding="utf-8") as f:
                f.write(html)
            # AI 原稿备份:与当前文件同目录、.original.html 后缀,供「一键还原 AI 原稿」使用。
            # 重新生成即覆盖原稿(新 AI 输出就是新原稿),不保留历史版本。
            original_path = os.path.join(AI_REPORT_DIR, f"{ai_report_id}.original.html")
            with open(original_path, "w", encoding="utf-8") as f:
                f.write(html)
            ai_report.status = "completed"
            ai_report.file_path = file_path
            ai_report.error_message = None
            ai_report.finished_at = datetime.utcnow()
        except Exception as e:
            ai_report.status = "failed"
            ai_report.error_message = str(e)
            ai_report.finished_at = datetime.utcnow()
        await session.commit()


@router.post("/{execution_id}/ai-report")
async def trigger_ai_report(
    execution_id: str,
    data: AiReportGenerateRequest,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """触发AI分析生成HTML报告。异步后台任务+前端轮询状态,不同步等待
    (LLM调用可能耗时超过gunicorn worker 120秒超时)。"""
    execution = await db.get(TestExecution, uuid.UUID(execution_id))
    if not execution:
        raise HTTPException(status_code=404, detail="执行记录不存在")
    if execution.status in ("pending", "running"):
        raise HTTPException(status_code=400, detail="执行尚未结束,不能生成AI报告")

    result = await db.execute(select(AiReport).where(AiReport.execution_id == uuid.UUID(execution_id)))
    ai_report = result.scalar_one_or_none()
    if ai_report and ai_report.status == "generating":
        raise HTTPException(status_code=400, detail="AI报告正在生成中,请稍候")

    if ai_report:
        ai_report.status = "pending"
        ai_report.error_message = None
    else:
        ai_report = AiReport(execution_id=uuid.UUID(execution_id), status="pending")
        db.add(ai_report)
    await db.commit()
    await db.refresh(ai_report)

    background_tasks.add_task(
        generate_ai_report_async, str(ai_report.id), execution_id, data.model_id, data.prompt_content
    )
    return {"status": "pending"}


def _ai_report_share_url(share_token: str) -> str:
    """拼绝对地址,不能只返回 /api/v1/public/ai-reports/{token} 这种相对路径——
    真实事故复盘：这个链接是"免登录分享链接"(见 app/api/v1/public.py),前端原来拿
    window.location.origin 去拼它，接口测试页面搬进 ai-work-testing 之后是嵌在
    webtmux 里跑的，window.location.origin 变成了 webtmux 自己的地址（比如
    172.16.14.202:8721），跟这个域名压根没有 AI-TestOps 的路由，分享链接直接失效。
    分享链接指向哪里跟"这个按钮是从哪个页面点的"无关，只取决于 AI-TestOps 自己真实
    对外可达的地址，所以改成后端用 settings.frontend_url（本来就是"生成跳转到前端
    的点击链接"用的配置）拼好绝对地址下发，前端不用也不该再自己拼一遍。"""
    base = settings.frontend_url.rstrip("/") if settings.frontend_url else ""
    return f"{base}/api/v1/public/ai-reports/{share_token}"


def _ai_report_original_path(ai_report_id) -> str:
    """AI 原稿文件路径（一键还原用）：与当前文件同目录、.original.html 后缀。"""
    return os.path.join(AI_REPORT_DIR, f"{ai_report_id}.original.html")


@router.get("/{execution_id}/ai-report")
async def get_ai_report_status(
    execution_id: str,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    result = await db.execute(select(AiReport).where(AiReport.execution_id == uuid.UUID(execution_id)))
    ai_report = result.scalar_one_or_none()
    if not ai_report:
        return {"exists": False}
    # display_name 只在生成完成时才需要给前端拼下载文件名用,跟 download 接口的
    # Content-Disposition 用同一个 build_ai_report_display_name,避免前端自己再拼一遍
    # 拼出不一样的名字——之前就是因为前端自己硬编码了旧格式的名字,没读这个字段
    display_name = await build_ai_report_display_name(db, execution_id) if ai_report.status == "completed" else None
    return {
        "exists": True,
        "status": ai_report.status,
        "error_message": ai_report.error_message,
        "share_token": ai_report.share_token,
        "share_url": _ai_report_share_url(ai_report.share_token) if ai_report.share_token else None,
        "display_name": display_name,
    }


@router.get("/{execution_id}/ai-report/download")
async def download_ai_report(
    execution_id: str,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    result = await db.execute(select(AiReport).where(AiReport.execution_id == uuid.UUID(execution_id)))
    ai_report = result.scalar_one_or_none()
    if not ai_report or ai_report.status != "completed" or not ai_report.file_path:
        raise HTTPException(status_code=404, detail="报告不存在或尚未生成完成")
    display_name = await build_ai_report_display_name(db, execution_id)
    return FileResponse(ai_report.file_path, media_type="text/html", filename=f"{display_name}.html")


@router.post("/{execution_id}/ai-report/share")
async def share_ai_report(
    execution_id: str,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    result = await db.execute(select(AiReport).where(AiReport.execution_id == uuid.UUID(execution_id)))
    ai_report = result.scalar_one_or_none()
    if not ai_report or ai_report.status != "completed":
        raise HTTPException(status_code=400, detail="报告尚未生成完成,不能分享")
    if not ai_report.share_token:
        ai_report.share_token = secrets.token_urlsafe(32)
        await db.commit()
    return {"share_token": ai_report.share_token, "share_url": _ai_report_share_url(ai_report.share_token)}


@router.post("/{execution_id}/ai-report/unshare")
async def unshare_ai_report(
    execution_id: str,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """撤销分享:清空 share_token(不是加一个 revoked 布尔位),旧 token 字符串本身
    不再对应任何记录,避免"复用同一个已泄露过的token重新分享"这种设计缺陷。"""
    result = await db.execute(select(AiReport).where(AiReport.execution_id == uuid.UUID(execution_id)))
    ai_report = result.scalar_one_or_none()
    if ai_report:
        ai_report.share_token = None
        await db.commit()
    return {"message": "已撤销分享"}


class AiReportContentUpdate(BaseModel):
    html: str = Field(..., description="编辑后的完整 HTML 内容")


@router.get("/{execution_id}/ai-report/content")
async def get_ai_report_content(
    execution_id: str,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """读取 AI 报告的当前 HTML 内容(编辑用)。返回 can_restore 告诉前端当前是否可一键还原。"""
    result = await db.execute(select(AiReport).where(AiReport.execution_id == uuid.UUID(execution_id)))
    ai_report = result.scalar_one_or_none()
    if (
        not ai_report
        or ai_report.status != "completed"
        or not ai_report.file_path
        or not os.path.exists(ai_report.file_path)
    ):
        raise HTTPException(status_code=404, detail="报告不存在或尚未生成完成")
    with open(ai_report.file_path, "r", encoding="utf-8") as f:
        html = f.read()
    return {
        "html": html,
        "is_shared": bool(ai_report.share_token),
        "can_restore": os.path.exists(_ai_report_original_path(ai_report.id)),
    }


@router.put("/{execution_id}/ai-report/content")
async def save_ai_report_content(
    execution_id: str,
    data: AiReportContentUpdate,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """人工编辑后保存:原地覆盖同一个 file_path。share_token 不变,分享链接(每次请求
    重新读 file_path)自动看到改后内容,所以不需要改 DB,也不需要重新分享。"""
    result = await db.execute(select(AiReport).where(AiReport.execution_id == uuid.UUID(execution_id)))
    ai_report = result.scalar_one_or_none()
    if (
        not ai_report
        or ai_report.status != "completed"
        or not ai_report.file_path
        or not os.path.exists(ai_report.file_path)
    ):
        raise HTTPException(status_code=404, detail="报告不存在或尚未生成完成")

    # 首次编辑懒备份:老报告生成时还没有原稿备份这个功能,靠这一次懒备份也能拿到原稿,
    # 之后「一键还原」才有东西可还原。
    original_path = _ai_report_original_path(ai_report.id)
    if os.path.exists(ai_report.file_path) and not os.path.exists(original_path):
        shutil.copyfile(ai_report.file_path, original_path)

    with open(ai_report.file_path, "w", encoding="utf-8") as f:
        f.write(data.html)
    return {
        "is_shared": bool(ai_report.share_token),
        "can_restore": os.path.exists(original_path),
    }


@router.post("/{execution_id}/ai-report/restore")
async def restore_ai_report_content(
    execution_id: str,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """一键还原 AI 原稿:用 .original.html 覆盖当前文件,分享链接同样自动更新。"""
    result = await db.execute(select(AiReport).where(AiReport.execution_id == uuid.UUID(execution_id)))
    ai_report = result.scalar_one_or_none()
    if (
        not ai_report
        or ai_report.status != "completed"
        or not ai_report.file_path
        or not os.path.exists(ai_report.file_path)
    ):
        raise HTTPException(status_code=404, detail="报告不存在或尚未生成完成")

    original_path = _ai_report_original_path(ai_report.id)
    if not os.path.exists(original_path):
        raise HTTPException(status_code=400, detail="没有可还原的 AI 原稿")
    shutil.copyfile(original_path, ai_report.file_path)
    return {"message": "已还原 AI 原稿"}


# ============== 执行自愈 (Self-Healing) ==============
# 场景/计划执行失败后,AI诊断失败原因并提出候选补丁,人工审批合并后写回
# TestStep.step_config。人工审批是唯一最后防线,所有写库动作只在 /approve 时发生,
# 诊断(/diagnose)、验证(/verify)本身都不修改任何现有数据。

class SelfHealingDiagnoseRequest(BaseModel):
    model_id: str
    scenario_id: str | None = Field(default=None, description="计划执行需要显式传具体场景id;单场景执行不传则用execution.scenario_id")
    step_ids: list[str] | None = Field(default=None, description="不传则对本次执行所有失败步骤联合诊断")
    prompt_content: str | None = Field(default=None, description="前端预览/编辑过的提示词内容,不传则用数据库里type=self_healing_diagnose的系统默认模板")


class SelfHealingVerifyRequest(BaseModel):
    step_overrides: dict[str, dict[str, Any]] = Field(
        description="{step_id: {step_config?, assertions?, extractors?}},三个key按需提供,不提供的保留原值;"
                    "update_request_field类补丁改step_config,update_assertion类改assertions,add_extract类改extractors"
    )


class SelfHealingApproveRequest(BaseModel):
    step_overrides: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        description="{step_id: {step_config?, assertions?, extractors?}},更新已有步骤,三个key按需提供"
    )
    new_steps: list[dict[str, Any]] = Field(default_factory=list, description="add_setup_step类补丁需要新增的步骤定义")
    deleted_step_ids: list[str] = Field(default_factory=list, description="delete_case类补丁要删除的步骤id")
    change_summary: str | None = None


class SelfHealingSyncAssetRequest(BaseModel):
    asset_updates: dict[str, dict[str, Any]] = Field(description="{asset_id: 要写回的config}")


def _step_to_engine_dict(s: TestStep) -> dict[str, Any]:
    config = {**(s.step_config or {})}
    if getattr(s, "element_id", None):
        config["element_id"] = str(s.element_id)
    return {
        "id": str(s.id),
        "name": s.name,
        "step_type": s.step_type,
        "step_config": config,
        "extractors": s.extractors,
        "assertions": s.assertions,
        "pre_script": s.pre_script,
        "post_script": s.post_script,
        "is_enabled": s.is_enabled,
        "is_run_once": s.is_run_once,
        "timeout_seconds": s.timeout_seconds,
        "asset_id": str(s.asset_id) if getattr(s, "asset_id", None) else None,
    }


async def _load_scenario_with_steps(db: AsyncSession, scenario_id: str) -> TestScenario:
    result = await db.execute(
        select(TestScenario).options(selectinload(TestScenario.steps)).where(TestScenario.id == uuid.UUID(scenario_id))
    )
    scenario = result.scalar_one_or_none()
    if not scenario:
        raise HTTPException(status_code=404, detail="场景不存在")
    return scenario


async def _diagnose_core(
    db: AsyncSession,
    execution_id: str,
    scenario_id: str,
    target_step_ids: list[str] | None,
    model_id: str,
    prompt_content: str | None = None,
) -> dict[str, Any]:
    """
    纯诊断计算:查失败步骤 + AI联合诊断 + 跨会话拒绝集过滤,不落库(调用方决定怎么持久化)。
    这一步会真正调用LLM,耗时可能超过前端默认30s axios超时、甚至逼近gunicorn worker
    120s超时(尤其推理模型的思维链会拉长耗时)——调用方必须走后台任务,不能在请求-响应
    周期里同步等这个函数跑完(参照 generate_ai_report_async 的既有教训)。
    """
    execution = await db.get(TestExecution, uuid.UUID(execution_id))
    scenario = await _load_scenario_with_steps(db, scenario_id)
    scenario_steps = [_step_to_engine_dict(s) for s in sorted(scenario.steps, key=lambda x: x.order_index)]

    query = (
        select(StepExecution)
        .join(IterationExecution, StepExecution.iteration_execution_id == IterationExecution.id)
        .join(ScenarioExecution, IterationExecution.scenario_execution_id == ScenarioExecution.id)
        .where(
            ScenarioExecution.execution_id == uuid.UUID(execution_id),
            StepExecution.status != "passed",
            StepExecution.step_id.isnot(None),
        )
    )
    if target_step_ids:
        query = query.where(StepExecution.step_id.in_([uuid.UUID(sid) for sid in target_step_ids]))
    failed_rows = (await db.execute(query)).scalars().all()

    if not failed_rows:
        raise HTTPException(status_code=400, detail="没有找到失败的步骤,无法诊断")

    # 同一 step_id 在DDT/压测多轮里可能失败多次,按 step_id 去重,只取第一条代表性证据
    step_type_by_id = {str(s.id): s.step_type for s in scenario.steps}
    seen_step_ids: set[str] = set()
    failures: list[dict[str, Any]] = []
    for r in failed_rows:
        sid = str(r.step_id)
        if sid in seen_step_ids:
            continue
        seen_step_ids.add(sid)
        failures.append({
            "step_id": sid,
            "step_name": r.step_name,
            "step_type": step_type_by_id.get(sid),
            "error_message": r.error_message,
            "request_data": r.request_data,
            "response_data": r.response_data,
            "failed_assertions": [a for a in (r.assertions_result or []) if not a.get("passed", True)],
        })

    runtime_vars: dict[str, Any] | None = None
    preset_scripts: list[dict[str, Any]] | None = None
    data_pool: dict[str, Any] | None = None

    if scenario.category != "ui":
        if execution:
            from app.services.api_test.env_space import unmask_snapshot
            runtime_vars = await unmask_snapshot(
                db, execution.environment_snapshot, execution.environment_id,
                space=scenario.space, owner_id=scenario.owner_id, user=None,
            )
        from app.models.api_preset_script import ApiPresetScript
        from app.services.api_test.ai_auto_tester import _harvest_data_pool

        preset_rows = (
            await db.execute(
                select(ApiPresetScript).where(
                    ApiPresetScript.space == scenario.space,
                    ApiPresetScript.script_type == "pre",
                    ApiPresetScript.is_deleted == False,  # noqa: E712
                )
            )
        ).scalars().all()
        preset_scripts = [
            {
                "id": str(p.id),
                "name": p.name,
                "description": p.description,
                "content": p.content or "",
            }
            for p in preset_rows
            if scenario.space != "dev" or not scenario.owner_id or p.owner_id in (scenario.owner_id, None)
        ]

        # 收集同一次执行里已通过步骤的响应字段作为真实数据池，辅助 AI 做下游参数/提取器自愈
        passed_rows = (
            await db.execute(
                select(StepExecution)
                .join(IterationExecution, StepExecution.iteration_execution_id == IterationExecution.id)
                .join(ScenarioExecution, IterationExecution.scenario_execution_id == ScenarioExecution.id)
                .where(
                    ScenarioExecution.execution_id == uuid.UUID(execution_id),
                    ScenarioExecution.scenario_id == scenario.id,
                    StepExecution.status == "passed",
                )
                .limit(100)
            )
        ).scalars().all()
        harvested_pool: dict[str, Any] = {}
        for pr in passed_rows:
            if isinstance(pr.response_data, dict):
                _harvest_data_pool(pr.response_data.get("body"), harvested_pool)
        data_pool = harvested_pool or None

    diagnoses = await self_healing.diagnose_and_propose_patches(
        failures,
        scenario_steps,
        model_id,
        prompt_content,
        env_vars=runtime_vars,
        preset_scripts=preset_scripts,
        data_pool=data_pool,
        global_vars_for_sandbox=runtime_vars,
    )

    patch_keys = {
        d["step_id"]: self_healing.make_patch_key(d["step_id"], d.get("patch"))
        for d in diagnoses if d.get("patch")
    }
    rejected_keys = await self_healing.check_reject_history(db, list(patch_keys.values()))
    for d in diagnoses:
        sid = d["step_id"]
        if sid in patch_keys and patch_keys[sid] in rejected_keys:
            d["patch"] = None
            d["suggested_draft"] = None
            d["auto_verified"] = False
            d["evidence"] = (d.get("evidence") or "") + "（此补丁此前已被人工拒绝过,本轮不再建议）"

    distinct_types = {d["failure_type"] for d in diagnoses}
    failure_type = next(iter(distinct_types)) if len(distinct_types) == 1 else "mixed"

    return {
        "target_step_ids": [d["step_id"] for d in diagnoses],
        "failure_type": failure_type,
        "diagnoses": diagnoses,
    }


async def _run_diagnosis(
    db: AsyncSession,
    execution_id: str,
    scenario_id: str,
    target_step_ids: list[str] | None,
    model_id: str,
    prompt_content: str | None = None,
) -> SelfHealingAttempt:
    """引擎钩子自动触发专用:本身已经在后台任务里跑(asyncio.create_task),不需要
    "先占位再补完"这套异步化,一次性诊断完直接建好attempt记录。"""
    result = await _diagnose_core(db, execution_id, scenario_id, target_step_ids, model_id, prompt_content)
    attempt = SelfHealingAttempt(
        execution_id=uuid.UUID(execution_id),
        target_step_ids=result["target_step_ids"],
        failure_type=result["failure_type"],
        patch_json={"diagnoses": result["diagnoses"]},
        status="pending",
        # target_step_ids 参数为空/None 表示"没有指定具体步骤",即对本次执行所有失败步骤
        # 联合诊断——引擎钩子自动触发走的就是这条路径,永远是全量诊断,不是针对单个步骤
        is_batch=not target_step_ids,
    )
    db.add(attempt)
    await db.commit()
    await db.refresh(attempt)
    try:
        from app.modules.ai_platform.facade import ai_service
        await ai_service.notify_self_healing_ready(db, attempt)
    except Exception as notify_err:
        print(f"自愈私聊审批卡片推送跳过: {notify_err}")
    return attempt


async def _finish_diagnosis(
    db: AsyncSession,
    attempt_id: uuid.UUID,
    execution_id: str,
    scenario_id: str,
    target_step_ids: list[str] | None,
    model_id: str,
    prompt_content: str | None = None,
):
    """
    人工点"开始诊断"专用:/diagnose 端点已经先建好一条 status='diagnosing' 的占位记录并
    立即返回(避免前端HTTP请求同步等LLM调用),这个函数在后台任务里补完诊断结果,更新
    同一条记录,不新建。诊断失败(如AI调用异常)时把 status 置为 failed,附带错误信息,
    不是让前端一直转圈或吞掉异常。
    """
    attempt = await db.get(SelfHealingAttempt, attempt_id)
    if not attempt:
        return
    try:
        result = await _diagnose_core(db, execution_id, scenario_id, target_step_ids, model_id, prompt_content)
        attempt.target_step_ids = result["target_step_ids"]
        attempt.failure_type = result["failure_type"]
        attempt.patch_json = {"diagnoses": result["diagnoses"]}
        attempt.status = "pending"
    except Exception as e:
        attempt.status = "failed"
        attempt.patch_json = {"error": str(e)}
    await db.commit()
    if attempt.status in ("pending", "verified"):
        try:
            from app.modules.ai_platform.facade import ai_service
            await ai_service.notify_self_healing_ready(db, attempt)
        except Exception as notify_err:
            print(f"自愈私聊审批卡片推送跳过: {notify_err}")


async def run_self_healing_diagnosis_async(
    execution_id: str, scenario_id: str, model_id: str, prompt_content: str | None = None,
    step_ids: list[str] | None = None,
):
    """
    引擎钩子的自动触发入口:独立session,不复用请求session(参照generate_ai_report_async的模式)。
    model_id/prompt_content 由调用方(触发钩子处)从场景自身的 self_healing_model_id/
    self_healing_prompt_content 读出来直接传入——场景级显式绑定,不再依赖容易被忽略的
    全局"默认生成模型"配置(之前那套经常没人设置,导致开了自愈却在后台被静默跳过)。
    """
    async with async_session_factory() as session:
        try:
            await _run_diagnosis(session, execution_id, scenario_id, step_ids, model_id, prompt_content)
        except Exception as e:
            print(f"自愈诊断异常: {e}")
            import traceback
            traceback.print_exc()


async def run_self_healing_diagnosis_finish_async(
    attempt_id: str, execution_id: str, scenario_id: str, step_ids: list[str] | None, model_id: str,
    prompt_content: str | None = None,
):
    """人工诊断的后台补完任务:独立session,不复用请求session。"""
    async with async_session_factory() as session:
        try:
            await _finish_diagnosis(session, uuid.UUID(attempt_id), execution_id, scenario_id, step_ids, model_id, prompt_content)
        except Exception as e:
            print(f"自愈诊断异常: {e}")
            import traceback
            traceback.print_exc()


async def _resolve_step_and_execution_context(
    db: AsyncSession,
    execution_id: str,
    step_id: str,
    step_execution_id: str | None = None,
) -> tuple[TestExecution, StepExecution | None, IterationExecution | None, ScenarioExecution | None, TestStep | None, ApiAsset | None]:
    """
    统一解析执行记录下的步骤上下文：
    兼容传入 StepExecution.id 或 TestStep.id，兼容场景步骤、无资产自定义步骤、计划内单接口(single_api)。
    """
    from app.models.plan_item import PlanItem

    exec_uuid = safe_uuid(execution_id)
    if not exec_uuid:
        raise HTTPException(status_code=400, detail="无效的 execution_id")
    execution = await db.get(TestExecution, exec_uuid)
    if not execution:
        raise HTTPException(status_code=404, detail="执行记录不存在")

    step_exec: StepExecution | None = None
    iter_exec: IterationExecution | None = None
    scen_exec: ScenarioExecution | None = None

    target_se_uuid = safe_uuid(step_execution_id) if step_execution_id else None
    step_uuid = safe_uuid(step_id)

    if target_se_uuid:
        row = (await db.execute(
            select(StepExecution, IterationExecution, ScenarioExecution)
            .join(IterationExecution, StepExecution.iteration_execution_id == IterationExecution.id)
            .join(ScenarioExecution, IterationExecution.scenario_execution_id == ScenarioExecution.id)
            .where(
                ScenarioExecution.execution_id == exec_uuid,
                StepExecution.id == target_se_uuid,
            )
        )).first()
        if row:
            step_exec, iter_exec, scen_exec = row

    if not step_exec and step_uuid:
        # 1) 先把 step_id 当作 StepExecution.id 匹配（支持 single_api 等 step_id 为空的步骤）
        row = (await db.execute(
            select(StepExecution, IterationExecution, ScenarioExecution)
            .join(IterationExecution, StepExecution.iteration_execution_id == IterationExecution.id)
            .join(ScenarioExecution, IterationExecution.scenario_execution_id == ScenarioExecution.id)
            .where(
                ScenarioExecution.execution_id == exec_uuid,
                StepExecution.id == step_uuid,
            )
        )).first()
        if row:
            step_exec, iter_exec, scen_exec = row
        else:
            # 2) 再按 StepExecution.step_id == step_uuid 匹配（取最新一条）
            row = (await db.execute(
                select(StepExecution, IterationExecution, ScenarioExecution)
                .join(IterationExecution, StepExecution.iteration_execution_id == IterationExecution.id)
                .join(ScenarioExecution, IterationExecution.scenario_execution_id == ScenarioExecution.id)
                .where(
                    ScenarioExecution.execution_id == exec_uuid,
                    StepExecution.step_id == step_uuid,
                )
                .order_by(StepExecution.created_at.desc())
            )).first()
            if row:
                step_exec, iter_exec, scen_exec = row

    step: TestStep | None = None
    if step_exec and step_exec.step_id:
        step = await db.get(TestStep, step_exec.step_id)
    elif step_uuid:
        step = await db.get(TestStep, step_uuid)

    asset: ApiAsset | None = None
    if step and getattr(step, "asset_id", None):
        asset = await db.get(ApiAsset, step.asset_id)
    elif scen_exec and scen_exec.scenario_id is None and execution.plan_id:
        # 计划中的 single_api 项：按 order_index 找 PlanItem.item_id
        plan_item = (await db.execute(
            select(PlanItem).where(
                PlanItem.plan_id == execution.plan_id,
                PlanItem.item_type == "single_api",
                PlanItem.order_index == scen_exec.order_index,
            )
        )).scalar_one_or_none()
        if plan_item and plan_item.item_id:
            asset = await db.get(ApiAsset, plan_item.item_id)
        if not asset:
            # 兜底：按计划下所有 single_api 项匹配名称
            single_items = (await db.execute(
                select(PlanItem, ApiAsset)
                .join(ApiAsset, ApiAsset.id == PlanItem.item_id)
                .where(
                    PlanItem.plan_id == execution.plan_id,
                    PlanItem.item_type == "single_api",
                )
            )).all()
            for _, cand_asset in single_items:
                if step_exec and cand_asset.name == step_exec.step_name:
                    asset = cand_asset
                    break

    return execution, step_exec, iter_exec, scen_exec, step, asset


@router.get("/{execution_id}/steps/{step_id}/debug-context")
async def get_step_debug_context(
    execution_id: str,
    step_id: str,
    step_execution_id: str | None = None,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """
    结果详情页"内嵌调试"入口用:把步骤的当前配置 + 该次执行时的完整运行时变量上下文打包返回,
    支持场景步骤(有/无关联资产)、计划单接口(single_api)以及步骤已被删除时的执行快照回退。
    """
    from app.models.plan_item import PlanItem
    from app.services.api_test.env_space import unmask_snapshot

    execution, step_exec, iter_exec, scen_exec, step, asset = await _resolve_step_and_execution_context(
        db, execution_id, step_id, step_execution_id
    )
    if not step and not asset and not step_exec:
        raise HTTPException(status_code=404, detail="步骤不存在")

    # 解析所属空间与 owner_id 用于解密环境快照及前端空间上下文
    space = execution.space or "baseline"
    owner_id = None
    scenario: TestScenario | None = None
    if scen_exec and scen_exec.scenario_id:
        scenario = await db.get(TestScenario, scen_exec.scenario_id)
    elif step and step.scenario_id:
        scenario = await db.get(TestScenario, step.scenario_id)
    elif execution.scenario_id:
        scenario = await db.get(TestScenario, execution.scenario_id)

    if scenario:
        space = scenario.space or space
        owner_id = scenario.owner_id
    elif asset:
        space = asset.space or space
        owner_id = asset.owner_id
    elif execution.plan_id:
        plan = await db.get(TestPlan, execution.plan_id)
        if plan:
            space = plan.space or space
            owner_id = plan.owner_id

    # 1. 基础环境快照变量（有权限时还原掩码值）
    runtime_vars: dict[str, Any] = await unmask_snapshot(
        db,
        execution.environment_snapshot or {},
        execution.environment_id,
        space=space,
        owner_id=owner_id,
        user=user,
    )

    # 2. 合并场景级静态变量
    if scenario and scenario.variables:
        runtime_vars.update(scenario.variables)

    # 3. 合并计划项级覆盖变量 (PlanItem.override_variables)
    if execution.plan_id and scen_exec:
        plan_item = (await db.execute(
            select(PlanItem).where(
                PlanItem.plan_id == execution.plan_id,
                PlanItem.order_index == scen_exec.order_index,
            )
        )).scalar_one_or_none()
        if plan_item and plan_item.override_variables:
            runtime_vars.update(plan_item.override_variables)

    # 4. 合并同一 ScenarioExecution 下前置步骤及当前迭代在目标步骤之前的提取变量 + DDT 数据行
    if scen_exec and iter_exec:
        all_iters = (await db.execute(
            select(IterationExecution)
            .where(IterationExecution.scenario_execution_id == scen_exec.id)
            .order_by(IterationExecution.iteration_index.asc(), IterationExecution.created_at.asc())
        )).scalars().all()
        for it in all_iters:
            if it.id != iter_exec.id and it.iteration_index != 0:
                continue
            if it.id == iter_exec.id and it.data_row and isinstance(it.data_row, dict):
                runtime_vars.update(it.data_row)
            it_steps = (await db.execute(
                select(StepExecution)
                .where(StepExecution.iteration_execution_id == it.id)
                .order_by(StepExecution.created_at.asc())
            )).scalars().all()
            for se in it_steps:
                if it.id == iter_exec.id and step_exec and se.id == step_exec.id:
                    break
                if se.extracted_vars and isinstance(se.extracted_vars, dict):
                    runtime_vars.update(se.extracted_vars)

    # 构造 step 配置字典
    if step:
        step_dict = _step_to_engine_dict(step)
    elif asset:
        cfg = dict(asset.config or {})
        protocol = asset.protocol_type.value if hasattr(asset.protocol_type, "value") else (asset.protocol_type or "http")
        step_dict = {
            "id": str(step_exec.id) if step_exec else f"api-{asset.id}",
            "name": asset.name,
            "step_type": protocol,
            "step_config": cfg,
            "extractors": cfg.get("extractors") or [],
            "assertions": cfg.get("assertions") or [],
            "pre_script": cfg.get("pre_script") or "",
            "post_script": cfg.get("post_script") or "",
            "is_enabled": True,
            "is_run_once": False,
            "timeout_seconds": cfg.get("timeout", 60),
            "asset_id": str(asset.id),
        }
    else:
        # 兜底：从 StepExecution.request_data 还原调试配置
        req = (step_exec.request_data or {}) if step_exec else {}
        step_dict = {
            "id": str(step_exec.id) if step_exec else step_id,
            "name": step_exec.step_name if step_exec else "未命名步骤",
            "step_type": (step_exec.step_type if step_exec else "http") or "http",
            "step_config": {
                "method": req.get("method", "GET"),
                "url": req.get("url", ""),
                "headers": req.get("headers") or {},
                "params": req.get("params") or {},
                "body": req.get("body"),
                "verify_ssl": False,
            },
            "extractors": [],
            "assertions": [],
            "pre_script": "",
            "post_script": "",
            "is_enabled": True,
            "is_run_once": False,
            "timeout_seconds": 60,
            "asset_id": None,
        }

    if asset and not step_dict.get("asset_id"):
        step_dict["asset_id"] = str(asset.id)

    # 5. 校验快照中记录的环境是否仍有效，若已被软删除或不存在，安全回退到当前空间的激活环境
    active_env_id: str | None = None
    if execution.environment_id:
        from app.services.api_test.env_space import load_env
        live_env = await load_env(db, execution.environment_id)
        if live_env:
            active_env_id = str(live_env.id)

    if not active_env_id:
        from app.models.environment import Environment
        stmt = (
            select(Environment.id)
            .where(
                Environment.space == space,
                Environment.is_deleted == False,  # noqa: E712
                Environment.is_global == False,  # noqa: E712
            )
            .order_by(Environment.is_active.desc(), Environment.created_at.asc())
            .limit(1)
        )
        fallback_env = (await db.execute(stmt)).scalar_one_or_none()
        if fallback_env:
            active_env_id = str(fallback_env)

    return {
        "step": step_dict,
        "step_execution_id": str(step_exec.id) if step_exec else None,
        "has_scenario_step": step is not None,
        "asset_id": str(asset.id) if asset else step_dict.get("asset_id"),
        "asset_name": asset.name if asset else None,
        "asset_case_name": asset.case_name if asset else None,
        "space": space,
        "variables": runtime_vars,
        "environment_id": active_env_id,
    }


@router.get("/{execution_id}/self-healing/attempts")
async def list_self_healing_attempts(
    execution_id: str,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """查看本次执行的自愈尝试记录,含被拒绝/回滚的。"""
    result = await db.execute(
        select(SelfHealingAttempt)
        .where(SelfHealingAttempt.execution_id == uuid.UUID(execution_id))
        .order_by(SelfHealingAttempt.created_at.desc())
    )
    return result.scalars().all()


@router.post("/{execution_id}/self-healing/diagnose")
async def diagnose_self_healing(
    execution_id: str,
    request: SelfHealingDiagnoseRequest,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """
    报告级批量诊断入口:不传step_ids则对本次执行所有失败步骤联合诊断。
    立即建一条 status='diagnosing' 的占位记录并返回,真正的AI诊断放后台任务里做——
    LLM调用耗时不可控(尤其推理模型),不能让前端HTTP请求同步等,否则会撞上前端
    axios默认30s超时(参照 ai-report 功能已有的同类教训)。前端拿到 diagnosing 状态后
    轮询 GET /self-healing/attempts/{id}/diff 直到状态变化。
    """
    execution = await db.get(TestExecution, uuid.UUID(execution_id))
    if not execution:
        raise HTTPException(status_code=404, detail="执行记录不存在")
    target_scenario_id = request.scenario_id or (str(execution.scenario_id) if execution.scenario_id else None)
    if not target_scenario_id:
        raise HTTPException(status_code=400, detail="计划执行需要显式指定 scenario_id")

    attempt = SelfHealingAttempt(
        execution_id=uuid.UUID(execution_id),
        target_step_ids=request.step_ids or [],
        failure_type="diagnosing",
        patch_json=None,
        status="diagnosing",
        # 不传step_ids = 批量诊断本次执行所有失败步骤;传了具体step_ids = 单独诊断——
        # 前端按这个字段区分"批量入口该展示哪条记录",不能靠target_step_ids数组长度反推
        is_batch=not request.step_ids,
    )
    db.add(attempt)
    await db.commit()
    await db.refresh(attempt)

    background_tasks.add_task(
        run_self_healing_diagnosis_finish_async,
        str(attempt.id), execution_id, target_scenario_id, request.step_ids, request.model_id, request.prompt_content,
    )
    return attempt


@router.get("/self-healing/attempts/{attempt_id}/diff")
async def get_self_healing_diff(
    attempt_id: str,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """AI补丁的诊断详情:当前(旧)配置 + AI建议,前端渲染成可编辑表单。"""
    attempt = await db.get(SelfHealingAttempt, uuid.UUID(attempt_id))
    if not attempt:
        raise HTTPException(status_code=404, detail="自愈尝试记录不存在")

    step_ids = attempt.target_step_ids or []
    steps_result = await db.execute(select(TestStep).where(TestStep.id.in_([uuid.UUID(sid) for sid in step_ids])))
    current_steps = {str(s.id): _step_to_engine_dict(s) for s in steps_result.scalars().all()}

    return {
        "attempt": attempt,
        "current_steps": current_steps,
        "diagnoses": (attempt.patch_json or {}).get("diagnoses", []),
    }


async def _resolve_attempt_scenario(
    db: AsyncSession,
    attempt: SelfHealingAttempt,
    execution: TestExecution | None,
) -> TestScenario:
    """解析自愈尝试所属的场景；兼容 TestPlan 级联执行时 execution.scenario_id 为空的情况。"""
    target_scenario_id = str(execution.scenario_id) if execution and execution.scenario_id else None
    if not target_scenario_id and attempt.target_step_ids:
        first_step = await db.get(TestStep, uuid.UUID(attempt.target_step_ids[0]))
        if first_step:
            target_scenario_id = str(first_step.scenario_id)
    if not target_scenario_id:
        raise HTTPException(status_code=400, detail="找不到对应场景")
    return await _load_scenario_with_steps(db, target_scenario_id)


@router.post("/self-healing/attempts/{attempt_id}/verify")
async def verify_self_healing_patch(
    attempt_id: str,
    request: SelfHealingVerifyRequest,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """
    内嵌调试试跑/沙盒验证:用户在编辑面板里改完草稿后随时可调,内存里跑一次真实执行引擎
    (不写库,不需要事务回滚),返回真实断言/提取器结果,不是只看HTTP响应。
    """
    attempt = await db.get(SelfHealingAttempt, uuid.UUID(attempt_id))
    if not attempt:
        raise HTTPException(status_code=404, detail="自愈尝试记录不存在")

    execution = await db.get(TestExecution, attempt.execution_id)
    if not execution:
        raise HTTPException(status_code=400, detail="找不到对应执行记录")
    scenario = await _resolve_attempt_scenario(db, attempt, execution)
    if scenario.category != "ui":
        from app.services.api_test.space import require_space_write
        require_space_write(user, scenario.space, scenario.owner_id, allow_test_on_baseline=True)
    scenario_steps = [_step_to_engine_dict(s) for s in sorted(scenario.steps, key=lambda x: x.order_index)]

    from app.services.api_test.env_space import unmask_snapshot
    runtime_vars = await unmask_snapshot(
        db, execution.environment_snapshot, execution.environment_id,
        space=scenario.space, owner_id=scenario.owner_id, user=user,
    )
    verify_result = await self_healing.sandbox_verify(
        scenario_steps=scenario_steps,
        target_step_ids=list(request.step_overrides.keys()),
        step_overrides=request.step_overrides,
        global_vars=runtime_vars,
        # 同一轮诊断里其它已知失败、但本次没提交修改的步骤(比如批量诊断出3个失败,只改了1个
        # 就点调试试跑)不算这次改动导致的回归,排除掉,否则会误报"导致其他步骤变失败"
        known_failing_step_ids=attempt.target_step_ids,
    )
    attempt.verify_result = verify_result
    # partially_applied 说明批量诊断里已经有步骤单独合并过了,不能因为又调试试跑通过了
    # 另一条就把状态退回"verified"(那会误导前端以为整批都还没合并)
    if verify_result.get("passed") and attempt.status not in ("partially_applied", "applied"):
        attempt.status = "verified"
    await db.commit()
    return verify_result


@router.post("/self-healing/attempts/{attempt_id}/approve")
async def approve_self_healing_patch(
    attempt_id: str,
    request: SelfHealingApproveRequest,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """
    人工确认合并——唯一最后防线。body里的配置是用户最终确认的版本(可能已经在AI建议基础上
    编辑过),不是AI原始建议原样落地。合并作用于TestStep的step_config/assertions/extractors
    三者(按step_overrides里实际提供的key更新,没提供的字段保持不变),不碰ApiAsset
    (同步资产库是独立的 /sync-to-asset 端点)。合并成功后生成新的ScenarioRevision版本。

    支持批量诊断里逐条合并:一次只提交部分 step_overrides/deleted_step_ids 也可以,
    已经合并过的 step_id(merged_step_ids)会被跳过,不会重复写入/重复计入决策记录。
    只有当所有带补丁的目标step都合并完了,status才置为applied;否则是partially_applied,
    还能继续对剩下的step调用本端点。
    """
    attempt = await db.get(SelfHealingAttempt, uuid.UUID(attempt_id))
    if not attempt:
        raise HTTPException(status_code=404, detail="自愈尝试记录不存在")
    if attempt.status == "applied":
        raise HTTPException(status_code=400, detail="该尝试已经全部合并过")
    if not attempt.target_step_ids:
        raise HTTPException(status_code=400, detail="该尝试没有关联任何步骤")

    merged_already = set(attempt.merged_step_ids or [])
    new_overrides = {sid: ov for sid, ov in request.step_overrides.items() if sid not in merged_already}
    new_deleted = [sid for sid in request.deleted_step_ids if sid not in merged_already]
    if not new_overrides and not new_deleted and not request.new_steps:
        raise HTTPException(status_code=400, detail="本次提交的步骤都已经合并过了,无需重复操作")

    first_step = await db.get(TestStep, uuid.UUID(attempt.target_step_ids[0]))
    if not first_step:
        raise HTTPException(status_code=404, detail="找不到对应步骤")
    scenario = await _load_scenario_with_steps(db, str(first_step.scenario_id))
    if scenario.category != "ui":
        from app.services.api_test.space import require_space_write
        require_space_write(user, scenario.space, scenario.owner_id, allow_test_on_baseline=True)

    # 更新已有步骤:step_config/assertions/extractors 按 override 里实际带的key更新,
    # 没带的字段保持原值不变——update_assertion类补丁只改assertions、不动step_config,
    # 反之亦然,不能因为只提供了一部分就把另一部分清空
    for step_id, override in new_overrides.items():
        step = await db.get(TestStep, uuid.UUID(step_id))
        if not step:
            continue
        _apply_step_override(step, override)

    # 新增步骤(add_setup_step类补丁)
    max_order = max([s.order_index for s in scenario.steps], default=-1)
    for i, new_step_def in enumerate(request.new_steps):
        db.add(TestStep(
            scenario_id=scenario.id,
            name=new_step_def.get("name", "自愈新增步骤"),
            step_type=new_step_def.get("step_type", "http"),
            step_config=new_step_def.get("step_config", {}),
            extractors=new_step_def.get("extractors"),
            assertions=new_step_def.get("assertions"),
            order_index=max_order + 1 + i,
            is_run_once=new_step_def.get("is_run_once", False),
        ))

    # 删除步骤(delete_case类补丁,软删除,不影响历史执行记录里的关联)
    for step_id in new_deleted:
        step = await db.get(TestStep, uuid.UUID(step_id))
        if step:
            step.is_deleted = True

    await db.flush()

    # 生成场景配置版本快照(本次合并后的最终状态)——批量逐条合并时每次调用都生成一条,
    # 天然形成"这一条是哪次单独合并产生的"的细粒度版本历史
    refreshed = await db.execute(
        select(TestScenario).options(selectinload(TestScenario.steps)).where(TestScenario.id == scenario.id)
    )
    scenario = refreshed.scalar_one()
    max_revision = (await db.execute(
        select(ScenarioRevision.revision_number).where(ScenarioRevision.scenario_id == scenario.id)
        .order_by(ScenarioRevision.revision_number.desc()).limit(1)
    )).scalar_one_or_none()

    revision = ScenarioRevision(
        scenario_id=scenario.id,
        revision_number=(max_revision or 0) + 1,
        config_snapshot={
            "steps": [_step_to_engine_dict(s) for s in scenario.steps if not s.is_deleted],
        },
        source_type="ai_self_healing",
        source_attempt_id=attempt.id,
        change_summary=request.change_summary,
    )
    db.add(revision)

    merged_this_call = set(new_overrides.keys()) | set(new_deleted)
    merged_already |= merged_this_call
    attempt.merged_step_ids = list(merged_already)

    all_patch_target_ids = {
        d["step_id"] for d in (attempt.patch_json or {}).get("diagnoses", []) if d.get("patch")
    }
    attempt.status = "applied" if all_patch_target_ids and all_patch_target_ids.issubset(merged_already) else "partially_applied"

    # 决策记录只给这次真正合并的step记accepted,不能像老逻辑那样把整批diagnoses都记上——
    # 否则没被这次提交覆盖的step会被误标记为"已批准",跨会话拒绝集会错误跳过它们
    diagnoses_by_step = {d["step_id"]: d for d in (attempt.patch_json or {}).get("diagnoses", [])}
    for step_id in merged_this_call:
        d = diagnoses_by_step.get(step_id)
        if d and d.get("patch"):
            db.add(AiPatchDecision(
                attempt_id=attempt.id,
                patch_key=self_healing.make_patch_key(step_id, d.get("patch")),
                decision="accepted",
                decided_by_id=user.id if user else None,
            ))

    await db.commit()
    await db.refresh(revision)
    return {"attempt": attempt, "revision": revision}


@router.post("/self-healing/attempts/{attempt_id}/reject")
async def reject_self_healing_patch(
    attempt_id: str,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """人工拒绝,写入ai_patch_decisions供跨会话拒绝集去重使用。"""
    attempt = await db.get(SelfHealingAttempt, uuid.UUID(attempt_id))
    if not attempt:
        raise HTTPException(status_code=404, detail="自愈尝试记录不存在")
    if attempt.merged_step_ids:
        raise HTTPException(status_code=400, detail="部分步骤已经单独合并过,不能整体拒绝(已合并的步骤对场景的修改不会被撤销)")

    execution = await db.get(TestExecution, attempt.execution_id)
    if execution:
        try:
            scenario = await _resolve_attempt_scenario(db, attempt, execution)
        except HTTPException:
            scenario = None
        if scenario and scenario.category != "ui":
            from app.services.api_test.space import require_space_write
            require_space_write(user, scenario.space, scenario.owner_id, allow_test_on_baseline=True)

    for d in (attempt.patch_json or {}).get("diagnoses", []):
        if d.get("patch"):
            db.add(AiPatchDecision(
                attempt_id=attempt.id,
                patch_key=self_healing.make_patch_key(d["step_id"], d.get("patch")),
                decision="rejected",
                decided_by_id=user.id if user else None,
            ))
    attempt.status = "rejected"
    await db.commit()
    return {"message": "已拒绝"}


def _apply_step_override(step: TestStep, override: dict[str, Any]) -> None:
    """公共步骤写函数：按 override 中提供的字段增量更新 TestStep，未提供的字段保留原值。"""
    if "step_config" in override and override["step_config"] is not None:
        merged_cfg = dict(step.step_config or {})
        merged_cfg.update(override["step_config"])
        step.step_config = merged_cfg
    for top_key in ("headers", "params", "body", "body_type", "body_files", "method", "url", "verify_ssl"):
        if top_key in override and override[top_key] is not None:
            merged_cfg = dict(step.step_config or {})
            merged_cfg[top_key] = override[top_key]
            step.step_config = merged_cfg
    if "assertions" in override and override["assertions"] is not None:
        step.assertions = override["assertions"]
    if "extractors" in override and override["extractors"] is not None:
        step.extractors = override["extractors"]
    if "pre_script" in override and override["pre_script"] is not None:
        step.pre_script = override["pre_script"]
    if "post_script" in override and override["post_script"] is not None:
        step.post_script = override["post_script"]


def _apply_asset_config(asset: ApiAsset, config_update: dict[str, Any]) -> None:
    """
    公共接口资产写函数：ApiAsset.config 是扁平 JSONB（含 method/url/headers/params/body
    以及 pre_script/post_script/assertions/extractors），合并时保留已有字段不被意外冲掉。
    """
    merged = dict(asset.config or {})
    if "step_config" in config_update and isinstance(config_update["step_config"], dict):
        merged.update(config_update["step_config"])
    if "config" in config_update and isinstance(config_update["config"], dict):
        merged.update(config_update["config"])
    for k, v in config_update.items():
        if k in ("step_config", "config", "targets", "step_execution_id", "asset_id"):
            continue
        if v is not None:
            merged[k] = v
    asset.config = merged


@router.post("/self-healing/attempts/{attempt_id}/sync-to-asset")
async def sync_self_healing_to_asset(
    attempt_id: str,
    request: SelfHealingSyncAssetRequest,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """
    显式的资产库同步,独立确认动作,不是合并的默认行为。代码已验证:场景执行时只读
    TestStep.step_config,不反查ApiAsset,所以这个动作不会影响任何已存在的场景/步骤,
    唯一效果是"以后新建步骤选到这个资产时能拿到修复后的版本"。
    """
    attempt = await db.get(SelfHealingAttempt, uuid.UUID(attempt_id))
    if not attempt:
        raise HTTPException(status_code=404, detail="自愈尝试记录不存在")

    from app.services.api_test.space import require_space_write
    synced_ids = []
    for asset_id, config in request.asset_updates.items():
        asset = await db.get(ApiAsset, uuid.UUID(asset_id))
        if asset:
            require_space_write(user, asset.space, asset.owner_id)
            _apply_asset_config(asset, config if isinstance(config, dict) else {"config": config})
            synced_ids.append(asset_id)

    attempt.synced_asset_ids = list(set((attempt.synced_asset_ids or []) + synced_ids))
    await db.commit()
    return {"synced_asset_ids": attempt.synced_asset_ids}


class ManualStepFixRequest(BaseModel):
    step_execution_id: str | None = Field(default=None, description="指定具体 StepExecution.id（兼容 DDT 多轮迭代或 single_api）")
    status: str = Field(default="passed", description="修正后的步骤状态: passed / failed / error")
    duration_ms: int | None = None
    request_data: dict[str, Any] | None = None
    response_data: dict[str, Any] | None = None
    extracted_vars: dict[str, Any] | None = None
    assertions_result: list[dict[str, Any]] | None = None
    error_message: str | None = None


class ManualStepRevertRequest(BaseModel):
    step_execution_id: str | None = Field(default=None, description="指定具体 StepExecution.id")


class StepSyncConfigRequest(BaseModel):
    targets: list[str] = Field(default_factory=lambda: ["scenario"], description="同步目标: ['scenario', 'asset']")
    step_execution_id: str | None = None
    asset_id: str | None = None
    step_config: dict[str, Any] | None = None
    config: dict[str, Any] | None = None
    headers: dict[str, Any] | None = None
    params: dict[str, Any] | None = None
    body: Any = None
    body_type: str | None = None
    assertions: list[dict[str, Any]] | None = None
    extractors: list[dict[str, Any]] | None = None
    pre_script: str | None = None
    post_script: str | None = None


async def _require_execution_step_write(
    db: AsyncSession,
    user: User,
    execution: TestExecution,
    scen_exec: ScenarioExecution | None,
    step: TestStep | None,
    asset: ApiAsset | None,
) -> None:
    """校验当前用户对该执行记录关联空间/资源的写权限。"""
    from app.services.api_test.space import require_space_write

    space = execution.space or "baseline"
    owner_id = None

    if scen_exec and scen_exec.scenario_id:
        scen = await db.get(TestScenario, scen_exec.scenario_id)
        if scen:
            if scen.category == "ui":
                return
            space = scen.space or space
            owner_id = scen.owner_id
    elif step and step.scenario_id:
        scen = await db.get(TestScenario, step.scenario_id)
        if scen:
            if scen.category == "ui":
                return
            space = scen.space or space
            owner_id = scen.owner_id
    elif execution.scenario_id:
        scen = await db.get(TestScenario, execution.scenario_id)
        if scen:
            if scen.category == "ui":
                return
            space = scen.space or space
            owner_id = scen.owner_id
    elif execution.plan_id:
        plan = await db.get(TestPlan, execution.plan_id)
        if plan:
            space = plan.space or space
            owner_id = plan.owner_id
    elif asset:
        space = asset.space or space
        owner_id = asset.owner_id

    # dev 空间下如果执行记录本身是当前用户触发的，也允许修改自己的执行报告
    if space == "dev" and owner_id is None and execution.trigger_by == user.username:
        owner_id = user.id

    require_space_write(user, space, owner_id)


@router.post("/{execution_id}/steps/{step_id}/manual-fix")
async def manual_fix_step_execution(
    execution_id: str,
    step_id: str,
    request: ManualStepFixRequest,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """
    P2: 调试通过后人工修正步骤执行结果，自动保留首次原始失败快照，并级联重算四级状态与报告。
    """
    execution, step_exec, iter_exec, scen_exec, step, asset = await _resolve_step_and_execution_context(
        db, execution_id, step_id, request.step_execution_id
    )
    if not step_exec:
        raise HTTPException(status_code=404, detail="未找到对应的步骤执行记录")

    await _require_execution_step_write(db, user, execution, scen_exec, step, asset)

    # 首次人工修改时保存原始执行结果快照（后续再次人工修改不覆盖首次原始快照）
    if not step_exec.manually_debugged and step_exec.original_status is None:
        step_exec.original_status = step_exec.status.value if hasattr(step_exec.status, "value") else str(step_exec.status)
        step_exec.original_duration_ms = step_exec.duration_ms
        step_exec.original_request_data = step_exec.request_data
        step_exec.original_response_data = step_exec.response_data
        step_exec.original_extracted_vars = step_exec.extracted_vars
        step_exec.original_assertions_result = step_exec.assertions_result
        step_exec.original_error_message = step_exec.error_message

    step_exec.status = request.status or "passed"
    if request.duration_ms is not None:
        step_exec.duration_ms = request.duration_ms
    if request.request_data is not None:
        step_exec.request_data = request.request_data
    if request.response_data is not None:
        step_exec.response_data = request.response_data
    if request.extracted_vars is not None:
        step_exec.extracted_vars = request.extracted_vars
    if request.assertions_result is not None:
        step_exec.assertions_result = request.assertions_result
    step_exec.error_message = request.error_message

    step_exec.manually_debugged = True
    step_exec.debugged_by_id = user.id if user else None
    step_exec.debugged_at = datetime.now(timezone.utc)

    await db.flush()
    rebuilt_report = await rebuild_execution_report(db, execution_id)
    await db.commit()
    await db.refresh(step_exec)
    await db.refresh(execution)

    return {
        "message": "步骤结果已更新并同步重算报告",
        "step_execution_id": str(step_exec.id),
        "step_status": step_exec.status,
        "manually_debugged": step_exec.manually_debugged,
        "debugged_by_name": (user.full_name or user.username) if user else None,
        "debugged_at": step_exec.debugged_at.isoformat() if step_exec.debugged_at else None,
        "execution_status": execution.status,
        "passed_steps": execution.passed_steps,
        "failed_steps": execution.failed_steps,
        "total_steps": execution.total_steps,
        "passed_scenarios": execution.passed_scenarios,
        "failed_scenarios": execution.failed_scenarios,
        "total_scenarios": execution.total_scenarios,
        "report": rebuilt_report,
    }


@router.post("/{execution_id}/steps/{step_id}/revert-fix")
async def revert_manual_fix_step_execution(
    execution_id: str,
    step_id: str,
    request: ManualStepRevertRequest | None = None,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """
    P2: 还原人工改过的步骤结果为原始失败快照，并重新聚合计算执行报告。
    """
    se_id = request.step_execution_id if request else None
    execution, step_exec, iter_exec, scen_exec, step, asset = await _resolve_step_and_execution_context(
        db, execution_id, step_id, se_id
    )
    if not step_exec:
        raise HTTPException(status_code=404, detail="未找到对应的步骤执行记录")
    if not step_exec.manually_debugged or step_exec.original_status is None:
        raise HTTPException(status_code=400, detail="该步骤没有可还原的原始快照")

    await _require_execution_step_write(db, user, execution, scen_exec, step, asset)

    step_exec.status = step_exec.original_status
    step_exec.duration_ms = step_exec.original_duration_ms or 0
    step_exec.request_data = step_exec.original_request_data
    step_exec.response_data = step_exec.original_response_data
    step_exec.extracted_vars = step_exec.original_extracted_vars
    step_exec.assertions_result = step_exec.original_assertions_result
    step_exec.error_message = step_exec.original_error_message

    step_exec.manually_debugged = False
    step_exec.debugged_by_id = None
    step_exec.debugged_at = None
    step_exec.original_status = None
    step_exec.original_duration_ms = None
    step_exec.original_request_data = None
    step_exec.original_response_data = None
    step_exec.original_extracted_vars = None
    step_exec.original_assertions_result = None
    step_exec.original_error_message = None

    await db.flush()
    rebuilt_report = await rebuild_execution_report(db, execution_id)
    await db.commit()
    await db.refresh(step_exec)
    await db.refresh(execution)

    return {
        "message": "已还原为原始执行结果并重算报告",
        "step_execution_id": str(step_exec.id),
        "step_status": step_exec.status,
        "manually_debugged": False,
        "execution_status": execution.status,
        "passed_steps": execution.passed_steps,
        "failed_steps": execution.failed_steps,
        "total_steps": execution.total_steps,
        "passed_scenarios": execution.passed_scenarios,
        "failed_scenarios": execution.failed_scenarios,
        "total_scenarios": execution.total_scenarios,
        "report": rebuilt_report,
    }


@router.post("/{execution_id}/steps/{step_id}/sync")
async def sync_step_debug_config(
    execution_id: str,
    step_id: str,
    request: StepSyncConfigRequest,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """
    P3: 将内嵌调试抽屉中调通的配置直接同步回场景步骤(TestStep)和/或接口资产(ApiAsset)。
    - 不依赖 SelfHealingAttempt
    - 同步到场景时直接覆盖，不生成 ScenarioRevision 版本快照
    - 逐个目标执行 require_space_write 权限校验
    """
    from app.services.api_test.space import require_space_write

    if not request.targets:
        raise HTTPException(status_code=400, detail="请至少指定一个同步目标 (scenario 或 asset)")

    execution, step_exec, iter_exec, scen_exec, step, asset = await _resolve_step_and_execution_context(
        db, execution_id, step_id, request.step_execution_id
    )

    if request.asset_id and not asset:
        cand_uuid = safe_uuid(request.asset_id)
        if cand_uuid:
            asset = await db.get(ApiAsset, cand_uuid)

    payload = request.model_dump(exclude_none=True)
    synced_targets: list[str] = []

    if "scenario" in request.targets:
        if not step:
            raise HTTPException(status_code=400, detail="当前步骤未关联场景步骤(如单接口计划项)，无法同步到场景")
        scenario = await db.get(TestScenario, step.scenario_id)
        if not scenario:
            raise HTTPException(status_code=404, detail="关联场景不存在")
        if scenario.category != "ui":
            require_space_write(user, scenario.space, scenario.owner_id, allow_test_on_baseline=True)
        _apply_step_override(step, payload)
        synced_targets.append("scenario")

    if "asset" in request.targets:
        if not asset:
            raise HTTPException(status_code=400, detail="当前步骤未关联接口资产，无法同步到接口资产库")
        require_space_write(user, asset.space, asset.owner_id)
        _apply_asset_config(asset, payload)
        synced_targets.append("asset")

    await db.commit()
    return {
        "message": "同步成功",
        "synced_targets": synced_targets,
        "step_id": str(step.id) if step else None,
        "asset_id": str(asset.id) if asset else None,
    }


@router.post("/self-healing/attempts/{attempt_id}/revalidate")
async def revalidate_self_healing_patch(
    attempt_id: str,
    user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """
    局部重跑验证:只对本次尝试涉及的步骤(已合并进TestStep的最终配置)发起一次真实执行,
    产生一条新的执行记录并关联回attempt,不修改原始失败的StepExecution记录——不需要
    重跑整个场景/计划,原始执行记录保持不可变。
    """
    attempt = await db.get(SelfHealingAttempt, uuid.UUID(attempt_id))
    if not attempt:
        raise HTTPException(status_code=404, detail="自愈尝试记录不存在")
    if attempt.status not in ("applied", "partially_applied"):
        raise HTTPException(status_code=400, detail="补丁尚未合并,无法局部重跑验证")

    execution = await db.get(TestExecution, attempt.execution_id)
    if not execution:
        raise HTTPException(status_code=400, detail="找不到对应执行记录")
    scenario = await _resolve_attempt_scenario(db, attempt, execution)
    if scenario.category != "ui":
        from app.services.api_test.space import require_space_write
        require_space_write(user, scenario.space, scenario.owner_id, allow_test_on_baseline=True)
    scenario_steps = [_step_to_engine_dict(s) for s in sorted(scenario.steps, key=lambda x: x.order_index)]
    verify_steps = self_healing.select_verify_steps(scenario_steps, attempt.target_step_ids, {})

    from app.services.api_test.env_space import unmask_snapshot
    runtime_vars = await unmask_snapshot(
        db, execution.environment_snapshot, execution.environment_id,
        space=scenario.space, owner_id=scenario.owner_id, user=user,
    )
    context = ExecutionContext(global_vars=runtime_vars)
    scenario_result = await ScenarioExecutor().execute_scenario(
        scenario_id=str(scenario.id),
        scenario_name=f"{scenario.name}(局部重跑验证)",
        steps=verify_steps,
        context=context,
        on_status_change=None,
    )

    new_execution = TestExecution(
        scenario_id=scenario.id,
        status=scenario_result.status.value,
        started_at=datetime.now(timezone.utc),
        finished_at=datetime.utcnow(),
        duration_ms=scenario_result.duration_ms,
        trigger_by=user.username if user else "system",
        trigger_source="self_healing_revalidate",
        test_mode="normal",
        total_scenarios=1,
        passed_scenarios=1 if scenario_result.status == StepStatus.PASSED else 0,
        failed_scenarios=0 if scenario_result.status == StepStatus.PASSED else 1,
        total_steps=scenario_result.total_steps,
        passed_steps=scenario_result.passed_steps,
        failed_steps=scenario_result.failed_steps,
        environment_snapshot=execution.environment_snapshot,
        environment_id=execution.environment_id,
        space=scenario.space,
        report_data={
            "step_stats": ExecutionEngine.compute_step_stats([scenario_result]),
            "note": "局部重跑验证记录,只覆盖自愈补丁涉及的步骤,不是完整场景执行",
        },
    )
    db.add(new_execution)
    await db.flush()

    scenario_exec = ScenarioExecution(
        execution_id=new_execution.id,
        scenario_id=scenario.id,
        scenario_name=scenario.name,
        status=scenario_result.status.value,
        duration_ms=scenario_result.duration_ms,
        iteration_count=scenario_result.iteration_count,
    )
    db.add(scenario_exec)
    await db.flush()

    for ir in scenario_result.iteration_results:
        iteration_exec = IterationExecution(
            scenario_execution_id=scenario_exec.id,
            iteration_index=ir.iteration_index,
            data_row=ir.data_row,
            status=ir.status.value,
            duration_ms=ir.duration_ms,
            error_message=ir.error_message,
        )
        db.add(iteration_exec)
        await db.flush()
        for sr in ir.step_results:
            db.add(StepExecution(
                iteration_execution_id=iteration_exec.id,
                step_id=uuid.UUID(sr.step_id) if sr.step_id else None,
                step_name=sr.step_name,
                step_type=sr.step_type,
                status=sr.status.value,
                duration_ms=sr.duration_ms,
                request_data=sr.request_data,
                response_data=sr.response_data,
                extracted_vars=sr.extracted_vars,
                assertions_result=sr.assertions_result,
                error_message=sr.error_message,
            ))

    attempt.revalidation_execution_id = new_execution.id
    await db.commit()
    return {"revalidation_execution_id": str(new_execution.id), "status": scenario_result.status.value}


@router.post("/{execution_id}/stop")
async def stop_execution(
    execution_id: str,
    db: AsyncSession = Depends(get_async_session)
):
    """停止执行（暂未实现完整的中断逻辑）"""
    from sqlalchemy import select
    
    result = await db.execute(
        select(TestExecution).where(TestExecution.id == execution_id)
    )
    execution = result.scalar_one_or_none()
    
    if not execution:
        raise HTTPException(status_code=404, detail="执行记录不存在")
    
    execution.status = "cancelled"
    execution.finished_at = datetime.utcnow()
    await db.commit()
    
    # 广播取消消息
    cancel_msg = LogMessage(
        type="complete",
        data={"status": "cancelled"},
        timestamp=datetime.utcnow().isoformat()
    )
    await manager.broadcast(execution_id, cancel_msg)
    
    return {"message": "执行已取消"}


@router.post("/stop-scenario/{scenario_id}")
async def stop_scenario_execution(
    scenario_id: str,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """按场景 ID 停止运行中/等待中的执行记录"""
    from sqlalchemy import select
    result = await db.execute(
        select(TestExecution).where(
            TestExecution.scenario_id == scenario_id,
            TestExecution.status.in_(["running", "pending"]),
        )
    )
    executions = result.scalars().all()
    now = datetime.utcnow()
    for execution in executions:
        execution.status = "cancelled"
        execution.finished_at = now
        cancel_msg = LogMessage(
            type="complete",
            data={"status": "cancelled"},
            timestamp=now.isoformat()
        )
        await manager.broadcast(str(execution.id), cancel_msg)

    await db.commit()
    return {"message": f"已停止 {len(executions)} 个相关执行任务", "count": len(executions)}


# ============== WebSocket API ==============

@router.websocket("/ws/{execution_id}")
async def websocket_endpoint(
    websocket: WebSocket,
    execution_id: str
):
    """
    WebSocket 实时日志端点
    
    前端连接后，实时接收执行日志
    """
    await manager.connect(websocket, execution_id)
    
    try:
        # 发送连接成功消息
        await websocket.send_json({
            "type": "connected",
            "data": {"execution_id": execution_id},
            "timestamp": datetime.utcnow().isoformat()
        })
        
        # 保持连接，监听客户端消息
        while True:
            try:
                # 接收客户端消息（如心跳）
                data = await asyncio.wait_for(
                    websocket.receive_text(),
                    timeout=30.0  # 30秒超时
                )
                
                # 处理客户端消息
                try:
                    msg = json.loads(data)
                    if msg.get("type") == "ping":
                        await websocket.send_json({
                            "type": "pong",
                            "timestamp": datetime.utcnow().isoformat()
                        })
                except json.JSONDecodeError:
                    pass
                    
            except asyncio.TimeoutError:
                # 发送心跳保持连接
                try:
                    await websocket.send_json({
                        "type": "heartbeat",
                        "timestamp": datetime.utcnow().isoformat()
                    })
                except Exception:
                    break
            except Exception:
                break
                    
    except WebSocketDisconnect:
        pass
    finally:
        manager.disconnect(websocket, execution_id)


# ============== Phase 4: Plan 级执行 & 四级下钻 ==============


@router.post("/plan/{plan_id}/execute", response_model=ExecuteResponse)
async def execute_plan(
    plan_id: str,
    request: PlanExecuteRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """
    执行测试计划
    """
    environment_id = await prepare_execution_environment(
        db, user, request.environment_id if request else None, plan_id=plan_id,
    )

    # 处理 variables
    variables = {}
    if request and request.variables:
        variables = request.variables

    # 创建执行记录
    exc_id = uuid.uuid4()
    test_mode = await determine_test_mode(db, plan_id=plan_id)
    execution = TestExecution(
        id=exc_id,
        plan_id=uuid.UUID(plan_id),
        status="pending",
        test_mode=test_mode,
        trigger_by=user.username if user else "system",
        trigger_source="manual",
        environment_snapshot=variables,
        environment_id=environment_id,
        space=await _resolve_execution_space(db, None, uuid.UUID(plan_id)),
    )
    db.add(execution)
    await db.commit()

    # 启动异步任务
    background_tasks.add_task(
        run_plan_async,
        plan_id=plan_id,
        execution_id=str(exc_id),
        variables=variables,
        environment_id=environment_id,
        refresh_token=bool(request and request.refresh_token),
    )

    return ExecuteResponse(
        execution_id=str(exc_id),
        status="pending",
        message="计划执行已启动",
    )


# ============== CI/CD 触发接口 ==============
#
# 给 Jenkins/GitLab Runner 这类没有登录态的 CI 节点用，X-API-Key 鉴权（不是 JWT）。
# 见 需求文档/平台级CICD接入_实施方案.md。逻辑直接复用 execute_plan 同款的
# "建执行记录 + BackgroundTasks 异步跑 + 立即返回" 模式和 run_plan_async/
# determine_test_mode，不重新实现执行引擎；只是鉴权方式、trigger_by/trigger_source
# 取值、以及状态查询的响应形状（不暴露 error_stack/report_data 等内部字段）不同。
# 完全独立于上面 execute_plan/get_execution 两个端点，不改它们的任何行为。

class CicdExecutionStatus(BaseModel):
    """CI/CD 状态轮询专用响应——只给判断通过/失败所需的字段，不暴露内部详情，
    跟长期有效密钥的信任级别匹配（不像 JWT 会话那样是登录用户本人在看）。"""
    execution_id: str
    status: str
    total_scenarios: Optional[int] = None
    passed_scenarios: Optional[int] = None
    failed_scenarios: Optional[int] = None
    started_at: Optional[str] = None
    finished_at: Optional[str] = None


@router.post(
    "/cicd/plan/{plan_id}/execute",
    response_model=ExecuteResponse,
    dependencies=[Depends(verify_cicd_api_key)],
)
async def cicd_execute_plan(
    plan_id: str,
    request: PlanExecuteRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_async_session),
):
    """CI/CD 专属计划触发（X-API-Key 鉴权，不需要登录态）"""
    # 系统触发(user=None):不做值可见权限校验,但仍校验环境与计划同空间
    environment_id = await prepare_execution_environment(
        db, None, request.environment_id if request else None, plan_id=plan_id,
    )
    variables = {}
    if request and request.variables:
        variables = request.variables

    exc_id = uuid.uuid4()
    test_mode = await determine_test_mode(db, plan_id=plan_id)
    execution = TestExecution(
        id=exc_id,
        plan_id=uuid.UUID(plan_id),
        status="pending",
        test_mode=test_mode,
        trigger_by="CI_System",
        trigger_source="ci",
        environment_snapshot=variables,
        environment_id=uuid.UUID(environment_id) if environment_id else None,
        space=await _resolve_execution_space(db, None, uuid.UUID(plan_id)),
    )
    db.add(execution)
    await db.commit()

    background_tasks.add_task(
        run_plan_async,
        plan_id=plan_id,
        execution_id=str(exc_id),
        variables=variables,
        environment_id=environment_id,
    )

    return ExecuteResponse(
        execution_id=str(exc_id),
        status="pending",
        message="CI/CD 测试计划执行已异步拉起",
    )


@router.get(
    "/cicd/{execution_id}",
    response_model=CicdExecutionStatus,
    dependencies=[Depends(verify_cicd_api_key)],
)
async def cicd_get_execution_status(
    execution_id: str,
    db: AsyncSession = Depends(get_async_session),
):
    """CI/CD 专属状态轮询（X-API-Key 鉴权，不需要登录态）"""
    result = await db.execute(select(TestExecution).where(TestExecution.id == execution_id))
    execution = result.scalar_one_or_none()
    if not execution:
        raise HTTPException(status_code=404, detail="执行记录不存在")

    return CicdExecutionStatus(
        execution_id=str(execution.id),
        status=execution.status,
        total_scenarios=execution.total_scenarios,
        passed_scenarios=execution.passed_scenarios,
        failed_scenarios=execution.failed_scenarios,
        started_at=execution.started_at.isoformat() if execution.started_at else None,
        finished_at=execution.finished_at.isoformat() if execution.finished_at else None,
    )


async def run_plan_async(
    plan_id: str,
    execution_id: str,
    variables: Dict[str, Any],
    environment_id: str | None = None,
    refresh_token: bool = False,
):
    """
    后台执行测试计划

    流程：
    1. 加载 Plan → PlanItems → Scenarios → Steps
    2. 构造 scenario dict 列表
    """
    from app.core.database import async_session_factory
    from sqlalchemy import select, update
    from sqlalchemy.orm import selectinload
    from app.models.test_plan import TestPlan
    from app.models.plan_item import PlanItem
    from app.models.execution_details import ScenarioExecution, IterationExecution, StepExecution

    log_callback = create_log_callback(execution_id)
    status_callback = create_status_callback(execution_id)

    # 内部使用的映射，用于在回调中查找数据库记录 ID
    scenario_exec_map = {} # scenario_id -> scenario_execution_id
    iteration_exec_map = {} # (scenario_id, iteration_index) -> iteration_execution_id

    async def engine_status_callback(event_type: str, data: Dict[str, Any]):
        """执行引擎发出的状态回调，实时写入数据库"""
        try:
            async with async_session_factory() as session:
                if event_type == "scenario_start":
                    raw_scen_id = str(data["scenario_id"])
                    
                    # 关键修复：单接口的 ID 以 "api-" 开头，不在 test_scenarios 表中。
                    # 如果直接传入，会触发外键约束错误 (ForeignKeyViolationError)。
                    db_scenario_id = None if raw_scen_id.startswith("api-") else safe_uuid(raw_scen_id)
                    
                    scenario_exec = ScenarioExecution(
                        execution_id=uuid.UUID(execution_id),
                        scenario_id=db_scenario_id,
                        scenario_name=data.get("scenario_name"),
                        order_index=data.get("order_index", 0),
                        status="running",
                    )
                    session.add(scenario_exec)
                    await session.commit()
                    await session.refresh(scenario_exec)
                    scenario_exec_map[raw_scen_id] = scenario_exec.id
                    
                elif event_type == "iteration_start":
                    raw_scen_id = str(data.get("scenario_id") or list(scenario_exec_map.keys())[-1])
                    iter_idx = data["iteration_index"]
                    # 归一化索引：引擎发送 -1 表示前置步骤，1+ 表示 DDT 迭代
                    stored_idx = iter_idx - 1 if iter_idx > 0 else (0 if iter_idx == -1 else iter_idx)
                    
                    iter_exec = IterationExecution(
                        scenario_execution_id=scenario_exec_map[raw_scen_id],
                        iteration_index=stored_idx,
                        data_row=data.get("data_row"),
                        status="running",
                    )
                    session.add(iter_exec)
                    await session.commit()
                    await session.refresh(iter_exec)
                    iteration_exec_map[(raw_scen_id, iter_idx)] = iter_exec.id
                    
                elif event_type == "step_end":
                    raw_scen_id = str(data.get("scenario_id") or list(scenario_exec_map.keys())[-1])
                    iter_idx = data.get("iteration_index", 0)
                    iter_exec_id = iteration_exec_map.get((raw_scen_id, iter_idx))
                    
                    if not iter_exec_id:
                        # 兼容处理：如果找不到对应的迭代，尝试取最后一个在该场景下的迭代
                        possible_iters = [v for k, v in iteration_exec_map.items() if k[0] == raw_scen_id]
                        iter_exec_id = possible_iters[-1] if possible_iters else None
                    
                    if iter_exec_id:
                        # 核心修正：字段名称必须与引擎 Event 发送的键一致 (request_data, response_data, extracts, assertions, error)
                        raw_step_id = str(data.get("step_id", ""))
                        db_step_id = None if raw_step_id.startswith("api-") else safe_uuid(raw_step_id)
                        
                        step_exec = StepExecution(
                            iteration_execution_id=iter_exec_id,
                            step_id=db_step_id,
                            step_name=data.get("step_name") or "未命名步骤",
                            step_type=data.get("step_type", "unknown"),
                            status=data.get("status", "unknown"),
                            duration_ms=data.get("duration_ms", 0),
                            request_data=data.get("request_data") or data.get("request"),
                            response_data=data.get("response_data") or data.get("response"),
                            extracted_vars=data.get("extracts") or data.get("extracted_vars"),
                            assertions_result=data.get("assertions") or data.get("assertions_result"),
                            error_message=data.get("error") or data.get("error_message")
                        )
                        session.add(step_exec)
                        await session.commit()
                
                elif event_type == "iteration_end":
                    raw_scen_id = str(data.get("scenario_id") or list(scenario_exec_map.keys())[-1])
                    iter_idx = data.get("iteration_index", 0)
                    iter_id = iteration_exec_map.get((raw_scen_id, iter_idx))
                    if iter_id:
                        await session.execute(
                            update(IterationExecution)
                            .where(IterationExecution.id == iter_id)
                            .values(
                                status=data.get("status", "unknown"),
                                duration_ms=data.get("duration_ms", 0),
                                error_message=data.get("error") or data.get("error_message")
                            )
                        )
                        await session.commit()

                elif event_type == "scenario_end":
                    raw_scen_id = str(data["scenario_id"])
                    if raw_scen_id in scenario_exec_map:
                        await session.execute(
                            update(ScenarioExecution)
                            .where(ScenarioExecution.id == scenario_exec_map[raw_scen_id])
                            .values(
                                status=data.get("status", "unknown"),
                                duration_ms=data.get("duration_ms", 0),
                                iteration_count=data.get("iteration_count", 1),
                                error_message=data.get("error") or data.get("error_message")
                            )
                        )
                        await session.commit()

                    # 计划级自愈:委托场景级逻辑,不单独实现算法。只有计划本身和该场景都
                    # 开启了 enable_self_healing、且这个场景没跑通,才触发;"api-"开头的
                    # 单接口用例不在 test_scenarios 表里，没有自愈的场景配置可改，跳过。
                    if not raw_scen_id.startswith("api-") and data.get("status") != "passed":
                        plan_row = await session.get(TestPlan, uuid.UUID(plan_id))
                        scenario_row = await session.get(TestScenario, safe_uuid(raw_scen_id)) if safe_uuid(raw_scen_id) else None
                        if plan_row and plan_row.enable_self_healing and scenario_row and scenario_row.enable_self_healing:
                            if scenario_row.self_healing_model_id:
                                asyncio.create_task(run_self_healing_diagnosis_async(
                                    execution_id, raw_scen_id,
                                    model_id=str(scenario_row.self_healing_model_id),
                                    prompt_content=scenario_row.self_healing_prompt_content,
                                ))
                            else:
                                print(f"场景 {raw_scen_id} 开启了自愈但未绑定AI模型,跳过本次自动诊断: execution_id={execution_id}")

                    # 同时通知 WebSocket
                    await log_callback("info", f"场景 {data.get('scenario_name', raw_scen_id)} 执行结束: {data['status']}")

        except Exception as e:
            print(f"Error in plan engine_status_callback: {e}")
            import traceback
            traceback.print_exc()

    try:
        # 1. 立即更新 TestExecution 状态为 running
        async with async_session_factory() as session:
            await session.execute(
                update(TestExecution)
                .where(TestExecution.id == execution_id)
                .values(status="running", started_at=datetime.now(timezone.utc))
            )
            await session.commit()
        
        await status_callback("running")

        async with async_session_factory() as session:
            # 2. 加载计划及其项
            plan_result = await session.execute(
                select(TestPlan)
                .options(selectinload(TestPlan.items))
                .where(TestPlan.id == plan_id)
            )
            plan = plan_result.scalar_one_or_none()
            if not plan:
                error_msg = f"计划 {plan_id} 不存在"
                await log_callback("error", error_msg)
                await session.execute(
                    update(TestExecution)
                    .where(TestExecution.id == execution_id)
                    .values(status="error", error_message=error_msg, finished_at=datetime.now(timezone.utc))
                )
                await session.commit()
                return

            # 2.5 加载环境变量汇总
            # 优先级(从低到高): 全局公共变量 < 基础环境变量 < 计划级覆盖 < 执行传入变量
            # 全局环境按 (space, owner_id) 精确匹配(有基础环境取其空间,否则取计划自身空间)
            from app.services.api_test.env_space import MASK, load_env, resolve_env_context, mask_snapshot

            # 优先使用传入的 environment_id，否则使用 plan 原生的 environment_id
            target_env_id = environment_id or plan.environment_id
            env = await load_env(session, target_env_id)
            if target_env_id and env is None:
                await log_callback("warning", f"环境 ID {target_env_id} 不存在，跳过基础变量加载")
            global_env, final_vars, encrypted_keys = await resolve_env_context(
                session, env, space=plan.space or "baseline", owner_id=plan.owner_id,
            )
            final_vars = dict(final_vars)
            if global_env and global_env.variables and (env is None or global_env.id != env.id):
                await log_callback("info", f"已加载全局公共变量 {len(global_env.variables)} 个")
            if env:
                await log_callback("info", f"已加载环境 [{env.name}] 的 {len(env.variables)} 个变量")

            # C. 计划级别覆盖
            if plan.env_overrides:
                final_vars.update(plan.env_overrides)

            # D. 执行传入变量(忽略未改动的 **** 占位符) + 过期/缺失/按需自动刷新 Token
            await _merge_frontend_vars_and_auto_token(
                session=session,
                env=env,
                merged_vars=final_vars,
                frontend_vars=variables,
                mask=MASK,
                force_refresh=refresh_token,
                log_callback=log_callback,
            )

            # 更新执行快照和环境 ID 追踪(快照里的加密变量打码)
            await session.execute(
                update(TestExecution)
                .where(TestExecution.id == execution_id)
                .values(
                    environment_snapshot=mask_snapshot(final_vars, encrypted_keys),
                    environment_id=target_env_id
                )
            )
            await session.commit()
            
            # 将 merged 后的变量赋值给后续使用的变量名
            variables = final_vars

            scenarios_data = []
            from app.models.api_asset import ApiAsset
            from app.models.test_scenario import TestScenario
            
            for item in sorted(plan.items, key=lambda i: i.order_index):
                if not item.is_enabled:
                    continue

                if item.item_type == "scenario" or item.item_type is None:
                    scenario_result = await session.execute(
                        select(TestScenario)
                        .options(selectinload(TestScenario.steps))
                        .where(TestScenario.id == item.item_id)
                    )
                    scenario = scenario_result.scalar_one_or_none()
                    if not scenario:
                        await log_callback("warning", f"场景 {item.item_id} 不存在, 跳过")
                        continue

                    steps_data = [
                        {
                            "id": str(step.id),
                            "name": step.name,
                            "step_type": step.step_type.value if hasattr(step.step_type, 'value') else step.step_type,
                            "step_config": step.step_config or {},
                            "extractors": step.extractors,
                            "assertions": step.assertions,
                            "pre_script": step.pre_script,
                            "post_script": step.post_script,
                            "timeout_seconds": step.timeout_seconds,
                            "is_enabled": step.is_enabled,
                            "is_run_once": step.is_run_once,
                        }
                        for step in sorted(scenario.steps, key=lambda s: s.order_index)
                    ]

                    # 合并变量: 场景变量 + PlanItem 覆盖
                    merged_vars = dict(scenario.variables or {})
                    if item.override_variables:
                        merged_vars.update(item.override_variables)

                    scenarios_data.append({
                        "id": str(scenario.id),
                        "name": scenario.name,
                        "steps": steps_data,
                        "variables": merged_vars,
                        "data_table": scenario.data_table,
                        "setup_hooks": scenario.setup_hooks,
                        "teardown_hooks": scenario.teardown_hooks,
                        "continue_on_failure": scenario.continue_on_failure,
                        "order_index": item.order_index
                    })

                elif item.item_type == "single_api":
                    asset_result = await session.execute(
                        select(ApiAsset).where(ApiAsset.id == item.item_id)
                    )
                    asset = asset_result.scalar_one_or_none()
                    if not asset:
                        await log_callback("warning", f"接口资产 {item.item_id} 不存在, 跳过")
                        continue

                    # 将单接口包装为一个单步骤的场景
                    step_cfg = dict(asset.config) if asset.config else {}
                    if "verify_ssl" not in step_cfg:
                        step_cfg["verify_ssl"] = False  # 计划执行时，接口资产默认不校验 SSL，提高兼容性

                    protocol = asset.protocol_type.value if hasattr(asset.protocol_type, 'value') else asset.protocol_type
                    if protocol == "mqtt":
                        # 识别具体的 MQTT 动作类型
                        has_pub = bool(step_cfg.get("pub_topic") or step_cfg.get("topic"))
                        has_sub = bool(step_cfg.get("sub_topic"))
                        if has_pub and has_sub:
                            mqtt_action = "mqtt_pub_sub"
                        elif has_sub:
                            mqtt_action = "mqtt_wait"  # 接口测试/调试等待接收
                        else:
                            mqtt_action = "mqtt_publish"
                        
                        step_type = mqtt_action
                        step_cfg["type"] = mqtt_action
                        # 兼容 topic -> pub_topic / payload -> pub_payload 等字段映射
                        if mqtt_action == "mqtt_publish":
                            if "topic" not in step_cfg and "pub_topic" in step_cfg:
                                step_cfg["topic"] = step_cfg["pub_topic"]
                            if "payload" not in step_cfg and "pub_payload" in step_cfg:
                                step_cfg["payload"] = step_cfg["pub_payload"]
                            if "qos" not in step_cfg and "pub_qos" in step_cfg:
                                step_cfg["qos"] = step_cfg["pub_qos"]
                            if "retain" not in step_cfg and "pub_retain" in step_cfg:
                                step_cfg["retain"] = step_cfg["pub_retain"]
                        elif mqtt_action == "mqtt_wait":
                            if "topic" not in step_cfg and "sub_topic" in step_cfg:
                                step_cfg["topic"] = step_cfg["sub_topic"]
                            if "qos" not in step_cfg and "sub_qos" in step_cfg:
                                step_cfg["qos"] = step_cfg["sub_qos"]
                    else:
                        step_type = protocol

                    # 提取脚本、断言、提取器 (接口资产的数据可能在 config 中)
                    pre_script = step_cfg.get("pre_script")
                    post_script = step_cfg.get("post_script")
                    assertions = step_cfg.get("assertions", [])
                    extractors = step_cfg.get("extractors", [])

                    proto_display = {
                        "http": "HTTP",
                        "mqtt": "MQTT",
                        "websocket": "WebSocket"
                    }.get(protocol, protocol.upper())

                    scenarios_data.append({
                        "id": f"api-{asset.id}",
                        "name": f"[接口: {proto_display}] {asset.name}",
                        "steps": [{
                            "id": f"api-{asset.id}",
                            "name": asset.name,
                            "step_type": step_type,
                            "step_config": step_cfg,
                            "is_enabled": True,
                            "pre_script": pre_script,
                            "post_script": post_script,
                            "assertions": assertions,
                            "extractors": extractors,
                            "timeout_seconds": step_cfg.get("timeout", 60)
                        }],
                        "variables": item.override_variables or {},
                        "data_table": [],
                        "setup_hooks": [],
                        "teardown_hooks": [],
                        "order_index": item.order_index
                    })

            await log_callback("info", f"加载计划 [{plan.name}], 共 {len(scenarios_data)} 个场景")

            # 4. 调用引擎执行 (传入回调)
            engine = ExecutionEngine()
            exec_result = await engine.execute(
                execution_id=execution_id,
                scenarios=scenarios_data,
                global_vars=variables,
                on_status_change=engine_status_callback
            )

            # 5. 更新顶层执行记录汇总
            report_data = engine.generate_report_data(exec_result)
            await session.execute(
                update(TestExecution)
                .where(TestExecution.id == execution_id)
                .values(
                    status=exec_result.status.value,
                    finished_at=datetime.now(timezone.utc),
                    duration_ms=exec_result.duration_ms,
                    total_steps=report_data["summary"]["total_steps"],
                    passed_steps=report_data["summary"]["passed_steps"],
                    failed_steps=report_data["summary"]["failed_steps"],
                    total_scenarios=report_data["summary"]["total_scenarios"],
                    passed_scenarios=report_data["summary"]["passed_scenarios"],
                    failed_scenarios=report_data["summary"]["failed_scenarios"],
                    avg_iteration_duration_ms=report_data["summary"]["avg_iteration_duration_ms"],
                    report_data=report_data
                )
            )
            await session.commit()

            # 6. 广播完成消息
            await manager.broadcast(execution_id, LogMessage(
                type="complete",
                data=report_data["summary"],
                timestamp=datetime.utcnow().isoformat(),
            ))

    except Exception as e:
        error_msg = f"计划执行异常: {str(e)}"
        await log_callback("error", error_msg)
        await status_callback("error")
        
        async with async_session_factory() as session:
            await session.execute(
                update(TestExecution)
                .where(TestExecution.id == execution_id)
                .values(status="error", error_message=error_msg, finished_at=datetime.now(timezone.utc))
            )
            await session.commit()
@router.get("/{execution_id}/scenarios")
async def get_execution_scenarios(
    execution_id: str,
    db: AsyncSession = Depends(get_async_session),
):
    """获取执行记录的场景列表 (第 2 级下钻)"""
    from sqlalchemy import select
    from app.models.execution_details import ScenarioExecution
    from app.models.test_scenario import TestScenario

    result = await db.execute(
        select(ScenarioExecution)
        .where(ScenarioExecution.execution_id == execution_id)
        .order_by(ScenarioExecution.created_at.asc())
    )
    scenarios = result.scalars().all()

    return [
        {
            "id": str(s.id),
            "scenario_id": str(s.scenario_id),
            "scenario_name": s.scenario_name or str(s.scenario_id),
            "status": s.status,
            "duration_ms": s.duration_ms,
            "iteration_count": s.iteration_count,
            "error_message": s.error_message,
            "created_at": s.created_at,
            "is_single_api": str(s.scenario_name).startswith("[接口]") or s.scenario_id is None
        }
        for s in scenarios
    ]


@router.get("/{execution_id}/scenarios/{scenario_exec_id}/iterations")
async def get_scenario_iterations(
    execution_id: str,
    scenario_exec_id: str,
    db: AsyncSession = Depends(get_async_session),
):
    """获取场景执行的迭代列表 (第 3 级下钻 — DDT 核心)"""
    from sqlalchemy import select
    from app.models.execution_details import IterationExecution

    result = await db.execute(
        select(IterationExecution)
        .where(IterationExecution.scenario_execution_id == scenario_exec_id)
        .order_by(IterationExecution.iteration_index.asc(), IterationExecution.created_at.asc())
    )
    iterations = result.scalars().all()
    return [
        {
            "id": str(i.id),
            "iteration_index": i.iteration_index,
            "data_row": i.data_row,
            "status": i.status.value if hasattr(i.status, 'value') else i.status,
            "duration_ms": i.duration_ms,
            "error_message": i.error_message,
        }
        for i in iterations
    ]


@router.get("/{execution_id}/iterations/{iteration_exec_id}/steps")
async def get_iteration_steps(
    execution_id: str,
    iteration_exec_id: str,
    db: AsyncSession = Depends(get_async_session),
):
    """获取迭代执行的步骤列表 (第 4 级下钻)"""
    from sqlalchemy import select
    from app.models.execution_details import StepExecution, IterationExecution, ScenarioExecution
    from app.models.test_step import TestStep
    from app.models.api_asset import ApiAsset
    from app.models.plan_item import PlanItem
    from app.models.user import User

    # 若是计划中的单接口用例(scenario_id 为空)，预取关联的 ApiAsset
    single_api_asset: ApiAsset | None = None
    iter_scen_row = (await db.execute(
        select(IterationExecution, ScenarioExecution, TestExecution)
        .join(ScenarioExecution, IterationExecution.scenario_execution_id == ScenarioExecution.id)
        .join(TestExecution, ScenarioExecution.execution_id == TestExecution.id)
        .where(IterationExecution.id == iteration_exec_id)
    )).first()
    if iter_scen_row:
        _, scen_exec, test_exec = iter_scen_row
        if scen_exec.scenario_id is None and test_exec.plan_id:
            pi = (await db.execute(
                select(PlanItem).where(
                    PlanItem.plan_id == test_exec.plan_id,
                    PlanItem.item_type == "single_api",
                    PlanItem.order_index == scen_exec.order_index,
                )
            )).scalar_one_or_none()
            if pi and pi.item_id:
                single_api_asset = await db.get(ApiAsset, pi.item_id)

    result = await db.execute(
        select(StepExecution, ApiAsset.id, ApiAsset.name, ApiAsset.case_name, User.username, User.full_name)
        .outerjoin(TestStep, TestStep.id == StepExecution.step_id)
        .outerjoin(ApiAsset, ApiAsset.id == TestStep.asset_id)
        .outerjoin(User, User.id == StepExecution.debugged_by_id)
        .where(StepExecution.iteration_execution_id == iteration_exec_id)
        .order_by(StepExecution.created_at.asc())
    )
    rows = result.all()
    items = []
    for s, asset_id, asset_name, asset_case_name, dbg_username, dbg_fullname in rows:
        final_asset_id = str(asset_id) if asset_id else (str(single_api_asset.id) if single_api_asset else None)
        final_asset_name = asset_name or (single_api_asset.name if single_api_asset else None)
        final_asset_case = asset_case_name or (single_api_asset.case_name if single_api_asset else None)
        items.append({
            "id": str(s.id),
            "step_id": str(s.step_id) if s.step_id else None,
            "step_name": s.step_name,
            "asset_id": final_asset_id,
            "asset_name": final_asset_name,
            "asset_case_name": final_asset_case,
            "step_type": s.step_type,
            "status": s.status.value if hasattr(s.status, 'value') else s.status,
            "duration_ms": s.duration_ms,
            "request_data": s.request_data,
            "response_data": s.response_data,
            "extracted_vars": s.extracted_vars,
            "assertions_result": s.assertions_result,
            "error_message": s.error_message,
            "manually_debugged": bool(s.manually_debugged),
            "debugged_by_id": str(s.debugged_by_id) if s.debugged_by_id else None,
            "debugged_by_name": (dbg_fullname or dbg_username) if (dbg_fullname or dbg_username) else None,
            "debugged_at": s.debugged_at.isoformat() if s.debugged_at else None,
            "original_status": s.original_status,
            "original_duration_ms": s.original_duration_ms,
            "original_request_data": s.original_request_data,
            "original_response_data": s.original_response_data,
            "original_extracted_vars": s.original_extracted_vars,
            "original_assertions_result": s.original_assertions_result,
            "original_error_message": s.original_error_message,
        })
    return items

