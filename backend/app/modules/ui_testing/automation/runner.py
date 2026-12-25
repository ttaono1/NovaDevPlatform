"""
UI 自动化步骤执行器 (UIActionRunner)

属于 app.modules.ui_automation 模块（见该包 __init__.py 说明：这个模块只装
UI 自动化专属的东西，跟接口测试共用的调度器/模型仍留在原处）。

把 step_type=ui_action 的步骤接入 app.core.executor.runners.get_runner() 这套
多态执行器体系，跟 HttpRunner/MqttRunner/WaitRunner 是同级的正规插件——而不是
像 AIUIAutomation.vue 背后的 "ui"/"ai_explore" 分支那样另开一条独立通道（那条
处理的是完全不同的 step_config 结构，见模块内注释）。

【执行方式】
本 Runner 自己不直接操作浏览器/设备——Web/Android/iOS 的实际执行都在独立的
Node.js Worker 进程里，用 Midscene.js 驱动。这里做的事情是：

1. 变量替换（instruction/value 里的 {{var}}）
2. 解析要用哪个 AI 模型（AIModelConfig，序列化后随任务一起下发，Worker 不
   保存/硬编码任何 Key）
3. 通过 AgentService 找一个在线且空闲的 UI Agent（同一场景内的多个 UI 步骤
   走 sticky 逻辑，尽量固定分给同一个 Agent/浏览器会话）
4. 把任务塞进该 Agent 专属的 Redis Stream（见 app.modules.ui_automation.queue）
5. 挂起等待 Worker 通过 POST /ui-automation/callback/{ui_task_id} 回调结果

【等待机制为什么用 Redis BLPOP，不用进程内存里的 asyncio.Future】
本服务是 gunicorn -w N 多进程部署（见 app/api/v1/specialized_testing.py 顶部
注释里记录的真实教训：早期用内存态 WebSocket ConnectionManager 广播压测进度，
发起请求和后续连接落在不同 worker 进程，内存不共享，消息送不到，实测出现
"进度永远卡住"）。发起等待的这次 execute() 调用和 Worker 打回调 HTTP 请求，
同样可能被负载均衡到两个不同的 gunicorn worker 进程，进程内存里的
dict/asyncio.Future 对另一个进程完全不可见。所以用 Redis 的 BLPOP 做跨进程的
阻塞式一次性交接：本 Runner 在 `ui_automation:result:{ui_task_id}` 这个 key 上
BLPOP 阻塞等待，回调路由收到 Worker 回传结果后 RPUSH 到同一个 key——不管
两边分别落在哪个进程，都是走同一个共享的 Redis 实例，天然没有这个问题。

本 Runner 的 execute() 不需要知道真实的 execution_id/step_id（BaseRunner 接口
本来就不传这两个给 Runner，见 app/core/executor/engine.py::StepExecutor.
execute_step()）——用自己生成的 ui_task_id 作为关联键 + 截图目录名即可，
执行完的截图路径本身会写进这次调用返回的 StepResult.response_data，随
上层调用方一起落库，不会丢失可追溯性。

外层 engine.py 已经用 asyncio.wait_for(..., timeout_seconds) 包了一层调用，
超时会在那一层被转换成 StepStatus.ERROR；这里的 BLPOP 仍然显式传一个数值
超时兜底（避免万一外层没生效导致连接一直悬着不释放）。
"""

import logging
import time
import uuid
from typing import Any, Callable

from sqlalchemy import select

from app.core.database import async_session_factory
from app.core.executor.context import ExecutionContext
from app.core.executor.runners import BaseRunner, StepResult, StepStatus
from app.core.redis import redis_client
from app.models.config import AIModelConfig
from app.models.test_scenario import TestScenario
from app.modules.ui_testing.automation.agent_service import AgentService
from app.modules.ui_testing.automation.queue import enqueue_task

logger = logging.getLogger(__name__)

RESULT_KEY_PREFIX = "ui_automation:result:"
# BLPOP 兜底超时，正常应该由外层 engine.py 的 timeout_seconds 先触发
DEFAULT_WAIT_TIMEOUT_SECONDS = 120
# 回调把结果 RPUSH 进去后，给这个 key 一个短过期时间，防止请求方已经因为外层
# 超时提前放弃、结果没人读取时在 Redis 里永久堆积
RESULT_KEY_TTL_SECONDS = 300


def result_key(ui_task_id: str) -> str:
    return f"{RESULT_KEY_PREFIX}{ui_task_id}"


async def push_ui_task_result(ui_task_id: str, payload: dict[str, Any]) -> None:
    """Worker 回调路由调用：把结果交回等待中的 execute()（若已经没人等待，结果会在 TTL 后自动清理）"""
    import json
    key = result_key(ui_task_id)
    await redis_client.rpush(key, json.dumps(payload))
    await redis_client.expire(key, RESULT_KEY_TTL_SECONDS)


async def _resolve_scenario_context(scenario_id: str | None) -> dict[str, Any]:
    """
    一次性查出场景的 platform/device_requirement/app_launch_policy，给 execute() 用——
    二期移动端接入前这里只查 device_requirement.debug_visible（前端"调试模式"勾选框，
    一期没给它单独建列），现在扩展成把 platform（Agent 平台过滤要用）和
    app_launch_policy（Worker 那边 App 初始化策略要用）一起带出来，只查一次库。
    """
    default = {"platform": "web", "device_requirement": None, "app_launch_policy": None}
    if not scenario_id:
        return default
    async with async_session_factory() as db:
        scenario = await db.get(TestScenario, scenario_id)
        if not scenario:
            return default
        return {
            "platform": scenario.platform or "web",
            "device_requirement": scenario.device_requirement,
            "app_launch_policy": scenario.app_launch_policy,
        }


async def _find_and_claim_device(
    agent_service: AgentService,
    platform: str,
    agent_id: str,
    execution_id: str,
    pinned_device_id: str | None = None,
) -> Any | None:
    """
    审计缺口补充：按 platform + agent_id 从 UIDevice 表挑一台"这个 Agent 能连到、
    还没被占用"的设备并原子 claim。挑不到（没登记过设备，或者候选都在被占用）
    返回 None，调用方要把这个当"没有可用设备"处理，不能硬着头皮继续跑——
    Worker 收不到 device_config 就不知道连哪台设备。

    只在 platform != web 时调用；Web 场景不需要设备概念，浏览器随开随用。

    pinned_device_id：场景在 device_requirement.device_id 里预选了具体设备时传入——
    候选列表收窄成这一台，claim 不到（正被占用）就直接失败，不会静默换成别的设备
    （预选设备的语义就是"必须是这一台"，悄悄换一台会让这个功能失去意义）。
    """
    from app.modules.ui_testing.automation.models import UIDevice

    async with async_session_factory() as db:
        if pinned_device_id:
            device = await db.get(UIDevice, uuid.UUID(pinned_device_id))
            candidates = (
                [device]
                if device and device.is_enabled and device.platform == platform and device.agent_id == agent_id
                else []
            )
        else:
            res = await db.execute(
                select(UIDevice)
                .where(UIDevice.platform == platform)
                .where(UIDevice.agent_id == agent_id)
                .where(UIDevice.is_enabled == True)
            )
            candidates = res.scalars().all()

    for device in candidates:
        if await agent_service.claim_device(str(device.id), execution_id, device.concurrency_limit):
            return device
    return None


async def _resolve_model_family(db, model_name: str) -> str | None:
    """
    按 UIModelFamilyRule 表（用户在"自动化用例管理"页面自行维护的关键字匹配规则，
    见 models.py::UIModelFamilyRule）匹配模型名，找不到就返回 None——交给 Midscene
    自己报"缺配置"的清晰错误，不在这里瞎猜一个可能是错的家族。
    """
    from app.modules.ui_testing.automation.models import UIModelFamilyRule

    res = await db.execute(select(UIModelFamilyRule).order_by(UIModelFamilyRule.order_index.asc()))
    rules = res.scalars().all()
    model_lower = (model_name or "").lower()
    for rule in rules:
        if rule.keyword.lower() in model_lower:
            return rule.model_family
    return None


async def _resolve_model_config(model_id: str | None) -> dict[str, Any] | None:
    """
    解析要下发给 Worker 的 AI 模型配置，优先级：
    step_config 里指定的 model_id > 默认 UI 自动化模型 > 默认生成模型 > 随便一个启用的
    """
    async with async_session_factory() as db:
        cfg: AIModelConfig | None = None

        if model_id:
            res = await db.execute(select(AIModelConfig).where(AIModelConfig.id == model_id))
            cfg = res.scalar_one_or_none()

        if not cfg:
            res = await db.execute(select(AIModelConfig).where(AIModelConfig.is_default_ui_automation == True))
            cfg = res.scalar_one_or_none()

        if not cfg:
            res = await db.execute(select(AIModelConfig).where(AIModelConfig.is_default_generate == True))
            cfg = res.scalar_one_or_none()

        if not cfg:
            res = await db.execute(select(AIModelConfig).limit(1))
            cfg = res.scalar_one_or_none()

        if not cfg:
            return None

        from app.modules.ui_testing.automation.crypto import encrypt_for_worker

        return {
            "provider": cfg.provider,
            "model": cfg.model,
            # 审计缺口补充：之前明文塞进 Redis 任务队列，改成 AES-256-GCM 加密——
            # Worker 侧对应用 decryptFromBackend() 解密（ui-worker/src/crypto.ts），
            # 没配 UI_TASK_PAYLOAD_ENCRYPTION_KEY 时 encrypt_for_worker 原样返回明文
            # （本地联调兜底），生产环境必须配置这个密钥
            "api_key": encrypt_for_worker(cfg.api_key),
            "base_url": cfg.base_url,
            "temperature": cfg.temperature,
            "max_tokens": cfg.max_tokens,
            "model_family": await _resolve_model_family(db, cfg.model),
        }


class UIActionRunner(BaseRunner):
    """UI 自动化步骤执行器，见模块顶部说明"""

    async def execute(
        self,
        step_config: dict[str, Any],
        context: ExecutionContext,
        extractors: list[dict] | None = None,
        assertions: list[dict] | None = None,
        log_callback: Callable | None = None,
    ) -> StepResult:
        import json

        result = StepResult(status=StepStatus.RUNNING)
        start_time = time.perf_counter()
        ui_task_id = str(uuid.uuid4())
        agent_service = AgentService()
        acquired_agent_id: str | None = None
        claimed_device_id: str | None = None

        try:
            # 1. 变量替换
            resolved_config = context.substitute_dict(step_config)
            result.request_data = resolved_config

            # 2. 解析 AI 模型配置
            model_config = await _resolve_model_config(resolved_config.get("model_id"))
            if not model_config:
                result.status = StepStatus.ERROR
                result.error_message = "没有可用的 AI 模型配置（未指定 model_id，且没有默认 UI 自动化/生成模型）"
                return result

            # 3. 找一个在线且空闲的 UI Agent。三条路径：
            #    - 场景在 device_requirement.device_id 里预选了具体设备（"设备管理"页
            #      登记过的某一台）：直接定向到这台设备归属的 Agent，不走负载均衡挑选——
            #      选定了就该精确执行在这台设备上，静默换一台会让"预选设备"这个操作失去
            #      意义，所以这条路径下 Agent 不在线/无空闲槽位/设备被占用都直接失败，
            #      不回退到自动分配。
            #    - Web 场景在 device_requirement.agent_id 里预选了具体 Agent：同上，
            #      直接定向，不回退；如果场景同时开了调试模式，还要求这台 Agent 声明了
            #      has_display（否则有头浏览器在没有图形环境的机器上会直接崩溃）。
            #    - 否则走原有的按平台自动挑一个空闲 Agent（同场景内 sticky，见
            #      AgentService.find_agent_for_step 说明，platform=android/ios 时严格
            #      要求 Agent 声明了对应 capabilities，不会把移动端步骤错发给 Web-only
            #      Worker；调试模式打开时同样要求 has_display）。
            scenario_context = await _resolve_scenario_context(context.scenario_id)
            platform = scenario_context["platform"]
            device_requirement = scenario_context["device_requirement"] or {}
            debug_visible = bool(device_requirement.get("debug_visible"))
            pinned_device_id = device_requirement.get("device_id") if platform != "web" else None
            pinned_agent_id = device_requirement.get("agent_id") if platform == "web" else None

            if pinned_device_id:
                from app.modules.ui_testing.automation.models import UIDevice
                async with async_session_factory() as db:
                    pinned_device_row = await db.get(UIDevice, uuid.UUID(pinned_device_id))
                if not pinned_device_row or not pinned_device_row.is_enabled or pinned_device_row.platform != platform:
                    result.status = StepStatus.ERROR
                    result.error_message = "预选的设备不存在、已被禁用或平台不匹配，去「设备管理」页面确认"
                    return result
                pinned_agent_id = pinned_device_row.agent_id
                agent = await agent_service.get_agent(pinned_agent_id)
                if not agent:
                    result.status = StepStatus.ERROR
                    result.error_message = f"预选设备「{pinned_device_row.name}」归属的 Agent 当前不在线"
                    return result
            elif pinned_agent_id:
                agent = await agent_service.get_agent(pinned_agent_id)
                if not agent:
                    result.status = StepStatus.ERROR
                    result.error_message = "预选的 Agent 当前不在线"
                    return result
                if debug_visible and "has_display" not in agent.capabilities:
                    result.status = StepStatus.ERROR
                    result.error_message = f"预选的 Agent「{agent.name}」不支持调试模式（无可用显示环境），请换一台或关闭调试模式"
                    return result
            else:
                agent = await agent_service.find_agent_for_step(
                    step_type="ui_action",
                    scenario_id=context.scenario_id,
                    platform=platform,
                    require_display=debug_visible,
                )
                if not agent:
                    if debug_visible:
                        result.status = StepStatus.ERROR
                        result.error_message = "没有同时在线且支持调试模式（有显示环境）的 UI Agent"
                        return result
                    result.status = StepStatus.ERROR
                    result.error_message = (
                        f"没有在线的 UI Agent（Worker 未注册或已离线，平台要求：{platform}）"
                        if platform != "web" else "没有在线的 UI Agent（Worker 未注册或已离线）"
                    )
                    return result

            if not await agent_service.acquire_task(agent.agent_id):
                result.status = StepStatus.ERROR
                result.error_message = f"UI Agent {agent.name} 当前无空闲任务槽位"
                return result
            acquired_agent_id = agent.agent_id

            # 3.5 移动端还要占用一台具体设备（审计缺口补充：之前 Worker 靠自己 .env
            # 里配一个固定 UDID/WDA 地址连设备，没有统一管理、也没法多设备动态分配；
            # 现在从 UIDevice 表按 platform+agent_id 挑一台没被占用的设备，原子 claim；
            # 预选了具体设备时候选收窄成那一台，见 _find_and_claim_device 的 pinned_device_id 说明）
            device_config: dict[str, Any] | None = None
            if platform != "web":
                device = await _find_and_claim_device(
                    agent_service, platform, agent.agent_id, ui_task_id, pinned_device_id=pinned_device_id,
                )
                if not device:
                    result.status = StepStatus.ERROR
                    result.error_message = (
                        f"预选设备正被占用中，请稍后重试或换一台设备"
                        if pinned_device_id else
                        f"没有可用设备（Agent {agent.name} 名下没有登记 {platform} 设备，"
                        f"或者都被占用中——去「设备管理」页面登记/确认设备状态）"
                    )
                    return result
                claimed_device_id = str(device.id)
                device_config = device.config

            # 4. 入队
            await enqueue_task(agent.agent_id, {
                "ui_task_id": ui_task_id,
                "step_config": resolved_config,
                "model_config": model_config,
                "scenario_id": context.scenario_id,
                "debug_visible": debug_visible,
                "platform": platform,
                "app_launch_policy": scenario_context["app_launch_policy"],
                "device_config": device_config,
            })

            if log_callback:
                await log_callback("info", f"UI 步骤已下发给 Agent {agent.name}，等待执行结果...")

            # 5. 跨进程阻塞等待 Worker 回调结果（见模块顶部说明，不能用进程内存 Future）
            wait_timeout = resolved_config.get("timeout_seconds") or DEFAULT_WAIT_TIMEOUT_SECONDS
            popped = await redis_client.blpop([result_key(ui_task_id)], timeout=wait_timeout)
            if popped is None:
                result.status = StepStatus.ERROR
                result.error_message = f"等待 UI Agent {agent.name} 执行结果超时（{wait_timeout}s）"
                return result

            _key, raw_payload = popped
            callback_payload = json.loads(raw_payload)

            result.status = StepStatus.PASSED if callback_payload.get("success") else StepStatus.FAILED
            result.response_data = callback_payload.get("response_data", {})
            result.error_message = callback_payload.get("error_message")
            if claimed_device_id:
                # 顺手把这次用的设备 ID 带回去，execution.py 的 step_end 处理会读这个
                # 字段写进 TestExecution.device_id（可观测性字段，见那边的说明）
                result.response_data["device_id"] = claimed_device_id
            if callback_payload.get("logs") and log_callback:
                for line in callback_payload["logs"]:
                    await log_callback("info", line)

        except Exception as e:
            result.status = StepStatus.ERROR
            result.error_message = f"UI 步骤执行异常: {e}"
            logger.exception(f"UIActionRunner 执行失败 (ui_task_id={ui_task_id})")
        finally:
            if acquired_agent_id:
                await agent_service.release_task(acquired_agent_id)
            if claimed_device_id:
                await agent_service.release_device(claimed_device_id)
            result.duration_ms = int((time.perf_counter() - start_time) * 1000)

        return result


async def open_debug_session(scenario_id: str, target_url: str, agent_id: str | None = None) -> dict[str, Any]:
    """
    手动打开一个调试用的浏览器页面，给「自动化用例管理」页面的"打开调试页面"按钮用——
    不是场景的一个步骤，不经过 execute_scenario/TestExecution 那整套落库流程，只是单独
    派发一个轻量任务给 Worker，让它把这个 scenario_id 对应的调试会话打开并导航过去。

    之所以能这么轻：action_hint="navigate" 在 Worker 那边就是纯 page.goto()，不需要
    Midscene AI 推理，所以这里 model_config 直接给空字典——即使这套安装还没配置任何
    AI 模型，这个纯导航功能也能正常用，不依赖 AI 配置。

    Worker 侧的会话缓存（executor.ts::getSession）按 scenario_id 复用，只要这次和之后
    的执行都用同一个 debug_visible=true，就会一直是同一个浏览器窗口/页面，不会重新开关——
    这也是为什么调用方（api.py 的路由）必须在调这个函数前，先把
    TestScenario.device_requirement.debug_visible 持久化成 true，不然下一次"执行"读到
    的还是旧值，会因为 debug_visible 不一致导致 Worker 把这个会话关掉重开。

    只支持 Web 平台——Android/iOS 没有"调试页面"这个概念（设备状态在设备本身上，不是
    靠打开一个网页）。

    这个函数本身永远是 debug_visible=True（打开调试页面=必须拉起一个有头浏览器），所以
    不管是 agent_id 手动指定还是自动分配，都强制要求 Agent 声明了 has_display——不满足
    直接拒绝，不会把任务派发给没有图形环境的 Worker 导致它崩溃（见 displayDetect.ts）。

    agent_id: 场景在 device_requirement.agent_id 里预选了具体 Agent 时传入——直接定向，
    不满足 has_display 或不在线都直接失败，不回退到自动分配（语义同 pinned_device_id）。
    """
    import json

    scenario_context = await _resolve_scenario_context(scenario_id)
    platform = scenario_context["platform"]
    if platform != "web":
        raise ValueError("打开调试页面目前只支持 Web 平台")

    ui_task_id = str(uuid.uuid4())
    agent_service = AgentService()

    if agent_id:
        agent = await agent_service.get_agent(agent_id)
        if not agent:
            raise ValueError("预选的 Agent 当前不在线")
        if "has_display" not in agent.capabilities:
            raise ValueError(f"预选的 Agent「{agent.name}」不支持调试模式（无可用显示环境），请换一台")
    else:
        agent = await agent_service.find_agent_for_step(
            step_type="ui_action", scenario_id=scenario_id, platform=platform, require_display=True,
        )
        if not agent:
            raise ValueError("没有同时在线且支持调试模式（有显示环境）的 UI Agent")

    if not await agent_service.acquire_task(agent.agent_id):
        raise ValueError(f"UI Agent {agent.name} 当前无空闲任务槽位")

    try:
        await enqueue_task(agent.agent_id, {
            "ui_task_id": ui_task_id,
            "step_config": {
                "action_hint": "navigate",
                "instruction": "打开调试页面",
                "value": target_url,
            },
            "model_config": {},
            "scenario_id": scenario_id,
            "debug_visible": True,
            "platform": "web",
            "app_launch_policy": scenario_context["app_launch_policy"],
            "device_config": None,
        })

        # 纯导航+截图，不需要正常步骤那么长的超时兜底
        popped = await redis_client.blpop([result_key(ui_task_id)], timeout=30)
        if popped is None:
            raise ValueError("打开调试页面超时（30s），确认 Worker 进程是否还在正常处理任务")

        _key, raw_payload = popped
        callback_payload = json.loads(raw_payload)
        if not callback_payload.get("success"):
            raise ValueError(callback_payload.get("error_message") or "打开调试页面失败")
        return callback_payload.get("response_data", {})
    finally:
        await agent_service.release_task(agent.agent_id)
