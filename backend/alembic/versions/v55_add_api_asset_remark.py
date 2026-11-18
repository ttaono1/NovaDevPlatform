"""接口资产:新增备注 remark(依赖关系、调试注意事项等)。

Revision ID: v55_add_api_asset_remark
Revises: v54_add_api_asset_version
Create Date: 2026-10-27

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v55_add_api_asset_remark'
down_revision: Union[str, Sequence[str], None] = 'v54_add_api_asset_version'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('api_assets', sa.Column('remark', sa.Text(), nullable=True, comment='备注说明(依赖关系、调试注意事项等)'))


def downgrade() -> None:
    op.drop_column('api_assets', 'remark')
