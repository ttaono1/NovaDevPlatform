"""project generation config rules: 解析规则库,全局去重+可编辑项目归属

"接口测试配置"页"项目生成配置" Tab 右侧规则列表的存储表。每次 AI 解析
(POST /project-generation-config/extract)或保存确认(PUT /project-generation-config)
都会把表单内容拆成独立规则行落到这里,(rule_type, content_hash) 唯一约束做全局去重。

Revision ID: v9_generation_config_rules
Revises: v8_api_test_integration_config
Create Date: 2026-07-12

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v9_generation_config_rules'
down_revision: Union[str, Sequence[str], None] = 'v8_api_test_integration_config'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS project_generation_config_rules (
            id UUID NOT NULL DEFAULT gen_random_uuid(),
            tenant_id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
            rule_type VARCHAR(30) NOT NULL,
            content JSONB NOT NULL,
            content_hash VARCHAR(64) NOT NULL,
            project_id UUID,
            PRIMARY KEY (id)
        );
    """))
    op.execute(sa.text(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_generation_config_rules_dedupe "
        "ON project_generation_config_rules (rule_type, content_hash);"
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_generation_config_rules_project_id "
        "ON project_generation_config_rules (project_id);"
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_generation_config_rules_rule_type "
        "ON project_generation_config_rules (rule_type);"
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_generation_config_rules_tenant "
        "ON project_generation_config_rules (tenant_id);"
    ))


def downgrade() -> None:
    op.drop_index('ix_generation_config_rules_tenant', table_name='project_generation_config_rules')
    op.drop_index('ix_generation_config_rules_rule_type', table_name='project_generation_config_rules')
    op.drop_index('ix_generation_config_rules_project_id', table_name='project_generation_config_rules')
    op.drop_index('ux_generation_config_rules_dedupe', table_name='project_generation_config_rules')
    op.drop_table('project_generation_config_rules')
