"""接口资产:新增调试状态字段(debug_status / last_debug_at / debug_error)。

调试结果由前端调试后通过 POST /api-assets/assets/{id}/debug-result 回写,
只保留最近一次调试状态,便于列表「调试状态」列刷新后仍能显示。

Revision ID: v51_add_api_asset_debug_status
Revises: v50_scenario_environment_id
Create Date: 2026-10-19

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v51_add_api_asset_debug_status'
down_revision: Union[str, Sequence[str], None] = 'v50_scenario_environment_id'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('api_assets', sa.Column('debug_status', sa.String(20), nullable=True, comment='调试状态: success/failed'))
    op.add_column('api_assets', sa.Column('last_debug_at', sa.DateTime(timezone=True), nullable=True, comment='最近一次调试时间'))
    op.add_column('api_assets', sa.Column('debug_error', sa.Text(), nullable=True, comment='调试失败原因'))


def downgrade() -> None:
    op.drop_column('api_assets', 'debug_error')
    op.drop_column('api_assets', 'last_debug_at')
    op.drop_column('api_assets', 'debug_status')
