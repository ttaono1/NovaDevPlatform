"""
Safe database initialization script - ONLY creates missing tables.
Guarantees that all existing tables and data will remain 100% untouched!
"""
import asyncio
import os
import sys

# Ensure backend folder is in path for imports
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from app.core.database import engine, Base
import app.models  # 触发所有数据模型导入，确保 create_all 能够识别并补全所有表

async def safe_init_database():
    """仅增量补全缺失的表结构，对已存在的表和数据不作任何改动"""
    async with engine.begin() as conn:
        print("🔍 正在检查并增量补全缺失的表结构...")
        print("⚠️  声明：此脚本极度安全，已存在的表和历史数据将 100% 保持原样，绝不会被修改或删除！")
        
        # SQLAlchemy create_all 底层具有 checkfirst=True 特性，
        # 会自动检测表是否存在，如果已存在则直接跳过，只有缺失的表才会被创建。
        await conn.run_sync(Base.metadata.create_all)
        
    await engine.dispose()
    print("🎉 ✅ 缺失表结构增量补全成功！现有数据安全无恙。")

if __name__ == "__main__":
    asyncio.run(safe_init_database())
