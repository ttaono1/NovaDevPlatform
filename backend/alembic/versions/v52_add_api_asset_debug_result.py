"""接口资产调试结果历史:新增 api_asset_debug_results 表。

每次在编辑抽屉里执行调试后,前端通过 POST /api-assets/assets/{id}/debug-result
在回写摘要(debug_status/debug_error/last_debug_at)的同时,把完整结果快照
(HTTP 响应/断言/提取变量/脚本日志/MQTT 收发消息)追加到本表,供「历史结果」回看。
仅追加、不覆盖;删除资产时由外键 CASCADE 一并清掉。

Revision ID: v52_add_api_asset_debug_result
Revises: v51_add_api_asset_debug_status
Create Date: 2026-10-19

"""
import uuid
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'v52_add_api_asset_debug_result'
down_revision: Union[str, Sequence[str], None] = 'v51_add_api_asset_debug_status'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('api_asset_debug_results',
    sa.Column('asset_id', sa.UUID(), nullable=False, comment='所属接口资产ID'),
    sa.Column('status', sa.String(length=20), nullable=True, comment='调试状态: success/failed'),
    sa.Column('error', sa.Text(), nullable=True, comment='调试失败原因'),
    sa.Column('result', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment='完整调试结果快照(前端 debugResponse 8 字段)'),
    sa.Column('id', sa.UUID(), nullable=False, default=uuid.uuid4, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, server_default=sa.text("'00000000-0000-0000-0000-000000000000'::uuid"), comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.ForeignKeyConstraint(['asset_id'], ['api_assets.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_api_asset_debug_results_asset_id'), 'api_asset_debug_results', ['asset_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_api_asset_debug_results_asset_id'), table_name='api_asset_debug_results')
    op.drop_table('api_asset_debug_results')
