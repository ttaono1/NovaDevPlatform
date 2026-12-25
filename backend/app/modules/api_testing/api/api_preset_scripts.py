"""
接口预设脚本管理 API

空间与可见性设计（方案 B）：
- 仅开放 dev（开发空间）与 test（测试空间），baseline 基线空间不提供预设脚本维护与注入。
- 写权限复用 require_space_write：
  - test 空间（owner_id=None）：团队公共脚本，仅测试角色 / 管理员可增删改。
  - dev 空间（owner_id=当前用户）：个人脚本，仅本人 / 管理员可增删改。
- 读取口径：
  - for_inject=True（注入下拉框）：
    - space=test：只返回 test 公共脚本。
    - space=dev：只返回本人 dev 脚本 + test 公共脚本（绝不混入他人个人脚本）。
  - for_inject=False（预设脚本管理抽屉）：
    - space=test：只返回 test 公共脚本。
    - space=dev：返回本人 dev 脚本 + test 公共脚本 + 他人 dev 脚本（前端默认折叠，方便测试复制到 test）。
"""

from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.models.api_preset_script import ApiPresetScript
from app.models.user import User
from app.schemas.api_preset_script import (
    ApiPresetScriptCopyRequest,
    ApiPresetScriptCreate,
    ApiPresetScriptResponse,
    ApiPresetScriptUpdate,
)
from app.services.api_test.env_space import load_owner_names
from app.services.api_test.space import can_write_space, require_space_write

router = APIRouter()

_ALLOWED_SPACES = ("dev", "test")
_ALLOWED_TYPES = ("pre", "post")


def _serialize(script: ApiPresetScript, user: User, owner_names: dict) -> ApiPresetScriptResponse:
    return ApiPresetScriptResponse(
        id=script.id,
        name=script.name,
        script_type=script.script_type,
        language=script.language or "python",
        description=script.description,
        content=script.content,
        space=script.space,
        owner_id=script.owner_id,
        owner_name=owner_names.get(script.owner_id) if script.owner_id else None,
        can_edit=can_write_space(user, script.space, script.owner_id),
        is_mine=bool(script.space == "dev" and script.owner_id == user.id),
        created_at=script.created_at,
        updated_at=script.updated_at,
    )


@router.get("/", response_model=List[ApiPresetScriptResponse])
async def list_preset_scripts(
    space: str = Query("dev", description="当前所在空间: dev / test"),
    script_type: Optional[str] = Query(None, description="按类型过滤: pre / post"),
    language: Optional[str] = Query(None, description="按脚本语言过滤: python / javascript / java 等"),
    for_inject: bool = Query(False, description="true=注入下拉框口径(dev 不返回他人脚本); false=管理抽屉口径"),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    if space not in _ALLOWED_SPACES:
        raise HTTPException(status_code=400, detail="预设脚本仅支持 dev 或 test 空间")
    if script_type is not None and script_type not in _ALLOWED_TYPES:
        raise HTTPException(status_code=400, detail="script_type 只能是 pre 或 post")

    conds = [ApiPresetScript.is_deleted == False]  # noqa: E712
    if script_type:
        conds.append(ApiPresetScript.script_type == script_type)
    if language:
        conds.append(ApiPresetScript.language == language.strip().lower())

    if space == "test":
        conds.append(ApiPresetScript.space == "test")
    else:
        # dev 空间
        if for_inject:
            # 注入时只返回：本人 dev 脚本 + test 公共脚本，绝不返回他人脚本
            conds.append(
                or_(
                    and_(ApiPresetScript.space == "dev", ApiPresetScript.owner_id == user.id),
                    ApiPresetScript.space == "test",
                )
            )
        else:
            # 管理抽屉（方案 B）：返回本人 dev + test 公共 + 他人 dev（前端默认折叠）
            conds.append(ApiPresetScript.space.in_(("dev", "test")))

    stmt = (
        select(ApiPresetScript)
        .where(*conds)
        .order_by(ApiPresetScript.updated_at.desc(), ApiPresetScript.created_at.desc())
    )
    items = list((await db.execute(stmt)).scalars().all())
    owner_names = await load_owner_names(db, [i.owner_id for i in items])
    return [_serialize(i, user, owner_names) for i in items]


@router.post("/", response_model=ApiPresetScriptResponse, status_code=201)
async def create_preset_script(
    data: ApiPresetScriptCreate,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    clean_name = data.name.strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="脚本名称不能为空")
    if not data.content.strip():
        raise HTTPException(status_code=400, detail="脚本内容不能为空")

    owner_id = user.id if data.space == "dev" else None
    require_space_write(user, data.space, owner_id=owner_id)

    script = ApiPresetScript(
        name=clean_name,
        script_type=data.script_type,
        language=(data.language or "python").strip().lower(),
        description=data.description,
        content=data.content,
        space=data.space,
        owner_id=owner_id,
        created_by_id=user.id,
        updated_by_id=user.id,
    )
    db.add(script)
    await db.commit()
    await db.refresh(script)
    owner_names = await load_owner_names(db, [script.owner_id])
    return _serialize(script, user, owner_names)


@router.put("/{script_id}", response_model=ApiPresetScriptResponse)
async def update_preset_script(
    script_id: UUID,
    data: ApiPresetScriptUpdate,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    script = await db.get(ApiPresetScript, script_id)
    if not script or script.is_deleted:
        raise HTTPException(status_code=404, detail="预设脚本不存在")
    require_space_write(user, script.space, owner_id=script.owner_id)

    if data.name is not None:
        clean_name = data.name.strip()
        if not clean_name:
            raise HTTPException(status_code=400, detail="脚本名称不能为空")
        script.name = clean_name
    if data.script_type is not None:
        script.script_type = data.script_type
    if data.language is not None:
        script.language = data.language.strip().lower()
    if data.description is not None:
        script.description = data.description
    if data.content is not None:
        if not data.content.strip():
            raise HTTPException(status_code=400, detail="脚本内容不能为空")
        script.content = data.content
    script.updated_by_id = user.id

    await db.commit()
    await db.refresh(script)
    owner_names = await load_owner_names(db, [script.owner_id])
    return _serialize(script, user, owner_names)


@router.delete("/{script_id}", status_code=204)
async def delete_preset_script(
    script_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    script = await db.get(ApiPresetScript, script_id)
    if not script or script.is_deleted:
        raise HTTPException(status_code=404, detail="预设脚本不存在")
    require_space_write(user, script.space, owner_id=script.owner_id)

    script.is_deleted = True
    script.updated_by_id = user.id
    await db.commit()


@router.post("/{script_id}/copy", response_model=ApiPresetScriptResponse, status_code=201)
async def copy_preset_script(
    script_id: UUID,
    data: ApiPresetScriptCopyRequest,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """跨空间/跨人复制预设脚本到我的开发空间或测试公共空间。"""
    source = await db.get(ApiPresetScript, script_id)
    if not source or source.is_deleted:
        raise HTTPException(status_code=404, detail="源预设脚本不存在")

    target_owner = user.id if data.target_space == "dev" else None
    require_space_write(user, data.target_space, owner_id=target_owner)

    new_name = (data.name or source.name).strip()
    if not new_name:
        raise HTTPException(status_code=400, detail="脚本名称不能为空")

    # 目标空间内同名检测与自动防重名处理（仅在冲突时追加来源/序号）
    existing_conds = [
        ApiPresetScript.is_deleted == False,  # noqa: E712
        ApiPresetScript.space == data.target_space,
    ]
    if target_owner is None:
        existing_conds.append(ApiPresetScript.owner_id.is_(None))
    else:
        existing_conds.append(ApiPresetScript.owner_id == target_owner)
    existing_names = set(
        (await db.execute(select(ApiPresetScript.name).where(*existing_conds))).scalars().all()
    )
    if new_name in existing_names:
        if source.space == "dev" and data.target_space == "test" and source.owner_id:
            owner_map = await load_owner_names(db, [source.owner_id])
            owner_label = owner_map.get(source.owner_id)
            candidate = f"{new_name} (来自 {owner_label})" if owner_label else f"{new_name} (副本)"
        else:
            candidate = f"{new_name} (副本)"
        idx = 2
        while candidate in existing_names:
            candidate = f"{new_name} (副本 {idx})"
            idx += 1
        new_name = candidate

    new_description = (source.description or "").strip() or None
    if source.space == "dev" and data.target_space == "test":
        import_prefix = f"由{user.username}复制"
        if new_description:
            if not new_description.startswith(import_prefix):
                new_description = f"{import_prefix}；{new_description}"
        else:
            new_description = import_prefix

    copied = ApiPresetScript(
        name=new_name,
        script_type=source.script_type,
        language=source.language or "python",
        description=new_description,
        content=source.content,
        space=data.target_space,
        owner_id=target_owner,
        created_by_id=user.id,
        updated_by_id=user.id,
    )
    db.add(copied)
    await db.commit()
    await db.refresh(copied)
    owner_names = await load_owner_names(db, [copied.owner_id])
    return _serialize(copied, user, owner_names)
