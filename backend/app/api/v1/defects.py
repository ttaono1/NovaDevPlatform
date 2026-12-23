"""
缺陷管理 API

包含: 缺陷 CRUD, 状态流转引擎（防扯皮）, 度量统计接口
"""

import os
import shutil
import uuid
from datetime import datetime, timezone, timedelta
from typing import Any, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status, File, UploadFile, Request
from sqlalchemy import select, func, cast, Date, or_, text
from sqlalchemy.dialects.postgresql import JSONB, ARRAY, TEXT, array
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from app.core.database import get_async_session
from app.api.deps import get_current_user, check_permission
from app.services.notification_service import notification_service
from app.services.in_app_notification_service import in_app_notification_service as notif_svc
from app.models.user import User
from app.models.defect import (
    Defect as DefectModel,
    DefectHistory as DefectHistoryModel,
    DefectWorkflowRule as DefectWorkflowRuleModel,
    DefectModule as DefectModuleModel,
    DefectComment as DefectCommentModel,
    DefectState as DefectStateModel,
    DefectSeverity as DefectSeverityModel,
    DefectFieldConfig as DefectFieldConfigModel,
    DefectTemplate as DefectTemplateModel,
    DefectNotificationConfig as DefectNotificationConfigModel,
    UserDefectPreference as UserDefectPreferenceModel,
    UserDefectView as UserDefectViewModel,
)
from app.models.version import Version as VersionModel
from app.models.project import Project as ProjectModel
from app.models.sys_admin import Group as GroupModel
from app.schemas.defect import (
    DefectRead, DefectCreate, DefectUpdate, DefectStatusTransition,
    DefectHistoryRead, AttachmentInfo,
    DefectCommentCreate, DefectCommentRead,
    DefectState, DefectStateCreate, DefectStateUpdate,
    DefectSeverity, DefectSeverityCreate, DefectSeverityUpdate,
    DefectModule, DefectModuleCreate, DefectModuleUpdate,
    DefectFieldConfig, DefectFieldConfigCreate, DefectFieldConfigUpdate,
    DefectTemplate, DefectTemplateCreate, DefectTemplateUpdate,
    DefectWorkflowRule,
    DailyTrendPoint, ModuleDistribution, VersionStatusDistribution,
    MetricsSummary, DefectListRead, SimpleDistributionItem, UserStatusDistribution,
    DefectNotificationConfig, DefectNotificationConfigUpdate,
    UserDefectPreferenceRead, UserDefectPreferenceUpdate,
    UserDefectViewCreate, UserDefectViewUpdate, UserDefectViewRead
)

def _enrich_defect_attachments(obj, res_schema):
    """填充附件详情（检查物理文件是否存在）"""
    res = res_schema.model_validate(obj)
    details = []
    for url in (obj.attachments or []):
        local_path = url.lstrip('/')
        exists = os.path.exists(local_path)
        details.append(AttachmentInfo(url=url, name=os.path.basename(url), exists=exists))
    res.attachment_details = details
    return res

router = APIRouter()


# ---------------------------------------------------------------------------
# 缺陷 CRUD
# ---------------------------------------------------------------------------

@router.get("", response_model=DefectListRead)
async def list_defects(
    project_id: Optional[uuid.UUID] = Query(None, description="按项目筛选"),
    status: Optional[List[str]] = Query(None, description="按状态筛选"),
    severity: Optional[List[str]] = Query(None, description="按严重程度筛选"),
    module_id: Optional[List[uuid.UUID]] = Query(None, description="按模块筛选（支持多选）"),
    assignee_id: Optional[List[uuid.UUID]] = Query(None, description="按责任人筛选（支持多选）"),
    tester_id: Optional[List[uuid.UUID]] = Query(None, description="按测试人筛选（支持多选）"),
    developer_id: Optional[List[uuid.UUID]] = Query(None, description="按开发人筛选（支持多选）"),
    affected_version_id: Optional[List[uuid.UUID]] = Query(None, description="按影响版本筛选（支持多选）"),
    fix_version_id: Optional[List[uuid.UUID]] = Query(None, description="按修复版本筛选（支持多选）"),
    defect_num: Optional[str] = Query(None, description="按编号筛选"),
    keyword: Optional[str] = Query(None),
    scope: str = Query("all", description="视图范围: all/todo/processed"),
    skip: int = 0,
    limit: int = 50,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
    request: Request = None,
) -> Any:
    """获取缺陷列表"""
    # 1. 基础查询
    stmt = select(DefectModel).where(DefectModel.tenant_id == current_user.tenant_id)
    
    if scope == "todo":
        # 我的待办：分配给我且不处于终态（已关闭）
        closed_states_stmt = select(DefectStateModel.name).where(
            DefectStateModel.tenant_id == current_user.tenant_id,
            DefectStateModel.is_closed == True
        )
        stmt = stmt.where(
            DefectModel.assignees.any(User.id == current_user.id),
            ~DefectModel.status.in_(closed_states_stmt)
        )
    elif scope == "created":
        # 我创建的
        stmt = stmt.where(DefectModel.reporter_id == current_user.id)
    elif scope == "processed":
        history_subquery = select(DefectHistoryModel.defect_id).where(DefectHistoryModel.operator_id == current_user.id)
        comment_subquery = select(DefectCommentModel.defect_id).where(DefectCommentModel.user_id == current_user.id)
        stmt = stmt.where(
            (DefectModel.id.in_(history_subquery)) | (DefectModel.id.in_(comment_subquery))
        )

    # 3. 业务筛选逻辑
    if project_id:
        stmt = stmt.where(DefectModel.project_id == project_id)
    EMPTY_UUID = uuid.UUID("00000000-0000-0000-0000-000000000000")
    if assignee_id:
        has_empty = EMPTY_UUID in assignee_id
        real_ids = [uid for uid in assignee_id if uid != EMPTY_UUID]
        conditions = []
        if real_ids:
            conditions.append(DefectModel.assignees.any(User.id.in_(real_ids)))
        if has_empty:
            conditions.append(~DefectModel.assignees.any())
        if conditions:
            stmt = stmt.where(or_(*conditions))
    if tester_id:
        has_empty = EMPTY_UUID in tester_id
        real_ids = [uid for uid in tester_id if uid != EMPTY_UUID]
        conditions = []
        if real_ids:
            conditions.append(DefectModel.testers.any(User.id.in_(real_ids)))
        if has_empty:
            conditions.append(~DefectModel.testers.any())
        if conditions:
            stmt = stmt.where(or_(*conditions))
    if developer_id:
        has_empty = EMPTY_UUID in developer_id
        real_ids = [uid for uid in developer_id if uid != EMPTY_UUID]
        conditions = []
        if real_ids:
            conditions.append(DefectModel.developers.any(User.id.in_(real_ids)))
        if has_empty:
            conditions.append(~DefectModel.developers.any())
        if conditions:
            stmt = stmt.where(or_(*conditions))
    if affected_version_id:
        has_empty = EMPTY_UUID in affected_version_id
        real_ids = [uid for uid in affected_version_id if uid != EMPTY_UUID]
        conditions = []
        if real_ids:
            conditions.append(DefectModel.affected_version_id.in_(real_ids))
        if has_empty:
            conditions.append(DefectModel.affected_version_id == None)
        if conditions:
            stmt = stmt.where(or_(*conditions))
    if fix_version_id:
        has_empty = EMPTY_UUID in fix_version_id
        real_ids = [uid for uid in fix_version_id if uid != EMPTY_UUID]
        conditions = []
        if real_ids:
            conditions.append(DefectModel.fix_version_id.in_(real_ids))
        if has_empty:
            conditions.append(DefectModel.fix_version_id == None)
        if conditions:
            stmt = stmt.where(or_(*conditions))
    if status:
        stmt = stmt.where(DefectModel.status.in_(status))
    if severity:
        stmt = stmt.where(DefectModel.severity.in_(severity))
    if module_id:
        has_empty = EMPTY_UUID in module_id
        real_ids = [uid for uid in module_id if uid != EMPTY_UUID]
        conditions = []
        if real_ids:
            # 层级式搜索逻辑：如果选中了父节点，自动包含其所有二级子节点
            # 由于我们限制最多只有两级，一次查询即可找到所有相关 ID
            m_stmt = select(DefectModuleModel.id).where(
                or_(
                    DefectModuleModel.id.in_(real_ids),
                    DefectModuleModel.parent_id.in_(real_ids)
                )
            )
            m_res = await db.execute(m_stmt)
            all_relevant_module_ids = m_res.scalars().all()
            if all_relevant_module_ids:
                conditions.append(DefectModel.module_id.in_(all_relevant_module_ids))
            else:
                if not has_empty:
                    conditions.append(text("1=0"))
        if has_empty:
            conditions.append(DefectModel.module_id == None)
        if conditions:
            stmt = stmt.where(or_(*conditions))
    if defect_num:
        stmt = stmt.where(DefectModel.defect_num.ilike(f"%{defect_num}%"))
    if keyword:
        stmt = stmt.where(
            or_(
                DefectModel.title.ilike(f"%{keyword}%"),
                DefectModel.description.ilike(f"%{keyword}%")
            )
        )
    
    try:
        # 3.1 获取分页数据前，先处理自定义字段过滤 (cf_xxx)
        if request:
            # 预先获取租户下所有可筛选的字段配置
            cf_configs_stmt = select(DefectFieldConfigModel).where(
                DefectFieldConfigModel.tenant_id == current_user.tenant_id,
                DefectFieldConfigModel.is_filterable == True
            )
            cf_configs_res = await db.execute(cf_configs_stmt)
            filterable_cf_map = {cfg.field_key: cfg for cfg in cf_configs_res.scalars().all()}

            import json
            # 聚合查询参数，支持同名 key (如 ?cf_tags=A&cf_tags=B)
            params_map = {}
            for k, v in request.query_params.multi_items():
                if not v: continue
                if k not in params_map:
                    params_map[k] = []
                params_map[k].append(v)

            for key, values in params_map.items():
                if not key.startswith("cf_"):
                    continue
                
                # 获取第一个值用于单值逻辑
                value = values[0]
                
                # 处理日期范围 cf_xxx_start / cf_xxx_end
                if key.endswith("_start"):
                    cf_key = key[3:-6]
                    if cf_key in filterable_cf_map and filterable_cf_map[cf_key].field_type == 'date':
                        # 使用字符串比较而非 cast(Date)，防止 DB 脏数据导致转型失败
                        stmt = stmt.where(DefectModel.custom_data[cf_key].astext >= value)
                elif key.endswith("_end"):
                    cf_key = key[3:-4]
                    if cf_key in filterable_cf_map and filterable_cf_map[cf_key].field_type == 'date':
                        stmt = stmt.where(DefectModel.custom_data[cf_key].astext <= value)
                else:
                    cf_key = key[3:]
                    field_cfg = filterable_cf_map.get(cf_key)
                    if field_cfg:
                        if value == "__empty__":
                            stmt = stmt.where(
                                or_(
                                    DefectModel.custom_data[cf_key] == None,
                                    DefectModel.custom_data[cf_key].astext == "",
                                    DefectModel.custom_data[cf_key].astext == "[]"
                                )
                            )
                        elif field_cfg.field_type in ["input", "textarea"]:
                            # 模糊匹配 (取第一个非空值)
                            stmt = stmt.where(DefectModel.custom_data[cf_key].astext.ilike(f"%{value}%"))
                        elif field_cfg.field_type == "multi_select":
                            # 包含匹配 (支持「包含任意一个」选中值)
                            search_values = []
                            for v in values:
                                if ',' in v: search_values.extend(v.split(','))
                                else: search_values.append(v)
                            
                            if search_values:
                                has_empty = "__empty__" in search_values
                                real_values = [v for v in search_values if v != "__empty__"]
                                conditions = []
                                if real_values:
                                    conditions.append(DefectModel.custom_data[cf_key].op("?|")(cast(array(real_values), ARRAY(TEXT))))
                                if has_empty:
                                    conditions.append(
                                        or_(
                                            DefectModel.custom_data[cf_key] == None,
                                            DefectModel.custom_data[cf_key].astext == "",
                                            DefectModel.custom_data[cf_key].astext == "[]"
                                        )
                                    )
                                if conditions:
                                    stmt = stmt.where(or_(*conditions))
                        elif field_cfg.field_type == "select":
                            # 支持单选字段的多值过滤 (IN)
                            search_values = []
                            for v in values:
                                if ',' in v: search_values.extend(v.split(','))
                                else: search_values.append(v)
                            
                            if search_values:
                                has_empty = "__empty__" in search_values
                                real_values = [v for v in search_values if v != "__empty__"]
                                conditions = []
                                if real_values:
                                    if len(real_values) > 1:
                                        conditions.append(DefectModel.custom_data[cf_key].astext.in_(real_values))
                                    else:
                                        conditions.append(DefectModel.custom_data[cf_key].astext == real_values[0])
                                if has_empty:
                                    conditions.append(
                                        or_(
                                            DefectModel.custom_data[cf_key] == None,
                                            DefectModel.custom_data[cf_key].astext == "",
                                            DefectModel.custom_data[cf_key].astext == "[]"
                                        )
                                    )
                                if conditions:
                                    stmt = stmt.where(or_(*conditions))
                        else:
                            # 精确匹配
                            stmt = stmt.where(DefectModel.custom_data[cf_key].astext == value)

        # 4. 获取总数 (在分页前执行)
        count_stmt = select(func.count()).select_from(stmt.subquery())
        total_res = await db.execute(count_stmt)
        total_count = total_res.scalar_one()
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=500,
            detail=f"Defect filter engine error: {str(e)}"
        )

    # 5. 获取分页数据
    stmt = (
        stmt.order_by(DefectModel.created_at.desc(), DefectModel.id.asc())
        .offset(skip)
        .limit(limit)
        .options(
            selectinload(DefectModel.assignees),
            selectinload(DefectModel.testers),
            selectinload(DefectModel.developers),
            selectinload(DefectModel.project_managers),
            selectinload(DefectModel.product_managers),
            selectinload(DefectModel.reporter),
            selectinload(DefectModel.project),
            selectinload(DefectModel.module).selectinload(DefectModuleModel.parent),
            selectinload(DefectModel.affected_version),
            selectinload(DefectModel.fix_version),
            selectinload(DefectModel.histories).selectinload(DefectHistoryModel.operator),
            selectinload(DefectModel.comments).selectinload(DefectCommentModel.user)
        )
    )

    result = await db.execute(stmt)
    items = result.scalars().all()
    
    return {"items": items, "total": total_count}


@router.post("", response_model=DefectRead, status_code=status.HTTP_201_CREATED)
async def create_defect(
    data: DefectCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """创建缺陷"""
    # 获取默认状态
    default_status = data.status or "新建"

    # 新建时，根据初始状态设置责任人
    initial_state_stmt = select(DefectStateModel).where(
        DefectStateModel.tenant_id == current_user.tenant_id,
        DefectStateModel.name == default_status
    )
    initial_state_res = await db.execute(initial_state_stmt)
    initial_state = initial_state_res.scalars().first()
    
    if initial_state and initial_state.responsible_role:
        role = initial_state.responsible_role
        if role == "tester":
            data.assignee_ids = list(data.tester_ids)
        elif role == "developer":
            data.assignee_ids = list(data.developer_ids)
        elif role == "reporter":
            data.assignee_ids = [current_user.id]
        elif role == "project_manager":
            data.assignee_ids = list(data.project_manager_ids)
        elif role == "product_manager":
            data.assignee_ids = list(data.product_manager_ids)
    
    if not data.assignee_ids:
        data.assignee_ids = [current_user.id]

    # 自动获取项目经理和产品经理
    if not data.project_manager_ids or not data.product_manager_ids:
        # 使用 select + selectinload 确保在异步环境下能获取到多对多关联数据
        stmt = select(ProjectModel).where(ProjectModel.id == data.project_id).options(
            selectinload(ProjectModel.project_managers),
            selectinload(ProjectModel.product_owners)
        )
        project_res = await db.execute(stmt)
        project_obj = project_res.scalars().first()
        
        if project_obj:
            if not data.project_manager_ids:
                data.project_manager_ids = [u.id for u in project_obj.project_managers]
            if not data.product_manager_ids:
                data.product_manager_ids = [u.id for u in project_obj.product_owners]

    # 生成业务 ID (DTS + YYYYMMDD + 0001)
    # 使用 MAX 获取今日最大编号，避免并发 COUNT 相同导致重复（竞态条件）
    today_dt = datetime.now(timezone.utc)
    date_str = today_dt.strftime("%Y%m%d")
    prefix = f"DTS{date_str}"
    
    # 查询今日已有编号的最大序号（比COUNT更安全，避免并发冲突）
    max_num_stmt = select(func.max(DefectModel.defect_num)).where(
        DefectModel.tenant_id == current_user.tenant_id,
        DefectModel.defect_num.like(f"{prefix}%")
    )
    max_num_res = await db.execute(max_num_stmt)
    max_num = max_num_res.scalar()
    
    if max_num and max_num.startswith(prefix):
        try:
            last_seq = int(max_num[len(prefix):])
        except ValueError:
            last_seq = 0
    else:
        last_seq = 0
    defect_num = f"{prefix}{last_seq + 1:04d}"

    obj = DefectModel(
        tenant_id=current_user.tenant_id,
        reporter_id=current_user.id,
        defect_num=defect_num,
        **data.model_dump(exclude={
            "assignee_ids", "tester_ids", "developer_ids", 
            "project_manager_ids", "product_manager_ids"
        }),
    )
    
    # 显式处理多对多关系
    role_map = {
        "assignee_ids": "assignees",
        "tester_ids": "testers",
        "developer_ids": "developers",
        "project_manager_ids": "project_managers",
        "product_manager_ids": "product_managers"
    }
    for id_field, relation_field in role_map.items():
        ids = getattr(data, id_field)
        if ids:
            res = await db.execute(select(User).where(User.id.in_(ids)))
            setattr(obj, relation_field, list(res.scalars().all()))

    db.add(obj)
    await db.flush()

    # 记录初始历史
    history = DefectHistoryModel(
        defect_id=obj.id,
        operator_id=current_user.id,
        from_status=None,
        to_status=default_status,
        comment="创建缺陷",
    )
    db.add(history)
    await db.commit()

    # Preload all relationships to avoid MissingGreenlet during serialization
    stmt = select(DefectModel).where(DefectModel.id == obj.id).options(
        selectinload(DefectModel.assignees),
        selectinload(DefectModel.testers),
        selectinload(DefectModel.developers),
        selectinload(DefectModel.project_managers),
        selectinload(DefectModel.product_managers),
        selectinload(DefectModel.reporter),
        selectinload(DefectModel.project),
        selectinload(DefectModel.module).selectinload(DefectModuleModel.parent),
        selectinload(DefectModel.affected_version),
        selectinload(DefectModel.fix_version),
        selectinload(DefectModel.histories).selectinload(DefectHistoryModel.operator),
        selectinload(DefectModel.comments).selectinload(DefectCommentModel.user)
    ).execution_options(populate_existing=True)
    res = await db.execute(stmt)
    obj = res.scalars().first()

    # 触发新缺陷创建通知（群广播保留兼容 + 独立飞书 1v1 责任人私聊交互卡）
    try:
        await notification_service.trigger_defect_notification(obj, "defect_created", db)
    except Exception as e:
        print(f"Failed to trigger defect creation notification: {e}")

    try:
        from app.modules.ai_platform.facade import ai_service
        await ai_service.notify_defect_assigned(db, obj, actor=current_user)
    except Exception as e:
        print(f"Failed to trigger 1v1 private feishu defect card: {e}")

    # 【站内通知】责任人指派通知
    try:
        recipient_ids = [u.id for u in obj.assignees]
        if recipient_ids:
            await notif_svc.notify(
                db=db,
                tenant_id=current_user.tenant_id,
                source="defect",
                type_="assign",
                recipients=recipient_ids,
                title=f"缺陷指派给您: {obj.defect_num}",
                content=f"{current_user.full_name or current_user.username} 创建了缺陷 [{obj.title}] 并指派给您处理",
                sender_id=current_user.id,
                link_type="defect",
                link_id=obj.defect_num,
            )
            await db.commit()
    except Exception as e:
        print(f"[InApp] Failed to send defect assign notification: {e}")

    return _enrich_defect_attachments(obj, DefectRead)


# ---------------------------------------------------------------------------
# 个人偏好设置
# ---------------------------------------------------------------------------

@router.get("/my-preference", response_model=UserDefectPreferenceRead)
async def get_my_preference(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session)
):
    """获取当前用户的缺陷通知偏好"""
    stmt = select(UserDefectPreferenceModel).where(
        UserDefectPreferenceModel.user_id == current_user.id,
        UserDefectPreferenceModel.tenant_id == current_user.tenant_id
    )
    res = await db.execute(stmt)
    pref = res.scalars().first()
    
    if not pref:
        # 如果不存在，返回默认值
        return {
            "user_id": current_user.id,
            "tenant_id": current_user.tenant_id,
            "todo_reminder_enabled": True
        }
        
    return pref

@router.put("/my-preference", response_model=UserDefectPreferenceRead)
async def update_my_preference(
    data: UserDefectPreferenceUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session)
):
    """更新当前用户的缺陷通知偏好"""
    stmt = select(UserDefectPreferenceModel).where(
        UserDefectPreferenceModel.user_id == current_user.id,
        UserDefectPreferenceModel.tenant_id == current_user.tenant_id
    )
    res = await db.execute(stmt)
    pref = res.scalars().first()
    
    try:
        if not pref:
            pref = UserDefectPreferenceModel(
                user_id=current_user.id,
                tenant_id=current_user.tenant_id,
                todo_reminder_enabled=data.todo_reminder_enabled,
                custom_views_config=data.custom_views_config
            )
            db.add(pref)
        else:
            if data.todo_reminder_enabled is not None:
                pref.todo_reminder_enabled = data.todo_reminder_enabled
            if data.custom_views_config is not None:
                pref.custom_views_config = data.custom_views_config
        await db.commit()
    except IntegrityError:
        await db.rollback()
        # 并发创建冲突，重新获取已插入的记录并更新
        res = await db.execute(stmt)
        pref = res.scalars().first()
        if pref:
            if data.todo_reminder_enabled is not None:
                pref.todo_reminder_enabled = data.todo_reminder_enabled
            if data.custom_views_config is not None:
                pref.custom_views_config = data.custom_views_config
            await db.commit()
            
    await db.refresh(pref)
    return pref


# ---------------------------------------------------------------------------
# 自定义视图 API
# ---------------------------------------------------------------------------

@router.get("/custom-views", response_model=List[UserDefectViewRead])
async def list_my_custom_views(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """获取当前用户的所有自定义视图（包含本租户的公共视图）"""
    stmt = select(UserDefectViewModel).where(
        or_(
            UserDefectViewModel.user_id == current_user.id,
            UserDefectViewModel.is_public == True
        ),
        UserDefectViewModel.tenant_id == current_user.tenant_id
    ).order_by(UserDefectViewModel.created_at.asc())
    res = await db.execute(stmt)
    return res.scalars().all()


@router.post("/custom-views", response_model=UserDefectViewRead)
async def create_custom_view(
    data: UserDefectViewCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """创建自定义视图"""
    stmt = select(UserDefectViewModel).where(
        UserDefectViewModel.user_id == current_user.id,
        UserDefectViewModel.tenant_id == current_user.tenant_id,
        UserDefectViewModel.name == data.name
    )
    res = await db.execute(stmt)
    if res.scalars().first():
        raise HTTPException(status_code=400, detail="视图名称已存在")

    view = UserDefectViewModel(
        user_id=current_user.id,
        tenant_id=current_user.tenant_id,
        name=data.name,
        filter_query=data.filter_query,
        is_public=data.is_public
    )
    db.add(view)
    await db.commit()
    await db.refresh(view)
    return view


@router.get("/custom-views/{view_id}", response_model=UserDefectViewRead)
async def get_custom_view_detail(
    view_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """获取指定自定义视图详情"""
    stmt = select(UserDefectViewModel).where(
        UserDefectViewModel.id == view_id,
        UserDefectViewModel.tenant_id == current_user.tenant_id
    )
    res = await db.execute(stmt)
    view = res.scalars().first()
    if not view:
        raise HTTPException(status_code=404, detail="视图未找到")
    return view


@router.put("/custom-views/{view_id}", response_model=UserDefectViewRead)
async def update_custom_view(
    view_id: uuid.UUID,
    data: UserDefectViewUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """更新自定义视图"""
    stmt = select(UserDefectViewModel).where(
        UserDefectViewModel.id == view_id,
        UserDefectViewModel.tenant_id == current_user.tenant_id
    )
    res = await db.execute(stmt)
    view = res.scalars().first()
    if not view:
        raise HTTPException(status_code=404, detail="视图未找到")
    if view.user_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="您不是该视图的创建者，无权修改此视图")

    if data.name != view.name:
        dup_stmt = select(UserDefectViewModel).where(
            UserDefectViewModel.user_id == view.user_id,
            UserDefectViewModel.tenant_id == current_user.tenant_id,
            UserDefectViewModel.name == data.name
        )
        dup_res = await db.execute(dup_stmt)
        if dup_res.scalars().first():
            raise HTTPException(status_code=400, detail="视图名称已存在")

    view.name = data.name
    view.filter_query = data.filter_query
    view.is_public = data.is_public
    await db.commit()
    await db.refresh(view)
    return view


@router.delete("/custom-views/{view_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_custom_view(
    view_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
):
    """删除自定义视图"""
    stmt = select(UserDefectViewModel).where(
        UserDefectViewModel.id == view_id,
        UserDefectViewModel.tenant_id == current_user.tenant_id
    )
    res = await db.execute(stmt)
    view = res.scalars().first()
    if not view:
        raise HTTPException(status_code=404, detail="视图未找到")
    if view.user_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="您不是该视图的创建者，无权删除此视图")

    await db.delete(view)
    await db.commit()


@router.get("/{defect_id}", response_model=DefectRead)
async def get_defect(
    defect_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """获取缺陷详情"""
    parsed_uuid = None
    try:
        parsed_uuid = uuid.UUID(defect_id)
    except ValueError:
        pass

    if parsed_uuid:
        cond = DefectModel.id == parsed_uuid
    else:
        cond = DefectModel.defect_num == defect_id

    stmt = select(DefectModel).where(cond).options(
        selectinload(DefectModel.assignees),
        selectinload(DefectModel.testers),
        selectinload(DefectModel.developers),
        selectinload(DefectModel.project_managers),
        selectinload(DefectModel.product_managers),
        selectinload(DefectModel.reporter),
        selectinload(DefectModel.project),
        selectinload(DefectModel.module).selectinload(DefectModuleModel.parent),
        selectinload(DefectModel.affected_version),
        selectinload(DefectModel.fix_version),
        selectinload(DefectModel.histories).selectinload(DefectHistoryModel.operator),
        selectinload(DefectModel.comments).selectinload(DefectCommentModel.user)
    )
    res = await db.execute(stmt)
    obj = res.scalars().first()
    
    if not obj or obj.tenant_id != current_user.tenant_id:
        raise HTTPException(status_code=404, detail="Defect not found")
    
    # 填充附件详情（检查物理文件是否存在）
    return _enrich_defect_attachments(obj, DefectRead)


@router.put("/{defect_id}", response_model=DefectRead)
async def update_defect(
    defect_id: uuid.UUID,
    data: DefectUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """更新缺陷基础信息"""
    # 390: fetch with assignees preloaded to avoid MissingGreenlet during comparison
    stmt = select(DefectModel).where(DefectModel.id == defect_id).options(selectinload(DefectModel.assignees))
    res = await db.execute(stmt)
    obj = res.scalars().first()
    
    if not obj or obj.tenant_id != current_user.tenant_id:
        raise HTTPException(status_code=404, detail="Defect not found")

    # 记录原始责任人列表，用于判断是否变更
    old_assignee_ids = set(obj.assignee_ids)
    assignee_changed = False

    role_fields = ["assignee_ids", "tester_ids", "developer_ids", "project_manager_ids", "product_manager_ids"]
    role_map = {
        "assignee_ids": "assignees",
        "tester_ids": "testers",
        "developer_ids": "developers",
        "project_manager_ids": "project_managers",
        "product_manager_ids": "product_managers"
    }
    
    update_data = data.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        if field in role_fields:
            if value is not None:
                res = await db.execute(select(User).where(User.id.in_(value)))
                new_users = list(res.scalars().all())
                setattr(obj, role_map[field], new_users)
                
                if field == "assignee_ids" and set(value) != old_assignee_ids:
                    assignee_changed = True
        else:
            setattr(obj, field, value)

    await db.commit()
    
    # 如果责任人发生变更，手动触发一次通知（含独立飞书 1v1 责任人私聊交互卡）
    if assignee_changed:
        try:
            await notification_service.trigger_defect_notification(obj, "manual_notify", db)
        except Exception as e:
            print(f"Failed to trigger assignee change notification: {e}")

        try:
            from app.modules.ai_platform.facade import ai_service
            await ai_service.notify_defect_assigned(db, obj, actor=current_user)
        except Exception as e:
            print(f"Failed to trigger 1v1 private feishu assignee card: {e}")

        # 【站内通知】责任人变更通知
        try:
            recipient_ids = [u.id for u in obj.assignees]
            if recipient_ids:
                await notif_svc.notify(
                    db=db,
                    tenant_id=current_user.tenant_id,
                    source="defect",
                    type_="assign",
                    recipients=recipient_ids,
                    title=f"缺陷已重新指派给您: {obj.defect_num}",
                    content=f"{current_user.full_name or current_user.username} 将缺陷 [{obj.title}] 指派给您处理",
                    sender_id=current_user.id,
                    link_type="defect",
                    link_id=obj.defect_num,
                )
                await db.commit()
        except Exception as e:
            print(f"[InApp] Failed to send assignee change notification: {e}")

    # Preload roles for serialization
    stmt = select(DefectModel).where(DefectModel.id == obj.id).options(
        selectinload(DefectModel.assignees),
        selectinload(DefectModel.testers),
        selectinload(DefectModel.developers),
        selectinload(DefectModel.project_managers),
        selectinload(DefectModel.product_managers),
        selectinload(DefectModel.reporter),
        selectinload(DefectModel.project),
        selectinload(DefectModel.module).selectinload(DefectModuleModel.parent),
        selectinload(DefectModel.affected_version),
        selectinload(DefectModel.fix_version),
        selectinload(DefectModel.histories).selectinload(DefectHistoryModel.operator),
        selectinload(DefectModel.comments).selectinload(DefectCommentModel.user)
    ).execution_options(populate_existing=True)
    res = await db.execute(stmt)
    obj = res.scalars().first()
    return _enrich_defect_attachments(obj, DefectRead)


@router.delete("/{defect_id}")
async def delete_defect(
    defect_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """删除缺陷"""
    obj = await db.get(DefectModel, defect_id)
    if not obj or obj.tenant_id != current_user.tenant_id:
        raise HTTPException(status_code=404, detail="Defect not found")
    
    # 权限校验：仅允许 创建人 或 管理员 删除
    if not (current_user.is_superuser or obj.reporter_id == current_user.id):
        raise HTTPException(status_code=403, detail="没有删除权限，仅限创建人或管理员操作")
        
    await db.delete(obj)
    await db.commit()
    return {"status": "success"}


# ---------------------------------------------------------------------------
# 缺陷评论接口
# ---------------------------------------------------------------------------

@router.post("/{defect_id}/comments", response_model=DefectCommentRead)
async def create_comment(
    defect_id: uuid.UUID,
    data: DefectCommentCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """发表交流备注"""
    defect = await db.get(DefectModel, defect_id)
    if not defect:
        raise HTTPException(status_code=404, detail="缺陷不存在")
    
    comment = DefectCommentModel(
        defect_id=defect_id,
        user_id=current_user.id,
        content=data.content
    )
    db.add(comment)
    await db.commit()
    await db.refresh(comment)

    # 【站内通知】评论 @ 人通知
    try:
        import re
        # 1. 尝试从富文本 data-id 属性提取（Quill 插件自带格式）
        mentioned_ids_raw = re.findall(r'data-(?:user-)?id=[\'"]([0-9a-fA-F\-]{36})[\'"]', data.content or "")
        mentioned_uuids = [uuid.UUID(m) for m in mentioned_ids_raw]
        
        # 2. 备用：从 HTML 中清除标签后，解析纯文本 "@用户名" 或 "@姓名" 格式
        plain_text = re.sub(r'<[^>]+>', ' ', data.content or "")
        potential_names = []
        for match in re.finditer(r'@([^\s<]+)', plain_text):
            name_raw = match.group(1)
            # 去除名字末尾可能带有的常见中英文标点符号
            name_clean = re.split(r'[,.!?:;，。！？：；\s]', name_raw)[0].strip()
            if name_clean:
                potential_names.append(name_clean)
                
        if potential_names:
            # 在数据库中匹配 username 或 full_name 为这些潜在名字的用户
            stmt = select(User).where(
                User.tenant_id == current_user.tenant_id,
                or_(
                    User.username.in_(potential_names),
                    User.full_name.in_(potential_names)
                )
            )
            res = await db.execute(stmt)
            for u in res.scalars().all():
                if u.id not in mentioned_uuids:
                    mentioned_uuids.append(u.id)
                    
        if mentioned_uuids:
            # 清理 HTML 标签并保留单行文本（限制长度在合理范围）
            comment_snippet = re.sub(r'<[^>]+>', ' ', data.content or "").strip()
            comment_snippet = re.sub(r'\s+', ' ', comment_snippet)
            if len(comment_snippet) > 120:
                comment_snippet = comment_snippet[:117] + "..."
                
            notification_content = (
                f"{current_user.full_name or current_user.username} 在缺陷 [{defect.defect_num}] 的评论中@了您：\n"
                f"{comment_snippet}"
            )
            
            await notif_svc.notify(
                db=db,
                tenant_id=current_user.tenant_id,
                source="defect",
                type_="comment_mention",
                recipients=mentioned_uuids,
                title="有人在评论中提到了您",
                content=notification_content,
                sender_id=current_user.id,
                link_type="defect",
                link_id=defect.defect_num if hasattr(defect, 'defect_num') else str(defect_id),
            )
            await db.commit()
    except Exception as e:
        print(f"[InApp] Failed to send mention notification: {e}")

    return comment


@router.get("/{defect_id}/comments", response_model=List[DefectCommentRead])
async def list_comments(
    defect_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """获取缺陷交流备注列表"""
    result = await db.execute(
        select(DefectCommentModel)
        .where(DefectCommentModel.defect_id == defect_id)
        .order_by(DefectCommentModel.created_at.asc())
    )
    return result.scalars().all()


@router.put("/{defect_id}/comments/{comment_id}", response_model=DefectCommentRead)
async def update_comment(
    defect_id: uuid.UUID,
    comment_id: uuid.UUID,
    data: DefectCommentCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """编辑交流备注"""
    comment = await db.get(DefectCommentModel, comment_id)
    if not comment:
        raise HTTPException(status_code=404, detail="交流备注不存在")
    
    if comment.defect_id != defect_id:
        raise HTTPException(status_code=400, detail="交流备注与缺陷不匹配")
        
    if comment.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="只能编辑自己提交的评论")
    
    is_changed = comment.content != data.content
    comment.content = data.content
    comment.updated_at = datetime.utcnow()
    await db.commit()
    
    # 获取缺陷对象用于获取缺陷编号
    defect = await db.get(DefectModel, defect_id)
    
    # 【站内通知】评论编辑 @ 人通知 (仅在内容有实际修改时触发)
    if is_changed and defect:
        try:
            import re
            # 1. 尝试从富文本 data-id 属性提取
            mentioned_ids_raw = re.findall(r'data-(?:user-)?id=[\'"]([0-9a-fA-F\-]{36})[\'"]', data.content or "")
            mentioned_uuids = [uuid.UUID(m) for m in mentioned_ids_raw]
            
            # 2. 备用：从 HTML 中清除标签后，解析纯文本 "@用户名" 或 "@姓名" 格式
            plain_text = re.sub(r'<[^>]+>', ' ', data.content or "")
            potential_names = []
            for match in re.finditer(r'@([^\s<]+)', plain_text):
                name_raw = match.group(1)
                name_clean = re.split(r'[,.!?:;，。！？：；\s]', name_raw)[0].strip()
                if name_clean:
                    potential_names.append(name_clean)
                    
            if potential_names:
                stmt = select(User).where(
                    User.tenant_id == current_user.tenant_id,
                    or_(
                        User.username.in_(potential_names),
                        User.full_name.in_(potential_names)
                    )
                )
                res = await db.execute(stmt)
                for u in res.scalars().all():
                    if u.id not in mentioned_uuids:
                        mentioned_uuids.append(u.id)
                        
            if mentioned_uuids:
                comment_snippet = re.sub(r'<[^>]+>', ' ', data.content or "").strip()
                comment_snippet = re.sub(r'\s+', ' ', comment_snippet)
                if len(comment_snippet) > 120:
                    comment_snippet = comment_snippet[:117] + "..."
                    
                notification_content = (
                    f"{current_user.full_name or current_user.username} 在缺陷 [{defect.defect_num}] 的评论中@了您：\n"
                    f"{comment_snippet}"
                )
                
                await notif_svc.notify(
                    db=db,
                    tenant_id=current_user.tenant_id,
                    source="defect",
                    type_="comment_mention",
                    recipients=mentioned_uuids,
                    title="有人在评论中提到了您",
                    content=notification_content,
                    sender_id=current_user.id,
                    link_type="defect",
                    link_id=defect.defect_num if hasattr(defect, 'defect_num') else str(defect_id),
                )
                await db.commit()
        except Exception as e:
            print(f"[InApp] Failed to send mention notification on edit: {e}")
            
    result = await db.execute(
        select(DefectCommentModel)
        .where(DefectCommentModel.id == comment_id)
        .options(selectinload(DefectCommentModel.user))
    )
    return result.scalar_one_or_none()


# ---------------------------------------------------------------------------
# 状态流转引擎 🌟核心🌟
# ---------------------------------------------------------------------------

@router.put("/{defect_id}/status", response_model=DefectRead)
async def transition_defect_status(
    defect_id: uuid.UUID,
    data: DefectStatusTransition,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """
    缺陷状态流转引擎

    1. 查工作流规则，验证当前用户角色是否有权限执行此流转
    2. 合法则更新状态，记录历史
    3. 非法则返回 403
    """
    # ---- FETCH WITH RELATIONSHIPS ----
    stmt = select(DefectModel).where(DefectModel.id == defect_id).options(
        selectinload(DefectModel.reporter),
        selectinload(DefectModel.assignees),
        selectinload(DefectModel.testers),
        selectinload(DefectModel.developers),
        selectinload(DefectModel.project_managers),
        selectinload(DefectModel.product_managers)
    )
    res = await db.execute(stmt)
    obj = res.scalars().first()
    # ---------------------------------
    if not obj or obj.tenant_id != current_user.tenant_id:
        raise HTTPException(status_code=404, detail="Defect not found")

    current_status = obj.status
    target_status = data.to_status

    if current_status == target_status:
        raise HTTPException(status_code=400, detail="目标状态与当前状态相同")

    # 获取当前用户的 group_codes
    user_with_groups = await db.execute(
        select(User).where(User.id == current_user.id)
    )
    user_obj = user_with_groups.scalars().first()
    user_group_codes = [g.group_code for g in (user_obj.groups or []) if g.group_code]

    # 超级管理员直接放行
    if not current_user.is_superuser:
        # 查询适用的工作流规则（租户级通用工作流规则）
        rule_stmt = select(DefectWorkflowRuleModel).where(
            DefectWorkflowRuleModel.tenant_id == current_user.tenant_id,
            DefectWorkflowRuleModel.from_state == current_status,
            DefectWorkflowRuleModel.to_state == target_status,
        )
        rule_result = await db.execute(rule_stmt)
        rule = rule_result.scalars().first()

        if not rule:
            raise HTTPException(
                status_code=403,
                detail=f"不存在从「{current_status}」到「{target_status}」的流转规则",
            )

        allowed_codes = rule.allowed_group_codes or []
        # 检查用户是否属于允许的角色组（若 allowed_codes 为空，表示所有人均有权操作）
        if allowed_codes and not any(code in allowed_codes for code in user_group_codes):
            raise HTTPException(
                status_code=403,
                detail=f"您的角色组 {user_group_codes} 无权将状态从「{current_status}」流转到「{target_status}」，允许的角色组为: {allowed_codes}",
            )

    # 更新状态
    old_status = obj.status
    obj.status = target_status
    old_assignee_ids = {u.id for u in obj.assignees}

    # 自动流转责任人 (根据状态配置的角色)
    target_state_stmt = select(DefectStateModel).where(
        DefectStateModel.tenant_id == current_user.tenant_id,
        DefectStateModel.name == target_status
    )
    target_state_res = await db.execute(target_state_stmt)
    target_state = target_state_res.scalars().first()
    
    if target_state and target_state.responsible_role:
        role = target_state.responsible_role
        if role == "tester":
            obj.assignees = list(obj.testers)
        elif role == "developer":
            obj.assignees = list(obj.developers)
        elif role == "reporter":
            # 报告人是单选，封装成列表
            obj.assignees = [obj.reporter] if obj.reporter else []
        elif role == "project_manager":
            obj.assignees = list(obj.project_managers)
        elif role == "product_manager":
            obj.assignees = list(obj.product_managers)
        # 如果角色对应的字段为空，保持原负责人
    
    new_assignee_ids = {u.id for u in obj.assignees}
    
    # 此时 data 已经是 DefectStatusTransition
    print(f"Status changed to {target_status}, Notification flag: {data.notify}")

    # 如果目标状态是"已完成"、"已关闭"或含 is_closed 语义，记录解决时间；如果是重新打开等非关闭状态，清空解决时间
    is_closed = False
    if target_state:
        is_closed = target_state.is_closed
        
    if is_closed or target_status in ("已完成", "已关闭"):
        if not obj.resolved_at:
            obj.resolved_at = datetime.now(timezone.utc)
    else:
        obj.resolved_at = None

    # 记录历史
    history = DefectHistoryModel(
        defect_id=obj.id,
        operator_id=current_user.id,
        from_status=old_status,
        to_status=target_status,
        comment=data.comment,
    )
    db.add(history)

    await db.commit()
    
    # 异步触发通知 (状态变更)
    try:
        skip_notification = False
        if old_status == "打开" and target_status == "处理中" and old_assignee_ids == new_assignee_ids:
            skip_notification = True

        if data.notify and not skip_notification:
            # 1. 触发外部飞书等通知
            if old_status == "新建" and target_status == "打开":
                await notification_service.trigger_defect_notification(obj, "defect_opened", db)
            else:
                await notification_service.trigger_defect_notification(obj, "status_changed", db)
            
            # 2. 触发站内通知 给当前指派的责任人
            recipient_ids = [u.id for u in obj.assignees]
            if recipient_ids:
                if old_status == "新建" and target_status == "打开":
                    await notif_svc.notify(
                        db=db,
                        tenant_id=current_user.tenant_id,
                        source="defect",
                        type_="defect_opened",
                        recipients=recipient_ids,
                        title=f"缺陷指派给您: {obj.defect_num}",
                        content=f"{current_user.full_name or current_user.username} 创建了缺陷 [{obj.title}] 并指派给您处理",
                        sender_id=current_user.id,
                        link_type="defect",
                        link_id=obj.defect_num,
                    )
                else:
                    await notif_svc.notify(
                        db=db,
                        tenant_id=current_user.tenant_id,
                        source="defect",
                        type_="status_change",
                        recipients=recipient_ids,
                        title=f"缺陷状态变更: {obj.defect_num}",
                        content=f"{current_user.full_name or current_user.username} 将缺陷 [{obj.title}] 的状态由「{old_status}」变更为「{target_status}」，指派给您处理。",
                        sender_id=current_user.id,
                        link_type="defect",
                        link_id=obj.defect_num,
                    )
                await db.commit()
    except Exception as e:
        print(f"Notification trigger failed: {e}")
    
    # Preload for serialization
    stmt = select(DefectModel).where(DefectModel.id == obj.id).options(
        selectinload(DefectModel.assignees),
        selectinload(DefectModel.testers),
        selectinload(DefectModel.developers),
        selectinload(DefectModel.project_managers),
        selectinload(DefectModel.product_managers),
        selectinload(DefectModel.reporter),
        selectinload(DefectModel.project),
        selectinload(DefectModel.module).selectinload(DefectModuleModel.parent),
        selectinload(DefectModel.affected_version),
        selectinload(DefectModel.fix_version),
        selectinload(DefectModel.histories).selectinload(DefectHistoryModel.operator),
        selectinload(DefectModel.comments).selectinload(DefectCommentModel.user)
    ).execution_options(populate_existing=True)
    res = await db.execute(stmt)
    obj = res.scalars().first()
    
    return _enrich_defect_attachments(obj, DefectRead)


@router.post("/{defect_id}/notify")
async def manual_notify_assignee(
    defect_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """手动通知当前责任人"""
    stmt = select(DefectModel).where(DefectModel.id == defect_id).options(
        selectinload(DefectModel.reporter),
        selectinload(DefectModel.assignees),
        selectinload(DefectModel.testers),
        selectinload(DefectModel.developers)
    )
    res = await db.execute(stmt)
    obj = res.scalars().first()
    
    if not obj:
        raise HTTPException(status_code=404, detail="Defect not found")
    
    try:
        # 1. 触发第三方(飞书)通知
        await notification_service.trigger_defect_notification(obj, "manual_notify", db)
        
        # 2. 触发站内通知给所有当前责任人
        assignee_ids = [u.id for u in obj.assignees]
        if assignee_ids:
            await notif_svc.notify(
                db=db,
                tenant_id=current_user.tenant_id,
                source="defect",
                type_="manual_notify",
                recipients=assignee_ids,
                title="缺陷催办提醒",
                content=f"{current_user.full_name or current_user.username} 催办了缺陷 [{obj.defect_num}]: {obj.title}",
                sender_id=current_user.id,
                link_type="defect",
                link_id=obj.defect_num or str(defect_id),
            )
            await db.commit()
            
        return {"message": "通知已发送"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"发送通知失败: {str(e)}")

# ---------------------------------------------------------------------------
# 度量统计接口
# ---------------------------------------------------------------------------

@router.get("/metrics/trend", response_model=List[DailyTrendPoint])
async def get_quality_trend(
    project_id: uuid.UUID = Query(...),
    days: int = Query(30, ge=7, le=90),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """
    质量趋势数据（双折线图）
    返回最近 N 天内每天的: 新增数 & 修复数
    """
    from sqlalchemy import text

    # 新增趋势
    created_stmt = (
        select(
            cast(DefectModel.created_at, Date).label("date"),
            func.count().label("count"),
        )
        .where(DefectModel.project_id == project_id)
        .where(DefectModel.tenant_id == current_user.tenant_id)
        .where(DefectModel.created_at >= text(f"NOW() - INTERVAL '{days} days'"))
        .group_by(cast(DefectModel.created_at, Date))
        .order_by(cast(DefectModel.created_at, Date))
    )
    created_result = await db.execute(created_stmt)
    created_map = {str(row.date): row.count for row in created_result}

    # 修复趋势
    resolved_stmt = (
        select(
            cast(DefectModel.resolved_at, Date).label("date"),
            func.count().label("count"),
        )
        .where(DefectModel.project_id == project_id)
        .where(DefectModel.tenant_id == current_user.tenant_id)
        .where(DefectModel.resolved_at != None)
        .where(DefectModel.resolved_at >= text(f"NOW() - INTERVAL '{days} days'"))
        .group_by(cast(DefectModel.resolved_at, Date))
        .order_by(cast(DefectModel.resolved_at, Date))
    )
    resolved_result = await db.execute(resolved_stmt)
    resolved_map = {str(row.date): row.count for row in resolved_result}

    # 合并所有日期
    all_dates = sorted(set(list(created_map.keys()) + list(resolved_map.keys())))
    return [
        DailyTrendPoint(
            date=d,
            created_count=created_map.get(d, 0),
            resolved_count=resolved_map.get(d, 0),
        )
        for d in all_dates
    ]


@router.get("/metrics/module-distribution", response_model=List[ModuleDistribution])
async def get_module_distribution(
    project_id: uuid.UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """模块重灾区（饼图数据）"""
    stmt = (
        select(
            DefectModel.module_id,
            DefectModuleModel.name.label("module_name"),
            func.count(DefectModel.id).label("count"),
        )
        .outerjoin(DefectModuleModel, DefectModel.module_id == DefectModuleModel.id)
        .where(DefectModel.project_id == project_id)
        .where(DefectModel.tenant_id == current_user.tenant_id)
        .group_by(DefectModel.module_id, DefectModuleModel.name)
        .order_by(func.count(DefectModel.id).desc())
    )
    result = await db.execute(stmt)
    return [
        ModuleDistribution(
            module_id=row.module_id,
            module_name=row.module_name or "未分类",
            count=row.count,
        )
        for row in result
    ]


@router.get("/metrics/version-distribution", response_model=List[VersionStatusDistribution])
async def get_version_distribution(
    project_id: uuid.UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """版本维度缺陷统计（堆叠柱状图数据）"""
    stmt = (
        select(
            VersionModel.version_number,
            VersionModel.version_name,
            DefectModel.status,
            func.count(DefectModel.id).label("count"),
        )
        .outerjoin(VersionModel, DefectModel.affected_version_id == VersionModel.id)
        .where(DefectModel.project_id == project_id)
        .where(DefectModel.tenant_id == current_user.tenant_id)
        .group_by(
            VersionModel.version_number,
            VersionModel.version_name,
            DefectModel.status,
            VersionModel.created_at,
        )
        .order_by(VersionModel.created_at)
    )
    result = await db.execute(stmt)

    # 按版本聚合
    version_data: dict[str, dict] = {}
    for row in result:
        if row.version_number is not None:
            key = f"{row.version_number} {row.version_name or ''}".strip()
        else:
            key = "未分配版本"
            
        if key not in version_data:
            version_data[key] = {}
        version_data[key][row.status] = row.count

    return [
        VersionStatusDistribution(version_name=v, status_data=data)
        for v, data in version_data.items()
    ]


@router.get("/metrics/severity-distribution", response_model=List[SimpleDistributionItem])
async def get_severity_distribution(
    project_id: uuid.UUID = Query(...),
    mode: str = Query("unclosed", description="unsolved: 活跃状态, unclosed: 非终态"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """缺陷等级分布"""
    stmt = (
        select(DefectModel.severity, func.count(DefectModel.id).label("count"))
        .where(DefectModel.project_id == project_id)
        .where(DefectModel.tenant_id == current_user.tenant_id)
    )

    if mode == "unsolved":
        # 统计所有标记为 is_unsolved=True 的状态
        unsolved_states_stmt = select(DefectStateModel.name).where(
            DefectStateModel.tenant_id == current_user.tenant_id,
            DefectStateModel.is_unsolved == True
        )
        unsolved_states_res = await db.execute(unsolved_states_stmt)
        unsolved_states = [row[0] for row in unsolved_states_res]
        if unsolved_states:
            stmt = stmt.where(DefectModel.status.in_(unsolved_states))
        else:
            # 如果没配置，回退到 is_closed=False
            closed_states_stmt = select(DefectStateModel.name).where(
                DefectStateModel.tenant_id == current_user.tenant_id,
                DefectStateModel.is_closed == True
            )
            closed_states_res = await db.execute(closed_states_stmt)
            closed_states = [row[0] for row in closed_states_res]
            if closed_states:
                stmt = stmt.where(DefectModel.status.notin_(closed_states))
    else:
        # 非终态 (is_closed=False)
        closed_states_stmt = select(DefectStateModel.name).where(
            DefectStateModel.tenant_id == current_user.tenant_id,
            DefectStateModel.is_closed == True
        )
        closed_states_res = await db.execute(closed_states_stmt)
        closed_states = [row[0] for row in closed_states_res]
        if closed_states:
            stmt = stmt.where(DefectModel.status.notin_(closed_states))
    
    stmt = stmt.group_by(DefectModel.severity)
    result = await db.execute(stmt)
    return [SimpleDistributionItem(name=row[0], value=row[1]) for row in result]


@router.get("/metrics/responsible-distribution", response_model=List[UserStatusDistribution])
async def get_responsible_distribution(
    project_id: uuid.UUID = Query(...),
    mode: str = Query("unsolved", description="unsolved: 只统计活跃状态"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """当前责任人分布（按状态堆叠，仅统计活跃状态）"""
    from app.models.user import User as UserModel
    from app.models.defect import defect_assignees

    # 获取所有标记为 is_unsolved=True 的状态
    unsolved_states_stmt = select(DefectStateModel.name).where(
        DefectStateModel.tenant_id == current_user.tenant_id,
        DefectStateModel.is_unsolved == True
    )
    unsolved_states_res = await db.execute(unsolved_states_stmt)
    target_statuses = [row[0] for row in unsolved_states_res]

    if not target_statuses:
        # 如果没配置，回退到 is_closed=False
        closed_states_stmt = select(DefectStateModel.name).where(
            DefectStateModel.tenant_id == current_user.tenant_id,
            DefectStateModel.is_closed == True
        )
        closed_states_res = await db.execute(closed_states_stmt)
        closed_states = [row[0] for row in closed_states_res]
        
        stmt = (
            select(UserModel.full_name, UserModel.username, DefectModel.status, func.count(DefectModel.id).label("count"))
            .join(defect_assignees, defect_assignees.c.user_id == UserModel.id)
            .join(DefectModel, DefectModel.id == defect_assignees.c.defect_id)
            .where(DefectModel.project_id == project_id)
            .where(DefectModel.tenant_id == current_user.tenant_id)
        )
        if closed_states:
            stmt = stmt.where(DefectModel.status.notin_(closed_states))
    else:
        stmt = (
            select(UserModel.full_name, UserModel.username, DefectModel.status, func.count(DefectModel.id).label("count"))
            .join(defect_assignees, defect_assignees.c.user_id == UserModel.id)
            .join(DefectModel, DefectModel.id == defect_assignees.c.defect_id)
            .where(DefectModel.project_id == project_id)
            .where(DefectModel.tenant_id == current_user.tenant_id)
            .where(DefectModel.status.in_(target_statuses))
        )
    
    stmt = stmt.group_by(UserModel.full_name, UserModel.username, DefectModel.status)
    result = await db.execute(stmt)
    
    # 转换为 UserStatusDistribution 格式
    user_data: dict[str, dict] = {}
    for row in result:
        name = row.full_name if row.full_name else row.username
        if name not in user_data:
            user_data[name] = {}
        user_data[name][row.status] = row.count
        
    return [
        UserStatusDistribution(name=name, status_data=data)
        for name, data in user_data.items()
    ]


@router.get("/metrics/status-distribution", response_model=List[SimpleDistributionItem])
async def get_status_distribution(
    project_id: uuid.UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """缺陷状态分布（全部）"""
    stmt = (
        select(DefectModel.status, func.count(DefectModel.id).label("count"))
        .where(DefectModel.project_id == project_id)
        .where(DefectModel.tenant_id == current_user.tenant_id)
        .group_by(DefectModel.status)
    )
    result = await db.execute(stmt)
    return [SimpleDistributionItem(name=row[0], value=row[1]) for row in result]


@router.get("/metrics/summary", response_model=MetricsSummary)
async def get_metrics_summary(
    project_id: uuid.UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    """获取缺陷度量概览数据"""
    # 1. 获取状态信息 (is_closed 与 include_in_di)
    state_stmt = select(DefectStateModel.name, DefectStateModel.is_closed, DefectStateModel.include_in_di).where(
        DefectStateModel.tenant_id == current_user.tenant_id
    )
    state_res = await db.execute(state_stmt)
    state_info = {row[0]: {"is_closed": row[1], "include_in_di": row[2]} for row in state_res}
    
    closed_states = [name for name, info in state_info.items() if info["is_closed"]]
    included_states = [name for name, info in state_info.items() if info["include_in_di"]]
    
    # 2. 获取严重程度权重信息
    sev_stmt = select(DefectSeverityModel.name, DefectSeverityModel.weight).where(
        DefectSeverityModel.tenant_id == current_user.tenant_id
    )
    sev_res = await db.execute(sev_stmt)
    sev_weights = {row[0]: row[1] for row in sev_res}
    
    # 严重缺陷定义（根据 P0, P1 名称判断或配置，此处暂维持 P0, P1 为严重）
    serious_severities = ["P0", "P1"]

    # 3. 抓取项目下所有缺陷
    base_stmt = select(DefectModel).where(
        DefectModel.project_id == project_id,
        DefectModel.tenant_id == current_user.tenant_id
    )
    res = await db.execute(base_stmt)
    defects = res.scalars().all()
    
    total = len(defects)
    unclosed = 0
    serious = 0
    resolved = 0
    closed = 0
    di_value = 0.0
    
    for d in defects:
        # 已关闭统计
        if d.status in closed_states:
            closed += 1
        else:
            unclosed += 1
            
        # 严重缺陷统计
        if d.severity in serious_severities:
            serious += 1
        
        # 已修复统计 (基于 resolved_at 字段，且当前状态为已完成、已关闭，或处于已关闭语义下)
        if d.resolved_at and (d.status in ("已完成", "已关闭") or d.status in closed_states):
            resolved += 1
            
        # DI 计算: 仅计算 include_in_di = True 的状态下的缺陷
        if d.status in included_states:
            weight = sev_weights.get(d.severity, 0.0)
            di_value += weight
        
    return MetricsSummary(
        total=total,
        unclosed=unclosed,
        serious=serious,
        resolved=resolved,
        closed=closed,
        di_value=round(di_value, 2)
    )



# ---------------------------------------------------------------------------
# 缺陷详情与操作 (Moved config routes to defect_config.py to avoid conflicts)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# 附件上传 🌟专用于缺陷管理🌟
# ---------------------------------------------------------------------------

# 附件存储根目录
ATTACHMENT_DIR = "media/defect-attachments"
MAX_UPLOAD_SIZE = 500 * 1024 * 1024  # 100 MB


@router.post("/upload")
async def upload_defect_attachment(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
) -> Any:
    """
    缺陷附件上传接口
    - 存放在 media/defect-attachments/{YYYY-MM}/ 下，按月分目录
    - 单文件最大 100 MB
    """
    os.makedirs(ATTACHMENT_DIR, exist_ok=True)

    # 按月份自动分子目录
    month_dir = os.path.join(ATTACHMENT_DIR, datetime.now().strftime("%Y-%m"))
    os.makedirs(month_dir, exist_ok=True)

    # 先读取内容检查大小
    content = await file.read()
    if len(content) > MAX_UPLOAD_SIZE:
        raise HTTPException(
            status_code=413,
            detail=f"文件过大，单文件最大支持 500 MB，当前文件 {len(content) / 1024 / 1024:.1f} MB"
        )

    # 生成带原始文件名的唯一文件名
    original_name = os.path.splitext(file.filename or "file")[0]
    # 清理文件名中的特殊字符，保留中文、字母、数字、下划线和连字符
    import re
    safe_name = re.sub(r'[^\w\u4e00-\u9fa5\.-]', '_', original_name)
    file_ext = os.path.splitext(file.filename or "")[1]
    new_filename = f"{safe_name}_{uuid.uuid4().hex[:8]}{file_ext}"
    file_path = os.path.join(month_dir, new_filename)

    with open(file_path, "wb") as buffer:
        buffer.write(content)

    # 返回相对路径 URL（前端通过 /media/ 访问）
    rel_path = file_path.replace("\\", "/")  # Windows 兼容
    return {
        "filename": file.filename,
        "url": f"/{rel_path}"
    }


# ---------------------------------------------------------------------------
# 附件管理（管理员专用）
# ---------------------------------------------------------------------------

@router.get("/attachments/stats", dependencies=[Depends(check_permission("defect:config:view"))])
async def get_attachment_stats(
    current_user: User = Depends(get_current_user),
) -> Any:
    """
    获取附件存储统计（按配置权限可见）
    返回总占用大小、文件数及各月份分布
    """

    if not os.path.exists(ATTACHMENT_DIR):
        return {"total_size": 0, "total_files": 0, "months": []}

    total_size = 0
    total_files = 0
    months = []

    for entry in sorted(os.scandir(ATTACHMENT_DIR), key=lambda e: e.name):
        if entry.is_dir():
            month_size = 0
            month_files = 0
            for f in os.scandir(entry.path):
                if f.is_file():
                    sz = f.stat().st_size
                    month_size += sz
                    month_files += 1
            months.append({
                "month": entry.name,
                "size": month_size,
                "files": month_files,
            })
            total_size += month_size
            total_files += month_files

    return {
        "total_size": total_size,
        "total_files": total_files,
        "months": months,
    }


@router.delete("/attachments/cleanup", dependencies=[Depends(check_permission("defect:config:edit"))])
async def cleanup_old_attachments(
    months_ago: int = Query(..., ge=0, le=24, description="清除多少个月前的附件，0表示清除所有"),
    current_user: User = Depends(get_current_user),
) -> Any:
    """
    清除附件（按配置编辑权限）
    months_ago=0: 清除所有
    months_ago=N: 清除 N 个月前的附件
    """

    if not os.path.exists(ATTACHMENT_DIR):
        return {"deleted_files": 0, "freed_size": 0, "deleted_months": []}

    # 计算截止月份（自然月）
    if months_ago > 0:
        now = datetime.now()
        year = now.year
        month = now.month - months_ago
        while month <= 0:
            month += 12
            year -= 1
        cutoff_str = f"{year:04d}-{month:02d}"
    else:
        cutoff_str = "9999-99"  # 远未来，匹配所有 YYYY-MM 格式

    deleted_files = 0
    freed_size = 0
    deleted_months = []

    for entry in os.scandir(ATTACHMENT_DIR):
        # 兼容 YYYY-MM 格式的目录
        if entry.is_dir() and entry.name <= cutoff_str:
            month_size = 0
            month_files = 0
            for f in os.scandir(entry.path):
                if f.is_file():
                    try:
                        sz = f.stat().st_size
                        os.remove(f.path)
                        month_size += sz
                        month_files += 1
                    except Exception:
                        pass
            try:
                os.rmdir(entry.path)
            except OSError:
                pass
            deleted_files += month_files
            freed_size += month_size
            deleted_months.append(entry.name)

    return {
        "deleted_files": deleted_files,
        "freed_size": freed_size,
        "deleted_months": sorted(deleted_months),
    }
