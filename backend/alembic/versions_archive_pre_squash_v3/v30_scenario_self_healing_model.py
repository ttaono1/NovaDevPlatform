"""test_scenarios 加 self_healing_model_id/self_healing_prompt_content,场景级绑定自愈用的AI模型和提示词

之前自动触发自愈依赖一个全局的"默认生成模型"(AIModelConfig.is_default_generate),
但这个开关经常没人设置,导致"场景开了自愈,执行失败了,却因为没有默认模型被静默跳过
自动诊断"这种半吊子状态,用户在界面上完全看不出来发生了什么(只在后台日志打印一行)。

改为场景级显式绑定:开启 enable_self_healing 时必须同时选定 self_healing_model_id,
把"要不要用AI"和"用哪个模型"绑在一起配置,从源头上杜绝这种状态,不再依赖容易被忽略
的全局默认值。self_healing_prompt_content 是可选的场景级自定义提示词(不填就跟随
系统默认模板)。

Revision ID: v30_scenario_self_healing_model
Revises: v29_self_healing_is_batch
Create Date: 2026-07-15

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v30_scenario_self_healing_model'
down_revision: Union[str, Sequence[str], None] = 'v29_self_healing_is_batch'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text(
        "ALTER TABLE test_scenarios ADD COLUMN IF NOT EXISTS self_healing_model_id UUID "
        "REFERENCES ai_model_configs(id) ON DELETE SET NULL;"
    ))
    op.execute(sa.text(
        "ALTER TABLE test_scenarios ADD COLUMN IF NOT EXISTS self_healing_prompt_content TEXT;"
    ))
    # 存量场景如果之前已经开了自愈但没有可用的模型绑定,先关掉开关,避免继续在"开启但
    # 未绑定模型"这种非法状态里——用户需要的话可以重新进场景设置里选好模型再打开
    op.execute(sa.text(
        "UPDATE test_scenarios SET enable_self_healing = false "
        "WHERE enable_self_healing = true AND self_healing_model_id IS NULL;"
    ))


def downgrade() -> None:
    op.execute(sa.text("ALTER TABLE test_scenarios DROP COLUMN IF EXISTS self_healing_prompt_content;"))
    op.execute(sa.text("ALTER TABLE test_scenarios DROP COLUMN IF EXISTS self_healing_model_id;"))
