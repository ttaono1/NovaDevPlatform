"""
执行自愈引擎

场景/计划执行失败后:
1. 失败分类前置(server_bug/env_issue/platform_case/platform_data/unknown),
   只有 platform_case/platform_data 才生成补丁,真实服务端bug/环境问题只分类标记转人工
2. AI 联合诊断(支持一次诊断本次执行内的多个失败,识别"多个失败同一根因")并提出候选补丁
   (5种类型: add_setup_step/update_request_field/add_extract/update_assertion/delete_case)
3. 沙盒验证:内存里拼一份"补丁后的steps"直接跑一次真实执行引擎(不写库,不需要事务回滚——
   core/executor/engine.py 的执行器本身不接收 db/session 参数,不传 on_status_change 回调
   就没有任何持久化副作用),验证断言/提取器是否真的通过 + no-regression(其它步骤没被带坏)
4. 人工审批合并——这是唯一最后防线,不做全自动接受(老工具auto_fix_loop.py是自动接受,
   本方案刻意不移植这个行为)。本文件只负责生成候选 + 沙盒验证,真正写回 TestStep.step_config/
   生成 ScenarioRevision 的动作在 execution.py 的 /approve 端点里,人工确认后才发生。
"""

import hashlib
import json
import logging
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.executor.context import ExecutionContext
from app.core.executor.engine import ScenarioExecutor
from app.core.executor.runners import StepStatus
from app.core.report_sanitizer import sanitize_report_data
from app.models import AiPatchDecision

logger = logging.getLogger(__name__)

FAILURE_TYPES = ("server_bug", "env_issue", "platform_case", "platform_data", "unknown")
PATCHABLE_FAILURE_TYPES = ("platform_case", "platform_data")
PATCH_FIELDS = ("add_setup_step", "update_request_field", "add_extract", "update_assertion", "delete_case")


SELF_HEALING_PROMPT_TYPE = "self_healing_diagnose"

DIAGNOSIS_PROMPT_TEMPLATE = """你是一个资深测试平台的自愈诊断引擎。下面是一次场景执行里失败的步骤明细，以及该场景内所有步骤的配置(含变量提取器)。

## 5种补丁类型判定表(field字段只能是以下5种之一)
| field | 解决什么 | 触发依据 |
|---|---|---|
| add_setup_step | 前置依赖缺失(状态消耗型接口没有前置步骤,如先创建草稿再发布) | 该接口通过率<30%+语义识别为状态变更类操作 |
| update_request_field | 参数过期/模板变量未替换 | 检测到未替换变量,或历史曾通过现在404 |
| add_extract | 下游变量缺失 | 下游未替换变量名能在上游响应中找到对应字段 |
| update_assertion | 断言与实际行为不符(如负向用例预期400但后端宽容返回200) | 状态码/字段比对不匹配,且有具体证据 |
| delete_case | 无效边界用例(spec设计的边界条件后端完全不校验) | 需与"改断言"区分,只有确认"改了也没意义"才删 |

## 失败分类(failure_type字段只能是以下5种之一)
- server_bug: 真实服务端bug(5xx或接口设计问题) —— 绝不生成补丁,patch必须为null
- env_issue: 环境级问题(网络超时/账号权限) —— 绝不生成补丁,patch必须为null
- platform_case: 用例本身的问题(参数/断言/前置依赖/提取器) —— 才允许生成补丁
- platform_data: 测试数据本身过期/无效 —— 才允许生成补丁
- unknown: 证据不足以判断 —— 不生成补丁,patch必须为null

## 严格要求
- 每条补丁必须在 evidence 字段里给出具体的状态码/字段差异证据，不能只写"AI建议改成X"这种无依据的结论
- 你的输出**不会自动生效**，只是候选建议，最终由人工审批决定是否合并，所以对不确定的情况请诚实标注 confidence 为 "low"
- 严格只输出JSON，不要有任何解释性文字

## 失败明细
{{failures_json}}

## 场景内所有步骤配置(含提取器,供判断下游变量场景)
{{steps_json}}

请按以下JSON格式输出(diagnoses数组，每个失败步骤一条):
```json
{
  "diagnoses": [
    {
      "step_id": "失败步骤的id",
      "failure_type": "server_bug|env_issue|platform_case|platform_data|unknown",
      "confidence": "high|low",
      "evidence": "具体的状态码/字段差异证据",
      "patch": {
        "field": "5种类型之一,failure_type不是platform_case/platform_data时必须为null",
        "reason": "为什么这么改",
        "...": "其余字段按补丁类型不同而不同,如target_assertion/new_value/json_path/step_body等"
      }
    }
  ]
}
```
"""


def classify_failure_by_rules(step_failure: dict[str, Any]) -> str | None:
    """规则前置分类,能确定的直接返回,不确定返回 None 交给 AI 判断。"""
    response_data = step_failure.get("response_data") or {}
    status_code = response_data.get("status_code")
    error_message = (step_failure.get("error_message") or "").lower()

    if isinstance(status_code, int) and status_code >= 500:
        return "server_bug"
    if any(kw in error_message for kw in ("timeout", "timed out", "connection", "connect")):
        return "env_issue"
    return None


def _strip_json_fence(content: str) -> str:
    text = content.strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    return fence_match.group(1).strip() if fence_match else text


def _parse_ai_json(content: str) -> dict[str, Any] | None:
    text = _strip_json_fence(content)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        logger.warning("自愈诊断AI输出不是合法JSON,原始内容: %s", text[:500])
        return None


def make_patch_key(step_id: str, patch: dict[str, Any] | None) -> str:
    """补丁内容特征hash,用于跨会话拒绝集去重(同一个补丁被拒绝过就不再重复生成候选)。"""
    raw = json.dumps(
        {
            "step_id": step_id,
            "field": (patch or {}).get("field"),
            "target": (patch or {}).get("target_assertion") or (patch or {}).get("json_path"),
            "new_value": (patch or {}).get("new_value"),
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


async def resolve_diagnosis_prompt(prompt_content: str | None) -> str:
    """
    取诊断用的提示词模板内容,优先级:①调用方显式传入(前端"预览/编辑"过的内容,只影响
    这一次调用) ②数据库里 type=self_healing_diagnose 的系统默认模板 ③都没有就用
    本文件里硬编码的 DIAGNOSIS_PROMPT_TEMPLATE 兜底。和 generator.py 的
    _get_prompt_by_type_or_default 是同一套约定,不要各自发明一套提示词来源规则。
    """
    if prompt_content:
        return prompt_content

    from app.api.v1.settings_api import get_default_prompt_by_type
    db_prompt = await get_default_prompt_by_type(SELF_HEALING_PROMPT_TYPE)
    if db_prompt:
        return db_prompt["content"]

    logger.warning(
        "未在数据库找到 type=%s 的系统提示词,使用硬编码兜底内容。"
        "请确认是否已导入自愈诊断提示词模板。",
        SELF_HEALING_PROMPT_TYPE,
    )
    return DIAGNOSIS_PROMPT_TEMPLATE


async def check_reject_history(db: AsyncSession, patch_keys: list[str]) -> set[str]:
    """查历史被拒绝过的 patch_key 集合,跨会话去重。"""
    if not patch_keys:
        return set()
    rows = (
        await db.execute(
            select(AiPatchDecision.patch_key).where(
                AiPatchDecision.patch_key.in_(patch_keys),
                AiPatchDecision.decision == "rejected",
            )
        )
    ).scalars().all()
    return set(rows)


async def diagnose_and_propose_patches(
    failures: list[dict[str, Any]],
    scenario_steps: list[dict[str, Any]],
    model_id: str,
    prompt_content: str | None = None,
) -> list[dict[str, Any]]:
    """
    核心AI诊断调用。failures 是本次执行里需要诊断的失败步骤明细列表(每项至少含
    step_id/step_name/error_message/failed_assertions,来自 report_data.failures 或
    单独查 StepExecution),scenario_steps 是场景内所有步骤(含extractors/step_config),
    给AI判断"下游变量缺失"这类跨步骤场景用。prompt_content 不传则按 resolve_diagnosis_prompt
    的优先级取默认模板,模板必须包含 {failures_json}/{steps_json} 两个占位符。

    返回: [{"step_id", "failure_type", "patch": {...}|None, "confidence", "evidence"}]
    先按规则前置分类(classify_failure_by_rules),规则能确定的(server_bug/env_issue)
    不再喂给AI浪费token,只把规则判不出来的失败交给AI联合诊断。
    """
    from app.services.ai.generator import TestCaseGenerator

    rule_classified: list[dict[str, Any]] = []
    need_ai: list[dict[str, Any]] = []
    for f in failures:
        rule_result = classify_failure_by_rules(f)
        if rule_result:
            rule_classified.append(
                {
                    "step_id": f.get("step_id"),
                    "failure_type": rule_result,
                    "patch": None,
                    "confidence": "high",
                    "evidence": "规则判定(状态码/超时关键字),未调用AI",
                }
            )
        else:
            need_ai.append(f)

    if not need_ai:
        return rule_classified

    sanitized = sanitize_report_data({"failures": need_ai}).get("failures", need_ai)
    template = await resolve_diagnosis_prompt(prompt_content)
    # 用 {{var}} 占位符 + replace,不用 Python .format() —— 和 report_generator.py 的
    # {{report_data}} 替换方式保持一致;这个提示词现在允许用户在前端预览/编辑,.format()
    # 对字符串里任何字面 { } 都敏感(得转义成{{ }}),普通用户编辑时很容易踩坑,replace 没有这个问题
    prompt = template.replace(
        "{{failures_json}}", json.dumps(sanitized, ensure_ascii=False, indent=2)
    ).replace(
        "{{steps_json}}",
        json.dumps(
            [
                {
                    "step_id": s.get("id"),
                    "name": s.get("name"),
                    "step_type": s.get("step_type"),
                    "extractors": s.get("extractors"),
                    "step_config": s.get("step_config"),
                }
                for s in scenario_steps
            ],
            ensure_ascii=False,
            indent=2,
        ),
    )

    generator = TestCaseGenerator()
    llm, _ = await generator._get_llm(model_id)
    response = await llm.generate(
        messages=[{"role": "user", "content": prompt}],
        temperature=0.2,
        max_tokens=8000,
    )

    data = _parse_ai_json(response.content)
    ai_results: list[dict[str, Any]] = []
    if data and isinstance(data.get("diagnoses"), list):
        for item in data["diagnoses"]:
            if not isinstance(item, dict) or not item.get("step_id"):
                continue
            failure_type = item.get("failure_type")
            if failure_type not in FAILURE_TYPES:
                failure_type = "unknown"
            patch = item.get("patch")
            # 明确排除:只有 platform_case/platform_data 才允许保留补丁,其余一律清空
            if failure_type not in PATCHABLE_FAILURE_TYPES:
                patch = None
            elif not isinstance(patch, dict) or patch.get("field") not in PATCH_FIELDS:
                patch = None
            ai_results.append(
                {
                    "step_id": item["step_id"],
                    "failure_type": failure_type,
                    "patch": patch,
                    "confidence": item.get("confidence") if item.get("confidence") in ("high", "low") else "low",
                    "evidence": item.get("evidence"),
                }
            )
    else:
        logger.warning("自愈诊断AI输出格式不符合预期,本轮不生成候选")

    return rule_classified + ai_results


def select_verify_steps(
    scenario_steps: list[dict[str, Any]],
    target_step_ids: list[str],
    step_overrides: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    组装沙盒验证要跑的 steps:run_once(登录等前置)步骤 + 从头到最后一个目标步骤为止的
    所有非run_once步骤(保留原始相对顺序,不跳过中间步骤——中间步骤可能有目标步骤依赖的
    变量提取链路),目标步骤替换成补丁后的配置。目标步骤之后的步骤不需要跑,减少不必要的
    真实副作用(比如状态变更类接口)。

    step_overrides 的 value 可以带 step_config/assertions/extractors 三个key中的任意
    组合(只覆盖提供的部分,不提供的保留原值)——5种补丁类型里 update_assertion(改断言)、
    add_extract(加提取器)本来就不是改 step_config,只覆盖 step_config 会导致这两类补丁
    在验证/合并环节完全没地方生效。

    通用处理(不区分目标步骤是不是run_once):run_once步骤本身也可能就是被诊断/修复的
    对象(比如登录接口本身签名算法错了),补丁一样要应用到它身上——不能因为它是run_once
    就跳过打补丁,否则"调试试跑"验证的永远是登录的旧配置,不管怎么改都测不出修复生效没有。
    如果全部目标步骤都是run_once(没有命中任何非run_once步骤),后面的普通步骤不需要跑,
    验证run_once本身是否通过就够了。
    """
    run_once_steps = [s for s in scenario_steps if s.get("is_run_once")]
    non_run_once = [s for s in scenario_steps if not s.get("is_run_once")]

    def apply_override(s: dict[str, Any]) -> dict[str, Any]:
        step_id = str(s.get("id"))
        override = step_overrides.get(step_id)
        if not override:
            return s
        merged = {**s}
        for key in ("step_config", "assertions", "extractors"):
            if key in override:
                merged[key] = override[key]
        return merged

    patched_run_once = [apply_override(s) for s in run_once_steps]

    target_indices = [i for i, s in enumerate(non_run_once) if str(s.get("id")) in target_step_ids]
    if not target_indices:
        return patched_run_once
    last_target_idx = max(target_indices)

    verify_non_run_once = [apply_override(s) for s in non_run_once[: last_target_idx + 1]]
    return patched_run_once + verify_non_run_once


async def sandbox_verify(
    scenario_steps: list[dict[str, Any]],
    target_step_ids: list[str],
    step_overrides: dict[str, dict[str, Any]],
    global_vars: dict[str, Any] | None = None,
    known_failing_step_ids: list[str] | None = None,
) -> dict[str, Any]:
    """
    沙盒验证:内存里拼一份"补丁后的steps"跑一次真实执行,不写任何数据库(execute_scenario
    本身不接受db/session参数,不传on_status_change回调就没有任何持久化副作用,不需要
    session.begin_nested())。

    known_failing_step_ids:同一轮诊断里其它已知失败、但本次验证没有提交修改的步骤id
    (比如批量诊断出3个失败步骤,用户只对其中1个改完点了调试试跑)。select_verify_steps
    为了保证变量提取链路完整,会把这些步骤原样(未修补的配置)一起跑进沙盒,它们本来就是
    失败的,不该被当成"这次改动导致的回归"——不传这个参数会把这类已知失败误判成回归,
    报出"导致其他步骤变失败"的假警告。

    返回: {
        "passed": 目标步骤是否全部通过,
        "step_results": {step_id: {status, duration_ms, response_data, assertions_result, error_message}},
        "regression_broken_step_ids": 沙盒里"本来通过的步骤"变成失败的id列表(真正的回归,
            不包含target_step_ids和known_failing_step_ids里那些本来就失败的步骤),
        "setup_error": 目标步骤压根没跑到结果时的诊断线索(比如它前面某个run_once步骤
            直接抛异常中断了整个场景执行;如果目标步骤本身就是run_once且它自己失败了,
            这个失败结果会正常出现在 step_results 里,不会走到这个分支——只有"目标步骤
            前面的东西挂了导致目标步骤没机会跑"才算 setup_error)。
    }
    """
    verify_steps = select_verify_steps(scenario_steps, target_step_ids, step_overrides)
    excluded_from_regression = set(target_step_ids) | set(known_failing_step_ids or [])

    context = ExecutionContext(global_vars=global_vars or {})
    executor = ScenarioExecutor()
    result = await executor.execute_scenario(
        scenario_id="__self_healing_sandbox__",
        scenario_name="self-healing-sandbox-verify",
        steps=verify_steps,
        context=context,
        on_status_change=None,
        # 强制continue_on_failure=True,不跟随场景本身的设置:验证目标步骤是同一批诊断里
        # 前面还有其它已知失败、暂未修复的步骤(比如批量诊断出3个失败,只改了其中1个就点
        # 调试试跑)时,那些步骤会带着原始(未修补)配置一起跑进沙盒来保证变量提取链路完整——
        # 如果场景本身 continue_on_failure=false,第一个未修的失败步骤就会把整个沙盒执行
        # 中断掉,真正要验证的目标步骤反而根本没机会跑到("前置步骤异常中断"这个提示的
        # 真实成因)。调试试跑的目的是看目标步骤自己修好没有,不是完整走一遍失败策略,
        # 所以这里始终放开,让执行走到底,不受其它已知失败步骤连带影响。
        continue_on_failure=True,
    )

    # run_once(登录等前置)步骤的结果落在 result.setup_results,不是 result.iteration_results——
    # 目标步骤如果本身就是run_once(比如在验证登录本身的修复补丁),结果只会出现在这里;
    # 两处都要扫,漏了 setup_results 会导致"补丁其实生效了,但界面一直显示验证不通过"
    step_results_by_id: dict[str, Any] = {}
    for step_result in result.setup_results:
        if step_result.step_id:
            step_results_by_id[step_result.step_id] = step_result
    for ir in result.iteration_results:
        for step_result in ir.step_results:
            if step_result.step_id:
                step_results_by_id[step_result.step_id] = step_result

    target_passed = all(
        step_results_by_id.get(sid) is not None and step_results_by_id[sid].status == StepStatus.PASSED
        for sid in target_step_ids
    )

    setup_error = None
    if not target_passed and any(sid not in step_results_by_id for sid in target_step_ids):
        # 目标步骤里有的压根没跑出结果(不是"跑了但失败",是"根本没执行到")——通常是它
        # 前面某个run_once步骤本身异常中断了整个场景,给出 result.error_message 作为线索
        setup_error = result.error_message or "前置步骤异常中断,目标步骤未能执行到"

    regression_broken = [
        sid
        for sid, sr in step_results_by_id.items()
        if sid not in excluded_from_regression and sr.status != StepStatus.PASSED
    ]

    return {
        "passed": target_passed,
        "setup_error": setup_error,
        "step_results": {
            sid: {
                "status": sr.status.value,
                "duration_ms": sr.duration_ms,
                "response_data": sr.response_data,
                "assertions_result": sr.assertions_result,
                "error_message": sr.error_message,
            }
            for sid, sr in step_results_by_id.items()
        },
        "regression_broken_step_ids": regression_broken,
    }
