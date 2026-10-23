"""
接口文档解析服务

支持解析 OpenAPI (YAML/JSON) 和接口 Markdown 文档,提取接口列表。
Markdown 解析参考 api-test/scripts/stress_ui/tab_gen.py 的多格式章节识别逻辑,
阶段一先覆盖最常见的两种格式(按 HTTP method 关键字识别),复杂的飞书转义格式后续再补。
"""

import json
import re
from dataclasses import dataclass, field

import yaml

HTTP_METHODS = {"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"}


@dataclass
class ParsedInterfaceResult:
    interfaces: list[dict] = field(default_factory=list)
    error_message: str | None = None


def parse_openapi(content: str) -> ParsedInterfaceResult:
    """
    解析 OpenAPI YAML/JSON,提取 paths 下的接口列表。

    自检时发现之前只保留 name/method/path/module,把 parameters/requestBody/responses
    全部丢了——等于 LLM 生成用例时看不到哪些字段必填、声明的成功状态码是什么,只能自己瞎猜。
    现在把这些 schema 细节保留下来,供生成 prompt 使用(对齐 api-test generate_single.md
    "必须根据接口规范确定正向用例的期望状态码""必填字段逐条生成negative用例"这些规则的前提条件)。
    """
    try:
        try:
            spec = json.loads(content)
        except json.JSONDecodeError:
            spec = yaml.safe_load(content)
    except Exception as exc:  # noqa: BLE001
        return ParsedInterfaceResult(error_message=f"OpenAPI 解析失败: {exc}")

    if not isinstance(spec, dict) or "paths" not in spec:
        return ParsedInterfaceResult(error_message="未识别到有效的 OpenAPI paths 定义")

    interfaces = []
    for path, methods in spec.get("paths", {}).items():
        if not isinstance(methods, dict):
            continue
        for method, detail in methods.items():
            if method.upper() not in HTTP_METHODS:
                continue
            detail = detail or {}
            name = detail.get("summary") or detail.get("operationId") or path

            # parameters: 提取 name/in/required/type,不要整个schema(太大,只留生成用例够用的信息)
            parameters = []
            for p in detail.get("parameters", []) or []:
                if not isinstance(p, dict):
                    continue
                p_schema = p.get("schema", {}) or {}
                parameters.append({
                    "name": p.get("name"),
                    "in": p.get("in"),
                    "required": bool(p.get("required", False)),
                    "type": p_schema.get("type"),
                    "enum": p_schema.get("enum"),
                })

            # requestBody: 提取必填字段列表和字段类型,不整段贴schema
            request_body_required_fields = []
            request_body_properties = {}
            body_schema = (
                detail.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema", {})
                if isinstance(detail.get("requestBody"), dict) else {}
            )
            if isinstance(body_schema, dict):
                request_body_required_fields = body_schema.get("required", []) or []
                props = body_schema.get("properties", {}) or {}
                request_body_properties = {
                    k: {"type": v.get("type"), "enum": v.get("enum")} for k, v in props.items() if isinstance(v, dict)
                }

            # responses: 只保留声明的状态码列表,用于判断正向用例该断言200/201/202
            declared_status_codes = [
                code for code in (detail.get("responses", {}) or {}).keys() if str(code).isdigit()
            ]

            interfaces.append({
                "name": name,
                "method": method.upper(),
                "path": path,
                "module": detail.get("tags", [None])[0] if detail.get("tags") else None,
                "parameters": parameters,
                "request_body_required_fields": request_body_required_fields,
                "request_body_properties": request_body_properties,
                "declared_status_codes": declared_status_codes,
            })

    if not interfaces:
        return ParsedInterfaceResult(error_message="OpenAPI 文档中未识别到任何接口")
    return ParsedInterfaceResult(interfaces=interfaces)


# 匹配形如 "GET /api/v1/users" 或 "POST/api/v1/users" 的接口标题行,
# 兼容嵌套格式(## 模块 / ### 接口)和扁平格式(# 模块API / ## 接口)。
_METHOD_LINE_RE = re.compile(
    r"^#{1,4}\s*(?:\d+(?:[.．]\d+)?\s*[.．]?\s*)?(?P<name>.*?)[\s:：]*"
    r"(?P<method>GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\s+(?P<path>/\S+)",
    re.IGNORECASE,
)
_MODULE_LINE_RE = re.compile(r"^#{1,2}\s*(?:\d+\s*[.．]?\s*)?(?P<module>[^\n#]+?)\s*$")



# 匹配文档头部声明的公共路径前缀，如 "Base Path: `/api/v1/account`" 或 "基础路径：/xxx"
# (同一行可能声明多个，如 "Base Path: `/a`，Admin Base Path: `/b`"，全部收集)
_BASE_PATH_RE = re.compile(
    r"(?:base\s*path|基础路径)\s*[:：]\s*`?(?P<path>/[^\s`，,]+)`?",
    re.IGNORECASE
)


def _extract_base_paths(content: str) -> list[str]:
    """从文档前 30 行提取声明的公共路径前缀，第一个视为默认前缀，用于拼接相对路径。"""
    head = "\n".join(content.splitlines()[:30])
    return [m.group("path").rstrip("/") for m in _BASE_PATH_RE.finditer(head)]


def _apply_base_path(path: str, base_paths: list[str]) -> str:
    """若 path 不以任何已声明前缀开头，拼接第一个(默认)前缀。"""
    if not base_paths or not path:
        return path
    if any(path == bp or path.startswith(bp + "/") for bp in base_paths):
        return path
    return base_paths[0] + ("/" + path.lstrip("/"))


def parse_markdown(content: str) -> ParsedInterfaceResult:
    """
    解析接口 Markdown 文档。
    - 优先识别标题行里带 HTTP method 和 path 的接口 (如 "### 密码登录 POST /api/v1/login")
    - 兼容飞书等常用非规范格式：如果标题行是普通的接口名 (如 "#### 1.1.1 密码登录"),
      则在其小节的正文文本中扫描提取第一个 HTTP 方法和以 "/" 开头的请求路径。
    - 若文档头部声明了公共路径前缀(Base Path/基础路径),而某接口只写了相对路径,
      拼接该前缀，避免生成的 url 缺少前缀(参考 api-test/scripts/import_doc.py 的 base_path 逻辑)。
    """
    interfaces: list[dict] = []
    current_module: str | None = None
    current_heading: str | None = None
    current_body_lines: list[str] = []
    base_paths = _extract_base_paths(content)

    # 模块匹配 (1-2级标题)
    _MODULE_RE = re.compile(r"^#{1,2}\s*(?:\d+\s*[.．]?\s*)?(?P<module>[^\n#]+?)\s*$")

    # 标题里直接带 method 和 path 的正则(名称里的序号不剥离，保留如 "1.1 密码登录"，便于定位原文位置)
    _METHOD_TITLE_RE = re.compile(
        r"^#{1,4}\s*(?P<name>.*?)[\s:：]*"
        r"(?P<method>GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\s+(?P<path>/\S+)",
        re.IGNORECASE
    )

    # 普通接口大纲标题 (3-4级，同样保留序号)
    _NORMAL_TITLE_RE = re.compile(
        r"^#{3,4}\s*(?P<name>[^\n#]+?)\s*$"
    )

    # 从正文里搜索匹配 method 和 path 的正则
    _BODY_METHOD_RE = re.compile(r"\b(GET|POST|PUT|DELETE|PATCH|OPTIONS)\b", re.IGNORECASE)
    _BODY_PATH_RE = re.compile(r"(?:接口地址|请求地址|Path|URL)?[\s:：`\"]*(?P<path>/[a-zA-Z0-9_\-\.\{\}/%]+)", re.IGNORECASE)

    _DESC_RE = re.compile(r'\*\*(?:说明|接口名称|接口说明|描述|功能|name|summary)\*\*[\s:：]*(.+)', re.IGNORECASE)

    def _clean_name(raw: str) -> str:
        # 还原转义符号 1\.1\.1 -> 1.1.1, \- -> -
        name = re.sub(r'\\([_.\-])', r'\1', raw.strip())
        # 过滤 Markdown 格式标记
        name = re.sub(r'[*_#`]+', '', name).strip()
        # 过滤开头可能的冒号、连字符
        return re.sub(r'^[:：\-—\s]+', '', name).strip()

    def _clean_path(raw_path: str) -> str:
        # 清理路径中可能存在的 Markdown 转义字符 (如 verify\-code -> verify-code)
        return re.sub(r'\\([_.\-])', r'\1', raw_path.strip())

    def _flush_section():
        nonlocal current_heading, current_body_lines
        if not current_heading:
            return

        body_text = "\n".join(current_body_lines)
        title_match = _METHOD_TITLE_RE.match(current_heading)
        if title_match:
            name = _clean_name(title_match.group("name"))
            # 如果标题行没有接口名，从正文描述中提取说明/接口名称
            if not name:
                desc_m = _DESC_RE.search(body_text)
                if desc_m:
                    name = _clean_name(desc_m.group(1))

            clean_p = _clean_path(title_match.group("path"))
            interfaces.append({
                "name": name or clean_p,
                "method": title_match.group("method").upper(),
                "path": _apply_base_path(clean_p, base_paths),
                "module": current_module
            })
        else:
            normal_match = _NORMAL_TITLE_RE.match(current_heading)
            if normal_match:
                name = _clean_name(normal_match.group("name"))
                if not name:
                    desc_m = _DESC_RE.search(body_text)
                    if desc_m:
                        name = _clean_name(desc_m.group(1))

                method_m = _BODY_METHOD_RE.search(body_text)
                path_m = _BODY_PATH_RE.search(body_text)

                if method_m and path_m:
                    clean_p = _clean_path(path_m.group("path"))
                    interfaces.append({
                        "name": name or clean_p,
                        "method": method_m.group(1).upper(),
                        "path": _apply_base_path(clean_p, base_paths),
                        "module": current_module
                    })

    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            # 模块变更检测
            mod_match = _MODULE_RE.match(stripped)
            if mod_match and stripped.count("#") <= 2:
                _flush_section()
                current_heading = None
                current_body_lines = []
                raw_mod = mod_match.group("module").strip()
                # 去除 Markdown 格式标记
                raw_mod = re.sub(r'[*_#`]+', '', raw_mod).strip()
                raw_mod = re.sub(r'\\([_.\-])', r'\1', raw_mod)
                # 去除中文序号前缀，如 "一、验证接口" -> "验证接口"
                raw_mod = re.sub(r'^[一二三四五六七八九十百]+[、.]\s*', '', raw_mod).strip()
                # 去除数字序号前缀，如 "1. 用户管理" -> "用户管理"
                raw_mod = re.sub(r'^(?:\d+[\.．])*\d+\s*[.．]?\s*', '', raw_mod).strip()
                # 去除飞书等可能附加的 @人名 标注
                current_module = re.sub(r'\s*@.*$', '', raw_mod).strip()
                continue
            
            # 检测到新的接口标题，将前一个小节刷新
            if _METHOD_TITLE_RE.match(stripped) or _NORMAL_TITLE_RE.match(stripped):
                _flush_section()
                current_heading = stripped
                current_body_lines = []
                continue
        
        if current_heading:
            current_body_lines.append(line)

    _flush_section()

    if not interfaces:
        return ParsedInterfaceResult(
            error_message="未识别到任何接口,请确认文档标题或正文中包含 HTTP 方法和接口路径"
        )
    return ParsedInterfaceResult(interfaces=interfaces)


def parse_document(file_type: str, content: str) -> ParsedInterfaceResult:
    """按文件类型分发解析逻辑"""
    if file_type in ("openapi_yaml", "openapi_json"):
        return parse_openapi(content)
    if file_type in ("markdown", "pdf", "word"):
        # PDF/Word 已由 DocumentLoader 抽取为纯文本,按 Markdown 规则 best-effort 识别
        return parse_markdown(content)
    return ParsedInterfaceResult(error_message=f"暂不支持解析文件类型: {file_type}")
