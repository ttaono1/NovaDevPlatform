"""
受管执行服务器管理、Host Agent WS 接入、一键开通个人 Linux 隔离环境、
个人目录文件安全读写与个人 Git 凭据托管 API
挂载前缀：`/api/v1/ai-platform/host`
"""

from __future__ import annotations

import base64
import io
import mimetypes
import os
import re
import secrets
import tarfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile, WebSocket, WebSocketDisconnect, status
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user
from app.core.config import settings
from app.core.crypto import (
    build_aad,
    encrypt_secret,
    generate_opaque_token,
    hash_token,
    is_masked_placeholder,
    mask_secret,
)
from app.core.database import async_session_factory, get_async_session
from app.models.sys_admin import Group
from app.models.user import User
from app.modules.ai_platform.host.hub import host_agent_hub
from app.modules.ai_platform.models.assistant import AIMcpToken
from app.modules.ai_platform.models.gateway import AIGatewayKey, AIGatewayModelRoute, AIUserProfile
from app.modules.ai_platform.models.host import (
    AIFileShare,
    AIServer,
    AIUserGitCredential,
    AIUserHostMapping,
)

router = APIRouter(prefix="/host", tags=["AI Platform Host Agent & Provisioning"])
agent_compat_router = APIRouter(tags=["AI Platform Host Agent Compat"])

LINUX_USERNAME_RE = re.compile(r"^[a-z_][a-z0-9_\-]{1,30}$")


def _require_host_admin(user: User) -> None:
    if user.is_superuser:
        return
    perms = {
        p.code
        for g in (getattr(user, "groups", []) or [])
        for p in (getattr(g, "permissions", []) or [])
        if getattr(p, "code", None)
    } | {p.code for p in (getattr(user, "direct_permissions", []) or []) if getattr(p, "code", None)}
    if not (perms & {"ai.admin", "settings:manage"}):
        raise HTTPException(status_code=403, detail="需要平台管理员权限")


class ServerCreateReq(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    host: str = Field(..., min_length=1, max_length=200)
    description: str | None = None
    home_base_dir: str = Field(default="/archive/home", min_length=2, max_length=200)
    team_config_dir: str = Field(default="/opt/claude-code-config", max_length=200)
    max_sessions_per_user: int = Field(default=20, ge=1, le=100)
    scope: str = Field(default="global", pattern="^(global|personal)$")
    owner_id: uuid.UUID | None = None
    shared_user_ids: list[str] = Field(default_factory=list)
    is_personal_exempt: bool = False


class ServerUpdateReq(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    host: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    home_base_dir: str | None = Field(default=None, min_length=2, max_length=200)
    team_config_dir: str | None = Field(default=None, max_length=200)
    max_sessions_per_user: int | None = Field(default=None, ge=1, le=100)
    scope: str | None = Field(default=None, pattern="^(global|personal)$")
    owner_id: uuid.UUID | None = None
    shared_user_ids: list[str] | None = None
    is_personal_exempt: bool | None = None
    enabled: bool | None = None


class PersonalServerCreateReq(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    host: str = Field(..., min_length=1, max_length=200)
    description: str | None = None
    home_base_dir: str = Field(default="/archive/home", min_length=2, max_length=200)
    shared_user_ids: list[str] = Field(default_factory=list)


class PersonalServerUpdateReq(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    host: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    home_base_dir: str | None = Field(default=None, min_length=2, max_length=200)
    shared_user_ids: list[str] | None = None
    enabled: bool | None = None


def _normalize_shared_user_ids(raw_ids: list[str] | None, owner_id: uuid.UUID | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    owner_str = str(owner_id) if owner_id else ""
    for x in raw_ids or []:
        s = str(x or "").strip()
        if not s or s == owner_str or s in seen:
            continue
        try:
            uuid.UUID(s)
        except Exception:
            continue
        seen.add(s)
        out.append(s)
    return out


MAX_PERSONAL_SERVERS_PER_USER = 5


class UserProvisionReq(BaseModel):
    server_id: uuid.UUID
    linux_username: str = Field(..., min_length=2, max_length=31)
    daily_cost_cap_usd: float | None = Field(default=None, ge=0.0)
    permission_mode_max: str = Field(default="auto", pattern="^(manual|accept_edits|auto)$")
    enable_claude: bool = True
    enable_terminal: bool = True


class FileWriteReq(BaseModel):
    server_id: uuid.UUID
    path: str = Field(..., min_length=1, max_length=800)
    content: str


class FileActionReq(BaseModel):
    server_id: uuid.UUID
    path: str = Field(..., min_length=1, max_length=800)
    new_path: str | None = None


class GitCredentialUpsertReq(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    host_domain: str = Field(..., min_length=2, max_length=150)
    auth_type: str = Field(default="pat", pattern="^(pat|ssh)$")
    git_username: str = Field(default="oauth2", max_length=100)
    secret: str = Field(..., min_length=4)


# ===================== Host Agent 长连接 WebSocket 接入点 =====================


@router.websocket("/connect")
@agent_compat_router.websocket("/agent/connect")
async def host_agent_ws_connect(ws: WebSocket):
    """独立 Python Host Agent 接入点（Bearer `tpagent_...` 静态机器令牌鉴权）"""
    auth = (ws.headers.get("Authorization") or "").strip()
    raw_tok = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    if not raw_tok.startswith("tpagent_"):
        await ws.close(code=4401)
        return

    digest = hash_token(raw_tok)
    async with async_session_factory() as db:
        srv = (
            await db.execute(
                select(AIServer).where(AIServer.agent_token_hash == digest, AIServer.enabled.is_(True))
            )
        ).scalars().first()
        if srv is None:
            await ws.close(code=4403)
            return
        server_id = srv.id

    await ws.accept()
    await host_agent_hub.attach_agent_ws(server_id, ws)


def _resolve_platform_http_base(request: Request | None = None) -> str:
    if request is not None:
        fwd_proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http").split(",")[0].strip()
        fwd_host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()
        if fwd_host:
            return f"{fwd_proto}://{fwd_host}".rstrip("/")
    return settings.public_base_url.rstrip("/")


def _build_agent_install_bundle_info(
    *,
    http_base: str,
    agent_token: str,
    home_base_dir: str = "/archive/home",
    team_config_dir: str = "/opt/claude-code-config",
) -> dict[str, str]:
    ws_base = http_base.replace("https://", "wss://").replace("http://", "ws://")
    ws_url = f"{ws_base}/api/v1/ai-platform/host/connect"
    script_url = f"{http_base}/api/v1/ai-platform/host/install-script"
    pkg_url = f"{http_base}/api/v1/ai-platform/host/agent-package.tar.gz"
    one_liner = (
        f'curl -fsSL "{script_url}" | sudo '
        f'PLATFORM_URL="{http_base}" '
        f'MASTER_WS_URL="{ws_url}" '
        f'AGENT_TOKEN="{agent_token}" '
        f'HOME_BASE_DIR="{home_base_dir}" '
        f'TEAM_CONFIG_DIR="{team_config_dir}" '
        f'bash'
    )
    return {
        "ws_connect_url": ws_url,
        "install_script_url": script_url,
        "package_download_url": pkg_url,
        "install_command": one_liner,
    }


def _find_host_agent_source_dir() -> Path | None:
    candidates = [
        Path("/app/host-agent"),
        Path(__file__).resolve().parents[5] / "host-agent",
        Path.cwd().parent / "host-agent",
    ]
    for p in candidates:
        if p.is_dir() and (p / "host_agent" / "main.py").is_file():
            return p
    return None


@router.get("/agent-package.tar.gz")
async def download_host_agent_package():
    """免登录下载 Host Agent 离线安装包（供浏览器下载或目标 Linux 服务器 curl 拉取安装）"""
    src_dir = _find_host_agent_source_dir()
    if src_dir is None:
        raise HTTPException(status_code=503, detail="后端容器未挂载 host-agent 安装包目录，请联系运维检查部署配置")

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for root, dirs, files in os.walk(src_dir):
            dirs[:] = [d for d in dirs if d not in ("__pycache__", ".venv", "venv", ".git", ".pytest_cache")]
            for fname in files:
                if fname.endswith((".pyc", ".pyo", ".DS_Store")):
                    continue
                full_path = Path(root) / fname
                rel_path = full_path.relative_to(src_dir)
                tf.add(full_path, arcname=f"novadev-host-agent/{rel_path}")
    data = buf.getvalue()
    return Response(
        content=data,
        media_type="application/gzip",
        headers={
            "Content-Disposition": 'attachment; filename="novadev-host-agent.tar.gz"',
            "Cache-Control": "no-cache",
        },
    )


@router.get("/install-script", response_class=PlainTextResponse)
async def download_host_agent_install_script(
    request: Request,
    platform_url: str | None = Query(default=None),
    ws_url: str | None = Query(default=None),
    home_base_dir: str = Query(default="/archive/home"),
    team_config_dir: str = Query(default="/opt/claude-code-config"),
):
    """
    下载全自动一键安装脚本（install_novadev_host_agent.sh）：
    - 在线模式：自动从本平台拉取 novadev-host-agent.tar.gz，无需目标机有代码仓库；
    - 离线模式：传入 LOCAL_PACKAGE=./novadev-host-agent.tar.gz 可直接使用已下载的离线包；
    - 自动安装 python3 / tmux / git / claude CLI 与 Python 虚拟环境；
    - 写入 /etc/novadev-host-agent/agent.env 并拉起 systemd 常驻服务。
    """
    http_base = (platform_url or "").strip().rstrip("/") or _resolve_platform_http_base(request)
    default_ws = ws_url or f"{http_base.replace('https://', 'wss://').replace('http://', 'ws://')}/api/v1/ai-platform/host/connect"
    script = f"""#!/usr/bin/env bash
set -euo pipefail

# NovaDev Host Agent 一键安装与接入脚本
# 在线一键执行（推荐）：
#   curl -fsSL "{http_base}/api/v1/ai-platform/host/install-script" | sudo AGENT_TOKEN="tpagent_你的令牌" bash
# 离线包安装（适合目标机先上传 .sh 与 .tar.gz）：
#   sudo LOCAL_PACKAGE="./novadev-host-agent.tar.gz" AGENT_TOKEN="tpagent_你的令牌" bash install_novadev_host_agent.sh

PLATFORM_URL="${{PLATFORM_URL:-{http_base}}}"
MASTER_WS_URL="${{MASTER_WS_URL:-{default_ws}}}"
AGENT_TOKEN="${{AGENT_TOKEN:-}}"
HOME_BASE_DIR="${{HOME_BASE_DIR:-{home_base_dir}}}"
TEAM_CONFIG_DIR="${{TEAM_CONFIG_DIR:-{team_config_dir}}}"
LOCAL_PACKAGE="${{LOCAL_PACKAGE:-}}"
PACKAGE_URL="${{PACKAGE_URL:-${{PLATFORM_URL}}/api/v1/ai-platform/host/agent-package.tar.gz}}"

if [ "$(id -u)" -ne 0 ]; then
  echo "❌ 请使用 root 或 sudo 权限运行本安装脚本（需要创建隔离用户与注册 systemd 服务）"
  exit 1
fi

if [ -z "$AGENT_TOKEN" ]; then
  echo "❌ 缺少 AGENT_TOKEN 环境变量！请从 NovaDev「执行服务器管理」注册服务器后复制 tpagent_... 令牌。"
  echo "示例：sudo AGENT_TOKEN=tpagent_xxx bash install_novadev_host_agent.sh"
  exit 1
fi

TMP_DIR="$(mktemp -d /tmp/novadev-host-agent.XXXXXX)"
trap 'rm -rf "$TMP_DIR"' EXIT

if [ -n "$LOCAL_PACKAGE" ] && [ -f "$LOCAL_PACKAGE" ]; then
  echo "=== [1/4] 使用本地离线安装包: $LOCAL_PACKAGE ==="
  tar -xzf "$LOCAL_PACKAGE" -C "$TMP_DIR"
elif [ -f "./novadev-host-agent.tar.gz" ]; then
  echo "=== [1/4] 检测到当前目录存在离线安装包 ./novadev-host-agent.tar.gz，直接离线解压 ==="
  tar -xzf "./novadev-host-agent.tar.gz" -C "$TMP_DIR"
else
  echo "=== [1/4] 从平台下载 Host Agent 安装包: $PACKAGE_URL ==="
  curl -fsSL "$PACKAGE_URL" -o "$TMP_DIR/agent.tar.gz"
  tar -xzf "$TMP_DIR/agent.tar.gz" -C "$TMP_DIR"
fi

PKG_ROOT="$TMP_DIR/novadev-host-agent"
if [ ! -f "$PKG_ROOT/scripts/install_host_agent.sh" ]; then
  echo "❌ 安装包解压异常，未找到 scripts/install_host_agent.sh"
  exit 1
fi

echo "=== [2/4] 执行环境依赖检测与 Host Agent 安装 ==="
chmod +x "$PKG_ROOT/scripts/install_host_agent.sh"
bash "$PKG_ROOT/scripts/install_host_agent.sh"

echo "=== [3/4] 写入接入配置 /etc/novadev-host-agent/agent.env ==="
mkdir -p /etc/novadev-host-agent "$HOME_BASE_DIR" "$TEAM_CONFIG_DIR"
cat > /etc/novadev-host-agent/agent.env <<EOF
NOVADEV_MASTER_WS_URL=${{MASTER_WS_URL}}
NOVADEV_AGENT_TOKEN=${{AGENT_TOKEN}}
NOVADEV_HOME_BASE_DIR=${{HOME_BASE_DIR}}
NOVADEV_TEAM_CONFIG_DIR=${{TEAM_CONFIG_DIR}}
NOVADEV_CLAUDE_CONFIG_ROOT=/var/lib/novadev-agent-claude
NOVADEV_JOURNAL_DIR=/var/lib/novadev-agent/journals
EOF
chmod 600 /etc/novadev-host-agent/agent.env

echo "=== [4/4] 启动并设置开机自启 novadev-host-agent.service ==="
systemctl disable --now testops-host-agent.service 2>/dev/null || true
systemctl daemon-reload
systemctl enable --now novadev-host-agent.service
systemctl restart novadev-host-agent.service
sleep 2
systemctl --no-pager -l status novadev-host-agent.service || true

echo ""
echo "✅ Host Agent 安装完成！请回到 NovaDev 页面刷新，约 3~5 秒内状态将变为「在线」。"
echo "📌 查看实时日志：journalctl -u novadev-host-agent -f"
"""
    return Response(
        content=script,
        media_type="text/x-shellscript; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="install_novadev_host_agent.sh"',
            "Cache-Control": "no-cache",
        },
    )


# ===================== 执行服务器管理与用户可见服务器投影 =====================


@router.get("/shareable-users")
async def list_shareable_tenant_users(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """返回同租户可被授权访问个人服务器的活跃成员简要列表（普通用户可调用）"""
    rows = (
        await db.execute(
            select(User.id, User.username, User.full_name)
            .where(
                User.tenant_id == current_user.tenant_id,
                User.is_active.is_(True),
                User.is_deleted.is_(False),
            )
            .order_by(User.username.asc())
            .limit(500)
        )
    ).all()
    return [
        {"id": str(uid), "username": uname, "full_name": fname or uname}
        for uid, uname, fname in rows
    ]


@router.get("/servers")
async def list_managed_servers(
    request: Request,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    _require_host_admin(current_user)
    rows = (
        await db.execute(
            select(AIServer, User.username, User.full_name)
            .outerjoin(User, User.id == AIServer.owner_id)
            .where(AIServer.tenant_id == current_user.tenant_id)
            .order_by(AIServer.scope.asc(), AIServer.name.asc())
        )
    ).all()
    cnt_rows = (
        await db.execute(
            select(AIUserHostMapping.server_id, func.count(AIUserHostMapping.id))
            .where(
                AIUserHostMapping.tenant_id == current_user.tenant_id,
                AIUserHostMapping.status == "active",
            )
            .group_by(AIUserHostMapping.server_id)
        )
    ).all()
    cnt_map = {sid: int(c) for sid, c in cnt_rows}

    all_shared_ids: set[uuid.UUID] = set()
    for s, _, _ in rows:
        for uid_str in (s.shared_user_ids or []):
            try:
                all_shared_ids.add(uuid.UUID(str(uid_str)))
            except Exception:
                pass
    user_info_map: dict[str, dict[str, str]] = {}
    if all_shared_ids:
        urows = (
            await db.execute(
                select(User.id, User.username, User.full_name).where(User.id.in_(list(all_shared_ids)))
            )
        ).all()
        for uid, uname, fname in urows:
            user_info_map[str(uid)] = {"id": str(uid), "username": uname, "full_name": fname or uname}

    http_base = _resolve_platform_http_base(request)
    ws_url = f"{http_base.replace('https://', 'wss://').replace('http://', 'ws://')}/api/v1/ai-platform/host/connect"

    out = []
    for s, owner_uname, owner_fname in rows:
        d = s.to_dict()
        d.pop("agent_token_hash", None)
        d["live_connected"] = await host_agent_hub.is_online_async(s.id)
        d["scope"] = s.scope or "global"
        d["owner_id"] = str(s.owner_id) if s.owner_id else None
        d["owner_username"] = owner_uname
        d["owner_name"] = owner_fname or owner_uname or None
        sids = list(s.shared_user_ids or [])
        d["shared_user_ids"] = sids
        d["shared_users"] = [user_info_map[uid] for uid in sids if uid in user_info_map]
        d["provisioned_users_count"] = cnt_map.get(s.id, 0)
        d["ws_connect_url"] = ws_url
        out.append(d)
    return out


@router.post("/servers", status_code=status.HTTP_201_CREATED)
async def register_managed_server(
    req: ServerCreateReq,
    request: Request,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """注册新执行服务器（支持全局共享或个人专属），一次性回显 `tpagent_...` 与一键安装命令"""
    _require_host_admin(current_user)
    if req.scope == "personal" and not req.owner_id:
        raise HTTPException(status_code=400, detail="个人专属服务器必须指定归属用户")
    raw_tok, prefix, digest = generate_opaque_token("tpagent")
    srv = AIServer(
        tenant_id=current_user.tenant_id,
        name=req.name.strip(),
        host=req.host.strip(),
        description=req.description,
        home_base_dir=req.home_base_dir.rstrip("/"),
        team_config_dir=req.team_config_dir.rstrip("/"),
        agent_token_prefix=prefix,
        agent_token_hash=digest,
        max_sessions_per_user=req.max_sessions_per_user,
        scope=req.scope,
        owner_id=req.owner_id if req.scope == "personal" else None,
        shared_user_ids=_normalize_shared_user_ids(req.shared_user_ids, req.owner_id) if req.scope == "personal" else [],
        is_personal_exempt=True if req.scope == "personal" else req.is_personal_exempt,
        status="offline",
        enabled=True,
    )
    db.add(srv)
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="host.server_registered",
        target_type="ai_server",
        target_id=str(srv.id),
        summary=f"注册执行服务器「{srv.name}」（{srv.host}，归属={srv.scope}）",
    )
    await db.commit()
    await db.refresh(srv)
    http_base = _resolve_platform_http_base(request)
    bundle = _build_agent_install_bundle_info(
        http_base=http_base,
        agent_token=raw_tok,
        home_base_dir=srv.home_base_dir,
        team_config_dir=srv.team_config_dir,
    )
    return {
        "id": str(srv.id),
        "name": srv.name,
        "host": srv.host,
        "scope": srv.scope,
        "owner_id": str(srv.owner_id) if srv.owner_id else None,
        "agent_token": raw_tok,
        "once": True,
        **bundle,
    }


@router.put("/servers/{server_id}")
async def update_managed_server(
    server_id: uuid.UUID,
    req: ServerUpdateReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """编辑受管服务器配置（支持调整全局/个人归属、归属人、并发上限、启停等）"""
    _require_host_admin(current_user)
    srv = (
        await db.execute(
            select(AIServer).where(AIServer.id == server_id, AIServer.tenant_id == current_user.tenant_id)
        )
    ).scalars().first()
    if not srv:
        raise HTTPException(status_code=404, detail="服务器不存在")

    new_scope = req.scope if req.scope is not None else srv.scope
    new_owner = req.owner_id if req.owner_id is not None else srv.owner_id
    if new_scope == "personal" and not new_owner:
        raise HTTPException(status_code=400, detail="个人专属服务器必须指定归属用户")

    if req.name is not None:
        srv.name = req.name.strip()
    if req.host is not None:
        srv.host = req.host.strip()
    if req.description is not None:
        srv.description = req.description
    if req.home_base_dir is not None:
        srv.home_base_dir = req.home_base_dir.rstrip("/")
    if req.team_config_dir is not None:
        srv.team_config_dir = req.team_config_dir.rstrip("/")
    if req.max_sessions_per_user is not None:
        srv.max_sessions_per_user = req.max_sessions_per_user
    if req.enabled is not None:
        srv.enabled = req.enabled
    srv.scope = new_scope
    srv.owner_id = new_owner if new_scope == "personal" else None
    if new_scope == "global":
        srv.shared_user_ids = []
    elif req.shared_user_ids is not None:
        srv.shared_user_ids = _normalize_shared_user_ids(req.shared_user_ids, srv.owner_id)
    if req.is_personal_exempt is not None:
        srv.is_personal_exempt = req.is_personal_exempt
    elif new_scope == "personal":
        srv.is_personal_exempt = True

    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="host.server_updated",
        target_type="ai_server",
        target_id=str(srv.id),
        summary=f"更新执行服务器「{srv.name}」（scope={srv.scope}，enabled={srv.enabled}）",
    )
    await db.commit()
    await db.refresh(srv)
    d = srv.to_dict()
    d.pop("agent_token_hash", None)
    return d


@router.post("/servers/{server_id}/reset-token")
async def reset_server_agent_token(
    server_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """重置执行服务器 Agent 令牌（管理员或个人服务器归属人可操作），重新生成一键安装命令"""
    srv = (
        await db.execute(
            select(AIServer).where(AIServer.id == server_id, AIServer.tenant_id == current_user.tenant_id)
        )
    ).scalars().first()
    if not srv:
        raise HTTPException(status_code=404, detail="服务器不存在")
    if not (srv.scope == "personal" and srv.owner_id == current_user.id):
        _require_host_admin(current_user)

    raw_tok, prefix, digest = generate_opaque_token("tpagent")
    srv.agent_token_prefix = prefix
    srv.agent_token_hash = digest
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="host.server_token_reset",
        target_type="ai_server",
        target_id=str(srv.id),
        summary=f"重置执行服务器「{srv.name}」Agent 令牌",
    )
    await db.commit()
    http_base = _resolve_platform_http_base(request)
    bundle = _build_agent_install_bundle_info(
        http_base=http_base,
        agent_token=raw_tok,
        home_base_dir=srv.home_base_dir,
        team_config_dir=srv.team_config_dir,
    )
    return {"id": str(srv.id), "name": srv.name, "agent_token": raw_tok, "once": True, **bundle}


@router.get("/servers/{server_id}/users")
async def list_server_provisioned_users(
    server_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """查看某台执行服务器上已开通隔离环境的所有平台成员"""
    _require_host_admin(current_user)
    rows = (
        await db.execute(
            select(AIUserHostMapping, User.username, User.full_name)
            .outerjoin(User, User.id == AIUserHostMapping.user_id)
            .where(
                AIUserHostMapping.tenant_id == current_user.tenant_id,
                AIUserHostMapping.server_id == server_id,
            )
            .order_by(desc(AIUserHostMapping.created_at))
        )
    ).all()
    return [
        {
            "id": str(m.id),
            "user_id": str(m.user_id),
            "username": uname or "unknown",
            "full_name": fname or uname or "未知用户",
            "linux_username": m.linux_username,
            "home_dir": m.home_dir,
            "status": m.status,
            "created_at": m.created_at.isoformat() if m.created_at else None,
        }
        for m, uname, fname in rows
    ]


@router.post("/my-servers/personal", status_code=status.HTTP_201_CREATED)
async def register_my_personal_server(
    req: PersonalServerCreateReq,
    request: Request,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """普通用户自助接入自己的个人专属执行服务器（仅本人可见可用，自动豁免共享 cgroup，单人上限 5 台）"""
    existing_cnt = (
        await db.execute(
            select(func.count(AIServer.id)).where(
                AIServer.tenant_id == current_user.tenant_id,
                AIServer.scope == "personal",
                AIServer.owner_id == current_user.id,
            )
        )
    ).scalar_one()
    if int(existing_cnt or 0) >= MAX_PERSONAL_SERVERS_PER_USER and not current_user.is_superuser:
        raise HTTPException(
            status_code=400,
            detail=f"每人最多接入 {MAX_PERSONAL_SERVERS_PER_USER} 台个人专属服务器，请先清理不用的旧机器",
        )

    raw_tok, prefix, digest = generate_opaque_token("tpagent")
    srv = AIServer(
        tenant_id=current_user.tenant_id,
        name=req.name.strip(),
        host=req.host.strip(),
        description=req.description or f"{current_user.full_name or current_user.username} 的个人专属服务器",
        home_base_dir=req.home_base_dir.rstrip("/"),
        team_config_dir="/opt/claude-code-config",
        agent_token_prefix=prefix,
        agent_token_hash=digest,
        max_sessions_per_user=20,
        scope="personal",
        owner_id=current_user.id,
        shared_user_ids=_normalize_shared_user_ids(req.shared_user_ids, current_user.id),
        is_personal_exempt=True,
        status="offline",
        enabled=True,
    )
    db.add(srv)
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="host.personal_server_registered",
        target_type="ai_server",
        target_id=str(srv.id),
        summary=f"自助接入个人专属服务器「{srv.name}」（{srv.host}）",
    )
    await db.commit()
    await db.refresh(srv)
    http_base = _resolve_platform_http_base(request)
    bundle = _build_agent_install_bundle_info(
        http_base=http_base,
        agent_token=raw_tok,
        home_base_dir=srv.home_base_dir,
        team_config_dir=srv.team_config_dir,
    )
    return {
        "id": str(srv.id),
        "name": srv.name,
        "host": srv.host,
        "scope": "personal",
        "owner_id": str(current_user.id),
        "agent_token": raw_tok,
        "once": True,
        **bundle,
    }


@router.put("/my-servers/{server_id}")
async def update_my_personal_server(
    server_id: uuid.UUID,
    req: PersonalServerUpdateReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """个人归属人维护自己的个人专属服务器信息（名称/IP/目录/备注/启停）"""
    srv = (
        await db.execute(
            select(AIServer).where(
                AIServer.id == server_id,
                AIServer.tenant_id == current_user.tenant_id,
                AIServer.scope == "personal",
                AIServer.owner_id == current_user.id,
            )
        )
    ).scalars().first()
    if not srv:
        raise HTTPException(status_code=404, detail="个人服务器不存在或无权修改")

    if req.name is not None:
        srv.name = req.name.strip()
    if req.host is not None:
        srv.host = req.host.strip()
    if req.description is not None:
        srv.description = req.description
    if req.home_base_dir is not None:
        srv.home_base_dir = req.home_base_dir.rstrip("/")
    if req.shared_user_ids is not None:
        srv.shared_user_ids = _normalize_shared_user_ids(req.shared_user_ids, current_user.id)
    if req.enabled is not None:
        srv.enabled = req.enabled

    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="host.server_updated",
        target_type="ai_server",
        target_id=str(srv.id),
        summary=f"更新个人专属服务器「{srv.name}」（{srv.host}，enabled={srv.enabled}）",
    )
    await db.commit()
    await db.refresh(srv)
    d = srv.to_dict()
    d.pop("agent_token_hash", None)
    return d


@router.delete("/my-servers/{server_id}")
async def delete_my_personal_server(
    server_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """删除自己接入的个人专属服务器"""
    srv = (
        await db.execute(
            select(AIServer).where(
                AIServer.id == server_id,
                AIServer.tenant_id == current_user.tenant_id,
                AIServer.scope == "personal",
                AIServer.owner_id == current_user.id,
            )
        )
    ).scalars().first()
    if not srv:
        raise HTTPException(status_code=404, detail="个人服务器不存在或无权删除")
    srv_name = srv.name
    await db.delete(srv)
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="host.server_deleted",
        target_type="ai_server",
        target_id=str(server_id),
        summary=f"删除个人专属服务器「{srv_name}」",
    )
    await db.commit()
    return {"deleted": True}


@router.delete("/servers/{server_id}")
async def delete_managed_server(
    server_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    _require_host_admin(current_user)
    srv = (
        await db.execute(
            select(AIServer).where(AIServer.id == server_id, AIServer.tenant_id == current_user.tenant_id)
        )
    ).scalars().first()
    if not srv:
        raise HTTPException(status_code=404, detail="服务器不存在")
    srv_name = srv.name
    await db.delete(srv)
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="host.server_deleted",
        target_type="ai_server",
        target_id=str(server_id),
        summary=f"删除受管执行服务器「{srv_name}」",
    )
    await db.commit()
    return {"deleted": True}


def _build_safe_linux_username(username: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_\-]", "_", (username or "").strip().lower()).strip("_-")
    if not cleaned:
        cleaned = "user"
    candidate = f"ai_{cleaned}"
    return candidate[:30]


async def _resolve_tenant_default_model(db: AsyncSession, tenant_id: uuid.UUID) -> str:
    rt = (
        await db.execute(
            select(AIGatewayModelRoute).where(
                AIGatewayModelRoute.tenant_id == tenant_id,
                AIGatewayModelRoute.is_default_chat.is_(True),
                AIGatewayModelRoute.enabled.is_(True),
            )
        )
    ).scalars().first()
    if rt and isinstance(rt.targets, list) and rt.targets:
        upstream = str((rt.targets[0] or {}).get("upstream_model") or "").strip()
        if upstream:
            return upstream
    return (rt.alias if rt else "") or "default"


async def _resolve_tenant_available_models(db: AsyncSession, tenant_id: uuid.UUID) -> list[str]:
    """返回当前租户已启用且绑定了可用 Provider 的对话路由别名列表（供 Claude Code /model 白名单使用）"""
    from app.modules.ai_platform.models.gateway import AIGatewayModelRoute, AIGatewayProvider

    enabled_pids = {
        str(pid)
        for pid in (
            await db.execute(
                select(AIGatewayProvider.id).where(
                    AIGatewayProvider.tenant_id == tenant_id,
                    AIGatewayProvider.enabled.is_(True),
                )
            )
        ).scalars().all()
    }
    routes = (
        await db.execute(
            select(AIGatewayModelRoute)
            .where(
                AIGatewayModelRoute.tenant_id == tenant_id,
                AIGatewayModelRoute.enabled.is_(True),
                AIGatewayModelRoute.is_default_embedding.is_(False),
            )
            .order_by(AIGatewayModelRoute.is_default_chat.desc(), AIGatewayModelRoute.alias.asc())
        )
    ).scalars().all()

    aliases: list[str] = []
    has_default = False
    for r in routes:
        if r.bucket == "embedding":
            continue
        all_targets = list(r.targets or []) + list(r.fallback_targets or [])
        if not any(
            isinstance(t, dict) and str(t.get("provider_id") or "") in enabled_pids
            for t in all_targets
        ):
            continue
        a = (r.alias or "").strip()
        if not a:
            continue
        if a.lower() == "default":
            has_default = True
            continue
        if a not in aliases:
            aliases.append(a)
    if not aliases and has_default:
        aliases.append("default")
    return aliases


async def sync_tenant_default_model_to_hosts(db: AsyncSession, tenant_id: uuid.UUID) -> int:
    """将租户最新默认模型与可用模型白名单同步推送到所有在线宿主机的已开通用户 ~/.claude/settings.json"""
    default_model = await _resolve_tenant_default_model(db, tenant_id)
    available_models = await _resolve_tenant_available_models(db, tenant_id)
    if (not default_model or default_model == "default") and not available_models:
        return 0

    mappings = (
        await db.execute(
            select(AIUserHostMapping).where(
                AIUserHostMapping.tenant_id == tenant_id,
                AIUserHostMapping.status == "active",
            )
        )
    ).scalars().all()

    synced = 0
    for m in mappings:
        if not await host_agent_hub.is_online_async(m.server_id):
            continue
        try:
            await host_agent_hub.send_rpc(
                m.server_id,
                "user.create",
                {
                    "linux_username": m.linux_username,
                    "home_dir": m.home_dir,
                    "default_model": default_model,
                    "available_models": available_models,
                },
                timeout=15.0,
            )
            synced += 1
        except Exception as exc:
            logger.warning("同步默认模型到宿主机用户 %s 失败: %s", m.linux_username, exc)
    return synced


def build_claude_permissions_from_policy(
    policy: Any | None,
    global_policy: dict[str, Any] | None = None,
) -> dict[str, list[str]]:
    """合并全局默认策略与个人策略，转换为 Claude Code settings.json 的 permissions.allow / deny"""
    from app.modules.ai_platform.governance.policy_engine import SYSTEM_HARD_DENY_BASH_PREFIXES

    merged_builtin: dict[str, str] = {}
    merged_bash: dict[str, str] = {}
    merged_mcp: dict[str, str] = {}

    if isinstance(global_policy, dict):
        merged_builtin.update(global_policy.get("builtin_tool_policies") or {})
        merged_bash.update(global_policy.get("bash_prefix_policies") or {})
        merged_mcp.update(global_policy.get("platform_mcp_policies") or {})

    if policy is not None:
        merged_builtin.update(getattr(policy, "builtin_tool_policies", None) or {})
        merged_bash.update(getattr(policy, "bash_prefix_policies", None) or {})
        merged_mcp.update(getattr(policy, "platform_mcp_policies", None) or {})

    allow_rules: list[str] = []
    deny_rules: list[str] = [f"Bash({p}:*)" for p in SYSTEM_HARD_DENY_BASH_PREFIXES]

    for tool_name, decision in merged_builtin.items():
        t = str(tool_name or "").strip()
        if not t:
            continue
        if decision == "allow":
            allow_rules.append(t)
        elif decision == "deny":
            deny_rules.append(t)

    for prefix, decision in merged_bash.items():
        p = str(prefix or "").strip()
        if not p:
            continue
        rule = f"Bash({p}:*)"
        if decision == "allow":
            allow_rules.append(rule)
        elif decision == "deny":
            deny_rules.append(rule)

    for mcp_tool, decision in merged_mcp.items():
        m = str(mcp_tool or "").strip()
        if not m:
            continue
        rule = m if m.startswith("mcp__") else f"mcp__novadev__{m}"
        if decision == "allow":
            allow_rules.append(rule)
        elif decision == "deny":
            deny_rules.append(rule)

    return {
        "allow": list(dict.fromkeys(allow_rules)),
        "deny": list(dict.fromkeys(deny_rules)),
    }


async def sync_user_policy_to_hosts(db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID) -> int:
    """将指定用户的（全局默认+个人覆盖）放行/禁止规则同步写入在线宿主机的 ~/.claude/settings.json"""
    from app.modules.ai_platform.governance.policy_engine import load_global_default_policy
    from app.modules.ai_platform.models.governance import AIUserPolicy

    global_policy = await load_global_default_policy(db, tenant_id)
    policy = (
        await db.execute(
            select(AIUserPolicy).where(
                AIUserPolicy.tenant_id == tenant_id,
                AIUserPolicy.user_id == user_id,
            )
        )
    ).scalars().first()
    permissions = build_claude_permissions_from_policy(policy, global_policy)

    mappings = (
        await db.execute(
            select(AIUserHostMapping).where(
                AIUserHostMapping.tenant_id == tenant_id,
                AIUserHostMapping.user_id == user_id,
                AIUserHostMapping.status == "active",
            )
        )
    ).scalars().all()

    synced = 0
    for m in mappings:
        if not await host_agent_hub.is_online_async(m.server_id):
            continue
        try:
            await host_agent_hub.send_rpc(
                m.server_id,
                "user.create",
                {
                    "linux_username": m.linux_username,
                    "home_dir": m.home_dir,
                    "permissions": permissions,
                },
                timeout=15.0,
            )
            synced += 1
        except Exception as exc:
            logger.warning("同步权限策略到宿主机用户 %s 失败: %s", m.linux_username, exc)
    return synced


async def sync_global_policy_to_all_hosts(db: AsyncSession, tenant_id: uuid.UUID) -> int:
    """全局默认策略变更时，合并各成员个人覆盖策略后全量同步到所有在线宿主机用户"""
    from app.modules.ai_platform.governance.policy_engine import load_global_default_policy
    from app.modules.ai_platform.models.governance import AIUserPolicy

    global_policy = await load_global_default_policy(db, tenant_id)
    pol_rows = (
        await db.execute(select(AIUserPolicy).where(AIUserPolicy.tenant_id == tenant_id))
    ).scalars().all()
    pol_by_user = {p.user_id: p for p in pol_rows}

    mappings = (
        await db.execute(
            select(AIUserHostMapping).where(
                AIUserHostMapping.tenant_id == tenant_id,
                AIUserHostMapping.status == "active",
            )
        )
    ).scalars().all()

    synced = 0
    for m in mappings:
        if not await host_agent_hub.is_online_async(m.server_id):
            continue
        permissions = build_claude_permissions_from_policy(pol_by_user.get(m.user_id), global_policy)
        try:
            await host_agent_hub.send_rpc(
                m.server_id,
                "user.create",
                {
                    "linux_username": m.linux_username,
                    "home_dir": m.home_dir,
                    "permissions": permissions,
                },
                timeout=15.0,
            )
            synced += 1
        except Exception as exc:
            logger.warning("同步全局默认策略到宿主机用户 %s 失败: %s", m.linux_username, exc)
    return synced


async def _auto_provision_user_on_server(
    db: AsyncSession,
    target_user: User,
    srv: AIServer,
) -> AIUserHostMapping | None:
    """首次访问终端/文件/Claude 会话台时，自动为当前用户在全局在线宿主机上开通独立 0700 隔离环境"""
    if not await host_agent_hub.is_online_async(srv.id):
        return None

    base_linux = _build_safe_linux_username(target_user.username)
    linux_user = base_linux
    suffix = 1
    while True:
        conflict = (
            await db.execute(
                select(AIUserHostMapping).where(
                    AIUserHostMapping.server_id == srv.id,
                    AIUserHostMapping.linux_username == linux_user,
                    AIUserHostMapping.user_id != target_user.id,
                )
            )
        ).scalars().first()
        if conflict is None:
            break
        suffix += 1
        linux_user = f"{base_linux[:26]}_{suffix}"

    prof = (
        await db.execute(
            select(AIUserProfile).where(
                AIUserProfile.tenant_id == target_user.tenant_id,
                AIUserProfile.user_id == target_user.id,
            )
        )
    ).scalars().first()
    if prof is None:
        prof = AIUserProfile(
            tenant_id=target_user.tenant_id,
            user_id=target_user.id,
            ai_enabled=True,
            claude_enabled=True,
            terminal_enabled=True,
        )
        db.add(prof)

    gw_raw, gw_prefix, gw_hash = generate_opaque_token("tpgw")
    db.add(
        AIGatewayKey(
            tenant_id=target_user.tenant_id,
            user_id=target_user.id,
            name=f"终端自动配置 ({srv.name})",
            key_prefix=gw_prefix,
            key_hash=gw_hash,
            source_tag="claude_terminal",
            is_active=True,
        )
    )
    mcp_raw, mcp_prefix, mcp_hash = generate_opaque_token("wtx")
    db.add(
        AIMcpToken(
            tenant_id=target_user.tenant_id,
            user_id=target_user.id,
            name=f"终端 MCP ({srv.name})",
            token_kind="personal_terminal",
            token_prefix=mcp_prefix,
            token_hash=mcp_hash,
            is_active=True,
            expires_at=datetime.now(timezone.utc) + timedelta(days=90),
        )
    )

    home_dir = f"{srv.home_base_dir.rstrip('/')}/{linux_user}"
    initial_password = secrets.token_urlsafe(14)
    base_url = settings.public_base_url.rstrip("/")
    default_model = await _resolve_tenant_default_model(db, target_user.tenant_id)
    available_models = await _resolve_tenant_available_models(db, target_user.tenant_id)
    from app.modules.ai_platform.governance.policy_engine import load_global_default_policy
    from app.modules.ai_platform.models.governance import AIUserPolicy

    global_policy = await load_global_default_policy(db, target_user.tenant_id)
    user_policy = (
        await db.execute(
            select(AIUserPolicy).where(
                AIUserPolicy.tenant_id == target_user.tenant_id,
                AIUserPolicy.user_id == target_user.id,
            )
        )
    ).scalars().first()
    permissions = build_claude_permissions_from_policy(user_policy, global_policy)

    await host_agent_hub.send_rpc(
        srv.id,
        "user.create",
        {
            "linux_username": linux_user,
            "home_dir": home_dir,
            "password": initial_password,
            "anthropic_base_url": f"{base_url}/gw",
            "anthropic_auth_token": gw_raw,
            "default_model": default_model,
            "available_models": available_models,
            "permissions": permissions,
            "mcp_url": f"{base_url}/api/v1/mcp",
            "mcp_token": mcp_raw,
        },
        timeout=30.0,
    )

    mapping = AIUserHostMapping(
        tenant_id=target_user.tenant_id,
        user_id=target_user.id,
        server_id=srv.id,
        linux_username=linux_user,
        home_dir=home_dir,
        default_work_dir=home_dir,
        provisioned_by_id=target_user.id,
        status="active",
    )
    db.add(mapping)
    await db.commit()
    await db.refresh(mapping)
    return mapping


@router.get("/my-servers")
async def list_my_usable_servers(
    include_disabled: bool = Query(default=False),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """
    返回当前用户可用的服务器列表：
    - 仅包含 `scope='global'`（全局共享）与 `scope='personal' AND owner_id=当前用户`（个人专属）；
    - 受管理员个人策略 `allowed_server_ids` 白名单约束；
    - 对有权限且在线已启用的服务器自动按用户懒开通 0700 独立隔离目录。
    """
    from app.modules.ai_platform.governance.policy_engine import load_user_policy

    mappings = {
        m.server_id: m
        for m in (
            await db.execute(
                select(AIUserHostMapping).where(
                    AIUserHostMapping.tenant_id == current_user.tenant_id,
                    AIUserHostMapping.user_id == current_user.id,
                    AIUserHostMapping.status == "active",
                )
            )
        ).scalars().all()
    }
    all_tenant_servers = (
        await db.execute(
            select(AIServer, User.username, User.full_name)
            .outerjoin(User, User.id == AIServer.owner_id)
            .where(AIServer.tenant_id == current_user.tenant_id)
            .order_by(AIServer.scope.desc(), AIServer.created_at.asc())
        )
    ).all()

    me_str = str(current_user.id)
    all_servers: list[tuple[AIServer, str | None, str | None, str]] = []
    for s, o_uname, o_fname in all_tenant_servers:
        s_scope = s.scope or "global"
        shared_set = {str(x) for x in (s.shared_user_ids or []) if x}
        if s_scope == "global":
            if s.enabled:
                all_servers.append((s, o_uname, o_fname, "global"))
        elif s.owner_id == current_user.id:
            if s.enabled or include_disabled:
                all_servers.append((s, o_uname, o_fname, "owner"))
        elif me_str in shared_set and s.enabled:
            all_servers.append((s, o_uname, o_fname, "shared"))

    pol = None if current_user.is_superuser else await load_user_policy(db, current_user.tenant_id, current_user.id)
    allowed_set = (
        {str(x) for x in pol.allowed_server_ids if x}
        if (pol and isinstance(pol.allowed_server_ids, list) and len(pol.allowed_server_ids) > 0)
        else None
    )
    servers = [
        item
        for item in all_servers
        if item[3] == "owner" or allowed_set is None or str(item[0].id) in allowed_set
    ]

    # 对当前用户有权且已启用的在线服务器自动开通 0700 个人隔离环境（含他人授权的个人服务器！）
    for srv, _, _, _ in servers:
        if srv.enabled and srv.id not in mappings:
            try:
                auto_m = await _auto_provision_user_on_server(db, current_user, srv)
                if auto_m is not None:
                    mappings[srv.id] = auto_m
            except Exception:
                await db.rollback()

    # 解析已授权成员姓名用于「我的服务器」展示
    needed_uids: set[uuid.UUID] = set()
    for srv, _, _, role in servers:
        if role == "owner":
            for uid_str in (srv.shared_user_ids or []):
                try:
                    needed_uids.add(uuid.UUID(str(uid_str)))
                except Exception:
                    pass
    shared_user_map: dict[str, dict[str, str]] = {}
    if needed_uids:
        urows = (
            await db.execute(select(User.id, User.username, User.full_name).where(User.id.in_(list(needed_uids))))
        ).all()
        for uid, uname, fname in urows:
            shared_user_map[str(uid)] = {"id": str(uid), "username": uname, "full_name": fname or uname}

    result = []
    for srv, o_uname, o_fname, access_role in servers:
        m = mappings.get(srv.id)
        if m is None and not current_user.is_superuser and access_role == "global":
            continue
        online = await host_agent_hub.is_online_async(srv.id)
        reason = ""
        if not srv.enabled:
            reason = "已停用"
        elif not online:
            reason = "Host Agent 当前离线"
        elif m is None:
            reason = "尚未开通个人 Linux 映射账号"
        sids = list(srv.shared_user_ids or []) if access_role == "owner" else []
        result.append(
            {
                "server_id": str(srv.id),
                "name": srv.name,
                "server_name": srv.name,
                "host": srv.host,
                "description": srv.description or "",
                "scope": srv.scope or "global",
                "access_role": access_role,
                "owner_id": str(srv.owner_id) if srv.owner_id else None,
                "owner_name": o_fname or o_uname or None,
                "shared_user_ids": sids,
                "shared_users": [shared_user_map[u] for u in sids if u in shared_user_map],
                "is_personal_exempt": bool(srv.is_personal_exempt),
                "enabled": bool(srv.enabled),
                "home_base_dir": srv.home_base_dir,
                "team_config_dir": srv.team_config_dir,
                "online": online,
                "usable": bool(srv.enabled and m is not None and online),
                "reason": reason,
                "linux_username": m.linux_username if m else None,
                "home_dir": m.home_dir if m else None,
                "default_work_dir": m.default_work_dir if m else None,
                "claude_cli_version": srv.claude_cli_version,
                "agent_version": srv.agent_version,
                "metrics_snapshot": srv.metrics_snapshot or {},
                "max_sessions_per_user": srv.max_sessions_per_user,
            }
        )
    return result


# ===================== 管理员一键开通个人 Linux 账号 + 个人目录 + 终端 `claude` 即用环境 =====================


@router.post("/admin/users/{target_user_id}/provision")
async def provision_user_isolated_environment(
    target_user_id: uuid.UUID,
    req: UserProvisionReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """
    一键开通用户的个人隔离 AI 环境：
    1. 校验 Linux 用户名合法性与唯一性；
    2. 生成个人网关密钥 `tpgw_`（算个人配额）与个人终端 MCP 令牌 `wtx_`（读本人权限内平台数据）；
    3. 远程调用执行机 Host Agent `user.create`：
       - `useradd -m -d /archive/home/<user> -s /bin/bash` & `chmod 700`
       - 自动写入 `~/.claude/settings.json` 指向统一网关 `/gw` 并配置 `novadev` HTTP MCP
       - 因此用户在终端输入 `claude` 即可直接开启新对话！
    4. Linux 初始随机密码仅随本次响应 `once=true` 回显一次，绝不写库、绝不打日志！
    """
    _require_host_admin(current_user)
    linux_user = req.linux_username.strip()
    if not LINUX_USERNAME_RE.match(linux_user) or linux_user == "root":
        raise HTTPException(status_code=400, detail="Linux 用户名格式不合法（仅允许小写字母、数字、下划线、短横线，且禁止 root）")

    target_user = (
        await db.execute(
            select(User).where(User.id == target_user_id, User.tenant_id == current_user.tenant_id)
        )
    ).scalars().first()
    if not target_user:
        raise HTTPException(status_code=404, detail="目标平台用户不存在")

    srv = (
        await db.execute(
            select(AIServer).where(AIServer.id == req.server_id, AIServer.tenant_id == current_user.tenant_id)
        )
    ).scalars().first()
    if not srv:
        raise HTTPException(status_code=404, detail="执行服务器不存在")

    conflict = (
        await db.execute(
            select(AIUserHostMapping).where(
                AIUserHostMapping.server_id == srv.id,
                AIUserHostMapping.linux_username == linux_user,
                AIUserHostMapping.user_id != target_user.id,
            )
        )
    ).scalars().first()
    if conflict:
        raise HTTPException(status_code=409, detail=f"该服务器上 Linux 用户名 {linux_user} 已被其他平台账号绑定")

    # 1. 创建或更新个人 AI 档案
    prof = (
        await db.execute(
            select(AIUserProfile).where(
                AIUserProfile.tenant_id == current_user.tenant_id,
                AIUserProfile.user_id == target_user.id,
            )
        )
    ).scalars().first()
    if prof is None:
        prof = AIUserProfile(tenant_id=current_user.tenant_id, user_id=target_user.id)
        db.add(prof)
    prof.ai_enabled = True
    prof.claude_enabled = req.enable_claude
    prof.terminal_enabled = req.enable_terminal
    prof.permission_mode_max = req.permission_mode_max
    if req.daily_cost_cap_usd is not None:
        overrides = dict(prof.quota_overrides or {})
        overrides.setdefault("claude", {})["daily_cost_usd"] = req.daily_cost_cap_usd
        prof.quota_overrides = overrides

    # 2. 为该终端环境签发专属网关 Key 与 MCP Token
    gw_raw, gw_prefix, gw_hash = generate_opaque_token("tpgw")
    db.add(
        AIGatewayKey(
            tenant_id=current_user.tenant_id,
            user_id=target_user.id,
            name=f"终端自动配置 ({srv.name})",
            key_prefix=gw_prefix,
            key_hash=gw_hash,
            source_tag="claude_terminal",
            is_active=True,
        )
    )
    mcp_raw, mcp_prefix, mcp_hash = generate_opaque_token("wtx")
    db.add(
        AIMcpToken(
            tenant_id=current_user.tenant_id,
            user_id=target_user.id,
            name=f"终端 MCP ({srv.name})",
            token_kind="personal_terminal",
            token_prefix=mcp_prefix,
            token_hash=mcp_hash,
            is_active=True,
            expires_at=datetime.now(timezone.utc) + timedelta(days=90),
        )
    )

    home_dir = f"{srv.home_base_dir.rstrip('/')}/{linux_user}"
    work_dir = home_dir
    initial_password = secrets.token_urlsafe(14)

    # 3. 调度在线 Host Agent 创建系统用户与 0700 个人目录（离线时仅保存映射并提示待同步）
    agent_provisioned = False
    default_model = await _resolve_tenant_default_model(db, current_user.tenant_id)
    from app.modules.ai_platform.governance.policy_engine import load_global_default_policy
    from app.modules.ai_platform.models.governance import AIUserPolicy

    global_policy = await load_global_default_policy(db, current_user.tenant_id)
    user_policy = (
        await db.execute(
            select(AIUserPolicy).where(
                AIUserPolicy.tenant_id == current_user.tenant_id,
                AIUserPolicy.user_id == target_user.id,
            )
        )
    ).scalars().first()
    permissions = build_claude_permissions_from_policy(user_policy, global_policy)
    available_models = await _resolve_tenant_available_models(db, current_user.tenant_id)
    if await host_agent_hub.is_online_async(srv.id):
        rpc_res = await host_agent_hub.send_rpc(
            srv.id,
            "user.create",
            {
                "linux_username": linux_user,
                "home_dir": home_dir,
                "password": initial_password,
                "anthropic_base_url": f"{settings.public_base_url.rstrip('/')}/gw",
                "anthropic_auth_token": gw_raw,
                "default_model": default_model,
                "available_models": available_models,
                "permissions": permissions,
                "mcp_url": f"{settings.public_base_url.rstrip('/')}/api/v1/mcp",
                "mcp_token": mcp_raw,
            },
            timeout=30.0,
        )
        agent_provisioned = bool((rpc_res or {}).get("created", True))

    mapping = (
        await db.execute(
            select(AIUserHostMapping).where(
                AIUserHostMapping.tenant_id == current_user.tenant_id,
                AIUserHostMapping.user_id == target_user.id,
                AIUserHostMapping.server_id == srv.id,
            )
        )
    ).scalars().first()
    if mapping is None:
        mapping = AIUserHostMapping(
            tenant_id=current_user.tenant_id,
            user_id=target_user.id,
            server_id=srv.id,
            linux_username=linux_user,
            home_dir=home_dir,
            default_work_dir=work_dir,
            provisioned_by_id=current_user.id,
            status="active",
        )
        db.add(mapping)
    else:
        mapping.linux_username = linux_user
        mapping.home_dir = home_dir
        mapping.default_work_dir = work_dir
        mapping.status = "active"

    await db.commit()
    return {
        "provisioned_on_host": agent_provisioned,
        "user_id": str(target_user.id),
        "server_id": str(srv.id),
        "linux_username": linux_user,
        "home_dir": home_dir,
        "initial_linux_password": initial_password if agent_provisioned else None,
        "once": True,
    }


# ===================== 个人隔离目录文件管理（经 Host Agent setuid fileop_helper 严格限界） =====================


async def _require_user_host_mapping(
    db: AsyncSession,
    user: User,
    server_id: uuid.UUID,
) -> AIUserHostMapping:
    m = (
        await db.execute(
            select(AIUserHostMapping).where(
                AIUserHostMapping.tenant_id == user.tenant_id,
                AIUserHostMapping.user_id == user.id,
                AIUserHostMapping.server_id == server_id,
                AIUserHostMapping.status == "active",
            )
        )
    ).scalars().first()
    if not m:
        raise HTTPException(status_code=403, detail="您尚未在该服务器开通个人隔离目录")
    return m


@router.get("/files/list")
async def list_personal_directory(
    server_id: uuid.UUID,
    path: str = Query(default=""),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    m = await _require_user_host_mapping(db, current_user, server_id)
    target_path = path.strip() or m.home_dir
    try:
        return await host_agent_hub.send_rpc(
            server_id,
            "fs.list",
            {"linux_username": m.linux_username, "home_dir": m.home_dir, "path": target_path},
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/files/read")
async def read_personal_file(
    server_id: uuid.UUID,
    path: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    m = await _require_user_host_mapping(db, current_user, server_id)
    try:
        return await host_agent_hub.send_rpc(
            server_id,
            "fs.read",
            {"linux_username": m.linux_username, "home_dir": m.home_dir, "path": path},
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/files/write")
async def write_personal_file(
    req: FileWriteReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    m = await _require_user_host_mapping(db, current_user, req.server_id)
    try:
        return await host_agent_hub.send_rpc(
            req.server_id,
            "fs.write",
            {
                "linux_username": m.linux_username,
                "home_dir": m.home_dir,
                "path": req.path,
                "content": req.content,
            },
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/files/upload")
async def upload_personal_file(
    server_id: uuid.UUID,
    dir_path: str = Query(default=""),
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    m = await _require_user_host_mapping(db, current_user, server_id)
    raw = await file.read()
    if len(raw) > 50 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="单文件上传上限为 50MB")
    dest_dir = dir_path.strip() or m.default_work_dir
    safe_name = (file.filename or "upload.bin").replace("/", "_").replace("..", "_")
    dest_path = f"{dest_dir.rstrip('/')}/{safe_name}"
    try:
        return await host_agent_hub.send_rpc(
            server_id,
            "fs.upload_b64",
            {
                "linux_username": m.linux_username,
                "home_dir": m.home_dir,
                "path": dest_path,
                "content_b64": base64.b64encode(raw).decode("ascii"),
            },
            timeout=60.0,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/files/mkdir")
async def mkdir_personal_dir(
    req: FileActionReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    m = await _require_user_host_mapping(db, current_user, req.server_id)
    try:
        return await host_agent_hub.send_rpc(
            req.server_id,
            "fs.mkdir",
            {"linux_username": m.linux_username, "home_dir": m.home_dir, "path": req.path},
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/files/delete")
async def delete_personal_file(
    req: FileActionReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    m = await _require_user_host_mapping(db, current_user, req.server_id)
    try:
        res = await host_agent_hub.send_rpc(
            req.server_id,
            "fs.delete",
            {"linux_username": m.linux_username, "home_dir": m.home_dir, "path": req.path},
        )
        from app.modules.ai_platform.governance.api import write_ai_audit_log

        await write_ai_audit_log(
            db,
            tenant_id=current_user.tenant_id,
            actor=current_user,
            event_type="file.deleted",
            target_type="host_file",
            target_id=str(req.server_id),
            summary=f"删除个人空间文件：{req.path}",
            detail={"server_id": str(req.server_id), "path": req.path},
        )
        await db.commit()
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/files/rename")
async def rename_personal_file(
    req: FileActionReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    if not req.new_path:
        raise HTTPException(status_code=400, detail="缺少目标路径 new_path")
    m = await _require_user_host_mapping(db, current_user, req.server_id)
    try:
        return await host_agent_hub.send_rpc(
            req.server_id,
            "fs.rename",
            {
                "linux_username": m.linux_username,
                "home_dir": m.home_dir,
                "path": req.path,
                "new_path": req.new_path,
            },
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/files/copy")
async def copy_personal_file(
    req: FileActionReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    if not req.new_path:
        raise HTTPException(status_code=400, detail="缺少目标路径 new_path")
    m = await _require_user_host_mapping(db, current_user, req.server_id)
    try:
        return await host_agent_hub.send_rpc(
            req.server_id,
            "fs.copy",
            {
                "linux_username": m.linux_username,
                "home_dir": m.home_dir,
                "path": req.path,
                "new_path": req.new_path,
            },
            timeout=60.0,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/files/download")
async def download_personal_file(
    server_id: uuid.UUID,
    path: str,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    m = await _require_user_host_mapping(db, current_user, server_id)
    try:
        res = await host_agent_hub.send_rpc(
            server_id,
            "fs.download_b64",
            {"linux_username": m.linux_username, "home_dir": m.home_dir, "path": path},
            timeout=60.0,
        )
        raw = base64.b64decode(str((res or {}).get("content_b64") or ""))
        fname = str((res or {}).get("filename") or "download.bin").replace('"', "_")
        return Response(
            content=raw,
            media_type="application/octet-stream",
            headers={"Content-Disposition": f'attachment; filename="{fname}"'},
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ===================== 个人 Git 凭据加密托管 =====================


@router.get("/git-credentials")
async def list_my_git_credentials(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    rows = (
        await db.execute(
            select(AIUserGitCredential)
            .where(
                AIUserGitCredential.tenant_id == current_user.tenant_id,
                AIUserGitCredential.user_id == current_user.id,
            )
            .order_by(desc(AIUserGitCredential.updated_at))
        )
    ).scalars().all()
    return [
        {
            "id": str(r.id),
            "name": r.name,
            "host_domain": r.host_domain,
            "auth_type": r.auth_type,
            "git_username": r.git_username,
            "secret_masked": r.secret_masked,
        }
        for r in rows
    ]


@router.post("/git-credentials")
async def upsert_my_git_credential(
    req: GitCredentialUpsertReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    if is_masked_placeholder(req.secret):
        raise HTTPException(status_code=400, detail="禁止提交脱敏掩码 ****")
    domain = req.host_domain.strip().lower()
    row = (
        await db.execute(
            select(AIUserGitCredential).where(
                AIUserGitCredential.tenant_id == current_user.tenant_id,
                AIUserGitCredential.user_id == current_user.id,
                AIUserGitCredential.host_domain == domain,
            )
        )
    ).scalars().first()
    if row is None:
        row = AIUserGitCredential(
            id=uuid.uuid4(),
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            host_domain=domain,
            name=req.name.strip(),
            secret_enc="",
        )
        db.add(row)

    aad = build_aad(current_user.tenant_id, "ai_user_git_credentials", row.id, "secret")
    row.name = req.name.strip()
    row.auth_type = req.auth_type
    row.git_username = req.git_username.strip()
    row.secret_enc = encrypt_secret(req.secret.strip(), aad=aad)
    row.secret_masked = mask_secret(req.secret)
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="git_cred.upserted",
        target_type="git_credential",
        target_id=str(row.id),
        summary=f"配置 Git 凭据「{row.name}」（{row.host_domain}，方式={row.auth_type}）",
    )
    await db.commit()
    return {"id": str(row.id), "host_domain": row.host_domain, "secret_masked": row.secret_masked}


@router.delete("/git-credentials/{cred_id}")
async def delete_my_git_credential(
    cred_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    row = (
        await db.execute(
            select(AIUserGitCredential).where(
                AIUserGitCredential.id == cred_id,
                AIUserGitCredential.tenant_id == current_user.tenant_id,
                AIUserGitCredential.user_id == current_user.id,
            )
        )
    ).scalars().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Git 凭据不存在")
    cred_domain = row.host_domain
    await db.delete(row)
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="git_cred.deleted",
        target_type="git_credential",
        target_id=str(cred_id),
        summary=f"删除 Git 凭据（{cred_domain}）",
    )
    await db.commit()
    return {"deleted": True}


# ===================== 部门共享与个人文件外链分享 =====================


TEXT_PREVIEW_EXTS = {
    ".txt", ".md", ".markdown", ".py", ".ts", ".tsx", ".js", ".jsx", ".vue", ".json",
    ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".sh", ".bash", ".zsh", ".sql",
    ".html", ".htm", ".css", ".scss", ".xml", ".csv", ".log", ".env", ".go", ".rs",
    ".java", ".c", ".cpp", ".h", ".hpp", ".dockerfile",
}
IMAGE_PREVIEW_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp"}


class FileShareCreateReq(BaseModel):
    server_id: uuid.UUID
    file_path: str = Field(..., min_length=1, max_length=500)
    file_name: str | None = Field(default=None, max_length=200)
    file_size: int = Field(default=0, ge=0)
    share_type: str = Field(default="link", pattern="^(department|link)$")
    group_id: uuid.UUID | None = None
    permission: str = Field(default="read", pattern="^(read|write)$")
    description: str | None = Field(default=None, max_length=300)
    expires_days: int | None = Field(default=7, ge=0, le=365)


def _guess_preview_kind(filename: str) -> str:
    low = filename.lower()
    for ext in IMAGE_PREVIEW_EXTS:
        if low.endswith(ext):
            return "image"
    for ext in TEXT_PREVIEW_EXTS:
        if low.endswith(ext):
            return "text"
    if "." not in low:
        return "text"
    return "binary"


def _serialize_file_share(
    s: AIFileShare,
    *,
    owner_name: str = "",
    group_name: str = "",
    server_name: str = "",
) -> dict[str, Any]:
    base = settings.public_base_url.rstrip("/")
    now = datetime.now(timezone.utc)
    expired = bool(s.expires_at and s.expires_at < now)
    return {
        "id": str(s.id),
        "owner_id": str(s.owner_id),
        "owner_name": owner_name or s.linux_username,
        "server_id": str(s.server_id),
        "server_name": server_name,
        "file_path": s.file_path,
        "file_name": s.file_name,
        "file_size": s.file_size,
        "share_type": s.share_type,
        "group_id": str(s.group_id) if s.group_id else None,
        "group_name": group_name or ("全员共享" if s.share_type == "department" and not s.group_id else ""),
        "share_token": s.share_token,
        "share_url": f"{base}/share/{s.share_token}" if s.share_token else None,
        "permission": s.permission,
        "description": s.description or "",
        "expires_at": s.expires_at.isoformat() if s.expires_at else None,
        "expired": expired,
        "access_count": s.access_count,
        "is_active": s.is_active,
        "preview_kind": _guess_preview_kind(s.file_name),
        "created_at": s.created_at.isoformat() if s.created_at else None,
    }


@router.get("/files/departments")
async def list_shareable_departments(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """列出当前租户下可用于部门共享的部门/用户组（优先标记当前用户所在部门）"""
    my_gids = {g.id for g in (getattr(current_user, "groups", []) or [])}
    rows = (
        await db.execute(
            select(Group)
            .where(Group.tenant_id == current_user.tenant_id)
            .order_by(Group.name.asc())
        )
    ).scalars().all()
    out = [
        {
            "id": str(g.id),
            "name": g.name,
            "description": g.description or "",
            "is_member": g.id in my_gids,
        }
        for g in rows
    ]
    out.sort(key=lambda x: (not x["is_member"], x["name"]))
    return out


@router.post("/files/shares", status_code=status.HTTP_201_CREATED)
async def create_file_share(
    req: FileShareCreateReq,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """将个人隔离目录中的文件共享给部门，或生成外链分享（支持自定义有效期，默认 7 天，0 表示永不过期）"""
    m = await _require_user_host_mapping(db, current_user, req.server_id)
    home_norm = m.home_dir.rstrip("/")
    fpath = req.file_path.strip()
    if not (fpath.startswith(home_norm + "/")) or ".." in fpath.split("/"):
        raise HTTPException(status_code=400, detail="仅允许分享您个人隔离目录内的文件")

    fname = (req.file_name or fpath.rsplit("/", 1)[-1]).strip()[:200]
    group_name = ""
    if req.share_type == "department" and req.group_id is not None:
        grp = (
            await db.execute(
                select(Group).where(Group.id == req.group_id, Group.tenant_id == current_user.tenant_id)
            )
        ).scalars().first()
        if grp is None:
            raise HTTPException(status_code=404, detail="目标部门不存在")
        group_name = grp.name

    # 若同文件已共享到同一部门，直接更新描述/权限/有效期
    if req.share_type == "department":
        existing = (
            await db.execute(
                select(AIFileShare).where(
                    AIFileShare.tenant_id == current_user.tenant_id,
                    AIFileShare.owner_id == current_user.id,
                    AIFileShare.server_id == req.server_id,
                    AIFileShare.file_path == fpath,
                    AIFileShare.share_type == "department",
                    AIFileShare.group_id == req.group_id,
                    AIFileShare.is_active.is_(True),
                )
            )
        ).scalars().first()
        if existing is not None:
            existing.permission = req.permission
            existing.description = (req.description or "").strip() or existing.description
            existing.file_size = req.file_size or existing.file_size
            await db.commit()
            await db.refresh(existing)
            return _serialize_file_share(
                existing,
                owner_name=current_user.full_name or current_user.username,
                group_name=group_name,
            )

    expires_at = None
    if req.expires_days and req.expires_days > 0:
        expires_at = datetime.now(timezone.utc) + timedelta(days=req.expires_days)

    share = AIFileShare(
        id=uuid.uuid4(),
        tenant_id=current_user.tenant_id,
        owner_id=current_user.id,
        server_id=req.server_id,
        linux_username=m.linux_username,
        home_dir=m.home_dir,
        file_path=fpath,
        file_name=fname,
        is_dir=False,
        file_size=req.file_size,
        share_type=req.share_type,
        group_id=req.group_id if req.share_type == "department" else None,
        share_token=secrets.token_urlsafe(24) if req.share_type == "link" else None,
        permission=req.permission,
        description=(req.description or "").strip() or None,
        expires_at=expires_at,
        is_active=True,
    )
    db.add(share)
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="file.share_created",
        target_type="file_share",
        target_id=str(share.id),
        summary=f"发起文件{'外链分享' if req.share_type == 'link' else '部门共享'}：{fname}（路径={fpath}）",
        detail={"share_type": req.share_type, "file_path": fpath, "group_name": group_name},
    )
    await db.commit()
    await db.refresh(share)
    srv = (await db.execute(select(AIServer).where(AIServer.id == req.server_id))).scalars().first()
    return _serialize_file_share(
        share,
        owner_name=current_user.full_name or current_user.username,
        group_name=group_name,
        server_name=srv.name if srv else "",
    )


@router.get("/files/shares/mine")
async def list_my_file_shares(
    share_type: str | None = Query(default=None, pattern="^(department|link)$"),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """列出我发起的所有外链分享与部门共享记录"""
    filters = [
        AIFileShare.tenant_id == current_user.tenant_id,
        AIFileShare.owner_id == current_user.id,
        AIFileShare.is_active.is_(True),
    ]
    if share_type:
        filters.append(AIFileShare.share_type == share_type)
    rows = (
        await db.execute(
            select(AIFileShare, Group.name, AIServer.name)
            .outerjoin(Group, Group.id == AIFileShare.group_id)
            .outerjoin(AIServer, AIServer.id == AIFileShare.server_id)
            .where(*filters)
            .order_by(desc(AIFileShare.created_at))
            .limit(200)
        )
    ).all()
    me_name = current_user.full_name or current_user.username
    return [
        _serialize_file_share(s, owner_name=me_name, group_name=gname or "", server_name=sname or "")
        for s, gname, sname in rows
    ]


@router.get("/files/shares/department")
async def list_department_shared_files(
    group_id: uuid.UUID | None = Query(default=None),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    """列出当前用户可见的部门共享文件（本部门共享 + 全员共享 + 我自己共享出去的）"""
    my_gids = [g.id for g in (getattr(current_user, "groups", []) or [])]
    filters = [
        AIFileShare.tenant_id == current_user.tenant_id,
        AIFileShare.share_type == "department",
        AIFileShare.is_active.is_(True),
    ]
    if group_id is not None:
        filters.append(AIFileShare.group_id == group_id)
    elif not current_user.is_superuser:
        vis_conds = [AIFileShare.group_id.is_(None), AIFileShare.owner_id == current_user.id]
        if my_gids:
            vis_conds.append(AIFileShare.group_id.in_(my_gids))
        filters.append(or_(*vis_conds))

    rows = (
        await db.execute(
            select(AIFileShare, User.full_name, User.username, Group.name, AIServer.name)
            .outerjoin(User, User.id == AIFileShare.owner_id)
            .outerjoin(Group, Group.id == AIFileShare.group_id)
            .outerjoin(AIServer, AIServer.id == AIFileShare.server_id)
            .where(*filters)
            .order_by(desc(AIFileShare.created_at))
            .limit(200)
        )
    ).all()
    now = datetime.now(timezone.utc)
    return [
        _serialize_file_share(
            s,
            owner_name=fname or uname or s.linux_username,
            group_name=gname or "",
            server_name=sname or "",
        )
        for s, fname, uname, gname, sname in rows
        if not (s.expires_at and s.expires_at < now)
    ]


@router.delete("/files/shares/{share_id}")
async def revoke_file_share(
    share_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    share = (
        await db.execute(
            select(AIFileShare).where(
                AIFileShare.id == share_id,
                AIFileShare.tenant_id == current_user.tenant_id,
            )
        )
    ).scalars().first()
    if share is None:
        raise HTTPException(status_code=404, detail="分享记录不存在")
    if share.owner_id != current_user.id and not current_user.is_superuser:
        raise HTTPException(status_code=403, detail="仅文件所有者可撤销共享")
    share.is_active = False
    from app.modules.ai_platform.governance.api import write_ai_audit_log

    await write_ai_audit_log(
        db,
        tenant_id=current_user.tenant_id,
        actor=current_user,
        event_type="file.share_revoked",
        target_type="file_share",
        target_id=str(share.id),
        summary=f"撤销文件{'外链分享' if share.share_type == 'link' else '部门共享'}：{share.file_name}",
    )
    await db.commit()
    return {"revoked": True}


async def _check_department_share_access(
    db: AsyncSession, share_id: uuid.UUID, current_user: User
) -> AIFileShare:
    share = (
        await db.execute(
            select(AIFileShare).where(
                AIFileShare.id == share_id,
                AIFileShare.tenant_id == current_user.tenant_id,
                AIFileShare.is_active.is_(True),
            )
        )
    ).scalars().first()
    if share is None:
        raise HTTPException(status_code=404, detail="共享文件不存在或已撤销")
    if share.expires_at and share.expires_at < datetime.now(timezone.utc):
        raise HTTPException(status_code=410, detail="该共享已过期")
    if not current_user.is_superuser and share.owner_id != current_user.id:
        my_gids = {g.id for g in (getattr(current_user, "groups", []) or [])}
        if share.share_type == "department" and share.group_id is not None and share.group_id not in my_gids:
            raise HTTPException(status_code=403, detail="您不在该共享所属部门中")
        if share.share_type != "department":
            raise HTTPException(status_code=403, detail="无权访问该文件")
    return share


@router.get("/files/shares/{share_id}/read")
async def read_shared_file_content(
    share_id: uuid.UUID,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    share = await _check_department_share_access(db, share_id, current_user)
    share.access_count = int(share.access_count or 0) + 1
    await db.commit()
    try:
        res = await host_agent_hub.send_rpc(
            share.server_id,
            "fs.read",
            {"linux_username": share.linux_username, "home_dir": share.home_dir, "path": share.file_path},
            timeout=30.0,
        )
        return {
            "id": str(share.id),
            "file_name": share.file_name,
            "file_path": share.file_path,
            "preview_kind": _guess_preview_kind(share.file_name),
            "content": (res or {}).get("content") or "",
        }
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"读取共享文件失败: {exc}") from exc


@router.get("/files/shares/{share_id}/download")
async def download_shared_file(
    share_id: uuid.UUID,
    inline: bool = Query(default=False),
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_async_session),
):
    share = await _check_department_share_access(db, share_id, current_user)
    share.access_count = int(share.access_count or 0) + 1
    await db.commit()
    try:
        res = await host_agent_hub.send_rpc(
            share.server_id,
            "fs.download_b64",
            {"linux_username": share.linux_username, "home_dir": share.home_dir, "path": share.file_path},
            timeout=60.0,
        )
        raw = base64.b64decode(str((res or {}).get("content_b64") or ""))
        mime = mimetypes.guess_type(share.file_name)[0] or "application/octet-stream"
        disp = "inline" if inline else "attachment"
        encoded_name = quote(share.file_name)
        return Response(
            content=raw,
            media_type=mime,
            headers={"Content-Disposition": f"{disp}; filename*=UTF-8''{encoded_name}"},
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"下载共享文件失败: {exc}") from exc


# ===================== 公开外链访问接口（持分享链接即可免登录预览/下载） =====================


async def _resolve_public_share_token(db: AsyncSession, token: str) -> tuple[AIFileShare, str]:
    row = (
        await db.execute(
            select(AIFileShare, User.full_name, User.username)
            .outerjoin(User, User.id == AIFileShare.owner_id)
            .where(
                AIFileShare.share_token == token.strip(),
                AIFileShare.share_type == "link",
                AIFileShare.is_active.is_(True),
            )
        )
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="分享链接不存在或已被撤销")
    share, fname, uname = row
    if share.expires_at and share.expires_at < datetime.now(timezone.utc):
        raise HTTPException(status_code=410, detail="该分享链接已过期")
    return share, (fname or uname or share.linux_username)


@router.get("/public/shares/{token}")
async def get_public_file_share_meta(
    token: str,
    db: AsyncSession = Depends(get_async_session),
):
    """免登录获取外链分享文件信息与文本预览"""
    share, owner_name = await _resolve_public_share_token(db, token)
    share.access_count = int(share.access_count or 0) + 1
    await db.commit()

    preview_kind = _guess_preview_kind(share.file_name)
    text_preview: str | None = None
    if preview_kind == "text":
        try:
            res = await host_agent_hub.send_rpc(
                share.server_id,
                "fs.read",
                {"linux_username": share.linux_username, "home_dir": share.home_dir, "path": share.file_path},
                timeout=20.0,
            )
            text_preview = str((res or {}).get("content") or "")[:200000]
        except Exception:
            text_preview = None

    return {
        "file_name": share.file_name,
        "file_size": share.file_size,
        "owner_name": owner_name,
        "description": share.description or "",
        "expires_at": share.expires_at.isoformat() if share.expires_at else None,
        "access_count": share.access_count,
        "created_at": share.created_at.isoformat() if share.created_at else None,
        "preview_kind": preview_kind,
        "content": text_preview,
        "download_url": f"/api/v1/ai-platform/host/public/shares/{token}/download",
        "inline_url": f"/api/v1/ai-platform/host/public/shares/{token}/download?inline=1",
    }


@router.get("/public/shares/{token}/download")
async def download_public_file_share(
    token: str,
    inline: bool = Query(default=False),
    db: AsyncSession = Depends(get_async_session),
):
    """免登录直接下载或内联预览外链分享的文件"""
    share, _ = await _resolve_public_share_token(db, token)
    if not inline:
        share.access_count = int(share.access_count or 0) + 1
        await db.commit()
    try:
        res = await host_agent_hub.send_rpc(
            share.server_id,
            "fs.download_b64",
            {"linux_username": share.linux_username, "home_dir": share.home_dir, "path": share.file_path},
            timeout=60.0,
        )
        raw = base64.b64decode(str((res or {}).get("content_b64") or ""))
        mime = mimetypes.guess_type(share.file_name)[0] or "application/octet-stream"
        disp = "inline" if inline else "attachment"
        encoded_name = quote(share.file_name)
        return Response(
            content=raw,
            media_type=mime,
            headers={"Content-Disposition": f"{disp}; filename*=UTF-8''{encoded_name}"},
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"获取分享文件失败: {exc}") from exc
