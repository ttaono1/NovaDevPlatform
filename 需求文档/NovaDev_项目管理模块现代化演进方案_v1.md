# NovaDev 现代项目管理模块演进方案（v1.0）

> **文档状态**：草案 v1.0（供多轮评审与范围拍板）  
> **架构基线**：严格遵循 [NovaDev 全平台模块化架构演进方案（v2.3）](file:///Volumes/ugee/Documents/Project/GitProject/AI-testops/ai-testops/需求文档/NovaDev_全平台模块化架构演进方案_v1.md)，全部代码归属 `backend/app/modules/projects/` 与 `frontend/src/modules/projects/`  
> **演进定位**：将当前仅具备「项目 CRUD + 版本列表」的静态台账，升级为融合 **Linear（极简周期/路线图）× Jira/PingCode（敏捷迭代/发布门禁）× 飞书项目（节点里程碑/多角色协同）× NovaDev AI（代码仓/质量自动化/Claude 执行闭环）** 的现代化研发项目管理工作台。

---

## 一、现状诊断与核心差距

对照 `backend/app/models/project.py`、`version.py` 与 `frontend/src/modules/projects/` 现有实现，当前项目管理模块仅有最基础的“建档能力”，距离现代研发项目管理存在 **6 大关键断层**：

| 维度 | 当前现状 | 现代项目管理标配 | 痛点影响 |
|---|---|---|---|
| **项目空间** | 只有 `ProjectList.vue` 一张表格，**没有 `/management/projects/:id` 项目详情工作台** | 点击项目进入统一工作台（概览/路线图/迭代/工作项/版本/风险/成员） | 项目建完只是个下拉框里的名字，PM/负责人无法在一个页面掌握全局 |
| **过程模型** | 只有静态状态字段（新建/规划中/进行中/已发布），无过程推进载体 | 支持 **敏捷迭代（Sprint/Cycle）**、**看板持续流（Kanban）**、**节点里程碑（Milestone/Gate）** 三模按需选择 | 无法排期、无法看燃尽进度、不知道项目卡在哪个环节 |
| **版本与发布** | `VersionList.vue` 仅登记版本号与纯文本负责人名字 | **Release 发布管理**：目标/实际发布日、关联工作项、**自动化质量门禁（缺陷清零+回归通过率）**、一键 Release Notes | 版本只是静态标签，无法支撑发版决策与质量卡点 |
| **成员与数据权限** | 只有 4 个领队 M2M 表（PM/PO/DevLead/TestLead），无普通成员表与可见性隔离 | 统一 `project_members` + 项目角色 + **`open` / `members_only` 可见性开关**（正式激活 `ProjectScopeResolver`） | 项目增多后全员数据杂乱，无法按项目成员收口可见范围 |
| **风险与阻塞管理** | 完全缺失 | 轻量 **RAID 风险/阻塞/决策台账** + 逾期自动预警 | 延期与阻塞靠群里口头喊，无法提前暴露和复盘 |
| **多项目与 AI 赋能** | 无跨项目路线图，无 AI 健康诊断与周报 | **多项目组合路线图（Portfolio Roadmap）** + AI 自动健康度诊断 / 周报 / Release Notes | 管理者看不到多项目排期撞车与资源过载 |

---

## 二、设计原则（融合现代模型，拒绝变成“重表单 Jira”）

1. **三模兼容、默认极简**：不同团队节奏不同——新建项目时可选 **「敏捷迭代型（Scrum）」**、**「看板持续流型（Kanban）」** 或 **「节点里程碑型（Milestone）」**，不强迫所有项目填一堆用不到的字段。
2. **严格遵守模块边界（不侵占 `work_items` / `test_management`）**：
   - `projects` **只管“项目容器、排期/里程碑、迭代周期、版本发布门禁、风险决策、成员与权限域”**；
   - 缺陷/需求/任务仍归 `work_items`，测试计划/执行仍归 `test_management`/`api_testing`/`ui_testing`；
   - 项目工作台通过 **Facade + 嵌入式公开组件（原地抽屉连刷，不跳页）+ `PlanSummaryProvider`** 聚合呈现，且受 `isModuleEnabled(...)` 保护。
3. **坚持 `project_id` 自治与渐进权限收口**：
   - 项目默认 `visibility = "open"`（零破坏存量协作）；
   - 按项目随时切换 `visibility = "members_only"` 时，通过 v2.3 预埋的 **`ProjectScopeResolver`（Redis 缓存）+ `ProjectAccessChangedEvent`** 自动向缺陷、任务、测试、AI 检索全链路生效，同时保留**协作者防误锁兜底**与 **`project_id IS NULL` 无项目数据不受影响**。
4. **放大 NovaDev AI 独有护城河**：把项目管理与平台已有的 **只读代码仓、自动化测试引擎、缺陷流转、飞书通知中心、内置 AI 助手** 原生打通。

---

## 三、现代项目管理领域模型设计

### 3.1 领域全景图（6 大核心实体 + 跨模块聚合）

```text
┌──────────────────────────────────────────────────────────────────────────────┐
│                     Project（项目空间 · 扩展现有 projects 表）                 │
│  编码 · 模式(scrum|kanban|milestone) · 健康度(green|yellow|red) · 排期起止     │
│  可见性(open|members_only) · 进度模式(auto|manual) · 归属产品线 · 项目模板     │
└───┬──────────┬──────────┬──────────┬──────────┬───────────────────────┬──────┘
    │          │          │          │          │                       │
    ▼          ▼          ▼          ▼          ▼                       ▼
┌────────┐ ┌────────┐ ┌────────┐ ┌────────┐ ┌────────┐       ┌──────────────────┐
│成员与权 │ │里程碑与 │ │迭代周期 │ │版本发布 │ │风险决策 │       │  跨模块聚合视图   │
│project │ │阶段门禁 │ │project │ │Version │ │project │       │  (零复制·按需加载) │
│_members│ │milestone│ │_sprints│ │Release │ │_risks  │       │                  │
│        │ │        │ │        │ │        │ │        │       │·work_items 抽屉  │
│角色权限 │ │阶段交付 │ │容量规划 │ │质量门禁 │ │RAID台账│       │·自动化质量摘要   │
│Scope收口│ │准入准出 │ │燃尽/结转│ │发版说明 │ │预警提醒 │       │·代码仓/AI 记忆   │
└────────┘ └────────┘ └────────┘ └────────┘ └────────┘       └──────────────────┘
```

### 3.2 六大核心能力域详述

#### 1. 项目空间与多项目组合视角（Project Hub & Portfolio）
- **项目列表页升级（`ProjectList.vue`）**：
  - 视图切换：**列表视图** / **卡片视图** / **组合路线图视图（Portfolio Roadmap 甘特条）**；
  - 左侧/顶部快捷视角：**我参与的** / **进行中** / **有风险（红黄灯）** / **全部项目** / **已归档**；
  - 一眼看关键指标：健康灯（🟢 正常 / 🟡 关注 / 🔴 延期风险）、整体进度条、当前迭代/里程碑、未关闭缺陷数（P0/P1 标红）、负责人头像栈、目标交付日；
  - **项目模板（`project_templates`）**：内置 3 套开箱模板（标准敏捷双周迭代、硬件/端侧大版本节点交付、轻量看板运维），支持把现有项目一键存为模板，10 秒复制完整里程碑与门禁清单。

#### 2. 项目工作台（`/management/projects/:id`，核心主战场）
点进项目进入固定顶栏 + 模块化 Tab 工作台（无权限或关闭的模块 Tab 自动隐藏）：

| Tab | 核心内容 | 对应角色价值 |
|---|---|---|
| **概览（Overview）** | ① 项目健康度（支持自动评估 + PM 手动标灯与状态说明）；② 核心 KPI 卡（进度、待办缺陷/P0P1、当前迭代燃尽、自动化回归通过率、距下一里程碑倒计时）；③ 里程碑时间轴进度条；④ 高优风险与阻塞卡片；⑤ 右侧可展开 `EntityAiPanel` 一键生成周报/诊断风险 | PM / 老板 / 负责人 10 秒掌握全局 |
| **路线图（Roadmap）** | 可视化时间轴（甘特视图）：横向按周/月展开 **阶段里程碑（菱形节点）+ 迭代周期条（Sprint Bar）+ 版本发布节点（Release）**，支持拖拽调排期、标红逾期节点与交付物完成率 | PM / 产品规划全局节奏 |
| **迭代（Sprints / Cycles）** | 仅 `scrum`（或按需开启）展示：① 规划态 / 进行中 / 已完成迭代列表；② 左右分栏规划器（左：项目 Backlog 未排期缺陷/任务，右：当前迭代与人日/点数负载条）；③ **迭代燃尽图（Burndown）与历史速率图（Velocity）**；④ 结束迭代一键将未完成项结转至下期并生成复盘摘要 | 研发 / 测试敏捷双周冲刺 |
| **工作项（Work Items）** | 嵌入 `work_items` 公开组件（缺陷列表/看板，未来自动纳入需求与任务）：支持按迭代/版本筛选、**原地滑出 `DefectDetailContent` 分屏抽屉连刷与 `DefectQuickCreateModal`（自动锁定本项目/当前迭代）**，关抽屉原地不丢上下文 | 研测产日常在项目内直接处理单据 |
| **版本与发布（Releases）** | 升级现有版本管理为 **Release 发布中心**：目标/实际发布日、关联迭代与 Git Tag、**自动化发布质量门禁体检卡**（P0/P1 缺陷数、未关闭阻塞、接口/UI 自动化通过率、发版 Checklist）、**AI 一键起草 Release Notes** | 测试负责人 / PM 发版质量把关 |
| **风险与决策（RAID）** | 轻量台账管理 **风险（Risk）/ 阻塞（Blocker）/ 决策（Decision）**：等级（高/中/低）、影响范围、应对方案、责任人、目标解决日、关联工作项（走 `work_item_links`），逾期自动经 `notification_center` 推送提醒 | PM 提前暴露与消除延期雷区 |
| **质量与工程（Quality）** | 按启用模块动态聚合：测试管理用例覆盖与通过率、接口/UI 自动化计划摘要（`PlanSummaryProvider`）、项目代码仓库绑定（复用 `AiCodeReposPanel`）、项目级 AI 记忆（`AIScopeMemory`） | 技术负责人 / QA 质量全景 |
| **成员与设置（Settings）** | ① **项目成员管理**（统一成员表 + 角色授权 + 批量加人/部门导入）；② **数据可见性开关**（`open` 租户公开 ↔ `members_only` 仅成员可见）；③ 项目模式切换、发布门禁阈值配置、项目级 KV 参数（写入 `config_center` 的 `project` 作用域） | 项目管理员自治配置 |

#### 3. 里程碑与阶段门禁（Milestone & Stage Gate —— 吸收飞书项目精华）
针对端侧、硬件配套、跨端大版本等需要严格阶段卡点的项目：
- 每个里程碑包含：**阶段名**（如需求评审 / 技术方案 / 联调提测 / 封板验收 / 正式发布）、**计划日期 / 实际完成日期**、**负责人**、**状态（待开始 / 进行中 / 已延期 / 已达成）**；
- 内置 **交付物 Checklist（JSONB）**（如「PRD 已定稿」「接口文档已同步」「提测冒烟 100% 通过」），支持勾选留痕与关联文档/链接；
- 里程碑进度可自动汇总计算项目整体进度（`progress_mode = "auto_milestone" | "auto_work_items" | "manual"`）。

#### 4. 版本发布质量门禁（Release Quality Gate —— NovaDev 独有王牌）
把 NovaDev 已有的缺陷管理 + 自动化测试引擎真正变成**发版决策护城河**：
- 每个版本可配置（或继承项目默认）**发布门禁规则（`quality_gate_config` JSONB）**：
  - `max_open_p0`: 默认 `0`（P0 缺陷必须清零）
  - `max_open_p1`: 默认 `0`（P1 缺陷必须清零）
  - `min_api_pass_rate`: 如 `95%`（可选，仅 `api_testing` 启用时生效）
  - `min_ui_pass_rate`: 如 `90%`（可选，仅 `ui_testing` 启用时生效）
  - `require_checklist_done`: 必选发布检查项全部完成
- 点击「发布体检」或切换版本状态为「已发布」时，实时并行拉取各域 Facade 产出 **红/绿门禁体检报告**；不通过时给出明确卡点明细（支持管理员填原因“特批放行”并记入审计）。

#### 5. 正式激活 `ProjectScopeResolver`（项目成员与数据权限收口闭环）
彻底把 v2.3 架构方案里预埋的 **项目数据权限域** 跑通：
- **统一成员表 `project_members`**：角色枚举 `owner` / `pm` / `product_owner` / `dev_lead` / `test_lead` / `member` / `viewer`；
  - 迁移时幂等回填原有 4 张领队表（`project_managers`/`project_product_owners`/`project_dev_leads`/`project_test_leads`），并通过 Service 层双向同步，**旧接口 `project_manager_ids` 等字段 100% 兼容不破坏**；
- **注入真实 `ProjectScopeResolver`（多 Worker Redis 缓存）**：
  - `projects` 模块启动时调用 `register_project_scope_resolver(resolve_user_visible_projects)`；
  - 计算规则：返回用户当前租户下「所有 `visibility='open'` 项目 ∪ 用户在 `project_members` 中的 `visibility='members_only'` 项目」（若租户下所有项目都是 `open`，快速路径直接返回 `None` 零额外 SQL 开销！）；
  - 结果按 `proj:scope:{tenant_id}:{user_id}` 缓存于 Redis（TTL 5 分钟）；
  - 增删项目成员、切换项目 `open ↔ members_only`、归档/删除项目时，立即清理 Redis 缓存并经 `EventBus` 发布 `ProjectAccessChangedEvent`，缺陷/任务/AI 检索立刻同步收口！

#### 6. NovaDev AI 深度赋能（4 个原生智能场景）
1. **AI 项目健康度诊断**：读取项目里程碑延期情况、当前迭代燃尽偏差、P0/P1 缺陷趋势、活跃高优风险，自动给出健康灯建议（🟢/🟡/🔴）与 TOP 3 风险原因。
2. **一键生成项目周报**：自动汇总近 7 天已关闭缺陷、完成里程碑、迭代推进、自动化通过率与待协调风险，支持一键复制或经 `notification_center` 推送到项目飞书群。
3. **AI Release Notes 起草**：自动聚合目标版本下 `fix_version_id` 对应的已修复缺陷、关联工作项与 Commit 记录，按「新特性 / 问题修复 / 已知风险」自动排版成发布说明。
4. **智能逾期与风险预警（Worker + 通知中心）**：注册 `projects` 专属 `ReminderSourceProvider` 至 `notification_center`——里程碑距到期 ≤3 天未完成、迭代剩余 2 天完成率 <60%、高优风险到期未闭环，自动推站内信 + 飞书私聊/群提醒。

---

## 四、数据模型与数据库迁移设计（零破坏增量演进）

遵循 v2.3 迁移规范（revision 长度 ≤ 32 字符、严格幂等、保留存量表零破坏）：

### 4.1 存量表增量扩列

1. **`projects` 表新增列**：
   - `management_mode`: `String(20)` 默认 `'scrum'`（`scrum` | `kanban` | `milestone`）
   - `visibility`: `String(20)` 默认 `'open'`（`open` | `members_only`）
   - `health_status`: `String(16)` 默认 `'green'`（`green` | `yellow` | `red`）
   - `health_summary`: `String(500)` 可空（当前健康度/阻塞一句话说明）
   - `start_date` / `target_end_date` / `actual_end_date`: `Date` 可空
   - `progress_mode`: `String(20)` 默认 `'auto'`（`auto` | `manual`）
   - `progress_pct`: `Integer` 默认 `0`（0~100）
   - `template_id`: `UUID` 可空（记录来源模板）

2. **`versions` 表增量扩列（兼容存量字符串负责人字段）**：
   - `target_release_date` / `actual_release_date`: `Date` 可空
   - `git_tag`: `String(100)` 可空
   - `release_notes`: `Text` 可空
   - `quality_gate_config`: `JSONB` 默认 `{}`
   - `release_checklist`: `JSONB` 默认 `[]`
   - `pm_id` / `po_id` / `dev_lead_id` / `test_lead_id`: `UUID` 可空（逐步替代原纯文本姓名，保留旧列兼容展示）

3. **`defects` 表可选轻量弱列（供 Phase B 迭代燃尽与规划高效查询）**：
   - `sprint_id`: `UUID` 可空（仅建普通索引 `ix_defects_sprint_id`，**不建跨模块强级联删除外键**，删除迭代时由 `EventBus` / `facade` 置空，严守模块解耦红线）。

### 4.2 新增 5 张项目域核心表（Alembic 迁移 `v85_project_modern_mgmt` + `v86_project_sprints_risks`）

| 表名 | 核心字段 | 唯一约束 / 关键索引 | 阶段 |
|---|---|---|---|
| **`project_members`** | `id`, `tenant_id`, `project_id`, `user_id`, `role` (`owner`/`pm`/`product_owner`/`dev_lead`/`test_lead`/`member`/`viewer`), `joined_at`, `added_by_id` | `uq_project_member(project_id, user_id)`；`ix_project_members_tenant_user(tenant_id, user_id)` | Phase A |
| **`project_milestones`** | `id`, `tenant_id`, `project_id`, `version_id`(可空), `name`, `stage_type`, `status`(`pending`/`in_progress`/`completed`/`delayed`), `owner_id`, `planned_start`, `planned_end`, `actual_end`, `sort_order`, `checklist_json`(JSONB), `deliverables_json`(JSONB) | `ix_project_milestones_proj_sort(project_id, sort_order)` | Phase A |
| **`project_templates`** | `id`, `tenant_id`, `name`, `description`, `management_mode`, `is_system`, `default_milestones_json`(JSONB), `default_gate_config_json`(JSONB), `default_checklist_json`(JSONB) | `ix_project_templates_tenant(tenant_id)` | Phase A |
| **`project_sprints`** | `id`, `tenant_id`, `project_id`, `version_id`(可空), `name`, `goal`, `status`(`planned`/`active`/`completed`), `start_date`, `end_date`, `closed_at`, `capacity_points`, `snapshot_json`(JSONB：结束时冻结燃尽与完成率快照) | `ix_project_sprints_proj_status(project_id, status)` | Phase B |
| **`project_risks`** | `id`, `tenant_id`, `project_id`, `milestone_id`(可空), `sprint_id`(可空), `item_type`(`risk`/`blocker`/`decision`), `title`, `description`, `level`(`high`/`medium`/`low`), `status`(`open`/`mitigating`/`resolved`/`closed`), `owner_id`, `due_date`, `mitigation_plan`, `resolved_at` | `ix_project_risks_proj_status(project_id, status)` | Phase B |

---

## 五、模块内部结构与跨模块契约设计（严守 v2.3 扁平 3 层）

```text
backend/app/modules/projects/
├── __init__.py               # MODULE_MANIFEST：注册路由/事件/AI适配器/仪表盘卡片/ReminderSourceProvider/ProjectScopeResolver
├── models.py                 # 统一收拢 ProjectMember / ProjectMilestone / ProjectSprint / ProjectRisk / ProjectTemplate
├── schemas.py                # Pydantic 入出参模型
├── scope.py                  # ProjectScopeResolver 真实实现（带 Redis 缓存 + 变更即时失效）
├── events.py                 # ProjectAccessChangedEvent / MilestoneDelayedEvent / SprintCompletedEvent
├── service.py                # 核心业务编排（成员双向同步、健康度自动评估、发布质量门禁计算、迭代结转、模板创建）
├── facade.py                 # 扩展既有门面：新增 get_sprints_map / get_project_member_ids / check_release_gate
├── ai_adapter.py             # 增强 PROJECT_PROVIDER：为 AI 注入里程碑、当前迭代、高优风险与健康度上下文
└── api/
    ├── __init__.py           # 汇总挂载（/projects, /versions 原路径 100% 兼容）
    ├── projects.py           # 项目 CRUD、概览聚合、健康度、模板创建
    ├── members.py            # /projects/{id}/members + /projects/{id}/visibility
    ├── milestones.py         # /projects/{id}/milestones + 排序 + Checklist 勾选
    ├── sprints.py            # /projects/{id}/sprints + 启动/结束结转 + 燃尽图数据
    ├── risks.py              # /projects/{id}/risks（RAID 台账 CRUD）
    └── versions.py           # /versions 升级 + /versions/{id}/quality-gate + /versions/{id}/release-notes

frontend/src/modules/projects/
├── manifest.ts               # 新增 /management/projects/:id 工作台路由 & /management/roadmap 组合路线图路由
├── api/projectApi.ts         # 项目工作台全量 API 封装
├── components/
│   ├── ProjectOverviewTab.vue        # 健康度、KPI 卡、里程碑进度条、风险速览
│   ├── ProjectRoadmapTab.vue         # 可视化时间轴 / 甘特视图（支持单项目与多项目组合）
│   ├── ProjectSprintsTab.vue         # 迭代规划、燃尽图、速率图与未完成结转
│   ├── ProjectWorkItemsTab.vue       # 原地嵌入 work_items（复用 DefectDetailContent 分屏抽屉与极速提单）
│   ├── ProjectReleasesTab.vue        # 版本管理 + 发布质量门禁体检 + AI Release Notes
│   ├── ProjectRisksTab.vue           # RAID 风险/阻塞/决策台账
│   ├── ProjectMembersSettingsTab.vue # 成员管理 + open/members_only 可见性开关 + 门禁规则设置
│   └── ProjectCreateWizardModal.vue  # 支持从模板一键创建项目
└── views/
    ├── ProjectList.vue               # 升级：列表/卡片/组合路线图三视图 + 健康灯与待办指标
    ├── ProjectWorkspace.vue          # 新增：/management/projects/:id 现代项目工作台
    └── VersionList.vue               # 升级：全局版本视角 + 质量门禁状态徽章
```

### 跨模块解耦契约（零破坏、可关停）

- **`projects` → `work_items`**：仅通过 `work_items.facade.get_project_summary` / `get_version_defect_gate_stats` / `get_sprint_burndown_stats` 读取统计，**绝不直接 import `Defect` 模型**；前端通过 `isModuleEnabled('work_items')` 懒加载 `DefectDetailContent` / `DefectQuickCreateModal`。
- **`projects` → `api_testing` / `ui_testing` / `test_management`**：通过统一摘要协议读取最近自动化通过率注入「发布质量门禁」与「项目质量 Tab」，某模块关闭时该门禁项自动标记为“未启用（跳过）”。
- **`projects` → `notification_center`**：里程碑临近逾期、风险到期、发布门禁告警统一走 `notification_center.facade.send(...)`（自动支持站内信 + 飞书群/私聊 + 企微/钉钉/邮件）。
- **`projects` → `ai_platform`**：增强 `projects/ai_adapter.py`，让项目工作台右侧的 `EntityAiPanel` 直接看懂当前项目的里程碑延期、迭代燃尽、高优风险与版本缺陷，一键产出精准周报与发版说明。

---

## 六、分 3 期渐进式实施路线图（每期独立可上线验收）

| 阶段 | 核心交付范围 | 预计投入 | 业务体感跃升 |
|---|---|---|---|
| **Phase A（项目工作台 + 里程碑 + 发布门禁 + 成员权限闭环）** | ① 迁移 `v85_project_modern_mgmt`（扩列 `projects`/`versions` + 建 `project_members`/`project_milestones`/`project_templates` 并幂等回填旧领队）；<br>② 升级 `ProjectList.vue`（列表/卡片视图、健康灯、我参与的筛选、模板建项目）；<br>③ 落地 **`/management/projects/:id` 项目工作台**（概览 + 里程碑与交付物 Checklist + 嵌入式工作项分屏抽屉 + 版本发布质量门禁 + 成员与 `open`/`members_only` 可见性设置）；<br>④ **正式激活 `ProjectScopeResolver`（Redis 缓存 + `ProjectAccessChangedEvent`）**，打通项目成员数据隔离！ | 3 ~ 4 天 | 从“静态列表”一步跨入真正的现代项目管理工作台，且立刻解决多项目数据杂乱权限收口痛点 |
| **Phase B（敏捷迭代 Sprint + RAID 风险台账 + 甘特路线图）** | ① 迁移 `v86_project_sprints_risks`（建 `project_sprints`/`project_risks` + `defects.sprint_id` 可空弱列）；<br>② 落地敏捷迭代全流程（规划/活跃/完成、未完成自动结转、燃尽图与速率图）；<br>③ 落地 RAID 风险/阻塞/决策台账 + 里程碑/风险逾期自动推送 `notification_center` 预警；<br>④ 落地单项目甘特时间轴与**多项目组合路线图（Portfolio Roadmap）** | 3 ~ 4 天 | 具备完整的 Scrum 敏捷迭代 + 里程碑甘特 + 风险预警闭环，可对标 Linear / PingCode / 飞书项目核心体验 |
| **Phase C（AI 深度智能 + 跨模块质量全景）** | ① 接入 `test_management`/`api_testing`/`ui_testing` 质量摘要至项目质量 Tab 与发布门禁；<br>② 升级 `projects/ai_adapter.py`：支持**一键生成项目周报**、**AI 健康度自动诊断**、**AI 起草 Release Notes**；<br>③ 接入 `infra` 首页仪表盘「我参与的项目与临近里程碑」插件卡片 | 2 ~ 3 天 | 发挥 NovaDev AI 原生护城河，实现项目进度 + 质量 + 代码 + AI 真正一体化 |

---

## 七、待你审视与拍板的 5 个关键决策点

1. **【默认管理模式】**：新建项目时，希望默认采用哪种模式？（可选：`scrum` 敏捷迭代 / `milestone` 节点里程碑 / `kanban` 轻量看板——三者随时可切，且同一项目里里程碑和迭代可同时使用）
2. **【工作项与迭代绑定方式】**：Phase B 的迭代（Sprint）关联缺陷/未来任务，是否认可直接在 `defects` 加一个可空弱列 `sprint_id`（燃尽图/看板查询最直接高效，不建级联删除外键），而非纯靠 `work_item_links` 间接关联？
3. **【项目成员权限默认行为】**：Phase A 激活 `ProjectScopeResolver` 后，存量项目默认保持 `visibility = "open"`（全租户可见，零影响当前使用），管理员在单个项目里主动切到 `members_only` 才触发成员隔离——这个渐进收口策略是否符合预期？
4. **【发布质量门禁是否强阻断】**：版本标记「已发布」且质量门禁未通过（如仍有未关 P0/P1 缺陷）时，是做成**「软阻断 + 管理员可填原因特批放行并留审计」**（推荐，兼顾规范与应急），还是硬阻断？
5. **【执行顺序】**：你希望是**先修完刚刚代码检视出的 13 项模块化安全/稳定性问题并部署 241 验证**，再按 **Phase A → Phase B → Phase C** 启动项目管理现代化改造，还是先对本方案做几轮细节修订？
