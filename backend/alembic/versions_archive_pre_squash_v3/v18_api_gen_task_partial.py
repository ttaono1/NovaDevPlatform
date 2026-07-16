"""api_generation_tasks.status 加 PARTIAL(部分成功)

任务里选了多个接口时,现在只要有一个接口生成成功,整个任务就被标成
COMPLETED,哪怕其它接口全部失败(比如AI没返回可解析结果)——用户会看到
"已完成"却发现漏了几个接口的用例,还得展开详情才能发现,任务列表本身
不会提示。加一个 PARTIAL 状态,只要有接口失败就不再冒充"已完成"。

Revision ID: v18_api_gen_task_partial
Revises: v17_gen_rule_is_public
Create Date: 2026-07-13

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v18_api_gen_task_partial'
down_revision: Union[str, Sequence[str], None] = 'v17_gen_rule_is_public'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 真实bug复盘：这里原来只有下面这句 ALTER TYPE，默认这个枚举类型已经存在——但
    # v7_api_generation_closed_loop.py 建 api_generation_tasks 表时 status 列用的是
    # 普通 VARCHAR(20)，从来没有任何迁移真正 CREATE TYPE 过这个枚举类型（模型代码里虽然
    # 声明了 SQLEnum(ApiGenerationTaskStatus, name="api_generation_task_status_kw")，
    # 但迁移历史跟模型定义在这里对不上）。在一个真正全新的空库上从头跑
    # alembic upgrade head 会在这一步直接报错「type ... does not exist」，后面 v19~v36
    # 全部迁移不上——这正是"单跑 alembic upgrade head 表结构不全"的真实原因之一。
    # 先补一个"类型不存在才创建"的判断，对已经在跑的环境（这一列现在其实还是 varchar，
    # 根本没用到这个类型）完全无影响，只是多建一个当前没人用的枚举类型；对全新部署来说
    # 这一步能让链条继续往下走。
    op.execute(sa.text("""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'api_generation_task_status_kw') THEN
                CREATE TYPE api_generation_task_status_kw AS ENUM ('pending', 'running', 'completed', 'failed');
            END IF;
        END$$;
    """))
    op.execute(sa.text("ALTER TYPE api_generation_task_status_kw ADD VALUE IF NOT EXISTS 'PARTIAL';"))


def downgrade() -> None:
    # Postgres 不支持直接删除枚举值,降级只能靠重建类型,这里不做(风险高于收益)
    pass
