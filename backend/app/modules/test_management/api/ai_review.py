"""
AI 用例评审 API

功能：
- 统一评审提交接口（AI 生成用例 / 用例库用例）
- 后台任务执行 + 按模型队列控制
- 评审记录 CRUD + 采纳状态管理
- 重新评审（含文档/用例存在性校验）
"""

import asyncio
import uuid
import logging
import os
import shutil
import tempfile

from typing import List, Optional
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, BackgroundTasks
from pydantic import BaseModel, Field
from sqlalchemy import select, func, desc
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import get_async_session, async_session_factory
from app.models.test_case import TestCase
from app.models.requirement_document import RequirementDocument
from app.models.ai_task import AICaseGenerationRecord, AIGeneratedCase
from app.models.ai_review_record import AIReviewRecord
from app.models.config import AIModelConfig
from app.models.vector_store import DocumentChunk
from app.services.ai.generator import TestCaseGenerator
from app.services.ai.ingestion import DocumentLoader

router = APIRouter()
logger = logging.getLogger(__name__)



@router.get("/ping")
async def ping():
    return {"message": "pong"}

# ============== Schemas ==============

class ReviewItem(BaseModel):
    category: str
    title: str
    description: str
    related_case_id: Optional[str] = None


class ReviewSubmitResponse(BaseModel):
    review_id: str
    status: str
    message: str


class ReviewResultResponse(BaseModel):
    review_id: str
    status: str
    score: int = 0
    summary: str = ""
    items: List[ReviewItem] = []
    model_name: str = ""
    error_message: Optional[str] = None


# ============== Helper ==============

async def _get_default_review_model(db: AsyncSession) -> Optional[AIModelConfig]:
    stmt = select(AIModelConfig).where(AIModelConfig.is_default_review == True)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def _resolve_model(model_id: Optional[str], db: AsyncSession):
    """解析模型 ID，返回 (model_id_str, model_name, model_config)"""
    if model_id:
        try:
            model = await db.get(AIModelConfig, uuid.UUID(model_id))
            if model:
                return str(model.id), model.name, model
        except Exception:
            pass
        return model_id, model_id, None
    default = await _get_default_review_model(db)
    if default:
        return str(default.id), default.name, default
    return None, "default", None


def _record_to_dict(r: AIReviewRecord) -> dict:
    return {
        "id": str(r.id),
        "status": r.status,
        "error_message": r.error_message,
        "case_source": r.case_source,
        "generation_record_id": str(r.generation_record_id) if r.generation_record_id else None,
        "case_ids": r.case_ids,
        "case_count": r.case_count,
        "document_id": str(r.document_id) if r.document_id else None,
        "document_name": r.document_name,
        "uploaded_doc_name": r.uploaded_doc_name,
        "score": r.score,
        "summary": r.summary,
        "review_items": r.review_items,
        "adoption_status": r.adoption_status,
        "document_deleted": r.document_deleted,
        "cases_deleted": r.cases_deleted,
        "model_id": r.model_id,
        "model_name": r.model_name,
        "review_type": r.review_type,
        "prompt_id": r.prompt_id,
        "prompt_name": r.prompt_name,
        "case_set_name": r.case_set_name,
        "reviewed_at": r.reviewed_at.isoformat() if r.reviewed_at else None,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


# ============== 后台评审任务 ==============

async def _execute_review_task(record_id: uuid.UUID, uploaded_doc_path: Optional[str] = None, prompt_id: Optional[str] = None):
    """后台执行评审任务，含按模型队列控制"""
    try:
        async with async_session_factory() as db:
            record = await db.get(AIReviewRecord, record_id)
            if not record or record.status not in ("queuing", "in_progress"):
                return

            # ====== 队列控制：同模型只允许一个 in_progress ======
            poll_interval = 3
            wait_count = 0
            while True:
                async with async_session_factory() as check_db:
                    rec = await check_db.get(AIReviewRecord, record_id)
                    if not rec or rec.status in ("completed", "failed"):
                        return

                    # 检查同模型是否有其他 in_progress 任务
                    in_progress_stmt = select(AIReviewRecord).where(
                        AIReviewRecord.status == "in_progress",
                        AIReviewRecord.model_id == rec.model_id,
                        AIReviewRecord.id != record_id,
                    )
                    in_progress_result = await check_db.execute(in_progress_stmt)
                    if not in_progress_result.scalar():
                        # 检查 FIFO：有没有更早的 queuing 任务（同模型）
                        fifo_stmt = select(AIReviewRecord).where(
                            AIReviewRecord.status == "queuing",
                            AIReviewRecord.model_id == rec.model_id,
                            AIReviewRecord.created_at < rec.created_at,
                            AIReviewRecord.id != record_id,
                        )
                        fifo_result = await check_db.execute(fifo_stmt)
                        if not fifo_result.scalar():
                            # 获得执行权
                            rec.status = "in_progress"
                            await check_db.commit()
                            logger.info(f"Review task {record_id} starts (waited {wait_count}s)")
                            break

                if wait_count % 30 == 0 and wait_count > 0:
                    logger.info(f"Review task {record_id} queuing (waited {wait_count}s)...")
                wait_count += poll_interval
                await asyncio.sleep(poll_interval)

            # ====== 构建评审内容 ======
            async with async_session_factory() as db:
                record = await db.get(AIReviewRecord, record_id)
                if not record or record.status != "in_progress":
                    return

                cases_text = ""
                if record.case_source == "ai_generated":
                    case_uuids = [uuid.UUID(cid) for cid in record.case_ids]
                    stmt = select(AIGeneratedCase).where(AIGeneratedCase.id.in_(case_uuids))
                    result = await db.execute(stmt)
                    cases = result.scalars().all()
                    for c in cases:
                        cases_text += f"### 标题: {c.title}\n"
                        cases_text += f"- 前置条件: {c.precondition}\n"
                        cases_text += f"- 测试步骤: {c.steps}\n"
                        cases_text += f"- 预期结果: {c.expected}\n\n"
                else:
                    case_uuids = [uuid.UUID(cid) for cid in record.case_ids]
                    stmt = select(TestCase).where(TestCase.id.in_(case_uuids))
                    result = await db.execute(stmt)
                    cases = result.scalars().all()
                    for c in cases:
                        cases_text += f"### ID: {c.case_number} | 标题: {c.title}\n"
                        cases_text += f"- 前置条件: {c.precondition}\n"
                        cases_text += f"- 测试步骤: {c.steps}\n"
                        cases_text += f"- 预期结果: {c.expected_result}\n\n"

                # 文档内容
                doc_content = None
                
                # 1. 优先从上传的临时文件读取
                if uploaded_doc_path and os.path.exists(uploaded_doc_path):
                    try:
                        doc_content = DocumentLoader.load_file(uploaded_doc_path)
                        logger.info(f"Review task {record_id} loaded content from uploaded file: {uploaded_doc_path}")
                    except Exception as e:
                        logger.error(f"Error loading uploaded file {uploaded_doc_path}: {e}")
                    finally:
                        # 清理临时文件
                        try:
                            os.remove(uploaded_doc_path)
                        except:
                            pass

                # 2. 如果没有上传文件，从数据库或项目文档读取
                if not doc_content and record.document_id:
                    # 首先尝试从 DocumentChunk 中读取已解析的内容
                    stmt = select(DocumentChunk).where(
                        DocumentChunk.document_id == record.document_id
                    ).order_by(DocumentChunk.chunk_index)
                    chunk_result = await db.execute(stmt)
                    chunks = chunk_result.scalars().all()
                    
                    if chunks:
                        doc_content = "\n".join([c.content for c in chunks])
                        logger.info(f"Review task {record_id} fetched {len(chunks)} chunks for doc {record.document_id}")
                    else:
                        # 兜底：如果没解析，直接读物理文件
                        doc = await db.get(RequirementDocument, record.document_id)
                        if doc:
                            try:
                                # 尝试定位物理文件 (参考 documents.py 的 UPLOAD_DIR)
                                from app.modules.test_management.api.documents import UPLOAD_DIR
                                ext = os.path.splitext(doc.filename or "")[1].lower()
                                file_path = os.path.join(UPLOAD_DIR, f"{doc.id}{ext}")
                                
                                if os.path.exists(file_path):
                                    doc_content = DocumentLoader.load_file(file_path)
                                    logger.info(f"Review task {record_id} fallback to physical file: {file_path}")
                                else:
                                    doc_content = f"需求文档标题: {doc.name}\n文件路径: {doc.filename}\n(提示: 该文档尚未解析且物理文件不存在)"
                            except Exception as e:
                                logger.error(f"Error fallback reading doc {record.document_id}: {e}")
                                doc_content = f"需求文档标题: {doc.name}\n(读取物理文件失败: {str(e)})"

                # 调用 AI 评审
                generator = TestCaseGenerator()
                review_result = await generator.review_test_cases(
                    cases_content=cases_text,
                    document_content=doc_content,
                    model_id=record.model_id,
                    prompt_template_id=prompt_id,
                )

                # 写入结果
                record.score = review_result.get("score", 0)
                # 尝试多个可能的总结字段，增加鲁棒性
                record.summary = (
                    review_result.get("summary") or 
                    review_result.get("explanation") or 
                    review_result.get("overview") or 
                    "AI 未能生成有效的评审总结"
                )
                record.review_items = review_result.get("items", [])
                record.status = "completed"
                record.reviewed_at = datetime.now(timezone.utc)
                await db.commit()

                logger.info(f"Review task {record_id} completed, score={record.score}")

    except Exception as e:
        logger.error(f"Review task {record_id} failed: {e}")
        try:
            async with async_session_factory() as db:
                record = await db.get(AIReviewRecord, record_id)
                if record:
                    record.status = "failed"
                    record.error_message = str(e)[:500]
                    await db.commit()
        except Exception:
            pass


# ============== 1. 提交评审任务 ==============

@router.post("/submit", response_model=ReviewSubmitResponse)
async def submit_review(
    background_tasks: BackgroundTasks,
    case_source: str = Form(..., description="用例来源: ai_generated / case_library"),
    case_ids: str = Form(..., description="用例 ID 列表，逗号分隔"),
    review_type: str = Form("functional", description="评审类型: functional/security等"),
    model_id: Optional[str] = Form(None),
    prompt_id: Optional[str] = Form(None, description="评审提示词模版 ID"),
    prompt_name: Optional[str] = Form(None, description="提示词模版名称"),
    case_set_name: Optional[str] = Form(None, description="评审的用例集名称"),
    document_id: Optional[str] = Form(None, description="选择的需求文档 ID"),
    generation_record_id: Optional[str] = Form(None, description="AI 生成记录 ID"),
    file: Optional[UploadFile] = File(None, description="上传的需求文档"),
    db: AsyncSession = Depends(get_async_session),
):
    """提交评审任务（统一接口）"""
    case_id_list = [cid.strip() for cid in case_ids.split(",") if cid.strip()]
    if not case_id_list:
        raise HTTPException(status_code=400, detail="请选择要评审的用例")

    # 解析模型
    model_id_str, model_name, _ = await _resolve_model(model_id, db)

    # 获取文档名称
    doc_name = None
    if document_id:
        try:
            doc = await db.get(RequirementDocument, uuid.UUID(document_id))
            if doc:
                doc_name = doc.name
        except Exception:
            pass

    # 处理上传文档（保存到临时文件以便后台解析）
    uploaded_doc_name = None
    temp_file_path = None
    if file:
        uploaded_doc_name = file.filename
        # 创建临时文件
        suffix = os.path.splitext(file.filename)[1].lower()
        fd, temp_file_path = tempfile.mkstemp(suffix=suffix)
        with os.fdopen(fd, 'wb') as tmp:
            shutil.copyfileobj(file.file, tmp)
        logger.info(f"Saved uploaded file to temp path: {temp_file_path}")

    # 创建评审记录（状态 queuing）
    record = AIReviewRecord(
        case_source=case_source,
        generation_record_id=uuid.UUID(generation_record_id) if generation_record_id else None,
        case_ids=case_id_list,
        case_count=len(case_id_list),
        document_id=uuid.UUID(document_id) if document_id else None,
        document_name=doc_name,
        uploaded_doc_name=uploaded_doc_name,
        model_id=model_id_str,
        model_name=model_name,
        prompt_id=prompt_id,
        prompt_name=prompt_name,
        case_set_name=case_set_name,
        review_type=review_type,
        status="queuing",
        adoption_status="pending",
    )
    db.add(record)
    await db.commit()
    await db.refresh(record)

    # 后台执行评审
    background_tasks.add_task(_execute_review_task, record.id, temp_file_path, prompt_id)

    return ReviewSubmitResponse(
        review_id=str(record.id),
        status="queuing",
        message="评审任务已提交，排队中",
    )


# ============== 2. 评审记录 CRUD ==============

@router.get("/records")
async def list_review_records(
    project_id: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
    db: AsyncSession = Depends(get_async_session),
):
    """获取评审记录列表"""
    stmt = select(AIReviewRecord).where(AIReviewRecord.is_deleted == False)
    if project_id:
        stmt = stmt.where(AIReviewRecord.project_id == uuid.UUID(project_id))

    count_stmt = select(func.count()).select_from(stmt.subquery())
    total = (await db.execute(count_stmt)).scalar() or 0

    stmt = stmt.order_by(desc(AIReviewRecord.created_at))
    stmt = stmt.offset((page - 1) * page_size).limit(page_size)
    result = await db.execute(stmt)
    records = result.scalars().all()

    return {
        "items": [_record_to_dict(r) for r in records],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.get("/records/{record_id}")
async def get_review_record(
    record_id: str,
    db: AsyncSession = Depends(get_async_session),
):
    """获取单条评审记录详情（也用于前端轮询获取实时结果）"""
    record = await db.get(AIReviewRecord, uuid.UUID(record_id))
    if not record or record.is_deleted:
        raise HTTPException(status_code=404, detail="评审记录不存在")
    return _record_to_dict(record)


# ============== 3. 采纳状态管理 ==============

@router.put("/records/{record_id}/adopt")
async def adopt_record(
    record_id: str,
    db: AsyncSession = Depends(get_async_session),
):
    record = await db.get(AIReviewRecord, uuid.UUID(record_id))
    if not record or record.is_deleted:
        raise HTTPException(status_code=404, detail="评审记录不存在")
    record.adoption_status = "adopted"
    await db.commit()
    return {"message": "已标记为已采纳", "adoption_status": "adopted"}


@router.put("/records/{record_id}/reject")
async def reject_record(
    record_id: str,
    db: AsyncSession = Depends(get_async_session),
):
    record = await db.get(AIReviewRecord, uuid.UUID(record_id))
    if not record or record.is_deleted:
        raise HTTPException(status_code=404, detail="评审记录不存在")
    record.adoption_status = "rejected"
    await db.commit()
    return {"message": "已标记为未采纳", "adoption_status": "rejected"}


# ============== 4. 重新评审 ==============

@router.post("/records/{record_id}/re-review", response_model=ReviewSubmitResponse)
async def re_review(
    record_id: str,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_async_session),
):
    record = await db.get(AIReviewRecord, uuid.UUID(record_id))
    if not record or record.is_deleted:
        raise HTTPException(status_code=404, detail="评审记录不存在")

    # 校验文档
    if record.document_id:
        doc = await db.get(RequirementDocument, record.document_id)
        if not doc or doc.is_deleted:
            record.document_deleted = True
            await db.commit()
            raise HTTPException(status_code=400, detail="关联的需求文档已被删除，无法重新评审")

    # 校验用例
    if record.case_source == "ai_generated":
        case_uuids = [uuid.UUID(cid) for cid in record.case_ids]
        stmt = select(func.count()).where(AIGeneratedCase.id.in_(case_uuids))
        existing = (await db.execute(stmt)).scalar() or 0
        if existing < len(record.case_ids):
            record.cases_deleted = True
            await db.commit()
            raise HTTPException(status_code=400, detail=f"部分 AI 用例已被删除({existing}/{len(record.case_ids)})，无法重新评审")
    else:
        case_uuids = [uuid.UUID(cid) for cid in record.case_ids]
        stmt = select(func.count()).where(TestCase.id.in_(case_uuids), TestCase.is_deleted == False)
        existing = (await db.execute(stmt)).scalar() or 0
        if existing < len(record.case_ids):
            record.cases_deleted = True
            await db.commit()
            raise HTTPException(status_code=400, detail=f"部分用例已被删除({existing}/{len(record.case_ids)})，无法重新评审")

    # 重置状态
    record.status = "queuing"
    record.error_message = None
    record.adoption_status = "pending"
    await db.commit()

    background_tasks.add_task(_execute_review_task, record.id)

    return ReviewSubmitResponse(
        review_id=str(record.id),
        status="queuing",
        message="重新评审任务已提交",
    )


# ============== 5. 模型列表 ==============

@router.get("/models")
async def list_review_models(
    db: AsyncSession = Depends(get_async_session),
):
    stmt = select(AIModelConfig).order_by(AIModelConfig.created_at)
    result = await db.execute(stmt)
    models = result.scalars().all()
    return [
        {
            "id": str(m.id),
            "name": m.name,
            "provider": m.provider,
            "is_default_review": m.is_default_review,
        }
        for m in models
    ]


# ============== 6. AI 生成用例集（仅 completed） ==============

@router.get("/ai-case-sets")
async def list_ai_case_sets(
    project_id: Optional[str] = None,
    db: AsyncSession = Depends(get_async_session),
):
    """获取已完成的 AI 生成用例集"""
    stmt = select(AICaseGenerationRecord).where(
        AICaseGenerationRecord.status == "completed"
    )
    if project_id:
        stmt = stmt.where(AICaseGenerationRecord.project_id == uuid.UUID(project_id))
    stmt = stmt.order_by(desc(AICaseGenerationRecord.created_at))

    result = await db.execute(stmt)
    records = result.scalars().all()

    case_sets = []
    for rec in records:
        case_stmt = select(AIGeneratedCase).where(AIGeneratedCase.record_id == rec.id)
        case_result = await db.execute(case_stmt)
        cases = case_result.scalars().all()

        doc_names = []
        doc_ids_resolved = []
        for doc_id in (rec.document_ids or []):
            try:
                doc = await db.get(RequirementDocument, uuid.UUID(str(doc_id)))
                if doc:
                    doc_names.append(doc.name)
                    doc_ids_resolved.append(str(doc.id))
            except Exception:
                pass

        case_sets.append({
            "record_id": str(rec.id),
            "label": f"{'、'.join(doc_names) if doc_names else '手动输入'} ({len(cases)}条)",
            "document_ids": doc_ids_resolved,
            "document_names": doc_names,
            "case_count": len(cases),
            "case_ids": [str(c.id) for c in cases],
            "created_at": rec.created_at.isoformat() if rec.created_at else None,
        })

    return case_sets


# ============== 7. 用例库用例集（按需求文档分组） ==============

@router.get("/library-case-sets")
async def list_library_case_sets(
    project_id: Optional[str] = None,
    db: AsyncSession = Depends(get_async_session),
):
    """获取用例库用例，按需求文档分组"""
    stmt = select(TestCase).where(TestCase.is_deleted == False)
    if project_id:
        stmt = stmt.where(TestCase.project_id == uuid.UUID(project_id))
    stmt = stmt.order_by(desc(TestCase.created_at))

    result = await db.execute(stmt)
    cases = result.scalars().all()

    # 按 document_id 分组
    groups: dict = {}
    for c in cases:
        key = str(c.document_id) if c.document_id else "__no_doc__"
        if key not in groups:
            groups[key] = {
                "document_id": str(c.document_id) if c.document_id else None,
                "document_name": None,
                "case_count": 0,
                "case_ids": [],
                "created_at": c.created_at.isoformat() if c.created_at else None,
                "created_by_id": str(c.created_by_id) if hasattr(c, 'created_by_id') and c.created_by_id else None,
            }
        groups[key]["case_count"] += 1
        groups[key]["case_ids"].append(str(c.id))

    # 填充文档名和详细信息
    for key, group in groups.items():
        if group["document_id"]:
            try:
                # 联表查询获取创建人等信息
                doc_stmt = (
                    select(RequirementDocument)
                    .options(
                        selectinload(RequirementDocument.created_by),
                        selectinload(RequirementDocument.updated_by)
                    )
                    .where(RequirementDocument.id == uuid.UUID(group["document_id"]))
                )
                doc_result = await db.execute(doc_stmt)
                doc = doc_result.scalar_one_or_none()
                
                if doc:
                    group["document_name"] = doc.name
                    group["document_code"] = doc.code or "None"
                    group["created_by_name"] = doc.created_by.username if doc.created_by else (doc.created_by_id and "Unknown" or "-")
                    group["document_created_at"] = doc.updated_at.isoformat() if doc.updated_at else (doc.created_at.isoformat() if doc.created_at else None)
                    group["document_id"] = str(doc.id)
            except Exception as e:
                logger.error(f"Error fetching doc info for {group['document_id']}: {e}")
                pass
        else:
            group["document_name"] = "无关联文档"
            group["document_code"] = "None"
            group["created_by_name"] = "-"
            group["document_created_at"] = None

    return list(groups.values())




# ============== 8. 提示词列表 ==============

@router.get("/prompts")
async def list_review_prompts(
    db: AsyncSession = Depends(get_async_session),
):
    """获取评审类提示词"""
    # 避免循环引用，延迟导入
    from app.models.prompt import PromptTemplate
    
    stmt = select(PromptTemplate).where(
        PromptTemplate.is_deleted == False
        # 这里假设 category 或 type 字段存在，或者根据命名约定
        # 实际应从 config center 获取，这里简化为查询所有或特定 tag
    ).order_by(PromptTemplate.created_at)
    
    # 如果 PromptTemplate 模型有 category 字段，则过滤
    try:
        if hasattr(PromptTemplate, 'category'):
            stmt = stmt.where(PromptTemplate.category == 'review')
        elif hasattr(PromptTemplate, 'type'):
            stmt = stmt.where(PromptTemplate.type == 'review')
    except:
        pass

    result = await db.execute(stmt)
    prompts = result.scalars().all()
    
    return [
        {
            "id": str(p.id),
            "name": p.name,
            "description": p.description,
            "is_default": getattr(p, 'is_default', False)
        }
        for p in prompts
    ]
# ============== 兼容旧接口 ==============

@router.post("/")
async def review_cases_legacy(
    background_tasks: BackgroundTasks,
    case_source: str = Form("ai_generated"),
    case_ids: str = Form(""),
    model_id: Optional[str] = Form(None),
    document_id: Optional[str] = Form(None),
    generation_record_id: Optional[str] = Form(None),
    file: Optional[UploadFile] = File(None),
    db: AsyncSession = Depends(get_async_session),
):
    """兼容旧接口"""
    return await submit_review(
        background_tasks=background_tasks,
        case_source=case_source,
        case_ids=case_ids,
        model_id=model_id,
        document_id=document_id,
        generation_record_id=generation_record_id,
        file=file,
        db=db,
    )
