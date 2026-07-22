"""
证书 Schema
"""

from uuid import UUID

from pydantic import Field

from app.models.certificate import CertificateType
from app.schemas.base import BaseSchema, IDMixin, TimestampMixin


class CertificateBase(BaseSchema):
    """证书基础字段"""
    name: str = Field(..., min_length=1, max_length=100, description="证书名称")
    cert_type: CertificateType = Field(..., description="证书类型")
    description: str | None = Field(None, description="证书描述")


class CertificateCreate(CertificateBase):
    """
    创建证书
    
    注意：content 是原始证书内容（PEM 格式），
    系统会在存储前自动加密
    """
    content: str = Field(..., min_length=10, description="证书内容（PEM 格式）")
    project_id: UUID | None = Field(None, description="所属项目 ID")


class CertificateUpdate(BaseSchema):
    """更新证书"""
    name: str | None = Field(None, min_length=1, max_length=100)
    description: str | None = None
    content: str | None = Field(None, min_length=10, description="新的证书内容")


class CertificateRead(CertificateBase, IDMixin, TimestampMixin):
    """
    证书读取
    
    注意：出于安全考虑，不返回 encrypted_content
    """
    project_id: UUID | None = None
    fingerprint: str | None = None
    expires_at: str | None = None
