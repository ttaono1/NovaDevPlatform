"""工作项通用附件上传接口（/api/v1/work-items/attachments/upload）"""

from __future__ import annotations

import asyncio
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
CHUNK_SIZE = 1024 * 1024  # 1 MB

ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
ALLOWED_MEDIA_EXTS = {".mp4", ".webm", ".mov"}
ALLOWED_DOC_EXTS = {
    ".pdf",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".ppt",
    ".pptx",
    ".txt",
    ".md",
    ".csv",
    ".json",
    ".log",
    ".zip",
    ".tar",
    ".gz",
    ".7z",
    ".har",
    ".xmind",
}
ALLOWED_UPLOAD_EXTS = ALLOWED_IMAGE_EXTS | ALLOWED_MEDIA_EXTS | ALLOWED_DOC_EXTS

router = APIRouter()


def _append_chunk(path: str, chunk: bytes, mode: str) -> None:
    with open(path, mode) as f:
        f.write(chunk)


@router.post("/attachments/upload")
async def upload_work_item_attachment(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_active_user),
) -> dict[str, Any]:
    orig_filename = file.filename or "attachment"
    base_name, file_ext = os.path.splitext(orig_filename)
    safe_ext = re.sub(r"[^a-zA-Z0-9\.]", "", file_ext).lower()[:16]
    if safe_ext not in ALLOWED_UPLOAD_EXTS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的附件文件类型「{safe_ext or '无后缀'}」，禁止上传可执行/脚本/HTML/SVG 等高风险文件",
        )

    safe_name = re.sub(r"[^\w\u4e00-\u9fa5\.-]", "_", base_name)[:80] or "file"
    month_dir = os.path.join(ATTACHMENT_DIR, datetime.now().strftime("%Y-%m"))
    await asyncio.to_thread(os.makedirs, month_dir, exist_ok=True)
    new_filename = f"{safe_name}_{uuid.uuid4().hex[:8]}{safe_ext}"
    file_path = os.path.join(month_dir, new_filename)

    size = 0
    first_chunk = True
    try:
        while True:
            chunk = await file.read(CHUNK_SIZE)
            if not chunk:
                break
            if first_chunk and safe_ext in ALLOWED_IMAGE_EXTS:
                # 防止伪装成图片后缀的 HTML/SVG/Script 载荷
                head_low = chunk[:512].lstrip().lower()
                if head_low.startswith((b"<!doctype html", b"<html", b"<svg", b"<script", b"<?xml")):
                    raise HTTPException(status_code=400, detail="文件内容与图片格式不符，已拦截")
            size += len(chunk)
            if size > MAX_UPLOAD_SIZE:
                raise HTTPException(
                    status_code=413,
                    detail=f"文件过大，单文件最大支持 200 MB，当前文件超过限制",
                )
            mode = "wb" if first_chunk else "ab"
            await asyncio.to_thread(_append_chunk, file_path, chunk, mode)
            first_chunk = False
        if first_chunk:
            # 空文件仍落盘占位
            await asyncio.to_thread(_append_chunk, file_path, b"", "wb")
    except HTTPException:
        if os.path.exists(file_path):
            try:
                await asyncio.to_thread(os.remove, file_path)
            except OSError:
                pass
        raise
    except Exception:
        if os.path.exists(file_path):
            try:
                await asyncio.to_thread(os.remove, file_path)
            except OSError:
                pass
        raise

    rel_path = file_path.replace("\\", "/")
    return {
        "filename": orig_filename,
        "url": f"/{rel_path}",
        "size": size,
        "content_type": file.content_type or "",
        "uploaded_at": datetime.now(timezone.utc).isoformat(),
        "uploaded_by": current_user.full_name or current_user.username,
    }
