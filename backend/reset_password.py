import asyncio
import sys
import os

# Add backend directory to sys.path
sys.path.append(os.getcwd())

from app.core.database import async_session_factory
from app.core.security import get_password_hash
from sqlalchemy import select

# Import models to ensure they are registered
# This is crucial for SQLAlchemy to resolve string references in relationships
from app.models.base import Base
from app.models.user import User
from app.models.project import Project
from app.models.version import Version
from app.models.test_case import TestCase
from app.models.test_suite import TestSuite
from app.models.test_plan import TestPlan
from app.models.certificate import Certificate
from app.models.case_config import CaseStatusConfig, CaseModuleConfig

async def main():
    print("Resetting admin password...")
    async with async_session_factory() as session:
        result = await session.execute(select(User).where(User.username == 'admin'))
        user = result.scalar_one_or_none()
        if user:
            new_hash = get_password_hash('123456')
            user.hashed_password = new_hash
            await session.commit()
            print(f"Password reset for admin to '123456'. New hash starts with: {new_hash[:10]}")
        else:
            print("Admin user not found! Please create it first.")

if __name__ == "__main__":
    asyncio.run(main())
