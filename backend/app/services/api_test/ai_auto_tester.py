"""
AI 自动化编排与自愈测试引擎（阶段 3）

核心能力：
1. AI 依赖分析与执行编排：分析一组接口的读写依赖关系，先跑无参只读查询接口采集真实实体，再跑详情/写接口。
2. 真实数据池自举：从每个成功响应中自动提取真实 ID / 枚举样本，供后续接口引用。
3. AI 异常诊断与自愈重试：失败时结合 OpenAPI 参数、可用环境变量键名、预设脚本（如接口签名脚本）及数据池自动修正后重跑。
4. 人工复核门禁：测试过程中不直接改库，生成完整测试报告后由人工决定「保存已通过配置（记入修订历史）」或「放弃配置」。
"""

from __future__ import annotations

import asyncio
import copy
import hmac
import hashlib
import base64
import json
import random
import re
import string
import time
import urllib.parse
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func as sa_func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.executor.context import ExecutionContext, ScriptRequest
from app.core.executor.runners import HttpRunner, StepStatus
from app.models.api_asset import ApiAsset, ApiAssetDebugResult
from app.models.api_preset_script import ApiPresetScript
from app.models.api_sync import ApiAssetRevision, ApiAssetSyncBinding
from app.models.environment import Environment
from app.services.ai.generator import TestCaseGenerator
from app.services.api_test.env_space import resolve_env_context


def _extract_json_block(text: str, expected_type: type | None = None) -> Any:
    """从 LLM 输出中稳健提取最后一个合法 JSON 对象或数组（兼容思考链/多段文本/前后说明）。"""
    raw = (text or "").strip()
    if not raw:
        raise ValueError("LLM 返回空内容")

    # 去除可能夹带的 <think>...</think> 思考块
    cleaned = re.sub(r"<think>[\s\S]*?</think>", "", raw, flags=re.IGNORECASE).strip() or raw

    def _matches_expected(obj: Any) -> bool:
        if expected_type is None:
            return isinstance(obj, (dict, list))
        return isinstance(obj, expected_type)

    # 1. 直接解析
    try:
        parsed = json.loads(cleaned)
        if _matches_expected(parsed):
            return parsed
    except Exception:
        pass

    # 2. 优先从后往前尝试 markdown 代码块 ```json ... ```
    fenced = re.findall(r"```(?:json)?\s*([\s\S]*?)```", cleaned, flags=re.IGNORECASE)
    for block in reversed(fenced):
        try:
            parsed = json.loads(block.strip())
            if _matches_expected(parsed):
                return parsed
        except Exception:
            pass

    # 3. 使用 JSONDecoder.raw_decode 扫描所有合法 JSON 片段，优先选最末且符合期望结构的对象/数组
    decoder = json.JSONDecoder()
    candidates: list[Any] = []
    search_chars = ("{",) if expected_type is dict else (("[",) if expected_type is list else ("{", "["))
    for idx, ch in enumerate(cleaned):
        if ch not in search_chars:
            continue
        try:
            obj, _ = decoder.raw_decode(cleaned, idx)
            if _matches_expected(obj):
                candidates.append(obj)
        except Exception:
            continue

    if candidates:
        if expected_type is dict:
            for c in reversed(candidates):
                if isinstance(c, dict) and any(
                    k in c
                    for k in (
                        "diagnosis", "should_stop", "patch_headers", "patch_params", "patch_body",
                        "updated_params", "updated_body", "updated_headers", "updated_url", "bind_preset_script_name",
                    )
                ):
                    return c
        elif expected_type is list:
            for c in reversed(candidates):
                if isinstance(c, list) and c and isinstance(c[0], dict) and "asset_id" in c[0]:
                    return c
        return candidates[-1]

    raise ValueError(f"LLM 未返回有效 JSON: {cleaned[:200]}")


_PLACEHOLDER_EXACT = {
    "10001", "demo-10001", "demo@example.com", "mock-token", "示例名称", "example-app",
    "demo", "string", "test", "null", "none",
}

_ENV_KEY_ALIASES: dict[str, tuple[str, ...]] = {
    "uid": ("uid", "userid"),
    "userid": ("uid", "userid"),
    "xregion": ("xregion", "region", "country", "countrycode"),
    "region": ("xregion", "region"),
    "country": ("xregion", "country"),
    "countrycode": ("xregion", "countrycode"),
    "channel": ("paychannel", "channel"),
    "paychannel": ("paychannel", "channel"),
    "ossystem": ("ossystem",),
    "businessno": ("businessno", "xinternalbusinessno"),
    "xinternalbusinessno": ("businessno", "xinternalbusinessno"),
    "productno": ("productno", "businessproductid"),
    "businessproductid": ("productno", "businessproductid"),
    "clientid": ("clientid", "oauthclientid"),
    "xinternaltoken": ("xinternaltoken",),
    "email": ("account", "email"),
}


def _norm_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name or "").lower())


def _is_placeholder_value(val: Any) -> bool:
    if val is None:
        return True
    s = str(val).strip()
    if not s:
        return True
    if "{{" in s and "}}" in s:
        return False
    sl = s.lower()
    if sl in _PLACEHOLDER_EXACT:
        return True
    if sl.startswith(("demo-", "demo_", "example-", "mock-")):
        return True
    return False


def _extract_resource_group(url: str) -> str:
    """按 URL 路径提取业务资源分组，用于数据池分桶和 Wave 3 独立资源并发。"""
    path = re.sub(r"^https?://[^/]+", "", str(url or ""))
    path = re.sub(r"^\{\{[^}]+\}\}", "", path).split("?", 1)[0]
    segs = [
        s.lower()
        for s in path.strip("/").split("/")
        if s
        and s.lower() not in ("api", "v1", "v2", "mkweb", "internal", "admin", "openapi", "sdk")
        and not re.fullmatch(r"\d+|\{[^}]+\}|demo-[^/]+", s, flags=re.IGNORECASE)
    ]
    if not segs:
        return "default"
    return "/".join(segs[:2])


def _auto_bind_env_vars(cfg: dict[str, Any], env_vars: dict[str, str]) -> list[str]:
    """第 1 轮前零 Token 环境变量自动绑定：将占位值按归一化名称/别名替换为 {{env_key}}。"""
    if not env_vars or not isinstance(cfg, dict):
        return []
    norm_to_env: dict[str, str] = {}
    for k in env_vars.keys():
        nk = _norm_key(k)
        if nk and nk not in norm_to_env:
            norm_to_env[nk] = k

    def _find_env_key(field_name: str) -> str | None:
        nk = _norm_key(field_name)
        if not nk:
            return None
        if nk in norm_to_env:
            return norm_to_env[nk]
        for alias in _ENV_KEY_ALIASES.get(nk, ()):
            if alias in norm_to_env:
                return norm_to_env[alias]
        return None

    actions: list[str] = []

    # 1. Headers
    headers = cfg.get("headers")
    if isinstance(headers, dict):
        new_headers = dict(headers)
        for hk, hv in list(new_headers.items()):
            if _is_placeholder_value(hv):
                ek = _find_env_key(hk)
                if ek:
                    new_headers[hk] = f"{{{{{ek}}}}}"
                    actions.append(f"Header.{hk}→{{{{{ek}}}}}")
        cfg["headers"] = new_headers

    # 2. Query params
    params = cfg.get("params")
    if isinstance(params, dict):
        new_params = dict(params)
        for pk, pv in list(new_params.items()):
            if _is_placeholder_value(pv):
                ek = _find_env_key(pk)
                if ek:
                    new_params[pk] = f"{{{{{ek}}}}}"
                    actions.append(f"Query.{pk}→{{{{{ek}}}}}")
        cfg["params"] = new_params

    # 3. JSON body (top-level fields)
    body = cfg.get("body")
    body_obj: dict[str, Any] | None = None
    body_was_str = False
    if isinstance(body, dict):
        body_obj = copy.deepcopy(body)
    elif isinstance(body, str) and body.strip().startswith("{"):
        try:
            parsed_b = json.loads(body)
            if isinstance(parsed_b, dict):
                body_obj = parsed_b
                body_was_str = True
        except Exception:
            body_obj = None

    if body_obj is not None:
        changed_body = False
        for bk, bv in list(body_obj.items()):
            if isinstance(bv, (dict, list)):
                continue
            if _is_placeholder_value(bv):
                ek = _find_env_key(bk)
                if ek:
                    body_obj[bk] = f"{{{{{ek}}}}}"
                    actions.append(f"Body.{bk}→{{{{{ek}}}}}")
                    changed_body = True
        if changed_body:
            cfg["body"] = json.dumps(body_obj, ensure_ascii=False, indent=2) if body_was_str else body_obj

    return actions


_NON_HEALABLE_BIZ_CODES = {
    "737", "775", "776", "647", "767", "762", "771",
    "744",   # 密码错误阶梯锁定：禁止继续重试避免锁死测试账号
    "1403",  # 当前地区不支持微信登录
    "669",   # 账号已存在，请直接登录
    "736",   # OAuth 回调地址不在白名单内
    "500",   # 服务端系统繁忙
}
_NON_HEALABLE_MSG_KEYWORDS = (
    "验证码错误", "验证码已失效", "验证码不正确", "验证码过期",
    "无权操作该儿童账号", "授权已失效", "当前账号已绑定其他邮箱", "当前账号已绑定",
    "不满足升级条件", "当前账号不是儿童账号", "请先完成身份验证",
    "注册尚未完成，请等待监护人确认", "上传文件不能为空", "文件不能为空",
    "账户将被锁定", "账号将被锁定", "不支持微信登录", "回调地址不在白名单", "系统繁忙",
)
_THIRD_PARTY_OAUTH_BODY_KEYS = ("authCode", "thirdToken", "idToken", "appleTransferToken", "appleResultTicket")


def _is_non_healable_error(attempt: dict[str, Any], cfg: dict[str, Any] | None = None) -> str | None:
    """识别依赖外部一次性凭证/特定账号角色/文件流/锁定风险的不可自愈错误，快速熔断省去无效 LLM 等待。"""
    http_st = attempt.get("http_status")
    biz_code = str(attempt.get("biz_code") or "").strip()
    biz_msg = str(attempt.get("biz_message") or attempt.get("error") or "")

    if http_st == 403 or biz_code == "403":
        return f"无访问权限 (403)：{biz_msg[:60]}（快速熔断，跳过无效 AI 重试）"
    if biz_code in _NON_HEALABLE_BIZ_CODES:
        return f"前置业务条件/外部授权不满足 (code={biz_code}: {biz_msg[:50]})（快速熔断，跳过无效 AI 重试）"
    # 735 仅在依赖不可伪造的第三方 OAuth 一次性凭证（authCode/thirdToken/idToken）时熔断，避免误伤 client_id 可自愈接口
    if biz_code == "735" and isinstance(cfg, dict):
        body_raw = cfg.get("body")
        body_str = body_raw if isinstance(body_raw, str) else json.dumps(body_raw or {}, ensure_ascii=False)
        if any(k in body_str for k in _THIRD_PARTY_OAUTH_BODY_KEYS):
            return "依赖真实第三方 OAuth 授权码/ID Token (code=735)（快速熔断，跳过无效 AI 重试）"
    for kw in _NON_HEALABLE_MSG_KEYWORDS:
        if kw in biz_msg:
            return f"前置业务条件/外部凭证不满足（{kw}）（快速熔断，跳过无效 AI 重试）"
    return None


_HIGH_SIGNAL_POOL_KEYWORDS = (
    "id", "code", "uid", "key", "type", "name", "email", "phone",
    "region", "lang", "device", "avatar", "child", "family", "task", "order", "url",
)


def _compact_data_pool(global_pool: dict[str, Any], res_pool: dict[str, Any] | None = None, max_items: int = 25) -> dict[str, Any]:
    """精简传给 LLM 的数据池：优先保留同资源组字段，再补充高价值 ID/标识字段，避免大杂烩撑爆 Prompt 与思考 Token。"""
    out: dict[str, Any] = {}
    for src in (res_pool or {}, global_pool or {}):
        is_res = src is res_pool
        for k, v in src.items():
            if len(out) >= max_items:
                break
            if k in out or v is None:
                continue
            kl = str(k).lower()
            if not is_res and not (kl.endswith("no") or any(kw in kl for kw in _HIGH_SIGNAL_POOL_KEYWORDS)):
                continue
            sv = str(v)
            out[k] = sv[:60] if len(sv) > 60 else v
    return out


def _harvest_data_pool(
    resp_body: Any,
    pool: dict[str, Any],
    resource_pools: dict[str, dict[str, Any]] | None = None,
    url: str | None = None,
) -> None:
    """从成功响应中提取真实业务字段样本（全局池 + 按资源分桶池），供后续接口引用。"""
    if isinstance(resp_body, str):
        try:
            resp_body = json.loads(resp_body)
        except Exception:
            return
    if not isinstance(resp_body, dict):
        return

    data = resp_body.get("data", resp_body)
    sample_obj: dict[str, Any] | None = None
    if isinstance(data, dict):
        if isinstance(data.get("list"), list) and data["list"] and isinstance(data["list"][0], dict):
            sample_obj = data["list"][0]
        elif isinstance(data.get("records"), list) and data["records"] and isinstance(data["records"][0], dict):
            sample_obj = data["records"][0]
        elif isinstance(data.get("items"), list) and data["items"] and isinstance(data["items"][0], dict):
            sample_obj = data["items"][0]
        else:
            sample_obj = data
    elif isinstance(data, list) and data and isinstance(data[0], dict):
        sample_obj = data[0]

    if not isinstance(sample_obj, dict):
        return
    bucket = resource_pools.setdefault(_extract_resource_group(url or ""), {}) if resource_pools is not None and url else None
    for k, v in sample_obj.items():
        if v is None or isinstance(v, (dict, list)):
            continue
        s = str(v)
        if len(s) <= 120:
            pool[str(k)] = v
            if bucket is not None:
                bucket[str(k)] = v


async def _execute_single_attempt(
    cfg: dict[str, Any],
    pre_script: str | None,
    env_vars: dict[str, str],
) -> dict[str, Any]:
    """执行单次 HTTP 请求（含前置脚本、变量替换、断言与业务 $.code 校验）。"""
    t0 = time.perf_counter()
    work_cfg = copy.deepcopy(cfg or {})
    ctx = ExecutionContext()
    for k, v in env_vars.items():
        ctx.set(k, v, scope="global")
    if "auth_token" in env_vars and "token" not in env_vars:
        ctx.set("token", env_vars["auth_token"], scope="global")
    elif "token" in env_vars and "auth_token" not in env_vars:
        ctx.set("auth_token", env_vars["token"], scope="global")

    script_logs: list[str] = []
    if pre_script and pre_script.strip():
        vars_dict = ctx.variables
        req_wrapper = ScriptRequest(work_cfg, ctx=ctx, variables=vars_dict)
        script_env = {
            "variables": vars_dict,
            "request": req_wrapper,
            "ctx": ctx,
            "time": time,
            "uuid": uuid,
            "hmac": hmac,
            "hashlib": hashlib,
            "json": json,
            "base64": base64,
            "urllib": urllib,
            "random": random,
            "string": string,
            "re": re,
            "print": lambda *a, **kw: script_logs.append(" ".join(str(x) for x in a)),
        }
        try:
            exec(pre_script, script_env)
            work_cfg.update(req_wrapper.to_dict())
            for vk, vv in (script_env.get("variables") or {}).items():
                if ctx.global_vars.get(vk) != vv or vk in ctx.extracted_vars:
                    ctx.set(vk, vv, scope="extracted")
        except Exception as exc:
            return {
                "passed": False,
                "http_status": None,
                "biz_code": None,
                "biz_message": None,
                "elapsed_ms": int((time.perf_counter() - t0) * 1000),
                "response_body": None,
                "error": f"前置脚本执行失败: {exc}",
            }

    runner = HttpRunner()
    try:
        step_res = await runner.execute(
            step_config=work_cfg,
            context=ctx,
            assertions=work_cfg.get("assertions") or [],
        )
    finally:
        await runner.close()

    resp_data = step_res.response_data or {}
    http_status = resp_data.get("status_code")
    resp_body = resp_data.get("body")
    biz_code = None
    biz_msg = None
    parsed_body = resp_body
    if isinstance(resp_body, str):
        try:
            parsed_body = json.loads(resp_body)
        except Exception:
            parsed_body = resp_body
    if isinstance(parsed_body, dict):
        biz_code = parsed_body.get("code")
        biz_msg = parsed_body.get("message") or parsed_body.get("msg")

    passed = step_res.status == StepStatus.PASSED and (http_status is not None and 200 <= int(http_status) < 400)
    err = step_res.error_message
    if biz_code is not None and str(biz_code) not in ("200", "0"):
        passed = False
        err = err or f"业务响应 $.code={biz_code}, message={biz_msg}"

    body_str = (
        json.dumps(parsed_body, ensure_ascii=False, indent=2)
        if isinstance(parsed_body, (dict, list))
        else str(parsed_body or "")
    )
    resp_headers_list = [
        {"key": str(hk), "value": str(hv)}
        for hk, hv in (resp_data.get("headers") or {}).items()
    ]
    req_data = step_res.request_data or {}
    console_logs = list(script_logs)
    console_logs.append(f"[AI请求] {req_data.get('method', work_cfg.get('method'))} {req_data.get('url', work_cfg.get('url'))}")
    if req_data.get("params"):
        console_logs.append(f"[AI Query] {json.dumps(req_data['params'], ensure_ascii=False)}")
    if req_data.get("body"):
        console_logs.append(f"[AI Body] {req_data['body'] if isinstance(req_data['body'], str) else json.dumps(req_data['body'], ensure_ascii=False)}")
    if err:
        console_logs.append(f"[AI结果] {err}")

    safe_resolved_vars = {
        k: ("****" if any(sk in k.lower() for sk in ("pwd", "password", "secret", "token")) else v)
        for k, v in (ctx.variables or {}).items()
    }
    elapsed = step_res.duration_ms or int((time.perf_counter() - t0) * 1000)

    return {
        "passed": passed,
        "http_status": http_status,
        "biz_code": biz_code,
        "biz_message": biz_msg,
        "elapsed_ms": elapsed,
        "response_body": parsed_body,
        "error": err,
        "debug_snapshot": {
            "source": "ai_auto_test",
            "status": int(http_status or 0),
            "statusText": "OK" if passed else ("Error" if http_status else "Failed"),
            "time": elapsed,
            "headers": resp_headers_list,
            "body": body_str,
            "assertionResults": step_res.assertions_result or [],
            "extractedVariables": ctx.extracted_vars or {},
            "resolvedVariables": safe_resolved_vars,
            "scriptVariables": {},
            "scriptLogs": console_logs,
        },
    }


MAX_AI_TEST_ENDPOINTS = 300
PLAN_CHUNK_SIZE = 20

_HIGH_RISK_URL_KEYWORDS = (
    "account/delete", "delete-account", "cancel-account", "account/cancel",
    "unbind", "change-phone", "change-email", "change-mobile",
    "password/reset", "password/update", "password/change", "password/set", "reset-password",
    "username/change",
    "account/disable", "account/freeze", "logout",
    "/children/10001/account", "/children/{", "/delete/verify",
)
_HIGH_RISK_TEXT_KEYWORDS = (
    "注销账号", "删除账号", "账号注销", "销毁账号",
    "解绑", "换绑", "修改密码", "重置密码", "找回密码", "设置密码",
    "修改手机号", "修改邮箱", "修改用户名",
    "冻结账号", "禁用账号", "退出登录", "登出",
    "解除家长-儿童关系", "移除儿童用户内容", "注销儿童",
)


def _is_high_risk_account_api(ep: dict[str, Any]) -> str | None:
    """识别会破坏当前测试账号可用性或登录态的高危接口，命中则返回拦截原因，否则返回 None。"""
    if ep.get("method") == "GET":
        return None
    url_l = str(ep.get("url") or "").lower()
    text = f"{ep.get('name') or ''} {ep.get('description') or ''}"
    for kw in _HIGH_RISK_URL_KEYWORDS:
        if kw in url_l:
            return f"高危拦截：路径包含敏感账号操作 ({kw})，可能造成测试账号不可用或登录失效"
    for kw in _HIGH_RISK_TEXT_KEYWORDS:
        if kw in text:
            return f"高危拦截：涉及「{kw}」等高危账号操作，禁止自动执行（修改昵称/头像等安全字段除外）"
    return None


def _deterministic_plan_chunk(assets_info: list[dict[str, Any]], read_only_only: bool) -> list[dict[str, Any]]:
    """兜底确定性优先级排序：P0(无参只读) -> P1(带ID只读) -> P2(写/创建) -> P3(删/中止)。"""
    def _classify(a: dict[str, Any]) -> tuple[str, bool, int]:
        m = a["method"]
        has_id = bool(re.search(r"/\d+|/\{[^}]+\}", a["url"]))
        if m == "GET" or (m == "POST" and a["safety_tier"] == "read_only"):
            return ("P1" if has_id else "P0"), True, (1 if has_id else 0)
        if m == "DELETE" or "/abort" in a["url"].lower():
            return "P3", False, 3
        return "P2", False, 2

    ranked = []
    for a in assets_info:
        prio, can_par, rnk = _classify(a)
        risk_reason = _is_high_risk_account_api(a)
        ranked.append((rnk, a, prio, can_par, risk_reason))
    ranked.sort(key=lambda x: x[0])
    return [
        {
            "asset_id": a["asset_id"],
            "priority": prio,
            "can_parallel": can_par,
            "high_risk": bool(risk_reason),
            "skip": bool(risk_reason) or (read_only_only and a["safety_tier"] != "read_only"),
            "reason": risk_reason or f"{prio} · {'可并发只读' if can_par else '顺序写/删操作'}（规则编排）",
        }
        for _, a, prio, can_par, risk_reason in ranked
    ]


def _empty_usage() -> dict[str, int]:
    return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}


def _extract_usage(usage: Any) -> dict[str, int]:
    if not isinstance(usage, dict):
        return _empty_usage()
    prompt = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    completion = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
    total = int(usage.get("total_tokens") or (prompt + completion) or 0)
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": total,
    }


def _merge_usage(acc: dict[str, int], delta: dict[str, int] | None) -> None:
    if not delta:
        return
    acc["prompt_tokens"] += int(delta.get("prompt_tokens") or 0)
    acc["completion_tokens"] += int(delta.get("completion_tokens") or 0)
    acc["total_tokens"] += int(delta.get("total_tokens") or 0)


async def _plan_chunk_via_llm(
    llm: Any,
    chunk: list[dict[str, Any]],
    read_only_only: bool,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """对单个分块（<=20个接口）调用 AI 分析优先级、是否可并发及依赖原因，严格 25s 超时保护。"""
    brief_list = [
        {
            "asset_id": a["asset_id"],
            "name": a["name"],
            "method": a["method"],
            "url": a["url"],
            "safety_tier": a["safety_tier"],
            "params_keys": list((a["config"].get("params") or {}).keys()),
            "has_path_id": bool(re.search(r"/\d+|/\{[^}]+\}", a["url"])),
            "description": (a["description"] or "")[:100],
        }
        for a in chunk
    ]
    prompt = (
        "你是一位资深接口自动化测试专家。请分析下面这批接口的优先级、依赖关系与是否可并发。\n"
        "优先级定义：\n"
        "- P0：无路径ID的独立只读查询/列表接口（最先并发执行，用于采集真实ID和枚举），can_parallel=true\n"
        "- P1：依赖实体ID的只读详情接口（在P0采集数据后并发执行），can_parallel=true\n"
        "- P2：创建/更新类写接口（在只读之后顺序执行；修改昵称、头像、偏好等不影响登录的编辑接口可放行），can_parallel=false\n"
        "- P3：中止/删除类清理接口（最后顺序执行），can_parallel=false\n"
        "高危账号护栏（最高优先级）：若接口涉及注销账号、删除账号、解绑/换绑手机邮箱或第三方授权、修改/重置密码、冻结/禁用账号、退出登录等可能造成当前测试账号不可用或登录失效的操作，无论 read_only_only 为何值，必须强制设 high_risk=true 且 skip=true，并在 reason 中注明「高危拦截：...」；修改昵称、头像等不影响账号本身的功能可正常执行（high_risk=false）。\n"
        f"安全模式 read_only_only={str(read_only_only).lower()}："
        + ("若为 true，所有非 read_only 的写/删接口设 skip=true。" if read_only_only else "全量模式下除 high_risk=true 外均可执行。")
        + "\n\n接口列表：\n"
        + json.dumps(brief_list, ensure_ascii=False)
        + "\n\n严格返回 JSON 数组：[{\"asset_id\":\"...\",\"priority\":\"P0|P1|P2|P3\",\"can_parallel\":true,\"high_risk\":false,\"skip\":false,\"reason\":\"一句话理由\"}]"
    )
    try:
        llm_res = await asyncio.wait_for(
            llm.generate(
                messages=[
                    {"role": "system", "content": "只输出严格合法的 JSON 数组，不要多余解释。"},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.1,
                max_tokens=4096,
            ),
            timeout=60.0,
        )
        chunk_usage = _extract_usage(getattr(llm_res, "usage", None))
        plan = _extract_json_block(llm_res.content, expected_type=list)
        if isinstance(plan, list) and plan:
            chunk_by_id = {a["asset_id"]: a for a in chunk}
            valid_ids = set(chunk_by_id.keys())
            by_id = {str(item.get("asset_id")): item for item in plan if isinstance(item, dict) and str(item.get("asset_id")) in valid_ids}
            out: list[dict[str, Any]] = []
            for item in plan:
                aid = str(item.get("asset_id") or "")
                if aid in valid_ids:
                    orig_ep = chunk_by_id[aid]
                    prio = str(item.get("priority") or "P0").upper()
                    if prio not in ("P0", "P1", "P2", "P3"):
                        prio = "P0"
                    is_hr = bool(item.get("high_risk", False))
                    # 安全模式代码层硬兜底：read_only_only=True 时一律跳过非只读写/删接口
                    force_skip_ro = read_only_only and orig_ep.get("safety_tier") != "read_only"
                    out.append({
                        "asset_id": aid,
                        "priority": prio,
                        "can_parallel": bool(item.get("can_parallel", prio in ("P0", "P1"))),
                        "high_risk": is_hr,
                        "skip": is_hr or force_skip_ro or bool(item.get("skip", False)),
                        "reason": str(item.get("reason") or f"{prio} · AI 依赖编排"),
                    })
            if len(out) < len(chunk):
                missing = [a for a in chunk if a["asset_id"] not in by_id]
                out.extend(_deterministic_plan_chunk(missing, read_only_only))
            return out, chunk_usage
        return _deterministic_plan_chunk(chunk, read_only_only), chunk_usage
    except Exception:
        pass
    return _deterministic_plan_chunk(chunk, read_only_only), _empty_usage()


async def _plan_execution_order(
    llm: Any,
    assets_info: list[dict[str, Any]],
    read_only_only: bool,
    progress_cb: Any = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """自动分块（每块 20 个，最多 3 路并发）调用 AI 分析优先级与并发性，然后全局合并排序。"""
    chunks = [assets_info[i:i + PLAN_CHUNK_SIZE] for i in range(0, len(assets_info), PLAN_CHUNK_SIZE)]
    if progress_cb is not None:
        try:
            r = progress_cb({
                "phase": "planning",
                "completed": 0,
                "total": len(assets_info),
                "message": f"正在对 {len(assets_info)} 个接口分 {len(chunks)} 块进行 AI 优先级与并发分析...",
                "token_usage": _empty_usage(),
            })
            if asyncio.iscoroutine(r):
                await r
        except Exception:
            pass

    plan_sem = asyncio.Semaphore(3)

    async def _run_chunk(c: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, int]]:
        async with plan_sem:
            return await _plan_chunk_via_llm(llm, c, read_only_only)

    chunk_results = await asyncio.gather(*[_run_chunk(c) for c in chunks])
    merged: list[dict[str, Any]] = []
    planning_usage = _empty_usage()
    for cr, cu in chunk_results:
        merged.extend(cr)
        _merge_usage(planning_usage, cu)

    prio_order = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
    merged.sort(key=lambda x: (1 if x.get("skip") else 0, prio_order.get(x.get("priority", "P0"), 2)))
    return merged, planning_usage


async def _heal_failed_endpoint(
    llm: Any,
    ep: dict[str, Any],
    cfg: dict[str, Any],
    cur_pre_script_name: str | None,
    attempt: dict[str, Any],
    env_vars: dict[str, str],
    preset_scripts: list[dict[str, str]],
    data_pool: dict[str, Any],
) -> dict[str, Any] | None:
    """调用 AI 分析失败响应并给出自愈修复方案（预设脚本绑定 / 参数与路径替换）。"""
    resp_preview = attempt.get("response_body")
    if not isinstance(resp_preview, str):
        resp_preview = json.dumps(resp_preview, ensure_ascii=False) if resp_preview is not None else ""

    # 脱敏后传递给 AI 的环境变量上下文（仅脱敏密码/密钥/Token，保留 app_key / client_id 等非密标识供 AI 语义匹配）
    _SECRET_KEYS = ("pwd", "password", "secret", "token", "private")
    env_context_safe = {
        k: (str(v)[:60] if not any(sk in k.lower() for sk in _SECRET_KEYS) else "<已配置>")
        for k, v in env_vars.items()
    }
    compact_cfg = {
        "method": cfg.get("method"),
        "url": cfg.get("url"),
        "headers": cfg.get("headers") or {},
        "params": cfg.get("params") or {},
        "body": cfg.get("body"),
        "pre_script": cur_pre_script_name,
    }
    preset_brief = [{"name": s["name"], "summary": s["summary"][:60]} for s in preset_scripts]

    prompt = (
        "接口自动调试自愈专家：根据报错响应、环境变量与真实数据池，一步到位给出增量修复补丁。\n"
        f"接口：{ep['name']} | 说明：{(ep.get('description') or '无')[:120]}\n"
        f"请求：{json.dumps(compact_cfg, ensure_ascii=False)}\n"
        f"响应：HTTP={attempt.get('http_status')}, $.code={attempt.get('biz_code')}, err={attempt.get('error')}, body={resp_preview[:800]}\n"
        f"环境变量：{json.dumps(env_context_safe, ensure_ascii=False)}\n"
        f"预设脚本：{json.dumps(preset_brief, ensure_ascii=False)}\n"
        f"数据池：{json.dumps(data_pool, ensure_ascii=False)}\n\n"
        "规则：\n"
        "1. 签名失败(611/612)填 bind_preset_script_name，并一并清理 demo-xxx 占位参数。\n"
        "2. 能匹配环境变量的字段优先填 {{变量名}}；路径/入参占位符(如 10001)优先用数据池真实值替换。\n"
        "3. 参数错(400/601/603)一次性删掉所有非必填占位字段（在 patch 中将要删除的键设为 null）。\n"
        "4. 依赖外部验证码/第三方凭证或无法修复时设 should_stop=true。\n"
        "5. 只输出**增量补丁**（未改动的字段填 null，不要重复输出未改动 Header/Body），diagnosis 限 30 字内。\n\n"
        "只返回单个严格 JSON 对象：\n"
        '{"diagnosis":"简短原因","bind_preset_script_name":null,"updated_url":null,'
        '"patch_headers":null,"patch_params":null,"patch_body":null,"should_stop":false}'
    )
    try:
        res = await asyncio.wait_for(
            llm.generate(
                messages=[
                    {"role": "system", "content": "只输出极简严格 JSON 对象，禁止长篇推理或输出额外文字。"},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.1,
                max_tokens=6144,
            ),
            timeout=65.0,
        )
        usage = _extract_usage(getattr(res, "usage", None))
        parsed = _extract_json_block(res.content, expected_type=dict)
        if isinstance(parsed, dict) and any(
            k in parsed
            for k in (
                "diagnosis", "should_stop", "bind_preset_script_name", "updated_url",
                "patch_headers", "patch_params", "patch_body",
                "updated_headers", "updated_params", "updated_body",
            )
        ):
            parsed["_token_usage"] = usage
            return parsed
        return {"diagnosis": "AI 输出不完整或被截断，未解析出有效修复方案", "should_stop": True, "_token_usage": usage}
    except asyncio.TimeoutError:
        return {"diagnosis": "AI 诊断请求超时（>65s），未返回修复建议", "should_stop": True, "_token_usage": _empty_usage()}
    except Exception as exc:
        return {"diagnosis": f"AI 诊断调用异常: {exc}", "should_stop": True, "_token_usage": _empty_usage()}


async def run_ai_auto_test(
    db: AsyncSession,
    asset_ids: list[uuid.UUID],
    environment_id: uuid.UUID,
    refresh_token: bool = True,
    read_only_only: bool = True,
    max_heal_rounds: int = 3,
    model_id: str | None = None,
    user: Any = None,
    progress_cb: Any = None,
    project_id: uuid.UUID | None = None,
    batch_size: int = 15,
) -> dict[str, Any]:
    """执行 AI 编排 + 读接口自举 + 异常自愈闭环测试（不直接落库，返回报告供人工复核）。"""
    t_start = time.perf_counter()

    env = await db.get(Environment, environment_id)
    if not env or env.is_deleted:
        raise ValueError("所选目标环境不存在")

    env_id_uuid = env.id
    env_id_str = str(env.id)
    env_name_str = env.name
    env_space = env.space
    env_owner_id = env.owner_id
    env_has_auth_config = bool(env.auth_config)
    user_id = user.id if user is not None else None

    token_lock = asyncio.Lock()
    last_token_refresh_ts = 0.0

    async def _do_refresh_token(force: bool = False) -> tuple[bool, str | None]:
        nonlocal last_token_refresh_ts
        if not env_has_auth_config or user_id is None:
            return False, "当前环境未配置自动登录 auth_config"
        from app.api.v1.environments import generate_token
        from app.core.database import async_session_factory
        from app.models.user import User

        async with token_lock:
            now_mono = time.monotonic()
            # 60 秒冷却防抖：同一批次中刚刷新过有效 Token 时不再重复调用登录接口
            if not force and last_token_refresh_ts > 0 and (now_mono - last_token_refresh_ts) < 60.0:
                return True, None
            try:
                async with async_session_factory() as tok_db:
                    tok_user = await tok_db.get(User, user_id)
                    if tok_user is None:
                        return False, "当前用户不存在，无法刷新 Token"
                    tok_res = await generate_token(env_id=env_id_uuid, payload=None, db=tok_db, user=tok_user)
                    tok_db.expire_all()
                    refreshed_env = await tok_db.get(Environment, environment_id)
                    if refreshed_env:
                        _, fresh_vars, _ = await resolve_env_context(
                            tok_db, refreshed_env, refreshed_env.space, refreshed_env.owner_id
                        )
                        env_vars.update(fresh_vars)
                t_var = tok_res.get("variable") if isinstance(tok_res, dict) else getattr(tok_res, "variable", None)
                t_val = tok_res.get("value") if isinstance(tok_res, dict) else getattr(tok_res, "value", None)
                if t_var and t_val:
                    t_var_str = str(t_var)
                    t_val_str = str(t_val)
                    env_vars[t_var_str] = t_val_str
                    if t_var_str == "auth_token":
                        env_vars["token"] = t_val_str
                    elif t_var_str == "token":
                        env_vars["auth_token"] = t_val_str
                last_token_refresh_ts = time.monotonic()
                return True, None
            except Exception as exc:
                return False, str(getattr(exc, "detail", None) or exc)

    # 按需自动刷新目标环境 Token
    _, env_vars, _ = await resolve_env_context(db, env, env_space, env_owner_id)
    if refresh_token and env_has_auth_config and user_id is not None:
        ok, err_msg = await _do_refresh_token()
        if not ok and progress_cb is not None:
            try:
                await progress_cb({"phase": "init", "completed": 0, "total": 0, "message": f"自动刷新 Token 失败: {err_msg}"})
            except Exception:
                pass
    env_var_keys = sorted(env_vars.keys())

    # 加载可用前置预设脚本
    preset_rows = (
        await db.execute(
            select(ApiPresetScript).where(
                ApiPresetScript.space == env.space,
                ApiPresetScript.script_type == "pre",
                ApiPresetScript.is_deleted == False,  # noqa: E712
            )
        )
    ).scalars().all()
    preset_scripts = [
        {
            "id": str(s.id),
            "name": s.name,
            "content": s.content or "",
            "summary": (s.description or s.content or "")[:120],
        }
        for s in preset_rows
    ]
    preset_by_name = {s["name"]: s for s in preset_scripts}

    # 加载待测接口资产与绑定信息（支持传 asset_ids 或传 project_id 一键测试整个项目，单次上限 300 个）
    stmt = (
        select(ApiAsset, ApiAssetSyncBinding)
        .outerjoin(ApiAssetSyncBinding, ApiAssetSyncBinding.asset_id == ApiAsset.id)
        .where(ApiAsset.is_deleted == False)  # noqa: E712
    )
    if asset_ids:
        stmt = stmt.where(ApiAsset.id.in_(asset_ids[:MAX_AI_TEST_ENDPOINTS]))
    elif project_id is not None:
        stmt = stmt.where(ApiAsset.project_id == project_id).order_by(ApiAsset.sort_key.asc().nulls_last(), ApiAsset.created_at.asc()).limit(MAX_AI_TEST_ENDPOINTS)
    else:
        raise ValueError("请指定要测试的接口或项目")

    asset_rows = (await db.execute(stmt)).all()
    if not asset_rows:
        raise ValueError("未找到待测试的接口资产")

    assets_info: list[dict[str, Any]] = []
    orm_asset_map: dict[str, tuple[ApiAsset, ApiAssetSyncBinding | None]] = {}
    for asset, binding in asset_rows:
        cfg = copy.deepcopy(asset.config or {})
        aid = str(asset.id)
        orm_asset_map[aid] = (asset, binding)
        assets_info.append({
            "asset_id": aid,
            "name": asset.name,
            "method": str(cfg.get("method") or "GET").upper(),
            "url": str(cfg.get("url") or ""),
            "description": asset.description or "",
            "safety_tier": (binding.safety_tier if binding else None)
            or ("read_only" if str(cfg.get("method") or "GET").upper() in ("GET", "HEAD", "OPTIONS") else "isolated_only"),
            "config": cfg,
        })
    asset_map = {a["asset_id"]: a for a in assets_info}

    llm, model_cfg = await TestCaseGenerator()._get_llm(model_id=model_id)
    execution_plan, planning_token_usage = await _plan_execution_order(llm, assets_info, read_only_only=read_only_only, progress_cb=progress_cb)
    healing_token_usage = _empty_usage()
    total_token_usage = dict(planning_token_usage)

    async def _notify(phase: str, completed: int, total: int, msg: str) -> None:
        if progress_cb is not None:
            try:
                res = progress_cb({
                    "phase": phase,
                    "completed": completed,
                    "total": total,
                    "message": msg,
                    "token_usage": dict(total_token_usage),
                })
                if asyncio.iscoroutine(res):
                    await res
            except Exception:
                pass

    total_eps = len(execution_plan)
    plan_tok_hint = f" · 编排消耗 {planning_token_usage['total_tokens']} tokens" if planning_token_usage["total_tokens"] else ""
    await _notify("planning", 0, total_eps, f"AI 依赖编排完成（共 {total_eps} 个接口{plan_tok_hint}），准备按波次并发执行")

    data_pool: dict[str, Any] = {}
    resource_pools: dict[str, dict[str, Any]] = {}
    sign_preset = next((s for s in preset_scripts if "签名" in s["name"]), None)
    sem = asyncio.Semaphore(6)
    llm_sem = asyncio.Semaphore(3)
    completed_cnt = 0

    async def _run_one_endpoint(idx: int, step: dict[str, Any], ep: dict[str, Any]) -> dict[str, Any]:
        nonlocal completed_cnt
        cur_cfg = copy.deepcopy(ep["config"])
        cur_pre_script = cur_cfg.get("pre_script")
        cur_pre_name: str | None = None

        # 提速优化 1：若接口含 X-Sign/X-Timestamp 签名头且未绑定前置脚本，第1轮前自动预绑签名脚本，省掉一次 612 失败 + AI 往返
        if not cur_pre_script and sign_preset is not None:
            hdrs = cur_cfg.get("headers") or {}
            has_sign_hdr = any(
                str(k).lower() in ("x-sign", "x-timestamp", "x-nonce") or "{{xsign}}" in str(v)
                for k, v in hdrs.items()
            )
            if has_sign_hdr:
                cur_pre_script = sign_preset["content"]
                cur_pre_name = sign_preset["name"]
                cur_cfg["pre_script"] = cur_pre_script

        # 提速优化 2：第 1 轮前零 Token 环境变量自动绑定（将 10001 / demo-* 等占位值替换为 {{env_key}}）
        pre_env_bindings = _auto_bind_env_vars(cur_cfg, env_vars)

        rounds_log: list[dict[str, Any]] = []
        ep_tokens = _empty_usage()
        ep_passed = False
        last_attempt: dict[str, Any] = {}
        res_group = _extract_resource_group(ep["url"])
        pool_snapshot = _compact_data_pool(data_pool, resource_pools.get(res_group))
        refreshed_on_401 = False

        async with sem:
            for r_no in range(1, max_heal_rounds + 1):
                attempt = await _execute_single_attempt(cur_cfg, cur_pre_script, env_vars)
                last_attempt = attempt
                round_entry: dict[str, Any] = {
                    "round": r_no,
                    "passed": attempt["passed"],
                    "http_status": attempt["http_status"],
                    "biz_code": attempt["biz_code"],
                    "biz_message": attempt["biz_message"],
                    "elapsed_ms": attempt["elapsed_ms"],
                    "error": attempt["error"],
                    "ai_diagnosis": (
                        f"执行前已自动绑定环境变量：{', '.join(pre_env_bindings[:4])}"
                        if r_no == 1 and pre_env_bindings and attempt["passed"]
                        else None
                    ),
                    "ai_actions": (list(pre_env_bindings) if r_no == 1 and pre_env_bindings and attempt["passed"] else []),
                }

                if attempt["passed"]:
                    ep_passed = True
                    rounds_log.append(round_entry)
                    break

                if r_no >= max_heal_rounds:
                    rounds_log.append(round_entry)
                    break

                # 内置 401 登录态自愈：结合 60s 冷却防抖刷新 Token 并补齐 Authorization 头
                if (attempt["http_status"] == 401 or str(attempt["biz_code"]) == "401") and not refreshed_on_401:
                    refreshed_on_401 = True
                    hdrs = dict(cur_cfg.get("headers") or {})
                    had_auth = next((v for k, v in hdrs.items() if str(k).lower() == "authorization"), None)
                    token_var = "auth_token" if "auth_token" in env_vars else "token"
                    expected_auth = f"Bearer {{{{{token_var}}}}}"
                    already_fresh = last_token_refresh_ts > 0 and (time.monotonic() - last_token_refresh_ts) < 60.0
                    if had_auth == expected_auth and already_fresh:
                        round_entry["ai_diagnosis"] = "已携带最新环境 Token 仍返回 401（可能需独立端/内部鉴权或特殊凭证，快速熔断）"
                        rounds_log.append(round_entry)
                        break
                    ok_tok, tok_err = await _do_refresh_token(force=not already_fresh)
                    hdrs["Authorization"] = expected_auth
                    cur_cfg["headers"] = hdrs
                    actions_401 = []
                    if ok_tok:
                        actions_401.append("复用/刷新环境登录 Token")
                    if had_auth != expected_auth:
                        actions_401.append(f"补齐请求头 Authorization: {expected_auth}")
                    if actions_401:
                        round_entry["ai_diagnosis"] = "检测到 401 登录过期或未携带有效 Token，已自动刷新登录态并重试"
                        round_entry["ai_actions"] = actions_401
                        rounds_log.append(round_entry)
                        continue
                    elif tok_err:
                        round_entry["ai_diagnosis"] = f"检测到 401，但自动刷新 Token 失败：{tok_err}"
                        rounds_log.append(round_entry)
                        break

                # 不可自愈前置业务错误快速熔断（0 Token，避免 25s 无效 LLM 等待）
                non_heal_reason = _is_non_healable_error(attempt, cfg=cur_cfg)
                if non_heal_reason:
                    round_entry["ai_diagnosis"] = non_heal_reason
                    rounds_log.append(round_entry)
                    break

                async with llm_sem:
                    heal = await _heal_failed_endpoint(
                        llm=llm,
                        ep=ep,
                        cfg=cur_cfg,
                        cur_pre_script_name=cur_pre_name,
                        attempt=attempt,
                        env_vars=env_vars,
                        preset_scripts=preset_scripts,
                        data_pool=pool_snapshot,
                    )
                if not heal:
                    rounds_log.append(round_entry)
                    break

                rd_usage = heal.pop("_token_usage", None) or _empty_usage()
                _merge_usage(ep_tokens, rd_usage)
                _merge_usage(healing_token_usage, rd_usage)
                _merge_usage(total_token_usage, rd_usage)
                if rd_usage["total_tokens"] > 0:
                    round_entry["token_usage"] = rd_usage

                round_entry["ai_diagnosis"] = heal.get("diagnosis")
                actions: list[str] = []

                if heal.get("bind_preset_script_name"):
                    sname = str(heal["bind_preset_script_name"])
                    if sname in preset_by_name:
                        cur_pre_script = preset_by_name[sname]["content"]
                        cur_pre_name = sname
                        cur_cfg["pre_script"] = cur_pre_script
                        actions.append(f"绑定预设脚本: {sname}")

                if isinstance(heal.get("updated_url"), str) and heal["updated_url"].strip():
                    cur_cfg["url"] = heal["updated_url"].strip()
                    actions.append(f"修正 URL: {cur_cfg['url']}")

                if isinstance(heal.get("patch_headers"), dict) and heal["patch_headers"]:
                    merged_h = dict(cur_cfg.get("headers") or {})
                    for hk, hv in heal["patch_headers"].items():
                        if hv is None:
                            merged_h.pop(hk, None)
                        else:
                            merged_h[hk] = hv
                    cur_cfg["headers"] = merged_h
                    actions.append(f"增量更新请求头: {list(heal['patch_headers'].keys())}")
                elif isinstance(heal.get("updated_headers"), dict):
                    cur_cfg["headers"] = heal["updated_headers"]
                    actions.append("更新请求头")

                if isinstance(heal.get("patch_params"), dict) and heal["patch_params"]:
                    merged_p = dict(cur_cfg.get("params") or {})
                    for pk, pv in heal["patch_params"].items():
                        if pv is None:
                            merged_p.pop(pk, None)
                        else:
                            merged_p[pk] = pv
                    cur_cfg["params"] = merged_p
                    actions.append(f"增量修正 Query: {list(heal['patch_params'].keys())}")
                elif isinstance(heal.get("updated_params"), dict):
                    cur_cfg["params"] = heal["updated_params"]
                    actions.append(f"修正 Query 参数: {list(cur_cfg['params'].keys())}")

                if isinstance(heal.get("patch_body"), dict) and heal["patch_body"]:
                    cur_body = cur_cfg.get("body")
                    body_was_str = isinstance(cur_body, str)
                    try:
                        body_dict = json.loads(cur_body) if body_was_str and cur_body.strip() else (dict(cur_body) if isinstance(cur_body, dict) else {})
                    except Exception:
                        body_dict = {}
                    for bk, bv in heal["patch_body"].items():
                        if bv is None:
                            body_dict.pop(bk, None)
                        else:
                            body_dict[bk] = bv
                    cur_cfg["body"] = json.dumps(body_dict, ensure_ascii=False, indent=2) if body_was_str else body_dict
                    actions.append(f"增量修正请求体: {list(heal['patch_body'].keys())}")
                elif heal.get("updated_body") is not None:
                    ub = heal["updated_body"]
                    cur_cfg["body"] = json.dumps(ub, ensure_ascii=False, indent=2) if isinstance(ub, (dict, list)) else ub
                    actions.append("修正请求体")

                round_entry["ai_actions"] = actions
                rounds_log.append(round_entry)

                if heal.get("should_stop") or not actions:
                    break

        completed_cnt += 1
        st_label = "通过" if ep_passed else "失败"
        tok_suffix = f" · Token {ep_tokens['total_tokens']}" if ep_tokens["total_tokens"] else ""
        await _notify("running", completed_cnt, total_eps, f"[{completed_cnt}/{total_eps}] {ep['method']} {ep['name']} -> {st_label}{tok_suffix}")

        return {
            "idx": idx,
            "step": step,
            "ep": ep,
            "cur_cfg": cur_cfg,
            "cur_pre_name": cur_pre_name,
            "rounds_log": rounds_log,
            "ep_passed": ep_passed,
            "last_attempt": last_attempt,
            "token_usage": ep_tokens,
        }

    # 按依赖波次分组：Skipped / Wave 1(无参只读并发) / Wave 2(依赖ID只读并发) / Wave 3(写删串行)
    skipped_outcomes: list[dict[str, Any]] = []
    wave1_tasks: list[tuple[int, dict[str, Any], dict[str, Any]]] = []
    wave2_tasks: list[tuple[int, dict[str, Any], dict[str, Any]]] = []
    wave3_tasks: list[tuple[int, dict[str, Any], dict[str, Any]]] = []

    for idx, step in enumerate(execution_plan, start=1):
        ep = asset_map.get(step["asset_id"])
        if not ep:
            continue
        # 硬性高危护栏：即使 AI 未拦截或用户勾选了全量模式，命中高危账号操作一律禁止执行
        hard_risk_reason = _is_high_risk_account_api(ep)
        if hard_risk_reason or step.get("high_risk"):
            completed_cnt += 1
            risk_step = dict(step)
            risk_step["high_risk"] = True
            risk_step["skip"] = True
            risk_step["reason"] = hard_risk_reason or step.get("reason") or "高危拦截：可能影响测试账号可用性"
            skipped_outcomes.append({"idx": idx, "step": risk_step, "ep": ep, "skipped": True, "high_risk": True})
            continue
        if step.get("skip"):
            completed_cnt += 1
            skipped_outcomes.append({"idx": idx, "step": step, "ep": ep, "skipped": True, "high_risk": False})
            continue
        prio = str(step.get("priority") or "").upper()
        can_par = step.get("can_parallel")
        if prio == "P0" or (prio == "" and ep["safety_tier"] == "read_only" and not re.search(r"/\d+|/\{[^}]+\}", ep["url"])):
            wave1_tasks.append((idx, step, ep))
        elif prio == "P1" or (can_par is True) or ep["safety_tier"] == "read_only":
            wave2_tasks.append((idx, step, ep))
        else:
            wave3_tasks.append((idx, step, ep))

    all_outcomes: list[dict[str, Any]] = list(skipped_outcomes)

    async def _run_queued_batches(
        tasks: list[tuple[int, dict[str, Any], dict[str, Any]]],
        wave_key: str,
        wave_label: str,
    ) -> None:
        if not tasks:
            return
        batches = [tasks[i:i + batch_size] for i in range(0, len(tasks), batch_size)]
        for b_idx, batch in enumerate(batches, start=1):
            await _notify(
                wave_key,
                completed_cnt,
                total_eps,
                f"{wave_label} · 排队执行第 {b_idx}/{len(batches)} 批（本批 {len(batch)} 个接口）...",
            )
            b_res = await asyncio.gather(*[_run_one_endpoint(i, s, e) for i, s, e in batch])
            for out in b_res:
                if out["ep_passed"]:
                    _harvest_data_pool(
                        out["last_attempt"].get("response_body"),
                        data_pool,
                        resource_pools=resource_pools,
                        url=out["ep"]["url"],
                    )
            all_outcomes.extend(b_res)

    await _run_queued_batches(wave1_tasks, "wave1", "P0 独立只读波次")
    await _run_queued_batches(wave2_tasks, "wave2", "P1 依赖详情波次")

    if wave3_tasks:
        # 按业务资源分组：同资源组内串行（保持增→改→删依赖顺序），不同独立资源组之间并发提速
        grouped_w3: dict[str, list[tuple[int, dict[str, Any], dict[str, Any]]]] = {}
        for item in wave3_tasks:
            g_key = _extract_resource_group(item[2]["url"])
            grouped_w3.setdefault(g_key, []).append(item)

        await _notify(
            "wave3",
            completed_cnt,
            total_eps,
            f"Wave 3 按 {len(grouped_w3)} 个资源组并发执行 {len(wave3_tasks)} 个写/删接口（同组内严格串行）...",
        )
        wave3_group_sem = asyncio.Semaphore(4)

        async def _run_w3_group(g_items: list[tuple[int, dict[str, Any], dict[str, Any]]]) -> list[dict[str, Any]]:
            g_outs: list[dict[str, Any]] = []
            async with wave3_group_sem:
                for i, s, e in g_items:
                    out = await _run_one_endpoint(i, s, e)
                    if out["ep_passed"]:
                        _harvest_data_pool(
                            out["last_attempt"].get("response_body"),
                            data_pool,
                            resource_pools=resource_pools,
                            url=out["ep"]["url"],
                        )
                    g_outs.append(out)
            return g_outs

        w3_results = await asyncio.gather(*[_run_w3_group(items) for items in grouped_w3.values()])
        for g_outs in w3_results:
            all_outcomes.extend(g_outs)

    all_outcomes.sort(key=lambda o: o["idx"])

    results: list[dict[str, Any]] = []
    passed_direct = 0
    passed_healed = 0
    failed_count = 0
    skipped_count = 0

    for out in all_outcomes:
        idx = out["idx"]
        step = out["step"]
        ep = out["ep"]
        if out.get("skipped"):
            is_hr = bool(out.get("high_risk") or step.get("high_risk"))
            skipped_count += 1
            results.append({
                "asset_id": ep["asset_id"],
                "name": ep["name"],
                "method": ep["method"],
                "url": ep["url"],
                "safety_tier": ep["safety_tier"],
                "order_index": idx,
                "order_reason": step.get("reason", ""),
                "status": "high_risk_blocked" if is_hr else "skipped",
                "high_risk": is_hr,
                "original_config": ep["config"],
                "final_config": ep["config"],
                "bound_pre_script_name": None,
                "rounds": [],
                "final_response_preview": None,
                "token_usage": _empty_usage(),
            })
            continue

        ep_passed = out["ep_passed"]
        rounds_log = out["rounds_log"]
        cur_cfg = out["cur_cfg"]
        cur_pre_name = out["cur_pre_name"]
        last_attempt = out["last_attempt"]

        if ep_passed:
            if len(rounds_log) == 1 and cur_cfg == ep["config"]:
                status_str = "passed_direct"
                passed_direct += 1
            else:
                status_str = "passed_healed"
                passed_healed += 1
        else:
            status_str = "failed"
            failed_count += 1

        resp_preview = last_attempt.get("response_body")
        if isinstance(resp_preview, (dict, list)):
            resp_preview = json.dumps(resp_preview, ensure_ascii=False)[:800]
        elif isinstance(resp_preview, str):
            resp_preview = resp_preview[:800]

        # 回写调试状态、调试历史记录，并在自愈通过时自动回写配置 + 记录修订（保留 pre_revision_id 供随时回滚）
        now_utc = datetime.now(timezone.utc)
        orm_asset, orm_binding = orm_asset_map[ep["asset_id"]]
        orm_asset.debug_status = "success" if ep_passed else "failed"
        orm_asset.last_debug_at = now_utc
        orm_asset.debug_error = None if ep_passed else last_attempt.get("error")
        if user_id is not None:
            orm_asset.updated_by_id = user_id

        if last_attempt.get("debug_snapshot"):
            snap = copy.deepcopy(last_attempt["debug_snapshot"])
            # 把各轮 AI 诊断与修复过程追加进 Console 日志，方便调试对照
            ai_trace = [
                f"[AI Round {rd['round']}] HTTP={rd.get('http_status')} code={rd.get('biz_code')}"
                + (f" | 诊断: {rd['ai_diagnosis']}" if rd.get("ai_diagnosis") else "")
                + (f" | 动作: {', '.join(rd['ai_actions'])}" if rd.get("ai_actions") else "")
                for rd in rounds_log
            ]
            snap["scriptLogs"] = ai_trace + list(snap.get("scriptLogs") or [])
            err_for_list = orm_asset.debug_error
            if not err_for_list:
                err_for_list = "[AI]"
            elif not str(err_for_list).startswith("[AI]"):
                err_for_list = f"[AI] {err_for_list}"
            db.add(
                ApiAssetDebugResult(
                    asset_id=orm_asset.id,
                    status=orm_asset.debug_status,
                    error=err_for_list,
                    result=snap,
                )
            )

        pre_revision_id: str | None = None
        if ep_passed and cur_cfg != ep["config"]:
            latest_rev = (
                await db.execute(
                    select(ApiAssetRevision)
                    .where(ApiAssetRevision.asset_id == orm_asset.id)
                    .order_by(ApiAssetRevision.revision_no.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            if latest_rev is None:
                latest_rev = ApiAssetRevision(
                    asset_id=orm_asset.id,
                    sync_version_seq=orm_binding.synced_version_seq if orm_binding else None,
                    revision_no=1,
                    change_type="imported",
                    change_summary="AI 自动测试前原始配置基线",
                    field_diffs=[],
                    config_snapshot=copy.deepcopy(ep["config"]),
                    operator_id=user_id,
                )
                db.add(latest_rev)
                await db.flush()
            pre_revision_id = str(latest_rev.id)

            max_rev_no = (
                await db.execute(
                    select(sa_func.coalesce(sa_func.max(ApiAssetRevision.revision_no), 0)).where(
                        ApiAssetRevision.asset_id == orm_asset.id
                    )
                )
            ).scalar_one()
            orm_asset.config = copy.deepcopy(cur_cfg)
            db.add(
                ApiAssetRevision(
                    asset_id=orm_asset.id,
                    sync_version_seq=orm_binding.synced_version_seq if orm_binding else None,
                    revision_no=int(max_rev_no) + 1,
                    change_type="ai_healed",
                    change_summary="AI 自动测试自愈通过并回写配置"
                    + (f"（绑定脚本：{cur_pre_name}）" if cur_pre_name else ""),
                    field_diffs=[],
                    config_snapshot=copy.deepcopy(cur_cfg),
                    operator_id=user_id,
                )
            )

        results.append({
            "asset_id": ep["asset_id"],
            "name": ep["name"],
            "method": ep["method"],
            "url": cur_cfg.get("url") or ep["url"],
            "safety_tier": ep["safety_tier"],
            "order_index": idx,
            "order_reason": step.get("reason", ""),
            "status": status_str,
            "pre_revision_id": pre_revision_id,
            "original_config": ep["config"],
            "final_config": cur_cfg,
            "bound_pre_script_name": cur_pre_name,
            "rounds": rounds_log,
            "final_response_preview": resp_preview,
            "token_usage": out.get("token_usage") or _empty_usage(),
        })

    await db.commit()

    return {
        "environment_id": env_id_str,
        "environment_name": env_name_str,
        "ai_model": (model_cfg or {}).get("name") or "default",
        "total": len(results),
        "passed_direct": passed_direct,
        "passed_healed": passed_healed,
        "failed": failed_count,
        "skipped": skipped_count,
        "duration_ms": int((time.perf_counter() - t_start) * 1000),
        "token_usage": total_token_usage,
        "planning_token_usage": planning_token_usage,
        "healing_token_usage": healing_token_usage,
        "harvested_data_pool": data_pool,
        "results": results,
    }
