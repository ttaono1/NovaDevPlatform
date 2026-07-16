import asyncio
from app.core.database import async_session_factory
from app.models.config import NotificationChannel
from sqlalchemy import select

async def check_channels():
    async with async_session_factory() as session:
        stmt = select(NotificationChannel)
        res = await session.execute(stmt)
        channels = res.scalars().all()
        for c in channels:
            print(f"Name: {repr(c.name)}")
            print(f"Type: {repr(c.type)}")
            print(f"Webhook: {repr(c.webhook)}")
            print(f"Secret: {repr(c.secret)}")
            print(f"Enabled: {repr(c.enabled)}")
            print(f"Events: {repr(c.events)}")
            print("-" * 20)

if __name__ == "__main__":
    asyncio.run(check_channels())
