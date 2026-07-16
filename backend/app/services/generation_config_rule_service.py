"""
项目生成配置解析规则 - 拆分与全局去重落库

把"项目生成配置"表单/AI解析结果(success_code 之外的四类: 错误码表/公共请求头/
响应壳结构/签名规则)拆成独立规则行,写入 project_generation_config_rules。
全局去重(rule_type+content 相同则跳过插入),已存在的规则不会被覆盖归属项目。
"""

import hashlib
import json
import uuid
from typing import Any, Optional

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.generation_config_rule import GenerationConfigRule


def _content_hash(rule_type: str, content: dict[str, Any]) -> str:
    payload = rule_type + ":" + json.dumps(content, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _s(value: Any) -> str:
    """不同AI模型返回的标量类型不稳定(数字/布尔/None混着来),统一转字符串再strip"""
    if value is None:
        return ""
    return str(value).strip()


def _iter_candidate_rules(config_dict: dict[str, Any]):
    for item in config_dict.get("error_code_rules") or []:
        code = _s(item.get("code"))
        message = _s(item.get("message"))
        if not code and not message:
            continue
        yield "error_code", {"code": code, "message": message}

    for item in config_dict.get("common_headers") or []:
        name = _s(item.get("name"))
        value = _s(item.get("value"))
        if not name and not value:
            continue
        yield "header", {"name": name, "required": bool(item.get("required")), "value": value}

    envelope = config_dict.get("response_envelope") or {}
    if any(_s(envelope.get(k)) for k in ("code_path", "data_path", "message_path")):
        yield "response_envelope", {
            "code_path": _s(envelope.get("code_path")),
            "data_path": _s(envelope.get("data_path")),
            "message_path": _s(envelope.get("message_path")),
        }

    signature = config_dict.get("signature_rule") or {}
    if _s(signature.get("algorithm")) or _s(signature.get("summary")):
        yield "signature_rule", {
            "algorithm": _s(signature.get("algorithm")),
            "summary": _s(signature.get("summary")),
        }


async def flatten_and_upsert_rules(
    db: AsyncSession,
    config_dict: dict[str, Any],
    project_id: Optional[uuid.UUID],
) -> None:
    """把 config_dict 拆成规则行,全局去重插入;已存在的规则跳过(不改归属)"""
    for rule_type, content in _iter_candidate_rules(config_dict):
        stmt = pg_insert(GenerationConfigRule).values(
            rule_type=rule_type,
            content=content,
            content_hash=_content_hash(rule_type, content),
            project_id=project_id,
        ).on_conflict_do_nothing(index_elements=["rule_type", "content_hash"])
        await db.execute(stmt)
    await db.commit()
