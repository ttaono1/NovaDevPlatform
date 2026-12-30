"""
ai-work-testing 内部接口客户端

接口测试页面搬进 ai-work-testing 后，浏览器带的是 webtmux 签发的 widget-token。AI-TestOps
不直接连 webtmux 主服务——webtmux 部署在另一台不可访问的服务器上，拿不到真实凭证。改成完全
信任 ai-work-testing：身份校验由它的 requireAuth 中间件做完，通过请求 header 透传（见
app/api/deps.py::get_current_user）；project/user 列表则改成调 ai-work-testing 新增的
/api/internal/webtmux/* 接口，而不是直连 webtmux 的 /api/projects、/api/users。

协议细节照抄 ai-work-testing 的 Go mainclient（~/remote-mounts/ai-work-testing/mainclient/client.go）
对应改造后的版本，缓存策略保持一致（projects 30s）。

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
    # GET /api/internal/webtmux/projects/{id} 的响应本身不带 code 字段（对齐 Go 版
    # mainclient.ProjectInfo），只有列表接口的结果才有 code；upsert_shadow_project 对付不到
    # code 的情况见 app/services/webtmux_sync.py 的处理。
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
    """向 ai-work-testing 的内部接口发起只读调用（project/user 影子同步数据源）。
    base_url/internal_secret 留空时 enabled=False，所有方法直接返回空结果——不影响
    AI-TestOps 独立部署时的登录鉴权。"""

    def __init__(self, base_url: str, internal_secret: str, insecure_skip_verify: bool = False):
        self.base_url = base_url.rstrip("/")
        self.internal_secret = internal_secret
        # base_url 实际打的通常是主 webtmux 的反代地址（生产环境 --tls 自签证书），见
        # app/core/config.py 的 testing_service_insecure_skip_verify 说明。
        self.insecure_skip_verify = insecure_skip_verify
        self._cache = _TTLCache()

    @property
    def enabled(self) -> bool:
        return bool(self.base_url and self.internal_secret)

    async def list_projects(self) -> list[WebtmuxProjectListItem]:
        """GET /api/internal/webtmux/projects，30s 缓存。"""
        if not self.enabled:
            return []

        cached = self._cache.get("projects:list")
        if cached is not None:
            return cached

        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(connect=1.5, read=3.0, write=3.0, pool=3.0),
                verify=not self.insecure_skip_verify,
            ) as client:
                resp = await client.get(
                    f"{self.base_url}/api/internal/webtmux/projects",
                    headers={"X-Internal-Secret": self.internal_secret},
                )
        except httpx.HTTPError as e:
            logger.warning(f"ai-work-testing 拉取项目列表失败: {type(e).__name__}: {e}")
            self._cache.set("projects:list", [], 60)
            return []

        if resp.status_code != 200:
            logger.warning(f"ai-work-testing 拉取项目列表失败: HTTP {resp.status_code}")
            self._cache.set("projects:list", [], 60)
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
        """GET /api/internal/webtmux/projects/{id}，30s 缓存（按 id 做 key）。"""
        if not self.enabled or not webtmux_id:
            return None

        cache_key = f"project:{webtmux_id}"
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(connect=1.5, read=3.0, write=3.0, pool=3.0),
                verify=not self.insecure_skip_verify,
            ) as client:
                resp = await client.get(
                    f"{self.base_url}/api/internal/webtmux/projects/{webtmux_id}",
                    headers={"X-Internal-Secret": self.internal_secret},
                )
        except httpx.HTTPError as e:
            logger.warning(f"ai-work-testing 拉取项目详情失败 ({webtmux_id}): {type(e).__name__}: {e}")
            self._cache.set(cache_key, None, 30)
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
    base_url=settings.testing_service_base_url,
    internal_secret=settings.internal_proxy_secret,
    insecure_skip_verify=settings.testing_service_insecure_skip_verify,
)
