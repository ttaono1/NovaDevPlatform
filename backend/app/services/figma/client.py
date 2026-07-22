"""
Figma REST API 客户端 + 图层树精简提取 + 主题分组识别

只封装 UI 比对测试用得到的三个接口：拉文件图层树、拉某几个 node 的导出图、
（预留）拉单个 node 的详情。不做通用 Figma SDK。
"""
import asyncio
import logging
import re
from typing import Any, Optional

import httpx

logger = logging.getLogger(__name__)

FIGMA_API_BASE = "https://api.figma.com/v1"

# 一份图层里,这些字段是 UI 比对测试用得到的,其余(混合模式/插件数据/导出设置等)一律丢弃,
# 不做 Figma 原始 JSON 的整份镜像。见 需求文档/Figma设计稿UI比对测试_实施方案.md §3.3
# visible/opacity 是后补的:隐藏图层/透明度为0的图层在真实截图里根本不会渲染出来,拿去跟
# 截图比对天然配不上,之前漏了这两个字段导致隐藏图层被当成"缺失的真实差异",是真bug不是精度问题。
_KEEP_FIELDS = ("id", "name", "type", "characters", "absoluteBoundingBox", "style", "fills", "cornerRadius", "strokes", "strokeWeight", "visible", "opacity")

# 主题后缀关键词表:先给一版,后续需要拿真实 Figma 命名习惯校准(见方案文档 §11 遗留说明)
_THEME_SUFFIX_PATTERNS = [
    (re.compile(r"[-_ ](浅色|light|day)$", re.IGNORECASE), "浅色"),
    (re.compile(r"[-_ ](深色|dark|night)$", re.IGNORECASE), "深色"),
]


class FigmaAPIError(Exception):
    def __init__(self, message: str, status_code: Optional[int] = None):
        super().__init__(message)
        self.status_code = status_code


class FigmaClient:
    def __init__(self, token: str, max_retries: int = 3):
        self.token = token
        self.max_retries = max_retries

    async def _request(self, method: str, path: str, **kwargs) -> dict:
        url = f"{FIGMA_API_BASE}{path}"
        headers = {"X-Figma-Token": self.token}
        # 大文件(几百个画板)光是查单个 node 详情, Figma 服务端处理都可能要好几十秒,
        # 30s 太短容易超时;超时异常(asyncio.TimeoutError等)的 str() 还刚好是空字符串,
        # 之前排查时日志/sync_error 都是空的就是这个原因,这里一并把超时时间调大。
        async with httpx.AsyncClient(timeout=90.0) as client:
            for attempt in range(self.max_retries):
                try:
                    resp = await client.request(method, url, headers=headers, **kwargs)
                except httpx.TimeoutException as e:
                    raise FigmaAPIError(f"请求 Figma API 超时(90s): {method} {path} ({type(e).__name__})")
                except httpx.HTTPError as e:
                    raise FigmaAPIError(f"请求 Figma API 网络错误: {method} {path} ({type(e).__name__}: {e or '无详细信息'})")
                if resp.status_code == 429:
                    try:
                        retry_after = float(resp.headers.get("Retry-After", "2"))
                    except ValueError:
                        retry_after = 2.0
                    # 防御性上限：实测观测到 Figma(或链路中间层)在重度限流时返回过 246436s
                    # (约68.5小时)这种离谱的 Retry-After 值，原来的代码直接拿去 sleep()，
                    # 会让同步任务"睡"上几十小时——前端看到的是永远转圈的"同步中"，跟真的
                    # 卡死没有区别，但进程其实活得好好的。这里封顶到 30s，超过 max_retries
                    # 次还在限流就正常走下面的失败分支，把"被限流"如实报给用户。
                    retry_after = min(retry_after, 30.0)
                    logger.warning(f"Figma API 限流,{retry_after}s 后重试 ({attempt + 1}/{self.max_retries})")
                    await asyncio.sleep(retry_after)
                    continue
                if resp.status_code == 403:
                    raise FigmaAPIError("Figma Token 无效或无权访问该文件", status_code=403)
                if resp.status_code == 404:
                    raise FigmaAPIError("Figma 文件不存在或已被删除", status_code=404)
                if resp.status_code >= 400:
                    raise FigmaAPIError(f"Figma API 请求失败: {resp.status_code} {resp.text[:200]}", status_code=resp.status_code)
                return resp.json()
        raise FigmaAPIError("Figma API 多次限流重试后仍失败,请稍后再试")

    async def get_file_document(self, file_key: str) -> dict:
        """拉整份文件的图层树(document),用于列出可选 Frame"""
        data = await self._request("GET", f"/files/{file_key}", params={"depth": 4})
        return data.get("document", {})

    async def get_frame_detail(self, file_key: str, node_id: str) -> dict:
        """拉单个 Frame 的完整图层子树(depth 不限)"""
        data = await self._request("GET", f"/files/{file_key}/nodes", params={"ids": node_id})
        node_data = data.get("nodes", {}).get(node_id, {})
        return node_data.get("document", {})

    async def get_export_images(self, file_key: str, node_ids: list[str], scale: int = 2) -> dict[str, str]:
        """批量导出参考图,一次请求拿完所有 node 的图片 URL(不是图片本身,还需再下载)"""
        if not node_ids:
            return {}
        data = await self._request(
            "GET", f"/images/{file_key}",
            params={"ids": ",".join(node_ids), "format": "png", "scale": scale},
        )
        return data.get("images", {}) or {}

    async def download_image(self, image_url: str) -> bytes:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.get(image_url)
            resp.raise_for_status()
            return resp.content


def find_frame_nodes(document_node: dict) -> list[dict]:
    """从 document 树里递归找出所有 FRAME 节点(page/canvas 下一层),不含更深层的普通分组"""
    frames: list[dict] = []

    def _walk(node: dict, depth: int):
        node_type = node.get("type")
        if node_type == "FRAME":
            frames.append(node)
            return  # Frame 内部不再继续找 FRAME,避免把嵌套的组件当成可选画板
        for child in node.get("children", []) or []:
            _walk(child, depth + 1)

    _walk(document_node, 0)
    return frames


def extract_layer_tree(node: dict) -> dict:
    """
    递归提取比对需要的精简字段,过滤掉 Figma 原始节点里一堆比对用不到的东西
    (插件数据/混合模式/导出设置/图层锁定状态等)。
    """
    result: dict[str, Any] = {}
    for field in _KEEP_FIELDS:
        if field in node:
            result[field] = node[field]

    # fills 只保留第一个纯色填充,转成简单的 rgba 数值,不保留渐变/图片填充这类比对用不到的复杂结构
    fills = node.get("fills") or []
    solid_fill = next((f for f in fills if f.get("type") == "SOLID" and f.get("visible", True)), None)
    if solid_fill:
        c = solid_fill.get("color", {})
        result["fillColor"] = {
            "r": round(c.get("r", 0) * 255),
            "g": round(c.get("g", 0) * 255),
            "b": round(c.get("b", 0) * 255),
            "a": round(solid_fill.get("opacity", c.get("a", 1)), 3),
        }
        result.pop("fills", None)
    else:
        result.pop("fills", None)

    children = node.get("children") or []
    if children:
        result["children"] = [extract_layer_tree(c) for c in children]

    return result


def detect_theme_group(frame_name: str) -> tuple[str, Optional[str]]:
    """
    按命名后缀识别主题分组。返回 (theme_group_key, theme_label)。
    识别不到主题后缀时,group_key 就是原名本身(等于自己一组,不会跟任何别的 Frame 分到一组),
    theme_label 为 None,按独立设计稿处理。
    """
    for pattern, label in _THEME_SUFFIX_PATTERNS:
        if pattern.search(frame_name):
            group_key = pattern.sub("", frame_name).strip()
            return group_key, label
    return frame_name, None
