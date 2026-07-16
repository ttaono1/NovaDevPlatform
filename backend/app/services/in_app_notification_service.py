"""
站内通知服务

统一通知入口，支持：
- 按 source+type 发送通知
- 用户偏好检查（可关闭）
- 系统通知强制送达（force=True）
- 全局功能开关（管理员可禁用整个消息中心）
- 5 分钟通知去重
- 30 天已读通知自动清理
"""

import uuid
import logging
from datetime import datetime, timezone, timedelta
from typing import List, Optional

from sqlalchemy import select, delete, func, and_
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.notification import InAppNotification, UserNotificationSetting

logger = logging.getLogger(__name__)

# ============================================================
# 全局功能开关 —— 存储在 Redis 中，提供内存缓存，减少 DB 查询
# Key: "notification:feature:enabled"  Value: "1" or "0"
# 也写入 DB 的 sys_global_settings 表 (用 key-value 存)
# 为简化实现，使用 Redis 缓存 + 启动时从 DB 读取
# ============================================================

# 内存缓存（进程级别，减少 Redis 查询次数）
_feature_enabled_cache: Optional[bool] = None
_GLOBAL_SETTING_KEY = "notification:feature:enabled"


async def _get_redis():
    """获取 Redis 客户端，避免循环导入"""
    try:
        from app.core.redis import redis_client
        return redis_client
    except Exception:
        return None


async def get_notification_feature_enabled() -> bool:
    """
    获取消息中心功能总开关状态。
    优先读取 Redis 缓存，其次内存缓存，默认开启。
    """
    global _feature_enabled_cache
    try:
        redis = await _get_redis()
        if redis:
            val = await redis.get(_GLOBAL_SETTING_KEY)
            if val is not None:
                return val == "1"
    except Exception as e:
        logger.warning(f"Redis read failed for notification feature flag: {e}")

    # 内存缓存 fallback
    if _feature_enabled_cache is not None:
        return _feature_enabled_cache

    return True  # 默认开启


async def set_notification_feature_enabled(enabled: bool) -> None:
    """
    设置消息中心功能总开关，写入 Redis + 更新内存缓存。
    """
    global _feature_enabled_cache
    _feature_enabled_cache = enabled
    try:
        redis = await _get_redis()
        if redis:
            await redis.set(_GLOBAL_SETTING_KEY, "1" if enabled else "0")
    except Exception as e:
        logger.warning(f"Redis write failed for notification feature flag: {e}")


# ============================================================
# 通知去重缓存（5 分钟）
# Key: "notif:dedup:{tenant_id}:{recipient_id}:{source}:{type}:{link_id}"
# ============================================================

async def _check_dedup(
    tenant_id: uuid.UUID,
    recipient_id: uuid.UUID,
    source: str,
    type_: str,
    link_id: Optional[str],
) -> bool:
    """
    返回 True 表示该通知在 5 分钟内已发送，应跳过。
    """
    try:
        redis = await _get_redis()
        if redis:
            key = f"notif:dedup:{tenant_id}:{recipient_id}:{source}:{type_}:{link_id or 'none'}"
            exists = await redis.exists(key)
            if exists:
                return True
            await redis.set(key, "1", ex=300)  # 300s = 5min
    except Exception as e:
        logger.warning(f"Redis dedup check failed: {e}")
    return False


class InAppNotificationService:
    """站内通知统一服务"""

    @staticmethod
    async def notify(
        db: AsyncSession,
        tenant_id: uuid.UUID,
        source: str,
        type_: str,
        recipients: List[uuid.UUID],
        title: str,
        content: str,
        sender_id: Optional[uuid.UUID] = None,
        link_type: Optional[str] = None,
        link_id: Optional[str] = None,
        extra_data: Optional[dict] = None,
        force: bool = False,
    ) -> List[InAppNotification]:
        """
        统一通知入口。
        - force=True 时跳过用户偏好检查（系统公告使用）
        - source="system" 时自动 force=True
        - 自动去重（5 分钟内同条件不重复发送）

        Args:
            db: 数据库会话
            tenant_id: 租户 ID
            source: 来源模块 ("defect" / "api_test" / "system")
            type_: 通知类型 ("assign" / "comment_mention" / "announcement")
            recipients: 接收人 user_id 列表
            title: 通知标题
            content: 通知摘要
            sender_id: 发送人，系统通知为 None
            link_type: 关联业务类型
            link_id: 关联业务 ID
            extra_data: 扩展数据
            force: True = 强制送达，忽略用户偏好（系统通知使用）
        """
        # 全局功能开关检查
        feature_enabled = await get_notification_feature_enabled()
        if not feature_enabled:
            logger.debug(f"Notification feature disabled, skipping notify: {source}:{type_}")
            return []

        # 系统通知强制送达
        if source == "system":
            force = True

        created = []
        pref_key = f"{source}:{type_}"

        for recipient_id in recipients:
            # 不给自己发通知 (手动催办和被提及除外，便于测试和自助操作)
            if sender_id and recipient_id == sender_id:
                if type_ not in ("manual_notify", "comment_mention"):
                    continue

            # 去重检查 (对于评论@提及、状态变更、指派通知等重要且多变的交互事件，不进行去重，确保状态准确流转与即时通知)
            if type_ not in ("comment_mention", "status_change", "assign", "defect_opened"):
                is_dup = await _check_dedup(tenant_id, recipient_id, source, type_, link_id)
                if is_dup:
                    logger.debug(f"Skipping duplicate notification for {recipient_id}: {pref_key}")
                    continue

            # 用户偏好检查（非强制时）
            if not force:
                setting = await InAppNotificationService._get_user_setting(
                    db, recipient_id, tenant_id
                )
                if setting and not setting.preferences.get(pref_key, True):
                    logger.debug(f"User {recipient_id} disabled {pref_key}, skipping")
                    continue

            # 创建通知记录
            notif = InAppNotification(
                tenant_id=tenant_id,
                recipient_id=recipient_id,
                sender_id=sender_id,
                source=source,
                type=type_,
                title=title,
                content=content,
                is_read=False,
                link_type=link_type,
                link_id=link_id,
                extra_data=extra_data,
            )
            db.add(notif)
            created.append(notif)

        if created:
            await db.flush()

        return created

    @staticmethod
    async def _get_user_setting(
        db: AsyncSession,
        user_id: uuid.UUID,
        tenant_id: uuid.UUID,
    ) -> Optional[UserNotificationSetting]:
        """获取用户通知偏好设置"""
        stmt = select(UserNotificationSetting).where(
            UserNotificationSetting.user_id == user_id,
            UserNotificationSetting.tenant_id == tenant_id,
        )
        res = await db.execute(stmt)
        return res.scalars().first()

    @staticmethod
    async def get_unread_count(
        db: AsyncSession,
        user_id: uuid.UUID,
        tenant_id: uuid.UUID,
    ) -> int:
        """获取用户未读通知数量"""
        stmt = select(func.count()).select_from(InAppNotification).where(
            InAppNotification.recipient_id == user_id,
            InAppNotification.tenant_id == tenant_id,
            InAppNotification.is_read == False,
        )
        res = await db.execute(stmt)
        return res.scalar_one()

    @staticmethod
    async def mark_as_read(
        db: AsyncSession,
        notification_id: uuid.UUID,
        user_id: uuid.UUID,
    ) -> bool:
        """标记单条通知为已读"""
        notif = await db.get(InAppNotification, notification_id)
        if not notif or notif.recipient_id != user_id:
            return False
        notif.is_read = True
        notif.updated_at = datetime.now(timezone.utc)
        await db.flush()
        return True

    @staticmethod
    async def mark_all_as_read(
        db: AsyncSession,
        user_id: uuid.UUID,
        tenant_id: uuid.UUID,
        source: Optional[str] = None,
    ) -> int:
        """全部标记为已读，返回影响的行数"""
        from sqlalchemy import update
        stmt = (
            update(InAppNotification)
            .where(
                InAppNotification.recipient_id == user_id,
                InAppNotification.tenant_id == tenant_id,
                InAppNotification.is_read == False,
            )
        )
        if source:
            stmt = stmt.where(InAppNotification.source == source)
        stmt = stmt.values(is_read=True, updated_at=datetime.now(timezone.utc))
        res = await db.execute(stmt)
        await db.flush()
        return res.rowcount

    @staticmethod
    async def cleanup_old_notifications(
        db: AsyncSession,
        days: int = 30,
    ) -> int:
        """
        清理超过 N 天的已读通知。
        未读通知不会被清理，确保用户不会错过消息。
        """
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        stmt = delete(InAppNotification).where(
            InAppNotification.is_read == True,
            InAppNotification.created_at < cutoff,
        )
        res = await db.execute(stmt)
        await db.flush()
        count = res.rowcount
        if count > 0:
            logger.info(f"Cleaned up {count} old notifications (>{days} days)")
        return count

    @staticmethod
    async def get_or_create_setting(
        db: AsyncSession,
        user_id: uuid.UUID,
        tenant_id: uuid.UUID,
    ) -> UserNotificationSetting:
        """获取或创建用户通知偏好，确保始终有记录"""
        setting = await InAppNotificationService._get_user_setting(db, user_id, tenant_id)
        if not setting:
            setting = UserNotificationSetting(
                user_id=user_id,
                tenant_id=tenant_id,
                preferences={},
            )
            db.add(setting)
            await db.flush()
        return setting


# 全局单例
in_app_notification_service = InAppNotificationService()
