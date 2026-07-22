"""
项目公共规范AI解析——异步任务记录

之前"AI解析项目公共规范文档"是同步接口,前端要一直等LLM调用返回(可能耗时较长,
容易撞上前端axios默认30s超时),弹窗关不掉。跟自愈诊断/AI报告分析同一套改法:
提交后立即建一条 status='pending' 的占位记录并返回,真正的AI调用放后台任务里做,
前端拿到id后轮询这张表直到状态变化。
"""

from typing import Optional
import uuid

from sqlalchemy import String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel


class ProjectRuleExtractionAttempt(BaseModel):
    __tablename__ = "project_rule_extraction_attempts"

    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True, comment="发起解析时选中的项目,可能未选择"
    )
    status: Mapped[str] = mapped_column(
        String(20), default="pending", nullable=False, comment="pending/done/failed"
    )
    result_json: Mapped[Optional[dict]] = mapped_column(
        JSONB, nullable=True, comment="解析结果,字段对齐ProjectGenerationConfigExtractResult"
    )
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
