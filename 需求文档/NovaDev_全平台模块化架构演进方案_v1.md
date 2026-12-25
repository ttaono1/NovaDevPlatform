# NovaDev 全平台模块化架构演进方案（v2.3 · 最终施工版）

> **文档状态**：最终施工版 v2.3（在 v2.2 基础上补齐 6 项一线施工防呆与克制落地原则：`work_item_links` 列类型钉死 `String(128)`、多 Worker 拓扑下的 `EventBus`×Redis 边界、Phase 0 只激活 6 个核心钩子、模块内严控扁平 3 层防套娃、Phase 1 前端先稳住模块化迁移且延后 `DefectList.vue` 内部瘦身、Phase 2 拆清 2A 刚需治理与 2B 多租户空间按需扩展）  
> **线上基线**：缺陷体验重构 v3.1（提交 `f4a14e5`，含 `v80`/`v81` 迁移）已部署验证于 `241` 环境，本方案直接基于该稳定基线推进  
> **目标平台**：NovaDev（从 AI-TestOps 测试效能平台演进为覆盖 **研发 · 测试 · 产品 · 项目** 多维度的 AI 原生研发与质量平台）  
> **架构模式**：模块化单体（Modular Monolith）+ 可插拔模块注册表 + 进程内领域事件总线 + 渐进式零破坏迁移  
> **首期落地模块**：`ModuleRegistry` + `EventBus` + IoC `notification_center.facade` 底座（Phase 0）+ **`work_items`（工作项域 · 一期缺陷独立模块化，Phase 1）**

---

## 一、背景与改造必要性评估

### 1.1 现状诊断（基于代码库实测）

当前 NovaDev 后端已形成“**新旧两套架构并存**”的局面：
- **新范式（已按业务域模块化）**：`backend/app/modules/ai_platform/`（AI 工程中台）、`backend/app/modules/ui_automation/`（UI 自动化执行端）、`backend/app/domains/ai_adapters/`（IoC 依赖反转适配器）。
- **旧范式（按技术层平铺）**：`backend/app/api/v1/` 平铺了 **42 个文件、28,667 行代码**；`app/models/` 平铺 40+ 文件；`app/services/` 平铺 15+ 子包与文件。其中单文件膨胀严重：
  - `backend/app/api/v1/execution.py`：5,110 行
  - `backend/app/api/v1/api_sync.py`：3,451 行
  - `backend/app/api/v1/api_asset.py`：2,689 行
  - `backend/app/api/v1/defects.py`：2,387 行
  - `backend/app/api/v1/ui_comparison.py`：1,768 行
  - `backend/app/api/v1/specialized_testing.py`：1,126 行

前端 `frontend/src/views/` 同样存在功能边界混杂问题（如 AI 用例生成、AI 工作台、测试计划、用例库、接口资产分散在多个视图目录，路由与菜单集中硬编码在 `router/index.ts` 与 `MainLayout.vue`）。

### 1.2 为什么要做模块化改造（以及为什么不做微服务）

| 维度 | 模块化单体（推荐） | 拆分为微服务（不推荐） |
|---|---|---|
| **演进定位** | 支撑研发/测试/产品/项目多域扩张，且保持高内聚低耦合 | 过度超前，引入分布式事务、RPC 运维和联调黑洞 |
| **事务与联查** | 同库 ACID 事务，跨模块读走 Facade 批量查，零网络开销 | 跨库 Join 失效，缺陷/计划/代码/执行联动复杂度暴增 |
| **按模块交付** | 通过 `ENABLED_MODULES` 环境变量即可按需启停任意模块 | 运维编排复杂，私有化交付成本高 |
| **AI Coding 友好度** | 单个域全部代码收拢在一个目录，上下文清晰，改 A 不误伤 B | 跨仓同步改契约困难 |

**核心结论**：**必须做模块化改造**，且必须坚持**进程内清晰边界 + 零破坏渐进迁移**，不搞停服重写、不拆库、不拆微服务。

---

## 二、核心架构决策（ADR：供多轮检视重点拍板）

### ADR-1（最核心）：缺陷独立模块定名为「工作项域 `work_items`」还是「缺陷模块 `defects`」？

面向「研发 · 测试 · 产品 · 项目」全维度平台，存在 3 种路线：

| 方案 | 定义方式 | 优点 | 缺点 | 结论 |
|---|---|---|---|---|
| **方案 A：纯 `defects` 模块** | 缺陷独立成 `modules/defects/`；未来需求、任务各自另建 `requirements/`、`tasks/` | 眼前最省事 | **长期灾难**：状态机、工作流、自定义字段、3 级评论线程、修改历史 Diff、个人/公共视图、看板、分屏抽屉、批量操作、提醒、AI 派发 90% 完全重复，后续要么复制 3 份代码，要么推倒重写 | ❌ 不推荐 |
| **方案 B：一步到位大一统改表** | 立刻把 12 张 `defect_*` 表迁移改名为 `work_items`，引入全多态 `item_type` | 概念最纯粹 | **步子迈太大**：目前尚未跑通需求/任务业务，提前做重型数据库表重构与全量接口破坏性升级，风险极高且极易过度设计 | ❌ 不推荐 |
| **方案 C：域边界定名 `work_items`，内部实行「通用协作内核 + 缺陷专精实现」** | 模块根目录定为 **`work_items`**（工作项域）；内部拆分 `shared/`（工作项通用协作引擎）与 `defects/`（一期缺陷专精实现）；**物理表与 `/api/v1/defects` 接口 100% 零破坏保留** | ① 今天零改表、零停机、零风险落地；② 沉淀出的通用协作引擎与前端分屏抽屉/评论/视图框架，未来扩展 **需求（`story`）/ 任务（`task`）/ 技术债** 可直接复用 80%；③ 天然预留统一关联表 `work_item_links` 串起研测产全链路 | 初期模块目录比纯 `defects` 多一层子目录（`shared/` + `defects/`），需克制不提前写空壳业务 | ✅ **强烈推荐** |

**落地定义（清晰且克制）**：
- **架构域命名**：`work_items`（工作项协同域 —— 覆盖研发、测试、产品、项目经理共同流转的所有工作单元）。
- **一期启用类型**：仅启用 **`defect`（缺陷）**，对外 URL 仍为 `/api/v1/defects/*`，菜单仍叫「缺陷管理」，12 张 `defect_*` 表结构零破坏。
- **Phase 1 `shared/` 抽象克制原则（遵循 Rule of Three，避免过度泛型设计）**：
  - 当前全平台只有 `defect` 一种工作项，需求/任务的产品原型与表结构尚未定型。Phase 1 的 `shared/` **仅沉淀 4 个已经确定 100% 跨实体通用的资产**：`work_item_links`（通用关联模型/Service/API）、`east8_time.py`（东八区日界线）、`history_diff.py`（字段变更 Diff 工具）、前端 `WorkItemMediaPreview.vue`（纯媒体预览弹窗）；
  - 状态机、评论线程、自定义字段、个人/公共视图、分屏抽屉与列表 composables 先在 `work_items/defects/` 内按清晰职责拆分干净；
  - 待二期真正接入第 2 个工作项（需求 `requirement` / 任务 `task`）时，再将两者真实的公约数无缝上提至 `shared/`，做到 **0 空壳、0 误抽象、Phase 1 工期可控**。
- **未来演进方式**：当后续上线「需求池 / 产品需求（`requirement`）」「研发任务（`task`）」「迭代看板」时，直接作为 `work_items` 下的新子类型接入，复用统一关联表 `work_item_links`（需求 ↔ 任务 ↔ 缺陷 ↔ 测试用例 ↔ 代码 Commit）、工作项协作内核与 AI 面板/Claude 派发闭环。

---

### ADR-2：`platform_core` 为唯一强底座，`projects` 保持平行解耦，同时实行「`project_id` 业务域自治 + 项目数据权限域统一收口」

在当前代码库实查中，`test_case`、`test_plan`、`api_asset`、`ui_design_comparison` 已实现 `project_id: Optional[UUID]`（`api_asset` 还支持 `project_ids` 数组），`ui_test` 与 `specialized_testing` 不依赖项目，而 `defect` 等业务实体当前为 `project_id` 必填。

**核心原则：区分「代码依赖解耦」与「业务归属/数据权限管控」，不搞一刀切**：

1. **架构依赖层（严格解耦）**：
   - **唯一强底座只有 `platform_core`**（`tenant_id` 多租户隔离 + 用户/部门/RBAC 功能权限 + 站内信与通知 + 文件存储 + 调度框架）。
   - **`projects` 属于平行域**：业务模块禁止直接跨模块绑死 `Project` 的 ORM 内部实现或级联删除；项目/版本名称展示统一走 `projects.facade.resolve_project_names(ids)` 批量解析。

2. **字段约束层（`project_id` 是否必填，下沉到「业务域 / 具体工作项子类型」自主声明，通用内核默认可空）**：
   - `work_items/shared/` 工作项通用内核本身**统一按 `project_id: UUID | None` 设计**，不对子类型强加必填约束；各业务域及子类型按真实业务需要自行决定是否必填：
   | 关联策略 | 含义与适用场景 | 典型业务域 / 子类型 |
   |---|---|---|
   | **按需强关联（由子类型自定）** | 仅当某类单据明确需要项目归属时由该子类型校验必填（也可由业务通过“公共项目”或配置灵活承接） | `work_items/defects`（缺陷当前延续必填，后续也可按配置放宽） |
   | **默认可选（Nullable）** | 先出需求再立项、无具体落地项目的日常/技术任务、公共用例与视觉走查，天然允许 `project_id = NULL` | `work_items/requirements`（需求池）、`work_items/tasks`（任务）、`test_management`（用例/计划）、`ui_testing/comparison` |
   | **多项目弱关联（`project_ids`）** | 一份资产可被多个项目共同复用 | `api_testing`（共享基础服务接口资产） |
   | **无项目关联** | 天然面向个人、设备或租户级能力，与项目无关 | `specialized_testing`（专项压测）、`ai_platform`（个人终端/服务器/文件/用量） |

3. **数据权限层（预留「项目数据权限域 `ProjectScopeResolver`」，支持后期一键收口并兼容无项目数据）**：
   - **双层权限模型**：
     - **第一层：RBAC 功能权限（`platform_core` 负责）**——决定“能不能操作某个功能”（如 `defect:list:view / edit`）；
     - **第二层：项目数据权限域（`projects` 提供 `ProjectScopeResolver` 契约）**——决定“能看到哪些项目的数据”，防止项目增多后全员数据杂乱、互相串看。
   - **统一裁决接口（一次接入，Web 列表/详情/统计/AI 助手/RAG 全链路同步收口）**：
     ```python
     # 返回 None 表示不限项目（超管 / 租户全局角色 / 当前处于全员开放模式）
     # 返回 set[UUID] 表示当前用户仅可见这些 project_id 下的数据
     visible_project_ids = await project_scope.get_visible_project_ids(
         db, current_user, module="work_items", action="read"
     )
     ```
   - **支持渐进式切换的两种可见性模式（可按项目或租户维度配置）**：
     - **`open`（公开/宽松模式，当前默认）**：租户内成员均可查看，不因未加项目成员而阻塞跨组协作；列表仍支持「我的待办 / 全量视图 / 按项目筛选」自由切换。
     - **`members_only`（项目成员隔离模式，后期按需收口）**：
       - **有项目数据（`project_id IS NOT NULL`）**：仅 **项目成员 + 超级管理员** 可见，同时叠加**协作者防误锁兜底**（创建人 / 当前责任人 / 协作角色即使不在项目成员内，仍可查看与处理该单）；
       - **无项目数据（`project_id IS NULL`，如未立项需求、无项目任务、公共用例）**：不会被 `project_id IN (...)` 误过滤隐藏，而是按该数据自身的可见范围（租户公开 / 部门共享 / 创建人与协作者）裁决。
   - **双端生效机制（实时裁决 + 变更联动触发）**：
     - **业务访问时实时裁决（Pull）**：`work_items`（缺陷/任务/需求）、`test_management`（用例/计划）、`api_testing`、`ui_testing` 以及 `ai_platform`（助手工具/RAG 检索）在列表查询、详情读取、编辑流转与统计聚合时，统一调用 `projects.facade.get_visible_project_ids(...)` / `assert_project_access(...)` 受项目权限域管控；
     - **项目权限变更时事件触发外部域（Push）**：当管理员在 `projects` 模块内调整 **项目成员（增删/改角色）、切换项目可见性（`open` ↔ `members_only`）、归档或删除项目** 时，通过 `platform_core` 领域事件总线发布 `project.access_changed` 事件，自动触发外部业务模块响应（例如：`work_items` 刷新待办角标/视图缓存与通知白名单、`ai_platform` 清理会话上下文与 RAG 检索权限缓存），做到 **“项目模块一改权限，缺陷等外部业务域即时联动生效，且 `projects` 无需硬编码依赖外部模块”**。
   - **强关联与可选关联模块均从 Phase 1 起统一接入 `ProjectScopeResolver` 过滤钩子**：一期默认返回 `None`（零行为变更），未来一旦启用项目成员管理界面与 `members_only` 开关，缺陷/任务/需求列表、看板、统计报表、AI 对话检索立刻全部自动收口，无需回头逐个接口补权限 SQL。

---

### ADR-3：测试领域按「质量管理」与「自动化执行」拆分，避免巨无霸伪模块

- **`test_management`（测试管理域）**：聚焦 **测什么、覆盖率、质量把关**——需求文档管理、功能用例库/用例集、AI 生成用例与评审、**功能测试轮次计划（人工分工与验收）**、以及跨模块聚合的**版本质量报告**。
- **`api_testing`（接口自动化域）**：独立成模块（代码体量 >1.5 万行），聚焦 **三空间（基线/开发/测试）资产、Swagger/Apifox 同步、环境/前置脚本、接口场景编排、接口执行计划（现有 `test_plans` + `plan_item`）、执行引擎与自愈**。
- **`ui_testing`（UI 自动化与视觉走查域）**：合并已有 `modules/ui_automation/` + 元素库 + 真机/多端队列 + UI 调度计划 + Figma UI 视觉比对（`ui_comparison` 放其子包；若未来需单独作为设计师走查工具售卖，可一键再拆）。
- **`specialized_testing`（专项测试子模块）**：SSE/ASR/E2EE 压测、兼容性、稳定性等专项能力。采用 **“代码独立成模块，产品导航挂载在「测试管理」菜单下”**（`menu_parent="test_management"`）：工程上独立可按需开关（不污染测试管理核心代码），产品体验上不单独占用顶层一级菜单，保持导航克制清爽。
- **三类测试计划设计原则（「底层各域独立分治 + 上层质量视图轻量聚合」）**：
  - 实查现有 `test_plans.py` 已深度绑定 `TestScenario`/`ApiAsset`/`Environment` 与 `baseline/dev/test` 三空间，属于典型的**接口执行计划**；
  - 测试管理（轮次/人员分工/手工用例结果）、接口自动化（三空间/环境/Cron/CI）、UI 自动化（设备池/系统端型/录屏重试）三类计划的语义与字段差异极大，**严禁强行合并为一张宽表**，而是各自归属本业务域独立维护；
  - 当需要按“版本/发布维度”查看整体测试进展时，由各启用模块向 `test_management` / `projects` 提供统一的只读摘要契约（`PlanSummaryProvider`），将 **手工轮次通过率 + 接口计划最近通过率 + UI 计划最近通过率 + 关联缺陷数** 轻量聚合为版本质量总览与发布报告。

---

### ADR-4：`ai_platform` 继续做横向中台，真实耦合逐阶段清零 + 通知层防倒挂拆分

NovaDev 已搭建了 IoC 依赖反转骨架（`ai_platform.adapters.registry` 空注册表 + `app/domains/ai_adapters/` 宿主适配器），但**源码实查发现 4 处尚未彻底解耦的硬耦合，必须在 Phase 1 同步清理**（不可误判为已完成 IoC）：

1. **AI/飞书侧绕过业务规则直写 `Defect`（逻辑分叉严重）**：
   - `ai_platform/adapters/testops_tools.py` 目前直接导入 13 个业务模型，在确认 AI 草稿建单/改状态时直接 `new Defect(...)` 落库（连单号生成都与主链路不一致：主链路 `MAX+1` 顺延，AI 侧用时间戳 `% 10000`，且绕过了状态机角色权限、`responsible_role` 自动切人、解决信息必填校验与聚合通知）；
   - `ai_platform/im/inbound_router.py` 飞书卡片回写缺陷状态同样直接改表 + 手写 `DefectHistory`。
   - **Phase 1 收口动作**：上述两处缺陷写链路统一切换为调用 `work_items.facade.create_defect` / `transition_defect`，彻底消灭 3 套写逻辑分叉；`ai_platform/im/reminders.py` 与 `adapters/recipient_resolver.py` 对缺陷的只读扫描同步收敛到 `work_items.facade` 只读查询接口（其余非缺陷域在对应模块迁移时清零）。
2. **AI 适配器收敛回各业务模块自主注册**：
   - 现状：`app/domains/ai_adapters/` 集中硬编码导入全部域适配器；
   - 目标：每个业务模块维护 `modules/<domain>/ai_adapter.py`，在 `ModuleManifest.register_ai_adapters` 钩子中按 `ENABLED_MODULES` 自主向 `ai_platform.domain_registry` 注册（Phase 1 先迁入 `work_items/ai_adapter.py`）。
3. **拆解三套割裂通知，独立收归 `notification_center`（严禁底座反向依赖业务域）**：
   - 源码实查：当前通知分裂为 3 套互不联通的实现——站内信（`in_app_notification_service`）、群 Webhook 通知（`services/notification_service.py`，内含 ~90% 缺陷专属卡片拼装与每日汇总逻辑，直接 import `Defect`/`DefectState`/`DefectSeverity`）、以及绑死在 `ai_platform/im/` 里的飞书 1v1 私聊提醒；导致 `defects.py` 每次动作都要手工同时调 3 个不同服务。
   - **Phase 0/1 拆法**：纯通道投递能力（站内信、飞书 Webhook 签名/发送、飞书 1v1 私聊投递）统一收口到独立模块 **`notification_center`**；缺陷专属触发规则、卡片业务载荷拼装与每日待办汇总迁入 `work_items/defects/notifications.py`，通过 `EventBus` 监听缺陷事件并统一调用 `notification_center.facade.send(...)` 投递；同时保留 `ai_platform/im/` 仅负责被动接收 `/ai` `/cc` 指令与 WebSocket 对话交互，彻底解耦主动通知与 AI 机器人。
4. **纠偏 `FeishuIntegrationConfig` 模型归属**：
   - 源码实查：`FeishuIntegrationConfig` 当前寄生在 `models/api_test_integration_config.py` 中，却被 `ai_platform/im/` 下 5 个文件直接依赖；绝不可随 `api_test_integration_config` 一起划进 `api_testing`（否则关闭接口测试会导致飞书机器人崩溃），统一归属 **`config_center`**（过渡期原文件保留 re-export shim）。

---

### ADR-5：零破坏迁移铁律与 `ENABLED_MODULES` 运行时边界定义

1. **对外 API URL 100% 兼容**：所有既有 `/api/v1/...` 路由保持原路径、原入出参不变。
2. **数据库表名与 Alembic 单链不变**：不改已有表名，不拆多库，Alembic 保持唯一迁移版本链（`backend/alembic/versions/`），新增迁移 revision 名称严格 **`<= 32` 字符**（避免撞 `alembic_version.version_num VARCHAR(32)`）。
3. **跨模块写禁令**：任何模块（含 `ai_platform`、飞书 IM、测试执行引擎）禁止直接 `INSERT/UPDATE/DELETE` 其他模块的表；跨模块写必须调用目标模块的 `facade.py`（如 AI 草稿落库、飞书回写、自动化失败一键提单统一走 `work_items.facade.create_defect` / `transition_defect`）。
4. **跨模块读禁止私自 ORM Join，统一走 Facade 批量查**：列表/详情/度量需展示其他模块的名称、默认角色或排序元信息时，统一走目标模块 `facade.py` 提供的批量查询方法（如 `projects.facade.get_projects_map` / `get_versions_map` / `get_project_default_roles`），消除跨表 `outerjoin`。
5. **过渡期兼容 Shim**：老路径（如 `app/models/defect.py`、`app/schemas/defect.py`、`frontend/src/api/defectApi.ts`）在迁移期间保留 1 个迭代的 re-export shim，待全部引用切换完毕后再统一清理，确保迁移过程中任何时候都能秒级回滚。
6. **ORM 元数据全量注册、`ENABLED_MODULES` 严控运行时装配边界（防关闭模块启动崩溃）**：
   - 源码实查：`models/project.py` 包含 9 个跨业务域双向 ORM `relationship`（`test_suites`/`test_cases`/`test_plans`/`certificates`/`execution_suites`/`requirement_documents` 等），且 `alembic/env.py` 与 `database.init_db()` 依赖全量 `Base.metadata`。若按 `ENABLED_MODULES` 跳过未启用模块的模型导入，SQLAlchemy mapper 初始化会直接报 `InvalidRequestError: failed to locate a name` 崩溃，且存在 Alembic 误判删表风险。
   - **明确定义**：**`ENABLED_MODULES` 仅控制运行时装配开关——「HTTP 路由挂载 + 定时任务/Worker 守护协程 + AI 适配器注册 + 领域事件订阅 + 前端菜单与跨模块 UI 入口」**；所有 ORM 模型定义始终在启动时完成元数据注册以保证表结构与 Alembic 完整稳定。对于 `Defect.project` 当前的 `lazy="selectin"` 关系，Phase 1 保留过渡兼容，逐步切换由 `projects.facade.get_projects_map` 批量回填展示名。
7. **模块内扁平 3 层防套娃铁律**：单个业务模块内部严格保持 **`薄 api/ 路由 → service.py 核心业务 → models.py`** 扁平 3 层结构，禁止搞 5 层抽象套娃（Controller/Manager/Repository 等）；`facade.py` 仅作给**外部模块调用的轻量转发门面**，不在 `facade` 和 `service` 里维护两遍重复逻辑。

---

### ADR-6：废除 `system` 杂烩，将 L0 平台治理底座清晰拆分为 4 大独立模块（`iam` · `config_center` · `notification_center` · `platform_infra`）

源码实查发现当前平台底座存在三大短板：
1. **“假多租户”与超轻量账号体系**：全库 60+ 表仅在 `BaseModel` 继承了默认值为全零 UUID（`00000000-0000-0000-0000-000000000000`）的 `tenant_id` 列，**根本没有 `tenants` 主表**；`sys_admin.py` 与 `settings_api.py` 多处接口漏查/漏写 `tenant_id`；`/users` 与 `/sys/users` 两套重复 CRUD 并行；`auth.py` 仅 3 个接口（`/refresh` 还是 `TODO`，`/register` 无租户/邀请开关控制），缺登出吊销、防爆破锁定、离职交接回收与个人中心；`User` 模型还混入了接口测试专属 `role` 字段与 `projects(lazy="selectin")` 脏耦合；
2. **「统一配置中心」菜单三合一混杂**：现有侧边栏把团队/角色（权限）、LLM 网关/Skill/宿主机（AI 自有配置）、通知/飞书（全局渠道）全揉在一起，缺少全平台共用的基础数据字典与分级全局参数；
3. **通知系统三套割裂**：站内信、飞书群 Webhook（混死缺陷业务）、飞书 1v1 私聊（绑死 AI 模块）各自为战，无法沉淀统一多通道投递能力。

因此，**将 L0 底座明确拆清为 4 个边界独立、职责纯粹的基础模块**：

1. **`iam`（租户、账号、组织与统一权限中心 —— `modules/iam/`，5 大子域）**
   - **① 真实多租户与空间治理（兼容存量零迁移）**：
     - 建 `iam_tenants` 租户主表（将既有全零 UUID `00000000-0000-0000-0000-000000000000` 初始化为「默认主租户」，存量 60+ 业务表数据 0 迁移），维护租户名/编码、状态（正常/冻结/到期）、**租户级可用模块清单**（与 `ModuleRegistry` 联动）、AI 额度与存储配额；
     - 建 `iam_tenant_memberships` 成员关系表，支持 **1 个自然人加入多个租户/工作空间并切换**，并将管理权拆清为两级：**平台超级管理员**（跨租户治理）vs **租户管理员**（仅管本租户人/权/配置）；
     - **多标签页防串租户红线**：`users.tenant_id` 仅保留作为 `default_tenant_id` 兼容存量，**切换租户严禁改写数据库 `users.tenant_id`**；当前请求的真实活跃 `tenant_id` 归属请求上下文（由 JWT `tid` claim 或 `X-Tenant-Id` Header 传入，经 `iam_tenant_memberships` 校验合法性），确保同浏览器多标签页并发访问不同空间互不串扰；
     - 借助 `ModuleManifest.on_tenant_created(db, tenant_id)` 钩子，实现新建租户自动初始化默认角色组、默认缺陷状态机/工作流、默认配置；同步全链路审计并补齐 `tenant_id` 强制隔离守卫（堵住 `sys_admin.py`/`settings_api.py` 等漏口）。
   - **② 账号全生命周期管理**：
     - 合并收口 `/api/v1/users` 与 `/api/v1/sys/users` 重复接口，清理废弃的 `settings/UserManager.vue`；
     - 引入账号状态机（`active` / `disabled` / `locked` / `offboarded`），补齐管理员一键重置密码、首次登录强制改密、批量导入导出、**离职交接与资源回收闭环**（发布 `UserOffboardedEvent`，自动通知 `work_items` 提醒转派在办缺陷、`ai_platform` 吊销 MCP/API Key 并停止活跃会话）；
     - 清理 `User.role`（接口测试专用兜底）与 `User.projects(lazy="selectin")` 跨模块脏耦合。
   - **③ 认证安全与个人中心（`/profile`）**：
     - 补全 `/auth/refresh` 刷新令牌、Redis Token 吊销（真正登出 + 管理员强制踢下线）、登录失败防爆破锁定、注册模式开关（关闭/邀请码/开放）、登录与敏感操作审计日志；
     - 提供独立个人中心（自助改资料/头像/手机号/密码、管理个人 API Key 与 MCP Token、查看绑定的外部身份与通知偏好）。
   - **④ 统一外部身份联邦（`iam_user_identities`）**：
     - 统一维护用户与飞书 `open_id` / 企微 / 钉钉 / SSO / OIDC / LDAP 的映射关系（将原本寄生在 `ai_platform` 的 `AIUserImBinding` 逐步收归底座），让 **通知中心私聊、扫码/SSO 登录、AI 机器人共用同一份身份映射**。
   - **⑤ 组织架构、RBAC 与统一数据权限引擎**：
     - 树形部门（`iam_departments`）+ 职能团队/角色组（`groups`）+ 由各模块 `ModuleManifest.permissions_seed` 自动注册汇总的 RBAC 权限点树；
     - 统一编排 4 种标准数据范围：**全租户（`ALL`）/ 仅本部门及下级（`DEPT`）/ 仅所属项目成员（`PROJECT_MEMBERS`）/ 仅本人及协作者（`SELF_AND_COLLABORATORS`）**，`projects` 的 **`ProjectScopeResolver`** 作为 `PROJECT_MEMBERS` 策略提供方接入。

2. **`config_center`（统一配置与基础数据中心 —— `modules/config_center/`）**
   - **系统参数与分级配置**：动态 KV 配置项（支持 **平台默认 → 租户覆盖 → 项目覆盖** 三级继承，敏感项 AES-GCM 加密与变更历史）及模块启停可视化管理。
   - **基础数据字典与公共渠道凭证**：全平台通用枚举字典、公共标签体系、公共自定义字段模板、**通知渠道凭证配置（飞书/企微/钉钉 Webhook、SMTP 邮件、飞书自建应用 `FeishuIntegrationConfig`）**、证书与外部集成凭证、全局 Prompt/模板规范。
   - **前端菜单壳与插件挂载机制（`ConfigSectionRegistry`）**：前端侧边栏仍可保留管理员熟悉的「统一配置中心」一站式入口，但各业务域强专属配置（缺陷状态机、AI 网关/Skill、接口环境、UI 设备）表与代码留在各自模块自治，仅通过 `register_config_sections` 挂载入口。

3. **`notification_center`（独立通知中心 —— `modules/notification_center/`，三层解耦模型）**
   - **定位**：全平台唯一的统一消息投递与收件箱中台，**严格不懂任何业务表（禁止 import `Defect`/`TestPlan`/`Project`）**。
   - **三层分工红线（配置中心 × 通知中心 × 业务模块）**：
     1. **`config_center` 管渠道凭证与开关**：配有哪些外部通道可用（飞书群 Webhook/密钥、飞书自建应用、企微、钉钉、SMTP 邮件、站内信总开关）；
     2. **`notification_center` 管通道适配与统一投递**：
        - 可插拔 `ChannelProvider` 注册表（`register_channel_provider(channel_name, provider)`），支持 `in_app`、`feishu_webhook`、`feishu_dm`、`wechat_webhook`、`dingtalk_webhook`、`email`，统一从 `config_center` 读渠道凭证、从 `iam` 查接收人外部身份；
        - **两阶段零倒挂演进（严守 L0 禁止 import L2 `ai_platform` 红线）**：Phase 0/1 期间 `notification_center` 内置 `in_app` 与纯 `feishu_webhook`，对仍在 `ai_platform/im/` 中的飞书 1v1 私聊由 `ai_platform` 启动时通过 `register_channel_provider("feishu_dm", ...)` **反向 IoC 注册**（关闭 `ai_platform` 时 `feishu_dm` 安全降级跳过）；Phase 2 再将纯 HTTP `FeishuAppClient` 与外部身份表 `iam_user_identities` 正式下沉至 L0，使关闭 `ai_platform` 时飞书 1v1 通知仍可独立运行；
        - 接收业务模块传入的**渠道无关语义载荷 `NotificationMessage`**（`source`、`event_type`、`title`、`summary`、`fields`、`action_url`、`recipients`、`channels`、`dedup_key`、`channel_overrides`），由各通道 Provider 自动渲染成原生格式（站内信落库、飞书卡片、企微/钉钉 Markdown、邮件 HTML）——**未来每新增 1 个通道，所有已接入业务模块零改动自动获得支持**；
        - 统一承载站内信收件箱/红点 API、用户个人偏好（`UserNotificationSetting`）、5 分钟去重、批量合并防刷屏（1~2 单条 / ≥3 汇总）、失败重试与投递审计日志；
     3. **各业务模块管业务规则与触发时机**：在各自模块配置里自主定义「哪些业务事件（如缺陷新建/状态流转/评论 @ / 逾期汇总）→ 通知哪些业务角色 → 勾选走哪些通道 → 组装什么业务字段」，只调 `notification_center.facade.send(...)` 或发领域事件，不碰任何 HTTP Webhook/签名/去重代码。

4. **`platform_infra`（精简纯技术内核 —— `app/core/` + `modules/infra/`）**
   - 只保留无业务语义的纯基础设施：DB/Redis/加密与日志脱敏、统一文件/对象存储（MinIO/附件与 `StorageProvider` 汇总）、纯定时任务调度引擎（`scheduler`）、**`ModuleRegistry` 模块注册表**、**领域事件总线（`EventBus`）**。

#### 全局底座 vs 业务域自有配置：全景划分红线

> **黄金判断法则**：**影响 ≥2 个模块，或属于“租户/账号/组织/权限/基础字典/全局开关/公共通道与统一投递”的，放 L0 对应底座（`iam` / `config_center` / `notification_center`）；仅服务单个业务域内部流程与规则的，留在业务域自治**（前端仅通过 `ConfigSectionRegistry` 挂载快捷入口）。

| 归属层 | 模块 | 管辖的职责与配置项清单 | 说明 |
|---|---|---|---|
| **L0-A 租户账号与权限** | **`iam`** | 租户与多空间（`iam_tenants` / `memberships`）、账号全生命周期与离职交接、登录安全/Token 吊销/审计、个人中心、外部身份联邦（飞书/企微/SSO）、部门树、角色与 RBAC 权限点树、统一数据权限策略 | 管“**租户、人、外部身份、组织、功能与数据权限**” |
| **L0-B 全局配置与字典** | **`config_center`** | ① **跨模块治理开关**：模块启停、注册模式、各域 `project_id` 策略与公共兜底项目、项目隔离总开关、单号前缀规则；<br>② **公共基础数据字典**：终端/平台枚举、环境类型、通用标签、产品线、公共字段模板；<br>③ **公共渠道与凭证**：通知渠道凭证（飞书/企微/钉钉/SMTP/`FeishuIntegrationConfig`）、证书、存储阈值、平台基地址 | 管“**跨模块全局参数、基础字典、渠道凭证与总开关**”，支持平台 → 租户 → 项目三级继承 |
| **L0-C 独立通知中心** | **`notification_center`** | 多通道投递引擎（`in_app`/`feishu_webhook`/`feishu_dm`/`wechat`/`dingtalk`/`email`）、站内信收件箱与未读红点、用户通知偏好（`UserNotificationSetting`）、5 分钟去重与批量聚合、失败重试与投递审计日志 | 管“**怎么发、发给谁的通道渲染、用户收件与偏好**”，不懂业务表 |
| **L1 业务域自有配置** | **`work_items`** | 缺陷/需求/任务各自的状态机、严重度/优先级、工作流流转规则与必填卡点、工作项模块树、提单模板、个人/公共视图、**本域通知触发规则（定义状态流转/指派/提醒选哪些通道与字段）**、本域附件管理口子（注册 `StorageProvider`） | 强业务流程，留在 `work_items` 内部自治 |
| **L1 业务域自有配置** | **`projects`** | 项目基本信息、版本/迭代列表、单项目成员名单与项目内角色、单项目可见性覆写（继承全局 / `open` / `members_only`）、项目绑定的代码仓与分支 | 管“具体项目实例与成员关系”，向 `iam` 注册 `PROJECT_MEMBERS` 裁决 |
| **L1 业务域自有配置** | **`test_management`** | 用例属性配置（`case_config`）、用例目录树、AI 生成用例规则（`generation_config_rules`）与评审 Prompt 模板、测试计划模板、本域通知触发规则 | 仅服务测试管理域 |
| **L1 业务域自有配置** | **`api_testing`** | 三空间环境（BaseURL/变量/Headers）、前置/后置脚本库、Swagger/Apifox 同步配置、自愈阈值、接口定时调度、执行失败通知规则 | 仅服务接口自动化域 |
| **L1 业务域自有配置** | **`ui_testing`** | 真机/云测设备池、Agent 队列参数、Figma 采集凭证与比对容差阈值 | 仅服务 UI 与视觉域 |
| **L2 智能中台自有配置** | **`ai_platform`** | LLM 网关上游池/路由/额度配额、Skill 与主/子 Agent 编排、全局执行服务器与可写目录白名单、飞书机器人对话交互（`/ai`/`/cc`）配置 | 仅服务 AI 工程中台 |

---

## 三、全平台目标架构全景（4 大 L0 治理底座 + 业务域 + 智能中台）

```text
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                          L2 横向智能中台：ai_platform（已成型）                           │
│   统一 LLM 网关 · 配额计费 · Skill/Agent · 助手 · Claude 执行台 · 终端 · 飞书对话 · RAG · 审计 │
│                       ▲ 各业务模块通过 ModuleRegistry 自主注册 AI 适配器                   │
└────────────────────────────────────────────────────────────────────────────────────────┘
       ▲            ▲            ▲            ▲            ▲          ▲
┌──────┴─────┬──────┴─────┬──────┴─────┬──────┴─────┬──────┴─────┬────┴────────┐
│ work_items │  projects  │ test_mgmt  │api_testing │ ui_testing │ [远期预留]   │
│  工作项域   │ 项目与成员域│  测试管理域 │ 接口自动化域│  UI与视觉域 │ knowledge / │
│            │ (Scope提供) │            │            │            │ release_cicd│
│·一期:缺陷   │·项目/版本   │·需求文档    │·三空间资产  │·多端UI执行  │·Wiki知识库  │
│·二期:需求   │·项目成员/可见│·用例库/集   │·文档同步    │·元素库      │·构建/发布   │
│·二期:任务   │·代码仓配置  │·AI生成/评审 │·环境/脚本   │·Figma比对   │             │
│·通用协作核  │·项目聚合视图 │·测试计划/报告│·场景/执行/自愈│            │             │
│            │            │└─专项测试子模块(代码独立·菜单挂载)        │             │
└──────┬─────┴──────┴─────┴─────┬──────┴────────────┴────────────┴─────────────┘
       ▼                        ▼
┌───────────────────────────┬───────────────────────────┬────────────────────────────────┐
│ L0-A 租户账号与权限：iam   │ L0-B 配置与数据：config_c │ L0-C 独立通知中心：notification │
│ 租户·账号周期·安全·个人中心│ 分级KV·基础字典·渠道凭证   │ 多通道投递·站内信·偏好·去重聚合 │
│ 外部身份·部门·RBAC·数据域  │ 模块开关·配置插件挂载点    │ 飞书群/私聊/企微/钉钉/邮件·审计 │
└─────────────┬─────────────┴─────────────┬─────────────┴───────────────┬────────────────┘
              └───────────────────────────┼─────────────────────────────┘
                                          ▼
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                   L0-D 精简技术内核：platform_infra（core + infra）                      │
│          DB / Redis / 加密脱敏 · 统一对象存储 · 纯调度引擎 · ModuleRegistry · EventBus     │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

### 3.1 模块间依赖规则矩阵

| 调用方 \ 被调用方 | `platform_infra` | `iam` | `config_center` | `notification_center` | `projects` | `work_items` | `test_mgmt` | `api_testing` | `ui_testing` | `specialized` | `ai_platform` |
|---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| **`platform_infra`** | — | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| **`iam`** | ✅ 强依赖 | — | 🟡 读参数 | 🟡 Facade/事件 | 🟡 Scope协议 | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| **`config_center`** | ✅ 强依赖 | ✅ 鉴权/租户 | — | ❌ | ❌（插件挂载） | ❌（插件挂载） | ❌ | ❌ | ❌ | ❌ | ❌ |
| **`notification_center`** | ✅ 强依赖 | ✅ 查人/身份 | ✅ 读渠道凭证 | — | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |
| **`projects`** | ✅ 强依赖 | ✅ 强依赖+Scope | ✅ 读配置 | 🟡 Facade/事件 | — | 🟡 聚合/事件 | 🟡 聚合/事件 | 🟡 聚合/事件 | 🟡 聚合/事件 | 🟡 聚合 | 🟡 Adapter |
| **`work_items`** | ✅ 强依赖 | ✅ 强依赖+数据域 | ✅ 读字典/配置 | 🟡 Facade/事件 | 🟡 Facade+Scope | — | 🟡 Link契约 | 🟡 Link契约 | 🟡 Link契约 | ❌ | 🟡 Adapter |
| **`test_mgmt`** | ✅ 强依赖 | ✅ 强依赖+数据域 | ✅ 读字典/配置 | 🟡 Facade/事件 | 🟡 Facade+Scope | 🟡 Facade | — | 🟡 PlanSummary/Exec协议 | 🟡 PlanSummary/Exec协议 | ❌ | 🟡 Adapter |
| **`api_testing`** | ✅ 强依赖 | ✅ 强依赖+数据域 | ✅ 读字典/配置 | 🟡 Facade/事件 | 🟡 Facade+Scope | 🟡 Facade(提单) | ❌ | — | ❌ | ❌ | 🟡 Adapter |
| **`ui_testing`** | ✅ 强依赖 | ✅ 强依赖+数据域 | ✅ 读字典/配置 | 🟡 Facade/事件 | 🟡 Facade+Scope | 🟡 Facade(提单) | ❌ | ❌ | — | ❌ | 🟡 Adapter |
| **`specialized`** | ✅ 强依赖 | ✅ 强依赖 | ✅ 读配置 | 🟡 Facade/事件 | 🟡 可选Facade | ❌ | ❌ | ❌ | ❌ | — | 🟡 Adapter |
| **`ai_platform`** | ✅ 强依赖 | ✅ 强依赖+数据域 | ✅ 读配置 | 🟡 Facade/事件 | ❌（IoC） | ❌（IoC） | ❌（IoC） | ❌（IoC） | ❌（IoC） | ❌（IoC） | — |

> **图例**：`✅ 强依赖` = 允许直接 import；`🟡 可选 Facade / 协议` = 仅通过公开契约/协议弱调用，目标模块关闭时安全降级；`❌` = 禁止依赖（可引入 CI/单测 import-linter 静态守卫防止倒挂）。

### 3.2 面向多维度研发平台的跨实体追溯链（由 `work_items` 串起）

当平台完整演进为研发+测试+产品+项目一体化平台时，各模块不再靠外键互相锁死，而是由轻量关系表 `work_item_links`（支持通用 `(source_type, source_id, relation_type, target_type, target_id)`）串起全生命周期追溯：

```text
产品需求 (work_items:requirement)
   ├── 拆解 ──▶ 研发任务 (work_items:task) ──▶ 关联 Commit / PR (projects:code_repo)
   ├── 覆盖 ──▶ 测试用例 (test_management:case) ──▶ 测试计划 (test_management:plan)
   └── 发现 ──▶ 缺陷单 (work_items:defect) ◀── 自动提单 ── 接口/UI 自动化执行失败
```

---

## 四、统一模块规范、可插拔注册（`ModuleRegistry`）与事件总线（`EventBus`）

### 4.1 后端统一目录规范与双进程统一装配

```text
backend/app/
├── core/                         # L0-D 技术内核：config, database, redis, security, crypto, module_registry.py, event_bus.py
├── modules/
│   ├── infra/                    # L0-D 基础设施服务：health, storage/documents, scheduled_tasks, public
│   ├── iam/                      # L0-A 租户、账号、组织与权限中心：tenants, auth, users, identities, departments, rbac, data_scope, audit
│   ├── config_center/            # L0-B 统一配置与基础数据中心：kv_settings, dictionaries, tags, channel_configs, feishu_config, certificates, config_sections
│   ├── notification_center/      # L0-C 独立通知中心：facade, inbox(站内信), preferences, delivery_audit, channels/{in_app,feishu_webhook,feishu_dm,wechat,dingtalk,email}
│   ├── projects/                 # L1 项目、版本与成员域（注册 PROJECT_MEMBERS Scope；Phase 0 先建 facade.py）
│   ├── work_items/               # L1 工作项域（Phase 1 首期落地：defects + 精简 shared）
│   ├── test_management/          # L1 测试管理域（按需随业务迁入）
│   ├── api_testing/              # L1 接口自动化域（按需随业务迁入）
│   ├── ui_testing/               # L1 UI 自动化与视觉比对域（按需随业务迁入）
│   ├── specialized_testing/      # L1 专项测试子模块（菜单挂载在 test_management 下）
│   └── ai_platform/              # L2 横向 AI 中台（已成型）
├── main.py                       # API 入口：加载 ModuleRegistry，按 ENABLED_MODULES 装配路由/事件/AI适配器/调度
└── worker_main.py                # 独立守护进程入口：复用同一套 ModuleRegistry，按 ENABLED_MODULES 装配后台协程/调度/AI适配器
```

> **双入口、定时调度与隐性 Worker 循环统一解耦约束（源码实查补漏）**：
> 1. 线上同时运行 `main.py`（API 进程）与 `worker_main.py`（`ai-worker` 单实例守护进程）。两者必须共用 `ModuleRegistry.bootstrap(role="api" | "worker")`，杜绝“API 关了某模块，Worker 还在空跑报错”的双轨分裂。
> 2. 现有 `services/scheduler.py` 内部硬编码了 4 个跨模块任务（`api.v1.execution` 接口计划执行、`DefectNotificationConfig` 缺陷汇总通知、站内信清理、`ui_automation` 孤儿与产物清理）。改造为纯调度引擎，由所属模块通过 `ModuleManifest.register_schedulers` 自注册（Phase 1 先把缺陷定时汇总拆出至 `work_items` 自注册，其余 3 项随对应模块迁移时拆出）。
> 3. **拆解 `worker_main.py` 顶层两条隐性扫描协程**：源码中 `worker_main.py` 直接写死了 `_due_reminder_loop`（每 15 分钟 `run_due_reminders_scan`）和 `_daily_digest_loop`（每 60 秒 `run_daily_personal_digest`），底层直接扫描 `Defect` 表。Phase 1 需将其中的缺陷待办/逾期数据源抽象为可插拔 **`ReminderSourceProvider`**（由 `work_items` 在启动时注册，循环本身经 `register_worker_loops` 纳管），确保关闭 `work_items` 后 Worker 彻底不执行任何缺陷表扫描，同时不影响其他业务域的提醒任务。

### 4.2 `ModuleRegistry` 轻量注册契约（约 150 行代码即可落地）

每个模块在 `modules/<name>/__init__.py` 暴露标准 `MODULE_MANIFEST`：

```python
@dataclass(frozen=True)
class ModuleManifest:
    code: str                                      # 如 "work_items" / "specialized_testing"
    name: str                                      # 如 "工作项与缺陷管理" / "专项测试"
    version: str = "1.0.0"
    required: bool = False                         # 仅 infra/iam/config_center/notification_center 为 True
    menu_parent: str | None = None                 # 前端导航挂载父分组（如 specialized_testing -> "test_management"），实现代码独立与菜单归属解耦
    depends_on: tuple[str, ...] = ()               # 硬依赖声明，启动时自动拓扑校验
    optional_depends_on: tuple[str, ...] = ()      # 弱依赖声明（如 ("projects", "ai_platform")）
    register_routes: Callable[[APIRouter], None] | None = None
    register_events: Callable[[Any], None] | None = None              # 向 core.event_bus 注册本模块事件订阅者
    register_ai_adapters: Callable[[], None] | None = None            # 向 ai_platform.domain_registry 自主注册实体/草稿/知识源
    register_schedulers: Callable[[Any], None] | None = None          # 向 APScheduler 注册本模块定时任务
    register_worker_loops: Callable[[], list[Any]] | None = None      # 向 worker_main 注册常驻后台协程（如飞书 WS、BatchWatcher、对账循环）
    register_dashboard_providers: Callable[[], None] | None = None
    register_config_sections: Callable[[], list[dict]] | None = None  # 向 config_center 挂载本模块专属配置页签
    register_storage_providers: Callable[[], list[dict]] | None = None # 向 platform_infra 注册本域存储统计/孤儿清理 Provider（如缺陷附件）
    on_tenant_created: Callable[[Any, Any], Any] | None = None        # 新建租户时的自动种子初始化钩子（如默认角色、默认缺陷工作流、默认参数）
    permissions_seed: Callable[[], list[dict]] | None = None          # 向 iam 自动注册本模块 RBAC 权限点树
```

运行机制：
- 新增环境变量 `ENABLED_MODULES`（默认 `*` 全量启用，也可显式指定如 `infra,iam,config_center,notification_center,projects,work_items,ai_platform`）；
- 新增只读端点 `GET /api/v1/system/modules`（**明确未登录 / 登录后双口径**）：
  - **未登录态（如 `/login` 页初始化）**：返回部署级 `ENABLED_MODULES` 的非敏感元信息（模块 `code` + `menu_parent`），保证登录前页面与路由守卫正常工作；
  - **登录成功 / 切换租户后**：前端重新拉取，接口叠加当前活跃租户的 `iam_tenants.enabled_modules` 交集返回，动态控制侧边栏菜单、首页卡片与跨模块入口显示（无需改代码重新打包）。

### 4.3 轻量进程内领域事件总线（`core/event_bus.py`，约 120 行）

面向未来 **缺陷 ↔ 通知中心 ↔ 账号/租户 ↔ AI 中台 ↔ 测试管理 ↔ 项目管理** 多方异步通信，避免业务模块反向 `import` 下游造成网状死结，在 Phase 0 同步落地进程内异步事件总线（无需引入 Kafka/RabbitMQ）：

- **6 条硬工程约束（杜绝异步 SQLAlchemy 踩坑、请求阻塞与多进程失效漏洞）**：
  1. **纯快照载荷（严禁携带活 ORM 实例）**：所有 Event `dataclass` 只允许传 UUID、基础字段快照（标题、状态、单号、接收人 ID 列表等）与 `tenant_id`，严禁塞入 `Defect` 等 SQLAlchemy ORM 对象或请求级 `db: AsyncSession`，彻底杜绝 `DetachedInstanceError` / `MissingGreenlet`；
  2. **订阅者独立短事务会话**：需要读写 DB 的订阅者内部一律自建短生命周期 `async with async_session_factory() as db:`，事务完全隔离、互不污染；
  3. **事务提交后触发（Post-Commit Publish）**：主业务数据库 `commit()` 完成后再发布事件，避免下游读不到未提交数据或回滚后发出幽灵通知；
  4. **同步轻量 vs 托管后台双模式**：
     - `await event_bus.publish(event)`：用于轻量本地订阅（如写站内信、清理本地缓存/悬空关联），在请求内快速完成；
     - `event_bus.publish_background(event)`：用于外部网络 I/O（飞书 Webhook / 飞书私聊 / 企微 / 钉钉 / 邮件，通常耗时 1~5s），投递到 `EventBus` 托管的 `asyncio.Task` 集合中异步执行（不拖慢前端保存/流转响应），并在 `lifespan` 关闭阶段执行 `await event_bus.drain(timeout=5.0)` 优雅等待在途任务完成；
  5. **故障隔离与模块开关联动**：每个订阅者独立 `try/except` 并记日志，单订阅异常绝不影响其他订阅或主链路；未启用模块不执行 `register_events`，零开销跳过；
  6. **多进程生产拓扑边界（4 API Worker + 独立 `ai-worker`）**：进程内 `EventBus` 仅在当前进程派发，适用于写 DB / 站内信 / 外部 HTTP 推送 / 清理 `work_item_links`；**凡涉及跨 Worker 生效的共享状态、权限缓存（如 `project.access_changed`）与 Token 吊销清单，一律存入 Redis（严禁依赖进程内 Python `dict`）**；跨容器控制指令（如 `UserOffboardedEvent` 停止另一容器内活跃会话）复用现有 Redis 通道，确保 4 个 API Worker 与 `ai-worker` 状态 100% 一致。
- **标准领域事件与订阅矩阵（Phase 1 + Phase 2 核心事件）**：
  | 事件（dataclass 纯快照） | 发布方 | 投递模式 & 当前/首期订阅方 | 未来可扩展订阅方（0 改动发布方） |
  |---|---|---|---|
  | `DefectCreatedEvent` | `work_items` | 站内信（同步）+ 飞书群/飞书私聊（后台托管）均走 `notification_center.facade` | 项目管理刷新燃尽/质量风险大盘、知识库索引增量更新 |
  | `DefectUpdatedEvent` | `work_items` | 责任人变更时经 `notification_center.facade` 统一路由投递 | 项目统计缓存失效 |
  | `DefectStatusChangedEvent` | `work_items` | 状态流转经 `notification_center.facade` 统一路由投递 | **测试管理模块**：缺陷流转「已完成」时自动将关联测试用例/执行项标为「待回归」 |
  | `DefectBatchAssignedEvent` | `work_items` | 经 `notification_center.facade` 按接收人批量聚合防刷屏投递（1~2 单卡，≥3 合并汇总卡） | 项目管理批量刷新待办计数 |
  | `DefectCommentCreatedEvent` | `work_items` | 评论回复与 `@mention` 经 `notification_center.facade` 去重投递 | IM 双向消息同步 |
  | `DefectDeletedEvent` | `work_items` | `work_items/shared/link_service`（同步）自动清理/标记该缺陷关联的 `work_item_links` 防悬空 | 知识库索引摘除 |
  | `UserOffboardedEvent`（Phase 2） | `iam` | `work_items` 标记待转派缺陷并提醒项目经理、`ai_platform` 吊销 MCP/API Key 并停会话 | `projects` 提示交接项目负责人 |

### 4.4 前端对称模块规范与跨模块守卫

```text
frontend/src/
├── core/                         # 布局、权限守卫、HTTP、模块注册器 moduleRegistry.ts（提供 isModuleEnabled(code)）
├── shared/                       # 跨模块通用组件（safeHtml、MentionEditor、图片预览等）
└── modules/
    ├── iam/                      # Phase 2 优先升级：租户切换、账号全生命周期、个人中心(/profile)、部门/角色/数据权限
    ├── notification-center/      # Phase 2 完善：顶栏消息抽屉、个人通知偏好、多通道投递审计台
    ├── work-items/               # Phase 1 先迁这里！
    │   ├── manifest.ts           # 模块路由、菜单项、权限码声明
    │   ├── shared/               # 精简通用组件（Phase 1 仅放 WorkItemMediaPreview.vue，避免过度抽象）
    │   └── defects/              # 缺陷专精页面、Composables、可嵌入组件与 API
    ├── projects/
    ├── test-management/
    ├── api-testing/
    ├── ui-testing/
    ├── specialized-testing/
    └── ai-platform/
```

> **前端跨模块耦合守卫（源码实查补漏）**：
> 1. `DefectDetailContent.vue` 与 `DefectList.vue` 目前静态引用了 `EntityAiPanel` 与 `DispatchToClaudeButton` —— Phase 1 必须接入 `isModuleEnabled('ai_platform')` 条件渲染与按需加载，当 `ai_platform` 关闭时自动隐藏「AI 分析」Tab 与「派给 Claude」按钮；
> 2. `views/ai/ApprovalsAndBatch.vue` 与 `components/ai/DraftItemPanel.vue` 目前直接引用了 `defectApi` / `defectConfigApi` 与 `environmentApi` —— 接入 `isModuleEnabled('work_items')` / `isModuleEnabled('api_testing')` 降级保护，避免关闭某业务模块时 AI 草稿/审批页报错。

---

## 五、全量现有资产迁移映射表

> 确保当前仓库里每一个文件都有明确归属，不留“三不管灰色地带”。

| 目标模块 | 现有后端 `api/v1/` 文件 | 现有后端 `models/` & `services/` | 现有前端 `views/` |
|---|---|---|---|
| **`iam`（L0-A 租户账号与权限中心）** | `auth`, `users`, `sys_admin`（收口重复 `/users` 与 `/sys/users`，补齐租户/刷新/登出/个人中心/离职交接） | `user`, `sys_admin` + Phase 2 新增 `iam_tenants`/`iam_tenant_memberships`/`iam_departments`/`iam_user_identities`/`iam_login_audits`；清理 `User.role` 与 `User.projects(selectin)`；`init_db` 静态权限改由 `permissions_seed` 汇总 | `Login`, `sys/`（清理重复 `settings/UserManager.vue`）+ Phase 2 新增 `/profile` 个人中心、租户空间管理、部门树 |
| **`config_center`（L0-B 配置与数据中心）** | `settings_api`, `certificates`（及通知渠道凭证、飞书配置、基础数据字典/分级参数/模块配置挂载点） | `config`（`NotificationChannel` 等）, `certificate`, **`FeishuIntegrationConfig`（从 `api_test_integration_config.py` 独立拆出并保留 shim，避免被 `api_testing` 绑死）** | `settings/`（保留「统一配置中心」一站式菜单壳 + 通知渠道/字典/全局参数；AI 与业务配置按插件挂载） |
| **`notification_center`（L0-C 独立通知中心）** | `notifications`（站内信收件箱/已读/偏好/总开关 + 后续投递审计 API） | `notification`（`InAppNotification`/`UserNotificationSetting`）, `in_app_notification_service`, **`notification_service`（仅收编纯 Webhook/卡片通道投递，缺陷卡片与汇总迁至 `work_items`）**, **`feishu_dm` 主动 1v1 推送通道（与 `ai_platform/im` 机器人解耦）**, 后续扩展企微/钉钉/SMTP 通道与投递审计 | 顶栏消息通知中心抽屉、个人通知偏好设置、投递日志台 |
| **`infra`（L0-D 纯技术内核与平台聚合壳）** | `health`, `scheduled_tasks`, `public`, `documents`, **`dashboard`（纠偏自 `projects` 移入：仅作空壳聚合容器 + `DashboardProviderRegistry` 插件槽位，严禁硬查业务表）** | `scheduled_task`, `scheduler`（纯调度内核）, `core/module_registry`, `core/event_bus`, 统一对象存储治理 | `NotFound`, `Forbidden`, `NoPermission`, `tools/`, **`Dashboard`（后期独立重做为“个人研发工作台”卡片容器）** |
| **`projects`** | `projects`, `versions`, `project_generation_config` | `project`, `version`, `project_generation_config`, `project_rule_extraction`, **`webtmux_client`/`webtmux_sync`（实查 `projects.py` 仍在调用做影子项目同步，归属本域保留，待确认不再兼容外部嵌入后再下线，禁止误删）** | `management/`, `Projects`, `ProjectDetail` |
| **`work_items`（Phase 1 首期落地）** | `defects` (2387 行拆细), `defect_config` (666 行) | `defect` (12 张表) + `work_item_links`（新建）+ `notification_service` 剥离出的缺陷通知与汇总 + `ai_adapters/defect_adapter.py` | `defects/` + `components/defects/` |
| **`test_management`** | `requirement_docs`, `test_cases`, `test_suites`, `test_files`, `ai_generate`, `ai_review`, `generation_config_rules`, `test_report_ai`（后续新增功能轮次测试计划与版本聚合报告） | `requirement_document`, `test_case`, `test_suite`, `suite_case`, `suite_version`, `case_config`, `case_execution`, `test_file`, `ai_task`, `ai_review_record`, `ai_report`, `generation_config_rule`, `prompt`, `vector_store`, `services/ai/`, `generation_config_rule_service` | `cases/`, `Cases`, `CaseEdit`, `AIGenerator`, `views/ai/` 中用例生成/评审/文档页面 |
| **`api_testing`** | `api_asset`, `api_sync`, `api_documents`, `api_preset_scripts`, `environments`, `test_scenarios`, `test_steps`, `test_plans`（接口执行计划）, `execution`, `execution_suites`, `ai_api_generate`, `ai_scenario_generate` | `api_asset`, `api_sync`, `api_document`, `api_preset_script`, `api_test_integration_config`（不含 `FeishuIntegrationConfig`）, `environment`, `test_scenario`, `test_step`, `test_plan`, `plan_item`, `test_execution`, `execution_details`, `execution_suite`, `ai_api_generation`, `self_healing`, `services/api_test/`, `services/executor/` | `api-test/`（含 `TestPlanList` / `PlanDetail`）, `Executions`, `ExecutionDetail` |
| **`ui_testing`** | `modules/ui_automation/*`, `ui_test`, `ui_element_api`, `ui_comparison` | `ui_test`, `ui_element`, `ui_design_comparison`, `services/ui/`, `services/ui_test_service`, `services/ui_comparison/`, `services/figma/` | `ui-test/` |
| **`specialized_testing`** | `specialized_testing` | `specialized_test`, `services/specialized_testing/` | `specialized-test/` |
| **`ai_platform`** | `modules/ai_platform/*`（已独立） | `modules/ai_platform/*`（已独立，Phase 1 将 `testops_tools.py`/`inbound_router.py`/`reminders.py` 的缺陷操作收口至 `work_items.facade`） | `views/ai/` 中 7 大 AI 工作台 + AI 配置/审计页面 |

---

## 六、Phase 0 + Phase 1 详细落地蓝图：轻量底座 + `work_items`（一期缺陷独立模块化）

这是立刻启动的核心交付包（基于已上线 `241` 的 `f4a14e5` 缺陷 v3.1 稳定基线）：先用 0.5~1 天立起 `ModuleRegistry` + `EventBus` + `projects.facade` 轻量底座，随即用 2~3 天把缺陷模块彻底升级为 **1 号标杆模块 `work_items`**，并同步收口 AI 中台与通知层的写逻辑分叉。

### 6.0 Phase 0 轻量底座交付清单（0.5 ~ 1 天）

1. **`backend/app/core/module_registry.py`（克制落地，严控 <150 行）**：`ModuleManifest` 保留全部标准字段定义，但 **Phase 0 仅实现并激活当下立即可用的 6 个核心钩子**（`register_routes`、`register_events`、`register_ai_adapters`、`register_schedulers`、`register_worker_loops`、`menu_parent`），其余钩子留可选空槽待对应阶段激活；实现 `ENABLED_MODULES` 解析、拓扑依赖校验与 `bootstrap(role="api" | "worker")`，同步接管 `main.py` 与 `worker_main.py`（ORM 模型仍全量注册）。
2. **`backend/app/core/event_bus.py`**：实现进程内异步 `EventBus`（`subscribe` / `publish` / `publish_background` / `drain`），严格遵守 4.3 节 6 条工程约束（纯快照、独立短事务 Session、单订阅异常隔离、多 Worker 共享状态放 Redis）。
3. **模块元信息接口**：新增只读 `GET /api/v1/system/modules`，返回当前启用模块清单与 `menu_parent`。
4. **`backend/app/modules/projects/facade.py`（前置解耦契约，完整覆盖缺陷域真实依赖）**：
   - `get_projects_map(db, tenant_id, project_ids) -> dict[UUID, ProjectBrief]`（批量项目名解析）；
   - `get_versions_map(db, tenant_id, version_ids) -> dict[UUID, VersionBrief]`（含 `version_number`/`version_name`/`created_at`，用于缺陷列表展示与版本分布度量排序，彻底消除跨表 `outerjoin(Version)`）；
   - `get_project_default_roles(db, tenant_id, project_id) -> ProjectDefaultRoles`（返回 `project_manager_ids` / `product_manager_ids`，替代 `defects.py` 创建时直接 `selectinload(Project)` 自动回填）；
   - `get_visible_project_ids(db, user, module="work_items", action="read") -> set[UUID] | None`（`ProjectScopeResolver` 占位钩子，一期默认返回 `None` 零行为变化）。
5. **`backend/app/modules/notification_center/facade.py`（前置 IoC 轻量统一投递门面，零违反 L0→L2 红线）**：
   - 内置 `in_app`（站内信）与纯 `feishu_webhook`（从 `notification_service` 剥离出的纯 Webhook 签名与发送，无业务依赖）；
   - 暴露插件注册口 `register_channel_provider(channel_name, provider)`：Phase 0/1 由 `ai_platform` 在启动钩子中反向注册 `"feishu_dm"`（飞书 1v1 单条与批量聚合推送），实现 **L0 零 import L2** 且关闭 `ai_platform` 时自动安全跳过；Phase 2 再将纯 HTTP `FeishuAppClient` 与外部身份表正式下沉至 L0；
   - 提供标准 `send(NotificationMessage)` 与 `send_batch(...)` 接口，使 Phase 1 的 `work_items` 从第一天起只对接 `notification_center.facade` 唯一入口。
6. **前端底座**：新增 `frontend/src/core/moduleRegistry.ts`，启动拉取 `/api/v1/system/modules` 并提供 `isModuleEnabled(code)` 守卫。

### 6.1 后端 `modules/work_items/` 精准目录拆分（克制 `shared/`，聚焦高内聚）

将当前 2,387 行的 `defects.py` + 666 行的 `defect_config.py` + 580 行的 `models/defect.py` + `notification_service.py` 中的缺陷通知逻辑，拆分为「**精简真通用内核 `shared/`**」与「**缺陷专精业务 `defects/`**」：

```text
backend/app/modules/work_items/
├── __init__.py                     # MODULE_MANIFEST（code="work_items", optional_depends=("projects", "ai_platform")）
├── facade.py                       # 【对外唯一公开入口，所有方法显式传 (db, actor: User, ...)，不耦合 FastAPI Depends】
│                                   #   写入口：create_defect(含 links) / update_defect / transition_defect / batch_update / add_comment / delete_defect
│                                   #   读入口：get_defect_brief / list_by_links / list_open_defects_for_reminders / get_project_summary
├── events.py                       # 领域事件 dataclass 与 EventBus 订阅注册（衔接站内信、缺陷群通知与 AI 飞书 1v1 提醒）
├── ai_adapter.py                   # 从 app/domains/ai_adapters/defect_adapter.py 迁入并自主注册至 domain_registry
├── shared/                         # 【Phase 1 克制只放 4 个 100% 真通用资产，拒绝空壳泛型】
│   ├── link_models.py              # work_item_links 通用跨实体关联表（见下方建表硬规范）
│   ├── link_service.py             # 通用关联增删查与正/反向查询（含 target_meta 轻量快照）
│   ├── history_diff.py             # 通用全字段变更 Diff 记录工具（人名/版本/自定义字段展示格式化）
│   └── east8_time.py               # 统一东八区逾期日界线计算（列表筛选、飞书提醒、前端口径 100% 共享）
└── defects/                        # 【缺陷专精实现：12 张 defect_* 表零改动】
    ├── models.py                   # 迁自 app/models/defect.py（原路径保留 re-export shim）
    ├── schemas.py                  # 迁自 app/schemas/defect.py（原路径保留 re-export shim）
    ├── workflow.py                 # 状态机流转守卫、角色权限校验、解决信息必填卡点、responsible_role 自动切人
    ├── service.py                  # 缺陷核心写编排（CRUD / MAX+1 编号生成 / 批量更新 / 评论线程与审计）
    ├── notifications.py            # 迁自 services/notification_service.py 的缺陷卡片拼装、群通知触发与每日待办汇总
    ├── metrics.py                  # 缺陷度量聚合（版本分布改 GROUP BY + projects.facade.get_versions_map 排序）
    └── api/
        ├── __init__.py             # 聚合路由（保持挂载 /api/v1/defects 与 /api/v1/defects/config，0 破坏）
        ├── crud.py                 # 列表、详情、新建、更新、删除、附件上传、批量更新（~450 行）
        ├── transitions.py          # 状态流转、历史记录、手动提醒（~200 行）
        ├── comments.py             # 评论 CRUD 与 3 级线程接口（~220 行）
        ├── views.py                # 个人视图、公共视图、个人偏好（~200 行）
        ├── links.py                # 通用关联项 CRUD 接口（/api/v1/defects/{id}/links）
        ├── metrics.py              # 度量报表路由（~180 行）
        └── config.py               # 迁自 defect_config.py（状态/严重度/模块/工作流/自定义字段/模板/通知配置）
```

> **`work_item_links` 建表硬规范（Phase 1 同步落地）**：
> - Alembic 迁移：接在 `v81_defect_comment_audit` 之后，revision 名为 **`v82_work_item_links`**（严格 `<= 32` 字符，幂等建表）；
> - 核心列：`id`（UUID）、`tenant_id`（UUID）、`source_type`（`String(50)`）、**`source_id`（`String(128)`，严禁写死 PostgreSQL `UUID` 列，以同时兼容 36 位 UUID、40 位 Git Commit SHA 及外部文档 ID）**、`source_project_id`（可空 UUID）、`relation_type`（`String(50)`：`found_in`/`blocks`/`relates_to`/`generated_from`/`fixes`）、`target_type`（`String(50)`）、**`target_id`（`String(128)`，同上兼容 UUID 与 Commit SHA）**、`target_project_id`（可空 UUID，用于后期开启 `members_only` 时过滤快照防跨项目标题泄密）、`target_meta`（JSONB 轻量标题/编号快照，防目标模块关闭时空白）、`created_by_id`（可空 UUID）、`created_at`；
> - 约束与索引：必须建唯一约束 `uq_work_item_links(tenant_id, source_type, source_id, relation_type, target_type, target_id)` 防重复挂载，以及正反向双复合索引 `(tenant_id, source_type, source_id)` + `(tenant_id, target_type, target_id)` 保障秒级双向检索；
> - 生命周期与闭环：`work_items.facade.create_defect(..., links=[...])` 原生支持建单同时落关联；`link_service` 订阅 `DefectDeletedEvent`（及未来其他实体删除事件），自动清理/标记悬空关联。

### 6.2 跨模块写收口、事件解耦与「项目数据权限域」具体落法

1. **彻底收口外部对 `Defect` 的写逻辑分叉（Phase 1 必做）**：
   - `ai_platform/adapters/testops_tools.py`（`create_defect` / `transition_defect` 草稿确认执行）改调 `work_items.facade.create_defect` / `transition_defect`，统一走 `MAX+1` 单号生成、角色状态机校验、`responsible_role` 自动切人与 `EventBus` 通知；
   - `ai_platform/im/inbound_router.py`（飞书卡片流转状态）改调 `work_items.facade.transition_defect`；
   - `ai_platform/im/reminders.py` 与 `adapters/recipient_resolver.py` 的缺陷扫描改为调用 `work_items.facade` 只读查询接口；
   - `services/notification_service.py` 剥离缺陷逻辑至 `work_items/defects/notifications.py`，通过 `EventBus` 订阅 `Defect*Event`，统一组装语义载荷调用 `notification_center.facade.send(...)`（取代原先手工调 3 处通知服务）；并把 `scheduler.py` 里的缺陷每日汇总定时任务改为由 `work_items` 的 `register_schedulers` 自注册；
   - `FeishuIntegrationConfig` 从 `models/api_test_integration_config.py` 迁入独立模型（原路径保留 shim）归属 `config_center`，解除飞书配置与 `api_testing` 的错误绑定。
2. **移除 `work_items` 对 `Project` / `Version` 表的硬 SQL 耦合**：
   - `work_items` 内不再直接 `select(Project)` 或 `outerjoin(Version)`；自动填充项目经理/产品经理改调 `projects.facade.get_project_default_roles`，名称与版本排序统一走 `projects.facade.get_projects_map` / `get_versions_map`。
3. **`project_id` 自治与预埋「项目数据权限域」钩子（零侵入、随时开启、兼容 `project_id IS NULL`）**：
   - `work_items/shared/` 一律按 `project_id: UUID | None` 设计；一期 `defects/` 延续现有表结构零改库，二期 `requirements`/`tasks` 默认可空；
   - `work_items` 的列表、详情、批量更新、统计度量及 `ai_adapter` 全部接入 `apply_project_scope_filter(query, visible_project_ids, current_user)`：当前默认 `visible_project_ids is None` 行为 100% 不变；后期开启 `members_only` 时自动按项目成员收口并叠加协作者兜底（`reporter` / `assignees` / `developers` / `testers`）且不误伤 `project_id IS NULL` 数据。

### 6.3 前端 `modules/work-items/` 迁移策略（先稳住拆模块，保 v3.1 零回归）

**Phase 1 前端坚持“重模块边界归位、轻内部代码拆行”**：刚完成 v3.1 体验重构与 20 项问题修复的 `DefectList.vue` 目前运行稳定，Phase 1 **不做激进的 `DefectList.vue` 内部大拆瘦身**（避免引入 UI 响应式回归与大面积重测），仅完成目录归位、统一 `manifest.ts` 注册与 `isModuleEnabled` 跨模块守卫；待模块运行稳定后再择机按需抽离 composables 瘦身：

```text
frontend/src/modules/work-items/
├── manifest.ts                     # 路由（/defects, /defects/:id, /defects/config, /defects/metrics）与菜单元信息
├── shared/                         # 【Phase 1 仅放确定通用的纯组件】
│   └── WorkItemMediaPreview.vue    # 迁自 DefectMediaPreviewModal.vue（图片缩放拖拽 + 视频播放）
└── defects/                        # 【缺陷专精 UI 与 API：原路径保留 re-export shim 零破坏】
    ├── api/defectApi.ts            # 迁自 src/api/defectApi.ts（补齐 links CRUD 接口，原路径留 shim）
    ├── components/
    │   ├── DefectDetailContent.vue # 接入 isModuleEnabled('ai_platform') 守卫隐藏 AI Tab / Claude 按钮
    │   ├── DefectPropsSidePanel.vue
    │   ├── DefectActivityStream.vue
    │   ├── DefectQuickCreateModal.vue # 扩展可选 defaultContext / initialLinks prop，为后续“测试执行一键转缺陷”铺路
    │   ├── DefectForm.vue
    │   ├── DefectFilter.vue
    │   └── DefectKanbanCard.vue
    └── views/
        ├── DefectList.vue          # Phase 1 原样平滑迁入并接入 isModuleEnabled('ai_platform')，内部瘦身延后至稳定后按需执行
        ├── DefectDetail.vue
        ├── DefectConfig.vue
        └── DefectMetrics.vue
```

> 同步修补前端 AI 侧耦合：`views/ai/ApprovalsAndBatch.vue` 与 `components/ai/DraftItemPanel.vue` 对 `defectApi` / `environmentApi` 增加 `isModuleEnabled` 降级守卫；`DefectEmbeddedList.vue`（挂进测试计划/项目详情 Tab 的精简关联缺陷表）留到真正改造测试模块或项目管理模块时按需补建，不在 Phase 1 提前造空壳。

### 6.4 Phase 0 + Phase 1 验收标准

- **后端单测与边界守卫**：
  - 既有 `test_defect_ux_refactor.py` 与 `ai_platform` 全部 `unittest` 100% 通过；
  - 新增 **模块边界与双入口单测**：
    1. **AST 静态边界校验**：严禁 `modules/work_items` 的 `service.py`/`workflow.py`/`api/*.py`/`metrics.py`/`notifications.py`/`facade.py` 直接 import `Project`/`Version` 或其他业务域内部模型（过渡期允许 `defects/models.py` 保留字符串引用的 ORM 关系以兼容 `DefectRead` 序列化）；严禁 `modules/notification_center` 静态 import `ai_platform` 或任意 L1 业务模型；
    2. **双入口关停校验**：`ENABLED_MODULES` 关闭 `work_items` 时 `main.py` 与 `worker_main.py` 均能健康启动（无 SQLAlchemy mapper 崩溃、不挂缺陷路由、不跑缺陷定时汇总且 `worker_main` 不扫描缺陷表）；关闭 `ai_platform` 时 `notification_center` 仍正常工作、`feishu_dm` 安全降级；
    3. **EventBus 工程校验**：验证纯快照载荷、订阅者独立短事务 Session、单订阅异常隔离、以及 `publish_background` + `drain()` 优雅停机；
    4. **写入口一致性校验**：验证 `testops_tools` 草稿落库与 `inbound_router` 走 `work_items.facade(db, actor, ...)`（`MAX+1` 编号 + 状态机与切人一致）；
    5. **关联表校验**：验证 `v82_work_item_links` 唯一约束、正反向查询、`target_project_id` 写入以及 `DefectDeletedEvent` 触发悬空关联清理。
- **前端构建与兼容**：
  - `npx vue-tsc -b --pretty false && npm run build` 0 错误；
  - 原 `/defects/*` 路由、书签、`?defectId=` 链接、权限码、AI 面板、飞书通知 100% 无感兼容；关闭 `ai_platform` 时缺陷页自动隐藏 AI 入口无报错。
- **241 线上回归**：
  - 部署并验证 `alembic upgrade head` 平滑执行 `v82_work_item_links`；回归极速提单、分屏连刷、状态流转、3 级评论编辑/删除、看板拖拽、批量操作（含飞书聚合通知）、AI 草稿提单与流转全链路通过。

---

## 七、全平台渐进实施路线图（底座与缺陷先行 + 账号租户与通知中心前移 + 其余随业务按需收编）

> **核心策略**：**先稳住拆模块，不搞“停业务 15 天纯重构长征”**。立即完成 **Phase 0 + Phase 1** 确立全平台模块化样板与通信机制；紧接着落地高 ROI、低回归的 **Phase 2A（安全/鉴权/账号实用治理 + 堵漏修 Bug + 独立通知中心）**；将 **Phase 2B（SaaS 级多租户空间切换）** 与 **Phase 3 ~ Phase 5** 作为标准蓝图按业务排期触发，避免大动鉴权与数据结构引发全站重测。

| 阶段 | 执行节奏 | 核心目标 | 涉及模块 | 预计投入 | 风险等级 | 里程碑产出 |
|---|---|---|---|---|---|---|
| **Phase 0（精简底座）** | **立即执行** | 搭建精简 6 钩子 `ModuleRegistry`（接管 `main.py` + `worker_main.py`）+ `EventBus`（含 `publish_background`/`drain`）+ `GET /api/v1/system/modules` + `projects.facade`（含 `ProjectScopeResolver` 占位与默认角色/版本查询）+ IoC `notification_center.facade` + 前端 `moduleRegistry.ts` | `core/`, `projects/facade`, `notification_center/facade` | 0.5 ~ 1 天 | 极低 | 具备按 `ENABLED_MODULES` 启停、事件总线与统一通知门面能力 |
| **Phase 1（1 号标杆）** | **立即执行** | **`work_items`（一期缺陷独立模块化）**：按「4 件精简 `shared/`（含 `v82_work_item_links` `String(128)`）+ `defects/` 扁平 3 层」拆分后端；前端平滑迁入 `modules/work-items/` 并接 `isModuleEnabled` 守卫（**`DefectList.vue` 暂不强拆保零回归**）；收口 `testops_tools`/`inbound_router` 写分叉；剥离 `notification_service` 走 `EventBus` → `notification_center.facade`；纠偏 `FeishuIntegrationConfig`；补模块边界单测 | `work_items`, `ai_platform`（写收口） | 2 ~ 3 天 | 低 | 缺陷域完全解耦并成为后续模块改造的 1 号样板 |
| **Phase 2A（底座实用补强·高优前移）** | **紧接 Phase 1 优先落地** | ① **`iam` 实用治理与安全堵漏（不动存量租户结构，避免数据重测）**：堵住 `sys_admin`/`settings_api`/`dashboard` 鉴权与 `tenant_id` 漏口、收口重复 `/users` 与 `/sys/users` API、补全 `/auth/refresh` + Redis Token 吊销/防爆破/登录审计 + 账号状态与离职交接 `UserOffboardedEvent` + 独立 `/profile` 个人中心 + 树形部门 `iam_departments` + 统一外部身份 `iam_user_identities`；<br>② **`notification_center` 独立完善**：将纯 HTTP `FeishuAppClient` 下沉至 L0，收编站内信与多通道 Provider（飞书群/私聊/企微/钉钉/邮件）、统一投递审计日志与个人偏好 | `iam`, `notification_center` | 3 ~ 4 天 | 低~中低 | 彻底修齐安全鉴权与账号短板、建立全平台统一多通道通知中台，同时保持存量数据结构稳定零重测 |
| **Phase 2B（多租户空间切换）** | **按需触发（有第 2 独立租户时）** | 落地 `iam_tenants` 主表（全零存量自动为默认主租户）+ `iam_tenant_memberships` + 请求上下文活跃租户（JWT `tid` / `X-Tenant-Id`，绝不改写 `users.tenant_id`）+ `on_tenant_created` 租户初始化钩子 | `iam` | 2 ~ 3 天 | 中 | 平滑升级为真实多租户多空间工作台，兼容 Phase 2A 零返工 |
| **Phase 3（轻模块速迁）** | **按需随业务迭代** | 迁移 `specialized_testing`，收拢 `ui_testing`（合并 `ui_automation` + `ui_test` + `ui_element` + `ui_comparison`），拆分 `scheduler.py` 对应任务 | `specialized_testing`, `ui_testing` | 2 天 | 低 | 专项测试与 UI 自动化/走查均可一键开关 |
| **Phase 4（最大技术债）** | **排期重构接口测试时** | 拆分并迁移 `api_testing`（拆解 `execution.py` 5,110 行、`api_sync.py` 3,451 行、`api_asset.py` 2,689 行），抽出 `ExecutionProvider` 协议并接入 `work_items.facade` 一键转缺陷 + `notification_center` | `api_testing` | 4 ~ 5 天 | 中 | 解决全库 50% 以上复杂度痛点，打通执行失败自动提单闭环 |
| **Phase 5（配置与业务域收口）** | **排期升级项目/测试管理时** | 独立升级 **`config_center`**（分级 KV 参数/基础数据字典/`ConfigSectionRegistry` 插件挂载），同步收口 `test_management`、`projects`（上线项目成员隔离 UI 与 `DefectEmbeddedList.vue`）、`infra`，清理旧 `api/v1/` 与 shim | `config_center`, `test_management`, `projects`, `infra` | 3 ~ 4 天 | 中低 | 全平台模块化彻底统一，配置与项目数据隔离闭环成型 |

---

## 八、多轮检视拍板与定稿清单（全部 10 项决策 + 11 项源码修补已闭环）

- ✅ **已定稿 A（专项测试归属）**：代码独立成 `modules/specialized_testing/`，产品导航通过 `menu_parent="test_management"` 挂载到「测试管理」菜单下。
- ✅ **已定稿 B（`project_id` 自治与项目权限域）**：`project_id` 是否必填下沉到各业务域及具体工作项子类型自主判断（`work_items/shared/` 默认可空；缺陷延续现有结构，需求/任务默认可空）；架构上预埋 `ProjectScopeResolver`，后期按项目成员一键收口并兼容 `project_id IS NULL` 与协作者兜底。
- ✅ **已定稿 C（项目成员权限落地时机）**：Phase 0/1 不建项目成员表、不做项目权限 UI，仅预埋 `ProjectScopeResolver` 轻量钩子；后期在 `projects` + `iam` 闭环开发后所有已接钩子模块自动生效。
- ✅ **已定稿 D（L0 治理底座四分边界）**：废除 `system` 大杂烩，L0 拆清 **`iam`**、**`config_center`**、**`notification_center`**、**`platform_infra`** 四大独立模块；前端侧边栏仍保留管理员熟悉的「统一配置中心」一站式入口（各业务域通过插件挂载）；缺陷附件保留在缺陷域内留本域口子并接入全局 `StorageProvider`；`FeishuIntegrationConfig` 归属 `config_center`。
- ✅ **已定稿 E（`work_item_links` 通用关联表）**：Phase 1 通过 `v82_work_item_links`（`<= 32` 字符）完成幂等建表、唯一约束、正反向双复合索引及基础 Service/API，并与 `work_items.facade.create_defect(..., links=...)` 打通。
- ✅ **已定稿 F（三类测试计划分治 + 聚合）**：现有 `test_plans` 归属 **`api_testing`**；手工功能测试轮次计划归 **`test_management`**、UI 调度计划归 **`ui_testing`**，底层分表分治，上层通过 `PlanSummaryProvider` 在版本质量报告轻量聚合。
- ✅ **已定稿 G（`work_items` 方案 C + `ui_comparison` 归 `ui_testing` + `shared/` 克制原则）**：模块根目录定名 `work_items`，Phase 1 `shared/` 仅沉淀 4 个真通用件，其余先在 `defects/` 拆清，待第 2 个工作项上线时再抽取公约数；`ui_comparison` 归属 `ui_testing`。
- ✅ **已定稿 H（独立通知中心三层解耦）**：新增独立 L0-C **`notification_center`**；确立「`config_center` 配渠道凭证 → `notification_center` 统一多通道投递/渲染/去重/聚合/收件箱/偏好/审计 → 各业务模块定义业务触发时机与语义载荷」三层红线；Phase 0 先建 `notification_center.facade` 承接现有 3 通道，Phase 2 扩展多通道与投递审计。
- ✅ **已定稿 I（真实多租户与完整账号全生命周期治理前移至 Phase 2）**：`iam` 补齐真实多租户（`iam_tenants` 平滑兼容全零存量 + 多空间切换 + `on_tenant_created` 钩子 + 全接口 `tenant_id` 强制守卫）、账号生命周期与离职交接回收（`UserOffboardedEvent`）、登录安全（`/auth/refresh`、Token 吊销、防爆破、审计）、独立 `/profile` 个人中心、统一外部身份联邦（`iam_user_identities`）及部门树，并从末期前移至 Phase 2 优先落地。
- ✅ **已定稿 J（首页 `dashboard` 归属纠偏与“空壳容器 + 模块卡片插件”设计）**：实查 `dashboard.py`（114 行）目前无鉴权、无 `tenant_id` 过滤且硬查 3 张业务表。将其从 `projects` 移入 `infra` 平台聚合壳，不占用 Phase 0~2 首页 UI 重做工期（Phase 2 做 `iam` 加固时花 5 分钟顺手补上登录鉴权与 `tenant_id` 过滤）；后期单独重做「个人研发工作台」首页时，依托已预留的 `ModuleManifest.register_dashboard_providers` 由各启用模块按需注入卡片（`work_items` 待办/逾期缺陷、`ai_platform` 最近会话/待审批/Token 用量、`api_testing`/`test_management` 今日执行与通过率、`projects` 参与项目与版本里程碑），关闭模块自动隐藏卡片并天然继承租户与数据权限。
- ✅ **已合并 2 轮共 11 项深度源码检视工程修补**：
  1. `ENABLED_MODULES` 仅控运行时装配、ORM 全量注册（防 `Project` 9 个双向关系导致 mapper 崩溃）；
  2. `ModuleRegistry` 同步接管 `main.py` 与 `worker_main.py`，拆解 `scheduler.py` 4 处硬编码任务，并将 `worker_main.py` 隐性缺陷扫描循环（`_due_reminder_loop` / `_daily_digest_loop`）解耦为 `ReminderSourceProvider`；
  3. 拆解三套割裂通知：`notification_center` 暴露 `register_channel_provider` IoC 插件口（Phase 0/1 由 `ai_platform` 反向注册 `feishu_dm` 严守 L0 不依赖 L2，Phase 2 再下沉纯 HTTP 客户端至 L0）；Phase 1 将 `testops_tools.py` / `inbound_router.py` 切到 FastAPI 无关的 `work_items.facade(db, actor, ...)` 消灭写逻辑分叉；
  4. `EventBus` 强制「纯快照载荷（禁传 ORM）+ 订阅者独立 `async_session_factory()` 会话 + 同步 `publish` 与托管后台 `publish_background` + `drain()` 优雅停机」；
  5. `projects.facade` 补齐 `get_project_default_roles` 与含 `created_at` 的 `get_versions_map`，彻底去掉缺陷创建与度量里的跨表 ORM 查询；
  6. Phase 2 多租户确立「请求上下文活跃租户（JWT `tid` / `X-Tenant-Id` 经成员表校验，绝不改写 `users.tenant_id`）」防多标签页串租户，明确 `GET /api/v1/system/modules` 未登录/登录后双口径；
  7. `work_item_links` 钉死 `source_id`/`target_id` 为 `String(128)`（兼容 UUID 与 40 位 Commit SHA），补充 `source_project_id`/`target_project_id` 防跨项目快照泄密并订阅 `DefectDeletedEvent` 清理悬空关联；AST 边界单测精准放行 `models.py` 过渡字符串关系以兼容 `DefectRead`；
  8. 前端补齐 `isModuleEnabled` 双向守卫（缺陷页 AI 入口 + AI 草稿/审批页业务域降级），保留 `projects.py` 正在使用的 `webtmux_client`/`webtmux_sync` 避免误删；
  9. **v2.3 稳态施工守则**：Phase 0 仅激活 6 个核心钩子、模块内严控扁平 3 层防套娃、多 Worker 拓扑下共享缓存与吊销清单强制落 Redis、Phase 1 前端先稳住模块迁移暂不强拆 `DefectList.vue`、Phase 2 拆清 **2A（刚需修 Bug + 安全治理 + 独立通知中心，不动存量结构零重测）** 与 **2B（多租户空间切换按需触发）**。

> **当前状态**：方案 **v2.3（最终施工版）** 已定稿，可直接按 **Phase 0（精简底座）→ Phase 1（`work_items` 缺陷独立模块化）→ Phase 2A（`iam` 安全与账号治理 + `notification_center` 通知中心）** 稳步实施。
