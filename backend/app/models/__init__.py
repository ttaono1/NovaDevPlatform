"""Models module: SQLAlchemy 数据模型"""

# ---------------------------------------------------------
# 1. 关键修复：导入 SQLAlchemy 的 Base 对象
# Alembic 需要通过 Base.metadata 找到所有表
# 假设你的 Base 定义在 app.core.database，如果不是，请修改为 app.models.base
# ---------------------------------------------------------
from app.core.database import Base 

# 基础 Mixin
from app.models.base import BaseModel, TimestampMixin, SoftDeleteMixin

# 核心业务模型
from app.models.user import User
from app.models.project import Project
from app.models.certificate import Certificate
from app.models.test_file import TestFile
from app.models.project_rule_extraction import ProjectRuleExtractionAttempt
from app.models.test_case import TestCase, CasePriority
from app.models.case_config import CaseStatusConfig, CaseModuleConfig
from app.models.environment import Environment, EnvironmentVariable, EnvironmentCertificate
from app.models.execution_suite import ExecutionSuite
from app.models.suite_case import SuiteCase, ExecutionStatus as SuiteCaseStatus
from app.models.case_execution import CaseExecutionRecord, ExecutionResult
from app.models.api_asset import ApiModule, ApiAsset
from app.models.api_preset_script import ApiPresetScript
from app.models.api_sync import ApiSyncSource, ApiSyncVersion, ApiAssetSyncBinding, ApiAssetRevision
from app.models.ui_element import UIElement, UIElementLocator
from app.models.test_suite import TestSuite
from app.models.test_scenario import TestScenario
from app.models.test_step import TestStep, StepType
from app.models.test_plan import TestPlan
from app.models.plan_item import PlanItem
from app.models.execution_details import ScenarioExecution, IterationExecution, StepExecution
from app.models.test_execution import TestExecution, ExecutionStatus
from app.models.scheduled_task import ScheduledTask
from app.models.version import Version
from app.models.suite_version import SuiteVersion
from app.models.requirement_document import RequirementDocument
from app.models.sys_admin import Group, Permission # Added Group and Permission
from app.models.ai_task import AICaseGenerationRecord, AIGeneratedCase, AITaskStatus
from app.models.ai_review_record import AIReviewRecord
from app.models.prompt import PromptTemplate
from app.models.config import AIModelConfig, NotificationChannel
from app.models.api_document import ApiDocument, ApiDocumentFileType, ApiDocumentSourceType, ApiDocumentStatus
from app.models.ai_report import AiReport
from app.models.self_healing import SelfHealingAttempt, AiPatchDecision, ScenarioRevision
from app.models.ai_api_generation import (
    ApiGenerationTask,
    ApiGeneratedCase,
    ApiGenerationSourceType,
    ApiGenerationTaskStatus,
    ApiCaseType,
    ApiGeneratedCaseStatus,
)
from app.models.project_generation_config import ProjectGenerationConfig
from app.models.generation_config_rule import GenerationConfigRule
from app.models.api_test_integration_config import (
    SystemRegion,
    SysDbInspector,
    ApifoxIntegrationConfig,
    SysImportSource,
    ProjectAutoLoginConfig,
    FeishuIntegrationConfig,
)
from app.models.ui_test import UITestTask, UIStep
from app.models.defect import (
    DefectModule,
    DefectFieldConfig,
    DefectState,
    DefectWorkflowRule,
    DefectTemplate,
    Defect,
    DefectHistory,
    DefectComment,
    DefectNotificationConfig,
    UserDefectPreference,
    UserDefectView,
)
from app.modules.work_items.shared.link_models import WorkItemLink
from app.modules.knowledge.models import (  # noqa: F401
    KbAccessRequest,
    KbAsset,
    KbCollabState,
    KbDocComment,
    KbDocFavorite,
    KbDocUserState,
    KbDocument,
    KbDocumentAcl,
    KbDocumentAsset,
    KbDocumentChunk,
    KbDocumentLink,
    KbDocumentRevision,
    KbSearchLog,
    KbShareLink,
    KbSpace,
    KbSpaceMember,
)
from app.modules.work_items.shared.req_task_models import (
    WIRequirement,
    WITask,
    WIComment,
    WIHistory,
    WIWorklog,
    WIRequirementChange,
)
from app.modules.test_management.models import (
    TMTestPlan,
    TMCaseSet,
    TMTestDevice,
    TMSelfTest,
    TMSelfTestItem,
    TMTestReport,
)
from app.modules.projects.models import (
    ProjectMember,
    ProjectMilestone,
    ProjectTemplate,
    ProjectStatusUpdate,
    ProjectActivity,
    ProjectComment,
    ProjectFavorite,
    ProjectSprint,
    ProjectRisk,
    ProjectSavedView,
)
from app.modules.iam.models import IAMDepartment, IAMUserIdentity, IAMLoginAudit
from app.modules.config_center.kv_models import ConfigKVSetting, ConfigDictionary
from app.modules.notification_center.models import NotificationDeliveryLog
from app.models.notification import InAppNotification, UserNotificationSetting
from app.models.specialized_test import SpecializedTestRun
from app.modules.ui_testing.automation.models import UIAgentInstance, UIModelFamilyRule, UIDevice
from app.modules.ai_platform.models.gateway import (
    AIGatewayProvider,
    AIGatewayModelRoute,
    AIGatewaySourceRule,
    AIModelPricing,
    AIGatewayTenantQuotaDefault,
    AIUserProfile,
    AIGatewayQuotaAdjustment,
    AIGatewayKey,
    AIUsageRecord,
)
from app.modules.ai_platform.models.im import (
    AIUserImBinding,
    AIImEvent,
    AIFeishuUserToken,
    AINotificationDelivery,
)
from app.modules.ai_platform.models.assistant import (
    AIPlatformSetting,
    AIAgentSpec,
    AISkill,
    AISkillVersion,
    AIConversation,
    AIMessage,
    AIConversationDigest,
    AIJob,
    AIJobEvent,
    AIIntent,
    AIScopeMemory,
    AIMcpToken,
)
from app.modules.ai_platform.models.host import (
    AIServer,
    AIUserHostMapping,
    AIUserGitCredential,
    AITerminalSession,
)
from app.modules.ai_platform.models.claude import (
    AIClaudeSession,
    AIClaudeRun,
    AIClaudeRunEvent,
    AIClaudeApproval,
    AIClaudeQueueItem,
    AIClaudeSessionShare,
    AIClaudeSessionConfigItem,
    AIClaudeProjectPolicy,
    AIClaudeFeishuBinding,
    AIClaudeFeishuApprovalCard,
    AIClaudeBatchTask,
    AIClaudeBatchItem,
)
from app.modules.ai_platform.models.governance import (
    AIUserPolicy,
    AIApprovalRecord,
    AIAuditLog,
)
from app.modules.ai_platform.models.code_repo import AICodeRepo
from app.models.ui_design_comparison import (
    UIFigmaConfig,
    UIDesignSource,
    UIDesignFrame,
    UIComparisonProfile,
    UIComparisonTest,
    UIComparisonExecution,
    UIComparisonPoint,
)

# ---------------------------------------------------------
# 2. 关键修复：导入 RAG 向量库模型
# 根据之前的任务清单，你应该有 vector_store.py
# ---------------------------------------------------------
try:
    from app.models.vector_store import DocumentChunk
except ImportError:
    print("Warning: vector_store module not found. Vector tables will not be created.")
    DocumentChunk = None

__all__ = [
    "Base", # 必须导出
    "PlanItem",
    "ScenarioExecution",
    "IterationExecution",
    "StepExecution",
    "ApiModule",
    "ApiAsset",
    "ApiPresetScript",
    "ApiSyncSource",
    "ApiSyncVersion",
    "ApiAssetSyncBinding",
    "ApiAssetRevision",
    "BaseModel",
    "TimestampMixin",
    "SoftDeleteMixin",
    "User",
    "Project",
    "Certificate",
    "TestFile",
    "ProjectRuleExtractionAttempt",
    "TestCase",
    "CasePriority",
    "CaseStatusConfig",
    "CaseModuleConfig",
    "Environment",
    "EnvironmentVariable",
    "EnvironmentCertificate",
    "ExecutionSuite",
    "SuiteCase",
    "SuiteCaseStatus",
    "CaseExecutionRecord",
    "ExecutionResult",
    "TestSuite",
    "TestScenario",
    "TestStep",
    "StepType",
    "TestPlan",
    "TestExecution",
    "ExecutionStatus",
    "Version",
    "DocumentChunk", 
    "RequirementDocument",
    "AICaseGenerationRecord",
    "AIGeneratedCase",
    "AIReviewRecord",
    "AIModelConfig",
    "ApiDocument",
    "ApiDocumentFileType",
    "ApiDocumentSourceType",
    "ApiDocumentStatus",
    "ApiGenerationTask",
    "ApiGeneratedCase",
    "ApiGenerationSourceType",
    "ApiGenerationTaskStatus",
    "ApiCaseType",
    "ApiGeneratedCaseStatus",
    "ProjectGenerationConfig",
    "SystemRegion",
    "SysDbInspector",
    "ApifoxIntegrationConfig",
    "SysImportSource",
    "ProjectAutoLoginConfig",
    "FeishuIntegrationConfig",
    "PromptTemplate",
    "NotificationChannel",
    "ScheduledTask",
    "UIElement",
    "UIElementLocator",

    "DefectModule",
    "DefectFieldConfig",
    "DefectState",
    "DefectWorkflowRule",
    "DefectTemplate",
    "Defect",
    "DefectHistory",
    "DefectComment",
    "WorkItemLink",
    "TMTestPlan",
    "TMCaseSet",
    "TMTestDevice",
    "TMSelfTest",
    "TMSelfTestItem",
    "TMTestReport",
    "IAMDepartment",
    "IAMUserIdentity",
    "IAMLoginAudit",
    "NotificationDeliveryLog",
    "DefectNotificationConfig",
    "UserDefectPreference",
    "UserDefectView",
    "InAppNotification",
    "UserNotificationSetting",
    "AiReport",
    "SelfHealingAttempt",
    "AiPatchDecision",
    "ScenarioRevision",
    "SpecializedTestRun",
    "UIFigmaConfig",
    "UIDesignSource",
    "UIDesignFrame",
    "UIComparisonProfile",
    "UIComparisonTest",
    "UIComparisonExecution",
    "UIComparisonPoint",
    "UIAgentInstance",
    "UIModelFamilyRule",
    "UIDevice",
]