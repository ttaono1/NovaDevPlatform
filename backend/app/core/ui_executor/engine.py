"""
UI 自动化执行引擎
"""

import os
import uuid
import logging
from typing import Optional, Dict, Any, List
from datetime import datetime

from app.core.ui_executor.browser import PlaywrightBrowser
from app.core.ui_executor.agent import UIAgent
from app.models.ai_task import AITaskStatus
from app.models.ui_test import UITestTask, UIStep

logger = logging.getLogger(__name__)

class UIExecutorEngine:
    def __init__(self, agent: UIAgent, max_steps: int = 15):
        self.agent = agent
        self.max_steps = max_steps
        self.artifacts_dir = "static/ui_test_artifacts"
        os.makedirs(self.artifacts_dir, exist_ok=True)

    async def run(self, task_id: uuid.UUID, prompt: str, start_url: Optional[str] = None):
        """执行整个 UI 测试流程"""
        from app.services.ui_test_service import ui_test_service
        task_dir = os.path.join(self.artifacts_dir, str(task_id))
        os.makedirs(task_dir, exist_ok=True)
        
        browser = PlaywrightBrowser(headless=True, video_dir=task_dir)
        await browser.start()
        
        history = []
        try:
            if start_url:
                await browser.navigate(start_url)
            
            for i in range(1, self.max_steps + 1):
                # 1. 捕获当前页面状态
                screenshot_name = f"step_{i}.png"
                screenshot_path = os.path.join(task_dir, screenshot_name)
                page_state = await browser.capture_state(screenshot_path)
                
                # 2. AI 决定下一步
                decision = await self.agent.decide_action(prompt, page_state, history)
                logger.info(f"AI Decision (Step {i}): {decision}")
                
                # 记录步骤到数据库
                step_data = {
                    "sequence": i,
                    "action": decision["action"],
                    "target": str(decision.get("target", "")),
                    "value": str(decision.get("value", "")),
                    "description": decision.get("thought", ""),
                    "screenshot_path": f"/{screenshot_path}",
                    "status": "success"
                }
                await ui_test_service.add_step(task_id, step_data)
                history.append(step_data)
                
                # 检查是否结束
                if decision["action"] == "finish":
                    await ui_test_service.update_task_status(task_id, AITaskStatus.COMPLETED)
                    return
                elif decision["action"] == "fail":
                    await ui_test_service.update_task_status(task_id, AITaskStatus.FAILED, error_message=decision.get("thought"))
                    return
                
                # 3. 执行动作
                try:
                    await browser.execute_action(
                        decision["action"], 
                        target=decision.get("target"), 
                        value=decision.get("value")
                    )
                except Exception as e:
                    logger.error(f"Action execution failed: {e}")
                    # 可以在这里实现自动重试逻辑
            
            await ui_test_service.update_task_status(task_id, AITaskStatus.FAILED, error_message="Reached max steps without completion.")
            
        except Exception as e:
            logger.exception("UI test execution crashed")
            await ui_test_service.update_task_status(task_id, AITaskStatus.FAILED, error_message=str(e))
        finally:
            await browser.stop()
            # 查找录屏文件并更新
            await self._update_video_path(task_id, task_dir)

    async def _update_video_path(self, task_id: uuid.UUID, task_dir: str):
        """查找 Playwright 生成的 WebM 视频并记录路径"""
        from app.core.database import async_session_factory
        from sqlalchemy import select
        
        # Playwright 的视频文件名是随机生成的，通常在一个子目录中
        videos = [f for f in os.listdir(task_dir) if f.endswith(".webm")]
        if videos:
            video_url = f"/{os.path.join(task_dir, videos[0])}"
            async with async_session_factory() as db:
                stmt = select(UITestTask).where(UITestTask.id == task_id)
                res = await db.execute(stmt)
                task = res.scalar_one_or_none()
                if task:
                    task.video_path = video_url
                    await db.commit()
