"""
独立飞书自建应用异步客户端（继承 L0 FeishuAppBaseClient + 扩展个人文档 OAuth 托管）

纯 HTTP 收发与加解密已下沉至 L0 `app.modules.notification_center.feishu_app`，
此处仅保留 `ai_platform` 专属的个人飞书文档 OAuth 读取能力，保持 100% 兼容导出。
"""

from __future__ import annotations

import asyncio
import logging
import re
import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import build_aad, decrypt_secret, encrypt_secret
from app.modules.ai_platform.models.im import AIFeishuUserToken
from app.modules.notification_center.feishu_app import (
    FEISHU_API_BASE,
    FeishuAppBaseClient,
    decrypt_feishu_callback_encrypt,
    load_decrypted_feishu_credentials,
    verify_feishu_signature,
)

logger = logging.getLogger(__name__)


class FeishuAppClient(FeishuAppBaseClient):
    """单租户飞书自建应用客户端（继承 L0 基础 HTTP 能力 + 扩展个人文档 OAuth）"""

    # ===================== 个人飞书文档 OAuth 授权与安全读取 =====================

    def build_doc_oauth_authorize_url(self, redirect_uri: str, state: str) -> str:
        scopes = "docx:document:readonly wiki:wiki:readonly sheets:spreadsheet:readonly bitable:app:readonly"
        qs = urllib.parse.urlencode(
            {
                "app_id": self.app_id,
                "redirect_uri": redirect_uri,
                "scope": scopes,
                "state": state,
            }
        )
        return f"{FEISHU_API_BASE}/authen/v1/authorize?{qs}"

    async def exchange_doc_oauth_code(self, code: str) -> dict[str, Any]:
        app_tok = await self.get_tenant_access_token()
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0)) as client:
            resp = await client.post(
                f"{FEISHU_API_BASE}/authen/v1/oidc/access_token",
                headers={"Authorization": f"Bearer {app_tok}", "Content-Type": "application/json"},
                json={"grant_type": "authorization_code", "code": code},
            )
            resp.raise_for_status()
            data = resp.json()
        if data.get("code") != 0:
            raise RuntimeError(f"飞书文档 OAuth 换取令牌失败: {data.get('msg')}")
        return data.get("data") or {}

    async def get_valid_user_doc_access_token(
        self,
        db: AsyncSession,
        user_id: uuid.UUID,
    ) -> str:
        rec = (
            await db.execute(
                select(AIFeishuUserToken).where(
                    AIFeishuUserToken.tenant_id == self.tenant_id,
                    AIFeishuUserToken.user_id == user_id,
                )
            )
        ).scalars().first()
        if rec is None:
            raise PermissionError("您尚未完成飞书个人文档授权，请先在「个人中心 / 飞书绑定」点击授权读取飞书文档")

        aad_acc = build_aad(self.tenant_id, "ai_feishu_user_tokens", user_id, "access")
        aad_ref = build_aad(self.tenant_id, "ai_feishu_user_tokens", user_id, "refresh")
        now = datetime.now(timezone.utc)
        if rec.expires_at > now + timedelta(minutes=5):
            return decrypt_secret(rec.access_token_enc, aad=aad_acc)

        refresh_tok = decrypt_secret(rec.refresh_token_enc, aad=aad_ref)
        app_tok = await self.get_tenant_access_token()
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(12.0)) as client:
                resp = await client.post(
                    f"{FEISHU_API_BASE}/authen/v1/oidc/refresh_access_token",
                    headers={"Authorization": f"Bearer {app_tok}", "Content-Type": "application/json"},
                    json={"grant_type": "refresh_token", "refresh_token": refresh_tok},
                )
                resp.raise_for_status()
                body = resp.json()
        except (httpx.TimeoutException, httpx.TransportError, asyncio.CancelledError) as net_err:
            logger.warning("飞书文档 OAuth 刷新遇到网络抖动，保留原授权记录: %s", net_err)
            if rec.expires_at > now:
                return decrypt_secret(rec.access_token_enc, aad=aad_acc)
            raise RuntimeError("飞书文档令牌刷新网络超时，请稍后重试") from net_err

        if body.get("code") != 0:
            raise PermissionError(f"飞书文档授权已过期，请重新完成个人授权 ({body.get('msg')})")

        d = body.get("data") or {}
        new_acc = d.get("access_token") or ""
        new_ref = d.get("refresh_token") or refresh_tok
        rec.access_token_enc = encrypt_secret(new_acc, aad=aad_acc)
        rec.refresh_token_enc = encrypt_secret(new_ref, aad=aad_ref)
        rec.expires_at = now + timedelta(seconds=int(d.get("expires_in") or 7000))
        if d.get("refresh_expires_in"):
            rec.refresh_expires_at = now + timedelta(seconds=int(d["refresh_expires_in"]))
        await db.commit()
        return new_acc

    async def read_feishu_doc_by_url(
        self,
        db: AsyncSession,
        user_id: uuid.UUID,
        url: str,
    ) -> dict[str, Any]:
        user_tok = await self.get_valid_user_doc_access_token(db, user_id)
        headers = {"Authorization": f"Bearer {user_tok}"}

        m_wiki = re.search(r"/wiki/([A-Za-z0-9]+)", url)
        m_docx = re.search(r"/docx/([A-Za-z0-9]+)", url)
        m_sheet = re.search(r"/sheets/([A-Za-z0-9]+)", url)
        m_base = re.search(r"/base/([A-Za-z0-9]+)", url)

        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0)) as client:
            doc_token = m_docx.group(1) if m_docx else None
            if m_wiki and not doc_token:
                w_resp = await client.get(
                    f"{FEISHU_API_BASE}/wiki/v2/spaces/get_node",
                    params={"token": m_wiki.group(1)},
                    headers=headers,
                )
                w_data = w_resp.json()
                node = ((w_data.get("data") or {}).get("node")) or {}
                if node.get("obj_type") in ("docx", "doc"):
                    doc_token = node.get("obj_token")
                else:
                    return {"type": "wiki_node", "node": node}

            if doc_token:
                r_resp = await client.get(
                    f"{FEISHU_API_BASE}/docx/v1/documents/{doc_token}/raw_content",
                    headers=headers,
                )
                r_data = r_resp.json()
                if r_data.get("code") != 0:
                    raise PermissionError(f"读取飞书文档失败: {r_data.get('msg')}")
                return {
                    "type": "docx",
                    "document_id": doc_token,
                    "content": ((r_data.get("data") or {}).get("content") or "")[:32000],
                }

            if m_sheet:
                st = m_sheet.group(1)
                meta = (
                    await client.get(
                        f"{FEISHU_API_BASE}/sheets/v3/spreadsheets/{st}/sheets/query",
                        headers=headers,
                    )
                ).json()
                return {
                    "type": "sheets",
                    "spreadsheet_token": st,
                    "sheets": (meta.get("data") or {}).get("sheets", []),
                }

            if m_base:
                bt = m_base.group(1)
                tbls = (
                    await client.get(
                        f"{FEISHU_API_BASE}/bitable/v1/apps/{bt}/tables",
                        headers=headers,
                    )
                ).json()
                return {
                    "type": "bitable",
                    "app_token": bt,
                    "tables": (tbls.get("data") or {}).get("items", []),
                }

        raise ValueError("暂不支持该飞书链接格式（支持 /docx/、/wiki/、/sheets/、/base/）")


_CLIENT_CACHE: dict[tuple[uuid.UUID, str], FeishuAppClient] = {}


async def load_tenant_feishu_client(db: AsyncSession, tenant_id: uuid.UUID) -> FeishuAppClient | None:
    """加载 AI 中台扩展版飞书自建应用客户端（复用 L0 凭证解密逻辑）"""
    creds = await load_decrypted_feishu_credentials(db, tenant_id)
    if creds is None:
        return None

    cache_key = (tenant_id, creds["cache_sig"])
    cached = _CLIENT_CACHE.get(cache_key)
    if cached is not None:
        cached.bot_name = creds["bot_name"]
        cached.frontend_url = creds["frontend_url"]
        return cached

    client = FeishuAppClient(
        tenant_id=tenant_id,
        app_id=creds["app_id"],
        app_secret=creds["app_secret"],
        encrypt_key=creds["encrypt_key"],
        verification_token=creds["verification_token"],
        bot_name=creds["bot_name"],
        frontend_url=creds["frontend_url"],
    )
    _CLIENT_CACHE[cache_key] = client
    return client


__all__ = [
    "FEISHU_API_BASE",
    "FeishuAppClient",
    "decrypt_feishu_callback_encrypt",
    "verify_feishu_signature",
    "load_tenant_feishu_client",
]
