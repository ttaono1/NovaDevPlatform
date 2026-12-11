"""
接口资产唯一指纹 (operation_key) 与多需求关联 (requirement_refs) 公共工具

1. operation_key：
   - 同步来源：直接记录 OpenAPI 原始模板（如 `POST /api/v1/orders/{orderId}/cancel`），
     后续测试人员在 config.url 里把 {orderId} 改成真实值或 {{变量}} 时保持不变。
   - 手工来源：从 protocol_type + config.method + 剥离域名/变量前缀与 query 后的路径生成。
2. requirement_refs：
   - JSONB 数组 `[{"id", "title", "change_type", "source", "archived"}]`
   - 按 id 幂等去重；合入基线/同步刷新时保留 manual 人工项并并集合并 sync 项。
"""

from __future__ import annotations

import hashlib
import re
from typing import Any


_URL_PREFIX_RE = re.compile(r"^(?:\{\{[^}]+\}\}|https?://[^/]+)", re.IGNORECASE)


def normalize_operation_key_from_config(protocol_type: Any, config: dict[str, Any] | None) -> str | None:
    """从接口配置推导规范化 operation_key（用于手工接口或无显式 operation_key 的历史资产兜底）。"""
    proto = str(getattr(protocol_type, "value", protocol_type) or "http").lower()
    if proto != "http" or not isinstance(config, dict):
        return None
    raw_url = str(config.get("url") or "").strip()
    if not raw_url:
        return None
    method = str(config.get("method") or "GET").strip().upper()
    path = _URL_PREFIX_RE.sub("", raw_url)
    path = path.split("?", 1)[0].split("#", 1)[0].strip()
    if not path:
        path = "/"
    if not path.startswith("/"):
        path = "/" + path
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    return f"{method} {path}"[:300]


def _is_path_placeholder(seg: str) -> bool:
    s = seg.strip()
    return (s.startswith("{") and s.endswith("}")) or s.startswith(":")


def operation_key_matches_config(
    operation_key: str | None,
    protocol_type: Any,
    config: dict[str, Any] | None,
) -> bool:
    """
    判断当前 config (method + url) 的路由结构是否仍与原始 operation_key 匹配：
    - 仅把路径变量（如 `{orderId}`）替换成真实值 `998877` 或 `{{order_id}}`，静态路径段一致 -> True（保留原模板 operation_key）；
    - 修改了请求方法或静态路径段（如复制老接口当模板改成 `/refunds/apply`）-> False（未绑定同步源资产自动重算为新接口指纹）。
    """
    op = (operation_key or "").strip()
    if not op:
        return False
    cfg_key = normalize_operation_key_from_config(protocol_type, config)
    if not cfg_key:
        return True
    op_parts = op.split(None, 1)
    cfg_parts = cfg_key.split(None, 1)
    if len(op_parts) != 2 or len(cfg_parts) != 2:
        return op == cfg_key
    op_method, op_path = op_parts[0].upper(), op_parts[1]
    cfg_method, cfg_path = cfg_parts[0].upper(), cfg_parts[1]
    if op_method != cfg_method:
        return False
    op_segs = [s for s in op_path.strip("/").split("/") if s]
    cfg_segs = [s for s in cfg_path.strip("/").split("/") if s]
    if len(op_segs) != len(cfg_segs):
        return False
    for os_seg, cs_seg in zip(op_segs, cfg_segs):
        if _is_path_placeholder(os_seg):
            if not cs_seg:
                return False
        elif os_seg != cs_seg:
            return False
    return True


def make_manual_requirement_id(title: str) -> str:
    digest = hashlib.sha1(title.strip().lower().encode("utf-8")).hexdigest()[:12]
    return f"manual:{digest}"


def normalize_requirement_refs(raw_refs: Any) -> list[dict[str, Any]]:
    """规范化并按 id 去重 requirement_refs 列表。"""
    if not isinstance(raw_refs, list):
        return []
    by_id: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for item in raw_refs:
        if isinstance(item, str):
            title = item.strip()
            if not title:
                continue
            rid = make_manual_requirement_id(title)
            entry = {
                "id": rid,
                "title": title[:160],
                "change_type": "ref",
                "source": "manual",
                "archived": False,
            }
        elif isinstance(item, dict):
            title = str(item.get("title") or "").strip()
            rid = str(item.get("id") or "").strip()
            if not rid and not title:
                continue
            if not rid:
                rid = make_manual_requirement_id(title)
            if not title:
                title = rid
            ct = str(item.get("change_type") or "ref").strip().lower()
            if ct not in ("add", "modify", "ref"):
                ct = "ref"
            src = str(item.get("source") or "manual").strip().lower()
            if src not in ("sync", "manual"):
                src = "manual"
            entry = {
                "id": rid[:120],
                "title": title[:160],
                "change_type": ct,
                "source": src,
                "archived": bool(item.get("archived", False)),
            }
        else:
            continue

        if rid not in by_id:
            order.append(rid)
        by_id[rid] = entry
    return [by_id[k] for k in order]


def merge_requirement_refs(
    existing: Any,
    incoming: Any,
) -> list[dict[str, Any]]:
    """
    合并两组 requirement_refs（并集去重，保留 manual 人工项，相同 id 更新 title/change_type/archived）。
    """
    base_list = normalize_requirement_refs(existing)
    inc_list = normalize_requirement_refs(incoming)
    by_id: dict[str, dict[str, Any]] = {r["id"]: dict(r) for r in base_list}
    order: list[str] = [r["id"] for r in base_list]

    for r in inc_list:
        rid = r["id"]
        if rid in by_id:
            cur = by_id[rid]
            cur["title"] = r["title"] or cur["title"]
            # 若新来源是 add/modify 优先保留更具体的变更类型
            if r["change_type"] in ("add", "modify") or cur["change_type"] == "ref":
                cur["change_type"] = r["change_type"]
            cur["archived"] = bool(r.get("archived", False))
            if r["source"] == "sync":
                cur["source"] = "sync"
        else:
            by_id[rid] = dict(r)
            order.append(rid)

    return [by_id[k] for k in order]


def build_opkey_to_requirement_refs(reqs_view: list[dict[str, Any]] | None) -> dict[str, list[dict[str, Any]]]:
    """将门户 requirements 列表展开为 operation_key -> [requirement_ref, ...]。"""
    mapping: dict[str, list[dict[str, Any]]] = {}
    for req in reqs_view or []:
        if not isinstance(req, dict):
            continue
        rid = str(req.get("id") or "").strip()
        title = str(req.get("title") or rid).strip()
        if not rid:
            continue
        archived = bool(req.get("archived_on"))
        for op in req.get("operations") or []:
            if not isinstance(op, dict):
                continue
            op_key = str(op.get("operation_key") or "").strip()
            if not op_key:
                continue
            ct = str(op.get("change_type") or "ref").strip().lower()
            if ct not in ("add", "modify", "ref"):
                ct = "ref"
            mapping.setdefault(op_key, []).append(
                {
                    "id": rid[:120],
                    "title": title[:160],
                    "change_type": ct,
                    "source": "sync",
                    "archived": archived,
                }
            )
    return mapping


def merge_project_ids(existing: Any, *extra_ids: Any) -> list[str]:
    """合并并去重接口关联的多个项目 ID 字符串列表（保持顺序，忽略空值）。"""
    out: list[str] = []
    seen: set[str] = set()

    def _add(val: Any) -> None:
        if val is None:
            return
        if isinstance(val, (list, tuple, set)):
            for item in val:
                _add(item)
            return
        s = str(val).strip()
        if s and s.lower() not in ("none", "all", "null") and s not in seen:
            seen.add(s)
            out.append(s)

    _add(existing)
    for ex in extra_ids:
        _add(ex)
    return out
