"""审计缺口补充：新增 ui_devices 表（移动端物理设备注册表），test_executions 补
platform/device_id 两列。

之前设备连接信息（Android UDID / iOS WDA 地址）只能靠 Worker 自己 .env 里配一个固定值，
没有统一管理入口，也没法支持"一个 Worker 管理多台设备、按需分配"，是审计发现的真实缺口。
跟 UIAgentInstance/AgentInfo 是同一套"DB 持久化 + Redis 实时状态"配对模式：这张表只是
注册表（静态信息），实时占用状态在 Redis 里（见 agent_service.py 的设备占用方法）。

# Revision ID: v46_ui_device_fields
Revises: v45_ui_model_family_rules
Create Date: 2026-07-30

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'v46_ui_device_fields'
down_revision: Union[str, Sequence[str], None] = 'v45_ui_model_family_rules'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not inspector.has_table('ui_devices'):
        op.create_table(
            'ui_devices',
            sa.Column('name', sa.String(length=200), nullable=False, comment='设备显示名'),
            sa.Column('platform', sa.String(length=20), nullable=False, comment='android/ios'),
            sa.Column('identifier', sa.String(length=200), nullable=False, comment='连接标识：Android 是 UDID，iOS 是 wda_host:wda_port，仅用于展示/去重'),
            sa.Column('config', postgresql.JSONB(astext_type=sa.Text()), nullable=False, comment='实际连接参数：Android {udid}，iOS {wda_host, wda_port}'),
            sa.Column('agent_id', sa.String(length=64), nullable=False, comment='这台设备归属哪个 Agent 管理（不建外键，跟 UIAgentInstance.agent_id 同值域）'),
            sa.Column('concurrency_limit', sa.Integer(), nullable=False, server_default='1', comment='同时最多支持几个执行占用，移动端物理设备默认 1'),
            sa.Column('is_enabled', sa.Boolean(), nullable=False, server_default='true', comment='是否启用，禁用后不会被调度选中'),
            sa.Column('id', sa.UUID(), nullable=False, comment='主键 ID'),
            sa.Column('tenant_id', sa.UUID(), nullable=False, comment='租户 ID (多租户隔离约束)'),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='创建时间'),
            sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('CURRENT_TIMESTAMP'), nullable=False, comment='更新时间'),
            sa.PrimaryKeyConstraint('id'),
        )

    existing_columns = [col['name'] for col in inspector.get_columns('test_executions')]
    if 'platform' not in existing_columns:
        op.add_column('test_executions', sa.Column(
            'platform', sa.String(length=20), nullable=True,
            comment='执行平台快照：web/android/ios，来自 TestScenario.platform，仅 UI 自动化场景有意义',
        ))
    if 'device_id' not in existing_columns:
        op.add_column('test_executions', sa.Column(
            'device_id', sa.UUID(), nullable=True,
            comment='实际使用的设备 ID（对应 ui_devices.id，不建外键）',
        ))


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    existing_columns = [col['name'] for col in inspector.get_columns('test_executions')]
    if 'device_id' in existing_columns:
        op.drop_column('test_executions', 'device_id')
    if 'platform' in existing_columns:
        op.drop_column('test_executions', 'platform')

    if inspector.has_table('ui_devices'):
        op.drop_table('ui_devices')
