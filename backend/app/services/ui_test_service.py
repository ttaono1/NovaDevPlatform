"""
UI 自动化测试业务逻辑
"""

import uuid
from typing import List, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, desc
from sqlalchemy.orm import selectinload

from app.models.ui_test import UITestTask, UIStep
from app.models.ai_task import AITaskStatus
from app.models.config import AIModelConfig
from app.models.prompt import PromptTemplate
from app.schemas.ui_test import UITestTaskCreate
from app.core.database import async_session_factory
from app.services.ai.generator import OpenAILLM, GeminiLLM, MockLLM
from app.core.ui_executor.agent import UIAgent
from app.core.ui_executor.engine import UIExecutorEngine

class UITestService:
    async def create_task(self, db: AsyncSession, *, task_in: UITestTaskCreate, user_id: uuid.UUID, tenant_id: uuid.UUID) -> UITestTask:
        """创建测试任务"""
        db_obj = UITestTask(
            prompt=task_in.prompt,
            start_url=task_in.start_url,
            model_id=task_in.model_id,
            prompt_id=task_in.prompt_id,
            created_by_id=user_id,
            tenant_id=tenant_id,
            status=AITaskStatus.QUEUING
        )
        db.add(db_obj)
        await db.commit()
        await db.refresh(db_obj)
        return db_obj

    async def get_tasks(self, db: AsyncSession, tenant_id: uuid.UUID, skip: int = 0, limit: int = 100) -> List[UITestTask]:
        """获取任务列表（并按租户过滤）"""
        stmt = (
            select(UITestTask)
            .where(UITestTask.tenant_id == tenant_id)
            .order_by(desc(UITestTask.created_at))
            .offset(skip)
            .limit(limit)
        )
        result = await db.execute(stmt)
        return list(result.scalars().all())

    async def get_task(self, db: AsyncSession, task_id: str, tenant_id: uuid.UUID) -> Optional[UITestTask]:
        """获取任务详情（并按租户校验）"""
        stmt = (
            select(UITestTask)
            .where(UITestTask.id == uuid.UUID(task_id))
            .where(UITestTask.tenant_id == tenant_id)
            .options(selectinload(UITestTask.steps))
        )
        result = await db.execute(stmt)
        return result.scalar_one_or_none()

    async def update_task_status(self, task_id: uuid.UUID, status: AITaskStatus, error_message: Optional[str] = None):
        """更新任务状态 (供背景任务使用)"""
        async with async_session_factory() as db:
            stmt = select(UITestTask).where(UITestTask.id == task_id)
            result = await db.execute(stmt)
            task = result.scalar_one_or_none()
            if task:
                task.status = status
                if error_message:
                    task.error_message = error_message
                await db.commit()

    async def add_step(self, task_id: uuid.UUID, step_data: dict):
        """记录执行步骤"""
        async with async_session_factory() as db:
            db_step = UIStep(task_id=task_id, **step_data)
            db.add(db_step)
            await db.commit()

    async def run_task(self, task_id: uuid.UUID):
        """
        运行 UI 测试任务 (由 BackgroundTasks 调用)
        """
        await self.update_task_status(task_id, AITaskStatus.IN_PROGRESS)
        
        try:
            # 1. 加载任务信息
            async with async_session_factory() as db:
                stmt = select(UITestTask).where(UITestTask.id == task_id)
                res = await db.execute(stmt)
                task = res.scalar_one_or_none()
                if not task:
                    return

                # 2. 获取 AI 模型配置
                cfg = None
                if task.model_id:
                    stmt_cfg = select(AIModelConfig).where(AIModelConfig.id == task.model_id)
                    res_cfg = await db.execute(stmt_cfg)
                    cfg = res_cfg.scalar_one_or_none()
                
                if not cfg:
                    # 获取默认 UI 自动化模型
                    stmt_cfg = select(AIModelConfig).where(AIModelConfig.is_default_ui_automation == True)
                    res_cfg = await db.execute(stmt_cfg)
                    cfg = res_cfg.scalar_one_or_none()
                
                if not cfg:
                    # 再次降级：优先使用默认生成模型
                    stmt_cfg = select(AIModelConfig).where(AIModelConfig.is_default_generate == True)
                    res_cfg = await db.execute(stmt_cfg)
                    cfg = res_cfg.scalar_one_or_none()
                
                if not cfg:
                    # 最后降级：随机取一个启用的
                    stmt_cfg = select(AIModelConfig).limit(1)
                    res_cfg = await db.execute(stmt_cfg)
                    cfg = res_cfg.scalar_one_or_none()

                # 3. 获取提示词配置
                system_prompt = None
                if task.prompt_id:
                    stmt_p = select(PromptTemplate).where(PromptTemplate.id == task.prompt_id)
                    res_p = await db.execute(stmt_p)
                    p_obj = res_p.scalar_one_or_none()
                    if p_obj:
                        system_prompt = p_obj.content
                
                if not system_prompt:
                    # 获取默认 UI 自动化提示词
                    stmt_p = select(PromptTemplate).where(PromptTemplate.type == "ui_automation", PromptTemplate.is_default == True)
                    res_p = await db.execute(stmt_p)
                    p_obj = res_p.scalar_one_or_none()
                    if p_obj:
                        system_prompt = p_obj.content

                # 4. 初始化 LLM
                llm = MockLLM() # Default fallback
                if cfg:
                    if cfg.provider.lower() == "openai":
                        llm = OpenAILLM(api_key=cfg.api_key, model=cfg.model, base_url=cfg.base_url)
                    elif cfg.provider.lower() == "gemini":
                        llm = GeminiLLM(api_key=cfg.api_key, model=cfg.model)

                # 5. 执行自动化
                # 5. 执行自动化
                from app.services.ui.runner import get_ui_runner
                from app.core.executor.context import ExecutionContext
                from app.core.ui_executor.agent import UIAgent
                
                # 初始化 Agent
                agent = UIAgent(llm, system_prompt=system_prompt)
                
                runner = get_ui_runner()
                # 注入 AI Agent (如果 runner 支持)
                if hasattr(runner, "_agent"):
                    runner._agent = agent
                
                # 为单次任务构建伪场景上下文
                context = ExecutionContext()
                step_config = {
                    "action": "ai_explore",
                    "step_type": "ai_explore",
                    "goal": task.prompt,
                    "start_url": task.start_url
                }
                
                # 执行
                res = await runner.execute(
                    step_config=step_config,
                    context=context,
                    execution_id=str(task.id)
                )
                
                # 记录步骤结果到旧的 UIStep 模型 (兼容现有前端)
                if res.response_data and "history" in res.response_data:
                    for h in res.response_data["history"]:
                        await self.add_step(task.id, {
                            "action": h.get("action"),
                            "target": h.get("target"),
                            "value": h.get("value"),
                            "thought": h.get("thought"),
                            "screenshot": h.get("screenshot")
                        })
                
                await self.update_task_status(task.id, AITaskStatus.SUCCESS)
                
        except Exception as e:
            import traceback
            traceback.print_exc()
            await self.update_task_status(task_id, AITaskStatus.FAILED, error_message=str(e))

ui_test_service = UITestService()
