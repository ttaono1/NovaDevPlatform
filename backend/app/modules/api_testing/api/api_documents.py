"""
接口文档管理路由

与需求文档管理(documents.py / RequirementDocument)完全独立,专门存放
OpenAPI spec / 接口 Markdown 文档,供"AI用例生成"页面选用。
project_id 非强制关联:上传/导入时可以不传,后续可通过 PUT 编辑归属或清空。
"""

import logging
import os
import uuid
from datetime import datetime, timezone
from typing import Optional

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.database import get_async_session, async_session_factory
from app.models.api_document import (
    ApiDocument,
    ApiDocumentCategory,
    ApiDocumentFileType,
    ApiDocumentSourceType,
    ApiDocumentStatus,
)
from app.models.user import User
from app.schemas.api_document import (
    ApiDocumentAiParseRequest,
    ApiDocumentImportOnlineRequest,
    ApiDocumentListResponse,
    ApiDocumentRead,
    ApiDocumentUpdate,
)
from app.services.ai.generator import TestCaseGenerator
from app.services.ai.ingestion import DocumentLoader
from app.services.api_test.document_parser import parse_document

logger = logging.getLogger("app.api.v1.api_documents")

router = APIRouter()

_BACKEND_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
UPLOAD_DIR = os.path.join(_BACKEND_ROOT, "storage", "api_documents")
os.makedirs(UPLOAD_DIR, exist_ok=True)

_EXT_TO_FILE_TYPE = {
    ".yaml": ApiDocumentFileType.OPENAPI_YAML,
    ".yml": ApiDocumentFileType.OPENAPI_YAML,
    ".json": ApiDocumentFileType.OPENAPI_JSON,
    ".md": ApiDocumentFileType.MARKDOWN,
    ".markdown": ApiDocumentFileType.MARKDOWN,
    ".docx": ApiDocumentFileType.WORD,
    ".pdf": ApiDocumentFileType.PDF,
}

_ALLOWED_EXTS = set(_EXT_TO_FILE_TYPE.keys())


def _infer_file_type(filename: str) -> ApiDocumentFileType:
    ext = os.path.splitext(filename or "")[1].lower()
    if ext not in _EXT_TO_FILE_TYPE:
        raise HTTPException(400, detail=f"不支持的文件类型: {ext}")
    return _EXT_TO_FILE_TYPE[ext]


def _doc_file_path(doc: ApiDocument) -> str:
    ext = os.path.splitext(doc.filename or "")[1].lower() or ".txt"
    return os.path.join(UPLOAD_DIR, f"{doc.id}{ext}")


def resolve_api_doc_path(doc: Optional[ApiDocument]) -> Optional[str]:
    """
    跨平台自适应定位文档真实物理路径：
    1. 若 doc.file_path 在当前主机存在，直接返回；
    2. 若 doc.file_path 为相对路径或跨机器绝对路径，自动提取文件名到当前 UPLOAD_DIR 匹配；
    3. 兜底按 doc.id 和原始文件名后缀在当前 UPLOAD_DIR 寻找。
    """
    if not doc:
        return None
    if doc.file_path and os.path.exists(doc.file_path):
        return doc.file_path
    if doc.file_path:
        candidate = os.path.join(UPLOAD_DIR, os.path.basename(doc.file_path))
        if os.path.exists(candidate):
            return candidate
    default_candidate = _doc_file_path(doc)
    if os.path.exists(default_candidate):
        return default_candidate
    return None


def _read_doc_text(doc: ApiDocument) -> str:
    """统一读取接口文档文本:文本类型直读,PDF/Word 走抽取(复用需求文档的 DocumentLoader)。"""
    real_path = resolve_api_doc_path(doc)
    if not real_path:
        raise HTTPException(404, detail="文件物理路径不存在")
    return DocumentLoader.load_file(real_path)


@router.get("", response_model=ApiDocumentListResponse)
async def list_api_documents(
    project_id: str | None = Query(None, description="'none' 筛出未关联项目的文档, 不传则不过滤"),
    source_type: str | None = Query(None),
    status: str | None = Query(None),
    keyword: str | None = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """接口文档列表"""
    stmt = select(ApiDocument).where(ApiDocument.is_deleted == False)  # noqa: E712

    if project_id == "none":
        stmt = stmt.where(ApiDocument.project_id.is_(None))
    elif project_id:
        try:
            stmt = stmt.where(ApiDocument.project_id == uuid.UUID(project_id))
        except ValueError:
            pass

    if source_type:
        stmt = stmt.where(ApiDocument.source_type == source_type)
    if status:
        stmt = stmt.where(ApiDocument.status == status)
    if keyword:
        stmt = stmt.where(ApiDocument.name.ilike(f"%{keyword}%"))

    count_stmt = select(func.count()).select_from(stmt.subquery())
    total = await db.scalar(count_stmt) or 0

    stmt = stmt.order_by(ApiDocument.created_at.desc()).offset(skip).limit(limit)
    result = await db.execute(stmt)
    return {"total": total, "items": result.scalars().all()}


@router.get("/{doc_id}", response_model=ApiDocumentRead)
async def get_api_document(
    doc_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    doc = await db.get(ApiDocument, doc_id)
    if not doc or doc.is_deleted:
        raise HTTPException(404, detail="接口文档不存在")
    return doc


@router.post("/upload", response_model=ApiDocumentRead)
async def upload_api_document(
    file: UploadFile = File(...),
    project_id: uuid.UUID | None = Form(None, description="可选,不传则不关联项目"),
    doc_category: str = Form(ApiDocumentCategory.API_DOCUMENT.value, description="api_document(接口文档,默认)/common_rule(规则文档)"),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """本地上传接口文档"""
    if doc_category not in {c.value for c in ApiDocumentCategory}:
        raise HTTPException(400, detail=f"不支持的文档类别: {doc_category}")
    file_type = _infer_file_type(file.filename or "")
    content = await file.read()

    import hashlib
    file_hash = hashlib.sha256(content).hexdigest()

    # 去重检查：如果已经存在相同 hash 的非删除文档，则直接复用
    stmt = select(ApiDocument).where(
        ApiDocument.file_hash == file_hash,
        ApiDocument.is_deleted == False
    )
    existing_doc = (await db.execute(stmt)).scalar_one_or_none()
    if existing_doc:
        if project_id and existing_doc.project_id != project_id:
            existing_doc.project_id = project_id
            await db.commit()
            await db.refresh(existing_doc)
        return existing_doc

    doc = ApiDocument(
        name=os.path.splitext(file.filename)[0],
        filename=file.filename,
        file_type=file_type,
        source_type=ApiDocumentSourceType.LOCAL_UPLOAD,
        doc_category=doc_category,
        project_id=project_id,
        file_size=len(content),
        file_hash=file_hash,
        status=ApiDocumentStatus.PENDING,
        created_by_id=user.id,
        updated_by_id=user.id,
    )
    db.add(doc)
    await db.flush()

    file_path = _doc_file_path(doc)
    with open(file_path, "wb") as f:
        f.write(content)
    # 保存相对路径, 确保跨服务器/容器迁移时永不失效
    doc.file_path = os.path.join("storage", "api_documents", os.path.basename(file_path))

    await db.commit()
    await db.refresh(doc)
    return doc


@router.post("/import-online", response_model=ApiDocumentRead)
async def import_api_document_online(
    payload: ApiDocumentImportOnlineRequest,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """
    在线平台导入。阶段一只完整支持 url_import(通用URL直接拉取);
    apifox/feishu_url 的专用对接留到阶段五(services/integrations/apifox_sync.py 等)完整实现,
    这里先落库占位记录,便于用户先看到"待补全"的文档条目,不阻塞其余流程验证。
    """
    if payload.source_type not in {s.value for s in ApiDocumentSourceType}:
        raise HTTPException(400, detail=f"不支持的来源类型: {payload.source_type}")
    if payload.doc_category not in {c.value for c in ApiDocumentCategory}:
        raise HTTPException(400, detail=f"不支持的文档类别: {payload.doc_category}")

    name = payload.name or payload.source_url.rsplit("/", 1)[-1] or "在线导入文档"

    if payload.source_type != ApiDocumentSourceType.URL_IMPORT.value:
        # Apifox / 飞书专用拉取阶段五才实现,这里先记录来源、状态标记为待处理
        doc = ApiDocument(
            name=name,
            file_type=ApiDocumentFileType.MARKDOWN,
            source_type=payload.source_type,
            doc_category=payload.doc_category,
            source_url=payload.source_url,
            project_id=payload.project_id,
            status=ApiDocumentStatus.PENDING,
            created_by_id=user.id,
            updated_by_id=user.id,
        )
        db.add(doc)
        await db.commit()
        await db.refresh(doc)
        return doc

    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(payload.source_url)
            resp.raise_for_status()
            content = resp.content
    except httpx.HTTPError as exc:
        raise HTTPException(400, detail=f"拉取在线文档失败: {exc}") from exc

    ext = os.path.splitext(payload.source_url.split("?")[0])[1].lower() or ".md"
    file_type = _EXT_TO_FILE_TYPE.get(ext, ApiDocumentFileType.MARKDOWN)

    doc = ApiDocument(
        name=name,
        filename=f"{name}{ext}",
        file_type=file_type,
        source_type=ApiDocumentSourceType.URL_IMPORT,
        doc_category=payload.doc_category,
        source_url=payload.source_url,
        project_id=payload.project_id,
        file_size=len(content),
        status=ApiDocumentStatus.PENDING,
        created_by_id=user.id,
        updated_by_id=user.id,
    )
    db.add(doc)
    await db.flush()

    file_path = _doc_file_path(doc)
    with open(file_path, "wb") as f:
        f.write(content)
    # 保存相对路径, 确保跨服务器/容器迁移时永不失效
    doc.file_path = os.path.join("storage", "api_documents", os.path.basename(file_path))

    await db.commit()
    await db.refresh(doc)
    return doc


@router.put("/{doc_id}", response_model=ApiDocumentRead)
async def update_api_document(
    doc_id: uuid.UUID,
    payload: ApiDocumentUpdate,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """编辑接口文档,主要用于修改/清空所属项目"""
    doc = await db.get(ApiDocument, doc_id)
    if not doc or doc.is_deleted:
        raise HTTPException(404, detail="接口文档不存在")

    update_data = payload.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(doc, key, value)
    doc.updated_by_id = user.id
    doc.updated_at = datetime.now(timezone.utc)

    await db.commit()
    await db.refresh(doc)
    return doc


@router.get("/{doc_id}/preview")
async def preview_api_document(
    doc_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    doc = await db.get(ApiDocument, doc_id)
    if not doc or doc.is_deleted:
        raise HTTPException(404, detail="接口文档不存在")
    real_path = resolve_api_doc_path(doc)
    if not real_path:
        raise HTTPException(404, detail="文件物理路径不存在")
    return {"content": _read_doc_text(doc)}


@router.get("/{doc_id}/download")
async def download_api_document(
    doc_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    doc = await db.get(ApiDocument, doc_id)
    if not doc or doc.is_deleted:
        raise HTTPException(404, detail="接口文档不存在")
    real_path = resolve_api_doc_path(doc)
    if not real_path:
        raise HTTPException(404, detail="文件物理路径不存在")
    return FileResponse(path=real_path, filename=doc.filename, media_type="application/octet-stream")


@router.delete("/{doc_id}")
async def delete_api_document(
    doc_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    doc = await db.get(ApiDocument, doc_id)
    if not doc:
        raise HTTPException(404, detail="接口文档不存在")
    real_path = resolve_api_doc_path(doc)
    if real_path and os.path.exists(real_path):
        os.remove(real_path)
    doc.is_deleted = True
    doc.deleted_at = datetime.now(timezone.utc)
    await db.commit()
    return {"message": "删除成功"}


async def _run_rule_parse(doc_id: uuid.UUID) -> None:
    """后台执行规则解析(独立DB会话,不能复用请求级session,道理同 process_api_generation_task)"""
    async with async_session_factory() as db:
        doc = await db.get(ApiDocument, doc_id)
        if not doc:
            return
        try:
            content = _read_doc_text(doc)
            result = parse_document(doc.file_type, content)
            if result.error_message:
                # 只标记失败,不清空 parsed_interfaces/count —— 如果之前用AI兜底解析成功过,
                # 重新点一次(规则)解析失败不该把已经缓存的好结果冲掉
                doc.status = ApiDocumentStatus.FAILED
                doc.error_message = result.error_message
            else:
                doc.status = ApiDocumentStatus.PARSED
                doc.parsed_interface_count = len(result.interfaces)
                doc.parsed_interfaces = result.interfaces  # 缓存下来,后续生成任务直接读缓存,不用每次重新解析
                doc.error_message = None
            await db.commit()
        except Exception as exc:  # noqa: BLE001
            logger.error(f"接口文档 {doc_id} 规则解析失败: {exc}")
            doc.status = ApiDocumentStatus.FAILED
            doc.error_message = str(exc)
            await db.commit()


async def _run_ai_parse(doc_id: uuid.UUID, model_id: str, prompt_id: str | None, prompt_override: str | None) -> None:
    """后台执行AI解析(独立DB会话)"""
    async with async_session_factory() as db:
        doc = await db.get(ApiDocument, doc_id)
        if not doc:
            return
        content = ""
        ai_error: str | None = None
        interfaces: list[dict] = []
        try:
            content = _read_doc_text(doc)
            generator = TestCaseGenerator()
            interfaces = await generator.extract_interface_list_via_ai(
                doc_text=content, model_id=model_id, prompt_id=prompt_id, prompt_override=prompt_override,
            )
            if not interfaces:
                ai_error = "AI未能从文档中识别出任何有效接口定义"
        except Exception as exc:  # noqa: BLE001
            logger.error(f"接口文档 {doc_id} AI解析失败: {exc}")
            ai_error = f"AI解析异常: {exc}"

        # 1. AI 自身成功解析出接口 (纯AI结果)
        if interfaces:
            doc.status = ApiDocumentStatus.PARSED
            doc.parsed_interface_count = len(interfaces)
            doc.parsed_interfaces = interfaces
            doc.error_message = None
            await db.commit()
            return

        # 2. AI 解析失败 (抛异常或未能提取出接口)：尝试规则解析兜底，但绝对不吞掉 AI 报错！
        rule_res = parse_document(doc.file_type, content) if content else None
        if rule_res and rule_res.interfaces:
            logger.warning("AI解析失败(%s)，自动通过规则解析兜底提取出 %d 个接口", ai_error, len(rule_res.interfaces))
            doc.status = ApiDocumentStatus.PARSED
            doc.parsed_interface_count = len(rule_res.interfaces)
            doc.parsed_interfaces = rule_res.interfaces
            # 保留明确的报错提示，告知用户这是规则解析兜底结果，并附带AI失败具体原因
            doc.error_message = f"【AI解析失败，已触发规则解析兜底提取 {len(rule_res.interfaces)} 个接口】原因: {ai_error}"
        else:
            # 规则解析也无法提取或不存在
            if doc.parsed_interface_count and doc.parsed_interface_count > 0:
                doc.status = ApiDocumentStatus.FAILED
                doc.error_message = f"{ai_error} (已保留此前成功解析的 {doc.parsed_interface_count} 个接口)"
            else:
                doc.status = ApiDocumentStatus.FAILED
                doc.error_message = ai_error or "AI 未能从文档中识别出任何接口"
        await db.commit()


@router.post("/{doc_id}/parse", response_model=ApiDocumentRead)
async def parse_api_document(
    doc_id: uuid.UUID,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """
    (重新)解析接口文档。后台异步执行,立即返回 status=parsing 的文档,
    前端轮询 GET /{doc_id} 或列表接口拿最终的 parsed/failed 结果,不阻塞等待。
    """
    doc = await db.get(ApiDocument, doc_id)
    if not doc or doc.is_deleted:
        raise HTTPException(404, detail="接口文档不存在")
    if doc.doc_category == ApiDocumentCategory.COMMON_RULE:
        raise HTTPException(400, detail="规则文档不支持在此解析接口列表,请前往「接口测试配置」页面进行AI提取")
    real_path = resolve_api_doc_path(doc)
    if not real_path:
        raise HTTPException(404, detail="文件物理路径不存在,无法解析")

    doc.status = ApiDocumentStatus.PARSING
    doc.error_message = None
    await db.commit()
    await db.refresh(doc)

    background_tasks.add_task(_run_rule_parse, doc_id)
    return doc


@router.post("/{doc_id}/parse-with-ai", response_model=ApiDocumentRead)
async def parse_api_document_with_ai(
    doc_id: uuid.UUID,
    payload: ApiDocumentAiParseRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """
    规则解析(/parse)失败时的AI兜底解析。前端应在规则解析返回error_message时,
    弹出"选择AI模型+预览提示词"的弹窗,由用户确认后调用这个端点,不要自动静默触发
    (AI调用有成本,且用户可能想先看看规则解析到底差在哪再决定要不要用AI)。
    同样是后台异步执行,立即返回,前端轮询拿结果。
    """
    doc = await db.get(ApiDocument, doc_id)
    if not doc or doc.is_deleted:
        raise HTTPException(404, detail="接口文档不存在")
    if doc.doc_category == ApiDocumentCategory.COMMON_RULE:
        raise HTTPException(400, detail="规则文档不支持在此解析接口列表,请前往「接口测试配置」页面进行AI提取")
    real_path = resolve_api_doc_path(doc)
    if not real_path:
        raise HTTPException(404, detail="文件物理路径不存在,无法解析")

    doc.status = ApiDocumentStatus.PARSING
    doc.error_message = None
    await db.commit()
    await db.refresh(doc)

    background_tasks.add_task(
        _run_ai_parse,
        doc_id,
        str(payload.model_id),
        str(payload.prompt_id) if payload.prompt_id else None,
        payload.prompt_override,
    )
    return doc
