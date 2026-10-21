"""
接口文档管理模型

独立于 RequirementDocument(需求文档管理),专门存放 OpenAPI spec / 接口 Markdown 文档,
供"AI用例生成"页面选用。与 RequirementDocument 是两张完全独立的表,不共享数据。
"""

import enum
import uuid
from typing import Optional

from sqlalchemy import Enum as SQLEnum, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel, SoftDeleteMixin, UserTrackingMixin


class ApiDocumentFileType(str, enum.Enum):
    """接口文档文件类型"""
    OPENAPI_YAML = "openapi_yaml"
    OPENAPI_JSON = "openapi_json"
    MARKDOWN = "markdown"
    WORD = "word"
    PDF = "pdf"


class ApiDocumentSourceType(str, enum.Enum):
    """接口文档来源渠道(区分于 RequirementDocument.source 的"库/AI生成"语义,这里指导入渠道)"""
    LOCAL_UPLOAD = "local_upload"
    APIFOX = "apifox"
    FEISHU_URL = "feishu_url"
    URL_IMPORT = "url_import"


class ApiDocumentStatus(str, enum.Enum):
    """接口文档解析状态"""
    PENDING = "pending"
    PARSING = "parsing"
    PARSED = "parsed"
    FAILED = "failed"


class ApiDocumentCategory(str, enum.Enum):
    """
    文档类别: 决定"解析"按钮走哪条路

    - API_DOCUMENT: 接口文档(默认),走本文件里 parse_document 的规则解析,得到接口列表
    - COMMON_RULE: 规则文档(项目级公共规范,如错误码/响应壳/签名规则/公共请求头),
      不支持在这里解析,应引导用户去"接口测试配置"页的"项目生成配置"Tab做AI提取
    """
    API_DOCUMENT = "api_document"
    COMMON_RULE = "common_rule"


class ApiDocument(BaseModel, SoftDeleteMixin, UserTrackingMixin):
    """
    接口文档管理

    project_id 非强制关联(可为空):上传/导入时可以不选项目,
    后续可通过编辑接口补选或更改归属,默认不预填任何项目。
    """
    __tablename__ = "api_documents"

    name: Mapped[str] = mapped_column(String(200), nullable=False, comment="文档名称")
    filename: Mapped[Optional[str]] = mapped_column(String(500), nullable=True, comment="原始文件名")
    file_path: Mapped[Optional[str]] = mapped_column(String(500), nullable=True, comment="本地存储路径")
    file_size: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, comment="文件大小(字节)")
    file_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, comment="文件SHA256哈希,用于去重")
    file_type: Mapped[ApiDocumentFileType] = mapped_column(
        SQLEnum(ApiDocumentFileType, name="api_document_file_type_kw"),
        nullable=False,
        comment="文件类型: openapi_yaml/openapi_json/markdown/word/pdf",
    )
    source_type: Mapped[ApiDocumentSourceType] = mapped_column(
        SQLEnum(ApiDocumentSourceType, name="api_document_source_type_kw"),
        nullable=False,
        default=ApiDocumentSourceType.LOCAL_UPLOAD,
        comment="来源渠道: local_upload/apifox/feishu_url/url_import",
    )
    source_url: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True, comment="在线导入时的原始地址,用于溯源和后续同步刷新"
    )
    doc_category: Mapped[ApiDocumentCategory] = mapped_column(
        SQLEnum(ApiDocumentCategory, name="api_document_category_kw"),
        nullable=False,
        default=ApiDocumentCategory.API_DOCUMENT,
        comment="文档类别: api_document(接口文档,走接口解析)/common_rule(规则文档,走接口测试配置里的AI提取)",
    )
    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="所属项目ID,非强制关联,可为空",
    )
    status: Mapped[ApiDocumentStatus] = mapped_column(
        SQLEnum(ApiDocumentStatus, name="api_document_status_kw"),
        nullable=False,
        default=ApiDocumentStatus.PENDING,
        comment="处理状态: pending/parsing/parsed/failed",
    )
    error_message: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True, comment="解析失败原因,status=failed时有值,落库而不是只在响应体里传一次"
    )
    parsed_interface_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, comment="解析出的接口数量,导入时即解析一次"
    )
    parsed_interfaces: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list,
        comment="解析出的接口列表缓存({name,method,path,module}),对齐api-test'本地specs直接读缓存,不重复解析'的模式;"
        "结构化来源(如阶段五的Apifox在线拉取,API本身返回结构化数据不需要解析)可以直接写这个字段,不必伪造文件走解析流程",
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, comment="版本号")
