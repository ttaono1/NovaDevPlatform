"""空间整改与开发空间默认文件夹支持 (合并 v57-v59)

- test_scenarios、test_plans 增加 space 列 (baseline/test)
- api_personal_folders 增加 is_default 列，并建立每个用户最多一个默认文件夹的部分唯一索引

Revision ID: v59_folder_default_unique
Revises: v56_add_asset_space
Create Date: 2026-10-29

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v59_folder_default_unique'
down_revision: Union[str, Sequence[str], None] = 'v56_add_asset_space'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. 场景/计划空间支持 (原 v57)
    op.add_column('test_scenarios', sa.Column('space', sa.String(length=20), nullable=False, server_default='baseline', comment='空间: baseline/test'))
    op.add_column('test_plans', sa.Column('space', sa.String(length=20), nullable=False, server_default='baseline', comment='空间: baseline/test'))

    # 2. 个人文件夹默认标记 (原 v58)
    op.add_column('api_personal_folders', sa.Column('is_default', sa.Boolean(), nullable=False, server_default=sa.false(), comment='是否默认文件夹'))

    # 3. 历史并发重复默认文件夹收敛与部分唯一索引约束 (原 v59)
    op.execute(
        """
        UPDATE api_personal_folders f
        SET is_default = false
        FROM (
            SELECT id,
                   ROW_NUMBER() OVER (PARTITION BY owner_id ORDER BY created_at ASC, id ASC) AS rn
            FROM api_personal_folders
            WHERE is_default = true
        ) d
        WHERE f.id = d.id AND d.rn > 1
        """
    )
    op.create_index(
        'uq_api_personal_folders_default_owner',
        'api_personal_folders',
        ['owner_id'],
        unique=True,
        postgresql_where='is_default',
    )


def downgrade() -> None:
    op.drop_index('uq_api_personal_folders_default_owner', table_name='api_personal_folders')
    op.drop_column('api_personal_folders', 'is_default')
    op.drop_column('test_plans', 'space')
    op.drop_column('test_scenarios', 'space')
