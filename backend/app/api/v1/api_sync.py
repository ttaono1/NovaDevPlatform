"""
外部 OpenAPI / Mock 平台接口同步、版本演进、三方差异合入与 Mock 矩阵验证路由

设计要点：
- 默认落入测试空间（test）独立基准项目，按「服务名 → 端类型 → 业务域」自动维护项目内 ApiModule 三级树，
  零污染老基线空间与全局服务树；
- 每次规范内容 SHA256 变化才递增版本号 v1 → v2 → v3，原始 YAML gzip 压缩落盘归档；
- 三方差异对比（Base 快照 vs Remote 新版 vs Local 当前资产）自动保护真实测试数据、{{var}}、脚本与断言；
- 单接口演进修订记录支持追溯与一键回滚；
- 支持不膨胀资产树的「Mock 异常矩阵」一键并发验证（200/401/403/601/602/500/slow + 专属 x-mock-cases）。
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import re
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.models.api_asset import ApiAsset, ApiModule, ApiService, ProtocolType
from app.models.api_sync import (
    ApiAssetRevision,
    ApiAssetSyncBinding,
    ApiSyncSource,
    ApiSyncVersion,
)
from app.models.user import User
from app.schemas.api_sync import (
    ApiSyncSourceCreate,
    ApiSyncSourceResponse,
    ApiSyncSourceUpdate,
    AiAutoTestRunRequest,
    AiAutoTestSaveRequest,
    AiAutoTestVariableApplyRequest,
    AiAutoTestVariableDiffRequest,
    AiAutoTestVariablePrecheckRequest,
    AiAutoTestVariableUndoRequest,
    ApplyVersionDiffRequest,
    CheckDiffRequest,
    DeriveMockCasesRequest,
    ImportFromSourceRequest,
    MockMatrixRunRequest,
    PreviewUrlRequest,
    SyncScopeUpdateRequest,
    VersionLabelUpdate,
)
from app.services.api_test.asset_identity import (
    build_opkey_to_requirement_refs,
    merge_project_ids,
    merge_requirement_refs,
)
from app.services.api_test.env_space import load_env, resolve_env_context
from app.services.api_test.openapi_sync import (
    ParsedEndpoint,
    ParsedOpenAPISpec,
    apply_safe_merge_to_config,
    build_mock_variant_config,
    build_portal_requirements_view,
    compare_two_specs,
    compute_three_way_diff,
    extract_service_code_and_controller,
    fetch_portal_requirements,
    fetch_spec_from_url,
    load_compressed_spec,
    parse_openapi_full,
    save_compressed_spec,
    side_matches,
)
from app.services.api_test.space import require_space_write

router = APIRouter()
logger = logging.getLogger(__name__)

_AI_AUTO_TEST_JOB_TTL = 86400 * 7
_AI_AUTO_TEST_INDEX_KEY = "ai_auto_test:recent_jobs"

_VAR_SUB_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.-]+)\s*\}\}")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


async def _get_source_or_404(db: AsyncSession, source_id: uuid.UUID) -> ApiSyncSource:
    src = await db.get(ApiSyncSource, source_id)
    if not src or src.is_deleted:
        raise HTTPException(status_code=404, detail="同步源不存在")
    return src


async def _get_or_create_module_hierarchy(
    db: AsyncSession,
    project_id: uuid.UUID | None,
    names: list[str],
    cache: dict[tuple[uuid.UUID | None, str], uuid.UUID],
) -> uuid.UUID | None:
    """幂等创建/复用项目内三级模块树：服务名 → 端类型 → 业务域。"""
    parent_id: uuid.UUID | None = None
    for raw_name in names:
        name = (raw_name or "").strip()[:100]
        if not name:
            continue
        cache_key = (parent_id, name)
        if cache_key in cache:
            parent_id = cache[cache_key]
            continue
        stmt = select(ApiModule).where(
            ApiModule.is_deleted == False,  # noqa: E712
            ApiModule.name == name,
            ApiModule.category == "api",
        )
        if project_id is None:
            stmt = stmt.where(ApiModule.project_id.is_(None))
        else:
            stmt = stmt.where(ApiModule.project_id == project_id)
        if parent_id is None:
            stmt = stmt.where(ApiModule.parent_id.is_(None))
        else:
            stmt = stmt.where(ApiModule.parent_id == parent_id)

        mod = (await db.execute(stmt.limit(1))).scalar_one_or_none()
        if not mod:
            mod = ApiModule(
                name=name,
                parent_id=parent_id,
                project_id=project_id,
                category="api",
            )
            db.add(mod)
            await db.flush()
        cache[cache_key] = mod.id
        parent_id = mod.id
    return parent_id


async def _next_revision_no(db: AsyncSession, asset_id: uuid.UUID) -> int:
    cur = (
        await db.execute(
            select(func.max(ApiAssetRevision.revision_no)).where(ApiAssetRevision.asset_id == asset_id)
        )
    ).scalar_one_or_none()
    return int(cur or 0) + 1


_UG_CODE_RE = re.compile(r"(ug-[a-z0-9-]+)", re.I)


async def _load_service_lookup(db: AsyncSession) -> dict[str, Any]:
    """加载全局 ApiService 微服务树映射，便于按 ug-* 编码与 Controller 名自动归类。"""
    rows = (
        await db.execute(
            select(ApiService).where(ApiService.is_deleted == False)  # noqa: E712
            .order_by(ApiService.sort_order.asc(), ApiService.name.asc())
        )
    ).scalars().all()
    by_id = {r.id: r for r in rows}
    top_by_code: dict[str, uuid.UUID] = {}
    top_by_name: dict[str, uuid.UUID] = {}
    descendants_by_top: dict[uuid.UUID, dict[str, uuid.UUID]] = {}
    max_sort = 0

    def _find_top(node: ApiService) -> uuid.UUID:
        cur = node
        seen: set[uuid.UUID] = set()
        while cur.parent_id and cur.parent_id in by_id and cur.id not in seen:
            seen.add(cur.id)
            cur = by_id[cur.parent_id]
        return cur.id

    for r in rows:
        max_sort = max(max_sort, int(r.sort_order or 0))
        if r.parent_id is None:
            top_by_name[r.name.strip().lower()] = r.id
            m = _UG_CODE_RE.search(r.name)
            if m:
                top_by_code[m.group(1).lower()] = r.id
            descendants_by_top.setdefault(r.id, {})
        else:
            top_id = _find_top(r)
            descendants_by_top.setdefault(top_id, {})[r.name.strip().lower()] = r.id

    return {
        "top_by_code": top_by_code,
        "top_by_name": top_by_name,
        "top_ids": set(top_by_name.values()),
        "descendants_by_top": descendants_by_top,
        "max_sort": max_sort,
    }


async def _resolve_or_create_service_id(
    db: AsyncSession,
    cache: dict[str, Any],
    service_name_cn: str,
    operation_id: str | None = None,
    x_source: str | None = None,
) -> uuid.UUID | None:
    """根据 operationId 前缀（如 ug-pay）与 Controller 名匹配或创建最多两级（父服务 -> 子服务）的 ApiService。"""
    svc_code, ctrl_name = extract_service_code_and_controller(operation_id, x_source)
    cn_clean = (service_name_cn or "").strip()
    top_id: uuid.UUID | None = None

    if svc_code:
        top_id = cache["top_by_code"].get(svc_code)
    if top_id is None and cn_clean:
        top_id = cache["top_by_name"].get(cn_clean.lower())
        if top_id is None:
            for existing_name, eid in cache["top_by_name"].items():
                if cn_clean.lower() in existing_name:
                    top_id = eid
                    break

    if top_id is None:
        if not svc_code and not cn_clean:
            return None
        cache["max_sort"] += 1
        if svc_code and cn_clean and svc_code not in cn_clean.lower():
            node_name = f"{svc_code} · {cn_clean}"[:100]
        else:
            node_name = (svc_code or cn_clean)[:100]
        new_svc = ApiService(name=node_name, parent_id=None, sort_order=cache["max_sort"])
        db.add(new_svc)
        await db.flush()
        top_id = new_svc.id
        cache["top_by_name"][node_name.lower()] = top_id
        cache["top_ids"].add(top_id)
        if svc_code:
            cache["top_by_code"][svc_code] = top_id
        cache["descendants_by_top"].setdefault(top_id, {})

    if ctrl_name:
        child_map = cache["descendants_by_top"].setdefault(top_id, {})
        ctrl_id = child_map.get(ctrl_name.lower())
        if ctrl_id:
            return ctrl_id
        # 未找到同名子服务时，直接挂到顶级父服务下（严格最多两级：父服务 -> 子服务）
        cache["max_sort"] += 1
        sub_svc = ApiService(name=ctrl_name[:100], parent_id=top_id, sort_order=cache["max_sort"])
        db.add(sub_svc)
        await db.flush()
        child_map[ctrl_name.lower()] = sub_svc.id
        return sub_svc.id
    return top_id


def _compact_portal_requirements(reqs_view: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """精简需求映射结构后缓存进同步源，避免冗余膨胀。"""
    compact: list[dict[str, Any]] = []
    for r in reqs_view or []:
        compact.append({
            "id": r.get("id"),
            "title": r.get("title"),
            "owner": r.get("owner") or "",
            "branch": r.get("branch") or "",
            "archived_on": r.get("archived_on"),
            "sources": r.get("sources") or [],
            "counts": r.get("counts") or {},
            "operations": [
                {
                    "operation_key": op.get("operation_key") or "",
                    "change": op.get("change") or "changed",
                    "change_label": op.get("change_label") or op.get("change") or "changed",
                    "title": op.get("title") or "",
                    "service": op.get("service") or "",
                    "side": op.get("side") or "",
                    "domain": op.get("domain") or "",
                    "change_summary": op.get("change_summary") or "",
                }
                for op in (r.get("operations") or [])
                if op.get("operation_key")
            ],
        })
    return compact


def _store_portal_requirements(src: ApiSyncSource, reqs_view: list[dict[str, Any]]) -> None:
    """将门户需求快照写入 default_generate_options（浅拷贝触发 SQLAlchemy JSONB 更新）。"""
    if reqs_view is None:
        return
    opts = dict(src.default_generate_options or {})
    opts["portal_requirements"] = _compact_portal_requirements(reqs_view)
    src.default_generate_options = opts


def _source_bound_filter(src: ApiSyncSource):
    """匹配直接绑定到当前同步源，或跨项目共享挂载到当前同步源目标项目(project_ids)的同空间资产。"""
    if src.target_project_id:
        pid_str = str(src.target_project_id)
        return or_(
            ApiAssetSyncBinding.source_id == src.id,
            and_(
                ApiAsset.space == src.target_space,
                or_(
                    ApiAsset.project_id == src.target_project_id,
                    ApiAsset.project_ids.contains([pid_str]),
                ),
            ),
        )
    return ApiAssetSyncBinding.source_id == src.id


async def _find_existing_space_asset(
    db: AsyncSession,
    space: str,
    operation_key: str,
    case_type: str = "positive",
) -> ApiAsset | None:
    """在目标空间按原始接口指纹 operation_key 查找已存在的主资产，优先命中已绑定同步源的主契约资产，避免误命中手工复制副本。"""
    if not operation_key:
        return None
    row = (
        await db.execute(
            select(ApiAsset)
            .outerjoin(ApiAssetSyncBinding, ApiAssetSyncBinding.asset_id == ApiAsset.id)
            .where(
                ApiAsset.space == space,
                ApiAsset.operation_key == operation_key,
                ApiAsset.case_type == case_type,
                ApiAsset.is_deleted == False,  # noqa: E712
            )
            .order_by(
                case((ApiAssetSyncBinding.case_variant == "positive_200", 0), else_=1).asc(),
                ApiAssetSyncBinding.id.is_(None).asc(),
                ApiAsset.created_at.asc(),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return row


async def _sync_requirement_refs_to_assets(
    db: AsyncSession,
    space: str,
    reqs_view: list[dict[str, Any]] | None,
    *,
    mark_missing_archived: bool = False,
    source_id: uuid.UUID | None = None,
) -> int:
    """
    将门户需求清单按 operation_key 幂等回填/合并到同空间接口资产的 requirement_refs 字段中。
    当 mark_missing_archived=True 时，若之前由同步写入(source='sync')的需求已从门户进行中清单消失，
    则自动标为 archived=True（保留历史记录不删除，不影响 source='manual' 人工项）。
    """
    if reqs_view is None:
        return 0
    op_to_reqs = build_opkey_to_requirement_refs(reqs_view)
    active_sync_ids = {
        str(r.get("id")).strip()
        for r in reqs_view
        if isinstance(r, dict) and r.get("id") and not r.get("archived_on")
    }
    updated = 0
    touched_ids: set[uuid.UUID] = set()

    if op_to_reqs:
        assets = (
            await db.execute(
                select(ApiAsset).where(
                    ApiAsset.space == space,
                    ApiAsset.operation_key.in_(list(op_to_reqs.keys())),
                    ApiAsset.is_deleted == False,  # noqa: E712
                )
            )
        ).scalars().all()
        for asset in assets:
            inc = op_to_reqs.get(asset.operation_key or "")
            if not inc:
                continue
            merged = merge_requirement_refs(asset.requirement_refs, inc)
            if merged != (asset.requirement_refs or []):
                asset.requirement_refs = merged
                updated += 1
            touched_ids.add(asset.id)

    if mark_missing_archived:
        stmt = select(ApiAsset).where(
            ApiAsset.space == space,
            ApiAsset.is_deleted == False,  # noqa: E712
            ApiAsset.requirement_refs.isnot(None),
        )
        if source_id is not None:
            src_obj = await db.get(ApiSyncSource, source_id)
            if src_obj is not None:
                stmt = stmt.join(ApiAssetSyncBinding, ApiAssetSyncBinding.asset_id == ApiAsset.id).where(
                    _source_bound_filter(src_obj)
                )
            else:
                stmt = stmt.join(ApiAssetSyncBinding, ApiAssetSyncBinding.asset_id == ApiAsset.id).where(
                    ApiAssetSyncBinding.source_id == source_id
                )
        space_assets = (await db.execute(stmt)).scalars().all()
        for asset in space_assets:
            refs = asset.requirement_refs or []
            if not isinstance(refs, list) or not refs:
                continue
            changed = False
            new_refs: list[dict[str, Any]] = []
            for r in refs:
                if not isinstance(r, dict):
                    continue
                item = dict(r)
                if item.get("source") == "sync" and str(item.get("id") or "") not in active_sync_ids:
                    if not item.get("archived"):
                        item["archived"] = True
                        changed = True
                new_refs.append(item)
            if changed:
                asset.requirement_refs = new_refs
                if asset.id not in touched_ids:
                    updated += 1
    return updated


def _get_sync_scope(src: ApiSyncSource) -> dict[str, Any]:
    """读取同步源明确的对比范围配置。"""
    opts = src.default_generate_options or {}
    scope = dict(opts.get("sync_scope") or {})
    return {
        "mode": scope.get("mode"),
        "domains": list(scope.get("domains") or []),
        "requirement_ids": list(scope.get("requirement_ids") or []),
        "operation_keys": list(scope.get("operation_keys") or []),
    }


def _save_sync_scope(src: ApiSyncSource, scope: dict[str, Any]) -> None:
    opts = dict(src.default_generate_options or {})
    opts["sync_scope"] = {
        "mode": scope.get("mode"),
        "domains": sorted({str(x) for x in (scope.get("domains") or []) if x}),
        "requirement_ids": list(dict.fromkeys(str(x) for x in (scope.get("requirement_ids") or []) if x)),
        "operation_keys": sorted({str(x) for x in (scope.get("operation_keys") or []) if x}),
    }
    src.default_generate_options = opts


def _compute_source_diff(
    src: ApiSyncSource,
    parsed: ParsedOpenAPISpec,
    bindings_with_assets: list[tuple[Any, Any]],
) -> tuple[dict[str, int], list[dict[str, Any]]]:
    """按同步源明确的订阅范围（按需求 / 按服务 / 仅已绑定）执行三方差异计算。"""
    scope = _get_sync_scope(src)
    portal_reqs = (src.default_generate_options or {}).get("portal_requirements") or []
    return compute_three_way_diff(
        remote_endpoints=parsed.endpoints,
        bindings_with_assets=bindings_with_assets,
        subscribed_services=src.subscribed_services or None,
        subscribed_sides=src.subscribed_sides or None,
        subscribed_domains=scope.get("domains") or None,
        subscribed_requirement_ids=scope.get("requirement_ids") or None,
        subscribed_operation_keys=scope.get("operation_keys") or None,
        portal_requirements=portal_reqs,
        scope_mode=scope.get("mode"),
    )


async def _serialize_source(db: AsyncSession, src: ApiSyncSource) -> ApiSyncSourceResponse:
    # 查询是否有待确认版本
    pending_ver = (
        await db.execute(
            select(ApiSyncVersion)
            .where(
                ApiSyncVersion.source_id == src.id,
                ApiSyncVersion.status.in_(["pending_review", "partially_applied"]),
            )
            .order_by(ApiSyncVersion.version_seq.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    pending_cnt = 0
    if pending_ver:
        s = pending_ver.diff_from_prev_summary or {}
        pending_cnt = int(s.get("added", 0)) + int(s.get("modified", 0)) + int(s.get("deprecated", 0))

    bound_rows = (
        await db.execute(
            select(ApiAssetSyncBinding.operation_key, ApiAssetSyncBinding.case_variant, ApiAssetSyncBinding.asset_id)
            .join(ApiAsset, ApiAsset.id == ApiAssetSyncBinding.asset_id)
            .where(
                _source_bound_filter(src),
                ApiAsset.is_deleted == False,  # noqa: E712
            )
        )
    ).all()
    bound_cnt = len(bound_rows)
    pos_asset_by_opkey: dict[str, str] = {
        op_key: str(asset_id)
        for op_key, variant, asset_id in bound_rows
        if variant == "positive_200"
    }

    raw_opts = dict(src.default_generate_options or {})
    cached_reqs = raw_opts.pop("portal_requirements", None) or []
    sync_scope = dict(raw_opts.pop("sync_scope", None) or {})
    enriched_reqs: list[dict[str, Any]] = []
    for r in cached_reqs:
        if not isinstance(r, dict) or not r.get("id"):
            continue
        matched_ids: list[str] = []
        changed_ids: list[str] = []
        asset_change_map: dict[str, str] = {}
        for op in r.get("operations") or []:
            ok = op.get("operation_key")
            ch = op.get("change") or "changed"
            if not ok or ch == "removed":
                continue
            aid = pos_asset_by_opkey.get(ok)
            if aid:
                if aid not in asset_change_map:
                    matched_ids.append(aid)
                    asset_change_map[aid] = ch
                if ch in ("added", "changed") and aid not in changed_ids:
                    changed_ids.append(aid)
        enriched_reqs.append({
            **r,
            "matched_asset_ids": matched_ids,
            "matched_changed_asset_ids": changed_ids,
            "asset_change_map": asset_change_map,
            "matched_count": len(matched_ids),
        })

    return ApiSyncSourceResponse(
        id=src.id,
        name=src.name,
        source_type=src.source_type,
        spec_url=src.spec_url,
        meta_url=src.meta_url,
        target_space=src.target_space,
        target_project_id=src.target_project_id,
        subscribed_services=list(src.subscribed_services or []),
        subscribed_sides=list(src.subscribed_sides or []),
        default_generate_options=raw_opts,
        sync_cron=src.sync_cron,
        auto_notify=bool(src.auto_notify),
        current_version_seq=int(src.current_version_seq or 0),
        last_spec_hash=src.last_spec_hash,
        last_synced_at=src.last_synced_at,
        pending_version_id=pending_ver.id if pending_ver else None,
        pending_change_count=pending_cnt,
        bound_asset_count=int(bound_cnt),
        sync_scope=sync_scope,
        requirements=enriched_reqs,
        created_at=src.created_at,
        updated_at=src.updated_at,
    )


def _preview_response_from_parsed(
    parsed: ParsedOpenAPISpec,
    meta: dict[str, Any] | None = None,
    requirements: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    services_list = []
    for svc_name, info in parsed.service_summary.items():
        services_list.append({
            "name": svc_name,
            "count": info["count"],
            "hash": info["hash"],
            "sides": info["sides"],
            "domains": info["domains"],
            "mock_biz_endpoint_count": info["mock_biz_endpoint_count"],
        })
    return {
        "title": parsed.title,
        "version": parsed.version,
        "description": parsed.description,
        "spec_hash": parsed.spec_hash,
        "endpoint_count": len(parsed.endpoints),
        "servers": parsed.servers,
        "global_mock_cases": parsed.global_mock_cases,
        "services": services_list,
        "requirements": requirements or [],
        "meta": meta or {},
    }


# ==============================================================================
# 1. 同步源 CRUD
# ==============================================================================


@router.get("/sources", response_model=list[ApiSyncSourceResponse])
async def list_sync_sources(
    project_id: uuid.UUID | None = Query(None),
    space: str | None = Query(None),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    stmt = select(ApiSyncSource).where(ApiSyncSource.is_deleted == False)  # noqa: E712
    if project_id:
        stmt = stmt.where(ApiSyncSource.target_project_id == project_id)
    if space:
        stmt = stmt.where(ApiSyncSource.target_space == space)
    stmt = stmt.order_by(ApiSyncSource.created_at.desc())
    sources = (await db.execute(stmt)).scalars().all()
    return [await _serialize_source(db, s) for s in sources]


@router.post("/sources", response_model=ApiSyncSourceResponse, status_code=201)
async def create_sync_source(
    payload: ApiSyncSourceCreate,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    require_space_write(user, payload.target_space or "test", owner_id=user.id)
    src = ApiSyncSource(
        name=payload.name.strip(),
        source_type=payload.source_type,
        spec_url=(payload.spec_url or "").strip() or None,
        meta_url=(payload.meta_url or "").strip() or None,
        target_space=payload.target_space or "test",
        target_project_id=payload.target_project_id,
        subscribed_services=payload.subscribed_services,
        subscribed_sides=payload.subscribed_sides,
        default_generate_options=payload.default_generate_options,
        sync_cron=payload.sync_cron,
        auto_notify=payload.auto_notify,
        created_by_id=user.id,
        updated_by_id=user.id,
    )
    db.add(src)
    await db.commit()
    await db.refresh(src)
    return await _serialize_source(db, src)


@router.put("/sources/{source_id}", response_model=ApiSyncSourceResponse)
async def update_sync_source(
    source_id: uuid.UUID,
    payload: ApiSyncSourceUpdate,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    src = await _get_source_or_404(db, source_id)
    require_space_write(user, src.target_space, owner_id=user.id)
    for attr in (
        "name", "spec_url", "meta_url", "subscribed_services", "subscribed_sides",
        "default_generate_options", "sync_cron", "auto_notify",
    ):
        val = getattr(payload, attr, None)
        if val is not None:
            setattr(src, attr, val)
    src.updated_by_id = user.id
    await db.commit()
    await db.refresh(src)
    return await _serialize_source(db, src)


@router.put("/sources/{source_id}/scope")
async def update_sync_source_scope(
    source_id: uuid.UUID,
    payload: SyncScopeUpdateRequest,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """手动调整同步源的对比/订阅范围（按需求 / 按服务 / 仅已绑定接口），并重算待确认版本差异。"""
    src = await _get_source_or_404(db, source_id)
    require_space_write(user, src.target_space, owner_id=user.id)

    if payload.subscribed_services is not None:
        src.subscribed_services = sorted({str(x).strip() for x in payload.subscribed_services if str(x).strip()})
    if payload.subscribed_sides is not None:
        src.subscribed_sides = sorted({str(x).strip() for x in payload.subscribed_sides if str(x).strip()})

    scope = _get_sync_scope(src)
    if payload.domains is not None:
        scope["domains"] = list(payload.domains)
    if payload.requirement_ids is not None:
        scope["requirement_ids"] = list(payload.requirement_ids)
    if payload.clear_operation_keys:
        scope["operation_keys"] = []

    if payload.mode in ("requirement", "service", "mixed", "bound_only"):
        scope["mode"] = payload.mode
        if payload.mode == "requirement" and payload.subscribed_services is None:
            src.subscribed_services = []
            scope["domains"] = []
        elif payload.mode == "bound_only":
            if payload.subscribed_services is None:
                src.subscribed_services = []
            scope["domains"] = []
    else:
        has_svc = bool(src.subscribed_services)
        has_req = bool(scope.get("requirement_ids") or scope.get("operation_keys"))
        if has_svc and has_req:
            scope["mode"] = "mixed"
        elif has_svc:
            scope["mode"] = "service"
        elif has_req:
            scope["mode"] = "requirement"
        else:
            scope["mode"] = "bound_only"

    _save_sync_scope(src, scope)
    src.updated_by_id = user.id

    # 同步刷新最新待确认版本的 diff_payload，消除旧范围遗留误报
    pending_ver = (
        await db.execute(
            select(ApiSyncVersion)
            .where(
                ApiSyncVersion.source_id == src.id,
                ApiSyncVersion.status.in_(["pending_review", "partially_applied"]),
            )
            .order_by(ApiSyncVersion.version_seq.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if pending_ver and pending_ver.raw_file_path:
        try:
            raw = load_compressed_spec(pending_ver.raw_file_path)
            parsed = parse_openapi_full(raw)
            rows = (
                await db.execute(
                    select(ApiAssetSyncBinding, ApiAsset)
                    .join(ApiAsset, ApiAsset.id == ApiAssetSyncBinding.asset_id)
                    .where(
                        _source_bound_filter(src),
                        ApiAsset.is_deleted == False,  # noqa: E712
                    )
                )
            ).all()
            summary, diff_items = _compute_source_diff(src, parsed, rows)
            pending_ver.diff_from_prev_summary = summary
            pending_ver.diff_payload = diff_items
            has_actionable = (summary["added"] + summary["modified"] + summary["deprecated"]) > 0
            pending_ver.status = "pending_review" if has_actionable else "applied"
            if not has_actionable:
                pending_ver.applied_by_id = user.id
                pending_ver.applied_at = _utc_now()
        except Exception:
            logger.exception("重算待确认版本差异失败 source_id=%s", source_id)

    await db.commit()
    await db.refresh(src)
    return await _serialize_source(db, src)


@router.delete("/sources/{source_id}")
async def delete_sync_source(
    source_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    src = await _get_source_or_404(db, source_id)
    require_space_write(user, src.target_space, owner_id=user.id)
    src.is_deleted = True
    src.deleted_at = _utc_now()
    src.updated_by_id = user.id
    await db.commit()
    return {"message": "已删除同步源"}


# ==============================================================================
# 2. 在线 / 本地 YAML 预览服务树
# ==============================================================================


@router.post("/preview-url")
async def preview_openapi_url(
    payload: PreviewUrlRequest,
    user: User = Depends(get_current_active_user),
):
    spec_url = payload.spec_url.strip()
    try:
        (raw, meta), portal_data = await asyncio.gather(
            fetch_spec_from_url(spec_url, payload.meta_url),
            fetch_portal_requirements(spec_url),
        )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"拉取 OpenAPI 地址失败: {exc}") from exc
    try:
        parsed = parse_openapi_full(raw)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"OpenAPI 解析失败: {exc}") from exc
    reqs_view = build_portal_requirements_view(portal_data, parsed)
    return _preview_response_from_parsed(parsed, meta, requirements=reqs_view)


@router.post("/preview-file")
async def preview_openapi_file(
    file: UploadFile = File(...),
    user: User = Depends(get_current_active_user),
):
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="上传文件为空")
    try:
        parsed = parse_openapi_full(raw)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"OpenAPI 解析失败: {exc}") from exc
    return _preview_response_from_parsed(parsed, {"filename": file.filename})


# ==============================================================================
# 3. 按服务导入 + 创建 v1 快照与绑定
# ==============================================================================


def _build_synced_tags(
    service: str,
    side: str | None,
    safety_tier: str,
    auth_mode: str,
    deprecated: bool = False,
) -> list[str]:
    tags: list[str] = []
    if side:
        tags.append(f"side:{side}")
    tags.extend([f"service:{service}", f"tier:{safety_tier}", f"auth:{auth_mode}"])
    if deprecated:
        tags.append("deprecated")
    return tags


def _merge_synced_tags(existing_tags: list[str] | None, sys_tags: list[str]) -> list[str]:
    custom = [
        str(t) for t in (existing_tags or [])
        if not str(t).startswith(("side:", "service:", "tier:", "auth:")) and t != "deprecated"
    ]
    return list(sys_tags) + custom


async def _do_import_endpoints(
    db: AsyncSession,
    src: ApiSyncSource,
    user: User,
    raw_bytes: bytes,
    parsed: ParsedOpenAPISpec,
    services: list[str],
    sides: list[str],
    version_label: str | None,
    generate_global_mock_cases: list[str],
    generate_biz_mock_cases: bool,
    overwrite_existing: bool,
    meta: dict[str, Any] | None = None,
    domains: list[str] | None = None,
    operation_keys: list[str] | None = None,
    requirement_id: str | None = None,
    requirement_title: str | None = None,
    merge_existing_safe: bool = False,
    mark_removed_operation_keys: list[str] | None = None,
    portal_requirements_view: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    svc_set = set(services or [])
    side_set = set(sides or [])
    domain_set = set(domains or [])
    op_key_set = set(operation_keys or [])
    removed_key_set = set(mark_removed_operation_keys or [])

    selected_eps = [
        ep for ep in parsed.endpoints
        if (not svc_set or ep.service in svc_set)
        and side_matches(ep.side, side_set)
        and (not domain_set or ep.domain in domain_set)
        and (not op_key_set or ep.operation_key in op_key_set)
    ]
    if not selected_eps and not removed_key_set:
        raise HTTPException(status_code=400, detail="所选服务/模块/需求下未匹配到任何接口")

    # 决定版本：若首次或 hash 变化，则创建新版本；若与当前版本 hash 一致（例如分批补导其他服务），复用当前版本
    latest_ver = (
        await db.execute(
            select(ApiSyncVersion)
            .where(ApiSyncVersion.source_id == src.id)
            .order_by(ApiSyncVersion.version_seq.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    if latest_ver and latest_ver.spec_hash == parsed.spec_hash:
        sync_ver = latest_ver
    else:
        next_seq = (int(src.current_version_seq or 0)) + 1
        rel_path = save_compressed_spec(str(src.id), next_seq, parsed.spec_hash, raw_bytes)
        prev_summary = (latest_ver.service_summary or {}) if latest_ver else {}
        svc_summary = {}
        for s_name, s_info in parsed.service_summary.items():
            prev_h = (prev_summary.get(s_name) or {}).get("hash")
            svc_summary[s_name] = {**s_info, "changed": prev_h is not None and prev_h != s_info["hash"]}
        sync_ver = ApiSyncVersion(
            source_id=src.id,
            version_seq=next_seq,
            version_label=version_label or f"v{next_seq}" + ("-初始基线" if next_seq == 1 else ""),
            spec_hash=parsed.spec_hash,
            git_commit=(meta or {}).get("gitCommit"),
            raw_file_path=rel_path,
            endpoint_count=len(parsed.endpoints),
            service_summary=svc_summary,
            global_mock_cases=parsed.global_mock_cases,
            diff_from_prev_summary={"added": len(selected_eps), "modified": 0, "deprecated": 0, "breaking": 0},
            diff_payload=[],
            status="applied",
            applied_by_id=user.id,
            applied_at=_utc_now(),
            created_by_id=user.id,
            updated_by_id=user.id,
        )
        db.add(sync_ver)
        await db.flush()
        src.current_version_seq = next_seq
        src.last_spec_hash = parsed.spec_hash

    # 查询已有绑定（含跨项目共享挂载到当前目标项目的资产），避免重复导入
    existing_rows = (
        await db.execute(
            select(ApiAssetSyncBinding, ApiAsset)
            .join(ApiAsset, ApiAsset.id == ApiAssetSyncBinding.asset_id)
            .where(
                _source_bound_filter(src),
                ApiAsset.is_deleted == False,  # noqa: E712
            )
        )
    ).all()
    existing_map: dict[tuple[str, str], tuple[ApiAssetSyncBinding, ApiAsset]] = {
        (b.operation_key, b.case_variant): (b, a) for b, a in existing_rows
    }

    global_case_lookup = {str(c.get("key")): c for c in (parsed.global_mock_cases or []) if isinstance(c, dict) and c.get("key")}
    module_cache: dict[tuple[uuid.UUID | None, str], uuid.UUID] = {}
    service_cache = await _load_service_lookup(db)
    ver_tag = f"v{sync_ver.version_seq}"

    # 排序基数
    max_sort = (
        await db.execute(
            select(func.max(ApiAsset.sort_key)).where(
                ApiAsset.space == src.target_space,
                ApiAsset.project_id == src.target_project_id,
            )
        )
    ).scalar_one_or_none()
    sort_cursor = Decimal(max_sort) if max_sort is not None else Decimal(0)

    imported_positive = 0
    merged_existing = 0
    marked_deprecated = 0
    imported_mock_cases = 0
    skipped = 0
    now = _utc_now()
    req_prefix = f"需求「{requirement_title or requirement_id}」" if (requirement_title or requirement_id) else ""

    for ep in selected_eps:
        mod_id = await _get_or_create_module_hierarchy(
            db, src.target_project_id, [ep.service, ep.side, ep.domain], module_cache
        )
        svc_id = await _resolve_or_create_service_id(
            db, service_cache, ep.service, ep.operation_id, ep.x_source
        )
        pos_key = (ep.operation_key, "positive_200")
        pos_tags = _build_synced_tags(ep.service, ep.side, ep.safety_tier, ep.auth_mode, ep.deprecated)

        if pos_key in existing_map:
            b, a = existing_map[pos_key]
            if svc_id and a.service_id is None:
                a.service_id = svc_id
            if overwrite_existing:
                a.config = ep.config
                a.version = ver_tag
                a.module_id = mod_id
                if svc_id:
                    a.service_id = svc_id
                a.tags = _merge_synced_tags(a.tags, pos_tags)
                a.updated_by_id = user.id
                b.service_name = ep.service
                b.side = ep.side
                b.domain = ep.domain
                b.auth_mode = ep.auth_mode
                b.sign_mode = ep.sign_mode
                b.safety_tier = ep.safety_tier
                b.base_schema_snapshot = ep.schema_snapshot
                b.base_sample_snapshot = ep.sample_snapshot
                b.mock_cases = ep.mock_cases
                b.synced_version_seq = sync_ver.version_seq
                b.last_synced_at = now
                db.add(
                    ApiAssetRevision(
                        asset_id=a.id,
                        sync_version_id=sync_ver.id,
                        sync_version_seq=sync_ver.version_seq,
                        revision_no=await _next_revision_no(db, a.id),
                        change_type="sync_overwritten",
                        change_summary=f"{req_prefix}重新导入覆盖 ({ver_tag})".strip(),
                        field_diffs=[],
                        config_snapshot=copy.deepcopy(ep.config),
                        operator_id=user.id,
                    )
                )
                imported_positive += 1
            elif merge_existing_safe:
                _, ep_diffs = compute_three_way_diff(
                    remote_endpoints=[ep],
                    bindings_with_assets=[(b, a)],
                    subscribed_services=None,
                    subscribed_sides=None,
                )
                mod_item = next((d for d in ep_diffs if d.get("change_type") == "modified"), None)
                if mod_item:
                    new_cfg, applied_diffs = apply_safe_merge_to_config(
                        local_config=a.config or {},
                        diff_item=mod_item,
                        mode="merge_safe",
                    )
                    a.config = new_cfg
                    a.version = ver_tag
                    if a.project_id == src.target_project_id or a.module_id is None:
                        a.module_id = mod_id
                    a.project_ids = merge_project_ids(a.project_ids, a.project_id, src.target_project_id)
                    if svc_id:
                        a.service_id = svc_id
                    a.tags = _merge_synced_tags(a.tags, pos_tags)
                    a.updated_by_id = user.id
                    b.operation_id = ep.operation_id or b.operation_id
                    b.service_name = ep.service
                    b.side = ep.side
                    b.domain = ep.domain
                    b.auth_mode = ep.auth_mode
                    b.sign_mode = ep.sign_mode
                    b.safety_tier = ep.safety_tier
                    b.base_schema_snapshot = ep.schema_snapshot
                    b.base_sample_snapshot = ep.sample_snapshot
                    b.mock_cases = ep.mock_cases
                    b.is_deprecated = ep.deprecated
                    b.synced_version_seq = sync_ver.version_seq
                    b.last_synced_at = now
                    summary_parts = [f"{d['location']}.{d['field']}({d.get('applied_action', d['change_type'])})" for d in applied_diffs[:6]]
                    db.add(
                        ApiAssetRevision(
                            asset_id=a.id,
                            sync_version_id=sync_ver.id,
                            sync_version_seq=sync_ver.version_seq,
                            revision_no=await _next_revision_no(db, a.id),
                            change_type="sync_merged",
                            change_summary=f"{req_prefix}安全合入 ({ver_tag}): " + ("、".join(summary_parts) if summary_parts else "刷新元信息与快照"),
                            field_diffs=applied_diffs,
                            config_snapshot=copy.deepcopy(new_cfg),
                            operator_id=user.id,
                        )
                    )
                    merged_existing += 1
                else:
                    # 无字段变动时仅刷新绑定版本与 mock_cases
                    b.mock_cases = ep.mock_cases
                    b.last_synced_at = now
                    skipped += 1
            else:
                skipped += 1
        else:
            # 防多项目重复同步：同空间若已存在相同 operation_key 的正向主资产，直接复用不新建重复条目
            existing_space_asset = await _find_existing_space_asset(
                db, src.target_space, ep.operation_key, case_type="positive"
            )
            if existing_space_asset is not None:
                if existing_space_asset.service_id is None and svc_id is not None:
                    existing_space_asset.service_id = svc_id
                existing_space_asset.project_ids = merge_project_ids(
                    existing_space_asset.project_ids,
                    existing_space_asset.project_id,
                    src.target_project_id,
                )
                existing_space_asset.updated_by_id = user.id
                has_binding = (
                    await db.execute(
                        select(ApiAssetSyncBinding.id).where(
                            ApiAssetSyncBinding.asset_id == existing_space_asset.id
                        ).limit(1)
                    )
                ).scalar_one_or_none()
                if not has_binding:
                    db.add(
                        ApiAssetSyncBinding(
                            asset_id=existing_space_asset.id,
                            source_id=src.id,
                            operation_key=ep.operation_key,
                            operation_id=ep.operation_id,
                            case_variant="positive_200",
                            service_name=ep.service,
                            side=ep.side,
                            domain=ep.domain,
                            auth_mode=ep.auth_mode,
                            sign_mode=ep.sign_mode,
                            safety_tier=ep.safety_tier,
                            synced_version_seq=sync_ver.version_seq,
                            base_schema_snapshot=ep.schema_snapshot,
                            base_sample_snapshot=ep.sample_snapshot,
                            mock_cases=ep.mock_cases,
                            is_deprecated=ep.deprecated,
                            last_synced_at=now,
                        )
                    )
                merged_existing += 1
            else:
                sort_cursor += Decimal(1)
                asset = ApiAsset(
                    name=ep.summary,
                    case_name="正向 200",
                    case_type="positive",
                    version=ver_tag,
                    protocol_type=ProtocolType.HTTP,
                    project_id=src.target_project_id,
                    project_ids=merge_project_ids([], src.target_project_id),
                    module_id=mod_id,
                    service_id=svc_id,
                    config=ep.config,
                    description=ep.description or None,
                    tags=pos_tags,
                    operation_key=ep.operation_key,
                    space=src.target_space,
                    sort_key=sort_cursor,
                    created_by_id=user.id,
                    updated_by_id=user.id,
                )
                db.add(asset)
                await db.flush()

                binding = ApiAssetSyncBinding(
                    asset_id=asset.id,
                    source_id=src.id,
                    operation_key=ep.operation_key,
                    operation_id=ep.operation_id,
                    case_variant="positive_200",
                    service_name=ep.service,
                    side=ep.side,
                    domain=ep.domain,
                    auth_mode=ep.auth_mode,
                    sign_mode=ep.sign_mode,
                    safety_tier=ep.safety_tier,
                    synced_version_seq=sync_ver.version_seq,
                    base_schema_snapshot=ep.schema_snapshot,
                    base_sample_snapshot=ep.sample_snapshot,
                    mock_cases=ep.mock_cases,
                    is_deprecated=ep.deprecated,
                    last_synced_at=now,
                )
                db.add(binding)
                db.add(
                    ApiAssetRevision(
                        asset_id=asset.id,
                        sync_version_id=sync_ver.id,
                        sync_version_seq=sync_ver.version_seq,
                        revision_no=1,
                        change_type="imported",
                        change_summary=f"{req_prefix}首次导入 ({ver_tag})" if req_prefix else f"从「{src.name}」首次导入 ({ver_tag})",
                        field_diffs=[],
                        config_snapshot=copy.deepcopy(ep.config),
                        operator_id=user.id,
                    )
                )
                existing_map[pos_key] = (binding, asset)
                imported_positive += 1

        # 可选派生通用 Mock 异常资产
        for g_key in generate_global_mock_cases or []:
            gc = global_case_lookup.get(str(g_key))
            if not gc:
                continue
            variant = f"mock_{g_key}"
            if (ep.operation_key, variant) in existing_map:
                continue
            m_cfg = build_mock_variant_config(
                ep.config,
                case_key=str(g_key),
                expected_code=gc.get("code", 200),
                expected_http_status=int(gc.get("httpStatus", 200)),
            )
            sort_cursor += Decimal(1)
            m_asset = ApiAsset(
                name=f"{ep.summary} [Mock:{g_key} {gc.get('label', '')}]"[:200],
                case_name=f"Mock异常 {g_key} {gc.get('label', '')}".strip(),
                case_type="exception",
                version=ver_tag,
                protocol_type=ProtocolType.HTTP,
                project_id=src.target_project_id,
                module_id=mod_id,
                service_id=svc_id,
                config=m_cfg,
                description=f"Mock 通用异常场景：{gc.get('message', '')}",
                tags=["mock-case", f"side:{ep.side}", f"mock:{g_key}", f"service:{ep.service}"],
                operation_key=ep.operation_key,
                space=src.target_space,
                sort_key=sort_cursor,
                created_by_id=user.id,
                updated_by_id=user.id,
            )
            db.add(m_asset)
            await db.flush()
            db.add(
                ApiAssetSyncBinding(
                    asset_id=m_asset.id,
                    source_id=src.id,
                    operation_key=ep.operation_key,
                    operation_id=ep.operation_id,
                    case_variant=variant,
                    service_name=ep.service,
                    side=ep.side,
                    domain=ep.domain,
                    auth_mode=ep.auth_mode,
                    sign_mode=ep.sign_mode,
                    safety_tier="isolated_only",
                    synced_version_seq=sync_ver.version_seq,
                    base_schema_snapshot=ep.schema_snapshot,
                    base_sample_snapshot=ep.sample_snapshot,
                    mock_cases=[],
                    is_deprecated=ep.deprecated,
                    last_synced_at=now,
                )
            )
            imported_mock_cases += 1

        # 可选派生接口专属 x-mock-cases 业务异常资产
        if generate_biz_mock_cases and ep.mock_cases:
            for mc in ep.mock_cases:
                ck = str(mc.get("case") or "")
                if not ck:
                    continue
                variant = f"mock_biz:{ck}"[:80]
                if (ep.operation_key, variant) in existing_map:
                    continue
                m_cfg = build_mock_variant_config(
                    ep.config,
                    case_key=ck,
                    expected_code=mc.get("code"),
                    expected_http_status=int(mc.get("status") or 200),
                )
                sort_cursor += Decimal(1)
                m_asset = ApiAsset(
                    name=f"{ep.summary} [业务异常:{mc.get('code')} {ck}]"[:200],
                    case_name=f"业务异常 {mc.get('code')} {mc.get('message', ck)}"[:255],
                    case_type="exception",
                    version=ver_tag,
                    protocol_type=ProtocolType.HTTP,
                    project_id=src.target_project_id,
                    project_ids=merge_project_ids([], src.target_project_id),
                    module_id=mod_id,
                    service_id=svc_id,
                    config=m_cfg,
                    description=f"专属业务异常({ck}): {mc.get('message', '')}",
                    tags=["mock-case", f"side:{ep.side}", "mock:biz", f"service:{ep.service}"],
                    operation_key=ep.operation_key,
                    space=src.target_space,
                    sort_key=sort_cursor,
                    created_by_id=user.id,
                    updated_by_id=user.id,
                )
                db.add(m_asset)
                await db.flush()
                db.add(
                    ApiAssetSyncBinding(
                        asset_id=m_asset.id,
                        source_id=src.id,
                        operation_key=ep.operation_key,
                        operation_id=ep.operation_id,
                        case_variant=variant,
                        service_name=ep.service,
                        side=ep.side,
                        domain=ep.domain,
                        auth_mode=ep.auth_mode,
                        sign_mode=ep.sign_mode,
                        safety_tier="isolated_only",
                        synced_version_seq=sync_ver.version_seq,
                        base_schema_snapshot=ep.schema_snapshot,
                        base_sample_snapshot=ep.sample_snapshot,
                        mock_cases=[],
                        is_deprecated=ep.deprecated,
                        last_synced_at=now,
                    )
                )
                imported_mock_cases += 1

    # 标记需求中已下线的本地接口为 deprecated
    for rem_key in removed_key_set:
        pair = existing_map.get((rem_key, "positive_200"))
        if not pair:
            continue
        b, a = pair
        if b.is_deprecated:
            continue
        tags = list(a.tags or [])
        if "deprecated" not in tags:
            tags.append("deprecated")
        a.tags = tags
        a.version = ver_tag
        a.updated_by_id = user.id
        b.is_deprecated = True
        b.synced_version_seq = sync_ver.version_seq
        b.last_synced_at = now
        db.add(
            ApiAssetRevision(
                asset_id=a.id,
                sync_version_id=sync_ver.id,
                sync_version_seq=sync_ver.version_seq,
                revision_no=await _next_revision_no(db, a.id),
                change_type="deprecated",
                change_summary=f"{req_prefix}下线接口标记废弃 ({ver_tag})".strip(),
                field_diffs=[],
                config_snapshot=copy.deepcopy(a.config or {}),
                operator_id=user.id,
            )
        )
        marked_deprecated += 1

    # 更新同步源明确订阅范围（按需求拉取不污染 subscribed_services，按服务拉取才记录 subscribed_services）
    if portal_requirements_view is not None:
        _store_portal_requirements(src, portal_requirements_view)
        await _sync_requirement_refs_to_assets(
            db, src.target_space, portal_requirements_view, mark_missing_archived=True, source_id=src.id
        )

    is_req_import = bool(requirement_id or op_key_set) and not svc_set
    scope = _get_sync_scope(src)
    if is_req_import:
        if requirement_id:
            scope["requirement_ids"] = list(dict.fromkeys(scope.get("requirement_ids", []) + [requirement_id]))
        imported_keys = [ep.operation_key for ep in selected_eps]
        scope["operation_keys"] = sorted(set(scope.get("operation_keys") or []) | set(imported_keys))
        scope["mode"] = "mixed" if (src.subscribed_services) else "requirement"
    else:
        had_svc_before = bool(src.subscribed_services)
        merged_services = sorted(set(src.subscribed_services or []) | svc_set)
        src.subscribed_services = merged_services
        if side_set:
            src.subscribed_sides = sorted(set(src.subscribed_sides or []) | side_set)
        elif had_svc_before and src.subscribed_sides:
            # 后续整服务导入未限定端类型（勾选全部端）时放开端限制
            src.subscribed_sides = []
        if domain_set:
            scope["domains"] = sorted(set(scope.get("domains") or []) | domain_set)
        else:
            scope["domains"] = []
        scope["mode"] = "mixed" if scope.get("requirement_ids") else "service"
    _save_sync_scope(src, scope)

    src.last_synced_at = now
    src.updated_by_id = user.id

    await db.commit()
    return {
        "version_id": str(sync_ver.id),
        "version_seq": sync_ver.version_seq,
        "version_label": sync_ver.version_label,
        "imported_positive": imported_positive,
        "merged_existing": merged_existing,
        "marked_deprecated": marked_deprecated,
        "imported_mock_cases": imported_mock_cases,
        "skipped": skipped,
        "requirement_id": requirement_id,
        "subscribed_services": list(src.subscribed_services or []),
        "sync_scope": _get_sync_scope(src),
    }


@router.post("/sources/{source_id}/import")
async def import_from_sync_source(
    source_id: uuid.UUID,
    payload: ImportFromSourceRequest,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    src = await _get_source_or_404(db, source_id)
    require_space_write(user, src.target_space, owner_id=user.id)
    if not src.spec_url:
        raise HTTPException(status_code=400, detail="同步源未配置在线 spec_url，请使用上传文件导入")
    try:
        (raw, meta), portal_data = await asyncio.gather(
            fetch_spec_from_url(src.spec_url, src.meta_url),
            fetch_portal_requirements(src.spec_url),
        )
        parsed = parse_openapi_full(raw)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"拉取 OpenAPI 失败: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"OpenAPI 解析失败: {exc}") from exc

    reqs_view = build_portal_requirements_view(portal_data, parsed)
    return await _do_import_endpoints(
        db=db,
        src=src,
        user=user,
        raw_bytes=raw,
        parsed=parsed,
        services=payload.services,
        sides=payload.sides,
        version_label=payload.version_label,
        generate_global_mock_cases=payload.generate_global_mock_cases,
        generate_biz_mock_cases=payload.generate_biz_mock_cases,
        overwrite_existing=payload.overwrite_existing,
        meta=meta,
        domains=payload.domains,
        operation_keys=payload.operation_keys,
        requirement_id=payload.requirement_id,
        requirement_title=payload.requirement_title,
        merge_existing_safe=payload.merge_existing_safe,
        mark_removed_operation_keys=payload.mark_removed_operation_keys,
        portal_requirements_view=reqs_view if portal_data.get("requirements") is not None else None,
    )


@router.post("/sources/{source_id}/import-file")
async def import_file_to_sync_source(
    source_id: uuid.UUID,
    file: UploadFile = File(...),
    services_json: str = Form("[]"),
    sides_json: str = Form("[]"),
    version_label: str | None = Form(None),
    generate_global_mock_cases_json: str = Form("[]"),
    generate_biz_mock_cases: bool = Form(False),
    overwrite_existing: bool = Form(False),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    src = await _get_source_or_404(db, source_id)
    require_space_write(user, src.target_space, owner_id=user.id)
    raw = await file.read()
    try:
        parsed = parse_openapi_full(raw)
        services = json.loads(services_json or "[]")
        sides = json.loads(sides_json or "[]")
        gen_global = json.loads(generate_global_mock_cases_json or "[]")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"文件或参数解析失败: {exc}") from exc

    if not services:
        services = list(parsed.service_summary.keys())

    return await _do_import_endpoints(
        db=db,
        src=src,
        user=user,
        raw_bytes=raw,
        parsed=parsed,
        services=services,
        sides=sides,
        version_label=version_label,
        generate_global_mock_cases=gen_global,
        generate_biz_mock_cases=generate_biz_mock_cases,
        overwrite_existing=overwrite_existing,
        meta={"filename": file.filename},
    )


# ==============================================================================
# 4. 检查更新（自动升版 vN）+ 三方差异查看与确认合入
# ==============================================================================


async def _run_check_diff(
    db: AsyncSession,
    src: ApiSyncSource,
    user: User,
    raw_bytes: bytes,
    parsed: ParsedOpenAPISpec,
    force: bool = False,
    version_label: str | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now = _utc_now()
    src.last_synced_at = now

    if not force and src.last_spec_hash and src.last_spec_hash == parsed.spec_hash:
        await db.commit()
        return {
            "changed": False,
            "message": "远端规范内容未发生变化（SHA256 一致），无需升版",
            "current_version_seq": src.current_version_seq,
        }

    # 读取当前已绑定的正向资产（含跨项目共享挂载到当前项目的同空间资产）
    rows = (
        await db.execute(
            select(ApiAssetSyncBinding, ApiAsset)
            .join(ApiAsset, ApiAsset.id == ApiAssetSyncBinding.asset_id)
            .where(
                _source_bound_filter(src),
                ApiAsset.is_deleted == False,  # noqa: E712
            )
        )
    ).all()

    summary, diff_items = _compute_source_diff(src, parsed, rows)

    prev_ver = (
        await db.execute(
            select(ApiSyncVersion)
            .where(ApiSyncVersion.source_id == src.id)
            .order_by(ApiSyncVersion.version_seq.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    prev_svc_summary = (prev_ver.service_summary or {}) if prev_ver else {}

    svc_summary = {}
    for s_name, s_info in parsed.service_summary.items():
        prev_h = (prev_svc_summary.get(s_name) or {}).get("hash")
        svc_summary[s_name] = {
            **s_info,
            "changed": prev_h is None or prev_h != s_info["hash"],
        }

    next_seq = int(src.current_version_seq or 0) + 1
    rel_path = save_compressed_spec(str(src.id), next_seq, parsed.spec_hash, raw_bytes)
    has_actionable = (summary["added"] + summary["modified"] + summary["deprecated"]) > 0

    ver = ApiSyncVersion(
        source_id=src.id,
        version_seq=next_seq,
        version_label=version_label or f"v{next_seq}",
        spec_hash=parsed.spec_hash,
        git_commit=(meta or {}).get("gitCommit"),
        raw_file_path=rel_path,
        endpoint_count=len(parsed.endpoints),
        service_summary=svc_summary,
        global_mock_cases=parsed.global_mock_cases,
        diff_from_prev_summary=summary,
        diff_payload=diff_items,
        status="pending_review" if has_actionable else "applied",
        applied_by_id=None if has_actionable else user.id,
        applied_at=None if has_actionable else now,
        created_by_id=user.id,
        updated_by_id=user.id,
    )
    db.add(ver)
    src.current_version_seq = next_seq
    src.last_spec_hash = parsed.spec_hash
    src.updated_by_id = user.id
    await db.commit()
    await db.refresh(ver)

    return {
        "changed": True,
        "version_id": str(ver.id),
        "version_seq": ver.version_seq,
        "version_label": ver.version_label,
        "status": ver.status,
        "summary": summary,
        "diff_count": len(diff_items),
        "service_summary": svc_summary,
    }


@router.post("/sources/{source_id}/refresh-requirements", response_model=ApiSyncSourceResponse)
async def refresh_source_requirements(
    source_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """刷新同源 Mock 门户需求清单缓存（不重新生成版本或覆盖本地接口）。"""
    src = await _get_source_or_404(db, source_id)
    if not src.spec_url:
        raise HTTPException(status_code=400, detail="同步源未配置在线 spec_url")
    try:
        (raw, _), portal_data = await asyncio.gather(
            fetch_spec_from_url(src.spec_url, src.meta_url),
            fetch_portal_requirements(src.spec_url),
        )
        parsed = parse_openapi_full(raw)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"拉取门户需求失败: {exc}") from exc
    reqs_view = build_portal_requirements_view(portal_data, parsed)
    _store_portal_requirements(src, reqs_view)
    await _sync_requirement_refs_to_assets(
        db, src.target_space, reqs_view, mark_missing_archived=True, source_id=src.id
    )
    src.updated_by_id = user.id
    await db.commit()
    await db.refresh(src)
    return await _serialize_source(db, src)


@router.post("/sources/{source_id}/backfill-services")
async def backfill_source_services(
    source_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """为同步源已导入但缺少 service_id 的历史接口自动匹配/补齐微服务树归属。"""
    src = await _get_source_or_404(db, source_id)
    require_space_write(user, src.target_space, owner_id=user.id)
    rows = (
        await db.execute(
            select(ApiAssetSyncBinding, ApiAsset)
            .join(ApiAsset, ApiAsset.id == ApiAssetSyncBinding.asset_id)
            .where(
                _source_bound_filter(src),
                ApiAsset.is_deleted == False,  # noqa: E712
            )
        )
    ).all()
    service_cache = await _load_service_lookup(db)
    updated = 0
    for binding, asset in rows:
        if asset.service_id is not None and asset.service_id not in service_cache["top_ids"]:
            continue
        svc_id = await _resolve_or_create_service_id(
            db, service_cache, binding.service_name, binding.operation_id
        )
        if svc_id and svc_id != asset.service_id:
            asset.service_id = svc_id
            updated += 1
    await db.commit()
    return {"updated": updated, "total_checked": len(rows)}


@router.post("/sources/{source_id}/check-diff")
async def check_source_diff(
    source_id: uuid.UUID,
    payload: CheckDiffRequest,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    src = await _get_source_or_404(db, source_id)
    require_space_write(user, src.target_space, owner_id=user.id)
    if not src.spec_url:
        raise HTTPException(status_code=400, detail="同步源未配置在线 spec_url")
    try:
        (raw, meta), portal_data = await asyncio.gather(
            fetch_spec_from_url(src.spec_url, src.meta_url),
            fetch_portal_requirements(src.spec_url),
        )
        parsed = parse_openapi_full(raw)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"拉取 OpenAPI 失败: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"OpenAPI 解析失败: {exc}") from exc

    if portal_data.get("requirements"):
        reqs_view = build_portal_requirements_view(portal_data, parsed)
        _store_portal_requirements(src, reqs_view)
        await _sync_requirement_refs_to_assets(
            db, src.target_space, reqs_view, mark_missing_archived=True, source_id=src.id
        )

    return await _run_check_diff(db, src, user, raw, parsed, payload.force, payload.version_label, meta)


@router.post("/sources/{source_id}/check-diff-file")
async def check_source_diff_file(
    source_id: uuid.UUID,
    file: UploadFile = File(...),
    force: bool = Form(False),
    version_label: str | None = Form(None),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """通过上传新版 YAML 触发升版与三方 Diff（便于离线验证 v1 → v2 演进流程）。"""
    src = await _get_source_or_404(db, source_id)
    require_space_write(user, src.target_space, owner_id=user.id)
    raw = await file.read()
    try:
        parsed = parse_openapi_full(raw)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"OpenAPI 解析失败: {exc}") from exc
    return await _run_check_diff(db, src, user, raw, parsed, force, version_label, {"filename": file.filename})


@router.get("/sources/{source_id}/versions")
async def list_source_versions(
    source_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    await _get_source_or_404(db, source_id)
    versions = (
        await db.execute(
            select(ApiSyncVersion)
            .where(ApiSyncVersion.source_id == source_id)
            .order_by(ApiSyncVersion.version_seq.desc())
        )
    ).scalars().all()
    return [
        {
            "id": str(v.id),
            "source_id": str(v.source_id),
            "version_seq": v.version_seq,
            "version_label": v.version_label or f"v{v.version_seq}",
            "spec_hash": v.spec_hash,
            "git_commit": v.git_commit,
            "endpoint_count": v.endpoint_count,
            "service_summary": v.service_summary or {},
            "diff_from_prev_summary": v.diff_from_prev_summary or {},
            "status": v.status,
            "created_at": v.created_at,
            "applied_at": v.applied_at,
        }
        for v in versions
    ]


@router.put("/versions/{version_id}")
async def update_version_meta(
    version_id: uuid.UUID,
    payload: VersionLabelUpdate,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    ver = await db.get(ApiSyncVersion, version_id)
    if not ver:
        raise HTTPException(status_code=404, detail="规范版本不存在")
    src = await _get_source_or_404(db, ver.source_id)
    require_space_write(user, src.target_space, owner_id=user.id)
    if payload.version_label is not None:
        ver.version_label = payload.version_label.strip() or f"v{ver.version_seq}"
    if payload.status in ("pending_review", "partially_applied", "applied", "ignored"):
        ver.status = payload.status
    ver.updated_by_id = user.id
    await db.commit()
    return {"id": str(ver.id), "version_label": ver.version_label, "status": ver.status}


@router.get("/versions/{version_id}/diff")
async def get_version_diff(
    version_id: uuid.UUID,
    recompute: bool = Query(True, description="待确认状态默认按当前最新本地资产实时重算三方 Diff"),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    ver = await db.get(ApiSyncVersion, version_id)
    if not ver:
        raise HTTPException(status_code=404, detail="规范版本不存在")
    src = await _get_source_or_404(db, ver.source_id)

    summary = ver.diff_from_prev_summary or {}
    diff_items = ver.diff_payload or []

    # 若仍在待确认状态且有归档快照，实时基于最新本地资产重算，确保能看到测试刚刚改过的真实数据！
    if recompute and ver.status in ("pending_review", "partially_applied") and ver.raw_file_path:
        try:
            raw = load_compressed_spec(ver.raw_file_path)
            parsed = parse_openapi_full(raw)
            rows = (
                await db.execute(
                    select(ApiAssetSyncBinding, ApiAsset)
                    .join(ApiAsset, ApiAsset.id == ApiAssetSyncBinding.asset_id)
                    .where(
                        _source_bound_filter(src),
                        ApiAsset.is_deleted == False,  # noqa: E712
                    )
                )
            ).all()
            summary, diff_items = _compute_source_diff(src, parsed, rows)
            ver.diff_from_prev_summary = summary
            ver.diff_payload = diff_items
            if (summary.get("added", 0) + summary.get("modified", 0) + summary.get("deprecated", 0)) == 0:
                ver.status = "applied"
            await db.commit()
        except Exception:
            pass

    return {
        "version_id": str(ver.id),
        "version_seq": ver.version_seq,
        "version_label": ver.version_label or f"v{ver.version_seq}",
        "status": ver.status,
        "summary": summary,
        "items": diff_items,
    }


@router.post("/versions/{version_id}/apply")
async def apply_version_diff(
    version_id: uuid.UUID,
    payload: ApplyVersionDiffRequest,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    ver = await db.get(ApiSyncVersion, version_id)
    if not ver:
        raise HTTPException(status_code=404, detail="规范版本不存在")
    src = await _get_source_or_404(db, ver.source_id)
    require_space_write(user, src.target_space, owner_id=user.id)

    diff_map = {item["operation_key"]: item for item in (ver.diff_payload or [])}
    module_cache: dict[tuple[uuid.UUID | None, str], uuid.UUID] = {}
    service_cache = await _load_service_lookup(db)
    ver_tag = f"v{ver.version_seq}"
    now = _utc_now()

    counts = {"imported": 0, "merged": 0, "overwritten": 0, "deprecated": 0, "ignored": 0}

    for dec in payload.decisions:
        item = diff_map.get(dec.operation_key)
        if not item or dec.action == "ignore":
            counts["ignored"] += 1
            continue

        if dec.action == "import_new" and item.get("change_type") == "added":
            mod_id = await _get_or_create_module_hierarchy(
                db, src.target_project_id, [item["service"], item["side"], item["domain"]], module_cache
            )
            svc_id = await _resolve_or_create_service_id(
                db, service_cache, item["service"], item.get("operation_id")
            )
            rcfg = item.get("remote_config") or {}
            existing_space_asset = await _find_existing_space_asset(
                db, src.target_space, item["operation_key"], case_type="positive"
            )
            if existing_space_asset is not None:
                if existing_space_asset.service_id is None and svc_id is not None:
                    existing_space_asset.service_id = svc_id
                existing_space_asset.project_ids = merge_project_ids(
                    existing_space_asset.project_ids,
                    existing_space_asset.project_id,
                    src.target_project_id,
                )
                existing_space_asset.updated_by_id = user.id
                counts["merged"] += 1
                continue
            asset = ApiAsset(
                name=item["summary"],
                case_name="正向 200",
                case_type="positive",
                version=ver_tag,
                protocol_type=ProtocolType.HTTP,
                project_id=src.target_project_id,
                project_ids=merge_project_ids([], src.target_project_id),
                module_id=mod_id,
                service_id=svc_id,
                config=rcfg,
                description=item.get("description") or None,
                tags=_build_synced_tags(
                    service=item["service"],
                    side=item.get("side"),
                    safety_tier=item.get("safety_tier", "isolated_only"),
                    auth_mode=item.get("remote_auth_mode", "required"),
                ),
                operation_key=item["operation_key"],
                space=src.target_space,
                created_by_id=user.id,
                updated_by_id=user.id,
            )
            db.add(asset)
            await db.flush()
            db.add(
                ApiAssetSyncBinding(
                    asset_id=asset.id,
                    source_id=src.id,
                    operation_key=item["operation_key"],
                    operation_id=item.get("operation_id"),
                    case_variant="positive_200",
                    service_name=item["service"],
                    side=item["side"],
                    domain=item["domain"],
                    auth_mode=item.get("remote_auth_mode") or "required",
                    sign_mode=item.get("remote_sign_mode") or "none",
                    safety_tier=item.get("safety_tier") or "isolated_only",
                    synced_version_seq=ver.version_seq,
                    base_schema_snapshot=item.get("remote_schema_snapshot") or {},
                    base_sample_snapshot=item.get("remote_sample_snapshot") or {},
                    mock_cases=item.get("remote_mock_cases") or [],
                    is_deprecated=False,
                    last_synced_at=now,
                )
            )
            db.add(
                ApiAssetRevision(
                    asset_id=asset.id,
                    sync_version_id=ver.id,
                    sync_version_seq=ver.version_seq,
                    revision_no=1,
                    change_type="imported",
                    change_summary=f"差异同步新增导入 ({ver_tag})",
                    field_diffs=[],
                    config_snapshot=copy.deepcopy(rcfg),
                    operator_id=user.id,
                )
            )
            counts["imported"] += 1
            continue

        asset_id_str = item.get("asset_id")
        if not asset_id_str:
            continue
        asset = await db.get(ApiAsset, uuid.UUID(asset_id_str))
        binding = (
            await db.execute(
                select(ApiAssetSyncBinding).where(ApiAssetSyncBinding.asset_id == uuid.UUID(asset_id_str))
            )
        ).scalar_one_or_none()
        if not asset or not binding:
            continue

        if dec.action == "mark_deprecated":
            tags = list(asset.tags or [])
            if "deprecated" not in tags:
                tags.append("deprecated")
            asset.tags = tags
            asset.version = ver_tag
            asset.updated_by_id = user.id
            binding.is_deprecated = True
            binding.synced_version_seq = ver.version_seq
            binding.last_synced_at = now
            db.add(
                ApiAssetRevision(
                    asset_id=asset.id,
                    sync_version_id=ver.id,
                    sync_version_seq=ver.version_seq,
                    revision_no=await _next_revision_no(db, asset.id),
                    change_type="deprecated",
                    change_summary=f"标记为已废弃 ({ver_tag})",
                    field_diffs=[],
                    config_snapshot=copy.deepcopy(asset.config or {}),
                    operator_id=user.id,
                )
            )
            counts["deprecated"] += 1
            continue

        if dec.action in ("merge_safe", "overwrite_sample"):
            new_cfg, applied_diffs = apply_safe_merge_to_config(
                local_config=asset.config or {},
                diff_item=item,
                mode=dec.action,
                field_decisions=dec.field_decisions,
            )
            asset.config = new_cfg
            asset.version = ver_tag
            if asset.service_id is None:
                asset.service_id = await _resolve_or_create_service_id(
                    db, service_cache, item.get("service") or binding.service_name, item.get("operation_id") or binding.operation_id
                )
            asset.updated_by_id = user.id

            binding.base_schema_snapshot = item.get("remote_schema_snapshot") or binding.base_schema_snapshot
            binding.base_sample_snapshot = item.get("remote_sample_snapshot") or binding.base_sample_snapshot
            binding.mock_cases = item.get("remote_mock_cases") if item.get("remote_mock_cases") is not None else binding.mock_cases
            binding.auth_mode = item.get("remote_auth_mode") or binding.auth_mode
            binding.sign_mode = item.get("remote_sign_mode") or binding.sign_mode
            binding.side = item.get("side") or binding.side
            binding.synced_version_seq = ver.version_seq
            binding.last_synced_at = now
            asset.tags = _merge_synced_tags(
                asset.tags,
                _build_synced_tags(
                    service=binding.service_name,
                    side=binding.side,
                    safety_tier=binding.safety_tier,
                    auth_mode=binding.auth_mode,
                    deprecated=binding.is_deprecated,
                ),
            )

            summary_parts = [f"{d['location']}.{d['field']}({d.get('applied_action', d['change_type'])})" for d in applied_diffs[:6]]
            change_summary = (
                f"{'安全合入' if dec.action == 'merge_safe' else '覆盖示例'} ({ver_tag}): "
                + ("、".join(summary_parts) if summary_parts else "刷新元信息与快照")
            )
            db.add(
                ApiAssetRevision(
                    asset_id=asset.id,
                    sync_version_id=ver.id,
                    sync_version_seq=ver.version_seq,
                    revision_no=await _next_revision_no(db, asset.id),
                    change_type="sync_merged" if dec.action == "merge_safe" else "sync_overwritten",
                    change_summary=change_summary,
                    field_diffs=applied_diffs,
                    config_snapshot=copy.deepcopy(new_cfg),
                    operator_id=user.id,
                )
            )
            if dec.action == "merge_safe":
                counts["merged"] += 1
            else:
                counts["overwritten"] += 1

            # 同步更新引用该资产的下游测试步骤（TestStep）的请求定义
            from app.models.test_step import TestStep
            linked_steps = (
                await db.execute(
                    select(TestStep).where(
                        TestStep.asset_id == asset.id,
                        TestStep.is_deleted == False,  # noqa: E712
                    )
                )
            ).scalars().all()
            for step in linked_steps:
                scfg = dict(step.step_config or {})
                scfg["method"] = new_cfg.get("method", scfg.get("method"))
                scfg["url"] = new_cfg.get("url", scfg.get("url"))
                scfg["headers"] = new_cfg.get("headers", {})
                scfg["params"] = new_cfg.get("params", {})
                scfg["body"] = new_cfg.get("body")
                scfg["body_type"] = new_cfg.get("body_type", "none")
                step.step_config = scfg
                counts["synced_steps"] = counts.get("synced_steps", 0) + 1

    # 更新版本处理状态
    total_items = len(ver.diff_payload or [])
    handled = counts["imported"] + counts["merged"] + counts["overwritten"] + counts["deprecated"]
    if handled >= total_items or total_items == 0:
        ver.status = "applied"
    elif handled > 0:
        ver.status = "partially_applied"
    ver.applied_by_id = user.id
    ver.applied_at = now

    cached_reqs = (src.default_generate_options or {}).get("portal_requirements")
    if cached_reqs:
        await _sync_requirement_refs_to_assets(db, src.target_space, cached_reqs)

    await db.commit()
    return {"status": ver.status, "counts": counts}


# ==============================================================================
# 5. 跨版本对比（vA <-> vB）
# ==============================================================================


@router.get("/sources/{source_id}/compare")
async def compare_source_versions(
    source_id: uuid.UUID,
    from_version: int = Query(..., ge=1),
    to_version: int = Query(..., ge=1),
    service: str | None = Query(None),
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    await _get_source_or_404(db, source_id)
    v_from = (
        await db.execute(
            select(ApiSyncVersion).where(
                ApiSyncVersion.source_id == source_id,
                ApiSyncVersion.version_seq == from_version,
            )
        )
    ).scalar_one_or_none()
    v_to = (
        await db.execute(
            select(ApiSyncVersion).where(
                ApiSyncVersion.source_id == source_id,
                ApiSyncVersion.version_seq == to_version,
            )
        )
    ).scalar_one_or_none()
    if not v_from or not v_to:
        raise HTTPException(status_code=404, detail="指定的对比版本不存在")
    if not v_from.raw_file_path or not v_to.raw_file_path:
        raise HTTPException(status_code=400, detail="历史版本缺少原始快照文件，无法跨版本对比")

    spec_from = parse_openapi_full(load_compressed_spec(v_from.raw_file_path))
    spec_to = parse_openapi_full(load_compressed_spec(v_to.raw_file_path))
    result = compare_two_specs(spec_from, spec_to, service_filter=service)
    return {
        "from_version": {"seq": v_from.version_seq, "label": v_from.version_label or f"v{v_from.version_seq}"},
        "to_version": {"seq": v_to.version_seq, "label": v_to.version_label or f"v{v_to.version_seq}"},
        "service": service,
        **result,
    }


# ==============================================================================
# 6. 单接口绑定元信息、演进历史与一键回滚
# ==============================================================================


@router.get("/assets/{asset_id}/binding")
async def get_asset_sync_binding(
    asset_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    binding = (
        await db.execute(select(ApiAssetSyncBinding).where(ApiAssetSyncBinding.asset_id == asset_id))
    ).scalar_one_or_none()
    if not binding:
        return {"bound": False, "global_mock_cases": [], "mock_cases": []}

    latest_ver = (
        await db.execute(
            select(ApiSyncVersion)
            .where(ApiSyncVersion.source_id == binding.source_id)
            .order_by(ApiSyncVersion.version_seq.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    global_cases = (latest_ver.global_mock_cases if latest_ver and latest_ver.global_mock_cases else [])
    mock_base_url = None
    src = await db.get(ApiSyncSource, binding.source_id)
    if src and src.spec_url and src.spec_url.startswith(("http://", "https://")):
        from urllib.parse import urlsplit
        parsed_u = urlsplit(src.spec_url)
        if parsed_u.scheme and parsed_u.netloc:
            mock_base_url = f"{parsed_u.scheme}://{parsed_u.netloc}"
    return {
        "bound": True,
        "source_id": str(binding.source_id),
        "mock_base_url": mock_base_url,
        "operation_key": binding.operation_key,
        "case_variant": binding.case_variant,
        "service_name": binding.service_name,
        "side": binding.side,
        "domain": binding.domain,
        "auth_mode": binding.auth_mode,
        "sign_mode": binding.sign_mode,
        "safety_tier": binding.safety_tier,
        "synced_version_seq": binding.synced_version_seq,
        "is_deprecated": binding.is_deprecated,
        "mock_cases": binding.mock_cases or [],
        "global_mock_cases": global_cases,
        "last_synced_at": binding.last_synced_at,
    }


@router.get("/assets/{asset_id}/revisions")
async def list_asset_revisions(
    asset_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    revs = (
        await db.execute(
            select(ApiAssetRevision)
            .where(ApiAssetRevision.asset_id == asset_id)
            .order_by(ApiAssetRevision.revision_no.desc())
            .limit(50)
        )
    ).scalars().all()
    return [
        {
            "id": str(r.id),
            "revision_no": r.revision_no,
            "sync_version_seq": r.sync_version_seq,
            "change_type": r.change_type,
            "change_summary": r.change_summary,
            "field_diffs": r.field_diffs or [],
            "config_snapshot": r.config_snapshot or {},
            "created_at": r.created_at,
        }
        for r in revs
    ]


@router.post("/assets/{asset_id}/rollback/{revision_id}")
async def rollback_asset_revision(
    asset_id: uuid.UUID,
    revision_id: uuid.UUID,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    asset = await db.get(ApiAsset, asset_id)
    if not asset or asset.is_deleted:
        raise HTTPException(status_code=404, detail="接口资产不存在")
    require_space_write(user, asset.space, owner_id=asset.owner_id)

    target_rev = await db.get(ApiAssetRevision, revision_id)
    if not target_rev or target_rev.asset_id != asset.id:
        raise HTTPException(status_code=404, detail="目标修订记录不存在")

    restored_cfg = copy.deepcopy(target_rev.config_snapshot or {})
    asset.config = restored_cfg
    if target_rev.sync_version_seq:
        asset.version = f"v{target_rev.sync_version_seq}"
    asset.updated_by_id = user.id

    new_rev = ApiAssetRevision(
        asset_id=asset.id,
        sync_version_id=target_rev.sync_version_id,
        sync_version_seq=target_rev.sync_version_seq,
        revision_no=await _next_revision_no(db, asset.id),
        change_type="rollback",
        change_summary=f"回滚到历史修订 r{target_rev.revision_no}"
        + (f" (v{target_rev.sync_version_seq})" if target_rev.sync_version_seq else ""),
        field_diffs=[],
        config_snapshot=restored_cfg,
        operator_id=user.id,
    )
    db.add(new_rev)
    await db.commit()
    return {"message": f"已回滚到修订 r{target_rev.revision_no}", "revision_no": new_rev.revision_no}


# ==============================================================================
# 7. 按需派生独立 Mock 异常用例 & 一键 Mock 契约异常矩阵验证
# ==============================================================================


@router.post("/sources/{source_id}/derive-mock-cases")
async def derive_mock_cases_for_assets(
    source_id: uuid.UUID,
    payload: DeriveMockCasesRequest,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    src = await _get_source_or_404(db, source_id)
    require_space_write(user, src.target_space, owner_id=user.id)

    latest_ver = (
        await db.execute(
            select(ApiSyncVersion)
            .where(ApiSyncVersion.source_id == src.id)
            .order_by(ApiSyncVersion.version_seq.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    global_cases = (latest_ver.global_mock_cases if latest_ver and latest_ver.global_mock_cases else [])
    global_lookup = {str(c.get("key")): c for c in global_cases if isinstance(c, dict) and c.get("key")}

    rows = (
        await db.execute(
            select(ApiAsset, ApiAssetSyncBinding)
            .outerjoin(ApiAssetSyncBinding, ApiAssetSyncBinding.asset_id == ApiAsset.id)
            .where(ApiAsset.id.in_(payload.asset_ids), ApiAsset.is_deleted == False)  # noqa: E712
        )
    ).all()

    created = 0
    skipped = 0
    now = _utc_now()
    for asset, binding in rows:
        op_key = binding.operation_key if binding else f"{(asset.config or {}).get('method', 'GET')} {(asset.config or {}).get('url', '')}"
        existing_variants = set(
            (
                await db.execute(
                    select(ApiAssetSyncBinding.case_variant)
                    .join(ApiAsset, ApiAsset.id == ApiAssetSyncBinding.asset_id)
                    .where(
                        ApiAssetSyncBinding.source_id == src.id,
                        ApiAssetSyncBinding.operation_key == op_key,
                        ApiAsset.is_deleted == False,  # noqa: E712
                    )
                )
            ).scalars().all()
        )
        targets: list[tuple[str, str, str, Any, int, str]] = []
        for g_key in payload.global_cases:
            gc = global_lookup.get(str(g_key))
            if gc:
                targets.append((
                    f"mock_{g_key}",
                    str(g_key),
                    f"Mock异常 {g_key} {gc.get('label', '')}".strip(),
                    gc.get("code", 200),
                    int(gc.get("httpStatus", 200)),
                    str(gc.get("message", "")),
                ))
        if payload.include_biz_cases and binding and binding.mock_cases:
            for mc in binding.mock_cases:
                ck = str(mc.get("case") or "")
                if ck:
                    targets.append((
                        f"mock_biz:{ck}"[:80],
                        ck,
                        f"业务异常 {mc.get('code')} {mc.get('message', ck)}"[:255],
                        mc.get("code"),
                        int(mc.get("status") or 200),
                        str(mc.get("message", "")),
                    ))

        for variant, header_val, case_name, exp_code, exp_http, desc in targets:
            if variant in existing_variants:
                skipped += 1
                continue
            m_cfg = build_mock_variant_config(asset.config or {}, header_val, exp_code, exp_http)
            m_asset = ApiAsset(
                name=f"{asset.name} [{case_name}]"[:200],
                case_name=case_name,
                case_type="exception",
                version=asset.version,
                protocol_type=ProtocolType.HTTP,
                project_id=asset.project_id,
                module_id=asset.module_id,
                config=m_cfg,
                description=desc or None,
                tags=["mock-case", f"mock:{header_val}"],
                operation_key=op_key,
                space=asset.space,
                created_by_id=user.id,
                updated_by_id=user.id,
            )
            db.add(m_asset)
            await db.flush()
            db.add(
                ApiAssetSyncBinding(
                    asset_id=m_asset.id,
                    source_id=src.id,
                    operation_key=op_key,
                    case_variant=variant,
                    service_name=binding.service_name if binding else "",
                    side=binding.side if binding else "",
                    domain=binding.domain if binding else "",
                    safety_tier="isolated_only",
                    synced_version_seq=binding.synced_version_seq if binding else (src.current_version_seq or 1),
                    last_synced_at=now,
                )
            )
            existing_variants.add(variant)
            created += 1

    await db.commit()
    return {"created": created, "skipped": skipped}


def _subst(val: Any, env_vars: dict[str, str]) -> Any:
    if isinstance(val, str):
        return _VAR_SUB_RE.sub(lambda m: env_vars.get(m.group(1), m.group(0)), val)
    if isinstance(val, dict):
        return {k: _subst(v, env_vars) for k, v in val.items()}
    if isinstance(val, list):
        return [_subst(v, env_vars) for v in val]
    return val


@router.post("/mock-matrix-run")
async def run_mock_matrix(
    payload: MockMatrixRunRequest,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """
    一键 Mock 契约异常矩阵验证（零资产膨胀）：
    对选中的正向基准接口并发执行 200 + 401/403/601/602/500/slow + 专属 x-mock-cases，
    验证 HTTP 状态码、$.code 业务码及慢接口延迟，返回完整矩阵报告。
    """
    env_vars: dict[str, str] = {}
    base_url = (payload.base_url or "").strip().rstrip("/")
    if payload.environment_id:
        env = await load_env(db, payload.environment_id)
        if env:
            _, merged_vars, _ = await resolve_env_context(db, env, env.space, env.owner_id)
            env_vars.update(merged_vars)
            if "auth_token" in merged_vars and "token" not in merged_vars:
                env_vars["token"] = merged_vars["auth_token"]
            elif "token" in merged_vars and "auth_token" not in merged_vars:
                env_vars["auth_token"] = merged_vars["token"]
            if not base_url:
                base_url = (merged_vars.get("base_url") or merged_vars.get("BASE_URL") or "").strip().rstrip("/")
    if base_url:
        # 显式传入的 Mock Server 地址优先覆盖环境里的 base_url，避免误打真实环境
        env_vars["base_url"] = base_url
        env_vars["BASE_URL"] = base_url

    rows = (
        await db.execute(
            select(ApiAsset, ApiAssetSyncBinding)
            .outerjoin(ApiAssetSyncBinding, ApiAssetSyncBinding.asset_id == ApiAsset.id)
            .where(ApiAsset.id.in_(payload.asset_ids), ApiAsset.is_deleted == False)  # noqa: E712
        )
    ).all()
    if not rows:
        raise HTTPException(status_code=404, detail="未找到可执行的接口资产")

    # 动态读取同步源最新版本中从 OpenAPI 解析出的 x-mock-global-cases，不硬编码
    source_ids = {b.source_id for _, b in rows if b and b.source_id}
    global_lookup: dict[str, dict[str, Any]] = {}
    if source_ids:
        ver_rows = (
            await db.execute(
                select(ApiSyncVersion)
                .where(ApiSyncVersion.source_id.in_(source_ids))
                .order_by(ApiSyncVersion.version_seq.desc())
            )
        ).scalars().all()
        seen_src = set()
        for v in ver_rows:
            if v.source_id in seen_src:
                continue
            seen_src.add(v.source_id)
            for gc in (v.global_mock_cases or []):
                if isinstance(gc, dict) and gc.get("key"):
                    global_lookup.setdefault(str(gc["key"]), gc)
    sem = asyncio.Semaphore(payload.concurrency)

    async def _run_one_case(
        client: httpx.AsyncClient,
        cfg: dict[str, Any],
        case_key: str,
        label: str,
        exp_http: int,
        exp_code: Any,
        min_delay_ms: int = 0,
    ) -> dict[str, Any]:
        method = str(cfg.get("method") or "GET").upper()
        raw_url = str(_subst(cfg.get("url") or "", env_vars))
        url = raw_url if raw_url.startswith(("http://", "https://")) else f"{base_url}/{raw_url.lstrip('/')}"
        headers = {str(k): str(v) for k, v in (_subst(cfg.get("headers") or {}, env_vars)).items()}
        params = _subst(cfg.get("params") or {}, env_vars)
        if case_key != "200":
            headers["X-Mock-Case"] = case_key

        body_type = cfg.get("body_type") or "none"
        body_raw = _subst(cfg.get("body"), env_vars)
        req_kwargs: dict[str, Any] = {"headers": headers, "params": params}
        if method in ("POST", "PUT", "PATCH", "DELETE"):
            if body_type == "json":
                if isinstance(body_raw, str):
                    try:
                        req_kwargs["json"] = json.loads(body_raw) if body_raw.strip() else {}
                    except Exception:
                        req_kwargs["content"] = body_raw
                elif body_raw is not None:
                    req_kwargs["json"] = body_raw
            elif body_type == "form" and isinstance(body_raw, dict):
                req_kwargs["data"] = body_raw
            elif body_type == "multipart":
                req_kwargs["data"] = body_raw if isinstance(body_raw, dict) else {}

        t0 = time.perf_counter()
        async with sem:
            try:
                resp = await client.request(method, url, **req_kwargs)
                elapsed_ms = int((time.perf_counter() - t0) * 1000)
                actual_http = resp.status_code
                actual_code = None
                actual_msg = None
                resp_body_text = ""
                try:
                    j = resp.json()
                    if isinstance(j, dict):
                        actual_code = j.get("code")
                        actual_msg = j.get("message")
                    resp_body_text = json.dumps(j, ensure_ascii=False, indent=2)[:8000]
                except Exception:
                    resp_body_text = (resp.text or "")[:8000]

                passed = actual_http == exp_http
                errors: list[str] = []
                if actual_http != exp_http:
                    errors.append(f"HTTP {actual_http} != {exp_http}")
                if exp_code is not None and str(actual_code) != str(exp_code):
                    passed = False
                    errors.append(f"$.code={actual_code} != {exp_code}")
                if min_delay_ms and elapsed_ms < min_delay_ms:
                    passed = False
                    errors.append(f"耗时 {elapsed_ms}ms < 期望 {min_delay_ms}ms")

                return {
                    "case_key": case_key,
                    "label": label,
                    "passed": passed,
                    "http_status": actual_http,
                    "expected_code": exp_code,
                    "actual_code": actual_code,
                    "message": actual_msg,
                    "elapsed_ms": elapsed_ms,
                    "error": "; ".join(errors) if errors else None,
                    "response_body": resp_body_text,
                    "response_headers": dict(resp.headers),
                }
            except Exception as exc:
                return {
                    "case_key": case_key,
                    "label": label,
                    "passed": False,
                    "http_status": None,
                    "expected_code": exp_code,
                    "actual_code": None,
                    "message": None,
                    "elapsed_ms": int((time.perf_counter() - t0) * 1000),
                    "error": str(exc),
                    "response_body": None,
                    "response_headers": {},
                }

    async def _run_endpoint(asset: ApiAsset, binding: ApiAssetSyncBinding | None) -> dict[str, Any]:
        cfg = asset.config or {}
        tasks = []
        for gk in payload.global_cases:
            if gk == "200":
                tasks.append(_run_one_case(client, cfg, "200", "正向 200", 200, 200, 0))
            elif gk in global_lookup:
                gc = global_lookup[gk]
                min_ms = 2500 if gk == "slow" else 0
                tasks.append(
                    _run_one_case(
                        client, cfg, gk, gc["label"], int(gc.get("httpStatus", 200)), gc.get("code"), min_ms
                    )
                )
            else:
                exp_code = 200 if gk == "slow" else (int(gk) if gk.isdigit() else None)
                min_ms = 2500 if gk == "slow" else 0
                tasks.append(_run_one_case(client, cfg, gk, gk, 200, exp_code, min_ms))
        if payload.include_biz_cases and binding and binding.mock_cases:
            for mc in binding.mock_cases:
                ck = str(mc.get("case") or "")
                if ck:
                    tasks.append(
                        _run_one_case(
                            client,
                            cfg,
                            ck,
                            f"业务:{mc.get('code')} {mc.get('message', ck)}",
                            int(mc.get("status") or 200),
                            mc.get("code"),
                            0,
                        )
                    )
        case_results = await asyncio.gather(*tasks)
        ep_passed = sum(1 for r in case_results if r["passed"])
        return {
            "asset_id": str(asset.id),
            "name": asset.name,
            "method": cfg.get("method"),
            "url": cfg.get("url"),
            "service_name": binding.service_name if binding else "",
            "total": len(case_results),
            "passed": ep_passed,
            "failed": len(case_results) - ep_passed,
            "cases": case_results,
        }

    async with httpx.AsyncClient(timeout=payload.timeout_seconds, verify=False) as client:
        results = list(await asyncio.gather(*[_run_endpoint(asset, binding) for asset, binding in rows]))

    total_cases = sum(ep["total"] for ep in results)
    passed_cases = sum(ep["passed"] for ep in results)

    return {
        "base_url": base_url,
        "endpoint_count": len(results),
        "total_cases": total_cases,
        "passed_cases": passed_cases,
        "failed_cases": total_cases - passed_cases,
        "pass_rate": round((passed_cases / total_cases) * 100, 1) if total_cases else 0.0,
        "results": results,
    }


# ==============================================================================
# 8. AI 自动编排、自愈测试与人工复核保存（阶段 3）
# ==============================================================================


@router.post("/ai-auto-test/start")
async def start_ai_auto_test_job(
    payload: AiAutoTestRunRequest,
    user: User = Depends(get_current_active_user),
):
    """启动后台异步 AI 自动测试任务，避免 Nginx 60s / Gunicorn 120s 超时，并支持前端实时轮询与断点续询。"""
    from app.core.database import async_session_factory
    from app.core.redis import redis_client
    from app.services.api_test.ai_auto_tester import run_ai_auto_test

    job_id = str(uuid.uuid4())
    redis_key = f"ai_auto_test:job:{job_id}"
    runner_name = (
        getattr(user, "full_name", None)
        or getattr(user, "username", None)
        or getattr(user, "email", None)
        or "unknown"
    )
    init_state: dict[str, Any] = {
        "job_id": job_id,
        "status": "running",
        "space": payload.space,
        "project_id": str(payload.project_id) if payload.project_id else None,
        "scope_type": payload.scope_type,
        "scope_id": payload.scope_id,
        "scope_label": payload.scope_label,
        "runner_id": str(user.id),
        "runner_name": runner_name,
        "created_at": _utc_now().isoformat(),
        "progress": {
            "phase": "init",
            "completed": 0,
            "total": len(payload.asset_ids) if payload.asset_ids else 0,
            "message": "正在刷新环境 Token 并分块分析接口优先级...",
            "logs": ["正在初始化任务..."],
            "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        },
        "report": None,
        "error": None,
    }
    await redis_client.set(redis_key, json.dumps(init_state, ensure_ascii=False), ex=_AI_AUTO_TEST_JOB_TTL)
    await redis_client.lpush(_AI_AUTO_TEST_INDEX_KEY, job_id)
    await redis_client.ltrim(_AI_AUTO_TEST_INDEX_KEY, 0, 49)

    async def _bg_worker() -> None:
        state = dict(init_state)

        async def _on_progress(ev: dict[str, Any]) -> None:
            logs = list(state["progress"].get("logs") or [])
            msg = ev.get("message")
            if msg and (not logs or logs[-1] != msg):
                logs.append(msg)
            state["progress"] = {
                "phase": ev.get("phase", "running"),
                "completed": ev.get("completed", 0),
                "total": ev.get("total", len(payload.asset_ids) or 1),
                "message": msg or "",
                "logs": logs[-30:],
                "token_usage": ev.get("token_usage") or state["progress"].get("token_usage") or {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            }
            await redis_client.set(redis_key, json.dumps(state, ensure_ascii=False), ex=_AI_AUTO_TEST_JOB_TTL)

        try:
            async with async_session_factory() as bg_db:
                bg_user = await bg_db.get(User, user.id)
                report = await run_ai_auto_test(
                    db=bg_db,
                    asset_ids=payload.asset_ids,
                    project_id=payload.project_id,
                    environment_id=payload.environment_id,
                    refresh_token=payload.refresh_token,
                    read_only_only=payload.read_only_only,
                    max_heal_rounds=payload.max_heal_rounds,
                    batch_size=payload.batch_size,
                    model_id=payload.model_id,
                    user=bg_user,
                    progress_cb=_on_progress,
                )
            state["status"] = "completed"
            state["report"] = report
            state["progress"]["completed"] = report.get("total", state["progress"]["total"])
            state["progress"]["total"] = report.get("total", state["progress"]["total"])
            state["progress"]["message"] = "AI 自动测试全部完成"
            state["progress"]["token_usage"] = report.get("token_usage") or state["progress"].get("token_usage")
        except Exception as exc:
            logger.exception("AI 自动测试后台任务失败 job_id=%s", job_id)
            state["status"] = "failed"
            state["error"] = str(exc)
        await redis_client.set(redis_key, json.dumps(state, ensure_ascii=False), ex=_AI_AUTO_TEST_JOB_TTL)

    asyncio.create_task(_bg_worker())
    return {"job_id": job_id, "status": "running"}


@router.get("/ai-auto-test/jobs")
async def list_ai_auto_test_jobs(
    space: str | None = Query(None, description="按空间过滤：dev / test"),
    scope_type: str | None = Query(None, description="按上下文类型过滤"),
    scope_id: str | None = Query(None, description="按上下文 ID 过滤"),
    project_id: str | None = Query(None, description="按项目 ID 过滤"),
    only_mine: bool = Query(False, description="仅看当前用户触发的任务"),
    include_unscoped: bool = Query(True, description="是否包含早期无上下文标签的记录"),
    limit: int = Query(20, ge=1, le=50),
    user: User = Depends(get_current_active_user),
):
    """列出近期 AI 自动测试任务摘要（用于断点续询恢复与按范围筛选报告历史）。"""
    from app.core.redis import redis_client

    indexed = await redis_client.lrange(_AI_AUTO_TEST_INDEX_KEY, 0, 49)
    all_keys = await redis_client.keys("ai_auto_test:job:*")
    seen: set[str] = set()
    ordered_ids: list[str] = []
    for jid in indexed:
        if jid and jid not in seen:
            seen.add(jid)
            ordered_ids.append(jid)
    for key in all_keys:
        jid = key.rsplit(":", 1)[-1]
        if jid and jid not in seen:
            seen.add(jid)
            ordered_ids.append(jid)

    if not ordered_ids:
        return []

    raw_list = await redis_client.mget([f"ai_auto_test:job:{jid}" for jid in ordered_ids])
    my_uid = str(user.id)
    # 开发空间（个人空间）强制只返回本人记录，避免团队成员草稿彼此干扰
    enforce_mine = only_mine or space == "dev"

    items: list[dict[str, Any]] = []
    for jid, raw in zip(ordered_ids, raw_list):
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue

        rec_space = data.get("space")
        rec_runner_id = data.get("runner_id")
        rec_project_id = data.get("project_id")
        rec_scope_type = data.get("scope_type")
        rec_scope_id = data.get("scope_id")

        if enforce_mine and rec_runner_id and rec_runner_id != my_uid:
            continue
        if enforce_mine and not rec_runner_id and not include_unscoped:
            continue
        if space and rec_space and rec_space != space:
            continue
        if space and not rec_space and not include_unscoped:
            continue

        if scope_type and scope_id and scope_id != "all":
            matched = (rec_scope_type == scope_type and rec_scope_id == scope_id) or (
                scope_type == "project" and rec_project_id == scope_id
            )
            if not matched:
                if not (include_unscoped and not rec_scope_type and not rec_project_id):
                    continue
        elif project_id and project_id not in ("all", "none"):
            if rec_project_id != project_id and not (
                rec_scope_type == "project" and rec_scope_id == project_id
            ):
                if not (include_unscoped and not rec_scope_type and not rec_project_id):
                    continue

        rep = data.get("report") or {}
        items.append({
            "job_id": data.get("job_id") or jid,
            "status": data.get("status"),
            "space": rec_space,
            "project_id": rec_project_id,
            "scope_type": rec_scope_type,
            "scope_id": rec_scope_id,
            "scope_label": data.get("scope_label"),
            "runner_id": rec_runner_id,
            "runner_name": data.get("runner_name"),
            "created_at": data.get("created_at"),
            "progress": data.get("progress"),
            "error": data.get("error"),
            "summary": {
                "environment_name": rep.get("environment_name"),
                "ai_model": rep.get("ai_model"),
                "total": rep.get("total", 0),
                "passed_direct": rep.get("passed_direct", 0),
                "passed_healed": rep.get("passed_healed", 0),
                "failed": rep.get("failed", 0),
                "skipped": rep.get("skipped", 0),
                "duration_ms": rep.get("duration_ms", 0),
                "token_usage": rep.get("token_usage"),
            } if rep else None,
        })

    items.sort(key=lambda x: x.get("created_at") or "", reverse=True)
    return items[:limit]


@router.get("/ai-auto-test/status/{job_id}")
async def get_ai_auto_test_status(
    job_id: str,
    user: User = Depends(get_current_active_user),
):
    """查询异步 AI 自动测试任务实时进度与最终报告。"""
    from app.core.redis import redis_client

    raw = await redis_client.get(f"ai_auto_test:job:{job_id}")
    if not raw:
        raise HTTPException(status_code=404, detail="任务不存在或已过期")
    return json.loads(raw)


@router.post("/ai-auto-test/run")
async def run_ai_auto_test_endpoint(
    payload: AiAutoTestRunRequest,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """
    AI 自动编排执行与异常自愈测试：
    - 仅在内存运行，不直接修改数据库资产；
    - 返回完整测试报告供人工复核，复核后可选择「保存配置」或「放弃配置」。
    """
    from app.services.api_test.ai_auto_tester import run_ai_auto_test

    try:
        return await run_ai_auto_test(
            db=db,
            asset_ids=payload.asset_ids,
            project_id=payload.project_id,
            environment_id=payload.environment_id,
            refresh_token=payload.refresh_token,
            read_only_only=payload.read_only_only,
            max_heal_rounds=payload.max_heal_rounds,
            batch_size=payload.batch_size,
            model_id=payload.model_id,
            user=user,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/ai-auto-test/save")
async def save_ai_auto_test_configs(
    payload: AiAutoTestSaveRequest,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """人工复核通过后，将 AI 自愈/验证通过的接口配置持久化到 ApiAsset，并写入修订历史。"""
    now = _utc_now()
    saved = 0
    for item in payload.items:
        asset = await db.get(ApiAsset, item.asset_id)
        if not asset or asset.is_deleted:
            continue
        require_space_write(user, asset.space, owner_id=asset.owner_id)

        new_cfg = copy.deepcopy(item.config or {})
        asset.config = new_cfg
        asset.debug_status = "success"
        asset.last_debug_at = now
        asset.debug_error = None
        asset.updated_by_id = user.id

        binding = (
            await db.execute(select(ApiAssetSyncBinding).where(ApiAssetSyncBinding.asset_id == asset.id))
        ).scalar_one_or_none()
        summary = item.summary or (
            f"AI 自动测试通过并保存配置"
            + (f"（绑定脚本：{item.bound_pre_script_name}）" if item.bound_pre_script_name else "")
        )
        db.add(
            ApiAssetRevision(
                asset_id=asset.id,
                sync_version_seq=binding.synced_version_seq if binding else None,
                revision_no=await _next_revision_no(db, asset.id),
                change_type="ai_healed",
                change_summary=summary,
                field_diffs=[],
                config_snapshot=new_cfg,
                operator_id=user.id,
            )
        )
        saved += 1

    await db.commit()
    return {"saved": saved, "message": f"已保存 {saved} 条通过的配置并记入修订历史"}


# ===========================================================================
# AI 自动测试：环境变量就绪度预检、执行后体检 Diff、多目标安全补充与一键撤销
# ===========================================================================

_VAR_APPLY_TTL_SECONDS = 7 * 86400
_FORBIDDEN_STATIC_ENV_KEYS = {"xsign", "xtimestamp", "xnonce"}


def _var_version_token(exists: bool, raw_val: str | None) -> str:
    import hashlib
    payload = f"{1 if exists else 0}:{'' if raw_val is None else raw_val}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


async def _load_env_fresh(db: AsyncSession, env_id: Any) -> Any:
    """强制刷新关系的 load_env（populate_existing=True），避免同会话内缓存旧 variables 列表。"""
    from sqlalchemy.orm import selectinload
    from app.models.environment import Environment

    if not env_id:
        return None
    if isinstance(env_id, str):
        try:
            env_id = uuid.UUID(env_id)
        except ValueError:
            return None
    stmt = (
        select(Environment)
        .options(selectinload(Environment.variables))
        .where(Environment.id == env_id, Environment.is_deleted == False)  # noqa: E712
        .execution_options(populate_existing=True)
    )
    return (await db.execute(stmt)).scalar_one_or_none()


def _can_write_target_env(user: User, target_env: Any, source_space: str | None = None) -> bool:
    from app.api.deps import get_user_role
    from app.services.api_test.env_space import can_edit_env

    t_space = getattr(target_env, "space", None) or "baseline"
    if t_space == "baseline" and source_space == "test" and get_user_role(user) == "test":
        return True
    return can_edit_env(user, target_env)


async def _collect_sibling_env_hints(
    db: AsyncSession,
    user: User,
    current_env: Any,
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, str]]]]:
    """查询同空间其他环境（供多目标选择 + 已有变量跨环境复用候选，严格遵守加密值可见性）。"""
    from sqlalchemy.orm import selectinload
    from app.models.environment import Environment
    from app.services.api_test.ai_auto_tester import _GENERIC_STEM_SYNONYMS, _is_placeholder_value, _norm_key
    from app.services.api_test.env_space import can_view_env_secrets

    space = current_env.space or "baseline"
    stmt = (
        select(Environment)
        .options(selectinload(Environment.variables))
        .where(
            Environment.is_deleted == False,  # noqa: E712
            Environment.space == space,
            Environment.is_global == False,  # noqa: E712
            Environment.id != current_env.id,
        )
        .order_by(Environment.created_at.asc())
    )
    if space == "dev":
        stmt = stmt.where(Environment.owner_id == user.id)

    rows = (await db.execute(stmt)).scalars().all()
    sibling_envs: list[dict[str, Any]] = []
    hints_by_norm: dict[str, list[dict[str, str]]] = {}

    for s_env in rows:
        sibling_envs.append({
            "id": str(s_env.id),
            "name": s_env.name,
            "space": s_env.space or "baseline",
            "can_edit": _can_write_target_env(user, s_env, source_space=space),
        })
        can_view = can_view_env_secrets(user, s_env)
        for v in s_env.variables or []:
            if not v.key or v.value is None or str(v.value).strip() == "":
                continue
            if _is_placeholder_value(v.value):
                continue
            if v.is_encrypted and not can_view:
                continue
            nk = _norm_key(v.key)
            if not nk:
                continue
            is_sec_key = bool(v.is_encrypted) or any(
                sk in nk for sk in ("pwd", "password", "secret", "token", "private", "apikey", "accesskey")
            )
            if is_sec_key:
                continue
            hint_obj = {"env_name": s_env.name, "key": v.key, "value": str(v.value)}
            for target_nk in (nk, *_GENERIC_STEM_SYNONYMS.get(nk, ())):
                arr = hints_by_norm.setdefault(target_nk, [])
                if not any(x["value"] == v.value for x in arr):
                    arr.append(hint_obj)

    return sibling_envs, hints_by_norm


@router.post("/ai-auto-test/variables/precheck")
async def precheck_ai_auto_test_variables(
    payload: AiAutoTestVariablePrecheckRequest,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """执行前零 Token 变量就绪度预检：返回当前待测接口缺失的稳定配置变量与同空间可复用候选值。"""
    from app.services.api_test.ai_auto_tester import MAX_AI_TEST_ENDPOINTS, precheck_variable_readiness
    from app.services.api_test.env_space import can_edit_env

    env = await load_env(db, payload.environment_id)
    if not env:
        raise HTTPException(status_code=404, detail="目标执行环境不存在")

    _, merged_vars, _ = await resolve_env_context(db, env, env.space, env.owner_id)

    stmt = (
        select(ApiAsset, ApiAssetSyncBinding)
        .outerjoin(ApiAssetSyncBinding, ApiAssetSyncBinding.asset_id == ApiAsset.id)
        .where(ApiAsset.is_deleted == False)  # noqa: E712
    )
    if payload.asset_ids:
        stmt = stmt.where(ApiAsset.id.in_(payload.asset_ids[:MAX_AI_TEST_ENDPOINTS]))
    elif payload.project_id is not None:
        stmt = (
            stmt.where(
                ApiAsset.space == env.space,
                or_(
                    ApiAsset.project_id == payload.project_id,
                    ApiAsset.project_ids.contains([str(payload.project_id)]),
                ),
            )
            .order_by(ApiAsset.sort_key.asc().nulls_last(), ApiAsset.created_at.asc())
            .limit(MAX_AI_TEST_ENDPOINTS)
        )
    else:
        return {"environment_id": str(env.id), "environment_name": env.name, "can_edit_current": can_edit_env(user, env), "gaps": []}

    asset_rows = (await db.execute(stmt)).all()
    gaps = precheck_variable_readiness(asset_rows, merged_vars)
    _, sibling_hints = await _collect_sibling_env_hints(db, user, env)

    for g in gaps:
        nk = re.sub(r"[^a-z0-9]", "", g["key"].lower())
        sh = sibling_hints.get(nk) or []
        g["sibling_hints"] = sh[:4]
        if sh and not g.get("suggested_value"):
            g["suggested_value"] = sh[0]["value"]
            g["value_source"] = f"sibling_env:{sh[0]['env_name']}"
        else:
            g["suggested_value"] = g.get("candidates", [""])[0] if g.get("candidates") else ""
            g["value_source"] = "openapi_enum" if g.get("candidates") else "precheck_gap"

    affected_union = set()
    for g in gaps:
        affected_union.update(g.get("impact_asset_ids") or [])

    return {
        "environment_id": str(env.id),
        "environment_name": env.name,
        "can_edit_current": can_edit_env(user, env),
        "total_scanned": len(asset_rows),
        "affected_endpoint_count": len(affected_union),
        "gaps": gaps,
    }


@router.post("/ai-auto-test/variables/diff")
async def diff_ai_auto_test_variables(
    payload: AiAutoTestVariableDiffRequest,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """
    结合目标环境的实时最新变量，对测试报告中的候选变量做 Diff 与权限脱敏，
    同时返回可选写入目标清单（当前环境 / 本空间全局公共预设值 / 同空间其他环境 / 基线空间环境）。
    支持对早期无 variable_suggestions 的历史报告按需实时补算。
    """
    from sqlalchemy.orm import selectinload
    from app.core.redis import redis_client
    from app.models.environment import Environment
    from app.services.api_test.ai_auto_tester import build_variable_suggestions, find_matching_env_key
    from app.services.api_test.env_space import (
        GLOBAL_ENV_NAME,
        MASK,
        can_edit_env,
        can_view_env_secrets,
        get_global_env,
    )
    from app.services.api_test.space import can_write_space

    env = await load_env(db, payload.environment_id)
    if not env:
        raise HTTPException(status_code=404, detail="目标环境不存在")

    space = env.space or "baseline"
    global_env = await get_global_env(db, space, env.owner_id)
    can_view_cur = can_view_env_secrets(user, env)
    can_view_glb = can_view_env_secrets(user, global_env) if global_env else can_write_space(user, space, env.owner_id)

    cur_var_objs = {v.key: v for v in (env.variables or []) if v.key}
    glb_var_objs = {v.key: v for v in (global_env.variables or []) if v.key} if (global_env and global_env.id != env.id) else {}

    raw_suggestions = payload.suggestions
    ext_blockers: list[dict[str, Any]] = []
    report_results = payload.results
    harvested_pool: dict[str, Any] = {}

    if raw_suggestions is None and payload.job_id:
        raw_job = await redis_client.get(f"ai_auto_test:job:{payload.job_id}")
        if raw_job:
            job_obj = json.loads(raw_job)
            rep = job_obj.get("report") or {}
            harvested_pool = rep.get("harvested_data_pool") or {}
            if isinstance(rep.get("variable_suggestions"), list):
                raw_suggestions = rep.get("variable_suggestions")
                ext_blockers = rep.get("external_blockers") or []
            else:
                report_results = rep.get("results") or []

    if raw_suggestions is None:
        res_list = report_results or []
        aid_uuids: list[uuid.UUID] = []
        for r_it in res_list:
            try:
                aid_uuids.append(uuid.UUID(str(r_it.get("asset_id"))))
            except Exception:
                continue
        orm_map: dict[str, tuple[Any, Any]] = {}
        if aid_uuids:
            b_rows = (
                await db.execute(
                    select(ApiAsset, ApiAssetSyncBinding)
                    .outerjoin(ApiAssetSyncBinding, ApiAssetSyncBinding.asset_id == ApiAsset.id)
                    .where(ApiAsset.id.in_(aid_uuids))
                )
            ).all()
            orm_map = {str(a.id): (a, b) for a, b in b_rows}
        raw_suggestions, ext_blockers = build_variable_suggestions(res_list, orm_map, harvested_data_pool=harvested_pool)

    sibling_envs, sibling_hints = await _collect_sibling_env_hints(db, user, env)

    # 构建基线空间可选目标环境
    from app.api.deps import get_user_role
    can_write_baseline = can_write_space(user, "baseline", None) or (space == "test" and get_user_role(user) == "test")
    baseline_envs: list[dict[str, Any]] = []
    if can_write_baseline:
        b_stmt = (
            select(Environment)
            .where(Environment.is_deleted == False, Environment.space == "baseline")  # noqa: E712
            .order_by(Environment.is_global.desc(), Environment.created_at.asc())
        )
        for b_env in (await db.execute(b_stmt)).scalars().all():
            if b_env.id == env.id:
                continue
            baseline_envs.append({
                "id": str(b_env.id),
                "name": f"{b_env.name}（基线全局预设）" if b_env.is_global else f"{b_env.name}（基线）",
                "is_global": bool(b_env.is_global),
            })

    enriched: list[dict[str, Any]] = []
    for sug in raw_suggestions or []:
        s_copy = copy.deepcopy(sug)
        key = str(s_copy.get("key") or "").strip()
        if not key:
            continue
        nk = re.sub(r"[^a-z0-9]", "", key.lower())

        # 检查当前环境与本空间全局环境的现有值（精确键 -> 归一化键 -> 通用词根同义词）
        matched_cur_key = find_matching_env_key(key, cur_var_objs.keys())
        matched_glb_key = find_matching_env_key(key, glb_var_objs.keys())

        exists_in_cur = matched_cur_key is not None
        cur_v_obj = cur_var_objs.get(matched_cur_key) if matched_cur_key else None
        glb_v_obj = glb_var_objs.get(matched_glb_key) if matched_glb_key else None

        eff_obj = cur_v_obj or glb_v_obj
        eff_source = "env" if cur_v_obj is not None else ("global" if glb_v_obj is not None else None)
        raw_cur_val = cur_v_obj.value if cur_v_obj is not None else None
        raw_eff_val = eff_obj.value if eff_obj is not None else None

        is_enc = bool(eff_obj.is_encrypted) if eff_obj is not None else False
        can_view_eff = can_view_cur if eff_source == "env" else can_view_glb
        display_cur_val = (MASK if (is_enc and not can_view_eff) else raw_eff_val) if eff_obj is not None else None

        # 同空间其他环境现成值补充（始终放入 candidates 供手动选用，但仅当当前/全局均未配置时才自动预填 suggested_value）
        sh = sibling_hints.get(nk) or []
        s_copy["sibling_hints"] = sh[:4]
        for sh_item in sh:
            if sh_item["value"] not in (s_copy.get("candidates") or []):
                s_copy.setdefault("candidates", []).append(sh_item["value"])
        if eff_obj is None and not s_copy.get("suggested_value") and not s_copy.get("is_secret") and sh:
            s_copy["suggested_value"] = sh[0]["value"]
            s_copy["value_source"] = f"sibling_env:{sh[0]['env_name']}"

        sug_val = str(s_copy.get("suggested_value") or "")
        if eff_obj is not None and raw_eff_val is not None and str(raw_eff_val).strip() != "":
            # 环境已有非空有效值：若无新建议值或建议值相同，视为已配置匹配，无需重复打扰用户
            if not sug_val.strip() or str(raw_eff_val).strip() == sug_val.strip():
                status = "already_matched"
            else:
                status = "value_diff"
        else:
            status = "new_with_value" if sug_val.strip() != "" else "missing_gap"

        s_copy["existing_key"] = matched_cur_key or matched_glb_key
        s_copy["target_key"] = matched_cur_key or key
        s_copy["current_value"] = display_cur_val
        s_copy["current_source"] = eff_source  # 'env' | 'global' | None
        s_copy["current_is_encrypted"] = is_enc
        s_copy["expected_version_token"] = _var_version_token(exists_in_cur, raw_cur_val)
        s_copy["status"] = status
        enriched.append(s_copy)

    visible_suggestions = [x for x in enriched if x["status"] != "already_matched"]
    impact_union = set()
    for x in visible_suggestions:
        if x.get("category") == "stable_config":
            impact_union.update(x.get("impact_asset_ids") or [])

    return {
        "environment_id": str(env.id),
        "environment_name": env.name,
        "space": space,
        "targets_meta": {
            "current_env": {
                "id": str(env.id),
                "name": env.name,
                "is_global": bool(env.is_global),
                "can_edit": can_edit_env(user, env),
            },
            "global_env": {
                "id": str(global_env.id) if global_env else None,
                "name": global_env.name if global_env else GLOBAL_ENV_NAME,
                "can_edit": can_edit_env(user, global_env) if global_env else can_write_space(user, space, env.owner_id),
                "same_as_current": bool(global_env and global_env.id == env.id),
            },
            "sibling_envs": sibling_envs,
            "can_write_baseline": can_write_baseline,
            "baseline_envs": baseline_envs,
        },
        "potential_boost_count": len(impact_union),
        "already_matched_count": sum(1 for x in enriched if x["status"] == "already_matched"),
        "suggestions": visible_suggestions,
        "external_blockers": ext_blockers,
    }


@router.post("/ai-auto-test/variables/apply")
async def apply_ai_auto_test_variables(
    payload: AiAutoTestVariableApplyRequest,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """
    批量安全写入所选环境变量（支持当前环境 / 本空间全局公共预设值 / 同空间多环境 / 基线空间环境）：
    - 默认补缺不覆盖（overwrite=False 时已有同名变量自动跳过）；
    - 覆盖时校验 expected_version_token 防止并发误覆盖他人刚改的值；
    - 生成 apply_id 落 Redis（保留 7 天），支持跨所有目标环境一键原子撤销。
    """
    from app.core.redis import redis_client
    from app.models.environment import EnvironmentVariable
    from app.services.api_test.ai_auto_tester import find_matching_env_key
    from app.services.api_test.env_space import get_or_create_global_env

    src_env = await _load_env_fresh(db, payload.environment_id)
    if not src_env:
        raise HTTPException(status_code=404, detail="当前基准环境不存在")
    src_space = src_env.space or "baseline"

    # 1. 解析并去重所有勾选的目标环境
    target_envs: list[tuple[Any, str]] = []
    seen_env_ids: set[uuid.UUID] = set()

    def _push_target(e_obj: Any, label: str) -> None:
        if e_obj is not None and e_obj.id not in seen_env_ids:
            seen_env_ids.add(e_obj.id)
            target_envs.append((e_obj, label))

    t_cfg = payload.targets
    if t_cfg.write_current:
        _push_target(src_env, f"当前环境（{src_env.name}）")

    if t_cfg.write_global:
        # 先做空间写权限校验，再惰性获取/创建全局公共环境
        require_space_write(user, src_space, owner_id=src_env.owner_id)
        g_env = await get_or_create_global_env(db, src_space, src_env.owner_id)
        g_env = await _load_env_fresh(db, g_env.id) if g_env else None
        _push_target(g_env, f"本空间全局公共环境（{src_space}）")

    for sib_id in t_cfg.sibling_env_ids or []:
        sib_env = await _load_env_fresh(db, sib_id)
        if not sib_env or (sib_env.space or "baseline") != src_space:
            raise HTTPException(status_code=400, detail="所选同空间环境不存在或不属于当前空间")
        _push_target(sib_env, f"同空间环境（{sib_env.name}）")

    if t_cfg.write_baseline_global:
        if not _can_write_target_env(user, type("_Tmp", (), {"space": "baseline", "owner_id": None})(), source_space=src_space):
            raise HTTPException(status_code=403, detail="RBAC_ERROR: 您没有基线空间环境变量写入权限")
        bg_env = await get_or_create_global_env(db, "baseline", None)
        bg_env = await _load_env_fresh(db, bg_env.id) if bg_env else None
        _push_target(bg_env, "基线空间 · 全局公共环境")

    if t_cfg.baseline_env_id:
        b_env = await _load_env_fresh(db, t_cfg.baseline_env_id)
        if not b_env or (b_env.space or "baseline") != "baseline":
            raise HTTPException(status_code=400, detail="所选基线环境不存在")
        _push_target(b_env, f"基线环境（{b_env.name}）")

    if not target_envs:
        raise HTTPException(status_code=400, detail="请至少选择一个写入目标环境")

    # 2. 前置统一校验所有目标环境写权限（任一无权限立即阻断，不做半截写入）
    for t_env, t_label in target_envs:
        if not _can_write_target_env(user, t_env, source_space=src_space):
            raise HTTPException(status_code=403, detail=f"RBAC_ERROR: 您没有「{t_label}」的写入权限")

    # 3. 逐环境、逐变量校验并执行安全写入，同时记录回滚快照
    undo_changes: list[dict[str, Any]] = []
    details: list[dict[str, Any]] = []
    applied_count = 0
    skipped_count = 0

    for t_env, t_label in target_envs:
        existing_map = {v.key: v for v in (t_env.variables or []) if v.key}
        next_order = max([v.sort_order or 0 for v in (t_env.variables or [])] + [-1]) + 1

        for item in payload.items:
            k = (item.key or "").strip()
            if not k or any(ch in k for ch in (" ", "\t", "\n", "{", "}")):
                skipped_count += 1
                details.append({"env_id": str(t_env.id), "env_name": t_label, "key": k, "status": "skipped_invalid", "reason": "变量名包含非法字符或空白"})
                continue
            if re.sub(r"[^a-z0-9]", "", k.lower()) in _FORBIDDEN_STATIC_ENV_KEYS:
                skipped_count += 1
                details.append({"env_id": str(t_env.id), "env_name": t_label, "key": k, "status": "skipped_forbidden", "reason": "动态签名变量由前置脚本实时计算，禁止写入静态环境变量"})
                continue

            eff_val = (
                item.per_env_values.get(str(t_env.id))
                if isinstance(item.per_env_values, dict) and str(t_env.id) in item.per_env_values
                else item.value
            )
            eff_val_str = "" if eff_val is None else str(eff_val).strip()
            if eff_val_str == "":
                skipped_count += 1
                details.append({"env_id": str(t_env.id), "env_name": t_label, "key": k, "status": "skipped_empty", "reason": "未填写变量值，已跳过"})
                continue

            desc = (item.description or "来源：AI 自动测试变量体检补充").strip()
            matched_k = k if k in existing_map else find_matching_env_key(k, existing_map.keys())
            if matched_k is not None:
                ev = existing_map[matched_k]
                if not item.overwrite:
                    skipped_count += 1
                    alias_hint = f"同义变量 {matched_k}" if matched_k != k else "同名变量"
                    details.append({"env_id": str(t_env.id), "env_name": t_label, "key": matched_k, "status": "skipped_exists", "reason": f"已存在{alias_hint}（默认保护不覆盖）"})
                    continue
                if t_env.id == src_env.id and item.expected_version_token:
                    actual_tok = _var_version_token(True, ev.value)
                    if actual_tok != item.expected_version_token:
                        skipped_count += 1
                        details.append({"env_id": str(t_env.id), "env_name": t_label, "key": matched_k, "status": "skipped_conflict", "reason": "该变量刚刚被他人修改，已自动跳过防误覆盖"})
                        continue
                if ev.value == eff_val_str and bool(ev.is_encrypted) == bool(item.is_encrypted):
                    skipped_count += 1
                    details.append({"env_id": str(t_env.id), "env_name": t_label, "key": matched_k, "status": "skipped_unchanged", "reason": "值与现有变量一致，无需更新"})
                    continue

                undo_changes.append({
                    "action": "restore",
                    "env_id": str(t_env.id),
                    "env_name": t_label,
                    "key": matched_k,
                    "old_value": ev.value,
                    "old_description": ev.description,
                    "old_is_encrypted": bool(ev.is_encrypted),
                    "applied_value": eff_val_str,
                })
                ev.value = eff_val_str
                ev.is_encrypted = bool(item.is_encrypted) or bool(ev.is_encrypted)
                if item.description:
                    ev.description = desc
                applied_count += 1
                details.append({"env_id": str(t_env.id), "env_name": t_label, "key": matched_k, "status": "updated", "reason": "已覆盖更新"})
            else:
                if t_env.id == src_env.id and item.expected_version_token:
                    actual_tok = _var_version_token(False, None)
                    if actual_tok != item.expected_version_token:
                        skipped_count += 1
                        details.append({"env_id": str(t_env.id), "env_name": t_label, "key": k, "status": "skipped_conflict", "reason": "目标环境刚刚新增了同名变量，已跳过防冲突"})
                        continue

                new_ev = EnvironmentVariable(
                    environment_id=t_env.id,
                    key=k,
                    value=eff_val_str,
                    description=desc,
                    is_encrypted=bool(item.is_encrypted),
                    sort_order=next_order,
                )
                next_order += 1
                db.add(new_ev)
                existing_map[k] = new_ev
                undo_changes.append({
                    "action": "delete",
                    "env_id": str(t_env.id),
                    "env_name": t_label,
                    "key": k,
                    "applied_value": eff_val_str,
                })
                applied_count += 1
                details.append({"env_id": str(t_env.id), "env_name": t_label, "key": k, "status": "created", "reason": "已新增写入"})

    await db.commit()

    apply_id: str | None = None
    if undo_changes:
        apply_id = str(uuid.uuid4())
        undo_record = {
            "apply_id": apply_id,
            "job_id": payload.job_id,
            "source_space": src_space,
            "operator_id": str(user.id),
            "created_at": _utc_now().isoformat(),
            "undone_at": None,
            "changes": undo_changes,
        }
        await redis_client.set(
            f"ai_auto_test:var_apply:{apply_id}",
            json.dumps(undo_record, ensure_ascii=False),
            ex=_VAR_APPLY_TTL_SECONDS,
        )

    return {
        "apply_id": apply_id,
        "applied_count": applied_count,
        "skipped_count": skipped_count,
        "target_count": len(target_envs),
        "details": details,
        "message": f"成功写入 {applied_count} 项变量变更" + (f"（跳过 {skipped_count} 项）" if skipped_count else ""),
    }


@router.post("/ai-auto-test/variables/undo")
async def undo_ai_auto_test_variables(
    payload: AiAutoTestVariableUndoRequest,
    db: AsyncSession = Depends(get_async_session),
    user: User = Depends(get_current_active_user),
):
    """根据 apply_id 一键撤销变量补充（仅回滚未被后续二次改动的项，防止误删人工新编辑的数据）。"""
    from app.core.redis import redis_client

    rkey = f"ai_auto_test:var_apply:{payload.apply_id}"
    raw = await redis_client.get(rkey)
    if not raw:
        raise HTTPException(status_code=404, detail="撤销记录不存在或已超过 7 天有效期")

    rec = json.loads(raw)
    if rec.get("undone_at"):
        raise HTTPException(status_code=400, detail="本次变量补充已撤销，无需重复操作")
    if rec.get("operator_id") != str(user.id) and not bool(getattr(user, "is_superuser", False)):
        raise HTTPException(status_code=403, detail="RBAC_ERROR: 仅本次补充的操作人本人或管理员可执行撤销")

    src_space = rec.get("source_space") or "baseline"
    changes = rec.get("changes") or []
    env_cache: dict[str, Any] = {}
    for ch in changes:
        eid = ch["env_id"]
        if eid not in env_cache:
            e_obj = await _load_env_fresh(db, eid)
            if e_obj and not _can_write_target_env(user, e_obj, source_space=src_space):
                raise HTTPException(status_code=403, detail=f"RBAC_ERROR: 您当前无环境「{e_obj.name}」写权限，无法撤销")
            env_cache[eid] = e_obj

    reverted = 0
    skipped_modified = 0
    for ch in changes:
        e_obj = env_cache.get(ch["env_id"])
        if not e_obj:
            continue
        var_map = {v.key: v for v in (e_obj.variables or []) if v.key}
        ev = var_map.get(ch["key"])
        if ch["action"] == "delete":
            if ev is None:
                continue
            if ev.value != ch.get("applied_value"):
                skipped_modified += 1
                continue
            await db.delete(ev)
            reverted += 1
        elif ch["action"] == "restore":
            if ev is None:
                continue
            if ev.value != ch.get("applied_value"):
                skipped_modified += 1
                continue
            ev.value = ch["old_value"]
            ev.description = ch.get("old_description")
            ev.is_encrypted = bool(ch.get("old_is_encrypted"))
            reverted += 1

    await db.commit()
    rec["undone_at"] = _utc_now().isoformat()
    await redis_client.set(rkey, json.dumps(rec, ensure_ascii=False), ex=_VAR_APPLY_TTL_SECONDS)

    msg = f"已成功撤销 {reverted} 项环境变量变更"
    if skipped_modified:
        msg += f"（另有 {skipped_modified} 项因后续被二次修改已保留最新值）"
    return {
        "apply_id": payload.apply_id,
        "reverted_count": reverted,
        "skipped_modified_count": skipped_modified,
        "message": msg,
    }

