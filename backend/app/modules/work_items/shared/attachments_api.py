"""工作项通用附件上传接口（/api/v1/work-items/attachments/upload）"""

from __future__ import annotations

import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from app.api.deps import get_current_active_user
from app.models.user import User

ATTACHMENT_DIR = "media/work-item-attachments"
MAX_UPLOAD_SIZE = 200 * 1024 * 1024  # 200 MB

router = APIRouter()


@router.post("/attachments/upload")
async def upload_work_item_attachment(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_active_user),
) -> dict[str, Any]:
    os.makedirs(ATTACHMENT_DIR, exist_ok=True)
    month_dir = os.path.join(ATTACHMENT_DIR, datetime.now().strftime("%Y-%m"))
    os.makedirs(month_dir, exist_ok=True)

    content = await file.read()
    size = len(content)
    if size > MAX_UPLOAD_SIZE:
        raise HTTPException(
            status_code=413,
            detail=f"文件过大，单文件最大支持 200 MB，当前文件 {size / 1024 / 1024:.1f} MB",
        )

    orig_filename = file.filename or "attachment"
    base_name, file_ext = os.path.splitext(orig_filename)
    safe_name = re.sub(r"[^\w\u4e00-\u9fa5\.-]", "_", base_name)[:80] or "file"
    safe_ext = re.sub(r"[^a-zA-Z0-9\.]", "", file_ext)[:16]
    new_filename = f"{safe_name}_{uuid.uuid4().hex[:8]}{safe_ext}"
    file_path = os.path.join(month_dir, new_filename)

    with open(file_path, "wb") as f:
        f.write(content)

    rel_path = file_path.replace("\\", "/")
    return {
        "filename": orig_filename,
        "url": f"/{rel_path}",
        "size": size,
        "content_type": file.content_type or "",
        "uploaded_at": datetime.now(timezone.utc).isoformat(),
        "uploaded_by": current_user.full_name or current_user.username,
    }
