"""
AI-UI 自动化测试 API
"""

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List
import uuid

from app.core.database import get_async_session
from app.schemas.ui_test import UITestTaskCreate, UITestTaskRead, UITestTaskList
from app.services.ui_test_service import ui_test_service
from app.api.deps import get_current_user
from app.models.user import User

router = APIRouter()

@router.post("/", response_model=UITestTaskRead)
async def create_ui_test_task(
    *,
    db: AsyncSession = Depends(get_async_session),
    task_in: UITestTaskCreate,
    current_user: User = Depends(get_current_user),
    background_tasks: BackgroundTasks
):
    """
    创建 AI-UI 自动化测试任务
    """
    task = await ui_test_service.create_task(db, task_in=task_in, user_id=current_user.id, tenant_id=current_user.tenant_id)
    background_tasks.add_task(ui_test_service.run_task, task.id)
    return task

@router.get("/", response_model=List[UITestTaskList])
async def list_ui_test_tasks(
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
    skip: int = 0,
    limit: int = 100
):
    """
    获取 UI 测试任务列表
    """
    return await ui_test_service.get_tasks(db, tenant_id=current_user.tenant_id, skip=skip, limit=limit)

@router.get("/{task_id}", response_model=UITestTaskRead)
async def get_ui_test_task(
    task_id: str,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user)
):
    """
    获取单个 UI 测试任务详情
    """
    task = await ui_test_service.get_task(db, task_id=task_id, tenant_id=current_user.tenant_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found or access denied")
    return task
