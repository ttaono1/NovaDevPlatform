# NovaDev 系统首页（个人研发工作台）优化整改方案（v1.2 终审定稿版）

> **文档状态**：终审定稿版 v1.2（完成两轮源码对齐深审，重点钉死：**`api_testing` 计划与场景无 `project_id` 强关联原则（个人视角按本人触发/创建聚合、全局保留全部 `project_id IS NULL` 公共资产）、东八区 `UTC+8` 自然日界线、`ERROR/TIMEOUT` 异常计入与场景名回填、`navCatalog.ts` 动态 RBAC 二次裁剪防 403、`aiUiState` 带词直问 AI、工作项抽屉内无缝串跳，以及 `<1200px` 响应式与单源 `LIMIT 20` 性能保护**）  
> **架构基线**：严格遵循全平台模块化架构规范（归属 `infra` 平台聚合壳，零直接 import 业务域私有 ORM，100% 通过 `DashboardWidgetRegistry` + `ENABLED_MODULES` 插件化驱动，并强制接入 `ProjectScopeResolver` 项目数据权限隔离）。  
> **核心目标**：聚焦 **「简单 · 快速触达 · 易用」** —— 砍掉无人阅读的静态大屏与冗长图表墙，升级为 **“3 秒看清今日要事、1 键接续刚才工作、1 框直达全站菜单单据与 AI”** 的现代化个人研发工作台。

---

## 一、现网首页源码诊断（为什么要彻底整改？）

经实查现网 [Dashboard.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/views/Dashboard.vue)、[dashboard_api.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/infra/dashboard_api.py) 与 [dashboard_registry.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/infra/dashboard_registry.py)，当前首页存在 **6 项明显短板与硬隐患**：

1. **缺乏“以我为中心”的行动指引（不好用）**：
   - 顶栏 4 个大卡片仍是静态全租户总计数（`项目数 / 测试用例 / 今日接口执行 / 接口通过率`），员工每天早上打开首页，看不到 **“今天有哪些缺陷、任务、复测用例、自测验收或 AI 审批在等我处理”**，测试提报缺陷指派给开发后也看不到后续修复进展。
2. **触达链路深、缺少快速入口与全局速搜（触达慢）**：
   - [MainLayout.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/layouts/MainLayout.vue) 目前已有 8 大分组、40+ 个二级菜单页面；全站既没有 `Cmd/Ctrl + K` 快速跳转/搜单框，首页也没有「最近访问接续」与「常用功能钉选」；底部的「最近执行」列表甚至没有点击跳转链接。
3. **与平台最新核心能力脱节（覆盖不全）**：
   - 平台已上线现代项目管理工作台、需求/研发任务/缺陷（`work_items`）、测试计划与多端轮次/开发自测/质量报告（`test_management`）、Claude 执行台与远程终端（`ai_platform`），但首页仍停留在早期“纯接口自动化”展示视角。
4. **私密项目数据越权隐患（安全漏口）**：
   - `dashboard_registry.collect_widgets(db, tenant_id=...)` 未向各模块 Provider 透传 `current_user`，导致 `get_project_dashboard_stats` 与 `get_defect_dashboard_stats` 直接统计并返回了全租户所有项目数据（含 `visibility='members_only'` 私密项目的里程碑与脉冲标题），绕过了 `ProjectScopeResolver`。
5. **后端串行查库与无效查询浪费（性能隐患）**：
   - `work_items`、`test_management`、`api_testing`、`projects` 四个模块已在后端注册了 Widget，但 `collect_widgets` 采用 `for` 循环**串行 `await`** 查询，且前端 `Dashboard.vue` 拿回数据后只渲染了 `projects.overview`，白白丢弃了其余 3 个模块的查询结果。
6. **硬编码暗色 CSS 隐患**：
   - `Dashboard.vue` 多处写死 `color: rgba(255, 255, 255, 0.9)` 与 `#303030` 边框，未走语义主题变量，在浅色主题下会出现白底白字不可读。

---

## 二、主流平台首页对标与页面定位分工

### 2.1 主流研发协作平台首页取舍

横向对标 **Linear、GitHub Dashboard、飞书工作台、Notion Home、PingCode 工作台、Cursor/Claude Workbench**，确立「克制、高频、直达」原则：

| 对标维度 | 主流标杆精华（✅ 吸收落地） | 反面臃肿设计（❌ 坚决摒弃） |
|---|---|---|
| **首屏视觉重心** | **Linear / GitHub**：极简清爽、高密度 `44px` 单行条目，首屏直给「待我处理的紧急事项 + 我参与的活跃项目」，**零无效大饼图** | 塞满十几个花哨 ECharts 折线图/环形图（一线每天根本不看，还拖慢首屏 2~3 秒） |
| **全站快速触达** | **Linear / GitHub**：全局顶栏唯一 **`Cmd/Ctrl + K` 命令与速搜胶囊**（不与正文重复摆两个搜索框！）+ 首页单行 **自定义常用快捷胶囊** | 顶栏一个搜索框、下面正文又摆一个大搜索框，或把 40 个菜单铺成九宫格大杂院 |
| **上下文快速接续** | **Notion / 飞书**：「**最近接续（Continue Working）**」自动记录刚看过的项目、测试轮次、缺陷、Claude 会话与文档，1 秒接续工作 | 每次回首页都要重新进列表筛选翻页找刚才的单子 |
| **待办操作闭环** | **飞书 / PingCode**：首页点击待办缺陷/任务**按需懒加载滑出详情抽屉**直接流转，关抽屉立即乐观移除，**零跳页折返、零缓存延迟** | 点一条待办强行整页跳转，或因后端缓存导致关抽屉后已办事项还挂在列表里 |
| **一线 vs 管理双视角** | 右上角一键轻切 **`👤 我的工作台（默认）` ↔ `🏢 团队全局态势`**（记住个人偏好），一线专注干活、主管一眼控盘 | 把个人待办和全公司管理报表强行混排在一张超长页面里 |

### 2.2 与现网 `/testing/overview`（测试概览）的清晰边界与数据同源铁律

- **定位差异化分工**：
  - **系统首页 `/dashboard`**：面向全角色的 **「跨模块全平台总入口与快速跳转中枢」**（横跨项目管理 + 需求/任务/缺陷 + 测试执行 + AI 会话审批 + 知识库，聚焦 Top 紧急行动与 1 秒触达）；
  - **测试概览 `/testing/overview`**（[TestingOverview.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/test-management/views/TestingOverview.vue)）：面向质量域的 **「测试专项深度分析台」**（承载多版本质量交付雷达、裸奔需求覆盖缺口与用例库资产健康体检）。
- **底层计算 100% 同源**：`test_management` 注入首页的个人待办 Provider **严禁另写一套近似 SQL**，必须直接调用与 `/tm/overview/action-queue` 同源的业务计算函数（完整包含 `defect_fixed` 缺陷已修待复测 + **`ai_unrunnable` AI 不可执行待人工复测** + 待执行轮次 + 开发自测单），确保两边待办数字分毫不差！

---

## 三、全新首页信息架构与交互设计（14 寸笔记本真一屏装下 · 零滚屏焦虑）

### 3.0 真实视口像素预算与布局精修
针对 13/14 寸笔记本常见可视净高（约 `680px`）：**将全局搜索触发器统一上收至 `MainLayout.vue` 顶栏右侧**（省去首页正文重复大搜索框的 `70px` 占用），首页采用 **固定视口高度弹性双栏布局（`height: 100%; min-height: 0; display: flex; flex-direction: column`）**：
- 顶部紧凑工具头（问候 + ⚡常用钉选胶囊 + `+ 极速新建` + 视角切换）：`~84px`
- 中部等高双栏主战区（左 64% 我的行动与跟进箱 `44px` 高密度行 / 右 36% 我的项目 + 最近接续，超出局部平滑滚动）：`flex: 1`（约 `530px`，稳稳展示 8~9 条核心待办）
- 底部紧凑单行「我参与项目的今日工程脉搏条」：`~44px`

```text
[MainLayout 全局顶栏]  ☰  首页                  [🔍 搜索菜单、单号、项目或问 AI... ⌘K]  [🤖 AI助手] 🔔 👤
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│ 👋 下午好，童涛 · 4 项高优待办   [+ 提缺陷] [+ 建任务] [🤖 Claude]   [👤 我的工作台 | 🏢 团队态势] │
│ ⚡ 常用直达：[🎯 测试概览] [📋 测试计划] [💻 远程终端] [📖 知识库] [📌 NovaDev 2.5] [+ 钉选]     │
├────────────────────────────────────────────────────┬────────────────────────────────────┤
│ 🎯 我的行动箱   (● 待我处理 7  │ 👁️ 我创建/跟进 4)  │ 🚀 我参与的项目（星标与风险红黄灯置顶）   │
│ 筛选: [全部 7] [🔥 高优/逾期 2] [工作项 3] [测试 3] [AI 1] │ ────────────────────────────────── │
│ ────────────────────────────────────────────────── │ 🔴 NovaDev 2.5    里程碑逾期1天 · 78% │
│ 🔴 [P0缺陷] DTS202612290001 Token刷新401 · 今日 · [抽屉]│    距「封板验收」剩 2 天   [进工作台 →]│
│ 🟠 [待复测] TC-00108 支付回调校验(缺陷已修) · R2 · [复测]│ 🟢 AI-Agent中台   迭代S4正常    · 92% │
│ 🟠 [转人工] TC-00215 蓝牙配对压测(AI不可跑) · R2 · [接管]│    P0/P1 已清零           [进工作台 →]│
│ 🟣 [AI待批] Claude 请求执行迁移脚本 · #a8f2   · [审批]│                                    │
│ 🔵 [自测单] ST-019 订单模块提测(张三已提)    · [验收]│ ⏱️ 最近接续（1 秒回到刚才的工作）       │
│ ⚪ [研发项] TASK-089 补齐权限缓存单测 · 明天  · [抽屉]│ ────────────────────────────────── │
│                                                    │ · 🤖 Claude: 排查飞书回写异常 (🟢运行中)│
│                                                    │ · 📋 测试轮次: v2.5 Android R2 回归    │
│                                                    │ · 🐛 缺陷单: DTS202612280009 导出修复  │
├────────────────────────────────────────────────────┴────────────────────────────────────┤
│ 📊 今日工程脉搏：[🧪 活跃测试轮次 2 · 通过率 94% ↗] [🔌 接口自动化 12 次 · 0 失败 ↗] [🤖 AI 额度 12% ↗]     │
└─────────────────────────────────────────────────────────────────────────────────────────┘
```

### 3.1 全局顶栏 `Cmd/Ctrl + K` 命令面板与首页快捷操作头

1. **全局顶栏唯一搜索胶囊 + `GlobalCommandPalette.vue`（全站 40+ 页面一键秒跳）**：
   - 在 `MainLayout.vue` 顶栏（`AI 助手` 按钮左侧）常驻紧凑搜索胶囊 `🔍 搜索菜单、单号、项目或问 AI... ⌘K`；
   - **快捷键防冲突硬守卫（保护终端与编辑器老用户）**：全局监听 `Cmd/Ctrl + K` 时，**若当前焦点位于 `.xterm` 远程 Linux 终端（保留原生 `Ctrl+K` 剪切行尾命令）、`.monaco-editor` 代码编辑器或富文本正选中文本（保留插入超链接快捷键）内，一律放行原生快捷键不拦截**；
   - **三合一秒级直达能力**：
     - **① 40+ 菜单秒跳（共享单一 `navCatalog.ts` + 动态 RBAC 裁剪防 403）**：抽离全站统一菜单目录 `navCatalog.ts`（由 `MainLayout.vue`、`GlobalCommandPalette.vue` 与钉选弹窗三处共用，消除 `MainLayout` 内 65 行硬编码路由表），支持中文 + 拼音首字母 0ms 过滤，且**实时过 `isModuleEnabled(module) && hasAnyPermission(perms)` 二次裁剪**（后端返回钉选项目时同步剔除已删/无权项目），彻底杜绝点快捷入口跳进 `403` 死胡同；
     - **② 现网真实单号精准直达（严格对齐现网编号格式）**：
       - 缺陷单号（无横杠）：`^DTS\d{8,16}$`（如 `DTS202612290001`）→ 原地开抽屉或直达 `/defects?defectId=...`
       - 测试用例号：`^TC[-_][A-Za-z0-9_-]+$`（同时兼容 `TC-00001` 与绑定文档型 `TC_DOC_001`）→ 直达 `/cases/list?caseCode=...`
       - 需求 / 任务 / 测试计划 / 自测单 / 质量报告：`^(REQ|TASK|TP|ST|TR)-\d+$` → 直达对应详情/抽屉；
     - **③ 跨模块内容速搜 + 一键带词转 AI 问答**：防抖 `150ms` 检索可见项目、工作项、用例、知识库文档；底部常驻 `🤖 让 AI 智能助手回答 "<输入词>"`（在 `aiUiState.ts` 扩展 `openGlobalAiDrawer(initialPrompt?: string)` 状态槽，`AiChatDrawer` 打开时自动消费并发送提问）。
2. **高频「+ 一键极速发起」按钮组 + 「⚡ 常用直达胶囊条」**：
   - 原地发起按钮：`+ 提缺陷`（异步唤起 `WorkItemQuickDrawer` 内置的极速提单弹窗）、`+ 建任务/需求`、`+ 随手记`（`knowledge` 启用时）、`🤖 Claude`（`ai_platform` 启用时）；
   - **角色智能默认直达胶囊**（识别优先级对齐现网 `deps.py`：`sys_groups.group_code` `QA/DEV/PM` → 用户参与项目的最高 `ProjectMember.role` → 通用默认集）：
     - **QA**：`测试概览` · `测试计划与套件` · `开发自测验收` · `接口场景` · `测试设备`
     - **DEV**：`我的研发任务` · `指派给我的缺陷` · `发起开发自测` · `Claude 执行台` · `远程终端`
     - **PM**：`项目管理` · `组合路线图` · `全局需求池` · `发布质量报告` · `系统知识库`
   - 支持用户点击 `[+ 钉选]` 自定义增删排序（最多 8 个），通过扩展后的 `config_center` 用户级 KV（`scope_type="user"`）持久化。

### 3.2 左主栏（64%）：「🎯 我的行动箱（待我处理 + 我创建/跟进双页签）」

1. **双视角解决“测试提完单跟不到进展”与“待办清零左栏空洞”两大痛点**：
   - **主标签 `● 待我处理 (N)`**：所有当前球在我脚下、需要我立刻操作的事项，按紧急阻塞度智能置顶：
     1. **P0 紧急阻塞**：等待我审批命令的运行中 Claude 会话 / `AIIntent` 草稿；指派给我（`Defect.assignees.any(User.id == user.id)`）的未关闭 **P0/P1 缺陷** 或 **已逾期缺陷/任务**；
     2. **P1 研测接力**：🔥 **缺陷已修·待我复测**、**AI 不可执行·待人工复测（`unrunnable`）**、开发已提交**待我验收的自测单**（或被打回待开发整改的自测单）、我负责且 `<=3` 天到期/已逾期的项目里程碑与高优风险；
     3. **P2 日常推进**：指派给我的进行中研发/测试任务、待执行活跃测试轮次、待审需求、知识库权限审批与未读 `@批注`。
   - **副标签 `👁️ 我创建/跟进的未结项 (M)`**：
     - 聚合**由我提报/创建但当前责任人在他人名下且尚未关闭**的缺陷（`Defect.reporter_id == user.id`）、需求、自测单最新状态变化（如 `开发处理中` / `今日刚流转为待验证`）；
     - 当 `待我处理 == 0` 时，展示清爽达成提示 `🎉 当前名下待办已清零`，并在下方自动温和展开最近 5 条「我创建/跟进单据的最新进展」，彻底消除左空右满失衡！
2. **异步按需封装 `WorkItemQuickDrawer.vue`（首屏 0 字典请求、抽屉内关联单串跳、关单 0 延迟消失）**：
   - 统一封装 **`WorkItemQuickDrawer.vue`（`defineAsyncComponent` 按需懒加载）** 承接 `defect | task | requirement` 三类工作项：其中 `RequirementDetailContent` 与 `TaskDetailContent` 直接自加载复用，2,713 行的 `DefectDetailContent` 在点开瞬间按需拉取（带内存缓存）对应项目的 6 组状态机/严重度/模块配置字典；
   - **抽屉内无缝串跳**：接管子组件的 `@open-task` / `@open-requirement` / `@open-defect` 事件，在首页抽屉内点击父需求或子任务时**原地平滑切换目标单据**，无需跳离首页；
   - **清脆无延迟闭环 & SQL 截断保护**：各模块 `TodoProvider` 在 SQL 层按紧急度 `LIMIT 20` 截断（附精确 `total_count` 角标）防主管多待办撑爆传输；后端个人待办流**不设 Redis 15s 强缓存**，抽屉流转后前端立即乐观更新列表。

### 3.3 右副栏（36%）：「🚀 我参与的项目」+「⏱️ 最近接续」+ 新员工冷启动引导

1. **我参与的活跃项目**：按 `星标置顶 (is_favorite) > 红黄灯风险项目 > 最近活跃参与项目` 展示 Top 4（健康灯 + 项目名 + 进度微条 + 下一里程碑倒计时），支持原地切换 `★` 星标，点击直达 `/management/projects/:id`。
2. **最近接续（Continue Working）**：本地路由轨迹 `novadev_recent_visits:{user_id}`（最近 8 条真实实体：具体项目、测试轮次、缺陷/任务/需求、知识库文档）融合后端正在运行中的本人 Claude 会话（带 `🟢 运行中` 呼吸灯），1 键回到现场。
3. **新员工 / 空账号冷启动温暖兜底（拒绝满屏“暂无数据”）**：
   - 当新入职账号首次登录且 `my_projects` 与 `recent_visits` 均为空时，右栏自动合并展示一张清爽的 **「🧭 30 秒快速上手引导卡」**（快捷入口：① 浏览公开活跃项目 ② 查看团队知识库规范 ③ 前往个人中心绑定飞书接收提醒 ④ 唤起 AI 智能助手提问），一旦用户产生首条项目访问记录即自动退隐。

### 3.4 底部「📊 今日工程脉搏条」与右上角「🏢 团队全局态势」双视角

1. **严守各域关联本质的脉搏统计口径（`api_testing` / `ui_testing` 绝不强绑 `project_id`！+ 统一东八区自然日）**：
   - **东八区（`UTC+8`）自然日界线对齐**：修正现网 `api_testing/facade.py` 使用 `UTC 00:00`（北京时间早 8 点）导致凌晨执行漏计的问题，全首页“今日”统一复用东八区 `00:00` 日界线；
   - **尊重 `api_testing` 与 `ui_testing` 无 `project_id` 强关联架构（严禁按 `project_id IN (...)` 一刀切误杀公共场景与计划）**：
     - 接口自动化与 UI 自动化的场景（`TestScenario`）、计划（`TestPlan`）本身以三空间与微服务公共资产为主（`project_id` 默认可空且不应强绑项目）；
     - 因此在 **`👤 我的工作台`** 下：`test_management` 手工测试轮次按「我参与的项目/指派给我」统计；而 **`api_testing` / `ui_testing` 按「由我触发或我创建的计划/场景今日执行（若本人今日无手动触发，轻量展示租户定时/公共回归健康摘要）」** 呈现，绝不因 `project_id IS NULL` 漏统计公共自动化资产；
     - 在 **`🏢 团队全局态势`** 下：完整统计租户内所有公共（`project_id IS NULL`）及当前用户可见项目的自动化执行，将 **`FAILED` / `ERROR` / `TIMEOUT`** 统一计入异常失败数，并批量回填 `TestPlan.name` / `TestScenario.name` 真实中文名（彻底修复现网首页显示 `场景 ID: <UUID>` 乱象）。
2. **切换「🏢 团队全局态势」视角（按需懒加载）**：
   - 切换后展示团队全局驾驶舱：4 张全局指标卡 + 跨项目逾期/临期里程碑与高优 RAID 风险榜 + 各活跃项目质量进度排行 + 最近失败自动化执行快报（带直达详情跳转）；
   - **小窗口响应式保护**：视口宽度 `< 1200px`（如分屏浏览）时，首页双栏自动平滑降级为单列纵向流式滚动，确保文字不挤压截断、滚动条不被外层容器吞没。

---

## 四、后端插件化架构升级与源码兼容硬保障

### 4.1 升级 `infra/dashboard_registry.py` 与扩展 `config_center` 用户级 KV

1. **`config_center/kv_service.py` 扩展 `"user"` 作用域（零数据库迁移）**：
   - 实查现网 [kv_models.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/config_center/kv_models.py) 的 `config_kv_settings.scope_type` 为 `String(20)`（无 DB 枚举约束），仅 `kv_service.py` 第 22 行限制了 `VALID_SCOPES = ("platform", "tenant", "project")`；
   - 在 `kv_service.py` 中安全新增 `"user"` 作用域：强制锁定 `scope_id = str(current_user.id)`（严禁任何跨用户 `scope_id` 读写），零 Alembic 迁移即可持久化每位用户的 `dashboard.preferences`（钉选胶囊 + 默认视角）。
2. **`dashboard_registry.py` 权限透传 + 独立短会话真并行（`< 100ms` 且防 AsyncSession 并发冲突）**：
   - `DashboardWidgetProvider` 与新增的 `DashboardTodoProvider` 统一透传 `user: User`（通过 `inspect.signature` 兼容旧版仅收 `tenant_id` 的函数），各域统一调用 `resolve_user_visible_projects(sub_db, user)` 彻底堵死私密项目数据越权漏口；
   - 为每个已启用模块 Provider 分配独立只读 `async with async_session_factory() as sub_db:`，通过 `asyncio.gather` + `asyncio.wait_for(..., timeout=1.5)` 真并行聚合，单模块异常/超时完全隔离。

### 4.2 API 契约清单（挂载于 `/api/v1/dashboard/*`）

| 接口路径 | 用途 | 关键工程约束 |
|---|---|---|
| `GET /api/v1/dashboard/workspace` | 新版首页「我的工作台」主接口：并行返回 `my_todos`、`followed_items`（我创建/跟进未结项）、`my_projects`、`pulse`（手工测试按参与项目、接口/UI 自动化不绑 `project_id` 按本人/公共空间聚合）、`preferences` | **个人待办不加服务端 Redis 延迟缓存**，确保抽屉处理完立即刷新消失；P95 `< 120ms` |
| `PUT /api/v1/dashboard/preferences` | 保存当前用户的钉选快捷入口与默认视角（`personal` / `team`） | 底层调用 `kv_service` `scope_type="user"`，零新增表 |
| `GET /api/v1/dashboard/quick-search?q=...` | 全站 `Cmd/Ctrl + K` 面板跨模块速搜接口（精准识别 `DTS2026...` / `TC-_...` / `REQ|TASK|TP|ST|TR-...` 单号与标题关键词） | 并行调各启用模块 `facade`（每域 Top 5），严格过 `ProjectScopeResolver` 过滤 |
| `GET /api/v1/dashboard/team-overview` | 切至「🏢 团队全局态势」时懒加载的全局管理态势接口 | 支持可选 15s 轻量缓存，严格过滤可见项目范围 |
| `GET /api/v1/dashboard/stats` & `/recent-executions` | 存量兼容接口 | 100% 保留字段兼容，同步补齐可见项目权限过滤 |

### 4.3 各模块插件注入矩阵（`infra` 零直连业务 ORM）

| 模块 (`module_code`) | 注入个人行动项 (`my_todos` / `followed`) | 注入脉搏与态势 (`pulse` / `team-overview`) |
|---|---|---|
| **`projects`** | 我负责且 `<=3` 天到期/已逾期的里程碑与高优 RAID 风险 | 我参与/星标项目健康卡、全局红黄绿分布、近期里程碑与健康脉冲 |
| **`work_items`** | `Defect.assignees.any(id==user.id)` 未关缺陷（P0/P1 置顶）、名下未完 `WITask`、待审 `WIRequirement`；以及 `reporter_id/created_by_id == user.id` 跟进未结项 | 参与项目/可见项目未关缺陷总数与 P0/P1 分布 |
| **`test_management`** | **直接复用 `/tm/overview/action-queue` 同源计算**：🔥 缺陷已修待复测、**AI 不可跑转人工复测 (`unrunnable`)**、活跃指派测试轮次、待提测/待验收自测单 | 活跃测试计划/轮次计数与按用例去重综合通过率 |
| **`api_testing`** | — | **不绑死 `project_id`**：个人视角按本人触发/创建（兜底公共定时回归摘要），全局视角完整包含全部 `project_id IS NULL` 公共计划与场景；对齐东八区 0 点，合并 `FAILED/ERROR/TIMEOUT` 异常数并回填真实计划/场景中文名 |
| **`ui_testing`** | — | 今日 UI 自动化执行次数与在线设备简报 |
| **`ai_platform`** | 待我确认的 `AIIntent` 草稿 / Claude 命令审批 | 正在运行的本人 Claude 会话（汇入最近接续）、个人本月 Token 配额进度 |
| **`knowledge`** *(待上线即插)* | 待我审批的文档权限申请、未解决的 `@我` 划词批注 | 最近阅读/星标文档（汇入最近接续） |

---

## 五、前端组件结构与流畅度硬约束

```text
frontend/src/
├── components/common/
│   └── GlobalCommandPalette.vue        # 挂入 MainLayout 顶栏的全站 Cmd/Ctrl+K 命令与速搜面板（含终端/编辑器焦点防冲突守卫）
└── views/
    ├── Dashboard.vue                   # 固定视口一屏弹性容器（我的工作台 / 团队全局态势 双视角 + SWR 内存快照秒开）
    └── dashboard/
        ├── QuickReachToolbar.vue       # 单行紧凑头：问候语、⚡常用直达钉选胶囊条、+极速新建按钮组、视角切换器
        ├── MyActionInboxCard.vue       # 左主栏：44px 高密度行动箱（待我处理 / 我创建跟进 双页签 + 分类过滤）
        ├── WorkItemQuickDrawer.vue     # defineAsyncComponent 懒加载包装器：按需加载缺陷/任务/需求抽屉及配置字典
        ├── MyActiveProjectsCard.vue    # 右上栏：我参与/星标的活跃项目（空账号自动合并切换为 30 秒新手引导卡）
        ├── RecentContinueCard.vue      # 右下栏：最近接续工作（路由轨迹 + 运行中 Claude 会话呼吸灯）
        ├── EngineeringPulseBar.vue     # 底部 44px 单行工程脉搏胶囊条（接口/UI 自动化保持无 project_id 强绑独立口径）
        └── TeamOverviewPanel.vue       # 按需懒加载的「团队全局态势」驾驶舱面板
```

---

## 六、实施步骤与工作量预估（2 ~ 2.5 天高质量闭环）

| 步骤 | 交付内容 | 预估耗时 | 风险等级 |
|---|---|---|---|
| **Step 1：后端用户级 KV 扩展、并行聚合底座与权限堵漏** | `kv_service.py` 扩展 `"user"` 作用域；升级 `infra/dashboard_registry.py`（透传 `user` + 独立短 Session 并行 `gather` + `1.5s` 超时隔离）；各启用模块补齐 `ProjectScopeResolver` 过滤、`Defect.assignees` 多对多查询、同源复用 `test_management` `action_queue`；实现 `/workspace`、`/preferences`、`/quick-search`、`/team-overview` 并补单测 | 1 天 | 极低（零改表，旧接口 100% 兼容） |
| **Step 2：全局顶栏 `Cmd/Ctrl+K` 命令面板与访问轨迹** | 在 `MainLayout.vue` 顶栏挂载搜索触发胶囊与 `GlobalCommandPalette.vue`（含 `.xterm`/编辑器快捷键放行守卫、中英简拼跳菜单、真实单号直达、跨模块速搜与转问 AI）；落地路由 `recentVisits` 采集器 | 0.5 天 | 极低 |
| **Step 3：新版一屏工作台 UI 与异步抽屉联动** | 落地 `Dashboard.vue` 与 7 个子组件（含 `WorkItemQuickDrawer` 懒加载字典闭环、待我处理/我跟进双页签、新员工引导卡、团队态势懒加载面板、全面清理写死暗色 CSS 改用主题语义变量）并通过 `vue-tsc && vite build` | 0.5 ~ 1 天 | 极低 |

---

## 七、验收标准（上线硬卡点）

1. **一屏清爽 & 快速触达**：
   - 14 寸笔记本默认视口下一屏完整呈现「紧凑工具头 + 左行动箱 + 右项目与最近接续 + 底部脉搏条」，无上下重复双搜索框，无首屏 `echarts` 加载；
   - 全站任意页点顶栏搜索胶囊或按 `Cmd/Ctrl + K` 秒开面板（在 `/ai/terminal` Web 终端内按 `Ctrl+K` 严格保持终端原生剪切行尾行为不误弹！）；输入 `DTS2026...`、`TC-...`/`TC_...`、`REQ-1`/`TASK-1`/`TP-1`/`ST-1`/`TR-1` 精准直达；
   - 点击首页待办工作项按需滑出抽屉，状态流转保存关闭抽屉后，待办列表 **0 延迟即时更新（无 15s 旧缓存残留）**；切到 `👁️ 我创建/跟进` 可清晰追踪本人提报单据的下游进展；新空账号展示快速上手引导卡而非满屏空框。
2. **权限安全、数据同源与模块解耦**：
   - 非 `members_only` 私密项目成员在首页所有接口与 `Cmd+K` 速搜中 **100% 零泄露私密项目信息**；`kv_service` `"user"` 作用域严格隔离本人 `user.id`；
   - 首页测试待办计数与 `/testing/overview` 同源一致；`modules/infra/dashboard_*` AST 检查零直接 import 业务私有 ORM；关闭任意业务模块自动隐藏对应入口零报错。
3. **性能与深浅主题兼容**：
   - `/api/v1/dashboard/workspace` 多模块独立短会话并行响应 `< 150ms`（零 AsyncSession 并发冲突），单模块超时故障完全隔离；亮色与暗色主题切换均对比度清晰无白底白字。
