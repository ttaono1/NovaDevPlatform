
import asyncio
import os
import sys
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

# Use the database URL from config or hardcode for testing if needed
# Assuming it's in environment or I can get it from app.core.config
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.core.config import settings

async def check_column():
    engine = create_async_engine(settings.database_url)
    async with engine.connect() as conn:
        result = await conn.execute(text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name='execution_suites' AND column_name='status'"
        ))
        if result.scalar():
            print("Column 'status' EXISTS.")
        else:
            print("Column 'status' DOES NOT EXIST.")

if __name__ == "__main__":
    asyncio.run(check_column())
