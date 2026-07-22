"""
证书管理 API

MQTT 证书的加密存储和管理
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_async_session
from app.core.security import encrypt_certificate, decrypt_certificate
from app.models.certificate import Certificate
from app.schemas.certificate import CertificateCreate, CertificateRead, CertificateUpdate

router = APIRouter()


@router.get("/", response_model=list[CertificateRead])
async def list_certificates(
    project_id: UUID | None = None,
    db: AsyncSession = Depends(get_async_session),
):
    """获取证书列表（不含内容）"""
    query = select(Certificate)
    if project_id:
        query = query.where(Certificate.project_id == project_id)
    query = query.order_by(Certificate.updated_at.desc())
    result = await db.execute(query)
    return result.scalars().all()


@router.get("/{cert_id}", response_model=CertificateRead)
async def get_certificate(
    cert_id: UUID,
    db: AsyncSession = Depends(get_async_session),
):
    """获取证书详情"""
    result = await db.execute(
        select(Certificate).where(Certificate.id == cert_id)
    )
    cert = result.scalar_one_or_none()
    if not cert:
        raise HTTPException(status_code=404, detail="证书不存在")
    return cert


@router.post("/", response_model=CertificateRead, status_code=201)
async def create_certificate(
    data: CertificateCreate,
    db: AsyncSession = Depends(get_async_session),
):
    """创建证书（自动加密存储）"""
    cert_data = data.model_dump()
    if "content" in cert_data and cert_data["content"]:
        cert_data["encrypted_content"] = encrypt_certificate(cert_data.pop("content"))
    cert = Certificate(**cert_data)
    db.add(cert)
    await db.flush()
    return cert


@router.put("/{cert_id}", response_model=CertificateRead)
async def update_certificate(
    cert_id: UUID,
    data: CertificateUpdate,
    db: AsyncSession = Depends(get_async_session),
):
    """更新证书"""
    result = await db.execute(
        select(Certificate).where(Certificate.id == cert_id)
    )
    cert = result.scalar_one_or_none()
    if not cert:
        raise HTTPException(status_code=404, detail="证书不存在")

    update_data = data.model_dump(exclude_unset=True)
    if "content" in update_data and update_data["content"]:
        update_data["encrypted_content"] = encrypt_certificate(update_data.pop("content"))
    for key, value in update_data.items():
        setattr(cert, key, value)
    await db.flush()
    return cert


@router.delete("/{cert_id}")
async def delete_certificate(
    cert_id: UUID,
    db: AsyncSession = Depends(get_async_session),
):
    """删除证书"""
    result = await db.execute(
        select(Certificate).where(Certificate.id == cert_id)
    )
    cert = result.scalar_one_or_none()
    if not cert:
        raise HTTPException(status_code=404, detail="证书不存在")

    await db.delete(cert)
    await db.flush()
    return {"message": "删除成功"}
