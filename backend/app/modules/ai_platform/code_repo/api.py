"""
P0-4 只读代码仓库绑定与同步管理 REST API
挂载前缀：`/api/v1/ai-platform/code-repos`
"""

from __future__ import annotations

import shutil
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.crypto import build_aad, encrypt_secret, mask_secret
from app.core.database import get_async_session
from app.models.project import Project
from app.models.user import User
from app.modules.ai_platform.code_repo.service import (
    ensure_repo_cloned,
    get_code_repo_dir,
    get_visible_code_repos,
    require_visible_code_repo,
    validate_git_ref,
    validate_git_url,
)
from app.modules.ai_platform.models.code_repo import AICodeRepo

router = APIRouter(prefix="/code-repos", tags=["AI Platform Code Repos"])


class CodeRepoCreateReq(BaseModel):
    project_id: uuid.UUID | None = None
    name: str = Field(..., min_length=1, max_length=120)
    git_url: str = Field(..., min_length=8, max_length=500)
    branch: str = Field(default="main", min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    visibility: str = Field(default="project", pattern="^(project|tenant|admin)$")
    auth_username: str = Field(default="oauth2", max_length=100)
    auth_token: str | None = Field(default=None, max_length=400)
    enabled: bool = True


class CodeRepoUpdateReq(BaseModel):
    project_id: uuid.UUID | None = None
    name: str | None = Field(default=None, min_length=1, max_length=120)
    git_url: str | None = Field(default=None, min_length=8, max_length=500)
    branch: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    visibility: str | None = Field(default=None, pattern="^(project|tenant|admin)$")
    auth_username: str | None = Field(default=None, max_length=100)
    auth_token: str | None = Field(default=None, max_length=400)
    clear_auth_token: bool = False
    enabled: bool | None = None


def _serialize_repo(r: AICodeRepo, project_names: dict[uuid.UUID, str]) -> dict:
    return {
        "id": str(r.id),
        "project_id": str(r.project_id) if r.project_id else None,
        "project_name": project_names.get(r.project_id, "") if r.project_id else "全租户共享",
        "name": r.name,
        "git_url": r.git_url,
        "branch": r.branch,
        "description": r.description,
        "visibility": r.visibility,
        "auth_username": r.auth_username,
        "has_token": bool(r.auth_token_enc),
        "auth_token_masked": r.auth_token_masked or "",
        "enabled": r.enabled,
        "last_synced_at": r.last_synced_at.isoformat() if r.last_synced_at else None,
        "last_commit_sha": r.last_commit_sha,
        "last_sync_error": r.last_sync_error,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }


@router.get("")
async def list_code_repos(
    project_id: uuid.UUID | None = Query(default=None),
    include_disabled: bool = Query(default=False),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    repos = await get_visible_code_repos(
        db,
        current_user,
        project_id=project_id,
        include_disabled=include_disabled and current_user.is_superuser,
    )
    pids = {r.project_id for r in repos if r.project_id}
    pnames: dict[uuid.UUID, str] = {}
    if pids:
        prows = (await db.execute(select(Project.id, Project.name).where(Project.id.in_(pids)))).all()
        pnames = {row[0]: row[1] for row in prows}
    return [_serialize_repo(r, pnames) for r in repos]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_code_repo(
    req: CodeRepoCreateReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    try:
        git_url = validate_git_url(req.git_url)
        branch = validate_git_ref(req.branch)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    repo_id = uuid.uuid4()
    token_enc = None
    token_masked = ""
    if req.auth_token and req.auth_token.strip():
        raw_tok = req.auth_token.strip()
        aad = build_aad("ai_code_repo", str(current_user.tenant_id), str(repo_id))
        token_enc = encrypt_secret(raw_tok, aad=aad)
        token_masked = mask_secret(raw_tok)

    row = AICodeRepo(
        id=repo_id,
        tenant_id=current_user.tenant_id,
        project_id=req.project_id,
        name=req.name.strip(),
        git_url=git_url,
        branch=branch,
        description=req.description.strip(),
        visibility=req.visibility,
        auth_username=(req.auth_username or "oauth2").strip(),
        auth_token_enc=token_enc,
        auth_token_masked=token_masked,
        enabled=req.enabled,
        created_by_id=current_user.id,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)

    pnames: dict[uuid.UUID, str] = {}
    if row.project_id:
        p = (await db.execute(select(Project.id, Project.name).where(Project.id == row.project_id))).first()
        if p:
            pnames[p[0]] = p[1]
    return _serialize_repo(row, pnames)


@router.patch("/{repo_id}")
async def update_code_repo(
    repo_id: uuid.UUID,
    req: CodeRepoUpdateReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    row = (
        await db.execute(
            select(AICodeRepo).where(AICodeRepo.id == repo_id, AICodeRepo.tenant_id == current_user.tenant_id)
        )
    ).scalars().first()
    if not row:
        raise HTTPException(status_code=404, detail="代码仓库不存在")
    if not current_user.is_superuser and row.created_by_id != current_user.id:
        raise HTTPException(status_code=403, detail="仅创建者或管理员可修改代码仓库配置")

    if req.git_url is not None:
        try:
            row.git_url = validate_git_url(req.git_url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if req.branch is not None:
        try:
            row.branch = validate_git_ref(req.branch)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if req.name is not None:
        row.name = req.name.strip()
    if req.description is not None:
        row.description = req.description.strip()
    if req.visibility is not None:
        row.visibility = req.visibility
    if req.project_id is not None:
        row.project_id = req.project_id
    if req.auth_username is not None:
        row.auth_username = req.auth_username.strip() or "oauth2"
    if req.clear_auth_token:
        row.auth_token_enc = None
        row.auth_token_masked = ""
    elif req.auth_token and req.auth_token.strip():
        raw_tok = req.auth_token.strip()
        aad = build_aad("ai_code_repo", str(row.tenant_id), str(row.id))
        row.auth_token_enc = encrypt_secret(raw_tok, aad=aad)
        row.auth_token_masked = mask_secret(raw_tok)
    if req.enabled is not None:
        row.enabled = req.enabled

    await db.commit()
    await db.refresh(row)
    pnames: dict[uuid.UUID, str] = {}
    if row.project_id:
        p = (await db.execute(select(Project.id, Project.name).where(Project.id == row.project_id))).first()
        if p:
            pnames[p[0]] = p[1]
    return _serialize_repo(row, pnames)


@router.delete("/{repo_id}")
async def delete_code_repo(
    repo_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    row = (
        await db.execute(
            select(AICodeRepo).where(AICodeRepo.id == repo_id, AICodeRepo.tenant_id == current_user.tenant_id)
        )
    ).scalars().first()
    if not row:
        raise HTTPException(status_code=404, detail="代码仓库不存在")
    if not current_user.is_superuser and row.created_by_id != current_user.id:
        raise HTTPException(status_code=403, detail="仅创建者或管理员可删除代码仓库")
    await db.delete(row)
    await db.commit()
    local_dir = get_code_repo_dir(repo_id)
    if local_dir.exists():
        shutil.rmtree(local_dir, ignore_errors=True)
    return {"deleted": True}


@router.post("/{repo_id}/sync")
async def sync_code_repo(
    repo_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    try:
        repo = await require_visible_code_repo(db, current_user, repo_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    try:
        await ensure_repo_cloned(db, current_user, repo, force_sync=True)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await db.refresh(repo)
    return {
        "synced": True,
        "last_commit_sha": repo.last_commit_sha,
        "last_synced_at": repo.last_synced_at.isoformat() if repo.last_synced_at else None,
    }
