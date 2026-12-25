"""
自动化测试集合管理 API（归位至 api_testing，对应 test_suites 表）
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import check_permission, get_current_user
from app.core.database import get_async_session
from app.models.test_suite import TestSuite
from app.models.user import User
from app.schemas.test_suite import TestSuiteCreate, TestSuiteRead, TestSuiteUpdate

router = APIRouter()


@router.get("", response_model=list[TestSuiteRead])
@router.get("/", response_model=list[TestSuiteRead], include_in_schema=False)
async def list_suites(
    project_id: UUID | None = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(check_permission("api:scenario:view")),
    db: AsyncSession = Depends(get_async_session),
):
    """获取自动化测试集合列表"""
    query = (
        select(TestSuite)
        .options(
            selectinload(TestSuite.created_by),
            selectinload(TestSuite.updated_by),
        )
        .where(
            TestSuite.tenant_id == current_user.tenant_id,
            TestSuite.is_deleted == False,  # noqa: E712
        )
    )
    if project_id:
        query = query.where(TestSuite.project_id == project_id)
    query = query.order_by(TestSuite.updated_at.desc()).offset(skip).limit(limit)
    result = await db.execute(query)
    return result.scalars().all()


@router.get("/{suite_id}", response_model=TestSuiteRead)
async def get_suite(
    suite_id: UUID,
    current_user: User = Depends(check_permission("api:scenario:view")),
    db: AsyncSession = Depends(get_async_session),
):
    """获取自动化测试集合详情"""
    result = await db.execute(
        select(TestSuite)
        .options(
            selectinload(TestSuite.created_by),
            selectinload(TestSuite.updated_by),
        )
        .where(
            TestSuite.id == suite_id,
            TestSuite.tenant_id == current_user.tenant_id,
            TestSuite.is_deleted == False,  # noqa: E712
        )
    )
    suite = result.scalar_one_or_none()
    if not suite:
        raise HTTPException(status_code=404, detail="测试集合不存在")
    return suite


@router.post("", response_model=TestSuiteRead, status_code=201)
@router.post("/", response_model=TestSuiteRead, status_code=201, include_in_schema=False)
async def create_suite(
    data: TestSuiteCreate,
    current_user: User = Depends(check_permission("api:scenario:edit")),
    db: AsyncSession = Depends(get_async_session),
):
    """创建自动化测试集合"""
    suite = TestSuite(
        **data.model_dump(),
        tenant_id=current_user.tenant_id,
        created_by_id=current_user.id,
    )
    db.add(suite)
    await db.commit()

    stmt = (
        select(TestSuite)
        .options(
            selectinload(TestSuite.created_by),
            selectinload(TestSuite.updated_by),
        )
        .where(TestSuite.id == suite.id)
    )
    result = await db.execute(stmt)
    return result.scalars().first()


@router.put("/{suite_id}", response_model=TestSuiteRead)
async def update_suite(
    suite_id: UUID,
    data: TestSuiteUpdate,
    current_user: User = Depends(check_permission("api:scenario:edit")),
    db: AsyncSession = Depends(get_async_session),
):
    """更新自动化测试集合"""
    result = await db.execute(
        select(TestSuite).where(
            TestSuite.id == suite_id,
            TestSuite.tenant_id == current_user.tenant_id,
            TestSuite.is_deleted == False,  # noqa: E712
        )
    )
    suite = result.scalar_one_or_none()
    if not suite:
        raise HTTPException(status_code=404, detail="测试集合不存在")

    for key, value in data.model_dump(exclude_unset=True).items():
        setattr(suite, key, value)

    suite.updated_by_id = current_user.id
    await db.commit()

    stmt = (
        select(TestSuite)
        .options(
            selectinload(TestSuite.created_by),
            selectinload(TestSuite.updated_by),
        )
        .where(TestSuite.id == suite_id)
    )
    result = await db.execute(stmt)
    return result.scalars().first()


@router.delete("/{suite_id}")
async def delete_suite(
    suite_id: UUID,
    current_user: User = Depends(check_permission("api:scenario:delete")),
    db: AsyncSession = Depends(get_async_session),
):
    """软删除自动化测试集合"""
    result = await db.execute(
        select(TestSuite).where(
            TestSuite.id == suite_id,
            TestSuite.tenant_id == current_user.tenant_id,
            TestSuite.is_deleted == False,  # noqa: E712
        )
    )
    suite = result.scalar_one_or_none()
    if not suite:
        raise HTTPException(status_code=404, detail="测试集合不存在")

    suite.is_deleted = True
    suite.deleted_at = datetime.now(timezone.utc)
    suite.updated_by_id = current_user.id
    await db.commit()
    return {"message": "删除成功"}
