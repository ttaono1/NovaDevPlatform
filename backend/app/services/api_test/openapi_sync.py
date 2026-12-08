"""
OpenAPI 3.0.3 完整解析器、压缩快照归档与三方差异合并引擎

核心职责：
1. 在线拉取（GET /openapi.yaml + 可选 /openapi.meta.json）或本地 YAML/JSON 解析（CSafeLoader 加速）
2. 完整递归展开 $ref（防循环引用），构造全量入参（Path/Query/Header/JSON Body/multipart）与响应示例
3. 解析 UG Platform 三级 tags（服务名/端类型/业务域）、x-gateway-rules、x-mock-cases，
   并向前兼容 P0 扩展字段（x-auth-mode/x-sign-mode/x-exposure/x-injected/x-mock-global-cases）
4. 自动过滤网关注入头（X-User-Id 等），自动初判 safety_tier（read_only / isolated_only）
5. 三方合并（Base 快照 vs Remote 新版 vs Local 当前资产），保护真实测试数据、{{var}}、脚本与断言
6. 支持任意两个历史版本之间的跨版本演进对比（v1 <-> vN）
"""

from __future__ import annotations

import copy
import gzip
import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx
import yaml

try:
    _YAML_LOADER = yaml.CSafeLoader
except AttributeError:
    _YAML_LOADER = yaml.SafeLoader

HTTP_METHODS = {"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"}

SNAPSHOT_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "..", "storage", "api_sync_snapshots")
)

_READ_ONLY_POST_SUFFIXES = (
    "/page", "/list", "/query", "/search", "/preview", "/check",
    "/validate", "/verify", "/count", "/stats", "/summary", "/detail",
)

_VAR_RE = re.compile(r"\{\{[^}]+\}\}")


def compute_sha256(raw: bytes | str) -> str:
    data = raw.encode("utf-8") if isinstance(raw, str) else raw
    return hashlib.sha256(data).hexdigest()


def save_compressed_spec(source_id: str, version_seq: int, spec_hash: str, raw: bytes) -> str:
    """将原始 YAML/JSON gzip 压缩落盘，返回相对 storage 的可移植路径。"""
    target_dir = os.path.join(SNAPSHOT_DIR, str(source_id))
    os.makedirs(target_dir, exist_ok=True)
    filename = f"v{version_seq}_{spec_hash[:10]}.yaml.gz"
    abs_path = os.path.join(target_dir, filename)
    with gzip.open(abs_path, "wb", compresslevel=6) as gz:
        gz.write(raw)
    return os.path.join("storage", "api_sync_snapshots", str(source_id), filename)


def load_compressed_spec(rel_or_abs_path: str) -> bytes:
    """读取归档的 gzip 压缩规范文件。"""
    if not rel_or_abs_path:
        raise FileNotFoundError("规范快照路径为空")
    candidates = [
        rel_or_abs_path,
        os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", rel_or_abs_path)),
    ]
    for p in candidates:
        if os.path.exists(p):
            with gzip.open(p, "rb") as gz:
                return gz.read()
    raise FileNotFoundError(f"规范快照文件不存在: {rel_or_abs_path}")


async def fetch_spec_from_url(spec_url: str, meta_url: str | None = None) -> tuple[bytes, dict[str, Any]]:
    """在线拉取 OpenAPI 规范（及可选 meta.json），返回 (raw_bytes, meta_dict)。"""
    meta: dict[str, Any] = {}
    async with httpx.AsyncClient(timeout=httpx.Timeout(connect=10.0, read=60.0, write=15.0, pool=10.0)) as client:
        if meta_url:
            try:
                m_resp = await client.get(meta_url)
                if m_resp.status_code == 200:
                    meta = m_resp.json() or {}
            except Exception:
                meta = {}
        resp = await client.get(spec_url)
        resp.raise_for_status()
        if not meta.get("etag") and resp.headers.get("etag"):
            meta["etag"] = resp.headers.get("etag")
        return resp.content, meta


_PORTAL_DATA_RE = re.compile(
    r'<script[^>]*\bid=["\']portal-data["\'][^>]*>(.*?)</script>',
    re.S | re.I,
)
_DEFAULT_REQ_CHANGE_LABELS = {
    "added": "新增",
    "changed": "修改",
    "reused": "直接复用",
    "removed": "下线",
}


async def fetch_portal_requirements(spec_url: str | None) -> dict[str, Any]:
    """尝试从同源 Mock 门户首页 `<script id="portal-data">` 拉取需求清单（非门户源静默降级）。"""
    empty = {"requirements": [], "change_labels": dict(_DEFAULT_REQ_CHANGE_LABELS)}
    if not spec_url or not spec_url.startswith(("http://", "https://")):
        return empty
    parts = urlsplit(spec_url.strip())
    if not parts.scheme or not parts.netloc:
        return empty
    portal_url = f"{parts.scheme}://{parts.netloc}/"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(connect=5.0, read=15.0, write=5.0, pool=5.0)) as client:
            resp = await client.get(portal_url)
            if resp.status_code != 200:
                return empty
            m = _PORTAL_DATA_RE.search(resp.text or "")
            if not m:
                return empty
            data = json.loads(m.group(1))
            reqs = data.get("requirements") if isinstance(data, dict) else []
            labels = data.get("requirementChanges") if isinstance(data, dict) else None
            return {
                "requirements": reqs if isinstance(reqs, list) else [],
                "change_labels": {**_DEFAULT_REQ_CHANGE_LABELS, **(labels if isinstance(labels, dict) else {})},
            }
    except Exception:
        return empty


def build_portal_requirements_view(
    portal_data: dict[str, Any] | None,
    parsed: "ParsedOpenAPISpec | None" = None,
) -> list[dict[str, Any]]:
    """将门户原始 requirements 映射为带 operation_key 与服务/端/业务域归属的结构化列表。"""
    if not portal_data:
        return []
    raw_reqs = portal_data.get("requirements") or []
    labels = portal_data.get("change_labels") or _DEFAULT_REQ_CHANGE_LABELS

    by_opkey: dict[str, ParsedEndpoint] = {}
    by_opid: dict[str, ParsedEndpoint] = {}
    if parsed:
        for ep in parsed.endpoints:
            by_opkey[ep.operation_key] = ep
            if ep.operation_id:
                by_opid[ep.operation_id] = ep

    result: list[dict[str, Any]] = []
    for req in raw_reqs:
        if not isinstance(req, dict) or not req.get("id"):
            continue
        ops_out: list[dict[str, Any]] = []
        counts = {"added": 0, "changed": 0, "reused": 0, "removed": 0, "active": 0}
        seen_keys: set[str] = set()
        for raw_op in req.get("operations") or []:
            if not isinstance(raw_op, dict):
                continue
            method = str(raw_op.get("method") or "").upper().strip()
            path = str(raw_op.get("path") or "").strip()
            op_id = raw_op.get("operationId")
            op_key = f"{method} {path}".strip() if (method and path) else ""

            matched_ep = by_opkey.get(op_key) if op_key else None
            if matched_ep is None and op_id:
                matched_ep = by_opid.get(str(op_id))
            if matched_ep and not op_key:
                op_key = matched_ep.operation_key
            if not op_key:
                continue

            change = str(raw_op.get("change") or "changed")
            if change in counts:
                counts[change] += 1
            if change != "removed":
                counts["active"] += 1

            # 防重复键（同一需求中仅按首个定义记录）
            dedup_k = f"{change}:{op_key}"
            if dedup_k in seen_keys:
                continue
            seen_keys.add(dedup_k)

            ops_out.append({
                "operation_key": op_key,
                "operation_id": op_id,
                "method": matched_ep.method if matched_ep else method,
                "path": matched_ep.path if matched_ep else path,
                "title": str(raw_op.get("title") or (matched_ep.summary if matched_ep else op_key)),
                "change": change,
                "change_label": str(labels.get(change, change)),
                "change_summary": str(raw_op.get("summary") or ""),
                "service": matched_ep.service if matched_ep else "",
                "side": matched_ep.side if matched_ep else "",
                "domain": matched_ep.domain if matched_ep else "",
                "in_spec": matched_ep is not None,
            })

        result.append({
            "id": str(req["id"]),
            "title": str(req.get("title") or req["id"]),
            "owner": str(req.get("owner") or ""),
            "branch": str(req.get("branch") or ""),
            "baseline_commit": req.get("baselineCommit"),
            "review_commit": req.get("reviewCommit"),
            "archived_on": req.get("archivedOn"),
            "sources": [
                {"label": str(s.get("label") or "需求文档"), "url": str(s.get("url") or "")}
                for s in (req.get("sources") or [])
                if isinstance(s, dict) and s.get("url")
            ],
            "counts": counts,
            "operations": ops_out,
        })
    return result


def extract_service_code_and_controller(
    operation_id: str | None,
    x_source: str | None = None,
) -> tuple[str | None, str | None]:
    """从 operationId（如 'ug-pay.PayCtrl.create'）和 x-source 提取微服务编码及 Controller 名。"""
    svc_code: str | None = None
    ctrl_name: str | None = None
    if operation_id and "." in operation_id:
        parts = [p.strip() for p in operation_id.split(".") if p.strip()]
        if parts and re.match(r"^[a-zA-Z0-9_-]+$", parts[0]):
            svc_code = parts[0].lower()
        if len(parts) >= 2 and "Controller" in parts[1]:
            ctrl_name = parts[1]
    if x_source and "." in x_source:
        for seg in x_source.split("."):
            if seg.endswith("Controller"):
                ctrl_name = seg
                break
    return svc_code, ctrl_name


def _ant_pattern_to_regex(pattern: str) -> re.Pattern:
    """将 Spring Gateway Ant 风格路径通配符（* / **）转为正则。"""
    escaped = re.escape(pattern)
    escaped = escaped.replace(r"\*\*", "__DOUBLE_STAR__")
    escaped = escaped.replace(r"\*", r"[^/]+")
    escaped = escaped.replace("__DOUBLE_STAR__", r".*")
    return re.compile(f"^{escaped}$")


def _matches_any(path: str, patterns: list[str]) -> bool:
    for pat in patterns or []:
        if _ant_pattern_to_regex(pat).match(path):
            return True
    return False


def _resolve_schema(spec: dict[str, Any], schema: Any, depth: int = 0, seen: set[str] | None = None) -> dict[str, Any]:
    if not isinstance(schema, dict) or depth > 8:
        return {}
    if "$ref" in schema:
        ref = str(schema["$ref"])
        seen = set(seen or set())
        if ref in seen:
            return {"type": "object"}
        seen.add(ref)
        parts = ref.lstrip("#/").split("/")
        cur: Any = spec
        for part in parts:
            if isinstance(cur, dict):
                cur = cur.get(part)
            else:
                cur = None
                break
        if isinstance(cur, dict):
            resolved = _resolve_schema(spec, cur, depth + 1, seen)
            # 保留外层 sibling 属性（如 description / example）
            merged = dict(resolved)
            for k in ("description", "example", "default"):
                if k in schema and k not in merged:
                    merged[k] = schema[k]
            return merged
        return {}
    if "allOf" in schema and isinstance(schema["allOf"], list):
        merged_props: dict[str, Any] = {}
        merged_req: list[str] = []
        for sub in schema["allOf"]:
            rsub = _resolve_schema(spec, sub, depth + 1, seen)
            merged_props.update(rsub.get("properties") or {})
            merged_req.extend(rsub.get("required") or [])
        return {"type": "object", "properties": merged_props, "required": list(dict.fromkeys(merged_req))}
    return schema


def _json_safe(val: Any) -> Any:
    """将 PyYAML 解析出的 datetime/date 等非原生 JSON 类型统一转为字符串，确保 JSONB 落库安全。"""
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(val, date):
        return val.isoformat()
    if isinstance(val, dict):
        return {str(k): _json_safe(v) for k, v in val.items()}
    if isinstance(val, list):
        return [_json_safe(v) for v in val]
    return val


def _sample_for_primitive(schema: dict[str, Any]) -> Any:
    if schema.get("example") is not None:
        return _json_safe(schema["example"])
    if schema.get("default") is not None:
        return _json_safe(schema["default"])
    enum = schema.get("enum")
    if isinstance(enum, list) and enum:
        return _json_safe(enum[0])
    typ = schema.get("type")
    fmt = schema.get("format") or ""
    if typ == "integer":
        return 1
    if typ == "number":
        return 1.0
    if typ == "boolean":
        return True
    if typ == "string":
        if fmt == "date-time":
            return "2026-12-03 12:00:00"
        if fmt == "date":
            return "2026-12-03"
        if fmt == "binary":
            return "sample.bin"
        return "sample"
    return None


def _build_sample_value(spec: dict[str, Any], schema: Any, depth: int = 0, seen: set[str] | None = None) -> Any:
    if not isinstance(schema, dict) or depth > 6:
        return None
    if "$ref" in schema:
        ref = str(schema["$ref"])
        if seen and ref in seen:
            return {}
        resolved = _resolve_schema(spec, schema, depth, seen)
        next_seen = set(seen or set())
        next_seen.add(ref)
        return _build_sample_value(spec, resolved, depth + 1, next_seen)

    typ = schema.get("type")
    props = schema.get("properties")
    if props and isinstance(props, dict):
        # 对泛化 Java Object（additionalProperties=true 且顶层已有 example）优先用 example
        if schema.get("additionalProperties") is True and schema.get("example") is not None:
            return _json_safe(copy.deepcopy(schema["example"]))
        obj: dict[str, Any] = {}
        for k, v in props.items():
            obj[k] = _build_sample_value(spec, v, depth + 1, seen)
        return obj

    if typ == "array":
        if schema.get("example") is not None and isinstance(schema["example"], list):
            return _json_safe(copy.deepcopy(schema["example"]))
        item_val = _build_sample_value(spec, schema.get("items") or {}, depth + 1, seen)
        return [item_val] if item_val is not None else []

    if typ == "object":
        if schema.get("example") is not None:
            return _json_safe(copy.deepcopy(schema["example"]))
        return {}

    return _sample_for_primitive(schema)


def _flatten_schema_fields(
    spec: dict[str, Any],
    schema: Any,
    prefix: str = "",
    required_set: set[str] | None = None,
    depth: int = 0,
    seen: set[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """把嵌套 Schema 拍平为 {field_path: {type, format, required, enum, description, example}}，用于字段级 Diff。"""
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(schema, dict) or depth > 5:
        return out
    next_seen = set(seen or set())
    if "$ref" in schema:
        ref = str(schema["$ref"])
        if ref in next_seen:
            return out
        resolved = _resolve_schema(spec, schema, depth, seen)
        next_seen.add(ref)
    else:
        resolved = _resolve_schema(spec, schema, depth, seen)
    seen = next_seen
    props = resolved.get("properties")
    if props and isinstance(props, dict) and not resolved.get("additionalProperties"):
        req = set(resolved.get("required") or [])
        for k, v in props.items():
            path = f"{prefix}.{k}" if prefix else k
            rv = _resolve_schema(spec, v, depth + 1, seen)
            if rv.get("properties") and not rv.get("additionalProperties"):
                out.update(_flatten_schema_fields(spec, rv, path, set(rv.get("required") or []), depth + 1, seen))
            elif rv.get("type") == "array" and isinstance(rv.get("items"), dict):
                item_rv = _resolve_schema(spec, rv["items"], depth + 1, seen)
                if item_rv.get("properties") and not item_rv.get("additionalProperties"):
                    out.update(
                        _flatten_schema_fields(spec, item_rv, f"{path}[]", set(item_rv.get("required") or []), depth + 1, seen)
                    )
                else:
                    out[path] = {
                        "type": f"array<{item_rv.get('type', 'any')}>",
                        "required": k in req,
                        "enum": item_rv.get("enum"),
                        "description": rv.get("description") or (v.get("description") if isinstance(v, dict) else None),
                        "example": _build_sample_value(spec, rv, depth + 1, seen),
                    }
            else:
                out[path] = {
                    "type": rv.get("type") or "any",
                    "format": rv.get("format"),
                    "required": k in req,
                    "enum": rv.get("enum"),
                    "pattern": rv.get("pattern"),
                    "description": rv.get("description") or (v.get("description") if isinstance(v, dict) else None),
                    "example": _build_sample_value(spec, rv, depth + 1, seen),
                }
    elif resolved.get("type") == "array" and isinstance(resolved.get("items"), dict):
        item_rv = _resolve_schema(spec, resolved["items"], depth + 1, seen)
        if item_rv.get("properties"):
            out.update(_flatten_schema_fields(spec, item_rv, f"{prefix}[]" if prefix else "[]", None, depth + 1, seen))
    elif prefix:
        out[prefix] = {
            "type": resolved.get("type") or "object",
            "format": resolved.get("format"),
            "required": False,
            "enum": resolved.get("enum"),
            "description": resolved.get("description"),
            "example": _build_sample_value(spec, resolved, depth + 1, seen),
        }
    return out


def _flatten_json_values(obj: Any, prefix: str = "") -> dict[str, Any]:
    """将实际 JSON body 拍平为 {field_path: value}，便于与 Schema 字段路径一一对齐。"""
    out: dict[str, Any] = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            path = f"{prefix}.{k}" if prefix else str(k)
            if isinstance(v, dict):
                if not v:
                    out[path] = {}
                else:
                    out.update(_flatten_json_values(v, path))
            elif isinstance(v, list) and v and isinstance(v[0], dict):
                out.update(_flatten_json_values(v[0], f"{path}[]"))
            else:
                out[path] = v
    elif isinstance(obj, list) and obj and isinstance(obj[0], dict):
        out.update(_flatten_json_values(obj[0], f"{prefix}[]" if prefix else "[]"))
    return out


def _set_nested_value(target: Any, path: str, value: Any) -> Any:
    """按 'a.b.c' 或 'items[].name' 写入嵌套 JSON 结构。"""
    if not isinstance(target, (dict, list)):
        target = {}
    parts = path.split(".")
    cur = target
    for i, part in enumerate(parts):
        is_last = i == len(parts) - 1
        if part.endswith("[]"):
            key = part[:-2]
            if not key:
                if not isinstance(cur, list):
                    return target
                if not cur:
                    cur.append({})
                cur = cur[0]
                continue
            if not isinstance(cur, dict):
                return target
            arr = cur.get(key)
            if not isinstance(arr, list) or not arr:
                arr = [{}]
                cur[key] = arr
            if is_last:
                cur[key] = value if isinstance(value, list) else [value]
            else:
                if not isinstance(arr[0], dict):
                    arr[0] = {}
                cur = arr[0]
        else:
            if not isinstance(cur, dict):
                return target
            if is_last:
                cur[part] = value
            else:
                if not isinstance(cur.get(part), dict):
                    cur[part] = {}
                cur = cur[part]
    return target


def _delete_nested_value(target: Any, path: str) -> None:
    if not isinstance(target, (dict, list)):
        return
    parts = path.split(".")
    cur = target
    for i, part in enumerate(parts):
        is_last = i == len(parts) - 1
        if part.endswith("[]"):
            key = part[:-2]
            if not key:
                if isinstance(cur, list) and cur:
                    cur = cur[0]
                else:
                    return
            elif isinstance(cur, dict):
                arr = cur.get(key)
                if isinstance(arr, list) and arr:
                    cur = arr[0]
                else:
                    return
            else:
                return
        else:
            if not isinstance(cur, dict) or part not in cur:
                return
            if is_last:
                cur.pop(part, None)
            else:
                cur = cur[part]


def _parse_tag_hierarchy(tags: list[str] | None, path: str, op_detail: dict[str, Any]) -> tuple[str, str, str]:
    """解析三级目录：服务名 / 端类型 / 业务域。"""
    if op_detail.get("x-service"):
        svc = str(op_detail["x-service"])
        side = str(op_detail.get("x-side") or "")
        domain = str(op_detail.get("x-domain") or "")
        if not side and op_detail.get("x-exposure"):
            exp = op_detail["x-exposure"]
            side = "管理端" if "admin" in exp else ("内部接口" if "internal" in exp else "客户端")
        return svc, side or "通用", domain or "默认模块"

    raw_tag = tags[0] if tags else ""
    parts = [p.strip() for p in raw_tag.split("/") if p.strip()]
    if len(parts) >= 3:
        return parts[0], parts[1], "/".join(parts[2:])
    if len(parts) == 2:
        return parts[0], "通用", parts[1]
    if len(parts) == 1:
        return parts[0], "通用", "默认模块"
    # 兜底按路径前缀推断
    segs = [s for s in path.strip("/").split("/") if s]
    svc = segs[2] if len(segs) >= 3 and segs[0] == "api" else (segs[0] if segs else "未分类服务")
    return svc, "通用", "默认模块"


# 同步面板「按端类型过滤」里的三个核心端类型；其余 YAML 端类型（调试运维/开放接口/第三方回调/调用方待确认...）统一归入「其他」
CORE_SIDES = ("客户端", "管理端", "内部接口")
OTHER_SIDE_LABEL = "其他"

# 签名类请求头由 sign_mode 统一处理，不在 securitySchemes 注入逻辑里重复生成
_SIGN_HEADER_NAMES = {"x-app-key", "x-timestamp", "x-nonce", "x-sign"}


def side_matches(side: str, side_filter: set[str] | list[str] | None) -> bool:
    """端类型过滤：空过滤=全部；命中原名；或勾选了「其他」且该端类型不在核心三类里。"""
    flt = set(side_filter or [])
    if not flt:
        return True
    if side in flt:
        return True
    return OTHER_SIDE_LABEL in flt and side not in CORE_SIDES


def _snake_var(name: str) -> str:
    """把 scheme/请求头名转成环境变量名约定：X-Internal-Token -> x_internal_token，AdminServiceBearer -> admin_service_bearer。"""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", str(name))
    return re.sub(r"[^0-9a-zA-Z]+", "_", spaced).strip("_").lower()


def _scheme_kind(scheme: Any) -> str:
    if not isinstance(scheme, dict):
        return "other"
    if scheme.get("type") == "http" and str(scheme.get("scheme", "")).lower() == "bearer":
        return "bearer"
    if scheme.get("type") == "apiKey" and scheme.get("in") == "header" and scheme.get("name"):
        return "header"
    return "other"


def _primary_bearer_scheme(sec_schemes: dict[str, Any] | None) -> str | None:
    """网关登录令牌对应的 bearer scheme：优先 OpenAPI 惯例名 Authorization，否则取第一个 http bearer。"""
    schemes = sec_schemes or {}
    if _scheme_kind(schemes.get("Authorization")) == "bearer":
        return "Authorization"
    for n, s in schemes.items():
        if _scheme_kind(s) == "bearer":
            return str(n)
    return None


def _analyze_security(security: Any) -> dict[str, Any] | None:
    """解析 OpenAPI security 要求。None=未声明；names=引用到的 scheme；anonymous=允许免鉴权（[] 或含 {}）。"""
    if not isinstance(security, list):
        return None
    names: list[str] = []
    anonymous = len(security) == 0
    for req in security:
        if not isinstance(req, dict):
            continue
        if not req:
            anonymous = True
        for n in req.keys():
            if str(n) not in names:
                names.append(str(n))
    return {"names": names, "anonymous": anonymous}


def _is_sign_scheme(scheme: Any) -> bool:
    return _scheme_kind(scheme) == "header" and str(scheme.get("name", "")).lower() in _SIGN_HEADER_NAMES


def _infer_auth_and_sign(
    path: str,
    side: str,
    op_detail: dict[str, Any],
    gw_rules: dict[str, Any],
    security: dict[str, Any] | None = None,
    sec_schemes: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """推断鉴权模式与签名模式。

    优先级：显式 x-auth-mode/x-sign-mode > OpenAPI security/securitySchemes、x-gateway-signature、x-access-path
    > x-gateway-rules 白名单 > 路径前缀兜底（兼容未声明这些字段的老版 YAML）。
    """
    schemes = sec_schemes or {}
    auth_mode = op_detail.get("x-auth-mode")
    sign_mode = op_detail.get("x-sign-mode")
    is_service_only = str(op_detail.get("x-access-path") or "").lower() == "service"

    if not auth_mode and security is not None:
        names = security["names"]
        primary = _primary_bearer_scheme(schemes)
        if not names:
            auth_mode = "none"
        elif primary and primary in names:
            auth_mode = "optional" if security["anonymous"] else "required"
        elif security["anonymous"]:
            auth_mode = "optional"
        elif all(_is_sign_scheme(schemes.get(n)) for n in names):
            auth_mode = "signature"
        elif is_service_only or side == "内部接口":
            auth_mode = "internal"
        else:
            auth_mode = "credential"

    if not auth_mode:
        if is_service_only or side == "内部接口" or not (path.startswith("/api/") or path.startswith("/admin/")):
            auth_mode = "internal"
        elif _matches_any(path, gw_rules.get("authWhiteList") or []):
            auth_mode = "none"
        elif _matches_any(path, gw_rules.get("optionalAuthList") or []):
            auth_mode = "optional"
        else:
            auth_mode = "required"

    if not sign_mode:
        declared_sig = str(op_detail.get("x-gateway-signature") or "").strip().lower()
        if declared_sig in ("app", "openapi", "none"):
            sign_mode = declared_sig
        elif security is not None and any(_is_sign_scheme(schemes.get(n)) for n in security["names"]):
            sign_mode = "openapi"

    if not sign_mode:
        if side in ("内部接口", "管理端") or path.startswith("/admin/") or "/admin/" in path or not path.startswith("/api/"):
            sign_mode = "none"
        elif _matches_any(path, gw_rules.get("signWhiteList") or []):
            sign_mode = "none"
        elif "/openapi/" in path:
            sign_mode = "openapi"
        elif "/mkweb/" in path:
            sign_mode = "none"
        else:
            sign_mode = "app"

    return str(auth_mode), str(sign_mode)


def _infer_safety_tier(method: str, path: str) -> str:
    """初判跨环境安全分级：GET/只读查询类 POST -> read_only，其余写操作 -> isolated_only。"""
    m = method.upper()
    if m in ("GET", "HEAD", "OPTIONS"):
        return "read_only"
    lower = path.lower().rstrip("/")
    if m == "POST" and any(lower.endswith(sfx) for sfx in _READ_ONLY_POST_SUFFIXES):
        return "read_only"
    return "isolated_only"


@dataclass
class ParsedEndpoint:
    operation_key: str
    operation_id: str | None
    method: str
    path: str
    summary: str
    description: str
    service: str
    side: str
    domain: str
    auth_mode: str
    sign_mode: str
    safety_tier: str
    deprecated: bool
    config: dict[str, Any]
    schema_snapshot: dict[str, Any]
    sample_snapshot: dict[str, Any]
    mock_cases: list[dict[str, Any]] = field(default_factory=list)
    x_source: str = ""


@dataclass
class ParsedOpenAPISpec:
    title: str
    version: str
    description: str
    servers: list[dict[str, Any]]
    global_mock_cases: list[dict[str, Any]]
    endpoints: list[ParsedEndpoint]
    service_summary: dict[str, dict[str, Any]]
    spec_hash: str


def parse_openapi_full(raw_content: bytes | str) -> ParsedOpenAPISpec:
    """完整解析 OpenAPI 3.0.3 YAML/JSON，输出结构化接口列表、服务摘要与哈希。"""
    raw_bytes = raw_content.encode("utf-8") if isinstance(raw_content, str) else raw_content
    spec_hash = compute_sha256(raw_bytes)
    text_str = raw_bytes.decode("utf-8", errors="replace")

    try:
        spec = json.loads(text_str)
    except json.JSONDecodeError:
        spec = yaml.load(text_str, Loader=_YAML_LOADER)

    if not isinstance(spec, dict) or not isinstance(spec.get("paths"), dict):
        raise ValueError("未识别到有效的 OpenAPI paths 定义")
    spec = _json_safe(spec)

    info = spec.get("info") or {}
    gw_rules = spec.get("x-gateway-rules") or {}
    injected_lower = {str(h).lower() for h in (gw_rules.get("injectedHeaders") or [])}

    # 仅从 OpenAPI 规范的 x-mock-global-cases 解析通用异常定义，不硬编码
    ext_global = spec.get("x-mock-global-cases")
    if isinstance(ext_global, dict) and isinstance(ext_global.get("cases"), list):
        global_mock_cases = [c for c in ext_global["cases"] if isinstance(c, dict) and c.get("key")]
    elif isinstance(ext_global, list):
        global_mock_cases = [c for c in ext_global if isinstance(c, dict) and c.get("key")]
    else:
        global_mock_cases = []

    # 从 components.securitySchemes 与 components.parameters / x-gateway-rules 解析声明的公共请求头
    comp_params = (spec.get("components") or {}).get("parameters") or {}
    comp_header_defs: dict[str, dict[str, Any]] = {}
    for _, p_def in comp_params.items():
        if isinstance(p_def, dict) and p_def.get("in") == "header" and p_def.get("name"):
            h_name = str(p_def["name"])
            if h_name.lower() in injected_lower:
                continue
            p_sch = _resolve_schema(spec, p_def.get("schema") or {})
            ex_val = p_def.get("example")
            if ex_val is None:
                ex_val = p_sch.get("default") if p_sch.get("default") is not None else p_sch.get("example")
            comp_header_defs[h_name] = {
                "name": h_name,
                "description": str(p_def.get("description") or ""),
                "example": "" if ex_val is None else str(ex_val),
            }

    sec_schemes = (spec.get("components") or {}).get("securitySchemes") or {}
    primary_bearer = _primary_bearer_scheme(sec_schemes)
    has_bearer_scheme = any(
        isinstance(s, dict) and s.get("type") == "http" and str(s.get("scheme", "")).lower() == "bearer"
        for s in sec_schemes.values()
    )
    gw_common_headers: dict[str, str] = {}
    raw_common = gw_rules.get("commonHeaders") or gw_rules.get("requiredHeaders")
    if isinstance(raw_common, dict):
        for hk, hv in raw_common.items():
            if str(hk).lower() not in injected_lower:
                gw_common_headers[str(hk)] = str(hv) if hv is not None else f"{{{{{hk}}}}}"
    elif isinstance(raw_common, list):
        for item in raw_common:
            if isinstance(item, dict) and item.get("name"):
                hk = str(item["name"])
                if hk.lower() not in injected_lower:
                    gw_common_headers[hk] = str(item.get("example") or item.get("value") or f"{{{{{hk}}}}}")
            elif isinstance(item, str) and item.lower() not in injected_lower:
                gw_common_headers[item] = f"{{{{{item}}}}}"

    endpoints: list[ParsedEndpoint] = []

    for path, methods in (spec.get("paths") or {}).items():
        if not isinstance(methods, dict):
            continue
        path_level_params = methods.get("parameters") or []
        for method, detail in methods.items():
            m_upper = method.upper()
            if m_upper not in HTTP_METHODS or not isinstance(detail, dict):
                continue

            operation_key = f"{m_upper} {path}"
            operation_id = detail.get("operationId")
            summary = str(detail.get("summary") or operation_id or path).strip()[:200]
            description = str(detail.get("description") or "").strip()
            service, side, domain = _parse_tag_hierarchy(detail.get("tags"), path, detail)
            op_security = detail["security"] if "security" in detail else spec.get("security")
            sec_info = _analyze_security(op_security)
            auth_mode, sign_mode = _infer_auth_and_sign(
                path, side, detail, gw_rules, security=sec_info, sec_schemes=sec_schemes,
            )
            safety_tier = _infer_safety_tier(m_upper, path)
            deprecated = bool(detail.get("deprecated", False))

            # 合并 path 级与 operation 级参数
            raw_params = list(path_level_params) + list(detail.get("parameters") or [])
            path_params_sample: dict[str, str] = {}
            query_params_sample: dict[str, str] = {}
            header_params_sample: dict[str, str] = {}
            schema_params: dict[str, dict[str, Any]] = {}
            schema_headers: dict[str, dict[str, Any]] = {}

            for p in raw_params:
                rp = _resolve_schema(spec, p) if isinstance(p, dict) else {}
                name = rp.get("name")
                loc = rp.get("in")
                if not name or not loc:
                    continue
                if loc == "header" and (
                    rp.get("x-injected") is True
                    or rp.get("x-gateway-injected") is True
                    or name.lower() in injected_lower
                ):
                    # 过滤网关注入头（X-User-Id 等），防止客户端误传
                    continue
                p_schema = _resolve_schema(spec, rp.get("schema") or {})
                val = rp.get("example") if rp.get("example") is not None else _sample_for_primitive(p_schema)
                str_val = "" if val is None else str(val)
                meta = {
                    "type": p_schema.get("type") or "string",
                    "format": p_schema.get("format"),
                    "required": bool(rp.get("required", False)),
                    "enum": p_schema.get("enum"),
                    "description": rp.get("description"),
                    "example": str_val,
                }
                if loc == "path":
                    path_params_sample[name] = str_val or "1"
                elif loc == "query":
                    query_params_sample[name] = str_val
                    schema_params[name] = meta
                elif loc == "header":
                    # 签名类头在单接口 parameters 里被 $ref 引用时同样映射到动态变量占位符
                    _sign_vars = {
                        "x-app-key": "{{app_key}}",
                        "x-timestamp": "{{xtimestamp}}",
                        "x-nonce": "{{xnonce}}",
                        "x-sign": "{{xsign}}",
                    }
                    header_params_sample[name] = _sign_vars.get(name.lower(), str_val)
                    schema_headers[name] = meta

            # 严格按 OpenAPI 规范（securitySchemes / x-gateway-rules / operation parameters / sign_mode）组装请求头
            # 注意：components.parameters 是供 $ref 引用的可复用定义库，不能无差别复制到每个接口
            headers: dict[str, str] = {}
            if auth_mode == "required" and has_bearer_scheme:
                headers["Authorization"] = "Bearer {{auth_token}}"
            _SIGN_VAR_MAP = {
                "x-app-key": ("X-App-Key", "{{app_key}}"),
                "x-timestamp": ("X-Timestamp", "{{xtimestamp}}"),
                "x-nonce": ("X-Nonce", "{{xnonce}}"),
                "x-sign": ("X-Sign", "{{xsign}}"),
            }
            for hk, hv in gw_common_headers.items():
                headers.setdefault(hk, hv)
            for hk, hv in header_params_sample.items():
                headers.setdefault(hk, hv)
            if sign_mode in ("app", "openapi"):
                lower_hdrs = {k.lower() for k in headers}
                for sk_lower, (canon_k, var_val) in _SIGN_VAR_MAP.items():
                    if sk_lower not in lower_hdrs:
                        headers[canon_k] = var_val
            # 按 securitySchemes 声明补齐非网关登录令牌的鉴权头（如服务间 X-Internal-Token）：变量名按头名 snake_case 约定，
            # 不硬编码任何业务头；环境里配置同名变量即可替换。允许匿名访问的接口不强加
            if sec_info and sec_info["names"] and not sec_info["anonymous"]:
                lower_keys = {k.lower() for k in headers}
                for sname in sec_info["names"]:
                    scheme = sec_schemes.get(sname)
                    kind = _scheme_kind(scheme)
                    if kind == "bearer" and sname != primary_bearer and "authorization" not in lower_keys:
                        headers["Authorization"] = "Bearer {{" + _snake_var(sname) + "}}"
                        lower_keys.add("authorization")
                    elif kind == "header":
                        hn = str(scheme["name"])
                        if hn.lower() in _SIGN_HEADER_NAMES or hn.lower() in injected_lower or hn.lower() in lower_keys:
                            continue
                        headers[hn] = str(scheme.get("example") or "{{" + _snake_var(hn) + "}}")
                        lower_keys.add(hn.lower())

            # 替换路径参数占位符并拼接 {{base_url}} 前缀，兼顾 UI 可读性与切环境执行
            concrete_url = path
            for pk, pv in path_params_sample.items():
                concrete_url = concrete_url.replace(f"{{{pk}}}", pv)
            if not concrete_url.startswith(("http://", "https://", "{{")):
                concrete_url = "{{base_url}}" + (concrete_url if concrete_url.startswith("/") else "/" + concrete_url)

            # 解析 requestBody
            rb = detail.get("requestBody") or {}
            rb_content = rb.get("content") or {} if isinstance(rb, dict) else {}
            body_type = "none"
            body_value: Any = ""
            body_schema_fields: dict[str, dict[str, Any]] = {}
            body_sample_obj: Any = None

            if "application/json" in rb_content:
                body_type = "json"
                j_schema = (rb_content["application/json"] or {}).get("schema") or {}
                body_sample_obj = _build_sample_value(spec, j_schema)
                if body_sample_obj is None:
                    body_sample_obj = {}
                body_value = json.dumps(body_sample_obj, ensure_ascii=False, indent=2)
                body_schema_fields = _flatten_schema_fields(spec, j_schema)
            elif "multipart/form-data" in rb_content:
                body_type = "multipart"
                m_schema = (rb_content["multipart/form-data"] or {}).get("schema") or {}
                resolved_m = _resolve_schema(spec, m_schema)
                form_body: dict[str, str] = {}
                for fk, fv in (resolved_m.get("properties") or {}).items():
                    rfv = _resolve_schema(spec, fv)
                    if rfv.get("format") == "binary":
                        continue
                    fval = _sample_for_primitive(rfv)
                    form_body[fk] = "" if fval is None else str(fval)
                body_value = form_body
                body_sample_obj = form_body
                body_schema_fields = _flatten_schema_fields(spec, m_schema)
            elif "application/x-www-form-urlencoded" in rb_content:
                body_type = "form"
                f_schema = (rb_content["application/x-www-form-urlencoded"] or {}).get("schema") or {}
                body_sample_obj = _build_sample_value(spec, f_schema) or {}
                body_value = {str(k): "" if v is None else str(v) for k, v in (body_sample_obj.items() if isinstance(body_sample_obj, dict) else [])}
                body_schema_fields = _flatten_schema_fields(spec, f_schema)

            # 响应 200 示例
            resp_200 = (detail.get("responses") or {}).get("200") or {}
            resp_200_json = ((resp_200.get("content") or {}).get("application/json") or {}).get("schema")
            response_examples: list[dict[str, Any]] = []
            if resp_200_json:
                resp_sample = _build_sample_value(spec, resp_200_json)
                if resp_sample is not None:
                    response_examples.append({
                        "name": "200 成功示例",
                        "code": 200,
                        "body": json.dumps(resp_sample, ensure_ascii=False, indent=2),
                    })

            # 默认断言（从 responses 声明的 2xx 状态码及 Schema code 示例动态解析）
            resp_map = detail.get("responses") or {}
            success_http_codes = [str(k) for k in resp_map.keys() if str(k).isdigit() and str(k).startswith("2")]
            expected_http = success_http_codes[0] if success_http_codes else "200"
            assertions: list[dict[str, Any]] = [
                {"assertion_type": "status_code", "path": None, "operator": "eq", "expected": expected_http},
            ]
            if resp_200_json:
                r200_resolved = _resolve_schema(spec, resp_200_json)
                props = r200_resolved.get("properties")
                if isinstance(props, dict) and "code" in props:
                    code_prop = _resolve_schema(spec, props["code"])
                    exp_code = code_prop.get("example") if code_prop.get("example") is not None else code_prop.get("default")
                    if exp_code is not None:
                        assertions.append(
                            {"assertion_type": "jsonpath", "path": "$.code", "operator": "eq", "expected": str(exp_code)}
                        )

            # 专属业务异常 x-mock-cases
            raw_mock_cases = detail.get("x-mock-cases") or []
            mock_cases: list[dict[str, Any]] = []
            for mc in raw_mock_cases:
                if isinstance(mc, dict) and mc.get("case"):
                    mock_cases.append({
                        "case": str(mc["case"]),
                        "code": mc.get("code"),
                        "message": mc.get("message") or "",
                        "status": int(mc.get("status") or 200),
                        "when": mc.get("when"),
                    })

            config: dict[str, Any] = {
                "method": m_upper,
                "url": concrete_url,
                "headers": headers,
                "params": query_params_sample,
                "body_type": body_type,
                "body": body_value,
                "assertions": assertions,
            }
            if response_examples:
                config["response_examples"] = response_examples

            schema_snapshot = {
                "method": m_upper,
                "path": path,
                "body_type": body_type,
                "auth_mode": auth_mode,
                "sign_mode": sign_mode,
                "deprecated": deprecated,
                "headers": schema_headers,
                "params": schema_params,
                "body_fields": body_schema_fields,
                "mock_cases": mock_cases,
            }
            sample_snapshot = {
                "url": concrete_url,
                "headers": headers,
                "params": query_params_sample,
                "body_type": body_type,
                "body_flat": _flatten_json_values(body_sample_obj) if body_type == "json" else (
                    dict(body_sample_obj) if isinstance(body_sample_obj, dict) else {}
                ),
                "body_raw": body_value,
            }

            endpoints.append(
                ParsedEndpoint(
                    operation_key=operation_key,
                    operation_id=operation_id,
                    method=m_upper,
                    path=path,
                    summary=summary,
                    description=description,
                    service=service,
                    side=side,
                    domain=domain,
                    auth_mode=auth_mode,
                    sign_mode=sign_mode,
                    safety_tier=safety_tier,
                    deprecated=deprecated,
                    config=config,
                    schema_snapshot=schema_snapshot,
                    sample_snapshot=sample_snapshot,
                    mock_cases=mock_cases,
                    x_source=str(detail.get("x-source") or ""),
                )
            )

    # 按服务聚合统计 & 服务级 Hash（用于按服务精准去噪）
    by_svc: dict[str, list[ParsedEndpoint]] = {}
    for ep in endpoints:
        by_svc.setdefault(ep.service, []).append(ep)

    service_summary: dict[str, dict[str, Any]] = {}
    for svc, svc_eps in sorted(by_svc.items(), key=lambda kv: kv[0]):
        canonical_payload = [
            {
                "k": e.operation_key,
                "s": e.schema_snapshot,
            }
            for e in sorted(svc_eps, key=lambda x: x.operation_key)
        ]
        svc_hash = compute_sha256(json.dumps(canonical_payload, sort_keys=True, ensure_ascii=False))
        sides_count: dict[str, int] = {}
        domains_count: dict[str, int] = {}
        mock_biz_count = 0
        for e in svc_eps:
            sides_count[e.side] = sides_count.get(e.side, 0) + 1
            domains_count[e.domain] = domains_count.get(e.domain, 0) + 1
            if e.mock_cases:
                mock_biz_count += 1
        service_summary[svc] = {
            "count": len(svc_eps),
            "hash": svc_hash,
            "sides": sides_count,
            "domains": domains_count,
            "mock_biz_endpoint_count": mock_biz_count,
        }

    return ParsedOpenAPISpec(
        title=str(info.get("title") or "OpenAPI Spec"),
        version=str(info.get("version") or "1.0.0"),
        description=str(info.get("description") or ""),
        servers=spec.get("servers") or [],
        global_mock_cases=global_mock_cases,
        endpoints=endpoints,
        service_summary=service_summary,
        spec_hash=spec_hash,
    )


def build_mock_variant_config(
    base_config: dict[str, Any],
    case_key: str,
    expected_code: Any = 200,
    expected_http_status: int = 200,
    header_name: str = "X-Mock-Case",
) -> dict[str, Any]:
    """基于正向基准 config 派生带 X-Mock-Case 头的异常配置与断言。"""
    cfg = copy.deepcopy(base_config or {})
    headers = dict(cfg.get("headers") or {})
    headers[header_name] = str(case_key)
    cfg["headers"] = headers
    assertions = [
        {"assertion_type": "status_code", "path": None, "operator": "eq", "expected": str(expected_http_status)},
    ]
    if expected_code is not None:
        assertions.append(
            {"assertion_type": "jsonpath", "path": "$.code", "operator": "eq", "expected": str(expected_code)}
        )
    cfg["assertions"] = assertions
    return cfg


def _is_customized(local_val: Any, base_val: Any) -> bool:
    """判断某个字段是否被测试改成了真实测试数据或 {{var}} 变量。"""
    if isinstance(local_val, str) and _VAR_RE.search(local_val):
        return True
    return local_val != base_val


def _parse_local_body_flat(config: dict[str, Any]) -> tuple[dict[str, Any], Any]:
    btype = config.get("body_type") or "none"
    body = config.get("body")
    if btype == "json":
        if isinstance(body, str) and body.strip():
            try:
                parsed = json.loads(body)
                return _flatten_json_values(parsed), parsed
            except Exception:
                return {}, None
        if isinstance(body, (dict, list)):
            return _flatten_json_values(body), body
        return {}, None
    if isinstance(body, dict):
        return dict(body), body
    return {}, body


def _diff_field_group(
    location: str,
    base_schema: dict[str, dict[str, Any]],
    remote_schema: dict[str, dict[str, Any]],
    base_samples: dict[str, Any],
    remote_samples: dict[str, Any],
    local_values: dict[str, Any],
) -> list[dict[str, Any]]:
    """对一组字段（params / headers / body）执行三方字段级 Diff。"""
    diffs: list[dict[str, Any]] = []
    all_keys = sorted(set(base_schema.keys()) | set(remote_schema.keys()))

    for key in all_keys:
        in_base = key in base_schema
        in_remote = key in remote_schema
        in_local = key in local_values
        b_meta = base_schema.get(key) or {}
        r_meta = remote_schema.get(key) or {}
        b_val = base_samples.get(key, b_meta.get("example"))
        r_val = remote_samples.get(key, r_meta.get("example"))
        l_val = local_values.get(key)

        if not in_base and in_remote:
            # 新增字段
            if in_local:
                diffs.append({
                    "location": location,
                    "field": key,
                    "change_type": "added",
                    "breaking": bool(r_meta.get("required")),
                    "local_customized": True,
                    "base_value": None,
                    "remote_value": r_val,
                    "local_value": l_val,
                    "remote_meta": r_meta,
                    "default_action": "keep_local",
                    "reason": "远端新增字段（本地已手工添加，默认保留本地值）",
                })
            else:
                diffs.append({
                    "location": location,
                    "field": key,
                    "change_type": "added",
                    "breaking": bool(r_meta.get("required")),
                    "local_customized": False,
                    "base_value": None,
                    "remote_value": r_val,
                    "local_value": None,
                    "remote_meta": r_meta,
                    "default_action": "apply_remote",
                    "reason": "远端新增必填字段" if r_meta.get("required") else "远端新增字段",
                })
            continue

        if in_base and not in_remote:
            # 远端移除字段
            customized = in_local and _is_customized(l_val, b_val)
            diffs.append({
                "location": location,
                "field": key,
                "change_type": "removed",
                "breaking": True,
                "local_customized": customized,
                "base_value": b_val,
                "remote_value": None,
                "local_value": l_val if in_local else None,
                "base_meta": b_meta,
                "default_action": "keep_local" if customized else "apply_remove",
                "reason": "远端已删除该字段（本地已配置真实数据/变量，默认保留待确认）" if customized else "远端已删除该字段",
            })
            continue

        # Base 与 Remote 都存在：检查 Schema 结构变更
        type_changed = b_meta.get("type") != r_meta.get("type")
        req_changed = bool(b_meta.get("required")) != bool(r_meta.get("required"))
        enum_changed = (b_meta.get("enum") or None) != (r_meta.get("enum") or None)
        customized = in_local and _is_customized(l_val, b_val)

        if type_changed or req_changed or enum_changed:
            reasons = []
            if type_changed:
                reasons.append(f"类型变更: {b_meta.get('type')} → {r_meta.get('type')}")
            if req_changed:
                reasons.append("变为必填" if r_meta.get("required") else "变为选填")
            if enum_changed:
                reasons.append("枚举值变更")
            diffs.append({
                "location": location,
                "field": key,
                "change_type": "schema_changed",
                "breaking": type_changed or (req_changed and bool(r_meta.get("required"))) or enum_changed,
                "local_customized": customized,
                "base_value": b_val,
                "remote_value": r_val,
                "local_value": l_val if in_local else None,
                "base_meta": b_meta,
                "remote_meta": r_meta,
                "default_action": "keep_local" if customized else "apply_remote",
                "reason": "；".join(reasons) + ("（本地已定制真实值，默认保留）" if customized else ""),
            })
        elif r_val != b_val:
            # 仅示例值变化
            diffs.append({
                "location": location,
                "field": key,
                "change_type": "sample_updated",
                "breaking": False,
                "local_customized": customized,
                "base_value": b_val,
                "remote_value": r_val,
                "local_value": l_val if in_local else None,
                "remote_meta": r_meta,
                "default_action": "keep_local" if customized else "apply_remote",
                "reason": "远端示例值更新（本地已改为真实数据/变量，默认锁定保留）" if customized else "远端示例值更新",
            })

    return diffs


def compute_three_way_diff(
    remote_endpoints: list[ParsedEndpoint],
    bindings_with_assets: list[tuple[Any, Any]],
    subscribed_services: list[str] | None = None,
    subscribed_sides: list[str] | None = None,
    subscribed_domains: list[str] | None = None,
    subscribed_requirement_ids: list[str] | None = None,
    subscribed_operation_keys: list[str] | None = None,
    portal_requirements: list[dict[str, Any]] | None = None,
    scope_mode: str | None = None,
) -> tuple[dict[str, int], list[dict[str, Any]]]:
    """
    计算三方差异：Base(binding) vs Remote(parsed spec) vs Local(ApiAsset.config)。
    明确范围规则：
    - 「按服务」订阅：新增范围 = subscribed_services (+ domains / subscribed_sides)；
    - 「按需求」订阅：新增范围 = subscribed_requirement_ids 对应需求内的活跃接口 + subscribed_operation_keys；
    - 已绑定本地接口：对照全量远端规范 remote_all_map 检测变更与真实下线，不因未选某服务/端类型误判废弃。
    返回 (summary_counts, diff_items)。
    """
    svc_filter = set(subscribed_services or [])
    side_filter = set(subscribed_sides or [])
    domain_filter = set(subscribed_domains or [])
    req_id_set = set(subscribed_requirement_ids or [])
    req_op_keys = set(subscribed_operation_keys or [])

    if req_id_set and portal_requirements:
        for req in portal_requirements:
            if not isinstance(req, dict) or req.get("id") not in req_id_set:
                continue
            for op in req.get("operations") or []:
                ok = op.get("operation_key")
                if ok and op.get("change") != "removed":
                    req_op_keys.add(ok)

    remote_all_map: dict[str, ParsedEndpoint] = {}
    remote_map: dict[str, ParsedEndpoint] = {}
    has_explicit_scope = bool(svc_filter or req_id_set or req_op_keys)
    for ep in remote_endpoints:
        remote_all_map[ep.operation_key] = ep
        if scope_mode == "bound_only":
            continue
        if has_explicit_scope:
            in_service_scope = (
                bool(svc_filter)
                and ep.service in svc_filter
                and (not domain_filter or ep.domain in domain_filter)
                and (not side_filter or side_matches(ep.side, side_filter))
            )
            in_req_scope = bool(req_op_keys) and (ep.operation_key in req_op_keys)
            if not (in_service_scope or in_req_scope):
                continue
        else:
            if side_filter and not side_matches(ep.side, side_filter):
                continue
        remote_map[ep.operation_key] = ep

    # 仅比对正向基线资产（case_variant == "positive_200"）
    local_map: dict[str, tuple[Any, Any]] = {}
    for binding, asset in bindings_with_assets:
        if binding.case_variant == "positive_200":
            local_map[binding.operation_key] = (binding, asset)

    diff_items: list[dict[str, Any]] = []
    summary = {"added": 0, "modified": 0, "deprecated": 0, "breaking": 0, "unchanged": 0}

    # 1. 新增 & 修改（新增受明确订阅范围约束；已绑定资产只要仍在远端规范中即检测变更）
    for op_key, remote_ep in sorted(remote_map.items(), key=lambda kv: (kv[1].service, kv[0])):
        if op_key not in local_map:
            summary["added"] += 1
            diff_items.append({
                "operation_key": op_key,
                "service": remote_ep.service,
                "side": remote_ep.side,
                "domain": remote_ep.domain,
                "method": remote_ep.method,
                "path": remote_ep.path,
                "summary": remote_ep.summary,
                "change_type": "added",
                "breaking": False,
                "asset_id": None,
                "safety_tier": remote_ep.safety_tier,
                "field_diffs": [],
                "default_action": "import_new",
                "remote_config": remote_ep.config,
                "remote_schema_snapshot": remote_ep.schema_snapshot,
                "remote_sample_snapshot": remote_ep.sample_snapshot,
                "remote_mock_cases": remote_ep.mock_cases,
                "remote_auth_mode": remote_ep.auth_mode,
                "remote_sign_mode": remote_ep.sign_mode,
                "operation_id": remote_ep.operation_id,
                "description": remote_ep.description,
            })
            continue

    for op_key, (binding, asset) in sorted(local_map.items(), key=lambda kv: kv[0]):
        remote_ep = remote_all_map.get(op_key)
        if not remote_ep:
            continue
        base_schema = binding.base_schema_snapshot or {}
        base_sample = binding.base_sample_snapshot or {}
        local_cfg = asset.config or {}

        local_body_flat, _ = _parse_local_body_flat(local_cfg)

        field_diffs: list[dict[str, Any]] = []
        field_diffs.extend(
            _diff_field_group(
                "params",
                base_schema.get("params") or {},
                remote_ep.schema_snapshot.get("params") or {},
                base_sample.get("params") or {},
                remote_ep.sample_snapshot.get("params") or {},
                local_cfg.get("params") or {},
            )
        )
        field_diffs.extend(
            _diff_field_group(
                "headers",
                base_schema.get("headers") or {},
                remote_ep.schema_snapshot.get("headers") or {},
                base_sample.get("headers") or {},
                remote_ep.sample_snapshot.get("headers") or {},
                local_cfg.get("headers") or {},
            )
        )
        field_diffs.extend(
            _diff_field_group(
                "body",
                base_schema.get("body_fields") or {},
                remote_ep.schema_snapshot.get("body_fields") or {},
                base_sample.get("body_flat") or {},
                remote_ep.sample_snapshot.get("body_flat") or {},
                local_body_flat,
            )
        )

        # 检查 body_type / auth_mode / mock_cases 变化
        meta_changes: list[str] = []
        is_breaking = any(fd.get("breaking") for fd in field_diffs)
        if base_schema.get("body_type") != remote_ep.schema_snapshot.get("body_type"):
            meta_changes.append(f"请求体类型变更: {base_schema.get('body_type')} → {remote_ep.schema_snapshot.get('body_type')}")
            is_breaking = True
        if base_schema.get("auth_mode") != remote_ep.auth_mode:
            meta_changes.append(f"鉴权模式变更: {base_schema.get('auth_mode')} → {remote_ep.auth_mode}")
            is_breaking = True
        if (binding.mock_cases or []) != (remote_ep.mock_cases or []):
            meta_changes.append(f"专属业务异常变更 ({len(binding.mock_cases or [])} → {len(remote_ep.mock_cases or [])})")
        if remote_ep.deprecated and not binding.is_deprecated:
            meta_changes.append("远端标记为已废弃 (deprecated)")

        if not field_diffs and not meta_changes:
            summary["unchanged"] += 1
            continue

        summary["modified"] += 1
        if is_breaking:
            summary["breaking"] += 1

        diff_items.append({
            "operation_key": op_key,
            "service": remote_ep.service,
            "side": remote_ep.side,
            "domain": remote_ep.domain,
            "method": remote_ep.method,
            "path": remote_ep.path,
            "summary": remote_ep.summary,
            "change_type": "modified",
            "breaking": is_breaking,
            "asset_id": str(asset.id),
            "asset_name": asset.name,
            "safety_tier": binding.safety_tier,
            "meta_changes": meta_changes,
            "field_diffs": field_diffs,
            "customized_field_count": sum(1 for fd in field_diffs if fd.get("local_customized")),
            "default_action": "merge_safe",
            "remote_config": remote_ep.config,
            "remote_schema_snapshot": remote_ep.schema_snapshot,
            "remote_sample_snapshot": remote_ep.sample_snapshot,
            "remote_mock_cases": remote_ep.mock_cases,
            "remote_auth_mode": remote_ep.auth_mode,
            "remote_sign_mode": remote_ep.sign_mode,
            "operation_id": remote_ep.operation_id,
            "description": remote_ep.description,
        })

    # 2. 废弃/移除（本地已绑定接口，仅当远端全量规范 remote_all_map 中真的已不存在时才标废弃）
    for op_key, (binding, asset) in sorted(local_map.items(), key=lambda kv: kv[0]):
        if op_key not in remote_all_map and not binding.is_deprecated:
            summary["deprecated"] += 1
            summary["breaking"] += 1
            diff_items.append({
                "operation_key": op_key,
                "service": binding.service_name,
                "side": binding.side,
                "domain": binding.domain,
                "method": (asset.config or {}).get("method") or op_key.split(" ", 1)[0],
                "path": op_key.split(" ", 1)[1] if " " in op_key else op_key,
                "summary": asset.name,
                "change_type": "deprecated",
                "breaking": True,
                "asset_id": str(asset.id),
                "asset_name": asset.name,
                "safety_tier": binding.safety_tier,
                "field_diffs": [],
                "default_action": "mark_deprecated",
            })

    return summary, diff_items


def apply_safe_merge_to_config(
    local_config: dict[str, Any],
    diff_item: dict[str, Any],
    mode: str = "merge_safe",
    field_decisions: dict[str, str] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """
    执行非破坏性三方合并，返回 (new_config, applied_field_diffs)。
    - 始终保留本地 pre_script / post_script / extractors / assertions / remark
    - mode == "merge_safe": 按字段决策合并，锁定保护本地真实数据
    - mode == "overwrite_sample": 用远端新示例重置 params/headers/body（依然保留本地脚本/提取器/断言！）
    """
    new_cfg = copy.deepcopy(local_config or {})
    remote_cfg = diff_item.get("remote_config") or {}
    applied_diffs: list[dict[str, Any]] = []

    if mode == "overwrite_sample":
        new_cfg["method"] = remote_cfg.get("method", new_cfg.get("method"))
        new_cfg["headers"] = copy.deepcopy(remote_cfg.get("headers") or {})
        new_cfg["params"] = copy.deepcopy(remote_cfg.get("params") or {})
        new_cfg["body_type"] = remote_cfg.get("body_type", new_cfg.get("body_type"))
        new_cfg["body"] = copy.deepcopy(remote_cfg.get("body"))
        if remote_cfg.get("response_examples"):
            new_cfg["response_examples"] = copy.deepcopy(remote_cfg["response_examples"])
        return new_cfg, list(diff_item.get("field_diffs") or [])

    # 安全逐字段合并
    decisions = field_decisions or {}
    params = dict(new_cfg.get("params") or {})
    headers = dict(new_cfg.get("headers") or {})
    body_type = new_cfg.get("body_type") or remote_cfg.get("body_type") or "none"
    _, parsed_body = _parse_local_body_flat(new_cfg)
    if body_type == "json" and parsed_body is None:
        parsed_body = {}
    elif body_type in ("form", "multipart") and not isinstance(parsed_body, dict):
        parsed_body = {}

    body_touched = False
    for fd in diff_item.get("field_diffs") or []:
        loc = fd["location"]
        fld = fd["field"]
        decision_key = f"{loc}:{fld}"
        action = decisions.get(decision_key) or fd.get("default_action") or "keep_local"
        if action == "keep_local":
            continue

        if loc == "params":
            if action == "apply_remove":
                params.pop(fld, None)
            elif action == "apply_remote":
                params[fld] = "" if fd.get("remote_value") is None else str(fd["remote_value"])
            applied_diffs.append({**fd, "applied_action": action})
        elif loc == "headers":
            if action == "apply_remove":
                headers.pop(fld, None)
            elif action == "apply_remote":
                headers[fld] = "" if fd.get("remote_value") is None else str(fd["remote_value"])
            applied_diffs.append({**fd, "applied_action": action})
        elif loc == "body":
            body_touched = True
            if action == "apply_remove":
                _delete_nested_value(parsed_body, fld)
            elif action == "apply_remote":
                val = fd.get("remote_value")
                if body_type in ("form", "multipart"):
                    parsed_body[fld] = "" if val is None else str(val)
                else:
                    parsed_body = _set_nested_value(parsed_body, fld, val)
            applied_diffs.append({**fd, "applied_action": action})

    new_cfg["params"] = params
    new_cfg["headers"] = headers
    if body_touched:
        new_cfg["body_type"] = body_type
        if body_type == "json":
            new_cfg["body"] = json.dumps(parsed_body, ensure_ascii=False, indent=2)
        else:
            new_cfg["body"] = parsed_body
    if remote_cfg.get("response_examples"):
        new_cfg["response_examples"] = copy.deepcopy(remote_cfg["response_examples"])

    return new_cfg, applied_diffs


def compare_two_specs(
    spec_from: ParsedOpenAPISpec,
    spec_to: ParsedOpenAPISpec,
    service_filter: str | None = None,
) -> dict[str, Any]:
    """任意两个历史规范版本之间的演进对比（vA <-> vB）。"""
    from_map = {
        e.operation_key: e
        for e in spec_from.endpoints
        if not service_filter or e.service == service_filter
    }
    to_map = {
        e.operation_key: e
        for e in spec_to.endpoints
        if not service_filter or e.service == service_filter
    }

    added = []
    removed = []
    modified = []

    for k, ep in sorted(to_map.items()):
        if k not in from_map:
            added.append({
                "operation_key": k,
                "service": ep.service,
                "side": ep.side,
                "domain": ep.domain,
                "summary": ep.summary,
                "method": ep.method,
                "path": ep.path,
            })
        else:
            old_ep = from_map[k]
            fdiffs = []
            for loc, skey in (("params", "params"), ("headers", "headers"), ("body", "body_fields")):
                fdiffs.extend(
                    _diff_field_group(
                        loc,
                        old_ep.schema_snapshot.get(skey) or {},
                        ep.schema_snapshot.get(skey) or {},
                        {},
                        {},
                        {},
                    )
                )
            meta_changes = []
            if old_ep.auth_mode != ep.auth_mode:
                meta_changes.append(f"鉴权: {old_ep.auth_mode} → {ep.auth_mode}")
            if (old_ep.mock_cases or []) != (ep.mock_cases or []):
                meta_changes.append(f"业务异常数: {len(old_ep.mock_cases or [])} → {len(ep.mock_cases or [])}")
            if fdiffs or meta_changes:
                modified.append({
                    "operation_key": k,
                    "service": ep.service,
                    "side": ep.side,
                    "domain": ep.domain,
                    "summary": ep.summary,
                    "method": ep.method,
                    "path": ep.path,
                    "breaking": any(d.get("breaking") for d in fdiffs),
                    "meta_changes": meta_changes,
                    "field_diffs": fdiffs,
                })

    for k, old_ep in sorted(from_map.items()):
        if k not in to_map:
            removed.append({
                "operation_key": k,
                "service": old_ep.service,
                "side": old_ep.side,
                "domain": old_ep.domain,
                "summary": old_ep.summary,
                "method": old_ep.method,
                "path": old_ep.path,
            })

    return {
        "summary": {
            "added": len(added),
            "modified": len(modified),
            "removed": len(removed),
            "breaking": len(removed) + sum(1 for m in modified if m["breaking"]),
        },
        "added": added,
        "modified": modified,
        "removed": removed,
    }
