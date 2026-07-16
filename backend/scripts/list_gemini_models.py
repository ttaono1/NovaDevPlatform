import asyncio
import httpx
from app.core.database import async_session_factory
from app.models.config import AIModelConfig
from sqlalchemy import select

async def list_gemini_models():
    async with async_session_factory() as session:
        stmt = select(AIModelConfig).where(AIModelConfig.provider == 'gemini').order_by(AIModelConfig.updated_at.desc()).limit(1)
        res = await session.execute(stmt)
        item = res.scalar_one_or_none()
        if not item: return

        api_key = item.api_key
        async with httpx.AsyncClient(timeout=30.0) as client:
            url = f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}"
            resp = await client.get(url)
            print(f"Models List Status: {resp.status_code}")
            if resp.status_code == 200:
                models = resp.json().get('models', [])
                print("Available models for this key:")
                for m in models:
                    print(f"- {m['name']} ({m['displayName']})")
            else:
                print(f"Failed to list models: {resp.text}")

if __name__ == "__main__":
    asyncio.run(list_gemini_models())
