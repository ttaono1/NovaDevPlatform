from sqlalchemy import Column, String, Text, Boolean, DateTime
from datetime import datetime
import uuid
from sqlalchemy.dialects.postgresql import JSONB, UUID
from app.core.database import Base

class PromptTemplate(Base):
    __tablename__ = "prompt_templates"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(
        UUID(as_uuid=True),
        nullable=True,
        index=True,
        comment="所属租户 ID（系统内置全局模板可为 NULL，自定义模板归属创建租户）",
    )
    name = Column(String(100), nullable=False)
    description = Column(String(255), nullable=True)
    content = Column(Text, nullable=False)
    type = Column(String(50), default="custom", comment="generate/review")
    category = Column(
        String(50), nullable=True,
        comment="提示词分类,用于管理页面按分类浏览/筛选,不影响运行时按type查询的逻辑: "
                "self_healing/report/doc_parse/case_generation/scenario_generation/other",
    )
    is_system = Column(Boolean, default=False)
    is_default = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    is_deleted = Column(Boolean, default=False)
    variables = Column(
        JSONB,
        default=dict,
        comment="占位符变量定义,来源分三类:系统内置(如ts/uniq6/auth_token)/场景内提取变量/项目环境变量",
    )
