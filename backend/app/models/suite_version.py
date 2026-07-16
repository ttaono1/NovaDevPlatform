"""
执行套件-版本关联模型
"""

import uuid
from sqlalchemy import ForeignKey
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel

class SuiteVersion(BaseModel):
    """
    执行套件-版本关联表
    """
    __tablename__ = "suite_versions"

    suite_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("execution_suites.id", ondelete="CASCADE"),
        nullable=False,
        primary_key=True,
    )

    version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("versions.id", ondelete="CASCADE"),
        nullable=False,
        primary_key=True,
    )

    def __repr__(self) -> str:
        return f"<SuiteVersion(suite_id={self.suite_id}, version_id={self.version_id})>"
