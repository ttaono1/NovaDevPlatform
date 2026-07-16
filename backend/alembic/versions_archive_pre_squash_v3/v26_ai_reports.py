"""新建 ai_reports 表:测试报告 AI 分析(异步生成HTML报告 + 免登录分享)

每个执行记录最多一份 AI 报告(重新生成即覆盖同一行)。share_token 为空表示未分享/
已撤销分享;非空表示分享中,免登录访问 GET /public/ai-reports/{share_token} 即可
拿到已脱敏的 HTML 文件。

Revision ID: v26_ai_reports
Revises: v25_scenario_perf_stop_mode
Create Date: 2026-07-14

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'v26_ai_reports'
down_revision: Union[str, Sequence[str], None] = 'v25_scenario_perf_stop_mode'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'ai_reports',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('tenant_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False),
        sa.Column('execution_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('test_executions.id', ondelete='CASCADE'), nullable=False),
        sa.Column('status', sa.String(20), nullable=False, server_default='pending'),
        sa.Column('file_path', sa.String(500), nullable=True),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('share_token', sa.String(64), nullable=True),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_ai_reports_execution_id', 'ai_reports', ['execution_id'], unique=True)
    op.create_index('ix_ai_reports_share_token', 'ai_reports', ['share_token'], unique=True)


def downgrade() -> None:
    op.drop_index('ix_ai_reports_share_token', table_name='ai_reports')
    op.drop_index('ix_ai_reports_execution_id', table_name='ai_reports')
    op.drop_table('ai_reports')
