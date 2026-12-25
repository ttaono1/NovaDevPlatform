"""
UI 自动化 Agent 持久化注册记录

实时状态（是否在线、当前负载）由 Redis 里的 AgentRegistry 管理（见
app/services/agent_service.py）；这张表是它的持久化副本，专门给"在线 Agent"
管理页面查询用（含历史/离线记录），不参与调度决策的实时判断。
"""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String
from sqlalchemy.dialects.postgresql import JSONB

from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel


class UIAgentInstance(BaseModel):
    """
    UI Agent Worker 的持久化注册记录

    Attributes:
        agent_id: Worker 自报的唯一标识（与 Redis 里的 AgentInfo.agent_id 对应）
        name: Agent 名称
        agent_type: Agent 类型（api/ui/load/sandbox，与 agent_service.AgentType 对应）
        host: Worker 主机地址
        capabilities: 支持的平台/能力标签列表
        max_tasks: 最大并发任务数
        current_tasks: 当前执行中的任务数（最近一次心跳快照，非实时）
        is_online: 最近一次心跳是否判定在线（供列表页快速筛选，实时状态仍以 Redis 为准）
        last_heartbeat_at: 最后一次心跳时间
        alias: 管理员自定义别名，只在「Agent 管理」页手动改，_upsert_agent_instance()
            心跳同步时不会碰这个字段——name 是 Worker 自报的（很多时候是机器名/默认值，
            分不清具体是哪台机器），alias 分开存，才不会被下一次心跳覆盖掉
    """

    __tablename__ = "ui_agent_instances"

    agent_id: Mapped[str] = mapped_column(
        String(64),
        unique=True,
        index=True,
        nullable=False,
        comment="Agent 唯一标识（与 Redis AgentInfo.agent_id 对应）",
    )

    name: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
        comment="Agent 名称",
    )

    agent_type: Mapped[str] = mapped_column(
        String(20),
        default="ui",
        server_default="ui",
        nullable=False,
        comment="Agent 类型: api/ui/load/sandbox",
    )

    host: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
        comment="Worker 主机地址",
    )

    capabilities: Mapped[list[str] | None] = mapped_column(
        JSONB,
        nullable=True,
        default=list,
        comment="支持的平台/能力标签列表，如 ['web']",
    )

    max_tasks: Mapped[int] = mapped_column(
        Integer,
        default=10,
        nullable=False,
        comment="最大并发任务数",
    )

    current_tasks: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
        comment="当前执行中的任务数（心跳时上报的快照，非实时）",
    )

    is_online: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False,
        comment="最近一次心跳是否判定在线",
    )

    last_heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="最后一次心跳时间",
    )

    alias: Mapped[str | None] = mapped_column(
        String(200),
        nullable=True,
        comment="管理员自定义别名，展示优先于 name；只能从管理页手动改，不受心跳同步覆盖",
    )

    def __repr__(self) -> str:
        return f"<UIAgentInstance(agent_id={self.agent_id}, name={self.name}, online={self.is_online})>"


class UIModelFamilyRule(BaseModel):
    """
    模型名 -> Midscene MIDSCENE_MODEL_FAMILY 的匹配规则

    选了哪个 AI 模型只知道 model 字段是个字符串（如 "GLM-4.6V"），Midscene 执行视觉
    定位时还需要知道这个模型属于哪个"家族"才能正确解析返回的坐标格式——这个映射关系
    不是数据库能自动推导的，也不该硬编码在前端下拉框或 Worker 代码里（每加一个新模型
    都要改代码/发版），所以做成一张用户可维护的规则表：关键字（大小写不敏感，模型名
    包含即算命中）+ 对应 family 值 + 优先级，页面上能直接增删改，新模型不需要改代码。
    """

    __tablename__ = "ui_model_family_rules"

    keyword: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        comment="匹配关键字：模型名（不区分大小写）包含这个字符串就命中，如 'qwen3'",
    )

    model_family: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        comment="命中后下发给 Worker 的 MIDSCENE_MODEL_FAMILY 值，如 'qwen3-vl'",
    )

    order_index: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
        comment="匹配优先级，数值小的先匹配（关键字有包含关系时，更具体的排前面，"
                "如 'qwen3' 要排在 'qwen' 前面，否则永远先命中 'qwen'）",
    )

    def __repr__(self) -> str:
        return f"<UIModelFamilyRule(keyword={self.keyword}, model_family={self.model_family})>"


class UIDevice(BaseModel):
    """
    移动端物理设备注册表（二期审计发现的缺口补充：之前设备连接信息只能靠 Worker
    自己 .env 里配一个固定 UDID/WDA 地址，没有统一管理入口，也没法支持"一个 Worker
    管理多台设备、按需分配"）。

    这张表只是"注册表"——静态信息（这台设备是什么、怎么连），不代表实时占用状态；
    跟 UIAgentInstance/AgentInfo 是同一套"DB 持久化 + Redis 实时状态"配对模式：
    实时的"现在被哪个执行占着"存在 Redis 里（见 agent_service.py 的设备占用方法），
    这张表挂了也不影响正在跑的执行，只是新执行挑不到设备。

    Attributes:
        name: 显示名，用户自己起（如"测试机-Pixel7"）
        platform: android/ios
        identifier: 连接标识，人类可读的唯一标识——Android 是 UDID，iOS 是
            "wda_host:wda_port" 拼成的字符串，只用于列表展示/去重，不是实际连接参数
        config: 实际连接参数，JSONB，按 platform 结构不同：
            Android: {"udid": "..."}
            iOS: {"wda_host": "...", "wda_port": 8100}
        agent_id: 这台设备物理上（USB/局域网）只有哪个 Agent 能连到，跟
            UIAgentInstance.agent_id 同一个值域，不建外键（Agent 可能重启换 id，
            应用层保证一致性，不做级联约束——跟 UIAgentInstance 现有风格一致）
        concurrency_limit: 同时最多支持几个执行占用这台设备，默认 1（移动端物理
            设备正常就是 1，预留字段给未来可能的多开模拟器场景）
        is_enabled: 管理员可临时禁用（维护中/借出去了），不需要删除记录
    """

    __tablename__ = "ui_devices"

    name: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
        comment="设备显示名",
    )

    platform: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        comment="android/ios",
    )

    identifier: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
        comment="连接标识：Android 是 UDID，iOS 是 wda_host:wda_port，仅用于展示/去重",
    )

    config: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        comment="实际连接参数：Android {udid}，iOS {wda_host, wda_port}",
    )

    agent_id: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        comment="这台设备归属哪个 Agent 管理（不建外键，跟 UIAgentInstance.agent_id 同值域）",
    )

    concurrency_limit: Mapped[int] = mapped_column(
        Integer,
        default=1,
        server_default="1",
        nullable=False,
        comment="同时最多支持几个执行占用，移动端物理设备默认 1",
    )

    is_enabled: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default="true",
        nullable=False,
        comment="是否启用，禁用后不会被调度选中",
    )

    def __repr__(self) -> str:
        return f"<UIDevice(name={self.name}, platform={self.platform}, identifier={self.identifier})>"
