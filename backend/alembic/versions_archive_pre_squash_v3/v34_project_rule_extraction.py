"""新建 project_rule_extraction_attempts 表,把"AI解析项目公共规范文档"改成异步

之前是同步接口,前端提交后要一直等LLM调用返回,容易撞上axios默认30s超时,弹窗关不掉。
跟自愈诊断/AI报告分析同一套改法:提交后立即建一条 status='pending' 的占位记录,
真正的AI调用放后台任务里做,前端轮询这张表。

Revision ID: v34_project_rule_extraction
Revises: v33_test_files
Create Date: 2026-07-15

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v34_project_rule_extraction'
down_revision: Union[str, Sequence[str], None] = 'v33_test_files'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS project_rule_extraction_attempts (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            project_id UUID,
            status VARCHAR(20) NOT NULL DEFAULT 'pending',
            result_json JSONB,
            error_message TEXT
        );
    """))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_project_rule_extraction_attempts_project_id ON project_rule_extraction_attempts (project_id);"
    ))


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS project_rule_extraction_attempts;"))
