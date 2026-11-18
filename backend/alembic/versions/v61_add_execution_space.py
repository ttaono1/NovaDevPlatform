"""执行记录:新增空间快照列 space。

三空间(基线/测试)已落在 test_plans / test_scenarios 上,执行记录同样需要冻结
一份空间归属,保证历史执行记录在计划/场景切换空间后仍按当时口径展示。

Revision ID: v61_add_execution_space
Revises: v60_add_asset_folder_sort_key
Create Date: 2026-11-01

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v61_add_execution_space'
down_revision: Union[str, Sequence[str], None] = 'v60_add_asset_folder_sort_key'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'test_executions',
        sa.Column('space', sa.String(20), nullable=False, server_default='baseline', comment='空间快照: baseline/test'),
    )


def downgrade() -> None:
    op.drop_column('test_executions', 'space')
