"""
步骤执行引擎 (DDT - Data Driven Testing)

编排场景和步骤的执行流程，支持数据驱动测试。

================================================================================
【设计说明】执行流程 (Phase 3 — DDT 架构)
================================================================================

场景执行流程 (ScenarioExecutor):
  1. 加载环境变量 → global_vars
  2. 合并场景局部变量 → scenario_vars
  3. 执行 setup_hooks (仅 1 次)
     └── 每个 hook 作为 TestStep 执行，提取变量写入 scenario_vars
  4. 确定数据源:
     ├── data_table 有数据 → 按行循环 (N 次)
     ├── data_table 为空   → 单次执行 (iteration_index=0, data_row=None)
  5. 遍历 data_table (或单次):
     └── for (index, row) in enumerate(data_table or [None]):
           ├── 注入 row → data_driven_vars 层
           ├── 按 order_index 执行 test_steps
           │     ├── 变量替换 (按优先级: 系统 > 数据驱动 > 提取 > 场景 > 全局)
           │     ├── Runner.execute()
           │     ├── apply_extractors() → 写入 extracted_vars
           │     └── run_assertions()
           └── 记录本次迭代结果 → IterationResult
  6. 执行 teardown_hooks (仅 1 次)
  7. 汇总 → ScenarioResult (含 iteration_results[])

单步骤执行流程 (StepExecutor):
  1. 执行 pre_script（如有）
  2. 根据 step_type 选择对应的 Runner
  3. Runner.execute() 执行步骤配置
  4. 执行 extractors 提取变量
  5. 执行 assertions 进行断言
  6. 执行 post_script（如有）
  7. 记录结果

================================================================================
"""

import asyncio
import logging
import time
import math
from datetime import datetime, timezone
import hmac
import hashlib
import json
import base64
import urllib.parse
from dataclasses import dataclass, field
from typing import Any, Iterable, Callable, Awaitable
from uuid import UUID
import uuid

from app.core.executor.context import ExecutionContext, ScriptRequest, ScriptResponse

logger = logging.getLogger(__name__)
from app.core.executor.script_utils import install_script_dependencies
from app.core.executor.runners import (
    BaseRunner,
    StepResult,
    StepStatus,
    get_runner,
)
from app.models.test_step import StepType
from app.modules.ui_testing.automation.agent_service import AgentService, get_agent_registry


# ============== 结果数据类 ==============

@dataclass
class IterationResult:
    """单次迭代（数据驱动循环）执行结果"""
    iteration_index: int
    data_row: dict[str, Any] | None = None
    status: StepStatus = StepStatus.PENDING
    duration_ms: int = 0
    step_results: list[StepResult] = field(default_factory=list)
    error_message: str | None = None

    @property
    def total_steps(self) -> int:
        return len(self.step_results)

    @property
    def passed_steps(self) -> int:
        return sum(1 for r in self.step_results if r.status == StepStatus.PASSED)

    @property
    def failed_steps(self) -> int:
        # 非 PASSED 即算失败(含 error/skipped),保证 total_steps == passed_steps + failed_steps 恒成立
        return sum(1 for r in self.step_results if r.status != StepStatus.PASSED)


@dataclass
class ScenarioResult:
    """场景执行结果（含多次迭代）"""
    scenario_id: str
    scenario_name: str
    status: StepStatus = StepStatus.PENDING
    duration_ms: int = 0
    iteration_results: list[IterationResult] = field(default_factory=list)
    setup_results: list[StepResult] = field(default_factory=list)
    teardown_results: list[StepResult] = field(default_factory=list)
    error_message: str | None = None
    # 压测模式下按秒采样的"当前并发数"序列: [{"t": 0, "concurrency": 3}, ...]，
    # 供测试报告画并发数趋势线用；非压测模式恒为空列表
    concurrency_samples: list[dict[str, Any]] = field(default_factory=list)
    # 独立单接口压测模式(perf_mode='individual')下，每个接口(step_id/step_name)单独
    # 一轮压测的实际墙钟耗时ms，供 compute_step_stats 算该接口自己的 TPS 用；
    # 链路混合模式(perf_mode='link')下恒为空字典，回退用整个场景的墙钟耗时
    per_step_wall_ms: dict[str, int] = field(default_factory=dict)

    @property
    def iteration_count(self) -> int:
        return len(self.iteration_results)

    @property
    def total_steps(self) -> int:
        """所有迭代的总步骤数"""
        return sum(ir.total_steps for ir in self.iteration_results)

    @property
    def passed_steps(self) -> int:
        return sum(ir.passed_steps for ir in self.iteration_results)

    @property
    def failed_steps(self) -> int:
        return sum(ir.failed_steps for ir in self.iteration_results)

    # 向后兼容: step_results 属性 (展平所有迭代的步骤)
    @property
    def step_results(self) -> list[StepResult]:
        results = []
        for ir in self.iteration_results:
            results.extend(ir.step_results)
        return results


@dataclass
class ExecutionResult:
    """整体执行结果 (Plan 级)"""
    execution_id: str
    status: StepStatus = StepStatus.PENDING
    duration_ms: int = 0
    scenario_results: list[ScenarioResult] = field(default_factory=list)
    error_message: str | None = None

    @property
    def total_scenarios(self) -> int:
        return len(self.scenario_results)

    @property
    def passed_scenarios(self) -> int:
        return sum(1 for r in self.scenario_results if r.status == StepStatus.PASSED)


# ============== 步骤执行器 ==============

class StepExecutor:
    """
    步骤执行器

    负责单个步骤的执行，包括：
    - 前置脚本执行
    - Runner 调用
    - 变量提取
    - 断言验证
    - 后置脚本执行
    """

    def __init__(self, agent_service: AgentService | None = None):
        self._agent_service = agent_service or AgentService()

    async def execute_step(
        self,
        step_type: str,
        step_config: dict[str, Any],
        context: ExecutionContext,
        step_id: str | None = None,
        step_name: str | None = None,
        extractors: list[dict] | None = None,
        assertions: list[dict] | None = None,
        pre_script: str | None = None,
        post_script: str | None = None,
        timeout_seconds: int = 30,
    ) -> StepResult:
        # 默认名称逻辑
        if not step_name:
            step_name = f"Unnamed {step_type.upper()} Step"
            
        result = StepResult(
            status=StepStatus.RUNNING,
            step_id=step_id,
            step_name=step_name,
            step_type=step_type,
            request_data=step_config
        )
        start_time = time.perf_counter()
        script_errors = []

        try:
            # 1. 执行前置脚本
            if pre_script:
                try:
                    await self._execute_script(
                        script=pre_script,
                        context=context,
                        request_config=step_config
                    )
                except Exception as e:
                    script_errors.append(f"前置脚本执行失败: {e}")

            # 2. 获取 Runner
            runner = get_runner(step_type)

            # 3. 执行步骤（带超时）
            try:
                exec_result = await asyncio.wait_for(
                    runner.execute(
                        step_config=step_config,
                        context=context,
                        extractors=extractors,
                        assertions=assertions,
                    ),
                    timeout=timeout_seconds,
                )
                # 保持原有的步信息
                exec_result.step_id = result.step_id
                exec_result.step_name = result.step_name
                exec_result.step_type = result.step_type
                result = exec_result
            except asyncio.TimeoutError:
                result.status = StepStatus.ERROR
                result.error_message = f"步骤执行超时 ({timeout_seconds}s)"
            except Exception as e:
                result.status = StepStatus.ERROR
                result.error_message = f"执行异常: {e}"

            # 4. 执行后置脚本
            if post_script and result.status != StepStatus.ERROR:
                try:
                    await self._execute_script(
                        script=post_script,
                        context=context,
                        request_config=step_config,
                        response_data=result.response_data
                    )
                except Exception as e:
                    script_errors.append(f"后置脚本执行失败: {e}")

            # 如果有脚本错误，合并到 error_message
            if script_errors:
                err_msg = "[脚本错误]\n" + "\n".join(script_errors)
                
                # 如果接口也失败了且没有由 Runner 设置的详细错误信息（通常是状态码不对），提供一个简报
                if result.status in (StepStatus.FAILED, StepStatus.ERROR) and not result.error_message:
                    if result.response_data:
                        result.error_message = f"[接口报告] 状态码: {result.response_data.get('status_code')}"
                    else:
                        result.error_message = "[接口报告] 未能成功返回响应"

                if result.error_message:
                    result.error_message = f"{err_msg}\n\n{result.error_message}"
                else:
                    result.error_message = err_msg
                
                # 如果脚本报错但请求成功，建议维持 FAILED 或原有状态而不是 ERROR (系统崩溃)
                if result.status == StepStatus.PASSED:
                    result.status = StepStatus.FAILED

        except Exception as e:
            result.status = StepStatus.ERROR
            result.error_message = f"步骤引擎内部错误: {e}"
            print(f"DEBUG: StepExecutor.execute_step Internal Error: {e}")
        finally:
            result.duration_ms = int((time.perf_counter() - start_time) * 1000)

        return result

    async def _execute_script(
        self,
        script: str,
        context: ExecutionContext,
        request_config: dict | None = None,
        response_data: dict | None = None,
        log_callback: Callable | None = None
    ) -> None:
        """执行脚本"""
        script_logs = []

        def _capture_print(*args, **kwargs):
            sep = kwargs.get('sep', ' ')
            line = sep.join(str(a) for a in args)
            script_logs.append(line)
            if log_callback:
                log_callback(f"[Script] {line}")
            print(*args, **kwargs)

        variables_dict = context.variables
        script_env = {
            "ctx": context,
            "variables": variables_dict,
            "print": _capture_print,
            "time": time,
            "uuid": uuid,
            "hmac": hmac,
            "hashlib": hashlib,
            "json": json,
            "base64": base64,
            "urllib": urllib,
            "quote": urllib.parse.quote,
            "urlparse": urllib.parse.urlparse,
        }

        # 尝试注入 Crypto (pycryptodome)
        try:
            from Crypto.PublicKey import RSA
            from Crypto.Cipher import PKCS1_v1_5
            script_env["RSA"] = RSA
            script_env["PKCS1_v1_5"] = PKCS1_v1_5
            import Crypto
            script_env["Crypto"] = Crypto
        except ImportError:
            pass

        # 包装 Request 对象 (传入 variables 引用以支持 live evaluation)
        if request_config is not None:
            script_env["request"] = ScriptRequest(request_config, ctx=context, variables=variables_dict)

        # 包装 Response 对象
        if response_data is not None:
            script_env["response"] = ScriptResponse(response_data)

        try:
            # 执行脚本
            exec(script, script_env)
            
            # 同步变量修改回 context
            vars_snapshot = script_env.get("variables")
            if isinstance(vars_snapshot, dict):
                for k, v in vars_snapshot.items():
                    context.set(k, v, scope="extracted")
            
            # 如果是前置脚本，请求配置可能被修改
            if request_config is not None:
                final_req = script_env.get("request")
                if isinstance(final_req, ScriptRequest):
                    request_config.update(final_req.to_dict())
                
        except Exception as e:
            # 尝试提取脚本中的行号
            import traceback
            import sys
            exc_type, exc_value, exc_traceback = sys.exc_info()
            # extract_tb 返回一个类列表对象，最后一个通常是脚本内的错误
            tb_entries = traceback.extract_tb(exc_traceback)
            line_num = "unknown"
            for entry in tb_entries:
                if entry.filename == "<string>":
                    line_num = entry.lineno
                    break
            
            raise Exception(f"(Line {line_num}) {str(e)}")


# ============== 场景执行器 (DDT 核心) ==============

class ScenarioExecutor:
    """
    场景执行器 (DDT 数据驱动)

    负责单个场景的执行，包括：
    - 初始化场景变量
    - 执行 Setup Hooks (仅 1 次)
    - 按 DataTable 行数循环执行核心 Steps
    - 执行 Teardown Hooks (仅 1 次)
    - 处理失败策略 (continue_on_failure)

    支持两种模式：
    - 数据驱动模式：data_table 有多行数据，循环 N 次
    - 单次执行模式：data_table 为空，仅执行 1 次（无数据注入）
    """

    def __init__(self, step_executor: StepExecutor | None = None):
        self._step_executor = step_executor or StepExecutor()

    async def execute_scenario(
        self,
        scenario_id: str,
        scenario_name: str,
        steps: list[dict[str, Any]],
        context: ExecutionContext,
        variables: dict[str, Any] | None = None,
        data_table: list[dict[str, Any]] | None = None,
        setup_hooks: list[dict[str, Any]] | None = None,
        teardown_hooks: list[dict[str, Any]] | None = None,
        continue_on_failure: bool = False,
        # 性能测试参数
        is_perf_test: bool = False,
        concurrency_count: int = 1,
        perf_iteration_count: int = 1,
        perf_stop_mode: str = "iterations",
        ramp_up_seconds: int = 0,
        duration_seconds: int | None = None,
        perf_mode: str = "link",
        order_index: int = 0,
        # 向后兼容旧参数
        setup_script: str | None = None,
        teardown_script: str | None = None,
        on_status_change: Callable[[str, dict[str, Any]], Awaitable[Any]] | None = None,
        execution_timeout_seconds: int | None = None,
    ) -> ScenarioResult:
        """
        执行场景 (支持数据驱动)

        Args:
            scenario_id: 场景 ID
            scenario_name: 场景名称
            steps: 核心步骤列表 (循环体内执行)
            context: 执行上下文
            variables: 场景级变量
            data_table: 数据驱动表 (如 [{"user": "a", "pwd": "1"}, ...])
                        为空或 None 时退化为单次执行
            setup_hooks: Setup 步骤列表 (仅执行 1 次)
            teardown_hooks: Teardown 步骤列表 (仅执行 1 次)
            continue_on_failure: 失败是否继续
            setup_script: (兼容) 旧版 setup 脚本
            teardown_script: (兼容) 旧版 teardown 脚本
            execution_timeout_seconds: 审计缺口补充——整个场景的墙钟时间上限，超过
                之后不再启动新步骤（不打断已经在跑的那一步：跨 async 边界的强制取消
                更容易引入新 bug，且现有 step 级 timeout_seconds 本身就会兜住单步不会
                无限挂）。不传/None 表示不限制，保持原有行为不变。

        Returns:
            ScenarioResult: 场景执行结果 (含迭代结果)
        """
        result = ScenarioResult(
            scenario_id=scenario_id,
            scenario_name=scenario_name,
            status=StepStatus.RUNNING,
        )
        start_time = time.perf_counter()
        deadline = (start_time + execution_timeout_seconds) if execution_timeout_seconds else None

        # 发送起始状态回调
        if on_status_change:
            await on_status_change("scenario_start", {
                "scenario_id": scenario_id,
                "scenario_name": scenario_name,
                "order_index": order_index
            })

        try:
            # ========== 0. 记录当前场景 ID (供回调使用) ==========
            context.scenario_id = scenario_id

            # ========== 1. 初始化场景变量 ==========
            if variables:
                for key, value in variables.items():
                    context.set(key, value, scope="scenario")

            # ========== 2. 执行 Setup Hooks (仅 1 次) ==========
            if setup_hooks:
                setup_results = await self._execute_hooks(
                    hooks=setup_hooks,
                    context=context,
                    phase="setup",
                    on_status_change=on_status_change
                )
                result.setup_results = setup_results
                # 如果 setup 失败，中止执行
                if any(r.status in (StepStatus.FAILED, StepStatus.ERROR) for r in setup_results):
                    result.status = StepStatus.ERROR
                    result.error_message = "Setup hooks 执行失败"
                    return result
            elif setup_script:
                # 向后兼容旧版 setup_script
                try:
                    await self._execute_script(setup_script, context)
                except Exception as e:
                    result.status = StepStatus.ERROR
                    result.error_message = f"Setup script 执行失败: {e}"
                    return result

            # ========== 2.5 混编优化：MQTT 预订阅 ==========
            # 扫描 steps，提取 mqtt_subscribe / mqtt_wait 的 topic，提前订阅，保障消息不丢失
            from app.core.executor.runners import MqttRunner, get_runner
            for step in steps:
                if step.get("is_enabled", True) and step.get("step_type") in ("mqtt_subscribe", "mqtt_wait", "mqtt_pub_sub"):
                    cfg = step.get("step_config", {})
                    # 对于预订阅，尽力替换变量（通常环境和 Broker 是全局/场景级的）
                    topic_key = "sub_topic" if step.get("step_type") == "mqtt_pub_sub" else "topic"
                    topic = context.substitute(cfg.get(topic_key, ""))
                    broker = context.substitute(cfg.get("broker", ""))
                    if topic and broker and "{{" not in topic and "{{" not in broker:
                        try:
                            mqtt_runner = get_runner(step.get("step_type"))
                            if isinstance(mqtt_runner, MqttRunner):
                                tls_config: dict = {}
                                if cfg.get("ca_cert_id"): tls_config["ca_cert_id"] = cfg["ca_cert_id"]
                                if cfg.get("client_cert_id"): tls_config["client_cert_id"] = cfg["client_cert_id"]
                                if cfg.get("client_key_id"): tls_config["client_key_id"] = cfg["client_key_id"]
                                if cfg.get("tls_insecure"): tls_config["insecure"] = True

                                client = await mqtt_runner._pool.get_client(
                                    broker=broker,
                                    client_id=cfg.get("client_id"),
                                    username=cfg.get("username"),
                                    password=cfg.get("password"),
                                    tls_config=tls_config or None,
                                )
                                await client.subscribe(topic)
                                print(f"[MQTT Pre-subscribe] 预订阅成功: {topic}")
                        except Exception as e:
                            print(f"[MQTT Pre-subscribe] failed for topic {topic}: {e}")

            # ========== 3. 处理 Run Once 步骤 (仅 1 次) ==========
            run_once_steps = [s for s in steps if s.get("is_run_once", False)]
            remaining_steps = [s for s in steps if not s.get("is_run_once", False)]
            
            # ========== 3. 执行仅执行一次的步骤 (Setup Steps) ==========
            if run_once_steps:
                if on_status_change:
                    await on_status_change("iteration_start", {
                        "scenario_id": scenario_id,
                        "iteration_index": -1,
                        "data_row": {"_type": "run_once"},
                        "status": "running"
                    })

                for step in run_once_steps:
                    if not step.get("is_enabled", True):
                        continue
                    if deadline and time.perf_counter() > deadline:
                        logger.warning(f"场景 {scenario_id} 执行超时（{execution_timeout_seconds}s），停止启动新步骤")
                        result.status = StepStatus.ERROR
                        result.error_message = f"场景执行超时（超过 {execution_timeout_seconds} 秒），剩余步骤未执行"
                        return result
                    step_result = await self._step_executor.execute_step(
                        step_type=step.get("step_type", ""),
                        step_config=step.get("step_config", {}),
                        context=context,
                        step_id=str(step.get("id")) if step.get("id") else None,
                        step_name=step.get("name"),
                        extractors=step.get("extractors"),
                        assertions=step.get("assertions"),
                        pre_script=step.get("pre_script"),
                        post_script=step.get("post_script"),
                        timeout_seconds=step.get("timeout_seconds", 30),
                    )
                    # 记录在 setup_results 中或单独分类
                    result.setup_results.append(step_result)
                    
                    if on_status_change:
                        await on_status_change("step_end", {
                            "scenario_id": scenario_id,
                            "step_id": step_result.step_id,
                            "step_name": step_result.step_name,
                            "step_type": step.get("step_type", "http"),
                            "status": step_result.status.value if hasattr(step_result.status, 'value') else step_result.status,
                            "duration_ms": step_result.duration_ms,
                            "iteration_index": -1,
                            "is_run_once": True,
                            "request_data": step_result.response_data.get("request") if step_result.response_data else None,
                            "response_data": step_result.response_data,
                            "error_message": step_result.error_message,
                            "assertions_result": step_result.assertions_result,
                            "extracted_vars": step_result.extracted_vars,
                            "completed_at": datetime.now(timezone.utc),
                        })

                    if step_result.status in (StepStatus.FAILED, StepStatus.ERROR):
                        result.status = StepStatus.ERROR
                        result.error_message = f"仅执行一次的步骤 '{step.get('name')}' 失败"
                        
                        if on_status_change:
                            await on_status_change("iteration_end", {
                                "scenario_id": scenario_id,
                                "iteration_index": -1,
                                "status": "failed",
                                "duration_ms": int((time.perf_counter() - start_time) * 1000)
                            })
                        return result

                if on_status_change:
                    await on_status_change("iteration_end", {
                        "scenario_id": scenario_id,
                        "iteration_index": -1,
                        "status": "passed",
                        "duration_ms": int((time.perf_counter() - start_time) * 1000)
                    })

            # ========== 4. 执行循环体 (DDT 或 性能测试) ==========
            all_iterations_passed = True

            # "仅执行一次"的 setup 步骤(比如登录)提取到的变量(如 auth_token)要作为
            # 每轮迭代的基线——每轮迭代开始时重置提取变量应该回到这个基线,而不是清空成空字典,
            # 否则 setup 步骤提取的值第一轮迭代一开始就会被清掉,后续步骤全部拿不到
            base_extracted_vars = dict(context.extracted_vars)

            if is_perf_test:
                # 性能测试模式：固定数量的 worker 循环领取迭代任务(不是"一次性建好N个
                # 任务+信号量限流"),这样"按时长持续压"和"渐进加压错峰启动"才有地方挂。
                # - 按迭代数模式(perf_stop_mode='iterations'): worker 抢一个共享计数器,
                #   抢到就跑一轮,总数到了 perf_iteration_count 就退出——和旧实现的最终
                #   效果等价(总迭代数固定，并发度是 concurrency_count)。
                # - 按时长模式(perf_stop_mode='duration'): worker 拿到时间片就循环执行，
                #   直到墙钟时间过了 duration_seconds 才停(优雅停止——当前正在跑的这一轮
                #   会跑完，不强行 cancel)，总迭代数由跑多久+并发度自然决定。
                #
                # perf_mode='link'(默认) 用 remaining_steps 整体跑一轮；perf_mode='individual'
                # 对 remaining_steps 里每个接口单独跑一轮——两种模式共用下面这套 worker 池 +
                # 采样器逻辑(_run_perf_batch)，区别只是"喂给 _execute_iteration 的 steps 列表"，
                # 不新增另一套迭代执行器，也不改动 base_extracted_vars 的取值/复用方式。
                #
                # perf_test_start 是整个压测阶段(可能包含多轮 batch)共用的起始锚点，专门给
                # 并发采样点的 "t" 字段用——如果每个 batch 各自从 0 开始计时，individual 模式下
                # 后一个接口的采样点会和前一个接口在相同的 t 上撞车、互相覆盖，报告里合并出来的
                # 并发趋势线会在真实时间靠后的位置整段变成 0(TPS/响应时间趋势是按请求的真实
                # 时间戳单独算的，不受这个影响，仍然准确)。batch_start 仍保留给"按时长停止"的
                # 判断条件和单接口自己的墙钟耗时(per_step_wall_ms)用，语义不变——每个接口依然是
                # 独立跑满自己的 duration_seconds/perf_iteration_count。
                perf_test_start = time.perf_counter()

                async def _run_perf_batch(
                    batch_steps: list[dict[str, Any]],
                ) -> tuple[list[IterationResult], list[dict[str, Any]], int]:
                    """跑一整轮 worker 池压测，返回 (本轮迭代结果, 本轮并发采样点, 本轮墙钟耗时ms)。"""
                    batch_results: list[IterationResult] = []
                    results_lock = asyncio.Lock()
                    counter_state = {"n": 0}
                    in_flight_state = {"n": 0}  # 当前正在执行中(未完成)的迭代数,采样器读这个算并发数趋势
                    batch_start = time.perf_counter()

                    # 状态回调(iteration_start/step_end/iteration_end)在 engine_status_callback
                    # 里每次都要新开一个 DB session + commit,step_end 还要再等两次 WebSocket
                    # 推送——这堆 I/O 如果像非压测路径那样同步 await 在 worker 循环里,concurrency_
                    # count 个 worker 会被这堆记录开销拖慢,实际达成的并发远低于配置值(压测报告因此
                    # 失真,配的并发越高失真越严重)。这里用一个生产者/消费者队列把"记录这件事"从
                    # worker 的请求节奏里摘出来：worker 只管 await queue.put(...)(几乎不耗时,不等
                    # 真正的 DB commit/WS 往返),由下面这个独立协程串行消费、按原样调真正的
                    # on_status_change。有界(maxsize=2000)是极端场景下的背压安全阀，不是常态限流。
                    #
                    # 顺序安全性：同一个 worker 处理同一轮迭代时 iteration_start→step_end(×N)→
                    # iteration_end 是同一个协程内严格顺序的 put 调用，不会被自己打断；Queue 严格
                    # FIFO + 单一消费者串行处理，保证了同一迭代内部的顺序（engine_status_callback
                    # 里 step_end 靠 iteration_start 建的 iteration_exec_ids[index] 关联记录，顺序
                    # 反了就会关联不上）。不同迭代之间交叉到达没关系。scenario_start/scenario_end
                    # 这两个事件在 _run_perf_batch 外部、仍然走原始 on_status_change 同步 await，不
                    # 经过这个队列——_run_perf_batch 只会在 scenario_start 跑完之后才被调用，
                    # scenario_end 也只会在这里的队列排空之后才触发，顺序天然是对的，不要把这个队列
                    # 挪到 scenario_start 之前创建，否则这个前提会被破坏。
                    status_queue: asyncio.Queue = asyncio.Queue(maxsize=2000)
                    queue_put_blocked_logged = False

                    async def queued_on_status_change(event_type: str, data: dict[str, Any]):
                        nonlocal queue_put_blocked_logged
                        if status_queue.full() and not queue_put_blocked_logged:
                            queue_put_blocked_logged = True
                            logger.warning(
                                f"场景 {context.scenario_id} 压测状态回调队列已满(2000)，"
                                "消费速度跟不上产生速度，worker 会被短暂阻塞——检查数据库/WebSocket 是否异常缓慢"
                            )
                        await status_queue.put((event_type, data))

                    async def status_consumer():
                        while True:
                            try:
                                item = await status_queue.get()
                                try:
                                    if item is None:
                                        return
                                    event_type, data = item
                                    if on_status_change:
                                        await on_status_change(event_type, data)
                                finally:
                                    status_queue.task_done()
                            except Exception as e:
                                # 整个循环体都包在这里，不只是包 on_status_change 调用本身——
                                # 避免消费者自己代码里的 bug 导致任务意外死掉、卡死后续所有
                                # queue.join() 等待
                                logger.warning(f"场景 {context.scenario_id} 压测状态回调消费失败: {e}")

                    consumer_task = asyncio.create_task(status_consumer())

                    async def perf_worker(start_delay: float):
                        if start_delay > 0:
                            await asyncio.sleep(start_delay)
                        while True:
                            if perf_stop_mode == "duration":
                                if duration_seconds is not None and time.perf_counter() - batch_start >= duration_seconds:
                                    return
                            async with results_lock:
                                if perf_stop_mode != "duration" and counter_state["n"] >= perf_iteration_count:
                                    return
                                counter_state["n"] += 1
                                my_index = counter_state["n"]
                                in_flight_state["n"] += 1

                            # 并发模式下使用独立 Context 副本，防止变量污染
                            iter_context = context.copy()

                            # 性能测试集成 DDT：仅读取第一行数据作为公共参数 (避免压测数据漂移)
                            data_row = data_table[0] if data_table else None

                            try:
                                ir = await self._execute_iteration(
                                    iteration_index=my_index,
                                    data_row=data_row,
                                    steps=batch_steps,
                                    context=iter_context,
                                    continue_on_failure=continue_on_failure,
                                    on_status_change=queued_on_status_change,
                                    base_extracted_vars=base_extracted_vars,
                                )
                            finally:
                                async with results_lock:
                                    in_flight_state["n"] -= 1
                            async with results_lock:
                                batch_results.append(ir)

                    # 每秒采样一次"当前正在执行中的迭代数"，供报告画并发数趋势线用。
                    # 用 Event 控制停止而不是 cancel 任务，避免采样写一半被打断
                    batch_samples: list[dict[str, Any]] = []
                    sampling_stop = asyncio.Event()

                    async def concurrency_sampler():
                        while not sampling_stop.is_set():
                            now_perf = time.perf_counter()
                            elapsed = now_perf - perf_test_start
                            batch_samples.append({
                                "t": round(elapsed, 1),
                                "concurrency": in_flight_state["n"],
                            })
                            try:
                                next_tick = math.floor(elapsed) + 1.0
                                wait_time = max(0.05, next_tick - elapsed)
                                await asyncio.wait_for(sampling_stop.wait(), timeout=wait_time)
                            except asyncio.TimeoutError:
                                pass
                        # 采样终止时补充记录终点采样值，确保压测停止时刻有对齐采样点
                        batch_samples.append({
                            "t": round(time.perf_counter() - perf_test_start, 1),
                            "concurrency": in_flight_state["n"],
                        })

                    sampler_task = asyncio.create_task(concurrency_sampler())

                    # 渐进加压：worker i 延迟 i * (ramp_up_seconds / concurrency_count) 秒启动；
                    # ramp_up_seconds=0(按迭代数模式下强制为0)时所有 worker 立即启动
                    stagger = (ramp_up_seconds / concurrency_count) if (ramp_up_seconds and concurrency_count > 1) else 0
                    await asyncio.gather(*(perf_worker(i * stagger) for i in range(concurrency_count)))

                    sampling_stop.set()
                    await sampler_task

                    # 排空状态回调队列，保证生成报告前所有 Step/Iteration 记录都已落库；
                    # 超时(消费者卡死在某次 on_status_change 调用里等未知故障)只记 error 并
                    # cancel 掉消费者协程，不阻塞返回——避免罕见故障导致整场压测挂死拿不到报告，
                    # drill-down 记录缺失好过整场压测卡死。put(None) 和 await consumer_task
                    # 都各自套超时，因为 join() 超时只说明消费者卡住了，它仍然可能卡在
                    # get()/put(None) 或者 on_status_change 本身，两处都可能继续挂住
                    try:
                        await asyncio.wait_for(status_queue.join(), timeout=60.0)
                        await asyncio.wait_for(status_queue.put(None), timeout=5.0)
                        await asyncio.wait_for(consumer_task, timeout=5.0)
                    except asyncio.TimeoutError:
                        logger.error(
                            f"场景 {context.scenario_id} 压测状态回调消费者 60 秒内未排空/未响应停止信号，"
                            "放弃等待并强制取消——部分 Step/Iteration 记录可能缺失，报告统计数字不受影响"
                        )
                        consumer_task.cancel()

                    batch_wall_ms = int((time.perf_counter() - batch_start) * 1000)
                    return batch_results, batch_samples, batch_wall_ms

                if perf_mode == "individual":
                    # 独立单接口依次压测：对每个接口单独跑一轮 _run_perf_batch，互不干扰
                    all_iteration_results: list[IterationResult] = []
                    all_concurrency_samples: list[dict[str, Any]] = []
                    per_step_wall_ms: dict[str, int] = {}

                    for target_step in remaining_steps:
                        if not target_step.get("is_enabled", True):
                            continue
                        step_key = str(target_step.get("id")) if target_step.get("id") else (target_step.get("name") or "unknown")
                        batch_results, batch_samples, batch_wall_ms = await _run_perf_batch([target_step])
                        all_iteration_results.extend(batch_results)
                        all_concurrency_samples.extend(batch_samples)
                        per_step_wall_ms[step_key] = batch_wall_ms

                    result.iteration_results.extend(all_iteration_results)
                    result.concurrency_samples = all_concurrency_samples
                    result.per_step_wall_ms = per_step_wall_ms

                    if any(ir.status != StepStatus.PASSED for ir in all_iteration_results):
                        all_iterations_passed = False
                else:
                    # 链路混合压测(原有逻辑)：remaining_steps 整体跑一轮
                    batch_results, batch_samples, _batch_wall_ms = await _run_perf_batch(remaining_steps)
                    result.iteration_results.extend(batch_results)
                    result.concurrency_samples = batch_samples

                    if any(ir.status != StepStatus.PASSED for ir in batch_results):
                        all_iterations_passed = False
            else:
                # 标准 DDT 模式：按顺序执行 data_table
                iterations: Iterable[dict[str, Any] | None] = data_table if data_table else [None]

                for iteration_index, data_row in enumerate(iterations):
                    iteration_result = await self._execute_iteration(
                        iteration_index=iteration_index + 1,
                        data_row=data_row,
                        steps=remaining_steps,
                        context=context,
                        continue_on_failure=continue_on_failure,
                        on_status_change=on_status_change,
                        base_extracted_vars=base_extracted_vars,
                        deadline=deadline,
                    )
                    result.iteration_results.append(iteration_result)

                    if iteration_result.status != StepStatus.PASSED:
                        all_iterations_passed = False

            # ========== 4. 执行 Teardown Hooks (仅 1 次, 无论成败) ==========
            if teardown_hooks:
                teardown_results = await self._execute_hooks(
                    hooks=teardown_hooks,
                    context=context,
                    phase="teardown",
                    on_status_change=on_status_change
                )
                result.teardown_results = teardown_results
            elif teardown_script:
                # 向后兼容旧版 teardown_script
                try:
                    await self._execute_script(teardown_script, context)
                except Exception:
                    pass  # teardown 失败不影响整体结果

            # ========== 5. 汇总场景状态 ==========
            result.status = StepStatus.PASSED if all_iterations_passed else StepStatus.FAILED

        except Exception as e:
            result.status = StepStatus.ERROR
            result.error_message = str(e)
        finally:
            result.duration_ms = int((time.perf_counter() - start_time) * 1000)
            
            if on_status_change:
                await on_status_change("scenario_end", {
                    "scenario_id": scenario_id,
                    "status": result.status.value if hasattr(result.status, 'value') else result.status,
                    "duration_ms": result.duration_ms,
                    "iteration_count": len(result.iteration_results),
                    "error_message": result.error_message
                })

            # 清理场景变量
            context.clear_scenario_vars()

        return result

    async def _execute_hooks(
        self,
        hooks: list[dict[str, Any]],
        context: ExecutionContext,
        phase: str = "setup",
        on_status_change: Callable[[str, dict[str, Any]], Awaitable[Any]] | None = None,
    ) -> list[StepResult]:
        """
        执行 Hook 步骤列表 (Setup 或 Teardown)

        每个 hook 的配置结构与普通 Step 一致，
        提取的变量写入 scenario_vars (可被后续步骤使用)。

        Args:
            hooks: Hook 步骤配置列表
            context: 执行上下文
            phase: "setup" 或 "teardown"

        Returns:
            Hook 步骤的执行结果列表
        """
        results = []

        for hook in hooks:
            if not hook.get("is_enabled", True):
                continue

            step_result = await self._step_executor.execute_step(
                step_type=hook.get("step_type", ""),
                step_config=hook.get("step_config", {}),
                context=context,
                step_id=str(hook.get("id")) if hook.get("id") else None,
                step_name=hook.get("name") or f"{phase.capitalize()} Hook: {hook.get('step_type', '').upper()}",
                extractors=hook.get("extractors"),
                assertions=hook.get("assertions"),
                pre_script=hook.get("pre_script"),
                post_script=hook.get("post_script"),
                timeout_seconds=hook.get("timeout_seconds", 30),
            )
            
            # 发送 Hook 步骤事件
            if on_status_change:
                await on_status_change("step_end", {
                    "scenario_id": context.scenario_id,
                    "step_id": step_result.step_id,
                    "step_name": step_result.step_name,
                    "step_type": hook.get("step_type", "http"),
                    "status": step_result.status.value if hasattr(step_result.status, 'value') else step_result.status,
                    "duration_ms": step_result.duration_ms,
                    "iteration_index": -1,  # Hook 归类到 -1 虚拟迭代
                    "request_data": step_result.response_data.get("request") if step_result.response_data else None,
                    "response_data": step_result.response_data,
                    "error_message": step_result.error_message,
                    "assertions_result": step_result.assertions_result,
                    "extracted_vars": step_result.extracted_vars,
                    "completed_at": datetime.now(timezone.utc),
                    "is_hook": True,
                    "phase": phase
                })
            results.append(step_result)

            # Setup 阶段：某个 hook 失败则停止后续 hook
            if phase == "setup" and step_result.status in (StepStatus.FAILED, StepStatus.ERROR):
                break
            # Teardown 阶段：即使失败也继续执行

        return results

    async def _execute_iteration(
        self,
        iteration_index: int,
        data_row: dict[str, Any] | None,
        steps: list[dict[str, Any]],
        context: ExecutionContext,
        continue_on_failure: bool = False,
        on_status_change: Callable[[str, dict[str, Any]], Awaitable[Any]] | None = None,
        base_extracted_vars: dict[str, Any] | None = None,
        deadline: float | None = None,
    ) -> IterationResult:
        """
        执行单次数据驱动迭代

        Args:
            iteration_index: 迭代索引 (0-based)
            data_row: 当前迭代的数据行 (None 表示无数据驱动)
            steps: 核心步骤列表
            context: 执行上下文
            continue_on_failure: 失败是否继续执行后续步骤
            on_status_change: 状态变更回调
            base_extracted_vars: "仅执行一次"的 setup 步骤提取到的变量快照,每轮迭代
                重置提取变量时以此为基线,而不是清空成空字典(否则登录步骤提取的
                auth_token 等值,第一轮迭代一开始就会丢失)

        Returns:
            IterationResult: 本次迭代的执行结果
        """
        result = IterationResult(
            iteration_index=iteration_index,
            data_row=data_row,
            status=StepStatus.RUNNING,
        )
        start_time = time.perf_counter()

        if on_status_change:
            await on_status_change("iteration_start", {
                "scenario_id": context.scenario_id,
                "iteration_index": iteration_index,
                "data_row": data_row
            })

        try:
            # 注入当前迭代的数据行
            context.inject_data_row(data_row)

            # 每次迭代重置提取变量到 setup 步骤跑完时的基线,不是清空成空字典
            context.reset_extracted_vars(base_extracted_vars)

            # 按顺序执行核心步骤
            all_passed = True
            for step in steps:
                if not step.get("is_enabled", True):
                    continue

                if deadline and time.perf_counter() > deadline:
                    logger.warning(f"场景 {context.scenario_id} 迭代 {iteration_index} 执行超时，停止启动新步骤")
                    result.status = StepStatus.ERROR
                    result.error_message = "场景执行超时，剩余步骤未执行"
                    result.duration_ms = int((time.perf_counter() - start_time) * 1000)
                    return result

                step_result = await self._step_executor.execute_step(
                    step_type=step.get("step_type", ""),
                    step_config=step.get("step_config", {}),
                    context=context,
                    step_id=str(step.get("id")) if step.get("id") else None,
                    step_name=step.get("name"),
                    extractors=step.get("extractors"),
                    assertions=step.get("assertions"),
                    pre_script=step.get("pre_script"),
                    post_script=step.get("post_script"),
                    timeout_seconds=step.get("timeout_seconds", 30),
                )

                result.step_results.append(step_result)

                if on_status_change:
                    await on_status_change("step_end", {
                        "scenario_id": context.scenario_id,
                        "step_id": step_result.step_id,
                        "step_name": step_result.step_name,
                        "step_type": step.get("step_type", "http"),
                        "status": step_result.status.value if hasattr(step_result.status, 'value') else step_result.status,
                        "duration_ms": step_result.duration_ms,
                        "iteration_index": iteration_index,
                        "request_data": step_result.response_data.get("request") if step_result.response_data else None,
                        "response_data": step_result.response_data,
                        "error_message": step_result.error_message,
                        "assertions_result": step_result.assertions_result,
                        "extracted_vars": step_result.extracted_vars,
                        "completed_at": datetime.now(timezone.utc),
                    })

                if step_result.status not in (StepStatus.PASSED, StepStatus.SKIPPED):
                    all_passed = False
                    if not continue_on_failure:
                        break

            result.status = StepStatus.PASSED if all_passed else StepStatus.FAILED

        except Exception as e:
            result.status = StepStatus.ERROR
            result.error_message = str(e)
        finally:
            result.duration_ms = int((time.perf_counter() - start_time) * 1000)
            
            if on_status_change:
                await on_status_change("iteration_end", {
                    "scenario_id": context.scenario_id,
                    "iteration_index": iteration_index,
                    "status": result.status.value if hasattr(result.status, 'value') else result.status,
                    "duration_ms": result.duration_ms,
                    "error_message": result.error_message
                })

            # 清空本次迭代的数据驱动变量
            context.clear_data_driven_vars()

        return result

    async def _execute_script(self, script: str, context: ExecutionContext) -> None:
        """执行脚本 (向后兼容)"""
        script_globals = {
            "ctx": context,
            "print": print,
        }
        exec(script, script_globals)


# ============== 顶层执行引擎 ==============

class ExecutionEngine:
    """
    执行引擎

    顶层执行编排器，负责：
    - 创建 ExecutionContext
    - 编排场景执行 (支持 DDT)
    - 汇总执行结果
    - 生成报告数据

    Example:
        ```python
        engine = ExecutionEngine()

        # 数据驱动场景
        result = await engine.execute(
            execution_id="exec-001",
            scenarios=[
                {
                    "id": "scenario-1",
                    "name": "登录异常场景",
                    "variables": {"base_url": "https://api.example.com"},
                    "setup_hooks": [
                        {"step_type": "http", "step_config": {...}, "extractors": [...]}
                    ],
                    "data_table": [
                        {"username": "admin", "password": "123456"},
                        {"username": "err", "password": "xxx"},
                    ],
                    "steps": [
                        {"step_type": "http", "step_config": {...}, "assertions": [...]},
                    ],
                    "teardown_hooks": [
                        {"step_type": "http", "step_config": {...}}
                    ],
                }
            ],
            global_vars={"base_url": "https://api.example.com"},
        )

        # 单次执行场景（无 data_table）
        result = await engine.execute(
            execution_id="exec-002",
            scenarios=[
                {
                    "id": "scenario-2",
                    "name": "健康检查",
                    "steps": [
                        {"step_type": "http", "step_config": {...}},
                    ],
                }
            ],
        )
        ```
    """

    def __init__(
        self,
        scenario_executor: ScenarioExecutor | None = None,
    ):
        self._scenario_executor = scenario_executor or ScenarioExecutor()

    async def execute(
        self,
        execution_id: str,
        scenarios: list[dict[str, Any]],
        global_vars: dict[str, Any] | None = None,
        on_status_change: Callable[[str, dict[str, Any]], Awaitable[Any]] | None = None,
    ) -> ExecutionResult:
        """
        执行测试 (支持 DDT)

        Args:
            execution_id: 执行 ID
            scenarios: 场景列表 (每个场景可包含 data_table, setup_hooks 等)
            global_vars: 全局变量
            on_status_change: 状态变更回调

        Returns:
            ExecutionResult: 执行结果
        """
        result = ExecutionResult(
            execution_id=execution_id,
            status=StepStatus.RUNNING,
        )
        start_time = time.perf_counter()

        # 创建执行上下文
        context = ExecutionContext()

        # 初始化全局变量
        if global_vars:
            for key, value in global_vars.items():
                context.set(key, value, scope="global")

        try:
            all_passed = True

            for scenario in scenarios:
                scenario_result = await self._scenario_executor.execute_scenario(
                    scenario_id=scenario.get("id", ""),
                    scenario_name=scenario.get("name", ""),
                    steps=scenario.get("steps", []),
                    context=context,
                    variables=scenario.get("variables"),
                    data_table=scenario.get("data_table"),
                    setup_hooks=scenario.get("setup_hooks"),
                    teardown_hooks=scenario.get("teardown_hooks"),
                    continue_on_failure=scenario.get("continue_on_failure", False),
                    # 向后兼容
                    setup_script=scenario.get("setup_script"),
                    teardown_script=scenario.get("teardown_script"),
                    order_index=scenario.get("order_index", 0),
                    on_status_change=on_status_change,
                )

                result.scenario_results.append(scenario_result)

                if scenario_result.status != StepStatus.PASSED:
                    all_passed = False

            result.status = StepStatus.PASSED if all_passed else StepStatus.FAILED

        except Exception as e:
            result.status = StepStatus.ERROR
            result.error_message = str(e)
        finally:
            result.duration_ms = int((time.perf_counter() - start_time) * 1000)

        return result

    @staticmethod
    def _percentile(sorted_values: list[int], pct: float) -> int:
        """线性插值法计算百分位数(和 numpy 默认算法一致)，sorted_values 必须已经排好序。"""
        if not sorted_values:
            return 0
        if len(sorted_values) == 1:
            return sorted_values[0]
        rank = (pct / 100) * (len(sorted_values) - 1)
        lower = int(rank)
        upper = min(lower + 1, len(sorted_values) - 1)
        frac = rank - lower
        return round(sorted_values[lower] + (sorted_values[upper] - sorted_values[lower]) * frac)

    @staticmethod
    def compute_step_stats(scenario_results: list["ScenarioResult"]) -> list[dict[str, Any]]:
        """
        按接口(step_id,退化用 step_name)聚合所有迭代里每个接口的耗时/成功率统计,
        含 P90/P95/P99 响应时间百分位数、成功率、TPS，以及(若为流式接口)首字延迟/出字速度。

        压测/数据驱动场景一轮迭代要跑好几个接口、又要跑很多轮，`avg_iteration_duration_ms`
        只是"每轮整体耗时"的均值，看不出具体是哪个接口拖慢的——这里把 step_executions
        级别的原始耗时按接口分组聚合，供性能测试报告直接读，不用每次现查全表。

        TPS 分母(墙钟时间)优先用 sr.per_step_wall_ms[key](独立单接口压测模式下每个接口
        自己单独一轮的真实耗时)，link 模式下该字典为空则回退用所有 scenario_results 的
        总墙钟时间(和 compute_overall_perf_stats 的算法保持一致)。
        是否为流式接口通过 step.response_data 里是否带 ttfb_ms 来判定，不新增 StepResult 字段。
        """
        total_wall_ms = sum(sr.duration_ms for sr in scenario_results)
        groups: dict[str, dict[str, Any]] = {}
        for sr in scenario_results:
            for ir in sr.iteration_results:
                for step in ir.step_results:
                    key = step.step_id or step.step_name or "unknown"
                    g = groups.setdefault(key, {
                        "step_id": step.step_id,
                        "step_name": step.step_name,
                        "durations": [],
                        "passed": 0,
                        "failed": 0,
                        "ttfb_list": [],
                        "ttc_list": [],
                        "token_speed_list": [],
                        "wall_ms": sr.per_step_wall_ms.get(key) if sr.per_step_wall_ms else None,
                    })
                    g["durations"].append(step.duration_ms)
                    if step.status == StepStatus.PASSED:
                        g["passed"] += 1
                    else:
                        g["failed"] += 1
                    response_data = step.response_data or {}
                    if response_data.get("ttfb_ms") is not None:
                        g["ttfb_list"].append(response_data["ttfb_ms"])
                        g["ttc_list"].append(response_data.get("ttc_ms", step.duration_ms))
                        if response_data.get("token_speed") is not None:
                            g["token_speed_list"].append(response_data["token_speed"])

        stats = []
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

            stats.append(entry)
        return stats

    @staticmethod
    def compute_case_stats(scenario_results: list["ScenarioResult"]) -> dict[str, int]:
        """
        用例数/接口数统计，按"这次执行里出现过的不同用例/接口"去重——不受 DDT 多行数据、
        压测多轮迭代影响(压测一个接口跑几百轮，也只算 1 个用例、1 个接口)：
        - case_count: 按 step_id(退化用 step_name)去重后的步骤(用例)数量
        - interface_count: 按请求 URL 去重后的接口数量(只统计 HTTP 步骤的 request_data.url,
          非 HTTP 协议步骤没有 url，不计入)
        """
        step_keys: set[str] = set()
        urls: set[str] = set()
        for sr in scenario_results:
            for ir in sr.iteration_results:
                for step in ir.step_results:
                    step_keys.add(step.step_id or step.step_name or "unknown")
                    url = (step.request_data or {}).get("url")
                    if url:
                        urls.add(url)
        return {"case_count": len(step_keys), "interface_count": len(urls)}

    @staticmethod
    def compute_overall_perf_stats(scenario_results: list["ScenarioResult"]) -> dict[str, Any]:
        """
        压测报告用的整体指标(不按接口拆分,把这次执行涉及的所有请求合在一起算):
        总请求数/成功率/TPS/平均/最小/最大/P90/P95/P99 耗时。
        TPS 用场景整体墙钟耗时(duration_ms,并发执行的真实总时长)做分母,
        不是把每个请求的耗时加起来除——那样并发数越高算出来的"TPS"越失真。
        """
        durations: list[int] = []
        passed = 0
        failed = 0
        total_wall_ms = 0
        for sr in scenario_results:
            total_wall_ms += sr.duration_ms
            for ir in sr.iteration_results:
                for step in ir.step_results:
                    durations.append(step.duration_ms)
                    if step.status == StepStatus.PASSED:
                        passed += 1
                    else:
                        failed += 1

        durations.sort()
        total = len(durations)
        wall_seconds = total_wall_ms / 1000 if total_wall_ms else 0

        return {
            "total_requests": total,
            "passed": passed,
            "failed": failed,
            "success_rate": round(passed / total * 100, 2) if total else 0,
            "tps": round(total / wall_seconds, 2) if wall_seconds > 0 else 0,
            "avg_ms": round(sum(durations) / total) if total else 0,
            "min_ms": durations[0] if durations else 0,
            "max_ms": durations[-1] if durations else 0,
            "p90_ms": ExecutionEngine._percentile(durations, 90),
            "p95_ms": ExecutionEngine._percentile(durations, 95),
            "p99_ms": ExecutionEngine._percentile(durations, 99),
        }

    def generate_report_data(self, result: ExecutionResult) -> dict[str, Any]:
        """
        生成报告数据 (含迭代维度)

        Args:
            result: 执行结果

        Returns:
            报告数据字典（可存入 TestExecution.report_data）
        """
        total_steps = sum(sr.total_steps for sr in result.scenario_results)
        passed_steps = sum(sr.passed_steps for sr in result.scenario_results)
        failed_steps = sum(sr.failed_steps for sr in result.scenario_results)
        total_iterations = sum(sr.iteration_count for sr in result.scenario_results)
        failed_scenarios = result.total_scenarios - result.passed_scenarios

        # 压测模式下"平均耗时"要用的:每一轮迭代(iteration)自己的耗时求平均。
        # DDT/普通模式下 iteration 数量少(甚至只有1轮),这个值算出来也无害,
        # 只是只有压测模式的前端才会展示它
        all_iteration_durations = [
            ir.duration_ms for sr in result.scenario_results for ir in sr.iteration_results
            if ir.duration_ms is not None
        ]
        avg_iteration_duration_ms = (
            round(sum(all_iteration_durations) / len(all_iteration_durations))
            if all_iteration_durations else None
        )

        return {
            "summary": {
                "total_scenarios": result.total_scenarios,
                "passed_scenarios": result.passed_scenarios,
                "failed_scenarios": failed_scenarios,
                "total_iterations": total_iterations,
                "total_steps": total_steps,
                "passed_steps": passed_steps,
                "failed_steps": failed_steps,
                "pass_rate": (passed_steps / total_steps * 100) if total_steps > 0 else 0,
                "avg_iteration_duration_ms": avg_iteration_duration_ms,
                "duration_ms": result.duration_ms,
            },
            # 按接口聚合的耗时/成功率统计,供测试报告(尤其是压测报告)直接读，
            # 不用每次现查 step_executions 全表
            "step_stats": self.compute_step_stats(result.scenario_results),
            "overall_perf_stats": self.compute_overall_perf_stats(result.scenario_results),
            **self.compute_case_stats(result.scenario_results),
            "concurrency_samples": [
                s for sr in result.scenario_results for s in sr.concurrency_samples
            ],
            "data_rows": [
                ir.data_row for sr in result.scenario_results for ir in sr.iteration_results if ir.data_row
            ],
            "scenarios": [
                {
                    "id": sr.scenario_id,
                    "name": sr.scenario_name,
                    "status": sr.status.value,
                    "duration_ms": sr.duration_ms,
                    "iteration_count": sr.iteration_count,
                    "iterations": [
                        {
                            "index": ir.iteration_index,
                            "data_row": ir.data_row,
                            "status": ir.status.value,
                            "duration_ms": ir.duration_ms,
                            "steps": [
                                {
                                    "status": step.status.value,
                                    "duration_ms": step.duration_ms,
                                    "error_message": step.error_message,
                                }
                                for step in ir.step_results
                            ],
                        }
                        for ir in sr.iteration_results
                    ],
                }
                for sr in result.scenario_results
            ],
            "errors": [
                {
                    "scenario": sr.scenario_name,
                    "message": sr.error_message,
                }
                for sr in result.scenario_results
                if sr.error_message
            ],
        }
