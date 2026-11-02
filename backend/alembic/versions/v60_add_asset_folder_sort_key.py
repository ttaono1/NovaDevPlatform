"""接口资产:新增文件夹内排序键 folder_sort_key。

开发空间「我的文件夹」树内接口支持拖动排序,与跨空间的 sort_key 相互独立:
sort_key 用于同一空间内的全局排序,folder_sort_key 仅用于同一文件夹内的排序。
空值(NULL)排最后,保持"新建/导入的资产在文件夹末尾"的原有行为。

Revision ID: v60_add_asset_folder_sort_key
Revises: v59_folder_default_unique
Create Date: 2026-11-01

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v60_add_asset_folder_sort_key'
down_revision: Union[str, Sequence[str], None] = 'v59_folder_default_unique'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('api_assets', sa.Column('folder_sort_key', sa.Numeric(20, 10), nullable=True, comment='文件夹内排序键(仅开发空间,分数索引,空值排最后)'))


def downgrade() -> None:
    op.drop_column('api_assets', 'folder_sort_key')
