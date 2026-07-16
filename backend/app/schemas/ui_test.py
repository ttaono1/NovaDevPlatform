"""
UI 自动化测试 Pydantic 模式
"""

from uuid import UUID
from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, Field

from app.models.ai_task import AITaskStatus

class UIStepBase(BaseModel):
    sequence: int
    action: str
    target: Optional[str] = None
    value: Optional[str] = None
    description: Optional[str] = None
    screenshot_path: Optional[str] = None
    status: str = "success"

class UIStepCreate(UIStepBase):
    pass

class UIStepRead(UIStepBase):
    id: UUID
    task_id: UUID
    created_at: datetime
    
    class Config:
        from_attributes = True

class UITestTaskBase(BaseModel):
    prompt: str = Field(..., max_length=1000)
    start_url: Optional[str] = Field(None, max_length=500)

class UITestTaskCreate(UITestTaskBase):
    model_id: Optional[UUID] = None
    prompt_id: Optional[UUID] = None

class UITestTaskRead(UITestTaskBase):
    id: UUID
    status: AITaskStatus
    error_message: Optional[str] = None
    video_path: Optional[str] = None
    created_at: datetime
    updated_at: datetime
    steps: List[UIStepRead] = []
    
    created_by_id: Optional[UUID] = None

    class Config:
        from_attributes = True

class UITestTaskList(BaseModel):
    id: UUID
    prompt: str
    status: AITaskStatus
    created_at: datetime
    created_by_username: Optional[str] = None

    class Config:
        from_attributes = True
