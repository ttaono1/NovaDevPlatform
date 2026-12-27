"""
Figma 设计稿采集 + UI 比对测试 API

架构范式照抄 specialized_testing.py：Pydantic 请求模型 -> 鉴权依赖 -> BackgroundTasks 异步
-> 状态字段轮询(不用额外的 /progress 接口，直接轮询资源本身的 status 字段)。

一期(DOM精确比对) + 二期(App视觉比对)一起实现，AI语义解读/测试计划/定时任务集成属于三期，
本文件不含。
"""
import json
import logging
import os
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Header, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user, check_permission
from app.core.database import get_async_session, async_session_factory
from app.core.security import encrypt_secret, decrypt_secret, decode_access_token
from app.models.user import User
from app.models.ui_design_comparison import (
    UIFigmaConfig,
    UIDesignSource,
    UIDesignFrame,
    UIComparisonProfile,
    UIComparisonTest,
    UIComparisonExecution,
    UIComparisonPoint,
)
from app.services.figma.client import (
    FigmaClient,
    FigmaAPIError,
    find_frame_nodes,
    extract_layer_tree,
    detect_theme_group,
)
from app.services.ui_comparison import engine, ocr_cv
from app.services.ui_comparison.scorer import DEFAULT_PROFILES

logger = logging.getLogger(__name__)
router = APIRouter(tags=["UI Comparison"])

_BACKEND_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
REFERENCE_IMAGE_DIR = os.path.join(_BACKEND_ROOT, "storage", "ui_design_frames")
SCREENSHOT_DIR = os.path.join(_BACKEND_ROOT, "storage", "ui_comparison_screenshots")
os.makedirs(REFERENCE_IMAGE_DIR, exist_ok=True)
os.makedirs(SCREENSHOT_DIR, exist_ok=True)


async def get_user_for_image(
    token: Optional[str] = Query(None, description="浏览器 <img> 标签发不了 Authorization 请求头，图片类接口额外支持从 query string 传 token"),
    authorization: Optional[str] = Header(None),
    db: AsyncSession = Depends(get_async_session),
) -> User:
    """
    专给"直接用 <img src> 加载"的图片接口用的鉴权依赖：优先取 Authorization 头（Swagger/接口调试用），
    没有的话回退到 query string 里的 token（浏览器 img 标签用）。只做"是不是登录用户"的校验，
    不需要像 get_current_user 那样预加载权限组，图片本身没有更细粒度的权限管控。
    """
    tok = token
    if not tok and authorization and authorization.lower().startswith("bearer "):
        tok = authorization[7:]
    if not tok:
        raise HTTPException(401, "未提供登录凭证")
    payload = decode_access_token(tok)
    if not payload or not payload.get("sub"):
        raise HTTPException(401, "登录凭证无效或已过期")
    try:
        user_id = uuid.UUID(payload["sub"])
    except ValueError:
        raise HTTPException(401, "登录凭证无效")
    user = await db.get(User, user_id)
    if not user:
        raise HTTPException(401, "用户不存在")
    return user


# ==================== Figma 全局配置 ====================

class FigmaConfigRequest(BaseModel):
    token: str = Field(..., description="Figma Personal Access Token")


async def _get_or_create_figma_config(db: AsyncSession) -> UIFigmaConfig:
    row = (await db.execute(select(UIFigmaConfig).limit(1))).scalar_one_or_none()
    if not row:
        row = UIFigmaConfig(status="unknown")
        db.add(row)
        await db.commit()
        await db.refresh(row)
    return row


async def get_figma_client(db: AsyncSession = Depends(get_async_session)) -> FigmaClient:
    row = await _get_or_create_figma_config(db)
    token = decrypt_secret(row.encrypted_token)
    if not token:
        raise HTTPException(400, "尚未配置 Figma Token，请先在「Figma 集成」设置里填入 Personal Access Token")
    return FigmaClient(token)


@router.get("/figma-config")
async def get_figma_config(
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    row = await _get_or_create_figma_config(db)
    return {"configured": bool(row.encrypted_token), "status": row.status}


@router.put("/figma-config")
async def set_figma_config(
    req: FigmaConfigRequest,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(check_permission("ui:design:sync")),
):
    row = await _get_or_create_figma_config(db)
    row.encrypted_token = encrypt_secret(req.token)
    row.status = "unknown"
    await db.commit()
    return {"configured": True, "status": row.status}


@router.post("/figma-config/test")
async def test_figma_config(
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(check_permission("ui:design:sync")),
):
    """连通性测试：随便拉一下有没有 401/403，不需要真的访问某个具体文件"""
    row = await _get_or_create_figma_config(db)
    token = decrypt_secret(row.encrypted_token)
    if not token:
        raise HTTPException(400, "尚未配置 Token")
    import httpx
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get("https://api.figma.com/v1/me", headers={"X-Figma-Token": token})
    row.status = "connected" if resp.status_code == 200 else "invalid"
    await db.commit()
    if row.status == "invalid":
        raise HTTPException(400, "Token 无效或已过期")
    return {"status": row.status}


# ==================== Figma 设计稿来源 ====================

class DesignSourceCreate(BaseModel):
    name: str
    figma_file_url: str
    project_id: Optional[uuid.UUID] = None


def _extract_file_key(url: str) -> str:
    # 支持 https://www.figma.com/file/{key}/... 和 /design/{key}/... 两种链接形式
    import re
    m = re.search(r"/(file|design)/([a-zA-Z0-9]+)", url)
    if not m:
        raise HTTPException(400, "无法从链接中解析出 Figma file_key，请检查链接格式")
    return m.group(2)


# 同步用 FastAPI BackgroundTasks 跑(_sync_frames_task)，不是 Celery/RQ 这类带持久化状态的
# 任务队列——它跟随发起请求的那个 worker 进程存活，进程被重启/杀掉(比如部署时重启 gunicorn)
# 时任务直接消失，不会走到 _sync_frames_task 里的 except 分支，sync_status 就会永远停在
# "syncing"，前端一直转圈。这里做一个简单的超时兜底：轮询时发现 syncing 状态持续太久，
# 判定为同步被意外中断，标记为 error 并给出明确提示，而不是让状态永久卡死。
_SYNC_STALE_TIMEOUT_SECONDS = 180


async def _reconcile_stale_syncing(db: AsyncSession, rows: list["UIDesignSource"]) -> None:
    now = datetime.now(timezone.utc)
    changed = False
    for row in rows:
        if row.sync_status != "syncing" or not row.updated_at:
            continue
        updated_at = row.updated_at if row.updated_at.tzinfo else row.updated_at.replace(tzinfo=timezone.utc)
        if (now - updated_at).total_seconds() > _SYNC_STALE_TIMEOUT_SECONDS:
            row.sync_status = "error"
            row.sync_error = "同步超时未完成(可能是后端进程重启或网络异常导致任务中断)，请重新发起同步"
            changed = True
    if changed:
        await db.commit()


@router.post("/ui-design-sources")
async def create_design_source(
    req: DesignSourceCreate,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(check_permission("ui:design:sync")),
):
    file_key = _extract_file_key(req.figma_file_url)
    source = UIDesignSource(
        name=req.name, figma_file_key=file_key, figma_file_url=req.figma_file_url,
        project_id=req.project_id, sync_status="pending",
        created_by_id=user.id, updated_by_id=user.id,
    )
    db.add(source)
    await db.commit()
    await db.refresh(source)
    return source.to_dict()


@router.get("/ui-design-sources")
async def list_design_sources(
    project_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    from app.modules.projects.facade import apply_project_scope_filter, get_visible_project_ids

    stmt = select(UIDesignSource).where(
        UIDesignSource.tenant_id == user.tenant_id,
        UIDesignSource.is_deleted == False,  # noqa: E712
    )
    visible_pids = await get_visible_project_ids(db, user, module="ui_testing", action="read")
    stmt = apply_project_scope_filter(stmt, UIDesignSource.project_id, visible_pids)
    if project_id:
        if visible_pids is not None and project_id not in visible_pids:
            raise HTTPException(403, "无权访问该私密项目的 UI 设计稿")
        stmt = stmt.where(UIDesignSource.project_id == project_id)
    rows = (await db.execute(stmt.order_by(UIDesignSource.created_at.desc()))).scalars().all()
    await _reconcile_stale_syncing(db, rows)
    return [r.to_dict() for r in rows]


@router.get("/ui-design-sources/{source_id}")
async def get_design_source(
    source_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """同时用作同步进度轮询：前端拿 sync_status 字段判断 pending/syncing/synced/error"""
    from app.modules.projects.facade import assert_project_access

    row = await db.get(UIDesignSource, source_id)
    if not row or row.is_deleted or row.tenant_id != user.tenant_id:
        raise HTTPException(404, "设计稿来源不存在")
    try:
        await assert_project_access(db, user, row.project_id, module="ui_testing", action="read")
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    await _reconcile_stale_syncing(db, [row])
    return row.to_dict()


@router.get("/ui-design-sources/{source_id}/frames")
async def preview_frames(
    source_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    figma: FigmaClient = Depends(get_figma_client),
    user: User = Depends(get_current_active_user),
):
    """拉取该文件下所有可勾选的 Frame（预览，不落库）"""
    source = await db.get(UIDesignSource, source_id)
    if not source or source.is_deleted:
        raise HTTPException(404, "设计稿来源不存在")
    try:
        document = await figma.get_file_document(source.figma_file_key)
    except FigmaAPIError as e:
        raise HTTPException(e.status_code or 400, str(e))
    frames = find_frame_nodes(document)
    return [
        {
            "figma_node_id": f.get("id"),
            "frame_name": f.get("name"),
            "width": (f.get("absoluteBoundingBox") or {}).get("width"),
            "height": (f.get("absoluteBoundingBox") or {}).get("height"),
        }
        for f in frames
    ]


class SyncFramesRequest(BaseModel):
    figma_node_ids: list[str] = Field(..., description="要同步的 Frame node_id 列表，支持全选传全部")


async def _sync_frames_task(source_id: str, node_ids: list[str]):
    async with async_session_factory() as db:
        source = await db.get(UIDesignSource, uuid.UUID(source_id))
        if not source:
            return
        source.sync_status = "syncing"
        await db.commit()

        row = await _get_or_create_figma_config(db)
        token = decrypt_secret(row.encrypted_token)
        figma = FigmaClient(token)

        try:
            image_urls = await figma.get_export_images(source.figma_file_key, node_ids, scale=2)
            for node_id in node_ids:
                detail = await figma.get_frame_detail(source.figma_file_key, node_id)
                if not detail:
                    continue
                bbox = detail.get("absoluteBoundingBox") or {}
                frame_name = detail.get("name", node_id)
                group_key, theme_label = detect_theme_group(frame_name)
                layer_tree = extract_layer_tree(detail)

                # 同一 source 下该 figma_node_id 之前同步过的旧版本要打上 is_latest=False
                existing_stmt = select(UIDesignFrame).where(
                    UIDesignFrame.source_id == source.id,
                    UIDesignFrame.figma_node_id == node_id,
                    UIDesignFrame.is_latest == True,
                )
                existing = (await db.execute(existing_stmt)).scalars().all()
                next_version = 1
                for old in existing:
                    old.is_latest = False
                    next_version = max(next_version, old.version + 1)

                reference_image_path = None
                image_url = image_urls.get(node_id)
                if image_url:
                    try:
                        content = await figma.download_image(image_url)
                        reference_image_path = os.path.join(REFERENCE_IMAGE_DIR, f"{uuid.uuid4()}.png")
                        with open(reference_image_path, "wb") as f:
                            f.write(content)
                    except Exception:
                        reference_image_path = None

                frame = UIDesignFrame(
                    source_id=source.id, figma_node_id=node_id, frame_name=frame_name,
                    version=next_version, is_latest=True,
                    design_width=bbox.get("width", 0), design_height=bbox.get("height", 0),
                    reference_image_path=reference_image_path, layer_tree=layer_tree,
                    theme_group_key=group_key, theme_label=theme_label,
                )
                db.add(frame)

            source.sync_status = "synced"
            source.sync_error = None
            source.last_synced_at = datetime.now(timezone.utc).isoformat()
            await db.commit()
        except Exception as e:
            logger.exception(f"Figma 同步失败: source_id={source_id}, node_ids={node_ids}")
            await db.rollback()
            source = await db.get(UIDesignSource, uuid.UUID(source_id))
            if source:
                source.sync_status = "error"
                source.sync_error = (str(e) or f"{type(e).__name__}(无详细信息，请看后端日志)")[:500]
                await db.commit()


@router.post("/ui-design-sources/{source_id}/sync")
async def sync_frames(
    source_id: uuid.UUID,
    req: SyncFramesRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(check_permission("ui:design:sync")),
):
    source = await db.get(UIDesignSource, source_id)
    if not source or source.is_deleted:
        raise HTTPException(404, "设计稿来源不存在")
    if not req.figma_node_ids:
        raise HTTPException(400, "至少选择一个 Frame")
    background_tasks.add_task(_sync_frames_task, str(source_id), req.figma_node_ids)
    return {"status": "syncing"}


@router.delete("/ui-design-sources/{source_id}")
async def delete_design_source(
    source_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(check_permission("ui:design:sync")),
):
    source = await db.get(UIDesignSource, source_id)
    if not source:
        raise HTTPException(404, "设计稿来源不存在")
    source.is_deleted = True
    source.deleted_at = datetime.now(timezone.utc)
    await db.commit()
    return {"ok": True}


# ==================== 设计画板(Frame) ====================

@router.get("/ui-design-frames")
async def list_design_frames(
    source_id: Optional[uuid.UUID] = None,
    only_latest: bool = True,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    stmt = select(UIDesignFrame).where(UIDesignFrame.is_deleted == False)
    if source_id:
        stmt = stmt.where(UIDesignFrame.source_id == source_id)
    if only_latest:
        stmt = stmt.where(UIDesignFrame.is_latest == True)
    rows = (await db.execute(stmt.order_by(UIDesignFrame.frame_name))).scalars().all()
    return [r.to_dict() for r in rows]


@router.get("/ui-design-frames/{frame_id}")
async def get_design_frame(
    frame_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    row = await db.get(UIDesignFrame, frame_id)
    if not row or row.is_deleted:
        raise HTTPException(404, "画板不存在")
    return row.to_dict()


@router.get("/ui-design-frames/{frame_id}/reference-image")
async def get_reference_image(
    frame_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_user_for_image),
):
    """storage/ 目录没有挂静态路由(跟 api_documents 的下载方式一致),这里单独开流式接口"""
    from fastapi.responses import FileResponse
    row = await db.get(UIDesignFrame, frame_id)
    if not row or not row.reference_image_path or not os.path.exists(row.reference_image_path):
        raise HTTPException(404, "参考图不存在")
    return FileResponse(row.reference_image_path, media_type="image/png")


@router.get("/ui-design-frames/{frame_id}/versions")
async def list_frame_versions(
    frame_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    row = await db.get(UIDesignFrame, frame_id)
    if not row:
        raise HTTPException(404, "画板不存在")
    stmt = select(UIDesignFrame).where(
        UIDesignFrame.source_id == row.source_id,
        UIDesignFrame.figma_node_id == row.figma_node_id,
        UIDesignFrame.is_deleted == False,
    ).order_by(UIDesignFrame.version.desc())
    rows = (await db.execute(stmt)).scalars().all()
    return [r.to_dict() for r in rows]


@router.get("/ui-design-frames/{frame_id}/theme-siblings")
async def list_theme_siblings(
    frame_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    row = await db.get(UIDesignFrame, frame_id)
    if not row or not row.theme_group_key:
        return []
    stmt = select(UIDesignFrame).where(
        UIDesignFrame.source_id == row.source_id,
        UIDesignFrame.theme_group_key == row.theme_group_key,
        UIDesignFrame.is_latest == True,
        UIDesignFrame.is_deleted == False,
    )
    rows = (await db.execute(stmt)).scalars().all()
    return [r.to_dict() for r in rows]


class ThemeUpdateRequest(BaseModel):
    theme_group_key: Optional[str] = None
    theme_label: Optional[str] = None


@router.put("/ui-design-frames/{frame_id}/theme")
async def update_frame_theme(
    frame_id: uuid.UUID,
    req: ThemeUpdateRequest,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(check_permission("ui:design:sync")),
):
    row = await db.get(UIDesignFrame, frame_id)
    if not row:
        raise HTTPException(404, "画板不存在")
    row.theme_group_key = req.theme_group_key
    row.theme_label = req.theme_label
    await db.commit()
    return row.to_dict()


# ==================== 容差规则模板 ====================

class ProfileCreate(BaseModel):
    name: str
    project_id: Optional[uuid.UUID] = None
    rules: dict
    is_default: bool = False


async def _ensure_default_profiles(db: AsyncSession):
    """
    公共模板一个都没有时，自动种入宽松/标准/严格三档，避免每个新环境都要手工建。
    已有模板时，检查是否缺少新增字段（如 unmatched_fail_ratio / overall_fail_ratio_threshold），
    有缺失则自动补全，保证算法优化后现有数据也能正确使用新逻辑。
    """
    # 字段补全映射：按模板名称找到对应 DEFAULT_PROFILES key
    _name_to_key = {"宽松": "loose", "标准": "standard", "严格": "strict"}
    _new_fields = ["unmatched_fail_ratio", "overall_fail_ratio_threshold", "visual_content", "divider_presence"]

    existing = (await db.execute(
        select(UIComparisonProfile).where(UIComparisonProfile.project_id.is_(None))
    )).scalars().all()

    if not existing:
        # 全新环境：种入默认三档
        for key, label in (("loose", "宽松"), ("standard", "标准"), ("strict", "严格")):
            db.add(UIComparisonProfile(name=label, project_id=None, rules=DEFAULT_PROFILES[key], is_default=(key == "standard")))
        await db.commit()
        return

    # 已有模板：补全缺失的新字段
    patched = False
    for profile in existing:
        profile_key = _name_to_key.get(profile.name)
        if not profile_key:
            continue
        defaults = DEFAULT_PROFILES[profile_key]
        rules = dict(profile.rules or {})
        changed = False
        for field_name in _new_fields:
            if field_name not in rules:
                rules[field_name] = defaults[field_name]
                changed = True
        if changed:
            from sqlalchemy import update as sa_update
            await db.execute(
                sa_update(UIComparisonProfile)
                .where(UIComparisonProfile.id == profile.id)
                .values(rules=rules)
            )
            patched = True
    if patched:
        await db.commit()


@router.get("/ui-comparison-profiles")
async def list_profiles(
    project_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    await _ensure_default_profiles(db)
    stmt = select(UIComparisonProfile).where(UIComparisonProfile.is_deleted == False)
    if project_id:
        stmt = stmt.where((UIComparisonProfile.project_id == project_id) | (UIComparisonProfile.project_id.is_(None)))
    rows = (await db.execute(stmt)).scalars().all()
    return [r.to_dict() for r in rows]


@router.post("/ui-comparison-profiles")
async def create_profile(
    req: ProfileCreate,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(check_permission("ui:comparison:profile:manage")),
):
    row = UIComparisonProfile(name=req.name, project_id=req.project_id, rules=req.rules, is_default=req.is_default)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row.to_dict()


@router.put("/ui-comparison-profiles/{profile_id}")
async def update_profile(
    profile_id: uuid.UUID,
    req: ProfileCreate,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(check_permission("ui:comparison:profile:manage")),
):
    row = await db.get(UIComparisonProfile, profile_id)
    if not row:
        raise HTTPException(404, "容差规则模板不存在")
    row.name, row.rules, row.is_default = req.name, req.rules, req.is_default
    await db.commit()
    return row.to_dict()


@router.delete("/ui-comparison-profiles/{profile_id}")
async def delete_profile(
    profile_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(check_permission("ui:comparison:profile:manage")),
):
    row = await db.get(UIComparisonProfile, profile_id)
    if not row:
        raise HTTPException(404, "容差规则模板不存在")
    row.is_deleted = True
    await db.commit()
    return {"ok": True}


# ==================== 比对测试(保存复用) ====================

class TestCreate(BaseModel):
    name: str
    description: Optional[str] = None
    design_frame_id: uuid.UUID
    frame_version_locked: bool = False
    profile_id: uuid.UUID
    source_type: str = "manual_upload"
    ui_scenario_id: Optional[uuid.UUID] = None
    scale_mode: str = "auto"
    scale_value: Optional[float] = None
    design_region: Optional[dict] = None
    actual_region: Optional[dict] = None


@router.post("/ui-comparison-tests")
async def create_test(
    req: TestCreate,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(check_permission("ui:comparison:run")),
):
    row = UIComparisonTest(**req.model_dump(), created_by_id=user.id, updated_by_id=user.id)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row.to_dict()


@router.get("/ui-comparison-tests")
async def list_tests(
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    stmt = select(UIComparisonTest).where(UIComparisonTest.is_deleted == False).order_by(UIComparisonTest.updated_at.desc())
    rows = (await db.execute(stmt)).scalars().all()
    return [r.to_dict() for r in rows]


@router.get("/ui-comparison-tests/{test_id}")
async def get_test(
    test_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    row = await db.get(UIComparisonTest, test_id)
    if not row or row.is_deleted:
        raise HTTPException(404, "比对测试不存在")
    return row.to_dict()


@router.put("/ui-comparison-tests/{test_id}")
async def update_test(
    test_id: uuid.UUID,
    req: TestCreate,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(check_permission("ui:comparison:run")),
):
    row = await db.get(UIComparisonTest, test_id)
    if not row or row.is_deleted:
        raise HTTPException(404, "比对测试不存在")
    for k, v in req.model_dump().items():
        setattr(row, k, v)
    row.updated_by_id = user.id
    await db.commit()
    return row.to_dict()


@router.delete("/ui-comparison-tests/{test_id}")
async def delete_test(
    test_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(check_permission("ui:comparison:run")),
):
    row = await db.get(UIComparisonTest, test_id)
    if not row:
        raise HTTPException(404, "比对测试不存在")
    row.is_deleted = True
    row.deleted_at = datetime.now(timezone.utc)
    await db.commit()
    return {"ok": True}


@router.post("/ui-comparison-tests/{test_id}/run")
async def run_saved_test(
    test_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(check_permission("ui:comparison:run")),
):
    test = await db.get(UIComparisonTest, test_id)
    if not test or test.is_deleted:
        raise HTTPException(404, "比对测试不存在")
    if test.source_type != "ui_scenario" or not test.ui_scenario_id:
        raise HTTPException(400, "重跑仅支持「关联UI场景」类型的比对测试，手动上传截图的测试请在工作台重新发起")
    # TODO(待实现 - 模式A/DOM精确比对): 见 _resolve_scenario_screenshot 的说明，
    # UI 场景执行引擎还没做，这条路径实际上走不通，这里直接快速失败，不要排队一个后台任务
    # 最后才在 execution 里报错，让用户白等。
    raise HTTPException(400, "「关联 UI 场景」功能暂未实现（依赖的 UI 场景执行引擎还在开发中），暂时无法重跑此类测试")

    execution = UIComparisonExecution(
        test_id=test.id, design_frame_id=test.design_frame_id, status="pending",
        comparison_mode="dom", trigger_type="manual",
        design_region=test.design_region, actual_region=test.actual_region,
        summary={},
    )
    db.add(execution)
    await db.commit()
    await db.refresh(execution)

    background_tasks.add_task(
        _run_comparison_task, str(execution.id), str(test.design_frame_id),
        None, str(test.ui_scenario_id), str(test.profile_id), test.scale_mode, test.scale_value,
        test.design_region, test.actual_region,
    )
    return {"execution_id": str(execution.id), "status": "pending"}


# ==================== 一次性比对(工作台) ====================

async def _resolve_scenario_screenshot(db: AsyncSession, scenario_id: str) -> tuple[Optional[str], Optional[list]]:
    """
    TODO(待实现 - 模式A/DOM精确比对): 找该场景最近一次执行里最后一个 screenshot 类型 UI 步骤的
    截图 + 附带的 DOM 快照(.dom.json)。

    现状：「关联 UI 场景」这个截图来源目前是空壳，故意先不实现——UI 场景执行引擎本身
    (hybrid_engine.py) 还在开发中，还没有把截图路径系统性地写回 StepExecution.response_data，
    没有可靠的数据源可查。等 UI 场景执行引擎那边把执行结果的存储方式定下来之后，再回来在这里
    补上真实查询逻辑（预期：按 scenario_id 找最近一次 ScenarioExecution → 里面 UI_ACTION
    类型步骤的 screenshot 路径 + browser.py capture_ui_comparison_snapshot() 产出的
    同名 .dom.json）。当前调用方(quick-run)会拿到 (None, None) 后返回明确的"暂未实现"提示，
    不会假装能查到数据、也不会返回一个查不到东西的假 404。
    """
    return None, None


class QuickRunResponse(BaseModel):
    execution_id: str
    status: str


@router.post("/ui-comparison/quick-run", response_model=QuickRunResponse)
async def quick_run(
    background_tasks: BackgroundTasks,
    design_frame_id: uuid.UUID = Form(...),
    profile_id: uuid.UUID = Form(...),
    scale_mode: str = Form("auto"),
    scale_value: Optional[float] = Form(None),
    design_region: Optional[str] = Form(None, description="JSON字符串: {x,y,width,height}"),
    actual_region: Optional[str] = Form(None),
    ui_scenario_id: Optional[uuid.UUID] = Form(None),
    name: Optional[str] = Form(None, description="比对名称,不填前端按画板名+时间兜底显示"),
    compare_engine: str = Form("algorithm", description="algorithm: 传统算法比对; ai_direct: 大模型直接比对"),
    model_id: Optional[uuid.UUID] = Form(None),
    prompt_id: Optional[uuid.UUID] = Form(None),
    file: Optional[UploadFile] = File(None),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(check_permission("ui:comparison:run")),
):
    region_a = json.loads(design_region) if design_region else None
    region_b = json.loads(actual_region) if actual_region else None

    frame = await db.get(UIDesignFrame, design_frame_id)
    if not frame or frame.is_deleted:
        raise HTTPException(404, "设计稿画板不存在")

    screenshot_path = None
    comparison_mode = "ai_direct" if compare_engine == "ai_direct" else "visual"
    dom_snapshot = None

    if ui_scenario_id:
        screenshot_path, dom_snapshot = await _resolve_scenario_screenshot(db, str(ui_scenario_id))
        if not screenshot_path:
            raise HTTPException(400, "「关联 UI 场景」功能暂未实现（依赖的 UI 场景执行引擎还在开发中），请改用手动上传截图")
        if compare_engine != "ai_direct":
            comparison_mode = "dom" if dom_snapshot else "visual"
    elif file:
        ext = os.path.splitext(file.filename or "")[1].lower() or ".png"
        screenshot_path = os.path.join(SCREENSHOT_DIR, f"{uuid.uuid4()}{ext}")
        content = await file.read()
        with open(screenshot_path, "wb") as f:
            f.write(content)
    else:
        raise HTTPException(400, "请上传截图，或选择关联的 UI 场景")

    execution = UIComparisonExecution(
        name=name, design_frame_id=frame.id, profile_id=profile_id, status="pending", comparison_mode=comparison_mode,
        actual_screenshot_path=screenshot_path, actual_dom_snapshot=dom_snapshot,
        design_region=region_a, actual_region=region_b, trigger_type="manual", summary={},
    )
    db.add(execution)
    await db.commit()
    await db.refresh(execution)

    if compare_engine == "ai_direct":
        background_tasks.add_task(
            _run_ai_direct_comparison_task,
            str(execution.id),
            str(model_id) if model_id else None,
            str(prompt_id) if prompt_id else None,
        )
    else:
        background_tasks.add_task(
            _run_comparison_task_direct, str(execution.id), str(profile_id),
            scale_mode, scale_value,
        )
    return QuickRunResponse(execution_id=str(execution.id), status="pending")


async def _run_comparison_task_direct(execution_id: str, profile_id: str, scale_mode: str, scale_value: Optional[float]):
    """quick-run 用：execution 行里已经有截图路径/DOM快照了，直接读出来跑比对引擎"""
    async with async_session_factory() as db:
        execution = await db.get(UIComparisonExecution, uuid.UUID(execution_id))
        if not execution:
            return
        execution.status = "running"
        await db.commit()

        t0 = time.time()
        try:
            frame = await db.get(UIDesignFrame, execution.design_frame_id)
            profile = await db.get(UIComparisonProfile, uuid.UUID(profile_id))
            rules = profile.rules if profile else DEFAULT_PROFILES["standard"]

            scale = scale_value if (scale_mode == "manual" and scale_value) else 1.0
            scale_y = None
            if scale_mode == "auto" and execution.comparison_mode == "visual":
                import cv2
                img = cv2.imread(execution.actual_screenshot_path)
                if img is not None and frame.design_width:
                    scale = img.shape[1] / frame.design_width
                    # P0-1: 之前 Y 轴换算一直复用宽度算出来的 scale，如果用户截图跟设计稿
                    # 画板宽高比对不上（手动截图很常见），Y 轴坐标会系统性跑偏。这里单独
                    # 按高度算一份 scale_y，两者差异较大时打日志方便定位，不阻断执行。
                    if frame.design_height:
                        scale_y = img.shape[0] / frame.design_height
                        if scale_y and abs(scale_y - scale) / scale > 0.05:
                            logger.warning(
                                "截图与设计稿画板宽高比不匹配 (execution_id=%s name=%s): "
                                "scale_x=%.4f scale_y=%.4f 相差%.1f%%，Y轴坐标可能存在系统性偏移",
                                execution_id, execution.name, scale, scale_y,
                                abs(scale_y - scale) / scale * 100,
                            )

            if execution.comparison_mode == "dom" and execution.actual_dom_snapshot:
                actual_elements = execution.actual_dom_snapshot.get("elements", [])
                is_visual = False
            else:
                actual_elements = ocr_cv.build_visual_elements(execution.actual_screenshot_path)
                is_visual = True

            # design_scale 独立于是否框选了 design_region 计算：修复 M3 需要用它把设计节点
            # bbox 换算回参考图像素坐标去裁剪提取 ORB 描述子，未框选区域时同样需要这个比例。
            design_scale = 1.0
            if frame.reference_image_path and os.path.exists(frame.reference_image_path):
                import cv2
                ref_img = cv2.imread(frame.reference_image_path)
                if ref_img is not None and frame.design_width:
                    design_scale = ref_img.shape[1] / frame.design_width

            design_region = None
            if execution.design_region:
                if design_scale > 0:
                    design_region = {
                        "x": execution.design_region.get("x", 0) / design_scale,
                        "y": execution.design_region.get("y", 0) / design_scale,
                        "width": execution.design_region.get("width", 0) / design_scale,
                        "height": execution.design_region.get("height", 0) / design_scale,
                    }
                else:
                    design_region = execution.design_region

            result = engine.run_comparison(
                design_layer_tree=frame.layer_tree,
                design_frame_origin=(frame.layer_tree.get("absoluteBoundingBox", {}).get("x", 0),
                                      frame.layer_tree.get("absoluteBoundingBox", {}).get("y", 0)),
                design_frame_size=(frame.design_width, frame.design_height),
                actual_elements=actual_elements,
                rules=rules,
                scale=scale,
                scale_y=scale_y,
                design_region=design_region,
                actual_region=execution.actual_region,
                is_visual_mode=is_visual,
                design_reference_image_path=frame.reference_image_path,
                design_image_scale=design_scale,
                actual_screenshot_path=execution.actual_screenshot_path,
            )

            overall_similarity = None
            if frame.reference_image_path and execution.actual_screenshot_path:
                try:
                    from app.services.ui_comparison.scorer import compute_ssim
                    overall_similarity = compute_ssim(
                        frame.reference_image_path, execution.actual_screenshot_path,
                        execution.design_region, execution.actual_region,
                    )
                except Exception:
                    overall_similarity = None

            for p in result["points"]:
                db.add(UIComparisonPoint(execution_id=execution.id, **p))

            execution.status = result["overall_verdict"]
            execution.summary = result["summary"]
            execution.overall_similarity = overall_similarity
            execution.duration_ms = int((time.time() - t0) * 1000)
            await db.commit()
        except Exception as e:
            logger.exception(f"UI 比对执行失败: execution_id={execution_id}")
            await db.rollback()
            execution = await db.get(UIComparisonExecution, uuid.UUID(execution_id))
            if execution:
                execution.status = "error"
                execution.error_message = (str(e) or f"{type(e).__name__}(无详细信息，请看后端日志)")[:1000]
                execution.duration_ms = int((time.time() - t0) * 1000)
                await db.commit()


async def _run_ai_direct_comparison_task(
    execution_id: str, model_id: Optional[str], prompt_id: Optional[str],
):
    """大模型直接 UI 比对（绕过传统算法比对）"""
    async with async_session_factory() as db:
        execution = await db.get(UIComparisonExecution, uuid.UUID(execution_id))
        if not execution:
            return
        execution.status = "running"
        execution.ai_analysis_status = "running"
        await db.commit()

        t0 = time.time()
        try:
            frame = await db.get(UIDesignFrame, execution.design_frame_id)
            if not frame or not frame.reference_image_path or not os.path.exists(frame.reference_image_path):
                raise RuntimeError("设计稿参考图不存在，无法进行大模型直接对比")
            if not execution.actual_screenshot_path or not os.path.exists(execution.actual_screenshot_path):
                raise RuntimeError("实际截图文件不存在，无法进行大模型直接对比")

            import cv2
            design_img = cv2.imread(frame.reference_image_path)
            actual_img = cv2.imread(execution.actual_screenshot_path)

            if execution.design_region and design_img is not None:
                r = execution.design_region
                d_scale = (design_img.shape[1] / frame.design_width) if frame.design_width else 1.0
                design_b64 = _crop_and_encode(
                    design_img,
                    r.get("x", 0) * d_scale,
                    r.get("y", 0) * d_scale,
                    r.get("width", 0) * d_scale,
                    r.get("height", 0) * d_scale,
                )
            else:
                design_b64 = _encode_image_base64(frame.reference_image_path)

            if execution.actual_region and actual_img is not None:
                r = execution.actual_region
                actual_b64 = _crop_and_encode(
                    actual_img,
                    r.get("x", 0),
                    r.get("y", 0),
                    r.get("width", 0),
                    r.get("height", 0),
                )
            else:
                actual_b64 = _encode_image_base64(execution.actual_screenshot_path)

            if not design_b64 or not actual_b64:
                raise RuntimeError("图像文件读取或编码失败，无法完成大模型对比")

            prompt_text = (
                "你是一个资深 UI/UX 视觉走查专家。附带两张图：\n"
                "- 第一张图：设计稿参考图（Expected / Reference Design）\n"
                "- 第二张图：被测 App / Web 的实际还原截图（Actual Screenshot）\n\n"
                "请你绕过任何传统识别算法，直接从视觉与用户体验角度，将【实际截图】与【设计稿参考图】进行全方位的视觉比对走查。\n\n"
                "对比要点：\n"
                "1. 界面元素存在性（组件、图标、按钮、文本是否有遗漏或多余）\n"
                "2. 文本文案一致性（标题、标签、说明文案是否拼写错误、断行错误或内容不符）\n"
                "3. 布局与对齐（整体排版、内边距、间距、相对位置是否明显错位）\n"
                "4. 视觉风格与颜色（主要配色、按钮形态、图标视觉样式是否一致）\n\n"
                "请只输出一个合法 JSON 对象（不要包含任何 Markdown 代码块包裹或解释性文字），结构如下：\n"
                "{\n"
                '  "overall_verdict": "passed" | "warning" | "failed",\n'
                '  "overall_summary": "自然语言总结比对结论（200字以内），说明视觉还原度及核心差异项",\n'
                '  "issues": [\n'
                "    {\n"
                '      "layer_name": "相关元素/图层说明",\n'
                '      "point_type": "text/position/size/color/missing_element/extra_element",\n'
                '      "description": "具体的差异问题说明（30字以内）",\n'
                '      "verdict": "warning" | "failed"\n'
                "    }\n"
                "  ]\n"
                "}\n"
                '若实际截图与设计稿完全符合，overall_verdict 返回 "passed"，issues 数组返回空列表 []。'
            )

            if prompt_id:
                custom_prompt = await _resolve_ai_analysis_prompt(prompt_id)
                if custom_prompt:
                    prompt_text = custom_prompt
            else:
                from app.modules.config_center.settings_api import get_default_prompt_by_type
                p = await get_default_prompt_by_type("ui_comparison_direct_vlm")
                if p and p.get("content"):
                    prompt_text = p["content"]

            content_blocks = [
                {"type": "text", "text": prompt_text},
                {"type": "text", "text": "【设计稿参考图】"},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{design_b64}"}},
                {"type": "text", "text": "【实际截图】"},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{actual_b64}"}},
            ]

            llm = await _resolve_vision_llm(model_id)
            resp = await llm.generate(
                messages=[{"role": "user", "content": content_blocks}],
                temperature=0.2,
                max_tokens=4096,
            )

            parsed = _extract_json_object(resp.content)
            issues = (parsed.get("issues") or []) if parsed else []
            summary = (parsed.get("overall_summary") or resp.content or "") if parsed else (resp.content or "")
            overall_verdict = (parsed.get("overall_verdict") or "warning") if parsed else "warning"
            if overall_verdict not in ("passed", "warning", "failed"):
                overall_verdict = "warning"

            passed_count = 0 if issues else 1
            warning_count = sum(1 for item in issues if item.get("verdict") == "warning")
            failed_count = sum(1 for item in issues if item.get("verdict") == "failed")
            if not issues and overall_verdict == "passed":
                passed_count = 1

            for issue in issues:
                db.add(UIComparisonPoint(
                    execution_id=execution.id,
                    design_layer_id=None,
                    design_layer_name=(issue.get("layer_name") or issue.get("description") or "大模型差异判定")[:190],
                    point_type=(issue.get("point_type") or "ai_visual_issue")[:20],
                    expected_value=None,
                    actual_value={"description": issue.get("description")},
                    diff_value=None,
                    is_estimated=True,
                    verdict=issue.get("verdict") if issue.get("verdict") in ("warning", "failed") else "warning",
                    ai_verdict=issue.get("verdict"),
                    ai_reason=(issue.get("description") or "")[:200],
                ))

            execution.status = overall_verdict
            execution.summary = {"passed": passed_count, "warning": warning_count, "failed": failed_count}
            execution.ai_analysis = summary
            execution.ai_corrected_status = overall_verdict
            execution.ai_analysis_status = "completed"
            execution.duration_ms = int((time.time() - t0) * 1000)
            await db.commit()

        except Exception as e:
            logger.exception(f"大模型直接 UI 比对执行失败: execution_id={execution_id}")
            await db.rollback()
            execution = await db.get(UIComparisonExecution, uuid.UUID(execution_id))
            if execution:
                execution.status = "error"
                execution.error_message = (str(e) or f"{type(e).__name__}(无详细信息，请看后端日志)")[:1000]
                execution.ai_analysis_status = "failed"
                execution.ai_analysis = f"大模型比对失败: {str(e) or type(e).__name__}"
                execution.duration_ms = int((time.time() - t0) * 1000)
                await db.commit()


async def _run_comparison_task(execution_id, design_frame_id, screenshot_path, ui_scenario_id, profile_id, scale_mode, scale_value, design_region, actual_region):
    """保存测试重跑用：先解析场景最新截图，再复用 _run_comparison_task_direct 的比对逻辑"""
    async with async_session_factory() as db:
        execution = await db.get(UIComparisonExecution, uuid.UUID(execution_id))
        if not execution:
            return
        path, dom_snapshot = await _resolve_scenario_screenshot(db, ui_scenario_id)
        if not path:
            execution.status = "error"
            execution.error_message = "未找到该场景最近一次执行的截图"
            await db.commit()
            return
        execution.actual_screenshot_path = path
        execution.actual_dom_snapshot = dom_snapshot
        execution.comparison_mode = "dom" if dom_snapshot else "visual"
        await db.commit()
    await _run_comparison_task_direct(execution_id, profile_id, scale_mode, scale_value)


@router.post("/ui-comparison-executions/{execution_id}/save-as-test")
async def save_as_test(
    execution_id: uuid.UUID,
    name: str = Form(...),
    description: Optional[str] = Form(None),
    profile_id: uuid.UUID = Form(...),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(check_permission("ui:comparison:run")),
):
    execution = await db.get(UIComparisonExecution, execution_id)
    if not execution:
        raise HTTPException(404, "执行记录不存在")
    test = UIComparisonTest(
        name=name, description=description, design_frame_id=execution.design_frame_id,
        profile_id=profile_id, source_type="manual_upload",
        design_region=execution.design_region, actual_region=execution.actual_region,
        created_by_id=user.id, updated_by_id=user.id,
    )
    db.add(test)
    execution.test_id = test.id
    await db.commit()
    await db.refresh(test)
    return test.to_dict()


# ==================== 执行记录 ====================

@router.get("/ui-comparison-executions")
async def list_executions(
    status: Optional[str] = None,
    test_id: Optional[uuid.UUID] = None,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    stmt = select(UIComparisonExecution)
    if status:
        stmt = stmt.where(UIComparisonExecution.status == status)
    if test_id:
        stmt = stmt.where(UIComparisonExecution.test_id == test_id)
    rows = (await db.execute(stmt.order_by(UIComparisonExecution.created_at.desc()))).scalars().all()
    return [r.to_dict() for r in rows]


@router.get("/ui-comparison-executions/{execution_id}")
async def get_execution(
    execution_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    row = await db.get(UIComparisonExecution, execution_id)
    if not row:
        raise HTTPException(404, "执行记录不存在")
    return row.to_dict()


@router.get("/ui-comparison-executions/{execution_id}/screenshot")
async def get_execution_screenshot(
    execution_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_user_for_image),
):
    from fastapi.responses import FileResponse
    row = await db.get(UIComparisonExecution, execution_id)
    if not row or not row.actual_screenshot_path or not os.path.exists(row.actual_screenshot_path):
        raise HTTPException(404, "截图不存在")
    return FileResponse(row.actual_screenshot_path, media_type="image/png")


@router.get("/ui-comparison-executions/{execution_id}/points")
async def list_points(
    execution_id: uuid.UUID,
    verdict: Optional[str] = None,
    is_estimated: Optional[bool] = None,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    stmt = select(UIComparisonPoint).where(UIComparisonPoint.execution_id == execution_id)
    if verdict:
        stmt = stmt.where(UIComparisonPoint.verdict == verdict)
    if is_estimated is not None:
        stmt = stmt.where(UIComparisonPoint.is_estimated == is_estimated)
    rows = (await db.execute(stmt)).scalars().all()
    return [r.to_dict() for r in rows]


def _draw_dashed_rect(img: Any, pt1: tuple, pt2: tuple, color: tuple, dash_len: int = 8, thickness: int = 2) -> None:
    """OpenCV 没有现成的虚线矩形，手动画四条虚线边——用来标"设计稿有、实际截图里完全
    没找到"的缺失元素，故意跟失败(红实线)/警告(黄实线)的样式区分开，一眼能看出是
    "缺元素"而不是"元素存在但有差异"。"""
    import cv2
    x1, y1 = pt1
    x2, y2 = pt2

    def _dashed_line(p1, p2):
        dist = ((p2[0] - p1[0]) ** 2 + (p2[1] - p1[1]) ** 2) ** 0.5
        if dist < 1:
            return
        n = max(1, int(dist / dash_len))
        for i in range(0, n, 2):
            sx = p1[0] + (p2[0] - p1[0]) * i / n
            sy = p1[1] + (p2[1] - p1[1]) * i / n
            ex = p1[0] + (p2[0] - p1[0]) * min(i + 1, n) / n
            ey = p1[1] + (p2[1] - p1[1]) * min(i + 1, n) / n
            cv2.line(img, (int(sx), int(sy)), (int(ex), int(ey)), color, thickness)

    _dashed_line((x1, y1), (x2, y1))
    _dashed_line((x2, y1), (x2, y2))
    _dashed_line((x2, y2), (x1, y2))
    _dashed_line((x1, y2), (x1, y1))


@router.get("/ui-comparison-executions/{execution_id}/overlay-image")
async def overlay_image(
    execution_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_user_for_image),
):
    """
    实际截图上叠加标注失败/警告测试点，返回合成后的 PNG：红实线=failed，黄实线=warning，
    紫虚线=设计稿有但实际截图里完全没找到的缺失元素(仅非文字类未匹配点，坐标从
    expected_value 换算而来)。
    """
    from fastapi.responses import FileResponse
    import cv2

    execution = await db.get(UIComparisonExecution, execution_id)
    if not execution or not execution.actual_screenshot_path:
        raise HTTPException(404, "执行记录不存在或没有截图")
    points = (await db.execute(
        select(UIComparisonPoint).where(
            UIComparisonPoint.execution_id == execution_id,
            UIComparisonPoint.verdict.in_(["warning", "failed"]),
        )
    )).scalars().all()

    img = cv2.imread(execution.actual_screenshot_path)
    if img is None:
        raise HTTPException(404, "截图文件读取失败")

    # 修复坐标系不匹配问题：UIComparisonPoint.actual_value 里的 x/y/width/height 是
    # matcher.flatten_actual_elements 换算过的"设计单位"坐标(视觉模式下除过 scale 缩回设计
    # 单位量纲，见 engine.run_comparison 里 a.x/a.y 的来源)，不是截图本身的像素坐标。之前这里
    # 直接拿去画框，导致标注框整体往左上偏移(偏移比例=scale)，页面越靠下的元素偏差越明显——
    # 这正是"图标区域已经判定 failed，叠加高亮里却完全看不到框"的原因。这里换算回像素坐标再画。
    # P0-1 同款修复：x/y 分开算 scale——之前跟 engine.py 里独立的一份计算逻辑，只按宽度算
    # scale、Y轴复用同一个比例，截图跟设计稿画板宽高比不一致时标注框会整体纵向偏移。
    # 注：只能还原 scale_mode=auto 时的 scale(截图像素宽度/设计宽度，也是绝大多数场景的默认值)；
    # manual 模式下用户如果填了自定义 scale_value，这个值没有持久化到 execution 上，这里无法
    # 反推，会退化成 auto 公式——是已知的精度上限，要完全解决需要把 scale 落库。
    scale, scale_y = 1.0, 1.0
    if execution.comparison_mode == "visual":
        frame = await db.get(UIDesignFrame, execution.design_frame_id)
        if frame and frame.design_width and img.shape[1]:
            scale = img.shape[1] / frame.design_width
        if frame and frame.design_height and img.shape[0]:
            scale_y = img.shape[0] / frame.design_height
    aox = execution.actual_region.get("x", 0) if execution.actual_region else 0
    aoy = execution.actual_region.get("y", 0) if execution.actual_region else 0

    for p in points:
        av = p.actual_value or {}
        x, y = av.get("x"), av.get("y")
        if x is not None and y is not None:
            px = x * scale + aox
            py = y * scale_y + aoy
            w = (av.get("width", 40) or 40) * scale
            h = (av.get("height", 20) or 20) * scale_y
            color = (0, 0, 255) if p.verdict == "failed" else (0, 200, 255)
            cv2.rectangle(img, (int(px), int(py)), (int(px + w), int(py + h)), color, 2)
            continue

        # 未匹配的设计节点(actual_value 为空，比如设计稿里有这个按钮但实际截图里完全没
        # 找到)：之前直接跳过，这类最严重的"元素缺失"缺陷在叠加高亮视图里完全看不见。
        # expected_value 跟 actual_value 是同一套"设计单位"坐标系(matcher/engine 统一
        # 换算过)，可以用同样的公式换算到截图像素坐标，画一个虚线框标出"这里应该有个
        # 东西但没找到"。文字类未匹配点的 expected_value 只有 {"text":...}没有坐标
        # (见 engine.py 的未匹配分支)，画不出框，跳过。
        ev = p.expected_value or {}
        ex, ey, ew, eh = ev.get("x"), ev.get("y"), ev.get("width"), ev.get("height")
        if ex is None or ey is None or ew is None or eh is None:
            continue
        px, py = ex * scale + aox, ey * scale_y + aoy
        w, h = ew * scale, eh * scale_y
        _draw_dashed_rect(img, (int(px), int(py)), (int(px + w), int(py + h)), (255, 0, 200))

    out_path = os.path.join(SCREENSHOT_DIR, f"overlay_{execution_id}.png")
    cv2.imwrite(out_path, img)
    return FileResponse(out_path, media_type="image/png")


# ==================== AI 分析矫正 ====================
# 算法(matcher+scorer)本身的精度是有天花板的,尤其视觉模式(OCR/CV)天然存在识别误差,
# 会把"实际上没问题"的地方判成失败/警告。这里加一层 AI 视觉复核:把设计参考图+实际截图
# 连同算法标出来的每个失败/警告点一起丢给视觉大模型,让它结合两张图人工判断式地复核——
# 是真的界面问题,还是算法测量误差导致的误判。不覆盖算法原始 verdict(可追溯),而是在每个
# 测试点上叠加一层 ai_verdict/ai_reason,整体再给一份 ai_corrected_status + 自然语言报告。

_AI_ANALYSIS_FALLBACK_PROMPT = """你是一个资深 UI 视觉走查专家。附带两张图：第一张是设计稿参考图，第二张是被测 App 的实际截图。
下面是自动化算法通过图像识别（OCR文字识别+图像轮廓检测）比对出来的一批"疑似有问题"的测试点，
但这套算法本身识别精度有限，经常把"实际上肉眼看起来没问题"的地方误判成失败——你的任务是结合两张图,
对每一条测试点做一次人工复核式的判断，识别出哪些是算法的误判、哪些是真实存在的界面问题。

测试点列表（JSON）：
{points_json}

请只输出一个 JSON 对象（不要有其它文字/markdown代码块标记，不要客套话），格式：
{{
  "overall_summary": "自然语言总结，控制在200字以内，说清楚哪些是真问题、哪些是算法误判，给出结论性意见",
  "overall_verdict": "passed 或 warning 或 failed（复核后的整体结论）",
  "corrections": [
    {{"point_id": "测试点id(照抄输入里的id)", "ai_verdict": "passed/warning/failed", "reason": "复核理由,20字以内,越短越好"}}
  ]
}}
corrections 数组要覆盖输入列表里的每一个 point_id，reason 务必简短（这一点很重要，输出长度有限制，reason 啰嗦会导致后面的 point_id 写不完、整个JSON被截断作废）。"""


class AIAnalyzeRequest(BaseModel):
    model_id: Optional[str] = None
    prompt_id: Optional[str] = None
    # 勾选自动复核用：True 时只裁剪每个可疑元素周边的小图发给大模型（省 token），
    # 不传/False 时维持原有整图发送行为（手动按钮走这条，完全不变）。
    roi_crop: Optional[bool] = False


def _encode_image_base64(path: str) -> Optional[str]:
    if not path or not os.path.exists(path):
        return None
    import base64
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode("ascii")


def _merge_bbox(points_group: list, attr: str) -> Optional[dict]:
    """
    P2: ROI裁剪用——把同一个 design_layer_id 分组下几个测试点的 expected_value/
    actual_value 合并成一个完整的 {x,y,width,height}。position 点只带 x/y（不带
    width/height，见 engine.py 的 points.append 逻辑），size 点只带 width/height，
    要合起来才有裁剪需要的完整框；extra_content 这类本身就带全 x/y/width/height 的
    直接一次命中。凑不齐四个字段就返回 None，调用方跳过这个组的图，只发文字描述。
    """
    merged: dict = {}
    for p in points_group:
        v = getattr(p, attr)
        if isinstance(v, dict):
            for k in ("x", "y", "width", "height"):
                if k not in merged and v.get(k) is not None:
                    merged[k] = v[k]
    return merged if all(k in merged for k in ("x", "y", "width", "height")) else None


def _crop_and_encode(img: Any, x: float, y: float, w: float, h: float) -> Optional[str]:
    """裁剪 + 编码成 PNG base64，复用 engine._crop_region 做越界裁剪，不重写一份。"""
    crop = engine._crop_region(img, x, y, w, h)
    if crop is None or crop.size == 0:
        return None
    import cv2
    import base64
    ok, buf = cv2.imencode(".png", crop)
    if not ok:
        return None
    return base64.b64encode(buf.tobytes()).decode("ascii")


def _compute_visual_scales(frame, execution) -> tuple[float, float, float, Optional[dict]]:
    """
    跟 _run_comparison_task_direct（790-823行附近）里的 scale/design_scale/design_region
    计算逻辑一致，这里为 ROI 裁剪单独算一遍（场景不同，没有共用的必要，见方案说明）。
    """
    scale, scale_y, design_scale = 1.0, 1.0, 1.0
    if execution.actual_screenshot_path and frame and frame.design_width:
        import cv2
        img = cv2.imread(execution.actual_screenshot_path)
        if img is not None:
            scale = img.shape[1] / frame.design_width
            if frame.design_height:
                scale_y = img.shape[0] / frame.design_height

    if frame and frame.reference_image_path and os.path.exists(frame.reference_image_path) and frame.design_width:
        import cv2
        ref_img = cv2.imread(frame.reference_image_path)
        if ref_img is not None:
            design_scale = ref_img.shape[1] / frame.design_width

    design_region = None
    if execution.design_region:
        if design_scale > 0:
            design_region = {
                "x": execution.design_region.get("x", 0) / design_scale,
                "y": execution.design_region.get("y", 0) / design_scale,
                "width": execution.design_region.get("width", 0) / design_scale,
                "height": execution.design_region.get("height", 0) / design_scale,
            }
        else:
            design_region = execution.design_region
    return scale, scale_y, design_scale, design_region


async def _resolve_vision_llm(model_id: Optional[str]):
    """
    支持 OpenAI 系及 ccr-proxy 网关的视觉模型。
    """
    from app.services.ai.generator import OpenAILLM, CcrProxyLLM
    from app.modules.config_center.settings_api import get_ai_model, get_default_ai_model

    if model_id:
        cfg = await get_ai_model(model_id)
    else:
        cfg = await get_default_ai_model()
    if not cfg:
        raise HTTPException(
            400,
            "没有选择AI模型，也没有配置默认的UI自动化模型（系统设置里没有模型被标为"
            "「UI自动化默认」）。请在页面上手动选择一个支持视觉的模型，不要依赖自动兜底——"
            "普通默认模型不一定支持传图片识别。",
        )
    provider_lower = (cfg.get("provider") or "").lower()
    if provider_lower == "gemini":
        raise HTTPException(400, "AI 分析矫正功能暂不支持 Gemini 模型(现有封装不支持传图片)，请选择 OpenAI 或 ccr-proxy 视觉模型")
    elif provider_lower == "ccr-proxy":
        return CcrProxyLLM(api_key=cfg["api_key"], model=cfg["model"], base_url=cfg.get("base_url"))
    return OpenAILLM(api_key=cfg["api_key"], model=cfg["model"], base_url=cfg.get("base_url"))


async def _resolve_ai_analysis_prompt(prompt_id: Optional[str]) -> str:
    from app.modules.config_center.settings_api import get_prompt, get_default_prompt_by_type
    if prompt_id:
        p = await get_prompt(prompt_id)
        if p:
            return p["content"]
    p = await get_default_prompt_by_type("ui_comparison_analysis")
    return p["content"] if p else _AI_ANALYSIS_FALLBACK_PROMPT


@router.post("/ui-comparison-executions/{execution_id}/ai-analyze")
async def trigger_ai_analysis(
    execution_id: uuid.UUID,
    req: AIAnalyzeRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(check_permission("ui:comparison:run")),
):
    execution = await db.get(UIComparisonExecution, execution_id)
    if not execution:
        raise HTTPException(404, "执行记录不存在")
    if not execution.actual_screenshot_path:
        raise HTTPException(400, "该执行记录没有截图，无法做 AI 视觉复核")
    if execution.status in ("pending", "running"):
        raise HTTPException(400, "比对本身还没跑完，等比对结果出来后再发起 AI 分析")
    # 提前校验一下模型选择(Gemini会在这里直接报错),不要等后台任务跑起来才发现选错了模型
    await _resolve_vision_llm(req.model_id)

    execution.ai_analysis_status = "running"
    await db.commit()
    background_tasks.add_task(_run_ai_analysis_task, str(execution_id), req.model_id, req.prompt_id, bool(req.roi_crop))
    return {"status": "running"}


@router.post("/ui-comparison-executions/{execution_id}/apply-ai-correction")
async def apply_ai_correction(
    execution_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(check_permission("ui:comparison:run")),
):
    """
    把 AI 复核结果真正"扶正"成正式结论:每个测试点用 ai_verdict(没有AI复核过的点用原始
    verdict兜底)重新计算整体 status/summary。不删除/覆盖原始算法 verdict(那份数据永远留在
    points表里,可追溯),只是让"最终报告"以AI矫正后的结论为准。
    """
    execution = await db.get(UIComparisonExecution, execution_id)
    if not execution:
        raise HTTPException(404, "执行记录不存在")
    if execution.ai_analysis_status != "completed":
        raise HTTPException(400, "AI 分析还没完成，无法应用矫正结果")

    points = (await db.execute(
        select(UIComparisonPoint).where(UIComparisonPoint.execution_id == execution_id)
    )).scalars().all()

    effective_verdicts = [(p.ai_verdict or p.verdict) for p in points]
    if any(v == "failed" for v in effective_verdicts):
        new_status = "failed"
    elif any(v == "warning" for v in effective_verdicts):
        new_status = "warning"
    else:
        new_status = "passed"

    execution.summary = {
        "total": len(points),
        "passed": sum(1 for v in effective_verdicts if v == "passed"),
        "warning": sum(1 for v in effective_verdicts if v == "warning"),
        "failed": sum(1 for v in effective_verdicts if v == "failed"),
        "unmatched_design_nodes": (execution.summary or {}).get("unmatched_design_nodes", 0),
    }
    execution.status = new_status
    execution.ai_correction_applied = True
    await db.commit()
    await db.refresh(execution)
    return execution.to_dict()


async def _run_ai_analysis_task(
    execution_id: str, model_id: Optional[str], prompt_id: Optional[str], roi_crop: bool = False,
):
    async with async_session_factory() as db:
        execution = await db.get(UIComparisonExecution, uuid.UUID(execution_id))
        if not execution:
            return
        try:
            frame = await db.get(UIDesignFrame, execution.design_frame_id)
            points = (await db.execute(
                select(UIComparisonPoint).where(
                    UIComparisonPoint.execution_id == execution.id,
                    UIComparisonPoint.verdict.in_(["warning", "failed"]),
                )
            )).scalars().all()

            if not points:
                execution.ai_analysis = "所有测试点算法判定均为通过，无需 AI 复核。"
                execution.ai_corrected_status = "passed"
                execution.ai_analysis_status = "completed"
                await db.commit()
                return

            # 只把"未通过"的点丢给AI复核(通过的没有争议,不需要占token去问)。
            # roi_crop=False(手动按钮,整图模式)：超过40条只取差值最大的前40条。
            # roi_crop=True(勾选自动触发,ROI裁剪模式)：按 design_layer_id 分组(没有
            # layer_id 的如 extra_content/unmatched_ratio 各自单独成组)，每组取组内最大diff
            # 排序，累计 point 数够 40 条就停——按"组数"封顶实测过一次翻车：一个组常挂好几个
            # point_type(position+size+color...)，按组数封顶实际覆盖的point数比整图模式的
            # 40条上限还多，token 反而更贵，跟"ROI裁剪更省"的初衷背道而驰，已经改成按累计
            # point 总数封顶，才是跟整图模式对等的比较基准。
            # 每组最多两张裁剪小图，显式传 detail:low(见下方 image_url 的构造)——low档是
            # 固定成本、不切块，不会因为"小图被放大到768px再切块"反而比整图还贵。另外，之前
            # 每组图片前还完整复述了一遍该组所有point的expected/actual/diff(跟上面
            # points_json 里的数据完全重复)，这也是实测更贵的原因之一，已经去掉，只留一个
            # 能对上 points_json id 的引用标签。
            # 两种情况都是明确的截断,不是隐藏丢弃,报告里会说明只复核了差异最显著的一部分。
            capped = False
            original_count = len(points)
            roi_groups: list[list] = []

            if roi_crop:
                # 修复：之前按"组数"(15组)封顶，一个组常常挂好几个point_type(position+
                # size+color...)，实测同一批数据下 ROI 模式反而覆盖了比整图模式(40条point)
                # 更多的测试点、token 更贵，完全违背了"ROI裁剪更省"的初衷。改成按累计
                # point 总数封顶(同一个数量级 40 条)，才是真正跟整图模式对等的比较基准。
                groups: dict[str, list] = {}
                for p in points:
                    key = p.design_layer_id or f"__point__:{p.id}"
                    groups.setdefault(key, []).append(p)
                ordered_groups = sorted(
                    groups.values(), key=lambda g: max((p.diff_value or 0) for p in g), reverse=True,
                )
                roi_groups, covered = [], 0
                for g in ordered_groups:
                    if covered >= 40:
                        capped = True
                        break
                    roi_groups.append(g)
                    covered += len(g)
                points = [p for g in roi_groups for p in g]
            elif original_count > 40:
                points = sorted(points, key=lambda p: (p.diff_value or 0), reverse=True)[:40]
                capped = True

            points_payload = [
                {
                    "id": str(p.id),
                    "layer_name": p.design_layer_name,
                    "point_type": p.point_type,
                    "expected": p.expected_value,
                    "actual": p.actual_value,
                    "diff": p.diff_value,
                    "algorithm_verdict": p.verdict,
                    "is_estimated": p.is_estimated,
                }
                for p in points
            ]

            design_b64, actual_b64 = None, None
            roi_image_blocks: list[dict] = []
            if roi_crop:
                scale, scale_y, design_scale, design_region = _compute_visual_scales(frame, execution)
                dox = design_region.get("x", 0) if design_region else 0
                doy = design_region.get("y", 0) if design_region else 0
                aox = execution.actual_region.get("x", 0) if execution.actual_region else 0
                aoy = execution.actual_region.get("y", 0) if execution.actual_region else 0

                import cv2
                design_img = cv2.imread(frame.reference_image_path) if frame and frame.reference_image_path else None
                actual_img = cv2.imread(execution.actual_screenshot_path) if execution.actual_screenshot_path else None
                if actual_img is None:
                    raise RuntimeError("实际截图文件读取失败，无法做 AI 视觉复核")

                for g in roi_groups:
                    # 修复：这里之前把每个point的expected/actual/diff/verdict完整复述一遍，
                    # 而这些数据在上面 points_json 里已经全量给过了——同一份数据在prompt里
                    # 出现两次，是实测 ROI 模式反而比整图更贵的主要原因之一。现在只给一个
                    # 能对上 points_json 里 id 的引用标签，不重复搬运数值。
                    label = g[0].design_layer_name or "(未命名)"
                    point_ids = ", ".join(str(p.id) for p in g)
                    roi_image_blocks.append({
                        "type": "text",
                        "text": f"【元素: {label}，对应上面 points_json 里 id 为 [{point_ids}] 的测试点】",
                    })

                    ebox = _merge_bbox(g, "expected_value")
                    abox = _merge_bbox(g, "actual_value")
                    # 留 30% padding，方便AI看清元素周边的上下文，不是精确裁到边缘
                    if design_img is not None and ebox:
                        crop_b64 = _crop_and_encode(
                            design_img,
                            (ebox["x"] + dox - ebox["width"] * 0.3) * design_scale,
                            (ebox["y"] + doy - ebox["height"] * 0.3) * design_scale,
                            ebox["width"] * 1.6 * design_scale,
                            ebox["height"] * 1.6 * design_scale,
                        )
                        if crop_b64:
                            roi_image_blocks.append({"type": "text", "text": "设计稿局部:"})
                            # detail:low 很关键——不加的话默认走 "auto"，多数视觉模型对小图会
                            # 按"high"档处理：先放大到最短边768px，再按512x512切块计费，小图标
                            # 裁剪反而会被放大再切块，单张成本可能比想象的高很多。ROI裁剪本来
                            # 就是裁小图看局部,不需要高分辨率细节,low档固定成本(不切块),真正比
                            # 整图传输省token；只有意愿多花token换更高保真度时才需要不传这个参数。
                            roi_image_blocks.append({
                                "type": "image_url",
                                "image_url": {"url": f"data:image/png;base64,{crop_b64}", "detail": "low"},
                            })
                    if actual_img is not None and abox:
                        crop_b64 = _crop_and_encode(
                            actual_img,
                            abox["x"] * scale + aox - abox["width"] * scale * 0.3,
                            abox["y"] * scale_y + aoy - abox["height"] * scale_y * 0.3,
                            abox["width"] * scale * 1.6,
                            abox["height"] * scale_y * 1.6,
                        )
                        if crop_b64:
                            roi_image_blocks.append({"type": "text", "text": "实际截图局部:"})
                            roi_image_blocks.append({
                                "type": "image_url",
                                "image_url": {"url": f"data:image/png;base64,{crop_b64}", "detail": "low"},
                            })
            else:
                design_b64 = _encode_image_base64(frame.reference_image_path) if frame else None
                actual_b64 = _encode_image_base64(execution.actual_screenshot_path)
                if not actual_b64:
                    raise RuntimeError("实际截图文件读取失败，无法做 AI 视觉复核")

            prompt_template = await _resolve_ai_analysis_prompt(prompt_id)
            prompt_text = prompt_template.format(points_json=json.dumps(points_payload, ensure_ascii=False, indent=2)) \
                if "{points_json}" in prompt_template \
                else prompt_template + "\n\n测试点列表(JSON):\n" + json.dumps(points_payload, ensure_ascii=False, indent=2)
            if capped:
                prompt_text += f"\n\n注意:该执行记录共有 {original_count} 个未通过测试点,出于成本考虑只挑了差异最显著的 {len(points)} 条复核,不是全部。"

            content_blocks = [{"type": "text", "text": prompt_text}]
            if roi_crop:
                content_blocks.extend(roi_image_blocks)
            else:
                if design_b64:
                    content_blocks.append({"type": "text", "text": "【设计稿参考图】"})
                    content_blocks.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{design_b64}"}})
                content_blocks.append({"type": "text", "text": "【实际截图】"})
                content_blocks.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{actual_b64}"}})

            llm = await _resolve_vision_llm(model_id)
            resp = await llm.generate(
                messages=[{"role": "user", "content": content_blocks}],
                temperature=0.2,
                max_tokens=8192,  # 之前4096实测经常在corrections数组写到一半就被截断,JSON解析必然失败
            )

            # 真实 token 消耗——OpenAILLM.generate 已经把 API 返回的 usage 原样透传在
            # resp.usage 里，之前一直没人读，现在记下来+展示出来，才能真凭实据地对比
            # 整图模式 vs ROI裁剪模式到底谁更省，而不是凭感觉猜。
            usage = resp.usage or {}
            prompt_tokens, completion_tokens, total_tokens = (
                usage.get("prompt_tokens"), usage.get("completion_tokens"), usage.get("total_tokens"),
            )
            logger.info(
                "AI复核token消耗: execution_id=%s roi_crop=%s prompt_tokens=%s completion_tokens=%s total_tokens=%s",
                execution_id, roi_crop, prompt_tokens, completion_tokens, total_tokens,
            )
            token_note = (
                f"\n\n（本次AI复核消耗 {total_tokens} tokens：输入 {prompt_tokens} / 输出 {completion_tokens}；"
                f"模式：{'ROI裁剪(勾选自动复核)' if roi_crop else '整图(手动发起)'}）"
                if total_tokens is not None else ""
            )

            parsed = _extract_json_object(resp.content)
            corrections = (parsed.get("corrections") or []) if parsed else []
            summary = parsed.get("overall_summary") if parsed else None
            overall_verdict = parsed.get("overall_verdict") if parsed else None
            salvaged = False

            if not parsed or not corrections:
                # 完整JSON解析失败,大概率是输出被max_tokens截断导致JSON没写完整
                # (corrections数组写到一半戛然而止)。整份丢弃太可惜——response前面
                # 大部分内容其实是完整、有效的,尝试用正则把已经写完整的 correction
                # 对象一个个抠出来,能捞多少算多少,而不是"一个字符解析失败就整份作废"。
                salvaged_corrections = _salvage_corrections(resp.content)
                salvaged_summary = summary or _salvage_overall_summary(resp.content)
                if salvaged_corrections or salvaged_summary:
                    corrections = salvaged_corrections
                    summary = salvaged_summary
                    salvaged = True
                else:
                    execution.ai_analysis = "AI 返回内容未能按预期格式解析，原始回复：\n\n" + (resp.content or "") + token_note
                    execution.ai_analysis_status = "completed"
                    await db.commit()
                    return

            points_by_id = {str(p.id): p for p in points}
            applied = 0
            for correction in corrections:
                pid = correction.get("point_id")
                p = points_by_id.get(pid)
                if not p:
                    continue
                if correction.get("ai_verdict") in ("passed", "warning", "failed"):
                    p.ai_verdict = correction["ai_verdict"]
                    applied += 1
                p.ai_reason = correction.get("reason")

            final_summary = summary or ""
            if salvaged:
                final_summary += f"\n\n（注：AI 输出被截断，只成功解析出 {applied}/{len(points)} 条矫正结果，其余保留算法原始判定。）"
            final_summary += token_note
            execution.ai_analysis = final_summary
            execution.ai_corrected_status = overall_verdict if overall_verdict in ("passed", "warning", "failed") else None
            execution.ai_analysis_status = "completed"
            await db.commit()
        except Exception as e:
            logger.exception(f"AI 分析矫正失败: execution_id={execution_id}")
            await db.rollback()
            execution = await db.get(UIComparisonExecution, uuid.UUID(execution_id))
            if execution:
                execution.ai_analysis_status = "failed"
                execution.ai_analysis = f"AI 分析失败: {str(e) or type(e).__name__}"
                await db.commit()


def _extract_json_object(text: Optional[str]) -> Optional[dict]:
    """从模型回复里抠出第一个完整JSON对象;模型偶尔会不听话在JSON前后加几句废话或markdown代码块标记"""
    if not text:
        return None
    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start:i + 1])
                except Exception:
                    return None
    return None


def _salvage_corrections(text: Optional[str]) -> list[dict]:
    """
    整份 JSON 解析失败(通常是被 max_tokens 截断,corrections 数组写到一半戛然而止)时的
    兜底:用正则一个个抠出已经写完整的 {"point_id":..., "ai_verdict":..., "reason":...}
    对象,不要求三个字段的顺序,允许中间夹杂别的字段。截断点之后那个不完整的对象天然匹配
    不上正则,会被自然丢弃,不会解析出半个损坏的对象。
    """
    if not text:
        return []
    import re
    pattern = re.compile(
        r'\{\s*"point_id"\s*:\s*"([^"]*)"[^{}]*?"ai_verdict"\s*:\s*"(passed|warning|failed)"[^{}]*?(?:"reason"\s*:\s*"([^"]*)")?[^{}]*?\}'
        r'|\{\s*"ai_verdict"\s*:\s*"(passed|warning|failed)"[^{}]*?"point_id"\s*:\s*"([^"]*)"[^{}]*?(?:"reason"\s*:\s*"([^"]*)")?[^{}]*?\}'
    )
    results = []
    for m in pattern.finditer(text):
        if m.group(1):
            results.append({"point_id": m.group(1), "ai_verdict": m.group(2), "reason": m.group(3)})
        else:
            results.append({"point_id": m.group(5), "ai_verdict": m.group(4), "reason": m.group(6)})
    return results


def _salvage_overall_summary(text: Optional[str]) -> Optional[str]:
    """同上,单独抠 overall_summary 字段的值(哪怕后面的 corrections 数组整个截断丢了,
    这个字段通常在开头,大概率是完整的)"""
    if not text:
        return None
    import re
    m = re.search(r'"overall_summary"\s*:\s*"((?:[^"\\]|\\.)*)"', text)
    if not m:
        return None
    try:
        return json.loads(f'"{m.group(1)}"')
    except Exception:
        return m.group(1)
