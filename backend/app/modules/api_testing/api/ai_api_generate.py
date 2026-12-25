"""
接口用例生成路由

对应"AI用例生成"触发页 + "AI生成记录"审查页背后的接口。与功能测试用例生成
(ai_generate.py / AICaseGenerationRecord / AIGeneratedCase)完全独立,详见
app/models/ai_api_generation.py 顶部说明。
"""

import time
import uuid
from datetime import datetime, timezone

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.api.deps import get_current_active_user
from app.services.api_test.space import (
    get_or_create_default_folder,
    pick_adopt_space,
    require_space_write,
)
from app.core.database import get_async_session, async_session_factory
from app.models.ai_api_generation import (
    ApiGeneratedCase,
    ApiGeneratedCaseStatus,
    ApiGenerationTask,
    ApiGenerationTaskStatus,
)
from app.models.api_asset import ApiAsset, ApiModule, ApiPersonalFolder, ProtocolType
from app.models.api_document import ApiDocument
from app.modules.api_testing.api.api_documents import resolve_api_doc_path
from app.models.config import AIModelConfig
from app.models.prompt import PromptTemplate
from app.models.project_generation_config import ProjectGenerationConfig
from app.models.generation_config_rule import GenerationConfigRule
from app.models.user import User
from app.schemas.ai_api_generation import (
    ApiGeneratedCaseAdoptResult,
    ApiGeneratedCaseDebugRequest,
    ApiGeneratedCaseDebugResult,
    ApiGeneratedCaseRead,
    ApiGeneratedCaseUpdate,
    ApiGenerationTaskCreate,
    ApiGenerationTaskListItem,
    ApiGenerationTaskListResponse,
    ApiGenerationTaskRead,
)
from app.services.ai.generator import TestCaseGenerator

router = APIRouter()

# 对齐 api-test generate_single.md 的用例数量下限(positive≥2/negative≥3/boundary≥2/exception≥2),
# 用户没指定count_range时用这个默认值兜底,而不是完全不设下限导致AI想生成几条就几条
DEFAULT_MIN_COUNT_RANGE = {
    "positive": {"min": 2}, "negative": {"min": 3}, "boundary": {"min": 2}, "exception": {"min": 2},
}


@router.post("/tasks", response_model=ApiGenerationTaskRead)
async def create_generation_task(
    payload: ApiGenerationTaskCreate,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """
    发起一次接口用例生成

    实际的大模型调用耗时通常在1~4分钟(实测98~253秒),远超前端30秒超时,
    故这里只做建记录这一步同步返回,真正生成丢给 process_api_generation_task
    后台跑,前端在"AI生成记录"页轮询 status 查看进度。
    """
    document = await db.get(ApiDocument, payload.document_id)
    if not document:
        raise HTTPException(404, detail="来源文档不存在")

    filter_keys = payload.case_type_filter or ["positive", "negative", "boundary", "exception"]
    effective_count_range = {
        k: v for k, v in {**DEFAULT_MIN_COUNT_RANGE, **(payload.count_range or {})}.items()
        if k in filter_keys
    }

    initial_progress = {
        "total": len(payload.selected_interfaces),
        "items": [
            {"index": i, "name": iface.get("name") or iface.get("path") or f"接口{i + 1}", "status": "pending"}
            for i, iface in enumerate(payload.selected_interfaces)
        ],
    }

    # 快照AI模型/提示词名称,创建后模型改名或删除也不影响历史记录展示
    model_name = None
    if payload.model_id:
        m_res = await db.execute(select(AIModelConfig).where(AIModelConfig.id == payload.model_id))
        model = m_res.scalar_one_or_none()
        if model:
            model_name = model.name

    prompt_name = None
    if payload.prompt_id:
        try:
            p_res = await db.execute(select(PromptTemplate).where(PromptTemplate.id == uuid.UUID(payload.prompt_id)))
            prompt = p_res.scalar_one_or_none()
            if prompt:
                prompt_name = prompt.name
        except ValueError:
            pass

    task = ApiGenerationTask(
        document_id=payload.document_id,
        source_type="spec" if document.file_type.startswith("openapi") else "doc",
        model_id=payload.model_id,
        selected_interfaces=payload.selected_interfaces,
        case_type_filter=payload.case_type_filter,
        count_range=effective_count_range,
        project_id=payload.project_id or document.project_id,
        include_public_rules=payload.include_public_rules,
        concurrency=payload.concurrency,
        status=ApiGenerationTaskStatus.PENDING,
        progress=initial_progress,
        prompt_id=payload.prompt_id,
        model_name=model_name,
        prompt_name=prompt_name,
        document_name=document.name,
        created_by_id=user.id,
        updated_by_id=user.id,
    )
    db.add(task)
    await db.commit()

    background_tasks.add_task(
        process_api_generation_task,
        task.id,
        payload.selected_interfaces,
        payload.case_type_filter,
        effective_count_range,
        str(payload.model_id) if payload.model_id else None,
        payload.prompt_id,
    )

    return ApiGenerationTaskRead(
        id=task.id,
        document_id=task.document_id,
        source_type=task.source_type,
        model_id=task.model_id,
        status=task.status,
        project_id=task.project_id,
        include_public_rules=task.include_public_rules,
        concurrency=task.concurrency,
        error_message=task.error_message,
        progress=task.progress,
        model_name=task.model_name,
        prompt_name=task.prompt_name,
        document_name=task.document_name,
        selected_interfaces=task.selected_interfaces,
        created_at=task.created_at,
        cases=[],
    )


async def process_api_generation_task(
    task_id: uuid.UUID,
    selected_interfaces: list,
    case_type_filter: list | None,
    effective_count_range: dict,
    model_id: str | None,
    prompt_id: str | None,
):
    """
    后台执行实际的AI生成调用。

    多个接口并发处理(上限见 task.concurrency,由用户在生成向导第4步选择,1-5),每个接口的
    AI 调用在自己独立的 DB 会话里进行——AsyncSession 不支持跨协程并发共享,不能像
    之前串行版本那样全程复用一个 session。进度字段(task.progress 整列 JSONB)的
    读改写用 progress_lock 序列化,避免多个协程各自基于旧值提交导致互相覆盖。
    """
    import os
    import logging
    import asyncio
    logger = logging.getLogger("app.api.v1.ai_api_generate")

    # 阶段一:标记任务开始 + 组装本次生成公共所需的上下文(项目配置/文档原文)。
    # 这部分只需要跑一次,不需要并发,用一个短生命周期的 session 做完就关闭。
    document_text = None
    project_config = None
    task_concurrency = 3
    try:
        async with async_session_factory() as db:
            task = await db.get(ApiGenerationTask, task_id)
            if not task:
                return
            task.status = ApiGenerationTaskStatus.RUNNING
            await db.commit()

            task_concurrency = task.concurrency
            document = await db.get(ApiDocument, task.document_id) if task.document_id else None

            if task.project_id or task.include_public_rules:
                cfg = None
                if task.project_id:
                    cfg_stmt = select(ProjectGenerationConfig).where(
                        ProjectGenerationConfig.project_id == task.project_id
                    )
                    cfg = (await db.execute(cfg_stmt)).scalar_one_or_none()

                # 规则来源可以叠加:项目专属规则(project_id匹配) + 公共规则(is_public=true),
                # 两者互不排斥,同时选中就都查出来合并
                rule_conditions = []
                if task.project_id:
                    rule_conditions.append(GenerationConfigRule.project_id == task.project_id)
                if task.include_public_rules:
                    rule_conditions.append(GenerationConfigRule.is_public.is_(True))

                rules = []
                if rule_conditions:
                    rules_stmt = select(GenerationConfigRule).where(or_(*rule_conditions))
                    rules = (await db.execute(rules_stmt)).scalars().all()

                success_code = cfg.success_code if cfg else None

                error_code_rules = []
                common_headers = []
                response_envelope = None
                signature_rule = None

                for rule in rules:
                    if rule.rule_type == "error_code":
                        error_code_rules.append(rule.content)
                    elif rule.rule_type == "header":
                        common_headers.append(rule.content)
                    elif rule.rule_type == "response_envelope":
                        response_envelope = rule.content
                    elif rule.rule_type == "signature_rule":
                        signature_rule = rule.content

                project_config = {
                    "success_code": success_code,
                    "error_code_rules": error_code_rules or (cfg.error_code_rules if cfg else []),
                    "response_envelope": response_envelope or (cfg.response_envelope if cfg else None),
                    "common_headers": common_headers or (cfg.common_headers if cfg else []),
                    "signature_rule": signature_rule or (cfg.signature_rule if cfg else None),
                }

            # 读取原始文档内容以支持段落字段按需抽取（主要用于Markdown/Word等非OpenAPI结构化格式）
            doc_real_path = resolve_api_doc_path(document)
            if doc_real_path and os.path.exists(doc_real_path):
                try:
                    with open(doc_real_path, "r", encoding="utf-8", errors="replace") as f:
                        document_text = f.read()
                except Exception as e:
                    logger.warning("读取原始接口文档失败: %s", e)

    except Exception as exc:  # noqa: BLE001
        # 准备阶段(如读取project_config)就出错的兜底,防止任务卡在running不动
        logger.error(f"接口用例生成任务 {task_id} 失败: {exc}")
        async with async_session_factory() as error_db:
            error_task = await error_db.get(ApiGenerationTask, task_id)
            if error_task:
                error_task.status = ApiGenerationTaskStatus.FAILED
                error_task.error_message = str(exc)
                await error_db.commit()
        return

    # 阶段二:并发处理各接口。每个 worker 用自己独立的 session,互不共享。
    # 并发度以任务自带的 concurrency(用户在生成向导第4步选择,1-5)为准,
    # ai_settings.api_generation_concurrency 只是 schema 默认值来源,不再单独生效。
    progress_lock = asyncio.Lock()
    semaphore = asyncio.Semaphore(min(5, max(1, task_concurrency)))

    async def _process_one_interface(idx: int, interface: dict) -> tuple[bool, bool]:
        """处理单个接口,返回 (succeeded, failed);任务已被中断时两者都是 False(跳过)"""
        async with async_session_factory() as worker_db:
            worker_task = await worker_db.get(ApiGenerationTask, task_id)
            if not worker_task or worker_task.status != ApiGenerationTaskStatus.RUNNING:
                logger.info(f"接口用例生成任务 {task_id} 已被中断,跳过第{idx + 1}个接口")
                return False, False

            async def _update_progress(status: str, **extra):
                # 只序列化这几行快速的读改写,不包住耗时的AI调用,避免拖累并发度
                async with progress_lock:
                    await worker_db.refresh(worker_task)
                    progress_items = worker_task.progress["items"] if worker_task.progress else []
                    item = progress_items[idx] if idx < len(progress_items) else None
                    if item:
                        item["status"] = status
                        item.update(extra)
                        flag_modified(worker_task, "progress")
                        await worker_db.commit()

            generator = TestCaseGenerator()
            try:
                needs_extract = bool(
                    document_text
                    and not interface.get("parameters")
                    and not interface.get("request_body_properties")
                )
                if needs_extract:
                    await _update_progress("parsing")
                    details = await generator.extract_single_interface_details_via_ai(
                        doc_text=document_text,
                        method=interface.get("method", ""),
                        path=interface.get("path", ""),
                        name=interface.get("name", ""),
                        model_id=model_id,
                    )
                    interface.update(details)

                await _update_progress("generating")

                generated = await generator.generate_api_test_case(
                    interfaces=[interface],
                    case_type_filter=case_type_filter,
                    count_range=effective_count_range,
                    project_config=project_config,
                    model_id=model_id,
                    prompt_id=prompt_id,
                    document_text=None,  # 已单独解析过此接口,不用再传文档触发内部批量解析
                )

                if not generated:
                    await _update_progress("failed", error="AI 未返回可解析的用例结果")
                    return False, True

                for gen_item in generated:
                    worker_db.add(ApiGeneratedCase(
                        task_id=task_id,
                        interface_name=gen_item["interface_name"],
                        # 模块信息来自源接口(文档解析时分类的),不是AI这一步生成的,
                        # 从 selected_interfaces 里的这条 interface 带过来,不依赖AI原样回传
                        module=interface.get("module") or None,
                        title=gen_item.get("title") or None,
                        description=gen_item.get("description") or None,
                        method=gen_item.get("method"),
                        url=gen_item.get("url"),
                        request=gen_item.get("request") or {},
                        assertions=gen_item.get("assertions") or [],
                        extractors=gen_item.get("extractors") or [],
                        case_type=gen_item.get("case_type", "positive"),
                        status=ApiGeneratedCaseStatus.PENDING,
                    ))
                await worker_db.commit()
                await _update_progress("completed", case_count=len(generated))
                return True, False

            except Exception as exc:  # noqa: BLE001
                logger.error(f"接口用例生成任务 {task_id} 第{idx + 1}个接口失败: {exc}")
                await _update_progress("failed", error=str(exc))
                return False, True  # 某接口失败不影响其他接口继续生成

    async def _bounded(idx: int, interface: dict) -> tuple[bool, bool]:
        async with semaphore:
            return await _process_one_interface(idx, interface)

    results = await asyncio.gather(*[_bounded(idx, itf) for idx, itf in enumerate(selected_interfaces)])
    any_success = any(succeeded for succeeded, _ in results)
    failed_count = sum(1 for _, failed in results if failed)

    # 阶段三:所有接口处理完毕,汇总判定最终状态
    async with async_session_factory() as db:
        task = await db.get(ApiGenerationTask, task_id)
        if not task:
            return
        if task.status != ApiGenerationTaskStatus.RUNNING:
            logger.info(f"接口用例生成任务 {task_id} 已被中断(当前状态={task.status}),不再覆盖最终状态")
            return

        if not any_success:
            task.status = ApiGenerationTaskStatus.FAILED
            task.error_message = f"全部 {len(selected_interfaces)} 个接口生成失败,详见每个接口的错误信息"
        elif failed_count > 0:
            # 至少一个接口成功但不是全部——之前这里直接判成 COMPLETED,用户会以为全部接口
            # 都生成好了,实际上漏了几个,只能靠展开详情才发现。加 PARTIAL 状态明确提示
            task.status = ApiGenerationTaskStatus.PARTIAL
            task.error_message = f"{failed_count}/{len(selected_interfaces)} 个接口生成失败,详见每个接口的错误信息"
        else:
            task.status = ApiGenerationTaskStatus.COMPLETED
        await db.commit()
        logger.info(f"接口用例生成任务 {task_id} 完成,status={task.status},failed_count={failed_count}")


@router.get("/tasks", response_model=ApiGenerationTaskListResponse)
async def list_generation_tasks(
    project_id: uuid.UUID | None = None,
    status: str | None = None,
    skip: int = 0,
    limit: int = 50,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """生成记录列表(供"AI生成记录"审查页)"""
    stmt = select(ApiGenerationTask)
    if project_id:
        stmt = stmt.where(ApiGenerationTask.project_id == project_id)
    if status:
        stmt = stmt.where(ApiGenerationTask.status == status)

    count_stmt = select(func.count()).select_from(stmt.subquery())
    total = await db.scalar(count_stmt) or 0

    stmt = stmt.order_by(ApiGenerationTask.created_at.desc()).offset(skip).limit(limit)
    tasks = (await db.execute(stmt)).scalars().all()

    items = []
    for task in tasks:
        count_stmt = select(func.count()).select_from(
            select(ApiGeneratedCase).where(ApiGeneratedCase.task_id == task.id).subquery()
        )
        case_count = await db.scalar(count_stmt) or 0
        items.append(ApiGenerationTaskListItem(
            id=task.id, document_id=task.document_id, document_name=task.document_name,
            source_type=task.source_type, model_name=task.model_name, prompt_name=task.prompt_name,
            status=task.status, project_id=task.project_id, include_public_rules=task.include_public_rules,
            concurrency=task.concurrency, case_count=case_count,
            error_message=task.error_message, progress=task.progress,
            selected_interfaces=task.selected_interfaces, created_at=task.created_at,
        ))

    return {"total": total, "items": items}


@router.get("/tasks/{task_id}", response_model=ApiGenerationTaskRead)
async def get_generation_task(
    task_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    task = await db.get(ApiGenerationTask, task_id)
    if not task:
        raise HTTPException(404, detail="生成任务不存在")
    cases = (await db.execute(
        select(ApiGeneratedCase).where(ApiGeneratedCase.task_id == task_id).order_by(ApiGeneratedCase.created_at)
    )).scalars().all()
    return ApiGenerationTaskRead(
        id=task.id, document_id=task.document_id, document_name=task.document_name,
        source_type=task.source_type, model_id=task.model_id, model_name=task.model_name,
        prompt_name=task.prompt_name, status=task.status, project_id=task.project_id,
        include_public_rules=task.include_public_rules,
        concurrency=task.concurrency,
        error_message=task.error_message, progress=task.progress,
        selected_interfaces=task.selected_interfaces, created_at=task.created_at,
        cases=[ApiGeneratedCaseRead.model_validate(c) for c in cases],
    )


@router.post("/tasks/{task_id}/interrupt", response_model=ApiGenerationTaskRead)
async def interrupt_generation_task(
    task_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """
    中断一个排队中/生成中的任务。

    process_api_generation_task 的逐接口循环每轮开始前会 refresh 任务状态,
    发现不再是 RUNNING 就停止处理剩余接口(见该函数内的中断检测),所以这里
    只需要把状态改掉、commit,后台任务下一轮自己会退出。
    """
    task = await db.get(ApiGenerationTask, task_id)
    if not task:
        raise HTTPException(404, detail="生成任务不存在")
    if task.status not in (ApiGenerationTaskStatus.PENDING, ApiGenerationTaskStatus.RUNNING):
        raise HTTPException(400, detail=f"任务当前状态为 {task.status},无法中断")

    task.status = ApiGenerationTaskStatus.FAILED
    task.error_message = "任务已被用户手动中断"
    await db.commit()

    cases = (await db.execute(
        select(ApiGeneratedCase).where(ApiGeneratedCase.task_id == task_id).order_by(ApiGeneratedCase.created_at)
    )).scalars().all()
    return ApiGenerationTaskRead(
        id=task.id, document_id=task.document_id, document_name=task.document_name,
        source_type=task.source_type, model_id=task.model_id, model_name=task.model_name,
        prompt_name=task.prompt_name, status=task.status, project_id=task.project_id,
        include_public_rules=task.include_public_rules,
        concurrency=task.concurrency,
        error_message=task.error_message, progress=task.progress,
        selected_interfaces=task.selected_interfaces, created_at=task.created_at,
        cases=[ApiGeneratedCaseRead.model_validate(c) for c in cases],
    )


@router.delete("/tasks/{task_id}")
async def delete_generation_task(
    task_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """删除一条生成记录(级联删除其下所有生成用例)。生成中的任务需先中断再删除。"""
    task = await db.get(ApiGenerationTask, task_id)
    if not task:
        raise HTTPException(404, detail="生成任务不存在")
    if task.status == ApiGenerationTaskStatus.RUNNING:
        raise HTTPException(400, detail="任务正在生成中,请先中断再删除")

    await db.delete(task)
    await db.commit()
    return {"success": True}


@router.put("/cases/{case_id}", response_model=ApiGeneratedCaseRead)
async def update_generated_case(
    case_id: uuid.UUID,
    payload: ApiGeneratedCaseUpdate,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    case = await db.get(ApiGeneratedCase, case_id)
    if not case:
        raise HTTPException(404, detail="生成结果不存在")
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(case, key, value)
    await db.commit()
    await db.refresh(case)
    return case


@router.post("/cases/{case_id}/debug", response_model=ApiGeneratedCaseDebugResult)
async def debug_generated_case(
    case_id: uuid.UUID,
    payload: ApiGeneratedCaseDebugRequest,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """
    调试试跑。阶段一先用简化的直连HTTP请求实现(不计入正式执行统计),
    不接入 core/executor 完整场景执行引擎(那是场景/计划执行的范畴,单条用例调试没必要走那套)。
    """
    case = await db.get(ApiGeneratedCase, case_id)
    if not case:
        raise HTTPException(404, detail="生成结果不存在")

    req = payload.override_request or case.request or {}
    url = payload.base_url.rstrip("/") + "/" + (case.url or "").lstrip("/")
    method = (case.method or "GET").upper()

    start = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.request(
                method,
                url,
                headers=req.get("headers"),
                params=req.get("params"),
                json=req.get("body") if req.get("body") else None,
            )
        elapsed_ms = (time.perf_counter() - start) * 1000
        try:
            body = resp.json()
        except ValueError:
            body = resp.text
        result = ApiGeneratedCaseDebugResult(
            status_code=resp.status_code,
            response_headers=dict(resp.headers),
            response_body=body,
            elapsed_ms=round(elapsed_ms, 2),
        )
    except httpx.HTTPError as exc:
        result = ApiGeneratedCaseDebugResult(error_message=str(exc))

    case.debug_execution_ids = (case.debug_execution_ids or []) + [str(uuid.uuid4())]
    await db.commit()
    return result


@router.post("/cases/{case_id}/reject", response_model=ApiGeneratedCaseRead)
async def reject_generated_case(
    case_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    case = await db.get(ApiGeneratedCase, case_id)
    if not case:
        raise HTTPException(404, detail="生成结果不存在")
    case.status = ApiGeneratedCaseStatus.REJECTED
    await db.commit()
    await db.refresh(case)
    return case


async def _resolve_module_id(
    db: AsyncSession, module_name: str | None, project_id: uuid.UUID | None
) -> uuid.UUID | None:
    """按名称找同项目下的顶级模块,没有就新建一个,用于采纳时把接口自动归类"""
    if not module_name:
        return None
    stmt = select(ApiModule).where(
        ApiModule.name == module_name,
        ApiModule.project_id == project_id,
        ApiModule.parent_id.is_(None),
    )
    module = (await db.execute(stmt)).scalar_one_or_none()
    if module:
        return module.id
    module = ApiModule(name=module_name, project_id=project_id, category="api")
    db.add(module)
    await db.flush()
    return module.id


@router.post("/cases/{case_id}/adopt", response_model=ApiGeneratedCaseAdoptResult)
async def adopt_generated_case(
    case_id: uuid.UUID,
    url_prefix: str | None = None,
    project_id: str | None = Query(
        None, description="采纳到哪个项目;传 'none' 强制设为无项目;不传则沿用生成任务自身的所属项目"
    ),
    space: str | None = Query(
        None, description="采纳到哪个空间(dev/test);不传则按角色自动匹配(测试/管理员→test,其余→dev,永不落 baseline)"
    ),
    folder_id: uuid.UUID | None = Query(
        None, description="开发空间采纳到的个人文件夹ID;不传则落到默认文件夹"
    ),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """
    采纳:字段映射写入 ApiAsset,回填 source_generation_id。

    不再按 (method, url) 去重合并 —— 同一个接口的正向/反向/边界/异常等多条生成用例
    共用同一个 method+url 是常态,以前按 method+url 查重会导致除第一条外全部被判定为
    "冲突"而无法采纳,实际上每条用例都应该能各自采纳成独立的接口资产,方便分别调试。
    唯一会命中"已存在"的情况是:重新采纳这条用例自己已经采纳过的那个资产(source_asset_id
    回指的就是它),这时候直接更新那条资产,而不是新建。

    url_prefix: 生成用例的 url 通常是裸路径(不带 {{base_url}} 这类变量前缀),直接采纳后
    无法调试,这里允许调用方传入前缀统一拼接到 url 前面。

    project_id: 采纳弹窗里可以选目标项目,覆盖生成任务本身的项目归属(任务可能没关联项目,
    或者想采纳到跟任务不同的项目)。仅测试空间生效,开发空间强制无项目。
    space: 采纳落点空间,只允许 dev/test;baseline 直接拒绝;不传按角色自动匹配。
    folder_id: 开发空间的落点文件夹,不传落到默认文件夹;仅开发空间生效。
    """
    case = await db.get(ApiGeneratedCase, case_id)
    if not case:
        raise HTTPException(404, detail="生成结果不存在")

    task = await db.get(ApiGenerationTask, case.task_id)
    if project_id == "none":
        requested_project_id = None
    elif project_id:
        requested_project_id = uuid.UUID(project_id)
    else:
        requested_project_id = task.project_id if task else None

    # 采纳落点空间:显式传 dev/test 用传入值;传 baseline 直接拒绝;不传按角色自动匹配。
    # 基线空间只能通过「合入基线」进入,采纳永不落 baseline。
    if space == "baseline":
        raise HTTPException(403, detail="RBAC_ERROR: 采纳不能直接导入基线空间")
    target_space = space if space in ("dev", "test") else pick_adopt_space(user)

    full_url = case.url or ""
    if url_prefix and not full_url.startswith("{{"):
        full_url = url_prefix.strip() + full_url

    config = {
        "method": case.method,
        "url": full_url,
        "headers": (case.request or {}).get("headers", {}),
        "params": (case.request or {}).get("params", {}),
        "body": (case.request or {}).get("body", {}),
        # body_type/verify_ssl 显式写入,匹配 ApiProjectManager.vue 编辑表单和调试面板的字段约定,
        # 避免遗漏导致编辑时 body_type 回退成 'none' 看不到已生成的 body 内容
        "body_type": "json",
        "verify_ssl": True,
        # 断言/提取规则字段名必须是 assertions/extractors,与执行引擎(execution.py 的 step_cfg.get("extractors"))
        # 和调试面板(ApiProjectManager.vue 的 cfg.extractors)保持一致,不能叫 extracts
        "assertions": case.assertions,
        "extractors": case.extractors,
        # sync_asset_to_steps (api_asset.py) 已经预留了 "pre_script" in new_config 的判断,
        # 这里写入后同步到测试步骤时会自动落到 TestStep.pre_script,不需要改 sync 逻辑
        "pre_script": case.pre_script,
    }

    existing = await db.get(ApiAsset, case.source_asset_id) if case.source_asset_id else None
    case_type_value = case.case_type.value if case.case_type else None

    if existing:
        # 重新采纳:资产已存在,保持在原空间不动,只更新配置;项目归属仅测试空间资产随弹窗更新
        require_space_write(user, existing.space, existing.owner_id)
        existing.config = config
        existing.case_name = case.title
        existing.case_type = case_type_value
        existing.description = case.description
        existing.source_generation_id = case.id
        existing.updated_by_id = user.id
        if existing.space == "test":
            existing.project_id = requested_project_id
            if case.module and not existing.module_id:
                existing.module_id = await _resolve_module_id(db, case.module, requested_project_id)
        elif case.module and not existing.module_id:
            # module_id 只在资产还没归类时才回填,不覆盖用户后来手动调整过的目录
            existing.module_id = await _resolve_module_id(db, case.module, existing.project_id)
        asset = existing
        is_new = False
    else:
        require_space_write(user, target_space, owner_id=user.id)
        folder = None
        if target_space == "dev":
            if folder_id:
                folder = await db.get(ApiPersonalFolder, folder_id)
                if not folder or folder.owner_id != user.id:
                    raise HTTPException(403, detail="RBAC_ERROR: 只能选择本人文件夹")
            else:
                folder = await get_or_create_default_folder(db, user.id)

        # 开发空间无项目归属,强制置空;测试空间才带项目
        asset_project_id = None if target_space == "dev" else requested_project_id
        module_id = await _resolve_module_id(db, case.module, asset_project_id)
        asset = ApiAsset(
            name=case.interface_name,
            case_name=case.title,
            case_type=case_type_value,
            description=case.description,
            protocol_type=ProtocolType.HTTP,
            project_id=asset_project_id,
            module_id=module_id,
            space=target_space,
            folder_id=folder.id if folder else None,
            owner_id=user.id if target_space == "dev" else None,
            config=config,
            source_generation_id=case.id,
            created_by_id=user.id,
            updated_by_id=user.id,
        )
        db.add(asset)
        is_new = True

    case.status = ApiGeneratedCaseStatus.ACCEPTED
    await db.flush()
    case.source_asset_id = asset.id
    await db.commit()
    await db.refresh(asset)

    return ApiGeneratedCaseAdoptResult(asset_id=asset.id, is_new=is_new)
