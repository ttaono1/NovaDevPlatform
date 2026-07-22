import asyncio
import httpx
from app.core.database import async_session_factory
from app.models.config import AIModelConfig
from sqlalchemy import select

async def debug_gemini():
    async with async_session_factory() as session:
        # Get the latest Gemini config
        stmt = select(AIModelConfig).where(AIModelConfig.provider == 'gemini').order_by(AIModelConfig.updated_at.desc()).limit(1)
        res = await session.execute(stmt)
        item = res.scalar_one_or_none()
        
        if not item:
            print("No Gemini config found in database.")
            return

        print(f"--- Debugging Gemini Configuration ---")
        print(f"Model ID: {item.model}")
        print(f"API Key: {item.api_key[:6]}...{item.api_key[-4:]}")
        print(f"Base URL: {item.base_url or 'Empty (Default)'}")
        
        api_key = item.api_key
        model = item.model
        base_url = item.base_url or "https://generativelanguage.googleapis.com"
        
        async with httpx.AsyncClient(timeout=30.0) as client:
            versions = ["v1beta", "v1"]
            for v in versions:
                url = f"{base_url.rstrip('/')}/{v}/models/{model}:generateContent?key={api_key}"
                print(f"\nTrying version {v}...")
                print(f"URL: {url.split('?')[0]}?key=***")
                
                try:
                    resp = await client.post(
                        url,
                        json={
                            "contents": [{"parts": [{"text": "hi"}]}]
                        }
                    )
                    print(f"Status Code: {resp.status_code}")
                    if resp.status_code == 200:
                        print("SUCCESS! API Key is working.")
                        print(f"Response: {resp.text[:100]}...")
                        return
                    else:
                        print(f"Failed. Response body: {resp.text}")
                except Exception as e:
                    print(f"Network error: {str(e)}")

if __name__ == "__main__":
    asyncio.run(debug_gemini())
