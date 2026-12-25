"""
多态执行器模块 (Protocol Runners)

实现基于 step_type 的多态执行器，处理 HTTP/MQTT/WAIT 等协议。

================================================================================
【设计说明】多态执行器架构
================================================================================

核心设计：
1. BaseRunner: 抽象基类，定义执行器接口
2. HttpRunner: HTTP/HTTPS 请求执行器
3. MqttRunner: MQTT 协议执行器（含连接池、发布、订阅等待）
4. WaitRunner: 通用等待执行器
5. ScriptRunner: 脚本执行器

执行流程：
1. 根据 step_type 选择对应的 Runner
2. Runner.execute(step_config, context) 执行步骤
3. 返回 StepResult（状态、响应、耗时等）

MQTT 难点解决：
- 使用全局 MQTT Client Pool 复用连接
- 通过 asyncio.Future 实现"发布 -> 等待回包"的同步化逻辑
- 订阅消息通过 JSONPath 匹配条件触发 Future 完成

================================================================================
"""

import asyncio
import json
import ssl
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable
from urllib.parse import urlparse
from uuid import uuid4

import httpx

from app.core.executor.context import ExecutionContext, apply_extractors


class StepStatus(str, Enum):
    """步骤执行状态"""
    PENDING = "pending"
    RUNNING = "running"
    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"
    ERROR = "error"


@dataclass
class StepResult:
    """
    步骤执行结果
    
    Attributes:
        status: 执行状态
        duration_ms: 执行耗时（毫秒）
        response_data: 响应数据（body, headers, status_code 等）
        request_data: 实际请求数据
        extracted_vars: 提取的变量
        assertions_result: 断言结果
        error_message: 错误信息
        step_id: 关联的步骤 ID
        step_name: 步骤名称
        step_type: 步骤类型
    """
    status: StepStatus = StepStatus.PENDING
    duration_ms: int = 0
    response_data: dict[str, Any] = field(default_factory=dict)
    request_data: dict[str, Any] = field(default_factory=dict)
    extracted_vars: dict[str, Any] = field(default_factory=dict)
    assertions_result: list[dict] = field(default_factory=list)
    error_message: str | None = None
    step_id: str | None = None
    step_name: str | None = None
    step_type: str | None = None


# ============== 抽象基类 ==============

class BaseRunner(ABC):
    """
    执行器抽象基类
    
    所有协议执行器都应继承此类：
    - HttpRunner: HTTP/HTTPS
    - MqttRunner: MQTT
    - WaitRunner: 等待
    - ScriptRunner: 脚本
    """
    
    @abstractmethod
    async def execute(
        self,
        step_config: dict[str, Any],
        context: ExecutionContext,
        extractors: list[dict] | None = None,
        assertions: list[dict] | None = None,
        log_callback: Callable | None = None,
    ) -> StepResult:
        """
        执行步骤
        
        Args:
            step_config: 步骤配置（对应 TestStep.step_config）
            context: 执行上下文
            extractors: 变量提取器配置
            assertions: 断言配置
        
        Returns:
            StepResult: 执行结果
        """
        pass
    
    def _run_assertions(
        self,
        assertions: list[dict],
        response_data: dict[str, Any],
    ) -> tuple[bool, list[dict]]:
        """
        运行断言
        
        Returns:
            (all_passed, assertion_results)
        """
        from app.core.executor.context import VariableExtractor
        
        if not assertions:
            return True, []
        
        extractor = VariableExtractor()
        results = []
        all_passed = True
        
        OP_NORMALIZE = {
            "==": "eq", "equals": "eq", "eq": "eq",
            "!=": "ne", "not_equals": "ne", "ne": "ne",
            ">": "gt", "gt": "gt",
            "<": "lt", "lt": "lt",
            ">=": "gte", "gte": "gte",
            "<=": "lte", "lte": "lte",
            "is_null": "is_null",
            "not_null": "not_null", "is_not_null": "not_null",
            "is_empty": "is_empty",
            "exists": "exists", "not_exists": "not_exists",
            "contains": "contains", "not_contains": "not_contains",
            "regex": "regex",
        }

        for assertion in assertions:
            assertion_type = assertion.get("assertion_type", assertion.get("type", assertion.get("field")))
            expected = assertion.get("expected")
            raw_operator = assertion.get("operator", "eq")
            operator = OP_NORMALIZE.get(str(raw_operator).strip().lower() if raw_operator is not None else "eq", raw_operator or "eq")
            path = assertion.get("path") or assertion.get("field")
            
            actual = None
            passed = False
            
            try:
                if assertion_type == "status_code":
                    actual = response_data.get("status_code")
                    passed = self._compare(actual, expected, operator)
                
                elif assertion_type == "jsonpath" or (isinstance(assertion_type, str) and assertion_type.startswith("$.")):
                    body = response_data.get("body", {})
                    matched, actual = extractor.extract_jsonpath_with_match(body, path)
                    # 字段存在性/为null/为空 断言:expected 不参与,按"路径是否命中 + 值是否为 null/空"判断
                    if operator in ("exists", "not_exists", "is_null", "not_null", "is_empty"):
                        passed = {
                            "exists": matched,
                            "not_exists": not matched,
                            "is_null": matched and actual is None,
                            "not_null": matched and actual is not None,
                            "is_empty": (actual == "" or actual is None or actual == [] or actual == {}),
                        }[operator]
                    else:
                        passed = self._compare(actual, expected, operator)
                
                elif assertion_type == "contains":
                    body = response_data.get("body", {})
                    actual = extractor.extract_jsonpath(body, path) if path else body
                    passed = expected in str(actual)
                
                elif assertion_type == "regex":
                    body = response_data.get("body", "")
                    if isinstance(body, dict):
                        body = json.dumps(body)
                    match = extractor.extract_regex(str(body), expected)
                    passed = match is not None
                    actual = match
                
            except Exception as e:
                passed = False
                actual = str(e)
            
            if not passed:
                all_passed = False
            
            results.append({
                "type": assertion_type,
                "field": path,
                "path": path,
                "operator": operator,
                "expected": expected,
                "actual": actual,
                "passed": passed,
            })
        
        return all_passed, results
    
    def _compare(self, actual: Any, expected: Any, operator: str) -> bool:
        """比较操作"""
        # 兼容老数据与用户手输: 无论操作符是 eq/ne/==/!=，只要期望值是 "null" / "None"，统一归一成 None
        if operator in ("eq", "ne", "==", "!=", "equals", "not_equals") and isinstance(expected, str):
            s = expected.strip().lower()
            if s in ("null", "none"):
                expected = None
            elif expected in ('""', "''"):
                # 兼容用户在输入框手敲了双引号或单引号来表示空串
                expected = ""

        # 为空判断
        if operator == "is_empty":
            return actual == "" or actual is None or actual == [] or actual == {}

        # 类型转换尝试
        if isinstance(actual, (int, float)) and isinstance(expected, str):
            try:
                expected = type(actual)(expected)
            except (ValueError, TypeError):
                pass
        
        # 布尔值处理
        if isinstance(actual, bool) and isinstance(expected, str):
            if expected.lower() == "true": expected = True
            elif expected.lower() == "false": expected = False

        try:
            if operator in ("eq", "==", "equals"):
                return actual == expected
            elif operator in ("ne", "!=", "not_equals"):
                return actual != expected
            elif operator in ("gt", ">"):
                return actual > expected
            elif operator in ("lt", "<"):
                return actual < expected
            elif operator in ("gte", ">="):
                return actual >= expected
            elif operator in ("lte", "<="):
                return actual <= expected
            elif operator == "contains":
                return expected in str(actual)
            elif operator == "not_contains":
                return expected not in str(actual)
            else:
                return actual == expected
        except Exception:
            return False


# ============== HTTP 执行器 ==============

class HttpRunner(BaseRunner):
    """
    HTTP/HTTPS 请求执行器
    
    基于 httpx 实现，支持：
    - GET/POST/PUT/DELETE/PATCH 等方法
    - Header/Body 变量替换
    - 响应时间记录
    - 变量提取与断言
    
    Example:
        ```python
        runner = HttpRunner()
        result = await runner.execute(
            step_config={
                "method": "POST",
                "url": "https://api.example.com/login",
                "headers": {"Content-Type": "application/json"},
                "body": {"username": "{{username}}", "password": "{{password}}"},
            },
            context=ctx,
        )
        ```
    """
    
    def __init__(self, client: httpx.AsyncClient | None = None):
        self._clients: dict[bool, httpx.AsyncClient] = {}
        if client:
            self._clients[True] = client
        self._own_client = client is None
    
    async def _get_client(self, verify: bool = True) -> httpx.AsyncClient:
        if verify not in self._clients:
            self._clients[verify] = httpx.AsyncClient(timeout=60.0, verify=verify)
        return self._clients[verify]
    
    async def close(self) -> None:
        if self._own_client:
            for client in self._clients.values():
                await client.aclose()
            self._clients.clear()
    
    async def execute(
        self,
        step_config: dict[str, Any],
        context: ExecutionContext,
        extractors: list[dict] | None = None,
        assertions: list[dict] | None = None,
        log_callback: Callable | None = None,
    ) -> StepResult:
        result = StepResult(status=StepStatus.RUNNING)
        start_time = time.perf_counter()
        
        try:
            # 提取配置
            method = step_config.get("method", "GET").upper()
            url = context.substitute(step_config.get("url", ""))
            if isinstance(url, str) and url.startswith("/"):
                base_url = (
                    context.get("base_url")
                    or context.get("BASE_URL")
                    or context.get("domain")
                    or context.get("host")
                    or context.get("api_base_url")
                    or ""
                )
                if isinstance(base_url, str) and base_url.strip():
                    url = base_url.strip().rstrip("/") + url
            headers = step_config.get("headers", {})
            params = step_config.get("params", {})
            body = step_config.get("body")
            body_type = step_config.get("body_type", "json")
            body_files = step_config.get("body_files") or []  # [{field_name, file_id}],body_type='multipart'时用
            timeout = step_config.get("timeout", 30)
            verify_ssl = step_config.get("verify_ssl", True)
            is_stream = step_config.get("is_stream", False)

            # 变量替换
            if headers:
                headers = context.substitute_dict(headers)
            if params:
                params = context.substitute_dict(params)
            if body and isinstance(body, dict):
                body = context.substitute_dict(body)
            elif body and isinstance(body, str):
                body = context.substitute(body)

            # 变量替换后立即写入 request_data，确保后续读文件 / 建客户端 / 请求发送任何环节异常时，
            # 前端 Console 依然能看到变量替换后的真实 URL / Headers / Params / Body（而非原始 {{变量}}）
            result.request_data = {
                "method": method,
                "url": url,
                "headers": headers,
                "params": params,
                "body": body,
                "body_type": body_type,
                "body_files": [],
                "timeout": timeout,
            }

            # multipart 文件字段:按 file_id 在运行时查库读字节——跟 MqttClientWrapper.connect()
            # 按 ca_cert_id/client_cert_id 查 Certificate 表解析证书是同一个模式(见本文件
            # ~800行),不是新发明一套"执行器碰数据库"的做法。惰性 import,不在模块顶部引入,
            # 避免这个执行器模块被加载时就产生硬DB依赖。
            resolved_files: dict[str, tuple[str, bytes, str]] = {}
            file_meta_for_log: list[dict[str, str]] = []
            if body_type == "multipart" and body_files:
                from app.core.database import async_session_factory
                from app.models.test_file import TestFile
                from sqlalchemy import select as _select

                async with async_session_factory() as _db:
                    file_ids = [f["file_id"] for f in body_files if f.get("file_id")]
                    _result = await _db.execute(_select(TestFile).where(TestFile.id.in_(file_ids)))
                    file_map = {str(tf.id): tf for tf in _result.scalars().all()}
                import os as _os
                for f in body_files:
                    tf = file_map.get(f.get("file_id"))
                    field_name = f.get("field_name")
                    if not tf or not field_name:
                        continue
                    if not (tf.file_path and _os.path.exists(tf.file_path)):
                        continue
                    with open(tf.file_path, "rb") as fh:
                        resolved_files[field_name] = (tf.filename, fh.read(), tf.content_type or "application/octet-stream")
                    file_meta_for_log.append({"field_name": field_name, "filename": tf.filename})

            if file_meta_for_log:
                result.request_data["body_files"] = file_meta_for_log

            # 构建请求
            client = await self._get_client(verify=verify_ssl)
            request_kwargs: dict[str, Any] = {
                "method": method,
                "url": url,
                "headers": headers,
                "timeout": timeout,
            }
            if params:
                request_kwargs["params"] = params

            # 设置请求体
            if body_type == "multipart" and method in ("POST", "PUT", "PATCH"):
                # httpx 用 files= / data= 发送 multipart 时会自己生成带 boundary 的 Content-Type，
                # 若接口配置里残留了手写的 Content-Type（如 application/json 或不带 boundary 的 multipart/form-data），
                # 必须先剔除，否则会覆盖 httpx 的 boundary 导致服务端解析文件失败。
                for ct_key in [k for k in headers.keys() if k.lower() == "content-type"]:
                    headers.pop(ct_key, None)
                if resolved_files:
                    request_kwargs["files"] = resolved_files
                if isinstance(body, dict) and body:
                    request_kwargs["data"] = body
            elif body and method in ("POST", "PUT", "PATCH"):
                if body_type == "json":
                    if isinstance(body, str):
                        # 如果是字符串，保持原样发送以确保签名一致性
                        request_kwargs["content"] = body
                        # 确保有 Content-Type
                        if "Content-Type" not in headers and "content-type" not in headers:
                            headers["Content-Type"] = "application/json"
                    else:
                        request_kwargs["json"] = body
                elif body_type == "form":
                    if isinstance(body, str):
                        try:
                            request_kwargs["data"] = json.loads(body)
                        except json.JSONDecodeError:
                            request_kwargs["data"] = body
                    else:
                        request_kwargs["data"] = body
                else:
                    request_kwargs["content"] = str(body)
            
            # 发送请求
            print(f"DEBUG: httpx request_kwargs: {request_kwargs}")
            if "content" in request_kwargs and isinstance(request_kwargs["content"], str):
                print(f"DEBUG: httpx content bytes: {repr(request_kwargs['content'].encode('utf-8'))}")

            if is_stream:
                # 流式响应(SSE/Stream)：逐块读取，收到第一块时记录 TTFB，读完记录总耗时(TTC)
                # 与出字速度(近似用字符数/秒)，供压测报告的流式接口指标使用
                ttfb_ms: int | None = None
                chunks: list[str] = []
                total_chars = 0
                async with client.stream(**request_kwargs) as response:
                    async for chunk in response.aiter_text():
                        if ttfb_ms is None:
                            ttfb_ms = int((time.perf_counter() - start_time) * 1000)
                        total_chars += len(chunk)
                        chunks.append(chunk)
                    response_status = response.status_code
                    response_headers = dict(response.headers)
                    response_url = str(response.url)

                full_text = "".join(chunks)
                ttc_ms = int((time.perf_counter() - start_time) * 1000)
                gen_ms = ttc_ms - (ttfb_ms or 0)
                token_speed = round(total_chars / (gen_ms / 1000), 2) if gen_ms > 0 else 0.0

                result.response_data = {
                    "status_code": response_status,
                    "headers": response_headers,
                    "body": full_text,
                    "text": full_text,
                    "json": None,
                    "url": response_url,
                    "ttfb_ms": ttfb_ms if ttfb_ms is not None else ttc_ms,
                    "ttc_ms": ttc_ms,
                    "token_speed": token_speed,
                }
                response_status_code = response_status
            else:
                response = await client.request(**request_kwargs)

                # 解析响应
                try:
                    response_body = response.json()
                except Exception:
                    response_body = response.text

                response_headers = dict(response.headers)

                result.response_data = {
                    "status_code": response.status_code,
                    "headers": response_headers,
                    "body": response_body,
                    "text": response.text,
                    "json": response_body if isinstance(response_body, (dict, list)) else None,
                    "url": str(response.url),
                }
                response_status_code = response.status_code

            # 变量提取
            if extractors:
                result.extracted_vars = apply_extractors(
                    context, extractors, result.response_data, scope="extracted"
                )
            
            # 断言
            if assertions:
                all_passed, assertion_results = self._run_assertions(
                    assertions, result.response_data
                )
                result.assertions_result = assertion_results
                result.status = StepStatus.PASSED if all_passed else StepStatus.FAILED
            else:
                # 无断言时，2xx 视为成功
                result.status = (
                    StepStatus.PASSED
                    if 200 <= response_status_code < 300
                    else StepStatus.FAILED
                )
        
        except httpx.TimeoutException as e:
            result.status = StepStatus.ERROR
            result.error_message = f"请求超时: {e}"
        except httpx.RequestError as e:
            result.status = StepStatus.ERROR
            result.error_message = f"请求错误: {e}"
        except Exception as e:
            result.status = StepStatus.ERROR
            result.error_message = f"未知错误: {e}"
        finally:
            result.duration_ms = int((time.perf_counter() - start_time) * 1000)
        
        return result


# ============== MQTT 执行器 ==============

@dataclass
class MqttMessage:
    """MQTT 消息"""
    topic: str
    payload: Any
    qos: int = 0
    retain: bool = False


def _parse_mqtt_payload(raw: bytes) -> Any:
    """
    健壮的 MQTT Payload 解析器
    1. 尝试 UTF-8 解码 -> 替换 null 字符 -> JSON 解析
    2. 回退为原始字符串 (并替换 null 字符)
    3. 若均失败则返回 HEX 字符串
    """
    try:
        text = raw.decode("utf-8", errors="replace")
        # 替换 PostgreSQL 不支持的 null 字符 (\x00)，防止数据库写入失败
        text = text.replace("\x00", " ")
        try:
            return json.loads(text)
        except (json.JSONDecodeError, ValueError):
            return text
    except Exception:
        return raw.hex()



class MqttClientPool:
    """
    MQTT 客户端连接池

    **复用规则**：broker + client_id 相同 → 复用连接

    特性：
    - 使用 gmqtt 实现真实异步 MQTT 连接
    - 支持每个 topic 维护消息缓冲区（防漏消息）
    - 支持多 WebSocket 调试会话的消息广播
    """

    def __init__(self):
        self._clients: dict[str, Any] = {}
        # pattern -> [{future, condition}]
        self._pending_waits: dict[str, list[dict]] = {}
        # pattern -> deque[MqttMessage]  消息预暂存缓冲区（防时序丢失）
        self._message_buffer: dict[str, list[MqttMessage]] = {}
        # 调试 WebSocket 推送回调列表 session_key -> list[Callable]
        self._ws_callbacks: dict[str, list[Callable]] = {}

    def _get_connection_key(
        self,
        broker: str,
        client_id: str | None = None,
        certificate_id: str | None = None,
    ) -> str:
        """生成连接池 key"""
        return f"{broker}|{client_id or 'default'}|{certificate_id or 'none'}"

    async def get_client(
        self,
        broker: str,
        client_id: str | None = None,
        username: str | None = None,
        password: str | None = None,
        certificate_id: str | None = None,
        tls_config: dict | None = None,
    ) -> "MqttClientWrapper":
        """
        获取或创建 MQTT 客户端

        Args:
            broker: MQTT Broker 地址 (e.g., "mqtt://broker.example.com:1883")
            client_id: 客户端 ID
            username: 用户名
            password: 密码
            certificate_id: 旧版单证书 ID（向后兼容，不推荐使用）
            tls_config: TLS/mTLS 配置字典，包含 ca_cert_id/client_cert_id/client_key_id/insecure

        Returns:
            MqttClientWrapper 包装器
        """
        key = self._get_connection_key(broker, client_id, str(tls_config))

        if key not in self._clients:
            wrapper = MqttClientWrapper(
                pool=self,
                broker=broker,
                client_id=client_id or f"ai-testops-{uuid4().hex[:8]}",
                username=username,
                password=password,
                tls_config=tls_config or {},
            )
            await wrapper.connect()
            self._clients[key] = wrapper
        else:
            # 复用连接前先检查连接状态，若已断开则重连
            wrapper = self._clients[key]
            if not wrapper.is_connected:
                await wrapper.connect()

        return self._clients[key]

    def register_ws_callback(self, session_key: str, callback: Callable) -> None:
        """注册 WebSocket 调试会话的消息广播回调"""
        if session_key not in self._ws_callbacks:
            self._ws_callbacks[session_key] = []
        self._ws_callbacks[session_key].append(callback)

    def unregister_ws_callback(self, session_key: str) -> None:
        """移除 WebSocket 调试会话的回调"""
        self._ws_callbacks.pop(session_key, None)

    def register_wait(
        self,
        topic_pattern: str,
        future: asyncio.Future,
        match_condition: dict | None = None,
    ) -> None:
        """注册等待 Future，先检查消息缓冲区是否已有可用消息"""
        # 先检查缓冲区中是否已有匹配消息（防时序丢失）
        buffered = self._message_buffer.get(topic_pattern, [])
        for msg in buffered[:]:
            if match_condition is None or self._check_condition(msg.payload, match_condition):
                if not future.done():
                    future.set_result(msg)
                    buffered.remove(msg)
                return

        if topic_pattern not in self._pending_waits:
            self._pending_waits[topic_pattern] = []
        self._pending_waits[topic_pattern].append({
            "future": future,
            "condition": match_condition,
        })

    def on_message(self, topic: str, payload: Any) -> None:
        """
        统一消息入口，由 MqttClientWrapper 回调触发

        处理优先级：
        1. 通知所有已注册 asyncio.Future（场景执行等待）
        2. 广播到所有 WebSocket 调试会话
        3. 若无任何消费者，写入缓冲区（供后续 register_wait 消费）
        """
        print(f"[MQTT] Received message on topic {topic}: {payload}")
        msg_obj = MqttMessage(topic=topic, payload=payload)
        consumed_by_waiter = False

        # 1. 通知场景执行等待的 Future
        for pattern, waiters in list(self._pending_waits.items()):
            if self._topic_matches(topic, pattern):
                for waiter in waiters[:]:
                    if waiter["future"].done():
                        continue
                    condition = waiter["condition"]
                    if condition is None or self._check_condition(payload, condition):
                        waiter["future"].set_result(msg_obj)
                        waiters.remove(waiter)
                        consumed_by_waiter = True

        # 2. 广播到 WebSocket 调试会话（不阻塞）
        loop = None
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            pass
        if loop and self._ws_callbacks:
            for callbacks in self._ws_callbacks.values():
                for cb in callbacks:
                    try:
                        loop.call_soon_threadsafe(lambda c=cb, m=msg_obj: asyncio.ensure_future(c(m)))
                    except Exception:
                        pass

        # 3. 未被任何等待者消费时，写入缓冲区（最多保留 50 条/topic）
        if not consumed_by_waiter:
            if topic not in self._message_buffer:
                self._message_buffer[topic] = []
            self._message_buffer[topic].append(msg_obj)
            if len(self._message_buffer[topic]) > 50:
                self._message_buffer[topic].pop(0)

    def _topic_matches(self, topic: str, pattern: str) -> bool:
        """
        检查 topic 是否匹配 pattern
        支持 MQTT 通配符：+ (单层) 和 # (多层)
        """
        topic_parts = topic.split("/")
        pattern_parts = pattern.split("/")

        for i, p in enumerate(pattern_parts):
            if p == "#":
                return True
            if i >= len(topic_parts):
                return False
            if p != "+" and p != topic_parts[i]:
                return False

        return len(topic_parts) == len(pattern_parts)

    def _check_condition(self, payload: Any, condition: dict) -> bool:
        """
        检查 payload 是否满足匹配条件
        condition 格式：{"$.path": "expected_value"}
        """
        from app.core.executor.context import VariableExtractor

        if not condition:
            return True

        extractor = VariableExtractor()

        for path, expected in condition.items():
            actual = extractor.extract_jsonpath(payload, path)
            if str(actual) != str(expected):
                return False

        return True

    async def close_all(self) -> None:
        """关闭所有连接"""
        for wrapper in self._clients.values():
            try:
                await wrapper.disconnect()
            except Exception:
                pass
        self._clients.clear()
        self._pending_waits.clear()
        self._message_buffer.clear()


class MqttClientWrapper:
    """
    MQTT 客户端包装器（基于 gmqtt 真实实现）

    特性：
    - 支持 mqtt:// (1883) 和 mqtts:// (8883 TLS) 协议
    - 用户名/密码认证
    - 自动重连（gmqtt 内置机制）
    - 消息回调交由连接池统一处理
    """

    def __init__(
        self,
        pool: MqttClientPool,
        broker: str,
        client_id: str,
        username: str | None = None,
        password: str | None = None,
        tls_config: dict | None = None,
        status_callback: Callable[[bool, str], Any] | None = None,
    ):
        """
        Args:
            pool: 归属的连接池
            broker: Broker 地址，支持 mqtt:// / mqtts://
            client_id: 客户端 ID
            username: 用户名（可选）
            password: 密码（可选）
            tls_config: TLS/mTLS 配置字典，包含如下字段：
              - ca_cert_id:     CA 根证书 ID（验证服务端）
              - client_cert_id: 客户端证书 ID（双向认证）
              - client_key_id:  客户端私阥 ID（双向认证）
              - insecure:       True 则跳过服务端证书验证（自签名环境）
        """
        self._pool = pool
        self._broker = broker
        self._client_id = client_id
        self._username = username
        self._password = password
        self._tls_config: dict = tls_config or {}
        self._status_callback = status_callback
        self._connect_future: asyncio.Future | None = None
        self._connected = False
        self._subscriptions: set[str] = set()
        self._gmqtt_client: Any = None  # gmqtt.Client

    @property
    def is_connected(self) -> bool:
        return self._connected

    def _parse_broker_url(self) -> tuple[str, int, bool]:
        """
        解析 Broker 地址，返回 (host, port, use_ssl)
        支持格式：
          mqtt://host:1883
          mqtts://host:8883
          host:1883  (默认 mqtt://)
        """
        broker = self._broker.strip()
        if "://" not in broker:
            broker = f"mqtt://{broker}"

        parsed = urlparse(broker)
        host = parsed.hostname or "localhost"
        scheme = parsed.scheme.lower()
        use_ssl = scheme in ("mqtts", "ssl", "tls")
        default_port = 8883 if use_ssl else 1883
        port = parsed.port or default_port
        return host, port, use_ssl

    async def connect(self) -> None:
        """
        建立到 Broker 的真实连接

        支持三种 TLS 模式：
        1. 明文（mqtt://）：无加密
        2. 单向 TLS（mqtts://）：服务器证书验证
        3. 双向 mTLS（mqtts:// + ca/client cert/key）：客户端和服务器互相认证

        证书加载流程：
        - 从现有证书数据库加载并 Fernet 解密
        - 将证书内容写入临时文件
        - 连接建立后立即删除临时文件（减小证书泄露风险）
        """
        import tempfile
        import os
        from gmqtt import Client as GmqttClient
        from gmqtt.mqtt.constants import MQTTv311

        host, port, use_ssl = self._parse_broker_url()

        self._gmqtt_client = GmqttClient(self._client_id)

        if self._username:
            self._gmqtt_client.set_auth_credentials(
                self._username,
                self._password or ""
            )

        # 注册消息回调
        self._gmqtt_client.on_message = self._on_message
        self._gmqtt_client.on_connect = self._on_connect
        self._gmqtt_client.on_disconnect = self._on_disconnect

        ssl_context = None
        tmp_files: list[str] = []  # 连接完成后清理的临时文件

        try:
            if use_ssl or self._tls_config:
                ssl_context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)

                insecure = self._tls_config.get("insecure", False)
                if insecure:
                    # 跳过服务端证书验证（自签名 / 内网测试环境）
                    ssl_context.check_hostname = False
                    ssl_context.verify_mode = ssl.CERT_NONE

                ca_cert_id = self._tls_config.get("ca_cert_id")
                client_cert_id = self._tls_config.get("client_cert_id")
                client_key_id = self._tls_config.get("client_key_id")

                # 加载证书（需要数据库上下文）
                if any([ca_cert_id, client_cert_id, client_key_id]):
                    try:
                        from app.core.database import async_session_factory
                        from app.core.security import decrypt_certificate
                        from app.models.certificate import Certificate
                        from sqlalchemy import select

                        async with async_session_factory() as db:
                            cert_ids = [
                                x for x in [ca_cert_id, client_cert_id, client_key_id] if x
                            ]
                            result = await db.execute(
                                select(Certificate).where(Certificate.id.in_(cert_ids))
                            )
                            certs = {str(c.id): c for c in result.scalars().all()}

                        def _write_temp_cert(cert_id: str | None) -> str | None:
                            """\u89e3密并将证书写入临时文件，返回路径"""
                            if not cert_id:
                                return None
                            cert = certs.get(cert_id)
                            if not cert:
                                raise ValueError(f"\u8bc1书 {cert_id} 不存在")
                            content = decrypt_certificate(cert.encrypted_content)
                            fd, path = tempfile.mkstemp(suffix=".pem", prefix="mqtt_cert_")
                            os.close(fd)
                            with open(path, "w") as f:
                                f.write(content)
                            tmp_files.append(path)
                            return path

                        ca_path = _write_temp_cert(ca_cert_id)
                        client_cert_path = _write_temp_cert(client_cert_id)
                        client_key_path = _write_temp_cert(client_key_id)

                        if ca_path and not insecure:
                            # 单向 TLS：使用自定义 CA 证书验证服务器
                            ssl_context.load_verify_locations(ca_path)

                        if client_cert_path and client_key_path:
                            # 双向 mTLS：加载客户端证书 + 私阥
                            ssl_context.load_cert_chain(
                                certfile=client_cert_path,
                                keyfile=client_key_path,
                            )
                            print(f"[MQTT] mTLS 已启用 (client_cert={client_cert_id})")

                    except Exception as cert_err:
                        print(f"[MQTT] 证书加载失败: {cert_err}")
                        raise RuntimeError(f"MQTT 证书加载失败: {cert_err}")

        except Exception:
            # 连接前就出错，立即清理临时文件
            for tmp in tmp_files:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            raise

        try:
            print(f"[MQTT] Connecting to {host}:{port} (ssl={use_ssl}, mTLS={bool(self._tls_config.get('client_cert_id'))}) as {self._client_id}")
            import asyncio
            self._connect_future = asyncio.Future()

            await self._gmqtt_client.connect(
                host,
                port,
                ssl=ssl_context,
                version=MQTTv311,
                keepalive=60,
            )

            # 等待真实的 MQTT CONNACK 握手完成
            try:
                rc = await asyncio.wait_for(self._connect_future, timeout=10.0)
                if rc != 0:
                    raise ConnectionError(f"MQTT Broker 拒绝连接 (CONNACK rc={rc})")
            except asyncio.TimeoutError:
                raise TimeoutError(f"连接 MQTT Broker ({host}:{port}) 超时，未收到 Broker 响应")

            print(f"[MQTT] Connected to {self._broker} as {self._client_id}")
        finally:
            self._connect_future = None
            # 证书已被加载到 ssl_context，安全删除临时文件
            for tmp in tmp_files:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

    async def disconnect(self) -> None:
        """断开连接并清理资源"""
        self._connected = False
        if self._gmqtt_client:
            try:
                await self._gmqtt_client.disconnect()
            except Exception as e:
                print(f"[MQTT] Disconnect error: {e}")
            self._gmqtt_client = None
        self._subscriptions.clear()
        print(f"[MQTT] Disconnected from {self._broker}")

    async def publish(
        self,
        topic: str,
        payload: Any,
        qos: int = 1,
        retain: bool = False,
    ) -> None:
        """
        发布消息到指定 Topic

        Args:
            topic: 发布 Topic
            payload: 消息内容（dict/list 自动序列化为 JSON）
            qos: QoS 级别 (0/1/2)
            retain: 是否保留消息
        """
        if not self._connected or not self._gmqtt_client:
            raise RuntimeError("MQTT client not connected")

        if isinstance(payload, (dict, list)):
            payload_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        elif isinstance(payload, str):
            payload_bytes = payload.encode("utf-8")
        elif isinstance(payload, bytes):
            payload_bytes = payload
        else:
            payload_bytes = str(payload).encode("utf-8")

        self._gmqtt_client.publish(topic, payload_bytes, qos=qos, retain=retain)
        print(f"[MQTT] Published to {topic}: {payload}")

    async def subscribe(self, topic: str, qos: int = 1) -> None:
        """订阅 Topic"""
        if not self._connected or not self._gmqtt_client:
            raise RuntimeError("MQTT client not connected")

        self._gmqtt_client.subscribe(topic, qos=qos)
        self._subscriptions.add(topic)
        print(f"[MQTT] Subscribed to {topic}")

    async def unsubscribe(self, topic: str) -> None:
        """取消订阅 Topic"""
        if not self._connected or not self._gmqtt_client:
            raise RuntimeError("MQTT client not connected")

        self._gmqtt_client.unsubscribe(topic)
        if topic in self._subscriptions:
            self._subscriptions.remove(topic)
        print(f"[MQTT] Unsubscribed from {topic}")

    def _trigger_status_callback(self, connected: bool, message: str) -> None:
        if not self._status_callback:
            return
        import asyncio
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop:
            try:
                loop.call_soon_threadsafe(
                    lambda c=self._status_callback, conn=connected, msg=message: 
                    asyncio.ensure_future(c(conn, msg))
                )
            except Exception as e:
                print(f"[MQTT] Failed to trigger status callback: {e}")

    def _on_connect(self, client: Any, flags: int, rc: int, properties: Any) -> None:
        """连接成功回调"""
        if rc == 0:
            self._connected = True
            print(f"[MQTT] on_connect: rc={rc} (success)")
            # 重连后恢复原有订阅
            for topic in self._subscriptions:
                client.subscribe(topic, qos=1)
        else:
            self._connected = False
            print(f"[MQTT] on_connect failed: rc={rc}")

        if self._connect_future and not self._connect_future.done():
            self._connect_future.set_result(rc)

        self._trigger_status_callback(
            self._connected, 
            f"已连接到 {self._broker}（ClientID: {self._client_id}）" if self._connected else f"连接被 Broker 拒绝: rc={rc}"
        )

    def _on_disconnect(self, client: Any, packet: Any, exc: Any = None) -> None:
        """断开连接回调"""
        self._connected = False
        print(f"[MQTT] on_disconnect: exc={exc}")

        if self._connect_future and not self._connect_future.done():
            self._connect_future.set_exception(exc or ConnectionError("连接断开"))

        self._trigger_status_callback(False, f"连接已断开: {exc}" if exc else "连接已断开")

    def _on_message(
        self,
        client: Any,
        topic: str,
        payload: bytes,
        qos: int,
        properties: Any,
    ) -> None:
        """消息接收回调（由 gmqtt 在 IO 线程调用）"""
        parsed_payload = _parse_mqtt_payload(payload)
        # 通知连接池统一分发
        self._pool.on_message(topic, parsed_payload)


class MqttRunner(BaseRunner):
    """
    MQTT 协议执行器
    
    支持：
    - mqtt_publish: 发布消息
    - mqtt_subscribe: 订阅 Topic
    - mqtt_wait: 订阅并等待特定消息（核心功能）
    
    **mqtt_wait 工作原理**：
    1. 订阅指定 Topic
    2. 创建 asyncio.Future
    3. 注册到连接池的 pending_waits
    4. 等待 Future 完成或超时
    5. 当收到匹配消息时，连接池调用 Future.set_result()
    
    Example:
        ```python
        runner = MqttRunner(pool)
        
        # 发布
        result = await runner.execute(
            step_config={
                "type": "mqtt_publish",
                "broker": "mqtt://broker:1883",
                "topic": "device/001/command",
                "payload": {"cmd": "turn_on"},
            },
            context=ctx,
        )
        
        # 等待回包
        result = await runner.execute(
            step_config={
                "type": "mqtt_wait",
                "topic": "device/001/status",
                "match_condition": {"$.status": "on"},
                "timeout_seconds": 30,
            },
            context=ctx,
        )
        ```
    """
    
    def __init__(self, pool: MqttClientPool | None = None):
        self._pool = pool or MqttClientPool()
    
    async def execute(
        self,
        step_config: dict[str, Any],
        context: ExecutionContext,
        extractors: list[dict] | None = None,
        assertions: list[dict] | None = None,
        log_callback: Callable | None = None,
    ) -> StepResult:
        result = StepResult(status=StepStatus.RUNNING)
        start_time = time.perf_counter()
        
        step_type = step_config.get("type", "mqtt_publish")
        
        try:
            if step_type == "mqtt_publish":
                await self._execute_publish(step_config, context, result)
            elif step_type == "mqtt_subscribe":
                await self._execute_subscribe(step_config, context, result)
            elif step_type == "mqtt_wait":
                await self._execute_wait(step_config, context, result)
            elif step_type == "mqtt_pub_sub":
                await self._execute_pub_sub(step_config, context, result)
            else:
                raise ValueError(f"Unknown MQTT step type: {step_type}")
            
            # 断言
            if assertions and result.response_data:
                all_passed, assertion_results = self._run_assertions(
                    assertions, result.response_data
                )
                result.assertions_result = assertion_results
                if not all_passed:
                    result.status = StepStatus.FAILED

            # 变量提取
            if extractors and result.response_data:
                result.extracted_vars = apply_extractors(
                    context, extractors, result.response_data, scope="scenario"
                )
        
        except asyncio.TimeoutError:
            result.status = StepStatus.ERROR
            result.error_message = "MQTT 等待超时"
        except Exception as e:
            result.status = StepStatus.ERROR
            result.error_message = f"MQTT 执行错误: {e}"
        finally:
            result.duration_ms = int((time.perf_counter() - start_time) * 1000)
        
        return result
    
    async def _execute_publish(
        self,
        step_config: dict[str, Any],
        context: ExecutionContext,
        result: StepResult,
    ) -> None:
        """执行发布"""
        broker = context.substitute(step_config.get("broker", ""))
        topic = context.substitute(step_config.get("topic", ""))
        payload = step_config.get("payload")
        qos = step_config.get("qos", 1)
        retain = step_config.get("retain", False)
        
        # 变量替换
        if isinstance(payload, dict):
            payload = context.substitute_dict(payload)
        elif isinstance(payload, str):
            payload = context.substitute(payload)
        
        # 获取客户端（携带 TLS 配置）
        tls_config: dict = {}
        if step_config.get("ca_cert_id"):
            tls_config["ca_cert_id"] = step_config["ca_cert_id"]
        if step_config.get("client_cert_id"):
            tls_config["client_cert_id"] = step_config["client_cert_id"]
        if step_config.get("client_key_id"):
            tls_config["client_key_id"] = step_config["client_key_id"]
        if step_config.get("tls_insecure"):
            tls_config["insecure"] = True

        client = await self._pool.get_client(
            broker=broker,
            client_id=step_config.get("client_id"),
            username=step_config.get("username"),
            password=step_config.get("password"),
            tls_config=tls_config or None,
        )
        
        # 发布
        await client.publish(topic, payload, qos=qos, retain=retain)
        
        result.status = StepStatus.PASSED
        result.request_data = {
            "broker": broker,
            "topic": topic,
            "payload": payload,
            "qos": qos,
            "retain": retain
        }
        result.response_data = {
            "action": "publish",
            "topic": topic,
            "payload": payload,
            "body": payload,
        }
    
    async def _execute_subscribe(
        self,
        step_config: dict[str, Any],
        context: ExecutionContext,
        result: StepResult,
    ) -> None:
        """执行订阅"""
        broker = context.substitute(step_config.get("broker", ""))
        topic = context.substitute(step_config.get("topic", ""))
        qos = step_config.get("qos", 1)
        
        # 获取客户端（携带 TLS 配置）
        tls_config: dict = {}
        if step_config.get("ca_cert_id"):
            tls_config["ca_cert_id"] = step_config["ca_cert_id"]
        if step_config.get("client_cert_id"):
            tls_config["client_cert_id"] = step_config["client_cert_id"]
        if step_config.get("client_key_id"):
            tls_config["client_key_id"] = step_config["client_key_id"]
        if step_config.get("tls_insecure"):
            tls_config["insecure"] = True

        client = await self._pool.get_client(
            broker=broker,
            client_id=step_config.get("client_id"),
            username=step_config.get("username"),
            password=step_config.get("password"),
            tls_config=tls_config or None,
        )
        
        await client.subscribe(topic, qos=qos)
        
        result.status = StepStatus.PASSED
        result.request_data = {
            "broker": broker,
            "topic": topic,
            "qos": qos
        }
        result.response_data = {
            "action": "subscribe",
            "topic": topic,
            "body": {"topic": topic},
        }
    
    async def _execute_wait(
        self,
        step_config: dict[str, Any],
        context: ExecutionContext,
        result: StepResult,
    ) -> None:
        """
        执行等待 - 核心异步阻塞逻辑
        
        **实现原理**：
        1. 创建 asyncio.Future 作为等待句柄
        2. 将 Future 注册到连接池的 pending_waits
        3. 使用 asyncio.wait_for 等待 Future 完成或超时
        4. 当收到匹配消息时，连接池调用 Future.set_result()
        5. Future 完成后，从 pending_waits 移除
        
        这种设计的优点：
        - 非阻塞：使用 asyncio 异步等待
        - 解耦：消息接收 and 条件匹配由连接池处理
        - 可扩展：支持多个并发等待
        """
        topic = context.substitute(step_config.get("topic", ""))
        match_condition = step_config.get("match_condition")
        timeout_seconds = step_config.get("timeout_seconds", 30)
        
        # 变量替换 match_condition
        if match_condition and isinstance(match_condition, dict):
            match_condition = context.substitute_dict(match_condition)
        
        # ========================================
        # 核心：创建 Future 并注册等待
        # ========================================
        future: asyncio.Future[MqttMessage] = asyncio.get_event_loop().create_future()
        
        # 注册到连接池
        self._pool.register_wait(topic, future, match_condition)
        
        result.request_data = {
            "topic": topic,
            "match_condition": match_condition,
            "timeout_seconds": timeout_seconds
        }
        
        try:
            # 异步等待，带超时
            message = await asyncio.wait_for(future, timeout=timeout_seconds)
            
            # 成功收到匹配消息
            result.status = StepStatus.PASSED
            result.response_data = {
                "action": "wait",
                "topic": message.topic,
                "body": message.payload,  # 使用 body 以便提取器工作
                "mqtt_payload": message.payload,
            }
        
        except asyncio.TimeoutError:
            result.status = StepStatus.FAILED
            result.error_message = f"等待超时 ({timeout_seconds}s): topic={topic}"
            raise

    async def _execute_pub_sub(
        self,
        step_config: dict[str, Any],
        context: ExecutionContext,
        result: StepResult,
    ) -> None:
        """执行发布并等待接收消息 (Publish + Subscribe/Wait)"""
        broker = context.substitute(step_config.get("broker", ""))
        pub_topic = context.substitute(step_config.get("pub_topic", step_config.get("topic", "")))
        sub_topic = context.substitute(step_config.get("sub_topic", ""))
        payload = step_config.get("payload", step_config.get("pub_payload"))
        qos = step_config.get("qos", step_config.get("pub_qos", 1))
        retain = step_config.get("retain", step_config.get("pub_retain", False))
        sub_qos = step_config.get("sub_qos", 1)
        timeout_seconds = step_config.get("timeout_seconds", 30)
        match_condition = step_config.get("match_condition")

        # 变量替换
        if isinstance(payload, dict):
            payload = context.substitute_dict(payload)
        elif isinstance(payload, str):
            payload = context.substitute(payload)
        if match_condition and isinstance(match_condition, dict):
            match_condition = context.substitute_dict(match_condition)

        # 获取客户端（携带 TLS 配置）
        tls_config: dict = {}
        if step_config.get("ca_cert_id"):
            tls_config["ca_cert_id"] = step_config["ca_cert_id"]
        if step_config.get("client_cert_id"):
            tls_config["client_cert_id"] = step_config["client_cert_id"]
        if step_config.get("client_key_id"):
            tls_config["client_key_id"] = step_config["client_key_id"]
        if step_config.get("tls_insecure"):
            tls_config["insecure"] = True

        client = await self._pool.get_client(
            broker=broker,
            client_id=step_config.get("client_id"),
            username=step_config.get("username"),
            password=step_config.get("password"),
            tls_config=tls_config or None,
        )

        # 1. 预先订阅 sub_topic
        await client.subscribe(sub_topic, qos=sub_qos)

        # 2. 注册等待的 Future (确保在发布之前注册，以防消息时序丢失)
        future: asyncio.Future[MqttMessage] = asyncio.get_event_loop().create_future()
        self._pool.register_wait(sub_topic, future, match_condition)

        result.request_data = {
            "broker": broker,
            "pub_topic": pub_topic,
            "pub_payload": payload,
            "pub_qos": qos,
            "pub_retain": retain,
            "sub_topic": sub_topic,
            "sub_qos": sub_qos,
            "timeout_seconds": timeout_seconds,
            "match_condition": match_condition
        }

        # 3. 发布消息
        await client.publish(pub_topic, payload, qos=qos, retain=retain)

        # 4. 等待订阅的接收包
        try:
            message = await asyncio.wait_for(future, timeout=timeout_seconds)
            result.status = StepStatus.PASSED
            result.response_data = {
                "action": "pub_sub",
                "published_topic": pub_topic,
                "received_topic": message.topic,
                "body": message.payload,  # 使用 body 以便提取器工作
                "mqtt_payload": message.payload,
            }
        except asyncio.TimeoutError:
            result.status = StepStatus.FAILED
            result.error_message = f"发布消息后，等待回复超时 ({timeout_seconds}s): topic={sub_topic}"
            raise


class WaitRunner(BaseRunner):
    """
    通用等待执行器
    
    支持：
    - fixed: 固定时间等待
    - condition: 条件等待（轮询检查）
    """
    
    async def execute(
        self,
        step_config: dict[str, Any],
        context: ExecutionContext,
        extractors: list[dict] | None = None,
        assertions: list[dict] | None = None,
        log_callback: Callable | None = None,
    ) -> StepResult:
        result = StepResult(status=StepStatus.RUNNING)
        start_time = time.perf_counter()
        
        try:
            wait_type = step_config.get("wait_type", "fixed")
            
            result.request_data = {
                "wait_type": wait_type,
                "config": step_config
            }
            
            if wait_type == "fixed":
                duration = step_config.get("duration_seconds", 1)
                await asyncio.sleep(duration)
                result.status = StepStatus.PASSED
            
            elif wait_type == "condition":
                # TODO: 实现条件等待（轮询检查变量）
                timeout = step_config.get("timeout_seconds", 30)
                condition = step_config.get("condition", "")
                
                # 简单实现：等待变量存在
                start = time.time()
                while time.time() - start < timeout:
                    value = context.get(condition)
                    if value is not None:
                        result.status = StepStatus.PASSED
                        break
                    await asyncio.sleep(0.5)
                else:
                    result.status = StepStatus.FAILED
                    result.error_message = f"条件等待超时: {condition}"
        
        except Exception as e:
            result.status = StepStatus.ERROR
            result.error_message = str(e)
        finally:
            result.duration_ms = int((time.perf_counter() - start_time) * 1000)
        
        return result


class ScriptRunner(BaseRunner):
    """
    脚本执行器
    
    在沙箱环境中执行 Python 脚本。
    
    **安全注意**：
    生产环境应使用 Docker 容器隔离执行。
    """
    
    async def execute(
        self,
        step_config: dict[str, Any],
        context: ExecutionContext,
        extractors: list[dict] | None = None,
        assertions: list[dict] | None = None,
        log_callback: Callable | None = None,
    ) -> StepResult:
        result = StepResult(status=StepStatus.RUNNING)
        start_time = time.perf_counter()
        
        try:
            code = step_config.get("code", "")
            language = step_config.get("language", "python")
            
            result.request_data = {
                "language": language,
                "code": code
            }
            
            if language != "python":
                raise ValueError(f"Unsupported language: {language}")
            
            # 创建受限的执行环境
            script_globals = {
                "ctx": context,
                "print": print,
                "json": json,
            }
            
            # 执行脚本
            exec(code, script_globals)
            
            result.status = StepStatus.PASSED
        
        except Exception as e:
            result.status = StepStatus.ERROR
            result.error_message = f"脚本执行错误: {e}"
        finally:
            result.duration_ms = int((time.perf_counter() - start_time) * 1000)
        
        return result


# ============== Runner 工厂 ==============

_mqtt_pool: MqttClientPool | None = None


def get_mqtt_pool() -> MqttClientPool:
    """获取全局 MQTT 连接池"""
    global _mqtt_pool
    if _mqtt_pool is None:
        _mqtt_pool = MqttClientPool()
    return _mqtt_pool


def get_runner(step_type: str) -> BaseRunner:
    """
    根据步骤类型获取对应的 Runner
    
    Args:
        step_type: 步骤类型 ("http", "mqtt_publish", "mqtt_wait", "wait", "script", "ui", "ai_explore", "ui_action")
    
    Returns:
        对应的 Runner 实例
    """
    if step_type == "http":
        return HttpRunner()
    elif step_type in ("mqtt_publish", "mqtt_subscribe", "mqtt_wait", "mqtt_pub_sub"):
        return MqttRunner(pool=get_mqtt_pool())
    elif step_type == "wait":
        return WaitRunner()
    elif step_type == "script":
        return ScriptRunner()
    elif step_type in ("ui", "ai_explore"):
        from app.services.ui.runner import get_ui_runner
        return get_ui_runner()
    elif step_type == "ui_action":
        from app.modules.ui_testing.automation.runner import UIActionRunner
        return UIActionRunner()
    else:
        raise ValueError(f"Unknown step type: {step_type}")
