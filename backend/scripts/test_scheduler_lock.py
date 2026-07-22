import asyncio
import sys
import os

# 将项目根目录加入路径
sys.path.append(os.path.join(os.getcwd(), "backend"))

from app.core.redis import redis_client
from app.core.config import settings

async def simulate_worker(worker_id, lock_key):
    """
    模拟一个进程尝试抢锁
    """
    print(f"Worker {worker_id} attempting to acquire lock: {lock_key}")
    is_locked = await redis_client.set(lock_key, "1", ex=10, nx=True)
    if is_locked:
        print(f"✅ Worker {worker_id} ACQUIRED the lock!")
        return True
    else:
        print(f"❌ Worker {worker_id} FAILED to get the lock.")
        return False

async def main():
    print(f"--- Testing Distributed Lock ---")
    print(f"Redis URL: {settings.redis_url()}")
    
    test_key = "test:lock:unit_test_run"
    
    # 1. 先确保锁是干净的
    await redis_client.delete(test_key)
    
    # 2. 模拟 10 个并发进程同时抢锁
    tasks = [simulate_worker(i, test_key) for i in range(10)]
    results = await asyncio.gather(*tasks)
    
    # 3. 统计结果
    success_count = sum(1 for r in results if r)
    print(f"\n--- Summary ---")
    print(f"Total Workers: 10")
    print(f"Successful Locks: {success_count}")
    
    if success_count == 1:
        print("🎉 SUCCESS: Distributed lock works correctly!")
    else:
        print("🚨 FAILURE: Multiple workers acquired the lock or none did.")

    await redis_client.close()

if __name__ == "__main__":
    asyncio.run(main())
