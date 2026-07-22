"""
项目生成配置 - 解析规则库

"项目生成配置"(见 app/models/project_generation_config.py)每次 AI 解析或
保存确认时,会把表单里的四类内容(错误码表/公共请求头/响应壳结构/签名规则)
拆成独立的"规则"行存在这里,全局去重(同类型同内容只保留一条),project_id
是可编辑的归属标记(不是分区键),供"接口测试配置"页右侧规则列表管理。
"""

import uuid
from typing import Optional

from sqlalchemy import Boolean, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel


class GenerationConfigRule(BaseModel):
    """项目生成配置解析规则(全局去重,project_id 为可编辑归属标记)"""

    __tablename__ = "project_generation_config_rules"

    # 真实bug复盘:全局去重靠 flatten_and_upsert_rules 里的
    # `ON CONFLICT (rule_type, content_hash) DO NOTHING`，这要求数据库上
    # 真的存在覆盖这两列的唯一约束/索引，否则 Postgres 直接报
    # "there is no unique or exclusion constraint matching the ON CONFLICT
    # specification"。这个唯一索引以前只在 v9 迁移里用裸 SQL 建过
    # （CREATE UNIQUE INDEX ux_generation_config_rules_dedupe），从来没有
    # 同步声明回模型——凡是数据库结构不是完全跟着这个模型生成出来的环境
    # （比如直接用 create_all，或者以后重新生成迁移文件）都会漏掉它。
    __table_args__ = (
        UniqueConstraint("rule_type", "content_hash", name="ux_generation_config_rules_dedupe"),
    )

    rule_type: Mapped[str] = mapped_column(
        String(30), nullable=False, index=True,
        comment="规则类型: error_code / header / response_envelope / signature_rule",
    )
    content: Mapped[dict] = mapped_column(JSONB, nullable=False, comment="规则内容,结构随 rule_type 而定")
    content_hash: Mapped[str] = mapped_column(
        String(64), nullable=False, comment="rule_type+content 的 sha256,用于全局去重"
    )
    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        index=True,
        comment="当前认领给哪个项目,松散关联不设外键约束,可编辑/可为空(未分配)",
    )
    is_public: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="是否公共规则(对所有项目都生效)。true 时 project_id 应为空,"
        "与 project_id 为空但 is_public=false(未分配,还没人认领)是两种不同状态",
    )
