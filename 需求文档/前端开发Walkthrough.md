# AI-TestOps 第一期开发 Walkthrough

## 完成概述

成功搭建了 AI-TestOps 后端项目骨架，完成了核心数据库模型设计。

## 项目结构

```
backend/
├── pyproject.toml              # 依赖配置
├── README.md                   # 项目说明
├── .env.example                # 环境变量示例
└── app/
    ├── main.py                 # FastAPI 入口
    ├── core/                   # 核心配置 (4 files)
    │   ├── config.py           # 应用配置
    │   ├── security.py         # 密码/JWT/证书加密
    │   └── database.py         # 异步数据库连接
    ├── models/                 # SQLAlchemy 模型 (11 files)
    │   ├── user.py             # 用户（多租户）
    │   ├── project.py          # 项目
    │   ├── certificate.py      # MQTT 证书（加密存储）
    │   ├── test_case.py        # 测试用例 + 版本管理
    │   ├── test_suite.py       # 测试集合
    │   ├── test_scenario.py    # 测试场景
    │   ├── test_step.py        # 测试步骤（多态设计）★
    │   ├── test_plan.py        # 测试计划
    │   └── test_execution.py   # 执行实例
    ├── schemas/                # Pydantic Schemas (11 files)
    │   └── test_step.py        # 多态验证（Discriminated Union）★
    └── api/v1/                 # API 路由 (4 files)
        ├── health.py           # 健康检查
        ├── auth.py             # 认证
        ├── users.py            # 用户 CRUD
        └── projects.py         # 项目 CRUD
```

---

## 核心设计决策

### 1. 多协议 Step 存储（★ 重点）

**问题**：如何在同一张表中存储 HTTP、MQTT、WAIT、SCRIPT 等不同类型的步骤？

**解决方案**：`step_type` + `step_config` (JSONB)

```python
# models/test_step.py
class StepType(str, Enum):
    HTTP = "http"
    MQTT_PUBLISH = "mqtt_publish"
    MQTT_SUBSCRIBE = "mqtt_subscribe"
    MQTT_WAIT = "mqtt_wait"
    WAIT = "wait"
    SCRIPT = "script"
    UI_ACTION = "ui_action"

class TestStep(BaseModel):
    step_type: StepType      # 类型鉴别器
    step_config: JSONB       # 类型相关配置
```

**Pydantic 多态验证**：

```python
# schemas/test_step.py
StepConfigUnion = Annotated[
    Union[HttpStepConfig, MqttPublishStepConfig, ...],
    Field(discriminator="type"),
]
```

---

### 2. 用例版本管理

**确保历史执行结果不失真**：

```
TestCase (逻辑实体)
    │
    └── CaseRevision (版本快照)
           │
           └── TestExecution (执行绑定 Revision)
```

---

### 3. MQTT 证书加密存储

```python
# core/security.py
def encrypt_certificate(content: str) -> str:
    """使用 Fernet 加密证书内容"""
    
# models/certificate.py
encrypted_content: Mapped[str]  # 加密后存储
```

---

## 下一步行动

1. **安装依赖**：`pip install -e .`
2. **创建数据库**：PostgreSQL 中创建 `ai_testops` 数据库
3. **配置环境变量**：复制 `.env.example` 为 `.env` 并修改
4. **启动服务**：`uvicorn app.main:app --reload`
5. **继续开发**：实现 CRUD 业务逻辑和 Alembic 迁移

---

## 第二期完成：分布式 Agent 与执行引擎

### 新增核心模块

```
app/core/executor/
├── context.py    # 执行上下文（变量作用域/提取/替换）
├── runners.py    # 多态执行器 (HTTP/MQTT/Wait/Script)
└── engine.py     # 场景编排与报告生成

app/services/
└── agent_service.py  # Agent 注册/发现/Sticky 策略
```

### MqttRunner 异步等待核心逻辑

**问题**：如何实现"发布指令 → 等待特定回包"的同步化测试？

**解决方案**：`asyncio.Future` + 消息回调

```python
# 1. 创建 Future 作为等待句柄
future = asyncio.get_event_loop().create_future()

# 2. 注册到连接池的 pending_waits
pool.register_wait(topic, future, match_condition)

# 3. 异步等待 Future 完成或超时
message = await asyncio.wait_for(future, timeout=30)

# 4. 当收到匹配消息时，连接池调用：
future.set_result(MqttMessage(topic, payload))
```

### 变量传递机制

```python
ctx = ExecutionContext()

# 三层作用域
ctx.set("token", "abc", scope="global")     # 跨场景共享
ctx.set("device_id", "001", scope="scenario")  # 场景内共享
ctx.set("temp", "...", scope="step")        # 步骤内临时

# 变量替换
url = ctx.substitute("https://api.com/{{device_id}}/status")
# -> "https://api.com/001/status"
```

---

## 第三期完成：AI 测试用例生成模块 (RAG + LLM)

### 新增模块结构

```
app/services/ai/
├── config.py      # AI 配置（Mock/OpenAI/Gemini 切换）
├── ingestion.py   # 文档摄入（加载 → 分块 → 向量化）
├── retriever.py   # RAG 检索（pgvector Top-K）
└── generator.py   # 测试用例生成器（Prompt Engineering）

app/models/
└── vector_store.py  # DocumentChunk / RequirementDocument
```

### System Prompt 设计亮点

**让 LLM 理解 HTTP vs MQTT 的区别**：

```markdown
### HTTP 请求 (type: "http")
用于 REST API 调用，**必须包含 URL**。

### MQTT 发布 (type: "mqtt_publish")
用于向设备发送 MQTT 指令，**必须包含 Topic**。

### MQTT 等待 (type: "mqtt_wait")
用于等待设备回包，**必须包含 Topic 和匹配条件**。
```

**强制 JSON 输出**：
- OpenAI: 使用 `response_format: {"type": "json_object"}`
- System Prompt 中明确只输出 JSON，不要额外文字

### Mock 模式

配置 `.env`：
```bash
LLM_PROVIDER=mock        # mock / openai / gemini
EMBEDDING_PROVIDER=mock
```

Mock 模式下会根据用户输入关键词返回不同类型的预设用例：
- 包含 "mqtt/设备/iot" → IoT 测试用例
- 包含 "登录/login" → 登录测试用例
- 其他 → 通用 HTTP 测试用例

---

## 第四期完成：UI 自动化引擎 (Playwright)

### 新增模块结构

```
app/services/ui/
├── pom_loader.py  # POM 加载器（JSON → Selector）
├── browser.py     # 浏览器生命周期（Context 复用）
└── runner.py      # UIRunner（含失败截图装饰器）
```

### 浏览器复用策略

```
Browser（全局单例）
  ├── Context A（Scenario 1，Cookie 隔离）
  │     └── Page 1
  ├── Context B（Scenario 2）
  │     └── Page 2
  └── Context C（Scenario 3）
        └── Page 3
```

**配置**：
```bash
HEADLESS=true     # 无头模式
BROWSER_TYPE=chromium
SLOW_MO=0
```

### 失败自动截图

```python
@auto_screenshot_on_failure
async def execute(self, ...):
    # 步骤失败时自动调用：
    # page.screenshot() → storage/screenshots/{execution_id}/{step_id}.png
```

### POM 引用

```python
# POM JSON
{"elements": {"usernameInput": "#username"}}

# 测试步骤中使用
{"selector": "@loginPage.usernameInput"}
# 自动解析 → "#username"
```

---

## 第五期完成：前端核心架构 (Vue 3 + Vite)

### 项目结构

```
frontend/
├── package.json        # 依赖（Vue 3, Ant Design Vue, Monaco Editor）
├── vite.config.ts      # 路径别名、代理配置
├── tsconfig.json
└── src/
    ├── main.ts         # 入口
    ├── App.vue         # 根组件（暗色主题）
    ├── types/index.ts  # TypeScript 类型定义
    ├── api/index.ts    # Axios 封装
    ├── router/index.ts # 路由配置
    ├── stores/
    │   ├── project.ts  # 项目状态
    │   └── execution.ts # WebSocket 实时日志
    ├── layouts/
    │   └── MainLayout.vue # 主布局
    └── components/
        ├── common/MonacoEditor.vue  # 代码编辑器
        ├── console/LogViewer.vue    # 流式控制台
        └── case/StepEditor.vue      # 用例编辑器
```

### 核心组件亮点

**StepEditor.vue** - 最复杂的表单组件：
- 左侧：可拖拽步骤列表（vuedraggable）
- 右侧：根据 step_type 动态切换表单

**execution.ts Store** - WebSocket 状态管理：
- 自动重连（最多 5 次）
- 实时日志接收
- 状态同步

### 安装和运行

```bash
cd frontend
npm install
npm run dev
```

---

## 第六期完成：前后端连接层 (API + WebSocket)

### 数据流

```
┌─────────────────────────────────────────────────────────────┐
│                      完整日志推送流程                         │
├─────────────────────────────────────────────────────────────┤
│                                                             │
│  Frontend                    Backend                         │
│  ────────                    ───────                         │
│                                                             │
│  1. POST /execute ────────────> 创建 Execution 记录          │
│     (scenario_id)               返回 execution_id            │
│                                                             │
│  2. WS /ws/{id} ──────────────> ConnectionManager.connect()  │
│                                                             │
│  3. <─── 缓存日志 ──────────────                              │
│                                                             │
│  4.                    BackgroundTask:                       │
│                        run_scenario_async()                  │
│                          │                                   │
│                          ├─> log_callback()                  │
│                          │     │                             │
│  5. <─── LogMessage ─────────── manager.broadcast()          │
│          (type: log)                                         │
│                          │                                   │
│                          ├─> step_result_callback()          │
│                          │                                   │
│  6. <─── LogMessage ─────────── manager.broadcast()          │
│          (type: step_result)                                 │
│                          │                                   │
│                          └─> status_callback()               │
│                                                             │
│  7. <─── LogMessage ─────────── (type: complete)            │
│                                                             │
└─────────────────────────────────────────────────────────────┘
```

### 核心代码

**后端 [execution.py](file:///e:/testproject/AI-TestOps/backend/app/api/v1/execution.py)**
- `POST /executions/execute` - 启动执行，返回 execution_id
- `WS /executions/ws/{id}` - 实时日志推送
- `ConnectionManager` - WebSocket 连接管理
- `create_log_callback()` - Runner → WebSocket 的回调链

**前端 [ProjectDetail.vue](file:///e:/testproject/AI-TestOps/frontend/src/views/ProjectDetail.vue)**
- 集成 StepEditor + LogViewer
- 保存/运行按钮
- WebSocket 状态指示器
