
import asyncio
import os
import sys

# Add parent directory to path to allow importing app modules
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sqlalchemy import text
from app.core.database import async_engine

async def add_status_column():
    print("Adding 'status' column to 'execution_suites' table...")
    async with async_engine.begin() as conn:
        try:
            # Check if column exists
            result = await conn.execute(text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name='execution_suites' AND column_name='status'"
            ))
            if result.scalar():
                print("Column 'status' already exists.")
            else:
                await conn.execute(text(
                    "ALTER TABLE execution_suites ADD COLUMN status VARCHAR(20) DEFAULT 'planned'"
                ))
                print("Column 'status' added successfully.")
        except Exception as e:
            print(f"Error adding column: {e}")

if __name__ == "__main__":
    asyncio.run(add_status_column())
