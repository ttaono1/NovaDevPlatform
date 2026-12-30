# NovaDev 需求池 × 任务中心 × 项目管理：协同打通与「对标飞书 · 化繁为简」实施方案（v2.3 终审定稿）

> **文档状态**：v2.3 对标飞书零门槛终审定稿版（融合 v2.0 反审纠偏、v2.1 十大项目管理源码断链补漏、v2.2 前端即时回显体感闭环，以及最新核准的 **「7 项零门槛易用性打磨（含 5 处现网源码契约修正）+ 4 条追平飞书直觉手感的防重铁律」**，可直接作为前后端编码与逐条验收的唯一施工蓝图）  
> **核心体验目标**：**“平时轻如飞书多维表格与看板，大版本稳如专业产研测中台”** —— 零强制前置卡点、零晦涩黑话、90% 日常操作免开抽屉/免跳 Tab、新员工 0 培训 5 秒上手  
> **架构与数据库基线**：严格遵循 NovaDev 全平台模块化架构规范（`projects`、`work_items`、`test_management` 仅经各自 `facade.py` 或标准 URL 契约通信，零私有 ORM 跨模块直连）；当前数据库基线 `v92_req_task_rich_work_items`，**0 破坏性改表、0 新增数据库迁移**  
> **归属模块**：
> - 项目管理域：`backend/app/modules/projects/` 与 `frontend/src/modules/projects/`
> - 工作项域（需求/任务）：`backend/app/modules/work_items/{requirements,tasks}/` 与 `frontend/src/modules/work-items/{requirements,tasks}/`
> - 测试联动承接点：`frontend/src/modules/test-management/views/ai-gen/AIGenerate.vue`（仅 ~15 行 URL 预填承接）  
> **基线日期**：2026-12-30（工时度量全链路统一为小时 `h`，零 `pt` 故事点残留）

---

## 零、核心设计准绳与追平飞书的「四条防重铁律」（v2.3 锁定）

1. **铁律一：全流程允许自由跳步，重管控全是“选配”而非“必过收费站”（零学习负担）**
   - **零强制前置流程**：不建版本、不建迭代、不走需求评审、不提 CR 变更单、不建自测准入单，**照样能直接走通「建需求/任务 → 标完成 → 测完关单」**；
   - **直改自动留痕，不逼人走审批单**：日常修改需求标题、描述、排期像飞书文档一样点开直改（后台自动写入 `wi_histories` 留痕），绝不强制要求“先发起 CR 审批单才能改字”——仅重大基线变更需正式签证时才按需使用「记录变更 (CR)」；
   - **场景卡驱动渐进式繁简**：选择 **`📋 轻量日常看板`** 创建的项目，进入后默认打开清爽的「待开始 / 进行中 / 已完成」看板，自动收起迭代燃尽、基线锁等重型面板（按需随时可切），绝不拿 Scrum/PMO 复杂概念干扰日常轻量项目。
2. **铁律二：多维表格级「5 列行内直改 + 连续回车录单」（90% 日常操作免开抽屉）**
   - 需求表与任务表最高频字段（**状态、优先级、负责人、所属迭代、截止日** 及子任务展开行责任人）全部支持无边框单击即改；行内快建支持**连续回车（`Enter`）**连录并**所见即所得继承当前筛选的版本/迭代**。
3. **铁律三：项目内任意角落点单据「原地滑出抽屉，零跳 Tab 迷路」**
   - 将按需懒加载的工作项详情抽屉上提挂载至 `ProjectWorkspace.vue` 外壳层：无论在**项目概览待办、甘特图任务行、还是风险阻塞带**点击任意需求/任务/缺陷，一律**原地右侧滑出抽屉**（点完顶栏 `[✓ 标记完成]` 关抽屉仍停留在原视图，绝不强行切去 `工作项` Tab 冲掉上下文）。
4. **铁律四：严守「零功能阉割」与「确定性辅助 + 人工拍板」底线**
   - 100% 保留项目级 `EntityAiPanel`（与全局 `AiChatDrawer` 双向互斥）、不可变历史周报快照与飞书群推送（同卡双态合一）、团队自定义项目模板（`is_system=False`）、`风险、文档与代码` 独立一级 Tab 及全视图自由切换能力；明确拒绝“一句话 AI 盲排全项目工期”与“前置延期静默推迟正式发版死线”。

---

## 一、全链路流程断点、现网源码隐患与界面白话化诊断

### 1.1 需求池 × 任务中心 × 项目管理：4 处核心协同断点与闭环方案

| 断点位置 | 现网代码实勘真相 | 造成的实操摩擦 / 隐藏 Bug | v2.3 闭环解决方案 |
| :--- | :--- | :--- | :--- |
| **1. 迭代缺版本绑定 UI & 排期容器互不推导** | 后端 `ProjectSprint.version_id` 已存在，但前端 [ProjectSprintsTab.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/projects/components/ProjectSprintsTab.vue) **无关联版本下拉框**！同时表单 5 个排期框平铺，且 [sprints.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/projects/api/sprints.py#L536-L542) 迭代结转未顺延日期 | 手动建的迭代永远无 `version_id`；5 个框平铺压迫感强；**从 `Sprint 1` 结转/换绑到 `Sprint 2` 后旧结束日不更新，新迭代首日全员标红假逾期**！ | ① `ProjectSprintsTab.vue` 补齐「关联交付版本」选择与标签；<br/>② **前端主次降维 + 选迭代即时回显版本与起止日**；<br/>③ **后端空值自动继承 + 换绑/结转同界智能顺延** |
| **2. 新建项目弹窗 12 个框太重 & 漏初始化容器** | [ProjectList.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/projects/views/ProjectList.vue#L620-L730) 新建弹窗需手填编码、模式+模板双下拉等 12 个框；且 `POST /projects` 未同步初始化 `v1.0.0 + Sprint 1` | 建项目要思考编英文代号、选完模式又要选模板；建完进需求池一步立项时版本/迭代下拉全空 | **新建态极简为「填名称 + 点 4 张直觉场景卡，5 秒建完」**：编码带短随机尾缀自动生成、低频项折叠、双入口同步创建 `v1.0.0 + 智能排期 Sprint 1`（卡片下保留轻量模板切换兼容团队自定义模板） |
| **3. 全局立项差半步、筛选缺联动 & 项目内仍盲拆** | [RequirementList.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/work-items/requirements/views/RequirementList.vue) 立项只能选项目，全局筛选选项目后不能筛迭代；[ProjectWorkItemsTab.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/projects/components/ProjectWorkItemsTab.vue#L498-L518) 仍调旧 `{ platforms }` 盲拆 | 立项后需二次跨页排期；全局任务中心锁不死当前冲刺待办；项目内盲拆无工时 `h` 需逐条点开返工 | 全局立项升级为**一步选 `项目+版本+迭代`**；全局需求池/任务中心**选项目后动态滑出版本/迭代筛选**；项目内升级为**可视化预览微调拆任务表格**（均分工时 `h` + 自动带入研/测负责人） |
| **4. 版本发布漏需求验收、抽屉推进慢 & 用例直通断链** | [service.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/projects/service.py#L1813-L2215) 门禁与 Release Notes 缺 `REQ`；抽屉缺一键下一步与零打字记工时；需求跳用例库缺快捷直通 | 版本卡看不出需求做没做完；开发标完成忘记工时、子任务做完忘推需求提测；测试写用例要跨菜单手工反查绑定需求 | 版本需求汇总兼容**直绑与经迭代归属** + 门禁含需求验收 + 三段式 Release Notes；抽屉顶栏**一键下一步 + 调 `worklogs` 零打字记工时 + 双模提测**；需求详情直通 **`+ 编写用例 / ✨ AI 生成用例`** |

### 1.2 全界面「去黑话 / 白话化」统一术语映射表（瞬间降低 80% 陌生感）

所有面向用户的界面文案统一去 PMO/极客黑话，替换为国内产研团队日常直觉口语（底层数据库列名与 API 字段保持不变，100% 零兼容风险）：

| 所在组件 | 原晦涩术语（全部替换） | **v2.3 直觉白话文案（统一采用）** |
| :--- | :--- | :--- |
| [ProjectSprintsTab.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/projects/components/ProjectSprintsTab.vue) | `Scope Creep 插单 +16h` | **`中途新增 +16h`** |
| [ProjectDocsTab.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/projects/components/ProjectDocsTab.vue) | `RAID 风险 / 阻塞 / 决策台账`<br/>枚举 `Risk / Issue / Action / Decision` | **`风险与阻塞跟进`**<br/>枚举 **`风险 / 阻塞问题 / 跟进行动 / 关键决策`** |
| [ProjectList.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/projects/views/ProjectList.vue) & [ProjectMasterGantt.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/projects/components/ProjectMasterGantt.vue) | `飞书式 DAG 节点流` / `DAG 阶段里程碑` | **`阶段流程图`** / **`阶段节点`** |
| [ProjectMasterGantt.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/projects/components/ProjectMasterGantt.vue) | `待实例化 40h` / `⚡ 生成测试计划` | **`待建测试计划 40h`** / **`⚡ 一键建测试计划`** |
| [ProjectOverviewTab.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/projects/components/ProjectOverviewTab.vue) | `项目健康脉冲流（Weekly Pulse）`<br/>`AI 起草本周脉冲` | **`项目周报归档`**<br/>**`📤 一键发项目周报（推飞书）`** |

---

## 二、黄金协同主线与前后端详细改造规格

```mermaid
flowchart LR
    P["0. 5秒极简建项目<br/>【填名称 + 4张场景卡】<br/>自动建 v1.0.0 + Sprint 1"] --> A["1. 全局需求池 /requirements<br/>【一步立项：项目+版本+迭代】<br/>选项目动态滑出版本/迭代筛选"]
    A -->|"前端即时回显 + 后端空值继承<br/>换绑/结转同界智能顺延"| B["2. 项目工作台 /projects/:id<br/>【新项目3步引导 · 原地滑出抽屉】<br/>5列行内直改 + 连续回车快建"]
    B -->|"预览微调拆研/测任务(均分工时 h)<br/>需求直通 +编写用例 / ✨AI生用例"| C["3. 任务执行与一键推进<br/>【▶开始(自动认领) → ✓完成】<br/>1键按预估写 worklog · 双模提测"]
    C -->|"阻塞自动浮现风险带<br/>⚡一键建测试计划 → 门禁体检"| D["4. 版本与发布闭环<br/>【版本卡显需求验收 X/Y】<br/>Release Notes 含 REQ+DTS+门禁"]
```

### 2.1 后端协同联动与五条工程防呆铁律（0 改表）

1. **新增 `projects.facade` 排期容器元数据安全查询 + 「空值继承 & 容器同界智能跟随」**：
   - 在 [projects/facade.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/projects/facade.py) 新增 `get_schedule_container_meta(db, *, tenant_id, project_id, sprint_id=None, milestone_id=None)`：返回目标迭代/里程碑的 `{ project_id, version_id, start_date, end_date }` 并强校验同项目归属；
   - 在 [requirements/api.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/work_items/requirements/api.py)、[tasks/api.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/work_items/tasks/api.py)（`create / update / batch_update`）及 [work_items/facade.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/work_items/facade.py) 的 `carryover_sprint_work_items` 中执行统一推导：
     - **首次绑容器**：仅补齐为空的 `version_id` 与 `planned_start / planned_end`；
     - **换绑 / 结转迭代（`old_sprint_id -> new_sprint_id`）防假逾期**：若未显式手传新日期，且原起止日为空**或原 `planned_end` 恰好等于旧迭代 `end_date`**（容器跟随态），自动顺延为新迭代起止日（`version_id` 同理跟随）；人工精调过的不等界子区间严格保留；子任务级联 `_cascade_sync_req_tasks` 同样遵守该保护。

2. **双入口套用模板同步初始化 `v1.0.0` 版本与智能排期 `Sprint 1` 迭代**：
   - 扩展 `ProjectCreate`、`ApplyTemplateRequest`（`init_default_containers: bool = False`，新建项目选非空白场景卡时前端默认传 `True`）及 [projects/service.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/projects/service.py) `apply_template_to_project`：
     - 若项目尚无未删除 `Version`，自动创建 `v1.0.0`（`初始首发版本`，发版日对齐末个节点结束日，带入模板 `default_checklist_json`）并将生成的阶段节点关联至该版本；
     - 若项目尚无未删除 `ProjectSprint` 且模式非 `kanban`，自动创建 `Sprint 1`（绑 `v1.0.0`，起止日优先对齐模板 `dev / submit_test` 研发节点区间，杜绝刚建项目就误报“迭代挤压测试窗口”）。

3. **概览简报 Redis 缓存实时失效闭环（消灭改单后切回概览数据延迟 5 分钟 Bug）**：
   - 在 `refresh_project_metrics_cache` 及 `notify_project_metrics_dirty` 刷新链路中主动 `redis_client.delete(f"proj:brief:{tenant_id}:{project_id}")`，确保任何工作项/节点流转后切回概览页，`facts` 与顶栏健康灯 **0 延迟 100% 一致**。

4. **版本级需求交付统计（兼容直绑与经迭代归属）、门禁体检与三段式 Release Notes**：
   - `work_items.facade.get_versions_requirement_summary` 批量统计 `version_id in version_ids` **或**（`version_id is None` 且所属迭代归属该版本）的需求（零 N+1）；
   - `GET /projects/{id}/versions` 与 `evaluate_version_release_gate` 附带 `requirement_metrics` 及「版本关联需求验收」检查项；`generate_version_release_notes` 输出 **`一、新特性与需求交付 (REQ) + 二、问题修复 (DTS) + 三、质量验收与已知风险`**。

5. **项目实时内生阻塞统一聚合**：
   - `work_items.facade.list_project_intrinsic_blockers` 一次性返回本项目未完成的 `is_blocked == True` 阻塞任务、未关 P0/P1 缺陷与待确认基线变更 CR，同源供给概览 `top_blockers` 与 `风险、文档与代码` Tab 顶部的实时内生阻塞带。

---

### 2.2 前端 11 个核心组件精细化改造规格（含 5 处源码契约修正）

#### 1. 项目列表与 5 秒极简新建向导 [ProjectList.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/projects/views/ProjectList.vue)
- **仅在 `!isEditing`（新建态）启用极简场景卡模式**（`isEditing` 编辑态完整保留项目状态、结束日及“超出锁定基线变更原因”必填校验，绝不误伤编辑能力）：
  - **项目编码防重名自动生成**：输入项目名称时，自动生成带短随机尾缀的唯一合法编码（如 `proj-1230-a7k`，用户一旦手动编辑过编码框即停止自动覆盖，彻底避开后端 `projects.py` 同租户 `code` 唯一性 `400` 报错）；
  - **合并「管理模式 + 项目模板」为 4 张直觉场景大卡**：
    1. `🚀 敏捷迭代研发（推荐）` → `scrum` + 默认绑定全流程/敏捷内置模板 + 默认勾选初始化 `v1.0.0 + Sprint 1`；
    2. `🏁 阶段节点管控` → `milestone` + 默认绑定阶段门禁模板 + 默认勾选初始化 `v1.0.0 + Sprint 1`；
    3. `📋 轻量日常看板` → `kanban` + 默认绑定轻量看板模板（仅可选建 `v1.0.0`，不建迭代）；
    4. `📄 空白项目` → 无预设节点，纯净起步；
  - **无损兼容团队自定义模板**：点选前 3 张场景卡时，卡片下方保留一行极轻量的 `阶段模板：[当前默认推荐模板 ▾]`（可一键切换同模式其他内置模板或团队「另存的自定义模板」`is_system=False`）；
  - **智能默认值 + 低频折叠**：开始日期默认今天、当前登录人默认填入 `PM`；编码微调、产品线、优先级、可见性、简介统一收进可展开的 `更多可选设置 ▾`，**真正必填仅剩「项目名称」1 个框**；
- 列表页项目 AI 抽屉同步注册 `notifyEntityPanelOpened(() => { aiDrawerOpen.value = false })` 防双抽屉重叠。

#### 2. 项目工作台外壳 [ProjectWorkspace.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/projects/views/ProjectWorkspace.vue)（原地抽屉 + 新项目 3 步起步条）
- **顶栏减噪与真联动**：移除 `[总览|研发|测试|管理]` 4 角色冗余开关；`仅看我的` 开关仅在 `plan / work_items / docs` 3 个支持过滤的 Tab 下显示并双向同步；AI 按钮定名为 **`项目 AI`** 并通过 `aiUiState` 与全局 `AiChatDrawer` 严格双向互斥；6 个一级 Tab 规范为 `概览`、`计划与迭代`、`工作项`、`版本与发布`、`风险、文档与代码`、`成员与设置`；
- **外壳层统一工作项快捷抽屉（任意 Tab 原地开单零迷路）**：在 `ProjectWorkspace.vue` 挂载按需懒加载的需求/任务/缺陷详情抽屉（支持父子单串跳栈），向 `ProjectOverviewTab`、`ProjectMasterGantt`、`ProjectDocsTab` 暴露 `@open-work-item="(type, id) => ..."` 事件——在概览待办、甘特图任务行、风险阻塞带点单据直接原地右侧滑出抽屉，改完关闭仍停留在当前 Tab；
- **新项目 1→2→3 傻瓜式起步引导条（0 培训上手）**：仅当项目处于活跃态且 `requirements.total === 0 && tasks.total === 0`（且未在 `localStorage` 点过关闭）时，顶部温和展示一行起步条：`👋 3 步开启项目：① [+ 录入首批需求] ➔ ② [拆任务并分派] ➔ ③ [⚡ 一键建测试计划]   [× 关闭引导]`，一旦产生首条需求/任务自动永久退隐。

#### 3. 项目概览 [ProjectOverviewTab.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/projects/components/ProjectOverviewTab.vue)
- **首屏 `<50ms` 秒开**：`loadAll(false)` 默认 `use_llm: false` 秒出最新确定性事实；
- **左栏单卡双态合一**：合并为 `[实时态势简报 | 项目周报归档 (N)]`，实时态右上角直供 **`📤 一键发项目周报（推飞书）`**（直接将当前简报秒填入发布弹窗免二次调 LLM，同时保留历史冻结快照与 `@提及` 评论）；
- **右栏「本项目我的待办」去空 + 原地开抽屉**：彻底隐藏 `0 条` 空灰盒，点击任务/缺陷/需求直接触发外壳 `@open-work-item` 原地滑出抽屉处理。

#### 4. 计划与迭代 [ProjectMasterGantt.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/projects/components/ProjectMasterGantt.vue)（工具栏 17 键砍半收纳 + 活跃冲刺直显）
- **工具栏极简砍半收纳（小屏一行绝不折行）**：
  - 主栏仅保留最高频项：`[三轨甘特 | 阶段流程图 | 开发迭代 (Sprint 2 进行中) | 人员负载]`（动态直显进行中冲刺名！）+ **`[仅看延期/风险]`（拆为独立布尔开关，可与顶栏 `仅看我的` 叠加生效！）** + `[日/周/月]` + `[今天]` + `[+ 新建节点]`；
  - 将低频的 `按三轨/按版本分组`、`季视图`、`全部展开/精简折叠`、`联动建测试计划`、`会议投屏全屏` 统一收纳进右侧干净的 **`显示与更多 ▾`** 下拉菜单，视觉压迫感立降一半且零功能丢失；
- **模式默认落点与 URL `view` 同步**：支持 `route.query.view`；无显式参数首次进入时，`milestone` 默认落 `阶段流程图`，`kanban` 项目若从概览进入工作项则默认看板、进计划页默认精简里程碑；
- **全模板外露 `⚡ 一键建测试计划`**：在左树与流程图卡片上，凡 `canCollaborate && !isFrozen && !m.bound_test?.instantiated` 且（`['qa_regression', 'freeze', 'submit_test'].includes(m.stage_type)` 或名称含 `测试/回归/验收`）直接外露按钮；开发轨任务行透出 `🚧 阻塞` 徽标且点击原地开任务抽屉。

#### 5. 迭代冲刺面板 [ProjectSprintsTab.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/projects/components/ProjectSprintsTab.vue)
- 新建 / 编辑迭代弹窗补齐 **「关联交付版本 (`version_id`)」** 下拉（默认预选首个未发布版本），迭代卡片头部展示 `📦 版本号` 胶囊；
- `Scope Creep 插单` 全面白话化为 **`中途新增`**；接入父级 `onlyMine` 过滤。

#### 6. 项目内工作项 [ProjectWorkItemsTab.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/projects/components/ProjectWorkItemsTab.vue)（多维表格级直改 + 连续快建 + 底部悬浮舱）
- **场景渐进式落点**：当 `project.management_mode === 'kanban'` 且 URL 未指定 `sub` 时，默认直接打开清爽的任务看板子视图；
- **多维表格级高频列行内单击即改**：需求表与任务表的 **状态、优先级、负责人、所属迭代、截止日**（含需求展开子任务行的**责任人**与**状态**）全部支持紧凑无边框点击即改（选迭代自动触发版本与空起止日继承）；
- **所见即所得连续回车快建**：工具栏新增 `版本 / 迭代` 聚焦筛选（同步监听 `route.query.version_id / sprint_id`）；行内快建框支持**连续敲 `Enter` 极速连录**，且当顶栏正筛选某 `版本` 或 `迭代` 时，新单**自动继承当前筛选的 `version_id` 与 `sprint_id`**（彻底消灭“在 Sprint 2 筛选下建完单刷新不见了”的反直觉问题）；
- **统一底部悬浮批量舱**：移除会导致表格上下跳动的旧顶部 `.batch-bar`，统一替换为平滑浮现的底部悬浮批量舱（支持批量改状态、优先级、版本、迭代、负责人）；
- **可视化预览微调拆任务**：支持勾选同步生成 1 条测试验证子任务，自动带入需求 `dev_owner / qa_owner` 并按需求总预估工时 `h` 智能均分预填。

#### 7. 任务与需求详情抽屉 [TaskDetailContent.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/work-items/tasks/components/TaskDetailContent.vue) & [RequirementDetailContent.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/work-items/requirements/components/RequirementDetailContent.vue)
- **抽屉顶栏「一键下一步」高亮主按钮**（可编辑态直出）：
  - `TaskDetailContent`：`todo`（待开始）直出 **`▶ 开始处理`**（若当前无责任人则顺手自动认领给当前登录人！）；`in_progress`（进行中）与 `in_review`（评审/联调）直出 **`✓ 标记完成`**；
  - `RequirementDetailContent`：按当前状态直出轻量主推进动作（如 `开发中` ➔ `转提测`、`提测中` ➔ `✓ 验收通过`），同时保留状态下拉自由跳步；
- **完成任务「零打字记工时」（源码契约修正：写 `wi_worklogs` 明细防覆盖！）**：
  - 当任务标记为 `已完成` 且 `actual_hours == 0 && estimate_hours > 0` 时，弹出非阻塞轻提示并附一键按钮 **`[按预估 Xh 记入实际耗时]`**；
  - **关键实现约束**：点击后直接调用现成 **`POST /api/v1/tasks/{task_id}/worklogs`**（`{ work_date: 今日, hours: estimate_hours, note: "按预估工时一键登记" }`），由后端生成标准工时明细并自动汇总 `actual_hours`（**严禁绕过 `wi_worklogs` 直接 `PUT actual_hours`，防止后续补记日志将工时覆盖清零！**）；
- **大小团队双模提测引导（0 改后端复用现成通知）**：
  - 当需求下研发子任务全部完成且父需求仍处 `开发中` 时，温和引导条并列提供两个一键动作：
    1. **`[直接转提测并通知测试]`**（适合日常敏捷快跑：调 `PUT /requirements/{id}` 设 `status='testing'`，直接触发后端 [requirements/api.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/work_items/requirements/api.py#L1581-L1594) 原生 `notify_wi_stakeholders` 自动通知 `qa_owner`）；
    2. **`[发起正式自测准入单]`**（适合需填构建包号与自测报告的大版本）；
- **排期字段即时回显联动**：右侧属性栏以「所属迭代 / 阶段节点」为主入口，下拉选中瞬间前端即刻联动回显关联版本与起止日；
- **需求直通「+ 编写用例 / ✨ AI 生成用例」（源码真实驼峰参数对齐）**：
  - 在 `RequirementDetailContent.vue` 关联测试区旁新增两个快捷入口（`test_management` 启用时显示）：
    1. **`+ 编写用例`**：精准跳转现网 [CaseList.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/test-management/views/cases/CaseList.vue#L768-L800) 原生支持的驼峰参数 **`/cases/list?projectId=${req.project_id || ''}&requirementId=${req.id}&quickCreate=1`**（现网直接自动切项目、弹出新建用例框并预绑当前需求！）；
    2. **`✨ AI 生成用例`**：跳转 **`/testing/ai-studio?tab=generate&requirementId=${req.id}`**，由 `AIGenerate.vue` 自动拉取需求正文与 DoD 验收标准预填入框。

#### 8. 全局需求池 & 全局任务中心 [RequirementList.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/work-items/requirements/views/RequirementList.vue) / [TaskList.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/work-items/tasks/views/TaskList.vue)
- **选项目动态滑出「版本 / 迭代」联动筛选**：未选具体项目时筛选栏保持极简；一旦选中具体 `project_id`，右侧平滑浮现该项目的 **`版本`** 与 **`迭代`** 下拉框（迭代首项提供 `未排迭代 (Backlog)` 对接后端现成 `unassigned_sprint=true`，进行中迭代醒目标注 `进行中`；切换或清空项目时同步重置已选版本与迭代防空表）；
- 全局需求池底部悬浮批量舱升级支持一步选择 `目标项目 + 目标版本 + 目标迭代` 完成立项排期；表格核心列同样对齐多维表格行内直改与连续回车快建。

#### 9. AI 用例生成页轻量预填承接 [AIGenerate.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/test-management/views/ai-gen/AIGenerate.vue)
- 在 `onMounted` 中补充 ~15 行 `route.query.requirementId` 检测逻辑：当携带 `requirementId` 进入时，自动切至 `inputMode = 'manual'`（需求文本模式），调用 `requirementApi.get(requirementId)` 将 **`[REQ编号] 需求标题 + 需求详细描述 + 验收标准 (DoD)`** 结构化拼装填入 `requirementText` 与 `manualDocName`，测试同学无需复制粘贴，落地直接点「开始生成」即可产出用例。

#### 10. 版本与发布 [ProjectReleasesTab.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/projects/components/ProjectReleasesTab.vue)
- 版本卡片指标行新增 **`交付需求：已验收 X / Y`** 胶囊（点击直达本项目 `工作项` Tab 对应版本需求过滤视图）；门禁体检抽屉展示关联需求验收概况，Release Notes 完整生成 `REQ + DTS + 门禁`。

#### 11. 风险·文档·代码 [ProjectDocsTab.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/projects/components/ProjectDocsTab.vue) & 成员与设置 [ProjectMembersSettingsTab.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/projects/components/ProjectMembersSettingsTab.vue)
- `ProjectDocsTab.vue`：标题与分类全面白话化为 **`风险与阻塞跟进`**，顶部新增**实时内生阻塞自动感知带**（点击阻塞任务/缺陷直接触发外壳 `@open-work-item` 原地开抽屉解阻），响应顶栏 `onlyMine`；
- `ProjectMembersSettingsTab.vue`：5 个分段收敛为 **`成员与可见性`、`质量门禁与自动化`、`项目治理与审计`** 3 组；7 条协同规则改为拨动开关即刻自动保存（防双保存按钮丢修改），非管理员优雅只读。

---

## 三、「一键生成 / 快捷推进」全场景分级准绳

| 分级 | 具体能力 | 合理性与边界规范 |
| :--- | :--- | :--- |
| **🟢 真刚需（重点强化）** | 1. 5 秒极简场景卡建项目（自动生成防冲突编码 + 同步建 `v1.0.0` 与 `Sprint 1`）<br/>2. 需求可视化预览拆研/测子任务（均分工时 `h` + 自动带入负责人）<br/>3. 阶段节点行内 `⚡ 一键建测试计划`（全模板与协作成员可用）<br/>4. 抽屉顶栏 `▶ 开始处理（自动认领）` / `✓ 标记完成` + 一键写 `worklog` 补工时<br/>5. 需求详情直通 `+ 编写用例（自动弹窗预绑）` / `✨ AI 生成用例（自动预填正文）`<br/>6. 版本一键生成完整 Release Notes（含 `REQ` + `DTS` + 门禁） | **高频省力、输入确定**：消除跨菜单复制粘贴与机械重复填表，人工一键确认即闭环 |
| **🟡 轻量辅助（温和不打扰）** | 7. 实时态势简报秒填 `📤 一键发项目周报（推飞书）`<br/>8. 研发子任务全完时温和提供 `[直接转提测并通知测试]` / `[发起正式自测单]` 双选项<br/>9. 新项目空状态顶部 `1→2→3` 起步引导条（有数据自动消失） | **零强迫、零等待**：不强制拦截跳步，不静默黑盒乱改状态，首屏 `<50ms` 秒开 |
| **🔴 伪需求（坚决不做）** | ❌ 一句话 AI 全自动盲排全项目工期与指派<br/>❌ 前置延期静默顺延正式发版死线<br/>❌ 强制普通修改必须走 CR 变更审批流 | **拒绝流程绑架与黑盒脏数据**：保持飞书式轻盈直觉，把管控留给真正需要的大版本卡点 |

---

## 四、演进终态对比与实施验收红线

| 对比维度 | 改造前现网状态 | v2.0 初版方案 | **v2.3 对标飞书零门槛终审版（唯一施工基线）** |
| :--- | :--- | :--- | :--- |
| **认知与学习门槛** | 满屏 `Scope Creep / RAID / DAG / 实例化 / Weekly Pulse` 黑话；建项目填 12 个框；空项目不知点哪 | 未做术语白话化、新建弹窗未减负、无冷启动引导 | **全界面口语白话化 +「名称+4张场景卡」5秒建项目（兼容自定义模板）+ 新项目 3 步起步条 + 自由跳步零流程绑架** |
| **日常高频操作手感** | 改负责人/迭代要反复开抽屉；筛选下建单刷新消失；顶部批量栏顶跳表格；跨 Tab 点单跳页迷路 | 仅升级了立项与拆任务弹窗 | **飞书多维表格级 5 列行内直改 + 连续回车所见即所得快建 + 底部悬浮批量舱 + 全工作台任意角落原地滑出抽屉 + 顶栏一键开始/完成/写 worklog** |
| **计划、甘特与迭代定位** | 甘特工具栏 17 个按钮拥挤折行；迭代 UI 绑不了版本；换迭代后标红假逾期 | 漏了 `ProjectSprintsTab` 绑版本与工具栏收纳 | **工具栏砍半收纳进 `显示与更多 ▾`（风险与仅看我的可叠加）+ 分段直显 `开发迭代 (S2 进行中)` + 迭代绑版本 + 选迭代前端即时回显 & 结转顺延** |
| **研-测-发版贯通度** | 需求跳用例库/AI生用例靠手抄；概览 5 分钟脏缓存；版本缺需求验收与 `REQ` 说明 | 未打通用例直通，未修简报脏缓存与存量迭代需求统计 | **需求一键直通建用例（驼峰参数自动弹窗预绑）& AI 生用例（自动预填正文）+ 简报缓存实时失效 `<50ms` 秒开 + 双模提测 + 完整 `REQ+DTS` 发版闭环** |

### 实施与验证红线
1. **严守跨模块边界**：`projects` 与 `work_items` 之间仅通过各自 `facade.py` 通信，零跨模块私有 ORM 直连（通过 `test_v91 / test_v92` AST 单测守卫）。
2. **保护持久化演示数据**：严禁删除或破坏演示项目 `demo-nebula-v3`（`0243107d-9b1e-4c59-b7b8-4494ec4ea885`）、`demo-tianshu-v22`（`7b5ff33a-750c-402a-85d8-50431d14e977`）及公共池演示需求；临时自测数据验证后全部清理。
3. **全量构建与自动化回归**：前端 `npx vue-tsc -b && vite build` 零错误通过，后端单测 + 排期继承/换绑顺延/工时 `worklogs` 累加/版本需求汇总/简报缓存实时失效回归验证 + `seed_and_verify_pm_e2e_demo.py --http-only` 全绿通过。
