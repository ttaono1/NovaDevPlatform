"""接口服务树:新增 api_services 表,并给 api_assets 补 service_id 外键。

接口模块(api_modules)是按项目隔离的,但接口服务是全局共享的一棵目录树,
用于把接口资产按"服务"维度归类;api_assets 新增 service_id 指向 api_services,
删除服务时置空(SET NULL),不连带删除资产。

Revision ID: v49_add_api_service
Revises: v48_ai_model_global_default
Create Date: 2026-10-15

"""
import uuid
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v49_add_api_service'
down_revision: Union[str, Sequence[str], None] = 'v48_ai_model_global_default'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('api_services',
    sa.Column('name', sa.String(length=100), nullable=False, comment='服务名称'),
    sa.Column('parent_id', sa.UUID(), nullable=True, comment='父服务ID'),
    sa.Column('sort_order', sa.Integer(), nullable=False, server_default='0', comment='排序序号'),
    sa.Column('id', sa.UUID(), nullable=False, default=uuid.uuid4, comment='主键 ID'),
    sa.Column('tenant_id', sa.UUID(), nullable=False, server_default=sa.text("'00000000-0000-0000-0000-000000000000'::uuid"), comment='租户 ID (多租户隔离约束)'),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
    sa.Column('is_deleted', sa.Boolean(), nullable=False, server_default=sa.false(), comment='是否已删除'),
    sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True, comment='删除时间'),
    sa.ForeignKeyConstraint(['parent_id'], ['api_services.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )

    op.add_column('api_assets', sa.Column('service_id', sa.UUID(), nullable=True, comment='所属服务ID'))
    op.create_index(op.f('ix_api_assets_service_id'), 'api_assets', ['service_id'], unique=False)
    op.create_foreign_key(
        op.f('fk_api_assets_service_id_api_services'),
        'api_assets', 'api_services',
        ['service_id'], ['id'],
        ondelete='SET NULL',
    )


def downgrade() -> None:
    op.drop_constraint(op.f('fk_api_assets_service_id_api_services'), 'api_assets', type_='foreignkey')
    op.drop_index(op.f('ix_api_assets_service_id'), table_name='api_assets')
    op.drop_column('api_assets', 'service_id')
    op.drop_table('api_services')
