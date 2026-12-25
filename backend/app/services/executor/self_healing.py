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

import asyncio
import copy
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
from app.services.api_test.ai_auto_tester import (
    _auto_bind_env_vars,
    _compact_data_pool,
    _extract_json_block,
    _is_high_risk_account_api,
    _is_non_healable_error,
)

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


_SECRET_VAR_KEYWORDS = ("pwd", "password", "secret", "token", "private")
_PROTECTED_SIGNING_HEADERS = ("x-app-key", "x-sign", "x-timestamp", "x-nonce", "authorization")
_MAX_AUTO_SANDBOX_STEPS = 8


def _is_auto_sandbox_safe(step: dict[str, Any] | None) -> bool:
    """后台自动诊断沙盒验证门禁：跳过非 HTTP 步骤与注销/改密/解绑等高危账号接口（人工仍可手动点调试试跑）。"""
    if not _is_http_step(step):
        return False
    cfg = (step or {}).get("step_config") or {}
    return (
        _is_high_risk_account_api(
            {"name": (step or {}).get("name") or "", "method": cfg.get("method") or "", "url": cfg.get("url") or ""}
        )
        is None
    )


def _extract_biz_code_and_msg(response_data: dict[str, Any]) -> tuple[str | None, str]:
    body = response_data.get("body")
    if isinstance(body, str):
        try:
            body = json.loads(body)
        except Exception:
            body = None
    if isinstance(body, dict):
        code = body.get("code")
        msg = body.get("msg") or body.get("message") or ""
        return (str(code).strip() if code is not None else None), str(msg)
    return None, ""


def _has_negative_expectation(failed_assertions: list[dict[str, Any]] | None) -> bool:
    for a in failed_assertions or []:
        if not isinstance(a, dict):
            continue
        target = str(
            a.get("assertion_type") or a.get("type") or a.get("field") or a.get("path") or ""
        ).lower()
        exp = str(a.get("expected") or "").strip()
        if "status" in target and exp not in ("", "200", "201", "204"):
            return True
        if "code" in target and exp not in ("", "0", "200"):
            return True
    return False


def _classify_failure_detail(step_failure: dict[str, Any]) -> tuple[str | None, str]:
    """规则前置分类及判定理由，能确定的直接返回，不确定返回 (None, '') 交给 AI 判断。"""
    response_data = step_failure.get("response_data") or {}
    status_code = response_data.get("status_code")
    raw_err = step_failure.get("error_message") or ""
    error_message = raw_err.lower()
    biz_code, biz_msg = _extract_biz_code_and_msg(response_data)

    if (isinstance(status_code, int) and status_code >= 500) or biz_code in ("500", "502", "503", "504"):
        return "server_bug", f"规则判定(服务端异常 status={status_code}/code={biz_code}),未调用AI"
    if any(
        kw in error_message
        for kw in ("timeout", "timed out", "connection", "connect", "sslerror", "name or service not known")
    ):
        return "env_issue", "规则判定(网络/超时关键字),未调用AI"

    # 若并非负向用例的特定异常状态码断言，复用意图熔断规则拦截 403/外部凭证/账号风控等不可自愈失败
    if not _has_negative_expectation(step_failure.get("failed_assertions")):
        non_heal_reason = _is_non_healable_error(
            {
                "http_status": status_code,
                "biz_code": biz_code,
                "biz_message": biz_msg,
                "error": raw_err,
            },
            cfg=step_failure.get("request_data") if isinstance(step_failure.get("request_data"), dict) else None,
        )
        if non_heal_reason:
            return "env_issue", f"规则判定({non_heal_reason}),未调用AI"
    return None, ""


def classify_failure_by_rules(step_failure: dict[str, Any]) -> str | None:
    """规则前置分类,能确定的直接返回,不确定返回 None 交给 AI 判断。"""
    failure_type, _ = _classify_failure_detail(step_failure)
    return failure_type


def _strip_json_fence(content: str) -> str:
    text = content.strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    return fence_match.group(1).strip() if fence_match else text


def _parse_ai_json(content: str) -> dict[str, Any] | None:
    """兼容 <think> 思考链与前后说明文字，优先提取包含 diagnoses 列表的完整外层 JSON 对象。"""
    raw = (content or "").strip()
    if not raw:
        return None
    cleaned = re.sub(r"<think>[\s\S]*?</think>", "", raw, flags=re.IGNORECASE).strip() or raw

    # 1. 优先尝试 markdown 代码块或直接反序列化，精确匹配含 diagnoses 列表的顶层对象
    fenced = re.findall(r"```(?:json)?\s*([\s\S]*?)```", cleaned, flags=re.IGNORECASE)
    for text_cand in [*reversed(fenced), cleaned]:
        try:
            obj = json.loads(text_cand.strip())
            if isinstance(obj, dict) and isinstance(obj.get("diagnoses"), list):
                return obj
        except Exception:
            pass

    # 2. 用 JSONDecoder.raw_decode 扫描合法 dict 片段，优先选最后一个含 diagnoses 的外层对象
    decoder = json.JSONDecoder()
    candidates: list[dict[str, Any]] = []
    for idx, ch in enumerate(cleaned):
        if ch != "{":
            continue
        try:
            obj, _ = decoder.raw_decode(cleaned, idx)
            if isinstance(obj, dict):
                candidates.append(obj)
        except Exception:
            continue
    for c in reversed(candidates):
        if isinstance(c.get("diagnoses"), list):
            return c

    # 3. 兜底复用意图提取器（返回最后一个合法 dict）
    try:
        parsed = _extract_json_block(cleaned, expected_type=dict)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass

    logger.warning("自愈诊断AI输出不是合法JSON,原始内容: %s", cleaned[:500])
    return None


def _mask_env_vars_for_ai(env_vars: dict[str, Any] | None) -> dict[str, str]:
    if not env_vars:
        return {}
    return {
        str(k): (
            str(v)[:80]
            if not any(sk in str(k).lower() for sk in _SECRET_VAR_KEYWORDS)
            else "<已配置>"
        )
        for k, v in env_vars.items()
        if v is not None and str(v).strip() != ""
    }


def _truncate_large_value(val: Any, max_len: int = 500) -> Any:
    if isinstance(val, str):
        return val[:max_len] + "...(truncated)" if len(val) > max_len else val
    if isinstance(val, dict):
        return {k: _truncate_large_value(v, max_len=max_len) for k, v in list(val.items())[:40]}
    if isinstance(val, list):
        return [_truncate_large_value(v, max_len=max_len) for v in val[:20]]
    return val


def _compact_step_for_prompt(s: dict[str, Any]) -> dict[str, Any]:
    return {
        "step_id": s.get("id"),
        "name": s.get("name"),
        "step_type": s.get("step_type"),
        "is_run_once": bool(s.get("is_run_once")),
        "has_pre_script": bool(s.get("pre_script")),
        "has_post_script": bool(s.get("post_script")),
        "extractors": s.get("extractors"),
        "assertions": s.get("assertions"),
        "step_config": _truncate_large_value(s.get("step_config") or {}, max_len=500),
    }


def _compact_failure_for_prompt(f: dict[str, Any]) -> dict[str, Any]:
    resp = dict(f.get("response_data") or {})
    if "body" in resp:
        resp["body"] = _truncate_large_value(resp["body"], max_len=1000)
    if "body_text" in resp:
        resp["body_text"] = _truncate_large_value(resp["body_text"], max_len=1000)
    out = dict(f)
    out["response_data"] = resp
    out["request_data"] = _truncate_large_value(f.get("request_data"), max_len=600)
    return out


def _is_http_step(step: dict[str, Any] | None) -> bool:
    if not isinstance(step, dict):
        return False
    stype = str(step.get("step_type") or "http").lower()
    if stype != "http":
        return False
    cfg = step.get("step_config")
    return isinstance(cfg, dict) and bool(cfg.get("url"))


def _merge_patch_dict(orig: Any, patch_dict: dict[str, Any], deep: bool = False) -> dict[str, Any]:
    out = copy.deepcopy(orig) if isinstance(orig, dict) else {}
    for k, v in patch_dict.items():
        if v is None:
            out.pop(k, None)
        elif deep and isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge_patch_dict(out[k], v, deep=True)
        else:
            out[k] = v
    return out


def _filter_protected_headers(
    cand_hdrs: dict[str, Any],
    orig_hdrs: dict[str, Any],
    has_pre_script: bool,
) -> dict[str, Any]:
    """保护已生效的签名头与 Authorization 不被 AI 误删或覆盖。"""
    if not has_pre_script:
        return cand_hdrs
    preserved = {
        str(k).lower(): (k, v)
        for k, v in (orig_hdrs or {}).items()
        if str(k).lower() in _PROTECTED_SIGNING_HEADERS and "{{" in str(v)
    }
    if not preserved:
        return cand_hdrs
    out_h: dict[str, Any] = {}
    seen_lower: set[str] = set()
    for hk, hv in (cand_hdrs or {}).items():
        hl = str(hk).lower()
        seen_lower.add(hl)
        out_h[hk] = preserved[hl][1] if hl in preserved else hv
    for pl, (pk, pv) in preserved.items():
        if pl not in seen_lower:
            out_h[pk] = pv
    return out_h


def _apply_json_path_set(obj: dict[str, Any], json_path: str, new_value: Any) -> dict[str, Any]:
    """安全将 $.a.b.c 或 headers.X 形式的路径值写入 step_config 副本。"""
    clone = copy.deepcopy(obj) if isinstance(obj, dict) else {}
    raw = str(json_path or "").strip()
    if raw.startswith("$."):
        raw = raw[2:]
    elif raw.startswith("$"):
        raw = raw[1:]
    for prefix in ("step_config.", "request."):
        if raw.startswith(prefix):
            raw = raw[len(prefix):]
    keys = [k for k in raw.split(".") if k]
    if not keys:
        return clone
    cur: Any = clone
    for k in keys[:-1]:
        if not isinstance(cur.get(k), dict):
            cur[k] = {}
        cur = cur[k]
    if new_value is None and keys[-1] in cur and keys[0] in ("headers", "params"):
        cur.pop(keys[-1], None)
    else:
        cur[keys[-1]] = new_value
    return clone


def _normalize_assertions(raw_list: Any) -> list[dict[str, Any]] | None:
    if not isinstance(raw_list, list):
        return None
    out: list[dict[str, Any]] = []
    for a in raw_list:
        if not isinstance(a, dict):
            continue
        item = dict(a)
        if not (item.get("assertion_type") or item.get("type") or item.get("field") or item.get("path")):
            if item.get("target"):
                item["path"] = item["target"]
            else:
                continue
        if not item.get("operator"):
            continue
        out.append(item)
    return out


def _normalize_extractors(raw_list: Any) -> list[dict[str, Any]] | None:
    if not isinstance(raw_list, list):
        return None
    out: list[dict[str, Any]] = []
    for e in raw_list:
        if not isinstance(e, dict):
            continue
        if e.get("name") and e.get("source") and e.get("expression"):
            out.append(dict(e))
    return out


def _find_signing_preset(preset_scripts: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    if not preset_scripts:
        return None
    for s in preset_scripts:
        name_l = str(s.get("name") or "").lower()
        content_l = str(s.get("content") or "").lower()
        if "sign" in name_l or "签名" in name_l or "hmac" in content_l or "x-sign" in content_l:
            return s
    return None


def _is_signature_failure(step_failure: dict[str, Any]) -> bool:
    resp = step_failure.get("response_data") or {}
    biz_code, biz_msg = _extract_biz_code_and_msg(resp)
    if biz_code in ("611", "612"):
        return True
    combined = f"{step_failure.get('error_message') or ''} {biz_msg}".lower()
    return "签名" in combined or "x-sign" in combined


def _apply_deterministic_step_fixes(
    step: dict[str, Any],
    failure: dict[str, Any],
    env_vars: dict[str, str],
    preset_scripts: list[dict[str, Any]] | None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, list[str]]:
    """
    对 HTTP 步骤做零 Token 确定性前置修复：
    1. 自动匹配绑定 {{env_var}} 到 Path/Header/Query/Body 占位符
    2. 检测到 611/612 签名失败且未绑定签名脚本时自动绑定空间内签名预设脚本
    返回 (patch_dict, suggested_draft, actions)
    """
    if not _is_http_step(step):
        return None, None, []

    cfg = copy.deepcopy(step.get("step_config") or {})
    pre_script = step.get("pre_script")
    actions: list[str] = []
    bound_pre_name: str | None = None

    if env_vars:
        bind_actions = _auto_bind_env_vars(cfg, env_vars)
        if bind_actions:
            actions.extend(bind_actions)

    if _is_signature_failure(failure):
        cur_pre_l = str(pre_script or "").lower()
        if "hmac" not in cur_pre_l and "x-sign" not in cur_pre_l:
            sign_preset = _find_signing_preset(preset_scripts)
            if sign_preset and sign_preset.get("content"):
                pre_script = sign_preset["content"]
                bound_pre_name = str(sign_preset.get("name") or "签名预设脚本")
                actions.append(f"绑定签名预设脚本: {bound_pre_name}")
                # 清理明显 demo-* 占位签名头，交给签名脚本与环境变量模板生成
                if isinstance(cfg.get("headers"), dict):
                    hdrs = dict(cfg["headers"])
                    for hk in list(hdrs.keys()):
                        hv = str(hdrs[hk] or "")
                        if hk.lower() in _PROTECTED_SIGNING_HEADERS and hv.lower().startswith("demo"):
                            hdrs.pop(hk, None)
                    cfg["headers"] = hdrs

    if not actions:
        return None, None, []

    draft: dict[str, Any] = {
        "step_config": cfg,
        "assertions": copy.deepcopy(step.get("assertions") if step.get("assertions") is not None else []),
        "extractors": copy.deepcopy(step.get("extractors") if step.get("extractors") is not None else []),
    }
    if pre_script is not None and pre_script != step.get("pre_script"):
        draft["pre_script"] = pre_script
    if bound_pre_name:
        draft["bound_pre_script_name"] = bound_pre_name

    # 生成兼容现有 make_patch_key / 审批流水线的主 patch 描述
    patch: dict[str, Any] = {
        "field": "update_request_field",
        "json_path": "$.headers" if bound_pre_name else "$.params",
        "new_value": cfg.get("headers") if bound_pre_name else cfg.get("params") or cfg.get("body"),
        "reason": "; ".join(actions[:3]),
    }
    return patch, draft, actions


def _build_suggested_draft(
    step: dict[str, Any] | None,
    patch: dict[str, Any] | None,
    draft_patch: dict[str, Any] | None,
    preset_by_name: dict[str, dict[str, Any]],
    orig_step: dict[str, Any] | None = None,
    prev_bound_pre_name: str | None = None,
) -> dict[str, Any] | None:
    """将 AI 返回的 patch + 可选 draft_patch 合并成可直接填入 SelfHealingPanel 编辑框的结构化草稿。"""
    if not isinstance(step, dict):
        return None

    cfg = copy.deepcopy(step.get("step_config") or {})
    assertions = copy.deepcopy(step.get("assertions") if step.get("assertions") is not None else [])
    extractors = copy.deepcopy(step.get("extractors") if step.get("extractors") is not None else [])
    pre_script = step.get("pre_script")
    bound_pre_name: str | None = None
    changed = False

    if isinstance(draft_patch, dict):
        bname = draft_patch.get("bind_preset_script_name")
        if isinstance(bname, str) and bname in preset_by_name and _is_http_step(step):
            pre_script = preset_by_name[bname]["content"]
            bound_pre_name = bname
            changed = True

        if isinstance(draft_patch.get("updated_url"), str) and draft_patch["updated_url"].strip() and _is_http_step(step):
            cfg["url"] = draft_patch["updated_url"].strip()
            changed = True

        if isinstance(draft_patch.get("patch_headers"), dict) and draft_patch["patch_headers"] and _is_http_step(step):
            orig_h = dict(cfg.get("headers") or {})
            merged_h = _merge_patch_dict(orig_h, draft_patch["patch_headers"], deep=False)
            cfg["headers"] = _filter_protected_headers(merged_h, orig_h, bool(pre_script))
            changed = True

        if isinstance(draft_patch.get("patch_params"), dict) and draft_patch["patch_params"] and _is_http_step(step):
            cfg["params"] = _merge_patch_dict(cfg.get("params") or {}, draft_patch["patch_params"], deep=False)
            changed = True

        if "patch_body" in draft_patch and draft_patch["patch_body"] is not None and _is_http_step(step):
            pb = draft_patch["patch_body"]
            if isinstance(pb, dict) and isinstance(cfg.get("body"), dict):
                cfg["body"] = _merge_patch_dict(cfg.get("body"), pb, deep=True)
            else:
                cfg["body"] = pb
            changed = True

        norm_a = _normalize_assertions(draft_patch.get("assertions"))
        if norm_a is not None:
            assertions = norm_a
            changed = True

        norm_e = _normalize_extractors(draft_patch.get("extractors"))
        if norm_e is not None:
            extractors = norm_e
            changed = True

    if isinstance(patch, dict):
        pfield = patch.get("field")
        if pfield == "update_request_field" and patch.get("json_path") and "new_value" in patch:
            # 仅当 draft_patch 未改动 step_config 时再按 json_path 兜底应用
            if cfg == (step.get("step_config") or {}):
                orig_h = dict(cfg.get("headers") or {})
                cfg = _apply_json_path_set(cfg, str(patch["json_path"]), patch["new_value"])
                if isinstance(cfg.get("headers"), dict):
                    cfg["headers"] = _filter_protected_headers(cfg["headers"], orig_h, bool(pre_script))
                changed = True
        elif pfield == "update_assertion" and "new_value" in patch and assertions == (step.get("assertions") or []):
            nv = patch.get("new_value")
            norm_nv = _normalize_assertions(nv)
            if norm_nv is not None:
                assertions = norm_nv
                changed = True
            elif isinstance(nv, dict) and (nv.get("assertion_type") or nv.get("type") or nv.get("field") or nv.get("path")) and nv.get("operator"):
                assertions = [dict(nv)]
                changed = True
            elif isinstance(assertions, list) and assertions and nv is not None:
                # 将目标断言或第一条断言的 expected 替换为 new_value
                target_kw = str(patch.get("target_assertion") or "")
                updated_any = False
                for a in assertions:
                    if not isinstance(a, dict):
                        continue
                    label = str(a.get("path") or a.get("field") or a.get("assertion_type") or a.get("type") or "")
                    if not target_kw or target_kw in label:
                        a["expected"] = nv
                        updated_any = True
                        break
                if updated_any:
                    changed = True
        elif pfield == "add_extract" and isinstance(patch.get("new_value"), (dict, list)) and extractors == (step.get("extractors") or []):
            nv = patch.get("new_value")
            norm_ne = _normalize_extractors(nv if isinstance(nv, list) else [nv])
            if norm_ne:
                existing_names = {str(e.get("name")) for e in extractors if isinstance(e, dict)}
                for ext in norm_ne:
                    if str(ext["name"]) not in existing_names:
                        extractors.append(ext)
                changed = True

    if not changed:
        return None

    draft: dict[str, Any] = {
        "step_config": cfg,
        "assertions": assertions,
        "extractors": extractors,
    }
    baseline_pre = (orig_step if isinstance(orig_step, dict) else step).get("pre_script")
    if pre_script is not None and pre_script != baseline_pre:
        draft["pre_script"] = pre_script
    final_bound_name = bound_pre_name or prev_bound_pre_name
    if final_bound_name and "pre_script" in draft:
        draft["bound_pre_script_name"] = final_bound_name
    return draft


def _compact_verify_preview(verify_res: dict[str, Any], target_step_id: str) -> dict[str, Any]:
    sr = (verify_res.get("step_results") or {}).get(target_step_id) or {}
    resp = sr.get("response_data") or {}
    return {
        "passed": bool(verify_res.get("passed")) and not (verify_res.get("regression_broken_step_ids") or []),
        "status_code": resp.get("status_code"),
        "duration_ms": sr.get("duration_ms"),
        "error_message": sr.get("error_message") or verify_res.get("setup_error"),
        "regression_broken_step_ids": list(verify_res.get("regression_broken_step_ids") or []),
    }


def _draft_to_override(draft: dict[str, Any]) -> dict[str, Any]:
    override: dict[str, Any] = {
        "step_config": draft.get("step_config"),
        "assertions": draft.get("assertions"),
        "extractors": draft.get("extractors"),
    }
    if "pre_script" in draft:
        override["pre_script"] = draft["pre_script"]
    return override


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

    from app.modules.config_center.settings_api import get_default_prompt_by_type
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


async def _invoke_diagnosis_llm(
    llm: Any,
    template: str,
    failures_payload: list[dict[str, Any]],
    steps_payload: list[dict[str, Any]],
    env_vars: dict[str, Any] | None = None,
    preset_scripts: list[dict[str, Any]] | None = None,
    data_pool: dict[str, Any] | None = None,
    timeout_seconds: float = 75.0,
) -> tuple[dict[str, Any] | None, str | None]:
    sanitized = sanitize_report_data({"failures": failures_payload}).get("failures", failures_payload)
    compact_failures = [_compact_failure_for_prompt(f) for f in sanitized]
    compact_steps = [_compact_step_for_prompt(s) for s in steps_payload]

    prompt = template.replace(
        "{{failures_json}}", json.dumps(compact_failures, ensure_ascii=False, indent=2)
    ).replace(
        "{{steps_json}}",
        json.dumps(compact_steps, ensure_ascii=False, indent=2),
    )

    extra_blocks: list[str] = []
    safe_env = _mask_env_vars_for_ai(env_vars)
    if safe_env:
        extra_blocks.append(f"### 可用环境变量(脱敏，接口参数优先引用 {{{{变量名}}}})\n{json.dumps(safe_env, ensure_ascii=False)}")
    if preset_scripts:
        preset_brief = [
            {
                "name": s.get("name"),
                "summary": str(s.get("description") or s.get("summary") or s.get("content") or "")[:80],
            }
            for s in preset_scripts
        ]
        extra_blocks.append(f"### 可用前置预设脚本(签名失败 611/612 可绑定)\n{json.dumps(preset_brief, ensure_ascii=False)}")
    if data_pool:
        compact_pool = _compact_data_pool(data_pool, max_items=30)
        if compact_pool:
            extra_blocks.append(f"### 本次执行上游成功步骤真实数据池\n{json.dumps(compact_pool, ensure_ascii=False)}")

    extra_blocks.append(
        "### 补充精准草稿字段(可选但强烈推荐)\n"
        "当 failure_type 为 platform_case 或 platform_data 时，除必填 patch 外，还可在同级增加 draft_patch 对象，"
        "用于一次性修改多字段/绑定预设脚本/修正断言/补充提取器(未修改字段填 null)：\n"
        '{"bind_preset_script_name":null,"updated_url":null,"patch_headers":null,'
        '"patch_params":null,"patch_body":null,"assertions":null,"extractors":null}\n'
        "注意：若已有前置签名脚本，严禁修改或删除带模板变量的 X-App-Key / X-Sign / X-Timestamp / X-Nonce / Authorization；"
        "请勿输出长篇思考文字，只输出最终 JSON。"
    )

    extra_text = "\n\n".join(extra_blocks)
    if "{{context_hints}}" in prompt:
        prompt = prompt.replace("{{context_hints}}", extra_text)
    else:
        prompt = f"{prompt}\n\n## 运行时上下文与增强规范\n{extra_text}"

    try:
        response = await asyncio.wait_for(
            llm.generate(
                messages=[{"role": "user", "content": prompt}],
                temperature=0.1,
                max_tokens=6144,
            ),
            timeout=timeout_seconds,
        )
    except asyncio.TimeoutError:
        return None, f"AI 诊断请求超时(>{int(timeout_seconds)}s),未返回修复建议"

    data = _parse_ai_json(getattr(response, "content", "") or "")
    if not data or not isinstance(data.get("diagnoses"), list):
        logger.warning("自愈诊断AI输出格式不符合预期,本轮不生成候选")
        return None, "自愈诊断AI输出格式不符合预期,未能解析出有效 JSON 诊断结果"
    return data, None


def _parse_diagnosis_items(
    raw_diagnoses: list[Any],
    steps_by_id: dict[str, dict[str, Any]],
    preset_by_name: dict[str, dict[str, Any]],
    orig_steps_by_id: dict[str, dict[str, Any]] | None = None,
    prev_bound_names: dict[str, str] | None = None,
) -> dict[str, dict[str, Any]]:
    parsed_by_sid: dict[str, dict[str, Any]] = {}
    for item in raw_diagnoses:
        if not isinstance(item, dict) or not item.get("step_id"):
            continue
        sid = str(item["step_id"])
        failure_type = item.get("failure_type")
        if failure_type not in FAILURE_TYPES:
            failure_type = "unknown"
        patch = item.get("patch")
        draft_patch = item.get("draft_patch")
        if failure_type not in PATCHABLE_FAILURE_TYPES:
            patch = None
            draft_patch = None
        else:
            if not isinstance(patch, dict) or patch.get("field") not in PATCH_FIELDS:
                patch = None
        suggested_draft = (
            _build_suggested_draft(
                steps_by_id.get(sid),
                patch,
                draft_patch,
                preset_by_name,
                orig_step=(orig_steps_by_id or {}).get(sid),
                prev_bound_pre_name=(prev_bound_names or {}).get(sid),
            )
            if failure_type in PATCHABLE_FAILURE_TYPES
            else None
        )
        # 如果 AI 仅给了 draft_patch 却漏了合规范的 patch，兜底补一条标准 patch 以兼容审批流与拒绝集去重
        if suggested_draft and patch is None and isinstance(draft_patch, dict):
            patch = {
                "field": "update_assertion" if draft_patch.get("assertions") else (
                    "add_extract" if draft_patch.get("extractors") else "update_request_field"
                ),
                "json_path": "$.headers" if draft_patch.get("bind_preset_script_name") or draft_patch.get("patch_headers") else "$.body",
                "new_value": draft_patch.get("assertions") or draft_patch.get("extractors") or draft_patch.get("patch_body") or draft_patch.get("patch_params") or draft_patch.get("patch_headers"),
                "reason": str(item.get("evidence") or "AI 生成结构化修复草稿")[:120],
            }
        parsed_by_sid[sid] = {
            "step_id": sid,
            "failure_type": failure_type,
            "patch": patch,
            "confidence": item.get("confidence") if item.get("confidence") in ("high", "low") else "low",
            "evidence": item.get("evidence"),
            "suggested_draft": suggested_draft,
            "auto_verified": False,
            "heal_rounds": 1,
            "verify_preview": None,
        }
    return parsed_by_sid


async def diagnose_and_propose_patches(
    failures: list[dict[str, Any]],
    scenario_steps: list[dict[str, Any]],
    model_id: str,
    prompt_content: str | None = None,
    *,
    env_vars: dict[str, Any] | None = None,
    preset_scripts: list[dict[str, Any]] | None = None,
    data_pool: dict[str, Any] | None = None,
    global_vars_for_sandbox: dict[str, Any] | None = None,
    max_heal_rounds: int = 2,
) -> list[dict[str, Any]]:
    """
    核心AI诊断与沙盒闭环自愈引擎。
    1. 先按确定性规则前置分类(server_bug / env_issue / 非自愈风控)，0 Token 拦截；
    2. 对 HTTP 步骤尝试零 Token 自动绑定 {{env_var}} 与 611/612 签名预设脚本；当传入
       global_vars_for_sandbox 时立即沙盒试跑，通过则直接出候选并免调 LLM；
    3. 其余失败结合环境变量、预设脚本、上游数据池联合诊断(带 75s 超时与稳健 JSON 解析)；
    4. 若传入 global_vars_for_sandbox，对可修补的 HTTP 候选自动走沙盒闭环验证(最多 max_heal_rounds 轮)，
       所有修改仍仅作为候选草稿返回，绝不自动写入 TestStep。
    """
    from app.services.ai.generator import TestCaseGenerator

    rule_classified: list[dict[str, Any]] = []
    need_ai: list[dict[str, Any]] = []
    for f in failures:
        rule_type, rule_reason = _classify_failure_detail(f)
        if rule_type:
            rule_classified.append(
                {
                    "step_id": f.get("step_id"),
                    "failure_type": rule_type,
                    "patch": None,
                    "confidence": "high",
                    "evidence": rule_reason,
                    "suggested_draft": None,
                    "auto_verified": False,
                    "heal_rounds": 0,
                    "verify_preview": None,
                }
            )
        else:
            need_ai.append(f)

    if not need_ai:
        return rule_classified

    orig_steps_by_id: dict[str, dict[str, Any]] = {str(s.get("id")): s for s in scenario_steps if s.get("id")}
    working_steps = copy.deepcopy(scenario_steps)
    steps_by_id: dict[str, dict[str, Any]] = {str(s.get("id")): s for s in working_steps if s.get("id")}
    preset_list = list(preset_scripts or [])
    preset_by_name = {str(s["name"]): s for s in preset_list if s.get("name")}
    env_str_map = {str(k): str(v) for k, v in (env_vars or {}).items() if v is not None}
    all_failing_ids = [str(f.get("step_id")) for f in failures if f.get("step_id")]

    det_verified_results: list[dict[str, Any]] = []
    remaining_for_ai: list[dict[str, Any]] = []
    det_drafts_by_sid: dict[str, dict[str, Any]] = {}
    auto_sandbox_used = 0

    for f in need_ai:
        sid = str(f.get("step_id"))
        step_obj = steps_by_id.get(sid)
        det_patch, det_draft, det_actions = _apply_deterministic_step_fixes(step_obj, f, env_str_map, preset_list)
        if (
            det_draft
            and global_vars_for_sandbox is not None
            and _is_auto_sandbox_safe(step_obj)
            and auto_sandbox_used < _MAX_AUTO_SANDBOX_STEPS
        ):
            auto_sandbox_used += 1
            v_res = await sandbox_verify(
                scenario_steps=working_steps,
                target_step_ids=[sid],
                step_overrides={sid: _draft_to_override(det_draft)},
                global_vars=global_vars_for_sandbox,
                known_failing_step_ids=all_failing_ids,
            )
            preview = _compact_verify_preview(v_res, sid)
            if preview["passed"]:
                det_verified_results.append(
                    {
                        "step_id": sid,
                        "failure_type": "platform_case" if det_draft.get("bound_pre_script_name") else "platform_data",
                        "patch": det_patch,
                        "confidence": "high",
                        "evidence": f"规则前置自愈并沙盒验证通过: {'; '.join(det_actions)}",
                        "suggested_draft": det_draft,
                        "auto_verified": True,
                        "heal_rounds": 1,
                        "verify_preview": preview,
                    }
                )
                continue
            # 确定性前置修正后仍失败，将修正后的草稿与最新响应喂给 AI 继续联合深挖，避免 AI 重复踩坑
            if step_obj is not None:
                step_obj["step_config"] = det_draft["step_config"]
                if "pre_script" in det_draft:
                    step_obj["pre_script"] = det_draft["pre_script"]
            det_drafts_by_sid[sid] = det_draft
            sr = (v_res.get("step_results") or {}).get(sid)
            if isinstance(sr, dict):
                f = {
                    **f,
                    "response_data": sr.get("response_data") or f.get("response_data"),
                    "error_message": sr.get("error_message") or f.get("error_message"),
                    "failed_assertions": [a for a in (sr.get("assertions_result") or []) if not a.get("passed", True)],
                }
        elif det_draft:
            det_drafts_by_sid[sid] = det_draft
        remaining_for_ai.append(f)

    if not remaining_for_ai:
        return rule_classified + det_verified_results

    template = await resolve_diagnosis_prompt(prompt_content)
    generator = TestCaseGenerator()
    llm, _ = await generator._get_llm(model_id)

    data, llm_err = await _invoke_diagnosis_llm(
        llm=llm,
        template=template,
        failures_payload=remaining_for_ai,
        steps_payload=working_steps,
        env_vars=env_vars,
        preset_scripts=preset_list,
        data_pool=data_pool,
    )

    if not data:
        fallback_results: list[dict[str, Any]] = []
        for f in remaining_for_ai:
            sid = str(f.get("step_id"))
            fallback_results.append(
                {
                    "step_id": sid,
                    "failure_type": "unknown",
                    "patch": None,
                    "confidence": "low",
                    "evidence": llm_err or "AI 诊断未能返回有效候选",
                    "suggested_draft": det_drafts_by_sid.get(sid),
                    "auto_verified": False,
                    "heal_rounds": 1,
                    "verify_preview": None,
                }
            )
        return rule_classified + det_verified_results + fallback_results

    det_bound_names = {
        sid: str(d["bound_pre_script_name"])
        for sid, d in det_drafts_by_sid.items()
        if isinstance(d, dict) and d.get("bound_pre_script_name")
    }
    ai_by_sid = _parse_diagnosis_items(
        data["diagnoses"],
        steps_by_id,
        preset_by_name,
        orig_steps_by_id=orig_steps_by_id,
        prev_bound_names=det_bound_names,
    )

    # 沙盒闭环验证与可选第2轮AI精细修正
    if global_vars_for_sandbox is not None:
        round2_candidates: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
        for sid, diag in ai_by_sid.items():
            step_obj = steps_by_id.get(sid)
            draft = diag.get("suggested_draft")
            if not draft or not _is_auto_sandbox_safe(step_obj) or auto_sandbox_used >= _MAX_AUTO_SANDBOX_STEPS:
                continue
            auto_sandbox_used += 1
            v_res = await sandbox_verify(
                scenario_steps=working_steps,
                target_step_ids=[sid],
                step_overrides={sid: _draft_to_override(draft)},
                global_vars=global_vars_for_sandbox,
                known_failing_step_ids=all_failing_ids,
            )
            preview = _compact_verify_preview(v_res, sid)
            diag["verify_preview"] = preview
            if preview["passed"]:
                diag["auto_verified"] = True
                diag["evidence"] = (diag.get("evidence") or "") + "（已通过沙盒闭环自动验证）"
            elif max_heal_rounds >= 2:
                sr = (v_res.get("step_results") or {}).get(sid) or {}
                retry_failure = {
                    "step_id": sid,
                    "step_name": (step_obj or {}).get("name"),
                    "error_message": sr.get("error_message") or preview.get("error_message"),
                    "request_data": draft.get("step_config"),
                    "response_data": sr.get("response_data"),
                    "failed_assertions": [a for a in (sr.get("assertions_result") or []) if not a.get("passed", True)],
                }
                rule_r2, _ = _classify_failure_detail(retry_failure)
                if not rule_r2:
                    round2_candidates.append((sid, diag, retry_failure))

        if round2_candidates:
            r2_steps = []
            for s in working_steps:
                sid_s = str(s.get("id"))
                d_prev = (ai_by_sid.get(sid_s) or {}).get("suggested_draft")
                if d_prev:
                    s_copy = {**s, **_draft_to_override(d_prev)}
                    r2_steps.append(s_copy)
                else:
                    r2_steps.append(s)

            r2_data, _ = await _invoke_diagnosis_llm(
                llm=llm,
                template=template,
                failures_payload=[c[2] for c in round2_candidates],
                steps_payload=r2_steps,
                env_vars=env_vars,
                preset_scripts=preset_list,
                data_pool=data_pool,
            )
            if r2_data:
                r2_steps_by_id = {str(s.get("id")): s for s in r2_steps if s.get("id")}
                r1_bound_names = {
                    sid: str(d["suggested_draft"]["bound_pre_script_name"])
                    for sid, d in ai_by_sid.items()
                    if isinstance(d.get("suggested_draft"), dict) and d["suggested_draft"].get("bound_pre_script_name")
                }
                r2_by_sid = _parse_diagnosis_items(
                    r2_data["diagnoses"],
                    r2_steps_by_id,
                    preset_by_name,
                    orig_steps_by_id=orig_steps_by_id,
                    prev_bound_names=r1_bound_names,
                )
                for sid, prev_diag, _ in round2_candidates:
                    r2_diag = r2_by_sid.get(sid)
                    if not r2_diag:
                        continue
                    prev_diag["heal_rounds"] = 2
                    r2_draft = r2_diag.get("suggested_draft")
                    if not r2_draft:
                        continue
                    v2_res = await sandbox_verify(
                        scenario_steps=r2_steps,
                        target_step_ids=[sid],
                        step_overrides={sid: _draft_to_override(r2_draft)},
                        global_vars=global_vars_for_sandbox,
                        known_failing_step_ids=all_failing_ids,
                    )
                    p2 = _compact_verify_preview(v2_res, sid)
                    prev_diag["suggested_draft"] = r2_draft
                    if r2_diag.get("patch"):
                        prev_diag["patch"] = r2_diag["patch"]
                    if r2_diag.get("evidence"):
                        prev_diag["evidence"] = r2_diag["evidence"]
                    prev_diag["failure_type"] = r2_diag.get("failure_type") or prev_diag["failure_type"]
                    prev_diag["confidence"] = r2_diag.get("confidence") or prev_diag["confidence"]
                    prev_diag["verify_preview"] = p2
                    if p2["passed"]:
                        prev_diag["auto_verified"] = True
                        prev_diag["evidence"] = (prev_diag.get("evidence") or "") + "（第2轮AI修正并通过沙盒验证）"

    return rule_classified + det_verified_results + list(ai_by_sid.values())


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
        for key in ("step_config", "assertions", "extractors", "pre_script", "post_script"):
            if key in override and override[key] is not None:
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
