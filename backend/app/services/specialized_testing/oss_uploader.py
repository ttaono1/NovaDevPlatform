"""OSS 上传工具 — 断网 fun-asr 真实链路（本地文件 → 传 OSS → 拿签名 URL）。

移植自 api-test/utils/oss_uploader.py，逻辑原样保留，仅把凭证来源从内部自己查
（原来的 get_credentials(env, region)）改成由调用方直接传入已经解析好的
base_url/app_key/secret_key（现在这三个值来自「接口测试」的环境变量，解析逻辑
在 app/api/v1/specialized_testing.py 的 _resolve_env_vars/_pick_credentials）。

流程：
  1. fetch_sts()             调 POST /api/v1/account/storage/sts 取阿里云 STS 临时凭证
  2. upload_audio_get_url()  用 STS 凭证上传到 OSS，返回 presigned GET URL
"""
from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Dict, Optional, Union

import httpx

from .signing import build_headers

STS_PATH = "/api/v1/account/storage/sts"


def _mask(v: str, keep: int = 6) -> str:
    return f"{v[:keep]}…({len(v)}字符)" if isinstance(v, str) and len(v) > keep else v


def fetch_sts(base_url: str, app_key: str, secret_key: str, token: str, *,
              app: str = "note", scene: str = "asr_stress",
              device_id: str = "asr_stress_device") -> Dict:
    """取 OSS STS 临时凭证。返回 data dict:
    {accessKeyId, accessKeySecret, securityToken, expiration, bucket, region, endpoint, keyPrefix}"""
    body = {"app": app, "scene": scene, "deviceId": device_id}
    headers = build_headers(app_key, secret_key, body, token)
    url = base_url.rstrip("/") + STS_PATH
    resp = httpx.post(url, json=body, headers=headers, timeout=20)
    if resp.status_code != 200:
        raise RuntimeError(f"STS 取证失败 HTTP {resp.status_code}: {resp.text[:300]}")
    payload = resp.json()
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict) or not data.get("accessKeyId"):
        raise RuntimeError(f"STS 响应无有效凭证: {str(payload)[:300]}")
    return data


def _sts_remaining_seconds(sts: Dict) -> Optional[int]:
    """STS 剩余有效秒数。expiration 是 UTC，须用 calendar.timegm 按 UTC 解释。"""
    import calendar
    exp = sts.get("expiration")
    if not exp or not isinstance(exp, str):
        return None
    try:
        t = time.strptime(exp[:19], "%Y-%m-%dT%H:%M:%S")
        return int(calendar.timegm(t) - time.time())
    except Exception:
        return None


def upload_audio_get_url(sts: Dict, file_bytes: bytes, filename: str, *,
                          expires: int = 3600) -> str:
    """用 STS 凭证上传 file_bytes 到 OSS，返回 presigned GET URL。"""
    import oss2

    auth = oss2.StsAuth(sts["accessKeyId"], sts["accessKeySecret"], sts["securityToken"])
    bucket = oss2.Bucket(auth, sts["endpoint"], sts["bucket"])
    key = f"{sts.get('keyPrefix', '')}{uuid.uuid4().hex[:8]}_{filename}"
    bucket.put_object(key, file_bytes)

    remain = _sts_remaining_seconds(sts)
    eff_expires = expires
    if remain is not None:
        eff_expires = max(60, min(expires, remain - 60))
    return bucket.sign_url("GET", key, eff_expires, slash_safe=True)


def upload_local_audio(base_url: str, app_key: str, secret_key: str, token: str,
                        file: Union[str, Path, bytes], filename: str = "", *,
                        expires: int = 3600, log=print) -> str:
    """一行完成：STS 取证 → 上传 → 返回 presigned URL。"""
    if isinstance(file, (str, Path)):
        p = Path(file)
        file_bytes = p.read_bytes()
        filename = filename or p.name
    else:
        file_bytes = file
        filename = filename or "audio.ogg"

    sts = fetch_sts(base_url, app_key, secret_key, token)
    if log:
        log(f"[oss] STS 取证成功 bucket={sts.get('bucket')} region={sts.get('region')} "
            f"keyPrefix={sts.get('keyPrefix')} ak={_mask(sts.get('accessKeyId', ''))}")
    url = upload_audio_get_url(sts, file_bytes, filename, expires=expires)
    if log:
        log(f"[oss] 已上传 {filename}（{len(file_bytes)}B），签名URL: {url[:80]}…")
    return url
