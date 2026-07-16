import asyncio
from app.core.database import engine
from sqlalchemy import text

async def fetch_groups():
    async with engine.connect() as conn:
        res = await conn.execute(text('SELECT name, group_code FROM sys_groups'))
        print(res.fetchall())

if __name__ == "__main__":
    asyncio.run(fetch_groups())
