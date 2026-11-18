"""环境变量:新增展示顺序 sort_order,修复「保存后变量顺序变了」。

环境变量原本只按 (environment_id, key) 唯一索引返回,列表顺序不受控。
新增 sort_order 整数列,create/update 按前端列表下标写入,关系 order_by 稳定顺序。
存量数据按 key 字母序回填(与当前展示顺序一致,迁移后不改动既有顺序)。

Revision ID: v62_add_env_variable_sort_order
Revises: v61_add_execution_space
Create Date: 2026-11-02

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v62_add_env_variable_sort_order'
down_revision: Union[str, Sequence[str], None] = 'v61_add_execution_space'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'environment_variables',
        sa.Column('sort_order', sa.Integer(), nullable=True, comment='变量在环境内的展示顺序(0 起,空值排最后)'),
    )
    op.execute("""
        WITH ranked AS (
            SELECT id, ROW_NUMBER() OVER (PARTITION BY environment_id ORDER BY key ASC) AS rn
            FROM environment_variables
        )
        UPDATE environment_variables SET sort_order = ranked.rn
        FROM ranked WHERE environment_variables.id = ranked.id
    """)


def downgrade() -> None:
    op.drop_column('environment_variables', 'sort_order')
