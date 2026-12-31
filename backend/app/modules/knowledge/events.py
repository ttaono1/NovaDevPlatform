"""
知识库事件总线订阅器

监听平台安全事件，实时切断失效 WebSocket 协同连接（方案 2.5 安全红线）：
- UserOffboardedEvent（员工离职）→ 立即踢出该员工所有活跃协同连接
- ProjectAccessChangedEvent（项目成员/可见性变更）→ 立即通知该项目空间活跃连接重新鉴权
"""

from __future__ import annotations

import logging
from typing import Any

from app.modules.knowledge.collab_hub import collab_hub

logger = logging.getLogger(__name__)


async def _on_user_offboarded(event: Any) -> None:
    uid = getattr(event, "user_id", None)
    if uid:
        await collab_hub.revoke_user_permission(uid, reason="账号已停用或离职，协同连接已断开")


async def _on_project_access_changed(event: Any) -> None:
    uid = getattr(event, "user_id", None)
    if uid:
        await collab_hub.revoke_user_permission(uid, reason="项目权限已变更，请刷新文档重新进入协同")


def register_knowledge_events(event_bus: Any) -> None:
    try:
        from app.modules.iam.events import UserOffboardedEvent

        event_bus.subscribe(UserOffboardedEvent, _on_user_offboarded)
    except Exception as exc:  # pragma: no cover
        logger.debug("Skip subscribing UserOffboardedEvent: %s", exc)
    try:
        from app.modules.projects.events import ProjectAccessChangedEvent

        event_bus.subscribe(ProjectAccessChangedEvent, _on_project_access_changed)
    except Exception as exc:  # pragma: no cover
        logger.debug("Skip subscribing ProjectAccessChangedEvent: %s", exc)
