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

================================================================================
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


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


class AgentRegistry:
    """
    Agent 注册表
    
    管理所有已注册的 Agent，提供发现和选择功能。
    
    **存储方式**：
    - 开发/测试：内存 Dict
    - 生产环境：Redis（支持分布式）
    
    Example:
        ```python
        registry = AgentRegistry()
        
        # 注册 Agent
        agent = AgentInfo(
            name="api-agent-1",
            agent_type=AgentType.API,
            protocols=["http", "mqtt"],
        )
        registry.register(agent)
        
        # 发现 Agent
        agent = registry.find_agent(
            step_type="mqtt_publish",
            agent_type=AgentType.API,
        )
        ```
    """
    
    def __init__(self):
        # 内存存储（生产环境替换为 Redis）
        self._agents: dict[str, AgentInfo] = {}
        
        # Sticky Agent 映射（场景/计划 -> Agent）
        self._sticky_map: dict[str, str] = {}
    
    # ============== 注册与注销 ==============
    
    def register(self, agent: AgentInfo) -> str:
        """
        注册 Agent
        
        Args:
            agent: Agent 信息
        
        Returns:
            agent_id
        """
        agent.status = AgentStatus.ONLINE
        agent.last_heartbeat = datetime.now(timezone.utc)
        self._agents[agent.agent_id] = agent
        
        print(f"[Agent] Registered: {agent.name} ({agent.agent_type.value})")
        return agent.agent_id
    
    def unregister(self, agent_id: str) -> bool:
        """
        注销 Agent
        
        Args:
            agent_id: Agent ID
        
        Returns:
            是否成功
        """
        if agent_id in self._agents:
            agent = self._agents.pop(agent_id)
            print(f"[Agent] Unregistered: {agent.name}")
            return True
        return False
    
    def heartbeat(self, agent_id: str) -> bool:
        """
        更新心跳
        
        Args:
            agent_id: Agent ID
        
        Returns:
            是否成功
        """
        if agent_id in self._agents:
            self._agents[agent_id].last_heartbeat = datetime.now(timezone.utc)
            return True
        return False
    
    def update_status(self, agent_id: str, status: AgentStatus) -> bool:
        """更新 Agent 状态"""
        if agent_id in self._agents:
            self._agents[agent_id].status = status
            return True
        return False
    
    # ============== 发现与选择 ==============
    
    def find_agent(
        self,
        step_type: str | None = None,
        agent_type: AgentType | None = None,
        sticky_key: str | None = None,
    ) -> AgentInfo | None:
        """
        查找合适的 Agent
        
        **调度规则**：
        1. Sticky 优先：如果有 sticky_key 且之前分配过 Agent，优先复用
        2. 协议匹配：根据 step_type 筛选支持该协议的 Agent
        3. 类型匹配：根据 agent_type 筛选
        4. 最小负载：选择负载最低的 Agent
        
        Args:
            step_type: 步骤类型 (e.g., "http", "mqtt_publish")
            agent_type: Agent 类型
            sticky_key: Sticky 键（场景 ID 或计划 ID）
        
        Returns:
            匹配的 Agent，无匹配返回 None
        """
        # 1. Sticky 优先
        if sticky_key and sticky_key in self._sticky_map:
            sticky_agent_id = self._sticky_map[sticky_key]
            if sticky_agent_id in self._agents:
                agent = self._agents[sticky_agent_id]
                if agent.is_available:
                    return agent
        
        # 2. 筛选候选 Agent
        candidates: list[AgentInfo] = []
        
        for agent in self._agents.values():
            if not agent.is_available:
                continue
            
            # 类型匹配
            if agent_type and agent.agent_type != agent_type:
                continue
            
            # 协议匹配
            if step_type:
                protocol = self._step_type_to_protocol(step_type)
                if protocol and protocol not in agent.protocols:
                    continue
            
            candidates.append(agent)
        
        if not candidates:
            return None
        
        # 3. 最小负载选择
        candidates.sort(key=lambda a: a.load_factor)
        selected = candidates[0]
        
        # 4. 记录 Sticky
        if sticky_key:
            self._sticky_map[sticky_key] = selected.agent_id
        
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
    
    def get_agent(self, agent_id: str) -> AgentInfo | None:
        """获取 Agent 信息"""
        return self._agents.get(agent_id)
    
    def list_agents(
        self,
        agent_type: AgentType | None = None,
        status: AgentStatus | None = None,
    ) -> list[AgentInfo]:
        """
        列出 Agent
        
        Args:
            agent_type: 按类型筛选
            status: 按状态筛选
        
        Returns:
            Agent 列表
        """
        result = []
        for agent in self._agents.values():
            if agent_type and agent.agent_type != agent_type:
                continue
            if status and agent.status != status:
                continue
            result.append(agent)
        return result
    
    # ============== 任务管理 ==============
    
    def acquire_task(self, agent_id: str) -> bool:
        """
        获取任务槽位
        
        Args:
            agent_id: Agent ID
        
        Returns:
            是否成功
        """
        if agent_id in self._agents:
            agent = self._agents[agent_id]
            if agent.current_tasks < agent.max_tasks:
                agent.current_tasks += 1
                return True
        return False
    
    def release_task(self, agent_id: str) -> bool:
        """
        释放任务槽位
        
        Args:
            agent_id: Agent ID
        
        Returns:
            是否成功
        """
        if agent_id in self._agents:
            agent = self._agents[agent_id]
            if agent.current_tasks > 0:
                agent.current_tasks -= 1
                return True
        return False
    
    def clear_sticky(self, sticky_key: str) -> None:
        """清除 Sticky 映射"""
        self._sticky_map.pop(sticky_key, None)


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
    ) -> AgentInfo:
        """注册新 Agent"""
        agent = AgentInfo(
            name=name,
            agent_type=agent_type,
            protocols=protocols,
            host=host,
            port=port,
            capabilities=capabilities or [],
            max_tasks=max_tasks,
        )
        self._registry.register(agent)
        return agent
    
    async def find_agent_for_step(
        self,
        step_type: str,
        scenario_id: str | None = None,
    ) -> AgentInfo | None:
        """为步骤查找合适的 Agent"""
        # 确定 Agent 类型
        agent_type = self._infer_agent_type(step_type)
        
        # 确定 Sticky Key（MQTT 和 UI 需要 Sticky）
        sticky_key = None
        if step_type in ("mqtt_publish", "mqtt_subscribe", "mqtt_wait", "mqtt_pub_sub", "ui_action"):
            sticky_key = scenario_id
        
        return self._registry.find_agent(
            step_type=step_type,
            agent_type=agent_type,
            sticky_key=sticky_key,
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
        return self._registry.heartbeat(agent_id)
    
    async def update_status(self, agent_id: str, status: AgentStatus) -> bool:
        """更新状态"""
        return self._registry.update_status(agent_id, status)
