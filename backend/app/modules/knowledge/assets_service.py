"""
知识库受控图片与附件存储服务（HMAC 时间桶签名 URL + 防 XSS SVG 清洗 + 跨空间防窃图校验 + 孤儿清理）

设计红线（方案 2.5 / 3.3.5 / 3.5）：
1. 严禁静态裸露：物理文件存入 `storage/knowledge/{tenant}/{sha2}/{sha}{ext}`，仅通过 HMAC 签名端点读取；
2. 2 小时时间桶对齐（总有效窗 4 小时）：同时间窗内签名 URL 恒定不变，100% 命中浏览器原生磁盘缓存；
3. 图片上传自动提取 `width`/`height`（防 CLS 布局抖动）与 `sha256` 秒传去重；
4. SVG 清洗：剔除 `<script>`、事件属性 `on*`、`javascript:` 与 `<foreignObject>`；
5. 跨空间引用 `asset_id` 必须前置校验操作人对源资产的合法读权限及源空间防外泄开关。
"""

from __future__ import annotations

import hashlib
import hmac
import html as html_lib
import io
import logging
import mimetypes
import os
import re
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from PIL import Image
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.user import User
from app.modules.knowledge.models import KbAsset, KbDocument, KbDocumentAsset, KbSpace
from app.modules.knowledge.permissions import can_admin, can_edit, resolve_space_role

logger = logging.getLogger(__name__)

STORAGE_ROOT = Path(os.environ.get("KB_STORAGE_DIR", "storage/knowledge")).resolve()
MAX_ASSET_BYTES = 50 * 1024 * 1024  # 50 MB
SPACE_STORAGE_QUOTA_BYTES = int(os.environ.get("KB_SPACE_QUOTA_BYTES", str(2 * 1024 * 1024 * 1024)))  # 2 GB
BUCKET_SECONDS = 7200  # 2 小时时间桶，总有效窗 4 小时

ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg"}
ALLOWED_ATTACHMENT_EXTS = {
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
    ".xml",
    ".zip",
    ".xmind",
    ".opml",
    ".mp4",
    ".webm",
    ".mov",
}
ALLOWED_EXTS = ALLOWED_IMAGE_EXTS | ALLOWED_ATTACHMENT_EXTS

_SVG_SCRIPT_RE = re.compile(r"<\s*(script|foreignObject|iframe|object|embed)\b[^>]*>.*?<\s*/\s*\1\s*>", re.I | re.S)
_SVG_SELF_CLOSING_BAD_RE = re.compile(r"<\s*(script|foreignObject|iframe|object|embed)\b[^>]*/\s*>", re.I)
_SVG_ON_ATTR_RE = re.compile(r"\s+on[a-z0-9_\-]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", re.I)
_SVG_DANGEROUS_URI_RE = re.compile(r"(javascript|vbscript|data\s*:\s*text/html)\s*:", re.I)
_ASSET_URL_RE = re.compile(r"/api/v1/knowledge/assets/([0-9a-fA-F\-]{36})(?:\?[^\s\"'<>)]*)?")
_SVG_BAD_TAGS = {"script", "foreignobject", "iframe", "object", "embed", "handler", "listener"}


def _local_tag(tag: str) -> str:
    return tag.split("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _is_dangerous_uri(val: str) -> bool:
    decoded = html_lib.unescape(val or "").strip().lower()
    compact = re.sub(r"[\x00-\x20]+", "", decoded)
    return compact.startswith(("javascript:", "vbscript:", "data:text/html", "data:application/xhtml"))


def sanitize_svg(data: bytes) -> bytes:
    """严格 XML 级 + 实体解编码 SVG 净化：剔除脚本/foreignObject/事件属性与危险 URI"""
    text = data.decode("utf-8", errors="ignore")
    try:
        root = ET.fromstring(text)

        def _clean(el: ET.Element) -> None:
            for child in list(el):
                if _local_tag(child.tag) in _SVG_BAD_TAGS:
                    el.remove(child)
                else:
                    _clean(child)
            for k in list(el.attrib.keys()):
                lk = _local_tag(k)
                v = el.attrib.get(k, "")
                if lk.startswith("on") or _is_dangerous_uri(v):
                    del el.attrib[k]

        _clean(root)
        cleaned = ET.tostring(root, encoding="unicode")
        # 再做一次正则兜底，防止 CDATA/注释绕过
        cleaned = _SVG_SCRIPT_RE.sub("", cleaned)
        cleaned = _SVG_SELF_CLOSING_BAD_RE.sub("", cleaned)
        cleaned = _SVG_ON_ATTR_RE.sub("", cleaned)
        cleaned = _SVG_DANGEROUS_URI_RE.sub("blocked:", cleaned)
        return cleaned.encode("utf-8")
    except Exception:
        # 非规范 XML 时回退严格清洗
        unescaped = html_lib.unescape(text)
        unescaped = _SVG_SCRIPT_RE.sub("", unescaped)
        unescaped = _SVG_SELF_CLOSING_BAD_RE.sub("", unescaped)
        unescaped = _SVG_ON_ATTR_RE.sub("", unescaped)
        unescaped = _SVG_DANGEROUS_URI_RE.sub("blocked:", unescaped)
        return unescaped.encode("utf-8")


def resign_asset_urls_in_text(text: str | None, tenant_id: uuid.UUID | str) -> str:
    """将正文中的 /api/v1/knowledge/assets/{id} 统一刷新为当前时间桶签名 URL（供外链分享防 4h 过期裂图）"""
    if not text:
        return ""

    def _repl(m: re.Match[str]) -> str:
        try:
            aid = uuid.UUID(m.group(1))
            return sign_asset_url(aid, tenant_id)
        except Exception:
            return m.group(0)

    return _ASSET_URL_RE.sub(_repl, text)


def build_thumbnail_bytes(fpath: Path, mime_type: str, max_width: int) -> tuple[bytes, str] | None:
    """对超过目标宽度的位图生成轻量缩略预览流（跳过 SVG/GIF/非位图）"""
    mt = (mime_type or "").lower()
    if not mt.startswith("image/") or "svg" in mt or "gif" in mt:
        return None
    try:
        with Image.open(fpath) as im:
            if im.width <= max_width:
                return None
            ratio = max_width / float(im.width)
            new_h = max(1, int(im.height * ratio))
            resized = im.resize((max_width, new_h), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            fmt = "PNG" if "png" in mt else ("WEBP" if "webp" in mt else "JPEG")
            if fmt == "JPEG" and resized.mode in ("RGBA", "P"):
                resized = resized.convert("RGB")
            resized.save(buf, format=fmt, quality=85, optimize=True)
            out_mt = "image/png" if fmt == "PNG" else ("image/webp" if fmt == "WEBP" else "image/jpeg")
            return buf.getvalue(), out_mt
    except Exception:
        return None


def _hmac_sig(asset_id: str, exp: int, tenant_id: str) -> str:
    secret = (settings.secret_key or "novadev-kb").encode("utf-8")
    msg = f"kb_asset:{tenant_id}:{asset_id}:{exp}".encode("utf-8")
    return hmac.new(secret, msg, hashlib.sha256).hexdigest()[:32]


def sign_asset_url(asset_id: uuid.UUID | str, tenant_id: uuid.UUID | str, *, now: int | None = None) -> str:
    """生成按 2 小时时间桶对齐（总有效窗 4 小时）的受控签名 URL"""
    t = int(now if now is not None else time.time())
    exp = ((t // BUCKET_SECONDS) + 2) * BUCKET_SECONDS
    aid = str(asset_id)
    sig = _hmac_sig(aid, exp, str(tenant_id))
    return f"/api/v1/knowledge/assets/{aid}?exp={exp}&sig={sig}"


def verify_asset_signature(asset_id: uuid.UUID | str, tenant_id: uuid.UUID | str, exp: int, sig: str, *, now: int | None = None) -> bool:
    t = int(now if now is not None else time.time())
    if exp < t:
        return False
    expected = _hmac_sig(str(asset_id), int(exp), str(tenant_id))
    return hmac.compare_digest(expected, str(sig or ""))


def extract_image_dimensions(data: bytes, ext: str) -> tuple[int | None, int | None]:
    if ext not in ALLOWED_IMAGE_EXTS or ext == ".svg":
        return None, None
    try:
        with Image.open(io.BytesIO(data)) as im:
            return int(im.width), int(im.height)
    except Exception:
        return None, None


def extract_referenced_asset_ids(text: str | None) -> set[uuid.UUID]:
    out: set[uuid.UUID] = set()
    for m in _ASSET_URL_RE.finditer(text or ""):
        try:
            out.add(uuid.UUID(m.group(1)))
        except ValueError:
            continue
    return out


async def save_asset_bytes(
    db: AsyncSession,
    user: User,
    *,
    space: KbSpace,
    document_id: uuid.UUID | None,
    file_name: str,
    data: bytes,
    mime_type: str | None = None,
) -> KbAsset:
    if len(data) > MAX_ASSET_BYTES:
        raise HTTPException(status_code=413, detail=f"文件超过单文件上限（{MAX_ASSET_BYTES // 1024 // 1024} MB）")
    used_bytes = (
        await db.execute(
            select(func.coalesce(func.sum(KbAsset.file_size), 0)).where(
                KbAsset.space_id == space.id, KbAsset.tenant_id == user.tenant_id
            )
        )
    ).scalar() or 0
    if int(used_bytes) + len(data) > SPACE_STORAGE_QUOTA_BYTES:
        raise HTTPException(status_code=413, detail="当前知识空间附件存储配额已满，请先清理孤儿附件")
    clean_name = Path(file_name or "file.bin").name[:250] or "file.bin"
    ext = Path(clean_name).suffix.lower()
    if ext not in ALLOWED_EXTS:
        raise HTTPException(status_code=400, detail=f"不支持的文件类型：{ext or '无扩展名'}")
    if ext == ".svg":
        data = sanitize_svg(data)
    sha = hashlib.sha256(data).hexdigest()
    w, h = extract_image_dimensions(data, ext)
    mt = mime_type or mimetypes.guess_type(clean_name)[0] or "application/octet-stream"

    rel_key = f"{user.tenant_id}/{sha[:2]}/{sha}{ext}"
    full_path = STORAGE_ROOT / rel_key
    full_path.parent.mkdir(parents=True, exist_ok=True)
    if not full_path.exists():
        full_path.write_bytes(data)

    asset = KbAsset(
        tenant_id=user.tenant_id,
        space_id=space.id,
        document_id=document_id,
        file_name=clean_name,
        mime_type=mt,
        file_size=len(data),
        width=w,
        height=h,
        storage_key=rel_key,
        sha256=sha,
        ref_count=1 if document_id else 0,
        uploaded_by_id=user.id,
        is_orphan=document_id is None,
    )
    db.add(asset)
    await db.flush()
    if document_id:
        await link_doc_asset(db, user.tenant_id, document_id, asset.id)
    return asset


async def replace_asset_bytes(
    db: AsyncSession,
    user: User,
    asset: KbAsset,
    *,
    file_name: str,
    data: bytes,
    mime_type: str | None = None,
) -> KbAsset:
    """一键替换图片/附件内容（保持 asset_id 不变，文档内尺寸排版原样继承）"""
    if len(data) > MAX_ASSET_BYTES:
        raise HTTPException(status_code=413, detail="文件超过大小上限")
    clean_name = Path(file_name or asset.file_name).name[:250] or asset.file_name
    ext = Path(clean_name).suffix.lower()
    if ext not in ALLOWED_EXTS:
        raise HTTPException(status_code=400, detail=f"不支持的文件类型：{ext}")
    if ext == ".svg":
        data = sanitize_svg(data)
    sha = hashlib.sha256(data).hexdigest()
    w, h = extract_image_dimensions(data, ext)
    rel_key = f"{user.tenant_id}/{sha[:2]}/{sha}{ext}"
    full_path = STORAGE_ROOT / rel_key
    full_path.parent.mkdir(parents=True, exist_ok=True)
    if not full_path.exists():
        full_path.write_bytes(data)

    asset.file_name = clean_name
    asset.mime_type = mime_type or mimetypes.guess_type(clean_name)[0] or asset.mime_type
    asset.file_size = len(data)
    asset.width = w
    asset.height = h
    asset.storage_key = rel_key
    asset.sha256 = sha
    await db.flush()
    return asset


async def link_doc_asset(db: AsyncSession, tenant_id: uuid.UUID, doc_id: uuid.UUID, asset_id: uuid.UUID) -> None:
    exists = (
        await db.execute(
            select(KbDocumentAsset.id).where(
                KbDocumentAsset.document_id == doc_id, KbDocumentAsset.asset_id == asset_id
            )
        )
    ).first()
    if not exists:
        db.add(KbDocumentAsset(tenant_id=tenant_id, document_id=doc_id, asset_id=asset_id))
        await db.flush()


async def sync_document_asset_refs(
    db: AsyncSession,
    user: User,
    doc: KbDocument,
    raw_content: str,
) -> list[uuid.UUID]:
    """同步文档引用的资产（增删对账）：若引用了跨空间 asset_id，强制校验源资产读权限与源空间防外泄锁"""
    wanted = extract_referenced_asset_ids(raw_content)
    # 先移除文档中已不再引用的旧资产关联，确保 ref_count 与孤儿状态能准确归零
    existing_links = list(
        (
            await db.execute(
                select(KbDocumentAsset).where(
                    KbDocumentAsset.document_id == doc.id,
                    KbDocumentAsset.tenant_id == user.tenant_id,
                )
            )
        )
        .scalars()
        .all()
    )
    removed_asset_ids: set[uuid.UUID] = set()
    for lnk in existing_links:
        if lnk.asset_id not in wanted:
            removed_asset_ids.add(lnk.asset_id)
            await db.delete(lnk)
    if removed_asset_ids:
        await db.flush()

    verified: list[uuid.UUID] = []
    if wanted:
        assets = list(
            (
                await db.execute(
                    select(KbAsset).where(KbAsset.id.in_(wanted), KbAsset.tenant_id == user.tenant_id)
                )
            )
            .scalars()
            .all()
        )
        found_ids = {a.id for a in assets}
        missing = wanted - found_ids
        if missing:
            logger.warning("Doc %s references unknown/cross-tenant asset ids: %s", doc.id, [str(x) for x in missing])
        space_cache: dict[uuid.UUID, KbSpace | None] = {}
        for a in assets:
            if a.space_id != doc.space_id:
                if a.space_id not in space_cache:
                    space_cache[a.space_id] = (
                        await db.execute(select(KbSpace).where(KbSpace.id == a.space_id))
                    ).scalars().first()
                src_sp = space_cache[a.space_id]
                if not src_sp:
                    raise HTTPException(status_code=403, detail="引用的跨空间附件不可访问")
                src_role = await resolve_space_role(db, user, src_sp)
                if not src_role:
                    raise HTTPException(status_code=403, detail="您无权引用该受控空间的图片/附件")
                if (src_sp.watermark_enabled or not src_sp.allow_export) and not can_admin(src_role):
                    raise HTTPException(status_code=403, detail="源空间已开启防外泄保护，禁止跨空间引用其附件")
            await link_doc_asset(db, user.tenant_id, doc.id, a.id)
            a.is_orphan = False
            verified.append(a.id)
    await refresh_orphan_flags(db, doc.space_id)
    return verified


async def purge_orphan_assets_for_space(db: AsyncSession, space_id: uuid.UUID) -> tuple[int, int]:
    """清理空间内孤儿附件记录并安全删除无其他资产引用的磁盘物理文件"""
    await refresh_orphan_flags(db, space_id)
    orphans = list(
        (await db.execute(select(KbAsset).where(KbAsset.space_id == space_id, KbAsset.is_orphan.is_(True))))
        .scalars()
        .all()
    )
    if not orphans:
        return 0, 0
    freed = sum(a.file_size for a in orphans)
    cnt = len(orphans)
    keys = {a.storage_key for a in orphans if a.storage_key}
    orphan_ids = {a.id for a in orphans}
    for a in orphans:
        await db.delete(a)
    await db.flush()
    # 仅在没有任何存活 KbAsset 共享该 storage_key 时删除磁盘文件
    for key in keys:
        still_used = (
            await db.execute(
                select(KbAsset.id).where(KbAsset.storage_key == key, KbAsset.id.notin_(orphan_ids)).limit(1)
            )
        ).first()
        if not still_used:
            fpath = (STORAGE_ROOT / key).resolve()
            try:
                if str(fpath).startswith(str(STORAGE_ROOT)) and fpath.is_file():
                    fpath.unlink()
            except Exception as exc:
                logger.debug("Failed to unlink orphan asset file %s: %s", fpath, exc)
    return cnt, int(freed)


async def refresh_orphan_flags(db: AsyncSession, space_id: uuid.UUID) -> None:
    assets = list((await db.execute(select(KbAsset).where(KbAsset.space_id == space_id))).scalars().all())
    if not assets:
        return
    counts = dict(
        (
            await db.execute(
                select(KbDocumentAsset.asset_id, func.count(KbDocumentAsset.document_id))
                .join(KbDocument, KbDocument.id == KbDocumentAsset.document_id)
                .where(
                    KbDocumentAsset.asset_id.in_([a.id for a in assets]),
                    KbDocument.is_deleted.is_(False),
                )
                .group_by(KbDocumentAsset.asset_id)
            )
        ).all()
    )
    for a in assets:
        c = int(counts.get(a.id, 0))
        a.ref_count = c
        a.is_orphan = c == 0


def asset_dict(a: KbAsset) -> dict[str, Any]:
    return {
        "id": str(a.id),
        "space_id": str(a.space_id),
        "document_id": str(a.document_id) if a.document_id else None,
        "file_name": a.file_name,
        "mime_type": a.mime_type,
        "file_size": a.file_size,
        "width": a.width,
        "height": a.height,
        "ref_count": a.ref_count,
        "is_orphan": a.is_orphan,
        "url": sign_asset_url(a.id, a.tenant_id),
        "created_at": a.created_at.isoformat() if a.created_at else None,
    }


def resolve_asset_file_path(asset: KbAsset) -> Path:
    p = (STORAGE_ROOT / asset.storage_key).resolve()
    if STORAGE_ROOT not in p.parents and p != STORAGE_ROOT:
        raise HTTPException(status_code=403, detail="非法附件路径")
    if not p.is_file():
        raise HTTPException(status_code=404, detail="附件文件已丢失")
    return p
