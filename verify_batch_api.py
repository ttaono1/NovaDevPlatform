
import asyncio
import httpx
from uuid import UUID

BASE_URL = "http://localhost:8000/api/v1"

async def test_batch_update():
    async with httpx.AsyncClient(timeout=30.0) as client:
        # 1. Login
        print("Logging in...")
        login_res = await client.post(f"{BASE_URL}/auth/login", data={"username": "admin", "password": "123456"})
        token = login_res.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        
        # 2. Get a suite
        suites_res = await client.get(f"{BASE_URL}/execution-suites", headers=headers)
        suites = suites_res.json()
        if not suites:
            print("No suites found")
            return
            
        suite_id = suites[0]["id"]
        print(f"Testing suite: {suite_id}")
        
        # 3. Get cases for the suite
        cases_res = await client.get(f"{BASE_URL}/execution-suites/{suite_id}/cases", headers=headers)
        cases = cases_res.json()
        if not cases:
            print("No cases found in suite")
            return
            
        case_ids = [c["id"] for c in cases]
        print(f"Found {len(case_ids)} cases")
        
        # 4. Batch update
        update_data = {
            "suite_case_ids": case_ids,
            "execution_status": "executed",
            "assignee_id": None # Keep same or change
        }
        batch_res = await client.put(f"{BASE_URL}/execution-suites/{suite_id}/cases/batch", json=update_data, headers=headers)
        print(f"Batch update status: {batch_res.status_code}")
        
        # 5. Verify stats
        stats_res = await client.get(f"{BASE_URL}/execution-suites/{suite_id}/statistics", headers=headers)
        print(f"Stats after batch update: {stats_res.json()}")

if __name__ == "__main__":
    asyncio.run(test_batch_update())
