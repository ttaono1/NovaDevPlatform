"""新建 test_files 表,支持接口测试的 multipart/form-data 文件上传

上传的文件存本地磁盘(backend/storage/api_test_files/),这张表只存元数据+路径引用。
执行器(runners.py)按 step_config.body_files 里的 file_id 在运行时查这张表读字节,
跟证书(Certificate)按id查库解析的模式一致。

Revision ID: v33_test_files
Revises: v32_prompt_category
Create Date: 2026-07-15

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'v33_test_files'
down_revision: Union[str, Sequence[str], None] = 'v32_prompt_category'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text("""
        CREATE TABLE IF NOT EXISTS test_files (
            id UUID PRIMARY KEY,
            tenant_id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT now(),
            name VARCHAR(200) NOT NULL,
            filename VARCHAR(255) NOT NULL,
            file_path VARCHAR(500) NOT NULL,
            file_size INTEGER NOT NULL,
            content_type VARCHAR(100),
            project_id UUID REFERENCES projects(id) ON DELETE CASCADE
        );
    """))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_test_files_project_id ON test_files (project_id);"
    ))


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS test_files;"))
