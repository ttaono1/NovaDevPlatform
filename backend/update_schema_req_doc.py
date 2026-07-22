import asyncio
from sqlalchemy import text
from app.core.database import engine

async def main():
    async with engine.begin() as conn:
        print("Altering requirement_documents table to make project_id nullable...")
        await conn.execute(text("ALTER TABLE requirement_documents ALTER COLUMN project_id DROP NOT NULL"))
        print("Done.")

if __name__ == "__main__":
    asyncio.run(main())
