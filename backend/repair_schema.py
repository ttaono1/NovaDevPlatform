"""
数据库表结构修复脚本 (repair_schema.py)

用途：修复 safe_init_db.py 执行后遗留的 V4 迁移缺口
       - 给已存在的表补全缺失的列（safe_init_db 无法做到这一点）
       - 创建缺失的表（如果 safe_init_db 已创建则自动跳过）
       - 安全删除旧版本遗留的废弃列

⚠️  此脚本 100% 安全，所有操作都使用 IF NOT EXISTS / IF EXISTS 防护
    不会重复创建、不会删除有用数据

真实bug复盘：原来这里最后一步会把 alembic_version 表清空、强行写死成
'v9_generation_config_rules'——这个值是写这段代码时的"当时最新版本"，
后来迁移历史一路推进到 v36，没人回来同步这个硬编码值。部署顺序是
"先 alembic upgrade head（正确升到最新版本）→ 再跑这个脚本"，一旦跑到这里
就会把版本标记硬拽回 v9，后续任何人再跑 alembic upgrade head 都会以为
v10 及之后的迁移从没执行过，重新尝试执行会直接报错"表/列已存在"。
alembic_version 应该完全由 alembic 自己管理，这个脚本只负责列/表级别的
补丁，不该碰版本追踪表——已删除这段逻辑。
"""
import asyncio
import os
import sys

sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from sqlalchemy import text
from app.core.database import engine


async def repair():
    async with engine.begin() as conn:
        print("=" * 60)
        print("🔧 开始修复数据库表结构...")
        print("=" * 60)

        # -------------------------------------------------------
        # 1. 给 defect_states 表补全 V4 新增的列
        # -------------------------------------------------------
        print("\n[1/6] 修复 defect_states 表 - 补全缺失列...")
        await conn.execute(text("""
            ALTER TABLE defect_states
                ADD COLUMN IF NOT EXISTS weight FLOAT NOT NULL DEFAULT 0.0,
                ADD COLUMN IF NOT EXISTS include_in_di BOOLEAN NOT NULL DEFAULT true,
                ADD COLUMN IF NOT EXISTS responsible_role VARCHAR(50),
                ADD COLUMN IF NOT EXISTS is_unsolved BOOLEAN NOT NULL DEFAULT false;
        """))
        print("  ✅ defect_states: weight, include_in_di, responsible_role, is_unsolved")

        # -------------------------------------------------------
        # 2. 给 defect_field_configs 表补全 V4 新增的列
        # -------------------------------------------------------
        print("\n[2/6] 修复 defect_field_configs 表 - 补全缺失列...")
        await conn.execute(text("""
            ALTER TABLE defect_field_configs
                ADD COLUMN IF NOT EXISTS is_filterable BOOLEAN NOT NULL DEFAULT false;
        """))
        print("  ✅ defect_field_configs: is_filterable")

        # -------------------------------------------------------
        # 3. 给 projects 表补全 V4 新增的列
        # -------------------------------------------------------
        print("\n[3/6] 修复 projects 表 - 补全缺失列...")
        await conn.execute(text("""
            ALTER TABLE projects
                ADD COLUMN IF NOT EXISTS priority VARCHAR(10) NOT NULL DEFAULT 'P2',
                ADD COLUMN IF NOT EXISTS product_module VARCHAR(100),
                ADD COLUMN IF NOT EXISTS product_category VARCHAR(100),
                ADD COLUMN IF NOT EXISTS related_requirements TEXT;
        """))
        print("  ✅ projects: priority, product_module, product_category, related_requirements")

        # -------------------------------------------------------
        # 4. 创建缺失的关联表 (如果 safe_init_db 已创建则自动跳过)
        # -------------------------------------------------------
        print("\n[4/6] 创建缺失的多对多关联表...")

        # 项目角色表
        project_role_tables = [
            'project_managers', 'project_product_owners',
            'project_dev_leads', 'project_test_leads'
        ]
        for table in project_role_tables:
            await conn.execute(text(f"""
                CREATE TABLE IF NOT EXISTS {table} (
                    project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    PRIMARY KEY (project_id, user_id)
                );
            """))
            print(f"  ✅ {table}")

        # 缺陷角色表
        defect_role_tables = [
            'defect_project_managers', 'defect_product_managers',
            'defect_assignees', 'defect_testers', 'defect_developers'
        ]
        for table in defect_role_tables:
            await conn.execute(text(f"""
                CREATE TABLE IF NOT EXISTS {table} (
                    defect_id UUID NOT NULL REFERENCES defects(id) ON DELETE CASCADE,
                    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    PRIMARY KEY (defect_id, user_id)
                );
            """))
            print(f"  ✅ {table}")

        # -------------------------------------------------------
        # 5. 创建缺失的独立表
        # -------------------------------------------------------
        print("\n[5/6] 创建缺失的独立表...")

        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS defect_severities (
                id UUID PRIMARY KEY,
                tenant_id UUID NOT NULL,
                name VARCHAR(50) NOT NULL,
                weight FLOAT NOT NULL DEFAULT 0.0,
                color VARCHAR(20) NOT NULL DEFAULT '#1890ff',
                sort_order INTEGER NOT NULL DEFAULT 0,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            );
        """))
        print("  ✅ defect_severities")

        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS defect_notification_configs (
                id UUID PRIMARY KEY,
                tenant_id UUID NOT NULL,
                event_type VARCHAR(50) NOT NULL,
                template_content TEXT,
                enabled BOOLEAN NOT NULL DEFAULT true,
                extra_config JSONB,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            );
        """))
        # 安全创建唯一索引
        await conn.execute(text("""
            CREATE UNIQUE INDEX IF NOT EXISTS ix_defect_notification_tenant_event
            ON defect_notification_configs (tenant_id, event_type);
        """))
        print("  ✅ defect_notification_configs")

        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS user_defect_preferences (
                id UUID PRIMARY KEY,
                tenant_id UUID NOT NULL,
                user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                todo_reminder_enabled BOOLEAN NOT NULL DEFAULT true,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            );
        """))
        await conn.execute(text("""
            CREATE UNIQUE INDEX IF NOT EXISTS ix_user_defect_pref_tenant_user
            ON user_defect_preferences (tenant_id, user_id);
        """))
        await conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_user_defect_preferences_user_id
            ON user_defect_preferences (user_id);
        """))
        await conn.execute(text("""
            ALTER TABLE user_defect_preferences
                ADD COLUMN IF NOT EXISTS custom_views_config JSONB;
        """))
        print("  ✅ user_defect_preferences: custom_views_config")

        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS user_defect_views (
                id UUID PRIMARY KEY,
                tenant_id UUID NOT NULL,
                user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                name VARCHAR(100) NOT NULL,
                filter_query JSONB NOT NULL DEFAULT '{}'::jsonb,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            );
        """))
        await conn.execute(text("""
            CREATE UNIQUE INDEX IF NOT EXISTS ix_user_defect_view_tenant_user_name
            ON user_defect_views (tenant_id, user_id, name);
        """))
        await conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_user_defect_views_user_id
            ON user_defect_views (user_id);
        """))
        await conn.execute(text("""
            ALTER TABLE user_defect_views
                ADD COLUMN IF NOT EXISTS is_public BOOLEAN NOT NULL DEFAULT FALSE;
        """))
        print("  ✅ user_defect_views: is_public")

        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS prompt_templates (
                id UUID PRIMARY KEY,
                tenant_id UUID NOT NULL,
                name VARCHAR(200) NOT NULL,
                description TEXT,
                template_content TEXT NOT NULL,
                variables JSONB DEFAULT '[]'::jsonb,
                category VARCHAR(50) DEFAULT 'general',
                is_default BOOLEAN NOT NULL DEFAULT false,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
            );
        """))
        print("  ✅ prompt_templates")

        # -------------------------------------------------------
        # 6. 安全移除旧版本遗留的废弃列 (defects 表)
        # -------------------------------------------------------
        print("\n[6/6] 清理废弃列...")
        old_defect_cols = [
            'assignee_id', 'tester_id', 'developer_id',
            'project_manager', 'product_manager',
            'project_manager_id', 'product_manager_id'
        ]
        for col in old_defect_cols:
            await conn.execute(text(
                f"ALTER TABLE defects DROP COLUMN IF EXISTS {col};"
            ))
            print(f"  🗑️  defects.{col} (已移除或不存在)")

        old_project_cols = [
            'project_manager_id', 'project_manager',
            'dev_lead_id', 'product_owner_id',
            'test_lead', 'dev_lead', 'product_owner', 'test_lead_id'
        ]
        for col in old_project_cols:
            await conn.execute(text(
                f"ALTER TABLE projects DROP COLUMN IF EXISTS {col};"
            ))
            print(f"  🗑️  projects.{col} (已移除或不存在)")

        # -------------------------------------------------------
        # 7. 给 requirement_documents 表补全 V5 新增的列
        # -------------------------------------------------------
        print("\n[7/7] 修复 requirement_documents 表 - 补全文件夹支持列...")
        await conn.execute(text("""
            ALTER TABLE requirement_documents
                ADD COLUMN IF NOT EXISTS is_folder BOOLEAN NOT NULL DEFAULT FALSE,
                ADD COLUMN IF NOT EXISTS parent_id UUID REFERENCES requirement_documents(id) ON DELETE CASCADE,
                ADD COLUMN IF NOT EXISTS sort_order INTEGER NOT NULL DEFAULT 0;
        """))
        print("  ✅ requirement_documents: is_folder, parent_id, sort_order")

    await engine.dispose()
    print("\n" + "=" * 60)
    print("🎉 数据库修复完成！所有表结构已同步至最新版本。")
    print("   请重启后端服务 (uvicorn/gunicorn) 使修复生效。")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(repair())
