"""
Figma 设计稿采集 + UI 比对测试 模型

挂在「UI 自动化测试」模块下的子功能。设计基线来自 Figma REST API 同步的结构化图层数据
（非整份原始 JSON 镜像，只落库比对需要的字段），实际数据来自 UI 场景执行时顺带采集的
DOM 快照（模式 A，精确）或 App 手动截图的 OCR/图像识别结果（模式 B，估算）。

详见 需求文档/Figma设计稿UI比对测试_实施方案.md
"""

import uuid
from typing import Optional

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel, SoftDeleteMixin, UserTrackingMixin


class UIFigmaConfig(BaseModel):
    """
    Figma 集成全局配置（单例，全平台共用一份 Personal Access Token）

    只会存在一行数据。Token 用 app.core.security.encrypt_secret/decrypt_secret 加密存储，
    与 EnvironmentCertificate 的证书内容不同，这里是敏感凭据，必须加密。
    """
    __tablename__ = "ui_figma_configs"

    encrypted_token: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True, comment="加密后的 Figma Personal Access Token"
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="unknown",
        comment="连通性状态: unknown/connected/invalid",
    )


class UIDesignSource(BaseModel, SoftDeleteMixin, UserTrackingMixin):
    """Figma 文件接入记录（一个 Figma 文件 = 一条记录）"""
    __tablename__ = "ui_design_sources"

    name: Mapped[str] = mapped_column(String(200), nullable=False, comment="用户自定义名称")
    figma_file_key: Mapped[str] = mapped_column(String(100), nullable=False, index=True, comment="Figma file_key")
    figma_file_url: Mapped[str] = mapped_column(Text, nullable=False, comment="原始链接")
    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True, index=True, comment="关联的平台项目(非 Figma 自己的团队/项目层级)",
    )
    last_synced_at: Mapped[Optional[str]] = mapped_column(
        String(50), nullable=True, comment="上次同步时间(ISO 8601)"
    )
    sync_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending",
        comment="pending/syncing/synced/error",
    )
    sync_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="同步失败原因")


class UIDesignFrame(BaseModel, SoftDeleteMixin):
    """单个画板/页面的设计基线，带版本"""
    __tablename__ = "ui_design_frames"

    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ui_design_sources.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    figma_node_id: Mapped[str] = mapped_column(String(100), nullable=False, comment="Figma 内的 node id")
    frame_name: Mapped[str] = mapped_column(String(200), nullable=False, comment="画板名称")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, comment="版本号,每次重新同步+1")
    is_latest: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, comment="是否为该frame最新版本")
    design_width: Mapped[float] = mapped_column(nullable=False, comment="设计宽度(pt)")
    design_height: Mapped[float] = mapped_column(nullable=False, comment="设计高度(pt)")
    reference_image_path: Mapped[Optional[str]] = mapped_column(
        String(500), nullable=True, comment="导出的高清参考图本地存储路径"
    )
    layer_tree: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list,
        comment="精简后的递归图层树,字段见方案文档§3.3,非Figma原始JSON镜像",
    )
    theme_group_key: Mapped[Optional[str]] = mapped_column(
        String(200), nullable=True, index=True,
        comment="主题分组标识,同 source_id 下该字段相同的 Frame 视为同一页面的不同主题变体",
    )
    theme_label: Mapped[Optional[str]] = mapped_column(
        String(50), nullable=True, comment="主题展示名,如 浅色/深色/默认"
    )


class UIComparisonProfile(BaseModel, SoftDeleteMixin):
    """容差规则模板"""
    __tablename__ = "ui_comparison_profiles"

    project_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=True, index=True, comment="所属项目,为空=公共模板",
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False, comment="模板名称")
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    rules: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict,
        comment="{position:{warn,fail}, size:{...}, font_size:{...}, color:{...}, spacing:{...}, overall_similarity:{...}}",
    )


class UIComparisonTest(BaseModel, SoftDeleteMixin, UserTrackingMixin):
    """一次比对测试的定义,可复用执行(工作台点「保存为比对测试」时创建)"""
    __tablename__ = "ui_comparison_tests"

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    design_frame_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ui_design_frames.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    frame_version_locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, comment="是否锁定版本,否则跟随最新")
    source_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="manual_upload",
        comment="ui_scenario(关联UI场景截图) / manual_upload(手动上传截图)",
    )
    ui_scenario_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("test_scenarios.id", ondelete="SET NULL"), nullable=True,
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ui_comparison_profiles.id", ondelete="RESTRICT"), nullable=False,
    )
    scale_mode: Mapped[str] = mapped_column(String(10), nullable=False, default="auto", comment="auto/manual")
    scale_value: Mapped[Optional[float]] = mapped_column(nullable=True, comment="手动模式下的缩放倍数")
    design_region: Mapped[Optional[dict]] = mapped_column(
        JSONB, nullable=True, comment="{x,y,width,height},设计稿框选局部区域,为空=整个Frame"
    )
    actual_region: Mapped[Optional[dict]] = mapped_column(
        JSONB, nullable=True, comment="{x,y,width,height},截图框选局部区域,为空=整张截图"
    )


class UIComparisonExecution(BaseModel):
    """一次比对的执行记录,风格对齐现有「执行记录」"""
    __tablename__ = "ui_comparison_executions"

    name: Mapped[Optional[str]] = mapped_column(
        String(200), nullable=True,
        comment="比对名称,用户自填;为空时前端按设计画板名+时间兜底显示,不强制要求填写",
    )
    test_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ui_comparison_tests.id", ondelete="SET NULL"),
        nullable=True, index=True, comment="一次性比对(未保存为测试)此字段为空",
    )
    design_frame_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ui_design_frames.id", ondelete="CASCADE"), nullable=False,
        comment="冗余记录本次实际用的frame,一次性比对也能追溯",
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending",
        comment="pending/running/passed/warning/failed/error",
    )
    comparison_mode: Mapped[str] = mapped_column(String(10), nullable=False, comment="dom / visual")
    actual_screenshot_path: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    actual_dom_snapshot: Mapped[Optional[dict]] = mapped_column(
        JSONB, nullable=True, comment="模式A下采集的实际DOM元素树,模式B为空"
    )
    design_region: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    actual_region: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    overall_similarity: Mapped[Optional[float]] = mapped_column(nullable=True, comment="SSIM等整体相似度,0-100")
    summary: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, comment="{total,passed,warning,failed}"
    )
    ai_analysis: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="AI分析矫正的自然语言总结报告")
    ai_analysis_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="none",
        comment="none(未发起)/running/completed/failed",
    )
    ai_corrected_status: Mapped[Optional[str]] = mapped_column(
        String(20), nullable=True,
        comment="AI矫正后的整体判定(passed/warning/failed);不覆盖status,算法原始判定始终保留可追溯",
    )
    ai_correction_applied: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False,
        comment="用户是否点击「应用AI矫正结果」,应用后 status/summary 会按AI矫正结果重算,"
        "但算法原始判定通过 ai_corrected_status/points.verdict 依然可追溯,不是硬覆盖丢弃",
    )
    profile_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ui_comparison_profiles.id", ondelete="SET NULL"),
        nullable=True, index=True, comment="记录本次比对使用的容差规则模板ID",
    )
    profile: Mapped[Optional["UIComparisonProfile"]] = relationship("UIComparisonProfile", lazy="joined")
    trigger_type: Mapped[str] = mapped_column(String(20), nullable=False, default="manual", comment="manual/scheduled")
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    def to_dict(self) -> dict:
        d = super().to_dict()
        d["profile_name"] = self.profile.name if (hasattr(self, "profile") and self.profile) else "标准"
        return d


class UIComparisonPoint(BaseModel):
    """单个测试点结果明细"""
    __tablename__ = "ui_comparison_points"

    execution_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ui_comparison_executions.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    design_layer_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, comment="对应Figma图层node_id")
    design_layer_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    point_type: Mapped[str] = mapped_column(
        String(20), nullable=False,
        comment="position/size/font_size/text/color/spacing/overall/font_style",
    )
    expected_value: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    actual_value: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    diff_value: Mapped[Optional[float]] = mapped_column(nullable=True, comment="差值或相似度")
    is_estimated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False,
        comment="视觉模式下的估算值(如字号)标记为true,前端据此渲染估算角标",
    )
    verdict: Mapped[str] = mapped_column(String(10), nullable=False, comment="passed/warning/failed")
    ai_verdict: Mapped[Optional[str]] = mapped_column(
        String(10), nullable=True,
        comment="AI矫正后的判定(passed/warning/failed),为空=未经AI复核;不覆盖verdict,保留算法原始判定",
    )
    ai_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="AI给出的矫正理由,一句话")
