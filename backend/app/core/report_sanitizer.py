"""
测试报告脱敏工具

AI 分析报告生成前的脱敏:
1. DDT 数据行(data_rows)的 key 是用户自定义的,可能直接就是账号/密码这类字段。
2. 失败断言(failures[].failed_assertions)的 path 可能是 "$.data.auth_token" 这种
   指向敏感字段的 JSONPath,对应的 expected/actual 就是那个字段的真实值(比如断言
   校验 token 内容,失败时 actual 就是明文 token)。

实测项目里出现过 pwd/auth_token/secret_key/app_key/phone_login/email_login 这类不
规范命名,所以用"key(或path)包含以下关键词(不区分大小写)"的模糊匹配,不能只精确
匹配三个词。domain/environment_name/统计数字类字段不是密钥形状的数据,不脱敏。
"""

SENSITIVE_KEYWORDS = [
    "pwd", "password", "token", "secret", "key", "sign", "session", "phone", "email", "auth",
]


def _is_sensitive_key(key: str) -> bool:
    k = (key or "").lower()
    return any(kw in k for kw in SENSITIVE_KEYWORDS)


def _sanitize_assertion(assertion: dict) -> dict:
    if not _is_sensitive_key(assertion.get("path") or ""):
        return assertion
    return {**assertion, "expected": "***", "actual": "***"}


def sanitize_report_data(data: dict) -> dict:
    """返回一份脱敏后的报告数据副本,供喂给 AI 生成报告用。"""
    sanitized = dict(data)
    sanitized["data_rows"] = [
        {k: ("***" if _is_sensitive_key(k) else v) for k, v in row.items()}
        for row in (data.get("data_rows") or [])
    ]
    sanitized["failures"] = [
        {**f, "failed_assertions": [_sanitize_assertion(a) for a in (f.get("failed_assertions") or [])]}
        for f in (data.get("failures") or [])
    ]
    return sanitized


# 实测确认:表格类数组超过这个量级,大模型在 max_tokens 限制下会中途截断输出而不主动
# 提示"还有数据没展示完"——报告看起来是完整的,实际丢了大半内容。所以在喂给 AI 之前
# 就把这类数组砍到一个安全上限,并把总数带上,让 AI 能生成"完整数据请到系统查看"的
# 提示,而不是寄希望于 AI 自己老老实实截断(已经证明不可靠)。
MAX_DETAIL_ROWS = 50
# trend 是画图用的连续时间序列,砍成"只保留前50秒"会把图表腰斩、看不出后半程走势;
# 用等距抽样保留整个时间跨度的形状,这个上限可以适当放宽一些。
MAX_TREND_POINTS = 150


def _cap_list(items: list, limit: int, key: str, capped: dict) -> None:
    capped[key] = items[:limit]
    capped[f"{key}_total_count"] = len(items)
    capped[f"{key}_truncated"] = len(items) > limit


def cap_report_data_for_ai(data: dict) -> dict:
    """在 sanitize 之后、真正喂给 AI 之前调用。"""
    capped = dict(data)

    step_stats = data.get("step_stats") or []
    # 失败优先排在前面,砍的时候优先保留失败的行,不会出现"50条全是PASS、真正的失败被砍掉"
    sorted_stats = sorted(step_stats, key=lambda s: 0 if s.get("failed") else 1)
    _cap_list(sorted_stats, MAX_DETAIL_ROWS, "step_stats", capped)

    _cap_list(data.get("data_rows") or [], MAX_DETAIL_ROWS, "data_rows", capped)
    _cap_list(data.get("failures") or [], MAX_DETAIL_ROWS, "failures", capped)

    trend = data.get("trend") or []
    if len(trend) > MAX_TREND_POINTS:
        stride = -(-len(trend) // MAX_TREND_POINTS)  # ceil division
        capped["trend"] = trend[::stride]
        capped["trend_downsampled"] = True
        capped["trend_total_count"] = len(trend)
    else:
        capped["trend"] = trend
        capped["trend_downsampled"] = False

    return capped
