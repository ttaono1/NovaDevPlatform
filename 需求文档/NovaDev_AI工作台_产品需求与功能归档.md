# NovaDev AI 工作台 — 综合产品需求、架构规格与演进变更归档文档

> **文档性质**：产品需求规格（PRD）+ 技术架构基线 + 全量检视/变更修复归档（由原 V3 实施方案、AI 中台化 v3 终审方案及全部实际开发与线上修复记录综合汇总，无遗漏）  
> **产品名称**：**NovaDev** 智能研发平台（原 `AI-TestOps` 全面去测试局限、升级研发平台命名；入口 `app.novadev:app`）  
> **代码仓库与分支**：`ai-testops` / `20261222-testops-aiagent-tongtao`  
> **技术栈**：Python 3.12 + FastAPI + SQLAlchemy Async + PostgreSQL 16 (`pgvector`) + Redis 7 + Vue 3 + TypeScript + Ant Design Vue + 独立 Python Host Agent（`systemd`）  
> **数据库迁移基线**：Alembic `v68_ai_gateway_and_profiles` ～ `v79_ai_repos_reconcile`  
> **自动化测试基线**：后端 `22/22` 核心单测全绿，前端 `vue-tsc -b && vite build` 零报错，生产环境 `172.16.20.241` 已实测上线  
> **归档日期**：2026-12-23

---

## 一、产品定位、建设目标与核心架构决策

### 1.1 产品定位
将 **`ai_platform`** 打造为 **NovaDev 统一 AI 研发中台**：
1. **统一出入口、避免业务耦合**：全平台所有 AI 推理、智能助手、云端 Claude Code、Web 终端、Skill/Agent、飞书协同、审批与治理能力全部收敛在独立模块 `backend/app/modules/ai_platform/`，既有业务 AI 调用统一收口至 `ai_service` 外观层。
2. **IoC 依赖反转、业务零大改**：AI 中台核心（`ai_platform`）零反向依赖任何业务表 ORM；宿主业务（缺陷、需求、项目、测试计划、执行、套件，以及未来的项目计划与项目 Wiki）通过 `DomainRegistry` 主动注册插件即可即插即用，现有业务主表零结构大改。
3. **跨平台标准化复用**：一套前端组件与页面在 NovaDev 统一维护，对外通过 **Embed Token + 纯净嵌入壳（`/embed/ai/:mode`）+ 零依赖 JS SDK（`novadev-ai-sdk.js`）+ 外部 Webhook 域注册**，支持其他内部平台 5 行代码接入并自动跟随升级。

### 1.2 已锁定的 6 项顶层架构决策
| 决策项 | 最终方案 | 决策依据 |
|---|---|---|
| **技术栈与独立性** | 全栈 Python（FastAPI 主后端 + 独立 Python Host Agent） | NovaDev 作为独立应用交付，不复用/不耦合 `ai-work` Go 代码，长期维护团队技术栈统一 |
| **LLM 网关选型** | **方案 C：完备内建 LLM 网关（`ai_gateway`）** | 支持直连 Anthropic/OpenAI/Gemini/国产模型，也支持把现有 `ccr-proxy` 挂为普通上游，功能无残缺 |
| **飞书集成方式** | 独立飞书自建应用 + NovaDev 独立通讯录匹配 | 彻底替代原有大群广播，支持责任人 1v1 私聊仅本人可见与双向会话/审批 |
| **多 Worker 拓扑** | 无状态多 Worker API + 独立单实例 `ai-worker` + Redis 总线 | 解决多 Worker 下飞书 WS 重复建连、Host Agent 路由盲区、定时任务重复触发 |
| **品牌与模块命名** | 全平台统一 **NovaDev**；原「将作监」更名为 **Claude 会话台** | 脱离单一测试平台范畴，全面清除 `AI-TestOps`、`天工台`、`将作监`、`方寸斋` 历史字样 |
| **中台解耦架构** | IoC `DomainRegistry` + 独立 Axios `AiPlatformClient` + 嵌入 SDK | 应对未来需求/缺陷/项目/测试计划/项目计划/Wiki 持续改版及外部平台标准化接入 |

---

## 二、总体系统架构、多 Worker 拓扑与信息架构

### 2.1 系统分层与部署拓扑

```mermaid
flowchart TD
    U["用户（Web 工作台 / 业务详情页内嵌 / 外部平台 SDK / 飞书）"] --> FE["Vue3 + AntDV 前端 & /embed/ai/* & novadev-ai-sdk.js"]
    U <-->|飞书 Open API + WS 长连接| FS["独立飞书自建应用机器人"]
    FE -->|REST / SSE / WS| BE["FastAPI backend (app.novadev:app, 多 Gunicorn Worker)"]

    subgraph BE_SVC["backend 容器（无状态 API / 网关 / 流式接入）"]
      GW["完备内建 LLM 网关 /gw/v1/*"]
      MCP["统一 HTTP MCP /api/v1/mcp (mcp__novadev__*)"]
      ASST["内置多轮助手 + 滚动摘要"]
      CC_API["Claude 会话台 / 终端 / 文件 / 代码仓 / 知识库 / 治理 / Embed API"]
      REG["IoC DomainRegistry (EntityContext / DraftHandler / KnowledgeSource)"]
      DOM["宿主领域适配器 app/domains/ai_adapters/"]
      AGENT_HUB["HostAgentHub (WS 接入 + 跨 Worker Redis 路由)"]
    end

    subgraph WORKER_SVC["ai-worker 容器（单实例常驻守护 python -m app.worker_main）"]
      FS_WS["飞书 WS 长连接（Redis 租约锁防双活）"]
      BATCH_W["Claude 批量派发 Watcher"]
      RECON["Claude 崩溃对账巡检 (60s) & 审批超时清理"]
      SCHED["APScheduler + 临近到期/逾期/每日汇总 1v1 提醒 + 终端 CLI 审计同步"]
    end

    BE --> BE_SVC
    DOM -.register.-> REG
    FS <--> FS_WS
    BE_SVC <-->|Redis Streams + Pub/Sub + 分布式锁| R[("Redis 7")]
    WORKER_SVC <--> R
    BE_SVC --> DB[("PostgreSQL 16 + pgvector")]
    WORKER_SVC --> DB
    GW --> UP["上游模型池（Anthropic / OpenAI / Gemini / DashScope / ccr-proxy）"]
    AGENT_HUB <-->|WSS 协议 v1 + 二进制 PTY 帧| AG["独立 Python Host Agent（执行机 systemd）"]
    AG -->|setuid + cgroup v2 + 本地 realpath| LX["Linux 个人隔离 /archive/home/<user> + 独立 CLAUDE_CONFIG_DIR"]
    LX -->|POST /api/v1/mcp| MCP
    LX -->|ANTHROPIC_BASE_URL=/gw| GW
```

### 2.2 跨 Worker 关键一致性约束
1. **SSE 对话与运行事件无损续传**：每轮事件同步持久化至 DB（`ai_job_events` / `ai_claude_run_events`）与 Redis Stream（`stream:run:{id}`），任意 Worker 均可按 `after_seq` 无缝接管断线重连。
2. **Host Agent 跨 Worker 路由**：Agent 建连时在 Redis 注册 `agent:owner:{server_id} -> hub_instance_id`（TTL 45s 心跳续期）并订阅 `chan:agent:cmd:{server_id}`；非连接持有 Worker 经 Pub/Sub 转发 RPC 并从 `chan:agent:resp:{caller}` 回收结果。
3. **PTY 零膨胀二进制帧**：PTY 实时字节流采用 `[0x01][36B pty_id][raw bytes]` 二进制帧转发，消除 Base64 膨胀；跨 Worker 经 `chan:pty:out:{pty_id}` 广播。
4. **单实例守护职责分离**：飞书长连接、APScheduler、到期/逾期/日报扫描、批量派发 Watcher、终端 CLI 审计同步、审批超时兜底与 Claude 崩溃对账巡检全部收敛在独立单实例 `ai-worker` 容器，重启 API 不掉飞书连接、不重复发通知。

### 2.3 完整页面导航与路由清单

| 分组 | 页面名称 | 前端路由 | 核心能力 |
|---|---|---|---|
| **AI 工作台** | AI 智能助手 | `/ai/assistant` | 个人/项目双作用域问答、只读代码仓溯源、统一知识库检索、草稿确认、长会话摘要与项目记忆 |
| **AI 工作台** | Claude 会话台 | `/ai/claude` | 云端多轮 Claude Code、子 Agent 多 Tab、顶部提醒条、Worktree、可写白名单、分享头像栈、崩溃对账、右侧文件树插路径 |
| **AI 工作台** | Web 终端 | `/ai/terminal` | 多标签持久 tmux 终端（上限 8）、关闭二次确认、右侧文件树路径直插/拖拽到终端 |
| **AI 工作台** | 个人文件管理 | `/ai/files` | 个人隔离目录树、上传下载、在线编辑、复制移动、部门共享与 7 天外链分享 |
| **AI 工作台** | 我的服务器 | `/ai/my-servers` | 纳管个人专属执行机、一键安装 Host Agent、授权共享给同事 |
| **AI 工作台** | 草稿箱与审批 | `/ai/approvals` | 统一三层审批中心：AI 写意图草稿箱（可编辑/附件/批量采纳）/ Claude 工具审批 / 高危与质量复核 |
| **AI 工作台** | 批量派发中心 | `/ai/batch` | `merged` / `per_item` 批量派发工作项给 Claude、后台监控与失败项单独重试 |
| **AI 工作台** | 用量与密钥 | `/ai/usage` | 个人多桶配额与 Token/费用明细、个人长期网关 Key 管理、个人 Git PAT/SSH 凭证、飞书偏好 |
| **AI 测试工具** | 文档/生成/评审 | `/ai/documents` `/ai/generate` `/ai/review` `/ai/records` | 需求文档管理、AI 用例生成与评审记录 |
| **系统治理** | LLM 网关管理 | `/settings/ai-gateway` | 上游 Provider 池、多 Key 轮询、熔断状态、模型路由、来源规则、定价与个人临时加额 |
| **系统治理** | Skill 与 Agent 配置 | `/settings/ai-skills` | 主/子 Agent 分层编排、Skill 注册与三端生效开关、版本回滚、**只读代码仓库与知识源管理** |
| **系统治理** | 执行服务器与账号 | `/settings/ai-servers` | 全局执行机管理、一键开通 Linux 个人隔离账号与目录、按人工具策略（`AIUserPolicy`） |
| **系统治理** | 飞书机器人配置 | `/settings/feishu-bot` | 独立飞书自建应用配置、连通测试、邮箱/手机自动匹配绑定、提醒手动触发 |
| **系统治理** | AI 审计与资源监控 | `/settings/ai-audit-reports` | 三渠道会话审计、安全操作日志、全员磁盘水位、按人 CPU/内存/进程监控与高危查杀 |
| **业务页内嵌** | 业务详情页 AI 面板 | 缺陷详情/列表、测试计划详情、项目列表 | 上下文锁定 `EntityAiPanel`、草稿确认回刷宿主页、一键派发 `DispatchToClaudeButton`、与悬浮抽屉互斥 |
| **外链 / SDK** | 分享文件 / 嵌入壳 | `/share/:token` `/embed/ai/:mode` | 个人文件外链预览下载；外部平台 iframe 纯净嵌入壳与 `/sdk/novadev-ai-sdk.js` |

---

## 三、核心功能模块详细需求规格

### 3.1 完备内建 LLM 网关（`ai_gateway`）与安全密钥底座

#### 1. 协议端点矩阵（`/gw/v1/*`）
| 端点 | 协议 | 关键要求 |
|---|---|---|
| `POST /gw/v1/messages` | Anthropic Messages | 流式 SSE & 非流式、`tool_use`/`tool_result`、Extended Thinking（`thinking`/`signature`/`thinking_delta`）、Prompt Caching（`cache_control` 透传 + `cache_creation/read_input_tokens`）、多模态图片 |
| `POST /gw/v1/messages/count_tokens` | Anthropic Token 计数 | 优先转发上游；不支持的上游自动降级本地估算器返回标准结构（保障 Claude CLI 正常运行） |
| `POST /gw/v1/chat/completions` | OpenAI Chat | 流式 SSE（强制补 `stream_options.include_usage=true`）、`tools`/`tool_choice`、`reasoning_content`、多模态 |
| `POST /gw/v1/embeddings` | OpenAI Embeddings | 供 `pgvector` 知识库检索统一计量与限额 |
| `GET /gw/v1/models` | 模型目录 | 返回调用方有权限访问的逻辑模型别名列表 |

#### 2. 跨协议双向翻译、Provider 熔断与多桶配额
- **同协议透传 + 跨协议翻译**：Anthropic → Anthropic/`ccr-proxy` 字节级零损透传并旁路解析 `usage`；Anthropic ↔ OpenAI 兼容（DeepSeek/Qwen/vLLM）与 Gemini 完整状态机双向翻译；下游断连立即取消上游流防止偷跑。
- **Provider 池与熔断**：支持多 Key 轮询、权重、超时、429/5xx 滑动窗口自动熔断与半开探测、Fallback 链无缝切换；支持按 `source`（`claude_web`/`claude_terminal`/`assistant_main`/`assistant_sub`/`batch`/`legacy_*`）与用户/组路由至不同模型。
- **双轨凭据与多桶配额**：
  - 个人长期 Key（`tpgw_<prefix>_<rand>`，仅创建回显一次，库中只存前缀 + `SHA-256`）+ 24h 会话短期 Token；
  - 按 `claude` / `thirdparty` / `embedding` 三桶控制日/周/月配额（`NULL` 跟默认、`0` 不限、正数专属上限）；支持管理员临时加额并落 `ai_gateway_quota_adjustments`；超额返回标准 429 与重置时间；
  - 精确区分输入 / 缓存写入 / 缓存读取 / 输出 / 思考 Token 独立计价。
- **既有 AI 能力收口**：存量 `ai_model_configs` 经 `v68` 自动迁移至网关；`backend/app/services/ai/generator.py` 改为薄适配层委托 `ai_platform.facade.ai_service`，全仓旧 AI 调用点统一享受网关计费、熔断与审计。

#### 3. 加密与日志脱敏底座（`backend/app/core/crypto.py`）
- **算法**：`AES-256-GCM` + 随机 12-byte Nonce + **AAD（`tenant_id|table|record_id|field` 防密文跨记录移植）**，密文前缀 `enc:v1:`；主密钥由 `AI_MASTER_ENCRYPTION_KEY` 提供（支持多版本轮换）。
- **强制加密字段**：上游 Provider API Key、飞书 App Secret / Encrypt Key / Verification Token、飞书用户 OAuth Token、个人 Git PAT/SSH 私钥、只读代码仓 PAT；Agent Token 仅存单向哈希。
- **日志脱敏**：全局日志 Filter 与审计落库前自动擦除 `tpgw_`、`sk-`、`clm_`、`wtx_`、`Bearer ` 等凭据片段。

---

### 3.2 个人账号隔离、双层目录与独立 Python Host Agent

#### 1. 个人账号与双层目录隔离
- 管理员一键为平台用户开通执行机个人账号（`POST /api/v1/ai-platform/host/admin/users/{id}/provision`），初始密码仅回显一次不落盘：
  ```text
  /archive/home/<linux_user>/                               # 0700 个人隔离主目录
  ├── .claude/settings.json                                 # 平台下发，固定 ANTHROPIC_BASE_URL=/gw
  ├── workspace/                                            # 默认代码/资料工作目录
  └── .novadev/attachments/<session_id>/                    # 会话上传附件落盘

  /var/lib/novadev-agent-claude/<user>/<config_session_id>/ # 0700 每会话独立 CLAUDE_CONFIG_DIR
  ├── settings.json / .claude.json                          # 0600，隔绝全局 MCP
  ├── mcp_platform.json                                     # 0600，瞬态平台 MCP 配置 (mcpServers.novadev)
  ├── skills/ agents/ commands/                             # 逐条软链选中的四源条目
  └── projects/                                             # 独立 transcript 目录（上限 512MB）
  ```
- 支持**全局执行机**与**个人专属执行机**（`scope=personal`，免受全局 cgroup 硬限，支持授权共享给指定同事 `ai_server_shared_users`）。

#### 2. 独立 Python Host Agent（`host-agent/`）核心能力与安全边界
- **WS 协议 v1**：`WSS <master>/api/v1/agent/connect`，Bearer Token 鉴权，指数退避自动重连（1s→30s），15s 心跳 + 45s 超时；支持帧类涵盖：
  - 生命周期：`hello` / `heartbeat`
  - 账号：`user.create` / `user.verify`
  - PTY 终端：`pty.open` / 二进制 `pty.data` / `pty.resize` / `pty.close`（绑定 `tmux` 保活）
  - Claude 执行：`exec.open` / `exec.input` / `exec.steer` / `exec.approve` / `exec.update_policy` / `exec.interrupt` / `exec.stop_task` / `exec.close` / `exec.journal_replay` / `exec.state`
  - 文件与 Git：`fs.*` / `git.*` / `worktree.*`（**强制经 `setuid` `fileop_helper` 以目标用户身份执行**，禁止越界 `home_dir` 与篡改 `.git`）
  - 配置与观测：`config.catalog` / `config.cleanup` / `config.sync_user_platform` / `cli_audit.scan` / `storage.usage` / `resource.usage` / `resource.kill`
- **进程与防失控安全**：Python 3.10+ 原生 `user/group/extra_groups` 安全降权（禁用 `preexec_fn`）、`os.killpg` 整组清理（SIGTERM → 5s SIGKILL）、`cgroup v2`（`MemoryMax=4G / CPUQuota=200% / TasksMax=256`）、本地磁盘 `RunJournal` 防 Master 重启丢事件。

---

### 3.3 AI 智能助手工作台（`/ai/assistant`）、悬浮抽屉与业务内嵌 AI

1. **三类作用域与防刷屏策略**
   - 支持 `personal`、`project` 及所有 `DomainRegistry` 动态注册的业务实体作用域（`defect`、`test_plan`、`requirement`、`execution`、`suite` 等，兼容别名 `plan`）。
   - `GET /assistant/conversations` 默认 `include_entity=false` 只返回 `personal/project`，防止几十条缺陷详情会话刷屏淹没主列表。
   - 实体会话创建/复用意图经 `POST /assistant/entity-session` 幂等获取；对话引擎自动调用 `EntityContextProvider.get_snapshot` 注入实时快照、写入 `anchored_project_id`（不丢失项目记忆与项目代码仓锚点）并附加 `url_path` 引用。
2. **分层 Agent 委派与渐进式 Skill 披露**
   - 7 个内置 Agent：`main`（主助手）+ 6 个子 Agent（`execution` / `quality` / `asset` / `knowledge` / `code` / `report`），已有租户启动时对 `main` 做无损增量合并（自动补齐新增子 Agent 与工具，不覆盖管理员编辑）。
   - 12+ 出厂内置核心 Skill（涵盖接口失败自愈、缺陷研判提单、**通用 ADB 本机/远程 SSH 一步直传截图提单**、首轮/回归/兼容测试、缺陷转回归用例、证据上传、测试日报、飞书文档读取、需求覆盖率、Android/性能/模板测试、**只读代码仓溯源**），严格遵守 L1 ≤ 200B、正文 ≤ 6KB 与工具白名单校验。
3. **长会话滚动摘要压缩与候选项目记忆（`assistant/history_digest.py`）**
   - 复用现有 `ai_conversation_digests` 表（`v78` 扩列 `upto_message_id`、`compacted_count`），消息数 > 40 自动压缩早期历史并保留近 30 条活跃窗口。
   - 使用 Redis 分布式锁（`lock:ai_digest:{conv_id}`，Lua 校验 token 安全释放，异常降级进程内 `asyncio.Lock`）防多 Worker 并发双写；精准 `(created_at, id)` 复合游标并向后兼容老记录 `upto_message_id IS NULL`。
   - 仅 `scope_type == "project"` 提炼候选项目记忆，Prompt 注入已有 `AIScopeMemory` 标题列表去重（无长期约定返回 `[]`），唯一出口为 `AIIntent(propose_scope_memory)` 进统一草稿箱确认；模型失败安全降级全量回放。
   - 前端提供「已压缩 N 条早期消息」徽章、摘要查看弹窗及「立即压缩」按钮。
4. **业务详情页内嵌 AI 面板 & 一键派发（`EntityAiPanel.vue` + `DispatchToClaudeButton.vue`）**
   - 已挂载至 **缺陷详情页**、**缺陷列表（批量派发）**、**测试计划详情页**、**项目列表页**；未来整改的需求、项目计划、Wiki、场景详情页只需 1 行组件即可接入。
   - 打开内嵌面板时通过 `aiUiState` 自动收起右上角悬浮 `AiChatDrawer.vue` 防双开冲突；面板内确认草稿后抛 `@draft-executed` 触发宿主详情页即时刷新。

---

### 3.4 Claude 会话台（`/ai/claude`）全能会话引擎

1. **多轮常驻执行与配置隔离**
   - 每会话独立 `CLAUDE_CONFIG_DIR`、`config_session_id` 与 `/clear` 后的 `current_cli_session_id` 解耦；支持运行中追加提问（`steer`）、32 条串行排队、10MB 多附件上传与剪贴板贴图、四源（平台/团队/个人/项目）技能与 Agent 勾选、自定义指令、MCP 双载体热切换（`main` 直连 vs `agent` 内联 `novadev` 子 Agent）。
   - 系统提示词强路由约束：① 闲聊/测试短句（如 `1`/`你好`）严禁乱调 MCP 工具；② 平台业务数据优先 `mcp__novadev__*`；③ 用户提供本机绝对路径（如 `/archive/home/...`）时必须直接按完整路径 `Read`/`Glob`/`Grep` 读取，不得改写或臆测；④ 飞书链接强制 `read_feishu_doc`；⑤ 测试执行前置只读预检，禁止 AI 代替人工复核签收。
2. **顶部统一优先级提醒条 + 子 Agent / 后台任务多 Tab 分栏**
   - `ClaudeAttentionBar.vue`：单条提醒严格按 `未确认 unknown 异常 > 断连/异常 > 待审批 > 队列等待 > 已归档` 展示。
   - 后端 `_build_run_work_logs` 保留 `assistant`/`user`/`system`（`task_started`/`task_progress`/`task_notification`）与 `parent_tool_use_id`，返回 `subagent_tasks`；前端顶部提供 `主 Agent | Subagent / Shell` 多 Tab 面板，主时间线内渲染紧凑跳转行 `ClaudeAgentTabRow.vue`，兼容 `subagent_view == "off"` 提示态，刷新页面完整还原。
3. **可写目录白名单精准放行（宿主机本地校验）**
   - `PUT /claude/sessions/{id}/writable-dirs` 配置相对 `work_dir` 白名单（上限 32 条，拒绝绝对路径与 `..`）。
   - 校验执行在 Host Agent `claude_exec.py` 本地，采用 `os.path.realpath(joined)`（兼容 Python 3.9+，防 `docs/new/../../evil.py`、`symlink/..` 等 5 类逃逸攻击），精准提取 `Write/Edit/MultiEdit` 的 `file_path` 与 `NotebookEdit` 的 `notebook_path`。
   - 不可绕过裁决优先级：**系统硬禁止 > 管理员 `AIUserPolicy deny` > 会话工具显式 `deny` > `writable_dirs` 自动放行 > `manual` 人工审批**。
   - 白名单、会话工具策略、管理员 `AIUserPolicy` 任一变更均通过 `exec.update_policy` RPC 热推送至运行中 Host Agent。
4. **Worktree 隔离分支并行子会话**
   - 单父会话最多 4 路并行 Worktree 子会话（`.worktrees/<父短id>-<slug>`，写入 `.git/info/exclude` 保持主工作区干净），事务复制父四源配置，支持无污染 `git merge-tree` 冲突预检、一键合并回父分支、丢弃清理。
   - 全部 4 个 Worktree 接口统一经 `_translate_worktree_rpc_error` 将非 Git 目录、无首次提交 `HEAD`、分支已存在、主区脏改动、Agent 离线等错误转译为明确中文 `400/503` 引导，彻底消除裸 500。
5. **个人会话细粒度分享 + 顶部协作者头像栈**
   - 支持按 `view`（只读）/ `operate`（可协作）分享给同事或用户组；Owner 锁定执行机 Linux 身份与普通工具审批权；顶部展示 `ClaudeParticipantStack.vue` 重叠头像栈与角色提示，点击直达分享管理。
6. **服务重启崩溃对账与 `unknown` 态人工解门禁**
   - Host Agent 暴露 `exec.state` 查询活进程与 `RunJournal`；Host Agent 每次重连自动触发 `reconcile_server_runs` + `ai-worker` 每 60s 巡检。
   - 失联轮次自动标 `unknown`、清理残留待审批、解锁僵死会话，同时在 `dispatch_next_queued_run` 暂停消费后续写指令队列；用户点击顶部「确认解除异常并恢复队列」或会话菜单「状态对账」后立即恢复。
7. **右侧文件树融合交互与会话内草稿确认卡**
   - 右侧 `HostFileTreePanel.vue` 融合彩色文件类型徽章、原生风格右键菜单（插入路径/复制路径/打开编辑/下载/生成 7 天分享链接/在此新建/重命名移动/复制到/删除）、`工作目录 | 个人目录 (~)` 切换、4 种路径插入（右键、悬停 `↵`、拖拽到输入框、预览弹窗插入）。
   - Claude 产出写意图草稿后会话流内嵌 `ClaudeDraftCard.vue`，支持就地编辑、上传/粘贴附件、采纳落库或跳过。

---

### 3.5 只读代码仓检索（P0-4）、统一知识库检索（P1-4）与统一 MCP 层

1. **只读代码仓库检索（P0-4）**
   - 数据表 `ai_code_repos` + REST API `/api/v1/ai-platform/code-repos` + 前端组件 `AiCodeReposPanel.vue`（挂载于「Skill 与 Agent 配置 → 代码仓库与知识源」与「智能助手 → 代码仓/知识库」）。
   - 严格限制 `http://` / `https://` 地址、Fail-Closed 可见性校验（`project` / `tenant` / `admin`）、原子克隆 + 10min TTL 增量 `fetch`、瞬态 0700 `GIT_ASKPASS`、路径 `safe_join_in_repo` 防软链/穿越逃逸、commit SHA & ref 正则防选项注入、8KB / 200 行 / 50 条截断。
   - 提供 7 个工具：`list_code_repos`、`git_log`、`git_show`、`git_diff`、`read_file`、`grep_code`、`list_dir`，同时注册至内置助手 `code` 子 Agent、`main` 助手与 MCP 端点。
2. **统一项目知识库检索（P1-4，面向未来项目 Wiki 零改动插拔）**
   - 纯中台引擎 `ai_platform/knowledge/service.py` + API `/api/v1/ai-platform/knowledge/{sources,search}`，遍历 `domain_registry.list_kb_providers()`，强制执行 Fail-Closed 二次 `filter_visible_ids` 权限复核，融合关键词加权打分与可选 `pgvector` 语义召回，输出标准可点击 `citations`。
   - 当前已注册 4 大宿主知识源（`app/domains/ai_adapters/kb_providers.py`）：**需求文档**（`requirement`）、**缺陷经验库**（`defect`，根因/修复建议加权）、**项目长期记忆**（`scope_memory`）、**代码仓文档**（`code_repo`，检索 `README*` & `docs/**/*.md`）。
   - **未来项目 Wiki 接入规范**：在项目管理下新增 Wiki 模块后，仅需注册 1 个 `KnowledgeSourceProvider(source_type="wiki", ...)` 即可零改动自动纳入全平台检索。
3. **统一 HTTP MCP（`POST /api/v1/mcp`）**
   - JSON-RPC 2.0 协议，工具全链路统一命名 `mcp__novadev__*`；24h `clm_` 与 90 天 `wtx_` 双令牌；每次调用实时校验 DB 用户权限与项目成员权；AI 写入测试结果强制打标 `source=ai, review_status=pending` 并硬拒绝 AI 自审；宿主机无托管白名单时强制 `--strict-mcp-config`。

---

### 3.6 Web 终端、个人文件管理、草稿箱三层审批与批量派发

1. **Web 终端（`/ai/terminal`）**：30s 一次性票据（Redis 存贮支持多 Worker）建 WS，底层 `tmux` 多 Tab 断线保活，支持重命名、关闭二次确认防误点；右侧 `HostFileTreePanel.vue` 支持一键/右键/拖拽将路径经 POSIX 安全转义写入当前活跃终端光标处（不自动回车，兼容 bash 与终端内交互式 `claude` CLI）。
2. **个人文件管理（`/ai/files`）**：个人家目录浏览、批量上传下载、在线文本编辑保存、部门空间共享与 7 天外链分享（`/share/:token`）。
3. **草稿箱与统一三层审批中心（`/ai/approvals`）**：
   - Layer 1（AI 写意图草稿箱）：`DraftItemPanel.vue` 采用「轻元数据 + 独立表单子组件 Map」混合模式，支持新建缺陷完整字段（项目/模块/版本/责任人/研发/测试/截止日/严重度/根因/修复建议/Markdown 描述/附件上传与粘贴）、缺陷状态流转、测试计划触发、批量派发、项目记忆的就地编辑与单条/批量采纳或跳过，支持 Claude 会话回跳与 `?intent_id=` 高亮。
   - Layer 2（Claude 运行时工具审批）：实时处理 `manual` 审批与 `AskUserQuestion`，超时自动过期。
   - Layer 3（高危策略与质量复核审批）：支持审批意见、自愈补丁确认与 AI 测试结果人工复核。
4. **任务批量派发（`/ai/batch`）**：支持 `merged`（合并 1 次 Run）与 `per_item`（逐项串行）；由 `DomainRegistry` 统一渲染任务 Prompt 与终态回写钩子（自动回写缺陷历史评论并飞书私聊通知）；`BatchWatcher` 确认进程级 `backgroundTasks` 清空后才判终态；支持单条失败项重试。

---

### 3.7 飞书独立自建应用集成（`/settings/feishu-bot`）

- 扩展复用 `feishu_integration_configs` 表，`app_secret`/`encrypt_key` 加密存储；`ai-worker` 单实例运行 `lark-oapi` WS 长连接（Redis 租约锁防双活），入站事件按 `event_id` 幂等去重。
- 独立通讯录匹配（`ai_user_im_bindings`）：支持邮箱/手机号自动匹配与手工绑定（`auto` 永不覆盖 `manual`）。
- 统一责任人解析 `RecipientResolver` + 4 类 1v1 私聊卡片（仅责任人可见）：缺陷/任务指派交互卡（原地 Patch）、每 15 分钟扫描临近到期/逾期提醒卡（东八区次日 00:00 判逾期）、东八区每日个人待办汇总卡、自愈补丁验证审批卡。
- 支持飞书内 `/ai`、`/cc` 双向会话与 2s 节流流式结果卡、200ms 聚合工具审批卡；后端已接好 `read_feishu_doc` 个人 OAuth 工具（待企业级应用 OAuth 权限到位后补前端授权卡）。

---

### 3.8 安全治理、全渠道审计、宿主机资源监控与跨平台 SDK

1. **权限与治理**：RBAC 权限码 + `AIUserPolicy` 按人限制最高权限模式、允许服务器与工具黑白名单；全量敏感操作写入 `ai_audit_logs`。
2. **三渠道统一会话审计（`/settings/ai-audit-reports`）**：覆盖智能助手、Claude 会话台、Web 终端 CLI（`ai-worker` 定时经 `cli_audit.scan` 增量同步），支持按渠道/用户/关键字检索回放。
3. **宿主机磁盘与 CPU/内存资源监控及安全查杀**：统计全员目录磁盘水位，实时采集各用户 CPU%、内存、进程数与活跃会话，预警/高危阈值自动标记，支持管理员一键查杀（仅杀 AI 会话 / 指定 PID / 清理该用户全部进程）。
4. **跨平台标准化 SDK**：
   - 后端：`POST /api/v1/ai-platform/embed/token` + `GET /embed/config` + `AI_EMBED_ALLOWED_ORIGINS` 白名单 + `DomainRegistry.register_external_webhook_domain()`；
   - 前端：独立 Axios 实例 `frontend/src/sdk/aiPlatformClient.ts`（不读 `localStorage`、401 不强跳 `/login`）+ 纯净嵌入壳 `EmbedShell.vue`（`/embed/ai/:mode`）+ 零依赖 `/sdk/novadev-ai-sdk.js` + `novadev-ai/v1` 双向 `event.origin` 白名单校验（严禁 `targetOrigin='*'`）。

---

## 四、数据库迁移链（`v68` ～ `v79`）全览

| 迁移版本（均 ≤ 32 字符） | 核心表 / 字段变更 | 对应模块 |
|---|---|---|
| `v68_ai_gateway_and_profiles` | `ai_gateway_providers` / `model_routes` / `source_rules` / `model_pricing` / `user_profiles` / `keys` / `quota_adjustments` / `usage_records` + 迁入存量模型配置 | 完备内建 LLM 网关 |
| `v69_feishu_im_and_bindings` | 扩展 `users.mobile` & `feishu_integration_configs`；新增 `ai_user_im_bindings` / `im_events` / `feishu_user_tokens` / `notification_deliveries` | 独立飞书 1v1 闭环 |
| `v70_ai_assistant_and_skills` | `ai_agents` / `skills` / `skill_versions` / `conversations` / `messages` / `conversation_digests` / `jobs` / `job_events` / `intents` / `scope_memory` / `platform_settings` | 智能助手、草稿箱、技能编排 |
| `v71_ai_host_and_terminal` | `ai_servers` / `user_host_mappings` / `user_git_credentials` / `terminal_sessions` / `claude_sessions` / `runs` / `run_events` / `approvals` / `queue_items` / `mcp_tokens` / `session_shares` / `session_config_items` / `project_policies` / `feishu_bindings` / `feishu_approval_cards` | Host Agent、Web 终端、Claude 会话台 |
| `v72_ai_batch_and_governance` | `ai_claude_batch_tasks` / `batch_items` / `user_policies` / `approval_records` / `audit_logs` | 批量派发与安全治理 |
| `v73_ai_file_shares` | `ai_file_shares` | 个人文件部门共享与外链分享 |
| `v74_ai_terminal_cli_audits` | `ai_terminal_cli_audits` | Web 终端 CLI 增量对话审计 |
| `v75_ai_server_scope_owner` | `ai_servers` 增 `scope` / `owner_id` / `is_personal_exempt` | 个人专属执行机纳管 |
| `v76_ai_server_shared_users` | `ai_server_shared_users` | 个人服务器授权共享 |
| `v77_ai_surfaces_carrier` | `skills` / `agent_specs` 增 `surfaces`；`claude_sessions` 增 `mcp_carrier_mode` / `custom_instructions` | 三端生效矩阵与 MCP 双载体 |
| `v78_ai_digest_writable_dirs` | `ai_conversation_digests` 增 `upto_message_id` / `compacted_count`；`ai_claude_sessions` 增 `writable_dirs` | 长会话精准摘要与可写目录白名单 |
| `v79_ai_repos_reconcile` | 新增 `ai_code_repos`；`ai_claude_runs` 增 `resolution` / `resolved_at` | 只读代码仓检索与崩溃对账 |

---

## 五、全量演进、代码检视与线上修复记录（无遗漏清单）

| 阶段 / 批次 | 变更与修复详情 |
|---|---|
| **1. 基础平台搭建（P1~P5）** | 完整落地 `ai_platform` 后端模块、独立 Python `host-agent/` 包、独立 `ai-worker` 守护进程、前端 AI 工作台全部视图及 `v68`～`v72` 迁移；同步补齐路由挂载、`generator.py` 适配层修复、跨 Worker Redis 总线（RPC/一次性票据/SSE Stream/配额预检）与 PTY 二进制帧。 |
| **2. 个人生态与治理增强（`v73`～`v77`）** | 落地个人文件共享/外链（`v73`）、Web 终端 CLI 增量审计（`v74`）、个人专属服务器纳管与共享（`v75`/`v76`）、三端生效矩阵与 MCP 双载体/自定义指令（`v77`）；新增宿主机磁盘水位与按用户 CPU/内存资源监控及三粒度安全查杀；Web 终端关闭增加二次确认。 |
| **3. 全平台品牌重构（`NovaDev`）** | 彻底脱离测试平台命名：前后端代码、配置模板（`.env*`）、部署脚本（`scripts/`、`DEPLOY.md`、`DOCKER_DEPLOY.md`、`docker-compose.yml`）、后端启动入口（`app.novadev:app`）全面升级为 **NovaDev**；原「将作监」全面更名为 **Claude 会话台**，彻底清除 `天工台`、`将作监`、`方寸斋` 残余。 |
| **4. 缺陷提单、ADB 技能与草稿箱体验修复** | 修复草稿确认落库 `400/500`（纠正 `DefectHistory` 错误列名、打通 `trigger_test_plan` 真实执行、扩展新建缺陷全量字段与附件、修复 `cancel_intent` 权限守卫）；重写通用 ADB 本机/远程 SSH 一步直传截图提单技能（消除写死 IP 与错误路径查找）；上线 `ClaudeDraftCard.vue` 与富编辑 `DraftItemPanel.vue`（支持按类型表单编辑、附件粘贴上传、批量采纳/跳过）。 |
| **5. AI 中台化与二轮深度检视 14 项修补（`v78`）** | 按两轮源码审计修补全部安全漏洞与架构缺陷：① 白名单校验下沉 Host Agent 本地 `os.path.realpath`（移除 `strict=False` 兼容 Python 3.9+）防御 5 类路径/软链/`..` 逃逸；② `NotebookEdit` 按 `notebook_path` 取路径；③ 升级 `exec.update_policy` 三处变更统一热同步；④ 原地升级 `history_digest.py` + Redis 锁 + 兼容旧摘要记录；⑤ 放开 `scope_type` + 默认 `include_entity=false` + 锚定 `anchored_project_id`；⑥ 全链路统一 `mcp__novadev__*`；⑦ 收编 `batch_service.py` 并修 2 处旧 `DefectHistory` 调用；⑧ `work_log` 保留 `system` 事件与 `parent_tool_use_id` 支持多 Tab 刷新还原；⑨ 宿主 `@draft-executed` 回刷 + `aiUiState` 抽屉防双开；⑩ 独立 Axios `AiPlatformClient` + 严校验 `postMessage` Origin 白名单。 |
| **6. IoC 依赖反转与跨平台 SDK 落地** | 将 `ai_platform/adapters/domains/` 彻底剥离迁至宿主层 `backend/app/domains/ai_adapters/`（前端同步剥离至 `frontend/src/bootstrap/registerNovadevAi.ts`），确保 `ai_platform` 零业务 ORM 耦合；上线 `/embed/ai/:mode` 纯净壳、`POST /embed/token` 与零依赖 `/sdk/novadev-ai-sdk.js`。 |
| **7. Worktree 500 治理与右侧文件树融合升级** | 修复非 Git 目录创建/操作 Worktree 返回裸 500 问题（`_translate_worktree_rpc_error` 统一转译为明确中文引导）；结合 `ai-work` 优点与 NovaDev 优势重写 `HostFileTreePanel.vue`（彩色文件类型徽章、原生右键菜单、`工作目录/个人目录` 切换、4 种路径插入含拖拽直插 Claude 输入框与 Web 终端），并加强系统提示词确保 Claude 精准直读插入的绝对路径。 |
| **8. 第一梯队 + 轻量知识库打包上线（`v79`）** | 一次性交付 **P0-4 只读代码仓 6 工具**（并在后端 Docker 镜像补齐 `git`）、**P2-2 Host Agent `exec.state` + 服务重启 `unknown` 崩溃对账与人工解门禁**、**P1-4 IoC 统一知识库检索**（顺手修复原 `_tool_search_knowledge_rag` 引用不存在 `RequirementDocument.title` 报错的隐藏 Bug，预留未来项目 Wiki 零改动插拔）及 **P1-1 顶部协作者头像栈**。 |

---

## 六、自动化验证基线与后续演进路线

### 6.1 后端自动化测试矩阵（22/22 全部通过）
| 测试套件 | 覆盖重点 |
|---|---|
| `test_ai_platform_step1.py` | AES-256-GCM + AAD 篡改防线、双协议流式互译、熔断器与 Key 池轮询、令牌脱敏 |
| `test_ai_platform_step2.py` | 飞书互动卡片 Schema、东八区逾期/临期语义、飞书 AES-CBC 解密与验签 |
| `test_ai_platform_step3.py` | AI 测试结果复核硬门禁与来源追溯、全部内置 Skill 字节预算（≤200B/≤6KB）与工具白名单 |
| `test_ai_platform_step4_and_5.py` | PTY 二进制帧编解码、系统提示词与路由装配、`fileop_helper` 越界与 `.git` 篡改拦截 |
| `test_ai_platform_middleground.py` | 内置域与别名注册、草稿处理器注册、摘要游标与旧记录兼容、IoC 空注册表与外部 Webhook 域、Worktree 错误转译、`work_log` 子 Agent 还原、白名单 5 类逃逸向量 + `NotebookEdit` + 策略优先级 |
| `test_ai_platform_tier1_bundle.py` | 只读代码仓 6 工具真实 Git 仓库端到端校验 + 软链逃逸拦截、Host Agent `exec.state` 崩溃对账判定、IoC 知识库 4 源与模拟未来项目 `wiki` 插件 Fail-Closed 权限拦截 |

### 6.2 后续演进与暂缓项决策记录
| 类别 | 功能项 | 当前状态与后续策略 |
|---|---|---|
| **即插即用预留** | 项目管理 **Wiki 知识库** 接入 AI 检索 | 已预留 `KnowledgeSourceProvider` 契约，Wiki 建表后注册 1 个 `wiki` provider 即可零改动全平台生效 |
| **即插即用预留** | 需求 / 项目计划 / 场景详情页挂载内嵌 AI | 直接挂入 `<EntityAiPanel>` + 补充对应 `EntityContextProvider`（10 分钟级接入） |
| **按需增量演进** | 知识库大规模向量重排（百篇文档以上） | 复用既有 `/gw/v1/embeddings` 与 `fetch_documents` 接入异步分块向量化 |
| **外部条件待解** | 飞书文档前端 OAuth 授权卡（`FeishuDocAuthCard`） | 后端 `read_feishu_doc` 已就绪，待具备企业级飞书自建应用 OAuth 权限后启用前端授权卡 |
| **评估后暂缓** | 跨会话公共只读 Agent-to-Agent 委托（P1-2） | P0-4 只读代码仓检索已覆盖 90% 跨库查代码诉求，避免高延迟、双倍 Token 与复杂防死锁成本 |
| **评估后暂缓** | 离线多语言 LSP 插件包分发（P2-2 半项） | 运维包维护成本高，当前 Claude `grep` + 单测/类型检查已足够准确，除非进入纯离线超大单仓研发再启用 |
