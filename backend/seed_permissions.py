
import asyncio
import sys
import os

# Ensure we can import app modules
sys.path.append(os.getcwd())

from app.core.database import async_session_factory, init_db
from app.core.init_db import init_data

async def main():
    print("Initializing database...")
    # Optionally ensure tables exist (idempotent)
    await init_db()
    
    print("Seeding data...")
    async with async_session_factory() as session:
        await init_data(session)
        print("Data seeding completed.")

if __name__ == "__main__":
    loop = asyncio.get_event_loop()
    loop.run_until_complete(main())
