"""self_healing_attempts 加 is_batch 字段,区分"批量诊断"和"单独诊断"生成的记录

之前前端判断"批量诊断入口该展示哪条记录"只会简单取最近一条,导致批量诊断打开时可能
错误展示某一次单独诊断的结果(比如依次单独诊断了3.1和3.3,再点批量诊断,会错误地
只显示最后一次单独诊断的3.1结果)。根因是没有任何字段记录"这条诊断记录当初是通过
批量入口还是单独入口触发的",不能靠 target_step_ids 数组长度反推(单独诊断可能一次
选中多个步骤,批量诊断在只有1个失败时数组长度也可能是1,数量不能唯一确定范围)。

历史数据(本字段新增前已产生的记录)按 target_step_ids 长度>1 做一次性尽力回填,之后
新产生的记录一律由应用代码在创建时显式赋值,不再需要猜测。

Revision ID: v29_self_healing_is_batch
Revises: v28_self_healing
Create Date: 2026-07-15

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v29_self_healing_is_batch'
down_revision: Union[str, Sequence[str], None] = 'v28_self_healing'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text(
        "ALTER TABLE self_healing_attempts ADD COLUMN IF NOT EXISTS is_batch BOOLEAN NOT NULL DEFAULT false;"
    ))
    # 历史数据尽力回填:target_step_ids 数组长度>1 的,大概率是批量诊断产生的
    op.execute(sa.text(
        "UPDATE self_healing_attempts SET is_batch = true WHERE jsonb_array_length(target_step_ids) > 1;"
    ))


def downgrade() -> None:
    op.execute(sa.text("ALTER TABLE self_healing_attempts DROP COLUMN IF EXISTS is_batch;"))
