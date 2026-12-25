"""
统一配置中心核心模型（L0-B）：
- ConfigKVSetting：分级动态 KV 参数（支持 platform -> tenant -> project 三级继承 + 敏感加密）
- ConfigDictionary：全平台通用基础数据字典（环境类型、终端平台、通用标签、产品线等）
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import Boolean, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel


class ConfigKVSetting(BaseModel):
    """三级继承动态系统参数（platform -> tenant -> project）"""

    __tablename__ = "config_kv_settings"
    __table_args__ = (UniqueConstraint("scope_type", "scope_id", "key", name="uq_config_kv_scope_key"),)

    scope_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="tenant", comment="作用域: platform | tenant | project"
    )
    scope_id: Mapped[str] = mapped_column(
        String(64), nullable=False, default="", comment="platform 为空字符串；tenant/project 为对应 UUID 字符串"
    )
    key: Mapped[str] = mapped_column(String(128), nullable=False, index=True, comment="点分配置键")
    value_json: Mapped[Any | None] = mapped_column(JSONB, nullable=True, comment="非敏感配置值（JSON）")
    is_secret: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, comment="是否敏感加密参数")
    encrypted_value: Mapped[str | None] = mapped_column(Text, nullable=True, comment="加密密文")
    description: Mapped[str | None] = mapped_column(String(500), nullable=True, comment="参数说明")
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, comment="最近更新人")


class ConfigDictionary(BaseModel):
    """全平台通用基础数据字典（按租户隔离）"""

    __tablename__ = "config_dictionaries"
    __table_args__ = (
        UniqueConstraint("tenant_id", "dict_type", "code", name="uq_config_dict_tenant_type_code"),
    )

    dict_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True, comment="字典分组")
    code: Mapped[str] = mapped_column(String(64), nullable=False, comment="字典编码")
    label: Mapped[str] = mapped_column(String(128), nullable=False, comment="展示名称")
    color: Mapped[str | None] = mapped_column(String(32), nullable=True, comment="展示颜色")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="排序值")
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="是否启用")
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, comment="是否内置项")
    extra_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True, comment="扩展配置")


__all__ = ["ConfigKVSetting", "ConfigDictionary"]
