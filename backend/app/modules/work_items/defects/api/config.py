"""
缺陷配置管理 API

包含: 自定义字段, 状态字典, 工作流规则, 描述模板, 缺陷模块配置
"""

import uuid
from typing import Any, List
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.attributes import flag_modified
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_async_session
from app.api.deps import get_current_user
from app.models.user import User
from app.modules.work_items.defects.models import (
    DefectModule as DefectModuleModel,
    DefectFieldConfig as DefectFieldConfigModel,
    DefectState as DefectStateModel,
    DefectWorkflowRule as DefectWorkflowRuleModel,
    DefectTemplate as DefectTemplateModel,
    DefectNotificationConfig as DefectNotificationConfigModel,
    DefectSeverity as DefectSeverityModel,
)
from app.modules.work_items.defects.schemas import (
    DefectModule, DefectModuleCreate, DefectModuleUpdate, DefectModuleRead,
    DefectFieldConfig, DefectFieldConfigCreate, DefectFieldConfigUpdate,
    DefectState, DefectStateCreate, DefectStateUpdate,
    DefectWorkflowRule, DefectWorkflowRuleCreate, DefectWorkflowRuleUpdate,
    DefectTemplate, DefectTemplateCreate, DefectTemplateUpdate,
    DefectNotificationConfig, DefectNotificationConfigCreate, DefectNotificationConfigUpdate,
    DefectSeverity, DefectSeverityCreate, DefectSeverityUpdate,
)

router = APIRouter()


# ---------------------------------------------------------------------------
# 缺陷模块配置
# ---------------------------------------------------------------------------

@router.get("/modules", response_model=List[DefectModule])
async def list_defect_modules(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """获取租户的缺陷模块列表（全量树形）"""
    print(f"DEBUG: Entering list_defect_modules for tenant {current_user.tenant_id}")
    try:
        result = await db.execute(
            select(DefectModuleModel)
            .where(DefectModuleModel.tenant_id == current_user.tenant_id)
            .order_by(DefectModuleModel.sort_order, DefectModuleModel.created_at)
        )
        all_modules = result.scalars().all()
        
        # 使用字典建立 ID 到 字典数据 的映射，初始时 children 为空
        # 使用 to_dict 避免 SQLAlchemy 对象的延迟加载问题
        module_map = {}
        for m in all_modules:
            d = m.to_dict()
            d["children"] = []
            module_map[m.id] = d
            
        roots = []
        for m in all_modules:
            data_obj = module_map[m.id]
            if m.parent_id is None:
                roots.append(data_obj)
            else:
                parent = module_map.get(m.parent_id)
                if parent:
                    parent["children"].append(data_obj)
        
        return roots
    except Exception as e:
        import traceback
        print(f"Error in list_defect_modules: {str(e)}")
        print(traceback.format_exc())
        raise HTTPException(status_code=500, detail=f"Defect module query error: {str(e)}")


@router.post("/modules", response_model=DefectModuleRead)
async def create_defect_module(
    data: DefectModuleCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    if data.parent_id:
        parent = await db.get(DefectModuleModel, data.parent_id)
        if not parent or parent.tenant_id != current_user.tenant_id:
            raise HTTPException(status_code=404, detail="Parent module not found")
        if parent.parent_id:
            raise HTTPException(status_code=400, detail="缺陷模块最多支持两级结构（无法在子模块下再创建子模块）")
            
    obj = DefectModuleModel(tenant_id=current_user.tenant_id, **data.model_dump())
    db.add(obj)
    await db.commit()
    await db.refresh(obj)
    return obj


@router.put("/modules/{module_id}", response_model=DefectModuleRead)
async def update_defect_module(
    module_id: uuid.UUID,
    data: DefectModuleUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    obj = await db.get(DefectModuleModel, module_id)
    if not obj or obj.tenant_id != current_user.tenant_id:
        raise HTTPException(status_code=404, detail="Module not found")
        
    update_data = data.model_dump(exclude_unset=True)
    if "parent_id" in update_data and update_data["parent_id"]:
        if update_data["parent_id"] == module_id:
            raise HTTPException(status_code=400, detail="不能将自己设为父模块")
        parent = await db.get(DefectModuleModel, update_data["parent_id"])
        if parent and parent.parent_id:
            raise HTTPException(status_code=400, detail="缺陷模块最多支持两级结构")

    for field, value in update_data.items():
        setattr(obj, field, value)
    await db.commit()
    await db.refresh(obj)
    return obj


@router.delete("/modules/{module_id}")
async def delete_defect_module(
    module_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    obj = await db.get(DefectModuleModel, module_id)
    if not obj:
        raise HTTPException(status_code=404, detail="Module not found")
    await db.delete(obj)
    await db.commit()
    return {"status": "success"}


# ---------------------------------------------------------------------------
# 自定义字段配置
# ---------------------------------------------------------------------------

@router.get("/fields", response_model=List[DefectFieldConfig])
async def list_field_configs(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    stmt = (
        select(DefectFieldConfigModel)
        .where(DefectFieldConfigModel.tenant_id == current_user.tenant_id)
        .order_by(DefectFieldConfigModel.sort_order, DefectFieldConfigModel.id)
    )
    result = await db.execute(stmt)
    return result.scalars().all()


@router.post("/fields", response_model=DefectFieldConfig)
async def create_field_config(
    data: DefectFieldConfigCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    obj = DefectFieldConfigModel(tenant_id=current_user.tenant_id, **data.model_dump())
    db.add(obj)
    await db.commit()
    await db.refresh(obj)
    return obj


@router.put("/fields/{field_id}", response_model=DefectFieldConfig)
async def update_field_config(
    field_id: uuid.UUID,
    data: DefectFieldConfigUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    obj = await db.get(DefectFieldConfigModel, field_id)
    if not obj:
        raise HTTPException(status_code=404, detail="Field config not found")
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(obj, field, value)
    await db.commit()
    await db.refresh(obj)
    return obj


@router.delete("/fields/{field_id}")
async def delete_field_config(
    field_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    obj = await db.get(DefectFieldConfigModel, field_id)
    if not obj:
        raise HTTPException(status_code=404, detail="Field config not found")
    await db.delete(obj)
    await db.commit()
    return {"status": "success"}


# ---------------------------------------------------------------------------
# 状态字典
# ---------------------------------------------------------------------------

@router.get("/states", response_model=List[DefectState])
async def list_states(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    stmt = (
        select(DefectStateModel)
        .where(DefectStateModel.tenant_id == current_user.tenant_id)
        .order_by(DefectStateModel.sort_order, DefectStateModel.id)
    )
    result = await db.execute(stmt)
    return result.scalars().all()


@router.post("/states", response_model=DefectState)
async def create_state(
    data: DefectStateCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    obj = DefectStateModel(tenant_id=current_user.tenant_id, **data.model_dump())
    db.add(obj)
    await db.commit()
    await db.refresh(obj)
    return obj


@router.put("/states/{state_id}", response_model=DefectState)
async def update_state(
    state_id: uuid.UUID,
    data: DefectStateUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    obj = await db.get(DefectStateModel, state_id)
    if not obj:
        raise HTTPException(status_code=404, detail="State not found")
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(obj, field, value)
    await db.commit()
    await db.refresh(obj)
    return obj


@router.delete("/states/{state_id}")
async def delete_state(
    state_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    obj = await db.get(DefectStateModel, state_id)
    if not obj:
        raise HTTPException(status_code=404, detail="State not found")
    await db.delete(obj)
    await db.commit()
    return {"status": "success"}


@router.post("/states/reorder")
async def reorder_states(
    state_ids: List[uuid.UUID],
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """批量更新状态排序"""
    result = await db.execute(
        select(DefectStateModel).where(DefectStateModel.tenant_id == current_user.tenant_id)
    )
    states = result.scalars().all()
    state_map = {str(s.id): s for s in states}

    for idx, state_id in enumerate(state_ids):
        str_id = str(state_id)
        if str_id in state_map:
            state_map[str_id].sort_order = idx + 1
    
    await db.commit()
    return {"status": "success"}


@router.post("/states/init")
async def init_default_states(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """初始化默认状态和工作流规则"""
    # 1. 默认状态列表（去除冗余「打开」中间态：新建直接指派并流转开发处理）
    default_states = [
        {"name": "新建", "color": "#ff4d4f", "is_default": True, "is_closed": False, "responsible_role": "developer", "sort_order": 1},
        {"name": "待评审", "color": "#faad14", "is_default": False, "is_closed": False, "responsible_role": "project_manager", "sort_order": 2},
        {"name": "处理中", "color": "#fa8c16", "is_default": False, "is_closed": False, "responsible_role": "developer", "sort_order": 3},
        {"name": "重新打开", "color": "#fadb14", "is_default": False, "is_closed": False, "responsible_role": "developer", "sort_order": 4},
        {"name": "已完成", "color": "#52c41a", "is_default": False, "is_closed": False, "responsible_role": "tester", "sort_order": 5},
        {"name": "已关闭", "color": "#8c8c8c", "is_default": False, "is_closed": True, "responsible_role": None, "sort_order": 6},
    ]
    
    for s in default_states:
        stmt = select(DefectStateModel).where(
            DefectStateModel.tenant_id == current_user.tenant_id,
            DefectStateModel.name == s["name"],
        )
        result = await db.execute(stmt)
        if not result.scalars().first():
            db.add(DefectStateModel(tenant_id=current_user.tenant_id, **s))

    # 2. 合理化默认工作流规则（新建/重新打开直通开发处理，异常单可转待评审）
    default_rules = [
        {"from_state": "新建", "to_state": "处理中", "allowed_group_codes": ["DEV", "PM", "ADMIN"]},
        {"from_state": "新建", "to_state": "待评审", "allowed_group_codes": ["QA", "DEV", "PM", "ADMIN"]},
        {"from_state": "待评审", "to_state": "处理中", "allowed_group_codes": ["DEV", "PM", "ADMIN"]},
        {"from_state": "待评审", "to_state": "已关闭", "allowed_group_codes": ["PM", "QA", "ADMIN"]},
        {"from_state": "处理中", "to_state": "已完成", "allowed_group_codes": ["DEV", "ADMIN"]},
        {"from_state": "已完成", "to_state": "已关闭", "allowed_group_codes": ["QA", "ADMIN"]},
        {"from_state": "已完成", "to_state": "重新打开", "allowed_group_codes": ["QA", "ADMIN"]},
        {"from_state": "已关闭", "to_state": "重新打开", "allowed_group_codes": ["QA", "ADMIN"]},
        {"from_state": "重新打开", "to_state": "处理中", "allowed_group_codes": ["DEV", "PM", "ADMIN"]},
        {"from_state": "重新打开", "to_state": "待评审", "allowed_group_codes": ["QA", "DEV", "PM", "ADMIN"]},
    ]
    for r in default_rules:
        stmt = select(DefectWorkflowRuleModel).where(
            DefectWorkflowRuleModel.tenant_id == current_user.tenant_id,
            DefectWorkflowRuleModel.from_state == r["from_state"],
            DefectWorkflowRuleModel.to_state == r["to_state"],
        )
        result = await db.execute(stmt)
        if not result.scalars().first():
            db.add(DefectWorkflowRuleModel(tenant_id=current_user.tenant_id, **r))
            
    await db.commit()
    return {"status": "success"}


# ---------------------------------------------------------------------------
# 工作流规则
# ---------------------------------------------------------------------------

@router.get("/workflow-rules", response_model=List[DefectWorkflowRule])
async def list_workflow_rules(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    stmt = (
        select(DefectWorkflowRuleModel)
        .where(DefectWorkflowRuleModel.tenant_id == current_user.tenant_id)
    )
    result = await db.execute(stmt)
    return result.scalars().all()


@router.post("/workflow-rules", response_model=DefectWorkflowRule)
async def create_workflow_rule(
    data: DefectWorkflowRuleCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    # 检查原状态和目标状态一样的规则是否已存在
    dup_stmt = select(DefectWorkflowRuleModel).where(
        DefectWorkflowRuleModel.tenant_id == current_user.tenant_id,
        DefectWorkflowRuleModel.from_state == data.from_state,
        DefectWorkflowRuleModel.to_state == data.to_state,
    )
    dup_res = await db.execute(dup_stmt)
    if dup_res.scalars().first():
        raise HTTPException(
            status_code=400,
            detail=f"该流转规则「{data.from_state} → {data.to_state}」已存在，如有修改请直接编辑已有规则",
        )

    obj = DefectWorkflowRuleModel(tenant_id=current_user.tenant_id, **data.model_dump())
    db.add(obj)
    await db.commit()
    await db.refresh(obj)
    return obj


@router.put("/workflow-rules/{rule_id}", response_model=DefectWorkflowRule)
async def update_workflow_rule(
    rule_id: uuid.UUID,
    data: DefectWorkflowRuleUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    obj = await db.get(DefectWorkflowRuleModel, rule_id)
    if not obj:
        raise HTTPException(status_code=404, detail="Workflow rule not found")
    
    # 检查是否修改了原状态或目标状态，且产生冲突
    new_from = data.from_state if data.from_state is not None else obj.from_state
    new_to = data.to_state if data.to_state is not None else obj.to_state
    
    if new_from != obj.from_state or new_to != obj.to_state:
        dup_stmt = select(DefectWorkflowRuleModel).where(
            DefectWorkflowRuleModel.tenant_id == current_user.tenant_id,
            DefectWorkflowRuleModel.from_state == new_from,
            DefectWorkflowRuleModel.to_state == new_to,
            DefectWorkflowRuleModel.id != rule_id,
        )
        dup_res = await db.execute(dup_stmt)
        if dup_res.scalars().first():
            raise HTTPException(
                status_code=400,
                detail=f"已存在其他冲突规则「{new_from} → {new_to}」，请直接编辑或删除已有冲突规则",
            )

    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(obj, field, value)
    await db.commit()
    await db.refresh(obj)
    return obj


@router.delete("/workflow-rules/{rule_id}")
async def delete_workflow_rule(
    rule_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    obj = await db.get(DefectWorkflowRuleModel, rule_id)
    if not obj:
        raise HTTPException(status_code=404, detail="Workflow rule not found")
    await db.delete(obj)
    await db.commit()
    return {"status": "success"}


# ---------------------------------------------------------------------------
# 描述模板
# ---------------------------------------------------------------------------

@router.get("/templates", response_model=List[DefectTemplate])
async def list_templates(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    stmt = (
        select(DefectTemplateModel)
        .where(DefectTemplateModel.tenant_id == current_user.tenant_id)
    )
    result = await db.execute(stmt)
    return result.scalars().all()


@router.post("/templates", response_model=DefectTemplate)
async def create_template(
    data: DefectTemplateCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    # 如果设置为默认，清空该租户其他默认模板
    if data.is_default:
        from sqlalchemy import update
        await db.execute(
            update(DefectTemplateModel)
            .where(DefectTemplateModel.tenant_id == current_user.tenant_id)
            .values(is_default=False)
        )
        
    obj = DefectTemplateModel(tenant_id=current_user.tenant_id, **data.model_dump())
    db.add(obj)
    await db.commit()
    await db.refresh(obj)
    return obj


@router.put("/templates/{template_id}", response_model=DefectTemplate)
async def update_template(
    template_id: uuid.UUID,
    data: DefectTemplateUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    obj = await db.get(DefectTemplateModel, template_id)
    if not obj:
        raise HTTPException(status_code=404, detail="Template not found")
        
    update_data = data.model_dump(exclude_unset=True)
    
    # 如果修改为默认，清空该租户其他默认模板
    if update_data.get("is_default"):
        from sqlalchemy import update
        await db.execute(
            update(DefectTemplateModel)
            .where(DefectTemplateModel.tenant_id == current_user.tenant_id)
            .values(is_default=False)
        )
        
    for field, value in update_data.items():
        setattr(obj, field, value)
    await db.commit()
    await db.refresh(obj)
    return obj


@router.delete("/templates/{template_id}")
async def delete_template(
    template_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    obj = await db.get(DefectTemplateModel, template_id)
    if not obj:
        raise HTTPException(status_code=404, detail="Template not found")
    await db.delete(obj)
    await db.commit()
    return {"status": "success"}

# ---------------------------------------------------------------------------
# 通知配置管理
# ---------------------------------------------------------------------------

@router.get("/notification-configs", response_model=List[DefectNotificationConfig])
async def list_notification_configs(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    stmt = select(DefectNotificationConfigModel).where(
        DefectNotificationConfigModel.tenant_id == current_user.tenant_id
    )
    result = await db.execute(stmt)
    return result.scalars().all()


@router.put("/notification-configs/{event_type}", response_model=DefectNotificationConfig)
async def update_notification_config(
    event_type: str,
    data: DefectNotificationConfigUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    # 查找或创建
    stmt = select(DefectNotificationConfigModel).where(
        DefectNotificationConfigModel.tenant_id == current_user.tenant_id,
        DefectNotificationConfigModel.event_type == event_type
    )
    result = await db.execute(stmt)
    obj = result.scalar_one_or_none()
    
    if not obj:
        obj = DefectNotificationConfigModel(
            tenant_id=current_user.tenant_id,
            event_type=event_type,
            template_content=data.template_content,
            enabled=data.enabled if data.enabled is not None else True,
            extra_config=data.extra_config
        )
        db.add(obj)
    else:
        if data.template_content is not None:
            obj.template_content = data.template_content
        if data.enabled is not None:
            obj.enabled = data.enabled
        if data.extra_config is not None:
            # 合并配置
            if obj.extra_config is None:
                obj.extra_config = data.extra_config
            else:
                new_config = dict(obj.extra_config)
                new_config.update(data.extra_config)
                obj.extra_config = new_config
            flag_modified(obj, "extra_config")
            
    await db.commit()
    await db.refresh(obj)
    return obj


# ---------------------------------------------------------------------------
# 严重程度配置管理
# ---------------------------------------------------------------------------

@router.post("/severities/init")
async def init_default_severities(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """初始化默认严重程度"""
    default_severities = [
        {"name": "P0", "color": "#f5222d", "weight": 5.0, "sort_order": 1},
        {"name": "P1", "color": "#fa8c16", "weight": 2.0, "sort_order": 2},
        {"name": "P2", "color": "#fadb14", "weight": 1.0, "sort_order": 3},
        {"name": "P3", "color": "#1890ff", "weight": 0.0, "sort_order": 4},
    ]
    for s in default_severities:
        stmt = select(DefectSeverityModel).where(
            DefectSeverityModel.tenant_id == current_user.tenant_id,
            DefectSeverityModel.name == s["name"],
        )
        result = await db.execute(stmt)
        if not result.scalars().first():
            db.add(DefectSeverityModel(tenant_id=current_user.tenant_id, **s))
    await db.commit()
    return {"status": "success"}


@router.get("/severities", response_model=List[DefectSeverity])
async def list_severities(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """获取缺陷严重程度列表"""
    result = await db.execute(
        select(DefectSeverityModel)
        .where(DefectSeverityModel.tenant_id == current_user.tenant_id)
        .order_by(DefectSeverityModel.sort_order.asc(), DefectSeverityModel.id.asc())
    )
    return result.scalars().all()


@router.post("/severities", response_model=DefectSeverity)
async def create_severity(
    data: DefectSeverityCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """创建严重程度"""
    obj = DefectSeverityModel(tenant_id=current_user.tenant_id, **data.model_dump())
    db.add(obj)
    await db.commit()
    await db.refresh(obj)
    return obj


@router.put("/severities/{severity_id}", response_model=DefectSeverity)
async def update_severity(
    severity_id: uuid.UUID,
    data: DefectSeverityUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """更新严重程度"""
    obj = await db.get(DefectSeverityModel, severity_id)
    if not obj or obj.tenant_id != current_user.tenant_id:
        raise HTTPException(status_code=404, detail="Severity not found")

    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(obj, field, value)

    await db.commit()
    await db.refresh(obj)
    return obj


@router.delete("/severities/{severity_id}")
async def delete_severity(
    severity_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """删除严重程度"""
    obj = await db.get(DefectSeverityModel, severity_id)
    if not obj or obj.tenant_id != current_user.tenant_id:
        raise HTTPException(status_code=404, detail="Severity not found")

    await db.delete(obj)
    await db.commit()
    return {"status": "success"}
