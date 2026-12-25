"""
L0 纯 HTTP 飞书自建应用基础客户端（归属 notification_center — 零导入 ai_platform）

职责：
- 从 L0 `config_center.models.FeishuIntegrationConfig` 读取并解密凭证；
- 维护进程内 `tenant_access_token` 缓存（带 asyncio.Lock 单飞刷新）；
- 提供 1v1 私聊发卡/文本、群发卡、回复卡片、原地 Patch 卡片、通讯录 batch_get_open_ids 与验签解密；
- 供 `notification_center` 原生 `feishu_dm` 通道与 `ai_platform/im` 机器人共同继承使用，
  实现即使关闭 `ai_platform`，飞书 1v1 通知仍 100% 独立可用。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import time
import uuid
from typing import Any

import httpx
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import build_aad, decrypt_secret, is_encrypted
from app.modules.config_center.models import FeishuIntegrationConfig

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
    return hmac.compare_digest(digest, signature)


class FeishuAppBaseClient:
    """L0 单租户飞书自建应用纯 HTTP 客户端（不含任何 AI 专属表逻辑）"""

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
                raise RuntimeError(
                    f"获取飞书 tenant_access_token 失败: {data.get('msg')} (code={data.get('code')})"
                )

            ttl = max(60, int(data.get("expire", 7200)) - 300)
            self._token = data["tenant_access_token"]
            self._token_expire_mono = time.monotonic() + ttl
            return self._token

    async def _authed_headers(self) -> dict[str, str]:
        tok = await self.get_tenant_access_token()
        return {"Authorization": f"Bearer {tok}", "Content-Type": "application/json; charset=utf-8"}

    async def send_private_card(self, open_id: str, card: dict[str, Any]) -> str:
        """向指定员工发送 1v1 机器人私聊卡片（receive_id_type=open_id）"""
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
        return await self._send_message(
            receive_id_type="chat_id",
            receive_id=chat_id,
            msg_type="interactive",
            content=json.dumps(card, ensure_ascii=False),
        )

    async def reply_card(self, parent_message_id: str, card: dict[str, Any], reply_in_thread: bool = False) -> str:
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

    async def batch_get_open_ids(
        self,
        *,
        emails: list[str] | None = None,
        mobiles: list[str] | None = None,
    ) -> dict[str, str]:
        """调用 /contact/v3/users/batch_get_id?user_id_type=open_id 批量反查 open_id"""
        clean_emails = [e.strip() for e in (emails or []) if e and "@" in e and not e.endswith("@webtmux.shadow")]
        clean_mobiles = [m.strip() for m in (mobiles or []) if m and len(m.strip()) >= 7]
        if not clean_emails and not clean_mobiles:
            return {}

        headers = await self._authed_headers()
        mapping: dict[str, str] = {}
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
                raise RuntimeError(
                    f"飞书通讯录查询失败: {data.get('msg')} (请确认已开通 contact:user.id:readonly 权限)"
                )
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
        headers = {"Authorization": f"Bearer {await self.get_tenant_access_token()}"}
        async with httpx.AsyncClient(timeout=httpx.Timeout(60.0)) as client:
            resp = await client.get(
                f"{FEISHU_API_BASE}/im/v1/messages/{message_id}/resources/{file_key}",
                params={"type": resource_type},
                headers=headers,
            )
            resp.raise_for_status()
            return resp.content


_L0_CLIENT_CACHE: dict[tuple[uuid.UUID, str], FeishuAppBaseClient] = {}


async def load_decrypted_feishu_credentials(
    db: AsyncSession,
    tenant_id: uuid.UUID,
) -> dict[str, Any] | None:
    """从 L0 config_center 读取并解密飞书自建应用配置"""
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
    return {
        "cache_sig": cache_sig,
        "app_id": cfg.app_id,
        "app_secret": app_secret,
        "encrypt_key": encrypt_key,
        "verification_token": ver_token,
        "bot_name": cfg.bot_name or "NovaDev 智能研发助手",
        "frontend_url": (cfg.frontend_url or "").rstrip("/"),
    }


async def load_l0_feishu_client(db: AsyncSession, tenant_id: uuid.UUID) -> FeishuAppBaseClient | None:
    """加载 L0 纯 HTTP 飞书自建应用客户端（未启用返回 None）"""
    creds = await load_decrypted_feishu_credentials(db, tenant_id)
    if creds is None:
        return None

    key = (tenant_id, creds["cache_sig"])
    cached = _L0_CLIENT_CACHE.get(key)
    if cached is not None:
        cached.bot_name = creds["bot_name"]
        cached.frontend_url = creds["frontend_url"]
        return cached

    client = FeishuAppBaseClient(
        tenant_id=tenant_id,
        app_id=creds["app_id"],
        app_secret=creds["app_secret"],
        encrypt_key=creds["encrypt_key"],
        verification_token=creds["verification_token"],
        bot_name=creds["bot_name"],
        frontend_url=creds["frontend_url"],
    )
    _L0_CLIENT_CACHE[key] = client
    return client


__all__ = [
    "FEISHU_API_BASE",
    "FeishuAppBaseClient",
    "decrypt_feishu_callback_encrypt",
    "verify_feishu_signature",
    "load_decrypted_feishu_credentials",
    "load_l0_feishu_client",
]
