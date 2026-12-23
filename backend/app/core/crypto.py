"""
AI 平台统一安全与凭据加密底座

能力清单：
1. AES-256-GCM + AAD（Additional Authenticated Data）静态加密与密钥轮换支持
   - 密文格式：`enc:v1:<urlsafe_base64(nonce_12B + ciphertext_with_16B_tag)>`
   - AAD 绑定 `tenant_id|table|record_id|field`（或业务域标识），防止数据库行间密文复制移植攻击
2. 一次性 API Key / 会话令牌生成与 SHA-256 哈希校验（库中永不存个人/Agent 明文令牌）
3. 敏感密钥安全脱敏展示（列表/详情/审计仅透出 `****last4` 或固定掩码）
4. 日志敏感信息自动擦除过滤器（拦截 `tpgw_`、`tpsess_`、`clm_`、`wtx_`、`sk-`、`Bearer `）
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import settings

logger = logging.getLogger(__name__)

CIPHERTEXT_PREFIX_V1 = "enc:v1:"
NONCE_BYTES = 12
_DEV_FALLBACK_WARNED = False

_REDACT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(tpgw|tpsess|clm|wtx|tpagent)_[A-Za-z0-9_\-\.]{8,}\b"), r"\1_****REDACTED****"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}\b"), "sk-****REDACTED****"),
    (re.compile(r"(Authorization[\"']?\s*[:=]\s*[\"']?Bearer\s+)[^\s\"',}]+", re.IGNORECASE), r"\1****REDACTED****"),
    (re.compile(r"(x-api-key[\"']?\s*[:=]\s*[\"']?)[^\s\"',}]+", re.IGNORECASE), r"\1****REDACTED****"),
)


class CryptoConfigurationError(RuntimeError):
    """加密密钥缺失或格式非法（生产环境 Fail-Closed）"""


class SecretDecryptionError(ValueError):
    """密文损坏、主密钥不匹配或 AAD 上下文校验失败"""


def _decode_raw_key(raw: str) -> bytes:
    cleaned = raw.strip()
    if len(cleaned) == 64:
        try:
            key = bytes.fromhex(cleaned)
            if len(key) == 32:
                return key
        except ValueError:
            pass
    try:
        padded = cleaned + "=" * (-len(cleaned) % 4)
        key = base64.urlsafe_b64decode(padded.encode("ascii"))
        if len(key) == 32:
            return key
    except Exception:
        pass
    raw_bytes = cleaned.encode("utf-8")
    if len(raw_bytes) == 32:
        return raw_bytes
    raise CryptoConfigurationError(
        "AI_MASTER_ENCRYPTION_KEY 必须为 32 字节密钥（推荐使用 `openssl rand -hex 32` 生成 64 位十六进制串）"
    )


def _resolve_key_ring() -> list[bytes]:
    """解析主密钥环：首个为当前加密主密钥，后续为历史轮换解密密钥。"""
    global _DEV_FALLBACK_WARNED
    keys: list[bytes] = []

    if settings.ai_master_encryption_key.strip():
        keys.append(_decode_raw_key(settings.ai_master_encryption_key))
    else:
        if settings.environment == "production" and not settings.debug:
            raise CryptoConfigurationError(
                "生产环境未配置 AI_MASTER_ENCRYPTION_KEY，拒绝读写加密凭据（Fail-Closed）"
            )
        if not _DEV_FALLBACK_WARNED:
            logger.warning(
                "⚠️ 未配置 AI_MASTER_ENCRYPTION_KEY，当前处于 %s 环境，使用基于 SECRET_KEY 派生的开发密钥；生产环境请务必显式配置！",
                settings.environment,
            )
            _DEV_FALLBACK_WARNED = True
        derived = hashlib.sha256(f"ai-testops-dev-master:{settings.secret_key}".encode("utf-8")).digest()
        keys.append(derived)

    if settings.ai_master_encryption_keys_fallback.strip():
        for item in settings.ai_master_encryption_keys_fallback.split(","):
            if item.strip():
                keys.append(_decode_raw_key(item))

    return keys


def build_aad(*parts: Any) -> str:
    """构造规范化 AAD 上下文串（如 build_aad(tenant_id, 'ai_gateway_providers', provider_id, 'api_key')）"""
    return "|".join(str(p or "") for p in parts)


def is_encrypted(value: str | None) -> bool:
    return bool(value and value.startswith(CIPHERTEXT_PREFIX_V1))


def encrypt_secret(plaintext: str, aad: str = "") -> str:
    """使用当前主密钥对敏感明文执行 AES-256-GCM + AAD 加密。"""
    if plaintext is None or plaintext == "":
        return ""
    if is_encrypted(plaintext):
        return plaintext
    primary_key = _resolve_key_ring()[0]
    nonce = os.urandom(NONCE_BYTES)
    aad_bytes = aad.encode("utf-8") if aad else None
    ct = AESGCM(primary_key).encrypt(nonce, plaintext.encode("utf-8"), aad_bytes)
    encoded = base64.urlsafe_b64encode(nonce + ct).decode("ascii")
    return f"{CIPHERTEXT_PREFIX_V1}{encoded}"


def decrypt_secret(ciphertext: str | None, aad: str = "", allow_legacy_plaintext: bool = False) -> str:
    """使用主密钥环解密密文并校验 AAD。"""
    if not ciphertext:
        return ""
    if not is_encrypted(ciphertext):
        if allow_legacy_plaintext:
            return ciphertext
        raise SecretDecryptionError("目标字段不是受支持的 enc:v1: 加密格式")

    b64_part = ciphertext[len(CIPHERTEXT_PREFIX_V1):]
    try:
        raw = base64.urlsafe_b64decode(b64_part.encode("ascii"))
    except Exception as exc:
        raise SecretDecryptionError("密文 Base64 解码失败") from exc

    if len(raw) <= NONCE_BYTES + 16:
        raise SecretDecryptionError("密文长度非法")

    nonce, body = raw[:NONCE_BYTES], raw[NONCE_BYTES:]
    aad_bytes = aad.encode("utf-8") if aad else None

    for key in _resolve_key_ring():
        try:
            pt = AESGCM(key).decrypt(nonce, body, aad_bytes)
            return pt.decode("utf-8")
        except InvalidTag:
            continue

    raise SecretDecryptionError("凭据解密失败：密钥不匹配或 AAD 上下文不一致")


def mask_secret(secret: str | None, keep_last: int = 4) -> str:
    """脱敏凭据显示：仅保留末尾 4 位（长度不足 8 位时一律返回 ****）。"""
    if not secret:
        return ""
    s = secret.strip()
    if s.startswith("****"):
        return s
    if len(s) <= max(8, keep_last * 2):
        return "****"
    return f"****{s[-keep_last:]}"


def is_masked_placeholder(value: str | None) -> bool:
    """判断前端提交值是否为掩码占位符（防误用 **** 覆盖真实密钥）。"""
    if not value:
        return False
    stripped = value.strip()
    return stripped.startswith("****") or "REDACTED" in stripped


def hash_token(raw_token: str) -> str:
    """计算令牌 SHA-256 十六进制摘要（恒定单向落库）。"""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_opaque_token(prefix: str = "tpgw") -> tuple[str, str, str]:
    """
    生成高熵不透明令牌。

    Returns:
        (raw_token, token_prefix, token_sha256_hash)
        其中 raw_token 仅在创建成功时一次性返回给调用者。
    """
    short_id = secrets.token_hex(3)
    secret_body = secrets.token_urlsafe(28)
    raw_token = f"{prefix}_{short_id}_{secret_body}"
    token_prefix = f"{prefix}_{short_id}"
    return raw_token, token_prefix, hash_token(raw_token)


def sign_short_lived_session_token(
    *,
    user_id: str,
    tenant_id: str,
    source: str,
    ttl_seconds: int = 86400,
    session_id: str | None = None,
    run_id: str | None = None,
    scopes: list[str] | None = None,
) -> str:
    """
    签发短期无状态会话令牌（格式：`tpsess_<b64_payload>.<b64_hmac>`），
    供内置助手、旧业务适配层及 Host Agent 动态注入环境变量调用统一网关，无需落盘长期个人 Key。
    """
    now = int(time.time())
    payload = {
        "uid": str(user_id),
        "tid": str(tenant_id),
        "src": source,
        "sid": session_id or "",
        "rid": run_id or "",
        "scp": scopes or ["gateway"],
        "iat": now,
        "exp": now + ttl_seconds,
        "jti": secrets.token_hex(8),
    }
    payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    b64_payload = base64.urlsafe_b64encode(payload_bytes).rstrip(b"=").decode("ascii")
    signing_key = hashlib.sha256(f"tpsess-v1:{_resolve_key_ring()[0].hex()}".encode("utf-8")).digest()
    sig = hmac.new(signing_key, b64_payload.encode("ascii"), hashlib.sha256).digest()
    b64_sig = base64.urlsafe_b64encode(sig).rstrip(b"=").decode("ascii")
    return f"tpsess_{b64_payload}.{b64_sig}"


def verify_short_lived_session_token(raw_token: str) -> dict[str, Any] | None:
    """校验并解析 `tpsess_` 短期会话令牌，过期或签名不合法返回 None。"""
    if not raw_token or not raw_token.startswith("tpsess_"):
        return None
    body = raw_token[len("tpsess_"):]
    if "." not in body:
        return None
    b64_payload, b64_sig = body.split(".", 1)

    for key in _resolve_key_ring():
        signing_key = hashlib.sha256(f"tpsess-v1:{key.hex()}".encode("utf-8")).digest()
        expected_sig = hmac.new(signing_key, b64_payload.encode("ascii"), hashlib.sha256).digest()
        expected_b64 = base64.urlsafe_b64encode(expected_sig).rstrip(b"=").decode("ascii")
        if hmac.compare_digest(expected_b64, b64_sig):
            padded = b64_payload + "=" * (-len(b64_payload) % 4)
            try:
                payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
            except Exception:
                return None
            if int(payload.get("exp", 0)) < int(time.time()):
                return None
            return payload
    return None


def redact_sensitive_text(text: str) -> str:
    """擦除字符串中的 API Key、网关令牌与 Bearer 凭据。"""
    if not text:
        return text
    out = text
    for pattern, repl in _REDACT_PATTERNS:
        out = pattern.sub(repl, out)
    return out


class SecretRedactingFilter(logging.Filter):
    """全局日志脱敏过滤器"""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
            redacted = redact_sensitive_text(msg)
            if redacted != msg:
                record.msg = redacted
                record.args = ()
        except Exception:
            pass
        return True


def install_log_redaction() -> None:
    """将敏感凭据脱敏过滤器挂载到根 Logger 及其所有 Handler。"""
    root = logging.getLogger()
    if not any(isinstance(f, SecretRedactingFilter) for f in root.filters):
        filt = SecretRedactingFilter()
        root.addFilter(filt)
        for handler in root.handlers:
            handler.addFilter(filt)
