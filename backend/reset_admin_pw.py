import asyncio
import sys
import os
from sqlalchemy import select
from app.core.database import async_session_factory
from app.models.user import User
from app.core.security import get_password_hash

sys.path.append(os.getcwd())

async def reset_pw():
    async with async_session_factory() as session:
        result = await session.execute(select(User).where(User.username == "admin"))
        user = result.scalars().first()
        if user:
            user.hashed_password = get_password_hash("admin")
            await session.commit()
            print("Admin password reset to 'admin'")
        else:
            print("Admin user not found")

if __name__ == "__main__":
    asyncio.run(reset_pw())
