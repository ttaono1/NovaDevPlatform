"""
API 资产路由

提供接口资产(ApiAsset)及模块(ApiModule)的 CRUD 操作
"""

import base64
import copy
import json
import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from sqlalchemy import select, func, or_, delete, case, update, cast, String
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_active_user, get_user_role
from app.services.api_test.asset_identity import (
    merge_project_ids,
    merge_requirement_refs,
    normalize_operation_key_from_config,
    normalize_requirement_refs,
    operation_key_matches_config,
)
from app.services.api_test.space import (
    get_or_create_default_folder,
    require_space_write as _require_space_write,
)
from app.core.database import get_async_session
from app.models.api_asset import ApiAsset, ApiAssetDebugResult, ApiModule, ApiPersonalFolder, ApiService, ProtocolType
from app.models.api_sync import ApiAssetRevision, ApiAssetSyncBinding
from app.models.user import User
from app.schemas.api_asset import (
    ApiAssetBatchDeleteRequest,
    ApiAssetBatchInjectScriptRequest,
    ApiAssetBrief,
    ApiAssetCopySpaceRequest,
    ApiAssetCreate,
    ApiAssetDebugResultUpdate,
    ApiAssetDebugResultListItem,
    ApiAssetDebugResultDetail,
    ApiAssetExportRequest,
    ApiAssetImportItem,
    ApiAssetMergeItem,
    ApiAssetMergeRequest,
    ApiAssetMergeResponse,
    ApiAssetMoveRequest,
    ApiAssetResponse,
    ApiAssetUpdate,
    ApiModuleCreate,
    ApiModuleResponse,
    ApiModuleTreeResponse,
    ApiModuleUpdate,
    ApiPersonalFolderCreate,
    ApiPersonalFolderMoveRequest,
    ApiPersonalFolderResponse,
    ApiPersonalFolderTreeResponse,
    ApiPersonalFolderUpdate,
    ApiAssetSyncRequest,
    ApiServiceCreate,
    ApiServiceResponse,
    ApiServiceTreeResponse,
    ApiServiceUpdate,
)

router = APIRouter()

# ==============================================================================
# ApiModule (接口模块) 路由
# ==============================================================================

@router.post("/modules", response_model=ApiModuleResponse)
async def create_module(
    *,
    db: AsyncSession = Depends(get_async_session),
    module_in: ApiModuleCreate,
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    新建接口模块
    """
    if module_in.parent_id:
        parent = await db.get(ApiModule, module_in.parent_id)
        if not parent:
            raise HTTPException(status_code=404, detail="Parent module not found")
        # Ensure project_id matches if parent exists
        if parent.project_id != module_in.project_id:
            raise HTTPException(status_code=400, detail="Mismatched project_id with parent module")
            
    module = ApiModule(**module_in.model_dump())
    db.add(module)
    await db.commit()
    await db.refresh(module)
    return module


@router.put("/modules/{module_id}", response_model=ApiModuleResponse)
async def update_module(
    *,
    db: AsyncSession = Depends(get_async_session),
    module_id: uuid.UUID,
    module_in: ApiModuleUpdate,
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    更新接口模块
    """
    module = await db.get(ApiModule, module_id)
    if not module:
        raise HTTPException(status_code=404, detail="Module not found")
        
    update_data = module_in.model_dump(exclude_unset=True)
    
    if "parent_id" in update_data and update_data["parent_id"] is not None:
        if update_data["parent_id"] == module_id:
            raise HTTPException(status_code=400, detail="Cannot set parent to self")
        parent = await db.get(ApiModule, update_data["parent_id"])
        if not parent:
            raise HTTPException(status_code=404, detail="Parent module not found")
            
    for field, value in update_data.items():
        setattr(module, field, value)
        
    db.add(module)
    await db.commit()
    await db.refresh(module)
    return module


@router.delete("/modules/{module_id}")
async def delete_module(
    *,
    db: AsyncSession = Depends(get_async_session),
    module_id: uuid.UUID,
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    删除接口模块 (级联删除子模块，但将关联资产置空)
    """
    module = await db.get(ApiModule, module_id)
    if not module:
        raise HTTPException(status_code=404, detail="Module not found")
        
    await db.delete(module)
    await db.commit()
    return {"message": "Module deleted successfully"}


@router.get("/modules/tree", response_model=list[ApiModuleTreeResponse])
async def get_module_tree(
    project_id: str | None = Query(None, description="所属项目 ID, 支持 'all'/'none' 或 UUID"),
    category: str = Query("api", description="模块类别: api/ui"),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    获取模块树结构
    
    查询出所有模块，然后在内存中组装树形结构
    """
    query = select(ApiModule).where(ApiModule.category == category)
    if project_id == "all":
        # Return ALL modules regardless of project
        pass
    elif project_id is None or project_id == "none":
        # Return only global modules (project_id IS NULL)
        query = query.where(ApiModule.project_id.is_(None))
    else:
        # Try to parse as UUID
        try:
            pid_uuid = uuid.UUID(project_id)
            query = query.where(ApiModule.project_id == pid_uuid)
        except ValueError:
            query = query.where(ApiModule.project_id.is_(None))
        
    query = query.order_by(ApiModule.sort_order.asc())
    
    result = await db.execute(query)
    modules = result.scalars().all()
    
    # 构建树
    # 使用 ApiModuleResponse 验证模型，避免直接用 ApiModuleTreeResponse 验证时触发 SQLAlchemy children 的延迟加载报错 (MissingGreenlet)
    module_dict = {
        module.id: ApiModuleTreeResponse(**ApiModuleResponse.model_validate(module).model_dump())
        for module in modules
    }
    tree = []
    
    for module in modules:
        node = module_dict[module.id]
        if module.parent_id and module.parent_id in module_dict:
            parent_node = module_dict[module.parent_id]
            parent_node.children.append(node)
        else:
            tree.append(node)
            
    return tree


# ==============================================================================
# ApiService (接口服务) 路由
# ==============================================================================

@router.post("/services", response_model=ApiServiceResponse)
async def create_service(
    *,
    db: AsyncSession = Depends(get_async_session),
    service_in: ApiServiceCreate,
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    新建接口服务
    """
    if service_in.parent_id:
        parent = await db.get(ApiService, service_in.parent_id)
        if not parent:
            raise HTTPException(status_code=404, detail="Parent service not found")

    service = ApiService(**service_in.model_dump())
    db.add(service)
    await db.commit()
    await db.refresh(service)
    return service


@router.put("/services/{service_id}", response_model=ApiServiceResponse)
async def update_service(
    *,
    db: AsyncSession = Depends(get_async_session),
    service_id: uuid.UUID,
    service_in: ApiServiceUpdate,
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    更新接口服务
    """
    service = await db.get(ApiService, service_id)
    if not service:
        raise HTTPException(status_code=404, detail="Service not found")

    update_data = service_in.model_dump(exclude_unset=True)

    if "parent_id" in update_data and update_data["parent_id"] is not None:
        if update_data["parent_id"] == service_id:
            raise HTTPException(status_code=400, detail="Cannot set parent to self")
        parent = await db.get(ApiService, update_data["parent_id"])
        if not parent:
            raise HTTPException(status_code=404, detail="Parent service not found")

    for field, value in update_data.items():
        setattr(service, field, value)

    db.add(service)
    await db.commit()
    await db.refresh(service)
    return service


@router.delete("/services/{service_id}")
async def delete_service(
    *,
    db: AsyncSession = Depends(get_async_session),
    service_id: uuid.UUID,
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    删除接口服务 (级联删除子服务，但将关联资产置空)
    """
    service = await db.get(ApiService, service_id)
    if not service:
        raise HTTPException(status_code=404, detail="Service not found")

    await db.delete(service)
    await db.commit()
    return {"message": "Service deleted successfully"}


@router.get("/services/tree", response_model=list[ApiServiceTreeResponse])
async def get_service_tree(
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    获取全局服务树结构
    """
    query = select(ApiService).order_by(ApiService.sort_order.asc())
    result = await db.execute(query)
    services = result.scalars().all()

    service_dict = {
        service.id: ApiServiceTreeResponse(**ApiServiceResponse.model_validate(service).model_dump())
        for service in services
    }
    tree = []

    for service in services:
        node = service_dict[service.id]
        if service.parent_id and service.parent_id in service_dict:
            parent_node = service_dict[service.parent_id]
            parent_node.children.append(node)
        else:
            tree.append(node)

    return tree


# ==============================================================================
# ApiPersonalFolder (个人文件夹) 路由
# ==============================================================================

@router.post("/personal-folders", response_model=ApiPersonalFolderResponse)
async def create_personal_folder(
    *,
    db: AsyncSession = Depends(get_async_session),
    folder_in: ApiPersonalFolderCreate,
    user: User = Depends(get_current_active_user),
) -> Any:
    """新建个人文件夹(归属当前用户)"""
    if folder_in.parent_id:
        parent = await db.get(ApiPersonalFolder, folder_in.parent_id)
        if not parent:
            raise HTTPException(status_code=404, detail="Parent folder not found")
        if parent.owner_id != user.id:
            raise HTTPException(status_code=403, detail="只能挂到本人的文件夹下")

    max_order = (await db.execute(
        select(func.max(ApiPersonalFolder.sort_order)).where(
            ApiPersonalFolder.owner_id == user.id,
            ApiPersonalFolder.parent_id == folder_in.parent_id,
        )
    )).scalar()

    folder = ApiPersonalFolder(
        **folder_in.model_dump(exclude={"sort_order"}),
        owner_id=user.id,
        sort_order=(max_order or 0) + 1,
    )
    db.add(folder)
    await db.commit()
    await db.refresh(folder)
    return folder


@router.get("/personal-folders/tree", response_model=list[ApiPersonalFolderTreeResponse])
async def get_personal_folder_tree(
    scope: str = Query("my", description="my=我的文件夹; others=他人文件夹(只读)"),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """获取个人文件夹树。scope=my 仅本人;scope=others 返回所有他人文件夹(只读)。"""
    if scope == "my":
        query = select(ApiPersonalFolder).where(ApiPersonalFolder.owner_id == user.id)
    elif scope == "others":
        query = select(ApiPersonalFolder).where(ApiPersonalFolder.owner_id != user.id)
    else:
        raise HTTPException(status_code=400, detail="scope 必须是 my 或 others")

    query = query.order_by(
        ApiPersonalFolder.is_default.desc(),
        ApiPersonalFolder.sort_order.asc(),
        ApiPersonalFolder.created_at.asc(),
    )
    result = await db.execute(query)
    folders = result.scalars().all()

    # 开发空间首次进入时,若本人还没有默认文件夹,惰性创建一个,保证「复制到开发空间」始终有落点。
    # 并发安全由 get_or_create_default_folder + 部分唯一索引兜底。
    if scope == "my" and not any(f.is_default for f in folders):
        default_folder = await get_or_create_default_folder(db, user.id)
        await db.commit()
        await db.refresh(default_folder)
        if default_folder.id not in {f.id for f in folders}:
            folders = [default_folder] + list(folders)

    # 一次查出这些文件夹下直接挂的接口资产(dev 空间),只取摘要列(不拉 config 等大字段),
    # 按 folder_id 分组,稍后填到对应节点;点击资产时前端再按 id 取完整资产
    folder_ids = [f.id for f in folders]
    assets_by_folder: dict[uuid.UUID, list[ApiAssetBrief]] = {}
    if folder_ids:
        assets_result = await db.execute(
            select(
                ApiAsset.id, ApiAsset.name, ApiAsset.case_name, ApiAsset.protocol_type,
                ApiAsset.space, ApiAsset.folder_id, ApiAsset.owner_id,
            ).where(
                ApiAsset.space == "dev",
                ApiAsset.folder_id.in_(folder_ids),
            ).order_by(ApiAsset.folder_sort_key.asc().nulls_last(), ApiAsset.created_at.asc())
        )
        for row in assets_result.all():
            assets_by_folder.setdefault(row.folder_id, []).append(ApiAssetBrief(
                id=row.id, name=row.name, case_name=row.case_name,
                protocol_type=row.protocol_type, space=row.space,
                folder_id=row.folder_id, owner_id=row.owner_id,
            ))

    # scope=others 时补充 owner 用户名,前端按账号分组展示
    owner_names: dict[uuid.UUID, str] = {}
    if scope == "others" and folders:
        owner_ids = {f.owner_id for f in folders}
        owner_rows = (await db.execute(
            select(User.id, User.username).where(User.id.in_(owner_ids))
        )).all()
        owner_names = {uid: uname for uid, uname in owner_rows}

    folder_dict = {
        f.id: ApiPersonalFolderTreeResponse(
            **ApiPersonalFolderResponse.model_validate(f).model_dump(),
            owner_name=owner_names.get(f.owner_id),
        )
        for f in folders
    }
    tree: list[ApiPersonalFolderTreeResponse] = []
    for f in folders:
        node = folder_dict[f.id]
        node.assets = assets_by_folder.get(f.id, [])
        if f.parent_id and f.parent_id in folder_dict:
            folder_dict[f.parent_id].children.append(node)
        else:
            tree.append(node)
    return tree


@router.put("/personal-folders/{folder_id}", response_model=ApiPersonalFolderResponse)
async def update_personal_folder(
    *,
    db: AsyncSession = Depends(get_async_session),
    folder_id: uuid.UUID,
    folder_in: ApiPersonalFolderUpdate,
    user: User = Depends(get_current_active_user),
) -> Any:
    """更新个人文件夹(仅本人)"""
    folder = await db.get(ApiPersonalFolder, folder_id)
    if not folder:
        raise HTTPException(status_code=404, detail="Folder not found")
    if folder.owner_id != user.id and not user.is_superuser:
        raise HTTPException(status_code=403, detail="只能修改本人的文件夹")

    update_data = folder_in.model_dump(exclude_unset=True)
    # 默认文件夹是「复制到开发空间」的固定落点,必须留在顶层,不允许被挂到别的文件夹下
    if folder.is_default and update_data.get("parent_id") is not None:
        raise HTTPException(status_code=400, detail="默认文件夹不能移动到其他文件夹下")
    if "parent_id" in update_data and update_data["parent_id"] is not None:
        if update_data["parent_id"] == folder_id:
            raise HTTPException(status_code=400, detail="Cannot set parent to self")
        parent = await db.get(ApiPersonalFolder, update_data["parent_id"])
        if not parent:
            raise HTTPException(status_code=404, detail="Parent folder not found")
        if parent.owner_id != user.id:
            raise HTTPException(status_code=403, detail="只能挂到本人的文件夹下")
        # 防止成环:沿新 parent 的 parent_id 链向上回溯,若链上出现当前文件夹则说明
        # 新 parent 是自己的子孙,挂过去会形成环。
        ancestor_id = parent.parent_id
        visited: set[uuid.UUID] = set()
        while ancestor_id is not None:
            if ancestor_id == folder.id:
                raise HTTPException(status_code=400, detail="Cannot move folder into its own descendant")
            if ancestor_id in visited:
                break
            visited.add(ancestor_id)
            ancestor = await db.get(ApiPersonalFolder, ancestor_id)
            if not ancestor:
                break
            ancestor_id = ancestor.parent_id

    for field, value in update_data.items():
        setattr(folder, field, value)
    db.add(folder)
    await db.commit()
    await db.refresh(folder)
    return folder


@router.post("/personal-folders/{folder_id}/move", response_model=ApiPersonalFolderResponse)
async def move_personal_folder(
    *,
    db: AsyncSession = Depends(get_async_session),
    folder_id: uuid.UUID,
    move_in: ApiPersonalFolderMoveRequest,
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    文件夹拖动排序:把文件夹移动到同一父级下某锚点之前(before_id)或之后(after_id),重排 sort_order。

    与 move_asset 一致采用「锚点 + 重排」:按当前同父级内的顺序取出 id 列表,把目标文件夹
    抽出来插到锚点旁,再整体重写 sort_order=1..N。只重排目标文件夹所在父级,其他父级互不影响;
    锚点也必须属于同一父级。
    """
    if (move_in.before_id is None) == (move_in.after_id is None):
        raise HTTPException(status_code=400, detail="必须且只能提供 before_id 或 after_id 之一")
    if move_in.before_id == folder_id or move_in.after_id == folder_id:
        raise HTTPException(status_code=400, detail="不能以自身为排序锚点")

    folder = await db.get(ApiPersonalFolder, folder_id)
    if not folder:
        raise HTTPException(status_code=404, detail="Folder not found")
    if folder.owner_id != user.id:
        raise HTTPException(status_code=403, detail="只能调整本人的文件夹排序")

    if folder.is_default:
        raise HTTPException(status_code=400, detail="默认文件夹不可拖动排序")

    rows = (await db.execute(
        select(ApiPersonalFolder.id, ApiPersonalFolder.is_default).where(
            ApiPersonalFolder.owner_id == user.id,
            ApiPersonalFolder.parent_id == folder.parent_id,
        ).order_by(ApiPersonalFolder.sort_order.asc(), ApiPersonalFolder.created_at.asc())
    )).all()
    default_id = next((r.id for r in rows if r.is_default), None)
    ids: list[uuid.UUID] = [r.id for r in rows if not r.is_default]

    if folder_id not in ids:
        raise HTTPException(status_code=404, detail="Folder not found in current parent")
    ids.remove(folder_id)
    if default_id is not None and (
        move_in.before_id == default_id or move_in.after_id == default_id
    ):
        # 拖到默认文件夹上/下,等价于插到普通列表最前(默认文件夹恒最上)
        ids.insert(0, folder_id)
    elif move_in.before_id is not None:
        anchor = move_in.before_id
        if anchor not in ids:
            raise HTTPException(status_code=400, detail="排序锚点不存在")
        insert_at = ids.index(anchor)
        ids.insert(insert_at, folder_id)
    else:
        anchor = move_in.after_id
        if anchor is None or anchor not in ids:
            raise HTTPException(status_code=400, detail="排序锚点不存在")
        insert_at = ids.index(anchor) + 1
        ids.insert(insert_at, folder_id)

    positions = {fid: pos for pos, fid in enumerate(ids, start=1)}
    await db.execute(
        update(ApiPersonalFolder)
        .where(ApiPersonalFolder.id.in_(ids))
        .values(sort_order=case(positions, value=ApiPersonalFolder.id, else_=ApiPersonalFolder.sort_order))
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    await db.refresh(folder)
    return folder


@router.delete("/personal-folders/{folder_id}")
async def delete_personal_folder(
    *,
    db: AsyncSession = Depends(get_async_session),
    folder_id: uuid.UUID,
    user: User = Depends(get_current_active_user),
) -> Any:
    """删除个人文件夹(仅本人;级联删除子文件夹,其下(含子文件夹下)的资产移入所有者的默认文件夹)"""
    folder = await db.get(ApiPersonalFolder, folder_id)
    if not folder:
        raise HTTPException(status_code=404, detail="Folder not found")
    if folder.owner_id != user.id and not user.is_superuser:
        raise HTTPException(status_code=403, detail="只能删除本人的文件夹")
    if folder.is_default:
        raise HTTPException(status_code=400, detail="默认文件夹不可删除")

    # 收集本文件夹及所有子孙文件夹 id(BFS),这些文件夹随删除一起消失
    doomed_ids: list[uuid.UUID] = [folder.id]
    frontier = [folder.id]
    while frontier:
        child_ids = (await db.execute(
            select(ApiPersonalFolder.id).where(ApiPersonalFolder.parent_id.in_(frontier))
        )).scalars().all()
        frontier = [c for c in child_ids if c not in doomed_ids]
        doomed_ids.extend(frontier)

    # 其下的资产不能变成「无文件夹的开发资产」(dev 空间只通过文件夹浏览),先挪进所有者的默认文件夹
    default_folder = await get_or_create_default_folder(db, folder.owner_id)
    await db.execute(
        update(ApiAsset)
        .where(ApiAsset.folder_id.in_(doomed_ids))
        .values(folder_id=default_folder.id)
    )

    await db.delete(folder)
    await db.commit()
    return {"message": "Folder deleted successfully"}


@router.get("/assets/counts")
async def get_asset_counts(
    space: str = Query("baseline", description="统计哪个空间:baseline/dev/test"),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    按项目/按模块分别统计接口资产数量,给侧边栏每一行展示用。用数据库 GROUP BY 直接算,
    不是把全部资产拉到前端再数(资产多了会很慢)。project_id/module_id 为空的分别
    统一归到 "none" 这个 key 下,和 list_assets 里 project_id='none'/module_id='none'
    的筛选语义对上。所有计数都只看 space 指定的那一个空间。
    """
    from sqlalchemy import func, text

    total = (await db.execute(
        select(func.count()).select_from(ApiAsset).where(ApiAsset.space == space)
    )).scalar_one()

    # 统计每个项目下的接口数：兼容主 project_id 与多项目 project_ids（同一接口归属多项目时在各项目下各计1次，total仍只计1次）
    project_rows = (await db.execute(text(
        "WITH proj_links AS ("
        "  SELECT id, project_id::text AS pid FROM api_assets "
        "  WHERE is_deleted = false AND space = :space AND project_id IS NOT NULL "
        "  UNION "
        "  SELECT a.id, pid_elem AS pid FROM api_assets a, "
        "    jsonb_array_elements_text(COALESCE(a.project_ids, '[]'::jsonb)) AS pid_elem "
        "  WHERE a.is_deleted = false AND a.space = :space AND pid_elem IS NOT NULL AND pid_elem <> ''"
        ") "
        "SELECT pid, COUNT(DISTINCT id) AS cnt FROM proj_links GROUP BY pid"
    ), {"space": space})).all()
    by_project = {str(r.pid): int(r.cnt) for r in project_rows}
    none_project_cnt = (await db.execute(text(
        "SELECT COUNT(*) FROM api_assets "
        "WHERE is_deleted = false AND space = :space "
        "  AND project_id IS NULL "
        "  AND jsonb_array_length(COALESCE(project_ids, '[]'::jsonb)) = 0"
    ), {"space": space})).scalar_one()
    if none_project_cnt:
        by_project["none"] = int(none_project_cnt)

    module_rows = (await db.execute(
        select(ApiAsset.module_id, func.count())
        .where(ApiAsset.space == space)
        .group_by(ApiAsset.module_id)
    )).all()
    by_module = {(str(mid) if mid else "none"): c for mid, c in module_rows}

    service_rows = (await db.execute(
        select(ApiAsset.service_id, func.count())
        .where(ApiAsset.space == space)
        .group_by(ApiAsset.service_id)
    )).all()
    direct_by_service = {(str(sid) if sid else "none"): c for sid, c in service_rows}

    # 服务是多级(parent_id 自引用),侧边栏「按服务」要展示「本服务 + 全部子服务」的累计接口数,
    # 否则最上层父服务只算到直接挂在它名下的资产,漏掉子服务的接口数量。
    all_services = (await db.execute(
        select(ApiService.id, ApiService.parent_id)
    )).all()
    children_of = {}
    for sid, pid in all_services:
        children_of.setdefault(pid, []).append(sid)

    def _agg(sid):
        total = direct_by_service.get(str(sid), 0)
        for child in children_of.get(sid, []):
            total += _agg(child)
        return total

    by_service = {str(sid): _agg(sid) for sid, _pid in all_services}
    by_service["none"] = direct_by_service.get("none", 0)

    return {"total": total, "by_project": by_project, "by_module": by_module, "by_service": by_service}


@router.get("/assets/tags")
async def get_asset_tags(
    space: str = Query("baseline", description="统计哪个空间:baseline/dev/test"),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    聚合当前空间下接口资产已使用过的标签(去重+使用次数),用于前端下拉预设候选。
    不是独立的标签库表,纯粹从 ApiAsset.tags 里统计出来,按使用频率降序,
    常用标签排前面,减少用户重复造近义词标签。必须注册在 /assets/{asset_id}
    之前,否则 "tags" 会被当成 asset_id 去解析 UUID 报错。
    """
    from sqlalchemy import text

    rows = (await db.execute(text(
        "SELECT tag, COUNT(*) AS cnt FROM api_assets, "
        "jsonb_array_elements_text(tags) AS tag "
        "WHERE tags IS NOT NULL AND space = :space GROUP BY tag ORDER BY cnt DESC"
    ), {"space": space})).all()
    return [{"name": r.tag, "count": r.cnt} for r in rows]


@router.get("/assets/requirements")
async def get_asset_requirements(
    space: str = Query("baseline", description="统计哪个空间:baseline/dev/test"),
    include_archived: bool = Query(False, description="是否包含已归档需求"),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    聚合当前空间下接口资产关联过的需求清单(去重+命中接口数/变更数),
    支持基线/测试/开发全空间及「按服务 / 按项目」全视图按需求筛选。
    """
    from sqlalchemy import text

    rows = (await db.execute(text(
        "SELECT "
        "  elem->>'id' AS req_id, "
        "  MAX(elem->>'title') AS title, "
        "  BOOL_OR(COALESCE((elem->>'archived')::boolean, false)) AS archived, "
        "  MAX(elem->>'source') AS source, "
        "  COUNT(DISTINCT api_assets.id) AS total_cnt, "
        "  COUNT(DISTINCT CASE WHEN elem->>'change_type' IN ('add', 'modify') THEN api_assets.id END) AS changed_cnt "
        "FROM api_assets, jsonb_array_elements(COALESCE(api_assets.requirement_refs, '[]'::jsonb)) AS elem "
        "WHERE api_assets.is_deleted = false "
        "  AND api_assets.space = :space "
        "  AND elem->>'id' IS NOT NULL "
        "GROUP BY elem->>'id' "
        "ORDER BY BOOL_OR(COALESCE((elem->>'archived')::boolean, false)) ASC, COUNT(DISTINCT api_assets.id) DESC, MAX(elem->>'title') ASC"
    ), {"space": space})).all()

    result = []
    for r in rows:
        if r.archived and not include_archived:
            continue
        result.append({
            "id": r.req_id,
            "title": r.title or r.req_id,
            "count": int(r.total_cnt or 0),
            "changed_count": int(r.changed_cnt or 0),
            "archived": bool(r.archived),
            "source": r.source or "manual",
        })
    return result


@router.post("/assets/export")
async def export_assets(
    request: ApiAssetExportRequest,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    导出勾选的接口资产为 JSON 文件。只导出可移植的接口定义
    (name/case_name/case_type/version/protocol_type/config/description/remark/tags),
    归属维度(project/module/service)在导入时按所选维度重新指定,不随文件迁移。
    """
    ids = list(dict.fromkeys(request.asset_ids))
    result = await db.execute(
        select(ApiAsset)
        .where(ApiAsset.id.in_(ids))
        .order_by(ApiAsset.sort_key.asc().nulls_last(), ApiAsset.created_at.asc())
    )
    assets = result.scalars().all()

    def _serialize(a: ApiAsset) -> dict:
        return {
            "name": a.name,
            "case_name": a.case_name,
            "case_type": a.case_type,
            "version": a.version,
            "protocol_type": a.protocol_type.value if a.protocol_type else None,
            "config": a.config or {},
            "description": a.description,
            "remark": a.remark,
            "tags": a.tags or [],
        }

    payload = {"version": 1, "assets": [_serialize(a) for a in assets]}
    content = json.dumps(payload, ensure_ascii=False, indent=2)
    filename = f"api_assets_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    return Response(
        content=content.encode("utf-8"),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/assets/import")
async def import_assets(
    file: UploadFile = File(...),
    project_id: uuid.UUID | None = Form(None),
    module_id: uuid.UUID | None = Form(None),
    service_id: uuid.UUID | None = Form(None),
    space: str = Form("baseline"),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    从 JSON 文件批量导入接口资产。归属按「所选维度」重新指定(三选一,都不传则导入为全局资产):
    - module_id: module_id=该模块, project_id=模块所属项目(自动), service_id 清空
    - service_id: service_id=该服务, project_id/module_id 清空
    - project_id: project_id=该项目, module_id/service_id 清空
    """
    try:
        raw = json.loads(await file.read())
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"JSON 解析失败: {exc}") from exc

    items = raw.get("assets") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        raise HTTPException(status_code=400, detail="文件内容必须为 {assets: [...]} 或 [...] 结构")

    target_module = await db.get(ApiModule, module_id) if module_id else None
    if module_id and not target_module:
        raise HTTPException(status_code=404, detail="Module not found")
    target_service = await db.get(ApiService, service_id) if service_id else None
    if service_id and not target_service:
        raise HTTPException(status_code=404, detail="Service not found")

    if space not in ("baseline", "dev", "test"):
        raise HTTPException(status_code=400, detail="space 必须是 baseline/dev/test")
    _require_space_write(user, space, owner_id=user.id)

    # 导入顺序:按文件中的接口顺序,排到当前全局顺序末尾。
    # 取现有最大 sort_key 作基准,按文件顺序依次 +1 赋值,保证导入后列表按文件顺序展示;
    # 不依赖 created_at 微秒先后(同批多条插入时不稳定)。
    max_sort_key = (
        await db.execute(select(func.max(ApiAsset.sort_key)))
    ).scalar_one_or_none()
    next_sort_key = Decimal(max_sort_key) if max_sort_key is not None else Decimal(0)

    imported = 0
    errors: list[str] = []
    for idx, it in enumerate(items, start=1):
        try:
            item = ApiAssetImportItem.model_validate(it)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"第{idx}条校验失败: {exc}")
            continue

        if target_module:
            final_project_id = target_module.project_id
            final_module_id = target_module.id
            final_service_id = None
        elif target_service:
            final_project_id = None
            final_module_id = None
            final_service_id = target_service.id
        else:
            final_project_id = project_id
            final_module_id = None
            final_service_id = None

        next_sort_key += 1
        db.add(ApiAsset(
            name=item.name,
            case_name=item.case_name,
            case_type=item.case_type,
            version=item.version,
            protocol_type=item.protocol_type,
            config=item.config,
            description=item.description,
            remark=item.remark,
            tags=item.tags,
            project_id=final_project_id,
            module_id=final_module_id,
            service_id=final_service_id,
            space=space,
            owner_id=user.id if space == "dev" else None,
            created_by_id=user.id,
            sort_key=next_sort_key,
        ))
        imported += 1

    await db.commit()
    return {"imported": imported, "skipped": len(errors), "errors": errors}


def _merge_apifox_auth(parent_auth: dict | None, node_auth: dict | None) -> dict | None:
    """按 Apifox 层级继承规则合并鉴权配置。"""
    if not node_auth or not isinstance(node_auth, dict):
        return parent_auth
    atype = node_auth.get("type")
    if atype == "noauth":
        return None
    if atype == "inherit" or not atype:
        return parent_auth
    if atype == "bearer":
        token = (node_auth.get("bearer") or {}).get("token")
        if token:
            return node_auth
        return parent_auth
    if atype == "basic":
        basic = node_auth.get("basic") or {}
        if basic.get("username") or basic.get("password"):
            return node_auth
        return parent_auth
    if atype == "apiKey":
        key = (node_auth.get("apiKey") or {}).get("key")
        if key:
            return node_auth
        return parent_auth
    return node_auth


def _format_script_comment(scripts: list, title: str) -> str:
    """将 Apifox JS 脚本格式化为 Python 注释块,供开发在调试面板/用例编辑时直接对照改写。"""
    if not scripts:
        return ""
    lines = [
        "# ==============================================================================",
        f"# [{title}]",
        "# 原始 JavaScript 脚本已提取如下，请根据业务逻辑转写为 Python 代码:",
        "# ------------------------------------------------------------------------------",
    ]
    for s in scripts:
        code = s.get("data") or ""
        for line in code.splitlines():
            lines.append(f"# {line}")
        lines.append("# ------------------------------------------------------------------------------")
    lines.append("# ==============================================================================")
    return "\n".join(lines)


def _apifox_api_to_config(
    api: dict,
    base_url: str,
    inherited_auth: dict | None = None,
    inherited_scripts: list | None = None,
) -> dict:
    """把 apifox 导出的单个接口节点(apiCollection[].items[].api)转换成接口资产 config。

    支持从父目录树继承鉴权配置与前置自定义脚本。前后置 JS 脚本存入保留字段 pre_script_js /
    post_script_js,同时生成注释版的 pre_script / post_script 便于开发在调试面板直接对照改写。
    """
    method = (api.get("method") or "GET").upper()
    path = api.get("path") or ""

    parameters = api.get("parameters") or {}

    # 路径参数替换:提取 parameters.path 中的示例值内联到 url 路径占位符
    for p in parameters.get("path") or []:
        if isinstance(p, dict) and p.get("name"):
            pval = p.get("example") if p.get("example") is not None else p.get("value")
            path = path.replace(f"{{{p['name']}}}", str(pval if pval is not None else ""))

    # URL 处理:若前端传入 base_url 则拼接,未传则保持原有路径
    url = (base_url.rstrip("/") + path) if base_url else path

    # Query 参数 (过滤 enable=false 并确保值为合法字符串)
    params: dict[str, Any] = {}
    for item in parameters.get("query") or []:
        if not isinstance(item, dict) or item.get("enable") is False:
            continue
        name = item.get("name")
        if name:
            val = item.get("example") if item.get("example") is not None else item.get("value")
            if isinstance(val, list):
                val = ",".join(str(x) for x in val)
            elif val is not None:
                val = str(val)
            params[name] = val if val is not None else ""

    # Header 参数 (过滤 enable=false 并统一转为字符串)
    headers: dict[str, Any] = {}
    for item in parameters.get("header") or []:
        if not isinstance(item, dict) or item.get("enable") is False:
            continue
        name = item.get("name")
        if name:
            val = item.get("example") if item.get("example") is not None else item.get("value")
            if isinstance(val, list):
                val = ",".join(str(x) for x in val)
            elif val is not None:
                val = str(val)
            headers[name] = val if val is not None else ""

    # 公共请求头 (如 token) 合并进来,不覆盖接口自身已定义的同名头
    common = api.get("commonParameters") or {}
    for item in common.get("header") or []:
        if not isinstance(item, dict) or item.get("enable") is False:
            continue
        name = item.get("name")
        if name and name not in headers:
            val = item.get("example") if item.get("example") is not None else item.get("value")
            if isinstance(val, list):
                val = ",".join(str(x) for x in val)
            elif val is not None:
                val = str(val)
            headers[name] = val if val is not None else ""

    # 鉴权解析:按 Apifox 规范合并祖先文件夹/项目设置与当前接口级鉴权
    auth = _merge_apifox_auth(inherited_auth, api.get("auth"))
    if auth:
        auth_type = auth.get("type")
        if auth_type == "bearer":
            token = (auth.get("bearer") or {}).get("token") or ""
            if token:
                headers.setdefault("Authorization", f"Bearer {token}")
        elif auth_type == "basic":
            basic = auth.get("basic") or {}
            username = basic.get("username") or ""
            password = basic.get("password") or ""
            if username or password:
                encoded = base64.b64encode(f"{username}:{password}".encode()).decode()
                headers.setdefault("Authorization", "Basic " + encoded)
        elif auth_type == "apiKey":
            api_key = auth.get("apiKey") or {}
            key = api_key.get("key")
            if key:
                if api_key.get("in") == "header":
                    headers.setdefault(key, api_key.get("value") or "")
                elif api_key.get("in") == "query":
                    params.setdefault(key, api_key.get("value") or "")

    config: dict[str, Any] = {
        "method": method,
        "url": url,
        "params": params,
        "headers": headers,
    }

    # 请求体:映射 body_type 并提取示例数据
    rb = api.get("requestBody") or {}
    rt = rb.get("type") or "none"
    if rt == "application/json":
        config["body_type"] = "json"
        examples = rb.get("examples") or []
        config["body"] = (examples[0].get("value") or "") if examples and isinstance(examples[0], dict) else ""
    elif rt in ("application/x-www-form-urlencoded", "multipart/form-data"):
        config["body_type"] = "multipart" if rt == "multipart/form-data" else "form"
        body: dict[str, Any] = {}
        for item in rb.get("parameters") or []:
            if not isinstance(item, dict) or item.get("enable") is False:
                continue
            name = item.get("name")
            if name:
                val = item.get("example") if item.get("example") is not None else item.get("value")
                if isinstance(val, list):
                    val = ",".join(str(x) for x in val)
                elif val is not None:
                    val = str(val)
                body[name] = val or ""
        config["body"] = body
    else:
        config["body_type"] = "none"

    # 响应示例
    responses = {r.get("id"): r for r in api.get("responses") or [] if isinstance(r, dict)}
    response_examples: list[dict[str, Any]] = []
    for ex in api.get("responseExamples") or []:
        if not isinstance(ex, dict):
            continue
        response = responses.get(ex.get("responseId")) or {}
        response_examples.append({
            "name": ex.get("name"),
            "code": response.get("code"),
            "body": ex.get("data"),
        })
    if response_examples:
        config["response_examples"] = response_examples

    # 前置脚本解析 (合并祖先继承与接口自身,遵循 inheritPreProcessors 覆盖控制)
    inherit_map = api.get("inheritPreProcessors") or {}
    active_pre = []
    for s in (inherited_scripts or []):
        sid = s.get("id")
        if inherit_map.get(sid, {}).get("enable") is False:
            continue
        active_pre.append(s)
    for p in api.get("preProcessors") or []:
        if isinstance(p, dict) and p.get("type") == "customScript" and p.get("data"):
            active_pre.append(p)

    if active_pre:
        config["pre_script_js"] = "\n\n".join(s.get("data", "") for s in active_pre)
        config["pre_script"] = _format_script_comment(active_pre, "Apifox 前置脚本待转换为 Python")

    # 后置脚本解析
    active_post = [
        p for p in api.get("postProcessors") or []
        if isinstance(p, dict) and p.get("type") == "customScript" and p.get("data")
    ]
    if active_post:
        config["post_script_js"] = "\n\n".join(s.get("data", "") for s in active_post)
        config["post_script"] = _format_script_comment(active_post, "Apifox 后置脚本待转换为 Python")

    return config


@router.post("/assets/import-apifox")
async def import_apifox(
    file: UploadFile = File(...),
    folder_id: uuid.UUID | None = Form(None),
    base_url: str = Form(""),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    导入 apifox 导出的 JSON 文件到开发空间「我的文件夹」。

    按 apifox 的目录树(apiCollection[0].items)递归还原个人文件夹结构,叶子接口节点
    (含 api 键)转成 HTTP 接口资产,落在对应新建文件夹里;不传 folder_id 则导入本人
    默认文件夹。单条接口解析失败只记 errors 并继续,不中断整批。
    """
    try:
        raw = json.loads(await file.read())
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"JSON 解析失败: {exc}") from exc

    api_collection = raw.get("apiCollection") if isinstance(raw, dict) else None
    if not isinstance(api_collection, list) or not api_collection:
        raise HTTPException(status_code=400, detail="文件缺少非空的 apiCollection 列表")

    root_node = api_collection[0] if isinstance(api_collection[0], dict) else {}
    root_items = root_node.get("items") or []
    if not isinstance(root_items, list):
        raise HTTPException(status_code=400, detail="apiCollection[0].items 必须为列表")

    # 根层鉴权与前置脚本提取 (祖先顶层)
    root_auth = root_node.get("auth") or (raw.get("projectSetting") or {}).get("auth")
    root_scripts = []
    for p in root_node.get("preProcessors") or []:
        if isinstance(p, dict) and p.get("type") == "customScript" and p.get("data"):
            root_scripts.append(p)

    _require_space_write(user, "dev", owner_id=user.id)

    # 目标根文件夹:指定了 folder_id 就用它(必须是本人的),否则用默认文件夹
    if folder_id:
        root_folder = await db.get(ApiPersonalFolder, folder_id)
        if not root_folder:
            raise HTTPException(status_code=404, detail="文件夹不存在")
        if root_folder.owner_id != user.id:
            raise HTTPException(status_code=403, detail="只能导入到本人的文件夹")
        root_folder_id = root_folder.id
    else:
        default_folder = await get_or_create_default_folder(db, user.id)
        root_folder_id = default_folder.id

    base_url = (base_url or "").strip()

    # 排序计数器:首次遇到某父级时查询现有 max 作基准,之后逐个 +1,排到末尾不乱序
    folder_seq: dict[uuid.UUID, int] = {}
    asset_seq: dict[uuid.UUID, Decimal] = {}

    async def _next_folder_sort(parent_id: uuid.UUID) -> int:
        """返回某父文件夹内下一个 sort_order(根层 parent_id 即根 folder_id)。"""
        if parent_id not in folder_seq:
            current = (await db.execute(
                select(func.max(ApiPersonalFolder.sort_order)).where(
                    ApiPersonalFolder.owner_id == user.id,
                    ApiPersonalFolder.parent_id == parent_id,
                )
            )).scalar_one_or_none()
            folder_seq[parent_id] = int(current) if current is not None else 0
        folder_seq[parent_id] += 1
        return folder_seq[parent_id]

    async def _next_asset_sort(target_folder_id: uuid.UUID) -> Decimal:
        """返回某文件夹内下一个 folder_sort_key。"""
        if target_folder_id not in asset_seq:
            current = (await db.execute(
                select(func.max(ApiAsset.folder_sort_key)).where(
                    ApiAsset.folder_id == target_folder_id,
                )
            )).scalar_one_or_none()
            asset_seq[target_folder_id] = Decimal(current) if current is not None else Decimal(0)
        asset_seq[target_folder_id] += Decimal(1)
        return asset_seq[target_folder_id]

    imported = 0
    folders_created = 0
    errors: list[str] = []

    async def _walk(
        nodes: list,
        parent_folder_id: uuid.UUID,
        current_auth: dict | None,
        current_scripts: list,
    ) -> None:
        nonlocal imported, folders_created
        for node in nodes:
            if not isinstance(node, dict):
                continue

            api = node.get("api")
            if isinstance(api, dict):
                # 接口节点:转成 HTTP 接口资产挂到当前文件夹
                name = node.get("name") or api.get("name") or "未命名接口"
                try:
                    tags = api.get("tags")
                    asset = ApiAsset(
                        name=name,
                        protocol_type=ProtocolType.HTTP,
                        config=_apifox_api_to_config(api, base_url, current_auth, current_scripts),
                        description=api.get("description") or None,
                        tags=tags if isinstance(tags, list) else [],
                        space="dev",
                        folder_id=parent_folder_id,
                        owner_id=user.id,
                        created_by_id=user.id,
                        folder_sort_key=await _next_asset_sort(parent_folder_id),
                    )
                    db.add(asset)
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"接口「{name}」解析失败: {exc}")
                    continue
                imported += 1
                continue

            items = node.get("items")
            if isinstance(items, list):
                # 文件夹节点:先建文件夹拿到 id,再递归其子项
                folder = ApiPersonalFolder(
                    name=node.get("name") or "未命名文件夹",
                    owner_id=user.id,
                    parent_id=parent_folder_id,
                    sort_order=await _next_folder_sort(parent_folder_id),
                )
                db.add(folder)
                await db.flush()
                folders_created += 1

                f_auth = _merge_apifox_auth(current_auth, node.get("auth"))
                f_scripts = list(current_scripts)
                for p in node.get("preProcessors") or []:
                    if isinstance(p, dict) and p.get("type") == "customScript" and p.get("data"):
                        f_scripts.append(p)

                await _walk(items, folder.id, f_auth, f_scripts)
                continue

            # 既无 api 也无 items 的节点(如说明性分组)直接跳过
            continue

    await _walk(root_items, root_folder_id, root_auth, root_scripts)
    await db.commit()
    return {
        "imported": imported,
        "folders": folders_created,
        "skipped": len(errors),
        "errors": errors,
    }


# ==============================================================================
# ApiAsset (接口资产) 路由
# ==============================================================================

@router.post("/assets", response_model=ApiAssetResponse)
async def create_asset(
    *,
    db: AsyncSession = Depends(get_async_session),
    asset_in: ApiAssetCreate,
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    新建接口资产
    """
    space = asset_in.space
    if space not in ("baseline", "dev", "test"):
        raise HTTPException(status_code=400, detail="space 必须是 baseline/dev/test")
    _require_space_write(user, space, owner_id=user.id)

    if asset_in.module_id:
        module = await db.get(ApiModule, asset_in.module_id)
        if not module:
            raise HTTPException(status_code=404, detail="Module not found")

    if asset_in.service_id:
        service = await db.get(ApiService, asset_in.service_id)
        if not service:
            raise HTTPException(status_code=404, detail="Service not found")

    if asset_in.folder_id:
        if space != "dev":
            raise HTTPException(status_code=400, detail="folder_id 仅开发空间使用")
        folder = await db.get(ApiPersonalFolder, asset_in.folder_id)
        if not folder or folder.owner_id != user.id:
            raise HTTPException(status_code=403, detail="只能挂到本人的文件夹")

    payload_data = asset_in.model_dump()
    payload_data["requirement_refs"] = normalize_requirement_refs(payload_data.get("requirement_refs"))
    payload_data["project_ids"] = merge_project_ids(payload_data.get("project_ids"), asset_in.project_id)
    if not payload_data.get("operation_key"):
        payload_data["operation_key"] = normalize_operation_key_from_config(
            asset_in.protocol_type, asset_in.config
        )
    asset = ApiAsset(**payload_data, created_by_id=user.id)
    if space == "dev":
        asset.owner_id = user.id
    db.add(asset)
    await db.commit()
    await db.refresh(asset)
    return asset


@router.put("/assets/{asset_id}", response_model=ApiAssetResponse)
async def update_asset(
    *,
    db: AsyncSession = Depends(get_async_session),
    asset_id: uuid.UUID,
    asset_in: ApiAssetUpdate,
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    更新接口资产
    """
    asset = await db.get(ApiAsset, asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")
    _require_space_write(user, asset.space, asset.owner_id)

    update_data = asset_in.model_dump(exclude_unset=True)
    
    if "module_id" in update_data and update_data["module_id"] is not None:
        module = await db.get(ApiModule, update_data["module_id"])
        if not module:
            raise HTTPException(status_code=404, detail="Module not found")

    if "service_id" in update_data and update_data["service_id"] is not None:
        service = await db.get(ApiService, update_data["service_id"])
        if not service:
            raise HTTPException(status_code=404, detail="Service not found")

    if "folder_id" in update_data and update_data["folder_id"] is not None:
        if asset.space != "dev":
            raise HTTPException(status_code=400, detail="只有开发空间资产可归入个人文件夹")
        folder = await db.get(ApiPersonalFolder, update_data["folder_id"])
        if not folder:
            raise HTTPException(status_code=404, detail="Folder not found")
        if folder.owner_id != user.id:
            raise HTTPException(status_code=403, detail="只能移动到本人的文件夹")

    if "requirement_refs" in update_data:
        update_data["requirement_refs"] = normalize_requirement_refs(update_data["requirement_refs"])
    if "project_ids" in update_data:
        cleaned_pids = merge_project_ids(update_data["project_ids"])
        if "project_id" not in update_data:
            update_data["project_id"] = uuid.UUID(cleaned_pids[0]) if cleaned_pids else None
            update_data["project_ids"] = cleaned_pids
        elif update_data["project_id"] is None and not cleaned_pids:
            update_data["project_ids"] = []
        else:
            update_data["project_ids"] = merge_project_ids(cleaned_pids, update_data["project_id"])
    elif "project_id" in update_data:
        if update_data["project_id"] is None:
            update_data["project_ids"] = []
        else:
            update_data["project_ids"] = merge_project_ids(asset.project_ids, update_data["project_id"])
    # operation_key 默认不接受前端直接篡改，由同步绑定或 config(method+url) 自动维护
    update_data.pop("operation_key", None)

    old_config = copy.deepcopy(asset.config or {}) if "config" in update_data else None
    config_changed = "config" in update_data and update_data["config"] != old_config

    for field, value in update_data.items():
        setattr(asset, field, value)

    binding: ApiAssetSyncBinding | None = None
    if config_changed or not asset.operation_key:
        binding = (
            await db.execute(select(ApiAssetSyncBinding).where(ApiAssetSyncBinding.asset_id == asset.id))
        ).scalar_one_or_none()

    if binding and binding.operation_key:
        # 已绑定外部同步源的资产：始终锁定为 OpenAPI 原始模板 operation_key
        asset.operation_key = binding.operation_key
    elif asset.config:
        # 未绑定外部同步源的资产（手工新建 / 手工复制副本 / 独立基线）：
        # - 仅把 {orderId} 换成真实值 998877 或 {{order_id}}（静态路径段仍匹配）-> 保留原模板 operation_key；
        # - 修改了请求方法或静态路径段（如复制旧接口当模板改成另一个新接口 URL）-> 自动重算为新接口 operation_key。
        if not asset.operation_key or (
            config_changed
            and not operation_key_matches_config(asset.operation_key, asset.protocol_type, asset.config)
        ):
            new_op_key = normalize_operation_key_from_config(asset.protocol_type, asset.config)
            if new_op_key and new_op_key != asset.operation_key:
                asset.operation_key = new_op_key
                if "requirement_refs" not in update_data and asset.requirement_refs:
                    asset.requirement_refs = [
                        r for r in asset.requirement_refs
                        if isinstance(r, dict) and r.get("source") != "sync"
                    ]

    asset.updated_by_id = user.id

    db.add(asset)

    # 若该资产绑定了外部同步源且 config 发生变更，自动追加修订记录 r(n)，支持演进追溯与任意版本回滚
    if config_changed and binding:
        max_rev = (
            await db.execute(
                select(func.coalesce(func.max(ApiAssetRevision.revision_no), 0)).where(
                    ApiAssetRevision.asset_id == asset.id
                )
            )
        ).scalar_one()
        db.add(
            ApiAssetRevision(
                asset_id=asset.id,
                sync_version_seq=binding.synced_version_seq,
                revision_no=int(max_rev) + 1,
                change_type="manual_edited",
                change_summary="手工编辑并保存接口配置",
                field_diffs=[],
                config_snapshot=copy.deepcopy(asset.config or {}),
                operator_id=user.id,
            )
        )

    await db.commit()
    await db.refresh(asset)
    await _attach_revision_counts(db, [asset])
    return asset


@router.post("/assets/{asset_id}/copy", response_model=ApiAssetResponse, status_code=201)
async def copy_asset(
    *,
    db: AsyncSession = Depends(get_async_session),
    asset_id: uuid.UUID,
    project_id: uuid.UUID | None = Query(None, description="当前所在项目ID（仅归属当前项目，不继承原多项目共享）"),
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    复制接口资产:复制完整接口定义,生成名为「{原名称} (副本)」的新资产。

    只复制接口定义本身(name/case_name/case_type/protocol_type/project_id/module_id/
    service_id/config/description/tags/source_generation_id);
    debug_status/last_debug_at/debug_error 是瞬时调试状态,不复刻,新资产视为未调试。
    """
    asset = await db.get(ApiAsset, asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")
    _require_space_write(user, asset.space, asset.owner_id)

    exclude = {
        "id", "created_at", "updated_at", "created_by_id", "updated_by_id",
        "is_deleted", "deleted_at",
        "debug_status", "last_debug_at", "debug_error",
        # 归属/溯源字段不复刻:副本不应继承原 owner、原个人文件夹、原溯源指向
        "owner_id", "folder_id", "source_asset_id",
    }
    fields = {c.name for c in ApiAsset.__table__.columns if c.name not in exclude}
    new_asset = ApiAsset(**{f: getattr(asset, f) for f in fields}, created_by_id=user.id, updated_by_id=user.id)
    new_asset.name = f"{asset.name} (副本)"
    # 手动复制的副本只归属当前操作项目（或单主项目），不继承原接口的多项目共享 project_ids
    if project_id is not None:
        new_asset.project_id = project_id
        new_asset.project_ids = [str(project_id)]
    else:
        new_asset.project_ids = [str(asset.project_id)] if asset.project_id else []
    if asset.space == "dev":
        new_asset.owner_id = user.id
        if asset.folder_id:
            folder = await db.get(ApiPersonalFolder, asset.folder_id)
            if folder and folder.owner_id == user.id:
                new_asset.folder_id = folder.id
            else:
                def_f = await get_or_create_default_folder(db, user.id)
                new_asset.folder_id = def_f.id
        else:
            def_f = await get_or_create_default_folder(db, user.id)
            new_asset.folder_id = def_f.id
    else:
        new_asset.owner_id = None
        new_asset.folder_id = None
    new_asset.source_asset_id = None

    db.add(new_asset)
    await db.flush()  # 先分配 new_asset.id,才能参与下面的排序键重排

    # 副本插到源下面。排序维度与 list_assets / move 保持一致:
    #   - dev 空间:同时维护「文件夹内 folder_sort_key」(副本所在文件夹)与「该用户空间内全局
    #     sort_key」(每个用户一套,「我的文件夹」根视图按此排),两个维度副本都插源下面。
    #   - baseline/test:只维护空间内全局 sort_key。
    # 源排序键为 NULL(新建/导入资产)时也能插源下面;源不在该上下文(如 admin 复制他人 dev
    # 资产落自己默认文件夹)则副本追加到该上下文末尾。
    async def _reorder(col, ctx_conditions, source_in_ctx: bool):
        q = select(ApiAsset.id).where(ApiAsset.space == asset.space)
        for cond in ctx_conditions:
            q = q.where(cond)
        ids = list((await db.execute(
            q.order_by(col.asc().nulls_last(), ApiAsset.created_at.asc())
        )).scalars().all())
        if source_in_ctx and asset.id in ids:
            ids.insert(ids.index(asset.id) + 1, new_asset.id)
        else:
            ids.append(new_asset.id)
        positions = {aid: pos for pos, aid in enumerate(ids, start=1)}
        await db.execute(
            update(ApiAsset)
            .where(ApiAsset.id.in_(ids))
            .values(**{col.key: case(positions, value=ApiAsset.id, else_=col)})
            .execution_options(synchronize_session=False)
        )

    if asset.space == "dev":
        # 文件夹内排序:副本实际落在 new_asset.folder_id(源是本人文件夹则同源,否则默认文件夹)
        await _reorder(
            ApiAsset.folder_sort_key,
            (ApiAsset.folder_id == new_asset.folder_id,),
            source_in_ctx=(asset.folder_id == new_asset.folder_id),
        )
        # 空间内全局排序(每个用户一套):「我的文件夹」根视图按 sort_key 排
        await _reorder(
            ApiAsset.sort_key,
            (ApiAsset.owner_id == user.id,),
            source_in_ctx=(asset.owner_id == user.id),
        )
    else:
        await _reorder(ApiAsset.sort_key, (), source_in_ctx=True)

    await db.commit()
    await db.refresh(new_asset)
    return new_asset


@router.post("/assets/copy-space", response_model=list[ApiAssetResponse], status_code=201)
async def copy_assets_across_space(
    *,
    request: ApiAssetCopySpaceRequest,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """跨空间复制接口资产:一个端点承载 基线/他人开发/测试→我的开发文件夹、基线/开发→测试。

    只复制「定义」字段(name/case_name/case_type/version/protocol_type/config/description/
    remark/tags),写 source_asset_id 溯源;dev 空间落 owner_id=当前用户;目标维度(项目/模块/服务)
    缺省沿用源,可传参覆盖;不复制调试瞬时状态;副本按源空间排序键的相对顺序落到目标空间末尾。
    """
    target_space = request.target_space
    if target_space not in ("baseline", "dev", "test"):
        raise HTTPException(status_code=400, detail="target_space 必须是 baseline/dev/test")
    if target_space != "dev" and request.folder_id:
        raise HTTPException(status_code=400, detail="folder_id 仅开发空间使用")
    # 目标空间写权限:dev 传 owner_id=本人(恒过),baseline/test 走权限点 api:asset:{space}:edit
    _require_space_write(user, target_space, owner_id=user.id)

    resolved_folder_id = None
    if target_space == "dev":
        if request.folder_id:
            folder = await db.get(ApiPersonalFolder, request.folder_id)
            if not folder or folder.owner_id != user.id:
                raise HTTPException(status_code=403, detail="只能复制到本人的文件夹")
            resolved_folder_id = folder.id
        else:
            # 未选文件夹时自动落到本人的默认文件夹(不存在则惰性创建),保证 dev 空间资产都有归属文件夹
            def_folder = await get_or_create_default_folder(db, user.id)
            resolved_folder_id = def_folder.id

    if request.module_id and not await db.get(ApiModule, request.module_id):
        raise HTTPException(status_code=404, detail="Module not found")
    if request.service_id and not await db.get(ApiService, request.service_id):
        raise HTTPException(status_code=404, detail="Service not found")

    # 源资产:去重且按源空间排序键排(dev 挂文件夹用 folder_sort_key,其余用 sort_key;None 排最后),
    # 保证副本在目标空间按源相对顺序落位,而不是全落末尾。
    src_assets: list[ApiAsset] = []
    for asset_id in dict.fromkeys(request.asset_ids):  # 去重且保序
        src = await db.get(ApiAsset, asset_id)
        if not src:
            raise HTTPException(status_code=404, detail=f"Asset not found: {asset_id}")
        src_assets.append(src)

    def _src_key(a: ApiAsset):
        k = a.folder_sort_key if (a.space == "dev" and a.folder_id is not None) else a.sort_key
        return (k is None, k)

    src_assets.sort(key=_src_key)

    # 目标上下文排序维度:dev 挂文件夹走 folder_sort_key,基线/测试走空间内全局 sort_key
    target_folder_ctx = target_space == "dev"
    target_sort_col = ApiAsset.folder_sort_key if target_folder_ctx else ApiAsset.sort_key

    new_assets: list[ApiAsset] = []
    for src in src_assets:
        new_asset = ApiAsset(
            name=src.name,
            case_name=src.case_name,
            case_type=src.case_type,
            version=src.version,
            protocol_type=src.protocol_type,
            config=src.config,
            description=src.description,
            remark=src.remark,
            tags=src.tags,
            operation_key=src.operation_key or normalize_operation_key_from_config(src.protocol_type, src.config),
            requirement_refs=copy.deepcopy(src.requirement_refs or []),
            project_id=request.project_id if request.project_id is not None else src.project_id,
            project_ids=merge_project_ids(
                src.project_ids,
                request.project_id if request.project_id is not None else src.project_id,
            ),
            module_id=request.module_id if request.module_id is not None else src.module_id,
            service_id=request.service_id if request.service_id is not None else src.service_id,
            space=target_space,
            folder_id=resolved_folder_id,
            owner_id=user.id if target_space == "dev" else None,
            source_asset_id=src.id,
            created_by_id=user.id,
        )
        db.add(new_asset)
        new_assets.append(new_asset)

    await db.flush()  # 先分配副本 id,才能参与排序键重排

    # 目标上下文现有资产有序 id(与 list_assets 一致),把副本按源顺序追加到末尾后整体重排 1..N,
    # 保证副本保持源相对顺序且排在目标末尾。
    ctx_query = select(ApiAsset.id).where(ApiAsset.space == target_space)
    if target_folder_ctx:
        ctx_query = ctx_query.where(ApiAsset.folder_id == resolved_folder_id)
    ids = list((await db.execute(
        ctx_query.order_by(target_sort_col.asc().nulls_last(), ApiAsset.created_at.asc())
    )).scalars().all())
    ids.extend(a.id for a in new_assets)

    positions = {aid: pos for pos, aid in enumerate(ids, start=1)}
    await db.execute(
        update(ApiAsset)
        .where(ApiAsset.id.in_(ids))
        .values(**{target_sort_col.key: case(positions, value=ApiAsset.id, else_=target_sort_col)})
        .execution_options(synchronize_session=False)
    )

    await db.commit()
    for a in new_assets:
        await db.refresh(a)
    return new_assets


@router.post("/assets/merge-to-baseline", response_model=ApiAssetMergeResponse)
async def merge_assets_to_baseline(
    *,
    request: ApiAssetMergeRequest,
    dry_run: bool = Query(False, description="true=仅返回合入清单预览,不落库"),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """测试空间 → 基线空间合入:按 source_asset_id 溯源。

    - 有来源且基线资产仍在:更新对应基线资产(定义字段回写);
    - 无来源或来源基线已删除:基线新建,并回写测试资产的 source_asset_id 指向新基线(便于再合入时溯源)。
    合入基线:superuser 直通、test 角色放行、其余走 api:asset:baseline:edit 权限点。
    """
    # 合入基线:superuser 直通、test 角色放行、其余走 baseline:edit 权限点
    if get_user_role(user) != "test":
        _require_space_write(user, "baseline")

    # 预加载测试空间与基线空间存活资产及同步绑定关系，支持三级精准匹配且彻底防止手工副本误覆盖原主接口：
    # 1) source_asset_id 显式溯源：最高优先级一对一精准更新（不依赖任何名称）；
    # 2) 主正向接口防重对齐：仅「绑定同步源的主契约资产(case_variant=positive_200)」或「测试空间该接口唯一/首条主正向资产」
    #    允许按 operation_key / normalized_url 自动对齐基线主正向接口（不依赖接口名称 name 或用例名称 case_name，改名也不产生重复）；
    # 3) 手工复制副本保护：手动点「复制」生成的副本无同步绑定且非首条主资产，且已被其他存活测试资产通过 source_asset_id 占用的基线禁止被副本抢占；
    #    副本首次合入一律走 create 新建独立基线并回写自己的 source_asset_id，后续再合入通过 source_asset_id 只更新自身基线。
    test_rows = (
        await db.execute(
            select(ApiAsset)
            .where(
                ApiAsset.space == "test",
                ApiAsset.is_deleted == False,  # noqa: E712
            )
            .order_by(ApiAsset.created_at.asc())
        )
    ).scalars().all()
    test_asset_ids = [ta.id for ta in test_rows]
    test_bindings: dict[uuid.UUID, ApiAssetSyncBinding] = {}
    if test_asset_ids:
        b_rows = (
            await db.execute(
                select(ApiAssetSyncBinding).where(ApiAssetSyncBinding.asset_id.in_(test_asset_ids))
            )
        ).scalars().all()
        test_bindings = {b.asset_id: b for b in b_rows}

    baseline_rows = (
        await db.execute(
            select(ApiAsset)
            .where(
                ApiAsset.space == "baseline",
                ApiAsset.is_deleted == False,  # noqa: E712
            )
            .order_by(ApiAsset.created_at.asc())
        )
    ).scalars().all()
    active_baseline_by_id: dict[uuid.UUID, ApiAsset] = {ba.id: ba for ba in baseline_rows}

    claimed_baseline_owners: dict[uuid.UUID, set[uuid.UUID]] = {}
    for ta in test_rows:
        if ta.source_asset_id and ta.source_asset_id in active_baseline_by_id:
            claimed_baseline_owners.setdefault(ta.source_asset_id, set()).add(ta.id)

    def _pos_rank(ta: ApiAsset) -> tuple[int, int]:
        b = test_bindings.get(ta.id)
        is_sync_pos = 0 if (b and b.case_variant == "positive_200") else 1
        has_valid_src = 0 if (ta.source_asset_id and ta.source_asset_id in active_baseline_by_id) else 1
        return (is_sync_pos, has_valid_src)

    primary_pos_test_id_by_opkey: dict[str, uuid.UUID] = {}
    primary_pos_rank_by_opkey: dict[str, tuple[int, int]] = {}
    primary_nonpos_test_id_by_key: dict[tuple[str, str, str], uuid.UUID] = {}
    for ta in test_rows:
        ta_op = ta.operation_key or normalize_operation_key_from_config(ta.protocol_type, ta.config)
        if not ta_op:
            continue
        ta_ct = (ta.case_type or "positive").strip().lower()
        if ta_ct == "positive":
            rk = _pos_rank(ta)
            if ta_op not in primary_pos_test_id_by_opkey or rk < primary_pos_rank_by_opkey[ta_op]:
                primary_pos_test_id_by_opkey[ta_op] = ta.id
                primary_pos_rank_by_opkey[ta_op] = rk
        else:
            b = test_bindings.get(ta.id)
            variant_k = (b.case_variant if b else None) or (ta.case_name or "").strip()
            k3 = (ta_op, ta_ct, variant_k)
            if k3 not in primary_nonpos_test_id_by_key or (
                b is not None and test_bindings.get(primary_nonpos_test_id_by_key[k3]) is None
            ):
                primary_nonpos_test_id_by_key[k3] = ta.id

    sorted_pos_baselines = sorted(
        (ba for ba in baseline_rows if (ba.case_type or "positive").strip().lower() == "positive"),
        key=lambda ba: (0 if (ba.case_name or "").strip() in ("", "正向 200") else 1),
    )
    unclaimed_pos_by_opkey: dict[str, ApiAsset] = {}
    unclaimed_pos_by_norm_url: dict[str, ApiAsset] = {}
    any_pos_by_opkey: dict[str, ApiAsset] = {}
    any_pos_by_norm_url: dict[str, ApiAsset] = {}
    for ba in sorted_pos_baselines:
        norm_k = normalize_operation_key_from_config(ba.protocol_type, ba.config)
        if ba.operation_key:
            any_pos_by_opkey.setdefault(ba.operation_key, ba)
        if norm_k:
            any_pos_by_norm_url.setdefault(norm_k, ba)
        if ba.id not in claimed_baseline_owners:
            if ba.operation_key:
                unclaimed_pos_by_opkey.setdefault(ba.operation_key, ba)
            if norm_k:
                unclaimed_pos_by_norm_url.setdefault(norm_k, ba)

    unclaimed_nonpos_by_opkey: dict[tuple[str, str, str], ApiAsset] = {}
    unclaimed_nonpos_by_norm_url: dict[tuple[str, str, str], ApiAsset] = {}
    for ba in baseline_rows:
        if ba.id in claimed_baseline_owners:
            continue
        ba_ct = (ba.case_type or "positive").strip().lower()
        if ba_ct == "positive":
            continue
        ba_cn = (ba.case_name or "").strip()
        if ba.operation_key:
            unclaimed_nonpos_by_opkey.setdefault((ba.operation_key, ba_ct, ba_cn), ba)
        norm_k = normalize_operation_key_from_config(ba.protocol_type, ba.config)
        if norm_k:
            unclaimed_nonpos_by_norm_url.setdefault((norm_k, ba_ct, ba_cn), ba)

    items: list[ApiAssetMergeItem] = []
    to_merge: list[tuple[ApiAsset, ApiAsset | None, bool]] = []
    batch_claimed_targets: dict[uuid.UUID, bool] = {}

    for asset_id in dict.fromkeys(request.asset_ids):  # 去重保序
        src = await db.get(ApiAsset, asset_id)
        if not src:
            raise HTTPException(status_code=404, detail=f"Asset not found: {asset_id}")
        if src.space != "test":
            raise HTTPException(status_code=400, detail=f"只有测试空间资产可合入基线: {src.name}")

        src_binding = test_bindings.get(src.id)
        src_ct = (src.case_type or "positive").strip().lower()
        src_op = src.operation_key or normalize_operation_key_from_config(src.protocol_type, src.config)
        is_sync_primary = bool(src_ct == "positive" and src_binding and src_binding.case_variant == "positive_200")

        target: ApiAsset | None = None
        match_reason: str | None = None
        if src.source_asset_id and src.source_asset_id in active_baseline_by_id:
            target = active_baseline_by_id[src.source_asset_id]
            match_reason = "source_asset_id"

        if target is None and src_op:
            if src_ct == "positive":
                is_space_primary = primary_pos_test_id_by_opkey.get(src_op) == src.id
                if is_sync_primary:
                    cand = (
                        unclaimed_pos_by_opkey.get(src_op)
                        or any_pos_by_opkey.get(src_op)
                    )
                    cand_reason = "operation_key"
                    if cand is None:
                        cand = unclaimed_pos_by_norm_url.get(src_op) or any_pos_by_norm_url.get(src_op)
                        cand_reason = "normalized_url"
                    if cand is not None:
                        target = cand
                        match_reason = cand_reason
                        batch_claimed_targets[cand.id] = True
                elif is_space_primary:
                    cand = unclaimed_pos_by_opkey.get(src_op)
                    cand_reason = "operation_key"
                    if cand is None:
                        cand = unclaimed_pos_by_norm_url.get(src_op)
                        cand_reason = "normalized_url"
                    if cand is not None and cand.id not in batch_claimed_targets:
                        target = cand
                        match_reason = cand_reason
                        batch_claimed_targets[cand.id] = False
            else:
                src_cn = (src.case_name or "").strip()
                variant_k = (src_binding.case_variant if src_binding else None) or src_cn
                is_case_primary = (src_binding is not None) or (
                    primary_nonpos_test_id_by_key.get((src_op, src_ct, variant_k)) == src.id
                )
                if is_case_primary:
                    cand = unclaimed_nonpos_by_opkey.get((src_op, src_ct, src_cn))
                    cand_reason = "operation_key"
                    if cand is None:
                        cand = unclaimed_nonpos_by_norm_url.get((src_op, src_ct, src_cn))
                        cand_reason = "normalized_url"
                    if cand is not None and cand.id not in batch_claimed_targets:
                        target = cand
                        match_reason = cand_reason
                        batch_claimed_targets[cand.id] = False

        action = "update" if target else "create"
        items.append(ApiAssetMergeItem(
            asset_id=src.id,
            name=src.name,
            action=action,
            target_asset_id=target.id if target else None,
            baseline_name=target.name if target else None,
            match_reason=match_reason,
        ))
        to_merge.append((src, target, is_sync_primary))

    if dry_run:
        return ApiAssetMergeResponse(items=items, merged=0)

    new_baselines: list[tuple[ApiAsset, ApiAsset]] = []
    created_sync_primary_in_batch: dict[str, ApiAsset] = {}
    for src, target, is_sync_primary in to_merge:
        src_op_key = src.operation_key or normalize_operation_key_from_config(src.protocol_type, src.config)
        if target is None and is_sync_primary and src_op_key and src_op_key in created_sync_primary_in_batch:
            target = created_sync_primary_in_batch[src_op_key]
        if target:
            target.name = src.name
            target.case_name = src.case_name
            target.case_type = src.case_type
            target.version = src.version
            target.protocol_type = src.protocol_type
            target.config = src.config
            target.description = src.description
            target.remark = src.remark
            target.tags = src.tags
            if not target.operation_key and src_op_key:
                target.operation_key = src_op_key
            target.requirement_refs = merge_requirement_refs(target.requirement_refs, src.requirement_refs)
            target.project_ids = merge_project_ids(target.project_ids, target.project_id, src.project_ids, src.project_id)
            target.project_id = target.project_id or src.project_id
            target.module_id = src.module_id or target.module_id
            target.service_id = src.service_id or target.service_id
            target.updated_by_id = user.id
            if src.source_asset_id != target.id:
                src.source_asset_id = target.id
        else:
            nb = ApiAsset(
                name=src.name,
                case_name=src.case_name,
                case_type=src.case_type,
                version=src.version,
                protocol_type=src.protocol_type,
                config=src.config,
                description=src.description,
                remark=src.remark,
                tags=src.tags,
                operation_key=src_op_key,
                requirement_refs=normalize_requirement_refs(src.requirement_refs),
                project_id=src.project_id,
                project_ids=merge_project_ids(src.project_ids, src.project_id),
                module_id=src.module_id,
                service_id=src.service_id,
                space="baseline",
                created_by_id=user.id,
            )
            db.add(nb)
            new_baselines.append((src, nb))
            if is_sync_primary and src_op_key:
                created_sync_primary_in_batch[src_op_key] = nb

    await db.flush()  # 先分配新基线 id,再回写溯源
    for src, nb in new_baselines:
        src.source_asset_id = nb.id

    # 排序合入(彻底同步):本次合入涉及的基线资产(新建 + 更新)按测试空间 sort_key 相对顺序
    # 重排为基线末尾的连续块;基线其余资产保持原有相对顺序(1..K 重编号),合入块排其后。
    merged_pairs: list[tuple[ApiAsset, ApiAsset]] = [
        *new_baselines,  # (src, nb) 新建
        *((src, target) for src, target, _ in to_merge if target is not None),  # (src, target) 更新
    ]
    merged_pairs.sort(key=lambda p: (p[0].sort_key is None, p[0].sort_key))
    merged_ids = list(dict.fromkeys(asset.id for _, asset in merged_pairs))

    all_ids = list((await db.execute(
        select(ApiAsset.id)
        .where(ApiAsset.space == "baseline")
        .order_by(ApiAsset.sort_key.asc().nulls_last(), ApiAsset.created_at.asc())
    )).scalars().all())
    reordered = [aid for aid in all_ids if aid not in merged_ids]
    reordered.extend(merged_ids)

    positions = {aid: pos for pos, aid in enumerate(reordered, start=1)}
    await db.execute(
        update(ApiAsset)
        .where(ApiAsset.id.in_(reordered))
        .values(**{ApiAsset.sort_key.key: case(positions, value=ApiAsset.id, else_=ApiAsset.sort_key)})
        .execution_options(synchronize_session=False)
    )

    await db.commit()
    return ApiAssetMergeResponse(items=items, merged=len(to_merge))


@router.post("/assets/{asset_id}/move", response_model=ApiAssetResponse)
async def move_asset(
    *,
    db: AsyncSession = Depends(get_async_session),
    asset_id: uuid.UUID,
    move_in: ApiAssetMoveRequest,
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    自定义排序:把资产移动到某锚点之前(before_id)或之后(after_id),同空间内重排 sort_key。

    采用「锚点 + 重排」而非分数索引中间值:按当前该空间内的顺序(和 list_assets 的
    order_by 一致)取出 id 列表,把目标资产抽出来插到锚点旁,再整体重写 sort_key=1..N。
    只重排资产所在空间,跨空间的 sort_key 互不影响;锚点也必须属于同一空间。这样在任意
    筛选视图里前端只需传「相邻可见资产」的锚点,上移/下移永远按用户看到的列表生效;
    一次 move 顺带把该空间内 NULL 的 sort_key 全部归一为具体值。
    """
    if (move_in.before_id is None) == (move_in.after_id is None):
        raise HTTPException(status_code=400, detail="必须且只能提供 before_id 或 after_id 之一")
    if move_in.before_id == asset_id or move_in.after_id == asset_id:
        raise HTTPException(status_code=400, detail="不能以自身为排序锚点")

    asset = await db.get(ApiAsset, asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")
    _require_space_write(user, asset.space, asset.owner_id)

    q = select(ApiAsset.id).where(ApiAsset.space == asset.space)
    if asset.space == "dev":
        q = q.where(ApiAsset.owner_id == asset.owner_id)
    rows = (await db.execute(
        q.order_by(ApiAsset.sort_key.asc().nulls_last(), ApiAsset.created_at.asc())
    )).scalars().all()
    ids: list[uuid.UUID] = list(rows)

    if asset_id not in ids:
        raise HTTPException(status_code=404, detail="Asset not found in current space")
    ids.remove(asset_id)
    if move_in.before_id is not None:
        anchor = move_in.before_id
        if anchor not in ids:
            raise HTTPException(status_code=400, detail="排序锚点不存在")
        insert_at = ids.index(anchor)
    else:
        anchor = move_in.after_id
        if anchor is None or anchor not in ids:
            raise HTTPException(status_code=400, detail="排序锚点不存在")
        insert_at = ids.index(anchor) + 1
    ids.insert(insert_at, asset_id)

    positions = {aid: pos for pos, aid in enumerate(ids, start=1)}
    await db.execute(
        update(ApiAsset)
        .where(ApiAsset.id.in_(ids))
        .values(sort_key=case(positions, value=ApiAsset.id, else_=ApiAsset.sort_key))
        .execution_options(synchronize_session=False)
    )

    # 开发空间且资产在文件夹下时，若锚点也在同一文件夹，同步维护 folder_sort_key
    if asset.space == "dev" and asset.folder_id is not None:
        anchor_asset = await db.get(ApiAsset, anchor)
        if anchor_asset and anchor_asset.folder_id == asset.folder_id:
            f_rows = (await db.execute(
                select(ApiAsset.id).where(
                    ApiAsset.space == "dev",
                    ApiAsset.folder_id == asset.folder_id,
                ).order_by(ApiAsset.folder_sort_key.asc().nulls_last(), ApiAsset.created_at.asc())
            )).scalars().all()
            f_ids = list(f_rows)
            if asset_id in f_ids and anchor in f_ids:
                f_ids.remove(asset_id)
                ins = f_ids.index(anchor) if move_in.before_id is not None else f_ids.index(anchor) + 1
                f_ids.insert(ins, asset_id)
                f_pos = {aid: pos for pos, aid in enumerate(f_ids, start=1)}
                await db.execute(
                    update(ApiAsset)
                    .where(ApiAsset.id.in_(f_ids))
                    .values(folder_sort_key=case(f_pos, value=ApiAsset.id, else_=ApiAsset.folder_sort_key))
                    .execution_options(synchronize_session=False)
                )

    await db.commit()
    await db.refresh(asset)
    return asset


@router.post("/assets/{asset_id}/move-in-folder", response_model=ApiAssetResponse)
async def move_asset_in_folder(
    *,
    db: AsyncSession = Depends(get_async_session),
    asset_id: uuid.UUID,
    move_in: ApiAssetMoveRequest,
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    文件夹内拖动排序:把开发空间资产移动到同一文件夹下某锚点之前(before_id)或之后(after_id),
    重排 folder_sort_key。支持跨文件夹排序(自动移入目标文件夹并重排)。
    """
    if (move_in.before_id is None) == (move_in.after_id is None):
        raise HTTPException(status_code=400, detail="必须且只能提供 before_id 或 after_id 之一")
    if move_in.before_id == asset_id or move_in.after_id == asset_id:
        raise HTTPException(status_code=400, detail="不能以自身为排序锚点")

    asset = await db.get(ApiAsset, asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")
    if asset.space != "dev":
        raise HTTPException(status_code=400, detail="只有开发空间资产支持文件夹内排序")
    _require_space_write(user, asset.space, asset.owner_id)

    anchor_id = move_in.before_id if move_in.before_id is not None else move_in.after_id
    anchor_asset = await db.get(ApiAsset, anchor_id)
    if not anchor_asset or anchor_asset.space != "dev":
        raise HTTPException(status_code=400, detail="排序锚点不存在")

    target_folder_id = anchor_asset.folder_id
    if target_folder_id is None:
        raise HTTPException(status_code=400, detail="锚点资产未挂在文件夹下,不支持文件夹内排序")

    if asset.folder_id != target_folder_id:
        asset.folder_id = target_folder_id
        await db.flush()

    rows = (await db.execute(
        select(ApiAsset.id).where(
            ApiAsset.space == "dev",
            ApiAsset.folder_id == target_folder_id,
        ).order_by(ApiAsset.folder_sort_key.asc().nulls_last(), ApiAsset.created_at.asc())
    )).scalars().all()
    ids: list[uuid.UUID] = list(rows)

    if asset_id not in ids:
        ids.append(asset_id)
    ids.remove(asset_id)
    if move_in.before_id is not None:
        anchor = move_in.before_id
        if anchor not in ids:
            raise HTTPException(status_code=400, detail="排序锚点不存在")
        insert_at = ids.index(anchor)
    else:
        anchor = move_in.after_id
        if anchor is None or anchor not in ids:
            raise HTTPException(status_code=400, detail="排序锚点不存在")
        insert_at = ids.index(anchor) + 1
    ids.insert(insert_at, asset_id)

    positions = {aid: pos for pos, aid in enumerate(ids, start=1)}
    await db.execute(
        update(ApiAsset)
        .where(ApiAsset.id.in_(ids))
        .values(folder_sort_key=case(positions, value=ApiAsset.id, else_=ApiAsset.folder_sort_key))
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    await db.refresh(asset)
    return asset


@router.post("/assets/{asset_id}/debug-result", response_model=ApiAssetResponse)
async def update_asset_debug_result(
    *,
    db: AsyncSession = Depends(get_async_session),
    asset_id: uuid.UUID,
    data: ApiAssetDebugResultUpdate,
    user: User = Depends(get_current_active_user),
) -> Any:
    """回写接口资产的最近一次调试结果(供列表「调试状态」列持久化显示)"""
    asset = await db.get(ApiAsset, asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")
    asset.debug_status = data.status
    asset.debug_error = data.error
    asset.last_debug_at = datetime.now(timezone.utc)
    # 有完整结果快照(单次调试)时,追加一条历史记录;批量调试只传 status/error,不写历史
    if data.result is not None:
        db.add(ApiAssetDebugResult(
            asset_id=asset.id, status=data.status, error=data.error, result=data.result,
        ))
        await db.flush()
        # 只保留最近 20 条调试结果,删除更早的
        keep_ids = (
            select(ApiAssetDebugResult.id)
            .where(ApiAssetDebugResult.asset_id == asset.id)
            .order_by(ApiAssetDebugResult.created_at.desc())
            .limit(20)
        )
        await db.execute(
            delete(ApiAssetDebugResult).where(
                ApiAssetDebugResult.asset_id == asset.id,
                ApiAssetDebugResult.id.not_in(keep_ids),
            )
        )
    db.add(asset)
    await db.commit()
    await db.refresh(asset)
    return asset


@router.get("/assets/{asset_id}/debug-results", response_model=list[ApiAssetDebugResultListItem])
async def list_asset_debug_results(
    asset_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """调试结果历史列表(时间倒序,只回摘要;完整快照走单条详情接口)"""
    asset = await db.get(ApiAsset, asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")
    stmt = (
        select(ApiAssetDebugResult)
        .where(ApiAssetDebugResult.asset_id == asset_id)
        .order_by(ApiAssetDebugResult.created_at.desc())
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())


@router.get("/assets/{asset_id}/debug-results/{result_id}", response_model=ApiAssetDebugResultDetail)
async def get_asset_debug_result(
    asset_id: uuid.UUID,
    result_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """单条调试结果详情(含完整 result 快照)"""
    item = await db.get(ApiAssetDebugResult, result_id)
    if not item or item.asset_id != asset_id:
        raise HTTPException(status_code=404, detail="Debug result not found")
    return item


@router.delete("/assets/{asset_id}")
async def delete_asset(
    *,
    db: AsyncSession = Depends(get_async_session),
    asset_id: uuid.UUID,
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    删除接口资产
    """
    asset = await db.get(ApiAsset, asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")
    _require_space_write(user, asset.space, asset.owner_id)

    await db.delete(asset)
    await db.commit()
    return {"message": "Asset deleted successfully"}


@router.post("/assets/batch-delete")
async def batch_delete_assets(
    request: ApiAssetBatchDeleteRequest,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    批量删除接口资产(硬删除,与单条删除行为一致)。

    引用这些资产的测试步骤 asset_id 外键为 ondelete=SET NULL,
    删除后步骤本身保留(step_config 已含完整配置,仍可执行),仅解除关联。
    """
    ids = list(dict.fromkeys(request.asset_ids))  # 去重,避免同一 id 重复删除影响 rowcount
    assets = (await db.execute(select(ApiAsset).where(ApiAsset.id.in_(ids)))).scalars().all()
    for a in assets:
        _require_space_write(user, a.space, a.owner_id)
    result = await db.execute(delete(ApiAsset).where(ApiAsset.id.in_(ids)))
    await db.commit()
    return {"deleted_count": result.rowcount}


_SINGLE_LINE_IMPORT_RE = re.compile(r"^(?:import\s+.+|from\s+[A-Za-z0-9_.]+\s+import\s+.+)$")
_FUTURE_IMPORT_RE = re.compile(r"^from\s+__future__\s+import\s+.+$")


def _split_top_level_imports(code: str) -> tuple[list[str], list[str], str]:
    """提取脚本顶层单行 import，返回 (future_imports, normal_imports, body)。"""
    future_imports: list[str] = []
    normal_imports: list[str] = []
    body_lines: list[str] = []
    in_triple_quote: str | None = None

    for raw_line in (code or "").replace("\r\n", "\n").split("\n"):
        trimmed = raw_line.strip()
        if in_triple_quote:
            body_lines.append(raw_line)
            if raw_line.count(in_triple_quote) % 2 == 1:
                in_triple_quote = None
            continue
        for q in ('"""', "'''"):
            if raw_line.count(q) % 2 == 1:
                in_triple_quote = q
                break
        if in_triple_quote:
            body_lines.append(raw_line)
            continue

        is_top_level = len(raw_line) > 0 and raw_line[0] not in (" ", "\t")
        if (
            is_top_level
            and _SINGLE_LINE_IMPORT_RE.match(trimmed)
            and "(" not in trimmed
            and not trimmed.endswith("\\")
        ):
            if _FUTURE_IMPORT_RE.match(trimmed):
                future_imports.append(trimmed)
            else:
                normal_imports.append(trimmed)
        else:
            body_lines.append(raw_line)

    body = "\n".join(body_lines).strip("\n")
    return future_imports, normal_imports, body


def _merge_python_scripts_with_imports(existing: str, appended: str) -> str:
    """与前端 mergePresetScripts 保持一致：将原有与新增脚本的顶层 import 提顶去重后拼接正文。

    注意：本函数与 frontend/src/utils/presetScriptMerge.ts 的 mergePresetScripts 是同一套规则
    （三引号跟踪 / 顶层判定 / `(` 与 `\\` 折行排除 / from __future__ 置顶去重），两处必须同步修改。
    """
    future_seen: dict[str, None] = {}
    normal_seen: dict[str, None] = {}
    blocks: list[str] = []

    for part in (existing, appended):
        fut, norm, body = _split_top_level_imports(part)
        for line in fut:
            future_seen.setdefault(line, None)
        for line in norm:
            normal_seen.setdefault(line, None)
        if body:
            blocks.append(body)

    header_parts: list[str] = []
    if future_seen:
        header_parts.append("\n".join(future_seen.keys()))
    if normal_seen:
        header_parts.append("\n".join(normal_seen.keys()))
    return "\n\n".join([*header_parts, *blocks])


@router.post("/assets/batch-inject-script")
async def batch_inject_script(
    request: ApiAssetBatchInjectScriptRequest,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """批量给接口资产注入前置/后置脚本(Python),覆盖或追加。"""
    ids = list(dict.fromkeys(request.asset_ids))
    assets = (await db.execute(select(ApiAsset).where(ApiAsset.id.in_(ids)))).scalars().all()
    for a in assets:
        _require_space_write(user, a.space, a.owner_id)
    key = "pre_script" if request.script_type == "pre" else "post_script"
    for a in assets:
        cfg = copy.deepcopy(a.config or {})
        existing = (cfg.get(key) or "").rstrip()
        if request.mode == "append" and existing:
            cfg[key] = _merge_python_scripts_with_imports(existing, request.script)
        else:
            cfg[key] = request.script
        a.config = cfg
        a.updated_by_id = user.id
        db.add(a)
    await db.commit()
    return {"updated_count": len(assets)}


async def _get_all_sub_module_ids(db: AsyncSession, root_module_id: uuid.UUID) -> list[uuid.UUID]:
    """获取指定模块及其所有下级子孙模块的 ID 列表"""
    module_ids = [root_module_id]
    current_parents = [root_module_id]
    
    while current_parents:
        stmt = select(ApiModule.id).where(ApiModule.parent_id.in_(current_parents), ApiModule.deleted_at.is_(None))
        result = await db.execute(stmt)
        children = result.scalars().all()
        if not children:
            break
        module_ids.extend(children)
        current_parents = children
        
    return module_ids


async def _get_all_sub_service_ids(db: AsyncSession, root_service_id: uuid.UUID) -> list[uuid.UUID]:
    """获取指定服务及其所有下级子孙服务的 ID 列表"""
    service_ids = [root_service_id]
    current_parents = [root_service_id]

    while current_parents:
        stmt = select(ApiService.id).where(ApiService.parent_id.in_(current_parents), ApiService.deleted_at.is_(None))
        result = await db.execute(stmt)
        children = result.scalars().all()
        if not children:
            break
        service_ids.extend(children)
        current_parents = children

    return service_ids


async def _get_ordered_sub_folder_ids(db: AsyncSession, root_folder_id: uuid.UUID) -> list[uuid.UUID]:
    """前序遍历指定文件夹子树(兄弟按 sort_order+created_at 排序),返回有序 folder id 列表。

    用于「我的文件夹」父文件夹视图:各文件夹内的 folder_sort_key 彼此独立(各自从 1 起),
    把多级文件夹的接口合并后直接按 folder_sort_key 排会交错;需先按文件夹树前序分组,
    组内再按 folder_sort_key 排,才能实现「父接口在前、各子文件夹接口依次铺开」。
    """
    rows: list = []
    current_parents = [root_folder_id]
    while current_parents:
        stmt = select(
            ApiPersonalFolder.id,
            ApiPersonalFolder.parent_id,
            ApiPersonalFolder.sort_order,
            ApiPersonalFolder.created_at,
        ).where(ApiPersonalFolder.parent_id.in_(current_parents))
        result = await db.execute(stmt)
        children = result.all()
        if not children:
            break
        rows.extend(children)
        current_parents = [c.id for c in children]

    children_map: dict[uuid.UUID, list] = {}
    for c in rows:
        children_map.setdefault(c.parent_id, []).append(c)

    ordered: list[uuid.UUID] = []

    def visit(fid: uuid.UUID) -> None:
        ordered.append(fid)
        for c in sorted(children_map.get(fid, []), key=lambda x: (x.sort_order or 0, x.created_at)):
            visit(c.id)

    visit(root_folder_id)
    return ordered


async def _attach_revision_counts(db: AsyncSession, assets: list[ApiAsset]) -> list[ApiAsset]:
    """批量统计单接口演进修订记录数及综合废弃状态，供前端按需展示演进历史与废弃提醒。"""
    if not assets:
        return assets
    asset_ids = [a.id for a in assets]
    rows = (
        await db.execute(
            select(ApiAssetRevision.asset_id, func.count(ApiAssetRevision.id))
            .where(ApiAssetRevision.asset_id.in_(asset_ids))
            .group_by(ApiAssetRevision.asset_id)
        )
    ).all()
    count_map = {aid: int(cnt) for aid, cnt in rows}

    dep_rows = (
        await db.execute(
            select(ApiAssetSyncBinding.asset_id, ApiAssetSyncBinding.is_deprecated).where(
                ApiAssetSyncBinding.asset_id.in_(asset_ids),
                ApiAssetSyncBinding.is_deprecated == True,  # noqa: E712
            )
        )
    ).all()
    dep_ids = {aid for aid, _ in dep_rows}

    for a in assets:
        setattr(a, "revision_count", count_map.get(a.id, 0))
        setattr(a, "is_deprecated", (a.id in dep_ids) or ("deprecated" in (a.tags or [])))
    return assets


@router.get("/assets", response_model=list[ApiAssetResponse])
async def list_assets(
    project_id: str | None = Query(None, description="所属项目 ID, 支持 'all'/'none' 或 UUID"),
    module_id: str | None = Query(None, description="所属模块 ID, 支持 'none' 或 UUID"),
    service_id: str | None = Query(None, description="所属服务 ID, 支持 'none' 或 UUID"),
    keyword: str | None = Query(None, description="搜索关键词"),
    url_keyword: str | None = Query(None, description="按请求 URL 模糊搜索(config.url)"),
    tags: str | None = Query(None, description="按标签过滤,多个标签逗号分隔,取交集(资产需包含全部标签)"),
    case_type: str | None = Query(None, description="按用例类型过滤,支持 positive/negative/boundary/exception"),
    version: str | None = Query(None, description="按版本号模糊搜索"),
    requirement_id: str | None = Query(None, description="按关联需求 ID 过滤"),
    requirement_scope: str | None = Query(None, description="all / changes (仅 add/modify)"),
    space: str = Query("baseline", description="空间: baseline/dev/test"),
    folder_id: uuid.UUID | None = Query(None, description="按个人文件夹过滤(仅开发空间)"),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    获取接口资产列表
    """
    query = select(ApiAsset).where(ApiAsset.space == space)
    folder_rank: dict[uuid.UUID, int] = {}
    if folder_id:
        ordered_folder_ids = await _get_ordered_sub_folder_ids(db, folder_id)
        folder_rank = {fid: rank for rank, fid in enumerate(ordered_folder_ids)}
        query = query.where(ApiAsset.folder_id.in_(ordered_folder_ids))
    elif space == "dev":
        all_dev_folders = (await db.execute(
            select(
                ApiPersonalFolder.id,
                ApiPersonalFolder.parent_id,
                ApiPersonalFolder.sort_order,
                ApiPersonalFolder.created_at,
            )
        )).all()
        children_map: dict[uuid.UUID | None, list] = {}
        for c in all_dev_folders:
            children_map.setdefault(c.parent_id, []).append(c)
        ordered_folder_ids = []
        def visit_dev(fid: uuid.UUID | None) -> None:
            for c in sorted(children_map.get(fid, []), key=lambda x: (x.sort_order or 0, x.created_at)):
                ordered_folder_ids.append(c.id)
                visit_dev(c.id)
        visit_dev(None)
        folder_rank = {fid: rank for rank, fid in enumerate(ordered_folder_ids)}
    
    if project_id == "all" or project_id is None:
        # 不限制 project_id
        pass
    elif project_id == "none":
        # 仅展示全局/无项目资产 (project_id IS NULL 且 project_ids 为空)
        from sqlalchemy import text
        query = query.where(
            ApiAsset.project_id.is_(None),
            text("jsonb_array_length(COALESCE(api_assets.project_ids, '[]'::jsonb)) = 0"),
        )
    else:
        # 尝试解析为 UUID 并按具体项目过滤（支持主 project_id 与多项目 project_ids）
        try:
            project_uuid = uuid.UUID(project_id)
            query = query.where(
                or_(
                    ApiAsset.project_id == project_uuid,
                    ApiAsset.project_ids.contains([str(project_uuid)]),
                )
            )
        except ValueError:
            pass
        
    if module_id == 'none':
        # 过滤未归类资产 (module_id IS NULL)
        query = query.where(ApiAsset.module_id.is_(None))
    elif module_id:
        try:
            mod_uuid = uuid.UUID(module_id)
            all_mod_ids = await _get_all_sub_module_ids(db, mod_uuid)
            query = query.where(ApiAsset.module_id.in_(all_mod_ids))
        except ValueError:
            pass

    if service_id == 'none':
        query = query.where(ApiAsset.service_id.is_(None))
    elif service_id:
        try:
            sid = uuid.UUID(service_id)
            all_sids = await _get_all_sub_service_ids(db, sid)
            query = query.where(ApiAsset.service_id.in_(all_sids))
        except ValueError:
            pass

    if keyword:
        kw = f"%{keyword}%"
        query = query.where(or_(
            ApiAsset.name.ilike(kw),
            cast(ApiAsset.id, String).ilike(kw),
            ApiAsset.case_name.ilike(kw),
            ApiAsset.config["url"].astext.ilike(kw),
        ))

    if url_keyword:
        # 按请求 URL 模糊搜索：URL 存在 config JSONB 的 url 字段(HTTP 资产)。
        # 用 config ->> 'url' 的 ILIKE 字面匹配，斜杠等字符是普通字符、非通配符；
        # 无 url 字段的资产(如 MQTT)取到 NULL，自然被排除。
        query = query.where(ApiAsset.config["url"].astext.ilike(f"%{url_keyword}%"))

    if requirement_id:
        from sqlalchemy import text
        if requirement_scope == "changes":
            query = query.where(
                text(
                    "EXISTS (SELECT 1 FROM jsonb_array_elements(COALESCE(api_assets.requirement_refs, '[]'::jsonb)) AS req_elem "
                    "WHERE req_elem->>'id' = :req_id AND req_elem->>'change_type' IN ('add', 'modify'))"
                ).bindparams(req_id=requirement_id)
            )
        else:
            query = query.where(
                text(
                    "EXISTS (SELECT 1 FROM jsonb_array_elements(COALESCE(api_assets.requirement_refs, '[]'::jsonb)) AS req_elem "
                    "WHERE req_elem->>'id' = :req_id)"
                ).bindparams(req_id=requirement_id)
            )

    if tags:
        tag_list = [t.strip() for t in tags.split(",") if t.strip()]
        if tag_list:
            if "__none__" in tag_list or "none" in tag_list:
                real_tags = [t for t in tag_list if t not in ("__none__", "none")]
                no_tags_cond = or_(
                    ApiAsset.tags.is_(None),
                    func.jsonb_array_length(ApiAsset.tags) == 0
                )
                if real_tags:
                    query = query.where(
                        or_(
                            no_tags_cond,
                            ApiAsset.tags.op("@>")(real_tags)
                        )
                    )
                else:
                    query = query.where(no_tags_cond)
            else:
                query = query.where(ApiAsset.tags.op("@>")(tag_list))

    if case_type:
        query = query.where(ApiAsset.case_type == case_type)

    if version:
        query = query.where(ApiAsset.version.ilike(f"%{version}%"))

    # 排序:文件夹视图(folder_id 过滤)与空间全局视图分开处理。
    # - 文件夹视图含多级子文件夹:各文件夹 folder_sort_key 彼此独立(各自 1..N),直接跨文件夹
    #   按 folder_sort_key 排会交错;先按「文件夹树前序」分组,组内再按 folder_sort_key 排,
    #   实现父接口在前、各子文件夹接口依次铺开。
    # - 其余视图按空间内全局 sort_key 排。两套键空值均排最后,created_at 作次级稳定排序。
    if folder_id or space == "dev":
        query = query.order_by(ApiAsset.created_at.asc())
        result = await db.execute(query)
        assets = result.scalars().all()
        assets = sorted(
            assets,
            key=lambda a: (
                folder_rank.get(a.folder_id, len(folder_rank)),
                a.folder_sort_key is None,
                a.folder_sort_key if a.folder_sort_key is not None else 0,
                a.created_at,
            ),
        )
    else:
        query = query.order_by(ApiAsset.sort_key.asc().nulls_last(), ApiAsset.created_at.asc())
        result = await db.execute(query)
        assets = result.scalars().all()
    return await _attach_revision_counts(db, list(assets))


@router.get("/assets/{asset_id}", response_model=ApiAssetResponse)
async def get_asset(
    asset_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    获取接口资产详情
    """
    asset = await db.get(ApiAsset, asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")
    await _attach_revision_counts(db, [asset])
    return asset


@router.get("/assets/{asset_id}/usage")
async def get_asset_usage(
    asset_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    获取接口资产的使用情况（被哪些场景引用）
    """
    from app.models.test_step import TestStep
    from app.models.test_scenario import TestScenario
    
    query = (
        select(TestStep, TestScenario.name.label("scenario_name"))
        .join(TestScenario, TestStep.scenario_id == TestScenario.id)
        .where(TestStep.asset_id == asset_id)
    )
    
    result = await db.execute(query)
    usages = []
    for step, scenario_name in result.all():
        usages.append({
            "step_id": step.id,
            "step_name": step.name,
            "scenario_id": step.scenario_id,
            "scenario_name": scenario_name
        })
    return usages


@router.post("/assets/{asset_id}/sync")
async def sync_asset_to_steps(
    asset_id: uuid.UUID,
    request: ApiAssetSyncRequest,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    将资产的最新配置同步到指定的测试步骤中
    """
    from app.models.test_step import TestStep
    
    asset = await db.get(ApiAsset, asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")

    # 批量更新步骤
    query = select(TestStep).where(TestStep.id.in_(request.step_ids), TestStep.asset_id == asset_id)
    result = await db.execute(query)
    steps = result.scalars().all()
    if not steps:
        return {"updated_count": 0}

    # 同步是修改目标步骤,校验对目标场景所在空间的写权限
    from app.models.test_scenario import TestScenario
    scenario_ids = {s.scenario_id for s in steps}
    scenarios = (await db.execute(select(TestScenario).where(TestScenario.id.in_(scenario_ids)))).scalars().all()
    for sc in scenarios:
        if sc.category != "ui":
            _require_space_write(user, sc.space, sc.owner_id)

    new_config = asset.config or {}
    opts = request.options
    
    updated_count = 0
    for step in steps:
        # 获取原有配置，准备按需更新
        # 注意：TestStep.step_config 是 JSONB
        current_step_cfg = dict(step.step_config) if step.step_config else {"type": "http"}
        
        # 1. 同步方法和 URL
        if opts.sync_method_url:
            current_step_cfg["method"] = new_config.get("method", "GET")
            current_step_cfg["url"] = new_config.get("url", "")
            
        # 2. 同步请求头
        if opts.sync_headers:
            current_step_cfg["headers"] = new_config.get("headers", {})
            
        # 3. 同步查询参数
        if opts.sync_params:
            current_step_cfg["params"] = new_config.get("params", {})
            
        # 4. 同步请求体
        if opts.sync_body:
            current_step_cfg["body"] = new_config.get("body")
            current_step_cfg["body_type"] = new_config.get("body_type", "none")
            
        # 写回配置
        step.step_config = current_step_cfg
        
        # 5. 同步脚本
        if opts.sync_scripts:
            if "pre_script" in new_config:
                step.pre_script = new_config["pre_script"]
            if "post_script" in new_config:
                step.post_script = new_config["post_script"]
                
        # 6. 同步断言
        if opts.sync_assertions:
            if "assertions" in new_config:
                step.assertions = new_config["assertions"]
                
        # 7. 同步提取器
        if opts.sync_extractors:
            if "extractors" in new_config:
                exts = []
                for e in (new_config.get("extractors") or []):
                    if isinstance(e, dict):
                        expr = e.get("expression") or e.get("path") or ""
                        exts.append({
                            "name": e.get("name", ""),
                            "path": expr,
                            "expression": expr,
                            "source": e.get("source", "body"),
                            "type": e.get("type") or e.get("extractor_type") or "jsonpath",
                            "extractor_type": e.get("type") or e.get("extractor_type") or "jsonpath",
                            "enabled": e.get("enabled", True),
                        })
                step.extractors = exts
                
        db.add(step)
        updated_count += 1
        
    await db.commit()
    return {"message": f"Successfully synced {updated_count} steps", "updated_count": updated_count}
