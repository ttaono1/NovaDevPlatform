"""UI 比对测试:比对命名 + 应用AI矫正结果

ui_comparison_executions 新增 name(用户自填的比对名称)、ai_correction_applied(是否已应用
AI矫正结果到正式status/summary)。

Revision ID: v41_ui_comparison_name_and_apply
Revises: v40_ui_comparison_ai_analysis
Create Date: 2026-07-20

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v41_ui_comparison_name_and_apply'
down_revision: Union[str, Sequence[str], None] = 'v40_ui_comparison_ai_analysis'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('ui_comparison_executions', sa.Column(
        'name', sa.String(length=200), nullable=True, comment='比对名称,用户自填',
    ))
    op.add_column('ui_comparison_executions', sa.Column(
        'ai_correction_applied', sa.Boolean(), nullable=False,
        server_default='false', comment='是否已应用AI矫正结果',
    ))


def downgrade() -> None:
    op.drop_column('ui_comparison_executions', 'ai_correction_applied')
    op.drop_column('ui_comparison_executions', 'name')
