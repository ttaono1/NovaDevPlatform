"""
IAM 领域事件纯快照定义（严禁携带活 SQLAlchemy ORM 实例）
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass


@dataclass(frozen=True)
class UserOffboardedEvent:
    """
    用户离职/回收事件：
    - work_items 订阅后自动转派在办未关闭缺陷（若指定 handover_to_user_id）并提醒相关人；
    - ai_platform 订阅后自动吊销该用户的 AIGatewayKey 与 AIMcpToken；
    - 未来 projects 等模块可按需订阅处理项目负责人交接，零改动发布方。
    """

    tenant_id: uuid.UUID
    user_id: uuid.UUID
    username: str
    full_name: str | None
    actor_id: uuid.UUID
    actor_name: str
    handover_to_user_id: uuid.UUID | None = None
    reason: str = ""


__all__ = ["UserOffboardedEvent"]
