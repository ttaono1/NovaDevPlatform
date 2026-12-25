"""UI 自动化多端测试：Agent 注册/心跳/列表 + Worker 执行结果回调。

这组接口是给 ui-worker/（独立部署的 Node.js Midscene Worker 进程）调用的服务间
接口，不是给浏览器里登录用户直接调的（GET /agents 例外，给"在线 Agent"管理页用，
走正常用户鉴权）。Worker 侧鉴权用共享密钥（Header: X-Agent-Secret），见
app.core.config.Settings.ui_agent_shared_secret——留空则不校验，方便一期本地联调。

属于 app.modules.ui_automation 模块（见该包 __init__.py 说明）。

真正的步骤调度/等待逻辑在 app.modules.ui_automation.runner.UIActionRunner，
这里的 callback 路由只做两件事：
1. 如果这一步绑定了 design_frame_id，调用确定性 UI 比对引擎（复用
   app/services/ui_comparison/ 现成的引擎，不重新实现比对算法——这个引擎是
   独立的"UI 比对"模块自己的东西，不属于本模块，不搬）
2. 把结果通过 Redis 交回等待中的 UIActionRunner.execute()（见 push_ui_task_result）
"""

import json
import logging
import os
import re
import uuid
from datetime import datetime
from typing import Any, Literal, Optional

import cv2
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.modules.config_center.settings_api import get_default_prompt_by_type, get_prompt
from app.modules.ui_testing.api.ui_comparison import get_user_for_image
from app.core.config import settings
from app.core.database import get_async_session
from app.modules.ui_testing.automation.runner import push_ui_task_result, open_debug_session
from app.models.config import AIModelConfig
from app.models.ui_design_comparison import UIDesignFrame
from app.models.user import User
from app.modules.ui_testing.automation.agent_service import AgentService, AgentInfo, AgentStatus, AgentType
from app.modules.ui_testing.automation.models import UIModelFamilyRule, UIAgentInstance, UIDevice
from app.services.ai.generator import OpenAILLM, GeminiLLM
from app.services.ui_comparison import engine as ui_comparison_engine, ocr_cv
from app.services.ui_comparison.scorer import DEFAULT_PROFILES

logger = logging.getLogger(__name__)


def resolve_artifact_path(relative_path: str) -> str:
    """
    Worker 回调传回来的 screenshot_path 只是相对路径（如 {ui_task_id}/after.png），
    不直接信任 Worker 那边拼出的完整路径字符串——两边工作目录未必一致，只约定
    "同一个共享目录下的相对路径"，后端自己用本地配置的 ui_artifacts_dir 拼出真实路径。
    """
    # 防止路径穿越（../），只允许在 ui_artifacts_dir 内部
    safe_relative = os.path.normpath(relative_path).lstrip(os.sep)
    if safe_relative.startswith(".."):
        raise ValueError(f"非法的截图路径: {relative_path}")
    return os.path.join(settings.ui_artifacts_dir, safe_relative)

router = APIRouter()


async def verify_agent_secret(x_agent_secret: Optional[str] = Header(None)) -> None:
    """Worker 侧鉴权：共享密钥留空则跳过校验（一期本地联调用）"""
    if settings.ui_agent_shared_secret and x_agent_secret != settings.ui_agent_shared_secret:
        raise HTTPException(status_code=401, detail="invalid X-Agent-Secret")


# ============== Schemas ==============

class AgentRegisterRequest(BaseModel):
    agent_id: Optional[str] = Field(None, description="留空则由后端生成；Worker 重启后想复用同一身份重新注册时传原值")
    name: str
    protocols: list[str] = Field(default_factory=lambda: ["ui"])
    host: str = "localhost"
    port: int = 8080
    capabilities: list[str] = Field(default_factory=list, description="支持的平台，如 ['web']")
    max_tasks: int = 5


class AgentInfoResponse(BaseModel):
    agent_id: str
    name: str
    agent_type: str
    status: str
    protocols: list[str]
    capabilities: list[str]
    host: str
    port: int
    current_tasks: int
    max_tasks: int
    last_heartbeat: Optional[str] = None

    @classmethod
    def from_agent_info(cls, agent: AgentInfo) -> "AgentInfoResponse":
        return cls(
            agent_id=agent.agent_id,
            name=agent.name,
            agent_type=agent.agent_type.value,
            status=agent.status.value,
            protocols=agent.protocols,
            capabilities=agent.capabilities,
            host=agent.host,
            port=agent.port,
            current_tasks=agent.current_tasks,
            max_tasks=agent.max_tasks,
            last_heartbeat=agent.last_heartbeat.isoformat() if agent.last_heartbeat else None,
        )


class AgentHistoryItem(BaseModel):
    """
    ui_agent_instances 表的持久化记录——跟 AgentInfoResponse(Redis 实时数据)是两套
    独立的数据源，字段基本对齐但多一个 is_online 快照位（心跳时写入的判定结果，
    不是查询时刻的实时状态，可能跟 Redis 当下状态有几秒到几十秒的滞后）
    """
    id: uuid.UUID
    agent_id: str
    name: str
    agent_type: str
    host: str
    capabilities: list[str] | None
    max_tasks: int
    current_tasks: int
    is_online: bool
    last_heartbeat_at: Optional[datetime] = None
    alias: Optional[str] = None

    class Config:
        from_attributes = True


class AgentAliasUpdate(BaseModel):
    alias: Optional[str] = Field(None, max_length=200, description="留空/传 null 表示清空别名，展示重新回退到 name")


class ModelFamilyRuleItem(BaseModel):
    id: uuid.UUID
    keyword: str
    model_family: str
    order_index: int = 0

    class Config:
        from_attributes = True


class ModelFamilyRuleUpsert(BaseModel):
    keyword: str = Field(..., min_length=1, max_length=100)
    model_family: str = Field(..., min_length=1, max_length=50)
    order_index: int = 0


class DeviceItem(BaseModel):
    id: uuid.UUID
    name: str
    platform: str
    identifier: str
    config: dict[str, Any]
    agent_id: str
    concurrency_limit: int = 1
    is_enabled: bool = True

    class Config:
        from_attributes = True


class DeviceUpsert(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    platform: Literal["android", "ios"]
    config: dict[str, Any] = Field(..., description="Android: {udid}，iOS: {wda_host, wda_port}")
    agent_id: str = Field(..., description="这台设备归属哪个 Agent 管理")
    concurrency_limit: int = Field(1, ge=1)
    is_enabled: bool = True

    def to_identifier(self) -> str:
        """连接标识只用于展示/去重，从 config 派生，不单独让用户填，避免两处数据打架"""
        if self.platform == "android":
            return str(self.config.get("udid", ""))
        return f"{self.config.get('wda_host', '')}:{self.config.get('wda_port', '')}"


class CallbackRequest(BaseModel):
    success: bool
    response_data: dict[str, Any] = Field(default_factory=dict, description="截图路径/AI 推理摘要等")
    error_message: Optional[str] = None
    logs: list[str] = Field(default_factory=list)
    design_frame_id: Optional[str] = Field(None, description="该步骤 step_config 里绑定的设计稿画板 ID，非空则触发确定性比对")
    comparison_profile_id: Optional[str] = Field(None, description="比对容差规则，不传则用默认规则")
    screenshot_path: Optional[str] = Field(None, description="Worker 落盘的截图路径，design_frame_id 非空时用于比对")


class DebugPageOpenRequest(BaseModel):
    target_url: str = Field(..., min_length=1, description="要导航过去的调试页面 URL")
    agent_id: Optional[str] = Field(None, description="预选的 Agent ID，留空则自动分配一个支持调试模式（has_display）的在线 Agent")


class GenerateStepsRequest(BaseModel):
    description: str = Field(..., min_length=1, description="用自然语言描述测试目标，如「打开首页，登录后查看个人资料」")
    target_url: Optional[str] = Field(None, description="目标页面 URL，会作为上下文提示给模型，不强制生成 navigate 步骤时使用")
    model_id: Optional[str] = Field(None, description="指定用哪个 AIModelConfig，不传则用默认生成模型")
    prompt_id: Optional[str] = Field(None, description="指定用哪个提示词模板，不传则用 type=ui_generate_steps 的系统默认模板")


class GeneratedStepItem(BaseModel):
    name: str
    action_hint: str
    instruction: str
    value: Optional[str] = None


class GenerateStepsResponse(BaseModel):
    steps: list[GeneratedStepItem]
    warnings: list[str] = Field(default_factory=list)


# ============== Agent 注册 / 心跳 / 列表 ==============

@router.post("/agents/register", response_model=AgentInfoResponse, dependencies=[Depends(verify_agent_secret)])
async def register_agent(payload: AgentRegisterRequest):
    """Worker 启动时调用，注册自己上线"""
    agent_service = AgentService()
    agent = await agent_service.register_agent(
        agent_id=payload.agent_id,
        name=payload.name,
        agent_type=AgentType.UI,
        protocols=payload.protocols,
        host=payload.host,
        port=payload.port,
        capabilities=payload.capabilities,
        max_tasks=payload.max_tasks,
    )
    await _upsert_agent_instance(agent)
    return AgentInfoResponse.from_agent_info(agent)


@router.post("/agents/{agent_id}/heartbeat", dependencies=[Depends(verify_agent_secret)])
async def agent_heartbeat(agent_id: str):
    """Worker 定时调用，维持在线状态（超过 TTL 没心跳会被判定离线，见 agent_service.AGENT_TTL_SECONDS）"""
    agent_service = AgentService()
    ok = await agent_service.heartbeat(agent_id)
    if not ok:
        raise HTTPException(status_code=404, detail="agent not registered or already expired, please re-register")
    agent = await agent_service.get_agent(agent_id)
    if agent:
        await _upsert_agent_instance(agent)
    return {"ok": True}


@router.get("/agents", response_model=list[AgentInfoResponse])
async def list_agents(user: User = Depends(get_current_active_user)):
    """给"在线 Agent"管理页用，实时状态直接读 Redis"""
    agent_service = AgentService()
    agents = await agent_service.list_agents(agent_type=AgentType.UI)
    return [AgentInfoResponse.from_agent_info(a) for a in agents]


@router.get("/agents/history", response_model=list[AgentHistoryItem])
async def list_agent_history(
    page: int = 1,
    page_size: int = 50,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """
    含离线 Agent 的持久化记录，给"Agent 管理"页跟 /agents(只有在线) 合并展示用——
    Redis key 过期后一个 Agent 会直接从 /agents 消失，查不到"曾经注册过哪些 Agent"，
    这个接口从 ui_agent_instances 表读，离线的也在。
    """
    offset = max(page - 1, 0) * page_size
    result = await db.execute(
        select(UIAgentInstance)
        .order_by(UIAgentInstance.last_heartbeat_at.desc().nullslast())
        .offset(offset)
        .limit(page_size)
    )
    return result.scalars().all()


@router.put("/agents/{instance_id}", response_model=AgentHistoryItem)
async def update_agent_alias(
    instance_id: uuid.UUID,
    data: AgentAliasUpdate,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """改 Agent 别名——目前唯一能从管理页编辑的字段，其余字段都是心跳自动同步的，
    改了也会被下一次心跳覆盖掉，不开放编辑"""
    instance = await db.get(UIAgentInstance, instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Agent 记录不存在")
    instance.alias = data.alias
    await db.commit()
    await db.refresh(instance)
    return instance


@router.delete("/agents/{instance_id}")
async def delete_agent_instance(
    instance_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """删掉 Agent 的持久化注册记录——主要给 Worker 重启后（AGENT_ID 留空导致每次生成
    新 agent_id）产生的、永久离线的旧记录做清理用。顺手调一次 unregister_agent 清掉
    Redis 里可能残留的实时状态（正常离线的 Agent 这一步是空操作，Redis key 早就过期了；
    真删一个还在线的也不会出错，只是防御性清理）"""
    instance = await db.get(UIAgentInstance, instance_id)
    if not instance:
        raise HTTPException(status_code=404, detail="Agent 记录不存在")

    agent_id = instance.agent_id
    await db.delete(instance)
    await db.commit()

    try:
        await AgentService().unregister_agent(agent_id)
    except Exception as e:
        logger.warning(f"删除 Agent {agent_id} 时清理 Redis 实时状态失败（不影响记录已删除）: {e}")

    return {"message": "删除成功"}


@router.post("/scenarios/{scenario_id}/debug-page")
async def open_scenario_debug_page(
    scenario_id: str,
    data: DebugPageOpenRequest,
    user: User = Depends(get_current_active_user),
):
    """
    「自动化用例管理」页面"打开调试页面"按钮用——手动打开一个可见浏览器窗口并导航到
    指定 URL，不是场景步骤，不落库、不生成执行记录。调用前端应该已经把这个场景的
    device_requirement.debug_visible 持久化成 true 了（跟"调试模式"勾选框保持一致，
    否则下次"执行"会因为 debug_visible 不一致导致 Worker 把这个会话关掉重开）——
    见 runner.open_debug_session() 内的详细说明。
    """
    try:
        response_data = await open_debug_session(scenario_id, data.target_url, agent_id=data.agent_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"success": True, "response_data": response_data}


async def _upsert_agent_instance(agent: AgentInfo) -> None:
    """把 Redis 里的实时状态同步一份到 ui_agent_instances 表（供管理页查历史/离线记录）"""
    from app.core.database import async_session_factory

    async with async_session_factory() as db:
        res = await db.execute(select(UIAgentInstance).where(UIAgentInstance.agent_id == agent.agent_id))
        instance = res.scalar_one_or_none()
        if instance is None:
            instance = UIAgentInstance(agent_id=agent.agent_id)
            db.add(instance)

        instance.name = agent.name
        instance.agent_type = agent.agent_type.value
        instance.host = agent.host
        instance.capabilities = agent.capabilities
        instance.max_tasks = agent.max_tasks
        instance.current_tasks = agent.current_tasks
        instance.is_online = agent.status == AgentStatus.ONLINE
        instance.last_heartbeat_at = agent.last_heartbeat
        await db.commit()


# ============== 模型家族匹配规则（模型名 -> MIDSCENE_MODEL_FAMILY）==============
# 「自动化用例管理」页面上维护，新增/替换模型时不用改代码，见 models.py::UIModelFamilyRule

@router.get("/model-family-rules", response_model=list[ModelFamilyRuleItem])
async def list_model_family_rules(
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    res = await db.execute(select(UIModelFamilyRule).order_by(UIModelFamilyRule.order_index.asc()))
    return res.scalars().all()


@router.post("/model-family-rules", response_model=ModelFamilyRuleItem, status_code=201)
async def create_model_family_rule(
    data: ModelFamilyRuleUpsert,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    item = UIModelFamilyRule(**data.model_dump())
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return item


@router.put("/model-family-rules/{rule_id}", response_model=ModelFamilyRuleItem)
async def update_model_family_rule(
    rule_id: str,
    data: ModelFamilyRuleUpsert,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    item = await db.get(UIModelFamilyRule, uuid.UUID(rule_id))
    if not item:
        raise HTTPException(404, "规则不存在")
    for key, value in data.model_dump().items():
        setattr(item, key, value)
    await db.commit()
    await db.refresh(item)
    return item


@router.delete("/model-family-rules/{rule_id}")
async def delete_model_family_rule(
    rule_id: str,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    item = await db.get(UIModelFamilyRule, uuid.UUID(rule_id))
    if not item:
        raise HTTPException(404, "规则不存在")
    await db.delete(item)
    await db.commit()
    return {"message": "删除成功"}


# ============== 移动端设备管理（审计缺口补充：之前设备连接信息只能写死在 Worker
# .env 里，没有统一管理入口）==============
# 这组接口只管"注册表"这一层（哪些设备存在、怎么连），不管实时占用状态——占用/释放
# 走 Redis，是 runner.py 内部调用 AgentService.claim_device()/release_device()，
# 不对前端暴露单独接口，见 agent_service.py 的说明。

@router.get("/devices", response_model=list[DeviceItem])
async def list_devices(
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    res = await db.execute(select(UIDevice).order_by(UIDevice.created_at.desc()))
    return res.scalars().all()


@router.post("/devices", response_model=DeviceItem, status_code=201)
async def create_device(
    data: DeviceUpsert,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    item = UIDevice(**data.model_dump(), identifier=data.to_identifier())
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return item


@router.put("/devices/{device_id}", response_model=DeviceItem)
async def update_device(
    device_id: str,
    data: DeviceUpsert,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    item = await db.get(UIDevice, uuid.UUID(device_id))
    if not item:
        raise HTTPException(404, "设备不存在")
    for key, value in data.model_dump().items():
        setattr(item, key, value)
    item.identifier = data.to_identifier()
    await db.commit()
    await db.refresh(item)
    return item


@router.delete("/devices/{device_id}")
async def delete_device(
    device_id: str,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    item = await db.get(UIDevice, uuid.UUID(device_id))
    if not item:
        raise HTTPException(404, "设备不存在")
    await db.delete(item)
    await db.commit()
    return {"message": "删除成功"}


# ============== AI 生成步骤（自然语言目标 -> 一组 TestStep 建议）==============
# 不落库，只返回步骤数据——落库交给前端复用 UIStepTable.vue 已有的"保存全部"逻辑，
# 见 需求文档/UI自动化多端测试_实施方案.md 第 11 节"三期"。

_VALID_GENERATED_ACTION_HINTS = {"navigate", "tap", "input", "scroll", "swipe", "wait", "assert"}

_GENERATE_STEPS_FALLBACK_PROMPT = (
    "你是一名资深测试工程师，负责把用户提出的测试目标转换成一组结构化的 UI 自动化操作步骤，"
    "交给一个视觉驱动的浏览器自动化引擎执行，不依赖 CSS 选择器/XPath。"
    "严格按 JSON 数组输出，不要有多余文字：\n"
    '[{"name": "步骤名称", "action_hint": "navigate|tap|input|scroll|swipe|wait|assert", '
    '"instruction": "自然语言描述这一步做什么", "value": "可选，navigate的URL/input的输入内容/wait的等待秒数"}]\n'
    "不要生成 assert_visual_precision 类型的步骤。"
)


def _strip_json_fence(content: str) -> str:
    """LLM 即使提示了"不要输出多余内容"，也偶尔会包一层 ```json 围栏，或者前后有解释文字，防御式提取最外层 JSON 数组"""
    text = content.strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if fence_match:
        text = fence_match.group(1).strip()
    
    # 提取最外层包裹的 JSON 数组
    array_match = re.search(r"(\[[\s\S]*\])", text)
    if array_match:
        return array_match.group(1).strip()
    return text


async def _resolve_generate_llm(db: AsyncSession, model_id: str | None):
    """
    生成步骤是纯文本推理任务，不是视觉任务——跟 UIActionRunner._resolve_model_config()
    优先找"默认 UI 自动化模型"（需要能读图）不同，这里优先找"默认生成模型"，
    UI 自动化视觉模型也能凑合用于文本生成但不该是首选。
    """
    cfg: AIModelConfig | None = None
    if model_id:
        res = await db.execute(select(AIModelConfig).where(AIModelConfig.id == model_id))
        cfg = res.scalar_one_or_none()
    if not cfg:
        res = await db.execute(select(AIModelConfig).where(AIModelConfig.is_default_generate == True))
        cfg = res.scalar_one_or_none()
    if not cfg:
        res = await db.execute(select(AIModelConfig).limit(1))
        cfg = res.scalar_one_or_none()
    if not cfg:
        return None

    provider = cfg.provider.lower()
    if provider == "gemini":
        return GeminiLLM(api_key=cfg.api_key, model=cfg.model, base_url=cfg.base_url)
    return OpenAILLM(api_key=cfg.api_key, model=cfg.model, base_url=cfg.base_url)


@router.post("/generate-steps", response_model=GenerateStepsResponse)
async def generate_steps(
    payload: GenerateStepsRequest,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    llm = await _resolve_generate_llm(db, payload.model_id)
    if not llm:
        raise HTTPException(400, "没有可用的 AI 模型配置，请先去「统一配置中心」设置默认生成模型")

    # 跟 generator.py::_get_prompt_by_type_or_default 同一惯例：①显式 prompt_id 精确匹配
    # ②按 type 查数据库系统默认模板 ③都没有则用硬编码兜底
    system_prompt = None
    if payload.prompt_id:
        explicit_prompt = await get_prompt(payload.prompt_id)
        if explicit_prompt:
            system_prompt = explicit_prompt["content"]
    if system_prompt is None:
        db_prompt = await get_default_prompt_by_type("ui_generate_steps")
        system_prompt = db_prompt["content"] if db_prompt else _GENERATE_STEPS_FALLBACK_PROMPT

    user_content = f"测试目标：{payload.description}"
    if payload.target_url:
        user_content += f"\n目标页面 URL：{payload.target_url}"

    try:
        llm_response = await llm.generate(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            temperature=0.3,
            max_tokens=2048,
        )
    except Exception as e:
        logger.exception("AI 生成 UI 步骤失败")
        raise HTTPException(502, f"调用 AI 模型失败: {e}")

    try:
        parsed = json.loads(_strip_json_fence(llm_response.content))
    except json.JSONDecodeError:
        logger.warning("AI 生成 UI 步骤输出不是合法 JSON，原始内容: %s", llm_response.content[:500])
        raise HTTPException(502, "AI 输出不是合法的 JSON，换个模型或换个描述再试一次")

    if not isinstance(parsed, list):
        raise HTTPException(502, "AI 输出格式不对（不是数组），换个模型或换个描述再试一次")

    steps: list[GeneratedStepItem] = []
    warnings: list[str] = []
    for i, item in enumerate(parsed):
        if not isinstance(item, dict):
            warnings.append(f"第 {i + 1} 项不是合法对象，已跳过")
            continue
        action_hint = item.get("action_hint")
        instruction = item.get("instruction")
        if action_hint not in _VALID_GENERATED_ACTION_HINTS:
            warnings.append(f"第 {i + 1} 项 action_hint「{action_hint}」不合法，已跳过")
            continue
        if not instruction:
            warnings.append(f"第 {i + 1} 项缺少 instruction，已跳过")
            continue
        steps.append(GeneratedStepItem(
            name=item.get("name") or instruction[:50],
            action_hint=action_hint,
            instruction=instruction,
            value=item.get("value"),
        ))

    return GenerateStepsResponse(steps=steps, warnings=warnings)


# ============== 执行结果回调 ==============

@router.post("/callback/{ui_task_id}", dependencies=[Depends(verify_agent_secret)])
async def ui_task_callback(
    ui_task_id: str,
    payload: CallbackRequest,
    db: AsyncSession = Depends(get_async_session),
):
    """
    Worker 执行完一个 ui_action 步骤后回调这里。

    如果这一步绑定了 design_frame_id，先跑一次确定性比对，把分值合进
    response_data，再一起交回给等待中的 UIActionRunner。

    【真实 bug 修复】design_frame_id 只在 action_hint=assert_visual_precision 时才会
    被填（见 app/schemas/test_step.py 的校验），对这种步骤而言"比对"本身就是这一步
    唯一的目的，不是附加在别的操作上的旁路检查——之前这里的注释写的"比对失败不影响
    这一步成败判定"是错的：Worker 端 assert_visual_precision 只负责截图、不做任何
    判断，永远回 success=True，导致不管两张图差多少，这一步在界面上永远显示"通过"。
    现在改成：比对结果算出 overall_verdict="failed" 时，覆盖 payload.success，让这一步
    真的能失败；"warning"（差异在容差阈值内的轻微不一致）仍算通过，跟"UI 比对"独立模块
    自己判定整体结论时的口径一致（app/services/ui_comparison/engine.py::run_comparison
    的 S2 聚合判定策略）。
    """
    response_data = dict(payload.response_data)
    success = payload.success

    if payload.design_frame_id and payload.screenshot_path:
        try:
            comparison_result = await _run_design_comparison(
                db, payload.design_frame_id, payload.comparison_profile_id, payload.screenshot_path,
            )
            response_data["design_comparison"] = comparison_result
            if comparison_result.get("overall_verdict") == "failed":
                success = False
        except Exception as e:
            logger.exception(f"UI 自动化步骤设计稿比对失败 (ui_task_id={ui_task_id})")
            response_data["design_comparison"] = {"error": str(e)}
            # 比对流程本身跑挂了（不是"比对出差异"，是比对这件事没跑成功），
            # 不能装作这一步通过了——用户配了 design_frame_id 就是要看比对结果的
            success = False

    await push_ui_task_result(ui_task_id, {
        "success": success,
        "response_data": response_data,
        "error_message": payload.error_message,
        "logs": payload.logs,
    })
    return {"ok": True}


MAX_ARTIFACT_UPLOAD_BYTES = 20 * 1024 * 1024  # 20MB，异常上传兜底，正常截图远小于这个


@router.post("/artifacts/upload", dependencies=[Depends(verify_agent_secret)])
async def upload_artifact(
    ui_task_id: str = Form(...),
    file: UploadFile = File(...),
):
    """
    审计缺口补充：Worker 上传截图字节用，不再假设 Worker 和 backend 共享文件系统。
    之前 Worker 直接把截图写本地磁盘、只回传相对路径，backend 按自己配置的
    ui_artifacts_dir 拼出"同一个"绝对路径去读——这只在两者同机部署、或者手动挂载了
    共享目录时成立。Worker 真实场景是装在用户自己电脑上（比如连了安卓设备的那台
    机器），跟 backend 不是一台机器，这个假设不成立。现在改成 Worker 把截图字节
    通过这个接口直接传给 backend，backend 落到自己的 ui_artifacts_dir——落盘的
    最终位置和相对路径约定跟以前一模一样，下游 resolve_artifact_path/
    _run_design_comparison/get_artifact 都不用改。
    """
    content = await file.read()
    if len(content) > MAX_ARTIFACT_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"截图文件过大（>{MAX_ARTIFACT_UPLOAD_BYTES // 1024 // 1024}MB）")

    safe_filename = os.path.basename(file.filename or "after.png")
    relative_path = f"{ui_task_id}/{safe_filename}"
    absolute_path = resolve_artifact_path(relative_path)
    os.makedirs(os.path.dirname(absolute_path), exist_ok=True)
    with open(absolute_path, "wb") as f:
        f.write(content)

    return {"screenshot_path": relative_path}


@router.get("/artifacts/{ui_task_id}/{filename}")
async def get_artifact(
    ui_task_id: str,
    filename: str,
    user: User = Depends(get_user_for_image),
):
    """给前端 <img src> 直接加载 UI 自动化截图用，鉴权方式同 ui_comparison 的图片接口
    （query string 里带 token，因为 <img> 标签发不出 Authorization 请求头）"""
    path = resolve_artifact_path(f"{ui_task_id}/{filename}")
    if not os.path.exists(path):
        raise HTTPException(404, "截图不存在")
    return FileResponse(path, media_type="image/png")


async def _run_design_comparison(
    db: AsyncSession,
    design_frame_id: str,
    comparison_profile_id: str | None,
    screenshot_path: str,
) -> dict[str, Any]:
    """
    对齐 app/api/v1/ui_comparison.py::_run_comparison_task_direct 的视觉模式(visual)
    参数组装方式，直接复用同一个比对引擎——不重新实现算法，也不额外持久化
    UIComparisonExecution/UIComparisonPoint（那是"UI 比对"独立模块自己的执行记录，
    这里只是把分值作为 UI 自动化步骤执行报告的一部分）。

    一期简化：不支持 design_region/actual_region 局部框选比对，按整个画板比对；
    有需要的话跟"UI 比对"模块一样在 step_config 里加对应字段再扩展。
    """
    frame = await db.get(UIDesignFrame, uuid.UUID(design_frame_id))
    if not frame or frame.is_deleted:
        raise ValueError(f"设计稿画板不存在: {design_frame_id}")

    # screenshot_path 是 Worker 回调传来的相对路径，按本地 ui_artifacts_dir 配置拼出真实路径
    resolved_screenshot_path = resolve_artifact_path(screenshot_path)

    rules = DEFAULT_PROFILES["standard"]
    if comparison_profile_id:
        from app.models.ui_design_comparison import UIComparisonProfile
        profile = await db.get(UIComparisonProfile, uuid.UUID(comparison_profile_id))
        if profile:
            rules = profile.rules

    scale = 1.0
    scale_y = None
    img = cv2.imread(resolved_screenshot_path)
    if img is not None and frame.design_width:
        scale = img.shape[1] / frame.design_width
        if frame.design_height:
            scale_y = img.shape[0] / frame.design_height

    actual_elements = ocr_cv.build_visual_elements(resolved_screenshot_path)

    design_scale = 1.0
    if frame.reference_image_path:
        if os.path.exists(frame.reference_image_path):
            ref_img = cv2.imread(frame.reference_image_path)
            if ref_img is not None and frame.design_width:
                design_scale = ref_img.shape[1] / frame.design_width

    result = ui_comparison_engine.run_comparison(
        design_layer_tree=frame.layer_tree,
        design_frame_origin=(
            frame.layer_tree.get("absoluteBoundingBox", {}).get("x", 0),
            frame.layer_tree.get("absoluteBoundingBox", {}).get("y", 0),
        ),
        design_frame_size=(frame.design_width, frame.design_height),
        actual_elements=actual_elements,
        rules=rules,
        scale=scale,
        scale_y=scale_y,
        is_visual_mode=True,
        design_reference_image_path=frame.reference_image_path,
        design_image_scale=design_scale,
        actual_screenshot_path=resolved_screenshot_path,
    )

    return {
        "overall_verdict": result.get("overall_verdict"),
        "summary": result.get("summary"),
        "design_frame_id": design_frame_id,
    }
