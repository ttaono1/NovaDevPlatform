"""缺陷状态流转与手动催办提醒路由"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_user
from app.core.database import get_async_session
from app.models.user import User
from app.modules.notification_center.facade import notification_center
from app.modules.notification_center.types import NotificationMessage
from app.modules.work_items.defects.models import Defect as DefectModel
from app.modules.work_items.defects.notifications import trigger_defect_webhook_notification
from app.modules.work_items.defects.schemas import DefectRead, DefectStatusTransition
from app.modules.work_items.defects.service import (
    enrich_defect_attachments,
    transition_defect_status_service,
)
from app.modules.work_items.defects.workflow import WorkflowValidationError

router = APIRouter()


@router.put("/{defect_id}/status", response_model=DefectRead)
async def transition_defect_status(
    defect_id: uuid.UUID,
    data: DefectStatusTransition,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    try:
        obj, _ = await transition_defect_status_service(
            db,
            actor=current_user,
            defect_id=defect_id,
            to_status=data.to_status,
            comment=data.comment,
            notify=data.notify,
            auto_commit=True,
        )
    except WorkflowValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))

    if obj is None:
        raise HTTPException(status_code=404, detail="Defect not found")
    return enrich_defect_attachments(obj, DefectRead)


@router.post("/{defect_id}/notify")
async def manual_notify_assignee(
    defect_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """手动催办当前责任人（经由缺陷通知编排 + 独立通知中心投递）"""
    stmt = (
        select(DefectModel)
        .where(DefectModel.id == defect_id, DefectModel.tenant_id == current_user.tenant_id)
        .options(
            selectinload(DefectModel.reporter),
            selectinload(DefectModel.assignees),
            selectinload(DefectModel.testers),
            selectinload(DefectModel.developers),
        )
    )
    obj = (await db.execute(stmt)).scalars().first()
    if not obj:
        raise HTTPException(status_code=404, detail="Defect not found")

    try:
        await trigger_defect_webhook_notification(obj, "manual_notify", db)
        assignee_ids = [u.id for u in (obj.assignees or [])]
        if assignee_ids:
            await notification_center.send(
                db,
                NotificationMessage(
                    tenant_id=current_user.tenant_id,
                    source="defect",
                    event_type="manual_notify",
                    recipients=assignee_ids,
                    actor_id=current_user.id,
                    channels=("in_app",),
                    title="缺陷催办提醒",
                    summary=f"{current_user.full_name or current_user.username} 催办了缺陷 [{obj.defect_num}]: {obj.title}",
                    link_type="defect",
                    link_id=obj.defect_num or str(defect_id),
                ),
            )
            await db.commit()
        return {"message": "通知已发送"}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"发送通知失败: {str(exc)}")
