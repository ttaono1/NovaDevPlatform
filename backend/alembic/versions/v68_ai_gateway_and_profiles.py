"""新增 AI 平台统一网关、多桶配额、个人档案与计费表，并自动加密迁移存量 ai_model_configs。

Revision ID: v68_ai_gateway_and_profiles
Revises: v67_asset_opkey_requirements
Create Date: 2026-12-22
"""

from typing import Sequence, Union
import uuid

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "v68_ai_gateway_and_profiles"
down_revision: Union[str, Sequence[str], None] = "v67_asset_opkey_requirements"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(conn, table_name: str) -> bool:
    row = conn.execute(
        sa.text(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_name = :t"
        ),
        {"t": table_name},
    ).first()
    return row is not None


def upgrade() -> None:
    conn = op.get_bind()

    if not _table_exists(conn, "ai_gateway_providers"):
        op.create_table(
            "ai_gateway_providers",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("name", sa.String(length=100), nullable=False),
            sa.Column("provider_type", sa.String(length=32), nullable=False),
            sa.Column("base_url", sa.String(length=500), nullable=True),
            sa.Column("api_key_enc", sa.Text(), nullable=False, server_default=""),
            sa.Column("api_key_masked", sa.String(length=32), nullable=False, server_default="****"),
            sa.Column("extra_keys_enc", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("default_model", sa.String(length=120), nullable=True),
            sa.Column("weight", sa.Integer(), nullable=False, server_default="100"),
            sa.Column("priority", sa.Integer(), nullable=False, server_default="100"),
            sa.Column("max_concurrency", sa.Integer(), nullable=False, server_default="50"),
            sa.Column("timeout_seconds", sa.Integer(), nullable=False, server_default="180"),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("health_status", sa.String(length=20), nullable=False, server_default="healthy"),
            sa.Column("extra_config", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("legacy_model_config_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("tenant_id", "name", name="uq_ai_gw_providers_tenant_name"),
        )
        op.create_index("ix_ai_gw_providers_legacy_id", "ai_gateway_providers", ["legacy_model_config_id"])

    if not _table_exists(conn, "ai_gateway_model_routes"):
        op.create_table(
            "ai_gateway_model_routes",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("alias", sa.String(length=120), nullable=False),
            sa.Column("description", sa.String(length=300), nullable=True),
            sa.Column("bucket", sa.String(length=32), nullable=False, server_default="claude"),
            sa.Column("targets", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("fallback_targets", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("is_default_chat", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("is_default_fast", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("is_default_embedding", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("tenant_id", "alias", name="uq_ai_gw_routes_tenant_alias"),
        )

    if not _table_exists(conn, "ai_gateway_source_rules"):
        op.create_table(
            "ai_gateway_source_rules",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("name", sa.String(length=100), nullable=False),
            sa.Column("priority", sa.Integer(), nullable=False, server_default="100"),
            sa.Column("source_pattern", sa.String(length=64), nullable=False, server_default="*"),
            sa.Column("target_user_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("target_group_code", sa.String(length=64), nullable=True),
            sa.Column("requested_model_pattern", sa.String(length=120), nullable=False, server_default="*"),
            sa.Column("override_route_alias", sa.String(length=120), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index("ix_ai_gw_source_rules_tenant_prio", "ai_gateway_source_rules", ["tenant_id", "priority"])

    if not _table_exists(conn, "ai_model_pricing"):
        op.create_table(
            "ai_model_pricing",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("model_pattern", sa.String(length=120), nullable=False),
            sa.Column("bucket", sa.String(length=32), nullable=False, server_default="claude"),
            sa.Column("input_price_per_1m", sa.Float(), nullable=False, server_default="3.0"),
            sa.Column("cache_write_price_per_1m", sa.Float(), nullable=False, server_default="3.75"),
            sa.Column("cache_read_price_per_1m", sa.Float(), nullable=False, server_default="0.30"),
            sa.Column("output_price_per_1m", sa.Float(), nullable=False, server_default="15.0"),
            sa.Column("thinking_price_per_1m", sa.Float(), nullable=False, server_default="15.0"),
            sa.Column("weight_multiplier", sa.Float(), nullable=False, server_default="1.0"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("tenant_id", "model_pattern", name="uq_ai_pricing_tenant_pattern"),
        )

    if not _table_exists(conn, "ai_gateway_tenant_quota_defaults"):
        op.create_table(
            "ai_gateway_tenant_quota_defaults",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("bucket", sa.String(length=32), nullable=False),
            sa.Column("daily_cost_limit_usd", sa.Float(), nullable=False, server_default="20.0"),
            sa.Column("weekly_cost_limit_usd", sa.Float(), nullable=False, server_default="80.0"),
            sa.Column("monthly_cost_limit_usd", sa.Float(), nullable=False, server_default="250.0"),
            sa.Column("daily_token_limit", sa.BigInteger(), nullable=False, server_default="0"),
            sa.Column("monthly_token_limit", sa.BigInteger(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("tenant_id", "bucket", name="uq_ai_gw_quota_def_tenant_bucket"),
        )

    if not _table_exists(conn, "ai_user_profiles"):
        op.create_table(
            "ai_user_profiles",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("ai_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("claude_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("terminal_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("batch_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("default_model_alias", sa.String(length=120), nullable=True),
            sa.Column("permission_mode_max", sa.String(length=24), nullable=False, server_default="auto"),
            sa.Column("quota_overrides", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("tenant_id", "user_id", name="uq_ai_user_profiles_tenant_user"),
        )
        op.create_index("ix_ai_user_profiles_user_id", "ai_user_profiles", ["user_id"])

    if not _table_exists(conn, "ai_gateway_quota_adjustments"):
        op.create_table(
            "ai_gateway_quota_adjustments",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("operator_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("bucket", sa.String(length=32), nullable=False, server_default="claude"),
            sa.Column("period", sa.String(length=16), nullable=False, server_default="daily"),
            sa.Column("delta_cost_usd", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("delta_tokens", sa.BigInteger(), nullable=False, server_default="0"),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("reason", sa.String(length=300), nullable=False, server_default=""),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index("ix_ai_gw_quota_adj_user_exp", "ai_gateway_quota_adjustments", ["tenant_id", "user_id", "expires_at"])

    if not _table_exists(conn, "ai_gateway_keys"):
        op.create_table(
            "ai_gateway_keys",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("name", sa.String(length=100), nullable=False),
            sa.Column("key_prefix", sa.String(length=24), nullable=False),
            sa.Column("key_hash", sa.String(length=64), nullable=False),
            sa.Column("source_tag", sa.String(length=32), nullable=False, server_default="claude_terminal"),
            sa.Column("scopes", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[\"gateway\", \"embeddings\"]'::jsonb")),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.UniqueConstraint("key_hash", name="uq_ai_gw_keys_hash"),
        )
        op.create_index("ix_ai_gw_keys_tenant_user", "ai_gateway_keys", ["tenant_id", "user_id"])

    if not _table_exists(conn, "ai_usage_records"):
        op.create_table(
            "ai_usage_records",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("gateway_key_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("ai_gateway_keys.id", ondelete="SET NULL"), nullable=True),
            sa.Column("source", sa.String(length=48), nullable=False, server_default="unknown"),
            sa.Column("session_id", sa.String(length=100), nullable=True),
            sa.Column("run_id", sa.String(length=100), nullable=True),
            sa.Column("protocol", sa.String(length=24), nullable=False, server_default="anthropic"),
            sa.Column("is_stream", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("requested_model", sa.String(length=120), nullable=False, server_default=""),
            sa.Column("resolved_route_alias", sa.String(length=120), nullable=True),
            sa.Column("resolved_provider_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("resolved_provider_name", sa.String(length=100), nullable=True),
            sa.Column("resolved_model", sa.String(length=120), nullable=False, server_default=""),
            sa.Column("bucket", sa.String(length=32), nullable=False, server_default="claude"),
            sa.Column("input_tokens", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("cache_write_tokens", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("cache_read_tokens", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("output_tokens", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("thinking_tokens", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("total_tokens", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("weighted_tokens", sa.BigInteger(), nullable=False, server_default="0"),
            sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("status_code", sa.Integer(), nullable=False, server_default="200"),
            sa.Column("error_code", sa.String(length=64), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        )
        op.create_index("ix_ai_usage_tenant_user_time", "ai_usage_records", ["tenant_id", "user_id", "created_at"])
        op.create_index("ix_ai_usage_tenant_source_time", "ai_usage_records", ["tenant_id", "source", "created_at"])
        op.create_index("ix_ai_usage_tenant_bucket_time", "ai_usage_records", ["tenant_id", "bucket", "created_at"])
        op.create_index("ix_ai_usage_session_id", "ai_usage_records", ["session_id"])

    # 自动幂等导入存量 ai_model_configs 到 ai_gateway_providers（加密存量明文 api_key）
    if _table_exists(conn, "ai_model_configs"):
        from app.core.crypto import build_aad, encrypt_secret, mask_secret

        rows = conn.execute(
            sa.text(
                "SELECT id, tenant_id, name, provider, model, api_key, base_url, is_default_global "
                "FROM ai_model_configs"
            )
        ).fetchall()
        for r in rows:
            existing = conn.execute(
                sa.text("SELECT 1 FROM ai_gateway_providers WHERE legacy_model_config_id = :lid"),
                {"lid": r.id},
            ).first()
            if existing:
                continue
            p_low = (r.provider or "openai").lower()
            if p_low in ("ccr-proxy", "ccr_proxy"):
                ptype = "ccr_proxy"
            elif p_low == "anthropic":
                ptype = "anthropic"
            elif p_low == "gemini":
                ptype = "gemini"
            elif p_low == "mock":
                ptype = "mock"
            else:
                ptype = "openai_compat"
            new_pid = uuid.uuid4()
            aad = build_aad(r.tenant_id, "ai_gateway_providers", new_pid, "api_key")
            enc_key = encrypt_secret(r.api_key or "", aad=aad) if r.api_key else ""
            masked = mask_secret(r.api_key) if r.api_key else "****"
            conn.execute(
                sa.text(
                    "INSERT INTO ai_gateway_providers "
                    "(id, tenant_id, name, provider_type, base_url, api_key_enc, api_key_masked, "
                    "default_model, priority, enabled, legacy_model_config_id) "
                    "VALUES (:id, :tid, :name, :ptype, :burl, :kenc, :kmask, :dmod, :prio, true, :lid) "
                    "ON CONFLICT (tenant_id, name) DO NOTHING"
                ),
                {
                    "id": new_pid,
                    "tid": r.tenant_id,
                    "name": r.name,
                    "ptype": ptype,
                    "burl": r.base_url,
                    "kenc": enc_key,
                    "kmask": masked,
                    "dmod": r.model,
                    "prio": 200 if r.is_default_global else 100,
                    "lid": r.id,
                },
            )


def downgrade() -> None:
    conn = op.get_bind()
    for tbl in (
        "ai_usage_records",
        "ai_gateway_keys",
        "ai_gateway_quota_adjustments",
        "ai_user_profiles",
        "ai_gateway_tenant_quota_defaults",
        "ai_model_pricing",
        "ai_gateway_source_rules",
        "ai_gateway_model_routes",
        "ai_gateway_providers",
    ):
        if _table_exists(conn, tbl):
            op.drop_table(tbl)
