# AI-TestOps Backend

企业级测试管理与自动化执行平台后端服务

## 技术栈

- **框架**: FastAPI
- **语言**: Python 3.10+
- **ORM**: SQLAlchemy 2.0+ (Async)
- **数据库**: PostgreSQL + pgvector
- **缓存**: Redis

## 项目结构

```
backend/
├── app/
│   ├── api/                # API 路由
│   │   ├── v1/             # v1 版本路由
│   │   │   ├── auth.py     # 认证
│   │   │   ├── users.py    # 用户
│   │   │   ├── projects.py # 项目
│   │   │   └── health.py   # 健康检查
│   │   └── router.py       # 路由汇总
│   ├── core/               # 核心配置
│   │   ├── config.py       # 应用配置
│   │   ├── security.py     # 安全工具
│   │   └── database.py     # 数据库配置
│   ├── models/             # SQLAlchemy 模型
│   │   ├── base.py         # 基础模型
│   │   ├── user.py         # 用户
│   │   ├── project.py      # 项目
│   │   ├── certificate.py  # 证书
│   │   ├── test_case.py    # 测试用例
│   │   ├── test_suite.py   # 测试集合
│   │   ├── test_scenario.py# 测试场景
│   │   ├── test_step.py    # 测试步骤（多态）
│   │   ├── test_plan.py    # 测试计划
│   │   └── test_execution.py # 执行实例
│   ├── schemas/            # Pydantic Schemas
│   │   ├── base.py         # 基础 Schema
│   │   ├── user.py         # 用户
│   │   ├── project.py      # 项目
│   │   ├── certificate.py  # 证书
│   │   ├── test_case.py    # 测试用例
│   │   ├── test_suite.py   # 测试集合
│   │   ├── test_scenario.py# 测试场景
│   │   ├── test_step.py    # 测试步骤（多态验证）
│   │   ├── test_plan.py    # 测试计划
│   │   └── test_execution.py # 执行实例
│   └── main.py             # 应用入口
├── pyproject.toml          # 项目依赖
└── README.md               # 本文件
```

## 快速开始

### 1. 安装依赖

```bash
cd backend
pip install -e .
```

### 2. 配置环境变量

创建 `.env` 文件：

```env
DEBUG=true
DATABASE_HOST=localhost
DATABASE_PORT=5432
DATABASE_USER=postgres
DATABASE_PASSWORD=postgres
DATABASE_NAME=ai_testops
SECRET_KEY=your-secret-key-change-in-production
```

### 3. 启动服务

```bash
fuser -k 8000/tcp || true && ./venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload --log-level debug > uvicorn.log 2>&1 &
```

访问 http://localhost:8000/docs 查看 API 文档。

## 核心设计

### 多协议 Step 存储

使用 **JSONB 多态 + 类型鉴别器** 设计，在 `TestStep` 表中通过 `step_type` 和 `step_config` 实现多协议步骤的统一存储。

### 用例版本管理

- `TestCase`: 逻辑实体，表示"这是什么用例"
- `CaseRevision`: 版本实体，存储具体内容快照
- 执行记录绑定 `CaseRevision`，确保历史不失真

### MQTT 证书加密

使用 Fernet 对称加密存储 MQTT 证书内容，密钥通过环境变量配置。
