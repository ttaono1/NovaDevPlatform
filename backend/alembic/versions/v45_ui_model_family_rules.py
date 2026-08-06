"""新增 ui_model_family_rules 表：模型名 -> Midscene MIDSCENE_MODEL_FAMILY 的匹配规则。

之前 MIDSCENE_MODEL_FAMILY 只能在 ui-worker/.env 里配一个固定值，换个模型就要手动同步
改配置重启 Worker，体验很差；试过把这个值挂到 AIModelConfig 表 + 前端固定下拉，又被指出
"下拉选项写死了，以后加新模型还是要改代码"。最终方案：做成一张独立的、用户可在"自动化
用例管理"页面自行增删改的匹配规则表（关键字包含匹配 + 优先级）。

这个迁移只建表，不塞初始数据——预置的常见家族值走 app/core/init_db.py::init_data()
在应用启动时幂等 seed（跟这个仓库里权限列表/内置提示词的种子数据是同一套惯例），
不用 Alembic 迁移脚本插数据。

Revision ID: v45_ui_model_family_rules
Revises: v44_ui_automation_agent
Create Date: 2026-07-29

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v45_ui_model_family_rules'
down_revision: Union[str, Sequence[str], None] = 'v44_ui_automation_agent'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if inspector.has_table('ui_model_family_rules'):
        return

    op.create_table(
        'ui_model_family_rules',
        sa.Column('keyword', sa.String(length=100), nullable=False, comment="匹配关键字：模型名（不区分大小写）包含这个字符串就命中"),
        sa.Column('model_family', sa.String(length=50), nullable=False, comment='命中后下发给 Worker 的 MIDSCENE_MODEL_FAMILY 值'),
        sa.Column('order_index', sa.Integer(), nullable=False, server_default='0', comment='匹配优先级，数值小的先匹配'),
        sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
        sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
        sa.PrimaryKeyConstraint('id'),
    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if inspector.has_table('ui_model_family_rules'):
        op.drop_table('ui_model_family_rules')
