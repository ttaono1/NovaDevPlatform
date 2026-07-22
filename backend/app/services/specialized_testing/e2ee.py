"""AI 服务 E2EE 客户端加解密（HPKE 封装 + AES-256-GCM 正文）。

原样移植自 api-test/utils/e2ee.py，逻辑与常量不可改，需与服务端字节级兼容：

- HPKE：DHKEM_P256_HKDF_SHA256 + HKDF_SHA256 + AES128_GCM，仅用于封装 key1(32B)+base_iv(12B)
- 正文：AES-256-GCM，key=key1，nonce = base_iv XOR (seq 4字节大端 + 8个0字节)
- aad = sha256(path + "|" + request_id)（32字节原始摘要）
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
from pathlib import Path
from typing import Any, Dict

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_HERE = Path(__file__).resolve().parent
_DEFAULT_CERT = _HERE / "certs" / "ai-server.dev.crt"

HPKE_INFO = b"agent-os/key1-wrap/v1"


def _b64e(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def _b64d(s: str) -> bytes:
    return base64.b64decode(s)


def _derive_nonce(base_iv: bytes, seq: int) -> bytes:
    assert len(base_iv) == 12
    seq_be = seq.to_bytes(4, "big") + b"\x00" * 8
    return bytes(a ^ b for a, b in zip(base_iv, seq_be))


def _load_suite():
    from pyhpke import AEADId, CipherSuite, KDFId, KEMId

    return CipherSuite.new(
        KEMId.DHKEM_P256_HKDF_SHA256,
        KDFId.HKDF_SHA256,
        AEADId.AES128_GCM,
    )


def _cert_pem_to_kem_pub(cert_pem: bytes):
    from cryptography.hazmat.primitives import serialization
    from cryptography.x509 import load_pem_x509_certificate
    from pyhpke import KEMKey

    cert = load_pem_x509_certificate(cert_pem)
    pub = cert.public_key()
    pub_pem = pub.public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return KEMKey.from_pem(pub_pem)


def resolve_cert_pem(cert_path: str = "") -> bytes:
    """显式路径 > 模块自带 certs/ai-server.dev.crt > 报错提示。

    不区分 env：同一份证书 test / prod 通用。
    """
    if cert_path:
        path = Path(cert_path)
        if not path.is_file():
            raise FileNotFoundError(f"E2EE 证书文件不存在: {path}")
        return path.read_bytes()
    if _DEFAULT_CERT.is_file():
        return _DEFAULT_CERT.read_bytes()
    raise FileNotFoundError(f"E2EE 需要证书，且默认证书缺失: {_DEFAULT_CERT}")


def seal_request(cert_pem: bytes, plaintext: bytes, *, path: str,
                  request_id: str) -> Dict[str, Any]:
    """构造 JSON 请求 envelope。返回 {"envelope", "key1", "base_iv", "aad"}。"""
    suite = _load_suite()
    pk_r = _cert_pem_to_kem_pub(cert_pem)

    key1 = secrets.token_bytes(32)
    base_iv = secrets.token_bytes(12)
    aad = hashlib.sha256(path.encode("utf-8") + b"|" + request_id.encode("utf-8")).digest()

    enc, sender_ctx = suite.create_sender_context(pk_r, HPKE_INFO)
    wrapped_key = sender_ctx.seal(key1 + base_iv, aad=aad)

    iv = _derive_nonce(base_iv, 0)
    out = AESGCM(key1).encrypt(iv, plaintext, aad)
    ct, tag = out[:-16], out[-16:]

    return {
        "envelope": {
            "enc": _b64e(enc),
            "wrapped_key": _b64e(wrapped_key),
            "iv": _b64e(iv),
            "ct": _b64e(ct),
            "tag": _b64e(tag),
            "aad": _b64e(aad),
            "seq": 0,
        },
        "key1": key1,
        "base_iv": base_iv,
        "aad": aad,
    }


def seal_multipart_request(cert_pem: bytes, audio_bytes: bytes, meta_obj: dict, *,
                            path: str, request_id: str) -> Dict[str, Any]:
    """元数据 JSON 信封（seq=0）+ 音频密文（seq=1）。"""
    suite = _load_suite()
    pk_r = _cert_pem_to_kem_pub(cert_pem)

    key1 = secrets.token_bytes(32)
    base_iv = secrets.token_bytes(12)
    aad = hashlib.sha256(path.encode("utf-8") + b"|" + request_id.encode("utf-8")).digest()

    enc, sender_ctx = suite.create_sender_context(pk_r, HPKE_INFO)
    wrapped_key = sender_ctx.seal(key1 + base_iv, aad=aad)

    meta_iv = _derive_nonce(base_iv, 0)
    meta_plain = json.dumps(meta_obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    meta_out = AESGCM(key1).encrypt(meta_iv, meta_plain, aad)
    meta_ct, meta_tag = meta_out[:-16], meta_out[-16:]

    audio_iv = _derive_nonce(base_iv, 1)
    audio_out = AESGCM(key1).encrypt(audio_iv, audio_bytes, aad)
    audio_ct, audio_tag = audio_out[:-16], audio_out[-16:]

    envelope = {
        "enc": _b64e(enc),
        "wrapped_key": _b64e(wrapped_key),
        "aad": _b64e(aad),
        "meta": {
            "iv": _b64e(meta_iv),
            "ct": _b64e(meta_ct),
            "tag": _b64e(meta_tag),
            "seq": 0,
        },
        "audio": {
            "iv": _b64e(audio_iv),
            "tag": _b64e(audio_tag),
            "seq": 1,
        },
    }
    return {
        "envelope": envelope,
        "audio_ct": audio_ct,
        "key1": key1,
        "base_iv": base_iv,
        "aad": aad,
    }


def decrypt_payload(data_json: Dict[str, Any], *, key1: bytes, base_iv: bytes,
                     aad: bytes) -> Any:
    """下行信封解密：iv/ct/tag/seq → 明文 JSON（响应体 / 单条 SSE 帧通用）。"""
    iv = _b64d(data_json["iv"])
    ct = _b64d(data_json["ct"])
    tag = _b64d(data_json["tag"])
    seq = int(data_json.get("seq", 0))

    expected_iv = _derive_nonce(base_iv, seq)
    if iv != expected_iv:
        raise RuntimeError(
            f"iv mismatch at seq={seq}: got {iv.hex()} expect {expected_iv.hex()}"
        )

    plaintext = AESGCM(key1).decrypt(iv, ct + tag, aad)
    return json.loads(plaintext)
