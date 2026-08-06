"""
Agent 服务模块

实现 Agent 的注册、发现与调度逻辑。

================================================================================
【设计说明】Agent 调度架构
================================================================================

Agent 是所有自动化与压测的唯一执行实体，后端只做调度、编排、状态管理。

Agent 类型：
- API Agent: 接口与 IoT 自动化执行 (HTTP/MQTT)
- UI Agent: 浏览器/WebView UI 自动化
- Load Agent: 并发/压力测试
- Sandbox Agent: 脚本执行/数据构造

调度规则：
1. 协议匹配优先
2. Agent 类型匹配
3. 最小负载优先
4. MQTT/UI 支持 Sticky Agent（同一场景/计划内复用同一 Agent）

【存储方式】
Agent 记录存在 Redis（app.core.redis.redis_client）里，每个 Agent 一个 Hash
（key: ui_automation:agent:{agent_id}），靠 EXPIRE 做心跳过期判定——超过
AGENT_TTL_SECONDS 没心跳，key 自动消失，视为离线，不需要额外的清理协程。
持久化历史记录（给"在线 Agent"管理页查询用）另见 app.modules.ui_automation.models。

================================================================================
"""

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from app.core.redis import redis_client

AGENT_KEY_PREFIX = "ui_automation:agent:"
AGENT_SCAN_PATTERN = f"{AGENT_KEY_PREFIX}*"
STICKY_KEY_PREFIX = "ui_automation:sticky:"

# 心跳过期时间：超过这个时长没收到心跳，Redis key 自动过期，视为离线
AGENT_TTL_SECONDS = 30
# sticky 映射保留时长：避免单个场景执行拖太久导致粘性失效，也避免映射永久残留
STICKY_TTL_SECONDS = 3600

# 设备占用状态 key：跟 Agent 记录同一套"Redis 存实时状态"的做法，
# app.modules.ui_automation.models.UIDevice 表只是持久化的注册表（静态信息）
DEVICE_KEY_PREFIX = "ui_automation:device:"
# 占用状态的 TTL 兜底：正常情况下 UIActionRunner 会在 finally 里主动 release_device()，
# 这个 TTL 只是防御 Worker/后端进程崩溃导致 release 永远不会被调用，占用状态卡死
# 一台设备再也分配不出去——跟 Agent 心跳过期是同一个"crash 兜底"思路
DEVICE_OCCUPANCY_TTL_SECONDS = 1800


class AgentType(str, Enum):
    """Agent 类型"""
    API = "api"      # 接口与 IoT
    UI = "ui"        # UI 自动化
    LOAD = "load"    # 压力测试
    SANDBOX = "sandbox"  # 脚本执行


class AgentStatus(str, Enum):
    """Agent 状态"""
    ONLINE = "online"
    OFFLINE = "offline"
    BUSY = "busy"
    MAINTENANCE = "maintenance"


@dataclass
class AgentInfo:
    """
    Agent 信息

    Attributes:
        agent_id: Agent 唯一标识
        name: Agent 名称
        agent_type: Agent 类型
        status: Agent 状态
        protocols: 支持的协议列表
        capabilities: 能力标签
        host: 主机地址
        port: 端口
        current_tasks: 当前执行中的任务数
        max_tasks: 最大并发任务数
        last_heartbeat: 最后心跳时间
        metadata: 扩展元数据
    """
    agent_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    name: str = ""
    agent_type: AgentType = AgentType.API
    status: AgentStatus = AgentStatus.OFFLINE
    protocols: list[str] = field(default_factory=list)
    capabilities: list[str] = field(default_factory=list)
    host: str = "localhost"
    port: int = 8080
    current_tasks: int = 0
    max_tasks: int = 10
    last_heartbeat: datetime | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def is_available(self) -> bool:
        """是否可用"""
        return (
            self.status == AgentStatus.ONLINE
            and self.current_tasks < self.max_tasks
        )

    @property
    def load_factor(self) -> float:
        """负载因子 (0.0 - 1.0)"""
        if self.max_tasks == 0:
            return 1.0
        return self.current_tasks / self.max_tasks

    def to_redis_hash(self) -> dict[str, str]:
        """序列化成 Redis Hash 能存的 {str: str} 映射"""
        return {
            "agent_id": self.agent_id,
            "name": self.name,
            "agent_type": self.agent_type.value,
            "status": self.status.value,
            "protocols": json.dumps(self.protocols),
            "capabilities": json.dumps(self.capabilities),
            "host": self.host,
            "port": str(self.port),
            "current_tasks": str(self.current_tasks),
            "max_tasks": str(self.max_tasks),
            "last_heartbeat": self.last_heartbeat.isoformat() if self.last_heartbeat else "",
            "metadata": json.dumps(self.metadata),
        }

    @classmethod
    def from_redis_hash(cls, data: dict[str, str]) -> "AgentInfo":
        """从 Redis HGETALL 返回的 {str: str} 映射还原"""
        return cls(
            agent_id=data["agent_id"],
            name=data.get("name", ""),
            agent_type=AgentType(data.get("agent_type", AgentType.API.value)),
            status=AgentStatus(data.get("status", AgentStatus.OFFLINE.value)),
            protocols=json.loads(data.get("protocols") or "[]"),
            capabilities=json.loads(data.get("capabilities") or "[]"),
            host=data.get("host", "localhost"),
            port=int(data.get("port") or 8080),
            current_tasks=int(data.get("current_tasks") or 0),
            max_tasks=int(data.get("max_tasks") or 10),
            last_heartbeat=(
                datetime.fromisoformat(data["last_heartbeat"])
                if data.get("last_heartbeat") else None
            ),
            metadata=json.loads(data.get("metadata") or "{}"),
        )


class AgentRegistry:
    """
    Agent 注册表

    管理所有已注册的 Agent，提供发现和选择功能。存储在 Redis 里（见模块顶部
    说明），所有方法都是 async——心跳过期靠 Redis key TTL 自动完成，不需要
    额外的清理协程。

    Example:
        ```python
        registry = AgentRegistry()

        agent = AgentInfo(
            name="ui-agent-1",
            agent_type=AgentType.UI,
            protocols=["ui"],
        )
        await registry.register(agent)

        agent = await registry.find_agent(
            step_type="ui_action",
            agent_type=AgentType.UI,
        )
        ```
    """

    def _agent_key(self, agent_id: str) -> str:
        return f"{AGENT_KEY_PREFIX}{agent_id}"

    def _sticky_key(self, sticky_key: str) -> str:
        return f"{STICKY_KEY_PREFIX}{sticky_key}"

    # ============== 注册与注销 ==============

    async def register(self, agent: AgentInfo) -> str:
        """
        注册 Agent

        Args:
            agent: Agent 信息

        Returns:
            agent_id
        """
        agent.status = AgentStatus.ONLINE
        agent.last_heartbeat = datetime.now(timezone.utc)

        key = self._agent_key(agent.agent_id)
        await redis_client.hset(key, mapping=agent.to_redis_hash())
        await redis_client.expire(key, AGENT_TTL_SECONDS)

        return agent.agent_id

    async def unregister(self, agent_id: str) -> bool:
        """
        注销 Agent

        Args:
            agent_id: Agent ID

        Returns:
            是否成功
        """
        deleted = await redis_client.delete(self._agent_key(agent_id))
        return bool(deleted)

    async def heartbeat(self, agent_id: str) -> bool:
        """
        更新心跳（同时刷新过期时间，让 Agent 保持在线）

        Args:
            agent_id: Agent ID

        Returns:
            是否成功（Agent 不存在/已过期则返回 False）
        """
        key = self._agent_key(agent_id)
        if not await redis_client.exists(key):
            return False
        await redis_client.hset(key, "last_heartbeat", datetime.now(timezone.utc).isoformat())
        await redis_client.expire(key, AGENT_TTL_SECONDS)
        return True

    async def update_status(self, agent_id: str, status: AgentStatus) -> bool:
        """更新 Agent 状态"""
        key = self._agent_key(agent_id)
        if not await redis_client.exists(key):
            return False
        await redis_client.hset(key, "status", status.value)
        return True

    # ============== 发现与选择 ==============

    async def find_agent(
        self,
        step_type: str | None = None,
        agent_type: AgentType | None = None,
        sticky_key: str | None = None,
        required_capability: str | None = None,
        require_display: bool = False,
    ) -> AgentInfo | None:
        """
        查找合适的 Agent

        **调度规则**：
        1. Sticky 优先：如果有 sticky_key 且之前分配过 Agent，优先复用（但要求这个
           Agent 仍然满足 required_capability/require_display，不然二期上线前建的旧
           sticky 记录可能指向一个平台不对/没有显示环境的 Agent，硬复用就把移动端任务
           发去了 Web Worker，或者把调试模式任务发去了没有 GUI 的机器）
        2. 协议匹配：根据 step_type 筛选支持该协议的 Agent
        3. 类型匹配：根据 agent_type 筛选
        3.5 能力匹配：根据 required_capability 筛选（platform=android/ios 时用，
            web 场景不强制——兼容还没声明 capabilities 的旧 Web Agent）
        3.6 显示环境匹配：require_display=True 时要求 Agent.capabilities 包含
            "has_display"（调试模式用，见 ui-worker/src/displayDetect.ts）
        4. 最小负载：选择负载最低的 Agent

        Args:
            step_type: 步骤类型 (e.g., "http", "mqtt_publish")
            agent_type: Agent 类型
            sticky_key: Sticky 键（场景 ID 或计划 ID）
            required_capability: 要求 Agent.capabilities 里必须包含的能力标签
                （如 "android"/"ios"，见 app/modules/ui_automation/agent_service.py
                AgentInfo.capabilities 的用法约定）
            require_display: 要求 Agent.capabilities 包含 "has_display"（调试模式/
                打开调试页面这类需要有头浏览器的场景要传 True）

        Returns:
            匹配的 Agent，无匹配返回 None
        """
        # 1. Sticky 优先
        if sticky_key:
            sticky_agent_id = await redis_client.get(self._sticky_key(sticky_key))
            if sticky_agent_id:
                agent = await self.get_agent(sticky_agent_id)
                if agent and agent.is_available and (
                    not required_capability or required_capability in agent.capabilities
                ) and (not require_display or "has_display" in agent.capabilities):
                    return agent

        # 2. 筛选候选 Agent
        candidates = await self.list_agents(agent_type=agent_type, status=AgentStatus.ONLINE)
        candidates = [a for a in candidates if a.is_available]

        if step_type:
            protocol = self._step_type_to_protocol(step_type)
            if protocol:
                candidates = [a for a in candidates if protocol in a.protocols]

        if required_capability:
            candidates = [a for a in candidates if required_capability in a.capabilities]

        if require_display:
            candidates = [a for a in candidates if "has_display" in a.capabilities]

        if not candidates:
            return None

        # 3. 最小负载选择
        candidates.sort(key=lambda a: a.load_factor)
        selected = candidates[0]

        # 4. 记录 Sticky
        if sticky_key:
            await redis_client.set(self._sticky_key(sticky_key), selected.agent_id, ex=STICKY_TTL_SECONDS)

        return selected

    def _step_type_to_protocol(self, step_type: str) -> str | None:
        """步骤类型映射到协议"""
        mapping = {
            "http": "http",
            "mqtt_publish": "mqtt",
            "mqtt_subscribe": "mqtt",
            "mqtt_wait": "mqtt",
            "mqtt_pub_sub": "mqtt",
            "websocket": "websocket",
            "ui_action": "ui",
        }
        return mapping.get(step_type)

    async def get_agent(self, agent_id: str) -> AgentInfo | None:
        """获取 Agent 信息"""
        data = await redis_client.hgetall(self._agent_key(agent_id))
        if not data:
            return None
        return AgentInfo.from_redis_hash(data)

    async def list_agents(
        self,
        agent_type: AgentType | None = None,
        status: AgentStatus | None = None,
    ) -> list[AgentInfo]:
        """
        列出 Agent（SCAN 所有未过期的 Agent key，逐个取回）

        Args:
            agent_type: 按类型筛选
            status: 按状态筛选

        Returns:
            Agent 列表
        """
        result: list[AgentInfo] = []
        async for key in redis_client.scan_iter(match=AGENT_SCAN_PATTERN):
            data = await redis_client.hgetall(key)
            if not data:
                continue
            agent = AgentInfo.from_redis_hash(data)
            if agent_type and agent.agent_type != agent_type:
                continue
            if status and agent.status != status:
                continue
            result.append(agent)
        return result

    # ============== 任务管理 ==============

    async def acquire_task(self, agent_id: str) -> bool:
        """
        获取任务槽位

        Args:
            agent_id: Agent ID

        Returns:
            是否成功
        """
        agent = await self.get_agent(agent_id)
        if not agent or agent.current_tasks >= agent.max_tasks:
            return False
        key = self._agent_key(agent_id)
        new_count = await redis_client.hincrby(key, "current_tasks", 1)
        if new_count > agent.max_tasks:
            # 并发注册的兜底：超了就补偿性地减回去，视为获取失败
            await redis_client.hincrby(key, "current_tasks", -1)
            return False
        return True

    async def release_task(self, agent_id: str) -> bool:
        """
        释放任务槽位

        Args:
            agent_id: Agent ID

        Returns:
            是否成功
        """
        key = self._agent_key(agent_id)
        if not await redis_client.exists(key):
            return False
        new_count = await redis_client.hincrby(key, "current_tasks", -1)
        if new_count < 0:
            await redis_client.hset(key, "current_tasks", "0")
        return True

    async def clear_sticky(self, sticky_key: str) -> None:
        """清除 Sticky 映射"""
        await redis_client.delete(self._sticky_key(sticky_key))

    # ============== 设备占用（审计缺口补充）==============
    # 这里只做 Redis 层面的原子占用/释放，"设备表里有哪些候选设备"这个 DB 查询交给
    # 调用方（runner.py，已经有数据库会话）——AgentRegistry 保持纯 Redis、不碰数据库的
    # 现有风格，不在这里引入 SQLAlchemy 依赖。

    def _device_key(self, device_id: str) -> str:
        return f"{DEVICE_KEY_PREFIX}{device_id}"

    async def claim_device(self, device_id: str, execution_id: str, concurrency_limit: int = 1) -> bool:
        """
        原子占用一台设备，跟 acquire_task() 同样的 HINCRBY 手法（concurrency_limit
        通常是 1，行为上等同"要么占到要么占不到"；>1 时允许多个执行同时占用，预留
        给未来可能的多开模拟器场景）。

        成功占用会顺带写一个 TTL，防御 Worker/后端崩溃导致 release_device() 永远
        不被调用、设备卡死分配不出去——正常路径下 runner.py 的 finally 会主动释放，
        这个 TTL 只是兜底，不代表"占用满 30 分钟自动强制抢占"的正常调度行为。
        """
        key = self._device_key(device_id)
        new_count = await redis_client.hincrby(key, "current_occupancy", 1)
        if new_count > concurrency_limit:
            await redis_client.hincrby(key, "current_occupancy", -1)
            return False
        await redis_client.hset(key, "last_execution_id", execution_id)
        await redis_client.expire(key, DEVICE_OCCUPANCY_TTL_SECONDS)
        return True

    async def release_device(self, device_id: str) -> None:
        """释放设备占用（幂等，重复释放/释放没占用过的设备都不报错）"""
        key = self._device_key(device_id)
        if not await redis_client.exists(key):
            return
        new_count = await redis_client.hincrby(key, "current_occupancy", -1)
        if new_count <= 0:
            await redis_client.delete(key)


# ============== 全局注册表 ==============

_registry: AgentRegistry | None = None


def get_agent_registry() -> AgentRegistry:
    """获取全局 Agent 注册表"""
    global _registry
    if _registry is None:
        _registry = AgentRegistry()
    return _registry


# ============== Agent 服务 ==============

class AgentService:
    """
    Agent 服务

    提供 Agent 相关的业务操作。
    """

    def __init__(self, registry: AgentRegistry | None = None):
        self._registry = registry or get_agent_registry()

    async def register_agent(
        self,
        name: str,
        agent_type: AgentType,
        protocols: list[str],
        host: str = "localhost",
        port: int = 8080,
        capabilities: list[str] | None = None,
        max_tasks: int = 10,
        agent_id: str | None = None,
    ) -> AgentInfo:
        """注册新 Agent（agent_id 留空则自动生成，传入则用于 Worker 重启后复用同一身份重新注册）"""
        agent = AgentInfo(
            agent_id=agent_id or str(uuid.uuid4()),
            name=name,
            agent_type=agent_type,
            protocols=protocols,
            host=host,
            port=port,
            capabilities=capabilities or [],
            max_tasks=max_tasks,
        )
        await self._registry.register(agent)
        return agent

    async def find_agent_for_step(
        self,
        step_type: str,
        scenario_id: str | None = None,
        platform: str | None = None,
        require_display: bool = False,
    ) -> AgentInfo | None:
        """
        为步骤查找合适的 Agent

        platform: 场景的执行平台（web/android/ios，见 TestScenario.platform）。
        platform="web" 或 None 时不做能力过滤——兼容还没在 capabilities 里显式声明
        "web" 的旧 Worker（二期上线前注册的 Web Agent），避免升级当天调度不到。
        platform 是 android/ios 时必须严格过滤，不然移动端步骤会被错误路由给
        Web-only 的 Worker（Web Worker 没装 @midscene/android/ios，跑起来就是错误）。

        require_display: 调试模式（debug_visible）用——要求 Agent 声明了
        "has_display" 能力（ui-worker 自动探测上报，见 displayDetect.ts），
        避免有头浏览器任务被发去没有图形环境的机器导致 Worker 端崩溃。
        """
        # 确定 Agent 类型
        agent_type = self._infer_agent_type(step_type)

        # 确定 Sticky Key（MQTT 和 UI 需要 Sticky）
        sticky_key = None
        if step_type in ("mqtt_publish", "mqtt_subscribe", "mqtt_wait", "mqtt_pub_sub", "ui_action"):
            sticky_key = scenario_id

        required_capability = platform if platform and platform != "web" else None

        return await self._registry.find_agent(
            step_type=step_type,
            agent_type=agent_type,
            sticky_key=sticky_key,
            required_capability=required_capability,
            require_display=require_display,
        )

    def _infer_agent_type(self, step_type: str) -> AgentType:
        """根据步骤类型推断 Agent 类型"""
        if step_type == "ui_action":
            return AgentType.UI
        elif step_type == "script":
            return AgentType.SANDBOX
        else:
            return AgentType.API

    async def heartbeat(self, agent_id: str) -> bool:
        """更新心跳"""
        return await self._registry.heartbeat(agent_id)

    async def update_status(self, agent_id: str, status: AgentStatus) -> bool:
        """更新状态"""
        return await self._registry.update_status(agent_id, status)

    async def list_agents(
        self,
        agent_type: AgentType | None = None,
        status: AgentStatus | None = None,
    ) -> list[AgentInfo]:
        """列出 Agent"""
        return await self._registry.list_agents(agent_type=agent_type, status=status)

    async def get_agent(self, agent_id: str) -> AgentInfo | None:
        """获取单个 Agent"""
        return await self._registry.get_agent(agent_id)

    async def unregister_agent(self, agent_id: str) -> bool:
        """注销 Agent"""
        return await self._registry.unregister(agent_id)

    async def acquire_task(self, agent_id: str) -> bool:
        """占用一个任务槽位"""
        return await self._registry.acquire_task(agent_id)

    async def release_task(self, agent_id: str) -> bool:
        """释放一个任务槽位"""
        return await self._registry.release_task(agent_id)

    async def claim_device(self, device_id: str, execution_id: str, concurrency_limit: int = 1) -> bool:
        """占用一台设备（原子操作）"""
        return await self._registry.claim_device(device_id, execution_id, concurrency_limit)

    async def release_device(self, device_id: str) -> None:
        """释放一台设备"""
        await self._registry.release_device(device_id)
