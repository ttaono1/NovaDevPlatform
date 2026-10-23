"""接口资产:新增版本号 version(纯文本)。

Revision ID: v54_add_api_asset_version
Revises: v53_add_api_asset_sort_key
Create Date: 2026-10-20

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v54_add_api_asset_version'
down_revision: Union[str, Sequence[str], None] = 'v53_add_api_asset_sort_key'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('api_assets', sa.Column('version', sa.String(100), nullable=True, comment='接口版本号(文本)'))


def downgrade() -> None:
    op.drop_column('api_assets', 'version')
