"""
AI 统一网关、个人档案、多桶配额与计费模型（对应迁移 v68）

全部继承 BaseModel（UUID 主键 + tenant_id 多租户隔离 + created_at/updated_at）。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel


class AIGatewayProvider(BaseModel):
    """
    网关上游模型供应商池
    支持 anthropic / openai_compat / gemini / ccr_proxy / mock
    """

    __tablename__ = "ai_gateway_providers"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_ai_gw_providers_tenant_name"),
    )

    name: Mapped[str] = mapped_column(String(100), nullable=False, comment="Provider 名称")
    provider_type: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        comment="类型: anthropic | openai_compat | gemini | ccr_proxy | mock",
    )
    base_url: Mapped[str | None] = mapped_column(String(500), nullable=True, comment="上游 API 根地址")
    api_key_enc: Mapped[str] = mapped_column(Text, nullable=False, default="", comment="AES-256-GCM 加密主 Key")
    api_key_masked: Mapped[str] = mapped_column(String(32), nullable=False, default="****", comment="脱敏掩码显示")
    extra_keys_enc: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, comment="备用轮询加密 Key 列表"
    )
    default_model: Mapped[str | None] = mapped_column(String(120), nullable=True, comment="默认上游模型名")
    weight: Mapped[int] = mapped_column(Integer, nullable=False, default=100, comment="负载均衡权重")
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100, comment="路由优先级(越大越优先)")
    max_concurrency: Mapped[int] = mapped_column(Integer, nullable=False, default=50, comment="最大并发数")
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=180, comment="请求超时时间(秒)")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="是否启用")
    health_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="healthy", comment="健康状态: healthy | degraded | circuit_open"
    )
    extra_config: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, comment="扩展配置(自定义 headers、anthropic_version 等)"
    )
    legacy_model_config_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True, index=True, comment="关联迁入的旧 ai_model_configs.id（幂等迁移追踪）"
    )


class AIGatewayModelRoute(BaseModel):
    """
    网关逻辑模型路由表（别名 -> 多 Provider 权重目标 + 故障降级链）
    """

    __tablename__ = "ai_gateway_model_routes"
    __table_args__ = (
        UniqueConstraint("tenant_id", "alias", name="uq_ai_gw_routes_tenant_alias"),
    )

    alias: Mapped[str] = mapped_column(
        String(120), nullable=False, comment="对外暴露模型别名（如 claude-sonnet-4-5 / novadev-fast / default）"
    )
    description: Mapped[str | None] = mapped_column(String(300), nullable=True, comment="路由说明")
    bucket: Mapped[str] = mapped_column(
        String(32), nullable=False, default="claude", comment="配额分桶: claude | thirdparty | embedding"
    )
    targets: Mapped[list] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        comment="主目标列表 [{provider_id, upstream_model, weight}]",
    )
    fallback_targets: Mapped[list] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        comment="主目标全部熔断/失败时的顺位降级列表 [{provider_id, upstream_model}]",
    )
    is_default_chat: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, comment="是否默认对话路由")
    is_default_fast: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, comment="是否默认快速子Agent路由")
    is_default_embedding: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, comment="是否默认向量化路由")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="是否启用")


class AIGatewaySourceRule(BaseModel):
    """
    按调用来源与用户/角色组定向分流规则
    """

    __tablename__ = "ai_gateway_source_rules"
    __table_args__ = (
        Index("ix_ai_gw_source_rules_tenant_prio", "tenant_id", "priority"),
    )

    name: Mapped[str] = mapped_column(String(100), nullable=False, comment="规则名称")
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100, comment="匹配优先级(越大越先匹配)")
    source_pattern: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="*",
        comment="来源匹配(支持通配符，如 assistant_sub / claude_* / batch / legacy_*)",
    )
    target_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True, comment="限定特定用户 ID（空表示不限）"
    )
    target_group_code: Mapped[str | None] = mapped_column(
        String(64), nullable=True, comment="限定用户组编码（空表示不限）"
    )
    requested_model_pattern: Mapped[str] = mapped_column(
        String(120), nullable=False, default="*", comment="原始请求模型名匹配模式"
    )
    override_route_alias: Mapped[str] = mapped_column(
        String(120), nullable=False, comment="命中后强制改写到的模型路由 alias"
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="是否启用")


class AIModelPricing(BaseModel):
    """
    模型精细化计费单价表（每百万 Token 美元成本，区分缓存写/读与思考 Token）
    """

    __tablename__ = "ai_model_pricing"
    __table_args__ = (
        UniqueConstraint("tenant_id", "model_pattern", name="uq_ai_pricing_tenant_pattern"),
    )

    model_pattern: Mapped[str] = mapped_column(
        String(120), nullable=False, comment="模型匹配名或通配符（如 claude-sonnet* / gpt-4o* / qwen*）"
    )
    bucket: Mapped[str] = mapped_column(
        String(32), nullable=False, default="claude", comment="所属配额桶: claude | thirdparty | embedding"
    )
    input_price_per_1m: Mapped[float] = mapped_column(Float, nullable=False, default=3.0, comment="输入 USD / 1M tokens")
    cache_write_price_per_1m: Mapped[float] = mapped_column(
        Float, nullable=False, default=3.75, comment="Prompt Cache 写入 USD / 1M tokens"
    )
    cache_read_price_per_1m: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.30, comment="Prompt Cache 命中读取 USD / 1M tokens"
    )
    output_price_per_1m: Mapped[float] = mapped_column(Float, nullable=False, default=15.0, comment="输出 USD / 1M tokens")
    thinking_price_per_1m: Mapped[float] = mapped_column(
        Float, nullable=False, default=15.0, comment="Extended Thinking USD / 1M tokens"
    )
    weight_multiplier: Mapped[float] = mapped_column(Float, nullable=False, default=1.0, comment="加权 Token 折算系数")


class AIGatewayTenantQuotaDefault(BaseModel):
    """
    租户级各配额桶默认限额（个人配置为 null 时继承此默认值；0 表示不限制）
    """

    __tablename__ = "ai_gateway_tenant_quota_defaults"
    __table_args__ = (
        UniqueConstraint("tenant_id", "bucket", name="uq_ai_gw_quota_def_tenant_bucket"),
    )

    bucket: Mapped[str] = mapped_column(String(32), nullable=False, comment="配额桶: claude | thirdparty | embedding")
    daily_cost_limit_usd: Mapped[float] = mapped_column(Float, nullable=False, default=20.0, comment="默认日费用上限(USD, 0=不限)")
    weekly_cost_limit_usd: Mapped[float] = mapped_column(Float, nullable=False, default=80.0, comment="默认周费用上限(USD, 0=不限)")
    monthly_cost_limit_usd: Mapped[float] = mapped_column(Float, nullable=False, default=250.0, comment="默认月费用上限(USD, 0=不限)")
    daily_token_limit: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, comment="默认日 Token 上限(0=不限)")
    monthly_token_limit: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, comment="默认月 Token 上限(0=不限)")


class AIUserProfile(BaseModel):
    """
    个人 AI 能力档案与配额覆盖配置（1:1 绑定 users.id）
    """

    __tablename__ = "ai_user_profiles"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", name="uq_ai_user_profiles_tenant_user"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True, comment="平台用户 ID"
    )
    ai_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="是否启用 AI 助手与网关")
    claude_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="是否启用Claude 会话台 会话")
    terminal_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="是否启用个人 Web 终端")
    batch_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="是否启用批量派发能力")
    default_model_alias: Mapped[str | None] = mapped_column(String(120), nullable=True, comment="个人偏好默认模型路由别名")
    permission_mode_max: Mapped[str] = mapped_column(
        String(24), nullable=False, default="auto", comment="允许的最高权限模式: manual | accept_edits | auto"
    )
    quota_overrides: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        comment="分桶配额覆写 {bucket: {daily_cost_usd: float|null, weekly_cost_usd: float|null, monthly_cost_usd: float|null}}；null 继承默认，0 不限",
    )


class AIGatewayQuotaAdjustment(BaseModel):
    """
    管理员临时加额记录（对标 ccr-proxy 临时提额与操作审计）
    """

    __tablename__ = "ai_gateway_quota_adjustments"
    __table_args__ = (
        Index("ix_ai_gw_quota_adj_user_exp", "tenant_id", "user_id", "expires_at"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, comment="目标用户 ID"
    )
    operator_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, comment="授权管理员 ID"
    )
    bucket: Mapped[str] = mapped_column(String(32), nullable=False, default="claude", comment="配额桶")
    period: Mapped[str] = mapped_column(String(16), nullable=False, default="daily", comment="作用周期: daily | weekly | monthly")
    delta_cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0, comment="临时增加金额(USD)")
    delta_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, comment="临时增加 Token 数")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, comment="加额失效时间")
    reason: Mapped[str] = mapped_column(String(300), nullable=False, default="", comment="加额原因说明")


class AIGatewayKey(BaseModel):
    """
    个人网关访问密钥（库中仅存前缀与 SHA-256 哈希，明文仅创建时回显一次）
    """

    __tablename__ = "ai_gateway_keys"
    __table_args__ = (
        UniqueConstraint("key_hash", name="uq_ai_gw_keys_hash"),
        Index("ix_ai_gw_keys_tenant_user", "tenant_id", "user_id"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, comment="归属用户 ID"
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False, comment="密钥备注名称（如 个人终端 / 本地脚本）")
    key_prefix: Mapped[str] = mapped_column(String(24), nullable=False, comment="密钥前缀（如 tpgw_a1b2c3）")
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False, comment="SHA-256 十六进制摘要")
    source_tag: Mapped[str] = mapped_column(
        String(32), nullable=False, default="claude_terminal", comment="默认归账来源标签"
    )
    scopes: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=lambda: ["gateway", "embeddings"], comment="授权范围"
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="是否启用")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, comment="过期时间(空=不过期)")
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, comment="最后调用时间")


class AIUsageRecord(BaseModel):
    """
    全平台统一 LLM 调用账单与审计明细
    """

    __tablename__ = "ai_usage_records"
    __table_args__ = (
        Index("ix_ai_usage_tenant_user_time", "tenant_id", "user_id", "created_at"),
        Index("ix_ai_usage_tenant_source_time", "tenant_id", "source", "created_at"),
        Index("ix_ai_usage_tenant_bucket_time", "tenant_id", "bucket", "created_at"),
    )

    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, comment="调用归属用户 ID"
    )
    gateway_key_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_gateway_keys.id", ondelete="SET NULL"), nullable=True, comment="关联个人 Key ID"
    )
    source: Mapped[str] = mapped_column(
        String(48),
        nullable=False,
        default="unknown",
        comment="来源: assistant_main | assistant_sub | claude_web | claude_terminal | batch | legacy_*",
    )
    session_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True, comment="关联对话或 Claude 会话 ID")
    run_id: Mapped[str | None] = mapped_column(String(100), nullable=True, comment="关联 Job / Run ID")
    protocol: Mapped[str] = mapped_column(String(24), nullable=False, default="anthropic", comment="入站协议: anthropic | openai | embeddings")
    is_stream: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, comment="是否流式请求")
    requested_model: Mapped[str] = mapped_column(String(120), nullable=False, default="", comment="客户端请求模型名")
    resolved_route_alias: Mapped[str | None] = mapped_column(String(120), nullable=True, comment="命中的路由别名")
    resolved_provider_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, comment="实际执行的 Provider ID")
    resolved_provider_name: Mapped[str | None] = mapped_column(String(100), nullable=True, comment="实际执行的 Provider 名")
    resolved_model: Mapped[str] = mapped_column(String(120), nullable=False, default="", comment="实际执行的模型名")
    bucket: Mapped[str] = mapped_column(String(32), nullable=False, default="claude", comment="计费桶")
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="非缓存输入 Token")
    cache_write_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="缓存创建写入 Token")
    cache_read_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="缓存命中读取 Token")
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="输出 Token")
    thinking_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="思考 Token")
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="总 Token")
    weighted_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, comment="加权折算 Token")
    cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0, comment="精确估算成本(USD)")
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="端到端耗时(ms)")
    status_code: Mapped[int] = mapped_column(Integer, nullable=False, default=200, comment="HTTP 状态码")
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="错误分类码（client_cancelled / upstream_5xx 等）")
