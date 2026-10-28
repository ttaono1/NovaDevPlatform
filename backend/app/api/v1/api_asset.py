"""
API 资产路由

提供接口资产(ApiAsset)及模块(ApiModule)的 CRUD 操作
"""

import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from sqlalchemy import select, func, or_, delete, case, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.models.api_asset import ApiAsset, ApiAssetDebugResult, ApiModule, ApiService
from app.models.user import User
from app.schemas.api_asset import (
    ApiAssetBatchDeleteRequest,
    ApiAssetCreate,
    ApiAssetDebugResultUpdate,
    ApiAssetDebugResultListItem,
    ApiAssetDebugResultDetail,
    ApiAssetExportRequest,
    ApiAssetImportItem,
    ApiAssetMoveRequest,
    ApiAssetResponse,
    ApiAssetUpdate,
    ApiModuleCreate,
    ApiModuleResponse,
    ApiModuleTreeResponse,
    ApiModuleUpdate,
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


@router.get("/assets/counts")
async def get_asset_counts(
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    按项目/按模块分别统计接口资产数量,给侧边栏每一行展示用。用数据库 GROUP BY 直接算,
    不是把全部资产拉到前端再数(资产多了会很慢)。project_id/module_id 为空的分别
    统一归到 "none" 这个 key 下,和 list_assets 里 project_id='none'/module_id='none'
    的筛选语义对上。
    """
    from sqlalchemy import func

    total = (await db.execute(select(func.count()).select_from(ApiAsset))).scalar_one()

    project_rows = (await db.execute(
        select(ApiAsset.project_id, func.count()).group_by(ApiAsset.project_id)
    )).all()
    by_project = {(str(pid) if pid else "none"): c for pid, c in project_rows}

    module_rows = (await db.execute(
        select(ApiAsset.module_id, func.count()).group_by(ApiAsset.module_id)
    )).all()
    by_module = {(str(mid) if mid else "none"): c for mid, c in module_rows}

    service_rows = (await db.execute(
        select(ApiAsset.service_id, func.count()).group_by(ApiAsset.service_id)
    )).all()
    by_service = {(str(sid) if sid else "none"): c for sid, c in service_rows}

    return {"total": total, "by_project": by_project, "by_module": by_module, "by_service": by_service}


@router.get("/assets/tags")
async def get_asset_tags(
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    聚合当前所有接口资产已使用过的标签(去重+使用次数),用于前端下拉预设候选。
    不是独立的标签库表,纯粹从 ApiAsset.tags 里统计出来,按使用频率降序,
    常用标签排前面,减少用户重复造近义词标签。必须注册在 /assets/{asset_id}
    之前,否则 "tags" 会被当成 asset_id 去解析 UUID 报错。
    """
    from sqlalchemy import text

    rows = (await db.execute(text(
        "SELECT tag, COUNT(*) AS cnt FROM api_assets, "
        "jsonb_array_elements_text(tags) AS tag "
        "WHERE tags IS NOT NULL GROUP BY tag ORDER BY cnt DESC"
    ))).all()
    return [{"name": r.tag, "count": r.cnt} for r in rows]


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
            created_by_id=user.id,
            sort_key=next_sort_key,
        ))
        imported += 1

    await db.commit()
    return {"imported": imported, "skipped": len(errors), "errors": errors}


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
    if asset_in.module_id:
        module = await db.get(ApiModule, asset_in.module_id)
        if not module:
            raise HTTPException(status_code=404, detail="Module not found")

    if asset_in.service_id:
        service = await db.get(ApiService, asset_in.service_id)
        if not service:
            raise HTTPException(status_code=404, detail="Service not found")

    asset = ApiAsset(**asset_in.model_dump(), created_by_id=user.id)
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
        
    update_data = asset_in.model_dump(exclude_unset=True)
    
    if "module_id" in update_data and update_data["module_id"] is not None:
        module = await db.get(ApiModule, update_data["module_id"])
        if not module:
            raise HTTPException(status_code=404, detail="Module not found")

    if "service_id" in update_data and update_data["service_id"] is not None:
        service = await db.get(ApiService, update_data["service_id"])
        if not service:
            raise HTTPException(status_code=404, detail="Service not found")

    for field, value in update_data.items():
        setattr(asset, field, value)
    asset.updated_by_id = user.id

    db.add(asset)
    await db.commit()
    await db.refresh(asset)
    return asset


@router.post("/assets/{asset_id}/copy", response_model=ApiAssetResponse, status_code=201)
async def copy_asset(
    *,
    db: AsyncSession = Depends(get_async_session),
    asset_id: uuid.UUID,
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

    exclude = {
        "id", "created_at", "updated_at", "created_by_id", "updated_by_id",
        "is_deleted", "deleted_at",
        "debug_status", "last_debug_at", "debug_error",
    }
    fields = {c.name for c in ApiAsset.__table__.columns if c.name not in exclude}
    new_asset = ApiAsset(**{f: getattr(asset, f) for f in fields}, created_by_id=user.id, updated_by_id=user.id)
    new_asset.name = f"{asset.name} (副本)"
    # 副本排到源下面:sort_key 取"源"和"下一个"的中间值(分数索引,只写副本这一行,不动其它行)。
    # 源本身没排过序(sort_key 为空,即新建/导入的资产)时,副本也保持空、排最后。
    if asset.sort_key is None:
        new_asset.sort_key = None
    else:
        nxt = (await db.execute(
            select(ApiAsset.sort_key)
            .where(ApiAsset.sort_key > asset.sort_key)
            .order_by(ApiAsset.sort_key.asc())
            .limit(1)
        )).scalar_one_or_none()
        if nxt is None:
            new_asset.sort_key = asset.sort_key + Decimal("1")
        else:
            new_asset.sort_key = (asset.sort_key + nxt) / Decimal("2")
    db.add(new_asset)
    await db.commit()
    await db.refresh(new_asset)
    return new_asset


@router.post("/assets/{asset_id}/move", response_model=ApiAssetResponse)
async def move_asset(
    *,
    db: AsyncSession = Depends(get_async_session),
    asset_id: uuid.UUID,
    move_in: ApiAssetMoveRequest,
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    自定义排序:把资产移动到某锚点之前(before_id)或之后(after_id),全局重排 sort_key。

    采用「锚点 + 全局重排」而非分数索引中间值:按当前全局顺序(和 list_assets 的
    order_by 一致)取出 id 列表,把目标资产抽出来插到锚点旁,再整体重写 sort_key=1..N。
    这样在任意筛选视图里前端只需传「相邻可见资产」的锚点,上移/下移永远按用户看到的
    列表生效;一次 move 顺带把 NULL 的 sort_key 全部归一为具体值。
    """
    if (move_in.before_id is None) == (move_in.after_id is None):
        raise HTTPException(status_code=400, detail="必须且只能提供 before_id 或 after_id 之一")
    if move_in.before_id == asset_id or move_in.after_id == asset_id:
        raise HTTPException(status_code=400, detail="不能以自身为排序锚点")

    rows = (await db.execute(
        select(ApiAsset.id)
        .order_by(ApiAsset.sort_key.asc().nulls_last(), ApiAsset.created_at.asc())
    )).scalars().all()
    ids: list[uuid.UUID] = list(rows)
    if asset_id not in ids:
        raise HTTPException(status_code=404, detail="Asset not found")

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
    )
    await db.commit()
    asset = await db.get(ApiAsset, asset_id)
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
    result = await db.execute(delete(ApiAsset).where(ApiAsset.id.in_(ids)))
    await db.commit()
    return {"deleted_count": result.rowcount}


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
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
) -> Any:
    """
    获取接口资产列表
    """
    query = select(ApiAsset)
    
    if project_id == "all" or project_id is None:
        # 不限制 project_id
        pass
    elif project_id == "none":
        # 仅展示全局/无项目资产 (project_id IS NULL)
        query = query.where(ApiAsset.project_id.is_(None))
    else:
        # 尝试解析为 UUID 并按具体项目过滤
        try:
            project_uuid = uuid.UUID(project_id)
            query = query.where(ApiAsset.project_id == project_uuid)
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
        query = query.where(ApiAsset.name.ilike(f"%{keyword}%"))

    if url_keyword:
        # 按请求 URL 模糊搜索：URL 存在 config JSONB 的 url 字段(HTTP 资产)。
        # 用 config ->> 'url' 的 ILIKE 字面匹配，斜杠等字符是普通字符、非通配符；
        # 无 url 字段的资产(如 MQTT)取到 NULL，自然被排除。
        query = query.where(ApiAsset.config["url"].astext.ilike(f"%{url_keyword}%"))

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

    # 排序:sort_key(分数索引)优先、空值排最后,created_at 作次级稳定排序。
    # sort_key 默认空(新建/导入的资产排最后,保持原来的"新资产在末尾"行为);
    # 复制资产时给副本赋一个插在源后面的中间值(见 copy_asset)。
    # created_at asc 继续作为 sort_key 相同(或都为空)时的稳定次序。
    query = query.order_by(ApiAsset.sort_key.asc().nulls_last(), ApiAsset.created_at.asc())
    
    result = await db.execute(query)
    assets = result.scalars().all()
    return list(assets)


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
    
    # 获取最新资产配置
    new_config = asset.config
    step_ids = request.step_ids
    opts = request.options
    
    # 批量更新步骤
    query = select(TestStep).where(TestStep.id.in_(step_ids), TestStep.asset_id == asset_id)
    result = await db.execute(query)
    steps = result.scalars().all()
    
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
