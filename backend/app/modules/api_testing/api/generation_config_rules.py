"""
项目生成配置解析规则路由

"接口测试配置"页"项目生成配置" Tab 右侧规则列表:全局去重后的规则,
project_id 是可编辑的归属标记,支持列表页行内快速编辑(仅归属项目)。
"""

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.models.generation_config_rule import GenerationConfigRule
from app.models.user import User
from app.schemas.generation_config_rule import (
    GenerationConfigRuleRead,
    GenerationConfigRuleUpdate,
)
from app.services.generation_config_rule_service import _content_hash

router = APIRouter()

# 列表固定展示顺序:签名规则 -> 请求头 -> 响应壳 -> 错误码,而不是按时间排
_RULE_TYPE_SORT_CASE = case(
    (GenerationConfigRule.rule_type == "signature_rule", 1),
    (GenerationConfigRule.rule_type == "header", 2),
    (GenerationConfigRule.rule_type == "response_envelope", 3),
    (GenerationConfigRule.rule_type == "error_code", 4),
    else_=99,
)


@router.get("", response_model=list[GenerationConfigRuleRead])
async def list_generation_config_rules(
    rule_type: Optional[str] = Query(default=None),
    project_id: Optional[uuid.UUID] = Query(default=None),
    unassigned: bool = Query(default=False, description="为 true 时只看未分配归属项目的规则(不含公共规则)"),
    public: bool = Query(default=False, description="为 true 时只看公共规则"),
    limit: int = Query(default=100, le=500),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    stmt = select(GenerationConfigRule)
    if rule_type:
        stmt = stmt.where(GenerationConfigRule.rule_type == rule_type)
    if unassigned:
        stmt = stmt.where(GenerationConfigRule.project_id.is_(None), GenerationConfigRule.is_public.is_(False))
    elif public:
        stmt = stmt.where(GenerationConfigRule.is_public.is_(True))
    elif project_id:
        stmt = stmt.where(GenerationConfigRule.project_id == project_id)
    stmt = stmt.order_by(_RULE_TYPE_SORT_CASE, GenerationConfigRule.updated_at.desc()).offset(offset).limit(limit)
    return (await db.execute(stmt)).scalars().all()


@router.patch("/{rule_id}", response_model=GenerationConfigRuleRead)
async def update_generation_config_rule(
    rule_id: uuid.UUID,
    payload: GenerationConfigRuleUpdate,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """
    列表页行内快速编辑:改规则归属(公共/未分配/具体项目),或修正AI解析错误的规则内容。

    改内容时要重算 content_hash(它是全局去重的键),如果改完撞上了另一条已有规则,
    说明这条其实是重复项,提示用户直接用/删那一条,而不是静默覆盖。
    """
    rule = await db.get(GenerationConfigRule, rule_id)
    if not rule:
        raise HTTPException(404, detail="规则不存在")

    data = payload.model_dump(exclude_unset=True)

    if "content" in data and data["content"] is not None:
        new_hash = _content_hash(rule.rule_type, data["content"])
        if new_hash != rule.content_hash:
            dup_stmt = select(GenerationConfigRule).where(
                GenerationConfigRule.rule_type == rule.rule_type,
                GenerationConfigRule.content_hash == new_hash,
                GenerationConfigRule.id != rule.id,
            )
            if (await db.execute(dup_stmt)).scalar_one_or_none():
                raise HTTPException(status_code=409, detail="修改后的内容和另一条已有规则重复,请直接使用或删除重复的那一条")
            rule.content = data["content"]
            rule.content_hash = new_hash

    if "is_public" in data:
        rule.is_public = bool(data["is_public"])
    if "project_id" in data:
        rule.project_id = data["project_id"]

    await db.commit()
    await db.refresh(rule)
    return rule


@router.delete("/{rule_id}", status_code=204)
async def delete_generation_config_rule(
    rule_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """删除误判/脏数据规则(硬删除,表无软删除字段;删掉后如果内容又被重新解析出来会再插入一条新的)"""
    rule = await db.get(GenerationConfigRule, rule_id)
    if not rule:
        raise HTTPException(404, detail="规则不存在")
    await db.delete(rule)
    await db.commit()
