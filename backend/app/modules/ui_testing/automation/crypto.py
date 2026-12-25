"""
下发给 ui-worker 的任务 payload 加密（审计缺口补充）

之前 AI 模型的 api_key 在放进 Redis Stream 时是明文 JSON，任何能访问这个 Redis 实例的人
都能看到。这里用 AES-256-GCM 单独加密这一条传输链路（不是 app/core/security.py 那套
Fernet——Fernet 是 Python cryptography 库的格式，Node 侧没有对等的原生实现，跨语言复用
要额外装 npm 包；AES-256-GCM 两边都有内置/标准库支持：Python 用 cryptography 库的
AESGCM，Node 用内置 crypto 模块，不需要给 Worker 新增依赖）。

密钥是专用的（settings.ui_task_payload_encryption_key），不复用范围更大的
secret_key/证书加密密钥，减小泄露后的影响面——跟 ui_agent_shared_secret 是同样的
"专用密钥、不复用"设计考虑。
"""

import base64
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import settings

NONCE_SIZE_BYTES = 12


def _get_key_bytes() -> bytes | None:
    """
    settings.ui_task_payload_encryption_key 留空则不加密（返回 None），调用方要按
    "明文兜底" 处理——本地联调没配这个密钥时不能整个报错崩掉。
    """
    raw = settings.ui_task_payload_encryption_key
    if not raw:
        return None
    # 十六进制字符串（openssl rand -hex 32 生成的格式）解码成 32 字节；
    # 长度不对说明配置写错了，直接报错比静默用一个错误长度的密钥更安全
    key = bytes.fromhex(raw)
    if len(key) != 32:
        raise ValueError(
            f"UI_TASK_PAYLOAD_ENCRYPTION_KEY 长度不对（应为 32 字节/64 位十六进制字符，"
            f"实际 {len(key)} 字节）——用 `openssl rand -hex 32` 重新生成一个"
        )
    return key


def encrypt_for_worker(plaintext: str) -> str:
    """
    加密后的格式：base64(nonce + ciphertext_with_tag)，Worker 侧按同样的切分方式解密
    （见 ui-worker/src/crypto.ts::decryptFromBackend）。

    没配密钥时原样返回明文——不因为漏配这个可选项就让整个 UI 自动化功能跑不起来，
    但会在日志里留痕，方便发现"生产环境居然没配加密密钥"这种情况。
    """
    key = _get_key_bytes()
    if key is None:
        return plaintext
    aesgcm = AESGCM(key)
    nonce = os.urandom(NONCE_SIZE_BYTES)
    ciphertext = aesgcm.encrypt(nonce, plaintext.encode(), None)
    return base64.b64encode(nonce + ciphertext).decode()
