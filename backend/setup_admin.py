import asyncio
import uuid
from sqlalchemy import select
from app.core.database import async_session_factory
from app.models.user import User
from app.core.security import get_password_hash

async def setup_admin():
    async with async_session_factory() as session:
        # Check if admin exists
        result = await session.execute(select(User).where(User.username == 'admin'))
        user = result.scalars().first()
        
        if user:
            print(f"Found existing admin user (ID: {user.id}). Resetting password...")
            user.hashed_password = get_password_hash("123456")
            user.is_active = True
            user.is_superuser = True
            session.add(user)
        else:
            print("Admin user not found. Creating new admin...")
            admin = User(
                id=uuid.uuid4(),
                username="admin",
                email="admin@example.com",
                hashed_password=get_password_hash("123456"),
                is_active=True,
                is_superuser=True,
                full_name="Administrator"
            )
            session.add(admin)
        
        await session.commit()
        print("Done!")

if __name__ == "__main__":
    asyncio.run(setup_admin())
