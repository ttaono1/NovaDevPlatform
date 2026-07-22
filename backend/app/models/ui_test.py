"""
UI 自动化测试任务模型
"""

import uuid
from sqlalchemy import ForeignKey, String, Integer, Text, JSON
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from typing import List

from app.models.base import BaseModel, UserTrackingMixin
from app.models.ai_task import AITaskStatus

class UITestTask(BaseModel, UserTrackingMixin):
    """
    AI-UI 自动化测试任务
    """
    __tablename__ = "ui_test_tasks"

    prompt: Mapped[str] = mapped_column(
        String(1000), 
        nullable=False, 
        comment="用户自然语言指令"
    )
    
    status: Mapped[AITaskStatus] = mapped_column(
        String(20),
        default=AITaskStatus.QUEUING,
        nullable=False,
        comment="任务状态",
    )
    
    start_url: Mapped[str | None] = mapped_column(
        String(500), 
        nullable=True, 
        comment="起始 URL"
    )
    
    error_message: Mapped[str | None] = mapped_column(
        Text, 
        nullable=True, 
        comment="错误信息"
    )
    
    video_path: Mapped[str | None] = mapped_column(
        String(500), 
        nullable=True, 
        comment="录屏文件路径"
    )

    model_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), 
        nullable=True, 
        comment="使用的 AI 模型 ID"
    )

    prompt_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), 
        nullable=True, 
        comment="使用的提示词 ID"
    )

    # Relationships
    steps: Mapped[List["UIStep"]] = relationship(
        "UIStep", 
        back_populates="task", 
        cascade="all, delete-orphan",
        order_by="UIStep.sequence"
    )

class UIStep(BaseModel):
    """
    UI 自动化测试步骤记录
    """
    __tablename__ = "ui_test_steps"

    task_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), 
        ForeignKey("ui_test_tasks.id", ondelete="CASCADE"), 
        nullable=False, 
        index=True
    )
    
    sequence: Mapped[int] = mapped_column(
        Integer, 
        nullable=False, 
        comment="步骤执行序号"
    )
    
    action: Mapped[str] = mapped_column(
        String(50), 
        nullable=False, 
        comment="动作类型 (click, type, navigate, etc.)"
    )
    
    target: Mapped[str | None] = mapped_column(
        String(500), 
        nullable=True, 
        comment="操作目标信息 (Selector/Element Text)"
    )
    
    value: Mapped[str | None] = mapped_column(
        Text, 
        nullable=True, 
        comment="输入内容/参数"
    )
    
    description: Mapped[str | None] = mapped_column(
        Text, 
        nullable=True, 
        comment="AI 对此步骤的推理描述"
    )
    
    screenshot_path: Mapped[str | None] = mapped_column(
        String(500), 
        nullable=True, 
        comment="步骤执行后的截图路径"
    )
    
    status: Mapped[str] = mapped_column(
        String(20), 
        default="success", 
        comment="步骤执行状态 (success/failed)"
    )

    # Relationship
    task: Mapped["UITestTask"] = relationship("UITestTask", back_populates="steps")
