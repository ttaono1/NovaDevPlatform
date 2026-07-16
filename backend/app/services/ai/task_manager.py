"""
AI 生成任务管理器
处理后台队列、排队逻辑和 AI 生成调用。
"""

import asyncio
import uuid
import logging
from typing import List
from datetime import datetime, timezone
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.ai_task import AICaseGenerationRecord, AIGeneratedCase, AITaskStatus
from app.models.requirement_document import RequirementDocument
from app.services.ai.generator import TestCaseGenerator
from app.services.ai.ingestion import DocumentLoader
import os
import json

logger = logging.getLogger(__name__)

class AITaskManager:
    """
    AI 任务管理器 (单例或按需实例化)
    """
    def __init__(self, db_factory: async_sessionmaker[AsyncSession]):
        self.db_factory = db_factory
        self.generator = TestCaseGenerator()

    async def wait_for_turn(self, record_id: uuid.UUID, poll_interval: int = 5) -> bool:
        """
        Unified wait logic for both background and streaming tasks.
        Ensures global FIFO (First-In, First-Out) order.
        Returns True if the task can proceed, False if it was cancelled/terminated.
        """
        wait_count = 0
        while True:
            async with self.db_factory() as db:
                record = await db.get(AICaseGenerationRecord, record_id)
                # If record is gone or already stopped, don't proceed
                if not record or record.status in [AITaskStatus.TERMINATED, AITaskStatus.FAILED, AITaskStatus.COMPLETED]:
                    return False
                
                # 1. Check if any OTHER task is IN_PROGRESS
                in_progress_stmt = select(AICaseGenerationRecord).where(
                    AICaseGenerationRecord.status == AITaskStatus.IN_PROGRESS,
                    AICaseGenerationRecord.id != record_id
                )
                in_progress_result = await db.execute(in_progress_stmt)
                if not in_progress_result.scalar():
                    # 2. FIFO check: are there any QUEUING tasks created strictly BEFORE this one?
                    fifo_stmt = select(AICaseGenerationRecord).where(
                        AICaseGenerationRecord.status == AITaskStatus.QUEUING,
                        AICaseGenerationRecord.created_at < record.created_at,
                        AICaseGenerationRecord.id != record_id
                    )
                    fifo_result = await db.execute(fifo_stmt)
                    if not fifo_result.scalar():
                        # Success! Claim the lock
                        record.status = AITaskStatus.IN_PROGRESS
                        await db.commit()
                        logger.info(f"Task {record_id} captured the lock (waited {wait_count}s)")
                        return True
                
            if wait_count % 30 == 0:
                logger.info(f"Task {record_id} is waiting for its turn (total waited {wait_count}s)...")
            
            wait_count += poll_interval
            await asyncio.sleep(poll_interval)

    async def process_task(self, record_id: uuid.UUID):
        """处理指定的生成任务"""
        # 1. Wait for turn using unified logic
        can_proceed = await self.wait_for_turn(record_id)
        if not can_proceed:
            return

        async with self.db_factory() as db:
            record = await db.get(AICaseGenerationRecord, record_id)
            if not record: return
            
            try:
                # 2. 获取文档内容
                all_cases = []
                
                # Determine what to process: documents or manual text
                items_to_process = record.document_ids
                if not items_to_process and record.extra_config and record.extra_config.get("mode") == "manual":
                    items_to_process = ["__manual__"]

                for doc_id_str in items_to_process:
                    # 检查是否有终止信号
                    await db.refresh(record)
                    if record.status == AITaskStatus.TERMINATED:
                        logger.info(f"Task {record_id} terminated")
                        return
                    
                    doc_id = None
                    doc_content = ""
                    
                    if doc_id_str == "__manual__":
                        # Manual Mode
                        doc_content = record.extra_config.get("requirement_text", "")
                        if not doc_content:
                            doc_content = "（手动输入模式 - 内容为空）"
                    else:
                        # Document Mode
                        doc_id = uuid.UUID(doc_id_str)
                        doc = await db.get(RequirementDocument, doc_id)
                        if not doc: continue
                        
                        # 获取文档的真实内容
                        base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
                        upload_dir = os.path.join(base_dir, "storage", "documents")
                        ext = os.path.splitext(doc.filename or "")[1].lower()
                        file_path = os.path.join(upload_dir, f"{doc.id}{ext}")
                        
                        if os.path.exists(file_path):
                            try:
                                doc_content = DocumentLoader.load_file(file_path)
                            except Exception as e:
                                    logger.error(f"Error loading file {file_path}: {e}")
                                    doc_content = f"Error reading document: {str(e)}"
                        else:
                            doc_content = f"Error: File not found for document {doc.name}"

                        if not doc_content:
                            doc_content = f"需求文档: {doc.name}\n(内容为空)"
                    
                    # 3. 调用 AI 生成
                    model_id = record.extra_config.get("model_id") if record.extra_config else None
                    prompt_id = record.extra_config.get("prompt_id") if record.extra_config else None
                    
                    # For diagnostic logging
                    raw_full_content = ""
                    if hasattr(self.generator, "stream_generate_test_case"):
                        # If we used streaming in background (not common here, but good for raw capture)
                        # Actually process_task usually uses generate_test_case (non-stream)
                        pass

                    result = await self.generator.generate_test_case(
                        requirement_text=doc_content,
                        project_id=str(record.project_id) if record.project_id else None,
                        model_id=model_id,
                        prompt_id=prompt_id
                    )
                    
                    # 诊断日志：如果没生成出用例，记录一下
                    if not result:
                        debug_dir = os.path.join(os.getcwd(), "logs/ai_debug")
                        os.makedirs(debug_dir, exist_ok=True)
                        debug_file = os.path.join(debug_dir, f"fail_bg_raw_{record.id}_{datetime.now().strftime('%H%M%S')}.txt")
                        with open(debug_file, "w", encoding="utf-8") as f:
                            f.write(f"TASK_ID: {record.id}\nMODEL: {record.model_name}\n")
                            f.write("--- GEN_RESULT_EMPTY ---\n")
                        logger.warning(f"Background task {record.id} generated 0 cases.")
                    
                    # 4. 写入待审用例
                    for idx, rc in enumerate(result):
                        # Handle steps serialization
                        steps_val = rc.steps
                        if isinstance(steps_val, list):
                            steps_val = json.dumps(steps_val, ensure_ascii=False)
                        
                        generated_case = AIGeneratedCase(
                            record_id=record_id,
                            document_id=doc_id, # Can be None for manual
                            title=rc.title or "未命名用例",
                            priority=rc.priority or "P1",
                            precondition=rc.precondition or rc.description, # Use precondition if available, else description
                            steps=steps_val,
                            expected=rc.expected or "", 
                            case_type=rc.case_type or "功能测试",
                            status="pending",
                            module=rc.module or "",
                            sort_order=idx + 1
                        )
                        db.add(generated_case)
                        all_cases.append(generated_case)
                    
                    await db.flush() # 阶段性保存
                
                # 5. 生成 XMind (OPML) 如果勾选了
                if record.xmind_requested and all_cases:
                    from app.services.ai.opml_exporter import generate_opml
                    
                    try:
                        # 转换 AIGeneratedCase 对象为字典以便复用
                        dict_cases = [
                            {
                                "title": c.title,
                                "priority": c.priority,
                                "precondition": c.precondition,
                                "steps": json.loads(c.steps) if c.steps.startswith('[') else c.steps,
                                "expected": c.expected,
                                "module": c.module
                            } for c in all_cases
                        ]
                        
                        base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
                        xmind_dir = os.path.join(base_dir, "storage", "xmind")
                        os.makedirs(xmind_dir, exist_ok=True)
                        
                        file_name = f"analysis_{record.id}.opml"
                        file_path = os.path.join(xmind_dir, file_name)
                        
                        doc_names = record.extra_config.get("doc_name", "测试分析") if record.extra_config else "测试分析"
                        
                        generate_opml(dict_cases, title=f"{doc_names} XMind分析", filepath=file_path)
                        
                        record.xmind_status = "success"
                        record.xmind_file_url = f"/api/v1/ai/generate/records/{record.id}/xmind"
                    except Exception as e:
                        logger.error(f"Failed to generate OPML for record {record.id}: {str(e)}")
                        record.xmind_status = "failed"
                
                # 6. 完成任务 - 但先检查是否已被外部终止
                await db.refresh(record)
                if record.status == AITaskStatus.TERMINATED:
                    logger.info(f"Task {record_id} was terminated externally, skipping completion")
                    return
                
                record.status = AITaskStatus.COMPLETED
                record.case_count = len(all_cases)
                await db.commit()
                logger.info(f"Task {record_id} completed with {len(all_cases)} cases")
                
            except Exception as e:
                import traceback
                error_detail = traceback.format_exc()
                logger.error(f"Error processing AI task {record_id}: {str(e)}\n{error_detail}")
                
                # Use a fresh session to record the error, because the current 'db' might be in a failed/aborted state
                async with self.db_factory() as error_db:
                    record = await error_db.get(AICaseGenerationRecord, record_id)
                    if record:
                        record.status = AITaskStatus.FAILED
                        config = dict(record.extra_config or {})
                        config["error"] = str(e)
                        config["traceback"] = error_detail
                        record.extra_config = config
                        await error_db.commit()

# 全局管理器获取逻辑
_task_manager = None

def get_task_manager() -> AITaskManager:
    global _task_manager
    if _task_manager is None:
        from app.core.database import async_session_factory
        _task_manager = AITaskManager(async_session_factory)
    return _task_manager
