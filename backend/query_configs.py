import asyncio
from sqlalchemy import select
from app.core.database import async_session_factory
from app.models.defect import DefectNotificationConfig

async def main():
    async with async_session_factory() as db:
        stmt = select(DefectNotificationConfig).where(
            DefectNotificationConfig.event_type == "todo_reminder"
        )
        res = await db.execute(stmt)
        configs = res.scalars().all()
        for c in configs:
            print(f"ID: {c.id}, Tenant: {c.tenant_id}, Enabled: {c.enabled}, Extra: {c.extra_config}")

asyncio.run(main())
