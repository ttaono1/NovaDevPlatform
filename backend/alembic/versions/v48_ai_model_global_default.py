"""AI 模型配置新增「全局默认」标记：ai_model_configs 补 is_default_global 列。

全局默认是最后兜底：功能先按专项默认（is_default_generate / is_default_review /
is_default_ui_automation）解析，都没有时回落全局默认；再没有才退回
get_llm_service() 的环境变量兜底。

Revision ID: v48_ai_model_global_default
Revises: v47_ui_agent_alias
Create Date: 2026-08-24

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v48_ai_model_global_default'
down_revision: Union[str, Sequence[str], None] = 'v47_ui_agent_alias'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 已存在旧行，用 server_default=false 回填，避免 nullable=False 失败
    op.add_column('ai_model_configs', sa.Column(
        'is_default_global', sa.Boolean(), nullable=False, server_default=sa.false(),
        comment='是否为全局默认模型(最后兜底)',
    ))


def downgrade() -> None:
    op.drop_column('ai_model_configs', 'is_default_global')
