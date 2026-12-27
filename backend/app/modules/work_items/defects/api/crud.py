"""缺陷核心 CRUD、批量更新与附件存储管理薄路由层"""

from __future__ import annotations

import os
import re
import uuid
from datetime import datetime
from typing import Any, List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import check_permission, get_current_user
from app.core.database import get_async_session
from app.models.user import User
from app.modules.work_items.defects.schemas import (
    DefectBatchUpdate,
    DefectBatchUpdateResult,
    DefectCreate,
    DefectListRead,
    DefectRead,
    DefectUpdate,
)
from app.modules.work_items.defects.service import (
    batch_update_defects_service,
    create_defect_service,
    delete_defect_service,
    enrich_defect_attachments,
    get_defect_by_id_or_num,
    list_defects_service,
    update_defect_service,
)
from app.modules.work_items.defects.workflow import WorkflowValidationError

ATTACHMENT_DIR = "media/defect-attachments"
MAX_UPLOAD_SIZE = 500 * 1024 * 1024  # 500 MB

static_router = APIRouter()
item_router = APIRouter()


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
    sprint_id: Optional[uuid.UUID] = Query(None, description="按迭代筛选"),
    milestone_id: Optional[uuid.UUID] = Query(None, description="按里程碑筛选"),
    requirement_id: Optional[uuid.UUID] = Query(None, description="按关联需求筛选"),
    defect_num: Optional[str] = Query(None, description="按编号筛选"),
    keyword: Optional[str] = Query(None),
    scope: str = Query("all", description="视图范围: all/todo/processed/created"),
    exclude_closed: bool = Query(False, description="仅看未关闭"),
    overdue_only: bool = Query(False, description="仅看已逾期（东八区次日 00:00 起算）"),
    skip: int = 0,
    limit: int = 50,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
    request: Request = None,
) -> Any:
    try:
        items, total = await list_defects_service(
            db,
            actor=current_user,
            project_id=project_id,
            status_list=status,
            severity_list=severity,
            module_id_list=module_id,
            assignee_id_list=assignee_id,
            tester_id_list=tester_id,
            developer_id_list=developer_id,
            affected_version_id_list=affected_version_id,
            fix_version_id_list=fix_version_id,
            sprint_id=sprint_id,
            milestone_id=milestone_id,
            requirement_id=requirement_id,
            defect_num=defect_num,
            keyword=keyword,
            scope=scope,
            exclude_closed=exclude_closed,
            overdue_only=overdue_only,
            query_multi_items=list(request.query_params.multi_items()) if request else None,
            skip=skip,
            limit=limit,
        )
        return {"items": items, "total": total}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Defect filter engine error: {str(exc)}")


async def create_defect(
    data: DefectCreate,
    current_user: User = Depends(check_permission("defect:list:edit")),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    try:
        obj, _ = await create_defect_service(db, actor=current_user, data=data, auto_commit=True)
        return enrich_defect_attachments(obj, DefectRead)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except WorkflowValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@static_router.post("/batch-update", response_model=DefectBatchUpdateResult)
async def batch_update_defects(
    data: DefectBatchUpdate,
    current_user: User = Depends(check_permission("defect:list:edit")),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    try:
        result, _ = await batch_update_defects_service(db, actor=current_user, data=data, auto_commit=True)
        return result
    except WorkflowValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)


@static_router.post("/upload")
async def upload_defect_attachment(
    file: UploadFile = File(...),
    current_user: User = Depends(check_permission("defect:list:edit")),
) -> Any:
    os.makedirs(ATTACHMENT_DIR, exist_ok=True)
    month_dir = os.path.join(ATTACHMENT_DIR, datetime.now().strftime("%Y-%m"))
    os.makedirs(month_dir, exist_ok=True)

    content = await file.read()
    if len(content) > MAX_UPLOAD_SIZE:
        raise HTTPException(
            status_code=413,
            detail=f"文件过大，单文件最大支持 500 MB，当前文件 {len(content) / 1024 / 1024:.1f} MB",
        )

    original_name = os.path.splitext(file.filename or "file")[0]
    safe_name = re.sub(r"[^\w\u4e00-\u9fa5\.-]", "_", original_name)
    file_ext = os.path.splitext(file.filename or "")[1]
    new_filename = f"{safe_name}_{uuid.uuid4().hex[:8]}{file_ext}"
    file_path = os.path.join(month_dir, new_filename)

    with open(file_path, "wb") as buffer:
        buffer.write(content)

    rel_path = file_path.replace("\\", "/")
    return {"filename": file.filename, "url": f"/{rel_path}"}


@static_router.get("/attachments/stats", dependencies=[Depends(check_permission("defect:config:view"))])
async def get_attachment_stats(
    current_user: User = Depends(get_current_user),
) -> Any:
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
            months.append({"month": entry.name, "size": month_size, "files": month_files})
            total_size += month_size
            total_files += month_files
    return {"total_size": total_size, "total_files": total_files, "months": months}


@static_router.delete("/attachments/cleanup", dependencies=[Depends(check_permission("defect:config:edit"))])
async def cleanup_old_attachments(
    months_ago: int = Query(..., ge=0, le=24, description="清除多少个月前的附件，0表示清除所有"),
    current_user: User = Depends(get_current_user),
) -> Any:
    if not os.path.exists(ATTACHMENT_DIR):
        return {"deleted_files": 0, "freed_size": 0, "deleted_months": []}

    if months_ago > 0:
        now = datetime.now()
        year = now.year
        month = now.month - months_ago
        while month <= 0:
            month += 12
            year -= 1
        cutoff_str = f"{year:04d}-{month:02d}"
    else:
        cutoff_str = "9999-99"

    deleted_files = 0
    freed_size = 0
    deleted_months = []
    for entry in os.scandir(ATTACHMENT_DIR):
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


@item_router.get("/{defect_id}", response_model=DefectRead)
async def get_defect(
    defect_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    try:
        obj = await get_defect_by_id_or_num(db, actor=current_user, defect_id_or_num=defect_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    if not obj:
        raise HTTPException(status_code=404, detail="Defect not found")
    return enrich_defect_attachments(obj, DefectRead)


@item_router.put("/{defect_id}", response_model=DefectRead)
async def update_defect(
    defect_id: uuid.UUID,
    data: DefectUpdate,
    current_user: User = Depends(check_permission("defect:list:edit")),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    try:
        obj, _ = await update_defect_service(
            db, actor=current_user, defect_id=defect_id, data=data, auto_commit=True
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except WorkflowValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    if not obj:
        raise HTTPException(status_code=404, detail="Defect not found")
    return enrich_defect_attachments(obj, DefectRead)


@item_router.delete("/{defect_id}")
async def delete_defect(
    defect_id: uuid.UUID,
    current_user: User = Depends(check_permission("defect:list:delete")),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    try:
        ok, _ = await delete_defect_service(db, actor=current_user, defect_id=defect_id, auto_commit=True)
    except WorkflowValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message)
    if not ok:
        raise HTTPException(status_code=404, detail="Defect not found")
    return {"status": "success"}
