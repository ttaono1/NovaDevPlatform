# AI-TestOps 后端开发 Walkthrough

## 完成内容

### 1. Bug 修复

**`alembic/env.py`** — 修复属性名错误：`settings.database_url` → `settings.database_url_sync`

Alembic 需要同步数据库驱动（`postgresql://`），而非异步驱动（`postgresql+asyncpg://`）。

render_diffs(file:///media/tong/WinD/testproject/AI-TestOps/backend/alembic/env.py)

---

### 2. 新增 API 路由（12 个文件）

#### P0 - 核心 CRUD （已有 Model/Schema，缺 API 路由）

| 文件 | 路由前缀 | 功能 |
|------|----------|------|
| [test_cases.py](file:///media/tong/WinD/testproject/AI-TestOps/backend/app/api/v1/test_cases.py) | `/test-cases` | CRUD + 批量删除/更新状态 + 版本历史 |
| [test_suites.py](file:///media/tong/WinD/testproject/AI-TestOps/backend/app/api/v1/test_suites.py) | `/test-suites` | CRUD + 项目过滤 |
| [test_scenarios.py](file:///media/tong/WinD/testproject/AI-TestOps/backend/app/api/v1/test_scenarios.py) | `/test-scenarios` | CRUD + 步骤 eager loading |
| [test_steps.py](file:///media/tong/WinD/testproject/AI-TestOps/backend/app/api/v1/test_steps.py) | `/test-steps` | CRUD + 步骤重排 |
| [test_plans.py](file:///media/tong/WinD/testproject/AI-TestOps/backend/app/api/v1/test_plans.py) | `/test-plans` | CRUD + 状态过滤 |
| [certificates.py](file:///media/tong/WinD/testproject/AI-TestOps/backend/app/api/v1/certificates.py) | `/certificates` | CRUD + Fernet 加密 |

#### P1 - AI 模块

| 文件 | 路由前缀 | 功能 |
|------|----------|------|
| [documents.py](file:///media/tong/WinD/testproject/AI-TestOps/backend/app/api/v1/documents.py) | `/documents` | 上传/列表/删除/向量摄入 |
| [ai_generate.py](file:///media/tong/WinD/testproject/AI-TestOps/backend/app/api/v1/ai_generate.py) | `/ai/generate` | 批量+SSE 流式生成 + 导入 |
| [ai_review.py](file:///media/tong/WinD/testproject/AI-TestOps/backend/app/api/v1/ai_review.py) | `/ai/review` | 用例评审 + 报告导出 |

#### P1 - 配置与环境

| 文件 | 路由前缀 | 功能 |
|------|----------|------|
| [settings_api.py](file:///media/tong/WinD/testproject/AI-TestOps/backend/app/api/v1/settings_api.py) | `/settings` | AI 模型 / 提示词 / 通知 CRUD |
| [environments.py](file:///media/tong/WinD/testproject/AI-TestOps/backend/app/api/v1/environments.py) | `/environments` | 全局/局部环境变量 + 合并 |
| [dashboard.py](file:///media/tong/WinD/testproject/AI-TestOps/backend/app/api/v1/dashboard.py) | `/dashboard` | 项目/用例统计 + 最近执行 |

### 3. 路由注册

[router.py](file:///media/tong/WinD/testproject/AI-TestOps/backend/app/api/router.py) — 从 5 个活跃路由扩展到 **17 个活跃路由**。

render_diffs(file:///media/tong/WinD/testproject/AI-TestOps/backend/app/api/router.py)

---

## 验证

- ✅ 全部 21 个 Python 文件通过 AST 语法检查
- ✅ 所有路由已注册到 `api_v1_router`

## 剩余工作

- 定时任务 Model + API（低优先级）
- 前后端联调测试（需要数据库运行）
- 配置中心 Model 持久化（当前用内存存储，后续接入数据库）
