"""self_healing_attempts 加 merged_step_ids 字段,支持批量诊断里逐条合并

之前 /approve 端点一调用就把整个 attempt.status 置为 applied 并硬拒绝第二次调用
("该尝试已经合并过"),导致批量诊断出多个失败步骤的补丁时,用户只能一次性提交全部
step_overrides 合并("全部合并"),没法先合并已经调试试跑通过的那一条、把还没修好的
留到下一轮再处理——用户实测反馈:单独诊断某个用例、编辑补丁调试通过后,发现除了
"全部合并"没有"合并此条"的入口。

新增 merged_step_ids 记录已经单独合并进 TestStep 的 step_id 列表。当这个集合覆盖了
patch_json.diagnoses 里所有带补丁(d.patch 非空)的目标 step_id 时,status 才置为
applied;否则是 partially_applied,允许继续对剩下的 step_id 调用 /approve。

Revision ID: v31_self_healing_merged_steps
Revises: v30_scenario_self_healing_model
Create Date: 2026-07-15

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v31_self_healing_merged_steps'
down_revision: Union[str, Sequence[str], None] = 'v30_scenario_self_healing_model'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text(
        "ALTER TABLE self_healing_attempts ADD COLUMN IF NOT EXISTS merged_step_ids JSONB NOT NULL DEFAULT '[]'::jsonb;"
    ))
    # 历史数据回填:已经是 applied 状态的尝试,视为其所有目标step都已合并过
    op.execute(sa.text(
        "UPDATE self_healing_attempts SET merged_step_ids = target_step_ids WHERE status = 'applied';"
    ))


def downgrade() -> None:
    op.execute(sa.text("ALTER TABLE self_healing_attempts DROP COLUMN IF EXISTS merged_step_ids;"))
