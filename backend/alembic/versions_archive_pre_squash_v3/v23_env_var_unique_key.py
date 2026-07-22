"""environment_variables 加 (environment_id, key) 唯一约束

"重新生成Token"(POST /environments/{id}/generate-token)之前是"先查有没有同名变量,
没有就插入"的读-判断-写模式,没有唯一约束兜底——两次几乎同时的生成Token请求(比如手快连点两下,
或调试页/场景执行都各自触发了一次)可能都在对方提交前查到"不存在",各自都插入了一行,
导致同一个环境里出现两条同名变量(比如两条 auth_token)。加唯一约束后配合原子 upsert 才能
彻底避免这个竞态,而不是仅靠应用层判断。

Revision ID: v23_env_var_unique_key
Revises: v22_api_gen_task_concurrency
Create Date: 2026-07-14

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v23_env_var_unique_key'
down_revision: Union[str, Sequence[str], None] = 'v22_api_gen_task_concurrency'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 先按 (environment_id, key) 去重,只保留每组里最新的一条(updated_at 最大),
    # 避免历史遗留的重复行导致加唯一约束失败
    op.execute(sa.text("""
        DELETE FROM environment_variables a
        USING environment_variables b
        WHERE a.environment_id = b.environment_id
          AND a.key = b.key
          AND (a.updated_at, a.id) < (b.updated_at, b.id);
    """))
    op.execute(sa.text(
        "ALTER TABLE environment_variables "
        "ADD CONSTRAINT uq_environment_variables_env_key UNIQUE (environment_id, key);"
    ))


def downgrade() -> None:
    op.execute(sa.text(
        "ALTER TABLE environment_variables DROP CONSTRAINT IF EXISTS uq_environment_variables_env_key;"
    ))
