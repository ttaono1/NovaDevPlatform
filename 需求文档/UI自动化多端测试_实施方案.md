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

系统权限弹窗（如“允许访问位置”、“允许发送通知”、“信任此设备”）会打断 Midscene 的视觉判断，Worker 增加防干扰机制：
- **Android 端**：在 Worker 绑定设备初始化时，预先通过 `adb shell pm grant <package> <permission>` 自动授予常用权限；同时 Worker 启动轻量守护协程，捕获常见的系统弹窗（含有“允许”、“同意”、“Skip”字样的按钮）并自动点击。
- **iOS 端**：启动 WebDriverAgent (WDA) 时传入 `autoAcceptAlerts: true`，由 XCUITest 原生防打扰机制自动接受权限弹窗。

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
| 一期 | 打地基：Agent 注册表 + 任务队列 + Worker 骨架，先只支持 Web，对接平台已有 `AIModelConfig`（动态透传 LLM 节点与 Key），验证整条链路（含前端场景编排、HTTP+UI 步骤混合执行、截图与结果展示）能跑通 |
| 二期 | 移动端接入：Android（adb + Midscene）、iOS（WebDriverAgent + Midscene）分别在 Worker 内扩展执行分支，增加 App 生命周期与系统弹窗自动拦截 |
| 三期 | 体验与集成完善：设备管理页、Agent 监控面板、AI 自动生成步骤模式、显式绑定设计稿的确定性 UI 比对判定、超时回收与截图生命周期自动清理 |

一期是最小可行版本，优先级最高：验证"自然语言指令 + Midscene 视觉驱动 + Agent 调度"这套核心架构是否成立，比一上来就三端并进风险更可控。
