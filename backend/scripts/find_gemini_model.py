import asyncio
import httpx
from app.core.database import async_session_factory
from app.models.config import AIModelConfig
from sqlalchemy import select

async def find_correct_model():
    async with async_session_factory() as session:
        stmt = select(AIModelConfig).where(AIModelConfig.provider == 'gemini').order_by(AIModelConfig.updated_at.desc()).limit(1)
        res = await session.execute(stmt)
        item = res.scalar_one_or_none()
        if not item: 
            print("No Gemini config found.")
            return

        api_key = item.api_key
        async with httpx.AsyncClient(timeout=30.0) as client:
            url = f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}"
            try:
                resp = await client.get(url)
                if resp.status_code == 200:
                    models = resp.json().get('models', [])
                    print("--- Available Gemini Models for your Key ---")
                    # Filter for models that support generating content and are "gemini"
                    valid_models = []
                    for m in models:
                        name = m['name'].replace('models/', '')
                        if 'gemini' in name and 'generateContent' in m.get('supportedGenerationMethods', []):
                            valid_models.append(name)
                    
                    if valid_models:
                        for idx, v in enumerate(valid_models):
                            print(f"{idx+1}. {v}")
                        print("\nRECOMMENDATION: Use the first one in the list (most stable/recent).")
                    else:
                        print("No standard text generation Gemini models found. This key might be restricted to specific services (like Imagen).")
                else:
                    print(f"Failed to list models: {resp.status_code} - {resp.text}")
            except Exception as e:
                print(f"Network error while listing models: {str(e)}")

if __name__ == "__main__":
    asyncio.run(find_correct_model())
