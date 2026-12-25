"""
IAM Redis 令牌吊销与登录防爆破存储（多 Worker 100% 一致，绝不依赖进程内 dict）

设计规范（v2.3）：
- 吊销清单与防爆破计数器一律落 Redis，确保 4 个 API Worker 与独立 ai-worker 状态实时同步；
- Redis 短暂不可达时优雅降级不拖垮登录/鉴权主链路（单测可注入 fake client 验证）。
"""

from __future__ import annotations

import logging
import time
import uuid
from typing import Any

from app.core.config import settings

logger = logging.getLogger(__name__)

_REVOKED_JTI_PREFIX = "iam:revoked:jti:"
_USER_REVOKED_BEFORE_PREFIX = "iam:user_revoked_before:"
_LOGIN_FAIL_PREFIX = "iam:login_fail:"
_LOGIN_LOCK_PREFIX = "iam:login_lock:"


async def _get_redis() -> Any | None:
    try:
        from app.core.redis import redis_manager

        return redis_manager.initialize()
    except Exception as exc:
        logger.debug("IAM Redis unavailable, graceful fallback: %s", exc)
        return None


async def revoke_jti(jti: str | None, *, ttl_seconds: int = 86400, redis_client: Any | None = None) -> bool:
    """吊销单个 JWT jti（用于登出与 Refresh Token 轮换）"""
    if not jti:
        return False
    client = redis_client or await _get_redis()
    if client is None:
        return False
    try:
        ttl = max(60, int(ttl_seconds))
        await client.set(f"{_REVOKED_JTI_PREFIX}{jti}", "1", ex=ttl)
        return True
    except Exception as exc:
        logger.warning("revoke_jti failed: %s", exc)
        return False


async def is_jti_revoked(jti: str | None, *, redis_client: Any | None = None) -> bool:
    """检查单个 JWT jti 是否已被吊销"""
    if not jti:
        return False
    client = redis_client or await _get_redis()
    if client is None:
        return False
    try:
        val = await client.get(f"{_REVOKED_JTI_PREFIX}{jti}")
        return val is not None
    except Exception as exc:
        logger.debug("is_jti_revoked fallback: %s", exc)
        return False


async def revoke_all_user_tokens(
    user_id: uuid.UUID | str,
    *,
    now_ts: int | None = None,
    redis_client: Any | None = None,
) -> bool:
    """强制吊销某用户当前时间之前签发的所有历史会话（踢下线 / 禁用 / 离职 / 重置密码）"""
    client = redis_client or await _get_redis()
    if client is None:
        return False
    ts = int(now_ts if now_ts is not None else time.time())
    ttl = max(86400, int(settings.refresh_token_expire_days) * 86400 + 3600)
    try:
        await client.set(f"{_USER_REVOKED_BEFORE_PREFIX}{user_id}", str(ts), ex=ttl)
        return True
    except Exception as exc:
        logger.warning("revoke_all_user_tokens failed: %s", exc)
        return False


async def is_user_token_revoked(
    user_id: uuid.UUID | str,
    token_iat: int | float | None,
    *,
    redis_client: Any | None = None,
) -> bool:
    """判断签发时间为 token_iat 的令牌是否早于该用户的全量吊销水位"""
    client = redis_client or await _get_redis()
    if client is None:
        return False
    try:
        raw = await client.get(f"{_USER_REVOKED_BEFORE_PREFIX}{user_id}")
        if raw is None:
            return False
        revoked_before = int(raw.decode() if isinstance(raw, bytes) else raw)
        # 无 iat 的旧令牌在全量踢下线后一律视为失效；使用严格小于 `<` 避免重置密码后同秒内重新登录的新令牌被误判吊销
        if token_iat is None:
            return True
        return int(token_iat) < revoked_before
    except Exception as exc:
        logger.debug("is_user_token_revoked fallback: %s", exc)
        return False


async def check_login_locked(username: str, *, redis_client: Any | None = None) -> int:
    """返回剩余锁定秒数，0 表示未锁定"""
    uname = (username or "").strip().lower()
    if not uname:
        return 0
    client = redis_client or await _get_redis()
    if client is None:
        return 0
    try:
        ttl = await client.ttl(f"{_LOGIN_LOCK_PREFIX}{uname}")
        return int(ttl) if ttl and int(ttl) > 0 else 0
    except Exception as exc:
        logger.debug("check_login_locked fallback: %s", exc)
        return 0


async def record_login_failure(
    username: str,
    *,
    max_failures: int | None = None,
    lockout_minutes: int | None = None,
    redis_client: Any | None = None,
) -> tuple[int, bool]:
    """记录一次密码错误；达到阈值后自动写入锁定时长并返回 (fail_count, locked)"""
    uname = (username or "").strip().lower()
    if not uname:
        return 0, False
    client = redis_client or await _get_redis()
    if client is None:
        return 0, False
    threshold = max_failures or settings.auth_max_login_failures
    lock_sec = max(60, int((lockout_minutes or settings.auth_lockout_minutes) * 60))
    fail_key = f"{_LOGIN_FAIL_PREFIX}{uname}"
    lock_key = f"{_LOGIN_LOCK_PREFIX}{uname}"
    try:
        count = int(await client.incr(fail_key))
        if count == 1:
            await client.expire(fail_key, lock_sec)
        if count >= threshold:
            await client.set(lock_key, "1", ex=lock_sec)
            return count, True
        return count, False
    except Exception as exc:
        logger.debug("record_login_failure fallback: %s", exc)
        return 0, False


async def clear_login_failures(username: str, *, redis_client: Any | None = None) -> None:
    """登录成功或管理员解锁后清空失败计数与锁定状态"""
    uname = (username or "").strip().lower()
    if not uname:
        return
    client = redis_client or await _get_redis()
    if client is None:
        return
    try:
        await client.delete(f"{_LOGIN_FAIL_PREFIX}{uname}", f"{_LOGIN_LOCK_PREFIX}{uname}")
    except Exception as exc:
        logger.debug("clear_login_failures fallback: %s", exc)


__all__ = [
    "revoke_jti",
    "is_jti_revoked",
    "revoke_all_user_tokens",
    "is_user_token_revoked",
    "check_login_locked",
    "record_login_failure",
    "clear_login_failures",
]
