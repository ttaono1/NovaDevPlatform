"""
独立飞书自建应用异步客户端（Open API + 回调验签解密 + 个人文档 OAuth 托管）

关键安全与可靠性保证：
1. `send_private_card` 强制使用 `receive_id_type=open_id` 发起机器人 1v1 单聊，仅目标责任人本人可见。
2. `tenant_access_token` 进程内缓存并带 `asyncio.Lock` 单飞刷新。
3. 个人飞书文档 OAuth 令牌使用 AES-256-GCM + AAD(tenant_id|user_id) 加密存储；
   刷新时若遇超时或网络抖动保留既有授权不删除。
4. 支持飞书事件订阅 Encrypt Key 的 AES-256-CBC 解密与 SHA-256 签名校验。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import re
import time
import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import build_aad, decrypt_secret, encrypt_secret, is_encrypted
from app.models.api_test_integration_config import FeishuIntegrationConfig
from app.modules.ai_platform.models.im import AIFeishuUserToken

logger = logging.getLogger(__name__)

FEISHU_API_BASE = "https://open.feishu.cn/open-apis"


def decrypt_feishu_callback_encrypt(encrypt_b64: str, encrypt_key: str) -> dict[str, Any]:
    """按飞书开放平台规范解密加密回调体：key = SHA256(encrypt_key), iv = raw[:16], AES-256-CBC + PKCS7"""
    key = hashlib.sha256(encrypt_key.encode("utf-8")).digest()
    raw = base64.b64decode(encrypt_b64)
    if len(raw) <= 16:
        raise ValueError("飞书加密回调体长度非法")
    iv, ct = raw[:16], raw[16:]
    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    padded = decryptor.update(ct) + decryptor.finalize()
    pad_len = padded[-1]
    if pad_len < 1 or pad_len > 16:
        raise ValueError("飞书回调 PKCS7 Padding 非法")
    plaintext = padded[:-pad_len].decode("utf-8")
    return json.loads(plaintext)


def verify_feishu_signature(
    timestamp: str,
    nonce: str,
    encrypt_key: str,
    raw_body: bytes,
    signature: str,
) -> bool:
    """校验飞书事件订阅请求头 X-Lark-Signature"""
    if not signature or not encrypt_key:
        return False
    digest = hashlib.sha256(
        (timestamp + nonce + encrypt_key).encode("utf-8") + raw_body
    ).hexdigest()
    import hmac

    return hmac.compare_digest(digest, signature)


class FeishuAppClient:
    """单租户飞书自建应用客户端"""

    def __init__(
        self,
        *,
        tenant_id: uuid.UUID,
        app_id: str,
        app_secret: str,
        encrypt_key: str = "",
        verification_token: str = "",
        bot_name: str = "NovaDev 智能研发助手",
        frontend_url: str = "",
    ) -> None:
        self.tenant_id = tenant_id
        self.app_id = app_id.strip()
        self.app_secret = app_secret.strip()
        self.encrypt_key = encrypt_key.strip()
        self.verification_token = verification_token.strip()
        self.bot_name = bot_name or "NovaDev 智能研发助手"
        self.frontend_url = frontend_url.rstrip("/")
        self._token: str = ""
        self._token_expire_mono: float = 0.0
        self._token_lock = asyncio.Lock()

    async def get_tenant_access_token(self) -> str:
        now = time.monotonic()
        if self._token and now < self._token_expire_mono:
            return self._token

        async with self._token_lock:
            now = time.monotonic()
            if self._token and now < self._token_expire_mono:
                return self._token

            if not self.app_id or not self.app_secret:
                raise RuntimeError("飞书自建应用未配置 app_id 或 app_secret")

            async with httpx.AsyncClient(timeout=httpx.Timeout(12.0)) as client:
                resp = await client.post(
                    f"{FEISHU_API_BASE}/auth/v3/tenant_access_token/internal",
                    json={"app_id": self.app_id, "app_secret": self.app_secret},
                )
                resp.raise_for_status()
                data = resp.json()

            if data.get("code") != 0 or not data.get("tenant_access_token"):
                raise RuntimeError(f"获取飞书 tenant_access_token 失败: {data.get('msg')} (code={data.get('code')})")

            ttl = max(60, int(data.get("expire", 7200)) - 300)
            self._token = data["tenant_access_token"]
            self._token_expire_mono = time.monotonic() + ttl
            return self._token

    async def _authed_headers(self) -> dict[str, str]:
        tok = await self.get_tenant_access_token()
        return {"Authorization": f"Bearer {tok}", "Content-Type": "application/json; charset=utf-8"}

    # ===================== 1v1 私聊与群/话题交互卡片投递 =====================

    async def send_private_card(self, open_id: str, card: dict[str, Any]) -> str:
        """
        向指定员工发送 1v1 机器人私聊卡片（`receive_id_type=open_id`）。
        仅该员工本人私聊窗口可见，彻底杜绝群广播隐私泄漏。
        返回飞书 `message_id`（`om_xxx`）。
        """
        return await self._send_message(
            receive_id_type="open_id",
            receive_id=open_id,
            msg_type="interactive",
            content=json.dumps(card, ensure_ascii=False),
        )

    async def send_private_text(self, open_id: str, text: str) -> str:
        return await self._send_message(
            receive_id_type="open_id",
            receive_id=open_id,
            msg_type="text",
            content=json.dumps({"text": text}, ensure_ascii=False),
        )

    async def send_chat_card(self, chat_id: str, card: dict[str, Any]) -> str:
        """向绑定群聊发送交互卡片"""
        return await self._send_message(
            receive_id_type="chat_id",
            receive_id=chat_id,
            msg_type="interactive",
            content=json.dumps(card, ensure_ascii=False),
        )

    async def reply_card(self, parent_message_id: str, card: dict[str, Any], reply_in_thread: bool = False) -> str:
        """在指定消息下回复卡片（用于聚合审批卡贴在流式结果卡下方，或话题内回复）"""
        headers = await self._authed_headers()
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0)) as client:
            resp = await client.post(
                f"{FEISHU_API_BASE}/im/v1/messages/{parent_message_id}/reply",
                headers=headers,
                json={
                    "msg_type": "interactive",
                    "content": json.dumps(card, ensure_ascii=False),
                    "reply_in_thread": reply_in_thread,
                },
            )
            resp.raise_for_status()
            data = resp.json()
        if data.get("code") != 0:
            raise RuntimeError(f"飞书回复卡片失败: {data.get('msg')} (code={data.get('code')})")
        return str((data.get("data") or {}).get("message_id") or "")

    async def patch_card(self, message_id: str, card: dict[str, Any]) -> None:
        """原地刷新已发出的飞书交互卡片（用于 2s 流式对话刷新及按钮点击后状态更新）"""
        if not message_id:
            return
        headers = await self._authed_headers()
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0)) as client:
            resp = await client.patch(
                f"{FEISHU_API_BASE}/im/v1/messages/{message_id}",
                headers=headers,
                json={"content": json.dumps(card, ensure_ascii=False)},
            )
            resp.raise_for_status()
            data = resp.json()
        if data.get("code") != 0:
            logger.warning("飞书 Patch 卡片失败 (message_id=%s): %s", message_id, data)

    async def _send_message(
        self,
        *,
        receive_id_type: str,
        receive_id: str,
        msg_type: str,
        content: str,
    ) -> str:
        headers = await self._authed_headers()
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0)) as client:
            resp = await client.post(
                f"{FEISHU_API_BASE}/im/v1/messages",
                params={"receive_id_type": receive_id_type},
                headers=headers,
                json={
                    "receive_id": receive_id,
                    "msg_type": msg_type,
                    "content": content,
                },
            )
            resp.raise_for_status()
            data = resp.json()
        if data.get("code") != 0:
            raise RuntimeError(f"飞书消息发送失败: {data.get('msg')} (code={data.get('code')})")
        return str((data.get("data") or {}).get("message_id") or "")

    # ===================== 通讯录独立匹配（邮箱 / 手机号 -> open_id） =====================

    async def batch_get_open_ids(
        self,
        *,
        emails: list[str] | None = None,
        mobiles: list[str] | None = None,
    ) -> dict[str, str]:
        """
        调用 `POST /contact/v3/users/batch_get_id?user_id_type=open_id`
        返回 `{email_or_mobile_lower: open_id}` 映射字典（单批上限 50）。
        """
        clean_emails = [e.strip() for e in (emails or []) if e and "@" in e and not e.endswith("@webtmux.shadow")]
        clean_mobiles = [m.strip() for m in (mobiles or []) if m and len(m.strip()) >= 7]
        if not clean_emails and not clean_mobiles:
            return {}

        headers = await self._authed_headers()
        mapping: dict[str, str] = {}
        # 分块每批最多 50
        for i in range(0, max(len(clean_emails), len(clean_mobiles)), 50):
            body: dict[str, Any] = {"include_resigned": False}
            if clean_emails[i : i + 50]:
                body["emails"] = clean_emails[i : i + 50]
            if clean_mobiles[i : i + 50]:
                body["mobiles"] = clean_mobiles[i : i + 50]
            async with httpx.AsyncClient(timeout=httpx.Timeout(15.0)) as client:
                resp = await client.post(
                    f"{FEISHU_API_BASE}/contact/v3/users/batch_get_id",
                    params={"user_id_type": "open_id"},
                    headers=headers,
                    json=body,
                )
                resp.raise_for_status()
                data = resp.json()
            if data.get("code") != 0:
                raise RuntimeError(f"飞书通讯录查询失败: {data.get('msg')} (请确认已开通 contact:user.id:readonly 权限)")
            for item in (data.get("data") or {}).get("user_list") or []:
                oid = item.get("user_id")
                if not oid:
                    continue
                if item.get("email"):
                    mapping[item["email"].strip().lower()] = oid
                if item.get("mobile"):
                    mapping[item["mobile"].strip()] = oid
        return mapping

    async def download_message_resource(
        self,
        message_id: str,
        file_key: str,
        resource_type: str = "file",
    ) -> bytes:
        """下载飞书聊天消息内嵌的图片或文件（供落盘至个人工作目录 `.novadev/attachments/`）"""
        headers = {"Authorization": f"Bearer {await self.get_tenant_access_token()}"}
        async with httpx.AsyncClient(timeout=httpx.Timeout(60.0)) as client:
            resp = await client.get(
                f"{FEISHU_API_BASE}/im/v1/messages/{message_id}/resources/{file_key}",
                params={"type": resource_type},
                headers=headers,
            )
            resp.raise_for_status()
            return resp.content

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
        """
        获取当前用户的个人飞书文档 access_token；距过期不足 5 分钟时自动刷新。
        网络超时/取消时保留原授权不删除（避免瞬时抖动踢出用户授权）。
        """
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
            # 关键加固：超时或传输抖动绝不删除用户授权记录！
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
        """按用户本人 OAuth 权限读取飞书 `/docx`、`/wiki`、`/sheets`、`/base` 内容"""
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
                    await client.get(f"{FEISHU_API_BASE}/sheets/v3/spreadsheets/{st}/sheets/query", headers=headers)
                ).json()
                return {"type": "sheets", "spreadsheet_token": st, "sheets": (meta.get("data") or {}).get("sheets", [])}

            if m_base:
                bt = m_base.group(1)
                tbls = (
                    await client.get(f"{FEISHU_API_BASE}/bitable/v1/apps/{bt}/tables", headers=headers)
                ).json()
                return {"type": "bitable", "app_token": bt, "tables": (tbls.get("data") or {}).get("items", [])}

        raise ValueError("暂不支持该飞书链接格式（支持 /docx/、/wiki/、/sheets/、/base/）")


_CLIENT_CACHE: dict[tuple[uuid.UUID, str], FeishuAppClient] = {}


async def load_tenant_feishu_client(db: AsyncSession, tenant_id: uuid.UUID) -> FeishuAppClient | None:
    """从 `feishu_integration_configs` 加载并解密当前租户的飞书自建应用客户端（未启用返回 None）"""
    cfg = (
        await db.execute(
            select(FeishuIntegrationConfig).where(FeishuIntegrationConfig.tenant_id == tenant_id)
        )
    ).scalars().first()
    if cfg is None or not cfg.enabled or not cfg.app_id or not cfg.app_secret:
        return None

    aad_sec = build_aad(tenant_id, "feishu_integration_configs", cfg.id, "app_secret")
    app_secret = (
        decrypt_secret(cfg.app_secret, aad=aad_sec)
        if is_encrypted(cfg.app_secret)
        else (cfg.app_secret or "")
    )
    encrypt_key = ""
    if cfg.encrypt_key_enc:
        aad_enc = build_aad(tenant_id, "feishu_integration_configs", cfg.id, "encrypt_key")
        encrypt_key = (
            decrypt_secret(cfg.encrypt_key_enc, aad=aad_enc)
            if is_encrypted(cfg.encrypt_key_enc)
            else cfg.encrypt_key_enc
        )
    ver_token = ""
    if cfg.verification_token_enc:
        aad_vt = build_aad(tenant_id, "feishu_integration_configs", cfg.id, "verification_token")
        ver_token = (
            decrypt_secret(cfg.verification_token_enc, aad=aad_vt)
            if is_encrypted(cfg.verification_token_enc)
            else cfg.verification_token_enc
        )

    cache_sig = f"{cfg.app_id}:{hashlib.sha256((app_secret + encrypt_key).encode()).hexdigest()[:12]}"
    cached = _CLIENT_CACHE.get((tenant_id, cache_sig))
    if cached is not None:
        cached.bot_name = cfg.bot_name or cached.bot_name
        cached.frontend_url = (cfg.frontend_url or "").rstrip("/")
        return cached

    client = FeishuAppClient(
        tenant_id=tenant_id,
        app_id=cfg.app_id,
        app_secret=app_secret,
        encrypt_key=encrypt_key,
        verification_token=ver_token,
        bot_name=cfg.bot_name or "NovaDev 智能研发助手",
        frontend_url=cfg.frontend_url or "",
    )
    _CLIENT_CACHE[(tenant_id, cache_sig)] = client
    return client
