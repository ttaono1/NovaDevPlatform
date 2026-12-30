# NovaDev 系统首页（个人研发工作台）综合对比与融合定稿方案（v3.1 自检补漏终审版）

> **文档状态**：自检补漏终审版 v3.1（综合对比 [v1.2 全景体验版](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/需求文档/NovaDev_首页个人工作台优化整改方案_v1.md) 与 [v2.0 极简瘦身版](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/需求文档/NovaDev_首页个人工作台优化整改方案_v2.md)，在 v3.0 融合基线上完成**全仓源码级二次自检补漏**：精准补齐 **目标页 `route.query` 承接缺口、`TestExecution` 真实列名 `trigger_by` 与计划执行显示 `None` 修复、`ai_platform` 真实模型 `AIClaudeSession`/`AIApprovalRecord` 门面封装、`openGlobalAiDrawer` 防 `MouseEvent` 污染、项目相关性三级筛选与 `ProjectFavorite` 星标互通、PM 负责里程碑/RAID 风险归口、4 卡槽位防跳变、抽屉内 `J/K` 批处理与关单防闪退、`LIMIT 20` 底部查全入口、后台标签页唤醒刷新及中文输入法 IME 防误跳** 等 10 大细节）  
> **设计宗旨**：**体验不缩水 · 界面不臃肿 · 零角色硬编码分支 · 后端逻辑与跳转链路 100% 严丝合缝**  
> **架构红线**：归属 `infra` 平台聚合壳（AST 守卫零直接 import 业务域私有 ORM），100% 通过 `DashboardWidgetRegistry` + `ENABLED_MODULES` 插件化驱动；强制接入 `ProjectScopeResolver` 堵死私密项目越权，严守 `api_testing` / `ui_testing` 无 `project_id` 强关联原则，**零新增数据库表迁移**。

---

## 一、v1.2 与 v2.0 两套方案深度综合对比与融合决策

在前期演进中，**v1.2** 侧重对标一线 SaaS 的极致交互闭环（原地抽屉串跳、最近访问接续、全站命令跳转、带词问 AI、跨端偏好保存），但在部分呈现上偏极客、混排流易杂乱；**v2.0** 侧重国内团队直观习惯与反过度设计（4 张动态数字卡、清晰分 Tab、零角色 `if-else`、任务行内秒改状态），但在瘦身时误砍了部分高价值体验，且在“测试待办复用”上存在未指派用例池污染开发首页的逻辑隐患。

**v3.0 的核心策略不是简单折中，而是通过精准的工程与源码复用，把两套方案的真正优势全部保留，并补齐底层逻辑闭环：**

| 对比维度 | v1.2 方案（优势与不足） | v2.0 方案（优势与不足） | **v3.0 融合定稿方案（优势全留 + 逻辑严密）** |
|---|---|---|---|
| **1. 首屏待办骨架** | ✅ 紧急事项置顶；含「我创建/跟进」<br>❌ 7 类异构单据混排在同一列表，扫描费眼 | ✅ **顶部 4 张动态数字卡 + 下方分 Tab 清单**，清爽直观<br>❌ 缺跨分类 P0 火情提醒（如 P0 缺陷藏在第 2 个 Tab 易漏看） | ✅ **保留「4 张有数优先数字卡 + 清晰分 Tab 清单」**，并在 Tab 首位增加智能 **`🔥 紧急/今日 (K)`**（仅聚合 P0/P1 缺陷、今日到期/逾期/阻塞任务、待复测、AI 待审批；`K=0` 时自动落焦首个有数业务 Tab），清爽与防漏兼得 |
| **2. 角色与防噪音逻辑** | ✅ 常用胶囊给角色默认推荐<br>❌ 依赖角色推断分支，难适配身兼多职的组长/全栈 | ✅ **消灭 `if role` 硬编码**，靠数据自驱动 + `⚙ 关注项` 屏蔽<br>❌ 直接照搬 `/tm/overview/action-queue` 全池口径会把项目内几百条未指派用例算到开发头上，导致测试卡霸占开发首页！ | ✅ **零 `if role` 硬编码 + 后端严格区分 `scope="mine"`（精确个人责任归属）与 `scope="visible_pool"`（测试概览公共池）**！开发绝不会被未指派 QA 用例刷屏，QA 负责人自动聚合本人用例、负责轮次与待验收自测单，辅以 `⚙ 关注项` 自由勾选屏蔽 |
| **3. 待办处理交互闭环** | ✅ **点击原地滑出详情抽屉**（支持父子单串跳），处理完 0 跳页折返<br>❌ 改个简单任务状态也要开抽屉 | ✅ **任务行内下拉 1 秒直接改状态**，极度顺手<br>❌ 彻底砍掉抽屉，看缺陷/需求每次都要整页跳走再后退重刷 | ✅ **三级黄金交互全保留**：① 任务行尾**行内 1 秒改状态**（带写权限守卫与 3 秒撤销）；② 点击缺陷/任务/需求标题 **按需懒加载滑出原地抽屉**（实查现网 3 个 `*DetailContent.vue` 均已原生支持仅传 `:id` 自加载，仅需 ~70 行薄壳、首屏 0 KB 负担！）；③ 测试轮次/自测单/Claude 直达专业执行台 |
| **4. 全局快速触达 (`Ctrl+K`)** | ✅ 支持 **40+ 菜单秒跳 + 单号直达 + 搜内容 + 带词转问 AI**<br>❌ 居中模态黑盒命令面板学习成本高，重写 `MainLayout` 菜单侵入大 | ✅ **MainLayout 顶栏显式搜索输入框**（类飞书，人人会用）<br>❌ 砍掉了“0ms 搜功能菜单”和“一键转问 AI”两大高频便利 | ✅ **采用顶栏直观圆角搜索框 `HeaderQuickSearch.vue`**（支持点击与 `Cmd/Ctrl+K` 聚焦，严格避让 `.xterm` 终端与编辑器），下拉面板内置 **① 本地 0ms 菜单直达（轻量只读索引+简拼，不动原菜单 DOM） ② 现网单号精准识别与跨模块检索 ③ 底部一键带词唤起右侧 AI 助手** |
| **5. 常用直达与偏好存储** | ✅ `config_center` 用户级 KV 跨设备漫游<br>❌ 重型拖拽弹窗开发重；直接写 `config_kv_settings` 会污染配置中心参数列表 | ✅ **极简 Popover 勾选面板** + `localStorage` 0ms 秒出<br>❌ 未按 `user_id` 隔离本地键名（公用机易串号），换测试机丢失钉选 | ✅ **Popover 勾选 + 一键置顶微调**；前端用 **`localStorage`（强制带 `:${userId}` 隔离键）0ms 首屏秒渲染**，后台静默同步 `kv_service` `"user"` 作用域（且在 `list_kvs` 默认排除 `"user"` 作用域，**100% 零污染统一配置中心列表**） |
| **6. 右栏：项目、接续与冷启动** | ✅ 有 **「最近访问接续」** + **「运行中 Claude 呼吸灯」** + **「新员工 30 秒引导卡」** | ✅ 有 **「参与项目（星标/风险置顶）」** + **「7 天临期里程碑与活跃轮次」** | ✅ **右栏上下两卡完美融合**：上卡「🚀 我参与的项目（星标/风险置顶 + 下一里程碑倒计时）」；下卡「⏱️ 进行中 & 最近接续（置顶运行中 Claude 会话/活跃轮次 + `router.afterEach` 轻量记录最近 5 条访问单据）」；新空账号自动合并展示快速上手引导卡 |
| **7. 自动化感知与无 `project_id` 口径** | ✅ 个人与全局均能感知自动化脉搏；明确无 `project_id` 强绑原则<br>❌ 底部独立横条占掉 48px 宝贵纵向高度 | ✅ 砍掉底部横条释放首屏空间；团队态势保留失败快报<br>❌ 个人工作台完全丢失今日自动化失败感知 | ✅ **砍掉占高的底部横条**，改为在右栏底部内嵌 1 行 `32px` **「今日自动化快报微胶囊」**（有异常自动标橙红）；个人与团队双视角严守 **`api_testing` / `ui_testing` 无 `project_id` 强绑原则**、东八区 `UTC+8` 0 点日界线、`FAILED/ERROR/TIMEOUT` 全计入及真实中文计划/场景名回填 |
| **8. 与最新 `v91/v92` 代码基线对齐** | ❌ 编写早于 `v92`，未覆盖无项目任务 `NULL` 过滤陷阱与 `v92` 新特性 | ❌ 编写早于 `v92`，未覆盖 3 级任务、阻塞态、工时与需求变更单 CR | ✅ **100% 对齐 `v91/v92` 源码**：修复 `project_id IS NULL` 无项目需求/任务 SQL 吞数据陷阱；显式标识 `🚧 阻塞任务`、3 级父子任务层级；需求待办纳入 **待评审需求 + 待确认需求变更单（CR）**；自动过滤已归档/终止冻结项目死单；团队态势无损保留现网「最新项目健康脉冲」 |

---

## 二、现网源码诊断与必须对齐的 8 项底层事实（含二次自检补漏）

经逐行核查现网 [Dashboard.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/views/Dashboard.vue)、[MainLayout.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/layouts/MainLayout.vue)、[dashboard_api.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/infra/dashboard_api.py)、[dashboard_registry.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/infra/dashboard_registry.py)、[kv_service.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/config_center/kv_service.py)、[test_execution.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/models/test_execution.py)、[api_testing/facade.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/api_testing/facade.py)、[ui_testing/facade.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/ui_testing/facade.py)、[ai_platform/models/claude.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/ai_platform/models/claude.py)、[ai_platform/models/governance.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/ai_platform/models/governance.py) 及刚落地的 `v92` 工作项模块，确立以下 **8 项源码级硬事实**：

1. **现网首页存在私密项目越权与串行浪费（必改安全与性能问题）**：
   - `dashboard_registry.collect_widgets(db, tenant_id=...)` 未透传 `current_user`，导致 `projects.overview` 与 `work_items` 直接返回全租户数据（含 `visibility='members_only'` 私密项目里程碑与脉冲），且 `for` 循环串行 `await` 4 个模块后前端丢弃了其中 3 个模块的结果。
2. **现网三大工作项详情组件 + 极速提缺陷弹窗均已原生就绪（高价值零成本复用事实）**：
   - [DefectDetailContent.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/work-items/defects/components/DefectDetailContent.vue)（第 811 行内置独立自拉字典兜底）、[RequirementDetailContent.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/work-items/requirements/components/RequirementDetailContent.vue)、[TaskDetailContent.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/work-items/tasks/components/TaskDetailContent.vue) 均支持仅传入 `:defect-id / :requirement-id / :task-id` + `mode="drawer"` 独立运行；
   - **自检补漏**：现网列表页 `/defects` 与 `/tasks` **并未实现 `?action=create` URL 参数**（若直接跳转不会弹窗），但现网已存在成熟的 [DefectQuickCreateModal.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/work-items/defects/components/DefectQuickCreateModal.vue)！因此首页 `+ 提缺陷` 应通过 `defineAsyncComponent` 原地唤起 `DefectQuickCreateModal`，`+ 建任务` 原地唤起轻量快建弹窗，**100% 闭环不落空**。
3. **`v91` 无项目公共工作项的 `SQL NULL` 过滤陷阱（极易踩坑）**：
   - `v91` 已将 `wi_requirements.project_id` 与 `wi_tasks.project_id` 放宽为 `nullable=True`（支持未立项公共需求池与无项目日常任务）。在 SQL 中执行 `WHERE project_id IN (visible_project_ids)` 会直接把 `project_id IS NULL` 的记录全部漏掉！
   - **正确逻辑**：个人工作台查询本人工作项时，条件必须为 `or_(Model.project_id.in_(visible_active_project_ids), Model.project_id.is_(None))`，同时排除已归档/终止冻结项目（`is_project_frozen`）的历史死单。
4. **`test_executions` 真实表结构与 `api_testing` / `ui_testing` 口径纠偏（自检发现重大字段差异）**：
   - 实查 [test_execution.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/models/test_execution.py)：触发者列名为 **`trigger_by: String(100)`**（存 `str(user.id)` 或 `"scheduler"` / `"ci"`，**无 `triggered_by` / `created_by` / `is_deleted` 列**！）；且计划级执行时 `plan_id` 非空而 `scenario_id` 为 `None`（导致现网旧首页第 97 行直接输出 **`场景 ID: None`**！）；此外 `platform` 列非空代表传统 UI 场景执行，而 [ui_testing/facade.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/ui_testing/facade.py) 另管理 `UITestTask` 与 `UIComparisonExecution` 两张独立表——统计时必须明确分域口径防止重复计数或漏计。
5. **目标页深度跳转 `route.query` 承接能力核查（自检补齐断裂跳转）**：
   - [SuiteExecution.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/test-management/views/cases/SuiteExecution.vue)（`/testing/suites/:id`）第 358~362 行**已原生支持 `?filter=retest|unrunnable|ai_pending&suiteCaseId=xxx`** 精准定位到单条用例；[ClaudeWorkbench.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/ai-platform/views/ClaudeWorkbench.vue) 第 336 行**已原生支持 `?sessionId=xxx`**；
   - 但 [ApiExecutions.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/api-testing/views/ApiExecutions.vue)（`/api-test/executions`）**尚无独立详情子路由且未监听 `route.query.executionId` / `route.query.status`** —— 本次实施须在 `ApiExecutions.vue` 补齐 ~10 行 `query` 监听自动展开 `drillExecution` 报告抽屉，否则首页失败快报点击无法直达报告！
6. **`ai_platform` 真实模型与跨模块 Facade 缺口**：
   - 实查 `ai_platform/models/`：Claude 会话表为 `AIClaudeSession`（归属列 `owner_id`，状态 `idle | running | waiting_approval | archived`，其中 **`waiting_approval` 即命令挂起待本人确认**），统一审批表为 `AIApprovalRecord`（`ai_approvals`，状态 `pending`，含 `expires_at` 过期时间与 6 类 `category`）；目前 `ai_platform/facade.py` 尚无工作台查询门面且未注册 `DashboardWidgetProvider`，需在 `ai_platform` 内封装门面严守 AST 边界。
7. **`MainLayout.vue` 中 `@click="openGlobalAiDrawer"` 的 `MouseEvent` 传参陷阱**：
   - 现网 [MainLayout.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/layouts/MainLayout.vue) 第 735 行绑定为无括号 `@click="openGlobalAiDrawer"`，点击时浏览器会自动把 `PointerEvent` 作为第 1 参数传入！扩展 `openGlobalAiDrawer(initialPrompt?: string | Event)` 时必须加 `typeof initialPrompt === 'string'` 类型守卫，并在 [AiChatDrawer.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/components/ai/AiChatDrawer.vue) 中判断若已有流式任务运行则仅填输入框不强行中断。
8. **任务状态机、写权限与项目星标表 `ProjectFavorite` 互通**：
   - `WITask` 合法状态为 `todo / in_progress / in_review / done / cancelled`，写权限通过 `projects/facade.py::get_collaborate_project_ids` 批量判定；项目星标表 `ProjectFavorite`（`project_favorites`）在现网 [projects/models.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/projects/models.py) 已存在，首页点 `★` 必须直接调现网项目星标接口保持全站星标双向同步，且右栏「我参与的项目」必须按 `星标 > 显式成员/四类负责人 > 名下有待办单据` 过滤，**绝不能把管理员可见的所有不相干公开项目全部塞进“我参与的项目”**！

---

## 三、核心逻辑设计：零 `if role` 硬编码实现“千人千面 + 绝不漏火情”

为了彻底解决 **“按角色写死页面导致逻辑臃肿难适配多角色组长，不按角色又容易看到不想关心的噪音”** 这一核心矛盾，采用 **「四层自然收敛机制」**：

### 3.1 第一层：模块开关与 RBAC 权限天然裁剪
- 严格受后端 `module_registry.is_enabled(code)` 与前端 `isModuleEnabled(code) && userStore.hasPermission(...)` 双重控制：未启用模块或无对应模块查看权限的用户，天然不查询、不展示对应分类卡片、Tab 与快捷入口（100% 杜绝 403 死链）。

### 3.2 第二层：后端「精确个人责任归属（`scope="mine"`）」统一聚合（零角色猜测、零公共池污染）
后端不写任何 `if user.role == 'DEV'` 分支，全部严格按 **“当前球是否真正在我本人脚下”** 聚合 6 类行动项（仅限**活跃可见项目 + 无项目公共单据**，自动剔除已归档/终止冻结项目）：

| 分类编码 | 分类名称 | 精确个人归属判定规则（为何不会产生跨角色噪音？） | 关键展示字段与排序优先级 |
|---|---|---|---|
| **`tasks`** | **待办任务** | `WITask.assignee_id == user.id` 且 `status not in ('done', 'cancelled')`（覆盖 `dev/test/design/ops/doc` 全部指派给我的任务） | `is_blocked=True`（🚧阻塞） > 已逾期 > 今日到期 > `priority(P0~P3)`；展示层级 `L1~L3`、任务类型色标、截止日、**行内状态下拉** |
| **`defects`** | **待修缺陷** | `Defect.assignees.any(User.id == user.id)`（M2M 指派表含我）且状态属于未关闭态（`not is_terminal`） | `P0/P1` 严重度 > 已逾期 > **停留天数（`已停 N 天`）** 降序；展示严重度、单号 `DTS...`、标题、当前状态 |
| **`testing`** | **测试与自测** | 抽离同源引擎 `query_testing_action_items(scope="mine")`：<br>① **待复测(`needs_retest`) / 转人工(`ai_exec_status='unrunnable'`) / 待执行用例**：仅限 `SuiteCase.assignee_id == user.id`，或未指派但**我是该轮次/测试计划负责人**，或（待复测）关联缺陷由我提报；<br>② **开发自测单(`TMSelfTest`)**：`pending/in_progress/rejected` 仅归属指派/创建人（开发自己）；`submitted` 仅归属关联计划/轮次负责人（验收 QA）！<br>*(注：彻底避免把项目公共未指派用例池塞给普通开发！)* | 🔥 缺陷已修待复测 > 🤖→👤 AI 不可执行待人工接管 > 被打回/待验收自测单 > 活跃指派轮次（附进度%） |
| **`requirements`** | **需求与节点** | ① **需求**：`user.id in (owner_id, dev_owner_id, qa_owner_id)` 且未关闭/未取消（含 **`WIRequirementChange.status == 'pending'` 待确认变更单 CR**、`review_status == 'pending'` 待评审需求、进行中需求）；<br>② **项目节点与高优风险（自检补漏归口）**：`projects` 域中 `owner_id == user.id` 且未完成的 **已逾期/7天内临期里程碑（`ProjectMilestone`）** 与 **未闭环高优 RAID 风险（`ProjectRisk`）**（杜绝 PM 里程碑已逾期但顶部待办卡全显 `0` 的盲区！） | 逾期里程碑/高优风险 > 待确认 CR 变更单 > 待评审需求 > 进行中需求；展示编号/节点名、版本 `v2`、子任务完成度 `3/5` 或逾期天数 |
| **`followed`** | **我提报/跟进** | **由我创建/提报但当前责任人在他人名下且未关闭**的缺陷（`reporter_id == user.id` 且我不在当前 `assignees` 中）、我提测等待 QA 验收的自测单、我关注（`watcher_ids` 含我）的未结工作项 | **今日状态刚发生流转（如 `刚修复待验证`）置顶** > 严重度/更新时间；完美满足测试同学盯开发修单进度的刚需 |
| **`ai_approvals`** | **AI 待审批** | `ai_platform` 启用时（经 `ai_platform.facade` 提供）：<br>① `AIClaudeSession.owner_id == user.id` 且 **`status == 'waiting_approval'`**（本人 Claude 会话正挂起等确认命令，直达 `/ai/claude?sessionId=...`）；<br>② `AIApprovalRecord`（`ai_approvals`）中 `status == 'pending'` 且未过期（`expires_at IS NULL OR expires_at > now`）且归属我审批的记录（涵盖 `claude_tool / ai_intent / test_review / self_healing / quota_request / high_risk_batch`，直达 `/ai/approvals`） | Claude 实时命令阻塞置顶 > 待审批单据创建时间，一键直达处理 |

> **天然分流效果验证**：
> - **后端开发**：名下自然只有 `待办任务` + `待修缺陷`（若有自测任务则 `测试与自测` 仅出现他自己的那张自测单，绝无 QA 公共用例噪音）；
> - **测试工程师**：名下自然浮现 `测试与自测（待复测/转人工/待验收自测/负责轮次）` + `我提报/跟进（盯开发修单进度）` + `待办任务（测试准备任务）`；
> - **产品 / 项目经理**：名下自然浮现 `负责需求（待审需求/待确认 CR/需求进度）` + `待办任务` + 右栏红黄灯项目与里程碑；
> - **身兼多职的技术组长**：哪几类球真在他脚下，哪几类就自动亮起，无需手动切角色！

### 3.3 第三层：顶部 4 张动态数字卡（含单次会话槽位防抖锁定）+ `🔥 紧急/今日` 智能焦点 Tab
1. **顶部 4 张数字概览卡自动按个人相关性排序（防跳变锁定）**：
   - 首次进入首页加载完成时，优先选出当前用户已开启关注且 **`count > 0`** 的前 4 个分类（不足 4 个有数分类时按默认序补齐 4 张保持栅格整齐），并**在当次停留会话内锁定这 4 张卡的槽位顺序**：当用户在本页把某张卡从 `1` 处理清零变为 `0` 时，**该卡片保持原位置不动并展示绿色 `0 ✓` 达成态**（绝不发生点完最后一条缺陷后卡片突然重排换位的视觉跳变！）；
   - 每张卡除主数字外，副标题直给高价值风险摘要（如：`今日到期 1 · 阻塞 1 🟠`、`含 P0/P1: 1 🔴`、`待复测 2 · 转人工 1 🔥`、`今日已修待验: 2 🟢`）；
   - **点击任意数字卡**，下方主清单立即联动切换至对应分类 Tab 并高亮卡片边框。
2. **清单首位的 `🔥 紧急/今日 (K)` 智能焦点 Tab**：
   - 自动抽取上述各分类中满足紧急阈值的条目（P0/P1 缺陷、已逾期/今日到期/`is_blocked` 阻塞任务、已逾期/3天内临期负责里程碑与高优风险、缺陷已修待复测/`unrunnable` 转人工、被打回自测单、Claude `waiting_approval` 与 AI 待审批）；
   - **智能默认落焦**：若 `K > 0`，进入首页默认选中 `🔥 紧急/今日 (K)`，确保跨分类火情 3 秒内必被看见；若 `K == 0`（无紧急火情），默认自动选中第 1 个 `count > 0` 的常规分类 Tab（如 `[待办任务 5]`），绝不让用户面对空列表！

### 3.4 第四层：1 秒 `⚙ 关注项` 个性化屏蔽记忆
- 待办面板右上角提供轻量 **`⚙ 关注项`** Popover 多选开关：用户可随时取消勾选自己不想在首页关注的分类（例如某主管只想看 `负责需求` 和 `待修缺陷`），勾选状态即时生效并持久化。

---

## 四、全新页面布局与全链路用户体验设计（14 寸笔记本一屏清爽直达）

### 4.1 视口空间预算与一屏弹性布局
针对主流 13/14 寸笔记本可视净高（`~680px`）：将全局搜索框统一收归 `MainLayout.vue` 顶栏右侧，砍掉重复正文搜索框与底部占高横条，采用 **固定视口一屏弹性布局（宽屏 `height: 100%; display: flex; flex-direction: column`，窄屏 `<1200px` 自动降级流式单列）**：
- **区域 A：紧凑问候与快捷直达头**（`~78px`）：问候语 + 高频极速发起按钮 + 视角切换 + `⚡ 常用直达` 钉选胶囊条；
- **区域 B：4 张数据自驱动动态数字卡**（`~76px`）：一眼看清名下工作负荷，点击联动切 Tab；
- **区域 C：双栏核心工作区**（`flex: 1`，约 `510px`，左右面板内部独立平滑滚动）：左 65% 分 Tab 行动箱（`42px` 高密度舒适行高，稳显 9~10 行）+ 右 35% 我参与的项目与进行中/最近接续。

```text
[MainLayout 顶栏]  ☰  首页                 [🔍 搜菜单、单号(DTS/TASK/REQ/TC)或关键词... Ctrl+K]  [🤖 AI助手] 🔔 👤
┌────────────────────────────────────────────────────────────────────────────────────────────┐
│ 👋 下午好，童涛 · 今日有 3 项紧急事项        [+ 提缺陷] [+ 建任务] [🤖 Claude]  [👤 我的工作台 | 🏢 团队态势] │
│ ⚡ 常用直达：[🎯 测试概览] [📋 测试计划] [💻 远程终端] [📖 知识库] [📌 NovaDev 2.5] [+ 钉选]        │
├────────────────────┬────────────────────┬────────────────────┬─────────────────────────────┤
│  待办任务       5  │  待修缺陷       2  │  测试与自测     3  │  我提报/跟进             4  │
│  今日到期 1·阻塞 1 │  含 P0/P1: 1 🔴    │  待复测 2·转人工 1 │  今日已修待验: 2 🟢         │
├────────────────────┴────────────────────┴────────────────────┴─────────────────────────────┤
│ 【左主区 65%：我的行动清单】                                   [⚙ 关注项] │ 【右副区 35%：项目与接续】      │
│ Tabs: [🔥紧急/今日 3] [待办任务 5] [待修缺陷 2] [测试/自测 3] [需求 1] [我提报 4] │ 🚀 我参与的项目 (星标/风险置顶) │
│ ───────────────────────────────────────────────────────────────────────── │ ─────────────────────────────── │
│ 🔴 [P0缺陷] DTS202612290001 Token刷新偶发401 · 已停2天 · NovaDev  [抽屉] │ ★ 🔴 NovaDev 2.5    78% 逾期1天 │
│ 🚧 [研发L2] TASK-089 补齐权限缓存单测 (阻塞)  · 今天到期         [进行中▼]│      距「封板验收」剩2天 [进入→]│
│ 🔥 [待复测] TC-00108 支付回调签名校验 (缺陷已修) · v2.5 R2回归   [去复测→]│ ☆ 🟢 AI-Agent中台   92% 迭代S4 │
│                                                                           │      P0/P1 已清零        [进入→]│
│  ── 切至 [待办任务 5] Tab 时的体验 ──                                     │                                 │
│ · [研 L1] TASK-088 权限中心重构 (子任务 2/3)  · 明天到期         [进行中▼]│ ⏱️ 进行中 & 最近接续            │
│ · [测 L1] TASK-092 编写登录回归用例           · 周五到期         [待开始▼]│ ─────────────────────────────── │
│   (点击标题原地滑出 TaskDetail 抽屉填工时/看评论；下拉1秒改状态)          │ 🟢 Claude: 排查飞书回写 (运行中)│
│                                                                           │ 📋 轮次: v2.5 R2回归 (进度 68%) │
│  ── 切至 [负责需求 1] Tab 时的体验 ──                                     │ 🕘 刚看: DTS202612280009 导出   │
│ · [待确认CR] REQ-014 差分升级包安全校验 · v2 · 子任务 3/4        [审变更] │ 🕘 刚看: REQ-014 差分升级包校验 │
│                                                                           │ ─────────────────────────────── │
│                                                                           │ 🔌 今日接口自动化 18 次 · 异常1↗│
└───────────────────────────────────────────────────────────────────────────┴─────────────────────────────────┘
```

### 4.2 五大核心用户体验细节规范（保留全部人性化巧思）

#### 1. 顶栏飞书式四合一全局搜索框（`HeaderQuickSearch.vue`）
- **直观零学习成本**：常驻 `MainLayout.vue` 顶栏 `AI 助手` 左侧，点击即展开下拉面板；同时监听全局 `Cmd/Ctrl + K` 快捷聚焦；
- **终端、编辑器与中文输入法（IME）防冲突硬守卫**：
  - 当 `document.activeElement` 位于 `.xterm`（保留 Web 终端原生 `Ctrl+K` 剪切行尾！）、`.monaco-editor`、`.ProseMirror` / `[contenteditable="true"]` 或普通输入框正在编辑时，一律放行原生快捷键；
  - **中文输入法 IME 防误跳**：搜索框监听 `Enter` / 上下方向键时，**必须前置校验 `if (e.isComposing || e.keyCode === 229) return`**，防止拼音输入法敲回车选词/上屏英文时误触发首条结果跳转；
  - **防乱序覆盖**：防抖检索统一绑定 `AbortController`，新词输入自动 `abort()` 上一次未完成请求；
- **四合一分层秒级响应（零侵入 `MainLayout` 原有菜单模板）**：
  1. **本地 0ms 功能菜单直达**：维护轻量静态目录 `quickMenuCatalog.ts`（含全站菜单标题、路径、中文与拼音首字母简拼如 `csjh -> 测试计划`、`yczd -> 远程终端`，预留 `knowledge` 与 `specialized_testing` 插槽），实时经过 `isModuleEnabled` 与 `userStore.hasPermission` 过滤，输入 `zd` 或 `计划` 0ms 出菜单直达；
  2. **真实单号正则精准识别（置顶高亮“直达单据”）**：
     - 缺陷单号：`^DTS-?\d{6,16}$`（精准适配现网无横杠 `DTS202612290001`）→ 首页内直接开抽屉，其他页跳 `/defects?defectId=...`；
     - 用例编号：`^TC[-_][A-Za-z0-9_-]+$`（同时兼容 `TC-00001` 与 `TC_DOC_001`）→ 直达 `/cases/list?keyword=...`；
     - 工作项与测试单号：`^(REQ|TASK|TP|ST|TR)-\d+$` → 精准直达对应 `/requirements/:id`、`/tasks/:id`、`/testing/plans/:id`、`/testing/self-tests/:id`、`/testing/reports/:id`；
  3. **180ms 防抖跨模块内容检索**：调用 `GET /api/v1/dashboard/quick-search?q=...` 并行返回可见项目、需求/任务/缺陷、用例、测试计划（每类 Top 4），支持上下方向键与 `Enter` 选中跳转；
  4. **底部一键带词问 AI（带类型安全防冲突守卫）**：当 `ai_platform` 启用且输入词非空时，下拉底部常驻 `🤖 让 AI 智能助手解答「<输入词>」`；`aiUiState.ts` 的 `openGlobalAiDrawer(promptOrEvent?: string | Event)` 强制校验 `typeof promptOrEvent === 'string'`（兼容 `MainLayout` 顶栏无参 `@click="openGlobalAiDrawer"` 传入的 `MouseEvent`），`AiChatDrawer.vue` 打开时若无正在流式输出的回复则自动发送提问，若有运行中流则仅填入输入框不打断当前输出。

#### 2. 顶部极速操作头、手动/自动保鲜与 `⚡ 常用直达` 轻量钉选
- **原地闭环极速发起按钮（不依赖列表页未实现的 `?action=create`）**：
  - **`+ 提缺陷`**：通过 `defineAsyncComponent` 原地懒加载现网成熟的 [DefectQuickCreateModal.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/work-items/defects/components/DefectQuickCreateModal.vue)，零跳页直接提单，提交成功后即时刷新首页计数；
  - **`+ 建任务`**：原地弹出 4 字段极简快建弹窗（标题、归属项目[可空支持无项目公共任务]、任务类型 `dev/test/...`、截止日，直调 `POST /api/v1/tasks`）；
  - **`🤖 Claude`**：`ai_platform` 启用时直达 `/ai/claude`；
  - **`🔄 刷新` 与后台标签页唤醒保鲜**：右上角提供轻量 `[🔄]` 刷新图标（悬停显示 `上次同步 HH:mm:ss`）；同时监听浏览器 `document.visibilitychange`，**当首页常驻后台标签页超过 `60s` 被重新切回前台（且当前未打开编辑抽屉/弹窗）时，自动静默拉新数据**，解决固定首页标签页一整天数据陈旧的痛点！
- **`⚡ 常用直达` + `[+ 钉选]` Popover**：
  - 首次无自定义配置时，从用户**有权限且已启用**的高频入口中自动选取前 5 个作为初始直达（无角色死绑，有权限才出现，100% 零 403）；
  - 点击 `[+ 钉选]` 弹出清爽 **Popover 面板**（上半区勾选常用功能页，下半区勾选「我参与的活跃项目」快捷钉选，支持点击 `↑` 一键置顶，上限 8 个）；
  - **双层无感存储**：修改瞬间写入 `localStorage`（键名 `novadev_dashboard_prefs:${userId}`，0ms 响应且防公用机多账号串数据），同时后台静默 `PUT /api/v1/dashboard/preferences` 同步至用户级 KV，换测试机登录自动漫游恢复；后端下发时自动剔除已归档/已删除或被移出权限的失效项目钉选。

#### 3. 左栏「三级交互闭环」、防竞态撤销与 `LIMIT 20` 查全出口
- **任务行内 1 秒改状态 + 无竞态 3 秒后悔药**：
  - 任务行尾直接渲染状态下拉胶囊（`待开始 / 进行中 / 评审/联调 / 已完成`，仅当后端返回 `can_edit: true` 时可点，只读成员展示纯静态标签防 403，按 `taskId` 加 `updatingSet` 防连点并发）；
  - **立即落库 + 快照回滚机制**（防延迟发请求期间刷新丢数据）：切换状态时**立即调用 `PUT /api/v1/tasks/{id}` 落库**并保存 `{ taskId, prevStatus }` 快照（若接口异常立即回滚 UI）；切为 `已完成 (done)` 时（若有未完子任务 `subtask_total > subtask_done` 先气泡提醒），列表立即乐观划掉并弹出 3 秒 `[撤销]` 轻提示——点 `[撤销]` 立即补发 `PUT /api/v1/tasks/{id}` (`{ status: prevStatus }`) 恢复原状态并插回原位！
- **异步按需工作项抽屉 `WorkItemQuickDrawer.vue`（支持 `J/K` 连续批处理 & 关单防闪退）**：
  - 点击任意 **缺陷 / 任务 / 需求** 行主体，原地右侧滑出异步加载的详情抽屉（复用现网 `DefectDetailContent` / `TaskDetailContent` / `RequirementDetailContent`），传入当前 Tab 列表的 `:can-prev` / `:can-next` / `:index-label`，支持在抽屉内按 **`J / K` 键直接连续批处理上一条/下一条待办**！
  - **保留抽屉回退栈（`drawerStack`）**：在需求抽屉里点子任务、或在任务抽屉里点父需求，抽屉顶栏自动出现 `← 返回 REQ-xxx` 原地串跳，右上角提供 `↗ 独立页打开`；
  - **关单不强关抽屉（防打断补评论/填工时）**：当用户在抽屉内将状态改为已完成/已关闭时，**抽屉保持打开不突然闪退关闭**（方便用户继续补填 `v92` 工时或回复评论），背景列表同步更新状态标记，待用户主动关闭抽屉或按 `J` 切下一条时再平滑淡出已办项！
- **专业执行台精准锚点直达**：
  - 点击测试待复测行 → 直达 `/testing/suites/${suiteId}?filter=retest&suiteCaseId=${suiteCaseId}`（现网 `SuiteExecution.vue` 已原生支持精准定位单条用例！）；
  - 点击 `unrunnable` 人工接管行 → 直达 `/testing/suites/${suiteId}?filter=unrunnable&suiteCaseId=${suiteCaseId}`；
  - 点击开发自测单 → 直达 `/testing/self-tests/${id}`；点击挂起 Claude 会话 → 直达 `/ai/claude?sessionId=${id}`。
- **`LIMIT 20` 截断透明化与一键查全入口**：
  - 当某分类 `total > items.length`（超过 20 条）时，该 Tab 列表底部固定展示清爽导航条：`当前仅展示最紧急的前 20 项，查看全部 ${total} 项 →`（带个人筛选参数一键跳往 `/tasks`、`/defects`、`/requirements` 或 `/testing/overview`）。
- **空状态温暖平衡（绝不出现“左空右满”尴尬）**：
  - 当本人名下所有待办均清零时，左栏展示清爽达成态 `🎉 太棒了，当前待你处理的事项已全部清零！`，并在下方自动温和展开最近 5 条 **`👁️ 我提报/跟进单据的最新进展`**（如刚被开发标记修复的缺陷），保持左右视觉平衡。

#### 4. 右栏「真我参与的项目 + 进行中与最近接续 + 今日自动化微胶囊」
- **右上卡 `🚀 我参与的项目`（严格相关性分级 + 复用 `ProjectFavorite` 全站星标互通）**：
  - **相关性范围过滤（防公开项目/超管刷屏）**：仅选取满足以下任一条件的可见项目：① 本人在 `ProjectFavorite`（`project_favorites`）点过星标 `★`；② 本人是 `ProjectMember` 显式成员或四大负责人（`project_manager_ids / product_owner_ids / dev_lead_ids / test_lead_ids`）；③ 本人在该项目下有未完成任务/缺陷/负责轮次。（绝不把毫不相干的租户公开项目塞入此卡！）
  - 按 `★ 星标置顶 > 🔴 红灯风险 > 🟡 黄灯关注 > 最近活跃` 展示 Top 5；原地点击 `★` 直接调用现网 `projects` 星标切换接口（与 `/management/projects` 列表星标 100% 实时互通），点击行直达 `/management/projects/:id`；
- **右下卡 `⏱️ 进行中 & 最近接续`**：
  - **上半部（实时进行中，后端下发）**：置顶展示本人 **`🟢 运行中 / 🟠 待确认命令 Claude 会话`**（`AIClaudeSession.status in ('running', 'waiting_approval')`，1 键带 `sessionId` 切回现场）+ 本人负责的 **活跃测试轮次执行进度** + **3 天内临期里程碑提醒**；
  - **下半部（最近接续，前端 ~25 行 `router.afterEach` 轻量采集 `novadev_recent_visits:${userId}` Top 5）**：自动记录最近打开过的项目工作台、需求/任务/缺陷详情、测试计划/轮次，开会或午休回来 1 秒接续刚才看的单子；
  - **卡片底栏（自动化微胶囊）**：当 `api_testing` 或 `ui_testing` 启用时，展示 1 行 `32px` 极简胶囊 `🔌 今日接口 18 次(异常1) · UI 4 次 ↗`（零失败呈温和灰绿，有异常呈醒目橙红，点击跳 `/api-test/executions?status=failed`）；
- **新员工空账号冷启动引导**：
  - 若新员工既无参与项目（上述 3 个相关性条件均为 0）也无最近访问记录，右栏两卡自动合并为一张清爽的 **「🧭 30 秒快速上手引导卡」**（快捷直达：浏览公开活跃项目 / 查看测试用例库 / 唤起 AI 助手提问 / 个人中心绑定飞书通知），一旦加入或星标项目即自动退隐。

#### 5. 右上角一键切换「🏢 团队全局态势」（管理者异常控盘 + 无损承接现网脉冲）
项目经理、测试主管或团队负责人点击右上角分段器切至 **`🏢 团队全局态势`**（按需懒加载 `TeamOverviewPanel.vue`，记住偏好，首屏同样不引重型 ECharts，聚焦可点击行动的异常与风险）：
- **顶部 4 张全局健康态势卡**（严格受 `ProjectScopeResolver` 可见项目范围约束）：
  1. **活跃项目态势**：活跃项目总数 + `🔴 风险 N / 🟡 关注 M`
  2. **高危缺陷敞口**：可见项目未关闭 `P0/P1` 缺陷总数 + `超 3 天未闭环数`
  3. **节点与阻塞预警**：7 天内临期/已逾期里程碑数 + **`🚧 阻塞中任务总数（联动 v92）`**
  4. **今日自动化健康度**：今日接口 + UI 自动化总执行数、真实通过率、**异常失败数（`FAILED+ERROR+TIMEOUT`）**
- **下方双栏管理行动面板**：
  - **左栏（项目风险、里程碑与健康脉冲）**：
    - 红黄灯风险项目与逾期/7 天内临期里程碑清单 + 高优未闭环 RAID 风险榜（点击直达对应项目甘特图/风险页）；
    - **无损保留现网「🔥 最新项目健康脉冲 (`recent_pulses`)」动态流**（平滑承接旧首页已有能力，零功能倒退！）。
  - **右栏（今日接口 & UI 自动化异常失败快报）**：
    - 展示最近执行及今日失败/报错快报（**包含全部 `project_id IS NULL` 公共自动化计划与场景**，显示**真实中文计划/场景名称**、耗时、状态色标，点击一键跳转执行详情报告排查原因）。

---

## 五、后端插件化架构与严谨实现规范（零越权 · 零并发冲突 · 零改表）

### 5.1 升级 `infra/dashboard_registry.py`：权限透传 + 独立短会话真并行 + 1.5s 熔断
1. **彻底堵死 `AsyncSession` 并发冲突与私密项目越权**：
   - SQLAlchemy 同一个 `AsyncSession` 实例**严禁**传入 `asyncio.gather` 并发查询；
   - 升级 `DashboardWidgetRegistry`（新增个人工作台聚合入口 `collect_workspace_sections(user)` 与团队态势入口 `collect_team_sections(user)`）：对每个已启用模块（`module_registry.is_enabled(module_code)`），在独立协程内开启只读短会话 `async with async_session_factory() as sub_db:`，并统一传入 `current_user: User`（通过 `inspect.signature` 向下兼容旧版只收 `tenant_id` 的 Provider）；
   - 每个模块协程外层包裹 `asyncio.wait_for(..., timeout=1.5)` 与异常捕获：单个模块慢查询或报错仅记录 `logger.warning` 并返回该模块空降级结构 + `"partial_warnings": [module_code]`，**确保首页总响应稳定控制在 P95 `< 120ms` 且永不因单模块故障整页 500**。

### 5.2 四大核心业务口径硬约束（写进代码与单测守卫）

1. **`ProjectScopeResolver` + `v91` 无项目单据 + 冻结项目三重过滤公式**：
   - 调用 `projects.facade` 获取当前用户可见项目集 `visible_project_ids` 及其中未归档/未终止的活跃项目集 `active_visible_project_ids`；
   - **个人工作台查 `WITask` / `WIRequirement`**：
     ```python
     # 既严防私密项目越权、剔除归档死单，又绝不吞掉 v91 project_id IS NULL 的无项目公共需求/任务！
     or_(
         Model.project_id.in_(active_visible_project_ids),
         Model.project_id.is_(None),
     )
     ```
   - **批量计算任务行内可编辑态**：调用现网 `projects.facade.get_collaborate_project_ids(sub_db, user, task_project_ids)`，对 `project_id is None`（本人拥有任务写权限）或 `project_id in collaborate_ids` 的任务标记 `can_edit = True`，否则 `can_edit = False`。
2. **`api_testing` 与 `ui_testing` 无 `project_id` 强关联 + 真实字段对齐 + 东八区自然日 + 异常全计入 + 中文名回填**：
   - **时间基准**：统一调用东八区当日零点 `today_start_east8()`（`UTC+8 00:00:00`），彻底修复现网 `UTC 00:00` 早八点前执行漏计问题；
   - **两域清晰分界（防止 `test_executions` 共用表重复计数）**：
     - **`api_testing` 口径**：统计 `TestExecution` 中 `TestExecution.platform.is_(None)`（纯接口自动化执行），触发人过滤严格使用真实列名 **`TestExecution.trigger_by == str(user.id)`**；
     - **`ui_testing` 口径**：在 `ui_testing/facade.py` 聚合 ① 传统多端 UI 场景执行（`TestExecution.platform.is_not(None)`）、② AI-UI 自然语言任务（`UITestTask`）、③ Figma UI 视觉比对执行（`UIComparisonExecution`），将 `failed / error / timeout` 统一计入 UI 异常数；
   - **空间基准（绝不按 `project_id IN (...)` 误杀公共资产）**：
     - 接口测试计划（`TestPlan`）、场景（`TestScenario`）与 UI 比对默认多为 `project_id IS NULL` 的公共资产；
     - 过滤规则：`or_(asset.project_id.is_(None), asset.project_id.in_(visible_project_ids))` —— **100% 保留全部无项目绑定的公共计划与场景，同时隔离他人私密项目下的专属记录**；
     - 个人工作台底部微胶囊：优先展示本人今日触发（`TestExecution.trigger_by == str(user.id)`）统计，若本人今日未手动触发则回落展示公共+可见空间今日回归健康摘要（附 `scope_label: "我今日触发" | "今日公共回归"` 诚实标注）；
   - **通过率与异常数公式**：
     - 终态集合：`FINISHED = (PASSED, FAILED, ERROR, TIMEOUT)`；
     - 异常失败数：`failed_count = count(status in (FAILED, ERROR, TIMEOUT))`；
     - 真实通过率：`round(passed_count / len(FINISHED) * 100, 1)`；
   - **真实名称三级回填（终结 `场景 ID: None` 与裸 UUID）**：`get_recent_executions` 通过 `outerjoin(TestPlan, TestExecution.plan_id == TestPlan.id)` 与 `outerjoin(TestScenario, TestExecution.scenario_id == TestScenario.id)`，按 **`TestPlan.name`（计划执行） → `TestScenario.name`（单场景执行） → `report_data.scenarios[0].name`（已删资产历史快照）** 三级优先级回填真实中文名称，同步修复旧接口 `/api/v1/dashboard/recent-executions`；同时在前端 `ApiExecutions.vue` 补齐 `route.query.executionId`（自动滑出 `drillExecution` 报告抽屉）与 `route.query.status` 承接。
3. **`test_management` 单一计算内核双模式复用 + `ai_platform` 工作台门面补齐**：
   - 在 `app/modules/test_management/facade.py` 统一收口 `get_testing_action_summary(db, user, *, mode: Literal["mine", "visible_pool"], project_id=None)`：
     - 内部强制接入 `resolve_user_visible_projects`（同步修补现网 `/tm/overview/action-queue` 未过滤私密项目的安全隐患！）；
     - 完整覆盖 `needs_retest == True`（缺陷已修待复测）与 `ai_exec_status == 'unrunnable' and execution_status == 'not_executed'`（AI 不可跑强制转人工接管，严格遵循测试管理 v2.6 规范）；
     - 首页传 `mode="mine"`（精确个人责任归属），测试概览页传 `mode="visible_pool"`（项目全池视角），底层状态归一化与去重逻辑 **100% 同源**；
   - 在 `app/modules/ai_platform/facade.py` 新增 `get_user_ai_workspace_summary(db, user)` 并注册 `DashboardWidgetProvider`：安全导出本人 `AIClaudeSession`（`running / waiting_approval`）与待处理未过期的 `AIApprovalRecord`（`status='pending'`），确保 `infra` 零越界 import `ai_platform` 私有模型。
4. **`config_center/kv_service.py` 安全扩展 `"user"` 作用域 + 全局速搜 `ILIKE` 安全转义**：
   - `ConfigKVSetting.scope_type` 现网列类型为 `String(20)`，无需 Alembic 迁移；`VALID_SCOPES` 扩充为 `("platform", "tenant", "project", "user")`：当 `scope_type == "user"` 时，强制锁定 `scope_id = str(current_user.id)`；
   - **关键防污染守卫**：在 `kv_service.list_kvs()` 中，当调用方未显式指定 `scope_type="user"` 时，默认追加 `ConfigKVSetting.scope_type != "user"`，确保「统一配置中心 -> 系统参数与字典」管理界面 **0 个人偏好脏数据混入**；
   - **速搜参数防注入与长度保护**：`/api/v1/dashboard/quick-search` 强制限制 `1 <= len(q.strip()) <= 64`，并在各域 `facade` 模糊查询前统一转义 `\`、`%`、`_` 通配符（`escape="\\"`），防止 `%_%` 慢扫描。

### 5.3 后端 API 契约清单（挂载于 `/api/v1/dashboard/*`）

| 接口路径 | 方法 | 用途与返回核心结构 | 缓存与性能约束 |
|---|---|---|---|
| `/api/v1/dashboard/my-workspace` | `GET` | **个人工作台主聚合接口**：返回 `categories`（`tasks / defects / testing / requirements / followed / ai_approvals`，每项含精确 `total`、`urgent_count`、前 20 条高优 `items`）、`urgent_today`（跨类紧急聚合列表）、`my_projects`（星标/风险置顶活跃项目 Top 5）、`ongoing`（运行中本人 Claude 会话 + 负责活跃轮次 + 3 天内临期里程碑）、`automation_pulse`（无 `project_id` 强绑的今日接口/UI 摘要）、`preferences` | **严禁加服务端 Redis 延迟缓存**（配合前端 SWR + 乐观更新，改状态 0 延迟生效）；SQL 层 `COUNT` + `LIMIT 20`；P95 `< 120ms` |
| `/api/v1/dashboard/team-overview` | `GET` | **团队全局态势懒加载接口**：返回 `summary_cards`（活跃项目红黄绿、未关 P0/P1、临期里程碑+阻塞任务、今日自动化通过率与异常数）、`risk_projects`、`upcoming_milestones`、`high_risks`、`recent_pulses`（承接现网项目脉冲）、`failed_automations`（含真实中文计划/场景名） | 支持按 `(tenant_id, user_id)` 内存/Redis `10s` 短缓存，传 `?refresh=1` 强制穿透 |
| `/api/v1/dashboard/quick-search` | `GET` | **顶栏全局速搜接口**（`?q=...&limit=5`）：优先按单号正则精准命中 `exact_matches`，同时并行调用各启用模块 `facade` 模糊匹配可见项目、需求/任务/缺陷、用例、测试计划/自测单 | 防抖调用，单模块超时 `1.0s`，严格过 `ProjectScopeResolver` |
| `/api/v1/dashboard/preferences` | `PUT` | **保存个人首页偏好**：持久化 `pinned_shortcuts`（功能入口与项目钉选，<=8 个）、`hidden_categories`（`⚙ 关注项` 屏蔽列表）、`default_view`（`personal` / `team`） | 底层写 `kv_service` `scope_type="user"`，锁定 `current_user.id` |
| `/api/v1/dashboard/stats` & `/recent-executions` & `/widgets` | `GET` | **存量向后兼容接口** | 100% 保留原返回 Schema，同步补齐可见项目过滤、东八区 0 点与场景中文名回填 |

---

## 六、前端组件结构、性能优化与双主题响应式规范

### 6.1 高内聚组件拆分（职责清晰、零冗余维护）

```text
frontend/src/
├── utils/
│   ├── quickMenuCatalog.ts               # 轻量只读全站菜单速查索引（含路径、中英简拼、moduleCode、perm 守卫）
│   └── recentVisitsTracker.ts            # ~25 行 router.afterEach 轨迹记录器（按 userId 存最近 5 条真实实体访问）
├── components/common/
│   └── HeaderQuickSearch.vue             # MainLayout 顶栏飞书式全局搜索框（菜单0ms跳 + 单号直达 + 搜单 + 转问AI + 终端防抢键）
└── views/
    ├── Dashboard.vue                     # 一屏弹性主容器（双视角切换 + SWR 内存快照 0ms 切回 + 深浅主题语义变量）
    └── dashboard/
        ├── WorkspaceTopBar.vue           # 紧凑头：问候语、+提缺陷/+建任务/Claude、视角切换、⚡常用直达与 Popover 钉选
        ├── MyActionCenterPanel.vue       # 顶部 4 张动态联动数字卡 + 分 Tab 清单（含🔥紧急/今日、任务行内秒改+撤销、⚙关注项）
        ├── WorkItemQuickDrawer.vue       # ~70 行 defineAsyncComponent 异步薄壳：懒加载复用现网 Defect/Task/RequirementDetailContent 并维护抽屉串跳栈
        ├── MyProjectsAndOngoingCol.vue   # 右副栏：参与/星标项目卡 + 进行中(Claude呼吸灯/活跃轮次/最近接续) + 今日自动化微胶囊 + 空账号新手引导卡
        └── TeamOverviewPanel.vue         # defineAsyncComponent 按需懒加载「🏢 团队全局态势」（4健康卡 + 风险/脉冲 + 自动化异常快报）
```

### 6.2 流畅度、深浅主题与分屏响应式硬约束
1. **首屏零重包阻塞**：首页首屏 **不引入 `echarts`**，三个工作项详情组件与 `TeamOverviewPanel.vue` 全部采用 `defineAsyncComponent` 按需懒加载，确保首屏 JS 轻量瞬开；
2. **SWR 内存快照秒回体验**：前端模块级内存缓存最近一次 `my-workspace` 响应；用户从项目管理或测试计划切回首页时 **0ms 立即渲染内存数据（无白屏 Skeleton 闪烁）**，同时后台静默重拉最新数据平滑刷入；
3. **深浅双主题 100% 适配**：彻底移除旧 `Dashboard.vue` 中写死的 `rgba(255, 255, 255, 0.9)` 与 `#303030`，全面采用 Ant Design Vue `theme.useToken()` 动态语义色（`token.colorBgContainer`、`token.colorText`、`token.colorTextSecondary`、`token.colorBorderSecondary`），亮色与暗色模式下对比度均清晰舒适；
4. **`< 1200px` 分屏响应式优雅降级**：宽屏（`>= 1200px`）保持一屏双栏内部独立滚动；当浏览器窗口窄于 `1200px`（如研发一边开 IDE 一边半屏看浏览器）时，4 张数字卡自动折为 `2×2`，左右双栏自动降级为单列自然纵向滚动，文字零挤压截断。

---

## 七、分阶段实施路线与上线验收标准（DoD）

### 7.1 实施步骤与工期预估（2 天稳健高质量交付）

| 阶段 | 核心交付内容 | 预估耗时 | 风险控制 |
|---|---|---|---|
| **Step 1：后端安全堵漏、并行聚合底座与多模块 Facade 对齐** | ① `kv_service.py` 扩展 `"user"` 作用域并在 `list_kvs` 默认隔离防污染；<br>② 升级 `infra/dashboard_registry.py`（透传 `user` + 独立只读 Session `asyncio.gather` + `1.5s` 超时隔离）；<br>③ 补齐 6 大模块 Facade 工作台聚合：`projects`（相关性项目筛选、`ProjectFavorite` 星标、负责里程碑/高优风险）、`work_items`（`project_id IS NULL` 保留、归档剔除、`v92` 阻塞任务与待审需求/待确认 CR）、`test_management`（`mine/visible_pool` 同源内核）、`api_testing` & `ui_testing`（按 `platform` 分界、`trigger_by` 真实列、东八区 0 点、`ERROR/TIMEOUT`、计划/场景三级中文名回填）、`ai_platform`（`AIClaudeSession` + `AIApprovalRecord` 门面）；<br>④ 交付 `/my-workspace`、`/team-overview`、`/quick-search`（含 `ILIKE` 转义）、`/preferences` 并补齐 AST 边界与权限隔离单测 | **1.0 天** | 零数据库表迁移，存量接口 100% 兼容 |
| **Step 2：顶栏四合一搜索框、目标页深度锚点与轨迹** | ① 编写 `quickMenuCatalog.ts`（含 `knowledge`/`specialized_testing` 插槽）与 `recentVisitsTracker.ts`；<br>② 在 `aiUiState.ts` 扩展类型安全的 `openGlobalAiDrawer(promptOrEvent)` 并在 `AiChatDrawer.vue` 对接非中断式消费；<br>③ 在 `MainLayout.vue` 顶栏挂载 `HeaderQuickSearch.vue`（含 `.xterm`/编辑器放行、中文输入法 `isComposing` 防误跳、`AbortController` 防乱序）；<br>④ 在 `ApiExecutions.vue` 补齐 ~10 行 `route.query.executionId / status` 自动开报告抽屉逻辑 | **0.4 天** | 不改动 `MainLayout` 原有菜单结构，跳转 100% 闭环 |
| **Step 3：新版一屏工作台、行内快改与异步抽屉闭环** | ① 落地重构版 `Dashboard.vue` 及 5 个子组件（`WorkspaceTopBar`[原地懒加载 `DefectQuickCreateModal` + 任务快建 + `visibilitychange` 60s 静默保鲜]、`MyActionCenterPanel`[4 卡槽位防抖锁定 + 行内立即落库改状态 + 3 秒快照回滚撤销 + `LIMIT 20` 查全入口]、`WorkItemQuickDrawer`[`J/K` 连续批处理 + 关单不强关抽屉 + 父子串跳栈]、`MyProjectsAndOngoingCol`、`TeamOverviewPanel`）；<br>② 适配深浅双主题语义 Token 与 `<1200px` 响应式，执行 `vue-tsc --noEmit && vite build` 与全栈接口验证 | **0.6 天** | 100% 复用现网成熟详情与提单组件，零重复造轮子 |

### 7.2 上线硬性验收清单（14 项逐条必过）

1. **[零角色硬编码 & 零跨角色噪音]** 代码中无 `if role == 'DEV'` 页面硬分支；开发账号登录首页不会出现未指派给自己的项目公共 QA 用例池，QA 账号精准看到本人待复测/`unrunnable` 转人工/负责轮次/待验收自测单，PM/负责人精准看到待审需求、待确认 CR 变更单及本人负责的逾期/临期里程碑与高优风险。
2. **[跨分类火情不漏 & 卡片零跳变]** 当名下存在紧急事项时 `🔥 紧急/今日` Tab 自动置顶聚焦，否则落焦首个有数常规 Tab；单次会话内将某张数字卡清零为 `0` 时，**顶部 4 卡槽位顺序保持稳定不乱跳**（原位变绿 `0 ✓`）。
3. **[三级交互闭环、无竞态撤销 & 抽屉防闪退]** 任务行内改状态立即落库、只读/冻结项目自动禁用防 `403`，标为已完成支持 3 秒一键回滚撤销；点击缺陷/任务/需求原地滑出异步抽屉，支持抽屉内 **`J/K` 连续切换下一条待办** 与父子单串跳，抽屉内改完状态**不强行闪退关闭抽屉**（不打断继续填工时/写评论），关闭后首页计数 0 延迟更新；超过 20 条的分类底部具备「查看全部 N 项 →」直达出口。
4. **[极速新建与深链跳转 100% 落地]** `+ 提缺陷` 原地唤起 `DefectQuickCreateModal`，`+ 建任务` 原地唤起快建弹窗；待复测/`unrunnable` 直达 `SuiteExecution` 对应单条用例，Claude 待确认直达对应 `sessionId`，接口自动化失败记录点击直达 `ApiExecutions` 并自动展开对应执行报告抽屉。
5. **[我提报/跟进 & 空状态平衡]** 测试提报给开发的未关缺陷可在 `[我提报/跟进]` Tab 实时看到最新流转状态；个人待办清零时自动展示达成提示 + 最近跟进动态；全新空账号右栏展示 30 秒快速上手引导卡。
6. **[顶栏搜索四合一、IME 与终端零冲突]** 顶栏搜索框支持菜单简拼 0ms 跳（严格 RBAC 过滤无 403）、`DTS2026...`/`TC-_...`/`REQ|TASK|TP|ST|TR-...` 精准直达、防抖跨模块搜单（`AbortController` 防乱序 + 后端 `ILIKE` 通配符转义）、一键带词唤起 AI 助手（且顶栏原 `AI 助手` 按钮点击绝不产生 `[object MouseEvent]` 脏文本）；**中文输入法回车选词不误跳，`/ai/terminal` Web 终端内按 `Ctrl+K` 100% 保持原生剪切行尾不误弹**。
7. **[参与项目真相关 & 星标全站互通]** 右栏「我参与的项目」严格按星标/显式成员与负责人/名下有待办筛选（不把无关公开项目塞入），原地点击 `★` 与项目管理列表 `ProjectFavorite` 实时双向同步。
8. **[常用直达与钉选无污染漫游]** `⚡ 常用直达` 支持 `[+ 钉选]` Popover 勾选功能页与参与项目（<=8 个），`localStorage` 按 `userId` 隔离 0ms 秒出，同步用户级 KV 跨设备恢复，且「统一配置中心 -> 系统参数列表」**零个人偏好脏数据混入**。
9. **[常驻标签页自动保鲜]** 首页具备手动 `[🔄]` 刷新与同步时间提示，且后台标签页静默停留 `>60s` 切回前台时（无编辑弹窗打开态）自动静默刷入最新待办。
10. **[`v91/v92` 特性完整衔接]** `project_id IS NULL` 的无项目公共需求/任务在个人工作台中正常统计不丢失；已归档/终止项目死单不混入个人活跃待办；`is_blocked` 阻塞任务与 `WIRequirementChange` 待确认变更单显著标识。
11. **[无 `project_id` 强绑自动化口径与三级中文名准确]** `api_testing`（`platform IS NULL`）与 `ui_testing` 分界清晰不重计，完整保留全部 `project_id IS NULL` 公共计划与场景，对齐东八区 `UTC+8` 00:00 自然日，合并 `FAILED / ERROR / TIMEOUT` 为异常，按 `TestPlan.name → TestScenario.name → report_data 快照` 三级回填真实中文名（彻底消灭 `场景 ID: None` 与裸 UUID）。
12. **[团队态势无损承接]** 切至 `🏢 团队全局态势` 可查看可见项目红黄绿风险、高危缺陷、临期里程碑与阻塞项、今日自动化失败快报，并完整保留现网「最新项目健康脉冲」动态。
13. **[严防私密项目越权 & 模块解耦并发安全]** 非 `members_only` 私密项目成员在首页所有接口与速搜中 **100% 零泄露私密项目信息**；AST 单测确认 `app/modules/infra/dashboard_*` 零直接 import 业务私有 ORM（含 `ai_platform` 经 `facade` 访问）；并行聚合使用独立只读 `AsyncSession` + `1.5s` 超时熔断，关闭任意业务模块首页零报错自适应隐藏。
14. **[一屏体验、响应式与双主题]** 14 寸宽屏一屏清爽无冗余双搜索框、首屏零 `echarts` 加载；`<1200px` 窄窗平滑降级单列滚动无文字截断；亮色/暗色主题切换对比度清晰无白底白字。
