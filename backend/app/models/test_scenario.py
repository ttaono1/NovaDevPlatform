"""
测试场景模型

实现测试场景（Scenario）的管理
"""

import uuid
from enum import Enum
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel, SoftDeleteMixin, UserTrackingMixin

if TYPE_CHECKING:
    from app.models.test_suite import TestSuite
    from app.models.test_step import TestStep


class ScenarioStatus(str, Enum):
    """场景状态枚举"""
    DRAFT = "draft"
    READY = "ready"
    DISABLED = "disabled"

class DataSourceType(str, Enum):
    """数据驱动来源类型"""
    MANUAL = "manual"
    INLINE = "inline"
    JSON_FILE = "json_file"
    CSV_FILE = "csv_file"


class TestScenario(BaseModel, SoftDeleteMixin, UserTrackingMixin):
    """
    测试场景（Scenario）
    
    **核心设计理念**：
    Scenario 是测试步骤（Step）的容器，表示一个完整的测试流程。
    同一个 Scenario 内的 Step 共享执行上下文（变量、连接等）。
    
    **变量作用域**：
    - scenario_vars: 场景级变量，所有 Step 可读写
    - Step 可以从响应中提取变量并写入 scenario_vars
    
    Attributes:
        id: UUID 主键
        name: 场景名称
        description: 场景描述
        project_id: 所属项目 ID (可选)
        module_id: 所属模块 ID (可选)
        order_index: 排序索引
        status: 场景状态
        timeout_seconds: 超时时间（秒）
        retry_count: 失败重试次数
        variables: 场景级变量定义
        data_table: 数据驱动表
        data_source_type: 数据来源类型
        setup_hooks: Setup 前置钩子配置
        teardown_hooks: Teardown 后置钩子配置
    
    Relationships:
        steps: 包含的测试步骤
    """
    
    __tablename__ = "test_scenarios"
    
    # ============== 基本信息 ==============
    name: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
        comment="场景名称",
    )
    
    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="场景描述",
    )
    
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
        comment="所属项目 ID（为空则为全局公共场景）",
    )
    
    module_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("api_modules.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="所属模块树节点 ID",
    )
    
    suite_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("test_suites.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
        comment="所属测试集合 ID",
    )

    environment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("environments.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="执行环境 ID(不配则跟随顶部激活环境)",
    )

    # ============== 排序与状态 ==============
    order_index: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
        comment="排序索引",
    )
    
    status: Mapped[ScenarioStatus] = mapped_column(
        String(20),
        default=ScenarioStatus.DRAFT,
        nullable=False,
        comment="场景状态",
    )
    
    # ============== 执行配置 ==============
    timeout_seconds: Mapped[int] = mapped_column(
        Integer,
        default=300,
        nullable=False,
        comment="超时时间（秒）",
    )
    
    retry_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
        comment="失败重试次数",
    )
    
    continue_on_failure: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
        comment="失败是否继续执行后续步骤",
    )
    
    category: Mapped[str] = mapped_column(
        String(20),
        default="api",
        server_default="api",
        nullable=False,
        comment="场景类别: api/ui",
    )

    # ============== 空间 ==============
    space: Mapped[str] = mapped_column(
        String(20),
        default="baseline",
        server_default="baseline",
        nullable=False,
        comment="空间: baseline/dev/test",
    )

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="归属人ID(dev 空间=个人场景归属人;baseline/test 回填为创建人,仅作展示)",
    )

    source_scenario_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("test_scenarios.id", ondelete="SET NULL"),
        nullable=True,
        comment="来源场景ID(baseline↔test 拷贝/合入溯源锚点,与 ApiAsset.source_asset_id 同构)",
    )

    # ============== UI 自动化多端配置（category=ui 时生效） ==============
    platform: Mapped[str] = mapped_column(
        String(20),
        default="web",
        server_default="web",
        nullable=False,
        comment="UI 场景执行平台: web/android/ios，仅 category=ui 时有意义",
    )

    device_requirement: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="设备需求: 留空=自动分配任意空闲 Agent，非空则指定设备/Agent 特征。"
                "目前用到的 key：debug_visible(调试模式)、auto_grant_permissions(移动端"
                "权限预授权列表)、device_id(预选具体设备，对应 UIDevice.id，指定后严格"
                "定向到这台设备+它归属的 Agent，不做负载均衡/静默换设备)",
    )

    app_launch_policy: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="移动端 App 初始化策略(reset_mode: no_reset/full_reset, app_install_url 等)，"
                "一期(Web-only)不使用，为二期移动端接入预留字段",
    )

    # ============== 性能测试配置 ==============
    is_perf_test: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
        comment="是否为性能压测模式",
    )
    
    concurrency_count: Mapped[int] = mapped_column(
        Integer,
        default=1,
        nullable=False,
        comment="并发数（压力测试时有效）",
    )

    perf_iteration_count: Mapped[int] = mapped_column(
        Integer,
        default=1,
        nullable=False,
        comment="总迭代次数（压力测试时有效，仅 perf_stop_mode='iterations' 时生效）",
    )

    perf_stop_mode: Mapped[str] = mapped_column(
        String(20),
        default="iterations",
        nullable=False,
        comment="压测停止条件(二选一): iterations(按迭代数)/duration(按时长)",
    )

    ramp_up_seconds: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
        comment="渐进加压秒数,按迭代数模式下前端强制为0(瞬间拉满并发)",
    )

    duration_seconds: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="压测持续时间(秒),仅 perf_stop_mode='duration' 时生效",
    )

    perf_mode: Mapped[str] = mapped_column(
        String(20),
        default="link",
        server_default="link",
        nullable=False,
        comment="压测模式: link(链路混合压测)/individual(独立单接口依次压测)",
    )

    enable_self_healing: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False,
        comment="是否启用执行自愈: 场景执行失败时是否允许AI诊断并生成候选补丁",
    )

    self_healing_model_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ai_model_configs.id", ondelete="SET NULL"),
        nullable=True,
        comment="执行自愈用的AI模型:开启enable_self_healing时必须绑定,避免'开了自愈却没有可用模型'"
                "这种执行时才发现、只在后台日志里静默跳过的半吊子状态",
    )

    self_healing_prompt_content: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        comment="执行自愈用的自定义提示词内容(场景设置里预览/编辑过的),为空则用系统默认"
                "type=self_healing_diagnose模板(跟随模板后续更新,不用每个场景各自维护一份)",
    )

    # ============== DDT 核心配置 ==============
    data_table: Mapped[list[dict] | None] = mapped_column(
        JSONB,
        nullable=True,
        default=list,
        comment="数据驱动表: [{user:'a',pwd:'1'}, ...]",
    )
    
    data_source_type: Mapped[DataSourceType] = mapped_column(
        String(20),
        default=DataSourceType.MANUAL,
        nullable=False,
        comment="数据驱动来源类型",
    )
    
    setup_hooks: Mapped[list[dict] | None] = mapped_column(
        JSONB,
        nullable=True,
        default=list,
        comment="Setup 前置步骤配置",
    )
    
    teardown_hooks: Mapped[list[dict] | None] = mapped_column(
        JSONB,
        nullable=True,
        default=list,
        comment="Teardown 后置步骤配置",
    )
    
    # ============== 变量配置 ==============
    variables: Mapped[dict | None] = mapped_column(
        JSONB,
        nullable=True,
        default=dict,
        comment="场景级变量定义",
    )
    
    # ============== 标签配置 ==============
    tags: Mapped[list[str] | None] = mapped_column(
        JSONB,
        nullable=True,
        default=list,
        comment="标签数组",
    )
    
    # ============== 关联关系 ==============
    
    # 所属测试集合
    suite: Mapped["TestSuite"] = relationship(
        "TestSuite",
        back_populates="scenarios",
    )
    
    # 包含的测试步骤
    steps: Mapped[list["TestStep"]] = relationship(
        "TestStep",
        back_populates="scenario",
        order_by="TestStep.order_index",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    
    def __repr__(self) -> str:
        return f"<TestScenario(id={self.id}, name={self.name})>"
