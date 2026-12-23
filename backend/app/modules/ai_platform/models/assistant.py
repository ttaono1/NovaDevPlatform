"""
内置多轮助手、Agent 分层规范、四源 Skill 版本管理、写意图确认卡与 MCP 令牌模型（对应迁移 v70）
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel


class AIPlatformSetting(BaseModel):
    """AI 平台全局运行时配置（如 Claude 平台工具双载体模式 main|agent、配置隔离开关、Subagent 转发档位）"""

    __tablename__ = "ai_platform_settings"
    __table_args__ = (
        UniqueConstraint("tenant_id", "setting_key", name="uq_ai_plat_settings_tenant_key"),
    )

    setting_key: Mapped[str] = mapped_column(String(80), nullable=False, comment="配置键")
    setting_value: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, comment="配置 JSON 值")
    updated_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class AIAgentSpec(BaseModel):
    """分层 Agent 规范定义（main -> sub -> leaf）"""

    __tablename__ = "ai_agents"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code", name="uq_ai_agents_tenant_code"),
    )

    code: Mapped[str] = mapped_column(String(64), nullable=False, comment="Agent 编码: main | execution | quality | asset | knowledge | report")
    name: Mapped[str] = mapped_column(String(100), nullable=False, comment="显示名称")
    layer: Mapped[str] = mapped_column(String(16), nullable=False, default="sub", comment="层级: main | sub | leaf")
    route_alias: Mapped[str | None] = mapped_column(String(120), nullable=True, comment="绑定的网关模型路由别名(空则走默认)")
    system_prompt: Mapped[str] = mapped_column(Text, nullable=False, default="", comment="系统提示词正文")
    tools: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, comment="默认挂载基础工具列表")
    delegate_roles: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, comment="允许并行委派的子 Agent 编码")
    skills: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, comment="可用 Skill 编码列表")
    surfaces: Mapped[list] = mapped_column(
        JSONB,
        nullable=False,
        default=lambda: ["assistant", "claude", "terminal"],
        comment="生效端: assistant | claude | terminal（main 固定仅 assistant）",
    )
    max_tool_calls: Mapped[int] = mapped_column(Integer, nullable=False, default=12, comment="单轮最大工具调用步数")
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=120, comment="单轮超时时间(秒)")
    thinking_budget: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="思考 Token 预算(子Agent默认0加速)")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="是否启用")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, comment="当前版本号")


class AISkill(BaseModel):
    """统一 Skill 技能注册表（支持系统内置覆盖、项目级技能、个人级技能及 Claude 挂载开关）"""

    __tablename__ = "ai_skills"
    __table_args__ = (
        UniqueConstraint("tenant_id", "scope", "code", "owner_id", "project_id", name="uq_ai_skills_scope_code"),
        Index("ix_ai_skills_tenant_code", "tenant_id", "code"),
    )

    code: Mapped[str] = mapped_column(String(80), nullable=False, comment="技能唯一编码")
    name: Mapped[str] = mapped_column(String(120), nullable=False, comment="技能名称")
    scope: Mapped[str] = mapped_column(
        String(20), nullable=False, default="system", comment="作用域: system | project | personal"
    )
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=True, comment="个人技能归属人"
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=True, comment="项目技能归属项目"
    )
    description: Mapped[str] = mapped_column(
        String(240), nullable=False, comment="L1 轻量索引简介(强制 <=200B 以保护 Prompt Cache)"
    )
    when_to_use: Mapped[str] = mapped_column(String(200), nullable=False, default="", comment="适用触发说明")
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=80, comment="预加载优先级(0~100)")
    claude_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="是否允许挂载至Claude 会话台")
    surfaces: Mapped[list] = mapped_column(
        JSONB,
        nullable=False,
        default=lambda: ["assistant", "claude", "terminal"],
        comment="生效端: assistant | claude | terminal",
    )
    triggers: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, comment="任一命中即自动预加载的关键词列表")
    triggers_all: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, comment="全部命中才预加载的关键词组")
    gated_tools: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, comment="load_skill 后解锁的受控工具列表")
    body_md: Mapped[str] = mapped_column(Text, nullable=False, default="", comment="技能 Markdown 正文(强制 <=6KB)")
    active_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, comment="当前激活版本号")
    is_builtin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, comment="是否为平台出厂内置技能")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="是否启用")


class AISkillVersion(BaseModel):
    """Skill 历史修订快照（append-only，支持一键回滚）"""

    __tablename__ = "ai_skill_versions"
    __table_args__ = (
        UniqueConstraint("skill_id", "version", name="uq_ai_skill_ver_id_ver"),
    )

    skill_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_skills.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    description: Mapped[str] = mapped_column(String(240), nullable=False)
    gated_tools: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    triggers: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    body_md: Mapped[str] = mapped_column(Text, nullable=False)
    editor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    change_note: Mapped[str] = mapped_column(String(200), nullable=False, default="")


class AIConversation(BaseModel):
    """内置助手多轮会话（支持 personal 个人私密会话 与 project 项目共享上下文会话）"""

    __tablename__ = "ai_conversations"
    __table_args__ = (
        Index("ix_ai_conv_owner_updated", "tenant_id", "owner_id", "updated_at"),
        Index("ix_ai_conv_scope", "tenant_id", "scope_type", "scope_id"),
    )

    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    scope_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="personal", comment="会话域: personal | project"
    )
    scope_id: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="当 scope_type=project 时存 project_id")
    title: Mapped[str] = mapped_column(String(200), nullable=False, default="新对话")
    entry: Mapped[str] = mapped_column(String(32), nullable=False, default="web", comment="入口: web | sidebar | feishu")
    pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    message_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_active_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AIMessage(BaseModel):
    """会话消息记录（含工具轨迹、可点击实体引用与上下文快照）"""

    __tablename__ = "ai_messages"
    __table_args__ = (
        Index("ix_ai_msg_conv_created", "conversation_id", "created_at"),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_conversations.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False, comment="user | assistant | system")
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tool_traces: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, comment="本轮调用的工具与子Agent摘要")
    citations: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, comment="引用的业务实体 [{type, id, label, url}]")
    page_context: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, comment="提问时所在路由与锚定项目上下文")
    job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class AIConversationDigest(BaseModel):
    """长对话滚动摘要（超 40 条消息自动压缩历史，保持上下文精简与低延迟）"""

    __tablename__ = "ai_conversation_digests"

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    upto_message_created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    upto_message_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    compacted_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    summary_md: Mapped[str] = mapped_column(Text, nullable=False)


class AIJob(BaseModel):
    """内置助手单轮异步执行任务（支持取消与断线恢复）"""

    __tablename__ = "ai_jobs"

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="running", comment="running | done | failed | cancelled"
    )
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AIJobEvent(BaseModel):
    """有序 SSE 事件持久化流（支持前端刷新/断网通过 `after_seq` 零丢失续传）"""

    __tablename__ = "ai_job_events"
    __table_args__ = (
        UniqueConstraint("job_id", "seq", name="uq_ai_job_events_job_seq"),
    )

    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_jobs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
        comment="thinking | skill_loaded | tool_start | tool_end | delegate_start | delegate_end | answer_delta | intent_created | done | error",
    )
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)


class AIIntent(BaseModel):
    """AI 写意图人工确认草稿卡（所有对业务数据的创建/流转/派发必须经用户确认后才落库执行）"""

    __tablename__ = "ai_intents"
    __table_args__ = (
        Index("ix_ai_intents_conv_status", "conversation_id", "status"),
        Index("ix_ai_intents_creator_status", "tenant_id", "creator_id", "status"),
    )

    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ai_conversations.id", ondelete="SET NULL"), nullable=True
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    creator_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    intent_type: Mapped[str] = mapped_column(
        String(48),
        nullable=False,
        comment="create_defect | transition_defect | trigger_test_plan | dispatch_claude_batch | propose_scope_memory",
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    diff_preview: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, comment="展示给用户核对的字段变更摘要")
    action_payload: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, comment="确认后真正执行所需的参数")
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending", comment="pending | executed | cancelled | failed"
    )
    confirmed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    executed_result: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)


class AIScopeMemory(BaseModel):
    """项目级长期记忆（测试环境约定、特殊鉴权说明、发布规则）"""

    __tablename__ = "ai_scope_memory"
    __table_args__ = (
        Index("ix_ai_scope_mem_project", "tenant_id", "project_id"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    category: Mapped[str] = mapped_column(String(32), nullable=False, default="convention", comment="convention | env | risk | rule")
    title: Mapped[str] = mapped_column(String(150), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class AIMcpToken(BaseModel):
    """
    统一 HTTP MCP 访问令牌表（双轨隔离）：
    - `token_kind = 'session'`（前缀 `clm_`，TTL 24h，绑定Claude 会话 ID，删会话级联吊销）
    - `token_kind = 'personal_terminal'`（前缀 `wtx_`，TTL 90天，供个人终端直接运行 `claude` 命令读取本人权限内平台数据）
    """

    __tablename__ = "ai_mcp_tokens"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_ai_mcp_tokens_hash"),
        Index("ix_ai_mcp_tokens_user", "tenant_id", "user_id"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False, default="MCP Token")
    token_kind: Mapped[str] = mapped_column(
        String(24), nullable=False, default="personal_terminal", comment="session(clm_) | personal_terminal(wtx_)"
    )
    token_prefix: Mapped[str] = mapped_column(String(24), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    bound_claude_session_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    tool_policy_overrides: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, comment="三态策略覆盖 {tool_name: allow|ask|deny}"
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
