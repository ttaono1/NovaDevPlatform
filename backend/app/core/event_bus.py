"""
轻量进程内领域事件总线（DomainEventBus）

设计规范（v2.3）：
1. 纯快照载荷：事件 dataclass 仅承载 UUID、基础字段快照与 tenant_id，严禁传入活 SQLAlchemy ORM 实例或请求级 AsyncSession。
2. 订阅者独立短事务：需要访问数据库的订阅者必须在内部自建 `async with async_session_factory() as db:`。
3. 事务提交后发布：主业务 commit() 之后再调用 publish() / publish_background()。
4. 双投递模式：
   - `publish(event)`：同步执行轻量本地订阅（如站内信/清理关联），并自动将标记 `background=True` 的外部 I/O 订阅投递到托管后台任务集合。
   - `publish_background(event)`：将全部订阅投递至托管后台任务集合，不阻塞主 HTTP 响应。
5. 故障隔离与优雅停机：单订阅异常隔离记录日志不中断其余订阅；`drain()` 在 lifespan 关闭时优雅等待在途后台任务。
6. 多进程边界：跨 Worker 共享状态（权限缓存、Token 吊销、分布式锁）严禁使用进程内 dict，一律落 Redis。
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

logger = logging.getLogger(__name__)

EventHandler = Callable[[Any], Awaitable[None]]


@dataclass(frozen=True)
class _Subscription:
    handler: EventHandler
    background: bool = False
    module_code: str | None = None


def _assert_snapshot_payload(event: Any) -> None:
    """开发/测试期保护：防止误将活 SQLAlchemy ORM 对象塞入事件快照引发 DetachedInstanceError"""
    if hasattr(event, "_sa_instance_state"):
        raise TypeError(
            f"Domain event {type(event).__name__} must be a pure snapshot dataclass, not an ORM instance"
        )
    if dataclasses.is_dataclass(event):
        for f in dataclasses.fields(event):
            val = getattr(event, f.name, None)
            if hasattr(val, "_sa_instance_state"):
                raise TypeError(
                    f"Event field '{f.name}' on {type(event).__name__} contains a live ORM instance; pass snapshot primitives instead"
                )
            if isinstance(val, (list, tuple, set)):
                for item in val:
                    if hasattr(item, "_sa_instance_state"):
                        raise TypeError(
                            f"Event field '{f.name}' on {type(event).__name__} contains a live ORM instance in collection"
                        )


class DomainEventBus:
    """进程内异步领域事件总线（带托管后台任务集合与优雅停机 drain）"""

    def __init__(self) -> None:
        self._subscribers: dict[type[Any], list[_Subscription]] = defaultdict(list)
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    def subscribe(
        self,
        event_type: type[Any],
        handler: EventHandler,
        *,
        background: bool = False,
        module_code: str | None = None,
    ) -> None:
        """幂等注册事件订阅者"""
        subs = self._subscribers[event_type]
        for existing in subs:
            if existing.handler is handler:
                return
        subs.append(_Subscription(handler=handler, background=background, module_code=module_code))

    def unsubscribe_module(self, module_code: str) -> None:
        """移除指定模块的全部订阅（用于单测或模块重置）"""
        for event_type in list(self._subscribers.keys()):
            self._subscribers[event_type] = [
                s for s in self._subscribers[event_type] if s.module_code != module_code
            ]

    def clear(self) -> None:
        """清空全部订阅（供单测使用）"""
        self._subscribers.clear()

    def subscriber_count(self, event_type: type[Any]) -> int:
        return len(self._subscribers.get(event_type, ()))

    async def _invoke_safe(self, handler: EventHandler, event: Any) -> None:
        try:
            await handler(event)
        except Exception:
            logger.exception(
                "DomainEventBus subscriber %s failed for event %s",
                getattr(handler, "__qualname__", repr(handler)),
                type(event).__name__,
            )

    def _spawn_background(self, handler: EventHandler, event: Any) -> asyncio.Task[Any]:
        task = asyncio.create_task(
            self._invoke_safe(handler, event),
            name=f"event_bus:{type(event).__name__}:{getattr(handler, '__name__', 'handler')}",
        )
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return task

    async def publish(self, event: Any) -> None:
        """
        发布事件：
        - 同步订阅者按注册顺序依次 await（单订阅异常隔离）；
        - 标记 background=True 的订阅者进入托管后台任务集合，不阻塞主链路响应。
        """
        _assert_snapshot_payload(event)
        subs = list(self._subscribers.get(type(event), ()))
        if not subs:
            return
        for sub in subs:
            if sub.background:
                self._spawn_background(sub.handler, event)
            else:
                await self._invoke_safe(sub.handler, event)

    def publish_background(self, event: Any) -> list[asyncio.Task[Any]]:
        """将事件的全部订阅者投递到托管后台任务集合中异步执行"""
        _assert_snapshot_payload(event)
        subs = list(self._subscribers.get(type(event), ()))
        return [self._spawn_background(sub.handler, event) for sub in subs]

    @property
    def pending_background_tasks(self) -> int:
        return len(self._bg_tasks)

    async def drain(self, timeout: float = 5.0) -> None:
        """优雅停机：等待在途后台事件任务完成，超时后安全取消剩余任务"""
        if not self._bg_tasks:
            return
        pending = list(self._bg_tasks)
        done, not_done = await asyncio.wait(pending, timeout=timeout)
        if not_done:
            logger.warning("DomainEventBus drain timed out with %d task(s) still running; cancelling", len(not_done))
            for task in not_done:
                task.cancel()
            await asyncio.gather(*not_done, return_exceptions=True)


# 全局事件总线单例
event_bus = DomainEventBus()
