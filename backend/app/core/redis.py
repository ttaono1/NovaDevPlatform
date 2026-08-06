import logging
import redis.asyncio as redis
from app.core.config import settings

logger = logging.getLogger(__name__)

class RedisManager:
    _instance = None

    def __init__(self):
        self.client = None

    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def initialize(self):
        """
        初始化 Redis 客户端
        """
        if self.client is None:
            url = settings.redis_url
            logger.info(f"🔌 Connecting to Redis at {settings.redis_host}:{settings.redis_port}")
            self.client = redis.from_url(
                url, 
                encoding="utf-8", 
                decode_responses=True,
                socket_connect_timeout=5.0,
                socket_timeout=300.0,
                retry_on_timeout=True
            )
        return self.client

    async def close(self):
        """
        关闭 Redis 连接
        """
        if self.client:
            await self.client.close()
            self.client = None
            logger.info("🔌 Redis connection closed.")

# 获取全局句柄
redis_manager = RedisManager.get_instance()
redis_client = redis_manager.initialize()
