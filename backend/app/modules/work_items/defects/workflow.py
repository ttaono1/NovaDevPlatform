"""
缺陷工作流守卫引擎（状态流转权限、解决信息必填卡点、responsible_role 自动切换责任人）
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.user import User
from app.modules.work_items.defects.models import (
    Defect as DefectModel,
    DefectState as DefectStateModel,
    DefectWorkflowRule as DefectWorkflowRuleModel,
)


class WorkflowValidationError(ValueError):
    """工作流校验异常（携带建议 HTTP 状态码，由 API 层映射为 HTTPException，Facade 调用方可直接捕获）"""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def resolve_role_candidates(defect: DefectModel, role: str | None) -> list[User]:
    """按目标状态的 responsible_role 计算候选责任人列表（为空时不覆盖现有责任人）"""
    if not role:
        return []
    if role == "tester":
        return list(defect.testers or [])
    if role == "developer":
        return list(defect.developers or [])
    if role == "reporter":
        return [defect.reporter] if defect.reporter else []
    if role == "project_manager":
        return list(defect.project_managers or [])
    if role == "product_manager":
        return list(defect.product_managers or [])
    return []


def resolve_initial_assignee_ids(
    role: str | None,
    *,
    creator_id: uuid.UUID,
    tester_ids: list[uuid.UUID],
    developer_ids: list[uuid.UUID],
    project_manager_ids: list[uuid.UUID],
    product_manager_ids: list[uuid.UUID],
) -> list[uuid.UUID]:
    if not role:
        return []
    if role == "tester":
        return list(tester_ids)
    if role == "developer":
        return list(developer_ids)
    if role == "reporter":
        return [creator_id]
    if role == "project_manager":
        return list(project_manager_ids)
    if role == "product_manager":
        return list(product_manager_ids)
    return []


def check_resolution_required(defect: DefectModel, from_status: str, to_status: str) -> str | None:
    """检查『处理中 -> 已完成』必填解决信息卡点，缺失时返回原因文本"""
    if from_status == "处理中" and to_status == "已完成":
        missing: list[str] = []
        if not (defect.root_cause or "").strip():
            missing.append("问题原因")
        if not (defect.fix_suggestion or "").strip():
            missing.append("修复方法及测试建议")
        if not (defect.commit_records or "").strip():
            missing.append("代码提交记录")
        if missing:
            return f"「处理中 → 已完成」需先填写：{'、'.join(missing)}"
    return None


async def get_user_group_codes(db: AsyncSession, user: User) -> list[str]:
    stmt = select(User).where(User.id == user.id).options(selectinload(User.groups))
    user_obj = (await db.execute(stmt)).scalars().first()
    if not user_obj:
        return []
    return [g.group_code for g in (user_obj.groups or []) if g.group_code]


async def validate_transition(
    db: AsyncSession,
    *,
    tenant_id: uuid.UUID,
    actor: User,
    from_status: str,
    to_status: str,
    defect: DefectModel | None = None,
    require_resolution: bool = False,
) -> DefectStateModel:
    """
    校验状态流转合法性并返回目标 DefectState：
    1. 目标状态存在性校验
    2. 非超管校验工作流规则及角色组权限
    3. 可选校验『处理中 -> 已完成』解决信息卡点
    """
    if from_status == to_status:
        raise WorkflowValidationError("目标状态与当前状态相同", status_code=400)

    target_state = (
        await db.execute(
            select(DefectStateModel).where(
                DefectStateModel.tenant_id == tenant_id,
                DefectStateModel.name == to_status,
            )
        )
    ).scalars().first()
    if target_state is None:
        raise WorkflowValidationError(f"目标状态「{to_status}」不存在", status_code=400)

    if not actor.is_superuser:
        rule = (
            await db.execute(
                select(DefectWorkflowRuleModel).where(
                    DefectWorkflowRuleModel.tenant_id == tenant_id,
                    DefectWorkflowRuleModel.from_state == from_status,
                    DefectWorkflowRuleModel.to_state == to_status,
                )
            )
        ).scalars().first()
        if not rule:
            raise WorkflowValidationError(
                f"不存在从「{from_status}」到「{to_status}」的流转规则",
                status_code=403,
            )
        allowed_codes = rule.allowed_group_codes or []
        if allowed_codes:
            user_group_codes = await get_user_group_codes(db, actor)
            if not any(code in allowed_codes for code in user_group_codes):
                raise WorkflowValidationError(
                    f"您的角色组 {user_group_codes} 无权将状态从「{from_status}」流转到「{to_status}」，允许的角色组为: {allowed_codes}",
                    status_code=403,
                )

    if require_resolution and defect is not None:
        err = check_resolution_required(defect, from_status, to_status)
        if err:
            raise WorkflowValidationError(err, status_code=400)

    return target_state


def apply_resolved_timestamp(defect: DefectModel, target_state: DefectStateModel | None, to_status: str) -> None:
    is_closed = target_state.is_closed if target_state else False
    if is_closed or to_status in ("已完成", "已关闭"):
        if not defect.resolved_at:
            defect.resolved_at = datetime.now(timezone.utc)
    else:
        defect.resolved_at = None
