"""
API 资产模型

提供接口资产管理与模块树结构
"""

import uuid
from datetime import datetime
from decimal import Decimal
from sqlalchemy import Enum as SQLEnum, ForeignKey, Index, Numeric, String, Text, DateTime, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from typing import TYPE_CHECKING, Optional, Any
import enum

from app.models.base import BaseModel, SoftDeleteMixin, UserTrackingMixin

if TYPE_CHECKING:
    from app.models.project import Project


class ProtocolType(str, enum.Enum):
    """协议类型"""
    HTTP = "http"
    MQTT = "mqtt"
    WEBSOCKET = "websocket"


class ApiModule(BaseModel, SoftDeleteMixin):
    """
    接口模块树
    
    用于管理接口资产的无限层级目录
    """
    __tablename__ = "api_modules"
    
    name: Mapped[str] = mapped_column(String(100), nullable=False, comment="模块名称")
    parent_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), 
        ForeignKey("api_modules.id", ondelete="CASCADE"), 
        nullable=True, 
        comment="父节点ID"
    )
    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
        comment="所属项目ID，为空则为全局模块"
    )
    sort_order: Mapped[int] = mapped_column(default=0, comment="排序序号")
    category: Mapped[str] = mapped_column(String(20), default="api", server_default="api", comment="模块类别: api/ui")
    
    # 关联关系
    children: Mapped[list["ApiModule"]] = relationship(
        "ApiModule", 
        back_populates="parent",
        cascade="all, delete-orphan",
    )
    parent: Mapped["ApiModule"] = relationship("ApiModule", back_populates="children", remote_side="ApiModule.id")


class ApiService(BaseModel, SoftDeleteMixin):
    """
    接口服务树

    用于管理接口资产的无限层级服务目录(全局共享,不按项目隔离)
    """
    __tablename__ = "api_services"

    name: Mapped[str] = mapped_column(String(100), nullable=False, comment="服务名称")
    parent_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("api_services.id", ondelete="CASCADE"),
        nullable=True,
        comment="父服务ID"
    )
    sort_order: Mapped[int] = mapped_column(default=0, comment="排序序号")

    children: Mapped[list["ApiService"]] = relationship(
        "ApiService",
        back_populates="parent",
        cascade="all, delete-orphan",
    )
    parent: Mapped["ApiService"] = relationship("ApiService", back_populates="children", remote_side="ApiService.id")


class ApiPersonalFolder(BaseModel, SoftDeleteMixin):
    """
    个人文件夹(开发空间专属)

    每个开发拥有私有的多层级文件夹树,类 Postman;他人只读可见、可复制。
    """
    __tablename__ = "api_personal_folders"
    __table_args__ = (
        # 每个用户最多一个默认文件夹(并发惰性创建时靠它兜底去重)
        Index(
            "uq_api_personal_folders_default_owner",
            "owner_id",
            unique=True,
            postgresql_where=text("is_default"),
        ),
    )

    name: Mapped[str] = mapped_column(String(100), nullable=False, comment="文件夹名称")
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="归属人ID",
    )
    parent_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("api_personal_folders.id", ondelete="CASCADE"),
        nullable=True,
        comment="父文件夹ID",
    )
    sort_order: Mapped[int] = mapped_column(default=0, comment="排序序号")
    is_default: Mapped[bool] = mapped_column(default=False, server_default="false", comment="是否默认文件夹")

    children: Mapped[list["ApiPersonalFolder"]] = relationship(
        "ApiPersonalFolder",
        back_populates="parent",
        cascade="all, delete-orphan",
    )
    parent: Mapped["ApiPersonalFolder"] = relationship(
        "ApiPersonalFolder", back_populates="children", remote_side="ApiPersonalFolder.id"
    )


class ApiAsset(BaseModel, SoftDeleteMixin, UserTrackingMixin):
    """
    接口资产
    
    存储可复用的接口定义，如HTTP请求、MQTT主题等
    """
    __tablename__ = "api_assets"
    
    name: Mapped[str] = mapped_column(String(200), nullable=False, comment="接口名称")
    case_name: Mapped[Optional[str]] = mapped_column(
        String(255), nullable=True,
        comment="用例名称,区分同一个接口下多条采纳的用例(正向/反向/边界/异常等),接口名称本身不受影响",
    )
    case_type: Mapped[Optional[str]] = mapped_column(
        String(20), nullable=True,
        comment="用例类型: positive/negative/boundary/exception,采纳AI生成用例时带过来,手工创建的接口没有这个值",
    )
    version: Mapped[Optional[str]] = mapped_column(
        String(100), nullable=True, comment="接口版本号(文本,便于认知是哪个版本修改的接口)"
    )
    protocol_type: Mapped[ProtocolType] = mapped_column(
        SQLEnum(ProtocolType, name="protocol_type_kw"), 
        nullable=False, 
        comment="协议类型: http/mqtt/websocket"
    )
    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
        comment="所属项目ID，为空则为全局资产"
    )
    module_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("api_modules.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="所属模块ID"
    )
    service_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("api_services.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="所属服务ID"
    )
    config: Mapped[dict[str, Any]] = mapped_column(
        JSONB, 
        nullable=False, 
        default={},
        comment="完整的请求配置 (URL/method/headers/body 等)"
    )
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="描述说明")
    remark: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="备注说明(依赖关系、调试注意事项等)")
    tags: Mapped[Optional[list[str]]] = mapped_column(JSONB, nullable=True, default=[], comment="标签数组")
    operation_key: Mapped[Optional[str]] = mapped_column(
        String(300),
        nullable=True,
        index=True,
        comment="原始标准接口指纹(如 POST /api/v1/orders/{orderId})，不随 config.url 替换实际值改变",
    )
    requirement_refs: Mapped[Optional[list[dict[str, Any]]]] = mapped_column(
        JSONB,
        nullable=True,
        default=list,
        server_default="[]",
        comment="关联需求数组 [{id, title, change_type, source, archived}]",
    )
    project_ids: Mapped[Optional[list[str]]] = mapped_column(
        JSONB,
        nullable=True,
        default=list,
        server_default="[]",
        comment="关联的多个项目ID列表(允许同一接口在不同项目视图下展示同一份数据)",
    )
    source_generation_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("api_generated_cases.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="AI生成采纳溯源:回指生成记录(api_generated_cases)",
    )
    debug_status: Mapped[Optional[str]] = mapped_column(
        String(20), nullable=True, comment="调试状态: success/failed"
    )
    last_debug_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="最近一次调试时间"
    )
    debug_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="调试失败原因")
    sort_key: Mapped[Optional[Decimal]] = mapped_column(
        Numeric(20, 10), nullable=True, comment="排序键(分数索引,空值排最后)"
    )
    folder_sort_key: Mapped[Optional[Decimal]] = mapped_column(
        Numeric(20, 10), nullable=True, comment="文件夹内排序键(仅开发空间,分数索引,空值排最后)"
    )
    space: Mapped[str] = mapped_column(
        String(20), default="baseline", server_default="baseline",
        comment="空间: baseline/dev/test",
    )
    folder_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("api_personal_folders.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="所属个人文件夹ID(仅开发空间)",
    )
    owner_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="归属人ID(仅开发空间,=创建/复制者或所在文件夹 owner)",
    )
    source_asset_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("api_assets.id", ondelete="SET NULL"),
        nullable=True,
        comment="来源资产ID(从哪条资产复制/拉取而来,用于合入溯源)",
    )


class ApiAssetDebugResult(BaseModel):
    """
    接口资产调试结果历史

    每次在编辑抽屉里执行调试后,前端通过 POST /api-assets/assets/{id}/debug-result
    在回写摘要(debug_status/debug_error/last_debug_at)的同时,把完整结果快照
    (HTTP 响应/断言/提取变量/脚本日志/MQTT 收发消息)追加一条到本表,供「历史结果」回看。
    仅追加、不覆盖;删除资产时由外键 CASCADE 一并清掉。
    """
    __tablename__ = "api_asset_debug_results"

    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("api_assets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="所属接口资产ID",
    )
    status: Mapped[Optional[str]] = mapped_column(String(20), nullable=True, comment="调试状态: success/failed")
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="调试失败原因")
    result: Mapped[Optional[dict[str, Any]]] = mapped_column(
        JSONB, nullable=True, comment="完整调试结果快照(前端 debugResponse 8 字段)"
    )

