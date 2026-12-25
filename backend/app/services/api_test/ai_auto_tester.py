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

from sqlalchemy import func as sa_func, or_, select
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
    "demo", "string", "test", "null", "none", "13800000000", "sample",
}

# 仅保留跨命名风格的通用词根同义词（零具体业务硬编码，适用于任意微服务）
_GENERIC_STEM_SYNONYMS: dict[str, tuple[str, ...]] = {
    "uid": ("uid", "userid", "accountid"),
    "userid": ("userid", "uid", "accountid"),
    "accountid": ("accountid", "uid", "userid"),
    "xregion": ("xregion", "region", "regioncode", "country", "countrycode"),
    "region": ("region", "xregion", "regioncode", "countrycode"),
    "regioncode": ("regioncode", "xregion", "region", "countrycode"),
    "country": ("country", "xregion", "countrycode"),
    "countrycode": ("countrycode", "xregion", "regioncode"),
    "xlanguage": ("xlanguage", "lang", "language", "locale"),
    "lang": ("lang", "xlanguage", "language", "locale"),
    "language": ("language", "xlanguage", "lang", "locale"),
    "email": ("email", "account", "useremail"),
    "phone": ("phone", "mobile", "phonenumber"),
    "mobile": ("mobile", "phone", "phonenumber"),
}

_URL_SKIP_SEGMENTS = {
    "api", "v1", "v2", "v3", "v4", "mkweb", "internal", "admin", "openapi", "sdk",
    "app", "web", "h5", "client", "public", "private", "common", "open",
}
_URL_ACTION_SEGMENTS = {
    "list", "page", "detail", "info", "check", "verify", "send", "create", "add",
    "update", "edit", "delete", "remove", "bind", "unbind", "init", "confirm",
    "cancel", "query", "search", "status", "preview", "prepare", "apply", "submit",
    "start", "stop", "begin", "abort", "count", "stats", "summary", "export", "import",
}
_GENERIC_SHORT_PARAM_NAMES = {
    "id", "uid", "type", "code", "no", "key", "scene", "mode", "kind", "category", "status", "bizid", "businessid",
}


def find_matching_env_key(var_key: str, existing_keys: Any) -> str | None:
    """统一环境变量键匹配规则（精确键 -> 归一化键 -> 通用词根同义词），确保 precheck/diff/apply 完全一致。"""
    key_list = list(existing_keys or [])
    if var_key in key_list:
        return var_key
    norm_map: dict[str, str] = {}
    for ek in key_list:
        nk = _norm_key(ek)
        if nk and nk not in norm_map:
            norm_map[nk] = ek
    target_nk = _norm_key(var_key)
    if not target_nk:
        return None
    if target_nk in norm_map:
        return norm_map[target_nk]
    for syn in _GENERIC_STEM_SYNONYMS.get(target_nk, ()):
        if syn in norm_map:
            return norm_map[syn]
    return None


def _norm_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name or "").lower())


def _to_snake_case(name: str) -> str:
    s = str(name or "").strip()
    if not s:
        return ""
    s = re.sub(r"[\s\-]+", "_", s)
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", s)
    return re.sub(r"_+", "_", s).strip("_").lower()


def _singularize_segment(seg: str) -> str:
    s = seg.lower().strip()
    if s == "children":
        return "child"
    if len(s) > 4 and s.endswith("ies"):
        return s[:-3] + "y"
    if len(s) > 3 and s.endswith("s") and not s.endswith(("ss", "us", "is", "sts", "sms", "oss")):
        return s[:-1]
    return s


def _extract_url_resource_noun(url: str, before_index: int | None = None) -> str:
    """从任意微服务 URL 动态提取业务资源名词（例如 /pay/products/{id} -> product，/storage/sts -> sts）。"""
    path = re.sub(r"^https?://[^/]+", "", str(url or ""))
    path = re.sub(r"^\{\{[^}]+\}\}", "", path).split("?", 1)[0]
    raw_segs = [s for s in path.strip("/").split("/") if s]
    if before_index is not None and 0 <= before_index <= len(raw_segs):
        raw_segs = raw_segs[:before_index]
    candidates: list[str] = []
    for seg in raw_segs:
        sl = seg.lower()
        if sl in _URL_SKIP_SEGMENTS or sl in _URL_ACTION_SEGMENTS:
            continue
        if seg.startswith("{") or "{{" in seg:
            continue
        if re.fullmatch(r"\d+|demo-[^/]+|mock-[^/]+|[0-9a-f]{8}-[0-9a-f\-]{27}", sl):
            continue
        candidates.append(_singularize_segment(re.sub(r"[^a-z0-9]+", "_", sl).strip("_")))
    return candidates[-1] if candidates else ""


def _synthesize_contextual_var_candidates(url: str, field_name: str, seg_index: int | None = None) -> list[str]:
    """
    动态合成参数的候选标准变量名（零业务写死）：
    - 若参数本身语义明确（如 client_id、redirect_uri、businessProductId、X-Tenant-Id），直接使用原参数名与归一化形式；
    - 若参数是泛化短词（如 type / scene / id / code），自动结合 URL 资源名词合成 <resource>_<param>（如 agreement_type、sts_scene、product_id）。
    """
    raw = str(field_name or "").strip()
    if not raw:
        return []
    nk = _norm_key(raw)
    snake = _to_snake_case(raw)
    res_noun = _extract_url_resource_noun(url, before_index=seg_index)
    cands: list[str] = []

    if nk in _GENERIC_SHORT_PARAM_NAMES and res_noun:
        res_clean = res_noun.replace("-", "_")
        if not snake.startswith(res_clean):
            cands.append(f"{res_clean}_{snake}")
            if nk in ("id", "accountid", "userid"):
                cands.append(f"{res_clean}_uid")
                cands.append(f"{res_clean}_id")

    # Header 保持原大小写风格（如 X-Region / X-Tenant-Id），其余保留原名与 snake_case 候选
    if raw.lower().startswith("x-"):
        cands.append(raw)
    else:
        cands.append(raw)
        if snake and snake != raw:
            cands.append(snake)

    # 通用后缀等价（如 *Uri <-> *Url, *AccountId <-> *Uid / *Id）
    if snake.endswith("_uri"):
        cands.append(snake[:-4] + "_url")
    elif snake.endswith("_url"):
        cands.append(snake[:-4] + "_uri")
    if snake.endswith("_account_id"):
        base = snake[:-11]
        cands.extend([f"{base}_uid", f"{base}_id"])

    dedup: list[str] = []
    for c in cands:
        if c and c not in dedup:
            dedup.append(c)
    return dedup


def _is_placeholder_value(val: Any, sample_val: Any = None) -> bool:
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
    if sl.startswith(("demo-", "demo_", "example-", "example_", "mock-", "mock_")):
        return True
    if "example.com" in sl or "@example." in sl:
        return True
    if sample_val is not None:
        ss = str(sample_val).strip()
        if ss and "{{" not in ss and s == ss:
            if sl.isdigit() and len(sl) >= 4:
                return True
            if any(tag in sl for tag in ("demo", "mock", "sample", "example", "示例", "test")):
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


def _auto_bind_env_vars(cfg: dict[str, Any], env_vars: dict[str, str], binding: Any = None) -> list[str]:
    """第 1 轮前零 Token 环境变量自动绑定：将 Path/Header/Query/Body 占位值按归一化名称与上下文别名替换为 {{env_key}}。"""
    if not env_vars or not isinstance(cfg, dict):
        return []
    norm_to_env: dict[str, str] = {}
    for k, v in env_vars.items():
        if v is None or str(v).strip() == "":
            continue
        nk = _norm_key(k)
        if nk and nk not in norm_to_env:
            norm_to_env[nk] = k

    if not norm_to_env:
        return []

    url_str = str(cfg.get("url") or "")
    sample_snap = (getattr(binding, "base_sample_snapshot", None) or {}) if binding is not None else {}
    schema_snap = (getattr(binding, "base_schema_snapshot", None) or {}) if binding is not None else {}
    sample_headers = sample_snap.get("headers") if isinstance(sample_snap.get("headers"), dict) else {}
    sample_params = sample_snap.get("params") if isinstance(sample_snap.get("params"), dict) else {}
    sample_body_flat = sample_snap.get("body_flat") if isinstance(sample_snap.get("body_flat"), dict) else {}

    def _find_env_key(field_name: str, seg_index: int | None = None) -> str | None:
        nk = _norm_key(field_name)
        if not nk:
            return None
        # 1. 动态合成的资源上下文候选（例如 <resource>_<field>，零业务硬编码）
        for cand in _synthesize_contextual_var_candidates(url_str, field_name, seg_index=seg_index):
            cnk = _norm_key(cand)
            if cnk in norm_to_env:
                return norm_to_env[cnk]
        # 2. 原字段归一化直接匹配（兼容 camelCase 与 snake_case）
        if nk in norm_to_env:
            return norm_to_env[nk]
        # 3. 通用词根同义词（如 region <-> X-Region, lang <-> X-Language, uid <-> userId）
        for syn in _GENERIC_STEM_SYNONYMS.get(nk, ()):
            if syn in norm_to_env:
                return norm_to_env[syn]
        return None

    actions: list[str] = []

    # 0. URL Path 占位符绑定（优先用 OpenAPI path 模板对齐；无模板时基于前序资源名词动态合成匹配）
    if url_str:
        tpl_path = str(schema_snap.get("path") or "")
        if not tpl_path and binding is not None:
            op_key = str(getattr(binding, "operation_key", "") or "")
            if " " in op_key:
                tpl_path = op_key.split(" ", 1)[1].strip()
        prefix_m = re.match(r"^(\{\{[^}]+\}\}|https?://[^/]+)", url_str)
        prefix = prefix_m.group(1) if prefix_m else ""
        rest = url_str[len(prefix):]
        path_part, q_sep, q_part = rest.partition("?")
        u_segs = [s for s in path_part.split("/") if s]
        t_segs = [s for s in tpl_path.split("/") if s] if tpl_path else []
        changed_path = False

        if t_segs and len(t_segs) == len(u_segs):
            for idx_s, (ts, us) in enumerate(zip(t_segs, u_segs)):
                if ts.startswith("{") and ts.endswith("}"):
                    pname = ts[1:-1].strip()
                    if ("{{" not in us) and (
                        _is_placeholder_value(us)
                        or (us.startswith("{") and us.endswith("}"))
                    ):
                        ek = _find_env_key(pname, seg_index=idx_s)
                        if ek:
                            u_segs[idx_s] = f"{{{{{ek}}}}}"
                            actions.append(f"Path.{pname}→{{{{{ek}}}}}")
                            changed_path = True
        else:
            # 无 OpenAPI 模板时：对路径中任何占位段（如 10001、demo-xxx），动态取前序资源名词尝试 <resource>_id / _uid / _type / _code
            for idx_s, us in enumerate(u_segs):
                if "{{" in us or not _is_placeholder_value(us):
                    continue
                suffix_guesses = ("type", "code", "id", "uid") if not us.isdigit() else ("id", "uid", "no", "code")
                for sg in suffix_guesses:
                    ek = _find_env_key(sg, seg_index=idx_s)
                    if ek:
                        u_segs[idx_s] = f"{{{{{ek}}}}}"
                        actions.append(f"Path.{sg}→{{{{{ek}}}}}")
                        changed_path = True
                        break

        if changed_path:
            new_path = "/" + "/".join(u_segs)
            cfg["url"] = f"{prefix}{new_path}{q_sep}{q_part}"

    # 1. Headers
    headers = cfg.get("headers")
    if isinstance(headers, dict):
        new_headers = dict(headers)
        for hk, hv in list(new_headers.items()):
            if _is_placeholder_value(hv, sample_headers.get(hk)):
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
            if _is_placeholder_value(pv, sample_params.get(pk)):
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
            if _is_placeholder_value(bv, sample_body_flat.get(bk)):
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
        "1. 签名失败(611/612)若未绑定签名脚本则填 bind_preset_script_name，并清理 demo-xxx 占位参数；若已绑定签名脚本，严禁修改 X-App-Key / X-Sign / X-Timestamp / X-Nonce / Authorization。\n"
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
        from app.modules.api_testing.api.environments import generate_token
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
        stmt = (
            stmt.where(
                ApiAsset.space == env.space,
                or_(
                    ApiAsset.project_id == project_id,
                    ApiAsset.project_ids.contains([str(project_id)]),
                ),
            )
            .order_by(ApiAsset.sort_key.asc().nulls_last(), ApiAsset.created_at.asc())
            .limit(MAX_AI_TEST_ENDPOINTS)
        )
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

        # 提速优化 2：第 1 轮前零 Token 环境变量自动绑定（将 Path/Header/Query/Body 占位值替换为 {{env_key}}）
        _, ep_binding = orm_asset_map.get(ep["asset_id"], (None, None))
        pre_env_bindings = _auto_bind_env_vars(cur_cfg, env_vars, binding=ep_binding)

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

                biz_c = str(attempt.get("biz_code") or "").strip()
                biz_m = str(attempt.get("biz_message") or attempt.get("error") or "")
                is_sign_err = biz_c in ("611", "612") or "签名" in biz_m

                # 若因 611/612 签名报错且尚未绑定签名脚本，零 Token 自动绑定预设签名脚本并重试
                if is_sign_err and not cur_pre_script and sign_preset is not None:
                    cur_pre_script = sign_preset["content"]
                    cur_pre_name = sign_preset["name"]
                    cur_cfg["pre_script"] = cur_pre_script
                    round_entry["ai_diagnosis"] = f"检测到签名校验失败 (code={biz_c or '611'})，已自动绑定「{cur_pre_name}」重试"
                    round_entry["ai_actions"] = [f"绑定预设脚本: {cur_pre_name}"]
                    rounds_log.append(round_entry)
                    continue

                # 内置 401 登录态自愈：仅针对真正的登录过期/未认证 401（严格排除 611/612 签名错误）
                if not is_sign_err and (attempt["http_status"] == 401 or biz_c == "401") and not refreshed_on_401:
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

                def _filter_protected_headers(cand_hdrs: dict[str, Any], orig_hdrs: dict[str, Any]) -> dict[str, Any]:
                    """保护已生效的签名头与 Authorization 不被 AI 乱改或删除（除非原头缺失或未绑定模板）。"""
                    if not (cur_pre_script or cur_pre_name):
                        return cand_hdrs
                    protected = {"x-app-key", "x-sign", "x-timestamp", "x-nonce", "authorization"}
                    preserved = {
                        str(k).lower(): (k, v)
                        for k, v in orig_hdrs.items()
                        if str(k).lower() in protected and "{{" in str(v)
                    }
                    out_h: dict[str, Any] = {}
                    seen_lower: set[str] = set()
                    for hk, hv in cand_hdrs.items():
                        hl = str(hk).lower()
                        seen_lower.add(hl)
                        if hl in preserved:
                            out_h[hk] = preserved[hl][1]
                        else:
                            out_h[hk] = hv
                    for pl, (pk, pv) in preserved.items():
                        if pl not in seen_lower:
                            out_h[pk] = pv
                    return out_h

                if isinstance(heal.get("patch_headers"), dict) and heal["patch_headers"]:
                    orig_h = dict(cur_cfg.get("headers") or {})
                    merged_h = dict(orig_h)
                    for hk, hv in heal["patch_headers"].items():
                        if hv is None:
                            merged_h.pop(hk, None)
                        else:
                            merged_h[hk] = hv
                    filtered_h = _filter_protected_headers(merged_h, orig_h)
                    changed_keys = [k for k in heal["patch_headers"].keys() if filtered_h.get(k) != orig_h.get(k)]
                    cur_cfg["headers"] = filtered_h
                    if changed_keys:
                        actions.append(f"增量更新请求头: {changed_keys}")
                elif isinstance(heal.get("updated_headers"), dict):
                    orig_h = dict(cur_cfg.get("headers") or {})
                    filtered_h = _filter_protected_headers(heal["updated_headers"], orig_h)
                    if filtered_h != orig_h:
                        cur_cfg["headers"] = filtered_h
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

    var_suggestions: list[dict[str, Any]] = []
    ext_blockers: list[dict[str, Any]] = []
    try:
        var_suggestions, ext_blockers = build_variable_suggestions(
            results=results,
            orm_asset_map=orm_asset_map,
            harvested_data_pool=data_pool,
        )
    except Exception:
        var_suggestions, ext_blockers = [], []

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
        "variable_suggestions": var_suggestions,
        "external_blockers": ext_blockers,
        "results": results,
    }


# ---------------------------------------------------------------------------
# 通用动态环境变量解析、稳定性分类与执行前预检（纯动态 Schema + 执行结果驱动，零业务硬编码）
# ---------------------------------------------------------------------------

# 协议/分页/审计/签名等通用框架技术噪音（与具体微服务无关）
_SYSTEM_NOISE_NORMS = {
    "page", "pagesize", "pagenum", "pageno", "size", "current", "limit", "offset",
    "sort", "sortby", "sortorder", "orderby", "cursor",
    "createtime", "updatetime", "createdat", "updatedat", "deleted", "isdeleted", "version",
    "xsign", "xnonce", "xtimestamp", "xrequestid", "xtraceid", "xforwardedfor",
    "contenttype", "accept", "useragent", "authorization", "authtoken", "cookie",
    "xappversion", "xosversion", "xsdkversion", "xostype", "xdevicename", "xdevicesn", "xsetupid",
    "xpackagename", "xlogintype", "xsourcetype", "xsourcechannel",
}

# 不可伪造的一次性第三方授权/人机验证/中间态确认令牌/每次请求随机防重放与运行时交易流水字段
_EPHEMERAL_CREDENTIAL_NORMS = {
    "authcode", "idtoken", "thirdtoken", "appletransfertoken", "appleresultticket",
    "authcontexttoken", "confirmationtoken", "setuptoken", "setuptokenid",
    "pendingoauthtoken", "captchaverifyparam", "captchatoken", "sample",
    "idempotencykey", "xidempotencykey", "xdeviceid", "deviceid",
    "subscriptionno", "requestno", "orderno", "tradeno", "transactionno", "refundno", "serialno", "flowno",
    "clientencdata", "encrypteddata", "iv", "signature", "nonce", "state",
}

# 纯自由文本展示属性（除非 Schema 标记必填且报错信息直接点名，否则不作为环境变量推荐）
_FREE_TEXT_DISPLAY_NORMS = {
    "nickname", "bio", "firstname", "lastname", "fullname", "applefullname",
    "remark", "description", "summary", "title", "content", "avatar", "avatarurl",
    "sample", "birth", "birthday", "birthdate", "gender", "marketingsubscribed",
}


def _classify_var_stability(
    var_key: str,
    raw_field_name: str,
    location: str,
    schema_meta: dict[str, Any],
    harvested_norms: set[str],
) -> tuple[str | None, str, bool]:
    """
    通用结构化稳定性分类器（返回 (category, recommended_scope, is_secret)）：
    - None：技术噪音 / 第三方一次性凭证 / 已由前置读接口在运行时动态产出的 C 类临时数据；
    - 'dynamic_session'（B 类）：刷新令牌、会话票据等易过期动态凭证（引导配置登录提取）；
    - 'stable_config'（A 类）：可跨次复用的环境配置、应用/租户/商品/角色夹具标识、枚举或回调地址。
    """
    vnk = _norm_key(var_key)
    fnk = _norm_key(raw_field_name)
    if not vnk or vnk in _SYSTEM_NOISE_NORMS or fnk in _SYSTEM_NOISE_NORMS:
        return None, "env", False
    if vnk in _EPHEMERAL_CREDENTIAL_NORMS or fnk in _EPHEMERAL_CREDENTIAL_NORMS:
        return None, "env", False

    is_secret = any(sk in vnk for sk in ("pwd", "password", "secret", "token", "private", "apikey", "accesskey"))

    # B 类：动态会话令牌（如 refreshToken / sessionToken / loginTicket）
    if any(sk in vnk for sk in ("refreshtoken", "accesstoken", "sessiontoken", "csrftoken", "ticket")):
        return "dynamic_session", "env", True

    # C 类：本次测试前置 GET 接口已在运行时动态采集到的实体字段（如 deviceId / X-Device-Id / avatarId / taskId）
    # 但保留跨接口复用的主体/租户/地区夹具（如 uid / region）
    vnk_no_x = vnk[1:] if len(vnk) > 3 and vnk.startswith("x") else ""
    fnk_no_x = fnk[1:] if len(fnk) > 3 and fnk.startswith("x") else ""
    if (
        vnk in harvested_norms
        or fnk in harvested_norms
        or (vnk_no_x and vnk_no_x in harvested_norms)
        or (fnk_no_x and fnk_no_x in harvested_norms)
    ) and vnk not in ("uid", "userid", "xregion", "region"):
        return None, "env", is_secret

    # 推断推荐作用域：含枚举或语言/类型/场景/分类/渠道/格式等与具体域名无关的配置推荐放「全局公共」，其余推荐放「当前环境」
    has_enum = bool(schema_meta.get("enum"))
    is_env_specific = is_secret or any(
        kw in vnk
        for kw in ("url", "uri", "host", "domain", "endpoint", "region", "country", "client", "app", "tenant", "merchant", "uid", "id", "no", "account", "email", "phone")
    )
    recommended_scope = "global" if (has_enum and not is_env_specific) or (
        not is_env_specific and any(kw in vnk for kw in ("lang", "type", "scene", "category", "mode", "format", "os", "verifycode"))
    ) else "env"
    return "stable_config", recommended_scope, is_secret


def _lookup_schema_field_meta(url: str, field_name: str, location: str, binding: Any) -> dict[str, Any]:
    """直接从 OpenAPI 同步快照 base_schema_snapshot 动态读取该字段的 description / enum / required / format。"""
    if binding is None:
        return {}
    snap = getattr(binding, "base_schema_snapshot", None) or {}
    if not isinstance(snap, dict):
        return {}
    sec_order = (
        ("headers", "params", "body_fields")
        if location == "header"
        else (("params", "body_fields", "headers") if location in ("path", "query") else ("body_fields", "params", "headers"))
    )
    target_norms = {_norm_key(field_name)} | {_norm_key(c) for c in _synthesize_contextual_var_candidates(url, field_name)}
    for sec_name in sec_order:
        sec = snap.get(sec_name)
        if not isinstance(sec, dict):
            continue
        for k, meta in sec.items():
            if not isinstance(meta, dict):
                continue
            leaf = str(k).split(".")[-1].replace("[]", "")
            if _norm_key(leaf) in target_norms or _norm_key(k) in target_norms:
                return meta
    return {}


def _extract_unbound_fields_from_config(
    cfg: dict[str, Any],
    binding: Any = None,
) -> list[dict[str, Any]]:
    """
    通用请求配置解析器：从任意接口的 URL Path / Header / Query / JSON Body 中动态解析所有仍处于占位态的参数，
    并自动关联 OpenAPI Schema 中的中文描述、必填标记与枚举候选。
    """
    if not isinstance(cfg, dict):
        return []
    url_str = str(cfg.get("url") or "")
    schema_snap = (getattr(binding, "base_schema_snapshot", None) or {}) if binding is not None else {}
    sample_snap = (getattr(binding, "base_sample_snapshot", None) or {}) if binding is not None else {}
    sample_headers = sample_snap.get("headers") if isinstance(sample_snap.get("headers"), dict) else {}
    sample_params = sample_snap.get("params") if isinstance(sample_snap.get("params"), dict) else {}
    sample_body_flat = sample_snap.get("body_flat") if isinstance(sample_snap.get("body_flat"), dict) else {}

    found: list[dict[str, Any]] = []

    # 1. 解析 URL Path 占位参数（优先对齐 OpenAPI path 模板 {param}，无模板时自动识别路径中的占位段）
    if url_str:
        tpl_path = str(schema_snap.get("path") or "")
        if not tpl_path and binding is not None:
            op_key = str(getattr(binding, "operation_key", "") or "")
            if " " in op_key:
                tpl_path = op_key.split(" ", 1)[1].strip()
        prefix_m = re.match(r"^(\{\{[^}]+\}\}|https?://[^/]+)", url_str)
        rest = url_str[len(prefix_m.group(1)):] if prefix_m else url_str
        path_part = rest.split("?", 1)[0]
        u_segs = [s for s in path_part.split("/") if s]
        t_segs = [s for s in tpl_path.split("/") if s] if tpl_path else []

        if t_segs and len(t_segs) == len(u_segs):
            for idx_s, (ts, us) in enumerate(zip(t_segs, u_segs)):
                if ts.startswith("{") and ts.endswith("}") and "{{" not in us:
                    pname = ts[1:-1].strip()
                    if _is_placeholder_value(us) or (us.startswith("{") and us.endswith("}")):
                        cands = _synthesize_contextual_var_candidates(url_str, pname, seg_index=idx_s)
                        smeta = _lookup_schema_field_meta(url_str, pname, "path", binding)
                        found.append({
                            "var_key": cands[0] if cands else pname,
                            "raw_field": pname,
                            "location": "path",
                            "raw_value": us,
                            "required": True,
                            "schema_meta": smeta,
                        })
        else:
            for idx_s, us in enumerate(u_segs):
                if "{{" not in us and _is_placeholder_value(us):
                    inferred = "id" if us.isdigit() else "type"
                    cands = _synthesize_contextual_var_candidates(url_str, inferred, seg_index=idx_s)
                    if cands:
                        smeta = _lookup_schema_field_meta(url_str, inferred, "path", binding)
                        found.append({
                            "var_key": cands[0],
                            "raw_field": inferred,
                            "location": "path",
                            "raw_value": us,
                            "required": True,
                            "schema_meta": smeta,
                        })

    # 2. 解析 Headers
    headers = cfg.get("headers")
    if isinstance(headers, dict):
        for hk, hv in headers.items():
            if _is_placeholder_value(hv, sample_headers.get(hk)):
                cands = _synthesize_contextual_var_candidates(url_str, hk)
                smeta = _lookup_schema_field_meta(url_str, hk, "header", binding)
                found.append({
                    "var_key": cands[0] if cands else hk,
                    "raw_field": hk,
                    "location": "header",
                    "raw_value": hv,
                    "required": bool(smeta.get("required")),
                    "schema_meta": smeta,
                })

    # 3. 解析 Query Params
    params = cfg.get("params")
    if isinstance(params, dict):
        for pk, pv in params.items():
            if _is_placeholder_value(pv, sample_params.get(pk)):
                cands = _synthesize_contextual_var_candidates(url_str, pk)
                smeta = _lookup_schema_field_meta(url_str, pk, "query", binding)
                found.append({
                    "var_key": cands[0] if cands else pk,
                    "raw_field": pk,
                    "location": "query",
                    "raw_value": pv,
                    "required": bool(smeta.get("required")),
                    "schema_meta": smeta,
                })

    # 4. 解析 JSON / Form Body 顶层字段
    body = cfg.get("body")
    body_obj: dict[str, Any] | None = None
    if isinstance(body, dict):
        body_obj = body
    elif isinstance(body, str) and body.strip().startswith("{"):
        try:
            parsed_b = json.loads(body)
            if isinstance(parsed_b, dict):
                body_obj = parsed_b
        except Exception:
            body_obj = None
    if isinstance(body_obj, dict):
        for bk, bv in body_obj.items():
            if isinstance(bv, (dict, list)):
                continue
            if _is_placeholder_value(bv, sample_body_flat.get(bk)):
                cands = _synthesize_contextual_var_candidates(url_str, bk)
                smeta = _lookup_schema_field_meta(url_str, bk, "body", binding)
                found.append({
                    "var_key": cands[0] if cands else bk,
                    "raw_field": bk,
                    "location": "body",
                    "raw_value": bv,
                    "required": bool(smeta.get("required")),
                    "schema_meta": smeta,
                })

    return found


def _field_mentioned_in_feedback(raw_field: str, var_key: str, schema_desc: str, feedback_text: str) -> bool:
    """判断服务端报错信息或 AI 诊断文本是否直接关联到了该参数（按字段名或 OpenAPI 中文描述词匹配）。"""
    if not feedback_text:
        return False
    fl = feedback_text.lower()
    if len(raw_field) >= 3 and raw_field.lower() in fl:
        return True
    if len(var_key) >= 3 and var_key.lower() in fl:
        return True
    # 提取 OpenAPI 字段描述中的 2~6 字中文核心名词短语与报错文本做交集
    for zh_term in re.findall(r"[\u4e00-\u9fa5]{2,6}", str(schema_desc or "")):
        if zh_term not in ("示例", "默认", "可选", "必填", "是否", "参数", "字段", "类型", "编号") and zh_term in feedback_text:
            return True
    return False


def build_variable_suggestions(
    results: list[dict[str, Any]],
    orm_asset_map: dict[str, tuple[Any, Any]] | None = None,
    harvested_data_pool: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    通用动态变量体检引擎（0 Token，适用于任意微服务，零业务变量写死）：
    1. 从 AI 自愈通过的请求 Diff 中动态提取实测有效配置值；
    2. 从 AI 诊断/修正动作中提取 AI 尝试引用的 {{变量}}；
    3. 从失败接口的 OpenAPI Schema（Path 模板 / Header / Query / Body）动态解析未绑定占位字段，
       结合 Schema 的 required/enum/description、服务端报错文本关联度与跨接口出现频次筛选高价值变量；
    4. 按通用稳定性规则自动剔除运行时 C 类临时 ID 与框架签名噪音，绝不落盘当前环境敏感明文。
    """
    orm_map = orm_asset_map or {}
    harvested_norms = {_norm_key(k) for k in (harvested_data_pool or {}).keys() if k}
    bucket_by_norm: dict[str, dict[str, Any]] = {}
    blocker_bucket: dict[str, dict[str, Any]] = {}

    def _upsert_candidate(
        var_key: str,
        raw_field: str,
        location: str,
        schema_meta: dict[str, Any],
        ep_item: dict[str, Any],
        reason: str,
        value_source: str,
        suggested_val: str = "",
        high_confidence: bool = False,
    ) -> None:
        cat, rec_scope, is_sec = _classify_var_stability(var_key, raw_field, location, schema_meta, harvested_norms)
        if cat is None:
            return
        fnk = _norm_key(raw_field)
        if not high_confidence and fnk in _FREE_TEXT_DISPLAY_NORMS:
            return

        vnk = _norm_key(var_key)
        desc = str(schema_meta.get("description") or "").strip()
        short_label = desc.split("（")[0].split("(")[0].split("，")[0].split(";")[0].strip()[:28] if desc else ""

        entry = bucket_by_norm.get(vnk)
        if entry is None:
            entry = {
                "key": var_key,
                "label": short_label or var_key,
                "category": cat,
                "recommended_scope": rec_scope,
                "placeholder_hint": (desc[:60] if desc else f"对应接口 {location} 参数 {raw_field}"),
                "suggested_value": "",
                "value_source": value_source,
                "candidates": [],
                "is_secret": is_sec,
                "impact_count": 0,
                "impact_asset_ids": [],
                "impact_endpoints": [],
                "reason": reason,
                "guidance": (
                    "动态会话型变量写死易过期，建议在环境「自动登录配置」提取；仅临时联调时手动填写"
                    if cat == "dynamic_session"
                    else ""
                ),
                "_high_confidence": high_confidence,
            }
            bucket_by_norm[vnk] = entry
        else:
            if high_confidence:
                entry["_high_confidence"] = True
            if short_label and entry["label"] == entry["key"]:
                entry["label"] = short_label
            if desc and entry["placeholder_hint"].startswith("对应接口"):
                entry["placeholder_hint"] = desc[:60]

        if suggested_val and not is_sec and "{{" not in suggested_val and not _is_placeholder_value(suggested_val):
            if not entry["suggested_value"]:
                entry["suggested_value"] = suggested_val
                entry["value_source"] = value_source
            if suggested_val not in entry["candidates"]:
                entry["candidates"].insert(0, suggested_val)

        enums = schema_meta.get("enum")
        if isinstance(enums, list):
            for ev in enums:
                evs = str(ev).strip()
                if evs and not _is_placeholder_value(evs) and evs not in entry["candidates"]:
                    entry["candidates"].append(evs)
            if entry["candidates"] and entry["value_source"] == "placeholder_unbound":
                entry["value_source"] = "openapi_enum"

        aid = str(ep_item.get("asset_id") or "")
        if aid and aid not in entry["impact_asset_ids"]:
            entry["impact_asset_ids"].append(aid)
            entry["impact_count"] = len(entry["impact_asset_ids"])
            if len(entry["impact_endpoints"]) < 6:
                entry["impact_endpoints"].append({
                    "asset_id": aid,
                    "method": ep_item.get("method"),
                    "name": ep_item.get("name"),
                    "url": ep_item.get("url"),
                })
        if high_confidence and reason:
            entry["reason"] = reason

    def _add_blocker(bkey: str, title: str, desc: str, ep_item: dict[str, Any]) -> None:
        b = blocker_bucket.get(bkey)
        if b is None:
            b = {"key": bkey, "title": title, "description": desc, "count": 0, "asset_ids": []}
            blocker_bucket[bkey] = b
        aid = str(ep_item.get("asset_id") or "")
        if aid and aid not in b["asset_ids"]:
            b["asset_ids"].append(aid)
            b["count"] = len(b["asset_ids"])

    for item in results or []:
        st = item.get("status")
        url = str(item.get("url") or "")
        aid = str(item.get("asset_id") or "")
        _, binding = orm_map.get(aid, (None, None))
        orig_cfg = item.get("original_config") or {}
        final_cfg = item.get("final_config") or orig_cfg

        # 通道 1：从 AI 自愈通过接口的请求 Diff 动态提取实测有效值
        if st == "passed_healed":
            for sec_key, loc in (("headers", "header"), ("params", "query")):
                o_sec = orig_cfg.get(sec_key) if isinstance(orig_cfg.get(sec_key), dict) else {}
                f_sec = final_cfg.get(sec_key) if isinstance(final_cfg.get(sec_key), dict) else {}
                for fk, fv in f_sec.items():
                    fvs = str(fv).strip() if fv is not None else ""
                    ovs = str(o_sec.get(fk, "")).strip()
                    if not fvs or fvs == ovs or "{{" in fvs or _is_placeholder_value(fvs):
                        continue
                    cands = _synthesize_contextual_var_candidates(url, fk)
                    smeta = _lookup_schema_field_meta(url, fk, loc, binding)
                    _upsert_candidate(
                        var_key=cands[0] if cands else fk,
                        raw_field=fk,
                        location=loc,
                        schema_meta=smeta,
                        ep_item=item,
                        reason=f"AI 自愈实测通过值（{fk}={fvs}）",
                        value_source="healed_value",
                        suggested_val=fvs,
                        high_confidence=True,
                    )
            continue

        if st != "failed":
            continue

        rounds = item.get("rounds") or []
        last_r = rounds[-1] if rounds else {}
        http_st = last_r.get("http_status")
        biz_code = str(last_r.get("biz_code") or "").strip()
        biz_msg = str(last_r.get("biz_message") or last_r.get("error") or "")
        ai_diag = " ".join(str(r.get("ai_diagnosis") or "") for r in rounds)
        feedback_text = f"{biz_msg} {ai_diag}".strip()
        body_raw = final_cfg.get("body")
        body_str = body_raw if isinstance(body_raw, str) else json.dumps(body_raw or {}, ensure_ascii=False)

        # 通道 2：通用非变量类外部前置条件归类（基于通用状态/响应语义，不绑死单一服务）
        if http_st and int(http_st) >= 500 or biz_code == "500" or "系统繁忙" in biz_msg:
            _add_blocker("server_5xx", "服务端 5xx / 依赖服务异常", f"后端返回异常（{biz_msg[:36] or 'HTTP 500'}），非入参变量问题", item)
            continue
        if any(kw in biz_msg for kw in ("当前地区不支持", "切换至", "地区限制")):
            _add_blocker("region_restriction", "目标环境地区策略限制", biz_msg[:60], item)
            continue
        if any(k in body_str for k in _THIRD_PARTY_OAUTH_BODY_KEYS) or "重新授权" in biz_msg or "授权已失效" in biz_msg:
            _add_blocker("external_oauth_grant", "依赖外部客户端真实一次性授权码", "请求包含第三方 OAuth 一次性凭证（authCode / idToken 等），无法通过静态环境变量模拟", item)
            continue
        if any(kw in biz_msg for kw in ("账号已存在", "已绑定其他", "将被锁定", "当前状态不支持", "不满足升级条件")):
            _add_blocker("account_lifecycle_state", "当前测试账号业务状态冲突", f"账号所处生命周期状态不满足接口前置要求（{biz_msg[:36]}）", item)
            continue

        # 通道 3：解析 AI 在修复过程中显式写入的 {{var}} 模板引用（若当时环境缺失导致未解析通过）
        cfg_dump = json.dumps(
            {"url": final_cfg.get("url"), "headers": final_cfg.get("headers"), "params": final_cfg.get("params"), "body": final_cfg.get("body")},
            ensure_ascii=False,
        )
        for ref_var in re.findall(r"\{\{\s*([a-zA-Z0-9_\-]+)\s*\}\}", cfg_dump):
            if _norm_key(ref_var) in ("baseurl", "authtoken", "token", "appkey", "xsign", "xnonce", "xtimestamp"):
                continue
            smeta = _lookup_schema_field_meta(url, ref_var, "query", binding)
            _upsert_candidate(
                var_key=ref_var,
                raw_field=ref_var,
                location="template_ref",
                schema_meta=smeta,
                ep_item=item,
                reason=f"接口或 AI 自愈引用了变量 {{{{{ref_var}}}}}（{biz_msg[:32] or f'code={biz_code}'}）",
                value_source="ai_var_reference",
                high_confidence=True,
            )

        # 通道 4：通用解析该失败接口所有未绑定的 Path / Header / Query / Body 占位字段（兼顾 original_config 以覆盖 AI 盲猜枚举仍失败的参数）
        unbound_by_key: dict[str, dict[str, Any]] = {}
        for cfg_src in (orig_cfg, final_cfg):
            for uf in _extract_unbound_fields_from_config(cfg_src, binding=binding):
                unbound_by_key[f"{uf['location']}:{uf['var_key']}"] = uf
        unbound_fields = list(unbound_by_key.values())
        for uf in unbound_fields:
            smeta = uf["schema_meta"]
            s_desc = str(smeta.get("description") or "")
            mentioned = _field_mentioned_in_feedback(uf["raw_field"], uf["var_key"], s_desc, feedback_text)
            is_high = (
                uf["location"] in ("path", "header")
                or bool(uf["required"])
                or bool(smeta.get("enum"))
                or mentioned
            )
            reason_parts = []
            if mentioned and biz_msg:
                reason_parts.append(f"报错关联（code={biz_code}: {biz_msg[:30]}）")
            elif uf["location"] == "path":
                reason_parts.append(f"URL 路径参数 {{{uf['raw_field']}}} 仍为占位值" + (f"（code={biz_code}: {biz_msg[:22]}）" if biz_msg else ""))
            elif uf["required"]:
                reason_parts.append(f"OpenAPI 必填参数 {uf['raw_field']} 仍为默认占位值" + (f"（{biz_msg[:22]}）" if biz_msg else ""))
            else:
                reason_parts.append(f"失败接口参数 {uf['raw_field']} 仍为占位值")

            _upsert_candidate(
                var_key=uf["var_key"],
                raw_field=uf["raw_field"],
                location=uf["location"],
                schema_meta=smeta,
                ep_item=item,
                reason="".join(reason_parts),
                value_source="openapi_enum" if smeta.get("enum") else ("feedback_matched" if mentioned else "schema_placeholder"),
                high_confidence=is_high,
            )

    # 过滤低置信度的单接口非必填噪音字段：保留所有高置信度项（Path/Header/必填/枚举/报错命中/自愈通过）或跨 >=2 个失败接口共用的共享变量
    filtered: list[dict[str, Any]] = []
    for entry in bucket_by_norm.values():
        is_high = bool(entry.pop("_high_confidence", False))
        if is_high or int(entry.get("impact_count") or 0) >= 2 or bool(entry.get("suggested_value")):
            filtered.append(entry)

    suggestions_list = sorted(
        filtered,
        key=lambda x: (
            0 if x["category"] == "stable_config" else 1,
            0 if x.get("suggested_value") else 1,
            -int(x.get("impact_count") or 0),
            x["key"],
        ),
    )
    blockers_list = sorted(blocker_bucket.values(), key=lambda x: -int(x.get("count") or 0))
    return suggestions_list, blockers_list


def precheck_variable_readiness(
    asset_rows: list[tuple[Any, Any]],
    env_vars: dict[str, str],
) -> list[dict[str, Any]]:
    """
    执行前零 Token 通用变量就绪度预检（适用于任意微服务，零硬编码变量表）：
    动态解析待测接口的 OpenAPI Schema 与占位参数，提取目标环境尚未配置的 Path / Header / 必填或跨接口共享变量。
    """
    configured_norms = {_norm_key(k) for k, v in (env_vars or {}).items() if v is not None and str(v).strip() != ""}
    gaps_by_norm: dict[str, dict[str, Any]] = {}

    def _is_configured(var_key: str, raw_field: str) -> bool:
        for k in (var_key, raw_field):
            nk = _norm_key(k)
            if nk in configured_norms:
                return True
            for syn in _GENERIC_STEM_SYNONYMS.get(nk, ()):
                if syn in configured_norms:
                    return True
        return False

    for asset, binding in asset_rows or []:
        cfg = asset.config or {}
        body_raw = cfg.get("body")
        body_str = body_raw if isinstance(body_raw, str) else json.dumps(body_raw or {}, ensure_ascii=False)
        # 跳过纯第三方一次性授权接口，避免预检噪音
        if any(k in body_str for k in _THIRD_PARTY_OAUTH_BODY_KEYS):
            continue

        for uf in _extract_unbound_fields_from_config(cfg, binding=binding):
            var_key = uf["var_key"]
            raw_field = uf["raw_field"]
            if _is_configured(var_key, raw_field):
                continue
            smeta = uf["schema_meta"]
            cat, rec_scope, is_sec = _classify_var_stability(var_key, raw_field, uf["location"], smeta, set())
            if cat != "stable_config":
                continue
            if _norm_key(raw_field) in _FREE_TEXT_DISPLAY_NORMS:
                continue

            vnk = _norm_key(var_key)
            desc = str(smeta.get("description") or "").strip()
            short_label = desc.split("（")[0].split("(")[0].split("，")[0].split(";")[0].strip()[:28] if desc else ""
            is_high = uf["location"] in ("path", "header") or bool(uf["required"]) or bool(smeta.get("enum"))

            g = gaps_by_norm.get(vnk)
            if g is None:
                g = {
                    "key": var_key,
                    "label": short_label or var_key,
                    "category": "stable_config",
                    "recommended_scope": rec_scope,
                    "placeholder_hint": (desc[:60] if desc else f"对应接口 {uf['location']} 参数 {raw_field}"),
                    "candidates": [],
                    "is_secret": is_sec,
                    "impact_count": 0,
                    "impact_asset_ids": [],
                    "reason": (
                        f"URL 路径参数 {{{raw_field}}} 为默认占位值"
                        if uf["location"] == "path"
                        else f"接口{'必填' if uf['required'] else ''}参数 {raw_field} 为默认占位值"
                    ),
                    "_high_confidence": is_high,
                }
                gaps_by_norm[vnk] = g
            else:
                if is_high:
                    g["_high_confidence"] = True

            enums = smeta.get("enum")
            if isinstance(enums, list):
                for ev in enums:
                    evs = str(ev).strip()
                    if evs and not _is_placeholder_value(evs) and evs not in g["candidates"]:
                        g["candidates"].append(evs)

            aid = str(asset.id)
            if aid not in g["impact_asset_ids"]:
                g["impact_asset_ids"].append(aid)
                g["impact_count"] = len(g["impact_asset_ids"])

    # 预检仅提示高置信度（Path/Header/多接口共用 >=2）的稳定配置缺口，避免单接口普通表单参数刷屏
    out: list[dict[str, Any]] = []
    for g in gaps_by_norm.values():
        is_high = bool(g.pop("_high_confidence", False))
        if (is_high and int(g["impact_count"]) >= 2) or int(g["impact_count"]) >= 3:
            out.append(g)

    return sorted(out, key=lambda x: (-int(x["impact_count"]), x["key"]))


