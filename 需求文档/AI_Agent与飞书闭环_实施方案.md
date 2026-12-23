# AI-TestOps · AI Agent 与飞书闭环开发就绪方案（V3）

> 分支：`20261222-testops-aiagent-tongtao`　状态：**架构审计已完成，具备开发先行条件（待确认启动顺序）**
> 已锁定决策：① 全栈 Python（FastAPI 主后端 + 独立 Python Host Agent，不依赖 `ai-work`）；② 完备内建 LLM 网关（方案 C：支持直连厂商 API 与挂载 `ccr-proxy` 上游）；③ 独立飞书自建应用；④ `ai-testops` 内独立通讯录匹配。

---

## 1. 总体架构与多 Worker 部署拓扑

为解决现有 [docker-compose.yml](file:///Volumes/ugee/Documents/Project/GitProject/AI-testops/ai-testops/docker-compose.yml) 单进程耦合问题（多 uvicorn worker 下飞书 WS 重复建连、Host Agent 内存连接跨 worker 不可达、定时任务重复触发），后端明确拆分为 **API 服务（可多 worker）+ 独立单实例 `ai-worker` + Redis 通信总线**：

```mermaid
flowchart TD
    U["用户（Web 浏览器 / 飞书私聊与群聊）"] --> FE["Vue3 + AntDV 前端"]
    U <-->|飞书 Open API + WS 长连接| FS["独立飞书自建应用机器人"]
    FE -->|REST / SSE / WS| BE["FastAPI backend（多 Worker 水平扩展）"]

    subgraph BE_SVC["backend 容器（无状态 API 与流式接入）"]
      GW["完备内建 LLM 网关 /gw/v1/*"]
      MCP["统一 HTTP MCP /api/v1/mcp"]
      ASST["内置助手引擎"]
      CC_API["将作监 / 终端 / 审批 / Skill / 治理 API"]
      AGENT_HUB["Host Agent WS 接入网关"]
    end

    subgraph WORKER_SVC["ai-worker 容器（单实例常驻守护进程）"]
      FS_WS["飞书 WS 长连接客户端（单实例防重复消费）"]
      BATCH_W["Claude 批量派发 Watcher"]
      SCHED["逾期扫描 / 每日汇总 / 过期清理调度器"]
      AGG["通知降噪聚合器"]
    end

    BE --> BE_SVC
    FS <--> FS_WS
    BE_SVC <-->|Redis Streams + Pub/Sub + 分布式锁| R[("Redis 7")]
    WORKER_SVC <--> R
    BE_SVC --> DB[("PostgreSQL 16 + pgvector")]
    WORKER_SVC --> DB
    GW --> UP["上游模型池（Anthropic / OpenAI / Gemini / DashScope / ccr-proxy）"]
    AGENT_HUB <-->|WS 帧协议 v1| AG["独立 Python Host Agent（执行机 systemd）"]
    AG -->|setuid + cgroup v2| LX["Linux 个人隔离 /archive/home/user + 独立 CLAUDE_CONFIG_DIR"]
    LX -->|POST /api/v1/mcp| MCP
    LX -->|ANTHROPIC_BASE_URL=/gw| GW
```

**跨 Worker 关键约束**：
- **SSE 与对话事件回放**：一轮对话或 Claude Run 的事件同时写入 DB（`ai_job_events` / `ai_claude_run_events`）与 Redis Stream（`stream:run:{id}`），任意 worker 均可承接 `after_seq` 断线续传。
- **Host Agent 路由**：Agent 建连时在 Redis 注册 `agent:owner:{server_id} -> hub_instance_id` 并订阅 `chan:agent:cmd:{server_id}`；业务 worker 发送指令到该频道并等待对应 `req_id` 回执，彻底消除多 worker 路由盲区。
- **飞书 WS 长连接与调度唯一性**：全部运行在独立 `ai-worker` 容器（叠加 Redis 租约锁兜底），避免重启 API 容器中断飞书长连接或出现重复消息。

---

## 2. 完备内建 LLM 网关设计（`ai_gateway`，方案 C 完整版）

> 目标：全平台**唯一 AI 出口**，功能对标并超越 `ccr-proxy`，支持 `claude` CLI 与内置助手零障碍全特性运行，同时支持将公司现有 `ccr-proxy` 配置为一个普通上游 Provider，**无需迁移任何 `ai-work` 代码且可 100% 独立交付**。

### 2.1 协议端点矩阵（无残缺能力）
| 端点 | 协议 | 关键特性要求 |
| :--- | :--- | :--- |
| `POST /gw/v1/messages` | Anthropic Messages | 流式 SSE & 非流式、`tool_use`/`tool_result`、**Extended Thinking**（`thinking`/`signature`/`thinking_delta`）、**Prompt Caching**（`cache_control` 透传 + `cache_creation/read_input_tokens`）、多模态图片（base64/url） |
| `POST /gw/v1/messages/count_tokens` | Anthropic Token 计数 | **Claude Code CLI 强依赖**；优先转发上游 `count_tokens`，不支持的上游自动降级本地 `tiktoken`/估算器返回标准格式 |
| `POST /gw/v1/chat/completions` | OpenAI Chat | 流式 SSE（上游强制补 `stream_options={"include_usage": true}`）、`tools`/`tool_choice`、`response_format`、`reasoning_content`、图片 |
| `POST /gw/v1/embeddings` | OpenAI Embeddings | 供 `pgvector` RAG 检索统一计量与限额 |
| `GET /gw/v1/models` | 模型目录 | 返回当前调用方被授权可见的路由模型别名列表 |

### 2.2 跨协议双向翻译层（国产/开源模型也能驱动 Claude CLI）
- **同协议零损透传**：Anthropic → Anthropic / `ccr-proxy` 直接字节级 SSE 透传并旁路解析 `usage`，延迟最低、100% 保留所有新特性。
- **跨协议完整翻译**：Anthropic `/gw/v1/messages` ↔ OpenAI 兼容上游（DeepSeek / Qwen / 内部 vLLM）及 Gemini：
  - 请求翻译：`system`、`content` blocks（`text`/`image`/`tool_use`/`tool_result`）、`tools`/`tool_choice`、`thinking.budget_tokens` 映射；
  - 流式响应翻译：实时状态机将 OpenAI `delta.content` / `delta.reasoning_content` / `delta.tool_calls` 转为标准 Anthropic `message_start` → `content_block_start` → `content_block_delta`（`text_delta` / `thinking_delta` / `input_json_delta`）→ `content_block_stop` → `message_delta(stop_reason, usage)` → `message_stop`。
- **取消透传与防偷跑**：下游客户端断开或用户点停止时，立即取消上游 `httpx.AsyncClient` 流，并按已收到的分片估算/记录部分消耗。

### 2.3 Provider 池、路由策略与故障熔断
1. **Provider 池（`ai_gateway_providers`）**：
   - 支持类型：`anthropic`、`openai_compat`、`gemini`、`ccr_proxy`；
   - 支持单 Provider 挂载多把上游 Key 轮询、并发上限、自定义请求头、超时配置、主动健康探测；
   - **自动熔断与 Fallback**：遇到 429 / 5xx / 连接超时自动触发滑动窗口熔断（如 60s 内失败 5 次进入半开状态），按路由 Fallback 链无缝切至备用 Provider。
2. **模型路由（`ai_gateway_model_routes`）**：
   - 将逻辑模型名（如 `claude-sonnet-4-5`、`claude-opus`、`testops-fast`、`testops-embed`）按权重/优先级映射到具体 `(provider_id, upstream_model)` 列表；
   - 支持默认兜底路由（当请求未指定模型时生效）。
3. **来源与身份路由规则（`ai_gateway_source_rules`）**：
   - 按 `source`（`claude_web` / `claude_terminal` / `assistant_main` / `assistant_sub` / `batch` / `legacy_generator`）+ 用户/组优先级匹配不同路由（例如：将子 Agent 与批量分类自动路由至低成本高吞吐模型，核心团队走主线路）。

### 2.4 个人多 Key、多桶配额与精确计费
- **凭据体系（双轨）**：
  - **个人长期 Key（`ai_gateway_keys`）**：用户可自助创建/停用/轮换多把 Key（如终端 Key、脚本 Key），格式 `tpgw_<prefix>_<rand>`；明文**仅在创建响应返回一次**，库中只存 `key_prefix` + `SHA-256(raw)`，列表/详情/审计严禁明文；
  - **会话短期 Token**：Web 端 Claude 会话与内部助手调用使用 24h 签名短期 Token（含 `user_id`/`session_id`/`run_id`/`source`），由 Agent 进程注入环境变量，不落磁盘明文。
- **多桶配额（对标 `ccr-proxy`）**：
  - 按模型族分桶（`claude` / `thirdparty` / `embedding`），支持 **日 / 周 / 月** 费用或加权 Token 上限；
  - 语义对齐：`NULL` 表示跟随租户桶默认值，`0` 表示不限制，正数表示个人专属上限；
  - 管理员支持**临时加额**（当天/当周生效）并全量记录 `ai_gateway_quota_adjustments(operator_id, user_id, bucket, delta, reason)`；
  - Redis 原子预检 + 请求结束异步校准落库 `ai_usage_records`；超额返回标准 Anthropic/OpenAI `429` 错误体并附中文可读提示与重置时间。
- **精确计费（`ai_model_pricing`）**：区分普通输入、缓存写入（如 1.25x）、缓存命中读取（如 0.1x）、输出、思考 Token 独立单价，计算真实美元/人民币成本与缓存命中率，驱动「Token 用量」个人页与管理员总览页。

### 2.5 独立 AI 平台模块收口与既有 AI 能力三步迁移（绞杀者模式）
遵循仓库既有领域模块约定（见 [app/modules/__init__.py](file:///Volumes/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/modules/__init__.py)，避免一次性全仓物理重排带来回滚风险），所有新增与迁入的 AI 能力统一收敛在独立领域模块 **`backend/app/modules/ai_platform/`** 内：

- **唯一对外出入口（`facade.py` → `ai_service`）**：全仓所有业务模块（缺陷、测试用例、接口自动测试、自愈、UI 自动化、报告）不再直连 `openai`/`gemini`/`AIModelConfig`，统一调用 `ai_service`（提供 `complete`、`stream`、`embed`、`rag_search`、`run_agent`、`dispatch_claude`、`notify_im` 标准接口）。
- **业务防腐层（`adapters/`）**：AI 核心引擎（网关、助手、将作监、Skill、Host Agent、飞书框架）保持**业务无关**；所有对 `Defect`/`TestPlan`/`ApiAsset` 等 TestOps 表的读写与责任人解析统一收口到 `ai_platform/adapters/`，彻底防止双向耦合。将来若需拆分为独立微服务，只需将 `facade.py` 内部实现切换为远程 HTTP 客户端，全仓调用方代码零改动。
- **既有 18 个 AI 调用点的三步无痛迁移**：
  1. **Step 1（底层透明收口，旧代码零改动）**：`v68` 自动把存量 `ai_model_configs` 导入 `ai_gateway_providers` + `ai_gateway_model_routes`；将 [generator.py](file:///Volumes/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/services/ai/generator.py) 中的 `OpenAILLM`/`GeminiLLM`/`CcrProxyLLM`/`get_llm_service()` 改为薄适配层，内部委托给 `ai_platform.facade.ai_service`（自动带上 `user_id` 与 `source=legacy_*`）。18 个旧调用点立即全部走统一网关计费、熔断与审计；
  2. **Step 2（通用能力逐步迁入）**：将 `services/ai/` 中的 `ingestion.py`（文档向量化）、`retriever.py`（RAG 检索）、`report_generator.py`、`task_manager.py` 迁入 `ai_platform/capabilities/`，原路径留 re-export 兼容壳；各业务 API 按模块分批改调 `ai_service`；
  3. **Step 3（清理退场）**：全量回归通过后移除旧 `services/ai/` 兼容壳，原 `/settings/ai-models` 升级为「LLM 网关管理」（保留旧路由重定向）。

---

## 3. 安全与密钥管理底座

针对现有代码中密钥明文存库的隐患，开发前首要建立 `backend/app/core/crypto.py`：
- **算法**：`AES-256-GCM` + 随机 12-byte Nonce + **AAD（关联数据，格式 `tenant_id|table|record_id|field`，防密文跨记录移植）**，输出版本化前缀 `enc:v1:<base64>`；
- **主密钥**：环境变量 `AI_MASTER_ENCRYPTION_KEY`（32 字节 Base64，支持密钥版本轮换 `AI_MASTER_ENCRYPTION_KEYS`）；启动期未配置时仅允许只读健康检查，所有涉及凭据写入的接口拒绝执行（Fail-Closed）；
- **强制加密字段清单**：`ai_gateway_providers.api_key_enc`、`feishu_integration_configs.app_secret_enc` / `encrypt_key_enc`、`ai_feishu_user_tokens.access_token_enc` / `refresh_token_enc`、`ai_user_git_credentials.secret_enc`、`ai_servers.agent_token_hash`（单向哈希）。
- **日志脱敏**：全局日志 Filter 与审计写入前自动擦除 `tpgw_`、`sk-`、`clm_`、`wtx_`、`Bearer ` 等凭据片段。

---

## 4. 账号隔离与独立 Python Host Agent 工程规范

### 4.1 个人账号与双层目录隔离
- 管理员调用 `POST /api/v1/ai/admin/users/{id}/provision`：调度执行机 Host Agent 创建 Linux 账号并初始化目录（初始密码仅响应回显一次，绝不落盘、不写日志）：
  ```text
  /archive/home/<linux_user>/                      # 0700，个人主目录
  ├── .claude/                                     # 个人基线配置与个人 skills/agents/commands
  │   └── settings.json                            # 平台下发，固定 ANTHROPIC_BASE_URL 指向网关
  ├── workspace/                                   # 默认工作目录（代码仓库/测试脚本/报告）
  └── .testops/attachments/<session_id>/           # 会话上传附件落盘

  /var/lib/testops-agent-claude/<user>/<config_session_id>/  # 0700，每会话独立 CLAUDE_CONFIG_DIR
  ├── settings.json                                # 0600，会话级 enabledPlugins
  ├── .claude.json                                 # 0600，最小 onboarding，隔绝全局 MCP
  ├── CLAUDE.md / hooks/ / .credentials.json -> 软链回个人基线
  ├── skills/ agents/ commands/                    # 逐条软链选中的个人或团队条目
  ├── plugins/                                     # 子目录共享软链，顶层 .json 按会话独立复制
  └── projects/                                    # 独立 transcript 目录（首次 resume 自动迁移，上限 512MB）
  ```

### 4.2 独立 Python Host Agent（`host-agent/`）工程设计
`host-agent/` 作为独立 Python 包部署在每台执行服务器上（以 `systemd` 托管、`root` 启动以便按需降权，独立 `uv` venv，零依赖 `ai-work`）：

1. **WebSocket 协议规范（Protocol v1，协议与语言完全解耦）**：
   - 接入地址：`WSS <master>/api/v1/agent/connect`，鉴权头 `Authorization: Bearer <server_agent_token>` + `X-Server-ID`；
   - 指数退避自动重连（1s → 30s），15s 心跳 + 45s 读超时检测；
   - 统一 JSON 控制帧 + 二进制数据帧（PTY 流零 Base64 膨胀）：

| 帧类别 | 消息类型 | 核心语义 |
| :--- | :--- | :--- |
| 生命周期 | `hello` / `capabilities` / `heartbeat` | 上报 OS、Python/Git/tmux/Claude CLI 版本、能力令牌、CPU/内存/活跃会话与后台任务表 |
| 账号开通 | `user.create` / `user.verify` | 创建 Linux 用户、设 `0700` 目录、写入基线 `.claude/settings.json` |
| 终端 PTY | `pty.open` / `pty.data` / `pty.resize` / `pty.close` | 以目标用户 `setuid` 启动 `tmux new-session -A -s <tab>`，异步 `loop.add_reader` 转发二进制字节流 |
| Claude 执行 | `exec.open` / `exec.input` / `exec.approve` / `exec.interrupt` / `exec.stop_task` / `exec.close` | 维护常驻 `claude -p --input-format stream-json --output-format stream-json --resume <id>` 进程与并发闸门（每用户 20 / 全机可配） |
| 事件回传 | `exec.event` / `exec.journal_replay` | 回传带递增 `seq` 的解析事件，支持 Master 重连后按 `after_seq` 补发 |
| 文件与 Git | `fs.realpath` / `fs.list` / `fs.read` / `fs.write` / `fs.upload` / `worktree.add\|status\|merge\|remove` | **强制经 `setuid` 子进程 `fileop_helper` 执行**，防 root 进程遭软链提权 |
| 配置隔离 | `config.catalog` / `config.sync` / `config.cleanup` | 扫描用户/团队技能目录、装配 `CLAUDE_CONFIG_DIR` 与 `--plugin-dir`、清理过期会话目录 |

2. **Linux 进程安全与防失控机制**：
   - **安全降权**：使用 Python 3.10+ 原生 `asyncio.create_subprocess_exec(..., user=uid, group=gid, extra_groups=gids, start_new_session=True)`（绝不使用非线程安全的 `preexec_fn`）；停止/超时时执行 `os.killpg(pgid, SIGTERM)` → 5s 兜底 `SIGKILL` 清空全部子孙进程；
   - **资源隔离（cgroup v2）**：通过 `systemd-run --scope --uid=<uid> --gid=<gid> -p MemoryMax=4G -p CPUQuota=200% -p TasksMax=256` 约束失控脚本（个人专属服务器可豁免）；
   - **防断网丢任务（本地 Run Journal）**：每轮 run 事件同步追加落盘 `/var/lib/testops-agent/journals/<run_id>.jsonl`。Master 重启或网络闪断时，执行机上 `claude` 进程保持运行，重连后自动重放未确认 `seq` 并同步挂起的审批状态。

3. **执行机前置环境基线**：
   - Linux（Ubuntu 22.04+ / Debian 12+ / CentOS Stream 9，开启 cgroup v2）；
   - Python 3.10+、`tmux >= 3.2`、`git >= 2.38`（支持 `git merge-tree --write-tree` 无污染冲突预检）、Node.js 20+、`@anthropic-ai/claude-code`（提供一键环境检测与安装脚本 `host-agent/scripts/install_host_agent.sh`）。

---

## 5. 将作监（Claude Code）全能会话引擎与系统数据优先读取

### 5.1 个人任务、代码与工作目录
- **终端即开对话 & Web 接管**：个人终端已预置 `ANTHROPIC_BASE_URL`、个人网关 Key 和个人终端 MCP Token（`wtx_`），输入 `claude` 即可开新对话并直接读取平台数据；终端会话支持同步/接管到 Web 端继续。
- **工作目录安全边界**：`ResolveWorkDir` 强校验绝对路径与无 `..`，经 `fs.realpath` 确认位于用户 `home` 内；支持建会话时传 `repo_url` 并经鉴权 WS 透传个人 Git PAT/SSH 克隆；文件面板禁止篡改 `.git`。

### 5.2 优先权限读取系统全部数据（统一 HTTP MCP + 双载体热切换）
- **统一端点 `POST /api/v1/mcp`**：JSON-RPC 2.0 over HTTP（server 名 `testops`，工具名 `mcp__testops__<tool>`），与内置助手共享同一套 `ToolRegistry`、结果字节预算、速率限制与权限校验。
- **双载体模式与热切换**：管理端可全局切换 `main`（主会话直连 `--mcp-config`）与 `agent`（主会话经 `--agents` 挂载内联子 Agent `ai-testops`，仅持平台 MCP + Skill、无文件/Bash 权限，隔离上下文膨胀），低版本 CLI 自动回落 `main`。
- **强路由优先级指引（`--append-system-prompt`）**：
  1. 平台业务数据（项目、需求、用例、套件、接口资产/同步、场景、计划、执行/自愈、缺陷、定时任务、日报）→ **优先调用 `mcp__testops__*`（或委派 `ai-testops` 子 Agent）**；
  2. 代码/脚本/本地目录 → CLI 内置 `Read/Glob/Grep/Bash`；项目名有歧义先查 `list_my_projects`；
  3. 飞书文档链接（`/docx|/wiki|/sheets|/base`）→ 强制走个人 OAuth `read_feishu_doc`，禁止 `WebFetch/curl`；
  4. 测试执行任务 → 前置只读预检（计划状态、环境、数据/设备、上传通道），缺项一次性告知。
- **实时权限继承 & AI 复核闸门**：
  - Web 会话自动签发 24h `clm_` 令牌，终端支持 90 天 `wtx_` 令牌；每次 `tools/call` 实时查 DB 重建 `User` + RBAC + 空间（`baseline/dev/test`）+ 项目成员权限；
  - AI 写入测试结果/缺陷分析固定打标 `source=ai, review_status=pending, ai_session_id, ai_run_id, model`，服务端硬拒绝 AI 调用复核通过接口；
  - 托管 MCP Allowlist（Fail-Closed）：仅宿主机 `/etc/claude-code/managed-settings.json` 明确配置白名单时才放开外部 MCP，否则强制 `--strict-mcp-config`。

### 5.3 会话管理进阶机制
- **配置隔离与稳定目录 Key**：`config_session_id` 与 `/clear` 后的 `current_cli_session_id` 解耦，防空闲回收丢上下文；首次 resume 自动迁移 transcript（上限 512MB）；项目 `.claude/{skills,agents,commands}` 剥离 `allowed-tools` 安全转挂为 `project:` 插件，显式剥离并提示未加载的项目 `hooks`/`permissions`/`.mcp.json`。
- **个人会话分享（`view` / `operate`）**：仅 owner 可分享给同事或用户组；Linux 执行身份始终锁定 owner；普通工具审批限 owner，`operate` 可提交消息与作答 `AskUserQuestion`；撤销立即取消排队并 ≤30s 断流。
- **Worktree 隔离分支子会话**：`<repo>/.worktrees/<父短id>-<slug>` + 分支 `session/<父短id>/<slug>`，写入 `.git/info/exclude` 保持主工作区干净（单父会话最多 4 个）；事务复制父配置/策略/技能并支持父模板 `child_default_config` 继承；合并前 `git merge-tree` 无污染预检。
- **Subagent 树形展示与进程级后台任务控制**：转发档位 `off|lifecycle|text|full`（默认 `text`），吸顶主/子 Agent Tab + 超长提问折叠；跨 run 进程级 `backgroundTasks` 横幅支持单任务 `stop_task` 与全局 60s 硬截止 + journal 用量回填。

---

## 6. 四源 Skill 管理、任务直派批量执行、内置助手与终端

### 6.1 四源 Skill 获取与渐进式披露
- **SSOT + 在线覆盖回滚**：出厂内置 10 个核心技能（`api-auto-test-diagnose`、`defect-triage-write`、`testing-first-round`、`testing-regression-round`、`testing-compat-matrix`、`defect-to-regression-case`、`test-evidence-upload`、`daily-test-report`、`feishu-doc-reader`、`scope-memory`），数据库 `ai_skills` + `ai_skill_versions` 维护在线编辑、体积（≤6KB）与工具白名单校验、一键回滚。
- **内置助手侧**：System Prompt 仅挂 L1 索引（≤2KB）保持 Prompt Cache 稳定 + `triggers` 自动预加载 + `load_skill` 按需展开（tool_result 返回不改 system prompt）。
- **Claude Code 侧（四源并存）**：① 平台技能（`--plugin-dir` 挂载 `testops:` 并追加 `mcp__testops__*` 映射）② 个人技能（`~/.claude`）③ 团队仓库技能（`/opt/claude-code-config`）④ 项目技能（`<workdir>/.claude` 安全转挂）。配置/正文变化时下一轮自动 `--resume` 重建生效。

### 6.2 任务直派 Claude 自动执行
- **覆盖实体**：`Defect`、`TestExecution` 失败、`TestPlan`、`ExecutionSuite`。
- **单任务一键直派**：弹窗树形选空闲会话或**直接新建 Worktree 子会话** → 固定模板渲染缺陷复现步骤/失败请求快照/自愈日志 → Fail-Soft 联动（同步责任人、`new/open → processing` 自动流转、回写追溯评论）。
- **批量派发 + `ai-worker` 后台 Watcher**：支持 **`merged`（默认，合并 1 次 Run 统一处理）** 与 `per_item`（逐项串行）；Watcher 3s 扫描 + 即时唤醒，**必须确认进程级 `backgroundTasks` 清空才判成功**，终态自动回写结果评论（幂等 `commented=True`）并飞书私聊通知创建人；支持单独重试失败项。
- **AI 工具化派发草稿闸门**：`list_claude_sessions`（`allow`）+ `dispatch_work_items_to_claude`（`ask`），AI 调用只生成草稿，人工确认后以确认人身份重新验权交由 Watcher 执行。

### 6.3 内置快速对话助手与 Web 终端
- **内置助手**：[MainLayout.vue](file:///Volumes/ugee/Documents/Project/GitProject/AI-testops/ai-testops/frontend/src/layouts/MainLayout.vue) 顶栏搜索框 + 上下文感知悬浮 `AiChatPanel` + `/ai/assistant` 全屏工作台；支持 `personal` / `project` 会话域与 `scope=person` 按人跨项目视角；进程内 SQLAlchemy async 聚合直查（防 N+1）+ Job 级工具缓存 + `pgvector` 混合检索 + 超 40 条自动摘要压缩（`ai_conversation_digests`）与项目记忆（`ai_scope_memory`）。
- **Web 终端**：`POST /api/v1/terminal/tickets` 签发 30s 一次性票据建 WS → `xterm.js` 多服务器多 Tab + `tmux` 断线保活 + 单人上限/空闲回收/管理员审计强断。

---

## 7. 独立飞书自建应用集成（定向私聊 + 双向会话 + 交互审批）

### 7.1 改造策略（复用旧表、彻底替换群广播）
- **扩展复用现有空表 [feishu_integration_configs](file:///Volumes/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/models/api_test_integration_config.py#L143-L155)**：补齐 `enabled`、`bot_name`、`encrypt_key_enc`、`verification_token_enc`、`ws_enabled`、`daily_digest_time`、`due_reminder_enabled`、`frontend_url` 字段（`app_secret` 改加密存储），不重复建第二套配置表；原有 `notification_channels` 群 Webhook 仅保留给团队大群公共广播。
- **独立用户匹配（不耦合 `ai-work`）**：
  - `users` 表补充可选 `mobile` 字段，编辑页允许维护真实企业邮箱/手机号（避免 `@webtmux.shadow` 阻断匹配）；
  - 新增 `ai_user_im_bindings(tenant_id, user_id, channel='feishu', open_id, union_id, external_user_id, display_name, bind_method)`，由管理员在后台执行「按邮箱/手机自动匹配」或手工绑定（`auto` 永不覆盖 `manual`）。
- **单实例 WS 长连接**：`lark-oapi` WS Client 运行在 `ai-worker`，内网部署无需公网回调域名；所有入站事件按 `event_id` 唯一索引写 `ai_im_events` 幂等去重。

### 7.2 1v1 责任人私聊卡片（仅本人可见）
- **统一责任人解析 `RecipientResolver`**：
  - `Defect` → `assignees`（空回落 `developers`/`testers`）；
  - `TestExecution` / `SelfHealingAttempt` → `trigger_by`（映射 `User.username`）→ `scheduled_task.created_by_id` → `plan.owner_id`/`created_by_id` → `scenario.owner_id` → `project.test_leads`/`owner_id`；
  - `ExecutionSuite` → `responsible_person_id` → `owner_id`。
- **通知流水线**：`RecipientResolver` → 过滤本人操作 + 两级偏好（租户默认/个人覆写）→ 降噪聚合器（高频状态变更合并摘要）→ 写站内通知 → 调 `im/v1/messages?receive_id_type=open_id` 1v1 私聊推送：
  1. **缺陷/任务指派交互卡**：带「开始处理」「转交」「派发给 Claude」按钮，点击验权后原地 `im.v1.message.patch`；
  2. **临近到期 & 逾期提醒卡**：15 分钟扫描到期前 24h 及已逾期（东八区次日 00:00 起算逾期），事件去重，仅私聊责任人；
  3. **每日个人任务状态汇总卡**：每日固定时间按人汇总未完成数、逾期清单、3 日内到期清单（无待办不打扰），取代原全租户群拼包；
  4. **自愈补丁验证审批卡**：[self_healing.py](file:///Volumes/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/services/executor/self_healing.py) 验证通过时私聊推送 Diff 摘要，一键「采纳并重跑 / 拒绝」。

### 7.3 AI 会话双向同步与飞书内审批
- **入站路由优先级**：① 已绑项目助手的群 `@机器人` → ② `/cc`、`@cc` 或已绑 Claude 私聊/话题 → ③ `/ai`、`@ai` 或私聊直接对话 → ④ `/task` / `/bug` 快捷建单。
- **流式结果卡**：入队发蓝卡 → 2s 节流 Patch（Card Schema 2.0 Markdown，过滤子 Agent 噪音）→ 投递优先级「话题绑定 → 群绑定 → 未绑定自动回落 owner 1v1 私聊」；群绑定非 owner 发言强制 `manual`。
- **聚合交互审批卡**：每轮 1 张聚合卡贴在结果卡下方，200ms 去抖合并并行工具审批（最多 3 条待审 + 3 条已决），支持「允许一次 / 本会话允许（仅只读类）/ 拒绝」以及 `AskUserQuestion` 卡片作答，回调同步更新 Web 与 Agent。
- **个人飞书文档 OAuth**：`/api/v1/feishu/docs/authorize/*`，密文落 `ai_feishu_user_tokens`，刷新超时保留授权不踢出。
- **渠道泛化**：抽象 `ImChannelAdapter`，一期落飞书，后续可平滑挂接钉钉单聊与工作日志同步。

---

## 8. 个人权限隔离与三层审批控制

- **生效优先级**：**系统硬禁止 > 管理员个人策略 > 项目策略 > 个人偏好**。
- **RBAC 新增权限码**：`ai.chat`、`ai.claude`、`ai.terminal`、`ai.batch`、`ai.skill.manage`、`ai.gateway.view`、`ai.gateway.manage`、`ai.admin`。
- **个人策略 `ai_user_policies`**：`permission_mode_max`、`allowed_server_ids`、三态工具策略（`builtin` / `bash` 前缀 / `platform` MCP 的 `allow/ask/deny`）、数据域（严格继承项目/空间成员权）。
- **三类审批闭环（Web 审批中心 + 飞书私聊双端同步，全量写 `ai_audit_logs`）**：
  1. **Claude 工具审批**：Owner 审工具，`operate` 分享者可答 `AskUserQuestion`；
  2. **AI 写意图草稿确认**：发起人核对 Diff 后确认建缺陷/改状态/派发 Claude；
  3. **高危与质量复核审批**：自愈补丁合并、AI 测试结果人工复核、高危批量操作、超额预算申请，流转责任人/负责人审批，超时自动拒绝。

---

## 9. 核心数据模型（多租户规范）与 Alembic 分段迁移链

> 所有新增表统一继承 [BaseModel](file:///Volumes/ugee/Documents/Project/GitProject/AI-testops/ai-testops/backend/app/models/base.py#L109-L120)（UUID 主键 + `tenant_id` 多租户隔离 + `created_at`/`updated_at`），业务唯一索引一律带 `tenant_id`。

### 9.1 分段 Alembic 迁移链（紧接 `v67`，每段可独立 `upgrade`/`downgrade`）
| 迁移版本 | 包含表与核心字段/约束 |
| :--- | :--- |
| **`v68_ai_gateway_and_profiles`** | `ai_gateway_providers`（`tenant_id, name, provider_type, base_url, api_key_enc, weight, status, circuit_state, extra_config`）<br>`ai_gateway_model_routes`（`tenant_id, alias, targets_json, fallback_chain_json, is_default`；唯一 `(tenant_id, alias)`）<br>`ai_gateway_source_rules`（`tenant_id, priority, source_match, user_or_group_id, route_alias`）<br>`ai_model_pricing`（`tenant_id, model_pattern, bucket, input_price, cache_write_price, cache_read_price, output_price`）<br>`ai_user_profiles`（`tenant_id, user_id UK, enabled, default_model, permission_mode_max, quota_overrides_json`）<br>`ai_gateway_keys`（`tenant_id, user_id, name, key_prefix, key_hash UK, scopes_json, is_active, expires_at, last_used_at`）<br>`ai_gateway_quota_adjustments`、`ai_usage_records`（索引 `(tenant_id, user_id, created_at)`、`(tenant_id, source, created_at)`）<br>+ 自动迁移存量 `ai_model_configs` 至 `ai_gateway_providers` |
| **`v69_feishu_im_and_bindings`** | 扩展 `users`（增 `mobile`）；扩展 `feishu_integration_configs`（增 `enabled, bot_name, encrypt_key_enc, verification_token_enc, ws_enabled, daily_digest_time, due_reminder_enabled, frontend_url`）<br>`ai_user_im_bindings`（`tenant_id, user_id, channel, open_id, union_id, external_user_id, display_name, bind_method`；唯一 `(tenant_id, channel, user_id)` & `(tenant_id, channel, open_id)`）<br>`ai_im_events`（`tenant_id, channel, event_id UK, event_type, open_id, handled, result`）<br>`ai_feishu_user_tokens`（`tenant_id, user_id UK, access_token_enc, refresh_token_enc, expires_at, scopes`）<br>`ai_notification_deliveries`（幂等去重：`due_notified` / `daily_digest` / 降噪聚合窗口） |
| **`v70_ai_assistant_and_skills`** | `ai_agents`（`tenant_id, code, layer, route_alias, system_prompt, tools_json, delegate_roles_json, skills_json, max_tool_calls, timeout_s, thinking_budget, enabled`）<br>`ai_skills` + `ai_skill_versions`（`tenant_id, code, scope, claude_enabled, priority, triggers_json, gated_tools_json, body_md, active_version`）<br>`ai_conversations`（`tenant_id, scope_type, scope_id, owner_id, title, entry`）<br>`ai_messages`、`ai_conversation_digests`、`ai_jobs`、`ai_job_events`（唯一 `(job_id, seq)`）<br>`ai_intents`（状态 `pending|confirmed|executed|cancelled|failed`）、`ai_scope_memory`、`ai_platform_settings` |
| **`v71_ai_host_terminal_claude`** | `ai_servers`（`tenant_id, name, host, status, agent_token_hash, capabilities_json, max_sessions_per_user, is_personal_exempt, last_heartbeat_at`）<br>`ai_user_hosts`（`tenant_id, user_id, server_id, linux_username, home_dir`；唯一 `(server_id, linux_username)`）<br>`ai_user_git_credentials`（加密 PAT/SSH）、`ai_terminal_sessions`<br>`ai_claude_sessions`（`tenant_id, owner_id, server_id, linux_user, work_dir, config_session_id, current_cli_session_id, parent_session_id, worktree_branch, worktree_status, permission_mode, tool_master_allow, model, status, config_hash, child_default_config_json`）<br>`ai_claude_runs`、`ai_claude_run_events`、`ai_claude_approvals`、`ai_claude_queue`、`ai_claude_mcp_tokens`、`ai_claude_session_shares`、`ai_claude_session_config_items`、`ai_claude_project_policies`、`ai_claude_feishu_bindings`、`ai_claude_feishu_approval_cards` |
| **`v72_ai_batch_and_governance`** | `ai_claude_batch_tasks`（`strategy=merged|per_item`, `status=queued|running|succeeded|partial|failed`）<br>`ai_claude_batch_items`（`entity_type=defect|execution|plan|suite, entity_id, run_id, status, attempts, commented`）<br>`ai_user_policies`、`ai_approvals`、`ai_audit_logs` |

### 9.2 后端与前端模块目录（单一独立模块 `ai_platform`）
```text
backend/app/
├── core/crypto.py                 # AES-256-GCM + AAD 统一密钥加密与脱敏
├── worker_main.py                 # 独立 ai-worker 入口（飞书 WS / Batch Watcher / 定时提醒）
└── modules/
    ├── ui_automation/             # 既有独立领域模块（只通过 facade 调用 AI）
    └── ai_platform/               # 统一独立 AI 平台模块（唯一 AI 能力出入口）
        ├── facade.py              # 唯一对外 Python SDK（complete / stream / embed / rag / agent / claude / notify）
        ├── router.py              # 模块统一路由汇聚（在 app/api/router.py 仅挂载 1 行）
        ├── models/                # 模块全部 ORM 模型（在 app/models/__init__.py 统一导出）
        ├── gateway/               # 完备统一 LLM 网关（/gw/v1/*：双协议、翻译、路由、熔断、多桶配额、计费）
        ├── capabilities/          # 迁入的通用 AI 能力（RAG ingestion/retriever、结构化用例生成、报告摘要）
        ├── mcp/                   # 统一 HTTP MCP (/api/v1/mcp) + ToolRegistry + 复核闸门
        ├── assistant/             # 内置助手引擎（多轮循环、摘要、SSE 续传）
        ├── claude/                # 将作监（会话、配置隔离、分享、Worktree、审批、批量 Watcher）
        ├── host/                  # Host Agent WS Hub（Redis Streams 跨 worker 中转）
        ├── terminal/              # 终端一次性票据 + WS 双向透传
        ├── skills/                # Agent / Skill / Prompt 配置中心与 10 个内置技能
        ├── im/                    # 独立飞书自建应用 Open API + WS 长连接 + 双向卡片（预留钉钉）
        ├── governance/            # 个人档案、策略、三层审批流、配额与审计
        └── adapters/              # 防腐层（ACL）：集中封装对 TestOps 业务表的查询/受控写入与 RecipientResolver
host-agent/                        # 独立 Python 执行机代理（systemd + setuid fileop_helper + Journal）
frontend/src/views/ai/             # Assistant / Claude / Terminal / Files / Batch / Approvals / Usage
frontend/src/views/settings/       # Gateway / Agents / Skills / Policies / Servers / AiUsers / FeishuBot
```

---

## 10. 开发前置检查清单（Go / No-Go Gate）与分期验收门禁

### 10.1 开工前必须就绪的 4 项环境前置条件
| # | 前置项 | 就绪标准 | 对应阶段 |
| :---: | :--- | :--- | :---: |
| 1 | **加密主密钥** | 在 `backend/.env` 配置 32-byte `AI_MASTER_ENCRYPTION_KEY` 并做好备份 | P1 开工前 |
| 2 | **至少 1 个可用上游模型 Key** | Anthropic / OpenAI / DashScope / 公司 `ccr-proxy` 任一可用 Key，用于联调网关 | P1 开工前 |
| 3 | **独立飞书自建应用凭证** | 在飞书开放平台为 `ai-testops` 创建独立自建应用，开启机器人能力与事件订阅（**长连接模式**），开通权限：`im:message`、`im:message:send_as_bot`、`im:message:update`、`im:resource`、`contact:user.id:readonly`（文档读取另配用户 OAuth 权限） | 飞书模块开工前 |
| 4 | **Linux 执行测试机** | 准备 1 台 Linux 测试机（含 `root`/sudo 权限、`python3.10+`、`tmux`、`git >= 2.38`、`node 20+`、`@anthropic-ai/claude-code`、`systemd`）用于开发验证 `host-agent` | Host Agent 开工前 |

### 10.2 分期交付与硬性验收门禁（每期独立可上线）
| 阶段 | 核心交付 | 硬性自动化与端到端验收门禁（Definition of Done） | 预估 |
| :--- | :--- | :--- | :---: |
| **P1 完备 LLM 网关 + 加密底座** | `crypto.py`、`v68`、`ai_gateway` 全套（双协议 + `count_tokens` + 跨协议翻译 + 多 Provider 熔断 + 路由/来源规则 + 多桶配额/临时加额 + 精确计费）+ 现有业务收口 + 网关管理与个人用量页 | ① **真实 `claude` CLI 指向 `/gw`** 跑通流式对话、工具调用、Thinking、Prompt Caching 与 `count_tokens`；② 模拟上游 500 自动切 Fallback；③ 配额超限准确 429 拦截；④ 数据库检查无任何明文 Key；⑤ 原有用例生成/自愈回归通过 | 2.5 周 |
| **P2 独立飞书 1v1 私聊与审批** | `ai-worker` 容器、`v69`、复用 `feishu_integration_configs`、独立通讯录匹配、`RecipientResolver`、降噪聚合、4 类个人私聊卡（指派/逾期/日报/自愈审批） | ① 缺陷指派/自愈验证通过后**仅责任人 1v1 私聊收到卡片**，其他成员不可见；② 飞书卡片内点击“开始处理/采纳自愈补丁”经 WS 回调校验权限并原地 Patch 刷新；③ 重复事件幂等不重发；④ 多 worker 下长连接仅单实例存活 | 1.5 周 |
| **P3 内置快速对话 + 统一 MCP 工具层** | `v70`、`ToolRegistry` + `POST /api/v1/mcp`、聚合直查工具、`pgvector` 检索、内置助手多轮/摘要/SSE 续传/悬浮面板、写意图确认卡、Skill 中心 + 飞书 `/ai` 对话 | ① 悬浮面板与飞书 `/ai` 3~8 秒内准确返回项目执行汇总、失败根因与日报；② 刷新页面按 `after_seq` 无缝续传；③ 写操作必弹确认卡且拒绝越权项目访问；④ `POST /api/v1/mcp` 通过 JSON-RPC 2.0 集成测试与 AI 自审 403 拦截测试 | 2 周 |
| **P4 独立 Python Host Agent + 个人终端** | `host-agent/`（WS 协议 + `setuid` `fileop_helper` + cgroup v2 + Run Journal + `systemd` 脚本）、`v71` 基础、一键创建 Linux 用户与目录、Web 多 Tab 终端、个人文件管理、`wtx_` 终端 MCP Token | ① 管理员一键开通新用户自动建 `/archive/home/<user>`（0700）；② 终端内输入 `claude` 直接对话、自动走 `/gw` 按个人计费并能调用 `mcp__testops__*` 查自己权限内数据；③ 安全红线测试：软链逃逸/跨目录读他人文件全部拒绝；④ 重启 `backend` 后执行机任务不中断且重连补发事件 | 2.5 周 |
| **P5 将作监完整版 + 任务直派批量执行 + 全链路治理** | `v71` 全量 + `v72`、Claude Web 会话、配置隔离（`CLAUDE_CONFIG_DIR` + 稳定 Key）、双载体模式热切换、四源 Skill 勾选、分享/Worktree/Subagent/后台任务单停、飞书 `/cc` 双向同步与 200ms 聚合审批卡、缺陷/执行单派与 `merged` 批量 Watcher、飞书文档个人 OAuth、个人策略与审计中心 | ① Web 与飞书双向同步同一会话，飞书内点击完成工具审批与 `AskUserQuestion`；② 缺陷/失败执行一键直派或批量派发，后台子 Agent 全收敛后自动回写评论并私聊通知；③ 个人策略上限、三层审批与完整审计闭环验收通过 | 3 周 |

---

## 11. 附录：当前代码对齐核查基线（2026-12-22 审计记录）

### 11.1 分期完成度概览
- **P1（完备 LLM 网关 + 加密底座）**：后端 90% 已实现（`crypto.py`、`v68`、`/gw` 双协议互译、熔断、多桶配额、分项计费）；前端页面 0%。
- **P2（独立飞书 1v1 私聊与审批）**：后端 90% 已实现（`ai-worker` 容器拆分、Redis 租约锁、`v69`、`RecipientResolver`、4 类私聊卡与原地 Patch）；缺降噪聚合窗口与前端配置页。
- **P3（内置快速对话 + 统一 MCP）**：后端 88% 已实现（`v70`、6 个分层 Agent、10 个内置 Skill 渐进披露、14KB 预算、写意图确认卡、`POST /api/v1/mcp`、AI 自审 403 硬拦截）；前端悬浮面板/工作台 0%。
- **P4（Host Agent + 个人终端）**：Master 后端 45%（`v71` 前 4 张表、`host/`、`terminal/`）；独立 `host-agent/` 包 0%；前端 0%。
- **P5（将作监完整版 + 批量派发 + 治理）**：0%~5%（仅预留钩子，`v71` 后 10 张 `ai_claude_*` 表、`v72`、`claude/`、`governance/` 待建）。

### 11.2 待修复偏差与缺口清单
1. **路由漏挂载**：`backend/app/modules/ai_platform/router.py` 需补挂载 `host.api.router` 与 `terminal.api.router`。
2. **旧业务适配层 Bug**：`backend/app/services/ai/generator.py` 中 `GatewayFacadeLLM.generate` 误传 `LLMResponse` 不存在的 `raw_response` 参数；流式方法名 `generate_stream` 需改为基类 `stream_generate`；剩余直接实例化旧 LLM 的调用点需全量收口并透传 `user_id`。
3. **跨 Worker Redis 通信总线补齐**：`host/hub.py` 跨 Worker RPC、`terminal/api.py` 30s 一次性票据（`_ONE_TIME_TICKETS`）、`assistant/engine.py` 事件流广播与取消控制、`quota.py` 配额原子预检需从单进程内存态切换为 Redis 实现。
4. **混合检索与流式优化**：`testops_tools.py` 的 `search_knowledge_rag` 需接通 `RAGRetriever`（`pgvector` `document_chunks`）；`assistant/engine.py` 最终回复需改为真实流式输出。
5. **PTY 二进制帧与路径对齐**：按 §4.2 对齐 Host Agent WS 接入路径及 PTY 二进制数据帧（消除 Base64 膨胀），并完成独立 `host-agent/` 工程与 P5、前端页面交付。
