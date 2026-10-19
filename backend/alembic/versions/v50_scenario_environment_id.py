"""测试场景:新增 environment_id 列,支持场景自配执行环境。

场景可以绑定一个执行环境;不配则执行时回退到顶部激活环境。
删除环境时置空(SET NULL),不连带删除场景。

Revision ID: v50_scenario_environment_id
Revises: v49_add_api_service
Create Date: 2026-10-18

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v50_scenario_environment_id'
down_revision: Union[str, Sequence[str], None] = 'v49_add_api_service'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('test_scenarios', sa.Column('environment_id', sa.UUID(), nullable=True, comment='执行环境 ID'))
    op.create_index(op.f('ix_test_scenarios_environment_id'), 'test_scenarios', ['environment_id'], unique=False)
    op.create_foreign_key(
        op.f('fk_test_scenarios_environment_id_environments'),
        'test_scenarios', 'environments',
        ['environment_id'], ['id'],
        ondelete='SET NULL',
    )


def downgrade() -> None:
    op.drop_constraint(op.f('fk_test_scenarios_environment_id_environments'), 'test_scenarios', type_='foreignkey')
    op.drop_index(op.f('ix_test_scenarios_environment_id'), table_name='test_scenarios')
    op.drop_column('test_scenarios', 'environment_id')
