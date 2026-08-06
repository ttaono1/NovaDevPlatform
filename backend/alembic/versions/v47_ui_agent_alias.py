"""Agent 管理：ui_agent_instances 加 alias 列（管理员自定义别名）。

Worker 重启后（AGENT_ID 留空）会拿一个新 agent_id 重新注册，旧记录就此永久离线、
堆在列表里，且 name 是 Worker 自报的（很多时候是机器名/默认值），列表上分辨不出
具体是哪台物理机。这次一起解决两个问题：alias 列给管理员标注一个好认的别名（不受
心跳同步覆盖），另外在 api.py 加 DELETE 端点方便清掉这些永久离线的旧记录。

# Revision ID: v47_ui_agent_alias
Revises: v46_ui_device_fields
Create Date: 2026-07-31

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v47_ui_agent_alias'
down_revision: Union[str, Sequence[str], None] = 'v46_ui_device_fields'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    existing_columns = [col['name'] for col in inspector.get_columns('ui_agent_instances')]
    if 'alias' not in existing_columns:
        op.add_column('ui_agent_instances', sa.Column(
            'alias', sa.String(length=200), nullable=True,
            comment='管理员自定义别名，展示优先于 name；只能从管理页手动改，不受心跳同步覆盖',
        ))


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    existing_columns = [col['name'] for col in inspector.get_columns('ui_agent_instances')]
    if 'alias' in existing_columns:
        op.drop_column('ui_agent_instances', 'alias')
