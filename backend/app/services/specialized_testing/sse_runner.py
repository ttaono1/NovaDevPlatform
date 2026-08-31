"""SSE 流式接口压测执行器。

移植自 api-test/scripts/run_sse_stress.py，`SseStressRunner`/`SseResult`/
`compute_sse_stats` 等核心逻辑原样保留。原文件里耦合平台的部分
（argparse CLI、SQLite 落库、飞书推送、AI 建议、日志文件）已剥离——
AI 建议改由路由层调用 AI-TestOps 自己的 `OpenAILLM`，落库改写
`SpecializedTestRun` 表。

首个落地接口：会议纪要摘要（流式 SSE）。事件顺序：
  meta → progress（心跳）→ section×N → delta×N（abstract 逐字流出）→ final → done
成功判定：收到 done 事件且其 data.status=success 才算成功；只收到 final 未收到 done
单独计入 final_only 桶，不计入成功率。done(data.status=failed) 或收到 error 事件记为失败。

请求体（2026-08-23 新版契约，additionalProperties:false）只发 meeting_text + stream=true，
以及可选公开字段 custom_prompt/meeting_date/thinking/inputLanguage/outputLanguage/provider/model；
早前兼容保留的 belongType/appBizId 已移除（新契约不再接受，会返回 400）。
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import aiohttp

from .e2ee import decrypt_payload, seal_request
from .signing import ApiTarget, build_curl_command, build_headers

logger = logging.getLogger(__name__)

DEFAULT_CONTENT = (
    "本次会议讨论项目进度，张三负责前端开发，李四负责后端开发，"
    "计划下周完成联调并上线，产品经理王五补充了验收标准。"
)


class _StreamTotalTimeout(Exception):
    """单条流超过总时长上限（心跳挡不住 idle-timeout 时的兜底）。"""


async def _iter_sse_events(resp: aiohttp.ClientResponse, idle_timeout_s: float,
                            raw_preview: Optional[List[str]] = None,
                            deadline: Optional[float] = None,
                            raw_lines: Optional[List[str]] = None):
    """按 SSE 规范逐行解析 resp.content，yield (event_name, data)。

    deadline（可选，monotonic 绝对时刻）：单条流总时长硬上限。服务端排队期间会发
    心跳字节（SSE 注释/空行），每次 readline 都重置 idle-timeout 导致永不超时、无限
    挂起。故在每次 readline 前额外查 deadline——心跳也挡不住它。超时抛 _StreamTotalTimeout。
    """
    event_name: Optional[str] = None
    data_lines: List[str] = []

    def _flush() -> Tuple[str, Any]:
        raw = "\n".join(data_lines)
        data: Any = raw
        if raw:
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                pass
        return event_name or "message", data

    while True:
        if deadline is not None and time.monotonic() > deadline:
            raise _StreamTotalTimeout()
        raw_line = await asyncio.wait_for(resp.content.readline(), timeout=idle_timeout_s)
        if not raw_line:
            break
        line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
        if raw_preview is not None and line and len(raw_preview) < 5:
            raw_preview.append(line)
        if raw_lines is not None:
            raw_lines.append(line)
        if line == "":
            if event_name is not None or data_lines:
                yield _flush()
                event_name, data_lines = None, []
            continue
        if line.startswith("event:"):
            event_name = line[len("event:"):].strip()
        elif line.startswith("data:"):
            data_lines.append(line[len("data:"):].strip())

    if event_name is not None or data_lines:
        yield _flush()


@dataclass
class SseResult:
    worker_id: int
    ttfb_ms: float
    total_ms: float
    event_count: int
    events_by_type: Dict[str, int] = field(default_factory=dict)
    got_final: bool = False
    got_done: bool = False
    success: bool = False
    status: int = 0
    rate_limited: bool = False
    limit_reason: str = ""
    error: str = ""
    full_response: Optional[Dict[str, Any]] = None


def classify_rate_limit(status: int, text: str, decrypted: Any = None):
    """429 判定看 HTTP 状态码；原因看响应体的 code 字段（会议总结新版错误体为
    {code, message}，429 对应 code=PROVIDER_RATE_LIMIT）。E2EE 下 text 是密文，reason
    必须从调用方已解密的 payload 里取；decrypted 拿不到时退化为尝试把 text 当明文 JSON
    解析，都失败则为 unknown（不再猜 queue_full/wait_timeout 这类关键词，新协议不保证
    包含它们）。"""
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


class SseStressRunner:
    def __init__(self, target: ApiTarget, base_url: str,
                 app_key: str, secret_key: str, token: Optional[str],
                 content: str, thinking: Optional[str], custom_prompt: Optional[str],
                 concurrency: int, count: int, duration: Optional[int],
                 idle_timeout: float, max_stream_s: float = 300.0,
                 stream: bool = True,
                 input_language: Optional[str] = None,
                 output_language: Optional[str] = None,
                 provider: Optional[str] = None,
                 model: Optional[str] = None,
                 meeting_date: Optional[str] = None,
                 progress_state: Optional[Dict] = None,
                 stop_event: Optional[threading.Event] = None,
                 e2ee: bool = False, cert_pem: Optional[bytes] = None):
        self.target = target
        self.max_stream_s = max_stream_s  # 单条流总时长硬上限（防心跳导致的无限挂起）
        self.base_url = base_url
        self.app_key = app_key
        self.secret_key = secret_key
        self.token = token
        self.content = content
        self.thinking = thinking
        self.custom_prompt = custom_prompt
        self.stream = stream
        self.input_language = input_language
        self.output_language = output_language
        self.provider = provider
        self.model = model
        self.meeting_date = meeting_date
        self.concurrency = concurrency
        self.count = count
        self.duration = duration
        self.idle_timeout = idle_timeout
        self.progress_state = progress_state
        self.stop_event = stop_event
        self.e2ee = e2ee
        self.cert_pem = cert_pem
        # 单请求（并发=1 且请求数=1）时采集完整响应，供人工核对接口正确性
        self.capture_full = (concurrency == 1 and count == 1)
        self.results: List[SseResult] = []
        self._lock = asyncio.Lock()
        self._seq = 0
        self._done_count = 0
        self._start_time = 0.0
        self._stop_time: Optional[float] = None

    def _build_body(self) -> Dict:
        body: Dict = {
            "meeting_text": self.content,
            "stream": self.stream,
        }
        if self.custom_prompt:
            body["custom_prompt"] = self.custom_prompt
        if self.meeting_date:
            body["meeting_date"] = self.meeting_date
        if self.thinking:
            body["thinking"] = self.thinking
        if self.input_language:
            body["inputLanguage"] = self.input_language
        if self.output_language:
            body["outputLanguage"] = self.output_language
        if self.provider:
            body["provider"] = self.provider
        if self.model:
            body["model"] = self.model
        return body

    async def _next_seq(self) -> Optional[int]:
        async with self._lock:
            if self._seq >= self.count:
                return None
            self._seq += 1
            return self._seq

    def _req_desc(self, body: Dict, headers: Dict) -> str:
        safe_headers = {}
        for k, v in headers.items():
            if k.lower() == "authorization":
                bearer = str(v).replace("Bearer ", "")
                safe_headers[k] = f"Bearer {bearer[:12]}…(已脱敏)"
            else:
                safe_headers[k] = v
        url = self.base_url.rstrip("/") + self.target.path
        body_str = json.dumps(body, ensure_ascii=False)
        headers_str = json.dumps(safe_headers, ensure_ascii=False)
        e2ee_note = "[E2EE 已启用，body 为 envelope 密文] " if self.e2ee else ""
        curl = build_curl_command(self.target.method, url, headers, body)
        return (f"{e2ee_note}{self.target.method} {url}\n      body: {body_str}\n"
                f"      headers: {headers_str}\n      curl: {curl}")

    def _log_failure(self, summary: str, body: Dict, headers: Dict) -> str:
        """立即把失败请求的 curl 复现命令 + 报错打到后端日志，不等整轮压测跑完落库。"""
        desc = self._req_desc(body, headers)
        logger.error("SSE 压测请求失败: %s\n      请求: %s", summary, desc)
        return f"{summary}\n      请求: {desc}"

    def _full_response(self, status: int, headers: Dict[str, str],
                       raw_lines: List[str], events: List[Dict[str, Any]],
                       decrypted: Any = None, request_desc: str = "",
                       plaintext_body: Any = None) -> Optional[Dict[str, Any]]:
        """单请求（并发=1 请求数=1）时把完整响应打包：原始 SSE 流 + 解析后事件 + 状态码/响应头，
        供人工核对接口正确性。非单请求返回 None（避免大批量压测内存膨胀）。"""
        if not self.capture_full:
            return None
        data = {
            "status": status,
            "headers": headers,
            "raw_sse": "\n".join(raw_lines),
            "events": events,
        }
        if decrypted is not None:
            data["decrypted"] = decrypted
        if request_desc:
            data["request"] = request_desc
        if plaintext_body is not None:
            data["request_plaintext"] = plaintext_body
        return data

    def _try_decrypt_body(self, sealed: Optional[Dict[str, Any]],
                          raw_text: str) -> Tuple[Any, str]:
        """尝试把非 SSE 的 E2EE 错误响应体（envelope JSON）解密成明文。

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
            return None, f"非 SSE 响应体解密失败: {de}"

    async def _run_one(self, worker_id: int, seq: int,
                        session: aiohttp.ClientSession) -> SseResult:
        body = self._build_body()
        url = self.base_url.rstrip("/") + self.target.path
        req_plaintext = body if self.e2ee else None

        t0 = time.monotonic()
        ttfb_ms = 0.0
        events_by_type: Dict[str, int] = {}
        got_final = got_done = False
        done_status = "success"
        status = 0
        first_event = True
        raw_preview: List[str] = []
        error_event_data: Any = None
        decrypt_error = ""
        sealed: Optional[Dict[str, Any]] = None
        wire_body: Dict = body
        headers: Dict = {}
        resp_headers: Dict[str, str] = {}
        raw_lines: List[str] = []
        full_events: List[Dict[str, Any]] = []
        non_sse_plain: Any = None
        req_desc = ""

        try:
            if self.e2ee:
                assert self.cert_pem is not None
                request_id = f"sse_stress_{uuid.uuid4().hex}"
                plaintext = json.dumps(body, ensure_ascii=False,
                                        separators=(",", ":")).encode("utf-8")
                sealed = seal_request(self.cert_pem, plaintext,
                                       path=self.target.path, request_id=request_id)
                wire_body = sealed["envelope"]

            headers = build_headers(self.app_key, self.secret_key, wire_body, self.token)
            headers["Accept"] = "text/event-stream"
            if self.e2ee:
                headers["X-E2EE"] = "v1"
                headers["X-Request-Id"] = request_id

            req_desc = self._req_desc(wire_body, headers)
            logger.info("SSE 压测请求发出 worker=%d seq=%d: %s", worker_id, seq, req_desc)

            stream_deadline = t0 + self.max_stream_s
            async with session.request(
                self.target.method, url, json=wire_body, headers=headers,
                # total=max_stream_s：硬性总超时，覆盖「服务端排队不发响应头 → session.request
                # 一直阻塞在等响应头」的挂起（deadline 检查在读流循环内，进不去就兜不住）。
                timeout=aiohttp.ClientTimeout(total=self.max_stream_s, sock_connect=15),
            ) as resp:
                status = resp.status
                if self.capture_full:
                    resp_headers = {k: v for k, v in resp.headers.items()}
                async for ev_name, ev_data in _iter_sse_events(
                        resp, self.idle_timeout, raw_preview, deadline=stream_deadline,
                        raw_lines=raw_lines if self.capture_full else None):
                    if first_event:
                        ttfb_ms = (time.monotonic() - t0) * 1000
                        first_event = False
                    if sealed is not None and isinstance(ev_data, dict) and "ct" in ev_data:
                        try:
                            ev_data = decrypt_payload(
                                ev_data, key1=sealed["key1"],
                                base_iv=sealed["base_iv"], aad=sealed["aad"])
                        except Exception as de:
                            decrypt_error = f"SSE 帧解密失败: {de}"
                            break
                    events_by_type[ev_name] = events_by_type.get(ev_name, 0) + 1
                    if self.capture_full:
                        full_events.append({"event": ev_name, "data": ev_data})
                    if ev_name == "final":
                        got_final = True
                    elif ev_name == "done":
                        got_done = True
                        if isinstance(ev_data, dict):
                            done_status = str(ev_data.get("status", "success")).lower()
                        break
                    elif ev_name == "error":
                        error_event_data = ev_data
                        break
            total_ms = (time.monotonic() - t0) * 1000
            if first_event:
                ttfb_ms = total_ms

            decrypted_err: Any = None
            if status == 429 and raw_preview:
                decrypted_err, _ = self._try_decrypt_body(sealed, " ".join(raw_preview))
            rl, reason = classify_rate_limit(
                status, " ".join(raw_preview),
                decrypted=decrypted_err if isinstance(decrypted_err, dict) else None)
            success_ok = got_done and done_status == "success"
            diag = ""
            if not success_ok and not rl:
                if decrypt_error:
                    summary = f"HTTP {status}：{decrypt_error}"
                elif error_event_data is not None:
                    summary = f"HTTP {status}：收到 error 事件 {str(error_event_data)[:150]}"
                elif got_done and done_status == "failed":
                    summary = f"HTTP {status}：收到 done(status=failed) 流终止"
                elif events_by_type:
                    summary = f"HTTP {status}：收到事件 {list(events_by_type.keys())} 后流未到 done"
                elif raw_preview:
                    non_sse_plain, non_sse_decrypt_err = self._try_decrypt_body(
                        sealed, "\n".join(raw_preview))
                    if non_sse_plain is not None:
                        summary = (f"HTTP {status}：非 SSE 响应（已解密）: "
                                   f"{json.dumps(non_sse_plain, ensure_ascii=False)[:300]}")
                    elif non_sse_decrypt_err:
                        summary = f"HTTP {status}：{non_sse_decrypt_err}"
                    else:
                        summary = (f"HTTP {status}：非 SSE 响应体，预览: "
                                   f"{' | '.join(raw_preview)[:200]}")
                else:
                    summary = f"HTTP {status}：空响应，未收到任何数据"
                diag = self._log_failure(summary, wire_body, headers)

            return SseResult(
                worker_id=worker_id, ttfb_ms=ttfb_ms, total_ms=total_ms,
                event_count=sum(events_by_type.values()),
                events_by_type=events_by_type,
                got_final=got_final, got_done=got_done, success=success_ok,
                status=status, rate_limited=rl, limit_reason=reason, error=diag,
                full_response=self._full_response(status, resp_headers, raw_lines, full_events, non_sse_plain, req_desc, req_plaintext),
            )
        except _StreamTotalTimeout:
            total_ms = (time.monotonic() - t0) * 1000
            return SseResult(
                worker_id=worker_id,
                ttfb_ms=ttfb_ms or total_ms, total_ms=total_ms,
                event_count=sum(events_by_type.values()),
                events_by_type=events_by_type,
                got_final=got_final, got_done=got_done, success=False,
                status=status,
                error=self._log_failure(
                    f"单流总时长超上限（{self.max_stream_s:.0f}s，疑似服务端排队心跳致 "
                    f"idle-timeout 失效）", wire_body, headers),
                full_response=self._full_response(status, resp_headers, raw_lines, full_events, request_desc=req_desc, plaintext_body=req_plaintext),
            )
        except asyncio.TimeoutError:
            total_ms = (time.monotonic() - t0) * 1000
            # 区分：到了总时长上限 vs 单纯 idle（无新事件）——含 aiohttp total 触发的场景
            if total_ms >= self.max_stream_s * 1000 * 0.98:
                why = f"单流总时长超上限（{self.max_stream_s:.0f}s，疑似服务端排队未响应/流卡死）"
            else:
                why = f"idle-timeout（{self.idle_timeout}s 无新事件）"
            return SseResult(
                worker_id=worker_id,
                ttfb_ms=ttfb_ms or total_ms, total_ms=total_ms,
                event_count=sum(events_by_type.values()),
                events_by_type=events_by_type,
                got_final=got_final, got_done=got_done, success=False,
                status=status,
                error=self._log_failure(why, wire_body, headers),
                full_response=self._full_response(status, resp_headers, raw_lines, full_events, request_desc=req_desc, plaintext_body=req_plaintext),
            )
        except Exception as e:
            total_ms = (time.monotonic() - t0) * 1000
            return SseResult(
                worker_id=worker_id,
                ttfb_ms=ttfb_ms or total_ms, total_ms=total_ms,
                event_count=sum(events_by_type.values()),
                events_by_type=events_by_type,
                got_final=got_final, got_done=got_done, success=False,
                status=status,
                error=self._log_failure(str(e)[:150], wire_body, headers),
                full_response=self._full_response(status, resp_headers, raw_lines, full_events, request_desc=req_desc, plaintext_body=req_plaintext),
            )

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
                        "avg_ttfb_ms": round(
                            sum(x.ttfb_ms for x in self.results) / self._done_count, 1),
                        "running": True,
                    })

    async def run(self) -> List[SseResult]:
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


def compute_sse_stats(results: List[SseResult], wall_elapsed_s: Optional[float] = None) -> Dict:
    if not results:
        return {"total": 0}

    def pct(vals: list, p: float) -> float:
        if not vals:
            return 0.0
        s = sorted(vals)
        idx = min(int(math.ceil(p / 100 * len(s))) - 1, len(s) - 1)
        return round(s[max(0, idx)], 1)

    success = [r for r in results if r.success]
    final_only = [r for r in results if r.got_final and not r.got_done]
    rate_limited = [r for r in results if r.rate_limited]
    failed = [r for r in results if not r.success and not r.got_final and not r.rate_limited]
    accepted_results = [r for r in results if not r.rate_limited]  # 被接纳（未被 429 挡回）
    accepted = len(accepted_results)

    # TTFB 分位只统计接纳流：429 无 SSE 事件（ttfb 记的是拿到错误体的时间），语义不同，
    # 混进来会污染分位，单独放 rejection_ms 桶。total_ms（流时长）本就只统计 success。
    ttfb_vals = [r.ttfb_ms for r in accepted_results]
    total_vals = [r.total_ms for r in success]
    event_counts = [r.event_count for r in results]

    # 429 拒绝耗时（按 reason=服务端 code 分组；秒拒的 code 耗时应很小，
    # 排队等满超时的 code 耗时应接近服务端排队超时）
    rejection_ms: Dict[str, Any] = {}
    if rate_limited:
        rl_lat = [r.ttfb_ms for r in rate_limited]
        by_reason: Dict[str, list] = {}
        for r in rate_limited:
            by_reason.setdefault(r.limit_reason or "unknown", []).append(r.ttfb_ms)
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

    events_agg: Dict[str, List[int]] = {}
    for r in results:
        for k, v in r.events_by_type.items():
            events_agg.setdefault(k, []).append(v)

    return {
        "total": len(results),
        "success": len(success),
        "final_only": len(final_only),
        "rate_limited": len(rate_limited),
        "failed": len(failed),
        "accepted": accepted,
        "success_rate": round(len(success) / len(results) * 100, 1),
        "accepted_success_rate": (round(len(success) / accepted * 100, 1) if accepted else 0.0),
        "rate_limited_rate": round(len(rate_limited) / len(results) * 100, 1),
        "final_only_rate": round(len(final_only) / len(results) * 100, 1),
        "status_dist": dict(sorted(status_dist.items())),
        "limit_reason_dist": reason_dist,
        "rejection_ms": rejection_ms,
        # ttfb_ms：仅接纳流（剔除 429）的首包时延（含排队）
        "ttfb_ms": {
            "p50": pct(ttfb_vals, 50), "p95": pct(ttfb_vals, 95), "p99": pct(ttfb_vals, 99),
            "mean": round(sum(ttfb_vals) / len(ttfb_vals), 1) if ttfb_vals else 0,
            "max": round(max(ttfb_vals), 1) if ttfb_vals else 0,
        },
        "total_ms": {
            "p50": pct(total_vals, 50), "p95": pct(total_vals, 95), "p99": pct(total_vals, 99),
            "mean": round(sum(total_vals) / len(total_vals), 1) if total_vals else 0,
            "max": round(max(total_vals), 1) if total_vals else 0,
        },
        "event_count": {
            "mean": round(sum(event_counts) / len(event_counts), 1) if event_counts else 0,
            "max": max(event_counts, default=0),
        },
        "events_by_type_avg": {k: round(sum(v) / len(v), 1) for k, v in events_agg.items()},
        "error_msgs": dict(sorted(error_msgs.items(), key=lambda x: -x[1])[:5]),
        "streams_per_min": (round(len(results) / wall_elapsed_s * 60, 1) if wall_elapsed_s else None),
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


def build_sse_report(stats: Dict, target: ApiTarget, concurrency: int, count: int,
                      env: str, ai_advice: str, base_url: str = "", region: str = "",
                      e2ee: bool = False,
                      started_at: Optional[datetime] = None,
                      finished_at: Optional[datetime] = None) -> str:
    t = stats["ttfb_ms"]
    d = stats["total_ms"]
    has_success = bool(stats["success"])
    full_url = (base_url.rstrip("/") + target.path) if base_url else target.path

    lines = [
        "# SSE 流式压测报告", "",
        *_fmt_time_lines(started_at, finished_at),
        f"**测试接口：** {target.name}  ",
        f"**请求地址：** `{target.method} {full_url}`  ",
        f"**环境 / 区域：** {env} / {region or '-'}  ",
        f"**E2EE 加解密：** {'是' if e2ee else '否'}  ",
        f"**并发（同时打开的流数）：** {concurrency}  ",
        f"**总请求数：** {count}  ", "",
        "## 汇总指标", "",
        "| 指标 | 值 |", "| --- | --- |",
        f"| 总请求数 | {stats['total']:,} |",
        f"| 完成率（整体，收到 done） | {stats['success_rate']}% |",
        f"| 接纳完成率（剔除429） | {stats.get('accepted_success_rate', stats['success_rate'])}% |",
        f"| 被限流率（429） | {stats.get('rate_limited_rate', 0)}%（{stats.get('rate_limited', 0)} 个）|",
        f"| 429 原因分布 | {stats.get('limit_reason_dist', {})} |",
        f"| 真实失败数 | {stats.get('failed', 0)} |",
        f"| 半完成率（仅收到 final） | {stats['final_only_rate']}% |",
        f"| HTTP 状态码分布 | {stats.get('status_dist', {})} |",
        f"| TTFB P50（仅接纳流） | {t['p50']} ms |",
        f"| TTFB P95（仅接纳流） | {t['p95']} ms |",
        f"| TTFB P99（仅接纳流） | {t['p99']} ms |",
        f"| TTFB 均值/最大 | {t['mean']} ms / {t['max']} ms |",
        (f"| 端到端流时长 P50（到 done） | {d['p50']/1000:.1f} s |" if has_success
         else "| 端到端流时长 | 无成功样本（0 条到达 done，无法计算） |"),
    ]
    if has_success:
        lines += [
            f"| 端到端流时长 P95（到 done） | {d['p95']/1000:.1f} s |",
            f"| 端到端流时长 P99（到 done） | {d['p99']/1000:.1f} s |",
        ]
    lines += [
        f"| 平均 event 数 | {stats['event_count']['mean']} |", "",
        "## 事件类型平均计数", "",
        "| event | 平均次数 |", "| --- | --- |",
    ]
    for k, v in stats.get("events_by_type_avg", {}).items():
        lines.append(f"| `{k}` | {v} |")

    lines += _fmt_rejection_md(stats.get("rejection_ms", {}))

    if stats.get("error_msgs"):
        lines += ["", "## 失败样本（Top 5，含 HTTP 状态码与响应体预览）", ""]
        for msg, cnt in stats["error_msgs"].items():
            lines.append(f"- `{msg}` × {cnt}")

    lines += ["", "## AI 性能建议", "", ai_advice]
    return "\n".join(lines)


def _fmt_rejection_md(rejection_ms: Dict) -> List[str]:
    """429 拒绝耗时（TTFB 口径，ms）markdown 段落。"""
    if not rejection_ms:
        return []
    lines = ["", "## 429 拒绝耗时（被限流流，与接纳流 TTFB 分开看）", "",
             f"原因为服务端 429 响应体里的 code 字段（解密后取值，未按固定桶分类）；"
             f"秒拒的 code 耗时应很小，排队等满超时的 code 耗时应接近服务端排队超时。"
             f"整体：均值 {rejection_ms['mean']:.0f}ms / 最大 {rejection_ms['max']:.0f}ms", "",
             "| 原因 | 个数 | 均值(ms) | 最大(ms) |", "| --- | --- | --- | --- |"]
    for reason, d in rejection_ms.get("by_reason", {}).items():
        lines.append(f"| {reason} | {d['count']} | {d['mean']:.0f} | {d['max']:.0f} |")
    return lines


def build_sse_stepped_report(per_level, target: ApiTarget, waves: int, env: str,
                              ai_advice: str, base_url: str = "", region: str = "",
                              e2ee: bool = False,
                              started_at: Optional[datetime] = None,
                              finished_at: Optional[datetime] = None) -> str:
    """阶梯并发对比报告。per_level: List[(concurrency, stats)]，每档流数=并发×waves。"""
    full_url = (base_url.rstrip("/") + target.path) if base_url else target.path
    lines = [
        "# SSE 流式 阶梯并发压测报告", "",
        *_fmt_time_lines(started_at, finished_at),
        f"**测试接口：** {target.name}  ",
        f"**请求地址：** `{target.method} {full_url}`  ",
        f"**环境 / 区域：** {env} / {region or '-'}  ",
        f"**E2EE 加解密：** {'是' if e2ee else '否'}  ",
        f"**每档波数：** {waves}（每档流数 = 并发 × {waves}）  ",
        f"**并发档位：** {', '.join(str(c) for c, _ in per_level)}  ", "",
        "> AI 服务端限流（单台）：会议总结 max_concurrency=50、max_queue=200；"
        "2 台均分 → 有效 ~100 处理槽 / 400 队列。观察各档完成率、TTFB/流时长拐点、429 何时出现。",
        "",
        "## 各档位对比 — 成功率 / 429", "",
        "| 并发 | 流数 | 接纳完成率 | 被限流率(429) | 真实失败 | 半完成率 | 429 原因分布 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for c, s in per_level:
        lines.append(
            f"| {c} | {s['total']} | {s.get('accepted_success_rate', s['success_rate'])}% "
            f"| {s.get('rate_limited_rate', 0)}% | {s.get('failed', 0)} "
            f"| {s['final_only_rate']}% | {s.get('limit_reason_dist', {}) or '—'} |")

    lines += ["", "## 各档位对比 — TTFB 首包时延 (ms，仅接纳流，剔除429)", "",
              "| 并发 | P50 | P95 | P99 | 均值 | 最大 |",
              "| --- | --- | --- | --- | --- | --- |"]
    for c, s in per_level:
        t = s["ttfb_ms"]
        if s.get("accepted", 1) == 0:
            lines.append(f"| {c} | 无接纳样本（全被429） | — | — | — | — |")
        else:
            lines.append(f"| {c} | {t['p50']} | {t['p95']} | {t['p99']} | {t['mean']} | {t['max']} |")

    lines += ["", "## 各档位对比 — 端到端流时长 (s，到 done)", "",
              "| 并发 | P50 | P95 | P99 | 均值 | 最大 | 平均event数 |",
              "| --- | --- | --- | --- | --- | --- | --- |"]
    for c, s in per_level:
        d = s["total_ms"]
        ev = s.get("event_count", {}).get("mean", "-")
        if s["success"]:
            lines.append(
                f"| {c} | {d['p50']/1000:.1f} | {d['p95']/1000:.1f} | {d['p99']/1000:.1f} "
                f"| {d['mean']/1000:.1f} | {d['max']/1000:.1f} | {ev} |")
        else:
            lines.append(f"| {c} | 无成功样本 | — | — | — | — | {ev} |")

    # 429 拒绝耗时（各档，TTFB 口径 ms）
    if any(s.get("rejection_ms") for _, s in per_level):
        lines += ["", "## 各档位 429 拒绝耗时 (ms)", "",
                  "| 并发 | 429数 | 拒绝均值 | 拒绝最大 | 按原因 |",
                  "| --- | --- | --- | --- | --- |"]
        for c, s in per_level:
            rj = s.get("rejection_ms") or {}
            if not rj:
                lines.append(f"| {c} | 0 | — | — | — |")
            else:
                by = "；".join(f"{k}:{d['count']}个 均{d['mean']:.0f}ms"
                              for k, d in rj.get("by_reason", {}).items())
                lines.append(f"| {c} | {s.get('rate_limited', 0)} "
                             f"| {rj['mean']:.0f}ms | {rj['max']:.0f}ms | {by} |")

    lines += ["", "## AI 阶梯容量分析（基于完整曲线）", "", ai_advice]
    return "\n".join(lines)


def parse_steps(raw: str) -> list:
    """'25,50,100,200' → [25,50,100,200]；空或非法返回 []。"""
    if not raw or not raw.strip():
        return []
    out = []
    for tok in raw.split(","):
        tok = tok.strip()
        if tok.isdigit() and int(tok) > 0:
            out.append(int(tok))
    return out
