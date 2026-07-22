"""离线 ASR 接口压测执行器（异步提交+同步等待，请求→单次 JSON 响应）。

移植自 api-test/scripts/run_asr_stress.py，`AsrStressRunner`/`AsrResult`/
`compute_asr_stats` 等核心逻辑原样保留，CLI/落库/飞书/AI建议等平台胶水已剥离。

覆盖两个接口，各自对应一种真实输入模式：
  - 统一 ASR /transcribe-await（联网）：本地音频文件直传（multipart）
  - 百炼 FunASR /transcribe-await/fun-asr（断网OSS补偿）：先传 OSS 拿 URL 再用 audioUrl 请求

成功判定看业务字段（success/status/fullText/utterances），而非仅 HTTP<400。
核心指标是端到端转写延迟 latency_ms。
"""
from __future__ import annotations

import asyncio
import json
import math
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional

import aiohttp

from .e2ee import decrypt_payload, seal_multipart_request, seal_request
from .signing import ApiTarget, build_headers


def _asr_business_ok(payload: Any) -> bool:
    if not isinstance(payload, dict):
        return False
    if payload.get("success") is True:
        return True
    if str(payload.get("status", "")).lower() in ("success", "ok", "succeeded", "finished"):
        return True
    if payload.get("fullText") is not None or payload.get("utterances") is not None:
        return True
    return False


def classify_rate_limit(status: int, text: str):
    if status != 429:
        return False, ""
    low = (text or "").lower()
    if "queue_full" in low or "queue full" in low or "queuefull" in low:
        return True, "queue_full"
    if "wait_timeout" in low or "wait timeout" in low or "waittimeout" in low or "timeout" in low:
        return True, "wait_timeout"
    return True, "unknown"


@dataclass
class AsrResult:
    worker_id: int
    latency_ms: float
    status: int = 0
    success: bool = False
    full_text_len: int = 0
    utterance_count: int = 0
    is_silent: bool = False
    rate_limited: bool = False
    limit_reason: str = ""
    error: str = ""


class AsrStressRunner:
    def __init__(self, target: ApiTarget, base_url: str,
                 app_key: str, secret_key: str, token: Optional[str],
                 mode: str, unified: bool,
                 audio_url: Optional[str], audio_bytes: Optional[bytes],
                 audio_format: str, session_id: str,
                 audio_offset_ms: int, chunk_start_ms: int, chunk_end_ms: int,
                 is_final: bool, vendor_hint: Optional[str],
                 concurrency: int, count: int, duration: Optional[int],
                 timeout: float,
                 progress_state: Optional[Dict] = None,
                 stop_event: Optional[threading.Event] = None,
                 e2ee: bool = False, cert_pem: Optional[bytes] = None):
        self.target = target
        self.base_url = base_url
        self.app_key = app_key
        self.secret_key = secret_key
        self.token = token
        self.mode = mode
        self.unified = unified
        self.audio_url = audio_url
        self.audio_bytes = audio_bytes
        self.audio_format = audio_format
        self.session_id = session_id
        self.audio_offset_ms = audio_offset_ms
        self.chunk_start_ms = chunk_start_ms
        self.chunk_end_ms = chunk_end_ms
        self.is_final = is_final
        self.vendor_hint = vendor_hint
        self.concurrency = concurrency
        self.count = count
        self.duration = duration
        self.timeout = timeout
        self.progress_state = progress_state
        self.stop_event = stop_event
        self.e2ee = e2ee
        self.cert_pem = cert_pem
        self.results: List[AsrResult] = []
        self._lock = asyncio.Lock()
        self._seq = 0
        self._done_count = 0
        self._start_time = 0.0
        self._stop_time: Optional[float] = None

    def _build_meta(self, seq: int) -> Dict:
        rid = uuid.uuid4().hex[:8]
        if self.unified:
            meta: Dict = {
                "audioFormat": self.audio_format,
                "audioOffsetMs": self.audio_offset_ms,
                "sessionId": self.session_id,
                "isFinal": self.is_final,
                "chunkStartMs": self.chunk_start_ms,
                "chunkEndMs": self.chunk_end_ms,
                "recordingId": f"asr-rec-{seq}-{rid}",
                "requestId": f"asr-req-{seq}-{rid}",
            }
        else:
            meta = {
                "audioFormat": self.audio_format,
                "audioOffsetMs": self.audio_offset_ms,
                "recordingId": f"asr-rec-{seq}-{rid}",
                "requestId": f"asr-req-{seq}-{rid}",
            }
        if self.vendor_hint:
            meta["vendorHint"] = self.vendor_hint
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
        return (f"{tag}{mode_tag}{self.target.method} {url}{audio_tag}\n"
                f"      body: {body_str}\n"
                f"      headers: {json.dumps(safe_headers, ensure_ascii=False)}"
                + (f"\n      {extra}" if extra else ""))

    async def _next_seq(self) -> Optional[int]:
        async with self._lock:
            if self._seq >= self.count:
                return None
            self._seq += 1
            return self._seq

    async def _run_one(self, worker_id: int, seq: int,
                        session: aiohttp.ClientSession) -> AsrResult:
        url = self.base_url.rstrip("/") + self.target.path
        meta = self._build_meta(seq)
        t0 = time.monotonic()
        status = 0
        desc_body: Any = meta
        headers: Dict = {}
        sealed: Optional[Dict[str, Any]] = None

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

            async with session.request(
                self.target.method, url, json=json_body, data=data, headers=headers,
                timeout=aiohttp.ClientTimeout(total=self.timeout, sock_connect=15),
            ) as resp:
                status = resp.status
                raw = await resp.read()
                latency_ms = (time.monotonic() - t0) * 1000
                text = raw.decode("utf-8", errors="replace")

                if status != 200:
                    rl, reason = classify_rate_limit(status, text)
                    if rl:
                        return AsrResult(
                            worker_id=worker_id, latency_ms=latency_ms, status=status,
                            success=False, rate_limited=True, limit_reason=reason)
                    return AsrResult(
                        worker_id=worker_id, latency_ms=latency_ms, status=status,
                        success=False,
                        error=f"HTTP {status}：{text[:200]}\n      请求: "
                              f"{self._req_desc(desc_body, headers)}")

                try:
                    payload = json.loads(text)
                except json.JSONDecodeError:
                    return AsrResult(
                        worker_id=worker_id, latency_ms=latency_ms, status=status,
                        success=False,
                        error=f"HTTP 200 但响应非 JSON：{text[:200]}\n      请求: "
                              f"{self._req_desc(desc_body, headers)}")

                if sealed is not None and isinstance(payload, dict) and "ct" in payload:
                    try:
                        payload = decrypt_payload(
                            payload, key1=sealed["key1"],
                            base_iv=sealed["base_iv"], aad=sealed["aad"])
                    except Exception as de:
                        return AsrResult(
                            worker_id=worker_id, latency_ms=latency_ms, status=status,
                            success=False,
                            error=f"响应解密失败: {de}\n      请求: "
                                  f"{self._req_desc(desc_body, headers)}")

                ok = _asr_business_ok(payload)
                full_text = payload.get("fullText") if isinstance(payload, dict) else None
                utterances = payload.get("utterances") if isinstance(payload, dict) else None
                is_silent = bool(payload.get("isSilent")) if isinstance(payload, dict) else False
                err = ""
                if not ok:
                    err = (f"HTTP 200 但业务失败: "
                           f"{json.dumps(payload, ensure_ascii=False)[:300]}\n      请求: "
                           f"{self._req_desc(desc_body, headers)}")
                return AsrResult(
                    worker_id=worker_id, latency_ms=latency_ms, status=status,
                    success=ok,
                    full_text_len=len(full_text) if isinstance(full_text, str) else 0,
                    utterance_count=len(utterances) if isinstance(utterances, list) else 0,
                    is_silent=is_silent, error=err)

        except asyncio.TimeoutError:
            latency_ms = (time.monotonic() - t0) * 1000
            return AsrResult(
                worker_id=worker_id, latency_ms=latency_ms, status=status,
                success=False,
                error=f"timeout（{self.timeout}s 无响应）\n      请求: "
                      f"{self._req_desc(desc_body, headers)}")
        except Exception as e:
            latency_ms = (time.monotonic() - t0) * 1000
            return AsrResult(
                worker_id=worker_id, latency_ms=latency_ms, status=status,
                success=False,
                error=f"{str(e)[:150]}\n      请求: {self._req_desc(desc_body, headers)}")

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
    # 延迟分位只统计接纳请求：429 的耗时（queue_full 秒拒 / wait_timeout 苦等）语义不同，
    # 混进来会污染分位（拉低 P50 或顶高 P99），单独放 rejection_ms 桶
    latency_vals = [r.latency_ms for r in accepted_results]
    silent = [r for r in results if r.is_silent]

    # 429 拒绝耗时（按原因分：queue_full 应很小、wait_timeout 应接近服务端排队超时）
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

    ft_lens = [r.full_text_len for r in success]

    return {
        "total": len(results),
        "success": len(success),
        "rate_limited": len(rate_limited),
        "failed": len(failed),
        "accepted": accepted,
        "success_rate": round(len(success) / len(results) * 100, 1),
        "accepted_success_rate": (round(len(success) / accepted * 100, 1) if accepted else 0.0),
        "rate_limited_rate": round(len(rate_limited) / len(results) * 100, 1),
        "silent_rate": round(len(silent) / len(results) * 100, 1),
        "status_dist": dict(sorted(status_dist.items())),
        "limit_reason_dist": reason_dist,
        # latency_ms：仅接纳请求（剔除 429）的转写延迟（含排队+处理）
        "latency_ms": {
            "p50": pct(latency_vals, 50), "p95": pct(latency_vals, 95), "p99": pct(latency_vals, 99),
            "mean": round(sum(latency_vals) / len(latency_vals), 1) if latency_vals else 0,
            "max": round(max(latency_vals), 1) if latency_vals else 0,
        },
        "rejection_ms": rejection_ms,
        "full_text_len": {
            "mean": round(sum(ft_lens) / len(ft_lens), 1) if ft_lens else 0,
            "max": max(ft_lens, default=0),
        },
        "error_msgs": dict(sorted(error_msgs.items(), key=lambda x: -x[1])[:5]),
        "requests_per_min": (round(len(results) / wall_elapsed_s * 60, 1) if wall_elapsed_s else None),
    }


def build_asr_report(stats: Dict, target: ApiTarget, concurrency: int, count: int,
                      env: str, mode: str, ai_advice: str,
                      base_url: str = "", region: str = "", e2ee: bool = False) -> str:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lat = stats["latency_ms"]
    full_url = (base_url.rstrip("/") + target.path) if base_url else target.path
    lines = [
        "# 离线 ASR 压测报告", "",
        f"**生成时间：** {now}  ",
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
        f"| 静音率 | {stats['silent_rate']}% |",
        f"| HTTP 状态码分布 | {stats.get('status_dist', {})} |",
        f"| 转写延迟 P50（仅接纳请求） | {lat['p50']/1000:.1f} s |",
        f"| 转写延迟 P95（仅接纳请求） | {lat['p95']/1000:.1f} s |",
        f"| 转写延迟 P99（仅接纳请求） | {lat['p99']/1000:.1f} s |",
        f"| 转写延迟 均值/最大 | {lat['mean']/1000:.1f} s / {lat['max']/1000:.1f} s |",
        f"| 平均转写字数 | {stats['full_text_len']['mean']} |",
    ]
    if stats.get("accepted", 1) == 0:
        lines.append("| ⚠️ 延迟说明 | 本轮无接纳请求（全部被 429 限流），延迟分位无样本 |")
    lines += _fmt_rejection_md(stats.get("rejection_ms", {}), unit="s")
    if stats.get("error_msgs"):
        lines += ["", "## 失败样本（Top 5，含 HTTP 状态码与响应体预览）", ""]
        for msg, cnt in stats["error_msgs"].items():
            lines.append(f"- `{msg}` × {cnt}")
    lines += ["", "## AI 性能建议", "", ai_advice]
    return "\n".join(lines)


def _fmt_rejection_md(rejection_ms: Dict, unit: str = "ms") -> List[str]:
    """429 拒绝耗时的 markdown 段落。unit='s' 时按秒展示（除 1000）。"""
    if not rejection_ms:
        return []
    def _v(x):
        return f"{x/1000:.1f}s" if unit == "s" else f"{x:.0f}ms"
    lines = ["", "## 429 拒绝耗时（被限流请求，与接纳请求延迟分开看）", "",
             f"queue_full 应很小（秒拒）、wait_timeout 应接近服务端排队超时。"
             f"整体：均值 {_v(rejection_ms['mean'])} / 最大 {_v(rejection_ms['max'])}", "",
             "| 原因 | 个数 | 均值 | 最大 |", "| --- | --- | --- | --- |"]
    for reason, d in rejection_ms.get("by_reason", {}).items():
        lines.append(f"| {reason} | {d['count']} | {_v(d['mean'])} | {_v(d['max'])} |")
    return lines


def build_asr_stepped_report(per_level, target: ApiTarget, waves: int, env: str,
                              mode: str, ai_advice: str, base_url: str = "",
                              region: str = "", e2ee: bool = False) -> str:
    """阶梯并发对比报告。per_level: List[(concurrency, stats)]，每档请求数=并发×waves。"""
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    full_url = (base_url.rstrip("/") + target.path) if base_url else target.path
    lines = [
        "# 离线 ASR 阶梯并发压测报告", "",
        f"**生成时间：** {now}  ",
        f"**测试接口：** {target.name}  ",
        f"**请求地址：** `{target.method} {full_url}`  ",
        f"**环境 / 区域：** {env} / {region or '-'}  ",
        f"**输入模式：** {'本地文件 multipart 直传' if mode == 'file' else 'OSS audioUrl'}  ",
        f"**E2EE 加解密：** {'是' if e2ee else '否'}  ",
        f"**每档波数：** {waves}（每档请求数 = 并发 × {waves}）  ",
        f"**并发档位：** {', '.join(str(c) for c, _ in per_level)}  ", "",
        "> AI 服务端限流（单台）：await/fun-asr max_concurrency=5、max_queue=200；"
        "2 台均分 → 有效 ~10 处理槽 / 400 队列。观察各档成功率与延迟拐点、429 何时出现。",
        "",
        "## 各档位对比 — 成功率 / 429", "",
        "| 并发 | 请求数 | 接纳成功率 | 被限流率(429) | 真实失败 | 静音率 | 429 原因分布 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for c, s in per_level:
        lines.append(
            f"| {c} | {s['total']} | {s.get('accepted_success_rate', s['success_rate'])}% "
            f"| {s.get('rate_limited_rate', 0)}% | {s.get('failed', 0)} "
            f"| {s.get('silent_rate', 0)}% | {s.get('limit_reason_dist', {}) or '—'} |")

    lines += ["", "## 各档位对比 — 转写延迟 (s，仅接纳请求，剔除429)", "",
              "| 并发 | P50 | P95 | P99 | 均值 | 最大 | 平均字数 |",
              "| --- | --- | --- | --- | --- | --- | --- |"]
    for c, s in per_level:
        lat = s["latency_ms"]
        if s.get("accepted", 1) == 0:
            lines.append(f"| {c} | 无接纳样本（全被429） | — | — | — | — | — |")
        else:
            lines.append(
                f"| {c} | {lat['p50']/1000:.1f} | {lat['p95']/1000:.1f} | {lat['p99']/1000:.1f} "
                f"| {lat['mean']/1000:.1f} | {lat['max']/1000:.1f} "
                f"| {s['full_text_len']['mean']} |")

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
