"""
接口测试用例生成记录模型

与 AICaseGenerationRecord/AIGeneratedCase(功能测试用例生成)是完全独立的表——
现有 AIGeneratedCase 的字段是 {title, priority, precondition, steps, expected} 这种
面向人工阅读的功能测试用例格式,与接口自动化用例需要的 {request, assertions, extractors}
结构化 HTTP 配置不兼容,不能直接复用。这里复用的只是"任务+子项+状态机"的设计模式。
"""

import enum
import uuid
from typing import Optional

from sqlalchemy import Enum as SQLEnum, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel, UserTrackingMixin


class ApiGenerationSourceType(str, enum.Enum):
    """生成来源"""
    DOC = "doc"
    SPEC = "spec"
    APIFOX = "apifox"


class ApiGenerationTaskStatus(str, enum.Enum):
    """生成任务状态"""
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"


class ApiCaseType(str, enum.Enum):
    """用例类型"""
    POSITIVE = "positive"
    NEGATIVE = "negative"
    BOUNDARY = "boundary"
    EXCEPTION = "exception"


class ApiGeneratedCaseStatus(str, enum.Enum):
    """生成结果状态机"""
    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class ApiGenerationTask(BaseModel, UserTrackingMixin):
    """
    接口用例生成任务("AI用例生成"触发页发起的一次生成动作)
    """
    __tablename__ = "api_generation_tasks"

    document_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("api_documents.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="来源文档ID(api_documents)",
    )
    source_type: Mapped[ApiGenerationSourceType] = mapped_column(
        SQLEnum(ApiGenerationSourceType, name="api_generation_source_type_kw"),
        nullable=False,
        default=ApiGenerationSourceType.DOC,
        comment="生成来源: doc/spec/apifox",
    )
    model_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ai_model_configs.id", ondelete="SET NULL"),
        nullable=True,
        comment="使用的AI模型配置ID",
    )
    selected_interfaces: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, comment="解析出并勾选用于生成的接口子集"
    )
    case_type_filter: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, comment="用例类型过滤: positive/negative/boundary/exception"
    )
    count_range: Mapped[Optional[dict]] = mapped_column(
        JSONB, nullable=True, comment="各类型数量上下限配置,可选,不填则AI自由裁量"
    )
    status: Mapped[ApiGenerationTaskStatus] = mapped_column(
        SQLEnum(ApiGenerationTaskStatus, name="api_generation_task_status_kw"),
        nullable=False,
        default=ApiGenerationTaskStatus.PENDING,
        comment="任务状态",
    )
    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="所属项目ID",
    )
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="任务失败时的错误信息")
    progress: Mapped[Optional[dict]] = mapped_column(
        JSONB, nullable=True,
        comment="逐接口生成进度: {total, items:[{index,name,status,case_count?,error?}]}",
    )
    prompt_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, comment="使用的提示词模板ID")
    model_name: Mapped[Optional[str]] = mapped_column(
        String(200), nullable=True, comment="AI模型名称快照(创建时落定,模型改名/删除后仍可展示)"
    )
    prompt_name: Mapped[Optional[str]] = mapped_column(
        String(200), nullable=True, comment="提示词模板名称快照(创建时落定)"
    )
    document_name: Mapped[Optional[str]] = mapped_column(
        String(200), nullable=True, comment="来源文档名称快照(创建时落定)"
    )
    include_public_rules: Mapped[bool] = mapped_column(
        default=False, nullable=False,
        comment="是否叠加应用标记为公共(is_public=true)的解析规则,与 project_id 的项目专属规则可同时生效",
    )
    concurrency: Mapped[int] = mapped_column(
        default=3, nullable=False,
        comment="本任务并发处理的接口数上限(1-5,由用户在生成向导第4步选择)",
    )


class ApiGeneratedCase(BaseModel):
    """
    AI 生成的单条接口自动化用例
    """
    __tablename__ = "api_generated_cases"

    task_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("api_generation_tasks.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="所属生成任务ID",
    )
    interface_name: Mapped[str] = mapped_column(String(200), nullable=False, comment="接口名称")
    module: Mapped[Optional[str]] = mapped_column(
        String(100), nullable=True,
        comment="所属模块(来自源接口的文档解析分类,如'个人中心模块'),采纳时用于归类/新建 ApiModule",
    )
    title: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, comment="用例标题(AI生成,如\"批量新建-单个文件夹-基础字段\")")
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="用例描述(AI生成)")
    method: Mapped[Optional[str]] = mapped_column(String(10), nullable=True, comment="HTTP方法")
    url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True, comment="请求路径")
    request: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, comment="请求配置(headers/params/body)"
    )
    assertions: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list,
        comment="断言配置,元素形如{field, operator, expected},与ApiAsset.config['assertions']同构,采纳时可直接搬运",
    )
    extractors: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list,
        comment="提取配置,元素形如{name, source, expression, type},与ApiAsset.config['extractors']同构"
        "(注意:字段名是extractors不是extracts,采纳/调试/执行引擎统一按这个key读取,不要写错)",
    )
    pre_script: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True,
        comment="前置脚本(Python),用于计算时间戳/nonce/签名等动态请求头。"
        "采纳为接口资产时写入 ApiAsset.config['pre_script'],同步测试步骤时自动落到 TestStep.pre_script",
    )
    case_type: Mapped[ApiCaseType] = mapped_column(
        SQLEnum(ApiCaseType, name="api_case_type_kw"),
        nullable=False,
        default=ApiCaseType.POSITIVE,
        comment="用例类型: positive/negative/boundary/exception",
    )
    dependency_hint: Mapped[Optional[str]] = mapped_column(
        String(50), nullable=True, comment="场景依赖预判标记,阶段一暂不使用,预留给阶段六场景生成验证"
    )
    status: Mapped[ApiGeneratedCaseStatus] = mapped_column(
        SQLEnum(ApiGeneratedCaseStatus, name="api_generated_case_status_kw"),
        nullable=False,
        default=ApiGeneratedCaseStatus.PENDING,
        comment="状态: pending/accepted/rejected",
    )
    debug_execution_ids: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, comment="调试试跑关联的execution_id列表"
    )
    source_asset_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("api_assets.id", ondelete="SET NULL"),
        nullable=True,
        comment="采纳后回填的资产ID",
    )
