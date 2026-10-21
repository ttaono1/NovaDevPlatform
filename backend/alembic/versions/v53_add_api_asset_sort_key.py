"""接口资产:新增排序键 sort_key(分数索引),复制资产时插到源下方。

sort_key 用小数(Numeric),复制/未来拖拽排序时取相邻两个的中间值即可 O(1) 插入,
无需整体重排;空值(NULL)排最后,保持"新建/导入的资产在列表末尾"的原有行为。

本迁移同时按现有 created_at 顺序给存量数据回填 1..N,迁移后列表顺序不变。

Revision ID: v53_add_api_asset_sort_key
Revises: v52_add_api_asset_debug_result
Create Date: 2026-10-20

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v53_add_api_asset_sort_key'
down_revision: Union[str, Sequence[str], None] = 'v52_add_api_asset_debug_result'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('api_assets', sa.Column('sort_key', sa.Numeric(20, 10), nullable=True, comment='排序键(分数索引,空值排最后)'))
    op.execute("""
        WITH ranked AS (
            SELECT id, ROW_NUMBER() OVER (ORDER BY created_at ASC, id ASC) AS rn
            FROM api_assets
        )
        UPDATE api_assets SET sort_key = ranked.rn
        FROM ranked WHERE api_assets.id = ranked.id
    """)


def downgrade() -> None:
    op.drop_column('api_assets', 'sort_key')
