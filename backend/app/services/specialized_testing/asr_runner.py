"""离线 ASR 接口压测执行器，对接 agent-os 合并后的统一入口 POST /api/v1/ai/asr/transcribe。

按 audioId 维护一段连续录音的独立时间轴，按 chunkId 逐片提交
（chunkBoundary: CONTINUE 继续 / FINAL 结束该 audioId）。压测每次请求
都是独立的一段"录音"（新 audioId + 新 chunkId），is_final 控制
chunkBoundary 是 FINAL 还是 CONTINUE。

响应不再直接返回转写文本（无 fullText/utterances），只回处理游标
（status: PROCESSING|FINISHED、processedEndMs、resultRevision、provider.name）。
成功判定看业务字段（success + status），而非仅 HTTP<400。
核心指标是端到端延迟 latency_ms。

（原来这里覆盖两个独立接口——统一 ASR /transcribe-await 联网直传 + 百炼
FunASR /transcribe-await/fun-asr 断网OSS补偿——agent-os 新版 openapi.json
已把两者合并为这一个 Provider 中立入口，mode="file"/"url" 分别对应
multipart 直传和 JSON audioUrl 提交。）
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import aiohttp

from .e2ee import decrypt_payload, seal_multipart_request, seal_request
from .signing import ApiTarget, build_curl_command, build_headers

logger = logging.getLogger(__name__)

_USER_ID_SANITIZE_RE = re.compile(r"[^A-Za-z0-9._:@-]")


def _sanitize_user_id(raw: str) -> str:
    """服务端 X-User-Id 要求匹配 ^[A-Za-z0-9._:@-]+$，1-128 字符。"""
    cleaned = _USER_ID_SANITIZE_RE.sub("-", raw) or "stress-test"
    return cleaned[:128]


def _asr_business_ok(payload: Any, chunk_boundary: str) -> bool:
    if not isinstance(payload, dict) or payload.get("success") is not True:
        return False
    status = str(payload.get("status", "")).upper()
    if chunk_boundary == "FINAL":
        return status == "FINISHED"
    return status in ("PROCESSING", "FINISHED")


def classify_rate_limit(status: int, text: str, decrypted: Any = None):
    """429 判定看 HTTP 状态码；原因看响应体的 code 字段（新版 agent-os 错误体统一为
    {success, code, msg, retryable, details} 结构）。E2EE 下 text 是密文，reason 必须
    从调用方已解密的 payload 里取；decrypted 拿不到时退化为尝试把 text 当明文 JSON 解析，
    都失败则为 unknown（不再猜 queue_full/wait_timeout 这类关键词，新协议不保证包含它们）。"""
    if status != 429:
        return False, ""
    if isinstance(decrypted, dict) and decrypted.get("code"):
        return True, str(decrypted["code"])
    try:
        body = json.loads(text)
        if isinstance(body, dict) and body.get("code"):
            return True, str(body["code"])
    except (json.JSONDecodeError, ValueError, TypeError):
        pass
    return True, "unknown"


@dataclass
class AsrResult:
    worker_id: int
    latency_ms: float
    status: int = 0
    success: bool = False
    provider_name: str = ""
    resp_status: str = ""
    processed_ms: int = 0
    rate_limited: bool = False
    limit_reason: str = ""
    error: str = ""
    full_response: Optional[Dict[str, Any]] = None
    # GAP_Q 轮询相关：retry_after_s 仅在 status==202 时由 _attempt 填；submit_ms/poll_count
    # 由 _run_one 收尾时统一填，CHUNK_Q 场景 submit_ms 恒等于 latency_ms、poll_count 恒为 0。
    retry_after_s: Optional[float] = None
    submit_ms: float = 0.0
    poll_count: int = 0


class AsrStressRunner:
    def __init__(self, target: ApiTarget, base_url: str,
                 app_key: str, secret_key: str, token: Optional[str],
                 mode: str,
                 audio_url: Optional[str], audio_bytes: Optional[bytes],
                 audio_format: str,
                 chunk_start_ms: int, chunk_end_ms: int,
                 is_final: bool,
                 concurrency: int, count: int, duration: Optional[int],
                 timeout: float,
                 workload_kind: str = "CHUNK_Q",
                 gap_poll_interval: float = 5.0,
                 gap_poll_timeout_s: float = 300.0,
                 asr_language: Optional[str] = None,
                 asr_provider: Optional[str] = None,
                 asr_model: Optional[str] = None,
                 progress_state: Optional[Dict] = None,
                 stop_event: Optional[threading.Event] = None,
                 e2ee: bool = False, cert_pem: Optional[bytes] = None):
        self.target = target
        self.base_url = base_url
        self.app_key = app_key
        self.secret_key = secret_key
        self.token = token
        self.mode = mode
        self.audio_url = audio_url
        self.audio_bytes = audio_bytes
        self.audio_format = audio_format
        self.chunk_start_ms = chunk_start_ms
        self.chunk_end_ms = chunk_end_ms
        self.is_final = is_final
        # 2026-08-28 agent-os 把 uploadMode(NORMAL/RECONNECT_CATCHUP) 换成了必填的
        # workloadKind(CHUNK_Q/GAP_Q)；GAP_Q 必须用 FINAL，在 _build_meta 里强制。
        self.workload_kind = workload_kind
        # GAP_Q 没有独立查询端点，轮询=用同一个 gapId/audioId 重新 POST 这同一个接口。
        # gap_poll_interval：没有 Retry-After 头时的兜底轮询间隔；gap_poll_timeout_s：
        # 从首次提交算起的整体轮询预算，超过判定超时失败。
        self.gap_poll_interval = gap_poll_interval
        self.gap_poll_timeout_s = gap_poll_timeout_s
        # 选模覆盖 header（缺省 None = 不发，服务端按 auto 处理）；2026-08-27 agent-os 新增
        self.asr_language = asr_language or None
        self.asr_provider = asr_provider or None
        self.asr_model = asr_model or None
        self.user_id = _sanitize_user_id(f"stress-{app_key}")
        self.concurrency = concurrency
        self.count = count
        self.duration = duration
        self.timeout = timeout
        self.progress_state = progress_state
        self.stop_event = stop_event
        self.e2ee = e2ee
        self.cert_pem = cert_pem
        # 单请求（并发=1 且请求数=1）时采集完整响应，供人工核对接口正确性
        self.capture_full = (concurrency == 1 and count == 1)
        self.results: List[AsrResult] = []
        self._lock = asyncio.Lock()
        self._seq = 0
        self._done_count = 0
        self._start_time = 0.0
        self._stop_time: Optional[float] = None

    def _build_meta(self, seq: int) -> Dict:
        rid = uuid.uuid4().hex[:8]
        # GAP_Q（整段音频异步提交为一个 gapId Job）按文档要求必须用 FINAL，不看 is_final 开关。
        chunk_boundary = "FINAL" if (self.is_final or self.workload_kind == "GAP_Q") else "CONTINUE"
        audio_id = f"asr-audio-{seq}-{rid}"
        meta = {
            "audioId": audio_id,
            "chunkId": f"asr-chunk-{seq}-{rid}",
            "workloadKind": self.workload_kind,
            "chunkBoundary": chunk_boundary,
            "audioFormat": self.audio_format,
            "chunkStartMs": self.chunk_start_ms,
            "chunkEndMs": self.chunk_end_ms,
        }
        if self.mode == "url":
            # 实测确认：audioUrl(JSON) 提交必须带 recordingSegmentId 且等于 audioId——文档描述过
            # 这条关系，但 openapi.json 的 required 数组没列它，是运行时才暴露的业务级必填。
            # recordingId 是同一批"录音生命周期"字段，一并带上，避免下一轮又撞见另一个隐性必填。
            meta["recordingSegmentId"] = audio_id
            meta["recordingId"] = f"asr-rec-{seq}-{rid}"
            # 实测确认：audioUrl(JSON) 提交同样必须带 segmentStartMs/segmentEndMs（当前 segment
            # 内的起止点），否则 400 BAD_REQUEST "segmentStartMs and segmentEndMs are required
            # for audioUrl"。压测每个请求只发一个分片，segment 范围就等于这个分片的
            # chunkStartMs/chunkEndMs。recordingStartMs/recordingEndMs 文档写的是"可选"，不带。
            meta["segmentStartMs"] = self.chunk_start_ms
            meta["segmentEndMs"] = self.chunk_end_ms
            if self.workload_kind == "GAP_Q":
                # gapId 是 GAP_Q 这个 Job 的幂等身份，跟 chunkId（分片幂等）是两个不同的键；
                # 服务端校验过：GAP_Q 缺 gapId 会 400 INVALID_WORKLOAD_KIND。
                meta["gapId"] = f"asr-gap-{seq}-{rid}"
        return meta

    def _multipart_sign_body(self, meta: Dict, envelope: Optional[Dict]) -> Optional[Dict]:
        if envelope is not None:
            return {"envelope": json.dumps(envelope, ensure_ascii=False, separators=(",", ":"))}
        return meta

    def _req_desc(self, desc_body: Any, headers: Dict, extra: str = "") -> str:
        safe_headers = {}
        for k, v in headers.items():
            if k.lower() == "authorization":
                bearer = str(v).replace("Bearer ", "")
                safe_headers[k] = f"Bearer {bearer[:12]}…(已脱敏)"
            else:
                safe_headers[k] = v
        url = self.base_url.rstrip("/") + self.target.path
        body_str = (json.dumps(desc_body, ensure_ascii=False)
                    if isinstance(desc_body, (dict, list)) else str(desc_body))
        tag = "[E2EE] " if self.e2ee else ""
        mode_tag = f"[mode={self.mode}] "
        audio_tag = (f" audio={len(self.audio_bytes)}B" if self.mode == "file"
                     and self.audio_bytes else "")
        # multipart（file 模式）带二进制音频，curl --data-raw 塞不下，只给 headers-only 复现命令
        curl_body = None if self.mode == "file" else desc_body
        curl = build_curl_command(self.target.method, url, headers, curl_body)
        return (f"{tag}{mode_tag}{self.target.method} {url}{audio_tag}\n"
                f"      body: {body_str}\n"
                f"      headers: {json.dumps(safe_headers, ensure_ascii=False)}\n"
                f"      curl: {curl}"
                + (f"\n      {extra}" if extra else ""))

    def _log_failure(self, summary: str, desc_body: Any, headers: Dict) -> str:
        """立即把失败请求的 curl 复现命令 + 报错打到后端日志，不等整轮压测跑完落库。"""
        desc = self._req_desc(desc_body, headers)
        logger.error("ASR 压测请求失败: %s\n      请求: %s", summary, desc)
        return f"{summary}\n      请求: {desc}"

    def _full_response(self, status: int, headers: Dict[str, str],
                       raw: str, payload: Any, request_desc: str = "",
                       plaintext_body: Any = None) -> Optional[Dict[str, Any]]:
        """单请求（并发=1 请求数=1）时把完整响应打包：状态码/响应头 + 原始文本 + 解密后 payload，
        供人工核对接口正确性。非单请求返回 None（避免大批量压测内存膨胀）。"""
        if not self.capture_full:
            return None
        data = {
            "status": status,
            "headers": headers,
            "raw": raw,
            "payload": payload,
        }
        if request_desc:
            data["request"] = request_desc
        if plaintext_body is not None:
            data["request_plaintext"] = plaintext_body
        return data

    def _try_decrypt_body(self, sealed: Optional[Dict[str, Any]],
                          raw_text: str) -> Tuple[Any, str]:
        """尝试把非 200 的 E2EE 错误响应体（envelope JSON）解密成明文。

        返回 (plaintext, error)：plaintext 为 None 表示「不是 E2EE 信封 / 未启用 E2EE /
        解密失败」，此时 error 为 ""（不是信封，走原样预览）或解密失败原因。"""
        if not sealed or not raw_text:
            return None, ""
        try:
            body = json.loads(raw_text)
        except (json.JSONDecodeError, ValueError):
            return None, ""
        if not isinstance(body, dict) or "ct" not in body or "iv" not in body:
            return None, ""
        try:
            plain = decrypt_payload(
                body, key1=sealed["key1"], base_iv=sealed["base_iv"], aad=sealed["aad"])
            return plain, ""
        except Exception as de:
            return None, f"响应体解密失败: {de}"

    async def _next_seq(self) -> Optional[int]:
        async with self._lock:
            if self._seq >= self.count:
                return None
            self._seq += 1
            return self._seq

    async def _attempt(self, worker_id: int, seq: int, meta: Dict, t0: float,
                        session: aiohttp.ClientSession) -> AsrResult:
        """一次 HTTP 尝试（提交或轮询，二者协议完全一样）。t0 是整条请求（含后续轮询）的起点，
        不是本次尝试的起点，latency_ms 因此累计的是「到目前为止」的总耗时——GAP_Q 轮询到最后一次
        _attempt 时，返回结果的 latency_ms 就是端到端完成耗时；调用方 _run_one 负责编排轮询循环。"""
        url = self.base_url.rstrip("/") + self.target.path
        req_plaintext = None
        if self.e2ee:
            req_plaintext = {"audioUrl": self.audio_url, **meta} if self.mode == "url" else meta
        status = 0
        desc_body: Any = meta
        headers: Dict = {}
        sealed: Optional[Dict[str, Any]] = None
        resp_headers: Dict[str, str] = {}
        text = ""
        req_desc = ""

        try:
            request_id = f"asr_stress_{uuid.uuid4().hex}"
            data = None
            json_body = None

            if self.mode == "url":
                assert self.audio_url is not None
                body = {"audioUrl": self.audio_url, **meta}
                if self.e2ee:
                    assert self.cert_pem is not None
                    plaintext = json.dumps(body, ensure_ascii=False,
                                            separators=(",", ":")).encode("utf-8")
                    sealed = seal_request(self.cert_pem, plaintext,
                                           path=self.target.path, request_id=request_id)
                    json_body = sealed["envelope"]
                    desc_body = sealed["envelope"]
                    headers = build_headers(self.app_key, self.secret_key,
                                             sealed["envelope"], self.token)
                    headers["X-E2EE"] = "v1"
                    headers["X-Request-Id"] = request_id
                else:
                    json_body = body
                    desc_body = body
                    headers = build_headers(self.app_key, self.secret_key, body, self.token)
            else:  # file → multipart
                assert self.audio_bytes is not None
                form = aiohttp.FormData()
                if self.e2ee:
                    assert self.cert_pem is not None
                    sealed = seal_multipart_request(
                        self.cert_pem, self.audio_bytes, meta,
                        path=self.target.path, request_id=request_id)
                    form.add_field("envelope",
                                    json.dumps(sealed["envelope"], ensure_ascii=False),
                                    content_type="application/json")
                    form.add_field("audio", sealed["audio_ct"],
                                    filename="audio.bin",
                                    content_type="application/octet-stream")
                    sign_body = self._multipart_sign_body(meta, sealed["envelope"])
                    desc_body = {"envelope": "…(密文)", "audio": f"{len(sealed['audio_ct'])}B密文"}
                    headers = build_headers(self.app_key, self.secret_key, sign_body, self.token)
                    headers["X-E2EE"] = "v1"
                    headers["X-Request-Id"] = request_id
                else:
                    form.add_field("audio", self.audio_bytes,
                                    filename=f"audio.{self.audio_format}",
                                    content_type="application/octet-stream")
                    for k, v in meta.items():
                        form.add_field(k, str(v).lower() if isinstance(v, bool) else str(v))
                    sign_body = self._multipart_sign_body(meta, None)
                    desc_body = meta
                    headers = build_headers(self.app_key, self.secret_key, sign_body, self.token)
                data = form
                headers.pop("Content-Type", None)

            headers["X-User-Id"] = self.user_id
            if self.asr_language:
                headers["X-ASR-Language"] = self.asr_language
            if self.asr_provider:
                headers["X-ASR-Provider"] = self.asr_provider
            if self.asr_model:
                headers["X-ASR-Model"] = self.asr_model

            req_desc = self._req_desc(desc_body, headers)
            logger.info("ASR 压测请求发出 worker=%d seq=%d: %s", worker_id, seq, req_desc)

            async with session.request(
                self.target.method, url, json=json_body, data=data, headers=headers,
                timeout=aiohttp.ClientTimeout(total=self.timeout, sock_connect=15),
            ) as resp:
                status = resp.status
                if self.capture_full:
                    resp_headers = {k: v for k, v in resp.headers.items()}
                retry_after_header = resp.headers.get("Retry-After")
                raw = await resp.read()
                latency_ms = (time.monotonic() - t0) * 1000
                text = raw.decode("utf-8", errors="replace")

                if status == 202:
                    # GapQ 任务已提交、仍在异步处理，不是失败——不打错误日志，交给 _run_one
                    # 的轮询循环决定要不要继续等。plain 只用于 capture_full 时人工核对内容。
                    plain, _ = self._try_decrypt_body(sealed, text)
                    try:
                        retry_after_s = float(retry_after_header) if retry_after_header else None
                    except (TypeError, ValueError):
                        retry_after_s = None
                    return AsrResult(
                        worker_id=worker_id, latency_ms=latency_ms, status=status,
                        success=False, retry_after_s=retry_after_s,
                        full_response=self._full_response(status, resp_headers, text, plain, request_desc=req_desc, plaintext_body=req_plaintext))

                if status != 200:
                    plain, dec_err = self._try_decrypt_body(sealed, text)
                    rl, reason = classify_rate_limit(
                        status, text, decrypted=plain if isinstance(plain, dict) else None)
                    if rl:
                        return AsrResult(
                            worker_id=worker_id, latency_ms=latency_ms, status=status,
                            success=False, rate_limited=True, limit_reason=reason,
                            full_response=self._full_response(status, resp_headers, text, plain, request_desc=req_desc, plaintext_body=req_plaintext))
                    if plain is not None:
                        err_body = f"HTTP {status}（已解密）: {json.dumps(plain, ensure_ascii=False)[:300]}"
                    elif dec_err:
                        err_body = f"HTTP {status}：{dec_err}"
                    else:
                        err_body = f"HTTP {status}：{text[:200]}"
                    return AsrResult(
                        worker_id=worker_id, latency_ms=latency_ms, status=status,
                        success=False,
                        error=self._log_failure(err_body, desc_body, headers),
                        full_response=self._full_response(status, resp_headers, text, plain, req_desc, req_plaintext))

                try:
                    payload = json.loads(text)
                except json.JSONDecodeError:
                    return AsrResult(
                        worker_id=worker_id, latency_ms=latency_ms, status=status,
                        success=False,
                        error=self._log_failure(f"HTTP 200 但响应非 JSON：{text[:200]}",
                                                 desc_body, headers),
                        full_response=self._full_response(status, resp_headers, text, None, request_desc=req_desc, plaintext_body=req_plaintext))

                if sealed is not None and isinstance(payload, dict) and "ct" in payload:
                    try:
                        payload = decrypt_payload(
                            payload, key1=sealed["key1"],
                            base_iv=sealed["base_iv"], aad=sealed["aad"])
                    except Exception as de:
                        return AsrResult(
                            worker_id=worker_id, latency_ms=latency_ms, status=status,
                            success=False,
                            error=self._log_failure(f"响应解密失败: {de}", desc_body, headers),
                            full_response=self._full_response(status, resp_headers, text, None, request_desc=req_desc, plaintext_body=req_plaintext))

                chunk_boundary = meta.get("chunkBoundary", "")
                ok = _asr_business_ok(payload, chunk_boundary)
                resp_status = str(payload.get("status", "")) if isinstance(payload, dict) else ""
                provider_name = ""
                processed_ms = 0
                if isinstance(payload, dict):
                    provider = payload.get("provider")
                    if isinstance(provider, dict):
                        provider_name = str(provider.get("name", ""))
                    p_start = payload.get("processedStartMs")
                    p_end = payload.get("processedEndMs")
                    if isinstance(p_start, int) and isinstance(p_end, int):
                        processed_ms = max(0, p_end - p_start)
                err = ""
                if not ok:
                    err = self._log_failure(
                        f"HTTP 200 但业务失败: {json.dumps(payload, ensure_ascii=False)[:300]}",
                        desc_body, headers)
                return AsrResult(
                    worker_id=worker_id, latency_ms=latency_ms, status=status,
                    success=ok, provider_name=provider_name, resp_status=resp_status,
                    processed_ms=processed_ms, error=err,
                    full_response=self._full_response(status, resp_headers, text, payload, req_desc, req_plaintext))

        except asyncio.TimeoutError:
            latency_ms = (time.monotonic() - t0) * 1000
            return AsrResult(
                worker_id=worker_id, latency_ms=latency_ms, status=status,
                success=False,
                error=self._log_failure(f"timeout（{self.timeout}s 无响应）", desc_body, headers),
                full_response=self._full_response(status, resp_headers, text, None, request_desc=req_desc, plaintext_body=req_plaintext))
        except Exception as e:
            latency_ms = (time.monotonic() - t0) * 1000
            return AsrResult(
                worker_id=worker_id, latency_ms=latency_ms, status=status,
                success=False,
                error=self._log_failure(str(e)[:150], desc_body, headers),
                full_response=self._full_response(status, resp_headers, text, None, request_desc=req_desc, plaintext_body=req_plaintext))

    async def _run_one(self, worker_id: int, seq: int,
                        session: aiohttp.ClientSession) -> AsrResult:
        """提交 + （GAP_Q 才有的）轮询编排。GAP_Q 没有独立查询端点，轮询就是拿同一个
        meta（同一个 audioId/chunkId/gapId/chunkBoundary=FINAL）重新调一次 _attempt，
        直到不再是 202、或超过 gap_poll_timeout_s、或 stop_event 被设置。"""
        meta = self._build_meta(seq)
        t0 = time.monotonic()
        result = await self._attempt(worker_id, seq, meta, t0, session)
        submit_ms = result.latency_ms  # 首次响应耗时（"首字"）：CHUNK_Q 恒等于最终 latency_ms
        poll_count = 0

        if self.workload_kind == "GAP_Q":
            deadline = t0 + self.gap_poll_timeout_s
            while result.status == 202:
                if (self.stop_event and self.stop_event.is_set()) or time.monotonic() >= deadline:
                    result = AsrResult(
                        worker_id=worker_id, latency_ms=(time.monotonic() - t0) * 1000,
                        status=202, success=False,
                        error=self._log_failure(
                            f"GAP_Q 轮询超时（{self.gap_poll_timeout_s:.0f}s 内共轮询 {poll_count} 次"
                            f"仍未完成，gapId={meta.get('gapId')}）", meta, {}))
                    break
                wait_s = result.retry_after_s or self.gap_poll_interval
                await asyncio.sleep(max(wait_s, 0.1))
                poll_count += 1
                result = await self._attempt(worker_id, seq, meta, t0, session)

        result.submit_ms = round(submit_ms, 1)
        result.poll_count = poll_count
        if result.full_response is not None:
            result.full_response["submit_ms"] = result.submit_ms
            result.full_response["poll_count"] = poll_count
        return result

    async def _worker(self, worker_id: int, session: aiohttp.ClientSession) -> None:
        while True:
            if self.stop_event and self.stop_event.is_set():
                break
            if self._stop_time is not None and time.monotonic() >= self._stop_time:
                break
            seq = await self._next_seq()
            if seq is None:
                break

            r = await self._run_one(worker_id, seq, session)

            async with self._lock:
                self.results.append(r)
                self._done_count += 1
                elapsed = max(time.monotonic() - self._start_time, 0.001)
                if self.progress_state is not None:
                    ok = sum(1 for x in self.results if x.success)
                    if r.error and not r.rate_limited:
                        recent = list(self.progress_state.get("recent_errors") or [])
                        recent.append(r.error.splitlines()[0])
                        self.progress_state["recent_errors"] = recent[-10:]
                    self.progress_state.update({
                        "completed": self._done_count,
                        "total": self.count,
                        "elapsed": round(elapsed, 1),
                        "success_rate": round(ok / self._done_count * 100, 1),
                        "avg_latency_ms": round(
                            sum(x.latency_ms for x in self.results) / self._done_count, 1),
                        "running": True,
                    })

    async def run(self) -> List[AsrResult]:
        self._start_time = time.monotonic()
        self._stop_time = (self._start_time + self.duration) if self.duration else None
        if self.progress_state is not None:
            self.progress_state.update({"running": True, "completed": 0,
                                         "total": self.count, "elapsed": 0})
        connector = aiohttp.TCPConnector(limit=0, limit_per_host=0, ssl=False)
        async with aiohttp.ClientSession(connector=connector) as session:
            tasks = [asyncio.create_task(self._worker(i, session))
                     for i in range(self.concurrency)]
            await asyncio.gather(*tasks)
        if self.progress_state is not None:
            self.progress_state["running"] = False
        return self.results


def compute_asr_stats(results: List[AsrResult], wall_elapsed_s: Optional[float] = None) -> Dict:
    if not results:
        return {"total": 0}

    def pct(vals: list, p: float) -> float:
        if not vals:
            return 0.0
        s = sorted(vals)
        idx = min(int(math.ceil(p / 100 * len(s))) - 1, len(s) - 1)
        return round(s[max(0, idx)], 1)

    success = [r for r in results if r.success]
    rate_limited = [r for r in results if r.rate_limited]
    failed = [r for r in results if not r.success and not r.rate_limited]
    accepted_results = [r for r in results if not r.rate_limited]  # 被接纳（未被 429 挡回）
    accepted = len(accepted_results)
    # 延迟分位只统计接纳请求：429 的耗时（原因不同，有的秒拒有的排队久等）语义不同，
    # 混进来会污染分位（拉低 P50 或顶高 P99），单独放 rejection_ms 桶
    latency_vals = [r.latency_ms for r in accepted_results]

    provider_dist: Dict[str, int] = {}
    for r in results:
        if r.provider_name:
            provider_dist[r.provider_name] = provider_dist.get(r.provider_name, 0) + 1

    # 429 拒绝耗时（按 reason=服务端 code 分组；秒拒的 code 耗时应很小，
    # 排队等满超时的 code 耗时应接近服务端排队超时）
    rejection_ms: Dict[str, Any] = {}
    if rate_limited:
        rl_lat = [r.latency_ms for r in rate_limited]
        by_reason: Dict[str, list] = {}
        for r in rate_limited:
            by_reason.setdefault(r.limit_reason or "unknown", []).append(r.latency_ms)
        rejection_ms = {
            "mean": round(sum(rl_lat) / len(rl_lat), 1),
            "max": round(max(rl_lat), 1),
            "by_reason": {k: {"count": len(v), "mean": round(sum(v) / len(v), 1),
                              "max": round(max(v), 1)} for k, v in by_reason.items()},
        }

    error_samples: Dict[str, Dict] = {}
    for r in results:
        if not r.success and not r.rate_limited and r.error:
            cause = r.error.splitlines()[0]
            if cause not in error_samples:
                error_samples[cause] = {"count": 0, "full": r.error}
            error_samples[cause]["count"] += 1
    error_msgs = {v["full"]: v["count"]
                  for v in sorted(error_samples.values(), key=lambda x: -x["count"])[:5]}

    status_dist: Dict[int, int] = {}
    reason_dist: Dict[str, int] = {}
    for r in results:
        status_dist[r.status] = status_dist.get(r.status, 0) + 1
        if r.rate_limited:
            reason_dist[r.limit_reason or "unknown"] = \
                reason_dist.get(r.limit_reason or "unknown", 0) + 1

    processed_ms_vals = [r.processed_ms for r in success if r.processed_ms]

    # GAP_Q 提交确认（submit_ms，"首字"）与轮询次数；CHUNK_Q 场景 poll_count 恒为 0，
    # 不生成这个键，报告和下游消费者的结构跟现在完全一样。
    poll_counts = [r.poll_count for r in accepted_results]
    gap_polling = None
    if any(pc > 0 for pc in poll_counts):
        submit_vals = [r.submit_ms for r in accepted_results if r.submit_ms]
        gap_polling = {
            "submit_ms": {
                "p50": pct(submit_vals, 50), "p95": pct(submit_vals, 95), "p99": pct(submit_vals, 99),
                "mean": round(sum(submit_vals) / len(submit_vals), 1) if submit_vals else 0,
                "max": round(max(submit_vals), 1) if submit_vals else 0,
            },
            "poll_count": {
                "mean": round(sum(poll_counts) / len(poll_counts), 1) if poll_counts else 0,
                "max": max(poll_counts, default=0),
            },
        }

    return {
        "total": len(results),
        "success": len(success),
        "rate_limited": len(rate_limited),
        "failed": len(failed),
        "accepted": accepted,
        "success_rate": round(len(success) / len(results) * 100, 1),
        "accepted_success_rate": (round(len(success) / accepted * 100, 1) if accepted else 0.0),
        "rate_limited_rate": round(len(rate_limited) / len(results) * 100, 1),
        "status_dist": dict(sorted(status_dist.items())),
        "limit_reason_dist": reason_dist,
        "provider_dist": provider_dist,
        # latency_ms：仅接纳请求（剔除 429）的转写延迟（含排队+处理）
        "latency_ms": {
            "p50": pct(latency_vals, 50), "p95": pct(latency_vals, 95), "p99": pct(latency_vals, 99),
            "mean": round(sum(latency_vals) / len(latency_vals), 1) if latency_vals else 0,
            "max": round(max(latency_vals), 1) if latency_vals else 0,
        },
        "rejection_ms": rejection_ms,
        "processed_ms": {
            "mean": round(sum(processed_ms_vals) / len(processed_ms_vals), 1) if processed_ms_vals else 0,
            "max": max(processed_ms_vals, default=0),
        },
        "error_msgs": dict(sorted(error_msgs.items(), key=lambda x: -x[1])[:5]),
        "requests_per_min": (round(len(results) / wall_elapsed_s * 60, 1) if wall_elapsed_s else None),
        "gap_polling": gap_polling,
    }


def _fmt_time_lines(started_at: Optional[datetime], finished_at: Optional[datetime]) -> List[str]:
    """压测开始/结束时间 + 总耗时的 markdown 行。两个都传时才算总耗时；缺一个就退化成
    只显示"生成时间"（兼容没有 started_at/finished_at 的调用方）。开始/结束时间存的是
    UTC，这里转成本机时区展示，跟报告里其它时间戳的习惯一致。"""
    if started_at and finished_at:
        s = started_at.astimezone()
        f = finished_at.astimezone()
        return [
            f"**压测开始时间：** {s.strftime('%Y-%m-%d %H:%M:%S')}  ",
            f"**压测结束时间：** {f.strftime('%Y-%m-%d %H:%M:%S')}  ",
            f"**总耗时：** {(f - s).total_seconds():.1f} s  ",
        ]
    ts = finished_at or started_at or datetime.now()
    ts = ts.astimezone() if ts.tzinfo else ts
    return [f"**生成时间：** {ts.strftime('%Y-%m-%d %H:%M:%S')}  "]


def build_asr_report(stats: Dict, target: ApiTarget, concurrency: int, count: int,
                      env: str, mode: str, ai_advice: str,
                      base_url: str = "", region: str = "", e2ee: bool = False,
                      started_at: Optional[datetime] = None,
                      finished_at: Optional[datetime] = None) -> str:
    lat = stats["latency_ms"]
    full_url = (base_url.rstrip("/") + target.path) if base_url else target.path
    lines = [
        "# 离线 ASR 压测报告", "",
        *_fmt_time_lines(started_at, finished_at),
        f"**测试接口：** {target.name}  ",
        f"**请求地址：** `{target.method} {full_url}`  ",
        f"**环境 / 区域：** {env} / {region or '-'}  ",
        f"**输入模式：** {'本地文件 multipart 直传' if mode == 'file' else 'OSS audioUrl'}  ",
        f"**E2EE 加解密：** {'是' if e2ee else '否'}  ",
        f"**并发：** {concurrency}  ",
        f"**总请求数：** {count}  ", "",
        "## 汇总指标", "",
        "| 指标 | 值 |", "| --- | --- |",
        f"| 总请求数 | {stats['total']:,} |",
        f"| 业务成功率（整体） | {stats['success_rate']}% |",
        f"| 接纳成功率（剔除429） | {stats.get('accepted_success_rate', stats['success_rate'])}% |",
        f"| 被限流率（429） | {stats.get('rate_limited_rate', 0)}%（{stats.get('rate_limited', 0)} 个）|",
        f"| 429 原因分布 | {stats.get('limit_reason_dist', {})} |",
        f"| 真实失败数 | {stats.get('failed', 0)} |",
        f"| Provider 分布 | {stats.get('provider_dist', {}) or '—'} |",
        f"| HTTP 状态码分布 | {stats.get('status_dist', {})} |",
        f"| 转写延迟 P50（仅接纳请求） | {lat['p50']/1000:.1f} s |",
        f"| 转写延迟 P95（仅接纳请求） | {lat['p95']/1000:.1f} s |",
        f"| 转写延迟 P99（仅接纳请求） | {lat['p99']/1000:.1f} s |",
        f"| 转写延迟 均值/最大 | {lat['mean']/1000:.1f} s / {lat['max']/1000:.1f} s |",
        f"| 平均已处理时长 processedMs | {stats['processed_ms']['mean']} ms |",
    ]
    if stats.get("accepted", 1) == 0:
        lines.append("| ⚠️ 延迟说明 | 本轮无接纳请求（全部被 429 限流），延迟分位无样本 |")
    lines += _fmt_rejection_md(stats.get("rejection_ms", {}), unit="s")
    lines += _fmt_gap_polling_md(stats.get("gap_polling"))
    if stats.get("error_msgs"):
        lines += ["", "## 失败样本（Top 5，含 HTTP 状态码与响应体预览）", ""]
        for msg, cnt in stats["error_msgs"].items():
            lines.append(f"- `{msg}` × {cnt}")
    lines += ["", "## AI 性能建议", "", ai_advice]
    return "\n".join(lines)


def _fmt_gap_polling_md(gap_polling: Optional[Dict]) -> List[str]:
    """GAP_Q 提交确认（submit_ms）与轮询次数的 markdown 段落；CHUNK_Q 场景 gap_polling 为
    None，不生成这段，报告格式跟没有轮询前完全一样。"""
    if not gap_polling:
        return []
    sm = gap_polling["submit_ms"]
    pc = gap_polling["poll_count"]
    return [
        "", "## GAP_Q 提交确认与轮询（断网补传异步链路）", "",
        "submit_ms 是首次响应耗时（202 或直接 200，相当于「首字」）；上面的转写延迟才是"
        "轮询到 FINISHED 的端到端完成耗时。", "",
        "| 指标 | 值 |", "| --- | --- |",
        f"| 提交确认延迟 P50 | {sm['p50']:.0f} ms |",
        f"| 提交确认延迟 P95 | {sm['p95']:.0f} ms |",
        f"| 提交确认延迟 P99 | {sm['p99']:.0f} ms |",
        f"| 提交确认延迟 均值/最大 | {sm['mean']:.0f} ms / {sm['max']:.0f} ms |",
        f"| 平均轮询次数 | {pc['mean']} |",
        f"| 最大轮询次数 | {pc['max']} |",
    ]


def _fmt_rejection_md(rejection_ms: Dict, unit: str = "ms") -> List[str]:
    """429 拒绝耗时的 markdown 段落。unit='s' 时按秒展示（除 1000）。"""
    if not rejection_ms:
        return []
    def _v(x):
        return f"{x/1000:.1f}s" if unit == "s" else f"{x:.0f}ms"
    lines = ["", "## 429 拒绝耗时（被限流请求，与接纳请求延迟分开看）", "",
             f"原因为服务端 429 响应体里的 code 字段（解密后取值，未按固定桶分类）；"
             f"秒拒的 code 耗时应很小，排队等满超时的 code 耗时应接近服务端排队超时。"
             f"整体：均值 {_v(rejection_ms['mean'])} / 最大 {_v(rejection_ms['max'])}", "",
             "| 原因 | 个数 | 均值 | 最大 |", "| --- | --- | --- | --- |"]
    for reason, d in rejection_ms.get("by_reason", {}).items():
        lines.append(f"| {reason} | {d['count']} | {_v(d['mean'])} | {_v(d['max'])} |")
    return lines


def build_asr_stepped_report(per_level, target: ApiTarget, waves: int, env: str,
                              mode: str, ai_advice: str, base_url: str = "",
                              region: str = "", e2ee: bool = False,
                              started_at: Optional[datetime] = None,
                              finished_at: Optional[datetime] = None) -> str:
    """阶梯并发对比报告。per_level: List[(concurrency, stats)]，每档请求数=并发×waves。"""
    full_url = (base_url.rstrip("/") + target.path) if base_url else target.path
    lines = [
        "# 离线 ASR 阶梯并发压测报告", "",
        *_fmt_time_lines(started_at, finished_at),
        f"**测试接口：** {target.name}  ",
        f"**请求地址：** `{target.method} {full_url}`  ",
        f"**环境 / 区域：** {env} / {region or '-'}  ",
        f"**输入模式：** {'本地文件 multipart 直传' if mode == 'file' else 'OSS audioUrl'}  ",
        f"**E2EE 加解密：** {'是' if e2ee else '否'}  ",
        f"**每档波数：** {waves}（每档请求数 = 并发 × {waves}）  ",
        f"**并发档位：** {', '.join(str(c) for c, _ in per_level)}  ", "",
        "> AI 服务端限流（单台）：/api/v1/ai/asr/transcribe max_concurrency=5、max_queue=200；"
        "2 台均分 → 有效 ~10 处理槽 / 400 队列。观察各档成功率与延迟拐点、429 何时出现。",
        "",
        "## 各档位对比 — 成功率 / 429", "",
        "| 并发 | 请求数 | 接纳成功率 | 被限流率(429) | 真实失败 | Provider 分布 | 429 原因分布 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for c, s in per_level:
        lines.append(
            f"| {c} | {s['total']} | {s.get('accepted_success_rate', s['success_rate'])}% "
            f"| {s.get('rate_limited_rate', 0)}% | {s.get('failed', 0)} "
            f"| {s.get('provider_dist', {}) or '—'} | {s.get('limit_reason_dist', {}) or '—'} |")

    lines += ["", "## 各档位对比 — 转写延迟 (s，仅接纳请求，剔除429)", "",
              "| 并发 | P50 | P95 | P99 | 均值 | 最大 | 平均处理时长(ms) |",
              "| --- | --- | --- | --- | --- | --- | --- |"]
    for c, s in per_level:
        lat = s["latency_ms"]
        if s.get("accepted", 1) == 0:
            lines.append(f"| {c} | 无接纳样本（全被429） | — | — | — | — | — |")
        else:
            lines.append(
                f"| {c} | {lat['p50']/1000:.1f} | {lat['p95']/1000:.1f} | {lat['p99']/1000:.1f} "
                f"| {lat['mean']/1000:.1f} | {lat['max']/1000:.1f} "
                f"| {s['processed_ms']['mean']} |")

    # 429 拒绝耗时（各档）
    if any(s.get("rejection_ms") for _, s in per_level):
        lines += ["", "## 各档位 429 拒绝耗时 (s)", "",
                  "| 并发 | 429数 | 拒绝均值 | 拒绝最大 | 按原因 |",
                  "| --- | --- | --- | --- | --- |"]
        for c, s in per_level:
            rj = s.get("rejection_ms") or {}
            if not rj:
                lines.append(f"| {c} | 0 | — | — | — |")
            else:
                by = "；".join(f"{k}:{d['count']}个 均{d['mean']/1000:.1f}s"
                              for k, d in rj.get("by_reason", {}).items())
                lines.append(f"| {c} | {s.get('rate_limited', 0)} "
                             f"| {rj['mean']/1000:.1f}s | {rj['max']/1000:.1f}s | {by} |")

    # GAP_Q 提交确认与轮询（各档）；纯 CHUNK_Q 阶梯压测不会有任何一档带 gap_polling，整段不出现
    if any(s.get("gap_polling") for _, s in per_level):
        lines += ["", "## 各档位 GAP_Q 提交确认与轮询", "",
                  "submit_ms 是首次响应耗时（202 或直接 200，相当于「首字」）。", "",
                  "| 并发 | 提交确认P50 | 提交确认P95 | 提交确认P99 | 平均轮询次数 | 最大轮询次数 |",
                  "| --- | --- | --- | --- | --- | --- |"]
        for c, s in per_level:
            gp = s.get("gap_polling")
            if not gp:
                lines.append(f"| {c} | — | — | — | — | — |")
            else:
                sm = gp["submit_ms"]
                lines.append(f"| {c} | {sm['p50']:.0f}ms | {sm['p95']:.0f}ms | {sm['p99']:.0f}ms "
                             f"| {gp['poll_count']['mean']} | {gp['poll_count']['max']} |")

    lines += ["", "## AI 阶梯容量分析（基于完整曲线）", "", ai_advice]
    return "\n".join(lines)


def parse_steps(raw: str) -> list:
    """'5,10,20,50' → [5,10,20,50]；空或非法返回 []。"""
    if not raw or not raw.strip():
        return []
    out = []
    for tok in raw.split(","):
        tok = tok.strip()
        if tok.isdigit() and int(tok) > 0:
            out.append(int(tok))
    return out
