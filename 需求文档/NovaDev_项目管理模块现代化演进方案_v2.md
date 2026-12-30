# NovaDev 现代项目管理模块演进方案（v2.5 产研测同频闭环与统计口径纠偏版）

> **文档状态**：v2.5 深度检视修订版（在已落地的 Phase A/B/C `v88~v90` 代码基础上，全面梳理 **PM × 研发 × 测试同频运作模型**，补齐 **“立项规划测试节点与工时 → 执行期一键实例化测试计划/轮次”**、**“每轮测试明确需求/缺陷范围契约”**、**“开发进度 vs 测试准备/执行进度分离统计”**、**“多轮次按用例去重最新态通过率”** 及 **测试人员待测用例计入负载热力图** 等 8 大逻辑与易用性缺口，对应增量迁移 `v91_project_dev_qa_alignment`）  
> **架构基线**：严格遵循 NovaDev 全平台模块化架构规范；当前数据库基线 `v90_project_sprints_risks`，测试管理 M1-M3（测试计划/多端轮次/研发自测单/统一质量门禁真源/测试报告/Claude 自动派发）及 AI 中台（`EntityAiPanel` / `DraftResourceHandler` / `AICodeRepo` / `AIScopeMemory` / MCP 工具）均已落地  
> **归属模块**：
> - 项目域：`backend/app/modules/projects/` 与 `frontend/src/modules/projects/`
> - 工作项域（补齐需求/任务）：`backend/app/modules/work_items/{requirements,tasks}/` 与 `frontend/src/modules/work-items/{requirements,tasks}/`
>
> **演进定位**：以 **“易用好用、零重复填报、三计划综合管控、AI 快速梳理提效、多模块双向联动”** 为核心目标，融合 **飞书项目 Meego × Linear × Jira/PingCode/TAPD × NovaDev AI & TestOps**，将项目管理打造为平台级研发指挥中枢。

---

## 零、已拍板核心决策与设计铁律（v2.4 锁定）

| 决策项 | 最终结论 | 核心价值 |
|---|---|---|
| **取舍 A：需求与任务闭环** | 在 `work_items` 平级补齐轻量 **需求（`REQ`）+ 研发任务（`TASK`）** | 贯通 `项目 → 计划/迭代 → 需求 → 任务/缺陷 → 测试计划/轮次 → 发布` 全链路 |
| **取舍 B：分期节奏** | **Phase A → Phase B（B1 需求任务 + B2 迭代/三轨甘特/负载/RAID）→ Phase C（AI 深度提效/自动化）** | 每期独立上线、独立验收，风险可控 |
| **权限分层模型** | **系统级 IAM（`is_superuser` + 全局功能权限）× 项目域 4 级权限角色（`project_owner` / `project_admin` / `member` / `viewer`）+ 多选业务职能标签（`pm` / `po` / `dev_lead` / `test_lead`）** | 彻底解耦“管理权限”与“业务角色”，超管兜底防锁死，治理权按项目隔离 |
| **三计划综合管控** | 在项目工作台打造 **「综合计划（Master Plan）」三轨联动视图**，同屏对齐 **项目计划（里程碑）× 开发计划（迭代/需求/任务）× 测试计划（`TMTestPlan`/多端轮次）** | 一眼看清多子节点状态时间轴与“开发延期挤压测试窗口”冲突 |
| **工作台减负（易用好用）** | 精简为 **6 个高内聚作战视角** + 顶部 **「只看与我相关」快捷开关**，坚持 **“事实自动驱动进度，人工零重复填报”** | 研发/测试零额外填报，PM 告别手工拼进度与周报 |
| **接口/UI 自动化绑定机制** | **不做粗暴按 `project_id` 聚合，改为「确定性可选显式绑定」**（项目/版本按需绑定指定接口测试计划或 UI 自动化任务） | 真实适配“多个小项目共用同一套大项目接口资产”的研发常态，未绑定自动跳过、已绑定精准卡点 |
| **质量门禁真源与策略** | 统一复用 `config_center` 的 `tm.quality_gate.default` 真源并补齐可视化配置 UI；采用 **「软阻断 + 管理员特批放行 + 冻结快照审计 + 飞书通知」** | 消除项目与测试两套门禁打架，兼顾质量规范与应急发版 |
| **AI 化提效基建复用** | 深度复用现有 **`EntityAiPanel` + `DraftResourceHandler` + `AIScopeMemory` + MCP 工具**，首屏提供 **5 秒 AI 作战简报**（Web / 终端 Claude / 飞书群三端统一口径） | 开发成本减半、AI 不止于问答而是直接输出可编辑草稿一键落库 |

---

## 一、现状代码审计与必须前置修复的 6 大基线问题

1. **Alembic 迁移号顺延至 `v88+`**：主干已到 `v87_plan_suite_actual_times`，本方案迁移序列定为 **`v88` / `v89` / `v90`**。
2. **存量 `projects.start_date / end_date` 字段兼容**：保留旧 `String(20)` 列只读过渡，新增标准 `Date` 列 `planned_start_date` / `planned_end_date` / `baseline_end_date` / `actual_start_date` / `actual_end_date`，迁移时幂等解析回填旧值并双向同步。
3. **老接口多租户隔离、软删与 RBAC 底座加固**：补齐 `projects/api/projects.py` 与 `versions.py` 的 `tenant_id`、`is_deleted == False` 过滤及 `check_permission(...)` 校验；`delete_version` 改为软删；`projects.code` 调整为租户内未删部分唯一索引 `uq_projects_tenant_code(tenant_id, code) WHERE is_deleted = false`。
4. **`ProjectScopeResolver` 全平台 5 域同步接入**：Phase A 激活 Redis 快路径版 `ProjectScopeResolver` 时，同步将 `projects`、`work_items`、`test_management`、`api_testing`、`ui_testing` 以及 `ai_platform`（替换 `code_repo/service.py` 自写函数）统一收敛至 `projects.facade.get_visible_project_ids`。
5. **统一质量门禁单一真源**：复用 `test_management/facade.py` 已落地的 `tm.quality_gate.default` 与 `get_version_test_gate_metrics(version_id)`，项目设置 Tab 提供可视化编辑 UI，版本级仅存差异覆盖与确定性可选自动化绑定。
6. **深链路由与遗留页面收口**：修正 `projects/ai_adapter.py` 深链由 `/projects/{id}` 改为 `/management/projects/{id}`，清理或重定向前端遗留 `frontend/src/views/ProjectDetail.vue`。

---

## 二、权限体系与项目生命周期治理规范（核心深化）

### 2.1 两层正交权限模型（全局 IAM × 项目域角色）

复用现有系统 IAM（`User.is_superuser`、`sys_groups`、`sys_permissions`），不造第二套全局账号体系，按两层分工裁决：
- **第一层（系统级 IAM）**：管 **模块入口权限、全局新建项目权、系统超管兜底权**。
- **第二层（项目域内 `project_members`）**：管 **单项目的数据可见性、日常协作权与项目治理权**。

#### 权限角色与业务职能解耦设计
- **项目权限角色（`project_members.role`，4 级单选，决定操作边界）**：
  - `project_owner`（项目所有者）：默认创建人，**每个项目强制至少保留 1 人**（防删光管理员锁死）；拥有项目内最高治理权。
  - `project_admin`（项目管理员）：项目日常管家（排期/基线/门禁/成员/发版），不可删项目、不可转让/移除 `project_owner`。
  - `member`（项目成员）：产/研/测正常协作（建/改需求、任务、缺陷，执行测试，登记风险，勾选本人负责节点 Checklist）。
  - `viewer`（只读成员）：老板、外部/跨部门干系人，仅查看工作台、AI 简报、甘特图、测试报告及发表评论，不可修改任何业务数据。
- **业务职能标签（`project_members.titles`，JSONB 多选：`pm` / `po` / `dev_lead` / `test_lead`）**：
  - 与存量 4 张领队表（`project_managers`/`product_owners`/`dev_leads`/`test_leads`）在 Service 层双向同步，旧接口 100% 兼容；
  - 仅用于**默认责任人回填、甘特角色筛选、飞书精准 @通知**（如发版门禁特批时自动 @`pm` 和 `test_lead`）；
  - 迁移初始化规则：原 `project_managers` 默认赋予 `project_admin` + `["pm"]`，原 `product_owners`/`dev_leads`/`test_leads` 默认赋予 `member` + 对应职能标签（管理员随时可调整权限等级）。

#### 全角色权限裁决矩阵

| 能力 / 操作 | 系统超管 (`is_superuser`) | 项目所有者 (`project_owner`) | 项目管理员 (`project_admin`) | 项目成员 (`member`) | 只读成员 (`viewer`) | 非成员（`open` 项目） | 非成员（`members_only` 项目） |
|---|---|---|---|---|---|---|---|
| **查看项目及下属需求/任务/缺陷/测试/代码仓** | ✅ 全租户穿透 | ✅ | ✅ | ✅ | ✅ | ✅（需有系统 view 权限） | ❌ 不可见（被指派单据有防误锁兜底） |
| **新建/编辑需求、任务、缺陷、执行测试、记风险** | ✅ | ✅ | ✅ | ✅ | ❌ | ✅（需有系统 edit 权限） | ❌ |
| **勾选本人负责节点 Checklist / 更新本节点状态与实际时间 / 评论** | ✅ | ✅ | ✅ | ✅（仅限本人负责节点，不可改计划与基线） | 仅评论 | ✅（仅限本人负责节点） | ❌ |
| **修改里程碑计划排期 / 拖拽甘特 / 启停迭代 / 发脉冲** | ✅ | ✅ | ✅ | ❌ | ❌ | ❌ | ❌ |
| **锁定/重设基线、版本发版、门禁特批放行** | ✅ | ✅ | ✅ | ❌ | ❌ | ❌ | ❌ |
| **配置质量门禁阈值、自动化开关、绑定自动化** | ✅ | ✅ | ✅ | ❌ | ❌ | ❌ | ❌ |
| **增删成员、调整角色、切换 `open ↔ members_only`** | ✅ | ✅ | ✅（不可改 Owner） | ❌ | ❌ | ❌ | ❌ |
| **归档/暂停/删除项目、转让项目所有者** | ✅ | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ |

> **关键安全与体验铁律**：
> 1. **治理权严格按项目隔离**：哪怕项目是 `open` 模式，非本项目的 `project_owner`/`project_admin` 也**不能**拖拽排期、改门禁或启停迭代，防止误改他人项目；
> 2. **Fail-Closed 权限切换**：项目由 `open` 切为 `members_only` 后，即时清理 Redis 缓存（`proj:has_private:{tenant_id}` 与 `proj:scope:{tenant_id}:*`）并发布 `ProjectAccessChangedEvent`；非成员刷新原书签、AI 面板或 Saved View 时统一返回清晰 `403` 提示，不泄露标题或数据；
> 3. **协作者防误锁兜底**：`members_only` 下若某条缺陷/任务被显式指派给跨项目专家，该专家仍可查看并处理该单据本身，不阻塞协作。

### 2.2 项目生命周期状态规则与进度口径

- **完整生命周期约束**：
  - `new` / `planned` / `in_progress` / `published`：正常活跃流转，进入 `in_progress` 自动回写 `actual_start_date`，进入 `published` 自动回写 `actual_end_date`。
  - `suspended`（已暂停）：自动**暂停定时逾期预警**，不再刷屏催办；恢复进行中时提示是否整体顺延未完成里程碑排期。
  - `archived`（已归档）/ `terminated`（已终止）：进入**只读冻结态**（可查阅与导出，不可写操作），自动从默认活跃项目列表、组合路线图与**人员负载统计**中隐藏，且停止所有自动化预警；`project_owner` / 超管可一键「取消归档」恢复。
  - **软删除安全校验**：删除项目前展示关联资产汇总（活跃需求/任务/缺陷/测试计划数）二次确认，后端仅软删项目主记录，**绝不级联物理销毁历史工作项与测试资产**。
- **平滑进度计算口径（消除 0% 突变 100%）**：
  - 单个里程碑自身进度：已完成 = `100%`；进行中若有 Checklist 按勾选比计算，无 Checklist 但关联了需求/任务则按关联工作项完成比计算，避免一直卡 `0%`；
  - 项目整体进度支持 `auto_milestone`（各里程碑进度均值）、`auto_work_items`（需求/任务加权完成比）、`manual`（手工覆写）；当项目尚未建里程碑/工作项时展示 `0%（待排期）`，不误判为延期。
- **透明可解释的健康度评分规则与「原因胶囊」（拒绝黑盒标红）**：
  - **时间统一口径**：所有逾期天数、停留时长与窗口挤压天数统一按 **自然日** 计算（甘特图周末列以浅灰底色标出，便于人工结合工作日判断）；
  - **分阶段与按模块动态生效（防空数据误判）**：健康灯每条规则严格校验对应数据源模块与阶段能力是否就绪；**数据源未就绪或对应模块未启用时，该规则自动跳过不参与判定**（健康明细中标为「未启用/跳过」），绝不因空数据误报红黄灯；
  - **🔴 红灯触发基线**（任一已生效规则命中即标红）：存在逾期 > 2 天的关键里程碑 / 挤压测试窗口 > 2 天（**Phase A 比较「`submit_test` 提测里程碑结束日 vs 关联 `TMTestPlan` 开始日」；Phase B2 补齐开发计划轨后叠加真实迭代/需求/任务排期结束日**） / 存在未关闭 P0 缺陷 / 存在逾期未闭环高优 Blocker（Phase B2 起生效）；
  - **🟡 黄灯触发基线**（任一已生效规则命中即标黄）：有里程碑临近到期 ≤ 2 天且进度 < 70% / 未关闭 P1 缺陷超门禁阈值 / 迭代燃尽滞后理想线 > 20%（Phase B2 起生效） / 绑定代码仓连续 5 个自然日零提交（Phase C 起生效，且仅对已绑定代码仓的进行中项目生效）；
  - **🟢 绿灯**：无上述红黄灯命中；
  - **强制附带「原因胶囊（Reason Chips）」**：项目列表与项目顶栏在红/黄灯旁直接展示 1~2 条精炼根因（如 `🔴 2 节点延期`、`🔴 挤压测试 3 天`、`🟡 1 个 P0 未关`），**点击胶囊直接跳转至引发告警的具体节点/缺陷/风险**；
  - **人工覆写透明留痕**：`project_owner`/`project_admin` 可手工覆写健康灯（强制填写理由记入 `project_activities`），界面清晰并列展示“系统评估 🔴 / PM 标定 🟡”。

---

## 三、数据快照与变更审计设计（不可篡改、可回溯）

### 3.1 三类不可变数据快照

| 快照类型 | 存储字段 | 触发时机 | 冻结内容 | 业务价值 |
|---|---|---|---|---|
| **① 每周健康脉冲快照** | `project_status_updates.metrics_snapshot_json` | PM 点击「发布健康脉冲（周报）」瞬间 | 当刻真实 KPI：整体进度%、需求/任务完成与逾期数、未关 P0/P1、近 7 天关闭数、测试执行率/通过率、延期里程碑数 | 还原 **“上周 vs 本周”真实趋势变化**，防止实时数据覆盖历史或手工美化周报 |
| **② 版本发布 / 门禁特批快照** | `versions.release_snapshot_json` & `gate_override_json` | 版本切换为「已发布」（全绿通过或红灯特批放行）瞬间 | 当刻生效门禁阈值 + 各项实测值（P0/P1、手工测试、自测单、显式绑定自动化）+ 红绿灯判定 + 特批人/原因 | 线上复盘时拥有不可抵赖的铁证，还原发版一刻是否带病上线及特批决策人 |
| **③ 迭代承诺 & 每日燃尽快照** | `project_sprints.committed_scope_json` / `daily_burndown_json` / `summary_snapshot_json` | ① 启动迭代冻结初始承诺范围；<br>② 每日 23:55 定时记录当日剩余/新增/完成点数；<br>③ 结束迭代冻结复盘与结转清单 | 初始单据 ID 与点数、每日燃尽序列、最终完成率与结转单据列表 | 精准识别 **Scope Creep（迭代中途加塞）**；燃尽图/速率图毫秒级渲染 |

### 3.2 基线管理与 9 类高价值变更审计流（`project_activities`）

1. **三时间轴防滑坡机制**：
   - `projects`、`project_milestones`、`versions` 统一维护 **`baseline_end`（锁定基线） / `planned_start & planned_end`（当前排期） / `actual_start & actual_end`（实际执行）**；
   - 评审定稿后由 `project_owner` / `project_admin` 点击「锁定基线」写入 `baseline_end`（平时只读）；后续拖拽或修改 `planned_end` **晚于 `baseline_end` 时，系统强制要求填写变更原因**，甘特图继续保留基线虚线框，真实滑坡天数无处隐藏；
   - 同步支持 **需求范围变更标识**：在项目/版本锁定基线后新增进来的 `REQ` 自动标记 `is_scope_change = true`（或在看板/甘特带「基线后新增」角标），非 Scrum 项目也能清晰感知范围蔓延。
2. **高价值项目审计流（`project_activities`，Append-Only 只追加不可修改）**：
   - 日常改任务描述/评论留在各工作项自身历史表中，不污染项目审计流；`project_activities` 精准记录 **9 类高价值治理与排期变更**：
     1. 排期调整 / 锁基线 / 重设基线（带 `before`、`after`、滑坡天数与原因）
     2. 里程碑达成、回退或删除
     3. 迭代启动、结束与结转
     4. 版本发布与 **质量门禁特批放行**
     5. 质量门禁阈值、自动化规则或确定性自动化绑定修改
     6. 成员增删、角色升降级（`member ↔ project_admin` / 转让 `project_owner`）
     7. 数据可见性切换（`open ↔ members_only`）
     8. 项目状态流转（暂停/归档/恢复）与健康灯人工覆写
     9. 高优风险升级与闭环
   - 每条记录含 `actor_id`、`action_type`、`target_type/target_id`、人类可读 `summary` 与结构化 `detail_json`，支持在「设置 → 变更审计」按类型与操作人筛选导出。

---

## 四、领域全景与多模块双向联动闭环

```text
┌──────────────────────────────────────────────────────────────────────────────────────────┐
│                 Project（项目指挥中枢 · 模板 / 可见性 / 三线聚合 / 自动化开关）             │
└────┬────────────┬────────────┬────────────┬────────────┬───────────────────────────┬─────┘
     │            │            │            │            │                           │
     ▼            ▼            ▼            ▼            ▼                           ▼
┌─────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐        ┌─────────────────────┐
│综合计划  │ │工作项域   │ │测试质量域 │ │版本发布域 │ │文档与RAID│        │NovaDev AI 中枢      │
│Master   │ │work_items│ │test_mgmt │ │Releases  │ │Docs+Risk │        │(EntityAiPanel +     │
│Plan     │ │          │ │          │ │          │ │          │        │ DraftResourceHandler│
│·项目里程碑│ │·需求 REQ │ │·测试计划  │ │·统一门禁  │ │·PRD文档   │        │ + MCP + 飞书群)     │
│·开发迭代 │ │·任务 TASK│ │·多端轮次  │ │·确定性可选│ │·代码仓活跃│        │·5秒 AI 作战简报      │
│·测试计划 │ │·缺陷 BUG │ │·自测单    │ │ 自动化绑定│ │·RAID台账  │        │·PRD一键拆计划草稿   │
│·三轨甘特 │ │·层级树   │ │·测试报告  │ │·特批快照  │ │·健康脉冲  │        │·需求一键拆多端任务   │
│·人员负载 │ │·看板     │ │          │ │·AI发版说明│ │·审计流    │        │·代码事实进度校验    │
└─────────┘ └──────────┘ └──────────┘ └──────────┘ └──────────┘        └─────────────────────┘
```

### 跨模块双向联动机制
1. **项目 ↔ 测试管理（双向）**：
   - 项目「综合计划」与「测试与发布」按 `TMTestPlan.project_id == project.id OR version_ids 包含本项目版本` 联合去重拉取测试计划、多端轮次、自测单与报告，避免跨项目测试计划漏展示；
   - 支持在项目节点/版本页**一键拉起创建 `TMTestPlan` 或 `TMSelfTest`**（预填 `project_id`/`version_id`/需求范围/建议时间窗）；测试轮次执行与报告签发自动回映项目甘特图与发布门禁。
2. **项目 ↔ 工作项（双向）**：
   - 项目内原地抽屉连刷 `REQ` / `TASK` / `BUG`，任务与缺陷变化自动驱动需求进度、迭代燃尽与项目进度；严守跨模块无直接 ORM 导入、无强级联删除外键红线，全部走 `work_items.facade` 与 `EventBus`。
3. **项目 ↔ 接口/UI 自动化（确定性可选显式绑定）**：
   - 通过 `projects.bound_automation_json` 与 `versions.bound_automation_json` 按需绑定 0~N 个确定性接口测试计划（`api_plan_ids`）与 UI 自动化任务（`ui_task_ids` / `ui_comparison_ids`）；未绑定自动跳过，已绑定精准拉取所选计划/任务的最新执行通过率。
4. **项目 ↔ AI 平台（Web / 终端 Claude / 飞书群三端同源）**：
   - 全部复用统一确定性聚合接口 `build_project_executive_facts(project_id)` 与 4 个 `DraftResourceHandler`，保证三端口径 100% 一致。

---

## 五、易用好用设计：6 大作战视角、三轨树形甘特与 UI 体验铁律

### 5.1 项目列表、组合大盘与发版日历（`ProjectList.vue` + `/management/roadmap` + `VersionList.vue`）
- **4 视图切换（记忆于 `localStorage`）**：
  1. **表格视图（默认，支持行内编辑）**：免弹窗改健康灯/状态/优先级/目标结束日；支持 **星标置顶常用项目（Star/Pin）**；进度条采用 **多段彩色微条**（绿=已完成 / 蓝=进行中 / 红=延期阻塞 / 灰=待开始，悬停秒看分布）+ **红黄灯原因胶囊（点击直达根因）**；**性能红线**：列表指标统一读取 `projects.metrics_cache_json` 聚合快照（由关键变更事件 + 轻量定时任务异步刷新，或走批量 Facade 聚合），**严禁逐行 N+1 跨模块实时查询**；
  2. **卡片视图**：按健康度（管理层红黑榜）或产品线分组巡检；
  3. **多项目组合甘特（Portfolio Gantt）**：含基线虚线、跨项目依赖红线与一键「会议投屏全屏模式」；
  4. **人员排期负载热力图（Workload）**：跨项目成员负载过载标红。
- **跨项目「版本发版日历（Release Calendar）」**：在全局 `VersionList.vue` 增加 **列表 / 月历双视图**，在日历格子里用红黄绿门禁徽章标出全平台每天的提测节点与目标发版版本，一眼防范多项目同日撞车上线。
- **自定义保存视图（Saved Views）**：内置「星标项目 / 我参与的 / 进行中 / 红黄灯预警 / 本月待发版 / 已归档」，支持保存个人或团队共享筛选视图。
- **侧边栏导航收口**：项目组包含「项目管理」「版本发布」；工作项子菜单收口「需求管理」「研发任务」「缺陷管理」（原 `/defects*` 全路径 100% 兼容）。

### 5.2 `/management/projects/:id` 现代项目工作台（6 大作战 Tab + 角色视角 + 极速流）

顶部常驻指挥栏：**项目下拉极速切换器**（点项目名直接秒切其他项目同 Tab，无需退回列表）、健康灯 + **原因胶囊**、可见性徽章、计划/实际起止日、**角色视角预设芯片**（`总览` / `研发` / `测试` / `管理层红黑榜` + `只看与我相关` 开关，自动记住用户偏好）、以及「AI 梳理项目状况」「发布本周脉冲」「极速建单」「全屏投屏」「导出汇报」。

| Tab | 核心内容 | 易用性 & 减负亮点 |
|---|---|---|
| **1. 概览 & AI 简报** | ① **首屏 5 秒 AI 作战简报卡**（态势一句话 + 三线计划偏差 + 今日 TOP 3 阻塞直达 + 发版门禁缺口 + 一键复制 Markdown）；<br>② **核心 KPI 卡**（多段彩色进度条、需求完成率、开发进度、测试通过率、未关 P0/P1、基线后新增需求数、距发版倒计时）；<br>③ **角色专属速览卡**（研发看本人任务/缺陷与提测倒计时；测试看待验收自测单/轮次进度；PM/老板看红黑榜与 **Linear 健康脉冲流 Weekly Pulse**）；<br>④ **高优风险/阻塞置顶卡（显示当前卡点责任人 + 已停留天数 + 一键飞书催办）** | 不同角色打开 5 秒直击重点，看到风险 1 次点击即可飞书催办 |
| **2. 综合计划（Master Plan）** | 顶部 4 种视图一键切换：<br>① **高颜值三轨树形甘特图**（默认，详见 5.3 节）；<br>② **飞书式 DAG 节点流**（多端并行泳道、前置依赖、**卡片直显「当前处理人 · 已停留 N 天」+ 一键飞书催办**、交付 Checklist、一键拉起自测单/测试计划）；<br>③ **开发迭代冲刺（Sprints）**（左右分栏 Backlog 规划、含 Scope Creep 的增强燃尽图、速率图、一键结转）；<br>④ **人员负载视图**（本项目成员排期与过载标红） | 项目/开发/测试三计划同屏管控；`kanban` 项目自动隐藏无用迭代视图；支持一键全屏投屏开周会 |
| **3. 工作项（Work Items）** | 原地嵌入 `work_items`：<br>① **需求树形表格**（展开 `REQ` → 子 `TASK` 与关联 `BUG`，基线后新增需求高亮角标）与 **`vuedraggable` 敏捷看板**双切；<br>② **行内极速添加（Inline Quick Add）**（需求树子项/看板列底 `+ 一行回车保存`，免弹大表单）+ **多选批量操作栏**（批量移迭代/改版本/改负责人/改状态）；<br>③ 按类型/版本/迭代/端/责任人/「只看我的」秒筛 + 支持导出 Excel；<br>④ **右侧分屏抽屉连刷**（内置统一 `@提及` 评论 + 飞书深链通知） | 产/研/测 1 个入口极速批处理所有工作项，零跳页丢上下文 |
| **4. 测试与发布（Quality & Releases）** | 围绕版本形成 **交付质量闭环**：<br>① 版本表格/日历/时间轴（负责人头像优先于旧纯文本兼容展示，目标/基线/实际发布日、Git Tag）；<br>② 展开版本直看：**关联测试计划/多端轮次（一键带返回面包屑跳入执行页）+ 自测单 + 确定性可选绑定接口/UI 自动化结果 + 已签发测试报告**；<br>③ **统一质量门禁体检卡**（红绿灯明细 + 特批放行快照审计）；<br>④ **AI 一键起草并导出 Markdown Release Notes** | 测试执行与发版决策无缝融合 |
| **5. 文档与风险（Docs & RAID）** | ① **交付文档中心**：聚合 `RequirementDocument`（PRD 上传/版本管理/一键 AI 拆计划）与外部文档链接（Figma/飞书文档/接口文档）；<br>② **RAID 风险/阻塞/决策台账**（关联节点/工作项、显示停留天数 + 一键飞书催办 + 统一 `@提及` 评论）；<br>③ **代码仓与 AI 记忆**：复用 `AiCodeReposPanel`（展示异步缓存的近 7 天提交活跃度）与 `AIScopeMemory` | 资料、代码、协作讨论与雷区集中沉淀，自动喂给 AI |
| **6. 设置（Settings）** | ① 成员权限矩阵管理（`project_owner`/`project_admin`/`member`/`viewer` + 多选职能标签 + 部门批量导入）；<br>② 可见性切换（`open` ↔ `members_only`）；<br>③ 模式/模板/基线锁定/归档与暂停；<br>④ **统一质量门禁配置 UI**（读写 `tm.quality_gate.default` 项目级配置 + 确定性自动化默认绑定）；<br>⑤ **6 条开关式自动化规则**；<br>⑥ **9 类高价值变更审计流（Activity Log）** | 治理与审计集中收口，普通成员不干扰 |

### 5.3 专章：高颜值、易用的「三轨树形项目甘特图（Master Gantt）」

零新增重型第三方库，基于 Vue 3 + CSS Grid + SVG 连线自研轻量高性能甘特引擎：

1. **清爽分层与渐进展开（不杂乱）**：
   - 左侧固定可调宽树形清单 + 右侧同步滚动时间轴，支持 **「按三轨计划分组（项目计划 × 开发计划 × 测试计划）」** 与 **「按版本交付分组」** 一键切换；
   - **默认展开至 Level 1**（项目里程碑 + 开发迭代 + 测试计划，保持 10~15 行一眼看完），点击左侧小三角平滑展开 **Level 2 子节点**（需求 `REQ` / 多端任务 `TASK` / 研发自测单 / 多端测试轮次 `R1/R2`），清晰呈现每个子节点的状态、责任人头像与时间轴；
   - 新项目无数据时展示 **Smart Empty State**：「套用推荐模板生成计划」或「上传 PRD 让 AI 一键拆解」。
2. **高颜值视觉语义**：
   - **状态色系**：待开始（柔灰蓝描边）、进行中（科技蓝 + 左侧真实进度填充）、已完成（翡翠绿 + 微勾）、临期/轻度风险（琥珀黄）、已延期/阻塞（珊瑚红 + 逾期斜纹溢出）；
   - **三线对齐**：主条（当前计划+真实进度）、底部 `3px` 浅灰虚线（锁定基线 `baseline_end`）、实际锚点菱形（`actual_start/end`）、贯通全表的珊瑚红 **今日竖线**，以及 **开发延期挤压测试窗口的浅红碰撞警示带（「挤压 N 天」）**；
   - **SVG 依赖连线与悬停聚焦**：细腻贝塞尔曲线连接 DAG 前后置节点，悬停任意节点自动高亮其完整依赖链，其余淡化聚焦。
3. **顺手防误触交互**：
   - 快捷控制条：`日 / 周 / 月 / 季度` 切换、「定位今天」、「全部展开/折叠」、筛选芯片（全部 / 仅看延期与风险 / 仅看与我相关 / 按轨 / 按端）、导出 PNG/Excel；
   - **防误触拖拽与跨模块只读边界**：普通单击条块直接打开右侧分屏抽屉（零跳页编辑/勾选 Checklist/跳转测试执行）；仅当具备 `project_owner`/`project_admin`/超管权限且悬停在条块拖拽手柄上时才允许平移或缩放日期，超出基线强制记录原因；**明确只读边界**：仅里程碑、迭代、需求、任务支持在甘特中拖拽调排期，**测试计划轨（`TMTestPlan` / 多端轮次）归属 `test_management`，在项目甘特中严格只读展示**（不绕过测试负责人改测试排期），点击条块直接跳转测试计划/轮次详情页；
   - 悬停 200ms 弹出精致悬浮卡（Hover Popover），秒看状态、责任人、三组日期、完成率、关联 P0/P1 缺陷数与延期天数。

### 5.4 全局布局、协作催办与交互工程铁律（杜绝常见 UI 坑）
- **严格适配平台固定视口滚动体系**：遵循 `App.vue` (`100vh; overflow: hidden`) 与 `MainLayout.vue` (`.content { flex: 1; overflow: hidden; }`) 规范——所有项目页根节点必须采用 `flex: 1; min-height: 0; height: 100%; display: flex; flex-direction: column;`；工作台顶栏/Tab 固定，内容区独立滚动；甘特图严格锁定「顶部时间刻度吸顶 + 左侧树列固定 + 右侧画布独立双向滚动」，杜绝双滚动条与底部裁切。
- **「卡点催办」与边界清晰的 `@提及` 协作闭环**：在甘特悬浮卡、节点流、高优阻塞工作项与 RAID 风险卡上直接显示 **当前责任人 + 已停留/已逾期天数 + 一键「催办」按钮**（调用 `notification_center` 发送飞书卡片深链，内置 **4 小时防骚扰冷却**）；评论数据严守模块边界——项目域实体（里程碑/健康脉冲/RAID 风险）使用 `project_comments`，工作项实体（需求/任务/缺陷）统一留在 `work_items` 复用既有缺陷评论机制，前端封装统一 `@提及` 评论组件并在通知点击后直达对应抽屉。
- **会议投屏模式 + 零跳页连刷 + 返回面包屑**：概览、三轨甘特与组合路线图提供一键「全屏/会议投屏模式」（隐藏侧边栏放大关键红黄灯与时间轴，开早会/周会直接投屏过进度）；工作项与里程碑均走右侧 55%~65% 分屏抽屉；跳往 `SuiteExecution` 等重度执行页时携带 `?from_project=<id>&tab=plan` 返回面包屑。

---

## 六、AI 化提效与自动化闭环

1. **首屏 5 秒 AI 作战简报（三端同源 + 优雅降级）**：后端确定性聚合 `build_project_executive_facts(project_id)`（零幻觉真实指标）+ 轻量 LLM 提炼四段式简报（态势一句话 / 三线偏差与窗口挤压 / TOP 3 阻塞可直达 / 发版门禁缺口），Redis 缓存支持一键刷新，Web、终端 Claude、飞书群 `@NovaDev AI` 统一口径。**降级兜底**：当 LLM 未配置、调用超时或失败时，首屏自动无缝降级展示**确定性结构化事实卡片**（三线进度、逾期清单、门禁缺口完整可见），绝不白屏或报错阻塞。
2. **复用 `DraftResourceHandler` 注册 4 个 AI 草稿处理器（对话生成 → 微调 → 一键落库）**：
   - `project_plan_bootstrap`（读 PRD 一键生成里程碑 DAG + 初始需求 + 建议测试计划草稿）
   - `requirement_task_split`（读需求一键拆解多端研发任务 + 测试要点草稿）
   - `project_pulse_update`（自动梳理本周变化生成健康脉冲草稿，一键发布并推飞书群）
   - `project_risk_draft`（AI 识别延期/窗口挤压/代码仓停滞后生成 RAID 风险草稿一键入库）
3. **代码仓事实校验（高性能异步缓存）**：`AICodeRepo` 新增 `activity_snapshot_json`（由现有 `ai-worker` 定时 reconcile 时写入近 7 天提交数、最近提交时间、活跃作者与摘要），Web 与 AI 简报毫秒级只读消费，识别“进度标进行中但仓库长期零提交”的静默停滞风险。
4. **6 个项目级 MCP 工具**（受 RBAC + `ProjectScopeResolver` 双重校验）：`get_project_executive_brief`、`list_project_master_plan`、`list_project_work_items`、`create_project_risk`、`check_version_release_gate`、`create_work_item_requirement_or_task`。
5. **6 条开箱即用开关式自动化规则 + 防刷屏通知治理**（存 `config_center`，由事件监听器 + `ReminderSourceProvider` 驱动）：里程碑临期/逾期预警与健康灯提示、高优风险到期催办、P0 缺陷自动升级 RAID Blocker、提测节点联动测试通知、门禁全绿/报告建议发布喜报推送、迭代燃尽偏差预警（`archived`/`suspended` 项目自动跳过）。**防刷屏策略**：日常临期/逾期类提醒默认复用 `notification_center` 每日汇总通道做聚合推送并尊重用户免打扰设置；仅高优阻断（P0/门禁特批）、主动一键催办（含 4 小时冷却）及 `@提及` 走即时单条推送。

---

## 七、统一发布质量门禁（Single Source of Truth）

全平台统一消费 `config_center` 的 `tm.quality_gate.default`（`平台 → 租户 → 项目配置 UI → 版本/测试计划差异覆盖`）：

| 维度 | 配置键 | 默认值 | 数据来源与规则 |
|---|---|---|---|
| **P0 / P1 未关闭缺陷** | `max_open_p0` / `max_open_p1` | `0` / `0` | `work_items.facade`（`work_items` 启用时生效） |
| **手工测试执行率 / 通过率 / 阻塞数 / AI 待复核** | `min_execution_rate` / `min_pass_rate` / `max_blocked_cases` / `max_ai_pending_review` | `100%` / `95%` / `0` / `0` | `test_management.facade`（版本存在关联测试计划/轮次时生效） |
| **研发自测单 / 测试报告结论** | `require_self_test_accepted` / `require_report_go` | `false` / `false` | `test_management.facade`（可选开启） |
| **接口自动化通过率（确定性可选绑定）** | `min_api_pass_rate` | `98%` | `api_testing.facade` 精准拉取 `bound_automation_json.api_plan_ids` 最新结果；**未绑定自动跳过** |
| **UI 自动化通过率（确定性可选绑定）** | `min_ui_pass_rate` | `90%` | `ui_testing.facade` 精准拉取 `bound_automation_json.ui_task_ids` / `ui_comparison_ids` 最新结果；**未绑定自动跳过** |
| **发布检查清单** | `require_checklist_done` | `true` | `versions.release_checklist` 必选项完成状态 |

- **软阻断与特批审计**：红灯时拦截返回 `409 Conflict` 及明细；`project_owner` / `project_admin` / 超管提交 ≥10 字特批原因可强制放行，冻结完整门禁快照至 `versions.gate_override_json` 与 `project_activities`，并自动飞书通知项目 `pm` 与 `test_lead`。

---

## 八、数据库模型与 Alembic 迁移设计（`v88` → `v90`，严格幂等零破坏）

### 8.1 `v88_project_modern_core`（Phase A）
- **`projects` 扩列**：`management_mode`、`visibility`（默认 `'open'`）、`health_status`、`health_override_mode`（`auto`/`manual`）、`health_reasons_json`(JSONB)、`health_summary`、`metrics_cache_json`(JSONB，缓存三线进度、未关 P0/P1 与当前节点摘要供列表毫秒级只读展示)、`metrics_refreshed_at`(DateTime)、`planned_start_date`、`planned_end_date`、`baseline_end_date`、`baseline_locked_at`、`actual_start_date`、`actual_end_date`（迁移幂等解析回填旧 `start_date`/`end_date`）、`progress_mode`、`progress_pct`、`template_id`、`bound_automation_json`(JSONB)、`automation_config_json`(JSONB)；`code` 改为租户内未删部分唯一索引 `uq_projects_tenant_code`。
- **`versions` 扩列**：`target_release_date`、`baseline_release_date`、`actual_release_date`、`git_tag`、`release_notes`、`quality_gate_override`(JSONB)、`bound_automation_json`(JSONB)、`release_checklist`(JSONB)、`release_snapshot_json`(JSONB)、`gate_override_json`(JSONB)、`pm_id`、`po_id`、`dev_lead_id`、`test_lead_id`（写入时双向同步旧姓名列）。
- **新增 6 张核心表**：
  1. `project_members`（`role`: `project_owner`/`project_admin`/`member`/`viewer` + `titles`: JSONB 多选职能标签，幂等回填旧 4 张领队表并双向同步）
  2. `project_milestones`（`stage_type`、`parallel_group`、`platform_tags`、`depends_on_ids`、`planned_start/end`、`baseline_end`、`actual_start/end`、`owner_id`、`checklist_json`、`deliverables_json`、`gate_binding_json`、`last_nudged_at` 防催办骚扰）
  3. `project_templates`（内置 4 套开箱模板，支持一键存为模板）
  4. `project_status_updates`（每周健康脉冲 + 不可变 `metrics_snapshot_json` + 飞书推送记录）
  5. `project_activities`（Append-Only 9 类高价值治理与排期审计流）
  6. `project_comments`（项目域专属轻量 `@提及` 评论表，仅限 `entity_type`=`milestone`/`pulse`/`risk`，严禁越界存储工作项评论） + `project_favorites`（用户星标置顶项目关联表，可同迁移建表）。

### 8.2 `v89_work_items_req_task`（Phase B1）
- **`wi_requirements`**（`seq` 自增 `REQ-001`、`project_id`、`version_id`、`sprint_id` 弱列、`milestone_id` 弱列、`parent_id`、`requirement_doc_id`、`title`、`description`、`req_type`、`priority`、`status`、`owner_id`/`dev_owner_id`/`qa_owner_id`、`story_points`、`planned_start/end`、`actual_end`、`platform_tags`、`acceptance_criteria`、`is_scope_change`、`is_deleted`）
- **`wi_tasks`**（`seq` 自增 `TASK-001`、`project_id`、`requirement_id`、`version_id`、`sprint_id` 弱列、`milestone_id` 弱列、`title`、`description`、`task_type`、`priority`、`status`、`platform_tag`、`assignee_id`、`reporter_id`、`estimate_hours`、`actual_hours`、`story_points`、`planned_start/end`、`completed_at`、`is_deleted`）
- **`wi_comments`**（或复用扩展 `work_items` 现有评论表，统一承载需求 `REQ` 与任务 `TASK` 的嵌套 `@提及` 评论，保持工作项域自治）
- **`defects` 轻量弱列**：`sprint_id`、`milestone_id`、`requirement_id`（普通索引，无跨模块强外键）。

### 8.3 `v90_project_sprints_risks`（Phase B2 + Phase C 支撑）
- **`project_sprints`**（`project_id`、`version_id`、`name`、`goal`、`status`、`start_date`/`end_date`、`started_at`/`closed_at`、`capacity_points`、`committed_scope_json`、`daily_burndown_json`、`summary_snapshot_json`）
- **`project_risks`**（RAID 台账：`risk`/`blocker`/`decision`、`level`、`status`、`milestone_id`、`sprint_id`、`owner_id`、`due_date`、`mitigation_plan`、`resolved_at`）
- **`project_saved_views`**（个人/团队共享保存视图）
- **`ai_code_repos` 扩列**：`activity_snapshot_json`(JSONB)。

---

## 九、分 3 期渐进式实施路线图与硬性验收标准

### Phase A：底座加固 + 权限矩阵与全域收口 + 6 Tab 工作台 + 甘特与健康脉冲 + 统一门禁 UI（预计 4~5 天）
- **交付**：`v88` 迁移；`projects`/`versions` 租户隔离、软删与 RBAC 修复；**5 域 + `ai_platform` 统一接入 `ProjectScopeResolver`**；4 级项目角色 + 多选职能标签管理与归档/暂停状态规则；`ProjectList.vue`（表格行内编辑/星标置顶/多段彩色进度条/红黄灯原因胶囊/卡片/模板建项）与 `VersionList.vue`（列表+跨项目发版日历）；`/management/projects/:id` 6 Tab 工作台（项目下拉速切 + 角色视角预设芯片 + 概览 & 5 秒 AI 作战简报 & 健康脉冲快照 + 高颜值三轨甘特第一版[项目里程碑轨 × 实时测试计划/多端轮次轨 + 全屏投屏] + 飞书式节点流[含停留时长与一键飞书催办] + 统一 `@提及` 评论 + 嵌入式缺陷工作项 + 版本发布/确定性可选自动化绑定/统一门禁与特批快照 + 门禁配置 UI 与 9 类变更审计流）。
- **验收**：`vue-tsc -b && vite build` 零错；系统超管 / `project_owner` / `project_admin` / `member` / `viewer` / 非成员越权矩阵 E2E 全通；`open ↔ members_only` 切换在 5 域 + AI 检索实时收口；甘特图多子节点展开、基线对比、防误触拖拽、一键飞书催办（含冷却防骚扰）与版本门禁特批快照全通。

### Phase B：需求/任务闭环（B1）+ 迭代/Scope Creep 燃尽/全三轨甘特/人员负载/RAID（B2）（预计 5~6 天）
- **B1（2~3 天）**：`v89` 迁移；落地 `REQ` 与 `TASK` 全套 API/Facade 与独立菜单入口；项目「工作项」Tab 升级为需求树形表格（支持行内极速添加 + 多选批量操作）+ `vuedraggable` 敏捷看板 + 原地抽屉连刷 + 基线后变更角标；打通需求/任务/缺陷/用例/测试计划双向关联。
- **B2（3 天）**：`v90` 迁移；落地 Scrum 迭代、Scope Creep 燃尽图/速率图与一键结转；三轨甘特图补齐中间「开发计划轨（Sprint → REQ → TASK）」+ 窗口挤压红带 + 多项目组合甘特与人员负载热力图；落地 RAID 台账（含停留时长与催办）+ 逾期飞书预警 + Saved Views + 导出能力。
- **验收**：完整跑通 `立项 → 锁基线 → 建需求 REQ（含基线后新增标识）→ 拆多端任务 TASK（含行内速加与批量排期）→ 排入 Sprint → 三轨甘特对齐并标红开发挤压测试窗口 → 中途加塞缺陷显现 Scope Creep → 结转下期 → 走通测试计划与门禁发版`。

### Phase C：AI-Native 深度提效 + 开关式自动化 + 文档质量全景（预计 2~3 天）
- **交付**：注册 4 个 `DraftResourceHandler` 至 `EntityAiPanel`；落地 `AICodeRepo.activity_snapshot_json` 异步缓存与静默停滞预警；补齐 6 个项目级 MCP 工具；落地 6 条开关式自动化规则；完善「文档与风险」Tab 与 `infra` 首页仪表盘插件卡片。
- **验收**：终端 Claude 与飞书群 `@NovaDev AI` 查询项目简报与 Web 端 100% 同口径；AI PRD 拆计划 / 需求拆任务 / 健康脉冲草稿可编辑一键落库；6 条自动化规则精准触发且对已归档/暂停项目静默。

---

## 十、防过度设计红线（保持 Linear 级轻快体验）

1. **零新增重型第三方前端库**：复用现有 `vue-echarts`、`vuedraggable`、`ant-design-vue` 与自研轻量 CSS Grid/SVG 甘特引擎。
2. **不做重型 BPMN 画布 / 分钟级工时考勤 / 独立富文本 Wiki**：用 DAG 依赖 + 可选故事点/估时 + `RequirementDocument` 与外部文档聚合覆盖 95% 高频需求。
3. **坚持确定性绑定与事实自动汇总**：接口/UI 自动化显式可选绑定不造假口径；研发/测试真实执行自动驱动进度不增加人工填报。

---

## 十一、横向对标终检：NovaDev v2.4 vs 飞书项目 & 主流平台

| 核心评估维度 | 飞书项目 (Meego) | Linear | Jira / PingCode / TAPD | Asana / Monday.com | **NovaDev v2.4（本方案）** |
|---|---|---|---|---|---|
| **易用性与低摩擦录入** | 表单偏重、配置门槛高 | ★★★★★ 极致轻快 | 表单与流程配置重 | ★★★★☆ 直观易上手 | **★★★★★** 6 大视角收敛 + 行内编辑/速加 + 批量操作 + 零重复填报 |
| **多端并行与节点卡点** | ★★★★★ 节点流/停留/催办 | ★★☆☆☆ 弱阶段卡点 | ★★★☆☆ 靠状态机模拟 | ★★★☆☆ 依赖线较轻 | **★★★★★** DAG 多端泳道 + 停留天数 + 飞书一键催办 + 绑定测试准入 |
| **三计划联动（项目×开发×测试）** | ★★★☆☆ 测试偏弱/需外接 | ★★☆☆☆ 无专业测试管理 | ★★★★☆ 需多模块切换 | ★☆☆☆☆ 无研发测试联动 | **★★★★★ 独家王牌**：同屏三轨树形甘特 + 实时检测开发挤压测试窗口 |
| **全员进度与风险一目了然** | ★★★★☆ 视图强但需配置 | ★★★★★ 健康脉冲 + 原因 | ★★★☆☆ 报表多但分散 | ★★★★★ 多段色条+红黑榜 | **★★★★★** 角色视角预设 + 透明健康规则 + 原因胶囊直达 + 多段进度条 + 发版日历 + 投屏模式 |
| **质量门禁与发版闭环** | ★★☆☆☆ 缺真测试/自动化 | ★☆☆☆☆ 无测试质量门禁 | ★★★☆☆ 缺陷卡点为主 | ★☆☆☆☆ 无 | **★★★★★ 独家王牌**：统一门禁真源 + 测试计划/轮次/自测/确定性自动化绑定 + 特批快照审计 |
| **AI 化提效与事实校验** | ★★★☆☆ 通用问答/摘要 | ★★★☆☆ 辅助分诊 | ★★★☆☆ 文案摘要为主 | ★★★☆☆ 文本辅助 | **★★★★★ 独家护城河**：5 秒三端同源作战简报 + 4 个可编辑草稿一键落库 + 代码仓事实防虚假进度 + Claude MCP 直控 |
| **权限隔离与合规审计** | ★★★★☆ 空间级权限 | ★★★☆☆ 团队级隔离 | ★★★★★ 复杂但精细 | ★★★☆☆ 基础权限 | **★★★★★** 系统超管 × 项目 4 级角色 + 职能标签解耦 + 5 域 Redis 快路径收口 + 3 类不可变快照 + 9 类审计流 |

---

## 十二、v2.5 代码级深度检视补丁：产研测同频运作模型、规划→执行衔接与统计口径纠偏（`v91` 增量落地蓝本）

基于对已落地的 `v88 ~ v90` 项目管理代码、`work_items`（需求/任务/缺陷）及 `test_management`（测试计划/多端轮次/自测单）源码的逐行联调检视，针对 **“同一个项目里产、研、测必须跑在同一套交付节奏上，且每一个汇总指标真实可信”** 的核心诉求，明确以下领域对齐准则与 8 项必改补丁：

### 12.1 核心概念对齐：项目阶段、开发迭代（Sprint）与测试轮次（Test Round）的统一关系

1. **消除“两套运作模式”割裂——全员围绕同一条交付主轴协同**：
   - **唯一业务主轴**：`交付版本/批次（Version / Sprint） → 需求范围（REQ） → 多端任务（开发 dev + 测试准备 test） → 研发自测提测（SelfTest） → 分轮次测试验证（R1 / R2...） → 门禁放行发布`。
   - **「开发迭代（Sprint）」≠「测试轮次（Test Round）」，二者是「时间交付周期」与「质量验证批次」的上下游/嵌套关系**：
     - **开发迭代（Sprint）**：回答 **“这个周期承诺开发交付哪些需求 `REQ`？”**（面向需求拆解与研发编码节奏）；
     - **测试轮次（Round 1 / Round 2）**：回答 **“针对已提测的这批需求，第 1 遍全量验证发现了多少缺陷、第 2 遍修完回归是否清零达标？”**（面向提测后的质量收敛节奏）。
   - **一套模型同时兼容团队两种真实排期习惯**：
     - **模式 A（版本大阶段接力：先开发阶段 → 后测试阶段，最常见）**：前期 1~N 个开发节点/Sprint 完成编码提测 → 进入测试阶段，依次执行规划好的「第一轮测试（R1 全量）」「第二轮测试（R2 回归）」「封板冒烟（R3）」；
     - **模式 B（敏捷双周迭代内闭环）**：单个 Sprint 周期内前 70% 时间完成 `dev` 任务提测，后 30% 时间在绑定该 `sprint_id` 的测试轮次内跑完 R1 + R2 验收。
   - **结构打通锚点**：`TMTestPlan` 与 `ExecutionSuite（测试轮次）` 补充弱关联列 `milestone_id`（对应项目规划测试节点）、`sprint_id`（可选对应敏捷迭代）、`requirement_ids`（本计划/本轮覆盖需求清单）及 `estimated_hours`（预计执行工时），彻底终结三轨各自悬空的局面。

### 12.2 立项「规划态节点 + 预估工时」→ 执行期「一键实例化测试计划/轮次」（解决时间差断层）

真实项目中，**立项排期时用例尚未写完、提测包尚未产出，测试不可能在立项第 1 天就建好带具体用例快照的执行轮次**。系统必须原生支持「先规划占位与评估工作量 → 到执行阶段再实例化具体测试计划/轮次」：

1. **立项/排期阶段（规划态）**：
   - PM 与测试负责人在项目「综合计划」中创建阶段节点（如 `第一轮系统测试`、`第二轮回归测试`，`stage_type = "qa_regression"` 或 `"submit_test"`），录入 **计划起止日 + 节点负责人 + 规划投入工时 `planned_hours`（及可选预计人数/用例规模）**；
   - 此时无需建具体测试套，但该节点的时间窗与 `planned_hours` **立即纳入甘特图窗口挤压检测与测试人员排期负载预估**，节点标记为 `📝 规划待实例化`。
2. **提测/执行阶段（一键实例化与双向绑定）**：
   - 到达测试阶段时，在里程碑节点抽屉（或 DAG 节点卡片）直接点击 **「🚀 实例化为测试计划 / 新增本轮测试」**（或绑定已有计划/轮次）：
     - 若项目当前版本尚无 `TMTestPlan`：一键创建 `TMTestPlan` + `R1 首轮执行套件`（自动继承项目、版本、节点起止时间、`planned_hours`、负责人及该版本下的需求 `REQ` 范围），并自动将生成的 `test_plan_id` / `suite_id` 回写至 `ProjectMilestone.gate_binding_json`；
     - 若已有 `TMTestPlan`（例如当前是「第二轮测试」节点）：一键在该测试计划下**派生新建 `R2 回归轮次`** 并自动绑定到「第二轮测试」节点！
   - **事实自动回写节点进度（消灭死卡 30%）**：一旦节点绑定了具体测试轮次/计划，首条用例开跑自动将节点置为 `in_progress` 并回写 `actual_start`；节点进度条实时等于所绑定轮次的用例执行率；轮次结轮（`closed`）自动提示或同步将节点置为 `completed` 并回写 `actual_end`。

### 12.3 「每一轮次到底测哪些？」—— 明确每轮测试范围契约（Round Scope Contract）

1. **打通 `REQ` ↔ `TestCase` ↔ `SelfTest` ↔ `ExecutionSuite（轮次）`**：
   - `TestCase` 新增可选 `requirement_id`（关联 `WIRequirement`，同时完全保留原 `document_id` 兼容）；
   - `TMSelfTest`（自测单）与 `ExecutionSuite`（测试轮次）新增 `requirement_ids`(JSONB)，明确声明本单/本轮覆盖的需求范围。
2. **不同轮次的标准范围构成与防漏检提示**：
   - **第 1 轮（R1 · 首轮测试）**：勾选本批次已提测的 `REQ` → 系统自动推荐这些 `REQ` 关联的全部有效用例 + 所选冒烟用例集；**防漏检提示**：若当前版本存在已提测 `REQ` 未被本轮任何用例覆盖，顶部温和提示 `⚠️ 尚有 N 个已提测需求未关联入轮用例`；
   - **第 2+ 轮（R2 / R3 · 回归与复测轮次）**：建轮弹窗清晰提供 4 项勾选来源：① **上轮 `失败 + 阻塞 + 未执行` 用例**；② **上轮发现且当前已修复待验证缺陷（`Defect`）关联用例**；③ **本轮新追加入轮的提测需求 `REQ` 用例**；④ **动态核心回归集（`tm_case_sets`）**；
   - **可视化范围摘要条**：轮次页顶栏与项目甘特图悬浮卡统一展示 **`本轮范围：覆盖 X 个需求 · 验证 Y 个已修缺陷 · 共 Z 条用例 · 预估 Wh`**。

### 12.4 产 / 研 / 测标准角色操作流与双维进度统计口径

| 角色 | 在项目内的标准闭环动作 | 系统自动计算的进度与汇总口径（零手工凑数） |
|---|---|---|
| **产品 / PM** | ① 在全局需求池 `/requirements`（支持无项目预录入）或项目内建 `REQ`，评审后归入项目/版本/迭代；<br>② 套用模板建里程碑（含开发节点与 R1/R2 测试规划节点 + `planned_hours`）并锁定基线 | · **需求交付率**：`已验收+已发布 REQ / 有效 REQ 总数`（同步单列基线后插单数）<br>· **里程碑阶段进度**：按绑定轮次执行率 / 挂载任务完成率 / Checklist 自动汇总 |
| **研发（Dev）** | ① 在 `REQ` 下拆多端 `task_type = 'dev'` 研发任务（指派到人、填预估工时 `estimate_hours`，可选填分支/PR）；<br>② 拖动看板或改状态（首个任务 `in_progress` 自动推 `REQ` 入研发中）；<br>③ 某 `REQ` 下 `dev` 任务全 `done` 后一键发起 `TMSelfTest` 提测单，并跟进修复缺陷 | · **开发任务进度（独立口径）**：仅统计 `task_type = 'dev'` 的任务完成率（同时支持按条数与按 `estimate_hours` / `story_points` 加权）<br>· **研发人员负载**：未完成 `dev` 任务工时 + 名下未关闭缺陷（P0/P1 加权） |
| **测试（QA）** | ① 在 `REQ` 下领 `task_type = 'test'` 测试准备任务（用例设计、用例评审、测试环境/数据准备）；<br>② 验收研发自测单（通过后自动推关联 `REQ` 入 `testing`）；<br>③ 从 R1/R2 规划节点一键实例化测试计划/轮次、圈选需求范围用例并执行（人工或派 Claude），结轮签发报告 | · **测试准备进度（QA Task 口径）**：独立统计 `task_type = 'test'` 的任务完成率（反映提测前用例与环境就绪度）<br>· **测试执行与收敛口径**：轮次执行率 + **按用例去重最新轮次最终通过率** + 阻塞/待复测缺陷数<br>· **测试人员负载**：未完成 `test` 任务工时 + 未完成测试节点 `planned_hours` + 未结轮指派待测用例折算工时 |

### 12.5 现存代码 8 处逻辑 / 统计 / 易用性缺漏修复清单（`v91` 实施项）

1. **【严重门禁口径 Bug 修复】多轮次测试通过率改为「按用例去重取最新轮次最终态」**：
   - 修复 `test_management/facade.py:get_version_test_gate_metrics` 与 `test_plans.py:_serialize_plan_list_item` 简单把 R1 失败数与 R2 通过数相加导致「R2 已全部复测通过但总通过率仍 83% 红灯阻断发版」的逻辑错误；保留单轮次原始快照的同时，计划级与版本门禁级按 `(case_id, platform)` 取最新轮次有效结果计算最终执行率与通过率（无 `case_id` 的快照按标题兜底）。
2. **【版本关联断链 Bug 修复】测试计划改版本 / 归入独立套件同步版本关联**：
   - 修复 `update_test_plan` 与 `attach_standalone_suite_to_plan` 未同步 `suite.versions`，并在 `get_version_test_gate_metrics` 中采用 `ExecutionSuite.versions` 命中 **OR** 所属 `TMTestPlan.version_ids` 命中联合去重查询。
3. **【开发/测试任务分流与统计补齐】前后端完整暴露 `task_type` 并拆分开发进度 vs 测试任务进度**：
   - `work_items/facade.py:get_project_req_task_summary` 拆出 `dev_task_total / dev_task_done / dev_hours_*` 与 `qa_task_total / qa_task_done / qa_hours_*`；
   - `ProjectWorkItemsTab.vue` 与 `TaskList.vue` 补齐任务类型标签、类型筛选器与行内快建类型选择；`ProjectOverviewTab.vue` 顶栏升级展示需求、开发任务、测试准备+执行三线真实指标。
4. **【里程碑规划工时、延迟实例化与进度自动驱动】**：
   - `project_milestones` 新增 `planned_hours`(Float)；里程碑详情抽屉补齐「规划工时」与「关联/一键实例化测试计划或第 N 轮测试」卡片（支持创建后自动回写 `gate_binding_json`）；
   - `compute_milestone_progress` 废除无 Checklist 时死卡 `30%` 的假逻辑，优先按已绑定的测试轮次/计划执行率或挂载在该节点下的 `WITask`/`WIRequirement` 完成率实时驱动。
5. **【测试人员真实负载纳入热力图】**：
   - `projects/api/portfolio.py:get_portfolio_workload` 新增调用 `test_management.facade.get_member_testing_workload_matrix`，将每位测试成员名下活跃未结轮的 **待执行用例数（折算预计工时）+ 待验收自测单 + 负责测试节点剩余规划工时** 计入负荷评分与热力图列，彻底解决测试高峰期在负载图显示“0 负荷空闲”的失真问题。
6. **【需求生命周期随研发/测试事实自动推进】**：
   - 子任务开跑自动将 `ready` 需求推进为 `in_progress`；某需求下 `dev` 任务全部 `done` 时在 UI 醒目提供「一键发起自测提测」；自测单验收通过或入轮开测自动推进需求为 `testing`；版本发布自动将该版本下 `accepted` 需求归档为 `released`。
7. **【需求池/公共任务解耦 `project_id` 强绑定】**：
   - `v91` 将 `wi_requirements.project_id` 与 `wi_tasks.project_id` 调整为 `nullable=True` + `ondelete="SET NULL"`，支持产品先在全局需求池沉淀未立项需求、评审立项后再划入具体项目，严守跨模块不级联物理删数据红线。
8. **【三轨甘特易用性收口】**：
   - 修复「按版本交付分组」漏掉开发轨（`Sprint / REQ / TASK`）的问题；
   - 修复开发轨节点漏传 `owner_id` 导致「仅看我的」筛选失效的问题；
   - 统一 `evaluate_project_health_and_metrics` 与甘特图的窗口挤压检测口径（同时覆盖 `submit_test` 里程碑、活跃 `Sprint` 及无计划级时间时回退取首轮 `ExecutionSuite.start_at`）。

---

## 十三、后续协同与化繁为简演进索引（2026-12-30 归档）

- 在 `v91` 产研测同频闭环与 `v92` 需求池/任务中心富工作项落地后，针对 **「需求池 × 任务中心 × 项目管理」三方协同打通、排期容器空值继承与换绑顺延、项目管理现网实现缺陷修复与界面减噪、以及「一键生成」能力分级准绳** 的完整源码深审定稿方案，已独立归档至同目录：
  - 👉 [NovaDev_需求任务与项目管理协同及化繁为简方案_v2.md](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/需求文档/NovaDev_需求任务与项目管理协同及化繁为简方案_v2.md)（v2.3 对标飞书零门槛终审定稿版，工时度量全链路已统一为小时 `h`）。
