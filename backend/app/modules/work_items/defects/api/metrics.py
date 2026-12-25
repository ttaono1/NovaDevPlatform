"""缺陷度量报表薄路由层"""

from __future__ import annotations

import uuid
from typing import Any, List

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_async_session
from app.models.user import User
from app.modules.work_items.defects import metrics as metrics_svc
from app.modules.work_items.defects.schemas import (
    DailyTrendPoint,
    MetricsSummary,
    ModuleDistribution,
    SimpleDistributionItem,
    UserStatusDistribution,
    VersionStatusDistribution,
)

router = APIRouter()


@router.get("/metrics/trend", response_model=List[DailyTrendPoint])
async def get_quality_trend(
    project_id: uuid.UUID = Query(...),
    days: int = Query(30, ge=7, le=90),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    try:
        return await metrics_svc.get_quality_trend(db, actor=current_user, project_id=project_id, days=days)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get("/metrics/module-distribution", response_model=List[ModuleDistribution])
async def get_module_distribution(
    project_id: uuid.UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    try:
        return await metrics_svc.get_module_distribution(db, actor=current_user, project_id=project_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get("/metrics/version-distribution", response_model=List[VersionStatusDistribution])
async def get_version_distribution(
    project_id: uuid.UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    try:
        return await metrics_svc.get_version_distribution(db, actor=current_user, project_id=project_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get("/metrics/severity-distribution", response_model=List[SimpleDistributionItem])
async def get_severity_distribution(
    project_id: uuid.UUID = Query(...),
    mode: str = Query("unclosed", description="unsolved: 活跃状态, unclosed: 非终态"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    try:
        return await metrics_svc.get_severity_distribution(db, actor=current_user, project_id=project_id, mode=mode)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get("/metrics/responsible-distribution", response_model=List[UserStatusDistribution])
async def get_responsible_distribution(
    project_id: uuid.UUID = Query(...),
    mode: str = Query("unsolved", description="unsolved: 只统计活跃状态"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    try:
        return await metrics_svc.get_responsible_distribution(db, actor=current_user, project_id=project_id, mode=mode)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get("/metrics/status-distribution", response_model=List[SimpleDistributionItem])
async def get_status_distribution(
    project_id: uuid.UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    try:
        return await metrics_svc.get_status_distribution(db, actor=current_user, project_id=project_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@router.get("/metrics/summary", response_model=MetricsSummary)
async def get_metrics_summary(
    project_id: uuid.UUID = Query(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> Any:
    try:
        return await metrics_svc.get_metrics_summary(db, actor=current_user, project_id=project_id)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
