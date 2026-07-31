"""UI 自动化多端测试一期：test_scenarios 补 platform/device_requirement/
app_launch_policy 三列，新增 ui_agent_instances 表（Agent 持久化注册记录）。

platform 默认 'web'，一期只用得到这一个值；device_requirement/app_launch_policy
均可空，二期移动端接入时才真正使用，这里先建好字段避免二期再迁移一次。

Revision ID: v44_ui_automation_agent
Revises: v43_add_webtmux_project_id
Create Date: 2026-07-29

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'v44_ui_automation_agent'
down_revision: Union[str, Sequence[str], None] = 'v43_add_webtmux_project_id'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    
    existing_columns = [col['name'] for col in inspector.get_columns('test_scenarios')]
    
    if 'platform' not in existing_columns:
        op.add_column('test_scenarios', sa.Column(
            'platform', sa.String(length=20), nullable=False, server_default='web',
            comment='UI 场景执行平台: web/android/ios，仅 category=ui 时有意义',
        ))
    if 'device_requirement' not in existing_columns:
        op.add_column('test_scenarios', sa.Column(
            'device_requirement', postgresql.JSONB(astext_type=sa.Text()), nullable=True,
            comment='设备需求: 留空=自动分配任意空闲 Agent，非空则指定设备/Agent 特征',
        ))
    if 'app_launch_policy' not in existing_columns:
        op.add_column('test_scenarios', sa.Column(
            'app_launch_policy', postgresql.JSONB(astext_type=sa.Text()), nullable=True,
            comment='移动端 App 初始化策略(reset_mode/app_install_url 等)，一期(Web-only)不使用',
        ))

    if not inspector.has_table('ui_agent_instances'):
        op.create_table(
            'ui_agent_instances',
            sa.Column('agent_id', sa.String(length=64), nullable=False, comment='Agent 唯一标识（与 Redis AgentInfo.agent_id 对应）'),
            sa.Column('name', sa.String(length=200), nullable=False, comment='Agent 名称'),
            sa.Column('agent_type', sa.String(length=20), nullable=False, server_default='ui', comment='Agent 类型: api/ui/load/sandbox'),
            sa.Column('host', sa.String(length=200), nullable=False, comment='Worker 主机地址'),
            sa.Column('capabilities', postgresql.JSONB(astext_type=sa.Text()), nullable=True, comment="支持的平台/能力标签列表，如 ['web']"),
            sa.Column('max_tasks', sa.Integer(), nullable=False, comment='最大并发任务数'),
            sa.Column('current_tasks', sa.Integer(), nullable=False, comment='当前执行中的任务数（心跳快照，非实时）'),
            sa.Column('is_online', sa.Boolean(), nullable=False, server_default='false', comment='最近一次心跳是否判定在线'),
            sa.Column('last_heartbeat_at', sa.DateTime(timezone=True), nullable=True, comment='最后一次心跳时间'),
            sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
            sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
            sa.PrimaryKeyConstraint('id'),
        )
        op.create_index(op.f('ix_ui_agent_instances_agent_id'), 'ui_agent_instances', ['agent_id'], unique=True)


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    
    if inspector.has_table('ui_agent_instances'):
        op.drop_index(op.f('ix_ui_agent_instances_agent_id'), table_name='ui_agent_instances')
        op.drop_table('ui_agent_instances')

    existing_columns = [col['name'] for col in inspector.get_columns('test_scenarios')]
    if 'app_launch_policy' in existing_columns:
        op.drop_column('test_scenarios', 'app_launch_policy')
    if 'device_requirement' in existing_columns:
        op.drop_column('test_scenarios', 'device_requirement')
    if 'platform' in existing_columns:
        op.drop_column('test_scenarios', 'platform')

