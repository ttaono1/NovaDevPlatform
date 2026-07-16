"""
AI 测试报告模型

测试报告 AI 分析:异步生成一份 HTML 报告文件，可下载、可生成免登录分享链接。
"""

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel


class AiReport(BaseModel):
    """
    每个执行记录最多一份 AI 报告(重新生成即覆盖同一行，不保留历史版本)。
    share_token 为空表示未分享/已撤销分享；非空表示分享中，免登录访问 GET
    /public/ai-reports/{share_token} 即可拿到已脱敏的 HTML 文件。
    """

    __tablename__ = "ai_reports"

    execution_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("test_executions.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
        comment="对应的执行记录 ID",
    )

    status: Mapped[str] = mapped_column(
        String(20),
        default="pending",
        nullable=False,
        comment="生成状态: pending/generating/completed/failed",
    )

    file_path: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
        comment="生成成功后的 HTML 文件路径",
    )

    error_message: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="生成失败时的错误信息",
    )

    share_token: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        unique=True,
        index=True,
        comment="免登录分享 token，为空表示未分享/已撤销",
    )

    started_at: Mapped[datetime | None] = mapped_column(nullable=True, comment="开始生成时间")
    finished_at: Mapped[datetime | None] = mapped_column(nullable=True, comment="生成结束时间(成功或失败)")
