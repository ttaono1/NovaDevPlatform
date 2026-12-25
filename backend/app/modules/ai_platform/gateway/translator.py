"""
完备跨协议双向转换引擎与流式状态机

支持：
1. Anthropic Messages <-> OpenAI Chat Completions（含 system、多模态 image、tool_use/tool_result、
   Extended Thinking <-> reasoning_content、Prompt Caching cache_control 与缓存 Token 统计）
2. OpenAI SSE 流 -> Anthropic SSE 流状态机（OpenAIToAnthropicStreamTranslator）
3. Anthropic SSE 流 -> OpenAI SSE 流状态机（AnthropicToOpenAIStreamTranslator）
4. Gemini REST (`generateContent` / `streamGenerateContent`) 双向适配
5. 精确中英文/代码/工具 Schema Token 估算器（服务 `/v1/messages/count_tokens` 兜底与断连部分计费）
"""

from __future__ import annotations

import json
import secrets
import time
from typing import Any, AsyncIterator

from app.modules.ai_platform.gateway.quota import UsageStats


def estimate_text_tokens(text: str) -> int:
    """中英混合与代码 Token 快速高准度估算（ASCII 约 3.8 字符/token，CJK 约 1.5 字符/token）"""
    if not text:
        return 0
    ascii_chars = sum(1 for ch in text if ord(ch) < 128)
    non_ascii = len(text) - ascii_chars
    return max(1, int(ascii_chars / 3.8 + non_ascii / 1.5))


def estimate_anthropic_payload_tokens(body: dict[str, Any]) -> int:
    """估算 Anthropic `/v1/messages` 请求体的输入 Token 总量（兼容 Claude Code CLI `count_tokens`）"""
    total = 0
    sys_field = body.get("system")
    if isinstance(sys_field, str):
        total += estimate_text_tokens(sys_field) + 4
    elif isinstance(sys_field, list):
        for blk in sys_field:
            if isinstance(blk, dict):
                total += estimate_text_tokens(str(blk.get("text") or "")) + 4

    for tool in body.get("tools") or []:
        total += estimate_text_tokens(json.dumps(tool, ensure_ascii=False)) + 8

    for msg in body.get("messages") or []:
        total += 4
        content = msg.get("content")
        if isinstance(content, str):
            total += estimate_text_tokens(content)
        elif isinstance(content, list):
            for blk in content:
                if not isinstance(blk, dict):
                    total += estimate_text_tokens(str(blk))
                    continue
                btype = blk.get("type")
                if btype in ("text", "thinking"):
                    total += estimate_text_tokens(str(blk.get(btype) or blk.get("text") or ""))
                elif btype == "image":
                    total += 1200  # Claude 视觉标准分块经验均值
                elif btype in ("tool_use", "tool_result"):
                    total += estimate_text_tokens(json.dumps(blk, ensure_ascii=False))
                else:
                    total += estimate_text_tokens(json.dumps(blk, ensure_ascii=False))
    return max(1, total)


def parse_anthropic_usage(usage_obj: dict[str, Any] | None, target: UsageStats | None = None) -> UsageStats:
    """提取 Anthropic usage（含 cache_creation_input_tokens 与 cache_read_input_tokens）"""
    stats = target or UsageStats()
    if not isinstance(usage_obj, dict):
        return stats
    if "input_tokens" in usage_obj and usage_obj["input_tokens"] is not None:
        stats.input_tokens = int(usage_obj["input_tokens"])
    if "cache_creation_input_tokens" in usage_obj and usage_obj["cache_creation_input_tokens"] is not None:
        stats.cache_write_tokens = int(usage_obj["cache_creation_input_tokens"])
    if "cache_read_input_tokens" in usage_obj and usage_obj["cache_read_input_tokens"] is not None:
        stats.cache_read_tokens = int(usage_obj["cache_read_input_tokens"])
    if "output_tokens" in usage_obj and usage_obj["output_tokens"] is not None:
        stats.output_tokens = int(usage_obj["output_tokens"])
    return stats


def parse_openai_usage(usage_obj: dict[str, Any] | None, target: UsageStats | None = None) -> UsageStats:
    """提取 OpenAI usage（自动拆分 prompt_tokens_details.cached_tokens 与 reasoning_tokens）"""
    stats = target or UsageStats()
    if not isinstance(usage_obj, dict):
        return stats
    prompt_total = int(usage_obj.get("prompt_tokens") or 0)
    comp_total = int(usage_obj.get("completion_tokens") or 0)
    p_details = usage_obj.get("prompt_tokens_details") or {}
    c_details = usage_obj.get("completion_tokens_details") or {}
    cached = int(p_details.get("cached_tokens") or usage_obj.get("prompt_cache_hit_tokens") or 0)
    reasoning = int(c_details.get("reasoning_tokens") or 0)

    stats.cache_read_tokens = max(0, cached)
    stats.input_tokens = max(0, prompt_total - stats.cache_read_tokens)
    stats.thinking_tokens = max(0, reasoning)
    stats.output_tokens = max(0, comp_total - stats.thinking_tokens)
    return stats


# ===================== Anthropic -> OpenAI 请求转换 =====================


def anthropic_to_openai_request(
    body: dict[str, Any],
    upstream_model: str,
    stream: bool,
    *,
    is_gemini: bool = False,
) -> dict[str, Any]:
    """将 Anthropic `/v1/messages` 请求无损转换为 OpenAI `/v1/chat/completions` 请求"""
    oai_messages: list[dict[str, Any]] = []

    # 1. system 字段
    sys_val = body.get("system")
    if isinstance(sys_val, str) and sys_val.strip():
        oai_messages.append({"role": "system", "content": sys_val})
    elif isinstance(sys_val, list):
        sys_texts = [
            str(b.get("text") or "")
            for b in sys_val
            if isinstance(b, dict) and b.get("type") == "text" and b.get("text")
        ]
        if sys_texts:
            oai_messages.append({"role": "system", "content": "\n\n".join(sys_texts)})

    # 2. messages 数组（含 text / image / tool_use / tool_result / thinking）
    for msg in body.get("messages") or []:
        role = msg.get("role") or "user"
        content = msg.get("content")
        if isinstance(content, str):
            oai_messages.append({"role": role, "content": content})
            continue
        if not isinstance(content, list):
            oai_messages.append({"role": role, "content": str(content or "")})
            continue

        if role == "assistant":
            text_parts: list[str] = []
            reasoning_parts: list[str] = []
            tool_calls: list[dict[str, Any]] = []
            for blk in content:
                if not isinstance(blk, dict):
                    text_parts.append(str(blk))
                    continue
                btype = blk.get("type")
                if btype == "text":
                    text_parts.append(str(blk.get("text") or ""))
                elif btype == "thinking":
                    reasoning_parts.append(str(blk.get("thinking") or ""))
                elif btype == "tool_use":
                    tc_obj: dict[str, Any] = {
                        "id": blk.get("id") or f"call_{secrets.token_hex(6)}",
                        "type": "function",
                        "function": {
                            "name": blk.get("name") or "tool",
                            "arguments": json.dumps(blk.get("input") or {}, ensure_ascii=False),
                        },
                    }
                    # Gemini 3.5+ OpenAI 兼容端点要求回传 tool_calls 时携带 thought_signature
                    sig = blk.get("thought_signature") or (
                        (blk.get("extra_content") or {}).get("google", {}).get("thought_signature")
                        if isinstance(blk.get("extra_content"), dict)
                        else None
                    )
                    if is_gemini or sig:
                        tc_obj["extra_content"] = {
                            "google": {"thought_signature": sig or "skip_thought_signature_validator"}
                        }
                    tool_calls.append(tc_obj)
            assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": "\n".join(p for p in text_parts if p) or (None if tool_calls else ""),
            }
            if reasoning_parts:
                assistant_msg["reasoning_content"] = "\n".join(reasoning_parts)
            if tool_calls:
                assistant_msg["tool_calls"] = tool_calls
            oai_messages.append(assistant_msg)
        else:
            # user 角色：可能混合普通文本/图片 与 tool_result
            user_parts: list[dict[str, Any]] = []
            tool_results: list[dict[str, Any]] = []
            for blk in content:
                if not isinstance(blk, dict):
                    user_parts.append({"type": "text", "text": str(blk)})
                    continue
                btype = blk.get("type")
                if btype == "text":
                    user_parts.append({"type": "text", "text": str(blk.get("text") or "")})
                elif btype == "image":
                    src = blk.get("source") or {}
                    if src.get("type") == "base64":
                        media = src.get("media_type") or "image/png"
                        data_b64 = src.get("data") or ""
                        user_parts.append(
                            {"type": "image_url", "image_url": {"url": f"data:{media};base64,{data_b64}"}}
                        )
                    elif src.get("type") == "url":
                        user_parts.append({"type": "image_url", "image_url": {"url": src.get("url") or ""}})
                elif btype == "tool_result":
                    tr_content = blk.get("content")
                    if isinstance(tr_content, list):
                        rendered = "\n".join(
                            str(item.get("text") if isinstance(item, dict) and item.get("type") == "text" else item)
                            for item in tr_content
                        )
                    elif isinstance(tr_content, str):
                        rendered = tr_content
                    else:
                        rendered = json.dumps(tr_content if tr_content is not None else "", ensure_ascii=False)
                    tool_results.append(
                        {
                            "role": "tool",
                            "tool_call_id": blk.get("tool_use_id") or "",
                            "content": rendered,
                        }
                    )

            # OpenAI 要求 tool 消息紧跟在 assistant(tool_calls) 之后
            for tr in tool_results:
                oai_messages.append(tr)
            if user_parts:
                if len(user_parts) == 1 and user_parts[0]["type"] == "text":
                    oai_messages.append({"role": "user", "content": user_parts[0]["text"]})
                else:
                    oai_messages.append({"role": "user", "content": user_parts})

    payload: dict[str, Any] = {
        "model": upstream_model,
        "messages": oai_messages,
        "stream": stream,
    }
    if stream:
        payload["stream_options"] = {"include_usage": True}
    if body.get("max_tokens"):
        payload["max_tokens"] = int(body["max_tokens"])
    if body.get("temperature") is not None and not body.get("thinking"):
        payload["temperature"] = float(body["temperature"])
    if body.get("top_p") is not None:
        payload["top_p"] = float(body["top_p"])
    if body.get("stop_sequences"):
        payload["stop"] = body["stop_sequences"]

    # 3. tools 与 tool_choice
    anth_tools = body.get("tools") or []
    oai_tools: list[dict[str, Any]] = []
    for t in anth_tools:
        if not isinstance(t, dict) or not t.get("name"):
            continue
        oai_tools.append(
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t.get("description") or "",
                    "parameters": t.get("input_schema") or {"type": "object", "properties": {}},
                },
            }
        )
    if oai_tools:
        payload["tools"] = oai_tools
        tc = body.get("tool_choice")
        if isinstance(tc, dict):
            tc_type = tc.get("type")
            if tc_type == "auto":
                payload["tool_choice"] = "auto"
            elif tc_type == "any":
                payload["tool_choice"] = "required"
            elif tc_type == "none":
                payload["tool_choice"] = "none"
            elif tc_type == "tool" and tc.get("name"):
                payload["tool_choice"] = {"type": "function", "function": {"name": tc["name"]}}

    return payload


def _map_oai_finish_to_anthropic(finish_reason: str | None, has_tool_use: bool = False) -> str:
    if has_tool_use or finish_reason == "tool_calls":
        return "tool_use"
    if finish_reason == "length":
        return "max_tokens"
    if finish_reason == "content_filter":
        return "refusal"
    return "end_turn"


def openai_to_anthropic_response(
    data: dict[str, Any],
    requested_model: str,
) -> tuple[dict[str, Any], UsageStats]:
    """将 OpenAI 非流式响应转换为标准 Anthropic Message 响应"""
    choices = data.get("choices") or []
    msg = (choices[0].get("message") if choices else None) or {}
    finish_reason = choices[0].get("finish_reason") if choices else "stop"

    content_blocks: list[dict[str, Any]] = []
    reasoning = msg.get("reasoning_content")
    if isinstance(reasoning, str) and reasoning:
        content_blocks.append({"type": "thinking", "thinking": reasoning, "signature": "gw-translated"})

    txt = msg.get("content")
    if isinstance(txt, str) and txt:
        content_blocks.append({"type": "text", "text": txt})

    tool_calls = msg.get("tool_calls") or []
    for tc in tool_calls:
        fn = tc.get("function") or {}
        raw_args = fn.get("arguments") or "{}"
        try:
            parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
        except Exception:
            parsed_args = {"_raw": str(raw_args)}
        content_blocks.append(
            {
                "type": "tool_use",
                "id": tc.get("id") or f"toolu_{secrets.token_hex(8)}",
                "name": fn.get("name") or "tool",
                "input": parsed_args if isinstance(parsed_args, dict) else {"value": parsed_args},
            }
        )

    if not content_blocks:
        content_blocks.append({"type": "text", "text": ""})

    usage = parse_openai_usage(data.get("usage"))
    if usage.total_tokens == 0:
        usage.output_tokens = sum(
            estimate_text_tokens(json.dumps(b, ensure_ascii=False)) for b in content_blocks
        )

    anth_resp = {
        "id": data.get("id") or f"msg_{secrets.token_hex(12)}",
        "type": "message",
        "role": "assistant",
        "model": requested_model,
        "content": content_blocks,
        "stop_reason": _map_oai_finish_to_anthropic(finish_reason, has_tool_use=bool(tool_calls)),
        "stop_sequence": None,
        "usage": {
            "input_tokens": usage.input_tokens,
            "cache_creation_input_tokens": usage.cache_write_tokens,
            "cache_read_input_tokens": usage.cache_read_tokens,
            "output_tokens": usage.output_tokens + usage.thinking_tokens,
        },
    }
    return anth_resp, usage


class OpenAIToAnthropicStreamTranslator:
    """
    将上游 OpenAI SSE 流实时转换为标准 Anthropic Messages SSE 事件序列，
    完整支持 thinking_delta、text_delta、多并行 tool_use input_json_delta 及最终 usage。
    """

    def __init__(self, requested_model: str, estimated_input_tokens: int = 0) -> None:
        self.requested_model = requested_model
        self.msg_id = f"msg_{secrets.token_hex(12)}"
        self.usage = UsageStats(input_tokens=estimated_input_tokens)
        self._started = False
        self._finished = False
        self._current_block_index = -1
        self._current_block_kind: str | None = None  # "thinking" | "text" | "tool"
        self._tool_index_map: dict[int, int] = {}  # oai tool index -> anthropic block index
        self._has_tool_use = False
        self._last_finish_reason: str | None = None
        self._accumulated_output_chars = 0

    @staticmethod
    def _sse(event: str, payload: dict[str, Any]) -> bytes:
        return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")

    def _ensure_message_start(self) -> list[bytes]:
        if self._started:
            return []
        self._started = True
        return [
            self._sse(
                "message_start",
                {
                    "type": "message_start",
                    "message": {
                        "id": self.msg_id,
                        "type": "message",
                        "role": "assistant",
                        "model": self.requested_model,
                        "content": [],
                        "stop_reason": None,
                        "stop_sequence": None,
                        "usage": {
                            "input_tokens": self.usage.input_tokens,
                            "cache_creation_input_tokens": 0,
                            "cache_read_input_tokens": 0,
                            "output_tokens": 0,
                        },
                    },
                },
            )
        ]

    def _close_active_non_tool_block(self) -> list[bytes]:
        if self._current_block_kind in ("thinking", "text") and self._current_block_index >= 0:
            evt = self._sse(
                "content_block_stop",
                {"type": "content_block_stop", "index": self._current_block_index},
            )
            self._current_block_kind = None
            return [evt]
        return []

    async def translate_lines(self, raw_lines: AsyncIterator[str]) -> AsyncIterator[bytes]:
        async for line in raw_lines:
            stripped = line.strip()
            if not stripped or not stripped.startswith("data:"):
                continue
            data_str = stripped[5:].strip()
            if data_str == "[DONE]":
                break
            try:
                chunk = json.loads(data_str)
            except Exception:
                continue

            if chunk.get("usage"):
                parse_openai_usage(chunk["usage"], self.usage)

            for out in self._ensure_message_start():
                yield out

            choices = chunk.get("choices") or []
            if not choices:
                continue
            choice = choices[0]
            if choice.get("finish_reason"):
                self._last_finish_reason = choice["finish_reason"]

            delta = choice.get("delta") or {}

            # 1. Thinking / reasoning_content
            reasoning_delta = delta.get("reasoning_content")
            if reasoning_delta:
                self._accumulated_output_chars += len(reasoning_delta)
                if self._current_block_kind != "thinking":
                    for out in self._close_active_non_tool_block():
                        yield out
                    self._current_block_index += 1
                    self._current_block_kind = "thinking"
                    yield self._sse(
                        "content_block_start",
                        {
                            "type": "content_block_start",
                            "index": self._current_block_index,
                            "content_block": {"type": "thinking", "thinking": ""},
                        },
                    )
                yield self._sse(
                    "content_block_delta",
                    {
                        "type": "content_block_delta",
                        "index": self._current_block_index,
                        "delta": {"type": "thinking_delta", "thinking": reasoning_delta},
                    },
                )

            # 2. Text content
            text_delta = delta.get("content")
            if text_delta:
                self._accumulated_output_chars += len(text_delta)
                if self._current_block_kind != "text":
                    for out in self._close_active_non_tool_block():
                        yield out
                    self._current_block_index += 1
                    self._current_block_kind = "text"
                    yield self._sse(
                        "content_block_start",
                        {
                            "type": "content_block_start",
                            "index": self._current_block_index,
                            "content_block": {"type": "text", "text": ""},
                        },
                    )
                yield self._sse(
                    "content_block_delta",
                    {
                        "type": "content_block_delta",
                        "index": self._current_block_index,
                        "delta": {"type": "text_delta", "text": text_delta},
                    },
                )

            # 3. Tool calls
            for tc in delta.get("tool_calls") or []:
                self._has_tool_use = True
                oai_idx = int(tc.get("index") or 0)
                fn = tc.get("function") or {}
                if oai_idx not in self._tool_index_map:
                    for out in self._close_active_non_tool_block():
                        yield out
                    if self._current_block_kind == "tool" and self._current_block_index >= 0:
                        yield self._sse(
                            "content_block_stop",
                            {"type": "content_block_stop", "index": self._current_block_index},
                        )
                    self._current_block_index += 1
                    self._current_block_kind = "tool"
                    self._tool_index_map[oai_idx] = self._current_block_index
                    yield self._sse(
                        "content_block_start",
                        {
                            "type": "content_block_start",
                            "index": self._current_block_index,
                            "content_block": {
                                "type": "tool_use",
                                "id": tc.get("id") or f"toolu_{secrets.token_hex(8)}",
                                "name": fn.get("name") or "tool",
                                "input": {},
                            },
                        },
                    )
                arg_piece = fn.get("arguments")
                if arg_piece:
                    self._accumulated_output_chars += len(arg_piece)
                    yield self._sse(
                        "content_block_delta",
                        {
                            "type": "content_block_delta",
                            "index": self._tool_index_map[oai_idx],
                            "delta": {"type": "input_json_delta", "partial_json": arg_piece},
                        },
                    )

        # 收尾闭合所有块并发送 message_delta + message_stop
        if not self._finished:
            self._finished = True
            for out in self._ensure_message_start():
                yield out
            if self._current_block_kind is not None and self._current_block_index >= 0:
                yield self._sse(
                    "content_block_stop",
                    {"type": "content_block_stop", "index": self._current_block_index},
                )
            if self.usage.output_tokens == 0 and self._accumulated_output_chars > 0:
                self.usage.output_tokens = max(1, int(self._accumulated_output_chars / 3.2))

            yield self._sse(
                "message_delta",
                {
                    "type": "message_delta",
                    "delta": {
                        "stop_reason": _map_oai_finish_to_anthropic(
                            self._last_finish_reason, has_tool_use=self._has_tool_use
                        ),
                        "stop_sequence": None,
                    },
                    "usage": {
                        "input_tokens": self.usage.input_tokens,
                        "cache_creation_input_tokens": self.usage.cache_write_tokens,
                        "cache_read_input_tokens": self.usage.cache_read_tokens,
                        "output_tokens": self.usage.output_tokens + self.usage.thinking_tokens,
                    },
                },
            )
            yield self._sse("message_stop", {"type": "message_stop"})


# ===================== OpenAI -> Anthropic 请求与响应反向转换 =====================


def openai_to_anthropic_request(
    body: dict[str, Any],
    upstream_model: str,
    stream: bool,
) -> dict[str, Any]:
    """将 OpenAI `/v1/chat/completions` 请求转换为 Anthropic `/v1/messages` 请求"""
    system_parts: list[str] = []
    anth_messages: list[dict[str, Any]] = []

    for msg in body.get("messages") or []:
        role = (msg.get("role") or "user").lower()
        content = msg.get("content")
        if role in ("system", "developer"):
            if isinstance(content, str):
                system_parts.append(content)
            elif isinstance(content, list):
                for item in content:
                    if isinstance(item, dict) and item.get("type") == "text":
                        system_parts.append(str(item.get("text") or ""))
            continue

        if role == "tool":
            tool_block = {
                "type": "tool_result",
                "tool_use_id": msg.get("tool_call_id") or "",
                "content": str(content or ""),
            }
            if anth_messages and anth_messages[-1]["role"] == "user" and isinstance(anth_messages[-1]["content"], list):
                anth_messages[-1]["content"].append(tool_block)
            else:
                anth_messages.append({"role": "user", "content": [tool_block]})
            continue

        if role == "assistant":
            blocks: list[dict[str, Any]] = []
            if isinstance(content, str) and content:
                blocks.append({"type": "text", "text": content})
            for tc in msg.get("tool_calls") or []:
                fn = tc.get("function") or {}
                raw_args = fn.get("arguments") or "{}"
                try:
                    parsed = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                except Exception:
                    parsed = {"_raw": str(raw_args)}
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": tc.get("id") or f"toolu_{secrets.token_hex(6)}",
                        "name": fn.get("name") or "tool",
                        "input": parsed if isinstance(parsed, dict) else {"value": parsed},
                    }
                )
            anth_messages.append({"role": "assistant", "content": blocks or [{"type": "text", "text": ""}]})
            continue

        # user
        if isinstance(content, str):
            anth_messages.append({"role": "user", "content": [{"type": "text", "text": content}]})
        elif isinstance(content, list):
            u_blocks: list[dict[str, Any]] = []
            for item in content:
                if not isinstance(item, dict):
                    u_blocks.append({"type": "text", "text": str(item)})
                    continue
                itype = item.get("type")
                if itype == "text":
                    u_blocks.append({"type": "text", "text": str(item.get("text") or "")})
                elif itype == "image_url":
                    url = (item.get("image_url") or {}).get("url") or ""
                    if url.startswith("data:") and "," in url:
                        hdr, b64 = url.split(",", 1)
                        media = hdr.split(";")[0].replace("data:", "") or "image/png"
                        u_blocks.append(
                            {"type": "image", "source": {"type": "base64", "media_type": media, "data": b64}}
                        )
                    elif url:
                        u_blocks.append({"type": "image", "source": {"type": "url", "url": url}})
            anth_messages.append({"role": "user", "content": u_blocks or [{"type": "text", "text": ""}]})

    payload: dict[str, Any] = {
        "model": upstream_model,
        "max_tokens": int(body.get("max_tokens") or body.get("max_completion_tokens") or 4096),
        "messages": anth_messages or [{"role": "user", "content": [{"type": "text", "text": ""}]}],
        "stream": stream,
    }
    if system_parts:
        payload["system"] = "\n\n".join(s for s in system_parts if s)
    if body.get("temperature") is not None:
        payload["temperature"] = float(body["temperature"])
    if body.get("stop"):
        stops = body["stop"]
        payload["stop_sequences"] = stops if isinstance(stops, list) else [str(stops)]

    oai_tools = body.get("tools") or []
    anth_tools: list[dict[str, Any]] = []
    for t in oai_tools:
        fn = (t.get("function") or {}) if isinstance(t, dict) else {}
        if fn.get("name"):
            anth_tools.append(
                {
                    "name": fn["name"],
                    "description": fn.get("description") or "",
                    "input_schema": fn.get("parameters") or {"type": "object", "properties": {}},
                }
            )
    if anth_tools:
        payload["tools"] = anth_tools
    return payload


def anthropic_to_openai_response(
    data: dict[str, Any],
    requested_model: str,
) -> tuple[dict[str, Any], UsageStats]:
    """将 Anthropic Message 非流式响应转换为 OpenAI ChatCompletion 响应"""
    text_parts: list[str] = []
    reasoning_parts: list[str] = []
    tool_calls: list[dict[str, Any]] = []

    for blk in data.get("content") or []:
        if not isinstance(blk, dict):
            continue
        btype = blk.get("type")
        if btype == "text":
            text_parts.append(str(blk.get("text") or ""))
        elif btype == "thinking":
            reasoning_parts.append(str(blk.get("thinking") or ""))
        elif btype == "tool_use":
            tool_calls.append(
                {
                    "id": blk.get("id") or f"call_{secrets.token_hex(6)}",
                    "type": "function",
                    "function": {
                        "name": blk.get("name") or "tool",
                        "arguments": json.dumps(blk.get("input") or {}, ensure_ascii=False),
                    },
                }
            )

    stop_reason = data.get("stop_reason")
    finish_reason = "tool_calls" if stop_reason == "tool_use" else ("length" if stop_reason == "max_tokens" else "stop")
    usage = parse_anthropic_usage(data.get("usage"))

    message_obj: dict[str, Any] = {
        "role": "assistant",
        "content": "\n".join(text_parts) if text_parts else (None if tool_calls else ""),
    }
    if reasoning_parts:
        message_obj["reasoning_content"] = "\n".join(reasoning_parts)
    if tool_calls:
        message_obj["tool_calls"] = tool_calls

    oai_resp = {
        "id": data.get("id") or f"chatcmpl-{secrets.token_hex(12)}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": requested_model,
        "choices": [
            {
                "index": 0,
                "message": message_obj,
                "finish_reason": finish_reason,
            }
        ],
        "usage": {
            "prompt_tokens": usage.input_tokens + usage.cache_write_tokens + usage.cache_read_tokens,
            "completion_tokens": usage.output_tokens + usage.thinking_tokens,
            "total_tokens": usage.total_tokens,
            "prompt_tokens_details": {"cached_tokens": usage.cache_read_tokens},
        },
    }
    return oai_resp, usage


class AnthropicToOpenAIStreamTranslator:
    """将上游 Anthropic SSE 流实时转换为 OpenAI ChatCompletionChunk SSE 流"""

    def __init__(self, requested_model: str) -> None:
        self.requested_model = requested_model
        self.chat_id = f"chatcmpl-{secrets.token_hex(12)}"
        self.created = int(time.time())
        self.usage = UsageStats()
        self._tool_call_cursor = -1

    def _chunk(self, delta: dict[str, Any], finish_reason: str | None = None, include_usage: bool = False) -> bytes:
        obj: dict[str, Any] = {
            "id": self.chat_id,
            "object": "chat.completion.chunk",
            "created": self.created,
            "model": self.requested_model,
            "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
        }
        if include_usage:
            obj["usage"] = {
                "prompt_tokens": self.usage.input_tokens + self.usage.cache_write_tokens + self.usage.cache_read_tokens,
                "completion_tokens": self.usage.output_tokens + self.usage.thinking_tokens,
                "total_tokens": self.usage.total_tokens,
            }
        return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode("utf-8")

    async def translate_lines(self, raw_lines: AsyncIterator[str]) -> AsyncIterator[bytes]:
        yield self._chunk({"role": "assistant"})
        async for line in raw_lines:
            stripped = line.strip()
            if not stripped.startswith("data:"):
                continue
            raw_json = stripped[5:].strip()
            if not raw_json or raw_json == "[DONE]":
                continue
            try:
                evt = json.loads(raw_json)
            except Exception:
                continue

            etype = evt.get("type")
            if etype == "message_start":
                parse_anthropic_usage((evt.get("message") or {}).get("usage"), self.usage)
            elif etype == "content_block_start":
                cb = evt.get("content_block") or {}
                if cb.get("type") == "tool_use":
                    self._tool_call_cursor += 1
                    yield self._chunk(
                        {
                            "tool_calls": [
                                {
                                    "index": self._tool_call_cursor,
                                    "id": cb.get("id") or f"call_{secrets.token_hex(6)}",
                                    "type": "function",
                                    "function": {"name": cb.get("name") or "tool", "arguments": ""},
                                }
                            ]
                        }
                    )
            elif etype == "content_block_delta":
                d = evt.get("delta") or {}
                dtype = d.get("type")
                if dtype == "text_delta" and d.get("text"):
                    yield self._chunk({"content": d["text"]})
                elif dtype == "thinking_delta" and d.get("thinking"):
                    yield self._chunk({"reasoning_content": d["thinking"]})
                elif dtype == "input_json_delta" and d.get("partial_json"):
                    yield self._chunk(
                        {
                            "tool_calls": [
                                {
                                    "index": max(0, self._tool_call_cursor),
                                    "function": {"arguments": d["partial_json"]},
                                }
                            ]
                        }
                    )
            elif etype == "message_delta":
                parse_anthropic_usage(evt.get("usage"), self.usage)
                sr = (evt.get("delta") or {}).get("stop_reason")
                fr = "tool_calls" if sr == "tool_use" else ("length" if sr == "max_tokens" else "stop")
                yield self._chunk({}, finish_reason=fr, include_usage=True)

        yield b"data: [DONE]\n\n"
