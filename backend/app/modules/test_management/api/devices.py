"""
测试侧自有设备管理 API（/api/v1/tm/devices）

- 权限归属测试域（case:device:view / case:device:manage），QA 全员自主维护，彻底脱离系统设置管理员权限；
- 支持「从本人可见在线执行机扫描发现真机（兼容老 Agent unknown_action 优雅降级）」与「远程 connection_uri / 手工登记台账」双模式；
- 统一物理维度 Redis 排他锁 lock:device:uid:{tenant_id}:{platform}:{device_uid}，与 ui_devices 跨模块互斥互通，支持一键强释异常锁；
- 提供 3 跳分步连通性探测 POST /tm/devices/probe 与 POST /tm/devices/{id}/probe（含 SSRF 防护校验）。
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import time
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urlparse
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.database import get_async_session
from app.core.module_registry import module_registry
from app.models.project import Project
from app.models.user import User
from app.modules.test_management.facade import (
    get_device_lock_info,
    release_device_lock,
)
from app.modules.test_management.models import TMTestDevice

router = APIRouter(tags=["Test Devices"])

_SAFE_URI_RE = re.compile(r"^[a-zA-Z0-9._:/\-]+$")


def _has_device_perm(user: User, perm: str, fallback: str) -> None:
    if user.is_superuser:
        return
    perms: set[str] = set()
    for g in getattr(user, "groups", []) or []:
        for p in getattr(g, "permissions", []) or []:
            if getattr(p, "code", None):
                perms.add(p.code)
    for p in getattr(user, "direct_permissions", []) or []:
        if getattr(p, "code", None):
            perms.add(p.code)
    if perm not in perms and fallback not in perms:
        raise HTTPException(status_code=403, detail=f"缺少权限: {perm}")


def _assert_device_access(dev: TMTestDevice, user: User) -> None:
    if dev.scope == "shared" or user.is_superuser:
        return
    if user.id in (dev.custodian_id, dev.created_by_id):
        return
    raise HTTPException(status_code=403, detail="无权操作他人的个人专属设备")


_BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "metadata.google.internal",
        "metadata.goog",
        "169.254.169.254",
        "100.100.100.200",
        "postgres",
        "db",
        "redis",
        "ai-testops-db",
        "ai-testops-redis",
    }
)


def _is_forbidden_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    if str(ip_obj) in ("169.254.169.254", "100.100.100.200"):
        return True
    return bool(
        ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
        or ip_obj.is_reserved
    )


def _validate_connection_uri(raw: str | None) -> tuple[str | None, str | None, int | None]:
    """校验 connection_uri 协议、端口与主机防 SSRF，返回 (规范串, host, port)"""
    val = (raw or "").strip()
    if not val:
        return None, None, None
    if not _SAFE_URI_RE.match(val):
        raise HTTPException(status_code=400, detail="connection_uri 包含非法字符，仅允许 host:port、tcp:host:port 或 http(s)://host:port")

    parsed_str = val
    if parsed_str.startswith("tcp:") and not parsed_str.startswith("tcp://"):
        parsed_str = "tcp://" + parsed_str[4:]
    elif "://" not in parsed_str:
        parsed_str = "tcp://" + parsed_str

    parsed = urlparse(parsed_str)
    if parsed.scheme not in ("tcp", "http", "https"):
        raise HTTPException(status_code=400, detail="connection_uri 仅支持 tcp / http / https 协议")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    try:
        parsed_port = parsed.port
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="connection_uri 端口格式无效") from exc
    port = parsed_port or (443 if parsed.scheme == "https" else 80 if parsed.scheme == "http" else 5037)
    if not host:
        raise HTTPException(status_code=400, detail="connection_uri 缺少有效主机地址")

    if host in _BLOCKED_HOSTNAMES or host.endswith(".local") or host.endswith(".internal"):
        raise HTTPException(status_code=400, detail="禁止连接本机、元数据或容器内部服务地址（SSRF 防护）")
    if host.isdigit():
        raise HTTPException(status_code=400, detail="禁止使用纯整数编码 IP 地址")
    try:
        ip_obj = ipaddress.ip_address(host)
        if _is_forbidden_ip(ip_obj):
            raise HTTPException(status_code=400, detail="禁止连接环回、链路本地、元数据或保留网段地址（SSRF 防护）")
    except ValueError:
        pass
    if not (1 <= port <= 65535):
        raise HTTPException(status_code=400, detail="connection_uri 端口超出合法范围")
    return val, host, port


async def _resolve_safe_probe_ip(host: str, port: int) -> str:
    """DNS 解析并二次拦截环回/元数据/保留 IP，返回已校验的目标 IP 以防 DNS Rebinding"""
    loop = asyncio.get_running_loop()
    try:
        infos = await asyncio.wait_for(
            loop.getaddrinfo(host, port, type=socket.SOCK_STREAM),
            timeout=3.0,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"主机名 {host} 无法解析（{type(exc).__name__}）") from exc
    if not infos:
        raise HTTPException(status_code=400, detail=f"主机名 {host} 未解析到任何可用 IP")
    chosen_ip: str | None = None
    for _fam, _type, _proto, _canon, sockaddr in infos:
        raw_ip = str(sockaddr[0])
        try:
            ip_obj = ipaddress.ip_address(raw_ip)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"解析到非法地址: {raw_ip}") from exc
        if _is_forbidden_ip(ip_obj):
            raise HTTPException(
                status_code=400,
                detail=f"目标地址 {host} 解析到受限 IP（{raw_ip}），已触发 SSRF 拦截",
            )
        if chosen_ip is None:
            chosen_ip = raw_ip
    assert chosen_ip is not None
    return chosen_ip


async def _validate_device_fks(
    db: AsyncSession,
    *,
    user: User,
    project_id: UUID | None,
    custodian_id: UUID | None,
    host_server_id: UUID | None,
) -> None:
    tid = user.tenant_id
    if project_id is not None:
        ok_p = (
            await db.execute(
                select(Project.id).where(
                    Project.id == project_id,
                    Project.tenant_id == tid,
                    Project.is_deleted == False,  # noqa: E712
                )
            )
        ).scalar_one_or_none()
        if ok_p is None:
            raise HTTPException(status_code=404, detail="所属项目不存在或无权访问")
    if custodian_id is not None:
        ok_u = (
            await db.execute(select(User.id).where(User.id == custodian_id, User.tenant_id == tid))
        ).scalar_one_or_none()
        if ok_u is None:
            raise HTTPException(status_code=400, detail="所选保管人不属于当前租户")
    if host_server_id is not None:
        srvs = await _list_accessible_servers(db, user)
        if not any(s["id"] == str(host_server_id) for s in srvs):
            raise HTTPException(status_code=403, detail="所选宿主机不存在或无权访问")


class DeviceCreateReq(BaseModel):
    alias: str = Field(..., min_length=1, max_length=120)
    platform: str = Field(default="android", pattern="^(android|ios|hardware|desktop)$")
    model: Optional[str] = None
    os_version: Optional[str] = None
    device_uid: str = Field(..., min_length=1, max_length=160)
    register_mode: str = Field(default="manual", pattern="^(host_discovered|manual)$")
    host_server_id: Optional[UUID] = None
    connection_uri: Optional[str] = None
    scope: str = Field(default="shared", pattern="^(shared|personal)$")
    project_id: Optional[UUID] = None
    custodian_id: Optional[UUID] = None
    status: str = Field(default="manual_only", pattern="^(online|offline|manual_only)$")
    tags: list[str] = Field(default_factory=list)
    notes: Optional[str] = None


class DeviceUpdateReq(BaseModel):
    alias: Optional[str] = Field(None, min_length=1, max_length=120)
    platform: Optional[str] = Field(None, pattern="^(android|ios|hardware|desktop)$")
    model: Optional[str] = None
    os_version: Optional[str] = None
    host_server_id: Optional[UUID] = None
    connection_uri: Optional[str] = None
    scope: Optional[str] = Field(None, pattern="^(shared|personal)$")
    project_id: Optional[UUID] = None
    custodian_id: Optional[UUID] = None
    status: Optional[str] = Field(None, pattern="^(online|offline|manual_only)$")
    tags: Optional[list[str]] = None
    notes: Optional[str] = None


class DeviceDiscoverReq(BaseModel):
    server_id: UUID
    auto_register: bool = False
    project_id: Optional[UUID] = None


class DeviceProbeReq(BaseModel):
    platform: str = Field(default="android")
    device_uid: Optional[str] = None
    host_server_id: Optional[UUID] = None
    connection_uri: Optional[str] = None


async def _serialize_device(
    dev: TMTestDevice,
    user_map: dict[UUID, dict[str, Any]],
    server_map: dict[UUID, dict[str, Any]],
) -> dict[str, Any]:
    lock_info = await get_device_lock_info(dev.tenant_id, dev.platform, dev.device_uid)
    return {
        "id": str(dev.id),
        "alias": dev.alias,
        "platform": dev.platform,
        "model": dev.model,
        "os_version": dev.os_version,
        "device_uid": dev.device_uid,
        "register_mode": dev.register_mode,
        "host_server_id": str(dev.host_server_id) if dev.host_server_id else None,
        "host_server": server_map.get(dev.host_server_id) if dev.host_server_id else None,
        "connection_uri": dev.connection_uri,
        "scope": dev.scope,
        "project_id": str(dev.project_id) if dev.project_id else None,
        "custodian_id": str(dev.custodian_id) if dev.custodian_id else None,
        "custodian": user_map.get(dev.custodian_id) if dev.custodian_id else None,
        "status": dev.status,
        "tags": dev.tags or [],
        "notes": dev.notes,
        "last_seen_at": dev.last_seen_at.isoformat() if dev.last_seen_at else None,
        "lock": lock_info,
        "lock_info": {"locked": bool(lock_info), **(lock_info or {})},
        "created_at": dev.created_at.isoformat() if dev.created_at else None,
        "updated_at": dev.updated_at.isoformat() if dev.updated_at else None,
    }


async def _list_accessible_servers(db: AsyncSession, user: User) -> list[dict[str, Any]]:
    if not module_registry.is_enabled("ai_platform"):
        return []
    try:
        from app.modules.ai_platform.host.hub import host_agent_hub
        from app.modules.ai_platform.models.host import AIServer, AIUserHostMapping

        srvs = list(
            (
                await db.execute(
                    select(AIServer).where(
                        AIServer.tenant_id == user.tenant_id,
                        AIServer.enabled == True,  # noqa: E712
                    )
                )
            )
            .scalars()
            .all()
        )
        mappings = {
            m.server_id
            for m in (
                await db.execute(
                    select(AIUserHostMapping).where(
                        AIUserHostMapping.tenant_id == user.tenant_id,
                        AIUserHostMapping.user_id == user.id,
                        AIUserHostMapping.status == "active",
                    )
                )
            )
            .scalars()
            .all()
        }
        out: list[dict[str, Any]] = []
        for s in srvs:
            scope = getattr(s, "scope", "global") or "global"
            shared = {str(x) for x in (getattr(s, "shared_user_ids", None) or []) if x}
            if scope == "personal" and s.owner_id != user.id and str(user.id) not in shared and not user.is_superuser:
                continue
            online = await host_agent_hub.is_online_async(s.id)
            caps_raw = getattr(s, "capabilities", None) or []
            caps_set = {str(c).lower() for c in caps_raw} if isinstance(caps_raw, (list, tuple, set)) else set()
            has_display = bool(caps_set & {"headed", "display", "gui", "vnc", "xvfb", "desktop"})
            out.append(
                {
                    "id": str(s.id),
                    "name": s.name,
                    "host": s.host,
                    "scope": scope,
                    "online": online,
                    "has_user_mapping": s.id in mappings,
                    "has_display": has_display,
                }
            )
        return out
    except Exception:
        return []


@router.get("/host-capabilities")
async def get_host_web_and_discovery_capabilities(
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """返回测试员可访问执行机的 Web 调试能力与设备发现主机列表"""
    _has_device_perm(current_user, "case:device:view", "case:suite:view")
    servers = await _list_accessible_servers(db, current_user)
    online_cnt = sum(1 for s in servers if s["online"])
    return {
        "servers": servers,
        "online_count": online_cnt,
        "web_headless_ready": online_cnt > 0,
        "web_headed_ready": any(s["online"] and s["has_display"] for s in servers),
    }


@router.get("")
async def list_test_devices(
    project_id: Optional[UUID] = Query(None),
    platform: Optional[str] = Query(None),
    scope: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    search: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """获取测试设备台账列表（含跨模块实时物理锁状态）"""
    _has_device_perm(current_user, "case:device:view", "case:suite:view")
    tid = current_user.tenant_id
    conds = [TMTestDevice.tenant_id == tid, TMTestDevice.is_deleted == False]  # noqa: E712
    if project_id:
        conds.append(TMTestDevice.project_id == project_id)
    if platform:
        conds.append(TMTestDevice.platform == platform)
    if scope:
        conds.append(TMTestDevice.scope == scope)
    if status:
        conds.append(TMTestDevice.status == status)
    if search:
        kw = f"%{search.strip()}%"
        conds.append(
            (TMTestDevice.alias.ilike(kw))
            | (TMTestDevice.device_uid.ilike(kw))
            | (TMTestDevice.model.ilike(kw))
        )

    rows = list(
        (await db.execute(select(TMTestDevice).where(and_(*conds)).order_by(TMTestDevice.created_at.desc())))
        .scalars()
        .all()
    )
    # 个人专属设备仅归属人/创建人/超管可见
    visible = [
        d
        for d in rows
        if d.scope == "shared"
        or current_user.is_superuser
        or d.custodian_id == current_user.id
        or d.created_by_id == current_user.id
    ]
    uids = list({d.custodian_id for d in visible if d.custodian_id})
    user_map: dict[UUID, dict[str, Any]] = {}
    if uids:
        urows = (await db.execute(select(User).where(User.id.in_(uids), User.tenant_id == tid))).scalars().all()
        user_map = {u.id: {"id": str(u.id), "username": u.username, "full_name": u.full_name} for u in urows}

    srv_list = await _list_accessible_servers(db, current_user)
    server_map = {UUID(s["id"]): s for s in srv_list}
    items = [await _serialize_device(d, user_map, server_map) for d in visible]
    return {"total": len(items), "items": items}


@router.post("", status_code=201)
async def create_test_device(
    req: DeviceCreateReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    _has_device_perm(current_user, "case:device:manage", "case:suite:edit")
    tid = current_user.tenant_id
    uri, _, _ = _validate_connection_uri(req.connection_uri)
    await _validate_device_fks(
        db,
        user=current_user,
        project_id=req.project_id,
        custodian_id=req.custodian_id,
        host_server_id=req.host_server_id,
    )

    dup = (
        await db.execute(
            select(TMTestDevice).where(
                TMTestDevice.tenant_id == tid,
                TMTestDevice.device_uid == req.device_uid.strip(),
                TMTestDevice.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if dup is not None:
        raise HTTPException(status_code=409, detail=f"设备标识 {req.device_uid} 已登记（别名：{dup.alias}）")

    dev = TMTestDevice(
        tenant_id=tid,
        alias=req.alias.strip(),
        platform=req.platform,
        model=req.model,
        os_version=req.os_version,
        device_uid=req.device_uid.strip(),
        register_mode=req.register_mode,
        host_server_id=req.host_server_id,
        connection_uri=uri,
        scope=req.scope,
        project_id=req.project_id,
        custodian_id=req.custodian_id or current_user.id,
        status=req.status,
        tags=req.tags or [],
        notes=req.notes,
        last_seen_at=datetime.now(timezone.utc) if req.status == "online" else None,
        created_by_id=current_user.id,
    )
    db.add(dev)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(status_code=409, detail=f"设备标识 {req.device_uid} 已存在，请勿重复登记") from exc
    await db.refresh(dev)
    return await _serialize_device(dev, {}, {})


@router.put("/{device_id}")
async def update_test_device(
    device_id: UUID,
    req: DeviceUpdateReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    _has_device_perm(current_user, "case:device:manage", "case:suite:edit")
    dev = (
        await db.execute(
            select(TMTestDevice).where(
                TMTestDevice.id == device_id,
                TMTestDevice.tenant_id == current_user.tenant_id,
                TMTestDevice.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if dev is None:
        raise HTTPException(status_code=404, detail="设备不存在")
    _assert_device_access(dev, current_user)
    await _validate_device_fks(
        db,
        user=current_user,
        project_id=req.project_id,
        custodian_id=req.custodian_id,
        host_server_id=req.host_server_id,
    )

    data = req.model_dump(exclude_unset=True)
    if "connection_uri" in data:
        uri, _, _ = _validate_connection_uri(data["connection_uri"])
        data["connection_uri"] = uri
    for k, v in data.items():
        setattr(dev, k, v)
    await db.commit()
    await db.refresh(dev)
    return await _serialize_device(dev, {}, {})


@router.delete("/{device_id}", status_code=204)
async def delete_test_device(
    device_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """软删除设备（部分唯一索引允许后续同 device_uid 重新登记）"""
    _has_device_perm(current_user, "case:device:manage", "case:suite:edit")
    dev = (
        await db.execute(
            select(TMTestDevice).where(
                TMTestDevice.id == device_id,
                TMTestDevice.tenant_id == current_user.tenant_id,
                TMTestDevice.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if dev is None:
        raise HTTPException(status_code=404, detail="设备不存在")
    _assert_device_access(dev, current_user)
    dev.is_deleted = True
    dev.deleted_at = datetime.now(timezone.utc)
    await db.commit()


@router.post("/{device_id}/force-unlock")
async def force_unlock_device(
    device_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """强释跨模块物理真机锁（lock:device:uid:*）"""
    _has_device_perm(current_user, "case:device:manage", "case:suite:edit")
    dev = (
        await db.execute(
            select(TMTestDevice).where(
                TMTestDevice.id == device_id,
                TMTestDevice.tenant_id == current_user.tenant_id,
                TMTestDevice.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if dev is None:
        raise HTTPException(status_code=404, detail="设备不存在")
    _assert_device_access(dev, current_user)
    released = await release_device_lock(dev.tenant_id, dev.platform, dev.device_uid)
    return {"device_id": str(dev.id), "released": released}


@router.post("/discover")
async def discover_devices_on_host(
    req: DeviceDiscoverReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    """从本人有访问权限的在线执行机扫描发现真机（兼容老版 Host Agent unknown_action 降级）"""
    _has_device_perm(current_user, "case:device:manage", "case:suite:edit")
    if not module_registry.is_enabled("ai_platform"):
        return {"supported": False, "devices": [], "message": "未启用 AI 执行机模块，请改用手工登记模式。"}
    servers = await _list_accessible_servers(db, current_user)
    srv = next((s for s in servers if s["id"] == str(req.server_id)), None)
    if srv is None:
        raise HTTPException(status_code=403, detail="无权访问该执行机或执行机不存在")
    if not srv["online"]:
        return {"supported": False, "devices": [], "message": f"执行机「{srv['name']}」当前离线，请检查 Host Agent 状态。"}

    from app.modules.ai_platform.host.hub import host_agent_hub

    try:
        res = await host_agent_hub.send_rpc(req.server_id, "devices.list", {}, timeout=12.0)
        devices = (res or {}).get("devices") if isinstance(res, dict) else []
        devices = devices or []
        registered_count = 0
        if req.auto_register and devices:
            await _validate_device_fks(
                db, user=current_user, project_id=req.project_id, custodian_id=None, host_server_id=None
            )
            seen_uids: set[str] = set()
            for item in devices:
                uid_val = str((item or {}).get("device_uid") or (item or {}).get("serial") or (item or {}).get("udid") or "").strip()
                if not uid_val or uid_val in seen_uids:
                    continue
                seen_uids.add(uid_val)
                exists = (
                    await db.execute(
                        select(TMTestDevice.id).where(
                            TMTestDevice.tenant_id == current_user.tenant_id,
                            TMTestDevice.device_uid == uid_val,
                            TMTestDevice.is_deleted == False,  # noqa: E712
                        )
                    )
                ).scalar_one_or_none()
                if exists is None:
                    plat = str((item or {}).get("platform") or "android").lower()
                    if plat not in ("android", "ios", "hardware", "desktop"):
                        plat = "android"
                    db.add(
                        TMTestDevice(
                            tenant_id=current_user.tenant_id,
                            project_id=req.project_id,
                            alias=str((item or {}).get("alias") or (item or {}).get("model") or uid_val)[:120],
                            platform=plat,
                            model=(item or {}).get("model"),
                            os_version=(item or {}).get("os_version"),
                            device_uid=uid_val,
                            register_mode="host_discovered",
                            host_server_id=req.server_id,
                            scope="shared",
                            status="online",
                            last_seen_at=datetime.now(timezone.utc),
                            created_by_id=current_user.id,
                        )
                    )
                    registered_count += 1
            if registered_count > 0:
                await db.commit()
        return {
            "supported": True,
            "devices": devices,
            "registered_count": registered_count,
            "message": f"扫描完成，发现 {len(devices)} 台设备",
        }
    except Exception as exc:
        err_text = str(exc)
        if "unknown_action" in err_text.lower() or "unsupported" in err_text.lower() or "未知" in err_text:
            return {
                "supported": False,
                "degraded": True,
                "devices": [],
                "message": "该执行机上的 Host Agent 尚未升级支持 devices.list 自动发现，请先升级 Agent 或直接切换下方「手工登记 / 远程 ADB」录入设备。",
            }
        return {"supported": False, "devices": [], "message": f"扫描设备失败：{err_text}"}


async def _run_three_hop_probe(
    db: AsyncSession,
    *,
    user: User,
    platform: str,
    device_uid: str | None,
    host_server_id: UUID | None,
    connection_uri: str | None,
) -> dict[str, Any]:
    """3 跳分步连通性诊断：执行机链路 -> 远程 ADB/WDA TCP 链路 -> 实体设备状态"""
    steps: list[dict[str, Any]] = []
    uri, host, port = _validate_connection_uri(connection_uri)

    # Hop 1: 执行机与用户映射链路
    if host_server_id:
        servers = await _list_accessible_servers(db, user)
        srv = next((s for s in servers if s["id"] == str(host_server_id)), None)
        if srv is None:
            steps.append({"hop": "host", "ok": False, "title": "执行机链路", "detail": "执行机不存在或无访问权限"})
        elif not srv["online"]:
            steps.append({"hop": "host", "ok": False, "title": "执行机链路", "detail": f"执行机「{srv['name']}」离线"})
        elif not srv["has_user_mapping"]:
            steps.append({"hop": "host", "ok": False, "title": "执行机链路", "detail": f"执行机在线，但当前用户尚未开通宿主机隔离账号（AIUserHostMapping）"})
        else:
            steps.append({"hop": "host", "ok": True, "title": "执行机链路", "detail": f"执行机「{srv['name']}」在线且账号映射就绪"})
    else:
        steps.append({"hop": "host", "ok": True, "title": "执行机链路", "detail": "未绑定宿主机（纯手工/直连模式）"})

    # Hop 2: 远程 connection_uri TCP 连通性（先 DNS 解析防 Rebinding，直连已校验 IP）
    if uri and host and port:
        safe_ip = await _resolve_safe_probe_ip(host, port)
        t0 = time.perf_counter()
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(safe_ip, port), timeout=3.5)
            latency_ms = int((time.perf_counter() - t0) * 1000)
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
            steps.append({
                "hop": "uri",
                "ok": True,
                "title": "远程连接链路",
                "latency_ms": latency_ms,
                "detail": f"TCP {host}({safe_ip}):{port} 连通正常（耗时 {latency_ms}ms）",
            })
        except Exception as exc:
            steps.append({
                "hop": "uri",
                "ok": False,
                "title": "远程连接链路",
                "detail": f"TCP {host}({safe_ip}):{port} 连接失败（{type(exc).__name__}），请确认工位机已运行 `adb -a -P {port} nodaemon server` 且防火墙已放行",
            })
    else:
        steps.append({"hop": "uri", "ok": True, "title": "远程连接链路", "detail": "未配置远程 URI（宿主机直连 USB 或手工台账）"})

    # Hop 3: 实体设备排他锁状态
    lock_info = await get_device_lock_info(user.tenant_id, platform, device_uid or "") if device_uid else None
    if lock_info:
        steps.append({
            "hop": "device",
            "ok": True,
            "title": "设备占用与状态",
            "detail": f"当前被占用：{lock_info.get('holder', '任务执行中')}（可在列表强释异常锁）",
        })
    else:
        steps.append({
            "hop": "device",
            "ok": True,
            "title": "设备占用与状态",
            "detail": f"设备 {device_uid or '(待填)'} 当前空闲，可用于任务派发",
        })

    all_ok = all(s["ok"] for s in steps)
    return {"ok": all_ok, "steps": steps}


@router.post("/probe")
async def probe_device_draft(
    req: DeviceProbeReq,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    _has_device_perm(current_user, "case:device:manage", "case:suite:edit")
    return await _run_three_hop_probe(
        db,
        user=current_user,
        platform=req.platform,
        device_uid=req.device_uid,
        host_server_id=req.host_server_id,
        connection_uri=req.connection_uri,
    )


@router.post("/{device_id}/probe")
async def probe_existing_device(
    device_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_active_user),
):
    _has_device_perm(current_user, "case:device:manage", "case:suite:edit")
    dev = (
        await db.execute(
            select(TMTestDevice).where(
                TMTestDevice.id == device_id,
                TMTestDevice.tenant_id == current_user.tenant_id,
                TMTestDevice.is_deleted == False,  # noqa: E712
            )
        )
    ).scalar_one_or_none()
    if dev is None:
        raise HTTPException(status_code=404, detail="设备不存在")
    _assert_device_access(dev, current_user)
    res = await _run_three_hop_probe(
        db,
        user=current_user,
        platform=dev.platform,
        device_uid=dev.device_uid,
        host_server_id=dev.host_server_id,
        connection_uri=dev.connection_uri,
    )
    if res["ok"] and (dev.host_server_id or dev.connection_uri):
        dev.status = "online"
        dev.last_seen_at = datetime.now(timezone.utc)
        await db.commit()
    return res
