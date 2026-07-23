"""接口测试搬进 ai-work-testing 后的鉴权双认证 + Project 影子同步：projects 表补
webtmux_project_id 列。

只加这一列（可空、唯一索引），不改任何现有约束——本地原生项目此列为空，只有从
webtmux 同步过来的项目会填这个值（见 app/services/webtmux_sync.py 的
upsert_shadow_project）。User 那边的影子同步复用已有的 username 唯一列，不需要
额外加列。

Revision ID: v43_add_webtmux_project_id
Revises: v42_ui_cmp_exec_profile_id
Create Date: 2026-07-22

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v43_add_webtmux_project_id'
down_revision: Union[str, Sequence[str], None] = 'v42_ui_cmp_exec_profile_id'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('projects', sa.Column(
        'webtmux_project_id', sa.String(length=64), nullable=True,
        comment='webtmux 侧项目 ID，影子同步匹配键；本地原生项目此列为空',
    ))
    op.create_index(
        op.f('ix_projects_webtmux_project_id'), 'projects', ['webtmux_project_id'], unique=True,
    )


def downgrade() -> None:
    op.drop_index(op.f('ix_projects_webtmux_project_id'), table_name='projects')
    op.drop_column('projects', 'webtmux_project_id')
