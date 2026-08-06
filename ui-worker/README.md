# ui-worker

AI-TestOps 的 UI 自动化测试执行端。基于 [Midscene.js](https://midscenejs.com) 驱动 Playwright (Web) / adb (Android) / WebDriverAgent (iOS) 执行 UI 自动化测试任务，并将结果与截图回调至后端。

---

## ⚡ 快速开始

### 方式一：一键安装向导 (推荐)
```bash
npm run setup
```
> 向导会自动引导完成环境检查、依赖安装、浏览器二进制下载、配置生成及后台进程拉起。

---

### 方式二：手动分步启动

#### 第 0 步：前置准备与环境确认
1. **确认 Node.js 版本**: `>= 20.0.0` (`node --version`)
2. **检查后端及中间件**:
   - 确认 `backend/` 正常运行：`curl http://127.0.0.1:8986/api/v1/health`
   - 确认 Postgres / Redis 中间件服务启动成功。
3. **设置 AI 视觉模型**:
   - 登录前端平台，进入「系统设置 → AI 模型配置」，确认已添加可用的 AI 视觉模型（如 `qwen-vl-max` / `GLM-V` 系列 / 豆包视觉模型）。
   - 在「UI 自动化设置」中将该视觉模型设为默认模型。

#### 第 1 步：安装依赖与浏览器
```bash
cd ui-worker
npm install
npx playwright install chromium
```

#### 第 2 步：配置 `.env`
```bash
cp .env.example .env
```
修改核心配置项：
```ini
# 服务端连接（必须与 backend 的 Redis 配置一致）
BACKEND_BASE_URL=http://127.0.0.1:8986
REDIS_HOST=127.0.0.1
REDIS_PORT=6380
REDIS_PASSWORD=

# Worker 运行参数
AGENT_NAME=ui-worker-local
MAX_TASKS=3
PLATFORM=web                        # 平台可选: web | android | ios

# 必须填写：大模型家族名称（与后端的 AI 视觉模型对应）
MIDSCENE_MODEL_FAMILY=qwen2.5-vl   # 可选: qwen2.5-vl, qwen3-vl, glm-v, doubao-vision 等

# 生产环境安全密钥（必须与 backend/.env 保持一致，本地单机联调可留空）
AGENT_SHARED_SECRET=
UI_TASK_PAYLOAD_ENCRYPTION_KEY=
```

#### 第 3 步：启动进程
```bash
# 开发调试模式（前台运行，控制台直接打印日志）
npm start

# 后台常驻运行（nohup 方式）
nohup npm start > worker.log 2>&1 & echo $! > worker.pid
```

---

## 🛠 进程管理与常用命令

### 1. 基础命令
| 操作 | 命令 |
|---|---|
| **查看实时日志** | `tail -f worker.log` |
| **检查进程状态** | `kill -0 $(cat worker.pid) 2>/dev/null && echo "✅ 运行中" \|\| echo "❌ 已停止"` |
| **停止 Worker** | `kill $(cat worker.pid)` 或 `pkill -f 'tsx src/index.ts'` |

### 2. 使用 PM2 托管运行（生产/开发推荐）
```bash
# 全局安装 pm2
npm install -g pm2

# 启动 Worker
pm2 start npm --name ui-worker -- start

# 查看日志
pm2 logs ui-worker

# 重启 Worker
pm2 restart ui-worker

# 停止进程
pm2 stop ui-worker

# 设置开机自启
pm2 save && pm2 startup
```

---

## 💡 调试技巧：拉起可见浏览器窗口 (有头模式)

当需要直观观察 Midscene 页面操作或排查 UI 元素定位问题时：

- **方式 A（推荐，按需单次调试）**：  
  在前端平台「UI 自动化用例管理」页面顶部勾选 **“调试模式”** 运行。单个任务会自动拉起有头浏览器，无须修改 `.env` 或重启 Worker。
- **方式 B（进程级全局开启）**：  
  修改 `.env` 配置文件：
  ```ini
  HEADLESS=false     # 开启真实可见的 Chromium 窗口
  SLOW_MO_MS=300     # 步骤间停顿 300ms，方便肉眼观察
  ```
  修改后重启 Worker 生效。*(注：需宿主机具备桌面 UI 环境)*

---

## 📱 移动端接入指引 (Android / iOS)

### Android 模式 (`PLATFORM=android`)
1. 确认机器已安装 `adb` 并且连接目标设备：
   ```bash
   adb devices
   ```
2. 安装 Android 依赖：
   ```bash
   npm install @midscene/android
   ```
3. 登录前端，在「设备管理」页面登记设备 UDID 并将其关联归属至当前 Agent。

### iOS 模式 (`PLATFORM=ios`)
1. 启动 WebDriverAgent (WDA) 服务（默认 8100 端口）：
   ```bash
   git clone https://github.com/appium/WebDriverAgent
   cd WebDriverAgent
   xcodebuild -project WebDriverAgent.xcodeproj -scheme WebDriverAgentRunner -destination 'platform=iOS Simulator,name=<设备名>' test
   ```
2. 安装 iOS 依赖：
   ```bash
   npm install @midscene/ios
   ```
3. 登录前端，在「设备管理」页面登记 WDA 地址 (`wda_host` / `wda_port`) 并将其关联归属至当前 Agent。

---

## ❓ 常见问题排障

1. **报错 `Default model family is required...`**
   - **原因**：未配置 `.env` 中的 `MIDSCENE_MODEL_FAMILY`。
   - **解决**：根据后端配置的视觉模型家族填写对应名称（如 `qwen2.5-vl` / `glm-v`）并重启 Worker。

2. **前端「Agent 管理」页面未显示 Agent 在线**
   - **原因**：Redis 连接配置不匹配或网络连通问题。
   - **解决**：核对 `ui-worker/.env` 中的 `REDIS_HOST` 与 `REDIS_PORT` 是否与后端 `backend/.env` 保持完全一致。
