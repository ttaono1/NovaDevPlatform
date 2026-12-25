"""
项目生成配置路由

对应"接口测试配置"页 Tab4。project_id 松散关联,不设强制外键约束
(见 app/models/project_generation_config.py 说明)。
"""

import os
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.modules.api_testing.api.api_documents import resolve_api_doc_path
from app.core.database import async_session_factory, get_async_session
from app.models.api_document import ApiDocument
from app.models.project_generation_config import ProjectGenerationConfig
from app.models.project_rule_extraction import ProjectRuleExtractionAttempt
from app.models.user import User
from app.schemas.project_generation_config import (
    ProjectGenerationConfigExtractRequest,
    ProjectGenerationConfigExtractResult,
    ProjectGenerationConfigRead,
    ProjectGenerationConfigUpsert,
    ProjectRuleExtractionAttemptRead,
)
from app.services.ai.generator import TestCaseGenerator
from app.services.generation_config_rule_service import flatten_and_upsert_rules

router = APIRouter()


def _normalize_extract_result(result: dict) -> dict:
    """
    数据库里实际生效的系统提示词(import_api_test_prompts.py 导入,is_default=True,
    优先级高于本文件 generator.py 里那份仅当数据库未导入时兜底的硬编码常量)用的字段名
    跟本接口原来期望的不一致:error_codes(不是error_code_rules)/request_headers(不是
    common_headers,单条里是desc不是value)/signing(不是signature_rule)/response_envelope
    里是data_prefix(不是data_path)。这里做一层兼容映射,两种命名都认。
    """
    error_code_rules = result.get("error_code_rules") or result.get("error_codes") or []

    envelope = result.get("response_envelope") or None
    if envelope and not envelope.get("data_path") and envelope.get("data_prefix"):
        envelope = {**envelope, "data_path": envelope["data_prefix"]}

    common_headers = result.get("common_headers") or result.get("request_headers") or []
    common_headers = [
        {**h, "value": h.get("value") or h.get("desc") or ""} if isinstance(h, dict) else h
        for h in common_headers
    ]

    signature_rule = result.get("signature_rule") or result.get("signing")

    return {
        "success_code": result.get("success_code"),
        "error_code_rules": error_code_rules,
        "response_envelope": envelope,
        "common_headers": common_headers,
        "signature_rule": signature_rule,
    }


async def _run_extract_attempt(attempt_id: uuid.UUID, payload: ProjectGenerationConfigExtractRequest) -> None:
    """真正跑AI解析的后台任务,独立session,不复用请求session(参照自愈诊断/AI报告分析的模式)。"""
    async with async_session_factory() as db:
        attempt = await db.get(ProjectRuleExtractionAttempt, attempt_id)
        if not attempt:
            return
        try:
            doc_text = payload.raw_text
            if not doc_text and payload.document_id:
                doc = await db.get(ApiDocument, payload.document_id)
                if not doc:
                    raise ValueError("接口文档不存在")
                real_path = resolve_api_doc_path(doc)
                if not real_path:
                    raise ValueError("文件物理路径不存在")
                with open(real_path, "r", encoding="utf-8", errors="replace") as f:
                    doc_text = f.read()
            if not doc_text:
                raise ValueError("请提供 document_id 或 raw_text 二者之一")

            generator = TestCaseGenerator()
            result = await generator.extract_project_common_rules(
                doc_text=doc_text,
                model_id=str(payload.model_id) if payload.model_id else None,
            )
            if "_extract_error" in result:
                attempt.status = "failed"
                attempt.error_message = result["_extract_error"]
            else:
                attempt.status = "done"
                attempt.result_json = _normalize_extract_result(result)
        except Exception as e:
            attempt.status = "failed"
            attempt.error_message = str(e)
        await db.commit()


@router.post("/extract", response_model=ProjectRuleExtractionAttemptRead)
async def extract_project_common_rules(
    payload: ProjectGenerationConfigExtractRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """
    AI解析项目公共规范文档,预填Tab4表单(移植自api-test的extract_common_rules能力)。
    异步:立即建一条 status='pending' 的占位记录并返回,真正的AI调用放后台任务里做——
    LLM调用耗时不可控,不能让前端HTTP请求同步等,否则会撞上前端axios默认30s超时。
    前端拿到 pending 状态后轮询 GET /extract/{id} 直到状态变化。结果不直接落库,
    前端拿到后展示给用户复核,用户确认无误后仍走 PUT 保存。
    """
    # ProjectGenerationConfigExtractRequest 本身不带 project_id(解析结果最终填到哪个项目的
    # 表单,是前端拿到结果后按当前选中项目本地处理的,不是请求参数),这里留空不强行凑
    attempt = ProjectRuleExtractionAttempt(status="pending")
    db.add(attempt)
    await db.commit()
    await db.refresh(attempt)

    background_tasks.add_task(_run_extract_attempt, attempt.id, payload)
    return attempt


@router.get("/extract/{attempt_id}", response_model=ProjectRuleExtractionAttemptRead)
async def get_extract_attempt(
    attempt_id: str,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """轮询异步解析任务的状态+结果"""
    attempt = await db.get(ProjectRuleExtractionAttempt, uuid.UUID(attempt_id))
    if not attempt:
        raise HTTPException(404, detail="解析任务不存在")
    return attempt


@router.get("", response_model=ProjectGenerationConfigRead | None)
async def get_project_generation_config(
    project_id: uuid.UUID = Query(...),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    stmt = select(ProjectGenerationConfig).where(ProjectGenerationConfig.project_id == project_id)
    return (await db.execute(stmt)).scalar_one_or_none()


@router.put("", response_model=ProjectGenerationConfigRead | None)
async def upsert_project_generation_config(
    payload: ProjectGenerationConfigUpsert,
    project_id: Optional[uuid.UUID] = Query(
        None, description="不选项目时,内容只拆进解析规则库(未分配),不落项目专属配置"
    ),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """更新+确认(打 confirmed_at 时间戳)。project_id 为空时跳过项目专属配置,只落全局解析规则库"""
    config = None
    if project_id:
        stmt = select(ProjectGenerationConfig).where(ProjectGenerationConfig.project_id == project_id)
        config = (await db.execute(stmt)).scalar_one_or_none()

        if not config:
            config = ProjectGenerationConfig(project_id=project_id)
            db.add(config)

        for key, value in payload.model_dump().items():
            setattr(config, key, value)
        config.confirmed_by_id = user.id
        config.confirmed_at = datetime.now(timezone.utc)

        await db.commit()
        await db.refresh(config)

    await flatten_and_upsert_rules(db, payload.model_dump(), project_id)

    return config
