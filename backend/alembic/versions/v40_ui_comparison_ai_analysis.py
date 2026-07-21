"""UI 比对测试:AI 分析矫正功能新增字段

ui_comparison_executions 新增 ai_analysis_status(轮询状态)、ai_corrected_status(AI矫正后
整体判定);ui_comparison_points 新增 ai_verdict/ai_reason(单点AI矫正结果+理由)。
不覆盖原有 status/verdict 字段,算法原始判定始终可追溯,AI矫正是叠加的一层。

Revision ID: v40_ui_comparison_ai_analysis
Revises: v39_ui_design_comparison
Create Date: 2026-07-20

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v40_ui_comparison_ai_analysis'
down_revision: Union[str, Sequence[str], None] = 'v39_ui_design_comparison'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('ui_comparison_executions', sa.Column(
        'ai_analysis_status', sa.String(length=20), nullable=False,
        server_default='none', comment='none(未发起)/running/completed/failed',
    ))
    op.add_column('ui_comparison_executions', sa.Column(
        'ai_corrected_status', sa.String(length=20), nullable=True,
        comment='AI矫正后的整体判定(passed/warning/failed)',
    ))
    op.add_column('ui_comparison_points', sa.Column(
        'ai_verdict', sa.String(length=10), nullable=True,
        comment='AI矫正后的判定,为空=未经AI复核',
    ))
    op.add_column('ui_comparison_points', sa.Column(
        'ai_reason', sa.Text(), nullable=True, comment='AI给出的矫正理由',
    ))


def downgrade() -> None:
    op.drop_column('ui_comparison_points', 'ai_reason')
    op.drop_column('ui_comparison_points', 'ai_verdict')
    op.drop_column('ui_comparison_executions', 'ai_corrected_status')
    op.drop_column('ui_comparison_executions', 'ai_analysis_status')
