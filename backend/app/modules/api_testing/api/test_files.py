"""
接口测试用文件路由

支持 multipart/form-data 文件上传型接口的调试/执行:文件本地上传后拿到 id,
后续在 body_type='multipart' 的步骤配置里通过 body_files=[{field_name, file_id}]
引用,执行器(runners.py)按 file_id 查这张表把字节读出来拼进真实请求。

跟 api_documents.py 的本地上传模式(UploadFile读字节->写本地磁盘->DB记元数据)
保持一致,不重新发明一套存储方式。
"""

import os
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.models.test_file import TestFile
from app.models.user import User
from app.schemas.test_file import TestFileRead

router = APIRouter()

_BACKEND_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
UPLOAD_DIR = os.path.join(_BACKEND_ROOT, "storage", "api_test_files")
os.makedirs(UPLOAD_DIR, exist_ok=True)


def _test_file_path(file_id: uuid.UUID, filename: str) -> str:
    ext = os.path.splitext(filename or "")[1]
    return os.path.join(UPLOAD_DIR, f"{file_id}{ext}")


@router.post("", response_model=TestFileRead)
async def upload_test_file(
    file: UploadFile = File(...),
    project_id: uuid.UUID | None = Form(None, description="可选,不传则为全局文件"),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """上传一个测试用文件,返回的 id 供 body_type='multipart' 的步骤配置引用"""
    content = await file.read()

    test_file = TestFile(
        name=os.path.splitext(file.filename or "")[0] or "未命名文件",
        filename=file.filename or "unnamed",
        file_path="",
        file_size=len(content),
        content_type=file.content_type,
        project_id=project_id,
    )
    db.add(test_file)
    await db.flush()

    file_path = _test_file_path(test_file.id, test_file.filename)
    with open(file_path, "wb") as f:
        f.write(content)
    test_file.file_path = file_path

    await db.commit()
    await db.refresh(test_file)
    return test_file


@router.get("", response_model=list[TestFileRead])
async def list_test_files(
    project_id: str | None = Query(None, description="不传则列出全部(全局+所有项目)"),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    query = select(TestFile).order_by(TestFile.created_at.desc())
    if project_id:
        try:
            query = query.where(TestFile.project_id == uuid.UUID(project_id))
        except ValueError:
            query = query.where(TestFile.project_id.is_(None))
    result = await db.execute(query)
    return result.scalars().all()


@router.delete("/{file_id}")
async def delete_test_file(
    file_id: str,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    test_file = await db.get(TestFile, uuid.UUID(file_id))
    if not test_file:
        raise HTTPException(404, detail="文件不存在")
    if test_file.file_path and os.path.exists(test_file.file_path):
        os.remove(test_file.file_path)
    await db.delete(test_file)
    await db.commit()
    return {"message": "删除成功"}
