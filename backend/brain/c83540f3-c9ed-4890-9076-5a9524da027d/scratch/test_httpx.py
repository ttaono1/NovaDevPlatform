import httpx
import asyncio

async def test_httpx():
    url = "https://open.feishu.cn/open-apis/bot/v2/hook/3bd5c1ac-ccc3-452e-bbe8-972fc0c82d06"
    print(f"Testing httpx connectivity to {url}")
    async with httpx.AsyncClient() as client:
        try:
            resp = await client.get(url, timeout=10.0)
            print(f"Response: {resp.status_code}")
            print(f"Body: {resp.text}")
        except Exception as e:
            print(f"Error: {e}")

if __name__ == "__main__":
    asyncio.run(test_httpx())
