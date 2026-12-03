"""
环境变量模型
"""

import uuid
from typing import TYPE_CHECKING, List

from sqlalchemy import ForeignKey, String, Text, Boolean, Integer, UniqueConstraint, Index, text
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel, SoftDeleteMixin

if TYPE_CHECKING:
    from app.models.project import Project


class Environment(BaseModel, SoftDeleteMixin):
    """
    环境配置模型 (如 DEV, TEST, STAGING)
    """
    __tablename__ = "environments"
    __table_args__ = (
        # 三空间全局环境唯一性:baseline/test 每个空间 1 个(owner_id 为空),
        # dev 空间每人 1 个(按 owner_id)。并发惰性创建时靠它兜底去重。
        Index(
            "uq_environments_global_shared_space",
            "space",
            unique=True,
            postgresql_where=text("is_global AND owner_id IS NULL AND NOT is_deleted"),
        ),
        Index(
            "uq_environments_global_dev_owner",
            "owner_id",
            unique=True,
            postgresql_where=text("is_global AND space = 'dev' AND NOT is_deleted"),
        ),
    )

    name: Mapped[str] = mapped_column(String(100), nullable=False, comment="环境名称")
    description: Mapped[str | None] = mapped_column(Text, nullable=True, comment="环境描述")
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, comment="是否为当前激活环境")
    is_global: Mapped[bool] = mapped_column(
        Boolean, default=False,
        comment="是否为全局环境(按 (space, owner_id) 各一个: baseline/test 各 1 个, dev 每人 1 个)",
    )
    space: Mapped[str] = mapped_column(
        String(20), default="baseline", server_default="baseline", nullable=False,
        comment="空间: baseline/dev/test",
    )
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="归属人ID(dev 空间=个人环境归属人;baseline/test 为空)",
    )
    
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=True,
        comment="所属项目 ID (为空则为全局环境)"
    )
    auth_config: Mapped[dict | None] = mapped_column(
        JSONB, nullable=True,
        comment="认证配置(登录请求+token提取规则),用于调试/执行前一键生成token并回写到本环境变量"
    )
    env_tier: Mapped[str] = mapped_column(
        String(20), default="shared_test", server_default="shared_test", nullable=False,
        comment="环境等级: mock/isolated/shared_test/staging/prod（用于Mock异常矩阵与跨环境安全护栏）",
    )

    # 关联关系
    project: Mapped["Project"] = relationship("Project", backref="environments")
    variables: Mapped[List["EnvironmentVariable"]] = relationship(
        "EnvironmentVariable",
        back_populates="environment",
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="EnvironmentVariable.sort_order"
    )
    certificates: Mapped[List["EnvironmentCertificate"]] = relationship(
        "EnvironmentCertificate",
        back_populates="environment",
        cascade="all, delete-orphan",
        lazy="selectin"
    )

    def __repr__(self) -> str:
        return f"<Environment(id={self.id}, name={self.name})>"


class EnvironmentVariable(BaseModel):
    """
    环境变量项
    """
    __tablename__ = "environment_variables"
    __table_args__ = (
        UniqueConstraint("environment_id", "key", name="uq_environment_variables_env_key"),
    )

    environment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("environments.id", ondelete="CASCADE"),
        nullable=False,
        comment="所属环境 ID"
    )
    key: Mapped[str] = mapped_column(String(255), nullable=False, index=True, comment="变量键")
    value: Mapped[str] = mapped_column(Text, nullable=False, comment="变量值")
    description: Mapped[str | None] = mapped_column(Text, nullable=True, comment="变量描述")
    sort_order: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="变量在环境内的展示顺序(0 起,按前端列表下标,空值排最后)")
    is_encrypted: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False,
        comment="是否加密(接口层脱敏打码:库内明文,对非本空间授权者读接口返回 ****)",
    )

    # 关联关系
    environment: Mapped["Environment"] = relationship("Environment", back_populates="variables")

    def __repr__(self) -> str:
        return f"<EnvironmentVariable(key={self.key})>"


class EnvironmentCertificate(BaseModel, SoftDeleteMixin):
    """
    环境证书变量：一个环境下可以配置多个命名的证书变量（variable_key），
    每个证书变量下可以挂多个证书文件，其中一个标记为默认。
    目前给「专项测试」的 E2EE 功能用——证书里存的是服务端公钥证书（X.509），
    是公开信息，不是私钥/密钥material，明文存储没有敏感性问题。
    """
    __tablename__ = "environment_certificates"

    environment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("environments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="所属环境 ID"
    )
    variable_key: Mapped[str] = mapped_column(
        String(255), nullable=False, index=True,
        comment="证书变量名，用户自定义，如 e2ee_cert_primary"
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False, comment="证书文件名")
    content: Mapped[str] = mapped_column(Text, nullable=False, comment="PEM 证书内容，明文存储")
    is_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False,
        comment="在同一 (environment_id, variable_key) 分组内是否为默认证书"
    )

    # 关联关系
    environment: Mapped["Environment"] = relationship("Environment", back_populates="certificates")

    def __repr__(self) -> str:
        return f"<EnvironmentCertificate(variable_key={self.variable_key}, filename={self.filename})>"
