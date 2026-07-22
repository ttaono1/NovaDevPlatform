"""
测试步骤模型

实现多协议测试步骤的多态存储设计

================================================================================
【设计说明】多协议 Step 存储解决方案
================================================================================

问题：如何在同一张表中存储 HTTP、MQTT、WAIT、SCRIPT 等不同类型的步骤数据？

方案：采用 **JSONB 多态 + 类型鉴别器** 设计

核心设计：
1. 使用 `step_type` 字段作为类型鉴别器
2. 使用 `step_config` (JSONB) 字段存储不同类型的配置数据
3. 在 Pydantic Schema 层通过 discriminator 实现多态验证

优点：
- 单表存储，避免多表 JOIN 带来的性能损耗
- JSONB 支持灵活的嵌套结构和索引
- 易于扩展新的步骤类型
- 执行引擎可根据 step_type 选择不同的处理器

step_config 结构示例：

HTTP_STEP:
{
    "method": "POST",
    "url": "https://api.example.com/login",
    "headers": {"Content-Type": "application/json"},
    "body": {"username": "{{username}}", "password": "{{password}}"},
    "timeout": 30
}

MQTT_STEP (PUBLISH):
{
    "action": "publish",
    "broker": "mqtt://broker.example.com:1883",
    "topic": "device/{{device_id}}/command",
    "payload": {"cmd": "turn_on"},
    "qos": 1,
    "retain": false,
    "certificate_id": "uuid-of-cert"
}

MQTT_STEP (SUBSCRIBE):
{
    "action": "subscribe",
    "broker": "mqtt://broker.example.com:1883",
    "topic": "device/+/status",
    "qos": 1
}

WAIT_STEP:
{
    "wait_type": "mqtt_message",
    "topic": "device/{{device_id}}/status",
    "match_condition": {"$.status": "online"},
    "timeout_seconds": 30
}

SCRIPT_STEP:
{
    "language": "python",
    "code": "ctx.set('token', response.json()['token'])",
    "timeout": 10
}

================================================================================
"""

import uuid
from enum import Enum
from typing import TYPE_CHECKING, Optional

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel, SoftDeleteMixin

if TYPE_CHECKING:
    from app.models.test_scenario import TestScenario
    from app.models.api_asset import ApiAsset
    from app.models.ui_element import UIElement


class StepType(str, Enum):
    """
    步骤类型枚举
    
    定义所有支持的测试步骤类型，用于多态处理。
    
    Attributes:
        HTTP: HTTP/HTTPS 请求步骤
        MQTT_PUBLISH: MQTT 发布消息步骤
        MQTT_SUBSCRIBE: MQTT 订阅步骤
        MQTT_WAIT: 等待 MQTT 消息步骤
        WEBSOCKET: WebSocket 通信步骤
        WAIT: 通用等待步骤（时间、条件）
        SCRIPT: 脚本执行步骤（Python/JS）
        ASSERTION: 独立断言步骤
        UI_ACTION: UI 操作步骤（仅 UI Suite）
    """
    HTTP = "http"
    MQTT_PUBLISH = "mqtt_publish"
    MQTT_SUBSCRIBE = "mqtt_subscribe"
    MQTT_WAIT = "mqtt_wait"
    MQTT_PUB_SUB = "mqtt_pub_sub"
    WEBSOCKET = "websocket"
    WAIT = "wait"
    SCRIPT = "script"
    ASSERTION = "assertion"
    UI_ACTION = "ui_action"


class TestStep(BaseModel, SoftDeleteMixin):
    """
    测试步骤（Test Step）
    
    **多态设计核心**：
    通过 `step_type` + `step_config` (JSONB) 实现多协议步骤的统一存储。
    - step_type: 步骤类型鉴别器
    - step_config: 类型相关的配置数据（结构因 step_type 而异）
    
    **执行流程**：
    1. 执行 pre_script（如有）
    2. 根据 step_type 选择对应的执行器处理 step_config
    3. 执行 extractors 提取变量
    4. 执行 assertions 进行断言
    5. 执行 post_script（如有）
    
    Attributes:
        id: UUID 主键
        name: 步骤名称
        description: 步骤描述
        order_index: 执行顺序索引
        is_enabled: 是否启用
        step_type: 步骤类型（核心鉴别器）
        step_config: 步骤配置（JSONB，结构因类型而异）
        extractors: 变量提取器配置
        assertions: 断言配置列表
        pre_script: 前置脚本
        post_script: 后置脚本
        scenario_id: 所属场景 ID
    
    Relationships:
        scenario: 所属测试场景
    """
    
    __tablename__ = "test_steps"
    
    # ============== 基本信息 ==============
    name: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
        comment="步骤名称",
    )
    
    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="步骤描述",
    )
    
    # ============== 排序与启用 ==============
    order_index: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
        comment="执行顺序索引",
    )
    
    is_enabled: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
        comment="是否启用",
    )
    
    # ============== 多态核心字段 ==============
    step_type: Mapped[StepType] = mapped_column(
        String(30),
        nullable=False,
        index=True,
        comment="步骤类型（http/mqtt_publish/mqtt_subscribe/wait/script 等）",
    )
    
    # 步骤配置（JSONB）
    # 不同 step_type 对应不同的 JSON 结构，详见文件顶部的设计说明
    step_config: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        comment="步骤配置（结构因 step_type 而异）",
    )
    
    # ============== 变量提取 ==============
    # extractors 结构示例：
    # [
    #     {"name": "token", "source": "body", "path": "$.data.token", "type": "jsonpath"},
    #     {"name": "session_id", "source": "header", "path": "X-Session-ID", "type": "header"}
    # ]
    extractors: Mapped[list[dict] | None] = mapped_column(
        JSONB,
        nullable=True,
        default=list,
        comment="变量提取器配置列表",
    )
    
    # ============== 断言配置 ==============
    # assertions 结构示例：
    # [
    #     {"type": "status_code", "expected": 200},
    #     {"type": "jsonpath", "path": "$.code", "operator": "eq", "expected": 0},
    #     {"type": "contains", "path": "$.message", "expected": "success"}
    # ]
    assertions: Mapped[list[dict] | None] = mapped_column(
        JSONB,
        nullable=True,
        default=list,
        comment="断言配置列表",
    )
    
    # ============== 脚本配置 ==============
    pre_script: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="前置脚本（Python）",
    )
    
    post_script: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="后置脚本（Python）",
    )
    
    # ============== 执行配置 ==============
    timeout_seconds: Mapped[int] = mapped_column(
        Integer,
        default=30,
        nullable=False,
        comment="步骤超时时间（秒）",
    )
    
    retry_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
        comment="失败重试次数",
    )
    
    continue_on_failure: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
        comment="失败是否继续执行",
    )

    is_run_once: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
        comment="是否仅执行一次（不受 DDT 或并发循环影响）",
    )
    
    scenario_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("test_scenarios.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="所属测试场景 ID",
    )
    
    asset_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("api_assets.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="来源资产 ID",
    )

    element_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ui_elements.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="关联的 UI 元素 ID",
    )

    # ============== 关联关系 ==============
    scenario: Mapped["TestScenario"] = relationship(
        "TestScenario",
        back_populates="steps",
    )
    
    asset: Mapped[Optional["ApiAsset"]] = relationship("ApiAsset")
    element: Mapped[Optional["UIElement"]] = relationship("UIElement")
    
    def __repr__(self) -> str:
        return f"<TestStep(id={self.id}, name={self.name}, type={self.step_type})>"
    
    @property
    def is_http_step(self) -> bool:
        """是否为 HTTP 步骤"""
        return self.step_type == StepType.HTTP
    
    @property
    def is_mqtt_step(self) -> bool:
        """是否为 MQTT 相关步骤"""
        return self.step_type in (
            StepType.MQTT_PUBLISH,
            StepType.MQTT_SUBSCRIBE,
            StepType.MQTT_WAIT,
            StepType.MQTT_PUB_SUB,
        )
    
    @property
    def is_ui_step(self) -> bool:
        """是否为 UI 步骤"""
        return self.step_type == StepType.UI_ACTION
