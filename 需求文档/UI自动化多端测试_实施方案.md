# UI 自动化测试实现方案（Web / Android / iOS）

## 0. 文档信息

| 项 | 内容 |
|---|---|
| 功能名称 | 多端 UI 自动化测试（Web + Android + iOS） |
| 所属大模块 | 「UI 自动化测试」（新建，与「接口自动化测试」并列的一级能力） |
| 核心技术 | Midscene.js（视觉驱动执行引擎） + Playwright（Web） + adb / WebDriverAgent（Android / iOS） |
| 状态 | 待评审 |

---

## 1. 背景与目标

### 1.1 背景

平台目前的接口自动化测试（HTTP/MQTT/WebSocket）已经比较成熟，但 UI 自动化测试能力还没有真正建立起来，且**只覆盖 Web**。移动端（Android/iOS 原生 App）完全是空白。

传统 UI 自动化的痛点很明确：

- **维护成本高**：基于 CSS/XPath 的元素定位，UI 稍微改版（换个 class、调整层级）就全线失效，团队大量时间花在"修选择器"而不是测试本身。
- **原生 App 更难自动化**：Android/iOS 原生界面没有 DOM，传统 Web 自动化工具用不了，通常需要 Appium + 平台特定的定位方式（resource-id / accessibility id），门槛高、脚本臃肿。
- **三端各自为战**：Web 用 Playwright，Android 用 Appium+UiAutomator，iOS 用 Appium+XCUITest，测试用例互不相通，同一个业务流程要写三遍。

### 1.2 目标

1. 用**同一套用例定义**（自然语言描述的操作步骤）驱动 Web、Android、iOS 三端的 UI 自动化，业务测试人员不需要理解 CSS 选择器或 Appium 定位语法。
2. 引入 **Midscene.js** 作为视觉驱动的统一执行层：截图 + AI 视觉理解来定位元素和判断执行结果，从根本上摆脱"选择器一变就挂"的脆弱性，同时天然打通三端（Midscene 对 Web/Android/iOS 提供同一套 API）。
3. 支持**多用户并发**跑各自的 UI 测试，移动端设备是稀缺资源，需要有排队/占用机制，不能互相抢设备导致执行冲突。
4. 执行过程可观测：每一步的截图、AI 的判断依据都要留痕，方便定位失败原因、区分"真的是 Bug"还是"AI 判断错了"。
5. 与现有的测试计划、执行记录、通知等基础设施打通，用户不需要学习一套全新的操作范式。

### 1.3 非目标（本期不做）

- 不做代码级的用例编写方式（不支持手写 Playwright/Appium 脚本），统一走自然语言/结构化步骤定义。
- 不做设备云/云真机接入（本期假设设备是自己连接管理的本地/局域网设备，不对接第三方云测平台）。
- 不做视频录制/回放这类锦上添花功能，优先保证截图级别的可观测性。

---

## 2. 总体架构

```
┌─────────────────────────────────────────────────────────────────┐
│  前端 (Vue)                                                       │
│  · 场景编排器：自然语言 authoring / 结构化 authoring               │
│  · 设备管理、Agent 监控、执行记录（截图+AI推理过程）                │
└───────────────────────────────┬───────────────────────────────────┘
                                 │ REST API
┌───────────────────────────────▼───────────────────────────────────┐
│  后端 (FastAPI / Python)                                          │
│  · 场景/步骤 CRUD、执行触发、Agent 注册与心跳、设备管理             │
│  · 只负责编排与状态管理，不直接执行任何 UI 操作                     │
└───────────────────────────────┬───────────────────────────────────┘
                                 │
┌───────────────────────────────▼───────────────────────────────────┐
│  Redis                                                            │
│  · Agent 注册表（心跳 + TTL，掉线自动下线）                        │
│  · 任务队列（Stream：多 Worker 消费 + ack + 失败重投）             │
└───────────────────────────────┬───────────────────────────────────┘
                                 │
┌───────────────────────────────▼───────────────────────────────────┐
│  UI Agent Worker（Node.js，可多实例部署，各自绑定一批设备）         │
│  · 注册自己支持的平台 + 绑定设备，定时心跳                          │
│  · 从队列领任务，校验/占用设备                                     │
│  · 用 Midscene.js 驱动 Playwright(Web) / adb(Android) / WDA(iOS)  │
│  · 每步执行完通过 HTTP 回调后端上报结果（截图/AI推理/成败）         │
└───────────────────────────────┬───────────────────────────────────┘
                                 │
                    ┌────────────┼────────────┐
                    ▼            ▼            ▼
                  浏览器      Android 设备   iOS 设备/模拟器
              (Playwright)  (adb + Midscene) (WDA + Midscene)
```

**分层职责说明**：

- **后端只做"调度大脑"**，不执行任何浏览器/设备操作——这样 Python 后端和实际执行环境完全解耦，Worker 崩溃/重启不影响后端稳定性，反之亦然。
- **Redis 是连接后端和 Worker 的唯一纽带**：Agent 靠 Redis 心跳证明"我还活着"，任务靠 Redis 队列保证"一定有人执行、执行完有确认"。
- **UI Agent Worker 是真正干活的角色**，之所以必须是 Node.js 进程，是因为 Midscene.js 是 Node/TS 库，Python 没有等价能力；Worker 通过 HTTP 回调把结果写回后端，而不是直接连数据库——保持"后端管数据、Worker 管执行"的边界清晰，也方便 Worker 独立扩缩容、独立发版。

---

## 3. 核心设计理念

### 3.1 视觉驱动，跨端统一

Midscene.js 的核心能力是"给一张截图 + 一句自然语言指令（如"点击登录按钮"），AI 自己找到目标并执行"，不依赖 DOM 结构或 Appium 的原生控件树。这意味着：

- 同一句 "点击登录按钮" 的指令，在 Web、Android、iOS 上都能生效，只是背后驱动的执行器不同（Playwright / adb / WebDriverAgent）。
- 界面改版（按钮换个位置、换个颜色）通常不会让用例失效，因为 AI 是"理解语义"去找元素，不是死板匹配一个选择器字符串。
- 原生 App 场景不再需要死磕 resource-id/accessibility id，大幅降低移动端自动化的门槛。

### 3.2 场景即数据，用例定义结构化存储

一个 UI 测试场景 = 一组有序的步骤，每个步骤是一条自然语言指令（+ 可选的动作类型提示、输入值、断言）。步骤定义是纯数据（JSON），不是代码，天然支持：可视化编辑、批量导入导出、AI 自动生成、版本追溯。

### 3.3 Agent 化执行，水平扩展 + 设备排队

执行能力被抽象成"Agent"——一个 Agent 就是一个 UI Agent Worker 实例，声明自己能跑哪些平台、绑定了哪些设备。调度层根据"场景要求的平台/设备" + "当前空闲的 Agent/设备"做匹配：

- Web 场景不需要绑定具体设备，任意在线的 Web Agent 都能接，弹性扩容。
- Android/iOS 场景必须绑定到真实连接的设备，设备被占用时任务在队列里排队等待，不会出现两个测试抢同一台手机的情况。

### 3.4 自然语言优先的用例编写方式

用户可以像"跟 AI 聊需求"一样描述一个测试场景（"测试用户登录后修改头像"），由 AI 拆解成具体的分步指令；也可以手动逐步搭建。两种方式产出的是同一种数据结构，可以互相转换、混合使用（AI 生成骨架，人工微调细节）。

---

## 4. 数据模型设计

| 表 | 说明 | 关键字段 |
|---|---|---|
| **TestScenario** | 一个 UI 测试场景 | `platform`(web/android/ios)、`device_requirement`(JSONB，可选指定设备/自动分配)、`app_launch_policy`(JSONB，可选 `no_reset`/`full_reset`/`app_install_url` 等 App 初始化策略)、原有 name/description/steps 关联不变 |
| **TestStep** | 场景内的一个步骤 | `step_type`支持 `ui_action`(UI视觉动作) 和 `http`(接口请求步骤，支持 API+UI 混合编排)；`step_config` 为 Midscene 风格 JSON：`instruction`(自然语言指令)、`action_hint`(tap/input/scroll/swipe/assert/assert_visual_precision/wait 等提示)、`value`(输入值，支持变量插值)、`assertion`(可选，AI 视觉断言指令)、`design_frame_id`(可选，绑定确定性 UI 比对设计稿 ID) |
| **TestExecution** | 一次场景执行记录 | 新增 `platform`、`device_id`(实际使用的设备)；沿用现有的执行状态/耗时/统计字段 |
| **UIDevice** | 设备/浏览器环境登记 | `platform`、`status`(idle/busy/offline)、`config`(JSONB，平台差异化：Web 是浏览器类型/视口，Android 是 adb 序列号/App 包名，iOS 是 UDID/Bundle ID/WDA 地址)、`agent_id`(当前归属哪个 Agent 管理)、`concurrency_limit`(Web 默认不限，移动端默认 1) |
| **UIAgentInstance** | UI Agent Worker 的持久化注册记录 | `agent_type`、`host`、`capabilities`(支持的平台列表)、`max_tasks`/`current_tasks`、`last_heartbeat_at`（实时匹配走 Redis，这张表是管理页面查看"在线 Agent"用的持久化副本） |
| **UIElement**（可选） | 复用元素库 | 新增 `target_platform`；定位方式复用已有的"AI 语义描述"类型，不需要 CSS/XPath |

---

## 5. 举例：一个完整 UI 测试用例是怎么构建的

以"测试用户登录后能看到个人资料"为例，说明 `TestScenario` 和 `TestStep` 具体存的是什么、怎么拼成一次完整的测试——这一节是给评审时"落地到数据长什么样"用的具体参照。

### 5.1 先建 TestScenario（场景本身）

```json
{
  "id": "8f6e2b10-...",
  "name": "登录并查看个人资料",
  "description": "验证使用测试账号登录后，能正确进入个人中心并看到用户昵称",
  "category": "ui",
  "platform": "web",
  "device_requirement": null,
  "app_launch_policy": {
    "reset_mode": "no_reset"
  },
  "variables": { "test_username": "qa_demo", "test_password": "Aa123456" },
  "status": "draft"
}
```

- `platform` 决定这个场景由哪类 Agent/设备执行；`device_requirement` 留空表示"自动分配任意空闲的 web Agent"，不强制绑定某一台。
- `variables` 是场景级变量，步骤里用 `{{test_username}}` 这样的写法引用，和现有接口测试的变量机制保持一致。

### 5.2 再按顺序建 TestStep（场景里的每一步）

| # | step_type | instruction（自然语言指令） | action_hint | value | 说明 |
|---|---|---|---|---|---|
| 1 | http | 调接口生成测试 Token 与临时用户 | — | — | 前置接口步骤：通过 API 快速准备测试数据，避免耗时的 UI 注册流程 |
| 2 | ui_action | 打开登录页 | navigate | `https://app.example.com/login` | 起始 UI 动作，navigate 类不需要"找元素"，直接跳转 |
| 3 | ui_action | 在用户名输入框填入账号 | input | `{{test_username}}` | AI 视觉定位"用户名输入框"，不需要知道它的 CSS class |
| 4 | ui_action | 在密码输入框填入密码 | input | `{{test_password}}` | 同上 |
| 5 | ui_action | 点击登录按钮 | tap | — | AI 定位"登录"字样的按钮并点击 |
| 6 | ui_action | 断言页面已跳转到个人中心，并显示欢迎语 | assert | — | 视觉断言，不依赖具体 DOM 结构 |
| 7 | ui_action | 比对当前个人中心页面与设计稿规范 | assert_visual_precision | — | 确定性视觉比对断言：触发与已绑定 `design_frame_id` 的像素/布局比对 |

对应落库的 `TestStep.step_config`，以第 5 步"点击登录按钮"为例：

```json
{
  "type": "ui_action",
  "instruction": "点击登录按钮",
  "action_hint": "tap"
}
```

第 7 步"确定性视觉比对断言"：

```json
{
  "type": "ui_action",
  "instruction": "确认个人中心页面符合设计稿规范",
  "action_hint": "assert_visual_precision",
  "design_frame_id": "c9a71b2d-..."
}
```

七条 `TestStep` 记录，`order_index` 依次是 0-6，`scenario_id` 都指向上面那个场景——这就是"一个完整 UI 测试用例"在数据库里的样子：**一条 TestScenario + N 条有序的 TestStep**。

### 5.3 跨端复用：同一份步骤，换个平台就能跑

如果要在 Android 原生 App 上测试同一个业务流程，**不需要重写步骤**，只需要：

1. 复制这个场景（或新建一个 `platform=android` 的场景，复用同一组 `instruction` 文案）；
2. 把第 2 步的 `navigate` 换成"启动 App"（Android 场景不需要 URL，Worker 会用 adb 拉起指定包名的 App）；
3. `device_requirement` 指定一台已登记的 Android 设备（或留空自动分配）。

第 3-7 步的自然语言指令**原封不动**——"在用户名输入框填入账号""点击登录按钮""确认页面显示昵称"，这几句话对 Web 和 Android 的 AI 视觉理解同样有效。这正是"跨端统一"的落地方式：跨平台不是靠维护三套选择器，而是复用同一份对人也友好、可读的指令文案。

### 5.4 执行后：一次 TestExecution 串起所有步骤的结果

场景执行一次，产生一条 `TestExecution` 记录（含 `platform`、实际用的 `device_id`、总耗时、通过/失败步骤数）；每个 `TestStep` 这次执行的结果（截图路径、AI 判断依据、确定性 UI 比对分值、成功/失败）挂在这条执行记录下。前端执行记录页展示的，就是"`TestExecution` + 逐步 `TestStep` 结果"这两层数据拼出来的完整报告。

---

## 6. 运行流程

```mermaid
sequenceDiagram
    participant U as 用户
    participant FE as 前端
    participant BE as 后端 (FastAPI)
    participant R as Redis(注册表+队列)
    participant W as UI Agent Worker
    participant D as 目标设备/浏览器

    U->>FE: 新建场景(选平台+设备)，编写/AI生成步骤
    FE->>BE: 保存 TestScenario + TestStep
    U->>FE: 点击"执行"
    FE->>BE: POST /executions/execute
    BE->>BE: 创建 TestExecution(status=queued)
    BE->>R: 任务入队(XADD，附带 LLM 配置与超时)，立即返回 execution_id
    FE->>BE: 轮询执行状态

    loop Worker 主循环
        W->>R: 心跳，声明在线+空闲设备
        W->>R: 消费任务(XREADGROUP)
        W->>W: 校验/占用所需设备，依据 app_launch_policy 初始化设备环境
        W->>D: Midscene 驱动执行第 N 步
        D-->>W: 截图 + 执行结果
        alt 步骤绑定了 design_frame_id
            W->>BE: 触发后端确定性 UI 比对引擎校验
        end
        W->>BE: 回调上报该步骤结果(截图/AI推理/成败/比对率)
        BE->>BE: 写入 TestStep 执行结果
    end

    W->>BE: 上报 TestExecution 终态，释放设备
    FE->>BE: 轮询获取最终结果
    BE-->>FE: 返回完整执行记录(逐步截图+推理过程+UI比对率)
```

---

## 7. 关键设计点详解

### 7.1 设备/Agent 调度与并发排队

- Agent 启动时向 Redis 注册自己支持的平台和绑定设备，定时心跳，心跳过期（TTL）自动判定离线，调度层不会把任务派给一个已经挂掉的 Agent。
- 任务入队时携带 `device_requirement`；Worker 领到任务后先尝试占用匹配的设备（原子操作，避免多个 Worker 抢同一台设备），占用失败则任务重新回到队列等待。
- Web 类任务不需要设备占用这一步，直接开新的浏览器上下文执行，天然支持高并发。

### 7.2 Midscene 集成方式

每个步骤的执行都是"截图 → 交给 Midscene 的 AI 视觉能力 → 定位并执行动作 → 再截图确认结果"的循环。`action_hint` 字段（tap/input/scroll 等）是给 AI 的提示，减少歧义、加快定位速度，但核心还是自然语言 `instruction` 在驱动。断言同理——用自然语言描述"预期看到什么"，而不是断言某个具体的 DOM 属性值。

### 7.3 执行结果回传与可观测性

每一步执行完，Worker 都会把当时的截图、AI 的"思考过程"（为什么判断这是登录按钮、为什么认为断言通过/失败）一起上报，前端逐步展示。这样测试失败时，人工复核能立刻看出是"页面真的有问题"还是"AI 这次判断错了"，两者的处理方式完全不同（前者是缺陷，后者是重跑或优化指令描述）。

### 7.4 跨语言解耦

Worker 是 Node.js 进程，后端是 Python，两者只通过 HTTP（Worker 主动回调）+ Redis（心跳/队列）通信，任何一方都可以独立升级、独立扩容，不需要跨语言共享代码或数据库连接。

### 7.5 任务可靠性与超时回收机制 (Timeout & Claiming Sweeper)

- **Redis Stream 消费确认 (ACK)**：Worker 处理任务时使用 `XREADGROUP`，成功执行完毕后向 Redis 发送 `XACK`。
- **步骤级超时 (`step_timeout`)**：每个 UI 步骤默认配置 60s 超时时间，超时的步骤被 Worker 标记为 Error 并放弃后续步骤，立即终结本次执行，防止因为 AI 循环重试导致无限挂起。
- **场景级超时 (`execution_timeout`)**：单次场景全局超时限制（默认 10 分钟），后端调度器超过该时间强制收回任务。
- **孤儿任务超时回收 (Sweeping)**：后端启动守护协程，定期扫描 Redis Stream 挂起的 `PEL` (Pending Entries List) 任务。如果某个任务分配给 Worker 后，Worker 超过心跳 TTL 未 ACK 且未上报进度，Sweeper 自动通过 `XCLAIM` 将任务重新投递给其他在线 Worker，避免任务“石沉大海”。

### 7.6 移动端 App 生命周期与初始状态策略 (App Lifetime & Reset Policy)

为解决原生 App 测试中首次启动、引导页、权限拦截及缓存清理等问题，在 `TestScenario` / `UIDevice` 级别支持配置 `app_launch_policy`：
- `no_reset`：保持 App 现有登录态与应用缓存（适合跨场景连续测试）。
- `full_reset`：每次执行前先调用 `adb shell pm clear <package>` 或 WDA 清空命令，重置为全新安装初始状态。
- `app_install_url`：可选。若配置了包体下载 URL，Worker 在跑用例前会自动 `adb install -r` 覆盖安装最新版本。

### 7.7 系统权限与弹窗自动处理机制 (System Alert & Permission Auto-Handling)

系统权限弹窗（如"允许访问位置"、"允许发送通知"、"信任此设备"）会打断 Midscene 的视觉判断，Worker 增加防干扰机制：
- **Android 端**：在 Worker 绑定设备初始化时，预先通过 `adb shell pm grant <package> <permission>` 自动授予常用权限。
- **iOS 端**：~~启动 WebDriverAgent (WDA) 时传入 `autoAcceptAlerts: true`，由 XCUITest 原生防打扰机制自动接受权限弹窗~~
  **【二期实现时更正】这是一期设计阶段没有查实际 API 写的假设，跟 `@midscene/ios` 真实 API
  对不上——真实机制是往 `agentFromWebDriverAgent({ aiActionContext })` 传一句自然语言提示
  （如"遇到系统权限/通知弹窗自动点击允许"），让 AI 在规划阶段就把这个当成上下文认知去处理，
  不是一个布尔开关。已按真实 API 实现，见 `ui-worker/src/executor.ts::buildIosAgent()`。

### 7.8 API + UI 混合编排与变量流转 (Hybrid API & UI Test Orchestration)

纯 UI 操作准备测试数据极耗时间（如靠 UI 点击 10 步注册新用户）。平台支持在 UI 场景中植入 `step_type = http` 步骤：
- 在 UI 步骤前，可以先运行 1~N 个 HTTP 接口步骤，调后端接口创建测试账号、生成测试订单或刷新数据库。
- 接口步骤提取的变量（如 `{{token}}`、`{{order_no}}`）自动流入全局变量池，后续 UI 步骤可在自然语言指令或 `value` 字段中用 `{{token}}` 自由插值引用。

### 7.9 截图与产物存储生命周期管理 (Screenshot Lifecycle & Retention Policy)

避免 UI 测试产生的海量截图填满服务器磁盘：
- **存储路径规则**：截图统一存储于 `storage/ui_artifacts/{execution_id}/{step_id}_before.png` 和 `_after.png`。
- **静态资源 Endpoint**：FastAPI 提供 `/storage/ui_artifacts/` 静态路由，配合前端以图片 Carousel 方式逐帧播放执行过程。
- **定时清理策略 (Retention Policy)**：支持在后台配置“截图保留天数”（默认 30 天）。后端后台任务每天轮询清理超出保留期的图片文件，只保留数据库中的文本日志与比对结果。

### 7.10 与现有 UI 比对测试（Design Frame Comparison）的确定性打通方案

为兼顾“流程操作能否走通（Midscene AI 概率性判断）”与“关键页面视觉是否符合设计规范（确定性阈值判断）”：
- 用户在编排 UI 自动化步骤时，可以在关键视觉断言步骤（如“个人中心页”、“首页”）中，显式绑定已有的设计稿帧 `design_frame_id` (`UIDesignFrame`)。
- 当 Worker 执行到该步骤并捕获截图后，在将截图交给 Midscene 校验的同时，**自动触发后端已有的 `ui_comparison` 比对引擎**，计算与设计稿的像素/布局差异率及预警/失败阈值。
- 执行报告中不仅显示“AI 操作通过/失败”，还附带“设计稿视觉符合度比对分值”，实现确定性与 AI 灵活性的完美结合。

### 7.11 AI 模型配置与 Key 动态透传 (Dynamic LLM Config & Key Injection)

Worker 镜像内部**不硬编码**任何 OpenAI / Qwen 等大模型的 API Key：
- 后端从现有的 `AIModelConfig`（平台 AI 模型配置）中提取当前激活的视觉大模型配置（含 `provider`、`model`、`api_key`、`base_url`）。
- 后端将任务投递至 Redis Stream 时，将模型配置动态加密打包在任务 Payload 中。
- Worker 领到任务后，使用 Payload 中透传的模型配置初始化 Midscene 的 LLM 实例，支持全平台 AI 大模型的动态切换与集中控权。

---

## 8. 前端方案

- **场景编排页**：新建场景时选择平台（Web/Android/iOS）和设备（指定或自动分配）；步骤编辑改成"自然语言指令"为主的输入框，附加动作类型提示下拉，不再需要用户理解 CSS/XPath。支持插入 HTTP 接口步骤与绑定确定性 UI 比对设计稿。
- **AI 生成步骤模式**：输入一句测试目标（如"测试用户登录后修改头像"），AI 自动拆解生成分步指令，用户可以在生成结果上继续编辑微调。
- **设备管理页**：查看/登记设备（Android 序列号、iOS UDID/WDA 地址等），查看设备在线状态和当前占用者。
- **Agent 监控面板**（管理员）：查看当前在线的 Worker、各自负载和绑定的设备。
- **执行记录页**：逐步展示截图 + AI 推理过程 + 确定性 UI 比对率分值，失败步骤高亮，方便快速定位问题。

---

## 9. 方案优势

1. **真正的跨端统一**：同一套自然语言用例定义，三端复用，不用为每个平台各写一遍测试逻辑。
2. **大幅降低维护成本**：视觉驱动摆脱了"选择器一变就挂"的传统痛点，尤其对没有 DOM 的原生 App 场景是刚需能力，而不是锦上添花。
3. **业务人员也能写用例**：自然语言描述操作步骤，不需要懂前端选择器或 Appium 定位语法，测试用例的编写门槛显著降低。
4. **支持多用户并发、设备自动排队**：Agent + 队列的架构保证移动端这种稀缺资源不会被抢占冲突，同时 Web 端可以弹性扩容支撑高并发。
5. **可观测性与精准归因**：每步都有截图、AI 推理依据留痕及确定性 UI 比对分值，排查问题效率高，能精准区分"真 Bug"、"视觉偏离"和"AI 误判"。
6. **架构解耦、易扩展**：后端只做编排，执行层独立成 Worker，未来接入更多平台（如 HarmonyOS，Midscene 已支持）或云真机，只需要扩展 Worker，不需要动后端核心逻辑。
7. **复用现有基础设施**：执行记录、测试计划、通知及 UI 比对引擎沿用平台已有能力，用户操作范式和接口自动化测试保持一致，学习成本低。

---

## 10. 待评审 / 风险点与已确认解决方案

- **视觉定位准确率**：Midscene 纯视觉方案在界面元素密集、样式相似度高的场景下，识别准确率需要实测评估。通过 `step_timeout` (60s) 和失败重试/降级机制兜底。
- **iOS 环境搭建成本**：WebDriverAgent 依赖 Xcode 编译签名，环境搭建比 Android（adb 免驱动即插即用）复杂，需要提前规划好由谁维护证书和 WDA 服务。
- **系统弹窗与物理设备干扰**：通过 Android `adb pm grant` / 守护协程与 iOS WDA `autoAcceptAlerts: true` 自动化拦截处理系统弹窗。
- **判断范式和"UI 比对测试"模块的结合**：已明确采取“显式绑定 `design_frame_id`”方案，在步骤中绑定设计稿，由 `ui_comparison` 引擎完成确定性阈值校验，各司其职。
- **AI 成本与 Key 管理**：后端的 `AIModelConfig` 集中管控 Key 并动态下发至 Worker，Worker 镜像无敏感信息硬编码。

---

## 11. 分期实施建议

| 阶段 | 内容 |
|---|---|
| 一期 | 打地基：Agent 注册表 + 任务队列 + Worker 骨架，先只支持 Web，对接平台已有 `AIModelConfig`（动态透传 LLM 节点与 Key），验证整条链路（含前端场景编排、HTTP+UI 步骤混合执行、截图与结果展示）能跑通 【已实现】 |
| 二期 | 移动端接入：Android（adb + Midscene）、iOS（WebDriverAgent + Midscene）分别在 Worker 内扩展执行分支，增加 App 生命周期与系统弹窗自动拦截 【已实现，见第 14 节】 |
| 三期 | 体验与集成完善：设备管理页、Agent 监控面板、AI 自动生成步骤模式、显式绑定设计稿的确定性 UI 比对判定、超时回收与截图生命周期自动清理 【已实现，见第 13 节】 |

一期是最小可行版本，优先级最高：验证"自然语言指令 + Midscene 视觉驱动 + Agent 调度"这套核心架构是否成立，比一上来就三端并进风险更可控。

---

## 12. 现状盘点、复用/放弃清单与一期工程拆解（评审后补充）

> 本节是方案评审后、动工前的落地梳理：盘点代码库里已有什么、能复用什么、该放弃什么，并把一期拆到文件级任务。核心结论：**代码库里没有一条完整跑通的 UI 自动化链路**，但有相当一部分"调度大脑"和"确定性比对"层面的基础设施可以直接复用，不用从零建。

### 12.1 现状盘点

- `backend/app/core/ui_executor/`（`hybrid_engine.py`/`agent.py`/`engine.py`/`browser.py`）当年是一次未完成的自愈型 UI 执行引擎实验，`hybrid_engine.py` 引用了根本不存在的 `StepType.AI_EXPLORE` 枚举值、`engine.py::UIExecutorEngine` 全仓 grep 确认从未被实例化过——**已判定废弃并删除**（`browser.py`/`engine.py`/`hybrid_engine.py`；`agent.py` 因被 `ui_test_service.py`/`services/ui/runner.py` 实际引用而保留），删除时经过全仓依赖检查，零回归。
- 主场景执行调度器 `backend/app/core/executor/runners.py::get_runner()` 对 `step_type="ui_action"`（`StepType.UI_ACTION` 的值）**没有任何处理分支**，落到 `else: raise ValueError`。也就是说前端 `frontend/src/views/ui-test/UIScenarios.vue`（已有场景 CRUD + "执行"按钮，调用 `/executions/execute`）今天点执行会直接报错——这是一期需要顺带修复的真实 bug，不是本方案引入的新问题。
- `runners.py` 里已有 `elif step_type in ("ui", "ai_explore")` 分支，指向 `services/ui/runner.py::get_ui_runner()`，但这条服务的是 `AIUIAutomation.vue`（"AI 自动化"聊天式自由探索页，走独立的 `UITestTask` 模型体系），跟本方案 `TestScenario`/`TestStep` 体系下的 `ui_action` 步骤是两回事，**不合并**。

### 12.2 复用清单（均已用源码核实）

| 现有能力 | 位置 | 复用方式 |
|---|---|---|
| Redis 客户端 | `backend/app/core/redis.py`（`redis.asyncio`，已用于调度器分布式锁） | Agent 注册表 + 任务队列复用同一个 Redis 实例的连接配置 |
| Agent 调度设计 | `backend/app/services/agent_service.py`（`AgentType/AgentInfo/AgentRegistry`，docstring 原话就是"生产环境用 Redis"） | 内存 dict 换成 Redis 实现，数据结构和调度规则（sticky→协议→类型→最小负载）原样保留，对外接口签名不变 |
| 步骤执行器插件接口 | `backend/app/core/executor/runners.py`（`BaseRunner.execute()` 抽象方法 + `get_runner()` 工厂，约 1518-1540 行） | 新写 `UIActionRunner(BaseRunner)`，让 `ui_action` 步骤成为该调度器的正规插件 |
| APScheduler 定时任务 | `backend/app/services/scheduler.py`（已注册"清理旧通知"等真实 cron job） | 截图保留期清理任务直接注册进这里，不新起进程 |
| AI 模型配置 + LLM 抽象 | `backend/app/models/config.py::AIModelConfig`（已有 `is_default_ui_automation` 字段）+ `backend/app/services/ai/generator.py::BaseLLM` | 任务下发给 Worker 时直接序列化 provider/model/api_key/base_url，不另造配置体系 |
| 执行结果存储层级 | `backend/app/models/execution_details.py`（`ScenarioExecution → IterationExecution → StepExecution`，`response_data` 为 JSONB） | Worker 回传的截图路径/AI 推理过程写进 `StepExecution.response_data`——这正是 `ui_comparison.py` 里悬置已久的 `_resolve_scenario_screenshot` TODO 一直在等的数据源，本方案顺带填上 |
| 确定性 UI 比对引擎 | `backend/app/services/ui_comparison/engine.py::run_comparison()`（纯函数，非 HTTP-only） | 后端收到 Worker 回调、发现步骤绑定 `design_frame_id` 时直接 import 调用 |
| 执行实时推送 | `backend/app/api/v1/execution.py::ConnectionManager`（WebSocket） | UI 步骤执行进度复用同一套推送 |
| 自愈元素库的"钩子" | `backend/app/models/ui_element.py::LocatorType`（已有 `AI_PROMPT`/`VISUAL` 两个**定义了但从未被读写**的枚举值） | 可选：`instruction` 存成 `AI_PROMPT` 类型的 `UIElementLocator`，一期可不做 |
| 前端入口 | `frontend/src/views/ui-test/UIScenarios.vue`（已有场景 CRUD） | 新功能挂在这个已有入口下扩展，**不新开顶级导航** |

### 12.3 放弃/不碰清单

- `backend/app/core/ui_executor/{browser,engine,hybrid_engine}.py` —— 已删除，不恢复
- `runners.py` 里 `elif step_type in ("ui", "ai_explore")` 分支 —— 保留给 `AIUIAutomation.vue`，不复用给 `ui_action`
- `services/ui/runner.py::_resolve_ai_semantic()` 里"暂时占位"的自愈兜底逻辑 —— 不修，不在本方案范围

### 12.4 一期文件级任务拆解

**数据库**（新增一份 Alembic 迁移，follow `v42_*`/`v43_*` 写法：revision id ≤32 字符、字段带 comment）
- `test_scenarios` 新增 `platform`（str，默认 `'web'`）、`device_requirement`（JSONB，可空）、`app_launch_policy`（JSONB，可空，一期用不上但字段先建好）
- 新表 `ui_agent_instances`（持久化 Agent 注册记录）：`agent_type`、`host`、`capabilities`、`max_tasks`/`current_tasks`、`last_heartbeat_at`

**后端 Python**
- `agent_service.py`：`AgentRegistry` 存储改 Redis，接口签名不变
- 新增 `app/services/ui_agent_queue.py`：Redis Stream 封装（`enqueue_task`/`ack`/孤儿任务回收协程，回收挂 `scheduler.py`）
- 新增 `app/core/executor/ui_action_runner.py`：`UIActionRunner(BaseRunner)`，入队后 `await` 按 `step_execution_id` 建的 event 等 Worker 回调，超时走现有 `ERROR` 状态处理（不会崩整个场景）
- `runners.py::get_runner()` 加 `elif step_type == "ui_action": return UIActionRunner()`
- 新增 `app/api/v1/ui_automation.py`：Agent 注册/心跳/列表路由 + Worker 结果回调路由（写 `StepExecution.response_data`，按需调 `run_comparison()`，唤醒等待中的 event）
- `app/api/router.py` 按 `specialized_testing`/`ui_comparison` 同样写法 `include_router`
- `scheduler.py` 新增截图保留期清理任务

**Node.js Worker**（新目录，建议 `ai-testops-git` 仓库根下 `ui-worker/`，与 `backend/`/`frontend/` 同级；具体部署机器如与现有 `deploy.py`/`nginx_local.conf` 不一致需另行确认）
- 依赖 `@midscene/web`、`playwright`、`ioredis`
- 注册/心跳、`XREADGROUP` 消费、Midscene+Playwright 执行、截图落盘、HTTP 回调

**前端**
- `UIScenarios.vue` 加 `platform` 选择器
- 新增 `UIStepEditor.vue`（现状只有场景 CRUD，完全没有步骤编辑器，需新写；参照 `views/api-test/ScenarioEditor.vue` 的步骤弹窗交互）
- `UIExecutions.vue` 展示 `StepExecution.response_data` 里的逐步截图

### 12.5 验证方式

一期验收 = 一次真实端到端跑通，不是分项打勾：
1. `alembic upgrade head` 成功
2. 后端 + 本地 1 个 `ui-worker` 实例，`GET /ui-automation/agents` 能看到上线
3. `UIScenarios.vue` 建 `platform=web` 场景，`UIStepEditor.vue` 加 2-3 个 `ui_action` 步骤
4. 点"执行"不再抛 `ValueError`，Worker 领任务→Midscene 驱动 Playwright→回调写回 `StepExecution.response_data`
5. 前端执行记录页能看到逐步截图和状态
6. 绑定了 `design_frame_id` 的步骤，比对分值一并出现

### 12.6 实现现状（一期代码已落地，与上面小节的两处更新）

- **UI 自动化专属代码已按模块组织，不是扁平散在 `app/models`/`app/services`/`app/api/v1` 里**：
  `app/modules/ui_automation/`（`models.py`/`agent_service.py`/`queue.py`/`artifacts.py`/`runner.py`/`api.py`）。
  这是仓库里第一个按领域组织的模块，跟其余部分（按层扁平组织）风格不同——是有意的新约定，
  后续其他领域再逐步跟进迁移，不是一次性重排（历史上试过一次全量物理拆分，影响面太大被回滚）。
  跟接口测试共用的东西（`TestScenario`/`TestStep` 模型本体、`StepConfigUnion`、
  `runners.py`/`engine.py` 调度器、`router.py`/`scheduler.py` 全局注册点）仍留在原处，模块只包住
  UI 自动化专属的部分。
- **截图执行报告实际落在 `views/api-test/ApiExecutions.vue`，不是 `UIExecutions.vue`**：
  后者是另一个不相关功能（`AIUIAutomation.vue` 背后的自由探索任务系统）的执行记录页；
  `TestScenario`/`TestExecution` 体系的执行报告两边共用 `ApiExecutions.vue`，已经在这里加了
  "步骤截图"标签页。
- 等待 Worker 回调那一步最终没有用内存态 `asyncio.Future`，改成了 Redis `BLPOP`——后端是
  `gunicorn -w N` 多进程部署，进程内存不共享（`specialized_testing.py` 里有过一模一样的真实教训）。
- `UIActionStepConfig`（`app/schemas/test_step.py`）当年是配套已删除的 `hybrid_engine.py` 设计的，
  字段还是旧的 `action`/`selector` 结构，实现时一并换成了新的 `instruction`/`action_hint`/
  `design_frame_id` 结构，否则新步骤保存时会被这个校验模型直接拒绝。
- **"执行记录"导航项原来对不上"测试套件"的执行结果，已修复**：`views/ui-test/UIExecutions.vue`
  原来只接 `AIUIAutomation.vue` 那套 `UITestTask` 数据，用户在"测试套件"执行完场景后点旁边的
  "执行记录"看不到对应结果。现在改成两个 Tab：原有内容保留在"AI 自动化任务"，新增"测试套件
  执行记录"读 `TestExecution`/`StepExecution`（`GET /executions/list` 新增 `category` 筛选参数，
  按 `TestScenario.category` 过滤，只覆盖单场景直接触发的执行，不含通过测试计划触发的情形），
  同样支持逐步截图展示，复用跟 `ApiExecutions.vue` 一致的鉴权取图方式。
- **调试模式（可见浏览器窗口）做成了前端可勾选的场景级设置，不是只能改 Worker 的 `.env`**：
  `UIScenarios.vue` 场景编辑表单加了"调试模式"勾选框，存进既有的 `TestScenario.
  device_requirement.debug_visible` 字段（不需要新建列）。`UIActionRunner` 下发任务时读这个
  字段一起塞进 Redis 任务 payload，`ui-worker` 收到后按场景决定：勾选了就单独拉起一个有头
  （`headless:false`）浏览器，跟其他场景共用的无头浏览器分开管理，互不影响；`.env` 的
  `HEADLESS`/`SLOW_MO_MS` 降级为"没勾选调试模式的场景"用的进程级默认值。
- **页面重设计为单页面主从布局，改名"自动化用例管理"**：原来 `UIScenarios.vue`（列表+CRUD）
  + `UIStepEditor.vue`（900px 步骤编辑抽屉）两层弹层的模式，改成一个页面
  `UICaseManagement.vue`：顶部项目下拉筛选 + 新建按钮，左侧用例列表（含最近一次执行状态，
  一次性批量拉取 `/executions/list?category=ui` 分组取每个用例最新一条，不逐条查），右侧
  同屏完成用例名称/描述/平台/调试模式的内联编辑（失焦即保存）+ 执行按钮 + 步骤表格——步骤
  编辑器从独立抽屉组件改造成内嵌组件 `UIStepTable.vue`（去掉 `a-drawer` 外壳，`props` 从
  `{open, scenario}` 改成 `{scenarioId}`，`watch scenarioId` 自动联动加载，不需要外部手动
  触发）。右侧"执行记录"按钮跳转到 `UIExecutions.vue` 时带 `scenario_id` 查询参数，
  该页对应新增了按 `scenario_id` 精确过滤的能力（`/executions/list` 新增可选
  `scenario_id` 参数，`items` 响应也补了 `scenario_id` 字段，之前只有 `scenario_name`）。
  路由 `ui-test/suites` 的 `meta.title` 同步从"测试套件"改成"自动化用例管理"。
- **首次真实联调暴露的问题：漏配 `MIDSCENE_MODEL_FAMILY`**：光配
  `MIDSCENE_MODEL_NAME`/`OPENAI_API_KEY`/`OPENAI_BASE_URL` 不够，Midscene 执行 `aiAct`
  时会报 "Default model family is required..."——已在 `ui-worker/.env.example` 补上这个
  必填项和常见取值（qwen2.5-vl / doubao-vision / vlm-ui-tars-doubao-1.5 等），`config.ts`/
  `executor.ts` 同步接入。一期做成 Worker 级别固定配置，不是按 `AIModelConfig` 逐个区分
  （后端表目前没有 model_family 列，真要支持"一个 Worker 同时服务多种模型家族"需要先加列）。
  另外 Midscene 1.0 起不支持 GPT-4o 做 planning 模型，`backend` 的默认 UI 自动化模型如果
  配的是 GPT-4o 需要换掉。补充：智谱 GLM-V 系列取值是 `glm-v`（型号名要带 V，比如
  `GLM-4.6V`/`GLM-5V-Turbo`，不带 V 的纯文本/推理模型不支持视觉定位）；另外官方不同模型
  的配置示例里出现过 `OPENAI_*` 和 `MIDSCENE_MODEL_*` 两套环境变量前缀，`executor.ts`
  已经改成两套都设，不确定当前装的版本认哪个时更保险。
- **真实的 bug：`platform`/`device_requirement`/`app_launch_policy` 一直没生效**：
  当初加数据库列（migration）时只改了 `app/models/test_scenario.py`（SQLAlchemy 模型），
  漏了同步 `app/schemas/test_scenario.py` 的 `TestScenarioCreate`/`TestScenarioUpdate`/
  `TestScenarioRead`——这三个字段在 Pydantic 层根本没声明，导致前端传的值被静默丢弃（没配
  `extra="forbid"`），"调试模式"勾选框实际从来没存进数据库，前端看到的"已勾选"只是本地
  乐观更新的假象。已在这三个 schema 类里补上对应字段；`test_scenarios.py` 的路由是
  `model_dump()` 通用透传（`create_scenario`）/`setattr` 循环（`update_scenario`），
  不需要额外改路由代码。
- **顶部工具栏加了"当前默认 UI 自动化模型"提示 + 快捷入口**：不在本页重做一遍模型管理
  （`AIModelConfig` 已有独立的全局设置页 `views/settings/AIModelConfig.vue`，路由名
  `SettingsAI`），只在 `UICaseManagement.vue` 顶部显示当前 `is_default_ui_automation` 是
  哪个模型、点击跳转过去改——提醒用户"这里执行依赖的是支持多模态(能读图)的模型，不是随便
  哪个模型都行"，具体的多模态校验/筛选留给模型配置页自己做，不重复建设。
- **执行结果内嵌展示 + token 消耗统计，"执行"后不再跳转页面**：`UICaseManagement.vue`
  右侧从"只有步骤表格"改成 `a-tabs`(步骤编排/执行结果)，点"执行"直接切到"执行结果"页签
  原地看结果(短轮询，每 3 秒一次最多 10 次，状态变终态提前停)，不再是"提交后去执行记录
  页面看"。token 消耗数据来源：`ui-worker/src/executor.ts` 新增 `extractTokenUsage()`，用
  Midscene 官方标了 `_unstable` 的 `agent._unstableLogContent()` API 防御式解析（官方自己
  说结构未来可能变，读不到就返回 null 不阻断执行），存进 `response_data.token_usage`，
  跟截图路径一样透传到 `StepExecution.response_data`（JSONB，无需改后端 schema）。前端按
  执行结果里各步骤的 `token_usage.total_tokens` 求和展示，读不到数据时区分"无数据"和
  "消耗为 0"。
- **真实的 bug：设置页"测试连接"不管测没测通都弹成功**：后端 `test_ai_model()` 失败时是
  `return {"status": "error", ...}`（HTTP 200），不是 `raise HTTPException`；前端
  `AIModelConfig.vue::handleTest()` 之前没读返回体，只要请求本身没网络错误就弹"测试通过"。
  已修成读 `res.status === 'connected'` 才弹成功。
- **Worker 会话崩溃自动恢复**：`getSession()` 之前从缓存复用会话时不检查浏览器是否还活着，
  浏览器崩溃/断开后会把已关闭的 `page` 交给 `page.goto()` 用，报
  "Target page, context or browser has been closed"。已加 `browser.isConnected()` 检查，
  失效就丢弃缓存重新拉起；共享无头浏览器同理。
- **真实的 bug：3D/WebGL 页面截图是白屏**：`navigate` 只等 `domcontentloaded`，紧接着截图，
  3D 场景这时候画布通常还没渲染。已加一次有 5 秒超时上限的 `networkidle` 等待，等不到就放行
  不阻塞整个步骤。
- **Token 用量改用官方正式 API**：`_unstableLogContent()` 字段名是猜的，实测读不到数据；
  改成优先用官方文档记录的 `agent.metrics`（非 `_unstable`，专门给 Langfuse 之类的成本观测
  设计），读不到才退回 `_unstableLogContent()` 兜底，两条路都失败会打印诊断日志。
- **tap/input 改用 Instant Action 接口省 token**：`agent.aiAction()` 会先做一次"任务规划"
  再定位，两次模型调用；`agent.aiTap()`/`agent.aiInput()` 跳过规划直接定位。`wait`(非数字)
  也从 `aiAction` 换成官方专门设计的 `agent.aiWaitFor()`。scroll/swipe 缺少结构化方向参数，
  暂时仍走 `aiAction` 兜底。
- **真实的 bug：UI 步骤经常"卡住"其实是被 30 秒超时打断**：`TestStep.timeout_seconds` 默认
  30 秒是给普通接口请求设计的，`engine.py` 外层 `asyncio.wait_for` 用的是这个值，跟
  `UIActionRunner` 内部 BLPOP 默认的 120 秒不是一回事——AI 视觉调用经常超过 30 秒，外层提前
  取消。已让 `UIStepTable.vue` 保存 ui_action 步骤时显式带 `timeout_seconds: 120`；前端执行
  结果轮询上限也从 30 秒放宽到 10 分钟（之前轮询提前停掉，页面看起来像"卡住"其实是不刷新了）。
- **真实的 bug：`assert_visual_precision` 不管比对结果多离谱都显示"通过"**：Worker 端这个
  动作只负责截图不做判断，永远回 `success: true`，比对结果只是附加展示、从没反过来决定这一步
  成败。已在 `ui_task_callback()` 里改成 `overall_verdict == "failed"` 时覆盖 `success = false`
  （`warning` 仍算通过，跟"UI 比对"模块自己的判定口径一致）；同时前端执行结果并排展示设计稿
  参考图和实际截图（复用 `designFrameApi.referenceImageUrl()`），不再只看得到实际截图。
  另外补上了步骤编辑器里一直缺失的"容差规则"(`comparison_profile_id`)选择器。
- **"自动化用例管理"支持改归属项目**：`patchSelectedScenario` 通用 PATCH helper 加一个项目
  下拉选择器，`TestScenarioUpdate.project_id` 后端早就支持，只是前端没有编辑入口。

## 13. 三期（不依赖设备的部分）：Agent 管理监控页 + AI 自动生成步骤

三期原定范围（设备管理页/Agent 监控面板/AI 自动生成步骤/设计稿比对确定性判定/超时回收与
截图清理）里，后两项已经在一期迭代中顺带做完（见上面第 12.6 节倒数第二条 bug 修复、更早的
`_sweep_ui_automation_orphans`/`_cleanup_ui_artifacts` 定时任务）。二期（Android/iOS 移动端）
需要真机/模拟器验证，用户暂时没有可用环境，往后放。本节只做三期剩下的两块。

- **Agent 管理监控页**：设备管理页和 Agent 监控面板本质是同一份数据的不同视角，合并成一个
  页面（`UIAgents.vue`），不做重复建设。数据来源两个：`GET /agents`（Redis 实时，只有在线）+
  新增的 `GET /agents/history`（查 `UIAgentInstance` 表，含离线记录），按 `agent_id` 合并，
  离线 Agent 不会因为 Redis key 过期就从页面上彻底消失。纯只读监控，不做 CRUD（Agent 是
  Worker 自注册的）。轮询模式照抄 `UIExecutions.vue`（10 秒一次，页面卸载清理定时器）。
  路由 `ui-test/agents`，权限码 `ui:agent:view`。
- **AI 自动生成 UI 步骤**：新增 `POST /ui-automation/generate-steps`，不落库，只返回步骤数据，
  前端（`UIStepTable.vue` 工具栏"AI 生成步骤"弹窗）直接把结果追加进本地可编辑表格当预览态，
  复用现成的"保存全部"逻辑，没有另做一套预览确认 UI。刻意没有照抄 `ai_scenario_generate.py`
  给 API 场景生成用的"资产目录约束"模式——UI 步骤本来就是自然语言驱动、不依赖预注册的元素
  目录，照搬反而是过度设计，直接让 LLM 按目标描述产出步骤即可。模型解析优先找
  `is_default_generate`（纯文本任务，不该退化到需要读图的 `is_default_ui_automation`）；
  提示词新增 `ui_generate_steps` 类型，走这个仓库统一的"种子提示词"惯例落库
  （`seed_all_prompts.py` + `init_db.py::_INIT_PROMPT_TYPES`，冷启动幂等 seed，不是 migration
  塞数据）。生成结果里 `action_hint` 不合法的会被过滤掉并在 `warnings` 里提示，不整体报错；
  不会生成 `assert_visual_precision` 类型（需要绑定具体设计稿 ID，AI 生成不出来）。

## 14. 二期：移动端接入（Android adb + iOS WebDriverAgent）

一期就已经在 `TestScenario` 上预留好了 `platform`/`device_requirement`/`app_launch_policy`
三个字段（见第 4 节数据模型），这次直接填上，不需要加数据库列。

- **真实的调度 bug（二期落地前修复）**：`AgentRegistry.find_agent()` 之前完全不按平台
  过滤，只看 `agent_type`/协议/负载——如果不修，`platform=android` 的场景会被路由给任意
  在线的 UI Agent，哪怕那个 Agent 实际上是个 Web-only 的 Worker，跑起来就是错的。已加
  `required_capability` 过滤参数，`platform="web"` 时不强制（兼容还没声明 `capabilities`
  的旧 Web Agent），`android`/`ios` 时严格过滤，包括 sticky 分支也要重新校验能力（不然二期
  上线前建的旧 sticky 记录可能指向平台不对的 Agent）。
- **Midscene 官方 Android/iOS API（这次专门查证）**：
  - Android 用 `@midscene/android` 包，`AndroidDevice(udid)` + `AndroidAgent(device)`，
    `getConnectedDevices()` 自动发现设备，`agent.runAdbShell()` 跑任意 adb shell 命令
    （`app_launch_policy` 的 `pm clear`/`pm install`/`pm grant` 都靠这个）。
  - iOS 用 `@midscene/ios` 包，基于 WebDriverAgent(WDA)。**WDA 服务进程需要提前手动/脚本
    启动好，Midscene 不负责启动 WDA**，只负责连接（默认端口 8100）。推荐入口
    `agentFromWebDriverAgent({wdaHost, wdaPort, aiActionContext})`。
  - 三端（Web/Android/iOS）的 `aiTap`/`aiInput`/`aiAssert`/`aiWaitFor`/`aiAction` 动作接口
    是同一套，`ui-worker/src/executor.ts` 的动作分发逻辑基本不用按平台重写，只有
    `navigate`（Web 是 `page.goto()`，移动端是 `agent.launch(包名/bundle ID)`）和会话管理
    需要分支。
  - iOS 没有查到跟 Android `runAdbShell` 对等的能力，`app_launch_policy` 的
    `reset_mode=full_reset`/`app_install_url` 对 iOS 暂不生效，只在执行日志里追加一条
    warning，不假装支持、也不报错阻断执行。
  - **移动端截图方法名没有实机验证**：`ui-worker/src/executor.ts::captureMobileScreenshot()`
    按几个常见候选方法名依次尝试，第一次真机联调时需要重点核对，确认后应该改成直接调用
    确认过的那一个，不用继续挨个试——见 `ui-worker/README.md` "移动端接入"一节。
- **Worker 一个进程只服务一种平台**：`.env` 的 `PLATFORM=web|android|ios`，注册时
  `capabilities: [config.platform]`，跟这个 Agent 声明的能力一一对应。
- **Android/iOS 不缓存会话**：跟 Web 不一样，Web 的浏览器 context/page 是有状态且创建
  成本不低的资源；Android/iOS 的应用状态保存在设备本身，重新 new 一个 `AndroidDevice`/
  `IOSDevice` 连去同一台设备/同一个 WDA 端点，拿到的还是设备当下真实状态，所以每次任务
  轻量现建，不需要一套跟 Web 一样的 `sessions` Map + reaper 清理机制。
- **前端**：`UICaseManagement.vue` 的 `platformOptions` 加了 android/ios；`platform !== web`
  时显示"App 初始化策略"面板（重置模式/安装包 URL/Android 权限预授权列表），iOS 选了不支持
  的选项会有提示，不是静默无效。

## 15. 审计缺口补充（用 Explore agent 逐项核实过实现代码，不是凭印象判断）

二期完成后做了一次全面审计：把已实现代码跟本文档逐项对比，发现 6 个真实缺口，全部已补：

- **`UIDevice` 表 + 统一管理入口（原来完全没有）**：之前设备（Android UDID / iOS WDA 地址）
  只能写死在 Worker 自己 `.env` 里，没有统一管理入口，也没法支持"一个 Worker 管理多台设备、
  按需分配"。新建 `UIDevice` 表（`app/modules/ui_automation/models.py`）+ CRUD 接口 + 前端
  「设备管理」页（`UIDevices.vue`，路由 `ui-test/devices`，权限码 `ui:device:view`/
  `ui:device:edit`）。跟 `UIAgentInstance`/`AgentInfo` 是同一套"DB 注册表 + Redis 实时状态"
  配对模式。
- **设备级原子占用（之前只有 Agent 进程级）**：`agent_service.py::AgentRegistry` 加
  `claim_device()`/`release_device()`，Redis `HINCRBY` 原子占用，跟 `acquire_task()`/
  `release_task()` 同样手法；`UIActionRunner.execute()` 找到 Agent 之后再按 platform+agent_id
  从 `UIDevice` 表挑一台可用设备并占用，挑不到直接报错，不硬着头皮继续跑。
- **AI 模型 API Key 加密透传（之前明文）**：新增 `app/modules/ui_automation/crypto.py`
  （AES-256-GCM）+ `ui-worker/src/crypto.ts`（Node 内置 `crypto`，无新增依赖），共享密钥
  `UI_TASK_PAYLOAD_ENCRYPTION_KEY`（后端+Worker 两边 `.env` 配同一个值，照抄
  `UI_AGENT_SHARED_SECRET` 的"专用密钥不复用"设计）。没配密钥时明文兜底，只方便本地联调。
- **孤儿任务重新派发（之前只回收不重投）**：`queue.py::sweep_orphans()` 发现孤儿消息后，
  先尝试找一个排除掉死 Agent、平台匹配的其他在线 Agent，找到了用同一个 `ui_task_id`
  重新入队（不能生成新 ID，不然发起方的 BLPOP 还在等旧 key）；找不到才退回纯清理。
- **场景级整体超时（之前只有单步骤超时）**：`TestScenario.timeout_seconds` 字段一期就有，
  只是没被读取/强制执行——`engine.py::execute_scenario()` 加 `execution_timeout_seconds`
  参数，每次要启动新步骤/新迭代前检查是否超过 deadline，超过就不再启动新步骤（不打断
  已经在跑的那一步，跨 async 边界强制取消风险更高）。`execution.py` 调用时传
  `scenario.timeout_seconds`。
- **`TestExecution` 补 `platform`/`device_id` 字段（之前执行记录追溯不到平台/设备）**：
  `platform` 在建执行记录时直接从场景带过去；`device_id` 由 `UIActionRunner` 塞进
  `response_data.device_id`，`execution.py` 的 `step_end` 事件处理里读出来顺手写一次
  （第一次成功占用设备就记，后续步骤复用同一设备不用重复写）。

审计过程中也顺带确认了"API+UI 混合编排变量流转"（7.8 节）已经正确实现，不是缺口——
`ExecutionContext.substitute_dict()` 能正常读到前面 HTTP 步骤 `extractors` 提取的变量。
