# NovaDev 测试管理模块整体重构与体验优化方案（v2.6 最终实施蓝本）

> **文档定位**：面向 NovaDev 研测产一体化平台的「测试管理域（`test_management`）」整体重构与体验升级最终实施蓝本  
> **版本演进说明（v1.0 → v2.0 → v2.1 → v2.2 → v2.3 → v2.4 → v2.5 → v2.6）**：
> 1. **彻底去“照搬化”，立足 NovaDev 原生一体架构**：全面基于 NovaDev 单库模块化架构（`work_items` / `api_testing` / `ui_testing` / `specialized_testing` / `projects` / `ai_platform` / `notification_center` / 预留 `knowledge`）原生设计，吸收飞书项目、PingCode、MeterSphere、TestRail、Jira Xray 的高价值交互；
> 2. **「测试概览」推倒重构**：重构为「角色自适应的 QA / DEV / PM 行动指挥台（我的行动队列 + 活跃版本质量雷达 + 覆盖与资产健康洞察）」，接口按 3 层拆分懒加载；
> 3. **「测试计划 / 轮次」与现有「测试套件」深度融合整改**：平滑演进现有 `execution_suites` / `suite_cases` / `case_execution_records`，消灭新旧双表割裂；
> 4. **「测试报告」升级为 NovaDev 原生「发布质量决策中心」**：同一冻结快照提供「放行决策 / 研测追溯 / 脱敏外链」3 种受众视角 + 按端分栏质量门禁 + 四维融合 + AI 风险分级与预留知识库归档；
> 5. **v2.1 源码实查硬伤全量修补**：补齐 `case_id` 外键 `ON DELETE SET NULL` + 用例软删除（保快照不级联丢失）、`ExecutionSuite.suite_cases` 改 `lazy="select"` + SQL 聚合（防列表 OOM）、补齐 `/login?redirect=` 安全回跳、修正专项测试路径 `/api-test/specialized-test` 与 Pydantic Schema 可空约束、对齐最新迁移基线 `v85_prompt_tenant_id`、补齐完整 RBAC 权限矩阵（含开发组自测免 403 策略）、补齐跨模块 Facade/Event 契约缺口与外链密码 bcrypt + Redis 限流、拆分 Phase 1A/1B 落地节奏；
> 6. **v2.2/v2.3 三端实战、测试侧设备管理 & AI 执行闭环定型**：
>    - **测试设备管理归位测试管理侧（`/testing/devices`，独立于系统设置权限）**：新增轻量设备台账 `tm_test_devices` 与 `case:device:*` 权限（QA 默认全员开放，不依赖系统设置管理员权限），支持「从测试可见执行机一键扫描发现真机」与「手工登记线下测试真机台账」双模式 + 真机排他锁 + 一键强释异常锁；
>    - **Web / Android / iOS 三端差异化**：用例多端复用（`platforms`）、开发自测结构化提测包/环境交付（`delivery_artifact_json`）自动继承进轮次、同计划下三端轮次并行异步推进（Web 发版即测、Android/iOS 等包即测）、报告按端独立放行结论；
>    - **专注执行台升级（计划下钻三合一工作台 + 内嵌 Claude 会话实时管控条）**：明确专注执行台是从「测试计划与套件」下钻的工作台（非独立一级菜单），顶部封装 `SuiteClaudeControlBar.vue`（复用 `ClaudeAttentionBar` 状态条 + 审批/强停/插话控件），支持**原地审批待确认命令、卡死/跑偏一键强停并联动释放真机锁、进程异常/超时重建 CLI 恢复并断点续跑、临时插话与侧滑围观**；
>    - **单轮次直派 Claude + AI 智能建轮次**：实装 MCP 工具 `record_ai_test_result`（替换空壳）与 `get_suite_cases_for_ai` / `upload_test_evidence` / `draft_create_test_round`；强制 AI 先分拣「能跑 / 不可跑转人工（`unrunnable` + 原因）」；支持按 Git Diff 精准圈选测试轮、缺陷修复自动建议回归轮与全链路 AI 提效；
>    - **工程收口细则**：`execution_suites` 统一状态机（`waiting_build/pending/in_progress/closed`）与 `closed` 结轮不可篡改锁（仅负责人 Reopen 留痕）、统一 `CaseStepsCodec` 保障 `steps_json` 与旧 HTML 字段单一真源同步；
> 7. **v2.4 源码终审硬冲突清零 & 高频体验精修（最终实施蓝本）**：
>    - **清零 5 类源码硬冲突**：① 解决 `DomainRegistry` `entity_type="test_plan"` 与 `api_testing` 撞名（`SUITE_PROVIDER` 迁回 `test_management`，手工计划注册为 `tm_plan`）；② 统一真机 Redis 排他锁为物理维度 `lock:device:uid:{tenant_id}:{platform}:{device_uid}`，与现网 `ui_devices`（`/ui-test/devices`）跨模块互斥互通，`tm_test_devices.device_uid` 改部分唯一索引支持软删重登；③ 明确 `SuiteClaudeControlBar.vue` 的 Owner/协作者分级权限（避免非 Owner 吃 403）与专有强停接口 `POST /tm/suites/{id}/ai-stop` + 四重释锁兜底，派发预检补齐 `AIUserHostMapping` 活跃校验与 iOS WDA 半自动降级，Host Agent `devices.list` 兼容 `unknown_action` 降级；④ 修正残留状态判断 `!= 'completed'` → `!= 'closed'` 与文档路径笔误；
>    - **补齐核心逻辑与交互闭环**：`test_cases` 补 `review_comment`/`reviewed_by_id`/`reviewed_at`、取消冗余 `draft` 状态并一次性回填老「已评审」与文本模块；质量门禁收口 `config_center` 单一真源并暴露 `get_version_test_gate_metrics` 供 `projects` 消费；多缺陷全部修复才触发 `needs_retest` + 复测通过 Toast 一键顺手关缺陷；补齐概览 QA/DEV/PM 角色自适应、`/testing/plans` 双 Tab + 建计划连建第 1 轮、RFC-4180 TSV 多行飞书粘贴、关联自动化选环境重跑（参考徽标不静默覆写人工结论）、AI 工坊精简 4 Tab + 需求树右键生成用例，并将 8 个阶段收敛为 **M1 ~ M4 四个可独立上线里程碑**；
8. **v2.5 跨平台精华吸收（对照最新 `ai-work-testing` + 飞书多维表格择优融合，零重壳负担）**：
   - **AI 复核 4 级风险分桶**：待复核队列自动按 `conflict > failed > evidence_missing > normal` 分桶，重点抓 **AI 标通过却无截图/日志证据（`evidence_missing`）** 专防口头通过幻觉，`normal` 支持一键批量签收；
   - **`ai_dispatch_generation` 代次防护（防僵尸回包）**：`execution_suites` 新增自增整型 `ai_dispatch_generation`，派发与 `ai-stop` 均 `+1`，MCP `record_ai_test_result` 校验代次不匹配直接丢弃，10 行代码彻底消灭强停后延迟回包覆写新任务结果；
   - **两轮次精准 Diff 对比**：新增只读接口 `GET /tm/suites/{id}/compare`，逐条输出 `regression（新增回归置顶标红）/ fixed / new / removed / changed / snapshot_changed / incomparable`，一眼揪出哪几条本来通过的功能被改崩；
   - **动态回归用例集（兼飞书分组/保存视图）+ 远程 ADB `connection_uri`**：用例库支持按适用端/优先级/评审状态一键分组（Group By）并将高频条件存为动态/静态回归集（`tm_case_sets`）供选例器 1 秒整集入轮；`tm_test_devices` 增加可选 `connection_uri`（支持局域网远程 `adb_server` 如 `172.16.x.x:5037` 或 WDA 地址，免每台手机宿主装 Host Agent）；补齐迁移时老 `status='draft'` 一并归位 `active`。
9. **v2.6 易用性与闭环防呆补遗（AI 不能执行转人工复测 + 6 项高频顺手细节）**：
   - **AI 不可执行项（`unrunnable`）强制流转人工复测**：AI 标记为 `unrunnable`（及原因，如缺少物理外设、需人工视觉判定、权限/环境阻塞）的用例**禁止直接视为完成或静默跳过**，必须自动归入 **「待人工复测 / 待人工接管」** 队列并亮红点角标（同步计入测试概览 `action-queue` 与执行台筛选胶囊），由人工接管执行并给出最终结论后才算闭环；
   - **`evidence_missing` 风险分桶顺手动作**：复核人查看无证据通过项时，右侧直接提供 3 个明确动作——**「打回补跑 / 要求补证据」**、**「原地上传截图」**、**「豁免通过（必填简短原因）」**，避免只拦不放卡死在队列；
   - **两轮次 Diff 默认基准 + 一键动作**：打开 `GET /tm/suites/{id}/compare` 默认自动选中**同计划、同端的上一轮**作基准；`regression`（本来通过、这轮改崩）置顶标红后，行尾直给 **「提缺陷」**、顶部直给 **「基于回归/失败项建复测轮」**；
   - **动态回归用例集（`tm_case_sets`）先看数再入轮**：`CasePickerModal` 选中动态集时实时预览 **“命中 X 条，已自动跳过 Y 条废弃/不适用端用例”**，防入轮才发现空轮或漏例；
   - **`ai_dispatch_generation` 拦截可感知提示**：强停后丢弃旧代次僵尸回包时记轻量计数，在 `SuiteClaudeControlBar` 或执行记录里提示 **“已忽略强停前迟到的 N 条 AI 回包”**，避免排查误以为写丢；
   - **`connection_uri` 一键测试连接 + 校验**：设备表单与列表新增 **「测试连接」** 按钮即时反馈在线/超时原因，后端补协议与内网/白名单校验防 SSRF；
   - **专注执行台结轮前轻体检**：点击结轮时弹窗提示 **“仍有 X 条失败未关联缺陷 / Y 条 AI 不可执行待人工复测 / Z 条 AI 结果待复核”**，支持一键跳转处理或主管强行结轮留痕。

---

## 一、现状深度诊断（对照 NovaDev 真实源码查出的痛点与硬 Bug）

### 1.1 现状盘点（后端 16 文件 + 前端 11 页面，约 1.26 万行）
- **导航严重割裂**：左侧菜单被硬拆为 `AI测试用例生成`（5 个入口：文档管理、用例生成、生成记录、用例评审、评审记录）与 `测试用例库`（3 个入口：[CaseList.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/test-management/views/cases/CaseList.vue)、[TestSuites.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/test-management/views/cases/TestSuites.vue)、[CaseExecutions.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/test-management/views/cases/CaseExecutions.vue)），且 `专项测试` 归属尚未收口至测试管理域。

### 1.2 源码实查暴露的 7 处硬 Bug 与架构错位（整改前必须止血）
1. **模块归属互换错位**：
   - [execution_suites.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/api_testing/api/execution_suites.py)（表 `execution_suites` / `suite_cases` / `case_execution_records`）实际是**测试管理域的手工测试套件与执行记录**，却误放在 `api_testing` 模块下；
   - [test_suites.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/test_management/api/test_suites.py)（表 `test_suites`，`suite_type=api/ui/load`）实际是**自动化测试场景容器**，却误放在 `test_management` 下；同时 [test_management/facade.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/test_management/facade.py#L36-L43) 统计 `suite_count` 查的也是 `TestSuite` 而非 `ExecutionSuite`。一旦关闭 `api_testing`，手工测试套件会直接 404。
2. **通过率公式严重失真**：
   - [execution_suite.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/models/execution_suite.py#L181-L183) 与 `execution_suites.py#L574` 均将 `pass_rate = (total - not_executed) / total * 100`——把**执行率**算成了**通过率**，即使 10 条用例全失败/阻塞，界面仍显示 `100%` 通过率。
3. **重跑套件直接抹除历史 + 删除用例级联清空历史**：
   - `execution_suites.py` 中 `POST /{suite_id}/execute` 直接将所有 `suite_cases.execution_status` 重置为 `not_executed`，上一轮执行结果瞬间蒸发；
   - [suite_case.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/models/suite_case.py#L64-L70) 与 [case_execution.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/models/case_execution.py#L67-L73) 的 `case_id` 均为 **`nullable=False` + `ON DELETE CASCADE`**，而 [test_cases.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/test_management/api/test_cases.py#L434-L448) 执行的是**物理硬删**——删一条用例会把历史轮次与执行流水全部级联清空！
4. **列表性能隐患与并发撞号隐患**：
   - [execution_suite.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/models/execution_suite.py#L144-L148) 的 `suite_cases` 为 **`lazy="selectin"`**，列表查 50 个套件会自动把全部套件下所有 `suite_cases` 一次性拉入内存，加上快照 JSON 后会直接引发列表慢查询/OOM；
   - `execution_suites.py#L57-L60` 生成 `suite_id` 采用 `MAX(suite_id)+1` 且字段有唯一索引，并发建套件会撞 `UniqueViolation`。
5. **执行结果页半失效**：
   - [CaseExecutions.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/test-management/views/cases/CaseExecutions.vue#L44-L47) 将分页对象 `{items, total}` 当数组读取 `res.length`，且依赖全局 `projectStore.currentProjectId` 却缺少页内项目切换器，页面频繁空白。
6. **租户隔离、RBAC 裸奔与模型/Schema 硬冲突**：
   - [test_cases.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/test_management/api/test_cases.py) 与 `execution_suites.py` 多处缺少 `tenant_id == current_user.tenant_id`、`is_deleted == False` 过滤，且全部路由均缺少 RBAC `check_permission` 校验（`/export/template` 甚至无登录鉴权）；
   - [test_case.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/models/test_case.py#L130-L142) 存在重复定义的 `case_type`，[schemas/test_case.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/schemas/test_case.py#L69-L70) 存在重复定义的 `status`；
   - [case_config.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/models/case_config.py) 中 `CaseModuleConfig.project_id` 为 `NOT NULL`，[schemas/execution_suite.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/schemas/execution_suite.py#L23) 的 `ExecutionSuiteCreate/Response.project_id` 与 [schemas/test_case.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/schemas/test_case.py#L28) 的 `TestCaseCreate.document_id`、`GET /configs/modules` 均把 `project_id` / `document_id` 写死必填，与「`project_id` 可空自治、无需求文档可极速补例」直接冲突。
7. **状态枚举三处割裂**：
   - `suite_cases` 使用 `not_executed/executed/failed/blocked/next_version/skipped`，`case_execution_records` 使用 `pass/fail/blocked/skip`，前端过滤器又用 `passed/failed/skipped`，导致统计与筛选多处错位。

### 1.3 体验与闭环短板（为什么团队觉得“不够好用”）
- **缺行动聚合**：没有一个让测试/开发一早打开就知道“今天待我执行哪几条、哪个缺陷修好了等我复测、哪个提测单等我验收”的入口；
- **缺高效写用例与评用例工具**：左侧无模块树、编辑靠弹窗、不支持像飞书表格一样行内快录或粘贴多行、评审只能逐条点开弹窗改状态；
- **缺计划与轮次协同**：现有测试套件缺乏“计划统筹、入轮快照冻结、逐步骤打标、一键拉失败项建复测轮、测试员负载均衡、失败一键拉起缺陷单并自动接收修复通知”的完整手感；
- **缺提测自测门禁与原生发布质量报告**：开发提测无清单无留痕；发版前缺少综合手工+自测+自动化+缺陷+代码的决策级质量报告与 AI 风险研判。

---

## 二、多平台对标提炼与 NovaDev 原生差异化定位

本方案不照搬任何单一外部工具，而是横向吸收 **飞书项目、PingCode、MeterSphere、TestRail、Jira Xray** 的交互精髓，全部落地到 NovaDev 的**单库一体 + AI 中台**原生骨架上：

| 平台来源 | 吸收的高价值体验（✅ 融入本方案） | 坚决摒弃的包袱（❌ 不抄） |
|---|---|---|
| **飞书项目 / 飞书多维表格** | 表格行内回车快录、`Ctrl+V` 多行直接粘贴成用例；高对比度状态胶囊与轻弹窗交互；飞书 1v1 卡片直达待办 | 过度自由导致的无结构失控（测试管理仍需严谨的快照与覆盖追溯） |
| **PingCode / TestRail** | **沉浸式「连续评审模式」**（`A` 通过 / `R` 驳回写原因自动跳下一条）；**轮次内测试员负载条与一键均分**；分步执行（Step-by-step ✓/✗）；分屏专注执行台 + 键盘快捷键 | 割裂的跨系统 Bug 外链（需要手工粘贴外部 Jira URL） |
| **MeterSphere** | **在线脑图视图（MindMap 列表/脑图一键双切 + 投屏评审）**；手工用例与接口/UI 自动化用例关联（`automated_by`） | 过重的微服务拆分与复杂配置向导 |
| **Jira Xray** | **需求覆盖率红标预警**（一眼识别 0 用例“裸奔需求”）；**发布质量门禁（Quality Gate）**；可选多端兼容执行矩阵（`用例 × 端型`） | 极陡峭的 JQL 学习门槛与迟缓的页面加载 |
| **NovaDev 独有原生护城河** | ① **单库零同步闭环**：执行失败一键弹出 `DefectQuickCreateModal` 写 `work_item_links`，开发修复缺陷后通过 `DefectStatusChangedEvent` 自动通知测试并在执行台点亮「缺陷已修·待复测」；<br>② **套件直接演进为轮次**：改造现有 `execution_suites` 表而非废弃重建，存量数据零迁移成本；<br>③ **四维融合发布报告 + AI 中台 + 知识库沉淀**：手工轮次 + 开发自测 + 接口/UI/专项自动化 + 缺陷/Git Commit 追溯同库直出，AI 风险分级后一键推飞书群并归档知识库。 | — |

---

## 三、目标信息架构与统一导航（严格对齐全平台 v2.3 架构决议）

将原「AI测试用例生成（5 项）」与「测试用例库（3 项）」合并收口为统一的 **「测试管理」** 一级菜单，在测试侧原生内置 **「测试设备」** 入口（彻底摆脱系统设置管理员权限限制），并按全平台模块化架构 v2.3 决议恢复 **「专项测试」** 作为条件子菜单（共 **8 个清晰子入口**，所有老 URL 路由 100% 保留兼容）：

```text
测试管理（test_management 模块开关统一守卫）
├── 🎯 测试概览           /testing/overview        # 角色驱动的 QA 行动指挥台（我的行动队列 + 版本交付雷达 + 覆盖洞察）
├── 📚 用例库             /cases/list              # 模块树/需求树双视角 + 行内快录/飞书粘贴 + 分屏抽屉 + 连续评审 + 列表/脑图(XMind)双切
├── 📋 测试计划与套件     /testing/plans           # 统筹「测试计划 → 多轮次套件」与「独立轻量执行套件」（基于 execution_suites 统一演进）
│                         ├── /testing/plans/:id   # 计划详情（三端轮次并行 + 关联自测 + 缺陷闭环 + 一键出报告）
│                         └── /testing/suites/:id  # 【下钻工作台，非独立菜单】专注分屏执行台（人工打标 + AI 覆盖看板 + Claude 会话实时管控条）
├── 📱 测试设备           /testing/devices         # 测试侧自有设备管理（QA 全员可见可管，不放系统设置！支持宿主机一键发现 + 手工登记台账 + 真机占用锁管理）
├── 🛠️ 开发自测           /testing/self-tests      # 提测自测门禁清单（三端提测交付物 + 挑 P0 用例/手写/AI Checklist + 验收自动继承进轮次）
│                         /testing/self-tests/:id
├── 📑 质量报告           /testing/reports         # NovaDev 原生发布质量决策中心（3 视角快照 + 按端分栏门禁 + AI 研判 + 脱敏分享 + 知识库归档）
│                         /testing/reports/:id
│                         /share/report/:token     # 受控只读脱敏分享页（有效期 + bcrypt 密码 + 限流 + 一键撤销）
├── ✨ AI 用例工坊        /testing/ai-studio       # 单页 4 Tab 精简收拢：AI 用例生成 | AI 用例评审 | 需求文档 | 任务历史（生成/评审记录双切）
│                                                  # （原 /ai/documents、/ai/generate、/ai/review、/ai/generation-tasks、/ai/review-tasks 全部老 URL 100% 保留直达）
└── 🧪 专项测试           /api-test/specialized-test  # 条件展示：仅当 isModuleEnabled('specialized_testing') 为 true 时渲染（100% 保留现网 URL，对齐 v2.3 决议 A）
```

> **零割裂兼容设计**：原 `/cases/suites` 与 `/cases/executions` 不再作为“废弃归档”，而是直接合并入统一的「测试计划与套件」体系（旧链接自动重定向/直达对应套件执行台，历史数据 100% 保留并可直接发起第 2 轮复测或归入测试计划）。

---

## 四、核心功能与交互体验详细设计

### 4.1 测试概览重构（`/testing/overview`）—— 角色驱动的 QA 行动指挥台

> **为什么重做 v1.0 的概览？** 传统的“总用例数 / 总计划数 / 饼图墙”没有任何行动指引，团队一周后就不会再点开。NovaDev 的测试概览定位于 **“测试与开发每天上班第一个点开的行动台”**，按 **行动优先级自上而下分 3 层**：

#### 顶栏全局上下文条、角色自适应重排与接口分层性能设计
- 支持一键切换视角：**`全部可见项目`（默认全局聚合） / `指定项目` / `指定版本`**，并记住用户上次选择；右侧提供 3 个高频快捷入口：`+ 极速新建用例`、`+ 新建测试计划/套件`、`+ 发起开发自测`；
- **角色自适应首屏布局（按登录用户主角色自动重排，支持手动切换视角）**：
  - **测试角色（QA，默认）**：Layer 1 四大行动卡（待复测 / 待执行 / 待验收自测 / 待评审）→ Layer 2 活跃版本交付雷达 → Layer 3 覆盖与健康洞察；
  - **开发角色（DEV）**：首屏自动聚焦「待我填写/被打回的自测单」+「测试轮次中发现并指派给我的未关闭缺陷（经 `work_items.facade` 拉取）」，隐藏无关的 QA 评审队列；
  - **项目经理 / 产品 / 管理层（PM）**：自动将 **Layer 2 活跃版本质量交付雷达** 置顶首屏，行动队列默认折叠，3 秒看清各版本放行健康灯；
- **后端拆 3 个独立轻量接口防慢查询**：`/tm/overview/action-queue`（首屏优先秒出 Layer 1）、`/tm/overview/delivery-radar`（Layer 2 版本雷达）、`/tm/overview/insights`（Layer 3 折叠区按需懒加载），杜绝单接口跨 6 张表串行拖慢首屏。

#### Layer 1：我的行动队列（My Action Queue，首屏核心区）
横向 4 张高辨识度行动卡（带实时红点角标，为 0 时柔和置灰；每张卡下方直接列出最紧急的 Top 3 条目，点击直达对应工作台并预置筛选条件）：
1. **🔥 缺陷已修 · 待我复测（最高优先级，红标提醒）**
   - 数据来源：由 `DefectStatusChangedEvent` 驱动——凡是本人在测试执行中提报/关联的缺陷，开发已流转至「已完成 / 待验证」，但对应 `suite_cases` 仍停留在 `fail`/`blocked` 的条目自动浮上此处；
   - 点击直达：直接打开对应轮次的专注执行工作台并锁定筛选胶囊 `待复测`，一步完成回归验证 + 联动关闭缺陷！
2. **▶️ 待我执行的用例**
   - 汇总所有进行中测试轮次/独立套件里 `assignee_id == me` 且 `execution_status == not_executed` 的待测任务，按计划截止日升序排列；
   - 点击直达专注执行台（自动过滤 `指派给我 + 未执行`）。
3. **🛠️ 开发自测待办（按用户角色自适应切换）**
   - **开发视角**：「待我填写的自测单」（`pending` / `in_progress` / `rejected` 被打回优先置顶）；
   - **测试视角**：「已提测 · 待我验收的自测单」（`submitted` 状态）；兼任角色则合并分组显示。
4. **🧐 待我评审的用例**
   - 按模块/需求聚合当前 `review_status == pending` 的用例数量；
   - 点击「开始连续评审」直接拉起 **沉浸式连续评审模式**，5 分钟批完 50 条用例。

#### Layer 2：活跃版本质量交付雷达（Active Delivery Radar）
面向测试负责人、项目经理与研发 TL，以 **卡片矩阵（每张卡代表一个进行中的测试计划 / 活跃独立套件）** 一眼看穿版本能不能发：
- **发布健康红黄绿灯（🟢 正常 / 🟡 风险预警 / 🔴 阻塞）**：自动依据「是否逾期 + 是否有未闭环 P0/P1 缺陷 + 开发自测是否未通过 + 真实通过率是否达标」综合判定；
- **四维紧凑指标条**：
  - 手工测试进度条：清晰并列展示 **`执行率 XX%`** 与 **`真实通过率 YY%`**（彻底杜绝混淆），标出 `失败 N / 阻塞 M`；
  - 开发自测徽标：`自测已验收` / `自测中 8/12` / `打回 1 次` / `未关联`；
  - 自动化健康徽标（按 `isModuleEnabled` 动态展示）：`接口回归 98.5%` / `UI 视觉 100%`；
  - 缺陷闭环徽标：`遗留 P0: 0 · P1: 2`（点击直跳该计划关联的未关闭缺陷列表）；
- **卡片快捷操作**：`进入执行台` | `建复测轮` | `一键出质量报告`。

#### Layer 3：质量覆盖与测试资产健康（Quality & Asset Insights，可折叠下半区）
解决“测试做了很多，但不知道哪里漏测、用例库是不是烂掉了”的盲区：
1. **需求用例覆盖率缺口**：列出近期需求文档中 **0 用例覆盖（“裸奔需求”）** 或覆盖不足的需求，提供一键「去 AI 生成用例 / 手动补例」按钮；
2. **自动化转化率**：统计核心 P0/P1 手工用例中已关联 `automated_by`（接口/UI 自动化场景）的比例，直观衡量回归提效空间；
3. **用例库健康度**：待评审积压、已废弃占比、近 30 天新增与缺陷反哺（`source_defect_id IS NOT NULL`）沉淀趋势；
4. **近期已发布质量报告**：最近 5 份 `published` 报告的放行结论徽章与一键查阅/复制分享链接入口。

---

### 4.2 用例库重构（`/cases/list`）—— 极速录入 + 沉浸评审 + 双向闭环

1. **顶部项目切换（支持「全部 / 公共用例 / 指定项目」）+ 左侧双视角目录树**：
   - **视角 A：功能模块树（默认）**——基于现有 `case_module_configs` 表（放开 `project_id` 为 `NULL` 以支持公共/跨项目基础用例树！），支持右键增删改子模块、拖拽排序、PostgreSQL CTE 递归统计含子模块用例数，内置「全部用例」「未分类」虚拟节点；**移动/编辑父节点时强制执行「同租户同项目域校验 + 祖先链环路检测」**，杜绝父子环路导致 CTE 递归死循环；迁移时自动按存量 `test_cases.module` 文本建一级模块并回填 `module_id`（此后 `module_id` 为唯一真源，`module` 为自动同步展示缓存）；
   - **视角 B：需求文档树**——完整保留现有 `requirement_documents` 文件夹/文档树、上传解析及需求关联，同时在每个需求节点旁展示「用例覆盖数」徽标，并支持**右键需求节点直达「✨ AI 生成用例」**（自动带入该需求文档并跳转 AI 用例工坊，零切屏断层）。
   - **软删除规范**：`DELETE /test-cases/{id}` 与 `/batch/delete` 全部从物理硬删改为软删除（`is_deleted=True, deleted_at=now()`），既支持误删可追溯，又保障历史轮次快照永不丢失。
2. **极速写用例（吸收飞书表格/多维表格精华）**：
   - **解除强绑需求文档限制**：`document_id` 彻底可选，无需求文档时使用原子递增编号 `TC-00001`；
   - **表格底部行内极速录入**：支持在列表底部直接输入标题 → 回车连续新建下一条（自动继承当前选中项目与模块）；
   - **Excel / 飞书表格 `Ctrl+V` 多行粘贴快录**：选中表格区域直接按 `Ctrl+V`，前端采用 **RFC-4180 TSV 状态机解析器**（正确处理带双引号的单元格内多行换行，绝不把 1 条飞书用例误拆成 3 行），自动按步骤编号换行切分生成结构化 `steps_json` 并弹出极简预览确认条，一键批量落库（极大降低测试从飞书迁移的门槛！）；
   - **飞书多维表格式分组（Group By）& 动态回归用例集（`tm_case_sets`）**：用例库支持一键按 **适用端（Web/Android/iOS）/ 优先级 / 评审状态** 分组折叠查看；当前高频筛选组合（如「核心模块 P0 + 缺陷反哺用例」）可一键保存为 **动态回归集（`kind='filter'`，每次建轮次按最新用例库实时解析）** 或 **静态快照集（`kind='snapshot'`）**，供新建测试轮次/自测单 1 秒整集选入，彻底告别每次发版手工重勾上百条用例；
   - 保留并增强既有 Excel & XMind 批量导入导出。
3. **结构化分步用例模型与多端复用（向下 100% 兼容旧富文本）**：
   - **跨端复用标签（`platforms: JSONB`）**：每条用例支持多选适用端（`["web"]` / `["android", "ios"]` / `["web", "android", "ios"]` / `["api"]`），通用业务主流程写 1 条即可跨三端复用，端专属交互差异（如 iOS 侧滑返回/系统权限、Android 物理返回键）单独勾选对应端；用例库与选例器均支持按端一键筛选；
   - 新增 `steps_json`（格式：`[{"step_no": 1, "action": "...", "expected": "..."}]`），新编辑与执行默认使用清晰的分步表单（支持拖拽排序、每步内联粘贴截图）；
   - **单一真源同步器（`CaseStepsCodec`）**：后端统一收口读写转换器——无论通过表单、飞书粘贴、AI 生成还是导入写入 `steps_json`，都自动派生可读纯文本/HTML 同步回填 `steps` 与 `expected_result`；历史仅含 HTML 的老用例无缝降级展示，确保全系统导入、导出、搜索与快照永远口径一致。
4. **分屏详情抽屉（`CaseDetailDrawer.vue`，沿用缺陷重构 v3.1 的 60fps 体验）**：
   - 列表点击行滑出 58% 分屏抽屉，支持 `← 上一条 / 下一条 →`（`J` / `K` 切条，递增 `requestSeq` 防快速连按串单，URL 同步 `?caseId=`）；
   - **精简无冗余状态模型**：取消容易造成理解负担的冗余 `draft` 状态，用例生命周期收口为 `active（有效）/ deprecated（已废弃）`，新建用例默认 `status='active'` + `review_status='pending'`，列表与抽屉头部融合展示 **1 个直觉状态徽章**（`待评审` / `已通过` / `已驳回` / `已废弃`）；若用例处于 `rejected`，抽屉顶部直接高亮展示驳回原因（`review_comment`）与评审人，作者修改保存后自动重置 `review_status='pending'` 进入复审；
   - 右侧属性栏点击即改（模块、优先级、用例类型、适用端、生命周期、评审状态、适用版本、标签）；
   - 下方 Tab：**分步详情 | 执行历史（查历次套件/轮次记录） | 关联缺陷与自动化（`work_item_links`：`automated_by` 关联接口/UI 场景可一键选环境触发重跑并查看最近一次自动化结果） | 🤖 AI 辅助（按模块开关懒加载）**。
5. **沉浸式「连续评审模式」（吸收 PingCode / TestRail 精华）**：
   - 用例库筛选「待评审」或勾选一批用例，点击顶栏 **「进入连续评审」** 打开专注评审视图；
   - 全屏清爽展示当前用例的标题、前置条件、分步步骤与预期结果，底部提供大按钮 + 快捷键：**`A` 通过（自动跳下一条）** / **`R` 驳回（聚焦驳回理由框，Ctrl+Enter 提交落库 `review_comment`/`reviewed_by_id`/`reviewed_at` 并自动跳下一条）** / **`S` 跳过**；
   - 退出或评完最后一条时，支持一键向用例作者发送 **1 条汇总站内信/飞书通知**（含通过 X 条、驳回 Y 条及驳回明细链接，杜绝逐条轰炸）。
6. **缺陷反哺用例闭环**：
   - 在缺陷详情页（`DefectDetailContent.vue`）操作栏新增轻量按钮 **「沉淀为回归用例」**（或由 AI 辅助预填标题/复现步骤），保存后写入 `test_cases.source_defect_id` 并建立 `work_item_links`，用例库提供「缺陷反哺」一键筛选胶囊。
7. **（Phase 4 进阶）轻量化在线脑图视图（MindMap 列表 ↔ 脑图双切）**：
   - 顶栏提供 `[ 列表 | 脑图 ]` 视图切换，基于成熟轻量前端脑图库（如 `simple-mind-map` / `jsmind`）把「模块 → 用例标题 → 优先级/前置/步骤摘要」渲染为可折叠脑图；定位为**轻量化大纲梳理与投屏评审**（支持新增节点、调整层级、改优先级徽标并双向同步回库；点击任意用例节点右侧直接滑出 `CaseDetailDrawer` 编辑富媒体截图与附件，不把脑图做成重型富文本编辑器）。

---

### 4.3 测试计划与测试套件融合重构（`/testing/plans` & `/testing/suites/:id`）

> **核心架构决策：用“平滑演进现有测试套件”取代“另建平行轮次表”**  
> 现有 NovaDev 的 `execution_suites`（测试套件）、`suite_cases`（套件用例）、`case_execution_records`（执行流水）已经承载了真实的套件数据与权限逻辑。v2.0 **不再把它们废弃成“历史归档”再另建 3 张几乎同构的 `tm_test_rounds` / `tm_round_executions` / `tm_execution_logs`**，而是将它们直接演进升级为统一的 **「计划 → 轮次/套件 → 执行项 → 执行流水」** 模型！

#### 4.3.1 统一数据协同模型（一张架构图看清融合关系）

```text
  [可选统筹层] tm_test_plans（测试计划：面向版本/迭代统筹、目标版本、起止周期、自测门禁开关）
                      │ 1 : N（plan_id 可空！）
                      ▼
  [核心演进层] execution_suites（执行轮次 / 独立测试套件）
     ├── 挂在计划下（plan_id != NULL）：作为计划的「第 1 轮冒烟 / 第 2 轮全量 / 第 3 轮回归」
     ├── 独立存在（plan_id == NULL）：作为轻量「独立测试套件」（原 /cases/suites 全部存量数据天然兼容！）
     └── 轮次血缘链（parent_suite_id）：一键基于上一轮的失败/阻塞项建下一轮复测，永久保留历史轮次数据！
                      │ 1 : N
                      ▼
  [快照执行项] suite_cases（每条待测用例的入轮冻结快照 + 分步结果 + 实际执行人 + 上轮结果 + 关联缺陷）
                      │ 1 : N
                      ▼
  [不可变流水] case_execution_records（每次打标/改状态的完整审计留痕，彻底消灭覆盖丢历史 Bug）
```

#### 4.3.2 核心工作流与高频提效设计
1. **双模式零摩擦启动（双 Tab 清爽承接，消灭概念混淆）**：
   - `/testing/plans` 顶部采用清晰的 **2 Tab 视图**：**`测试计划（版本多轮次）`** | **`独立执行套件（轻量快跑）`**（历史 `/cases/suites` 入口自动落位至 Tab 2，老习惯零割裂）；
   - **完整计划模式（中大型版本）**：新建测试计划（选项目[可空]、关联版本、负责人、起止时间、是否开启「开发自测门禁提醒」），弹窗默认勾选 **`☑ 同时创建第 1 轮执行并进入选例`**（将「建计划 → 进详情 → 建轮次 → 选例」4 步压成 1 个连续流）；计划下管理多轮次（支持 `smoke` 冒烟 / `full` 全量 / `regression` 回归），自动聚合跨轮次收敛曲线、关联开发自测单与关联缺陷；
   - **极速套件模式（日常小需求 / 热修复）**：在 Tab 2 点「快速新建套件」，直接建一个独立套件（`plan_id = NULL`）拉用例 10 秒开跑；后续需求变大时，随时可点 **「归入测试计划」** 挂载进某个版本计划，或者直接点 **「建下一轮复测」** 派生第 2 轮！
2. **修复原 `POST /{suite_id}/execute` 抹数据 Bug**：
   - 严禁清空原套件的 `suite_cases` 执行状态！界面上原有的「重新执行」动作升级为两种安全选项：
     - **「创建复测轮次」（推荐默认）**：自动新建一条 `execution_suites`（`round_no = old + 1`、`parent_suite_id = old.id`，同属原 `plan_id`），支持一键筛选带入上一轮的 `fail + blocked`（可选含 `not_executed`），并自动写入 `prev_result` 上轮结果标识；
     - **「单条重测」**：在当前执行台对单条用例重新打标时，旧状态自动写入 `case_execution_records` 流水表，永不丢历史。
3. **共用选例器（含 1 秒选用回归集）& 入轮快照冻结**：
   - `CasePickerModal.vue`（计划轮次、独立套件、开发自测 3 处共用）支持按模块树/需求文档/优先级/评审通过/适用端/标签筛选，并新增 **「📌 回归用例集」快捷 Tab**（一键加载 `tm_case_sets` 动态筛选集或静态快照集），自动排除本轮已存在用例（`exclude_suite_id`），支持指定该批用例的默认指派人；
   - 入轮瞬间把 `title / module / priority / precondition / steps / steps_json / expected` 冻结到 `suite_cases.snap_*` 列，之后用例库怎么改都不污染历史执行；若原用例发生更新，执行台温和提示「原用例已更新 · 查看 Diff / 同步最新快照」。
4. **测试员负载条与一键均分（吸收 PingCode / TestRail 精华）**：
   - 轮次/套件详情顶栏新增紧凑「执行人负载分布条」：直观展示每个测试员分到了多少条、剩余多少条未测（例如：`张三 38/45`、`李四 12/60`、`未指派 15`）；
   - 点击 **「一键智能分派」** 弹窗支持：① 按未测数量**均分给勾选测试员**；② 按功能模块批量指派给对应负责测试，彻底告别大版本手工一条条改执行人。
5. **专注分屏执行工作台（`/testing/suites/:id`）**：
   - **顶部统计与胶囊栏**：严格分离展示 **执行进度（已测/总数）** 与 **真实通过率（通过 / 有效总数，排除 `na` 与 `deprecated`）**；提供一键筛选胶囊：`全部` | `指派给我` | `未执行` | `失败` | `阻塞` | **`🔥 缺陷已修·待复测`**；
   - **左侧队列（320px，可折叠）**：紧凑展示编号、优先级色条、标题、上轮结果徽标、当前结果色点；
   - **右侧专注执行区**：
     - **逐步骤打标（Step-by-step）**：渲染 `snap_steps_json`，每一步可点 `✓` / `✗` 并填简短实际结果；任意一步点 `✗` 自动高亮推荐整条标为「失败」，整条标「通过」时自动把未标步骤置 `✓`；
     - **全键盘快捷键 + 贴图证据 + 多人防覆写**：`P` 通过 / `F` 失败 / `B` 阻塞 / `N` 不适用 / `D` 建议废弃 / `J` `K` 切条（支持勾选「打标后自动跳下一条未测」），备注区与各步骤支持 `Ctrl+V` 直接贴图上传作为执行证据；**未指派（`assignee_id IS NULL`）用例首次打标时自动认领给当前执行人**，且打标接口携带 `expected_updated_at` 乐观并发校验，多人误撞同一条时温和提示避免静默覆写；
     - **失败零摩擦提缺陷 + 多缺陷精准待复测 + 复测通过一键关缺陷**：
       - 点击「提缺陷」（或配置按 `F` 自动弹出），复用 [DefectQuickCreateModal.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/modules/work-items/defects/components/DefectQuickCreateModal.vue)，**自动预填标题（`[用例编号] 用例标题`）+ 精确到第 N 步的「前置条件 / 失败步骤 / 预期结果 / 实际结果」+ 合并失败步骤截图与备注证据截图附件 + 所属项目与版本**（若当前为 `project_id = NULL` 的公共/无项目用例，由于 `Defect.project_id` 为 `NOT NULL`，弹窗自动高亮提示用户选定目标项目后再提交）；提交走 `work_items.facade.create_defect` 并**同时写入 `work_item_links`（主链接 `target_type="suite_case", relation_type="found_in"`，附链接 `target_type="test_case", relation_type="relates_to"`）**；
       - 当研发在缺陷模块将缺陷流转至「已解决 / 待验证」（通过 `DefectStatusChangedEvent.is_resolved == True` 语义字段判定，不硬编码中文状态名）时，`test_management/events.py` 定位关联的**未结轮（`execution_suites.status != 'closed'`）且当前为 `fail/blocked` 的 `suite_cases`**，**检查该执行项关联的全部缺陷**：仅当**全部关联缺陷均已解决**时才置 `needs_retest = True` 并通知原执行人（若 2 个缺陷只修好 1 个，仅展示轻量 `已修 1/2` 进度提示，杜绝过早误报噪音）；
       - **复测通过最后 1 步闭环**：测试复测改状态后自动清零 `needs_retest = False`；当 QA 将 `needs_retest == True` 的用例标为 **`pass`** 时，页面底部弹出非阻塞 Toast Action：**「关联缺陷 BUG-xxxx 已修复，是否顺手流转为「已关闭」？`[ 一键关闭 ]`」**（经 `work_items.facade.transition_defect` 完成流转），省去再切回缺陷页关闭的步骤；
     - **关联自动化选环境重跑（参考徽标，不静默覆写人工结论）**：若该用例绑定了 `automated_by`（接口/UI 自动化场景），点击「⚡ 触发自动化重跑」先弹出轻型**执行环境选择框**，执行完成后在右侧展示 **「🤖 自动化参考结果徽标（通过/失败 · 报告直达）」**，由 QA 一键点「采纳结果」才写入本条 `pass/fail`，绝不静默覆写已有人工判定；
     - **结轮闭环与不可篡改锁**：统一轮次/套件状态为 **`waiting_build（待出包，移动端可选）` → `pending（待执行）` → `in_progress（执行中）` → `closed（已结轮）`**（历史 `planned` 映射为 `pending`，`completed` 映射为 `closed`）；点击「结轮」时，弹出预览确认清单将标为 `deprecated`（建议废弃）的用例反向更新回用例库，并锁定本轮 `suite_cases` 禁止再误改打标（仅负责人/管理员可显式点击「重新打开 Reopen」并写入审计日志）；
   - **表格批量模式一键切换**：顶栏支持 `[ 专注执行 | 批量表格 ]` 切换，方便批量指派、批量改结果、批量移除用例；执行台列表接口严格返回轻量 DTO 投影（不含 `snap_steps_json` 大字段），选中单条执行时再按需加载步骤详情，保障 500+ 条用例 60fps 流畅滚动。
6. **（Phase 4 进阶）可选「多端兼容执行矩阵（`用例 × 端型`）」**：
   - 套件支持开启可选 `env_matrix`（例如：`["Windows 11", "macOS Sequoia", "iPadOS"]` 或 `["Chrome", "Safari", "Android 14"]`），在执行台提供「矩阵热力图视图」（行=用例，列=端型，单元格绿/红/黄/灰一键点击打标），完美覆盖软硬件/跨端兼容测试场景而完全不影响普通单端套件的简洁度（落地时采用紧凑结果存储避免重复复制大块步骤快照）。

#### 4.3.3 Web / Android / iOS 三端差异化与测试侧自有设备管理（`/testing/devices`）
针对 Web（发版即测）、Android（需 APK + 真机 ADB）、iOS（需 IPA/TestFlight + 真机 + macOS 宿主机）的本质差异，同时解决「系统设置（`/settings/ai-servers`）仅管理员可见、普通测试无权管理自有设备」的现实痛点，将设备管理完整归属至测试管理侧：
1. **同计划下三端轮次并行异步推进**：
   - 同一版本 `tm_test_plans` 下天然并排管理多端轮次（例如 `R1 · Web 冒烟`、`R1 · Android 全量`、`R1 · iOS 全量`），Web 端后端发版即进入 `in_progress` 开跑，Android/iOS 处于 `waiting_build（待出包）` 等开发提测包到位立刻启动，互不卡脖子；
   - `execution_suites` 新增 `platform_type`（`web | android | ios | api | mixed`）与 `target_context_json`（本轮测试靶标快照）：
     - **Web**：`{ env_name, target_url, browser, account_ref }`（仅存测试账号引用/脱敏标识，严禁明文存生产密码）；
     - **Android**：`{ apk_url, build_no, version_name, package_name, device_ids: [...], devices_snapshot: [{ id, alias, serial, model, os_version, server_id }] }`；
     - **iOS**：`{ package_url, install_type: "ipa|testflight", build_no, bundle_id, device_ids: [...], devices_snapshot: [{ id, alias, udid, model, os_version, server_id }] }`。
2. **测试侧「📱 测试设备」独立管理页（`/testing/devices`，QA 全员自主可用）**：
   - **权限归属测试域（不依赖系统设置管理员权限）**：由 `case:device:view` / `case:device:manage` 管控，QA 角色默认全员可见、可登记、可维护；
   - **双模式极速注册（兼顾自动化真机、远程 ADB 与手工桌面机）**：
     - **模式 A · 从宿主机一键发现入库（含老版 Agent 优雅降级）**：测试在「测试设备」页点击「从宿主机扫描发现」，下拉选择**本人有访问权限的在线执行机**（公用 `global` 测试机或本人 `personal` 工位 Mac/Linux，经 `ai_platform` 授权的 `devices.list` RPC 实时拉取 `adb devices -l` / `xcrun devicectl` / `pymobiledevice3`），一键勾选入库，填个易读别名（如“测试公用-小米14-Android14”）、选「团队共享 / 仅个人使用」即可；**若目标宿主机 Host Agent 尚未升级（返回 `unknown_action`）**，页面温和提示升级指引并引导直接改用下方「手工登记台账」，绝不报错卡死；
     - **模式 B · 远程直连（`connection_uri`）与手工登记真机台账**：支持填写可选 **`connection_uri`**（如局域网远程 `adb_server` 地址 `tcp:172.16.14.136:5037` 或 WDA Endpoint，免去在每台插满手机的工位机上部署 Host Agent，Linux 执行机可直接通过 `ADB_SERVER_SOCKET` 驱动远程真机）；未连任何执行机的纯手工桌面真机（如测试桌上的 iPhone/华为机/手写板外设）同样可直接登记型号、系统版本、序列号/资产编号与保管人入库，手工轮次可直接勾选关联并自动汇总进发布质量报告的「覆盖机型矩阵」；
   - **零客户端接入指引与「一键测试连接 / 分步调试」反馈（M2 必做）**：
     - **内嵌可复制接入指引卡片**：登记弹窗按端类型展示零客户端部署步骤——Android 方式 A 提供一键复制 `adb kill-server && adb -a -P 5037 nodaemon server`、可下载的 Windows `.bat` / macOS `.command` 启动脚本、防火墙放行 `5037`（仅对执行机 IP）及 **ADB `platform-tools` 版本一致提醒**；iOS 提示公用 Mac + WDA 端口映射方式；
     - **分步连通性调试接口与反馈 UI（`POST /api/v1/tm/devices/probe` / `/{id}/probe`）**：登记时及设备列表操作列均提供 **「🔌 测试连接」** 按钮，逐跳实时返回 3 段诊断状态与失败排查建议：
       1. **执行机链路**：目标 `host_server_id` 在线态与当前用户 `AIUserHostMapping` 是否就绪；
       2. **工位机 ADB Server 链路**：`connection_uri` TCP 连通性、耗时（ms）及执行机与工位机 `adb version` 版本是否匹配（不一致时明确标黄提示）；
       3. **实体设备链路**：目标 `device_uid` 实时状态（`device` 绿灯 / `unauthorized` 提示在手机点「允许 USB 调试」/ `offline` 提示重插线或重启 ADB），成功时回显实时读取的**机型、系统版本、分辨率**供一键回填表单。
   - **统一设备中心（全平台 1 个入口 + 1 张设备主表 + 1 把锁，UI 自动化直接消费）**：
     - **不再维护两套设备管理**：测试侧 **`tm_test_devices`（`/testing/devices`）是全平台物理终端/外设的唯一主注册表**（1 台手机只登记 1 次，基础信息共用，按需选填挂载 Claude 跑测 `host_server_id` + `connection_uri` 与 Midscene UI 自动化 `ui_agent_id`；两者都不填即为纯手工桌面机，仅进质量报告覆盖机型矩阵）；
     - **UI 自动化零重复登记**：`ui_testing` 通过统一 Facade 直接读取 `tm_test_devices`（历史 `ui_devices` 记录在 M2 兼容迁移，老 `/ui-test/devices` 路由重定向/复用统一页）；
     - **Web 端测试无需注册为“设备”**：Web 浏览器是执行机 / Worker 自带能力（无物理 UDID、支持多标签并发），由执行机心跳自动上报 **`has_display`**（无头模式 Linux 执行机可跑，有头可视化页面调试自动筛选 `has_display = true` 机器）；`/testing/devices` 页面顶部仅展示一条只读的 **「执行机 Web 调试能力」概览条**，不混入手机列表；
     - **统一物理维度 Redis 排他锁（防跨模块撞机）**：排他锁键按物理设备唯一标识统一为 **`lock:device:uid:{tenant_id}:{platform}:{device_uid}`**（`ui_testing` 与 `test_management` 共同遵守同一把物理锁，带心跳续期与任务终态自动释放），杜绝 UI 自动化与 Claude ADB 同时抢占同一部实体手机；
     - 设备列表一眼看清：别名、端类型（Android/iOS/外设）、机型与系统版本、挂载执行机/UI Worker、实时在线态（在线 / 离线 / 仅手工台账）、跨模块实时占用态（空闲 / `🔒 正被 Claude 轮次 R2 占用` / `🔒 正被 UI 自动化占用`）、保管人；支持保管人或测试负责人一键 **「🔓 强释异常设备锁」**，防止异常断线造成死锁。

#### 4.3.4 专注执行台（计划下钻三合一工作台）：Claude 自动建会话执行、会话实时管控与人工复核闭环
> **页面定位澄清**：专注执行台（`/testing/suites/:id`）**不是左侧独立菜单**，而是从「测试计划与套件」点进任意轮次/套件（或从「测试概览」行动卡直达）进入的 **「人工执行 + AI 监控管控 + 人工复核签收」三合一详情工作台**。

彻底打通「测试轮次 → Claude 自主执行 → 会话原地管控 → 结果与证据回流 → 人工签收」，补齐现网 `record_ai_test_result` 空壳断层：
1. **一键派发 & 自动创建专属 Claude 执行会话**：
   - 在计划详情 / 专注执行台顶栏新增 **「⚡ 派给 Claude 执行」** 弹窗：
     - **选择范围**：全部未执行 / 仅 P0 核心 / 仅勾选条目 / 仅失败待复测；
     - **设备与会话策略**：Android/iOS 轮次直接从「测试设备」中选择在线空闲真机；默认勾选 **「自动创建本轮专属 Claude 会话」**（后端提供 `create_session_for_suite()`，按轮次 `platform_type` 与所选设备的 `host_server_id` 自动匹配在线执行机、绑定项目仓库/工作目录、注入 `target_context_json` 测试靶标，并自动预挂载三端技能包：Web 挂 Web 执行/证据技能，Android 挂 `testing-android-run` + `adb-remote-bug`，iOS 挂新增 `testing-ios-run` + `test-evidence-upload`；同时支持勾选「自动将本会话以 `view` / `operate` 共享给本轮协作者」）；亦支持切换「复用已有会话」；
     - **派发前 3 秒硬预检（防白烧 Token & 降级兜底）**：
       - **通用必检**：校验当前用户在目标 `AIServer` 存在活跃的 **`AIUserHostMapping`**（源码硬约束：无宿主机账号映射无法拉起 Claude 进程；若所选宿主机未开通映射，明确提示管理员开通或自动回退到用户已映射的可用执行机）；
       - **Web**：检 `target_url` 连通性；
       - **Android**：检统一物理锁 `lock:device:uid:*` 空闲态 + `adb` 在线状态 + APK 可下载；
       - **iOS**：检 macOS 宿主机、设备在线与 **WDA（WebDriverAgent）可用性**，若为 TestFlight 包先弹出“请确认真机已更新至 Build XXX”轻量确认；**若 WDA 不可用**，允许降级为「半自动辅助模式」（Claude 自动抓 `idevicesyslog` 日志/崩溃栈并分析，将需 UI 点击交互的步骤显式标为 `unrunnable` 交人工完成，不硬卡死）。
2. **顶部内嵌「🤖 Claude 会话实时管控条（`SuiteClaudeControlBar.vue`）」（权限分层防 403 + 专有强停释锁！）**：
   - 当本轮绑定了 `ai_session_id` 时，专注执行台顶部自动展开 **`SuiteClaudeControlBar.vue`**（内部复用现网 `ClaudeAttentionBar.vue` 作为单行状态提示条，外层独立封装审批浮层 / 强停 / 插话交互，避免强耦合改坏全局提醒条），并严格对齐 `claude/api.py` 权限边界做**身份自适应视图**：
     - **🟡 待确认审批（`waiting_approval`）**：顶部亮橙色审批条，清晰展示 Claude 待执行的命令/MCP 工具及参数；**会话 Owner / 超管**原地一键点 **`[ ✅ 允许 ]` `[ ✅ 本会话同类放行 ]` `[ ❌ 拒绝 ]`**；**同组 `operate` 协作者**（后端审批接口仅放行 Owner）看到只读审批摘要 + **`[ 🔔 提醒 Owner 审批 ]`**（发站内信/飞书），彻底杜绝非 Owner 点审批吃 403；
     - **🛑 卡死 / 跑偏强制停止 + 专有接口联动释锁 + `ai_dispatch_generation` 防僵尸回包**：点 **`[ 🛑 强制停止执行 ]`** 走测试管理专有接口 **`POST /api/v1/tm/suites/{suite_id}/ai-stop`**（严禁裸调 `claude/sessions/{id}/interrupt` 导致锁漏释放），后端原子完成：① 递增 `execution_suites.ai_dispatch_generation += 1`（**代次防护 Fencing**：任何被中断或超时旧会话迟到的 `record_ai_test_result` 携带旧代次号一律直接拒收并写审计，彻底杜绝僵尸回包覆写新任务结果！）；② 调 `ai_platform` 中断当前 Claude Run；③ 立刻释放本轮占用的 `lock:device:uid:*` Redis 物理真机锁；④ 将仍处于 `queued/running` 的 `suite_cases` 标为中断未跑并留痕。配合 **`on_dispatch_finished` 终态回调 + `ai-stop` 强停 + 服务重启/崩溃对账 + Redis TTL 心跳自动过期** 四重兜底，确保实体真机永不死锁；
     - **🔴 进程异常 / `unknown` 态 / 超时断线**：亮红灯提示异常摘要，Owner / 超管原地一键点 **`[ 🔄 重建 CLI 恢复会话 ]`** 与 **`[ 🔁 断点续跑剩余未执行用例 ]`**；
     - **💬 临时插话 & 实时围观**：Owner 与 `operate` 协作者可原地点击 **`[ 💬 发送补充指令 ]`**（例如中途告知 Claude“换用测试账号 B”或“跳过某弹框”），所有有权限查看者均可点 **`[ 👀 侧滑抽屉/新标签展开完整会话 ]`** 实时围观原始输出与子 Agent 进度。
3. **强制「可执行性分拣（Triage）」，清晰可见 AI 能跑哪些 / 没跑哪些**：
   - 执行前 Claude 先对本轮待测用例做可行性评估：对涉及物理硬件交互（如手写板压感、物理拔插线、刷脸支付、iOS 无 WDA 下的系统弹窗）的用例，**严禁胡乱标通过或静默跳过**，必须调用 MCP 将其标为 **`ai_exec_status = 'unrunnable'` 并写明 `ai_skip_reason`**，把算力聚焦在可自动化执行的用例上；
   - `suite_cases` 记录 4 项 AI 溯源字段：`ai_exec_status`（`none/queued/running/done/unrunnable/error`）、`ai_skip_reason`、`review_status`（`none/pending/confirmed/rejected`）、`ai_run_id`（支持点击直达 Claude 对应执行对话回合）。
4. **测试管理侧「AI 执行覆盖看板 + 4 级风险复核分桶」+ 双口径通过率 + 人工复核签收**：
   - 轮次顶栏新增实时 **「🤖 AI 执行覆盖看板条」**（均可一键点击过滤队列）：
     - `🤖 AI 通过·待复核 (N)` | `🤖 AI 失败·待复核 (M)` | `👤 AI 判定需人工 (K)` | `⏳ AI 排队/执行中 (P)` | `⚠️ 中断未跑 (Q)`；
   - **AI 复核队列 4 级风险自动分桶（专治 Claude “口头标通过”幻觉）**：切换进入「待人工复核」视图时，后端自动按风险优先级从高到低分 4 桶聚合计数与排序（仅统计 `review_status == 'pending'` 且已产生结果的记录）：
     1. **🔴 `conflict`（结论冲突）**：整条标 `pass` 但 `step_results_json` 中存在 `fail` 步骤（或兼容矩阵存在失败格）——最高危置顶；
     2. **🟠 `failed`（失败 / 阻塞）**：AI 跑出的 `fail` / `blocked`，优先核查并提缺陷；
     3. **🟡 `evidence_missing`（无证据标通过预警）**：AI 标了 `pass` 但 `attachments` 与步骤证据全为空——亮黄警示，防止 AI 没实测直接“口头通过”，**禁止混入“一键批量签收”**，必须人工点验或要求补证据；
     4. **🟢 `normal`（有完整证据的正常通过）**：附带截图/日志证据的通过项，支持测试负责人抽检后 **「一键批量签收通过」**，极大压缩人工复核耗时；
   - **防幻觉双口径统计**：通过率区严格区分 **「正式通过率（仅计人工执行 + 人工已签收 AI 结果）」** 与 **「含 AI 待复核预估通过率」**；服务端继续保持 `review_test_execution` 403 硬闸门（AI 严禁代人工签收）；
   - 测试人员在专注执行台查验 Claude 传回的分步结果、截图/日志证据后，支持 **单条/批量一键「签收通过」** 或 **「驳回重跑」**。

---

### 4.4 开发自测 / 提测门禁（`/testing/self-tests`）

专为消灭「开发不自测直接提测，冒烟全挂反复扯皮」设计，追求 **“开发零学习成本，3 分钟打勾提测”**：

1. **三端提测交付标准化 & 双模式极速建单**：
   - **结构化提测交付物（`platform_type` + `delivery_artifact_json`）**：开发提测时按端填写标准靶标——Web 填测试环境 URL/部署分支，Android 填 `.apk` 下载链接/构建号/包名，iOS 填 TestFlight 或 `.ipa` 链接/Build 号/Bundle ID；**测试验收通过并一键开启测试轮次时，自动将该提测交付物继承进新建轮次的 `target_context_json`**，彻底告别“满群找包链接”；
   - **3 种极速加项方式**：① 从用例库经共用 `CasePickerModal` 一键挑 `P0` 核心/冒烟用例导入（按端过滤、快照冻结）；② 像 Checklist 一样回车手写轻量自测项；③ 点击 **「✨ AI 一键生成提测 Checklist」**（自动读取关联需求文档或近 7 天 Git Commit Diff，10 秒提炼 8~15 条核心主流程自测项供编辑派发）。
2. **极简 5 态流转与飞书闭环**：
   - `pending（待自测）` → `in_progress（自测中）` → `submitted（已提测·待验收）` → `accepted（验收通过）` / `rejected（打回重测 → 回 in_progress）`（另可作废 `abandoned`）；
   - 派发自测单时经 `EventBus` → `notification_center` 发送站内信 + 飞书 1v1 卡片（附系统直达链接）；
   - 开发勾选通过/失败/不适用、可顺手 `Ctrl+V` 贴验证截图并填提测分支/构建号后点 **「提交提测」**，自动飞书通知测试负责人；
   - 测试验收后点「确认验收」进入正式测试轮次，或点「打回重测」写明打回原因，系统自动留痕并纳入项目「一次提测通过率」统计。
3. **安全红线与开发免 403 授权（严防未鉴权篡改）**：
   - **自测单绝不开放免登录匿名可写外链！** 飞书卡片与复制链接均指向平台受保护路由 `/testing/self-tests/:id`；
   - **补齐登录后原地直达机制**：改造 [router/index.ts](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/router/index.ts#L164-L166)（未登录时携带 `?redirect=${encodeURIComponent(to.fullPath)}`）与 [Login.vue](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/views/Login.vue#L84)（登录成功后校验 `redirect` 为合法站内相对路径——必须以 `/` 开头且非 `//`，防开放重定向攻击——然后直达原自测单页面）；
   - **开发组天然可操作规则**：后端对自测单的“查看 / 勾选结果 / 提交提测”校验采用 **「拥有 `case:self_test:submit` 权限 OR 当前用户位于该自测单 `assignee_ids` 中」**，确保任何研发收到飞书自测卡片登录后绝不吃 403，而“确认验收 / 打回重测”则要求测试角色权限 `case:self_test:review`。

---

### 4.5 NovaDev 原生「发布质量报告中心」（`/testing/reports`）

> **彻底告别照搬 `ai-work-testing` 的静态汇报页**：`ai-work-testing` 受限于独立服务架构，只能拼凑手工轮次与外部 Bug 链接。NovaDev 的测试报告依托同库一体化优势，升级为 **「决策导向、多视角、带门禁、有代码追溯、能沉淀知识库」的发布质量决策中心**。

#### 1. 同一份冻结快照，原生提供 3 种受众视角
生成报告时支持选定作用域（**整个测试计划 / 单个或多个执行套件 / 某个项目版本**），默认生成 `draft` 草稿允许一键「刷新最新快照」与微调，`published` 发布后全量 JSON 快照永久锁定不可漂移：

- **视角 ①：发布放行决策视图（默认首屏，面向研发 TL / PM / 管理层，10 秒做决定）**
  - **顶部 Go / Conditional Go / No-Go 放行结论卡（支持按 Web / Android / iOS 分端独立放行）**：基于可配置质量门禁规则自动计算整体与分端建议等级（示例：`🌐 Web 🟢 建议放行` | `🤖 Android 🟢 建议放行` | `🍎 iOS 🔴 建议暂缓 · 遗留 1 个 P1 闪退`），支持测试负责人人工覆盖并填写放行依据；若关联轮次尚有未人工复核的 AI 执行项，发布前弹出明确校验提示；
  - **质量门禁体检表（Quality Gate Checklist，跨模块单一真源）**：直观绿勾/红叉列出关键门槛项（示例：无未闭环 P0 缺陷、手工有效通过率 ≥ 95%、开发自测已验收、同期接口回归通过率 ≥ 98%、无阻塞中核心用例）；**门禁阈值坚持单一真源**：租户/项目默认阈值统一维护在 `config_center`（Key: `tm.quality_gate.default`，天然享受 `project > tenant > platform` 覆盖链），`tm_test_plans.quality_gate_json` 仅存单计划的**差异覆盖项**（为空自动继承），同时由 `test_management/facade.py` 暴露 `get_version_test_gate_metrics(db, tenant_id, version_id)` 供 `projects` 模块的「版本发布准出卡（Release Gate）」直接消费，确保测试报告与项目管理页看到的放行口径 100% 一致；
  - **AI 风险研判与发版建议摘要**（下文详述）；
  - **各端测试靶标与覆盖摘要 + 遗留高危阻塞清单**：固化本次验证的 Web 环境版本、Android APK 构建号与覆盖机型、iOS Build 号与覆盖机型；置顶展示未关闭的 P0/P1 缺陷（含所属端、当前状态、责任人、预计修复方案）。

- **视角 ②：研测深度追溯视图（面向 QA / RD 复盘与排错）**
  - **多轮次收敛对比图 + 两轮次精准 Diff 明细（`GET /tm/suites/{id}/compare`）**：直接基于 `execution_suites` 血缘链渲染 R1 → R2 → R3 通过率爬升与收敛曲线；同时提供 **「两轮次精准 Diff 面板」**（默认对比当前轮与同计划上一轮，支持任意两轮互选），按 `case_id` 逐条输出 7 类变化——**🔴 `regression`（上轮通过本轮失败·新增回归置顶标红） / 🟢 `fixed`（上轮失败本轮修复） / `new` / `removed` / `changed` / `snapshot_changed`（步骤快照变化） / `incomparable`（待复核或不可比）**，一眼揪出“到底哪几条原本好好的功能被改崩了”；
  - **功能模块质量热力图**：按模块汇总「用例总数 / 失败数 / 关联缺陷数」，一眼揪出本版本最脆弱的“雷区模块”；
  - **开发自测质量区块**：关联自测单数量、一次提测通过率、打回次数与自测证据摘要；
  - **平台四维自动化同库融合（按 `isModuleEnabled` 动态纳管）**：
    - `api_testing`：可选关联同期接口测试计划执行摘要（通过率、失败接口数、平均响应耗时变化）；
    - `ui_testing`：可选关联同期 UI 自动化/Figma 视觉走查通过率；
    - `specialized_testing`：可选关联同期压测/专项测试关键达标结论；
  - **全链路缺陷与代码闭环表（经 `work_items.facade` + `work_item_links`）**：
    - 自动聚合关联缺陷 + 支持 `ReportDefectPickerModal` 手动补充探索性测试/线上缺陷（自动去重并集）；
    - 展示严重度分布、状态分布、缺陷来源占比（用例发现 vs 探索手建）、**Reopen 重开率**、缺陷根因分布；
    - 每条核心缺陷直接显示 **「来源失败用例 → 缺陷单 → 修复 Git Commit → 回归验证状态」** 完整证据链（**渐进增强降级**：因存量 `defects.commit_records` 为自由文本，前端正则识别合法 Commit SHA 且该项目已绑定只读代码仓时展示「点击滑出代码 Diff 抽屉」，纯文本记录则安全原样展示不报错）！

- **视角 ③：受控对外脱敏分享视图（`/share/report/:token`）**
  - **严格安全策略**：仅 `published` 状态的报告允许生成分享外链；前端沿用 `/share/` 公共路由白名单，后端暴露独立公开接口 `GET/POST /api/v1/public/share/reports/{token}` 并采用**独立只读白名单 Pydantic Schema 强脱敏**（剔除用户邮箱/手机号、内部代码仓库绝对路径及未关联数据）；
  - **生命周期与防爆破红线**：生成外链时支持设置 **有效期（7 天 / 30 天 / 永久）**、**可选 4~6 位访问密码**，以及 **一键撤销 / 重新生成 Token**（立即作废旧链接）；密码存储统一走 `get_password_hash`（bcrypt，绝不明文或裸 SHA256），密码校验接口内置 **Redis `IP + token` 失败限流（连续错 5 次锁定 15 分钟）**，校验通过后下发短期签名只读票据。

#### 2. AI 中台深度赋能与一键分发沉淀
- **超越“写两段总结”的 AI 质量官（严格兼容原接口）**：
  - 保留既有 [test_report_ai.py](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/test_management/api/test_report_ai.py) 的 `POST /api/v1/test-report/summarize` 契约（向后兼容 `ai-work-testing` 返回 `{conclusion, risks, model_name}`），顺手修复 `_resolve_default_model_id` 漏 `tenant_id` 过滤与兜底 `is_default_global` 的隐患；
  - 新增 `POST /api/v1/tm/reports/{id}/ai-analyze`（仅传脱敏结构化统计事实，严格支持无 AI 模块时安全降级），一键生成 4 块可编辑草稿：
    1. **发布结论与核心亮点**；
    2. **遗留缺陷逐条风险定级与上线缓解措施**；
    3. **脆弱模块根因洞察**（结合缺陷分布与多轮次复测失败热点）；
    4. **下版本测试重点与自动化用例补齐建议**（识别高频失败的手工用例，推荐转为接口/UI 自动化）。
- **一键推送与知识沉淀**：
  - 发布报告时可选一键推送 **飞书群放行决策卡片**（含红黄绿放行结论、门禁体检摘要、遗留 P0/P1 计数与直达链接）；
  - 支持 **导出 Markdown / 浏览器规范打印 PDF**；
  - **预留知识库归档扩展钩子**：`knowledge` 系统知识库模块当前尚在规划期，报告表预留 `archived_knowledge_doc_id` 字段与条件按钮（仅当 `isModuleEnabled('knowledge')` 且知识库 Facade 注册后展示「一键归档至项目知识库」，**不阻塞 Phase 3 交付**）。

---

### 4.6 AI 用例工坊收口（`/testing/ai-studio`）
- 将原主侧边栏铺开的 5 个页面精简收口为一个清爽的 **顶部 4-Tab 工作区：`AI 用例生成 | AI 用例评审 | 需求文档 | 任务历史（内切生成记录 / 评审记录）`**（既有组件零重写复用，原有 `/ai/documents`、`/ai/generate`、`/ai/review`、`/ai/generation-tasks`、`/ai/review-tasks` 全部 URL 100% 保持直达兼容）；
- 增强与用例库的直连打通：AI 生成用例采纳入库时，支持直接选定目标项目（可空）、适用端（`platforms`）与 `case_module_configs` 树形模块节点，并经 `CaseStepsCodec` 自动生成 `steps_json` 结构化步骤，入库后可直接一键加入开发自测单或测试计划轮次；用例库需求文档树右键节点亦可一键带参跳入本工坊生成用例。

### 4.7 测试管理 × AI 深度提效矩阵（智能建轮次与全链路提效）

除「4.3.4 单轮次直派 Claude 自主执行」外，依托 NovaDev 已上线的只读代码仓 6 工具与 `AIIntent` 人工确认卡基础设施，落地 5 项高 ROI 的 AI 提效能力（严禁无人确认静默乱建数据，所有写操作均走 **「AI 草拟提案 + 人工 1 秒确认」**）：

1. **AI 智能创建测试轮次（3 大高频场景，走 `draft_create_test_round` 确认卡）**：
   - **场景 A · 基于 Git 代码改动精准圈选测试轮（杀手锏）**：在测试计划页点 **「✨ AI 按代码改动建精准测试轮」**，选定分支或 Commit 区间 → AI 调只读代码仓 `git_log` / `git_diff` 识别改动模块与风险点，自动从用例库圈选高相关用例，弹出预览确认卡（展示推荐轮次名、适用端、入选 28 条用例及每条圈选理由），确认即自动创建 `execution_suites` 并固化快照（可勾选「建轮后直接派给 Claude 跑」）；
   - **场景 B · 缺陷修复自动建议回归轮次**：当 `DefectStatusChangedEvent` 累计触发某计划下有 ≥ N 条关联缺陷流转至 `is_resolved=True` 时，计划页/概览顶部弹出轻提示——*「✨ 检测到 6 条缺陷已修复，AI 已草拟『第 2 轮缺陷回归』（含 6 条原失败用例 + 3 条同模块防回归用例），一键创建？」*；
   - **场景 C · 对话式一键建轮次**：在侧边 AI 助手或飞书聊天直接下令“帮我给项目 X 的 v2.3 建一轮 Android 支付与登录 P0 冒烟轮次并派给 Claude”，经 `AIIntent` 确认卡一键执行。
2. **失败用例「AI 根因初诊 + 缺陷查重预填」**：无论人工还是 Claude 跑失败，点「提缺陷」前可一键触发 **「🤖 AI 排查根因并预填」**——结合失败步骤、截图/日志与只读代码仓最近提交，先查重防重复提单，再自动将嫌疑代码行/Commit 与标准复现描述预填进 `DefectQuickCreateModal`。
3. **AI 一键生成开发自测 Checklist**：建开发自测单时读取关联需求文档或最近 7 天提交 Diff，10 秒生成 8~15 条核心冒烟自测项（见 4.4 节）。
4. **（Phase 4）Claude 跑通一键沉淀为平台自动化资产**：对 Claude 通过 HTTP 请求或 Playwright 跑通的手工用例，支持一键点击 **「💾 沉淀为自动化场景」** 转为 `api_testing` / `ui_testing` 场景并自动写入 `automated_by` 关联，将单次 AI 消耗转化为永久零 Token 自动化回归资产。
5. **（Phase 4）用例库 AI 体检**：按模块触发 AI 扫描，识别高度重复的冗余用例、与当前代码冲突的废弃候选，以及结合近 30 天线上逃逸缺陷提示“缺哪些逆向边界用例”。

---

## 五、数据层与模块化架构设计（严守 NovaDev v2.3 架构红线）

### 5.1 跨模块边界、Facade 补齐清单与事件契约
- **零反向依赖 / 零跨表直写**：
  - `test_management` 严禁 `import app.models.defect` 或直写 `defects` 表：执行失败提缺陷统一走 `work_items.facade.create_defect(..., links=[...])`；质量报告拉缺陷与修复 Commit 统计调用 `work_items.facade.get_defect_report_stats(...)`；
  - 自动化聚合与单场景重跑通过 `api_testing.facade` / `ui_testing.facade` / `specialized_testing.facade` 的显式契约按 `isModuleEnabled(...)` 条件拉取，任意模块关闭时安全降级、零报错；
  - 项目/版本解析与数据域过滤调用 `projects.facade`（`get_projects_map`、`get_versions_map`、`apply_project_scope_filter`）；
  - **明确需同步补齐的跨模块 Facade / Event 契约（避免开工缺口）**：
    1. `work_items/events.py`：`DefectStatusChangedEvent` 补充语义字段 `is_resolved: bool = False`、`is_closed: bool = False`（由状态机查 `DefectState` 填充，不硬编码中文状态名）；
    2. `work_items/shared/link_service.py`：`VALID_RELATION_TYPES` 补充 `"automated_by"`；
    3. `work_items/facade.py`：新增 `get_defect_report_stats(db, *, tenant_id, defect_ids, project_id=None, version_id=None)`（返回严重度分布、状态分布、Reopen 率、根因分布、未闭环 P0/P1 明细与修复 Commit 摘要）；
    4. `api_testing/facade.py`、`ui_testing/facade.py`、`specialized_testing/facade.py`：在现有租户近 N 天汇总之外，补充按指定批次/计划 ID 查报告快照的 `get_batch_run_summary(db, *, tenant_id, run_ids)`，以及（接口/UI）供关联用例一键重跑的 `trigger_scenario_run(db, actor, *, scenario_id)`；
    5. `test_management/facade.py`：将 `get_test_case_stats` 的 `suite_count` 从 `TestSuite` 修正为统计 `ExecutionSuite`（`is_deleted == False`）；新增 **`get_version_test_gate_metrics(db, *, tenant_id, version_id)`**（供 `projects` 版本 Release Gate 消费，保证质量门禁单一真源）；新增供 `ai_platform` MCP 消费的纯服务方法：`get_suite_cases_for_ai`、`record_ai_execution_result`、`attach_suite_case_evidence`、`create_round_from_ai_draft`；
    6. `ai_platform` 侧闭环补齐（严守单向调用 `test_management.facade` & 彻底消除 `DomainRegistry` 撞名）：
       - 替换现网空壳 `_tool_record_ai_test_result`（[testops_tools.py#L974](file:///Users/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/ai_platform/adapters/testops_tools.py#L974-L995)）为真实持久化调用，并新增 `get_suite_cases_for_ai`、`upload_test_evidence`、`draft_create_test_round` 三个 MCP/助手工具（保留 `review_test_execution` 403 硬闸门）；
       - `claude/batch_service.py` 扩展 `create_session_for_suite()`（按 `platform_type` 自动选在线执行机、校验 **`AIUserHostMapping` 活跃映射** 与统一物理锁 **`lock:device:uid:{tenant_id}:{platform}:{device_uid}`**、预挂载对应测试技能包、支持可选自动 `view/operate` 共享给本轮协作者并自动新建专属 Claude 会话）；
       - **`DomainRegistry` 零撞名归位**：现网 `api_testing/ai_adapter.py` 已占用 `entity_type="test_plan"`（别名 `plan`，指向接口测试计划 `/api-test/plans/{id}`）且误挂了手工套件 `SUITE_PROVIDER`（`entity_type="suite"`）；改造时**严禁覆盖 `test_plan`**，而是将 `SUITE_PROVIDER`（`entity_type="suite"`，新增别名 `execution_suite`）从 `api_testing/ai_adapter.py` 迁回 `test_management/ai_adapter.py`，同时在 `test_management/ai_adapter.py` 独立注册 **`tm_plan`**（手工测试计划 `tm_test_plans`）与 **`test_case`** 的 `EntityContextProvider`（支持轮次渲染、派发开始/终态回调及自动释放真机锁）；
       - `skills/builtin_skills.py` 增量预置 `testing-ios-run`（iOS 真机 WDA/日志/半自动辅助规程），Host Agent 补充在线真机发现 RPC（`devices.list`，未升级 Agent 返回 `unknown_action` 时前端优雅降级提示）。
  - **双向事件闭环（`EventBus`）**：
    - 发布：`SelfTestAssignedEvent`、`SelfTestSubmittedEvent`、`SelfTestRejectedEvent`、`CaseReviewBatchDoneEvent`、`TestReportPublishedEvent` → 由 `notification_center` 投递站内信与飞书卡片；
    - **订阅**：监听 `work_items` 发布的 **`DefectStatusChangedEvent`**，当 `is_resolved == True` 时，通过 `work_item_links(target_type="suite_case")` 定位活跃未结轮次（`execution_suites.status != 'closed'`）中的 `fail/blocked` 执行项，校验该执行项关联的**全部缺陷均已解决**后置 `needs_retest = True` 并通知原执行人（部分修复仅展轻量进度不误报）。
- **全面租户隔离 & `project_id` 业务域自治**：
  - 所有新老接口强制校验 `tenant_id == current_user.tenant_id`、`is_deleted == False` 与对应 RBAC 权限；
  - 所有测试管理表（含 `case_module_configs`、`test_cases`、`execution_suites`、`tm_test_plans`、`tm_self_tests`、`tm_test_reports`）及对应 Pydantic Schema 的 **`project_id` 均允许 `UUID NULL`**，完整支持跨项目公共用例、公共模块树、独立套件与临时测试计划。

### 5.2 数据库迁移设计（单头线性演进，新增 6 张轻量领域表）

> **Alembic 版本号防撞规范**：当前仓库最新 `alembic heads` 为 **`v85_prompt_tenant_id`**。鉴于项目管理演进方案亦规划有迁移脚本，本方案在文档中采用占位符 **`v8x_test_mgmt_v2`**（16 字符 ≤ 32），实际开工落地时严格检查仓库当前最新 `alembic heads` 线性接链，杜绝双 head 分叉。

#### A. 存量 5 张表零破坏增量演进（彻底融合测试套件，消灭双表割裂）

| 存量表名 | 增量变更字段、外键与约束 | 演进价值 |
|---|---|---|
| **`case_module_configs`** | ① 将 `project_id` 从 `NOT NULL` 放宽为 **`NULL`**；同步放宽 `CaseModuleConfigCreate` 与 `GET /configs/modules` 的 `project_id` 必填校验 | 支持公共/无项目用例库模块树，对齐 v2.3 架构红线 |
| **`test_cases`** | ① `module_id: UUID NULL`（FK `case_module_configs.id ON DELETE SET NULL`）；<br>② `review_status: String(20) DEFAULT 'pending'`（`pending/approved/rejected`，与 `status` 解耦）、`review_comment: Text NULL`、`reviewed_by_id: UUID NULL`、`reviewed_at: DateTime NULL`；生命周期收口为 `active/deprecated`（去掉冗余 `draft`，新建默认 `status='active'` + `review_status='pending'`，编辑 `rejected` 用例保存自动重置 `pending`）；<br>③ `steps_json: JSONB NULL`（结构化分步，经 `CaseStepsCodec` 同步派生旧 HTML `steps`/`expected_result`）；<br>④ `platforms: JSONB DEFAULT '["web"]'`（多选适用端 `web/android/ios/api`）、`tags: JSONB DEFAULT '[]'`、`applicable_version: String(100) NULL`、`source_defect_id: UUID NULL INDEX`；<br>⑤ 清理模型重复 `case_type` 与 Schema 重复 `status`，取消 `TestCaseCreate.document_id` 必填校验；删除接口全部改**软删除**；<br>⑥ **一次性迁移回填**：存量 `status='已评审'` 回填 `review_status='approved'` 并归位 `status='active'`；存量 `status='draft'` 同步归位 `status='active'`；按老文本 `module` 自动创建 `case_module_configs` 一级节点并回填 `module_id`（此后 `module_id` 为唯一真源，`module` 为自动同步缓存） | 支撑双视角树、跨端复用、分步执行真源一致、连续评审可追溯驳回理由、存量老数据无缝接管、缺陷反哺用例与快照不丢失 |
| **`execution_suites`**（原测试套件 → 演进为 **计划轮次 / 独立套件**） | ① `plan_id: UUID NULL`（FK `tm_test_plans.id ON DELETE SET NULL`, INDEX）；<br>② `round_no: Integer DEFAULT 1`；<br>③ `suite_kind: String(20) DEFAULT 'standalone'`（`smoke/full/regression/standalone`）；<br>④ `platform_type: String(20) DEFAULT 'web'`（`web/android/ios/api/mixed`）+ `target_context_json: JSONB NULL`（环境 URL / APK / IPA / 绑定执行机与真机信息）；<br>⑤ `parent_suite_id: UUID NULL`（FK 自引用 `execution_suites.id ON DELETE SET NULL`，记录复测轮次血缘）；<br>⑥ `ai_session_id: UUID NULL`、`ai_batch_task_id: UUID NULL`、**`ai_dispatch_generation: Integer NOT NULL DEFAULT 0`**（每次派发或 `ai-stop` 原子 `+1`，防旧会话延迟/僵尸回包覆写新任务结果）；<br>⑦ `env_matrix: JSONB NULL`、`start_at`、`end_at`、`closed_at`（DateTime NULL）；统一状态机 `waiting_build/pending/in_progress/closed`（`closed` 后锁定禁改，支持 Reopen 审计）；<br>⑧ **`suite_id` 改用 PG Sequence** 消灭并发撞号；**ORM `suite_cases` 从 `lazy="selectin"` 改为 `lazy="select"`**（列表统计改走 SQL `GROUP BY`）；放宽 `ExecutionSuiteCreate/Response.project_id` 为 `Optional[UUID]` | **一表统管「三端计划多轮次」与「独立轻量套件」**，原生绑定提测包/真机靶标、Claude 会话与代次防漂移，彻底消除列表 OOM 与并发撞号 |
| **`suite_cases`**（原套件用例 → 演进为 **快照式执行项**） | ① **关键外键修复**：将 `case_id` 从 `NOT NULL + ON DELETE CASCADE` 改为 **`nullable=True` + `ON DELETE SET NULL`**；<br>② 入轮冻结快照列：`snap_case_number`, `snap_title`, `snap_module`, `snap_priority`, `snap_precondition`, `snap_steps`, `snap_steps_json`(JSONB), `snap_expected`（**迁移脚本一次性执行 `UPDATE suite_cases ... FROM test_cases` 回填存量老套件快照**）；<br>③ 执行扩展列：`executor_id: UUID NULL`（实际执行人 vs `assignee_id` 指派人）、`prev_result: String(20) NULL`、`step_results_json: JSONB NULL`、`attachments: JSONB DEFAULT '[]'`、`env_label: String(64) NULL`、`needs_retest: Boolean DEFAULT False`；<br>④ **AI 执行与复核溯源列**：`source: String(20) DEFAULT 'manual'`（`manual/ai`）、`ai_exec_status: String(20) DEFAULT 'none'`（`none/queued/running/done/unrunnable/error`）、`ai_skip_reason: Text NULL`、`review_status: String(20) DEFAULT 'none'`（`none/pending/confirmed/rejected`）、`ai_session_id: UUID NULL`、`ai_run_id: UUID NULL`；<br>⑤ **PostgreSQL 部分唯一索引**：`UNIQUE (suite_id, case_id, COALESCE(env_label, '')) WHERE case_id IS NOT NULL`（防止同轮同端重复入轮，同时允许 `case_id` 被删后快照留存） | 入轮冻结防污染、删用例不丢历史、老套件开箱有快照、分步打标、AI 可执行分拣与人工复核全闭环 |
| **`case_execution_records`** | ① **关键外键修复**：将 `case_id` 改为 **`nullable=True` + `ON DELETE SET NULL`**；<br>② `tenant_id` 列已由 `BaseModel` 存在，本次补建索引 `ix_case_execution_records_tenant_id` 并强制全量写入/过滤；<br>③ 新增 `suite_case_id: UUID NULL`（FK `suite_cases.id ON DELETE SET NULL`）、`snap_case_number: String(50) NULL`、`snap_title: String(200) NULL`、`from_status: String(20) NULL`、`to_status: String(20) NULL`、`step_results_json: JSONB NULL`、`env_label: String(64) NULL`；`attachments` 读取层兼容历史 `dict` 与新 `list` | 完整保留单条用例历次执行审计流水，即使删用例/删套件项仍可精准展示编号与标题 |

#### A+. 统一执行状态归一化映射表 & 必需复合索引
- **统一状态集（前后端与统计层唯一口径）**：`not_executed`（未执行）、`pass`（通过）、`fail`（失败）、`blocked`（阻塞）、`na`（不适用/延后）、`deprecated`（建议废弃）。
  - 历史值读写归一化映射：`executed` / `passed` → `pass`；`failed` → `fail`；`next_version` / `skip` / `skipped` → `na`；
  - **执行率** = `(total - not_executed) / total`；**正式有效通过率** = `confirmed_pass / max(total - na - deprecated, 1)`（仅计人工执行及人工已签收的 AI 结果，`review_status == 'pending'` 的 AI 结果单列为 **「含 AI 待复核预估通过率」**，杜绝未复核 AI 结论虚高正式通过率）。
- **性能复合索引（随 `v8x_test_mgmt_v2` 一次性建齐）**：
  - `ix_suite_cases_tenant_assignee_status (tenant_id, assignee_id, execution_status)` — 加速「待我执行的用例」与负载条统计；
  - `ix_suite_cases_tenant_suite_retest (tenant_id, suite_id, needs_retest)` — 加速「缺陷已修·待复测」行动卡与筛选胶囊；
  - `ix_suite_cases_tenant_suite_ai (tenant_id, suite_id, ai_exec_status, review_status)` — 加速「AI 执行覆盖看板条」与待人工复核队列；
  - `ix_test_cases_tenant_review_status (tenant_id, is_deleted, review_status)` — 加速「待我评审的用例」统计与连续评审拉取；
  - `ix_tm_self_tests_tenant_status (tenant_id, is_deleted, status)` — 加速开发自测待办聚合。

#### B. 新增 6 张轻量领域表（较 v1.0 消灭轮次平行表，同时补齐测试侧设备台账与回归用例集）

| 表名 | 核心职责 | 关键字段与约束 |
|---|---|---|
| **`tm_test_plans`** | 测试计划（版本/迭代统筹容器） | `id`, `tenant_id`, `seq`（PostgreSQL Sequence 原子生成 `TP-001`）, `project_id`(UUID NULL), `version_ids`(JSONB), `name`, `description`, `owner_id`, `status`(`planned`/`in_progress`/`completed`/`archived`), `lightweight`(bool), `require_self_test`(bool), `quality_gate_json`(JSONB，**仅存相对 `config_center` `tm.quality_gate.default`/版本门禁的差异覆盖项，为空自动继承**), `start_at`, `end_at`, `entry_criteria`, `exit_criteria`, `created_by_id`, `is_deleted` |
| **`tm_case_sets`** | 动态/静态回归用例集（兼用例库保存视图） | `id`, `tenant_id`, `project_id`(UUID NULL), `name`, `kind`(`filter` 动态筛选条件集 / `snapshot` 固定用例 ID 快照集), `filter_json`(JSONB 存模块/端/优先级/评审态/标签等筛选条件), `case_ids_json`(JSONB), `scope`(`shared`/`personal`), `created_by_id`, `is_deleted` |
| **`tm_test_devices`** | 测试侧自有设备台账（QA 自主维护，不依赖系统设置权限；与 `ui_devices` 共用物理维度排他锁 `lock:device:uid:*`） | `id`, `tenant_id`, `project_id`(UUID NULL), `alias`(String 如 `公用-小米14-Android14`), `platform`(`android`/`ios`/`hardware`/`desktop`), `model`(String), `os_version`(String), `device_uid`(String 存 ADB serial / iOS UDID / 资产编号，**PG 部分唯一索引 `UNIQUE (tenant_id, device_uid) WHERE is_deleted = false`**，允许软删后重登), `register_mode`(`host_discovered`/`manual`), `host_server_id`(UUID NULL 绑定执行机), **`connection_uri`(String(255) NULL 可选远程 ADB Server 如 `172.16.x.x:5037` 或 WDA Endpoint)**, `scope`(`shared`/`personal`), `custodian_id`(UUID NULL 保管人), `status`(`online`/`offline`/`manual_only`), `tags`(JSONB), `notes`(Text), `last_seen_at`, `created_by_id`, `is_deleted` |
| **`tm_self_tests`** | 开发自测 / 提测门禁主表 | `id`, `tenant_id`, `seq`（`ST-001`）, `project_id`(UUID NULL), `plan_id`(UUID NULL), `suite_id`(UUID NULL，关联执行套件/轮次), `version_id`(UUID NULL), `platform_type`(String DEFAULT `'web'`), `delivery_artifact_json`(JSONB 提测包/环境 URL/构建号), `name`, `status`(`pending`/`in_progress`/`submitted`/`accepted`/`rejected`/`abandoned`), `assignee_ids`(JSONB), `build_ref`(String 提测分支/构建号), `submit_note`, `reject_reason`, `reject_count`(int DEFAULT 0), `submitted_at`, `accepted_at`, `created_by_id`, `is_deleted`（**不设匿名可写 token**） |
| **`tm_self_test_items`** | 开发自测清单项 | `id`, `tenant_id`, `self_test_id`(FK CASCADE), `case_id`(UUID NULL FK SET NULL), `sort_order`, `snap_title`, `snap_steps`, `snap_steps_json`(JSONB), `snap_expected`, `snap_priority`, `result`(`untested`/`pass`/`fail`/`na`), `executor_id`, `remarks`, `attachments`(JSONB), `executed_at` |
| **`tm_test_reports`** | NovaDev 原生发布质量报告 | `id`, `tenant_id`, `seq`（`TR-001`）, `project_id`(UUID NULL), `plan_id`(UUID NULL), `suite_ids`(JSONB 支持聚合单轮或多轮套件), `version_id`(UUID NULL), `title`, `status`(`draft`/`published`), `release_decision`(`go`/`conditional_go`/`no_go`), `platform_decisions_json`(JSONB 按 Web/Android/iOS 分端放行结论与靶标/机型摘要), `gate_results_json`(JSONB 门禁逐项体检结果), `snapshot_json`(JSONB 四维融合冻结快照), `extra_defect_ids`(JSONB 手动补充缺陷), `auto_ref_json`(JSONB 关联的接口/UI/专项自动化批次 ID), `conclusion_md`(Text), `risks_md`(Text), `next_actions_md`(Text AI 下版本建议), `share_token`(String NULL UNIQUE), `share_expires_at`(DateTime NULL), `share_passcode_hash`(String NULL), `archived_knowledge_doc_id`(UUID NULL), `published_at`, `created_by_id`, `is_deleted` |

> **并发安全与删除策略**：
> - 所有人类可读编号（`TC-00001`、`TP-001`、`ST-001`、`TR-001`）统一采用 **PostgreSQL Sequence** 或租户级原子自增表（`INSERT ... ON CONFLICT DO UPDATE RETURNING`），严禁 `MAX(seq)+1` 造成并发撞号；
> - 移除套件内未执行用例采用硬删 `suite_cases`（释放唯一索引允许重新选入），已产生执行流水的删除仍完整保留于 `case_execution_records` 供审计。

### 5.3 后端模块化目录（扁平 3 层，清晰低耦合）

```text
backend/app/modules/test_management/
├── __init__.py                 # MODULE_MANIFEST（routes / events / ai_adapters / dashboard_providers / config_sections）
├── facade.py                   # 对外聚合门面（给首页/projects 版本门禁 get_version_test_gate_metrics/知识库/AI MCP 消费）
├── events.py                   # 发布自测/评审/报告事件 + 订阅 DefectStatusChangedEvent（关联全修且未结轮才标待复测）
├── ai_adapter.py               # 注册 tm_plan / suite(别名 execution_suite) / test_case / 需求文档 / 自测 / 报告上下文适配器（不与 api_testing 的 test_plan 撞名）
├── models.py                   # 新增 6 张 tm_* ORM 模型（含 tm_test_devices、tm_case_sets，与演进后的 test_case/execution_suite/suite_case 协同）
├── schemas.py                  # Pydantic 契约
├── service.py                  # 核心编排：入轮快照、建复测轮、两轮次精准 Diff、AI 复核 4 级风险分桶、代次校验、负载均衡分派、设备发现与排他锁、结轮回写废弃、自测门禁、四维报告快照与门禁判定
└── api/
    ├── __init__.py             # 统一路由挂载
    ├── overview.py             # /tm/overview/{action-queue,delivery-radar,insights}（3 层拆分防慢查询）
    ├── test_cases.py           # 用例库 CRUD / 模块树 / 动态回归集 / 批量粘贴快录 / 连续评审 / 缺陷反哺 / Excel & XMind
    ├── test_plans.py           # /tm/plans（测试计划统筹、关联轮次、门禁体检、复测轮派生）
    ├── execution_suites.py     # 从 api_testing 归位并升级：统一承载计划轮次 & 独立套件执行、负载分派、专注执行打标、AI 复核风险分桶、GET /tm/suites/{id}/compare 两轮 Diff、POST /tm/suites/{id}/ai-stop 强停释锁与代次递增
    ├── devices.py              # /tm/devices（测试侧设备台账 CRUD、扫描本人可见宿主机发现真机含降级、查看/强释 lock:device:uid:* 跨模块物理锁）
    ├── self_tests.py           # /tm/self-tests（开发自测单 + 提测/验收/打回闭环）
    ├── test_reports.py         # /tm/reports + /public/share/reports/{token}（3 视角快照 + 门禁 + 脱敏外链 + 归档知识库）
    ├── test_report_ai.py       # 升级为 AI 质量官（放行结论 + 遗留风险定级 + 脆弱模块洞察 + 下版本自动化建议）
    ├── requirement_docs.py     # 需求文档管理（附带用例覆盖率统计）
    ├── documents.py            # 文档上传解析
    ├── ai_generate.py          # AI 用例生成（支持结构化 steps_json 直入模块树）
    └── ai_review.py            # AI 用例评审
```

### 5.4 RBAC 权限码矩阵与角色默认授权（补齐历史裸奔鉴权）

在 `backend/app/core/init_db.py` 的 `DEFAULT_PERMISSIONS` 中保留既有 `case:*` 权限并增量注册新权限码，后端全量路由强制挂载 `check_permission(...)`（同步为 `/test-cases/export/template` 补齐登录态鉴权）：

| 子域 | 权限码（既有 + 新增） | 管控范围 | 默认角色建议 |
|---|---|---|---|
| **用例库** | `case:list:view` / `case:list:edit` / `case:list:delete` / `case:list:export`（既有）<br>`case:list:review`（新增） | 用例查看、新建/编辑/粘贴快录、软删除、导入导出、连续评审（通过/驳回） | QA 全量；DEV/PM/BA 可查看与参与评审 |
| **测试计划与套件** | `case:suite:view` / `case:suite:edit` / `case:suite:delete` / `case:suite:run` / `case:execution:view`（既有）<br>`case:plan:view` / `case:plan:edit` / `case:plan:delete`（新增） | 计划与轮次/套件 CRUD、选例、智能分派、专注执行打标、结轮回写废弃 | QA 全量；DEV/PM 只读查看 |
| **测试设备（测试侧自有）** | `case:device:view` / `case:device:manage`（新增） | 查全团队/个人测试真机台账、从本人可见执行机扫描发现真机、手工登记线下机、强释异常设备锁（**彻底脱离系统设置管理员权限**） | **QA 全员默认开放**；DEV 可只读查看 |
| **开发自测** | `case:self_test:view` / `case:self_test:edit` / `case:self_test:submit` / `case:self_test:review`（新增） | 自测单建单/编辑、开发勾选与提测、测试验收/打回 | QA 全量；**DEV 天然免 403**：持有 `case:self_test:submit` **或**本人位于该单 `assignee_ids` 中即可查看、勾选并提交提测 |
| **发布质量报告** | `case:report:view` / `case:report:edit` / `case:report:publish`（新增） | 报告草稿生成/刷新/AI 分析、正式发布、外链生成与撤销、推送飞书群 | QA 全量；DEV/PM/BA 只读查看已发布报告 |

> **向后兼容回退**：存量环境未手动勾选新权限码前，拥有 `case:suite:view/edit` 的用户自动兼容查看/管理测试计划与报告草稿，避免升级瞬间已有测试同学菜单突然消失。

---

## 六、前端性能与易用性硬约束（复刻缺陷重构 v3.1 的 60fps 手感）

1. **表格 60fps 渲染红线**：
   - 用例列表、执行队列、自测清单单元格平时仅渲染轻量文本与 `<a-tag>`，严禁在 50~100 行表格里预挂重型 `<a-select>` / `<a-dropdown>`，仅在点击编辑或打开抽屉时按需挂载；
   - 分屏抽屉打开瞬间直接用列表行缓存字段秒出首帧，再按 `requestSeq` 异步补拉分步详情/执行历史/关联缺陷，彻底消除白屏等待与快速连按串单。
2. **全局键盘交互与防误触规范**：
   - 用例库：`J`/`K` 上下切条、`C` 极速新建、`Esc` 逐层关闭（仅识别真实可见弹窗 `display !== 'none'`，绝不因历史隐藏 DOM 导致 Esc 永久失效）；
   - 连续评审模式：`A` 通过、`R` 驳回、`S` 跳过；
   - 专注执行台：`P` 通过、`F` 失败、`B` 阻塞、`N` 不适用、`D` 建议废弃、`J`/`K` 切条；
   - 统一通过 `isEditableTarget(e.target)` 在输入框 / 富文本 / 弹窗聚焦时自动屏蔽快捷键，绝不误触丢草稿。
3. **XSS 与 HTML 清洗**：
   - 富文本步骤、备注、AI 报告 Markdown 渲染统一经过前端 `safeHtml`（DOMPurify）清洗，严禁裸 `v-html`。
4. **URL 状态可分享 & 组件粒度控制**：
   - 选中用例、执行项、报告视角实时 `router.replace` 同步 query 参数，刷新不丢位置；
   - 严禁再造 2,000+ 行巨型单文件，拆分为高内聚组件：`CaseModuleTree.vue`、`CaseDetailDrawer.vue`、`CaseQuickPasteModal.vue`、`CaseReviewModeModal.vue`、`CasePickerModal.vue`、`SuiteWorkloadBar.vue`、`SuiteClaudeControlBar.vue`、`SuiteExecutionWorkbench.vue`、`ReportGateCard.vue`、`ReportSnapshotView.vue`、`ReportDefectPickerModal.vue`。

---

## 七、分阶段稳态实施路线图（M1 ~ M4 四大上线里程碑，细步可交付可回滚）

> **可交付里程碑收敛（降低长周期疲劳，每组均可独立部署 241 验证验收）**：
> - **🚀 M1 · 用例资产与行动指挥台焕新（Phase 0 + 1A + 1B，约 5.5 天）**：止血 7 处线上硬 Bug + 数据迁移 + 导航收口 + 用例库极速录入/连续评审/缺陷反哺 + QA/DEV/PM 行动概览；
> - **🚀 M2 · 三端计划执行与 Claude 自主跑测闭环（Phase 2A + 2B，约 7 天）**：计划/套件双 Tab 融合 + 测试设备台账与跨模块物理互斥锁 + 专注执行台 + 单轮直派 Claude 与 `SuiteClaudeControlBar` 实时管控复核；
> - **🚀 M3 · 三端自测门禁与发布决策中心（Phase 3A + 3B，约 6 天）**：开发自测提测包自动继承 + 按端质量报告（单一门禁真源 + 3 视角快照 + 脱敏外链）+ AI 按 Git Diff 智能建轮与根因预填；
> - **✨ M4 · 高阶资产沉淀与可视化（Phase 4，按需排期）**：Claude 跑通一键沉淀自动化 + 用例库 AI 体检 + 轻量化在线脑图 + 可选多端兼容执行矩阵。

| 里程碑 / 阶段 | 核心目标 | 交付清单 | 预估工作量 | 风险评估 |
|---|---|---|---|---|
| **M1 · Phase 0：架构纠偏与现存 Bug 止血** | 修复模块错位、数据安全与 7 处线上硬 Bug | ① `execution_suites.py` 迁入 `test_management`、`test_suites.py` 迁入 `api_testing`、`test_management/facade.py` 修正统计 `ExecutionSuite`（同步更新边界单测）；<br>② 修复 `ExecutionSuite` 真实通过率与执行率分离、`CaseExecutions.vue` 分页 Bug、`TestCase` 重复 `case_type` 与 Schema 重复 `status`；<br>③ 补齐 `test_cases` / `execution_suites` 租户隔离、软删过滤与既有 RBAC 权限校验；<br>④ 解除新建用例强绑需求文档限制，放宽 `ExecutionSuite` 与 `CaseModuleConfig` 的 `project_id` 必填 Schema | 0.5 ~ 1 天 | 极低（纯修复，零破坏） |
| **M1 · Phase 1A：数据迁移 + 导航收口 + 用例库核心焕新** | 打好稳定数据地基，收口统一 8 入口，先让日常写用例/查用例极致顺手 | ① 线性接在当前 `alembic heads`（现为 `v85_prompt_tenant_id`）后执行 `v8x_test_mgmt_v2` 迁移（演进 5 张存量表含 `case_id` `SET NULL`、`review_comment/reviewed_by_id/reviewed_at`、`ai_dispatch_generation`、存量快照/老「已评审」与 `draft`/文本模块一次性回填、三端与 AI 溯源字段 + PG Sequence + 6 张 `tm_*` 表含 `tm_test_devices` 部分唯一索引与 `connection_uri`、`tm_case_sets` + 5 组复合索引）；<br>② 补齐 `init_db.py` 新权限码（含 `case:device:*` 默认授 QA）与前端 `/login?redirect=` 安全回跳机制；<br>③ 左侧菜单收口为「测试管理」8 入口（含测试侧「测试设备」、AI **4-Tab** 工坊 + 保持全部 `/ai/*` 与 `/api-test/specialized-test` 老 URL 100% 直达）；<br>④ **用例库核心升级**：模块树（含环路检测）/需求树（右键直达 AI 生成用例）双视角 + `platforms` 多端标签 + 按端/优先级/评审态分组（Group By）+ 取消冗余 `draft` 单状态徽章 + 行内回车快录 + `CaseStepsCodec` 结构化 `steps_json` + 分屏抽屉 `CaseDetailDrawer`（`J/K` + 60fps）+ 软删除 | 2.5 ~ 3 天 | 低（存量数据 100% 兼容） |
| **M1 · Phase 1B：高效批录评审 + 回归用例集 + 行动概览初版** | 补齐高频批录/评审/回归集提效工具并上线角色自适应行动指挥台 | ① **Excel/飞书表格 `Ctrl+V` 多行粘贴快录**（RFC-4180 TSV 状态机解析多行单元格 + 预览条批量建结构化用例）；<br>② **动态/静态回归用例集（`tm_case_sets`）**：用例库一键存为保存视图/回归集；<br>③ **沉浸式连续评审模式**（`A/R/S` 快捷键 + 驳回原因落库与编辑自动重提复审 + 退出汇总通知）；<br>④ 缺陷详情页「一键沉淀回归用例」（`source_defect_id` + `work_item_links`）；<br>⑤ 上线新版 **「测试概览」行动指挥台**（QA/DEV/PM 角色自适应首屏重排 + 拆 `/action-queue`、`/delivery-radar`、`/insights` 3 个轻量接口） | 2 ~ 2.5 天 | 低 |
| **M2 · Phase 2A：测试计划 + 套件多轮次 + 测试设备页 + 专注执行台** | 彻底融通计划与现有测试套件，上线测试侧设备管理并打通研测双向闭环 | ① `ExecutionSuite.suite_cases` 切 `lazy="select"` + SQL 聚合与轻量列表 DTO；统一状态机与 `closed` 不可篡改锁（支持 Reopen 审计）；补齐 `tm_test_plans` + 三端靶标 `target_context_json` 与 `/testing/plans` 双 Tab（计划 / 独立套件，建计划默认连建第 1 轮）；<br>② **上线测试侧「📱 测试设备」（`/testing/devices`）**：支持手工登记真机台账、填写远程 `connection_uri`（远程 ADB Server / WDA）+ 从 QA 可见宿主机一键扫描发现真机（兼容老 Agent `unknown_action` 降级）+ 统一物理排他锁 **`lock:device:uid:*`** 与 `ui_devices` 跨模块互通 + 强释异常锁；<br>③ 共用选例器 `CasePickerModal`（按端筛选 + 1 秒选用 `tm_case_sets` 回归集）、入轮快照冻结、一键基于失败/阻塞建复测轮、测试员负载条与一键均分、结轮回写废弃；<br>④ **专注分屏执行工作台**（逐步骤 ✓/✗、全快捷键、未指派自动认领 + 乐观锁、合并步骤与备注截图提缺陷写双 `work_item_links`、公共用例提示选项目、关联自动化选环境重跑并展示参考徽标不静默覆写）；<br>⑤ 扩展 `DefectStatusChangedEvent(is_resolved/is_closed)` 并订阅，实现「**关联全部缺陷已修 + `status != 'closed'`** → 点亮待复测 → 复测通过 Toast 一键顺手关闭缺陷」全闭环 | 4 ~ 4.5 天 | 低~中低 |
| **M2 · Phase 2B：单轮次直派 Claude + 会话实时管控条 + 风险分桶复核** | 打通 AI 真正下场跑三端用例且原地可控、防幻觉防僵尸回包的核心闭环 | ① **`DomainRegistry` 零撞名归位**：将 `SUITE_PROVIDER`（`suite` + 别名 `execution_suite`）从 `api_testing` 迁回 `test_management/ai_adapter.py`，独立注册 `tm_plan` / `test_case`（绝不覆盖 `api_testing` 的 `test_plan`）；补齐 `facade.py` AI 写回方法；<br>② 实装 MCP 工具 `record_ai_test_result`（替换空壳 + **校验 `ai_dispatch_generation` 防僵尸回包**）+ 新增 `get_suite_cases_for_ai` / `upload_test_evidence` + 预置 `testing-ios-run` 技能；<br>③ `claude/batch_service.py` 新增 `create_session_for_suite()`（按三端与 `tm_test_devices` 含 `connection_uri` 选机、递增 `ai_dispatch_generation`、校验 `AIUserHostMapping` + `lock:device:uid:*` + iOS WDA 预检及半自动降级、支持自动共享协作者）；新增专有强停接口 **`POST /tm/suites/{id}/ai-stop`**（自增代次 + 四重释锁兜底）；<br>④ 专注执行台上线 **「⚡ 派给 Claude 执行」弹窗 + `SuiteClaudeControlBar.vue`（Owner/协作者分级权限：原地审批或提醒 Owner / 强停释锁 / 重建 CLI / 插话）+ 「🤖 AI 执行覆盖看板条」+ 「4 级风险复核分桶（`conflict > failed > evidence_missing > normal`，无证据通过禁混批量签收）」+ 双口径通过率 + 断点续跑** | 3 天 | 中低（完全复用既有 Claude 会话台与 MCP 底座） |
| **M3 · Phase 3A：三端开发自测门禁 + 核心发布质量报告 + 两轮精准 Diff** | 补齐提测交付门禁、两轮精准回归对比与可签发的按端质量报告闭环 | ① `tm_self_tests` / `tm_self_test_items` 后端 + 三端 `delivery_artifact_json`（验收开启轮次自动继承）+ 飞书 1v1 闭环 + 开发 `assignee_ids` 免 403 + **AI 一键生成提测 Checklist**；<br>② 质量门禁收口 `config_center` 单一真源（`tm.quality_gate.default`）+ `facade.get_version_test_gate_metrics` 对接 `projects`；新增只读 **两轮次精准 Diff（`GET /tm/suites/{id}/compare`：`regression/fixed/new/removed/changed/snapshot_changed/incomparable`）**；补齐 `work_items.facade.get_defect_report_stats` + `tm_test_reports` 后端 + **按端分栏 Go/No-Go 放行决策视图 & 研测追溯视图（含两轮 Diff + Git Commit Diff 渐进增强）& 脱敏白名单外链**（有效期、bcrypt 密码、Redis 5 次限流与一键撤销）；<br>③ 兼容原 `/test-report/summarize` 并新增 `/tm/reports/{id}/ai-analyze` 4 块 AI 质量官 + 飞书群决策卡推送 | 4 天 | 低 |
| **M3 · Phase 3B：AI 智能建轮次 + 根因预填 + 自动化深度融合** | 放大 NovaDev 研测+代码仓+AI 一体化降维优势 | ① 实装 **`draft_create_test_round`** 与「✨ AI 按 Git 代码改动精准圈选测试轮」+「缺陷修复累计自动建议回归轮」；<br>② 失败用例 **「🤖 AI 根因初诊 + 缺陷查重预填」**；<br>③ 补齐接口/UI/专项批次汇总 Facade 融入报告四维视图 + 模块质量热力图 + 预留 `knowledge` 归档钩子 + 补齐全量单元测试 | 2 ~ 2.5 天 | 低 |
| **M4 · Phase 4：高阶可视化与自动化资产转化（按需开启）** | 打造超越主流竞品的进阶体验 | ① **Claude 跑通一键沉淀为平台 `api_testing`/`ui_testing` 自动化场景**（挂 `automated_by`）；<br>② **用例库 AI 体检**（去重/废弃候选/逃逸缺陷补盲）；<br>③ **轻量化在线脑图视图（大纲/优先级双向同步 + 点击用例滑出 `CaseDetailDrawer` 编富媒体）**；<br>④ **可选多端兼容执行矩阵（`用例 × 端型` + 热力图）** | 3 ~ 4 天 | 极低（纯增量增强，不影响主流程） |

---

## 八、验收标准（上线前硬卡点）

1. **后端架构与核心业务单测（标准库 `unittest.TestCase`）**：
   - AST 模块边界与 `DomainRegistry` 零撞名检查：`test_management` 严禁直接导入 `Defect` 等跨域 ORM，全部走 `facade` 与 `EventBus`；`api_testing` 保持独占 `test_plan`（别名 `plan`），`test_management` 独占 `tm_plan`、`suite`（别名 `execution_suite`）、`test_case`，启动零覆盖冲突；
   - 存量套件、回填与快照留存验证：既有 `execution_suites` 数据零丢失且老快照已自动回填、存量 `test_cases` 的「已评审」与文本 `module` 一次性回填准确、`ExecutionSuite.suite_cases` 非 `selectin`（防 OOM）、`closed` 轮次强制禁止篡改（仅 Reopen 可解并写审计）、真实通过率与执行率/含 AI 待复核预估通过率准确分离、发起复测轮次不清空上一轮历史、**删除用例（软删或硬删）均不级联清空 `suite_cases` / `case_execution_records`**、唯一索引防止同轮同端重复入轮、`tm_test_devices` 部分唯一索引允许软删后同 `device_uid` 重登、模块树移动防环路、`CaseStepsCodec` 保证 `steps_json` 与旧 HTML 同步一致；
   - 三端与 AI 自主执行闭环验证：测试角色（非系统管理员）可正常在 `/testing/devices` 登记（含远程 `connection_uri`）与管理设备；老版 Host Agent 返回 `unknown_action` 时安全降级；`create_session_for_suite` 按 `web/android/ios` 校验 **`AIUserHostMapping` + 统一物理锁 `lock:device:uid:*`（与 `ui_devices` 跨模块互斥）+ iOS WDA 可用性（支持半自动降级）**；`SuiteClaudeControlBar` 按 Owner / `operate` / `view` 正确分层零 403；`POST /tm/suites/{id}/ai-stop` 强停递增 `ai_dispatch_generation` 并联动释放真机锁，旧代次迟到 `record_ai_test_result` 回包被精确拒收；AI 待复核队列按 `conflict > failed > evidence_missing > normal` 精准分桶且 `evidence_missing` 禁止混入批量签收；`GET /tm/suites/{id}/compare` 精准识别 `regression/fixed/snapshot_changed`；`tm_case_sets` 动态筛选集可随用例库实时解析；`review_test_execution` 保持 403 硬闸门；`draft_create_test_round` 严格经 `AIIntent` 确认后落库；
   - 权限与安全红线验证：全部 `test_management` 接口均强制 RBAC 与租户隔离；开发自测单未登录不可读写（但支持 `/login?redirect=` 登录后直达，拒绝开放重定向），指派开发无需超管权限即可勾选提测；报告外链仅限 `published`、字段白名单脱敏（严禁泄露账号密码/邮箱/内部路径）、bcrypt 密码 + Redis 限流 + 撤销即时生效；
   - 核心闭环与单一门禁真源验证：无需求文档/无项目均可建公共用例与模块树、结轮自动回写废弃、缺陷流转 `is_resolved=True` 触发 `DefectStatusChangedEvent` 仅在关联全部缺陷均解决且 `execution_suites.status != 'closed'` 时点亮待复测（复测通过支持 Toast 一键关缺陷）、`tm.quality_gate.default` 单一真源且 `facade.get_version_test_gate_metrics` 与报告结果 100% 一致、兼容原 `POST /api/v1/test-report/summarize` 调用方；
   - 模块开关降级验证：关闭 `work_items` / `api_testing` / `ui_testing` / `specialized_testing` / `ai_platform` / `knowledge` 任意组合时，前端隐藏对应区块、后端零异常安全降级。
2. **前端构建与端到端实测**：
   - `npx vue-tsc -b && npm run build` 0 错误；
   - 所有既有 URL（`/cases/list`、`/cases/suites`、`/cases/executions`、`/ai/documents`、`/ai/generate`、`/ai/review`、`/ai/generation-tasks`、`/ai/review-tasks`、`/api-test/specialized-test`）100% 兼容可达；
   - 端到端走通一个完整多端发布闭环：**AI 按代码改动圈选生成 Web/Android/iOS 测试轮次 → 开发填写三端自测提测单（附环境 URL / APK / TestFlight）→ 测试验收并自动继承靶标开启轮次 → 一键派发 Claude 自动建会话执行（Web 跑 Playwright、Android 占跨模块物理锁跑 ADB、不可跑项标 `unrunnable` 转人工）→ 测试管理台通过 `SuiteClaudeControlBar` 实时管控并人工复核签收 → 失败项合并截图 + AI 查重/定位嫌疑 Commit 提缺陷 → 开发修复后概览亮起「缺陷已修·待复测」→ 一键建复测轮通过并 Toast 一键顺手关缺陷 → 生成按端分栏放行质量报告 + AI 风险研判 → 推飞书群放行卡 + 脱敏加密外链分享**。

---

> **定稿状态（v2.6 最终实施蓝本）**：本方案已清零全部源码级硬冲突，完整吸收最新 `ai-work-testing` 与飞书/主流平台高 ROI 精华（AI 复核 4 级风险分桶、`ai_dispatch_generation` 防僵尸回包、两轮精准 Diff、动态回归用例集与 Group By、远程 ADB `connection_uri`），并补齐 **AI 不可执行（`unrunnable`）强制转人工复测** 及 6 项易用性与防呆闭环细节，可直接按 **M1（Phase 0+1A+1B）→ M2（Phase 2A+2B）→ M3（Phase 3A+3B）→ M4（Phase 4 按需）** 稳步推进实施。
