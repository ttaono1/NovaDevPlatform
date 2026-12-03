"""
外部 OpenAPI / Mock 平台接口同步与版本演进模型

4 张核心表：
- ApiSyncSource: 同步源配置（URL/订阅服务/落点测试项目/定时策略）
- ApiSyncVersion: 规范快照版本表（v1/v2/v3...，按 SHA256 内容去重、原始 YAML gzip 压缩归档）
- ApiAssetSyncBinding: 资产与外部源的绑定 + Base 快照（三方合并的基准）+ Safety Tier 安全分级
- ApiAssetRevision: 单接口资产演进修订记录（r1/r2/r3...，支持追溯与一键回滚）
"""

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel, SoftDeleteMixin, UserTrackingMixin


class ApiSyncSource(BaseModel, SoftDeleteMixin, UserTrackingMixin):
    """外部 OpenAPI / Mock 接口同步源"""

    __tablename__ = "api_sync_sources"

    name: Mapped[str] = mapped_column(String(150), nullable=False, comment="同步源名称")
    source_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="openapi_url", server_default="openapi_url",
        comment="来源类型: openapi_url / mock_platform / local_yaml",
    )
    spec_url: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True, comment="OpenAPI YAML/JSON 在线地址,如 http://172.16.14.201:3000/openapi.yaml"
    )
    meta_url: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True, comment="可选轻量元信息地址,如 /openapi.meta.json"
    )
    target_space: Mapped[str] = mapped_column(
        String(20), nullable=False, default="test", server_default="test",
        comment="落点空间: 默认 test（独立测试项目零污染承载）",
    )
    target_project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
        comment="目标项目ID（test空间按项目隔离承载）",
    )
    subscribed_services: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list,
        comment="已订阅导入的服务名列表，空表示尚未选择或全量",
    )
    subscribed_sides: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list,
        comment="已订阅端类型列表（客户端/管理端/内部接口），空表示不限",
    )
    default_generate_options: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict,
        comment="默认生成选项（如是否派生Mock异常用例、是否自动生成断言等）",
    )
    sync_cron: Mapped[Optional[str]] = mapped_column(
        String(64), nullable=True, comment="定时巡检 Cron 表达式（为空表示仅手动触发）"
    )
    auto_notify: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="检测到变更时是否自动发通知",
    )
    current_version_seq: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0",
        comment="当前最新规范版本号序号（1 起，展示为 v1/v2/...）",
    )
    last_spec_hash: Mapped[Optional[str]] = mapped_column(
        String(64), nullable=True, comment="最近一次拉取的规范 SHA256"
    )
    last_synced_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="最近一次检查/同步时间"
    )


class ApiSyncVersion(BaseModel, UserTrackingMixin):
    """规范快照版本（v1 / v2 / v3...）"""

    __tablename__ = "api_sync_versions"
    __table_args__ = (
        UniqueConstraint("source_id", "version_seq", name="uq_api_sync_versions_source_seq"),
        Index("ix_api_sync_versions_source_created", "source_id", "created_at"),
    )

    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("api_sync_sources.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="所属同步源ID",
    )
    version_seq: Mapped[int] = mapped_column(Integer, nullable=False, comment="同源单调递增版本号(1,2,3...)")
    version_label: Mapped[Optional[str]] = mapped_column(
        String(120), nullable=True, comment="人工迭代标签(如 v1-初始基线 / v2-12月迭代)"
    )
    spec_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True, comment="完整规范内容 SHA256")
    git_commit: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, comment="可选开发提交号")
    raw_file_path: Mapped[Optional[str]] = mapped_column(
        String(500), nullable=True, comment="gzip 压缩后的原始 YAML 相对存储路径"
    )
    endpoint_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="该版本总接口数")
    service_summary: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict,
        comment="按服务维度的统计与哈希: {service_name: {count, hash, changed}}",
    )
    global_mock_cases: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list,
        comment="该版本通用 Mock 异常场景清单（401/403/601/602/500/slow 等）",
    )
    diff_from_prev_summary: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict,
        comment="相对上一版本的差异统计: {added, modified, deprecated, breaking, unchanged}",
    )
    diff_payload: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list,
        comment="相对本地资产的三方差异详情（按接口展开，供前端秒开确认）",
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending_review", server_default="pending_review",
        comment="状态: pending_review / partially_applied / applied / ignored",
    )
    applied_by_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    applied_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class ApiAssetSyncBinding(BaseModel):
    """接口资产与外部同步源的绑定关系及三方合并 Base 快照"""

    __tablename__ = "api_asset_sync_bindings"
    __table_args__ = (
        UniqueConstraint("asset_id", name="uq_api_asset_sync_bindings_asset"),
        Index("ix_api_asset_sync_bindings_source_op", "source_id", "operation_key", "case_variant"),
    )

    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("api_assets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="关联的接口资产ID",
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("api_sync_sources.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="所属同步源ID",
    )
    operation_key: Mapped[str] = mapped_column(
        String(400), nullable=False,
        comment="稳定唯一匹配键: '{METHOD} {normalized_path}'（如 'POST /api/v1/account/login/password'）",
    )
    operation_id: Mapped[Optional[str]] = mapped_column(
        String(255), nullable=True, comment="OpenAPI operationId（辅助参考）"
    )
    case_variant: Mapped[str] = mapped_column(
        String(80), nullable=False, default="positive_200", server_default="positive_200",
        comment="用例变体键: positive_200 / mock_401 / mock_biz:XXX 等",
    )
    service_name: Mapped[str] = mapped_column(String(120), nullable=False, default="", comment="所属服务名")
    side: Mapped[str] = mapped_column(String(40), nullable=False, default="", comment="端类型: 客户端/管理端/内部接口")
    domain: Mapped[str] = mapped_column(String(150), nullable=False, default="", comment="业务域名称")
    auth_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="required", comment="鉴权模式")
    sign_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="none", comment="签名模式")
    safety_tier: Mapped[str] = mapped_column(
        String(32), nullable=False, default="isolated_only", server_default="isolated_only",
        comment="跨环境安全分级: read_only / self_clean / isolated_only",
    )
    synced_version_seq: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1",
        comment="当前资产已同步到的规范版本号",
    )
    base_schema_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict,
        comment="上次同步时 OpenAPI 规范化 Schema 快照（用于三方 Diff 检测类型/必填变更）",
    )
    base_sample_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict,
        comment="上次同步时 OpenAPI 默认示例入参快照（用于识别测试人员是否改成了真实数据）",
    )
    mock_cases: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list,
        comment="接口专属 x-mock-cases 异常清单（用于调试切换与 Mock 异常矩阵）",
    )
    is_deprecated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment="是否已从远端规范下线/废弃",
    )
    last_synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class ApiAssetRevision(BaseModel):
    """单接口资产演进修订记录（支持追溯与一键回滚）"""

    __tablename__ = "api_asset_revisions"
    __table_args__ = (
        Index("ix_api_asset_revisions_asset_rev", "asset_id", "revision_no"),
    )

    asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("api_assets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="所属接口资产ID",
    )
    sync_version_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("api_sync_versions.id", ondelete="SET NULL"),
        nullable=True,
        comment="关联的规范版本ID（手工编辑/回滚时可为空）",
    )
    sync_version_seq: Mapped[Optional[int]] = mapped_column(
        Integer, nullable=True, comment="冗余版本号序号，方便列表直接展示 v1/v2"
    )
    revision_no: Mapped[int] = mapped_column(Integer, nullable=False, comment="单接口内自增修订号(1,2,3...)")
    change_type: Mapped[str] = mapped_column(
        String(32), nullable=False,
        comment="变更类型: imported / sync_merged / sync_overwritten / manual_edited / rollback / deprecated",
    )
    change_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="人类可读变更摘要")
    field_diffs: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, comment="本次修订的字段级差异列表"
    )
    config_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, comment="该修订版本的完整 ApiAsset.config 快照（用于一键回滚）"
    )
    operator_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
