# NovaDev 缺陷管理模块体验重构与 AI 深度闭环实施方案（v3.1 终审定稿）

> **文档状态**：经过三轮对照真实源码（`models/defect.py`、`api/v1/defects.py`、`im/reminders.py`、`DefectList.vue`、`DefectDetail.vue`）深度检视与修补，融合 Jira / 飞书 5 项高频微体验，功能、安全、口径一致性、缓存一致性、性能与布局全部定稿，可直接开工并逐项追踪。  
> **设计目标**：保留 NovaDev 现有「视图体系 / 看板 / 附件九宫格 / 自定义字段 / AI 中台」护城河，吸收天工台（`ai-work`）的「分屏连刷 / 点击即改 / 合并动态流」与 Jira / 飞书的「分配给我 / 复制摘要 / 连续新建 / 底部批量条 / 单号直达」优势，同时通过 4 项性能工程化与 2 项界面减负，做到 **切单秒开（9 请求压成 1 请求 + 0ms 首帧直出）、列表 60fps、开发处理与测试回归双端全面领先**。  
> **数据层约束**：**0 改表、0 Alembic 迁移**，完全兼容现有表结构与历史数据。  
> **基线日期**：2026-12-24（v3.1 修订：补齐东八区逾期日界线、LRU 缓存写穿/失效、`PUT` 全关联 `selectinload` 护栏及 5 项 Jira / 飞书微体验）

---

## 一、核心场景体感对比：开发处理 & 测试回归到底好在哪？

| 真实高频场景 | 原 NovaDev | 天工台（`ai-work`） | **重构后 NovaDev（v3.1）** |
|---|---|---|---|
| **1. 测试提单（带截图）** | 点新建 → 填长表单 → 上传附件 → 提交（30~60s） | 表单项多，顶部 4 个大框填起来偏重 | **快捷键 `C` 弹极速提单**，自动记住上次项目/模块/环境，标题 + `Ctrl+V` 贴图 **10 秒完单**；勾选「**创建后继续新建**」可连提多条不关弹窗 |
| **2. 研发接单 & 查根因** | 列表跳详情 → 看图 → 切评论 Tab → 再切去代码库/AI 页找提交 | 分屏看单，但标题截断严重、空框占半屏；查代码仍需切窗口 | 搜 `DTS` 单号回车直开抽屉，1 屏同看描述/截图/历史评论；点「**分配给我**」一键认领；点右上「🤖 AI 分析」右侧栏原地切出内嵌面板，**对照截图直接用代码仓 6 工具定位嫌疑 Commit**，或一键「⚡ 派给 Claude」 |
| **3. 研发改属性 / 标记已修复** | 改责任人/版本要先点「编辑」开大抽屉；改属性无历史记录 | 点击即改，但缺解决信息卡点与角色工作流保护 | **右侧属性点击即改**（多选人员关闭下拉 1 次提交防飞书通知轰炸）；点顶部「→ 已完成」**自动弹解决信息必填框**并按角色切责任人给测试；**所有属性修改自动写 `DefectHistory` 可追溯** |
| **4. 测试批量回归验证 20 条 Bug** | 点进第 1 条 → 看修复说明 → 切历史/评论 → 改状态 → 点返回 → 找第 2 条（来回跳页 40 次） | 分屏可连刷，但满屏灰暗难分 `P0`/逾期，且无「我的待办」角标视图 | 切到「我的待办」+ 点「仅看未关闭」胶囊 → 开抽屉看修复说明/提交记录 → 一键「→ 已关闭 / 重新打开」→ **按 `J` 瞬切下一条（预取缓存秒开且改后写穿同步）**，10 分钟连刷 30 条不丢滚动条；列表多选可经**底部悬浮批量条**一键转派/改严重度/改状态 |
| **5. 研发/测试早会过 Bug** | 列表与看板齐全，但每点一条看细节都要跳整页 | 无看板、无公共视图文件夹、视觉扁平难抓高危 | 保留**公共视图文件夹 + 看板 + 度量**；列表 `P0/P1` 左侧高危色条 + 逾期红标（与飞书东八区口径 100% 一致）一眼聚焦；抽屉一键「**复制摘要**」（`[DTS-xxx] 标题 + ?defectId= 链接`）发群里，同事点开直达该条 |

---

## 二、三轮源码实证检视与 15 项必守工程规范

### 2.1 第一轮检视：4 处代码硬冲突 + 4 处核心交互架构
| # | 检视项 | 源码实证事实 | 锁定方案 |
|---|---|---|---|
| **1** | **字段对齐 + 防多选人员通知风暴** | `models/defect.py` 无 `priority`（仅 `severity`：`P0~P3`）；5 类人员均为多对多；`PUT /defects/{id}` 检测到 `assignee_ids` 变化即发飞书 1v1 + 站内通知 | 统一用 `severity` + 动态 `custom_data`；所有多选人员下拉**仅在 `@dropdownVisibleChange(false)` 且值确实变化时合并提交 1 次 `PUT`** |
| **2** | **状态流转权限与解决信息必填卡点** | `PUT /defects/{id}/status` 强制校验角色组权限并按 `target_state.responsible_role` 自动切责任人；`处理中 → 已完成` 必填原因/修复建议/提交记录 | 快捷按钮与列表行内状态**仅展示当前用户有权的 `availableTransitions`**；命中 `处理中 → 已完成` 自动弹解决信息必填框；返回后用最新 `DefectRead` 同步刷新抽屉责任人与列表行 |
| **3** | **属性修改写入 `DefectHistory`（0 改表 + 防异步懒加载崩溃）** | `PUT /defects/{id}` 尚不写历史且仅 `selectinload(assignees)`；`DefectHistory.to_status` 为 `NOT NULL`（`models/defect.py#L417`） | `PUT /defects/{id}` 预先 `selectinload` 全部 5 类角色 + `module / affected_version / fix_version`（防异步 `MissingGreenlet`）；对比字段 Diff，写入 `from_status=defect.status, to_status=defect.status, comment="修改了 ..."`；前端据此区分「创建 / 状态流转 / 属性变更」三类条目 |
| **4** | **「仅看未关闭 / 已逾期」走后端分页过滤 + 东八区日界线对齐** | `GET /defects` 为分页接口（默认 50 条）；前端日期选择器存 `due_date` 通常落为当日 `00:00:00`，若 SQL 写 `due_date < now(UTC)` 会导致“今天到期”上午 9 点就被标红误判逾期，且与 [reminders.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/ai_platform/im/reminders.py#L48-L69) `classify_due_stage_east8`（东八区次日 00:00 起算逾期）口径打架 | `GET /defects` 新增 `exclude_closed: bool = False` 与 `overdue_only: bool = False`；**`overdue_only` 严格按东八区今日零点 `due_date < today_start_east8` 且非终态判定**，前端列表「逾期 N 天」红标同步采用东八区自然日差值，与飞书逾期提醒 100% 一致 |
| **5** | **抽取共享组件 `DefectDetailContent.vue`** | `DefectList.vue` 已 3,820 行、`DefectDetail.vue` 已 1,952 行 | 抽出 `frontend/src/components/defects/DefectDetailContent.vue`，抽屉与 `/defects/:id` 全屏页共用；变更通过 `@updated(defect)` 局部刷新列表单行 |
| **6** | **消灭抽屉套抽屉：右侧「属性 \| 🤖 AI 分析」双 Tab** | 62% 抽屉再弹 `EntityAiPanel` 抽屉会三层叠压 | 右侧 340px 栏做成 `属性 \| 🤖 AI 分析` 双 Tab，点「AI 分析」原地切 Tab，左侧始终保留描述与截图 |
| **7** | **描述区防误触，保护看图与复制日志** | 描述区需支持单击大图预览与划选复制日志 | 保持只读渲染，仅在描述标题右侧放轻量「编辑」按钮进入行内编辑（支持 `Ctrl+V` 贴图 + `Cmd/Ctrl+Enter` 保存） |
| **8** | **分屏连刷 3 项防踩雷守卫** | 快捷键串扰、慢响应覆盖、刷新丢抽屉 | ① 焦点在 `INPUT/TEXTAREA/SELECT/[contenteditable]/.ql-editor` 屏蔽 `J/K/C`；② 递增 `requestSeq` 丢弃慢返回旧请求；③ `router.replace` 同步 `?defectId=xxx` |

### 2.2 第二/三轮检视：4 项加载性能工程化 + 缓存一致性 + 界面减负 + 5 项高频微体验
| # | 性能 / 界面项 | 源码实证依据 | 锁定工程实现 |
|---|---|---|---|
| **9** | **性能①：字典缓存透传（9 请求 → 1 请求）** | `DefectDetail.vue` 每次挂载重拉 8 个公共字典（states/rules/severities/fields/projects/users/modules/versions），而 `DefectList.vue` 早已拉过 | `DefectDetailContent.vue` 优先接收 `sharedLookups` Props（含全局字典 + 按 `project_id` 缓存的模块/版本 Map），仅独立访问 `/defects/:id` 时才自拉一次；**抽屉切单严格只发 1 个 `GET /defects/{id}`** |
| **10** | **性能②：零重复拉评论** | 源码实证 `defects.py#L748-749`：`GET /defects/{id}` 已通过 `selectinload` 一次返回 `histories` 和 `comments` | 直接消费 `defect.comments`，**彻底省掉额外的 `GET /defects/{id}/comments`** |
| **11** | **性能③：0ms 首帧直出 + 懒挂载 + 预取 LRU 写穿/失效** | 列表行已有摘要；Quill 编辑器 256KB；附件图多时占带宽；若预取缓存不写穿，30s 内切走再切回会闪出旧数据 | ① 点开抽屉瞬间用列表行 `initialRow` 零延迟渲染标题/状态/严重度/责任人（无白屏闪烁），仅正文/活动流显示轻骨架；② 评论框平时为轻量占位输入框，点击聚焦再挂载 `MentionEditor`（切单复用不重建）；③ `EntityAiPanel` 严格 `v-if="rightTab === 'ai'"` 懒加载；④ 缩略图加 `loading="lazy"`；⑤ 当前单加载完成后静默预取下一条放入 20 条容量 LRU 缓存（30s TTL）；**⑥ 写穿更新/失效硬约束：在抽屉内改属性、流转状态、发/改评论、增删附件、采纳 AI 草稿，或列表行内编辑/批量更新成功后，必须同步以最新返回的 `DefectRead` 覆写（或失效删除）该 `defectId` 的 LRU 缓存，严禁 30s 内按 `K` 再按 `J` 切回闪出旧缓存** |
| **12** | **性能④：表格行内编辑「点击按需激活」（60fps）** | 50 行 × 3 列 = 150 个 `<a-select>` 同时挂载会导致滚动掉帧 | Phase 2 表格单元格平时只渲染纯文本 / `<a-tag>`，仅在点击某 1 个单元格时按需挂载下拉（或复用 1 个全局 Popover），保住列表 60fps |
| **13** | **界面①：抽屉顶栏 2 层极简防挤爆** | 1440px 屏幕下 62% 抽屉宽约 890px，单行塞满必换行 | **第 1 层（40px 导航控制条）**：左 `← 上一条 \| 15/149 \| 下一条 →` + 编号一键复制 + **复制摘要**；右 `🤖 AI 分析`、`⚡ 派给 Claude`、`全屏`、`⋯ 更多`（完整编辑 / 删除）<br>**第 2 层（标题与快捷流转区）**：大标题 + 当前状态标签 + **最多平铺 2 个高频流转按钮**（其余收进 `更多流转 ▾`） |
| **14** | **界面②：删减 Phase 2 分页表格「当前页分组」** | NovaDev 已有原生看板（按状态分组）与左侧自定义视图，分页内分组易让用户误解总数 | 删除「按当前页分组」，集中把 **高危色条、逾期红标、后端高频胶囊、10 秒极速提单** 做到极致 |
| **15** | **体验融合：Jira / 飞书 5 项零负担高频微体验** | 日常认领、群沟通、单号定位、连续提单、多选批处理存在重复点击 | ① 右侧属性栏责任人旁增「**分配给我**」1 键认领（已在责任人中时自动隐藏）；② 顶栏增「**复制摘要**」（`[DTS-xxx] 标题 + ?defectId= 链接`）；③ 列表搜索框识别 `DTS` 编号 **Enter 直开抽屉**；④ 极速提单底栏增「**☑ 创建后继续新建**」勾选；⑤ 复用 `selectedDefectIds`，勾选 ≥ 1 条弹出**底部悬浮批量操作条**（转派 / 改严重度 / 改状态 / 派给 Claude） |

---

## 三、技术架构与组件契约

### 3.1 前端组件架构

```mermaid
flowchart LR
    subgraph LIST_PAGE["DefectList.vue（视图 / 列表 / 看板 / 字典缓存与抽屉宿主）"]
        CACHE["字典 & 按项目模块/版本缓存 + 20条 LRU 预取缓存（写穿/失效）"]
        TOOL["紧凑单行工具栏<br/>搜索(DTS回车直开) + 未关闭/P0P1/逾期胶囊 + 字段 + 极速新建(C)"]
        TABLE["60fps 列表/看板<br/>P0/P1 色条 + 东八区逾期红标 + 点击激活行内编辑 + 底部悬浮批量条"]
        DRAWER["右侧 62% 分屏抽屉<br/>?defectId=xxx + J/K/Esc + 0ms 首帧 initialRow"]
    end

    subgraph DETAIL_PAGE["DefectDetail.vue（/defects/:id 全屏壳页）"]
        FULL["mode='page' 壳容器"]
    end

    subgraph SHARED["共享核心 DefectDetailContent.vue"]
        H1["第1层 40px 导航条：上/下一条 + 编号复制 + 复制摘要 | AI分析 + 派Claude + 全屏 + ⋯"]
        H2["第2层 标题流转区：标题 + 状态 + 最多2个高频流转 + 更多流转▾"]
        LEFT["左侧主栏：只读描述(右侧编辑按钮) → 懒加载附件九宫格 → 智能折叠解决区 → 统一活动流(全部/评论/变更) + 点击激活评论框"]
        RIGHT["右侧 340px 双 Tab 栏<br/>属性(Inline Edit + 一键分配给我) | 🤖 AI 分析(v-if 懒挂 EntityAiPanel)"]
    end

    CACHE -. "sharedLookups / initialRow" .-> SHARED
    DRAWER --> SHARED
    FULL --> SHARED
    SHARED -. "@updated(defect) 单行刷新 + LRU写穿更新" .-> TABLE
```

### 3.2 后端最小增量改动（0 改表）

文件：[backend/app/api/v1/defects.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/api/v1/defects.py)

1. **`GET /api/v1/defects`（Phase 1）** 增加 `exclude_closed: bool = False`、`overdue_only: bool = False`：
   - 查当前租户 `DefectState.is_closed == True` 的状态名集合 `closed_names`；
   - `exclude_closed=True` 或 `overdue_only=True` 时过滤 `Defect.status.notin_(closed_names)`；
   - `overdue_only=True` 时严格按东八区今日零点过滤：
     `today_start_east8 = datetime.now(ZoneInfo("Asia/Shanghai")).replace(hour=0, minute=0, second=0, microsecond=0)`，过滤 `Defect.due_date.is_not(None)` 且 `Defect.due_date < today_start_east8`（保证「今天到期」当日不标红、次日 00:00 起算逾期，与 [reminders.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/ai_platform/im/reminders.py#L48-L69) `classify_due_stage_east8` 100% 一致）。
2. **`PUT /api/v1/defects/{defect_id}`（Phase 1）** 增加属性变更 Diff 审计：
   - 先一次性 `selectinload` 全部 5 类人员关系（`assignees / developers / testers / project_managers / product_managers`）及 `module / affected_version / fix_version`，防止异步 SQLAlchemy 触发 `MissingGreenlet`；
   - 变更前后对比 `title / severity / module_id / affected_version_id / fix_version_id / due_date / assignees / developers / testers / project_managers / product_managers / custom_data`；
   - 有任意变更时追加 1 条 `DefectHistory(defect_id=defect.id, operator_id=current_user.id, from_status=defect.status, to_status=defect.status, comment="修改了 " + "；".join(changes))`；
   - 保持 `assignee_ids` 变化触发飞书 1v1 + 站内通知逻辑不变（前端已保证关闭下拉仅提交 1 次）。
3. **`POST /api/v1/defects/batch-update`（Phase 2 / D2-2 配套）** 支撑底部浮动批量操作条：
   - 接收 `{ defect_ids: list[UUID]（单次 ≤ 50 条）, assignee_ids?, severity?, status? }`；
   - 批量改状态复用 `DefectWorkflowRule` 角色组权限与 `处理中 → 已完成` 必填校验（无权或缺少解决信息的条目跳过并在 `failed` 返回原因，不阻断其他条目）；
   - **批量与单条行为 100% 一致 + 飞书防刷屏合并**：
     - 批量改状态时若未显式同时传入 `assignee_ids`，自动复用单条流转的 `target_state.responsible_role` 切换责任人逻辑；
     - 对因批量转派或状态自动切换导致 `assignees` 发生变化的条目，**站内消息照常逐条入库**（方便逐条点开跳转），**飞书 1v1 通知按接收人聚合**：同一接收人命中 `1~2` 条发常规单卡，命中 `>= 3` 条合并为 **1 条批量汇总私聊卡**（列出前 5 条单号/标题 + 总数 + 跳转「我的待办」链接），过滤操作人本人，避免飞书限流与刷屏，且无需改动现有 3 套独立通知服务底层；
   - 每条成功修改写入 `DefectHistory`，返回 `{ succeeded_ids, failed: [{ id, defect_num, reason }] }`。

### 3.3 `DefectDetailContent.vue` 接口契约

- **Props**：
  - `defectId: string`
  - `mode: 'drawer' | 'page'`
  - `initialRow?: Record<string, any> | null`（用于 0ms 首帧直出，无白屏）
  - `sharedLookups?: { states, workflowRules, severities, customFields, users, projects, getProjectModules, getProjectVersions }`（透传缓存，抽屉切单 0 公共字典请求）
  - `prefetchedDetail?: Record<string, any> | null`（命中 30s 预取缓存时直接秒显）
  - `canPrev?: boolean` / `canNext?: boolean` / `indexLabel?: string`
- **Emits**：
  - `updated(defect)`（宿主同时刷新列表单行并**写穿更新 LRU 缓存**）
  - `deleted(defectId)`（宿主同时移除列表行并**失效 LRU 缓存**）
  - `loaded(defect)`（宿主写入 LRU 缓存并触发下一条静默预取）
  - `prev()` / `next()` / `close()` / `open-fullscreen(defectId)`

---

## 四、分期交付计划与可追踪验收清单

### Phase 1：分屏秒开连刷 + 单屏动态流 + 属性点击即改 + 双 Tab AI（优先落地）

| 任务 ID | 类别 | 交付内容与涉及文件 | 验收标准 | 状态 |
|---|---|---|---|---|
| **D1-1** | 后端 | [defects.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/api/v1/defects.py)：`GET /defects` 新增 `exclude_closed` & `overdue_only`（按东八区今日零点 `due_date < today_start_east8` 对齐 `reminders.py`）；`PUT /defects/{id}` 先 `selectinload` 全 5 类角色 + `module/versions` 再补齐属性 Diff 写入 `DefectHistory`（`from_status==to_status`） | 后端单测全绿：① 今天到期的单上午 9 点不被判逾期、昨日到期跨页精准命中；② 改严重度/责任人/截止日无 `MissingGreenlet`、自动写变更历史且不破坏既有状态流转与飞书通知 | ✅ 已完成并验证 |
| **D1-2** | 前端共享核心 | [EntityAiPanel.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/components/ai/EntityAiPanel.vue) 新增 `embedded` 内嵌模式；新建 `frontend/src/components/defects/DefectDetailContent.vue` | ① 2 层顶栏 890px 宽度不换行（含编号复制 + **复制摘要**）；② 0ms `initialRow` 首帧 + 1 请求拿全量（含 `comments`）；③ `sharedLookups` 零冗余字典请求；④ 评论框点击聚焦再挂 Quill、`EntityAiPanel` `v-if` 懒加载、缩略图 `loading="lazy"`；⑤ 多选人员关闭下拉 1 次提交 + 右侧一键「**分配给我**」；⑥ `处理中 → 已完成` 必填弹窗 + 责任人同步刷新；⑦ 统一活动流支持 `全部/仅评论/仅变更` | ✅ 已完成并验证 |
| **D1-3** | 前端宿主接入 | 重构 [DefectDetail.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/views/defects/DefectDetail.vue) 为 `DefectDetailContent` 壳页；[DefectList.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/views/defects/DefectList.vue) 接入 62% 分屏抽屉、20 条 LRU 预取（**改属性/流转/评论/AI草稿后同步写穿覆写或失效缓存**）、`J/K/Esc`（输入态屏蔽）、`requestSeq` 防串单、`?defectId=` 同步、**搜索框 `DTS` 单号回车直开抽屉**、单行局部刷新 | 列表点缺陷秒开不跳页，连按 `J` 刷 20 条几乎无感瞬开、不串单、不丢滚动条；改单后 30 秒内按 `K` 再按 `J` 切回严格显示最新值；搜单号回车直开抽屉；刷新页面或发链接给同事直达定位打开 | ✅ 已完成并验证 |

### Phase 2：列表视觉分层 + 高频胶囊 + 60fps 行内编辑 & 批量条 + 10 秒极速提单

| 任务 ID | 类别 | 交付内容与涉及文件 | 验收标准 | 状态 |
|---|---|---|---|---|
| **D2-1** | 列表视觉与筛选 | [DefectList.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/views/defects/DefectList.vue)：`P0` 红色 / `P1` 橙色左侧警示竖条、东八区口径已逾期红标（逾期 N 天）、紧凑单行工具栏 + 后端联动胶囊（`仅看未关闭`、`P0/P1`、`已逾期`） | 首屏一眼抓出高危与逾期单；今天到期的单不误标红；跨页筛选与飞书提醒 100% 一致 | ✅ 已完成并验证 |
| **D2-2** | 60fps 行内快捷 + 底部批量条 | 后端 [defects.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/api/v1/defects.py) 新增 `POST /api/v1/defects/batch-update`；前端表格单元格平时纯文本/`<a-tag>`，**点击某 1 单元格才按需激活状态/责任人下拉**（权限过滤 + 完成必填卡点）；悬停行末快捷按钮；复用 `selectedDefectIds` 接入**底部浮动批量操作条**（转派 / 改严重度 / 改状态 / 派给 Claude），变更后同步失效对应 LRU 缓存 | 50 行快速滚动保持 60fps 零卡顿；日常 80% 单条/批量分单与流转无需开详情；权限受限单批量流转时清晰返回跳过原因 | ✅ 已完成并验证 |
| **D2-3** | 10 秒极速提单 | 新建 `DefectQuickCreateModal.vue`（快捷键 `C` 呼出）：标题 + `Ctrl+V` 贴图直传 + 自动记住上次项目/模块/环境 + 折叠「更多属性」+ 底栏「**☑ 创建后继续新建**」勾选 | 测试人员 10 秒内完成带截图缺陷提单；勾选继续新建可连续录多条无需反复选项目与模块 | ✅ 已完成并验证 |

### Phase 3：研发-测试代码与用例深度闭环

| 任务 ID | 类别 | 交付内容与涉及文件 | 验收标准 | 状态 |
|---|---|---|---|---|
| **D3-1** | 代码 Commit Diff | 详情 `commit_records` 接入 P0-4 只读代码仓，点击 SHA 弹窗直看补丁 Diff | 开发/测试在缺陷内直接核对修复代码改动 | ☐ 待开发 |
| **D3-2** | 关联测试回归 | 详情增加「关联测试」轻卡片（关联接口场景/用例及最近通过状态，支持一键跳转或触发回归） | 形成「缺陷 → 代码提交 → 回归验证」完整闭环 | ☐ 待开发 |

---

## 五、上线前硬性回归验证清单

1. **请求数与性能验收（Chrome DevTools Network）**：列表页打开第 1 条抽屉后，按 `J` 连续切 5 条缺陷——每条最多发 `1` 个 `GET /defects/{id}`（命中预取时 `0` 个阻塞请求），**零重复字典请求、零重复 `/comments` 请求**；50 行列表滚动帧率稳定。
2. **缓存一致性与逾期口径验收**：① 在抽屉改属性、流转状态、发评论或采纳 AI 草稿后，30 秒内按 `K` 再按 `J` 切回该条，**严禁闪出旧缓存**；② 造一条「今天到期（当日 00:00）」和一条「昨天到期」的缺陷，开启「已逾期」胶囊与查看列表红标，验证前者**不被判逾期**、后者精准命中（与飞书 `reminders.py` 东八区口径 100% 一致）。
3. **防通知风暴、批量聚合与异步安全验收**：① 右侧连续勾选 3 个责任人后关闭下拉，验证仅发出 `1` 次 `PUT /defects/{id}`、无 `MissingGreenlet` 异常、生成 `1` 条属性变更 `DefectHistory`、发 `1` 轮飞书 1v1 通知；② 底部批量条一次性把 5 条缺陷转派给同一人，验证站内逐条落库、飞书仅收到 **1 条批量汇总私聊卡**不刷屏。
4. **工作流权限与卡点验收**：普通角色仅见有权流转按钮；`处理中 → 已完成` 必弹解决信息弹窗；流转后右侧责任人与左侧列表行同步更新；底部批量条改状态对无权或需填解决信息的条目给出明确跳过原因，未显式传 `assignee_ids` 时同样按 `target_state.responsible_role` 自动切责任人并触发通知。
5. **防串单、快捷直达与输入保护验收**：评论框/描述编辑器内输入 `j`/`k`/`c` 不触发切单或弹窗；弱网下连按 5 次 `J` 最终稳定停在第 5 条；搜索框输入 `DTS` 单号回车直开抽屉；刷新浏览器后抽屉自动按 `?defectId=` 还原。
6. **AI 联动验收**：抽屉内切至右侧「🤖 AI 分析」Tab，左侧描述截图完整保留；采纳 AI 状态流转草稿后抽屉、LRU 缓存与列表单行三处同步刷新，且不与右上角全局悬浮抽屉双开冲突。
