"""
混合 UI 执行引擎 (Hybrid UI Executor)
实现“传统定位优先 + AI 语义兜底”的执行逻辑
"""

import os
import uuid
import logging
import asyncio
from typing import Optional, List, Dict, Any
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.ui_executor.browser import PlaywrightBrowser
from app.core.ui_executor.agent import UIAgent
from app.models.test_step import TestStep, StepType
from app.models.ui_element import UIElement, UIElementLocator, LocatorType
from app.models.execution_details import StepExecution
from app.models.test_execution import TestExecution, ExecutionStatus

logger = logging.getLogger(__name__)

class HybridUIExecutor:
    def __init__(
        self, 
        db: AsyncSession, 
        agent: UIAgent, 
        browser: PlaywrightBrowser,
        artifacts_dir: str = "static/ui_test_artifacts"
    ):
        self.db = db
        self.agent = agent
        self.browser = browser
        self.artifacts_dir = artifacts_dir
        os.makedirs(self.artifacts_dir, exist_ok=True)

    async def execute_scenario(self, execution_id: uuid.UUID, steps: List[TestStep]):
        """执行一个完整的场景"""
        task_dir = os.path.join(self.artifacts_dir, str(execution_id))
        os.makedirs(task_dir, exist_ok=True)

        try:
            for step in steps:
                await self._execute_step(execution_id, step, task_dir)
        except Exception as e:
            logger.exception(f"Scenario execution failed at step: {e}")
            raise

    async def _execute_step(self, execution_id: uuid.UUID, step: TestStep, task_dir: str):
        """执行单个步骤，包含 AI 智能识别逻辑"""
        logger.info(f"Executing step: {step.name} ({step.step_type})")
        
        # 记录执行开始 (简化处理，实际可能需要更详细的对象)
        start_time = datetime.now()
        
        if step.step_type == StepType.UI_ACTION:
            await self._handle_ui_action(execution_id, step, task_dir)
        elif step.step_type == StepType.AI_EXPLORE:
            await self._handle_ai_explore(execution_id, step, task_dir)
        else:
            # 其他步骤类型（HTTP, Script 等）调用通用执行器
            # 这里暂时简化为日志
            logger.warning(f"Steptype {step.step_type} integration pending")

    async def _handle_ui_action(self, execution_id: uuid.UUID, step: TestStep, task_dir: str):
        config = step.step_config
        action = config.get("action")
        value = config.get("value")
        
        target_selector = None
        
        # 1. 尝试确定定位器 (Prioritized Locators)
        if step.element_id:
            # 从元素库获取所有定位器
            query = select(UIElement).where(UIElement.id == step.element_id).options(selectinload(UIElement.locators))
            result = await self.db.execute(query)
            element = result.scalar_one_or_none()
            
            if element:
                locators = [l.value for l in sorted(element.locators, key=lambda x: x.priority, reverse=True) 
                           if l.type in (LocatorType.XPATH, LocatorType.CSS, LocatorType.ID)]
                
                # 尝试传统定位器
                target_selector = await self.browser.try_locators(locators)
                
                # 2. 如果传统定位失败，启动 AI 自愈
                if not target_selector:
                    logger.info(f"Element {element.name} locator failed. Starting AI self-healing...")
                    screenshot_path = os.path.join(task_dir, f"heal_{step.id}.png")
                    page_state = await self.browser.capture_state(screenshot_path)
                    
                    # 使用元素描述或 Prompt 进行识别
                    resolve_desc = element.description or element.name
                    ai_res = await self.agent.resolve_element(resolve_desc, page_state)
                    
                    if ai_res.get("id") is not None:
                        # 获取 AI 识别到的元素的临时选择器
                        idx = int(ai_res["id"])
                        target_selector = await self.browser.get_element_selector_by_index(idx)
                        
                        if target_selector:
                            logger.info(f"AI healed element {element.name} with selector: {target_selector}")
                            # 触发自愈持久化：保存新定位器
                            await self._persist_healing(step.element_id, target_selector)
        
        # 3. 兜底使用步骤中硬编码的 selector
        if not target_selector and config.get("selector"):
            target_selector = config.get("selector")

        if not target_selector and action not in ("navigate", "wait", "screenshot"):
            raise ValueError(f"Could not resolve target for step {step.name}")

        # 4. 执行具体动作
        try:
            await self.browser.execute_action(action, target=target_selector, value=value)
        except Exception as e:
            # 记录失败截图
            fail_shot = os.path.join(task_dir, f"fail_{step.id}.png")
            await self.browser.page.screenshot(path=fail_shot)
            raise e

    async def _handle_ai_explore(self, execution_id: uuid.UUID, step: TestStep, task_dir: str):
        """处理 AI 探索性任务"""
        config = step.step_config
        goal = config.get("goal")
        max_steps = config.get("max_steps", 10)
        
        history = []
        for i in range(max_steps):
            screenshot_path = os.path.join(task_dir, f"explore_{step.id}_{i}.png")
            page_state = await self.browser.capture_state(screenshot_path)
            
            decision = await self.agent.decide_action(goal, page_state, history)
            
            if decision["action"] == "finish":
                logger.info(f"AI Explore finished: {decision.get('thought')}")
                break
            if decision["action"] == "fail":
                raise Exception(f"AI Explore failed: {decision.get('thought')}")
                
            await self.browser.execute_action(
                decision["action"], 
                target=decision.get("target"), 
                value=decision.get("value")
            )
            history.append(decision)

    async def _persist_healing(self, element_id: uuid.UUID, new_selector: str):
        """将 AI 识别到的新定位器存入数据库"""
        try:
            # 检查是否已存在相同的定位器，避免重复
            # 简单起见，这里直接新增一个优先级较高的定位器
            new_loc = UIElementLocator(
                element_id=element_id,
                type=LocatorType.CSS if new_selector.startswith(("#", ".")) else LocatorType.XPATH,
                value=new_selector,
                priority=10, # 高优先级
                confidence=0.8
            )
            self.db.add(new_loc)
            await self.db.flush()
            logger.info(f"Auto-healed locator persisted for element {element_id}")
        except Exception as e:
            logger.error(f"Failed to persist healing: {e}")
