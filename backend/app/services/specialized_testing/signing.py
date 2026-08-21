"""HTTP 签名 / 接口 spec 加载。

移植自 api-test/utils/http_core.py，签名算法原样保留。凭证解析（app_key/secret_key/
base_url/token）已改为从「接口测试」模块的环境变量里读（见 app/api/v1/specialized_testing.py
的 _resolve_env_vars/_pick_credentials），不再有本模块自己的硬编码测试/生产密钥和
regions.yaml 区域表——这里只保留纯签名算法和 spec 加载，不碰凭证来源。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import random
import shlex
import string
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

_HERE = Path(__file__).resolve().parent
_SPECS_DIR = _HERE / "specs"


@dataclass
class ApiTarget:
    name: str
    method: str
    path: str
    domain_type: str = "app"
    e2ee: bool = False


def _nonce(n: int = 32) -> str:
    return "".join(random.choices(string.ascii_letters + string.digits, k=n))


def compute_sign(app_key: str, secret_key: str, nonce: str,
                  timestamp_ms: int, body: Optional[Dict]) -> str:
    params: Dict[str, str] = {
        "appKey": app_key,
        "nonce": nonce,
        "timestamp": str(timestamp_ms),
    }
    if body:
        for k, v in body.items():
            if v is None or isinstance(v, (dict, list)):
                continue
            sv = str(v).lower() if isinstance(v, bool) else str(v)
            if sv != "":
                params[k] = sv
    sorted_str = "&".join(f"{k}={v}" for k, v in sorted(params.items()))
    sign_str = f"{sorted_str}&secretKey={secret_key}"
    return hmac.new(secret_key.encode("utf-8"), sign_str.encode("utf-8"),
                     hashlib.sha256).hexdigest()


def build_headers(app_key: str, secret_key: str, body: Optional[Dict],
                   token: Optional[str]) -> Dict[str, str]:
    ts = int(time.time() * 1000)
    nc = _nonce()
    sign = compute_sign(app_key, secret_key, nc, ts, body)
    headers = {
        "Content-Type": "application/json",
        "X-App-Key": app_key,
        "X-Timestamp": str(ts),
        "X-Nonce": nc,
        "X-Sign": sign,
    }
    if token:
        headers["Authorization"] = token if token.startswith("Bearer ") else f"Bearer {token}"
    return headers


def build_curl_command(method: str, url: str, headers: Dict[str, str],
                        body: Any = None, *, redact_authorization: bool = True) -> str:
    """构造可直接复制粘贴执行的 curl 命令，供报错日志里定位复现用。

    multipart 请求（body 含二进制音频）不适合塞进 --data-raw，调用方传 None，
    curl 命令里只带 headers，日志里另外单独标注多大的音频字节数。
    """
    parts = ["curl", "-i", "-X", method.upper(), shlex.quote(url)]
    for k, v in headers.items():
        if redact_authorization and k.lower() == "authorization":
            bearer = str(v).replace("Bearer ", "")
            v = f"Bearer {bearer[:12]}...(已脱敏)"
        parts += ["-H", shlex.quote(f"{k}: {v}")]
    if body is not None:
        body_str = (json.dumps(body, ensure_ascii=False)
                    if isinstance(body, (dict, list)) else str(body))
        parts += ["--data-raw", shlex.quote(body_str)]
    return " ".join(parts)


def load_spec(api_name: str) -> ApiTarget:
    """在本模块自带 specs/ 目录下按名称匹配接口定义（精确名优先，其次模糊包含）。"""
    exact = [p for p in _SPECS_DIR.glob("*.json") if p.stem == api_name]
    candidates = exact or [p for p in _SPECS_DIR.glob("*.json")
                            if api_name.lower() in p.stem.lower()]
    if len(candidates) == 1:
        with open(candidates[0], encoding="utf-8") as f:
            spec = json.load(f)
        return ApiTarget(
            name=spec.get("name", candidates[0].stem),
            method=spec["method"].upper(),
            path=spec["path"],
            domain_type=spec.get("domain_type", "app"),
            e2ee=bool(spec.get("e2ee", False)),
        )
    if len(candidates) > 1:
        names = ", ".join(p.stem for p in candidates[:6])
        raise ValueError(f"'{api_name}' 匹配到多个接口: {names}，请使用更精确的名称")
    all_names = [p.stem for p in sorted(_SPECS_DIR.glob("*.json"))]
    raise ValueError(f"找不到接口 '{api_name}'，可用接口: {', '.join(all_names)}")
