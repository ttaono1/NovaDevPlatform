"""
证书模型

实现 MQTT 证书的加密存储与管理
"""

import uuid
from enum import Enum

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel, SoftDeleteMixin


class CertificateType(str, Enum):
    """
    证书类型枚举
    
    Attributes:
        CA: CA 根证书
        CLIENT_CERT: 客户端证书
        CLIENT_KEY: 客户端私钥
        SERVER_CERT: 服务器证书
    """
    CA = "ca"
    CLIENT_CERT = "client_cert"
    CLIENT_KEY = "client_key"
    SERVER_CERT = "server_cert"


class Certificate(BaseModel, SoftDeleteMixin):
    """
    证书模型
    
    统一管理 MQTT 连接所需的证书（CA/Cert/Key），支持加密存储。
    
    **安全说明**：
    - `encrypted_content` 字段使用 Fernet 对称加密存储证书内容
    - 加密密钥通过配置项 `CERTIFICATE_ENCRYPTION_KEY` 指定
    - 解密操作仅在需要使用证书时进行
    
    Attributes:
        id: UUID 主键
        name: 证书名称
        cert_type: 证书类型（CA/CLIENT_CERT/CLIENT_KEY）
        encrypted_content: 加密后的证书内容
        fingerprint: 证书指纹（用于快速比对）
        expires_at: 证书过期时间
        project_id: 所属项目 ID
    
    Relationships:
        project: 所属项目
    """
    
    __tablename__ = "certificates"
    
    # ============== 证书信息 ==============
    name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        comment="证书名称",
    )
    
    cert_type: Mapped[CertificateType] = mapped_column(
        String(20),
        nullable=False,
        comment="证书类型（ca/client_cert/client_key）",
    )
    
    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="证书描述",
    )
    
    # ============== 加密存储 ==============
    encrypted_content: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        comment="加密后的证书内容（使用 Fernet 对称加密）",
    )
    
    # ============== 证书元信息 ==============
    fingerprint: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        index=True,
        comment="证书指纹（SHA256），用于快速比对",
    )
    
    expires_at: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
        comment="证书过期时间（ISO 8601 格式）",
    )
    
    # ============== 关联关系 ==============
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
        comment="所属项目 ID",
    )
    
    project: Mapped["Project"] = relationship(
        "Project",
        back_populates="certificates",
    )
    
    def __repr__(self) -> str:
        return f"<Certificate(id={self.id}, name={self.name}, type={self.cert_type})>"


# 避免循环导入
from app.models.project import Project
