"""接口资产空间整改:新增 api_personal_folders 表,api_assets 增 space/folder_id/owner_id/source_asset_id,users 增 role。

Revision ID: v56_add_asset_space
Revises: v55_add_api_asset_remark
Create Date: 2026-10-28

"""
import uuid
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v56_add_asset_space'
down_revision: Union[str, Sequence[str], None] = 'v55_add_api_asset_remark'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('api_personal_folders',
    sa.Column('name', sa.String(length=100), nullable=False, comment='文件夹名称'),
    sa.Column('owner_id', sa.UUID(), nullable=False, comment='归属人ID'),
    sa.Column('parent_id', sa.UUID(), nullable=True, comment='父文件夹ID'),
    sa.Column('sort_order', sa.Integer(), nullable=False, server_default='0', comment='排序序号'),
    sa.Column('id', sa.UUID(), nullable=False, default=uuid.uuid4, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, server_default=sa.text("'00000000-0000-0000-0000-000000000000'::uuid"), comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.Column('is_deleted', sa.Boolean(), nullable=False, server_default=sa.false(), comment='是否已删除'),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
    sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['parent_id'], ['api_personal_folders.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_api_personal_folders_owner_id'), 'api_personal_folders', ['owner_id'], unique=False)

    op.add_column('api_assets', sa.Column('space', sa.String(length=20), nullable=False, server_default='baseline', comment='空间: baseline/dev/test'))

    op.add_column('api_assets', sa.Column('folder_id', sa.UUID(), nullable=True, comment='所属个人文件夹ID(仅开发空间)'))
    op.create_index(op.f('ix_api_assets_folder_id'), 'api_assets', ['folder_id'], unique=False)
    op.create_foreign_key(
        op.f('fk_api_assets_folder_id_api_personal_folders'),
        'api_assets', 'api_personal_folders',
        ['folder_id'], ['id'],
        ondelete='SET NULL',
    )

    op.add_column('api_assets', sa.Column('owner_id', sa.UUID(), nullable=True, comment='归属人ID(仅开发空间)'))
    op.create_index(op.f('ix_api_assets_owner_id'), 'api_assets', ['owner_id'], unique=False)
    op.create_foreign_key(
        op.f('fk_api_assets_owner_id_users'),
        'api_assets', 'users',
        ['owner_id'], ['id'],
        ondelete='SET NULL',
    )

    op.add_column('api_assets', sa.Column('source_asset_id', sa.UUID(), nullable=True, comment='来源资产ID'))
    op.create_foreign_key(
        op.f('fk_api_assets_source_asset_id_api_assets'),
        'api_assets', 'api_assets',
        ['source_asset_id'], ['id'],
        ondelete='SET NULL',
    )

    op.add_column('users', sa.Column('role', sa.String(length=20), nullable=True, comment='空间角色兜底: dev/test'))


def downgrade() -> None:
    op.drop_column('users', 'role')

    op.drop_constraint(op.f('fk_api_assets_source_asset_id_api_assets'), 'api_assets', type_='foreignkey')
    op.drop_column('api_assets', 'source_asset_id')

    op.drop_constraint(op.f('fk_api_assets_owner_id_users'), 'api_assets', type_='foreignkey')
    op.drop_index(op.f('ix_api_assets_owner_id'), table_name='api_assets')
    op.drop_column('api_assets', 'owner_id')

    op.drop_constraint(op.f('fk_api_assets_folder_id_api_personal_folders'), 'api_assets', type_='foreignkey')
    op.drop_index(op.f('ix_api_assets_folder_id'), table_name='api_assets')
    op.drop_column('api_assets', 'folder_id')

    op.drop_column('api_assets', 'space')

    op.drop_index(op.f('ix_api_personal_folders_owner_id'), table_name='api_personal_folders')
    op.drop_table('api_personal_folders')
