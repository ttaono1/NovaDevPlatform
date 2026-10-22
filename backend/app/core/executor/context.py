"""
执行上下文模块 (Execution Context)

实现五层变量优先级体系，管理变量作用域、变量提取与替换。

================================================================================
【设计说明】执行上下文 (Execution Context)
================================================================================

核心职责：
1. 维护五层变量作用域（按优先级从高到低）：
   ① system_vars       — 系统动态变量 ($timestamp, $uuid, $random_int 等)
   ② data_driven_vars  — 数据驱动变量 (DataTable 当前行，每次迭代刷新)
   ③ extracted_vars     — 步骤提取变量 (Extractors 从响应中提取的变量)
   ④ scenario_vars      — 场景局部变量 (Scenario.variables 定义)
   ⑤ global_vars        — 全局环境变量 (Environment.variables 注入)

2. 实现变量提取：从响应中提取变量 (JSONPath/Regex/Header)
3. 实现变量替换：解析 {{ variable }} 和 ${variable} 占位符

变量查找顺序（高优先级 → 低优先级）：
system_vars → data_driven_vars → extracted_vars → scenario_vars → global_vars

规则：同名变量，高优先级层的值覆盖低优先级层。
================================================================================
"""

import random
import re
import time
import uuid
import json
from dataclasses import dataclass, field
from typing import Any, Optional

import jsonpath_ng
from jsonpath_ng.ext import parse as jsonpath_parse


# ============== 变量占位符正则 ==============
# 匹配 {{ variable }} 或 {{variable}} 或 {{$func(args)}} 格式
# 分组 1: 变量名或函数名, 分组 2: 函数参数 (可选)
VARIABLE_PATTERN = re.compile(r"\{\{\s*(\$?\w+(?:\.\w+)*)(?:\((.*?)\))?\s*\}\}")

# 匹配 ${variable} 格式（兼容）
DOLLAR_VARIABLE_PATTERN = re.compile(r"\$\{(\w+(?:\.\w+)*)\}")


# ============== 脚本执行包装类 ==============

class SmartBody(dict):
    """
    智能 Body 对象：
    1. 表现为字典 (支持 body['key'])
    2. 当作为字符串使用时 (str, concatenation) 自动转为 JSON 字符串
    """
    def __str__(self):
        return json.dumps(self, ensure_ascii=False)
    
    def __add__(self, other):
        if isinstance(other, str):
            return str(self) + other
        return super().__add__(other)

    def __radd__(self, other):
        if isinstance(other, str):
            return other + str(self)
        return super().__radd__(other)

class ScriptRequest:
    """供脚本访问和修改的 Request 包装类"""
    def __init__(self, config: dict, ctx: Any = None, variables: dict = None):
        self._config = config
        self._ctx = ctx
        self._variables = variables  # 引用脚本环境中的 variables 字典

    @property
    def method(self): return self._config.get("method", "GET")
    @method.setter
    def method(self, value): self._config["method"] = value

    @property
    def url(self): return self._config.get("url", "")
    @url.setter
    def url(self, value): self._config["url"] = value

    @property
    def headers(self):
        if "headers" not in self._config:
            self._config["headers"] = {}
        return self._config["headers"]
    @headers.setter
    def headers(self, value): self._config["headers"] = value

    @property
    def params(self):
        if "params" not in self._config:
            self._config["params"] = {}
        return self._config["params"]
    @params.setter
    def params(self, value): self._config["params"] = value

    @property
    def body(self): return self._config.get("body")
    @body.setter
    def body(self, value): self._config["body"] = value

    @property
    def body_type(self): return self._config.get("body_type", "json")
    @body_type.setter
    def body_type(self, value): self._config["body_type"] = value

    @property
    def evaluated_url(self) -> str:
        """返回经过变量替换并合并了 params 的完整 URL"""
        if not self._ctx:
            return self.url
        
        # 优先使用脚本中最新的 variables
        url = self._ctx.substitute(self.url, extra_vars=self._variables)
        params = self._ctx.substitute_dict(self.params, extra_vars=self._variables)
        
        if params:
            from urllib.parse import urlencode, urlparse, urlunparse
            parts = list(urlparse(url))
            query = parts[4]
            # 合并参数
            new_params = urlencode(params)
            parts[4] = f"{query}&{new_params}" if query else new_params
            return urlunparse(parts)
        return url

    @property
    def evaluated_body(self) -> Any:
        """返回经过变量替换后的最终 Body"""
        if not self._ctx:
            return self.body
        
        body = self.body
        if isinstance(body, str):
            return self._ctx.substitute(body, extra_vars=self._variables)
        elif isinstance(body, dict):
            res = self._ctx.substitute_dict(body, extra_vars=self._variables)
            return SmartBody(res)
        return body

    def to_dict(self):
        return self._config

class ScriptResponse:
    """供脚本访问的 Response 包装类"""
    def __init__(self, response_data: dict):
        self.status_code = response_data.get("status_code", 200)
        self.headers = response_data.get("headers", {})
        self.text = response_data.get("text", "")
        self._json_data = response_data.get("json")

    def json(self):
        """返回解析后的 JSON 数据"""
        return self._json_data


@dataclass
class ExecutionContext:
    """
    执行上下文
    
    存储整个执行过程中的变量、状态和配置
    """
    # 作用域变量存储 (兼容脚本访问)
    global_vars: dict[str, Any] = field(default_factory=dict)
    scenario_vars: dict[str, Any] = field(default_factory=dict)
    extracted_vars: dict[str, Any] = field(default_factory=dict)
    data_driven_vars: dict[str, Any] = field(default_factory=dict)
    
    # 状态存储
    status: dict[str, Any] = field(default_factory=dict)
    
    # 环境配置
    env_config: dict[str, Any] = field(default_factory=dict)
    
    # 场景上下文
    scenario_id: Optional[str] = None

    @property
    def step_vars(self) -> dict[str, Any]:
        return self.extracted_vars

    @step_vars.setter
    def step_vars(self, value: dict[str, Any]) -> None:
        self.extracted_vars = value

    @property
    def variables(self) -> dict[str, Any]:
        """
        脚本访问快捷入口：合并所有作用域的变量（只读快照/简单修改映射）
        按照优先级合并：global < scenario < extracted < data_driven
        """
        merged = {}
        merged.update(self.global_vars)
        merged.update(self.scenario_vars)
        merged.update(self.extracted_vars)
        merged.update(self.data_driven_vars)
        return merged

    def copy(self) -> "ExecutionContext":
        """
        创建一个执行上下文的副本，用于并发执行(压测模式每个并发迭代各用一份副本)。

        副本会共享：
        - global_vars (引用)
        - scenario_vars (引用)

        副本会拥有独立的：
        - extracted_vars (全新字典)
        - data_driven_vars (全新字典)
        """
        return ExecutionContext(
            global_vars=self.global_vars,  # 共享引用
            scenario_vars=self.scenario_vars,  # 共享引用
            # 独立副本,但不是空字典——要带上 copy 这一刻已有的提取变量(比如"仅执行一次"的
            # 登录步骤在进入并发迭代循环前提取的 auth_token),否则每个并发副本都会从零开始,
            # 丢失登录态。之后各副本各自新增的提取变量互不影响。
            extracted_vars=dict(self.extracted_vars),
            data_driven_vars={},  # 独立副本
        )

    # ============== 系统动态变量 ==============

    def _execute_system_func(self, func_name: str, args_str: str | None) -> Any:
        """
        执行系统动态函数
        
        支持:
        - $timestamp / $timestamp_ms
        - $uuid
        - $random_int(min, max)
        - $random_str(length)
        """
        args = []
        if args_str:
            args = [a.strip() for a in args_str.split(",")]

        if func_name == "$timestamp":
            return int(time.time())
        elif func_name == "$timestamp_ms":
            return int(time.time() * 1000)
        elif func_name == "$uuid":
            return str(uuid.uuid4())
        elif func_name == "$random_int":
            min_val = int(args[0]) if len(args) > 0 else 0
            max_val = int(args[1]) if len(args) > 1 else 99999
            return random.randint(min_val, max_val)
        elif func_name == "$random_str":
            length = int(args[0]) if len(args) > 0 else 8
            import string
            return ''.join(random.choices(string.ascii_letters + string.digits, k=length))
        
        return None

    # ============== 变量操作 ==============

    def get(self, key: str, default: Any = None, args_str: str | None = None) -> Any:
        """
        获取变量值（按五层优先级查找）
        """
        # ① 系统动态变量 (以 $ 开头)
        if key.startswith("$"):
            val = self._execute_system_func(key, args_str)
            if val is not None:
                return val

        # 支持嵌套路径
        keys = key.split(".")

        # ②→③→④→⑤ 按优先级查找
        for scope in [
            self.data_driven_vars,
            self.extracted_vars,
            self.scenario_vars,
            self.global_vars,
        ]:
            value = self._get_nested(scope, keys)
            if value is not None:
                return value

        return default

    def _get_nested(self, data: dict, keys: list[str]) -> Any:
        """递归获取嵌套值"""
        if not keys or not isinstance(data, dict):
            return None

        first_key = keys[0]
        if first_key not in data:
            return None

        if len(keys) == 1:
            return data[first_key]

        return self._get_nested(data[first_key], keys[1:])

    def set(
        self,
        key: str,
        value: Any,
        scope: str = "extracted",
    ) -> None:
        """
        设置变量值

        Args:
            key: 变量名
            value: 变量值
            scope: 作用域
                - "global": 全局环境变量
                - "scenario": 场景局部变量
                - "extracted" / "step": 提取变量 (默认)
                - "data_driven": 数据驱动变量
        """
        scope_map = {
            "global": self.global_vars,
            "scenario": self.scenario_vars,
            "extracted": self.extracted_vars,
            "step": self.extracted_vars,  # 向后兼容
            "data_driven": self.data_driven_vars,
        }

        target = scope_map.get(scope, self.extracted_vars)
        target[key] = value
    # ============== 数据驱动支持 ==============

    def inject_data_row(self, row: dict[str, Any] | None) -> None:
        """
        注入当前迭代的数据行

        在每次 DataTable 迭代开始时调用，
        会清空上一次迭代的数据驱动变量，并注入新行。

        Args:
            row: 数据行字典 (如 {"username": "admin", "password": "123456"})
                 传入 None 表示无数据驱动（单次执行模式）
        """
        self.data_driven_vars.clear()
        if row:
            self.data_driven_vars.update(row)

    def clear_data_driven_vars(self) -> None:
        """清空数据驱动变量（迭代结束时调用）"""
        self.data_driven_vars.clear()

    def clear_extracted_vars(self) -> None:
        """清空提取变量（每次迭代开始时可选调用）"""
        self.extracted_vars.clear()

    def reset_extracted_vars(self, baseline: dict[str, Any] | None = None) -> None:
        """
        每次迭代开始时重置提取变量,但不是清成空的——重置到 baseline(通常是"仅执行一次"的
        setup 步骤跑完那一刻的提取变量快照),否则每轮迭代都会把登录步骤提取到的
        auth_token 之类的变量清掉,后续步骤全部拿不到。DDT/压测每轮迭代自己新提取的变量
        仍然只在这一轮内有效,不会跨轮累积。
        """
        self.extracted_vars.clear()
        if baseline:
            self.extracted_vars.update(baseline)

    def clear_step_vars(self) -> None:
        """清空步骤变量（向后兼容，实际等同于 clear_extracted_vars）"""
        self.extracted_vars.clear()

    def clear_scenario_vars(self) -> None:
        """清空场景变量（场景执行完毕后调用）"""
        self.scenario_vars.clear()
        self.extracted_vars.clear()
        self.data_driven_vars.clear()

    # ============== 变量替换 ==============

    def substitute(self, text: str | Any, extra_vars: dict = None) -> str | Any:
        """
        替换文本中的变量占位符
        """
        if not isinstance(text, str):
            return text

        def replace_match(match: re.Match) -> str:
            var_name = match.group(1)
            # 获取捕获的参数字符串 (如果有)
            args_str = match.group(2) if len(match.groups()) >= 2 else None
            
            # 优先从额外的变量字典中查找（支持脚本中的实时变量）
            if extra_vars and var_name in extra_vars:
                return str(extra_vars[var_name])

            value = self.get(var_name, args_str=args_str)
            if value is None:
                return match.group(0)
            return str(value)

        # 替换 {{ variable }} 格式 (含 $func(args) 支持)
        result = VARIABLE_PATTERN.sub(replace_match, text)

        # 替换 ${variable} 格式
        result = DOLLAR_VARIABLE_PATTERN.sub(replace_match, result)

        return result

    def substitute_dict(self, data: dict[str, Any], extra_vars: dict = None) -> dict[str, Any]:
        """
        递归替换字典中的变量占位符
        """
        result = {}
        for key, value in data.items():
            if isinstance(value, str):
                result[key] = self.substitute(value, extra_vars=extra_vars)
            elif isinstance(value, dict):
                result[key] = self.substitute_dict(value, extra_vars=extra_vars)
            elif isinstance(value, list):
                result[key] = self.substitute_list(value, extra_vars=extra_vars)
            else:
                result[key] = value
        return result

    def substitute_list(self, data: list[Any], extra_vars: dict = None) -> list[Any]:
        """递归替换列表中的变量占位符"""
        result = []
        for item in data:
            if isinstance(item, str):
                result.append(self.substitute(item, extra_vars=extra_vars))
            elif isinstance(item, dict):
                result.append(self.substitute_dict(item, extra_vars=extra_vars))
            elif isinstance(item, list):
                result.append(self.substitute_list(item, extra_vars=extra_vars))
            else:
                result.append(item)
        return result


# ============== 变量提取器 ==============

class VariableExtractor:
    """
    变量提取器

    从响应数据中提取变量，支持多种提取方式：
    - JSONPath: 从 JSON 响应中提取
    - Regex: 使用正则表达式提取
    - Header: 从响应头中提取

    Example:
        ```python
        extractor = VariableExtractor()

        # JSONPath 提取
        value = extractor.extract_jsonpath(
            data={"code": 0, "data": {"token": "abc123"}},
            path="$.data.token"
        )
        # -> "abc123"

        # Regex 提取
        value = extractor.extract_regex(
            text='token="abc123"',
            pattern=r'token="(\\w+)"'
        )
        # -> "abc123"
        ```
    """

    @staticmethod
    def extract_jsonpath(data: dict | list, path: str) -> Any:
        """
        使用 JSONPath 从数据中提取值

        Args:
            data: JSON 数据（dict 或 list）
            path: JSONPath 表达式 (e.g., "$.data.token", "$.items[0].id")

        Returns:
            提取的值，未匹配返回 None
        """
        try:
            jsonpath_expr = jsonpath_parse(path)
            matches = jsonpath_expr.find(data)

            if not matches:
                return None

            # 如果只有一个匹配，返回单个值
            if len(matches) == 1:
                return matches[0].value

            # 多个匹配返回列表
            return [match.value for match in matches]

        except Exception:
            return None

    @staticmethod
    def extract_jsonpath_with_match(data: dict | list, path: str) -> tuple[bool, Any]:
        """
        使用 JSONPath 从数据中提取值，并返回路径是否命中

        Args:
            data: JSON 数据（dict 或 list）
            path: JSONPath 表达式 (e.g., "$.data.token", "$.items[0].id")

        Returns:
            (是否命中, 提取的值)。命中=JSONPath 至少匹配到一个节点（即字段存在，
            即使值为 null）；值语义与 extract_jsonpath 完全一致。
        """
        try:
            jsonpath_expr = jsonpath_parse(path)
            matches = jsonpath_expr.find(data)

            if not matches:
                return False, None

            if len(matches) == 1:
                return True, matches[0].value

            return True, [match.value for match in matches]

        except Exception:
            return False, None

    @staticmethod
    def extract_regex(text: str, pattern: str, group: int = 1) -> str | None:
        """
        使用正则表达式从文本中提取值

        Args:
            text: 源文本
            pattern: 正则表达式（应包含捕获组）
            group: 返回的捕获组索引

        Returns:
            提取的值，未匹配返回 None
        """
        try:
            match = re.search(pattern, text)
            if match:
                return match.group(group)
            return None
        except Exception:
            return None

    @staticmethod
    def extract_header(headers: dict[str, str], header_name: str) -> str | None:
        """
        从响应头中提取值

        Args:
            headers: 响应头字典
            header_name: 要提取的头名称（不区分大小写）

        Returns:
            头的值，未找到返回 None
        """
        # HTTP 头不区分大小写
        header_name_lower = header_name.lower()
        for key, value in headers.items():
            if key.lower() == header_name_lower:
                return value
        return None

    def extract(
        self,
        source: str,
        data: Any,
        path: str,
        extractor_type: str = "jsonpath",
    ) -> Any:
        """
        统一提取接口

        Args:
            source: 数据来源 ("body", "header", "status", "mqtt_payload")
            data: 源数据
            path: 提取路径
            extractor_type: 提取器类型 ("jsonpath", "regex", "header")

        Returns:
            提取的值
        """
        if extractor_type == "jsonpath":
            return self.extract_jsonpath(data, path)
        elif extractor_type == "regex":
            return self.extract_regex(str(data), path)
        elif extractor_type == "header":
            return self.extract_header(data, path)
        else:
            return None


def apply_extractors(
    ctx: ExecutionContext,
    extractors: list[dict],
    response_data: dict[str, Any],
    scope: str = "extracted",
) -> dict[str, Any]:
    """
    应用提取器列表，将提取的变量写入上下文

    Args:
        ctx: 执行上下文
        extractors: 提取器配置列表
        response_data: 响应数据，包含 body, headers, status_code 等
        scope: 变量写入的作用域 (默认 "extracted")

    Returns:
        提取结果字典

    Example:
        ```python
        extractors = [
            {"name": "token", "source": "body", "path": "$.data.token", "type": "jsonpath"},
            {"name": "session_id", "source": "header", "path": "X-Session-ID", "type": "header"},
        ]

        response_data = {
            "body": {"code": 0, "data": {"token": "abc123"}},
            "headers": {"X-Session-ID": "sess001"},
            "status_code": 200,
        }

        result = apply_extractors(ctx, extractors, response_data)
        # ctx.get("token") -> "abc123"
        # ctx.get("session_id") -> "sess001"
        ```
    """
    extractor = VariableExtractor()
    results = {}

    for ext_config in extractors:
        name = ext_config.get("name")
        source = ext_config.get("source", "body")
        # 兼容前端字段名 expression
        path = ext_config.get("path") or ext_config.get("expression")
        ext_type = ext_config.get("extractor_type", ext_config.get("type", "jsonpath"))
        default = ext_config.get("default")

        if not name or not path:
            continue

        # 兼容处理 source: header -> headers
        if source == "header":
            source = "headers"

        # 获取数据源
        source_data = response_data.get(source)
        if source_data is None:
            if default is not None:
                ctx.set(name, default, scope=scope)
                results[name] = default
            continue

        # 提取值
        value = extractor.extract(source, source_data, path, ext_type)

        if value is None and default is not None:
            value = default

        if value is not None:
            ctx.set(name, value, scope=scope)
            results[name] = value

    return results
