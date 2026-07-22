"""
Reset database script - drops and recreates all tables
"""
import asyncio
from app.core.database import engine, Base
import app.models  # 触发所有数据模型导入，确保 create_all 能够识别并创建所有表

async def reset_database():
    """Drop all tables and recreate them"""
    
    async with engine.begin() as conn:
        print("Dropping all tables...")
        await conn.run_sync(Base.metadata.drop_all)
        
        print("Creating all tables...")
        await conn.run_sync(Base.metadata.create_all)
        
    await engine.dispose()
    print("✅ Database reset complete!")

if __name__ == "__main__":
    asyncio.run(reset_database())
