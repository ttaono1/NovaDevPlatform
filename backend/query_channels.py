import asyncio
from sqlalchemy import select
from app.core.database import async_session_factory
from app.models.config import NotificationChannel

async def main():
    async with async_session_factory() as db:
        stmt = select(NotificationChannel)
        res = await db.execute(stmt)
        channels = res.scalars().all()
        for c in channels:
            print(f"ID: {c.id}, Enabled: {c.enabled}, Type: {c.type}, Events: {c.events}")
        print(f"Total: {len(channels)}")

asyncio.run(main())
