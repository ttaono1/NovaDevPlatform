import asyncio
from app.core.database import async_session_factory
from app.models.requirement_document import RequirementDocument
from sqlalchemy import select

async def check_doc():
    async with async_session_factory() as session:
        stmt = select(RequirementDocument).where(RequirementDocument.name == "涂鸦跳跃").order_by(RequirementDocument.updated_at.desc())
        res = await session.execute(stmt)
        docs = res.scalars().all()
        if not docs:
            print("Document not found")
            return
        
        for doc in docs:
            print(f"ID: {doc.id}")
            print(f"DOC NAME: {doc.name}")
            print(f"CONTENT LENGTH: {len(doc.content or '')}")
            print(f"CONTENT SNIPPET: {(doc.content or '')[:200]}")
            print("-" * 20)

if __name__ == "__main__":
    asyncio.run(check_doc())
