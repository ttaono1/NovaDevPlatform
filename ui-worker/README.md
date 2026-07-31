# ui-worker

AI-TestOps「UI 自动化多端测试」一期的执行 Worker：消费后端（`backend/`）通过 Redis 派发的
`ui_action` 步骤任务，用 [Midscene.js](https://midscenejs.com)（`@midscene/web`）驱动
Playwright 执行，把结果回调给后端。详见
`需求文档/UI自动化多端测试_实施方案.md` 第 12 节的工程拆解。

一期只支持 Web（Chromium）；Android/iOS 是二期范围。

## 快速开始（从零到跑起来，按顺序）

### 第 0 步：确认 backend 已经跑起来，且已经配好一个真实可用的 AI 模型

`ui-worker` 是纯粹的执行端，自己不存储任何业务配置——**backend 没跑、或者 backend 没配
好 AI 视觉模型，Worker 起来了也执行不了任何实际操作**（能注册成功、能收到任务，但每一步
都会报错）。开始之前确认：

1. `backend/` 已经启动，且能访问到（比如浏览器能打开前端页面、或者
   `curl http://127.0.0.1:8986/api/v1/health`（端口按实际 backend 监听的改）有响应）。
2. Postgres / Redis 都已经起来，backend 能正常连上（这两个不是 `ui-worker` 自己起的，
   是 backend 的依赖，backend 启动失败一般就是这两个没起来）。
3. 登录前端，去「系统设置 → AI 模型配置」确认有一个能正常用的视觉模型（比如
   qwen-vl-max、GLM-V 系列、豆包视觉模型等），并且在「UI 自动化」相关设置里把它设为
   默认模型——这是 Worker 真正执行 `aiTap`/`aiAction` 时依赖的大脑，不是 `ui-worker/.env`
   里配的东西。

### 第 1 步：Node.js 运行时

这是独立于 `backend/`（Python）的新服务，目标机器需要单独装 Node.js（`package.json` 里的
依赖包不含运行时本身）。仓库其他地方目前没有统一的 Node 版本约定（`frontend/` 也是
Node 项目但没写 `.nvmrc`/`engines`），这里按 `package.json::engines` 和 `.nvmrc` 声明了
`>=20.0.0`（`@types/node` 是按 22.x 写的类型，跑在 20 LTS 上没问题）。

```bash
node --version   # 先确认版本，没装或版本太低（<18）参考 https://nodejs.org 安装，
                  # 或用 nvm：nvm install 20 && nvm use 20
```

### 第 2 步：安装依赖 + 浏览器二进制

```bash
cd ui-worker
npm install
npx playwright install chromium   # 首次运行需要下载浏览器二进制，npm install 不会自动下载
```

### 第 3 步：配置 `.env`

```bash
cp .env.example .env
```

按下面这几类分别处理，不是每一项都要改：

**必须跟 backend 对齐（backend 那边配了什么，这里就填一样的，backend 没配就都留空）：**

| Worker 的 `.env` | backend 的 `.env` | 说明 |
|---|---|---|
| `REDIS_HOST`/`REDIS_PORT`/`REDIS_PASSWORD` | `REDIS_HOST`/`REDIS_PORT` | **必须是同一个 Redis 实例**，任务队列靠它传递，两边不对会导致 Worker 收不到任何任务 |
| `AGENT_SHARED_SECRET` | `UI_AGENT_SHARED_SECRET` | backend 留空则这里也留空（默认就是都留空，不校验，方便本地联调）；生产环境两边都配成同一个随机值 |
| `UI_TASK_PAYLOAD_ENCRYPTION_KEY` | `UI_TASK_PAYLOAD_ENCRYPTION_KEY` | backend 留空则这里也留空（明文兜底）；生产环境两边都配成同一个 `openssl rand -hex 32` 生成的值 |
| `ARTIFACTS_DIR` | `UI_ARTIFACTS_DIR` | 必须指向同一个绝对路径。**单机部署、按标准目录结构（`ui-worker/` 和 `backend/` 同级）跑的话，两边默认值本来就会解析到同一个物理路径，通常不用改**；跨机器/改过目录结构才需要手动对齐 |

**必填，不管什么部署方式都要填：**

```bash
MIDSCENE_MODEL_FAMILY=   # 按第 0 步选的模型填，取值见本文件下方 .env.example 里的对照表；
                          # 不填会在第一次执行 UI 步骤时报错，见文末「排障」一节
```

**按需修改，默认值可以先不动：**

```bash
BACKEND_BASE_URL=http://127.0.0.1:8986   # 指向本地/目标 backend，默认值一般不用改
AGENT_NAME=ui-worker-local                # 展示名，随便起
MAX_TASKS=3                               # 同时能跑几个 UI 步骤
```

### 第 4 步：启动

```bash
npm run dev    # 开发模式，改代码自动重启
# 或
npm start      # 直接运行
```

### 第 5 步：确认真的连上了

- 看控制台日志，应该有类似 `[ui-worker] 启动，agent_id=... name=...` 和注册成功的输出，
  没有连不上 Redis / 注册失败的报错。
- 打开前端「UI 自动化测试 → Agent 管理」页面，应该能看到这个 Worker 显示为在线。
- 找一个已有的 UI 用例（或新建一个最简单的，比如"打开某个网址"一步）点执行，确认能
  跑完并且能在执行结果里看到截图——这一步能跑通说明 Worker、backend、AI 模型三者都连
  通了，不只是"进程起来了"。

### 第 6 步：让它常驻，不受终端关闭影响

`npm run dev`/`npm start` 都是**前台进程**，直接挂在当前终端会话上——关掉终端（或者
SSH 断线）进程就会被杀掉，Worker 随之停止，不会自己变成后台服务。真正部署（不只是
临时联调）需要用下面某种方式常驻：

**最简单——扔到后台，退出终端不受影响：**
```bash
nohup npm start > worker.log 2>&1 &
```
日志写到 `worker.log`；想停掉就 `ps aux | grep tsx` 找到进程 `kill`。

**推荐——用 pm2 管理（能自动重启、看日志方便）：**
```bash
npm install -g pm2
pm2 start npm --name ui-worker -- start
pm2 logs ui-worker      # 看日志
pm2 restart ui-worker   # 改完代码/改完 .env 之后重启生效
pm2 save && pm2 startup # 配置开机自启
```

**更"生产"——写成 systemd 服务**：开机自启、进程崩了自动拉起、日志跟 `journalctl`
集成，长期跑在固定机器上建议配这个（要现成的 unit 文件模板可以另外要）。

### 调试：拉起可见的浏览器窗口

**优先用前端「自动化用例管理」右侧头部的"调试模式"勾选框**（`UICaseManagement.vue`），
不需要改 `.env`、不需要重启 Worker：勾选后这个场景的执行会单独拉起一个有头浏览器
（`headless:false` + `slowMo:300ms` 默认值），跟其他场景共用的无头浏览器互不影响；
取消勾选下次执行自动切回无头。这个设置存在 `TestScenario.device_requirement.
debug_visible` 里，Worker 收到任务时按场景读取（`executor.ts::getSession`）。

`.env` 里的 `HEADLESS`/`SLOW_MO_MS` 是**没有勾选调试模式的场景**用的进程级默认值
（正常应该保持 `HEADLESS=true`/`SLOW_MO_MS=0`）；只有需要临时把所有场景都跑成有头
模式排查问题时才需要动它们：

```bash
HEADLESS=false     # 拉起真实可见的 Chromium 窗口
SLOW_MO_MS=300     # 每个操作之间人为停顿 300ms，肉眼跟得上 Midscene 在干什么
```

不管是哪种方式，都要求跑 `ui-worker` 的机器本身有桌面环境（X11/Wayland）——纯 SSH 连的
无头 Linux 服务器上开有头模式只会报错，除非另外配了 Xvfb 虚拟显示。

## 依赖版本说明

`package.json` 里 `@midscene/web` 当前是 `"latest"`——首次 `npm install` 成功后，建议把
`package-lock.json` 锁定的实际版本号手动填回 `package.json`（改成 `^x.y.z`），避免后续
`npm install` 因为上游发新版本而意外升级、行为跟本次联调验证过的版本不一致。

## 架构要点（跟后端配合的部分）

- **Agent 注册/心跳**：`src/register.ts`，对应 `backend/app/modules/ui_automation/api.py` 的
  `/agents/register`、`/agents/{id}/heartbeat`。
- **任务队列**：`src/consumer.ts` + `src/redis.ts`，每个 Agent 一条独立的 Redis Stream
  （`ui_automation:tasks:{agent_id}`），跟后端 `app/modules/ui_automation/queue.py` 用同一套
  key 命名和 consumer group 语义，两边改动需要保持一致。
- **执行**：`src/executor.ts`，`action_hint` 到 Midscene 调用的映射规则见该文件内注释。
- **结果回调**：`src/callback.ts`，对应 `/ui-automation/callback/{ui_task_id}`；如果这一步
  绑定了 `design_frame_id`，确定性视觉比对是后端收到回调后自己算的（复用
  `app/services/ui_comparison/`），Worker 只负责把截图路径带回去。

## 移动端接入（二期：Android adb / iOS WebDriverAgent）

一个 Worker 进程只服务一种平台，用 `.env` 的 `PLATFORM=web|android|ios` 声明；跟这个 Worker
注册成什么 Agent 身份/`capabilities` 一一对应，不支持一个 Worker 同时服务多平台。

**【审计后调整】具体连哪台设备不再是 Worker `.env` 里的固定配置**：Android UDID / iOS WDA
地址现在统一在后端「设备管理」页面登记（对应 `UIDevice` 记录，登记时要指定这台设备归属哪个
Agent），每次任务由后端按平台+归属 Agent 从登记的设备里动态挑一台可用的、原子占用后随任务
下发给 Worker，Worker 不用也不该自己记住"我固定连哪台"——这样一个 Worker 才能按需服务归属
它的多台设备，而不是死绑一台。

**Android**：前置条件是机器上装好 `adb` 且能连上目标设备（`adb devices` 能看到），再
`npm install @midscene/android`（这个包是 `optionalDependencies`，纯 Web 部署不用装）；
装好之后去「设备管理」页面登记设备（UDID + 归属这个 Agent）。`app_launch_policy` 的
`reset_mode=full_reset`/`app_install_url`/权限预授权都是靠 `agent.runAdbShell()` 跑
`pm clear`/`pm install -r`/`pm grant` 实现的，是官方文档确认过的真实 API。

**iOS**：前置条件明显更重——需要 Xcode + WebDriverAgent(WDA) 项目，且 **WDA 服务必须提前
手动/脚本启动好，Midscene 不负责启动 WDA，只负责连接已经在跑的 WDA**（默认端口 8100）。
简化步骤：

```bash
git clone https://github.com/appium/WebDriverAgent
cd WebDriverAgent
xcodebuild -project WebDriverAgent.xcodeproj -scheme WebDriverAgentRunner \
  -destination 'platform=iOS Simulator,name=<设备名>' test
```

完整步骤见官方文档 <https://midscenejs.com/ios-getting-started>。确认 WDA 已经在跑之后再
`npm install @midscene/ios`，去「设备管理」页面登记这台设备的 wda_host/wda_port + 归属
这个 Agent，再启动本 Worker。权限弹窗自动处理走的是
`agentFromWebDriverAgent({ aiActionContext: '...' })` 这个真实 API（往 AI 规划上下文里塞一句
"遇到权限弹窗自动允许"的提示词，不是布尔开关——需求文档 7.7 节原来写的 `autoAcceptAlerts`
是一期设计阶段没查实际 API 的错误假设，已更正）。**iOS 目前没有查到跟 Android `runAdbShell`
对等的"任意 shell 命令"能力**，`app_launch_policy.reset_mode=full_reset`/`app_install_url`
对 iOS 暂不生效，只会在执行日志里追加一条 warning，不会报错阻断执行。

**移动端截图方法名未经实机验证**：`@midscene/android`/`@midscene/ios` 装好后设备/Agent
对象上截图方法具体叫什么，写这份代码时没有环境能实际装包核对，`executor.ts::
captureMobileScreenshot()` 按几个常见候选名依次尝试、都不行就跳过截图并打印警告，不是
静默失败。**这是第一次真机联调时最需要重点核对的地方**——确认了正确方法名之后应该把这个
函数改成直接调用，不用继续挨个试。

## 已知限制（一期）

- 串行消费：一个 Worker 进程同一时刻只处理一个任务。要支持真正并发，需要先把
  `executor.ts::applyModelConfigEnv` 里"共享 `process.env` 传模型配置"的做法换成
  `PlaywrightAgent` 构造函数自带的 `modelConfig` 选项（见该函数内注释）。
- 同一场景的浏览器会话（`sessions` Map，仅 Web 平台使用）由
  `executor.ts::startSessionReaper()` 定期清理（默认闲置 15 分钟回收，`index.ts` 启动时
  已经调用），不会无限堆积。Android/iOS 不缓存会话，设备状态保存在设备本身，不需要清理。
- Midscene 具体 API（`aiAction`/`aiAssert` 等方法名及参数）以官方文档
  <https://midscenejs.com/api>（Web）/<https://midscenejs.com/android-introduction>
  （Android）/<https://midscenejs.com/ios-introduction>（iOS）为准，第一次接入某个平台时
  请对照实际安装版本的 API 文档核对 `src/executor.ts` 对应分支。

## 排障：aiAct 报 "Default model family is required..."

第一次真实联调大概率会遇到这个报错——`MIDSCENE_MODEL_FAMILY` 没配。光配
`MIDSCENE_MODEL_NAME`/`OPENAI_API_KEY`/`OPENAI_BASE_URL` 不够，Midscene 还要求显式
知道视觉模型的"家族"才能正确解析模型返回的坐标定位格式。在 `.env` 里按实际用的模型
配上 `MIDSCENE_MODEL_FAMILY`（常见值见 `.env.example` 里的注释，或查官方文档
<https://midscenejs.com/model-common-config>），配完重启 `ui-worker` 生效。

也要注意：Midscene 1.0 起不再支持 GPT-4o 作为 planning 模型——如果 backend「默认 UI
自动化模型」配的是 GPT-4o，需要换成实际支持视觉定位的模型（qwen-vl-max、GLM-V、doubao
视觉模型等），不然换了 `MIDSCENE_MODEL_FAMILY` 也解决不了问题。**型号名要认清楚是不是
视觉版**——比如智谱 GLM 系列，型号名带 `V`（`GLM-4.6V`/`GLM-5V-Turbo`）才是能读图的，
不带 V 的纯文本/推理模型选错了会是同样的报错或者定位完全不准。

`executor.ts::applyModelConfigEnv()` 同时设置了 `OPENAI_API_KEY`/`OPENAI_BASE_URL` 和
`MIDSCENE_MODEL_API_KEY`/`MIDSCENE_MODEL_BASE_URL` 两套环境变量名——官方不同模型的配置
示例里两套前缀都出现过，不确定当前装的版本实际认哪个，两套都设更保险。
