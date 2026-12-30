"""
AI 用例生成 API - 增强版

支持：
- 基于文档的测试用例生成（异步记录追踪）
- 生成历史查询
- 生成记录详情与待审用例管理
- 一键采纳与用例归档
- 任务状态控制（暂停/继续/终止）
"""

import json
import uuid
import os
import logging
from datetime import datetime, timezone
from typing import Any, List, Optional

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select, update, insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_async_session, async_session_factory
import asyncio
from app.api.deps import get_current_user
from app.models.user import User
from app.models.ai_task import AICaseGenerationRecord, AIGeneratedCase, AITaskStatus
from app.models.config import AIModelConfig
from app.models.prompt import PromptTemplate
from app.models.requirement_document import RequirementDocument
from app.models.test_case import TestCase, CasePriority
from app.schemas.ai_task import (
    AICaseGenerationRecordRead,
    AICaseGenerationRecordCreate,
    AIGeneratedCaseRead,
    AIGeneratedCaseUpdate
)

router = APIRouter(redirect_slashes=False)
logger = logging.getLogger(__name__)

async def process_batch_sequentially(record_ids: List[uuid.UUID]):
    from app.services.ai.task_manager import get_task_manager
    task_manager = get_task_manager()
    for rid in record_ids:
        # Re-check status in case of termination etc.
        await task_manager.process_task(rid)

async def run_ai_generation_task(
    record_id: uuid.UUID,
    document_ids: List[uuid.UUID],
    db_factory, # Since we're in background, we need a session factory or a new session
):
    """后台运行 AI 生成任务"""
    # TODO: 实现具体生成逻辑
    # 按照需求：1. 排队处理 2. 调用 generator 3. 写入 AIGeneratedCase 4. 更新 record 状态
    pass

@router.post("/stream")
async def stream_generate_manual(
    requirement_text: str = Query(...),
    project_id: Optional[uuid.UUID] = Query(None),
    model_id: Optional[str] = Query(None),
    prompt_id: Optional[str] = Query(None),
    output_xmind: bool = Query(True),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """手动输入模式：流式生成并返回内容 (SSE)"""
    from app.services.ai.generator import TestCaseGenerator
    
    # 1. Start Record (IN_PROGRESS)
    # Manual generation from text doesn't have document_ids usually, or we can treat text as a virtual doc?
    # For now, we create a record with empty document_ids but type "text" (implied by no docs)
    # extra_config can store the requirement_text preview or similar if needed.
    
    # Infer project_id if missing
    if not project_id:
        # Prompt user/frontend to send it, or assume it's current project if uniquely identifiable
        pass

    # Fetch names
    model_name = "Unknown Model"
    if model_id:
        stmt = select(AIModelConfig).where(AIModelConfig.id == model_id)
        m_res = await db.execute(stmt)
        model = m_res.scalar_one_or_none()
        if model:
            model_name = model.name
    
    prompt_name = "Unknown Prompt"
    if prompt_id:
        try:
            p_uuid = uuid.UUID(prompt_id)
            stmt = select(PromptTemplate).where(PromptTemplate.id == p_uuid)
            p_res = await db.execute(stmt)
            prompt = p_res.scalar_one_or_none()
            if prompt:
                prompt_name = prompt.name
        except (ValueError, AttributeError):
            pass

    record = AICaseGenerationRecord(
        tenant_id=current_user.tenant_id,
        project_id=project_id,
        document_ids=[],
        created_by_id=current_user.id,
        status=AITaskStatus.IN_PROGRESS,
        archive_month=6, # Default
        model_id=model_id,
        model_name=model_name,
        prompt_id=prompt_id,
        prompt_name=prompt_name,
        xmind_requested=output_xmind,
        extra_config={
            "model_id": model_id, 
            "prompt_id": prompt_id,
            "source": "manual_stream",
            "output_xmind": output_xmind
        }
    )
    db.add(record)
    await db.commit()
    await db.refresh(record)

    # TODO: Fetch model/prompt config if IDs are provided
    import asyncio
    
    # 2. Prepare Generator and Queue
    generator = TestCaseGenerator()
    queue: asyncio.Queue[Any] = asyncio.Queue()
    
    async def bg_generate():
        async with async_session_factory() as session:
            # Re-fetch record
            stmt = select(AICaseGenerationRecord).where(AICaseGenerationRecord.id == record.id)
            result = await session.execute(stmt)
            active_record = result.scalar_one_or_none()
            if not active_record: return

            full_content = ""
            try:
                async for chunk in generator.stream_generate_test_case(
                    requirement_text=requirement_text,
                    project_id=str(project_id) if project_id else None,
                    model_id=model_id,
                    prompt_id=prompt_id
                ):
                    full_content += chunk
                    await queue.put(chunk)
                
                # Signal AI done to queue (optional, but good for internal separation)
                
                # Post-processing: Save cases
                parsed_cases = generator.parse_response(full_content)
                all_cases = []
                for idx, rc in enumerate(parsed_cases):
                    steps_content = rc.get("steps", "")
                    if isinstance(steps_content, list):
                        steps_content = json.dumps(steps_content, ensure_ascii=False)
                    
                    generated_case = AIGeneratedCase(
                        record_id=active_record.id,
                        title=rc.get("title", "未命名用例"),
                        priority=rc.get("priority", "P1"),
                        precondition=rc.get("precondition", ""),
                        steps=steps_content,
                        expected=rc.get("expected", "") or rc.get("expected_result", ""),
                        case_type=rc.get("case_type", "功能测试"),
                        status="pending",
                        module=rc.get("module", ""),
                        sort_order=idx + 1
                    )
                    session.add(generated_case)
                    all_cases.append(generated_case)
                
                active_record.status = AITaskStatus.COMPLETED
                active_record.case_count = len(all_cases)
                
                # 生成 XMind (OPML) 如果勾选了
                if active_record.xmind_requested:
                    if all_cases:
                        from app.services.ai.opml_exporter import generate_opml
                        try:
                            dict_cases = [
                                {
                                    "title": c.title,
                                    "priority": c.priority,
                                    "precondition": c.precondition,
                                    "steps": json.loads(c.steps) if isinstance(c.steps, str) and c.steps.startswith('[') else c.steps,
                                    "expected": c.expected,
                                    "module": c.module
                                } for c in all_cases
                            ]
                            
                            base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
                            xmind_dir = os.path.join(base_dir, "storage", "xmind")
                            os.makedirs(xmind_dir, exist_ok=True)
                            
                            file_name = f"manual_{active_record.id}.opml"
                            file_path = os.path.join(xmind_dir, file_name)
                            generate_opml(dict_cases, title="手动输入 XMind分析", filepath=file_path)
                            
                            active_record.xmind_status = "success"
                            active_record.xmind_file_url = f"/api/v1/ai/generate/records/{active_record.id}/xmind"
                        except Exception as e:
                            logger.error(f"Failed to generate OPML for manual record {active_record.id}: {str(e)}")
                            active_record.xmind_status = "failed"
                    else:
                        # 用例为 0，标记 XMind 解析/生成失败，防止前端一直显示生成中
                        active_record.xmind_status = "failed"
                
                await session.commit()
                
            except BaseException as e:
                print(f"BG Manual stream task error: {e}")
                if active_record.status == AITaskStatus.IN_PROGRESS:
                    active_record.status = AITaskStatus.FAILED
                await session.commit()
                await queue.put({"error": str(e)})
            finally:
                # Always signal end to queue
                await queue.put(None)

    # Start BG Task
    asyncio.create_task(bg_generate())

    async def event_generator():
        yield f"data: {json.dumps({'record_id': str(record.id), 'info': 'Start generating...'}, ensure_ascii=False)}\n\n"
        while True:
            item = await queue.get()
            if item is None:
                yield "data: [DONE]\n\n"
                break
            if isinstance(item, dict) and "error" in item:
                yield f"data: {json.dumps({'error': item['error']}, ensure_ascii=False)}\n\n"
                break
            # item is chunk
            yield f"data: {json.dumps({'content': item}, ensure_ascii=False)}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")

@router.post("/document/stream")
async def stream_generate_document(
    request: AICaseGenerationRecordCreate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """文档模式：流式生成并无需前端轮询"""
    try:
        from app.services.ai.generator import TestCaseGenerator
        from app.services.ai.ingestion import DocumentLoader
        import traceback
        
        extra_config = request.extra_config or {}
        project_id = request.project_id
        doc_ids_list = [str(d) for d in request.document_ids]
        
        # 1. Infer project_id from documents if available (optional)
        if not project_id and doc_ids_list:
            try:
                first_doc_id = uuid.UUID(doc_ids_list[0])
                doc = await db.get(RequirementDocument, first_doc_id)
                if doc:
                    project_id = doc.project_id
            except Exception:
                pass
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    # 2. Prepare Generator and Queue
    generator = TestCaseGenerator()
    queue: asyncio.Queue[Any] = asyncio.Queue()
    
    # We will let the background task handle record creation per document
    
    async def bg_generate_docs():
        async with async_session_factory() as session:
            case_count_total = 0
            try:
                # Pre-create all records first as QUEUING
                records = []
                for doc_id_str in doc_ids_list:
                    doc_id = uuid.UUID(doc_id_str)
                    doc = await session.get(RequirementDocument, doc_id)
                    if not doc: continue
                    
                    doc_name = doc.name
                    # Fetch names
                    model_id = extra_config.get("model_id")
                    prompt_id = extra_config.get("prompt_id")
                    
                    model_name = "Unknown Model"
                    if model_id:
                        stmt = select(AIModelConfig).where(AIModelConfig.id == model_id)
                        m_res = await session.execute(stmt)
                        model = m_res.scalar_one_or_none()
                        if model:
                            model_name = model.name
                    
                    prompt_name = "Unknown Prompt"
                    if prompt_id:
                        try:
                            p_uuid = uuid.UUID(prompt_id)
                            stmt = select(PromptTemplate).where(PromptTemplate.id == p_uuid)
                            p_res = await session.execute(stmt)
                            prompt = p_res.scalar_one_or_none()
                            if prompt:
                                prompt_name = prompt.name
                        except (ValueError, AttributeError):
                            pass

                    record = AICaseGenerationRecord(
                        tenant_id=current_user.tenant_id,
                        project_id=project_id,
                        document_ids=[doc_id_str],
                        created_by_id=current_user.id,
                        status=AITaskStatus.QUEUING,
                        archive_month=request.archive_month,
                        model_id=model_id,
                        model_name=model_name,
                        prompt_id=prompt_id,
                        prompt_name=prompt_name,
                        xmind_requested=extra_config.get("output_xmind", False),
                        extra_config={**extra_config, "doc_name": doc_name}
                    )
                    session.add(record)
                    records.append(record)
                
                await session.commit()
                for r in records: await session.refresh(r)

                # For each record
                for record in records:
                    doc_id_str = record.document_ids[0]
                    doc_id = uuid.UUID(doc_id_str)
                    doc = await session.get(RequirementDocument, doc_id)
                    if not doc: continue
                    
                    # Wait for turn globally (Unified FIFO Queue)
                    from app.services.ai.task_manager import get_task_manager
                    tm = get_task_manager()
                    
                    await session.refresh(doc)
                    doc_name = doc.name
                    
                    # Pre-check busy status to provide better UI feedback
                    async with tm.db_factory() as db:
                        busy_stmt = select(AICaseGenerationRecord).where(
                            AICaseGenerationRecord.status == AITaskStatus.IN_PROGRESS,
                            AICaseGenerationRecord.id != record.id
                        )
                        busy_result = await db.execute(busy_stmt)
                        if busy_result.scalar():
                            await queue.put({"info": f"后台有任务正在进行，已进入队列等待空闲..."})
                        else:
                            await queue.put({"info": f"等待空闲资源以生成 {doc_name}..."})

                    can_proceed = await tm.wait_for_turn(record.id)
                    if not can_proceed:
                        logger.info(f"Task {record.id} cancelled while queuing.")
                        break
                    
                    doc_name = doc.name
                    
                    # Notify frontend of NEW record_id
                    await queue.put({"record_id": str(record.id), "info": f"Starting {doc_name}..."})
                    
                    doc_content = ""
                    try:
                        base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
                        upload_dir = os.path.join(base_dir, "storage", "documents")
                        ext = os.path.splitext(doc.filename or "")[1].lower()
                        file_path = os.path.join(upload_dir, f"{doc.id}{ext}")
                        
                        if os.path.exists(file_path):
                            doc_content = DocumentLoader.load_file(file_path)
                        else:
                            doc_content = f"Error: File not found for document {doc.name}"
                    except Exception as e:
                        doc_content = f"Error reading document: {str(e)}"

                    if not doc_content:
                        doc_content = f"需求文档: {doc.name}\n(内容为空)"
                    
                    doc_full_content = ""
                    async for chunk in generator.stream_generate_test_case(
                        requirement_text=doc_content,
                        project_id=str(project_id) if project_id else None,
                        model_id=extra_config.get("model_id"),
                        prompt_id=extra_config.get("prompt_id")
                    ):
                        doc_full_content += chunk
                        await queue.put(chunk)
                    
                    # Parse cases for this specific document
                    parsed_cases = generator.parse_response(doc_full_content)
                    
                    # 诊断日志：如果没生成出用例，记录原始响应
                    if not parsed_cases:
                        debug_dir = os.path.join(os.getcwd(), "logs/ai_debug")
                        os.makedirs(debug_dir, exist_ok=True)
                        debug_file = os.path.join(debug_dir, f"fail_raw_{record.id}_{datetime.now().strftime('%H%M%S')}.txt")
                        with open(debug_file, "w", encoding="utf-8") as f:
                            f.write(f"TASK_ID: {record.id}\nMODEL: {record.model_name}\n")
                            f.write("--- RAW RESPONSE START ---\n")
                            f.write(doc_full_content)
                            f.write("\n--- RAW RESPONSE END ---\n")
                        logger.warning(f"Task {record.id} generated 0 cases. Raw response saved to {debug_file}")

                    doc_cases = []
                    for idx, rc in enumerate(parsed_cases):
                        steps_content = rc.get("steps", "")
                        if isinstance(steps_content, list):
                            steps_content = json.dumps(steps_content, ensure_ascii=False)
                        
                        generated_case = AIGeneratedCase(
                            record_id=record.id,
                            document_id=doc.id,
                            title=rc.get("title", "未命名用例"),
                            priority=rc.get("priority", "P1"),
                            precondition=rc.get("precondition", ""),
                            steps=steps_content,
                            expected=rc.get("expected", "") or rc.get("expected_result", ""),
                            case_type=rc.get("case_type", "功能测试"),
                            status="pending",
                            module=rc.get("module", ""),
                            sort_order=idx + 1
                        )
                        session.add(generated_case)
                        doc_cases.append(generated_case)
                    
                    record.status = AITaskStatus.COMPLETED
                    record.case_count = len(doc_cases)
                    case_count_total += len(doc_cases)
                    
                    # 生成 XMind (OPML) 如果勾选了
                    if record.xmind_requested:
                        if doc_cases:
                            from app.services.ai.opml_exporter import generate_opml
                            try:
                                # 转换 AIGeneratedCase 对象为字典以便复用
                                dict_cases = [
                                    {
                                        "title": c.title,
                                        "priority": c.priority,
                                        "precondition": c.precondition,
                                        "steps": json.loads(c.steps) if isinstance(c.steps, str) and c.steps.startswith('[') else c.steps,
                                        "expected": c.expected,
                                        "module": c.module
                                    } for c in doc_cases
                                ]
                                
                                base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
                                xmind_dir = os.path.join(base_dir, "storage", "xmind")
                                os.makedirs(xmind_dir, exist_ok=True)
                                
                                file_name = f"analysis_{record.id}.opml"
                                file_path = os.path.join(xmind_dir, file_name)
                                generate_opml(dict_cases, title=f"{doc_name} XMind分析", filepath=file_path)
                                
                                record.xmind_status = "success"
                                record.xmind_file_url = f"/api/v1/ai/generate/records/{record.id}/xmind"
                            except Exception as e:
                                logger.error(f"Failed to generate OPML for record {record.id}: {str(e)}")
                                record.xmind_status = "failed"
                        else:
                            # 用例为 0，标记 XMind 解析/生成失败
                            record.xmind_status = "failed"
                    
                    await session.commit()
                    await queue.put({"info": f"Completed {doc_name}."})
                
            except Exception as e:
                import traceback
                error_detail = traceback.format_exc()
                logger.error(f"Error in bg_generate_docs: {str(e)}\n{error_detail}")
                await queue.put({"error": str(e)})
            finally:
                await queue.put(None)

    # Start BG Task
    asyncio.create_task(bg_generate_docs())

    async def event_generator():
        while True:
            item = await queue.get()
            if item is None:
                yield "data: [DONE]\n\n"
                break
            if isinstance(item, dict):
                if "error" in item:
                    yield f"data: {json.dumps({'error': item['error']}, ensure_ascii=False)}\n\n"
                    break
                if "info" in item:
                    yield f"data: {json.dumps({'info': item['info'], 'record_id': item.get('record_id')}, ensure_ascii=False)}\n\n"
                    continue
                if "record_id" in item:
                    yield f"data: {json.dumps({'record_id': item['record_id'], 'info': item.get('info', 'Starting...')}, ensure_ascii=False)}\n\n"
                    continue
            # item is chunk
            yield f"data: {json.dumps({'content': item}, ensure_ascii=False)}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")

# ============== API 端点 ==============

@router.post("", response_model=AICaseGenerationRecordRead)
async def create_generation_task(
    request: AICaseGenerationRecordCreate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """创建 AI 生成任务"""
    # Extract config from extra_config for record
    extra_config = request.extra_config or {}
    
    project_id = request.project_id
    doc_ids_list = [str(d) for d in request.document_ids]
    
    # Infer project_id if available (optional)
    if not project_id and doc_ids_list:
        try:
            first_doc_id = uuid.UUID(doc_ids_list[0])
            doc = await db.get(RequirementDocument, first_doc_id)
            if doc:
                project_id = doc.project_id
        except Exception:
            pass
    
    created_records = []
    for doc_id_str in doc_ids_list:
        doc_id = uuid.UUID(doc_id_str)
        doc = await db.get(RequirementDocument, doc_id)
        doc_name = doc.name if doc else "Unknown Document"
        
        # Fetch names
        model_id = extra_config.get("model_id")
        prompt_id = extra_config.get("prompt_id")
        model_name = "Unknown Model"
        if model_id:
            stmt = select(AIModelConfig).where(AIModelConfig.id == model_id)
            m_res = await db.execute(stmt)
            model = m_res.scalar_one_or_none()
            if model:
                model_name = model.name
        
        prompt_name = "Unknown Prompt"
        if prompt_id:
            try:
                p_uuid = uuid.UUID(prompt_id)
                stmt = select(PromptTemplate).where(PromptTemplate.id == p_uuid)
                p_res = await db.execute(stmt)
                prompt = p_res.scalar_one_or_none()
                if prompt:
                    prompt_name = prompt.name
            except (ValueError, AttributeError):
                pass

        record = AICaseGenerationRecord(
            tenant_id=current_user.tenant_id,
            project_id=project_id,
            document_ids=[doc_id_str],
            created_by_id=current_user.id,
            status=AITaskStatus.QUEUING,
            archive_month=request.archive_month,
            model_id=model_id,
            model_name=model_name,
            prompt_id=prompt_id,
            prompt_name=prompt_name,
            xmind_requested=extra_config.get("output_xmind", False),
            extra_config={**extra_config, "doc_name": doc_name}
        )
        db.add(record)
        created_records.append(record)
    
    # Validation for empty documents (handle Manual Text mode)
    if not created_records and extra_config.get("mode") == "manual":
        # Fetch names
        model_id = extra_config.get("model_id")
        prompt_id = extra_config.get("prompt_id")
        model_name = "Unknown Model"
        if model_id:
            stmt = select(AIModelConfig).where(AIModelConfig.id == model_id)
            m_res = await db.execute(stmt)
            model = m_res.scalar_one_or_none()
            if model:
                model_name = model.name
        
        prompt_name = "Unknown Prompt"
        if prompt_id:
            try:
                p_uuid = uuid.UUID(prompt_id)
                stmt = select(PromptTemplate).where(PromptTemplate.id == p_uuid)
                p_res = await db.execute(stmt)
                prompt = p_res.scalar_one_or_none()
                if prompt:
                    prompt_name = prompt.name
            except (ValueError, AttributeError):
                pass

        # Create a single record for manual input
        record = AICaseGenerationRecord(
            tenant_id=current_user.tenant_id,
            project_id=project_id,
            document_ids=[],
            created_by_id=current_user.id,
            status=AITaskStatus.QUEUING,
            archive_month=request.archive_month,
            model_id=model_id,
            model_name=model_name,
            prompt_id=prompt_id,
            prompt_name=prompt_name,
            xmind_requested=extra_config.get("output_xmind", False),
            extra_config=extra_config
        )
        db.add(record)
        created_records.append(record)
    
    await db.commit()
    
    await db.commit()
    
    background_tasks.add_task(process_batch_sequentially, [r.id for r in created_records])
    
    # Return the first record for compatibility with response_model (AICaseGenerationRecordRead)
    return created_records[0] if created_records else None

@router.get("/records", response_model=List[AICaseGenerationRecordRead])
async def list_generation_records(
    project_id: Optional[uuid.UUID] = Query(None),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """查询生成历史记录 - 如果提供了 project_id 则过滤（同时包含无项目关联的任务），否则返回全部"""
    stmt = select(AICaseGenerationRecord).where(
        AICaseGenerationRecord.tenant_id == current_user.tenant_id,
        AICaseGenerationRecord.is_deleted == False,
    )
    if project_id:
        from sqlalchemy import or_
        # 返回匹配项目 ID 的，以及无项目关联（全局）的记录
        stmt = stmt.where(or_(
            AICaseGenerationRecord.project_id == project_id,
            AICaseGenerationRecord.project_id.is_(None)
        ))
    
    stmt = stmt.order_by(AICaseGenerationRecord.created_at.desc())
    result = await db.execute(stmt)
    return result.scalars().all()

@router.get("/records/{record_id}/cases", response_model=List[AIGeneratedCaseRead])
async def list_generated_cases(
    record_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """查询特定记录生成的用例详情"""
    rec = (
        await db.execute(
            select(AICaseGenerationRecord.id).where(
                AICaseGenerationRecord.id == record_id,
                AICaseGenerationRecord.tenant_id == current_user.tenant_id,
            )
        )
    ).scalar_one_or_none()
    if not rec:
        raise HTTPException(status_code=404, detail="Record not found")
    stmt = select(AIGeneratedCase).where(AIGeneratedCase.record_id == record_id).order_by(AIGeneratedCase.sort_order.asc())
    result = await db.execute(stmt)
    return result.scalars().all()

from fastapi.responses import FileResponse
import urllib.parse

@router.get("/records/{record_id}/xmind")
async def download_xmind(
    record_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """下载测试分析文件（OPML/XMind格式）"""
    stmt = select(AICaseGenerationRecord).where(
        AICaseGenerationRecord.id == record_id,
        AICaseGenerationRecord.tenant_id == current_user.tenant_id,
    )
    result = await db.execute(stmt)
    record = result.scalar_one_or_none()
    
    if not record:
        raise HTTPException(status_code=404, detail="Record not found")
        
    if not record.xmind_status == "success":
        raise HTTPException(status_code=400, detail="Test analysis file not generated or failed")
        
    base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
    file_path = os.path.join(base_dir, "storage", "xmind", f"analysis_{record.id}.opml")
    
    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="File not found on disk")
        
    doc_name = record.extra_config.get("doc_name", "测试分析") if record.extra_config else "测试分析"
    filename = f"{doc_name}_分析.opml"
    encoded_filename = urllib.parse.quote(filename)
    
    return FileResponse(
        file_path, 
        media_type="application/xml",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded_filename}"}
    )

@router.put("/cases/{case_id}", response_model=AIGeneratedCaseRead)
async def update_generated_case(
    case_id: uuid.UUID,
    data: AIGeneratedCaseUpdate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """编辑 AI 生成的待审用例"""
    stmt = (
        select(AIGeneratedCase)
        .join(AICaseGenerationRecord, AICaseGenerationRecord.id == AIGeneratedCase.record_id)
        .where(
            AIGeneratedCase.id == case_id,
            AICaseGenerationRecord.tenant_id == current_user.tenant_id,
        )
    )
    result = await db.execute(stmt)
    case = result.scalar_one_or_none()
    if not case:
        raise HTTPException(404, "Case not found")
    
    for key, value in data.model_dump(exclude_unset=True).items():
        setattr(case, key, value)
    
    await db.commit()
    await db.refresh(case)
    return case

@router.post("/records/{record_id}/control")
async def manage_batch_task(
    record_id: uuid.UUID,
    action: str = Query(..., pattern="^(pause|resume|terminate)$"),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """控制生成任务：暂停、继续、终止"""
    stmt = select(AICaseGenerationRecord).where(
        AICaseGenerationRecord.id == record_id,
        AICaseGenerationRecord.tenant_id == current_user.tenant_id,
    )
    result = await db.execute(stmt)
    record = result.scalar_one_or_none()
    if not record:
        raise HTTPException(404, "Record not found")
    
    if action == "pause":
        if record.status != AITaskStatus.IN_PROGRESS:
            raise HTTPException(400, "Only in_progress tasks can be paused")
        record.status = AITaskStatus.PAUSED
    elif action == "resume":
        if record.status != AITaskStatus.PAUSED:
            raise HTTPException(400, "Only paused tasks can be resumed")
        record.status = AITaskStatus.IN_PROGRESS
    elif action == "terminate":
        record.status = AITaskStatus.TERMINATED
    
    await db.commit()
    return {"message": f"Task {action} successfully", "status": record.status}

from fastapi import APIRouter, Depends, HTTPException, Query, Body

@router.post("/records/{record_id}/accept")
async def accept_generation_results(
    record_id: uuid.UUID,
    folder_id: Optional[uuid.UUID] = Body(None, embed=True),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """部分采纳：只将标记为"保留"（非弃用）的用例导入主库并创建关联文档"""
    # 1. 获取记录和保留的用例（严格多租户隔离与项目写权限校验）
    record_stmt = select(AICaseGenerationRecord).where(
        AICaseGenerationRecord.id == record_id,
        AICaseGenerationRecord.tenant_id == current_user.tenant_id,
    )
    record = (await db.execute(record_stmt)).scalar_one_or_none()
    if not record:
        raise HTTPException(404, "Record not found")
    if record.project_id is not None:
        from app.modules.projects.facade import assert_project_collaborate_by_id

        await assert_project_collaborate_by_id(db, current_user, record.project_id)
    
    cases_stmt = select(AIGeneratedCase).where(
        AIGeneratedCase.record_id == record_id,
        AIGeneratedCase.status != "rejected"  # 只采纳非弃用的用例（保留的）
    )
    accepted_cases = (await db.execute(cases_stmt)).scalars().all()
    if not accepted_cases:
        raise HTTPException(400, "没有可导入的用例（所有用例均已标记为弃用）")
    
    # 2. 获取文档关联
    # 如果用例有关联的文档，我们直接使用它们
    # 如果没有（手动模式），则创建一个汇总文档
    
    # 按照 document_id 分组导入
    doc_to_cases = {}
    for ac in accepted_cases:
        doc_to_cases.setdefault(ac.document_id, []).append(ac)
    
    imported_count = 0
    new_docs_map = {} # Mapping original_doc_id -> new_ai_doc_id

    new_doc_id = None
    for orig_doc_id, cases in doc_to_cases.items():
        # 为每个原始文档（或无文档的手动模式）创建一个 AI 关联文档
        # 改进命名逻辑：优先从原始文档获取，其次从记录元数据获取，最后使用默认值
        base_name = "AI生成需求"
        if orig_doc_id:
            orig_doc = (
                await db.execute(
                    select(RequirementDocument).where(
                        RequirementDocument.id == orig_doc_id,
                        RequirementDocument.tenant_id == current_user.tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if orig_doc:
                base_name = orig_doc.name
            else:
                # 尝试从 record.extra_config 中查找备份的名称
                base_name = (record.extra_config or {}).get("doc_name", base_name)
        elif record.extra_config and record.extra_config.get("doc_name"):
            base_name = record.extra_config.get("doc_name")
        
        doc_name = f"{base_name}-AI"
        doc_code = "AI" + str(uuid.uuid4())[:4].upper()
        
        new_doc = RequirementDocument(
            tenant_id=current_user.tenant_id,
            project_id=record.project_id,
            name=doc_name,
            code=doc_code,
            created_by_id=current_user.id,
            status="completed",
            source="library",
            is_ai=True,
            parent_id=folder_id,
            link=f"/api/v1/ai/generate/records/{record.id}/xmind" if record.xmind_status == "success" else None
        )
        db.add(new_doc)
        await db.flush()
        new_doc_id = new_doc.id # Capture for return
        
        # 获取文档编码用于生成用例编号
        prefix = f"TC_{new_doc.code.upper()}_"
        
        # 查询当前最大编号
        max_num_stmt = (
            select(TestCase.case_number)
            .where(TestCase.document_id == new_doc.id)
            .where(TestCase.case_number.like(f"{prefix}%"))
            .order_by(TestCase.case_number.desc())
            .limit(1)
        )
        max_num_result = await db.execute(max_num_stmt)
        last_number = max_num_result.scalar()
        
        # 计算起始编号
        current_num = 1
        if last_number:
            try:
                num_part = last_number[len(prefix):]
                if num_part.isdigit():
                    current_num = int(num_part) + 1
            except (ValueError, IndexError):
                current_num = 1
        
        # 3. 迁移用例（若从关联需求发起 AI 生成，校验同租户/同项目归属后自动回绑 TestCase.requirement_id）
        from app.core.module_registry import module_registry
        from app.modules.test_management.service import CaseStepsCodec

        linked_req_uuid: uuid.UUID | None = None
        raw_req_id = (record.extra_config or {}).get("requirement_id") if isinstance(record.extra_config, dict) else None
        if raw_req_id and module_registry.is_enabled("work_items"):
            from app.modules.work_items.facade import resolve_valid_requirement_id

            linked_req_uuid = await resolve_valid_requirement_id(
                db,
                tenant_id=current_user.tenant_id,
                raw_req_id=raw_req_id,
                project_id=record.project_id,
            )

        for ac in cases:
            case_number = f"{prefix}{current_num:03d}"
            steps_json, sync_steps, sync_exp = CaseStepsCodec.sync_fields(
                steps_json=None, steps=ac.steps or "", expected_result=ac.expected or ""
            )
            test_case = TestCase(
                tenant_id=current_user.tenant_id,
                project_id=record.project_id,
                requirement_id=linked_req_uuid,
                document_id=new_doc.id,
                case_number=case_number,
                title=ac.title,
                precondition=ac.precondition,
                steps=sync_steps,
                expected_result=sync_exp,
                steps_json=steps_json,
                priority=ac.priority,
                case_type=ac.case_type,
                module=ac.module,
                platforms=["web"],
                status="active",
                review_status="pending",
                created_by_id=current_user.id,
            )
            db.add(test_case)
            current_num += 1
            imported_count += 1
            
            # 标记该生成的用例为已采纳
            ac.status = "accepted"
    
    await db.commit()
    return {"message": f"Successfully imported {len(accepted_cases)} cases", "document_id": new_doc_id}


@router.post("/records/{record_id}/accept-all")
async def accept_all_generation_results(
    record_id: uuid.UUID,
    folder_id: Optional[uuid.UUID] = Body(None, embed=True),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """全部采纳：将所有用例（不区分保留/弃用标记）导入主库并创建关联文档"""
    # 1. 获取记录和所有用例（严格多租户隔离与项目写权限校验）
    record_stmt = select(AICaseGenerationRecord).where(
        AICaseGenerationRecord.id == record_id,
        AICaseGenerationRecord.tenant_id == current_user.tenant_id,
    )
    record = (await db.execute(record_stmt)).scalar_one_or_none()
    if not record:
        raise HTTPException(404, "Record not found")
    if record.project_id is not None:
        from app.modules.projects.facade import assert_project_collaborate_by_id

        await assert_project_collaborate_by_id(db, current_user, record.project_id)
    
    cases_stmt = select(AIGeneratedCase).where(
        AIGeneratedCase.record_id == record_id
        # 不过滤任何状态 - 全部采纳
    )
    all_cases = (await db.execute(cases_stmt)).scalars().all()
    if not all_cases:
        raise HTTPException(400, "没有可导入的用例")
    
    # 2. 按 document_id 分组导入（逻辑与 accept 一致）
    doc_to_cases = {}
    for ac in all_cases:
        doc_to_cases.setdefault(ac.document_id, []).append(ac)
    
    imported_count = 0
    new_doc_id = None
    
    for orig_doc_id, cases in doc_to_cases.items():
        # 改进命名逻辑
        base_name = "AI生成需求"
        if orig_doc_id:
            orig_doc = (
                await db.execute(
                    select(RequirementDocument).where(
                        RequirementDocument.id == orig_doc_id,
                        RequirementDocument.tenant_id == current_user.tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if orig_doc:
                base_name = orig_doc.name
            else:
                base_name = (record.extra_config or {}).get("doc_name", base_name)
        elif record.extra_config and record.extra_config.get("doc_name"):
            base_name = record.extra_config.get("doc_name")
            
        doc_name = f"{base_name}-AI"
        doc_code = "AI" + str(uuid.uuid4())[:4].upper()
        
        new_doc = RequirementDocument(
            tenant_id=current_user.tenant_id,
            project_id=record.project_id,
            name=doc_name,
            code=doc_code,
            created_by_id=current_user.id,
            status="completed",
            source="library",
            is_ai=True,
            parent_id=folder_id,
            link=f"/api/v1/ai/generate/records/{record.id}/xmind" if record.xmind_status == "success" else None
        )
        db.add(new_doc)
        await db.flush()
        new_doc_id = new_doc.id
        
        prefix = f"TC_{new_doc.code.upper()}_"
        
        max_num_stmt = (
            select(TestCase.case_number)
            .where(TestCase.document_id == new_doc.id)
            .where(TestCase.case_number.like(f"{prefix}%"))
            .order_by(TestCase.case_number.desc())
            .limit(1)
        )
        max_num_result = await db.execute(max_num_stmt)
        last_number = max_num_result.scalar()
        
        current_num = 1
        if last_number:
            try:
                num_part = last_number[len(prefix):]
                if num_part.isdigit():
                    current_num = int(num_part) + 1
            except (ValueError, IndexError):
                current_num = 1
        
        from app.core.module_registry import module_registry
        from app.modules.test_management.service import CaseStepsCodec

        linked_req_uuid_all: uuid.UUID | None = None
        raw_req_id_all = (record.extra_config or {}).get("requirement_id") if isinstance(record.extra_config, dict) else None
        if raw_req_id_all and module_registry.is_enabled("work_items"):
            from app.modules.work_items.facade import resolve_valid_requirement_id

            linked_req_uuid_all = await resolve_valid_requirement_id(
                db,
                tenant_id=current_user.tenant_id,
                raw_req_id=raw_req_id_all,
                project_id=record.project_id,
            )

        for ac in cases:
            case_number = f"{prefix}{current_num:03d}"
            steps_json, sync_steps, sync_exp = CaseStepsCodec.sync_fields(
                steps_json=None, steps=ac.steps or "", expected_result=ac.expected or ""
            )
            test_case = TestCase(
                tenant_id=current_user.tenant_id,
                project_id=record.project_id,
                requirement_id=linked_req_uuid_all,
                document_id=new_doc.id,
                case_number=case_number,
                title=ac.title,
                precondition=ac.precondition,
                steps=sync_steps,
                expected_result=sync_exp,
                steps_json=steps_json,
                priority=ac.priority,
                case_type=ac.case_type,
                module=ac.module,
                platforms=["web"],
                status="active",
                review_status="pending",
                created_by_id=current_user.id,
            )
            db.add(test_case)
            current_num += 1
            imported_count += 1
            ac.status = "accepted"
    
    await db.commit()
    return {"message": f"Successfully imported {len(all_cases)} cases", "document_id": new_doc_id}


@router.post("/records/cleanup-stuck")
async def cleanup_stuck_tasks(
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """清理所有处于进行中(in_progress)或排队中(queuing)的任务，将其标记为失败"""
    stmt = (
        update(AICaseGenerationRecord)
        .where(
            AICaseGenerationRecord.tenant_id == current_user.tenant_id,
            AICaseGenerationRecord.status.in_([AITaskStatus.IN_PROGRESS, AITaskStatus.QUEUING]),
        )
        .values(
            status=AITaskStatus.FAILED,
            extra_config={"error": "任务被手动清理或系统重置。请重试。"}
        )
    )
    res = await db.execute(stmt)
    await db.commit()
    return {"message": f"成功清理 {res.rowcount} 个僵尸任务", "count": res.rowcount}
