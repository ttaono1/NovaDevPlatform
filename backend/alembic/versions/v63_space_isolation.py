"""三空间隔离推广到 环境变量 / 测试场景 / 测试计划。

见 需求文档/接口测试_场景计划环境隔离方案.md 第九节。

结构变更:
- environments            + space(String20, 默认 baseline) + owner_id(FK users, SET NULL)
                          + 全局环境唯一性部分索引(baseline/test 每空间 1 个, dev 每人 1 个)
- environment_variables   + is_encrypted(Bool, 默认 false)
- test_scenarios          + owner_id + source_scenario_id(自引用溯源)
- test_plans              + owner_id + source_plan_id(自引用溯源)

存量数据:
- 场景/计划 owner_id 回填 created_by_id;
- 所有存量环境归 baseline;
- 只被 test 空间场景/计划(及其定时任务)引用的环境 → 改归 test;
  同时被 baseline 与 test 引用的环境 → 克隆一份到 test(变量/认证配置/证书一起),
  test 侧引用改指向克隆体,避免迁移后出现「场景与环境不同空间」;
- 存量全局环境归 baseline(多于 1 个时只保留最早的那个为全局);
- test 空间按 baseline 全局环境克隆一个自己的全局环境(变量照搬,保证 test 执行行为不变);
- dev 空间全局环境不在迁移里建,首次访问时惰性创建。

Revision ID: v63_space_isolation
Revises: v62_add_env_variable_sort_order
Create Date: 2026-11-10

"""
import uuid
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision: str = 'v63_space_isolation'
down_revision: Union[str, Sequence[str], None] = 'v62_add_env_variable_sort_order'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _clone_environment(conn, env_id, target_space: str, name: str | None = None, is_global: bool | None = None):
    """在 SQL 层克隆一个环境(含变量/证书),返回新环境 id。"""
    new_id = uuid.uuid4()
    conn.execute(sa.text("""
        INSERT INTO environments (id, tenant_id, name, description, is_active, is_global, project_id,
                                  auth_config, space, owner_id, is_deleted, created_at, updated_at)
        SELECT :new_id, tenant_id, COALESCE(:name, name), description, is_active,
               COALESCE(:is_global, is_global), project_id, auth_config, :space, NULL, false, now(), now()
        FROM environments WHERE id = :src
    """), {"new_id": new_id, "name": name, "is_global": is_global, "space": target_space, "src": env_id})
    conn.execute(sa.text("""
        INSERT INTO environment_variables (id, tenant_id, environment_id, key, value, description,
                                           sort_order, is_encrypted, created_at, updated_at)
        SELECT gen_random_uuid(), tenant_id, :new_id, key, value, description, sort_order, is_encrypted, now(), now()
        FROM environment_variables WHERE environment_id = :src
    """), {"new_id": new_id, "src": env_id})
    conn.execute(sa.text("""
        INSERT INTO environment_certificates (id, tenant_id, environment_id, variable_key, filename, content,
                                              is_default, is_deleted, created_at, updated_at)
        SELECT gen_random_uuid(), tenant_id, :new_id, variable_key, filename, content, is_default, false, now(), now()
        FROM environment_certificates WHERE environment_id = :src AND is_deleted = false
    """), {"new_id": new_id, "src": env_id})
    return new_id


def upgrade() -> None:
    # ---------- 1. 结构 ----------
    op.add_column('environments', sa.Column(
        'space', sa.String(20), nullable=False, server_default='baseline', comment='空间: baseline/dev/test'))
    op.add_column('environments', sa.Column(
        'owner_id', UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True,
        comment='归属人ID(dev 空间=个人环境归属人;baseline/test 为空)'))
    op.create_index('ix_environments_owner_id', 'environments', ['owner_id'])

    op.add_column('environment_variables', sa.Column(
        'is_encrypted', sa.Boolean(), nullable=False, server_default=sa.text('false'),
        comment='是否加密(接口层脱敏打码)'))

    op.add_column('test_scenarios', sa.Column(
        'owner_id', UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True,
        comment='归属人ID(dev 空间=个人场景归属人)'))
    op.add_column('test_scenarios', sa.Column(
        'source_scenario_id', UUID(as_uuid=True), sa.ForeignKey('test_scenarios.id', ondelete='SET NULL'),
        nullable=True, comment='来源场景ID(baseline↔test 拷贝/合入溯源)'))
    op.create_index('ix_test_scenarios_owner_id', 'test_scenarios', ['owner_id'])

    op.add_column('test_plans', sa.Column(
        'owner_id', UUID(as_uuid=True), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True,
        comment='归属人ID(dev 空间=个人计划归属人)'))
    op.add_column('test_plans', sa.Column(
        'source_plan_id', UUID(as_uuid=True), sa.ForeignKey('test_plans.id', ondelete='SET NULL'),
        nullable=True, comment='来源计划ID(baseline↔test 拷贝/合入溯源)'))
    op.create_index('ix_test_plans_owner_id', 'test_plans', ['owner_id'])

    conn = op.get_bind()

    # ---------- 2. 场景/计划 owner 回填 ----------
    conn.execute(sa.text("UPDATE test_scenarios SET owner_id = created_by_id WHERE owner_id IS NULL"))
    conn.execute(sa.text("UPDATE test_plans SET owner_id = created_by_id WHERE owner_id IS NULL"))

    # ---------- 3. 被 test 空间引用的环境归属 ----------
    # 每个环境被哪些空间引用(场景 / 计划 / 计划的定时任务)
    rows = conn.execute(sa.text("""
        SELECT environment_id AS env_id, space FROM test_scenarios
         WHERE environment_id IS NOT NULL AND is_deleted = false
        UNION
        SELECT environment_id, space FROM test_plans
         WHERE environment_id IS NOT NULL AND is_deleted = false
        UNION
        SELECT st.environment_id, p.space FROM scheduled_tasks st JOIN test_plans p ON p.id = st.plan_id
         WHERE st.environment_id IS NOT NULL
    """)).fetchall()
    env_spaces: dict = {}
    for env_id, space in rows:
        env_spaces.setdefault(env_id, set()).add(space)

    for env_id, spaces in env_spaces.items():
        if "test" not in spaces:
            continue
        if spaces == {"test"}:
            conn.execute(sa.text("UPDATE environments SET space = 'test' WHERE id = :id"), {"id": env_id})
            continue
        # 同时被 baseline 与 test 引用:克隆一份给 test 侧
        new_id = _clone_environment(conn, env_id, "test")
        conn.execute(sa.text(
            "UPDATE test_scenarios SET environment_id = :new WHERE environment_id = :old AND space = 'test'"),
            {"new": new_id, "old": env_id})
        conn.execute(sa.text(
            "UPDATE test_plans SET environment_id = :new WHERE environment_id = :old AND space = 'test'"),
            {"new": new_id, "old": env_id})
        conn.execute(sa.text("""
            UPDATE scheduled_tasks st SET environment_id = :new
              FROM test_plans p
             WHERE p.id = st.plan_id AND st.environment_id = :old AND p.space = 'test'
        """), {"new": new_id, "old": env_id})

    # ---------- 4. 全局环境:baseline 只保留最早的一个 ----------
    globals_ = conn.execute(sa.text("""
        SELECT id FROM environments
         WHERE is_global = true AND is_deleted = false
         ORDER BY created_at ASC
    """)).fetchall()
    baseline_global_id = None
    for idx, (gid,) in enumerate(globals_):
        if idx == 0:
            baseline_global_id = gid
            conn.execute(sa.text(
                "UPDATE environments SET space = 'baseline', owner_id = NULL WHERE id = :id"), {"id": gid})
        else:
            conn.execute(sa.text("UPDATE environments SET is_global = false WHERE id = :id"), {"id": gid})

    # ---------- 5. test 空间全局环境 ----------
    if baseline_global_id is not None:
        _clone_environment(conn, baseline_global_id, "test", is_global=True)

    # ---------- 6. 全局环境唯一性 ----------
    op.create_index(
        'uq_environments_global_shared_space', 'environments', ['space'], unique=True,
        postgresql_where=sa.text("is_global AND owner_id IS NULL AND NOT is_deleted"),
    )
    op.create_index(
        'uq_environments_global_dev_owner', 'environments', ['owner_id'], unique=True,
        postgresql_where=sa.text("is_global AND space = 'dev' AND NOT is_deleted"),
    )


def downgrade() -> None:
    op.drop_index('uq_environments_global_dev_owner', table_name='environments')
    op.drop_index('uq_environments_global_shared_space', table_name='environments')

    op.drop_index('ix_test_plans_owner_id', table_name='test_plans')
    op.drop_column('test_plans', 'source_plan_id')
    op.drop_column('test_plans', 'owner_id')

    op.drop_index('ix_test_scenarios_owner_id', table_name='test_scenarios')
    op.drop_column('test_scenarios', 'source_scenario_id')
    op.drop_column('test_scenarios', 'owner_id')

    op.drop_column('environment_variables', 'is_encrypted')

    op.drop_index('ix_environments_owner_id', table_name='environments')
    op.drop_column('environments', 'owner_id')
    op.drop_column('environments', 'space')

