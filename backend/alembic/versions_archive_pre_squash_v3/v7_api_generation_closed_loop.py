"""api-test merge phase 1: api document management + api generation closed loop

Revision ID: v7_api_generation_closed_loop
Revises: v6_notification_system
Create Date: 2026-07-12

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'v7_api_generation_closed_loop'
down_revision: Union[str, Sequence[str], None] = 'v6_notification_system'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ========== 1. 接口文档管理 ==========
    op.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS api_documents (
            id UUID NOT NULL DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
            deleted_at TIMESTAMP WITH TIME ZONE,
            created_by_id UUID REFERENCES users(id) ON DELETE SET NULL,
            updated_by_id UUID REFERENCES users(id) ON DELETE SET NULL,
            name VARCHAR(200) NOT NULL,
            filename VARCHAR(500),
            file_path VARCHAR(500),
            file_size INTEGER,
            file_hash VARCHAR(64),
            file_type VARCHAR(20) NOT NULL,
            source_type VARCHAR(20) NOT NULL DEFAULT 'local_upload',
            source_url TEXT,
            project_id UUID REFERENCES projects(id) ON DELETE SET NULL,
            status VARCHAR(20) NOT NULL DEFAULT 'pending',
            parsed_interface_count INTEGER NOT NULL DEFAULT 0,
            parsed_interfaces JSONB NOT NULL DEFAULT '[]',
            version INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY (id)
        );
    """))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_api_documents_project_id ON api_documents (project_id);"
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_api_documents_tenant ON api_documents (tenant_id);"
    ))

    # ========== 2. 接口用例生成任务 ==========
    op.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS api_generation_tasks (
            id UUID NOT NULL DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            created_by_id UUID REFERENCES users(id) ON DELETE SET NULL,
            updated_by_id UUID REFERENCES users(id) ON DELETE SET NULL,
            document_id UUID REFERENCES api_documents(id) ON DELETE SET NULL,
            source_type VARCHAR(20) NOT NULL DEFAULT 'doc',
            model_id UUID REFERENCES ai_model_configs(id) ON DELETE SET NULL,
            selected_interfaces JSONB NOT NULL DEFAULT '[]',
            case_type_filter JSONB NOT NULL DEFAULT '[]',
            count_range JSONB,
            status VARCHAR(20) NOT NULL DEFAULT 'pending',
            project_id UUID REFERENCES projects(id) ON DELETE SET NULL,
            error_message TEXT,
            PRIMARY KEY (id)
        );
    """))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_api_generation_tasks_document_id ON api_generation_tasks (document_id);"
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_api_generation_tasks_project_id ON api_generation_tasks (project_id);"
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_api_generation_tasks_tenant ON api_generation_tasks (tenant_id);"
    ))

    # ========== 3. 接口用例生成结果(引用已存在的 api_assets 表,不产生循环依赖) ==========
    op.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS api_generated_cases (
            id UUID NOT NULL DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            task_id UUID NOT NULL REFERENCES api_generation_tasks(id) ON DELETE CASCADE,
            interface_name VARCHAR(200) NOT NULL,
            method VARCHAR(10),
            url VARCHAR(500),
            request JSONB NOT NULL DEFAULT '{}',
            assertions JSONB NOT NULL DEFAULT '[]',
            extractors JSONB NOT NULL DEFAULT '[]',
            case_type VARCHAR(20) NOT NULL DEFAULT 'positive',
            dependency_hint VARCHAR(50),
            status VARCHAR(20) NOT NULL DEFAULT 'pending',
            debug_execution_ids JSONB NOT NULL DEFAULT '[]',
            source_asset_id UUID REFERENCES api_assets(id) ON DELETE SET NULL,
            PRIMARY KEY (id)
        );
    """))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_api_generated_cases_task_id ON api_generated_cases (task_id);"
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_api_generated_cases_tenant ON api_generated_cases (tenant_id);"
    ))

    # ========== 4. api_assets 补充溯源外键(此时 api_generated_cases 已存在,不再循环) ==========
    op.execute(sa.text(
        "ALTER TABLE api_assets ADD COLUMN IF NOT EXISTS source_generation_id UUID "
        "REFERENCES api_generated_cases(id) ON DELETE SET NULL;"
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_api_assets_source_generation_id ON api_assets (source_generation_id);"
    ))

    # ========== 5. 项目生成配置 ==========
    op.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS project_generation_configs (
            id UUID NOT NULL DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            project_id UUID NOT NULL,
            success_code VARCHAR(50),
            error_code_rules JSONB NOT NULL DEFAULT '[]',
            response_envelope JSONB,
            common_headers JSONB NOT NULL DEFAULT '[]',
            signature_rule JSONB,
            confirmed_by_id UUID REFERENCES users(id) ON DELETE SET NULL,
            confirmed_at TIMESTAMP WITH TIME ZONE,
            PRIMARY KEY (id)
        );
    """))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_project_generation_configs_project_id "
        "ON project_generation_configs (project_id);"
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_project_generation_configs_tenant ON project_generation_configs (tenant_id);"
    ))

    # ========== 6. prompt_templates 补充变量定义字段 ==========
    op.execute(sa.text(
        "ALTER TABLE prompt_templates ADD COLUMN IF NOT EXISTS variables JSONB DEFAULT '{}';"
    ))


def downgrade() -> None:
    op.execute(sa.text("ALTER TABLE prompt_templates DROP COLUMN IF EXISTS variables;"))

    op.drop_index('ix_project_generation_configs_tenant', table_name='project_generation_configs')
    op.drop_index('ix_project_generation_configs_project_id', table_name='project_generation_configs')
    op.drop_table('project_generation_configs')

    op.drop_index('ix_api_assets_source_generation_id', table_name='api_assets')
    op.execute(sa.text("ALTER TABLE api_assets DROP COLUMN IF EXISTS source_generation_id;"))

    op.drop_index('ix_api_generated_cases_tenant', table_name='api_generated_cases')
    op.drop_index('ix_api_generated_cases_task_id', table_name='api_generated_cases')
    op.drop_table('api_generated_cases')

    op.drop_index('ix_api_generation_tasks_tenant', table_name='api_generation_tasks')
    op.drop_index('ix_api_generation_tasks_project_id', table_name='api_generation_tasks')
    op.drop_index('ix_api_generation_tasks_document_id', table_name='api_generation_tasks')
    op.drop_table('api_generation_tasks')

    op.drop_index('ix_api_documents_tenant', table_name='api_documents')
    op.drop_index('ix_api_documents_project_id', table_name='api_documents')
    op.drop_table('api_documents')
