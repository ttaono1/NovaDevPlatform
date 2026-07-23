"""
webtmux 主服务客户端

接口测试页面搬进 ai-work-testing 后，浏览器带的是 webtmux 签发的 widget-token，
这里封装向 webtmux 校验 token、拉取 project/user 列表的调用——协议细节照抄
ai-work-testing 的 Go mainclient（~/remote-mounts/ai-work-testing/mainclient/client.go），
双方缓存策略也保持一致（introspect 60s、projects 30s），方便两边行为对得上。

不引入新依赖：TTL 缓存是手写的一个极简内存字典，跟 Go 版 cacheEntry 结构对应。
"""
import logging
import time
from dataclasses import dataclass
from typing import Any, Optional

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)


@dataclass
class WebtmuxUserInfo:
    username: str
    full_name: str
    role: str


@dataclass
class WebtmuxProjectListItem:
    id: str
    name: str
    code: str


@dataclass
class WebtmuxProjectInfo:
    id: str
    name: str
    # GET /api/projects/{id} 的响应本身不带 code 字段（对齐 Go 版 mainclient.ProjectInfo），
    # 只有 list_projects() 的结果才有 code；upsert_shadow_project 对付不到 code 的情况见
    # app/services/webtmux_sync.py 的处理。
    code: Optional[str] = None


class _TTLCache:
    """极简内存 TTL 缓存，key -> (过期时间, 值)。不是线程/协程安全的严格互斥，
    但这里的用途（同一批数据多次读、允许偶尔重复请求）不需要加锁。"""

    def __init__(self) -> None:
        self._store: dict[str, tuple[float, Any]] = {}

    def get(self, key: str) -> Any | None:
        entry = self._store.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if time.monotonic() >= expires_at:
            self._store.pop(key, None)
            return None
        return value

    def set(self, key: str, value: Any, ttl_seconds: float) -> None:
        self._store[key] = (time.monotonic() + ttl_seconds, value)


class WebtmuxClient:
    """向 webtmux 主服务发起只读调用。base_url/widget_secret 留空时 enabled=False，
    所有方法直接返回空结果——widget-token 鉴权分支据此跳过，退化为只认 JWT，
    不影响 AI-TestOps 独立部署时的登录鉴权。"""

    def __init__(self, base_url: str, widget_secret: str, service_token: str, client_id: str):
        self.base_url = base_url.rstrip("/")
        self.widget_secret = widget_secret
        self.service_token = service_token
        self.client_id = client_id
        self._cache = _TTLCache()

    @property
    def enabled(self) -> bool:
        return bool(self.base_url and self.widget_secret)

    async def introspect_widget_token(self, token: str) -> WebtmuxUserInfo | None:
        """POST /api/widget/introspect，60s 缓存（按 token 做 key，跟 Go mainclient 一致）。"""
        if not self.enabled or not token:
            return None

        cache_key = f"introspect:{token}"
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    f"{self.base_url}/api/widget/introspect",
                    json={"token": token, "client_id": self.client_id},
                    headers={"X-Widget-Secret": self.widget_secret},
                )
        except httpx.HTTPError as e:
            logger.warning(f"webtmux introspect 请求失败: {type(e).__name__}: {e}")
            return None

        if resp.status_code != 200:
            return None

        data = resp.json()
        username = data.get("username") or ""
        if not username:
            return None
        info = WebtmuxUserInfo(
            username=username,
            full_name=data.get("full_name") or "",
            role=data.get("role") or "",
        )
        self._cache.set(cache_key, info, 60)
        return info

    async def list_projects(self) -> list[WebtmuxProjectListItem]:
        """GET /api/projects，30s 缓存。"""
        if not self.enabled or not self.service_token:
            return []

        cached = self._cache.get("projects:list")
        if cached is not None:
            return cached

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(
                    f"{self.base_url}/api/projects",
                    headers={"Authorization": f"Bearer {self.service_token}"},
                )
        except httpx.HTTPError as e:
            logger.warning(f"webtmux 拉取项目列表失败: {type(e).__name__}: {e}")
            return []

        if resp.status_code != 200:
            return []

        data = resp.json()
        items = [
            WebtmuxProjectListItem(id=p["id"], name=p.get("name") or "", code=p.get("code") or "")
            for p in (data.get("projects") or [])
            if p.get("id")
        ]
        self._cache.set("projects:list", items, 30)
        return items

    async def get_project(self, webtmux_id: str) -> WebtmuxProjectInfo | None:
        """GET /api/projects/{id}，30s 缓存（按 id 做 key）。"""
        if not self.enabled or not self.service_token or not webtmux_id:
            return None

        cache_key = f"project:{webtmux_id}"
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(
                    f"{self.base_url}/api/projects/{webtmux_id}",
                    headers={"Authorization": f"Bearer {self.service_token}"},
                )
        except httpx.HTTPError as e:
            logger.warning(f"webtmux 拉取项目详情失败 ({webtmux_id}): {type(e).__name__}: {e}")
            return None

        if resp.status_code != 200:
            return None

        data = resp.json()
        project = data.get("project") or {}
        if not project.get("id"):
            return None
        info = WebtmuxProjectInfo(id=project["id"], name=project.get("name") or "")
        self._cache.set(cache_key, info, 30)
        return info


webtmux_client = WebtmuxClient(
    base_url=settings.webtmux_base_url,
    widget_secret=settings.webtmux_widget_secret,
    service_token=settings.webtmux_service_token,
    client_id=settings.webtmux_client_id,
)
