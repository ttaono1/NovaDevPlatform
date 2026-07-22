"""UI 比对测试:补齐 ui_comparison_executions.profile_id 缺失迁移

app/models/ui_design_comparison.py 的 UIComparisonExecution 模型上一直有 profile_id
字段(记录本次比对用的容差规则模板,方便追溯),但从 v39 建表到 v41 都没有对应的迁移脚本
把它加到 ui_comparison_executions 表上——本地开发库能正常用是因为当时用 safe_init_db.py
(SQLAlchemy Base.metadata.create_all)直接按模型定义建的表,不走 Alembic 版本管理,所以
不会暴露这个缺口;但凡是老老实实跑 `alembic upgrade head` 建库的环境(比如云端部署)，
建出来的表就会缺这一列，一查询就报 UndefinedColumnError。这里把这一列补上，行为对齐
模型定义（nullable、FK ondelete=SET NULL、加索引）。

注：revision id 必须 <=32 字符——alembic_version.version_num 是 VARCHAR(32)，第一版
revision id 'v42_ui_comparison_execution_profile_id' 长达 38 字符，导致迁移最后一步
UPDATE alembic_version 时报 StringDataRightTruncationError（DDL 本身在事务里，连带
自动回滚，数据库没有残留半成品状态）。这里改用精简后的 id。

Revision ID: v42_ui_cmp_exec_profile_id
Revises: v41_ui_comparison_name_and_apply
Create Date: 2026-07-21

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v42_ui_cmp_exec_profile_id'
down_revision: Union[str, Sequence[str], None] = 'v41_ui_comparison_name_and_apply'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('ui_comparison_executions', sa.Column(
        'profile_id', sa.UUID(), nullable=True, comment='记录本次比对使用的容差规则模板ID',
    ))
    op.create_foreign_key(
        'fk_ui_comparison_executions_profile_id', 'ui_comparison_executions',
        'ui_comparison_profiles', ['profile_id'], ['id'], ondelete='SET NULL',
    )
    op.create_index(
        op.f('ix_ui_comparison_executions_profile_id'), 'ui_comparison_executions', ['profile_id'], unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f('ix_ui_comparison_executions_profile_id'), table_name='ui_comparison_executions')
    op.drop_constraint('fk_ui_comparison_executions_profile_id', 'ui_comparison_executions', type_='foreignkey')
    op.drop_column('ui_comparison_executions', 'profile_id')
