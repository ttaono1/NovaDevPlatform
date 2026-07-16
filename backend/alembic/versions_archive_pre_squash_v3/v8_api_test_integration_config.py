"""api-test merge: regions/db_inspector/apifox/import_sources/auto_login/feishu config tables

提前建阶段五范围的配置表,便于表结构成型和数据先行导入确认;配置维护UI页面留到阶段五再做。

Revision ID: v8_api_test_integration_config
Revises: v7_api_generation_closed_loop
Create Date: 2026-07-12

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'v8_api_test_integration_config'
down_revision: Union[str, Sequence[str], None] = 'v7_api_generation_closed_loop'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ========== 1. 区域服务器注册表 ==========
    op.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS system_regions (
            id UUID NOT NULL DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            region_code VARCHAR(10) NOT NULL,
            region_name VARCHAR(100) NOT NULL,
            group_type VARCHAR(20) NOT NULL,
            app_urls JSONB NOT NULL DEFAULT '{}',
            admin_urls JSONB NOT NULL DEFAULT '{}',
            route_expected JSONB NOT NULL DEFAULT '{}',
            countries JSONB NOT NULL DEFAULT '[]',
            resolution_endpoint JSONB NOT NULL DEFAULT '{}',
            is_default_region BOOLEAN NOT NULL DEFAULT FALSE,
            PRIMARY KEY (id)
        );
    """))
    op.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_system_regions_region_code ON system_regions (region_code);"))
    op.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_system_regions_tenant ON system_regions (tenant_id);"))

    # ========== 2. 业务数据库探查器配置 ==========
    op.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS sys_db_inspectors (
            id UUID NOT NULL DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            project_id UUID,
            host VARCHAR(200) NOT NULL,
            port INTEGER NOT NULL DEFAULT 3306,
            db_user VARCHAR(100) NOT NULL,
            db_password TEXT NOT NULL,
            charset VARCHAR(20) NOT NULL DEFAULT 'utf8mb4',
            connect_timeout INTEGER NOT NULL DEFAULT 5,
            read_timeout INTEGER NOT NULL DEFAULT 5,
            database_whitelist JSONB NOT NULL DEFAULT '[]',
            table_blacklist JSONB NOT NULL DEFAULT '[]',
            field_blacklist_patterns JSONB NOT NULL DEFAULT '[]',
            query_default_limit INTEGER NOT NULL DEFAULT 10,
            query_max_limit INTEGER NOT NULL DEFAULT 100,
            enum_distinct_limit INTEGER NOT NULL DEFAULT 20,
            enum_distinct_min_count INTEGER NOT NULL DEFAULT 1,
            schema_ttl_seconds INTEGER NOT NULL DEFAULT 3600,
            enum_sample_ttl_seconds INTEGER NOT NULL DEFAULT 600,
            host_blacklist_keywords JSONB NOT NULL DEFAULT '["prod","production","master"]',
            audit_enabled BOOLEAN NOT NULL DEFAULT TRUE,
            audit_log_query_results BOOLEAN NOT NULL DEFAULT FALSE,
            PRIMARY KEY (id)
        );
    """))
    op.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_sys_db_inspectors_project_id ON sys_db_inspectors (project_id);"))
    op.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_sys_db_inspectors_tenant ON sys_db_inspectors (tenant_id);"))

    # ========== 3. Apifox 集成配置 ==========
    op.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS apifox_integration_configs (
            id UUID NOT NULL DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            project_id UUID,
            access_token TEXT NOT NULL,
            project_mapping JSONB NOT NULL DEFAULT '{}',
            environments JSONB NOT NULL DEFAULT '{}',
            excluded_scenarios JSONB NOT NULL DEFAULT '[]',
            open_api_base_url VARCHAR(200) NOT NULL DEFAULT 'https://api.apifox.com/api/v1',
            open_api_timeout INTEGER NOT NULL DEFAULT 60,
            PRIMARY KEY (id)
        );
    """))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_apifox_integration_configs_project_id ON apifox_integration_configs (project_id);"
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_apifox_integration_configs_tenant ON apifox_integration_configs (tenant_id);"
    ))

    # ========== 4. 飞书文档批量导入源 ==========
    op.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS sys_import_sources (
            id UUID NOT NULL DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            project_id UUID,
            source_project_label VARCHAR(200),
            file_token TEXT NOT NULL,
            file_type VARCHAR(20) NOT NULL,
            name VARCHAR(200),
            PRIMARY KEY (id)
        );
    """))
    op.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_sys_import_sources_project_id ON sys_import_sources (project_id);"))
    op.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_sys_import_sources_tenant ON sys_import_sources (tenant_id);"))

    # ========== 5. 项目自动登录配置 ==========
    op.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS project_auto_login_configs (
            id UUID NOT NULL DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            project_id UUID,
            source_project_key VARCHAR(100) NOT NULL,
            api_name VARCHAR(100) NOT NULL,
            request_body JSONB NOT NULL DEFAULT '{}',
            token_path VARCHAR(100) NOT NULL,
            token_var VARCHAR(100) NOT NULL,
            device_id VARCHAR(100),
            overseas_override JSONB,
            PRIMARY KEY (id)
        );
    """))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_project_auto_login_configs_project_id ON project_auto_login_configs (project_id);"
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_project_auto_login_configs_tenant ON project_auto_login_configs (tenant_id);"
    ))

    # ========== 6. 飞书集成配置 ==========
    op.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS feishu_integration_configs (
            id UUID NOT NULL DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            bot_webhook VARCHAR(500),
            bot_secret TEXT,
            app_id VARCHAR(100),
            app_secret TEXT,
            bitable_app_token VARCHAR(200),
            bitable_table_id VARCHAR(100),
            bitable_web_url VARCHAR(500),
            doc_folder_token VARCHAR(200),
            PRIMARY KEY (id)
        );
    """))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_feishu_integration_configs_tenant ON feishu_integration_configs (tenant_id);"
    ))


def downgrade() -> None:
    op.drop_index('ix_feishu_integration_configs_tenant', table_name='feishu_integration_configs')
    op.drop_table('feishu_integration_configs')

    op.drop_index('ix_project_auto_login_configs_tenant', table_name='project_auto_login_configs')
    op.drop_index('ix_project_auto_login_configs_project_id', table_name='project_auto_login_configs')
    op.drop_table('project_auto_login_configs')

    op.drop_index('ix_sys_import_sources_tenant', table_name='sys_import_sources')
    op.drop_index('ix_sys_import_sources_project_id', table_name='sys_import_sources')
    op.drop_table('sys_import_sources')

    op.drop_index('ix_apifox_integration_configs_tenant', table_name='apifox_integration_configs')
    op.drop_index('ix_apifox_integration_configs_project_id', table_name='apifox_integration_configs')
    op.drop_table('apifox_integration_configs')

    op.drop_index('ix_sys_db_inspectors_tenant', table_name='sys_db_inspectors')
    op.drop_index('ix_sys_db_inspectors_project_id', table_name='sys_db_inspectors')
    op.drop_table('sys_db_inspectors')

    op.drop_index('ix_system_regions_tenant', table_name='system_regions')
    op.drop_index('ix_system_regions_region_code', table_name='system_regions')
    op.drop_table('system_regions')
