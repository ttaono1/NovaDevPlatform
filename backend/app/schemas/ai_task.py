"""
AI 测试用例生成记录和生成的用例的 Pydantic 模型
"""

from uuid import UUID
from datetime import datetime
from typing import List, Optional, Any
from pydantic import BaseModel, Field
from app.models.ai_task import AITaskStatus

class AIGeneratedCaseBase(BaseModel):
    title: str
    document_id: Optional[UUID] = None
    priority: str = "P1"
    precondition: Optional[str] = None
    steps: str
    expected: str
    status: str = "pending"
    module: Optional[str] = None
    case_type: Optional[str] = "功能测试"

class AIGeneratedCaseCreate(AIGeneratedCaseBase):
    record_id: UUID

class AIGeneratedCaseRead(AIGeneratedCaseBase):
    id: UUID
    record_id: UUID
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True

class AIGeneratedCaseUpdate(BaseModel):
    title: Optional[str] = None
    priority: Optional[str] = None
    precondition: Optional[str] = None
    steps: Optional[str] = None
    expected: Optional[str] = None
    status: Optional[str] = None
    module: Optional[str] = None
    case_type: Optional[str] = None

class AICaseGenerationRecordBase(BaseModel):
    project_id: Optional[UUID] = None
    document_ids: List[str] = []
    archive_month: int = 6
    extra_config: Optional[dict] = None

class AICaseGenerationRecordCreate(AICaseGenerationRecordBase):
    pass

class AICaseGenerationRecordRead(AICaseGenerationRecordBase):
    id: UUID
    status: AITaskStatus
    case_count: int
    model_id: Optional[str] = None
    model_name: Optional[str] = None
    prompt_id: Optional[str] = None
    prompt_name: Optional[str] = None
    xmind_requested: bool = False
    xmind_status: Optional[str] = None
    xmind_file_url: Optional[str] = None
    created_by_id: Optional[UUID] = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True

class AICaseGenerationRecordUpdate(BaseModel):
    status: Optional[AITaskStatus] = None
    case_count: Optional[int] = None
    archive_month: Optional[int] = None
