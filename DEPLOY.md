# AI-TestOps 部署向导

本文档描述 AI-TestOps 在全新 Linux 服务器上的完整部署流程。内容对照实际线上部署方式核实过（截至 2026-07），跟"看起来合理但没人验证过"的文档不一样。

---

## 1. 系统要求

- **操作系统**：Ubuntu 20.04+ / Debian 11+（Linux x64）
- **核心组件**：
  - **Docker & Docker Compose**：只用来托管中间件（PostgreSQL / Redis / MinIO / EMQX），**不包含后端**——`docker-compose.yml` 里没有定义 `backend` 服务，后端是直接跑在宿主机上的裸进程
  - **Python 3.10+**（后端）
  - **Node.js 18+**（前端构建）
  - **Nginx**（前端静态资源托管 + 后端 API 反向代理）

---

## 2. 源码传输

### 方式 A：Git 拉取（推荐）
```bash
git clone <你的仓库地址> AI-TestOps
cd AI-TestOps
```

### 方式 B：手动打包传输
如果服务器上没有 Git 仓库可拉，在本地开发机打包后上传：
```bash
tar -czvf ai-testops.tar.gz \
    --exclude='node_modules' \
    --exclude='venv' --exclude='.venv' --exclude='venv_linux' \
    --exclude='__pycache__' \
    --exclude='.git' \
    --exclude='frontend/dist' \
    --exclude='*.log' \
    --exclude='backend/media/*' \
    --exclude='backend/storage/*' \
    --exclude='backend/static/*' \
    AI-TestOps/
```
上传后解压：
```bash
tar -xzvf ai-testops.tar.gz
cd AI-TestOps
```

---

## 3. 一键初始化系统环境（Docker / Node / Python / Nginx）

仓库根目录的 [`install_env.sh`](./install_env.sh) 会自动装好 Docker、Node.js 18、Python 3.12、Nginx（默认走国内镜像源，`USE_MIRROR=true` 可在脚本顶部关掉）：

```bash
chmod +x install_env.sh
./install_env.sh
```

安装完成后刷新 Docker 用户组权限（否则后面 `docker compose` 命令要加 `sudo`）：
```bash
newgrp docker
```

> 如果服务器已经装好了 Docker/Node/Python/Nginx（比如是从别的项目复用的机器），跳过这一步，
> 直接确认版本满足第 1 节的要求即可，不需要重新跑这个脚本。

---

## 4. 中间件部署（Docker Compose）

```bash
docker compose up -d
docker compose ps   # 确认 db / redis / minio / emqx 四个容器都是 Up
```

`docker-compose.yml` 里的组件与端口（已核实与文件一致）：

| 组件 | 容器名 | 端口 | 说明 |
|---|---|---|---|
| PostgreSQL (pgvector) | ai-testops-db | 5432 | 数据库，密码见 `docker-compose.yml` 的 `POSTGRES_PASSWORD` |
| Redis | ai-testops-redis | 6379 | 计划任务调度、缓存 |
| EMQX | ai-testops-emqx | 1883 / 18083 | MQTT 消息网关 |
| MinIO | ai-testops-minio | 9090→9000 / 9091→9001 | 对象存储；端口已做偏移，规避跟其他服务冲突，不是 MinIO 默认的 9000/9001 |

**关于端口冲突**：如果这台服务器只跑 AI-TestOps 一个项目，5432/6379/1883/18083 这些默认端口通常没问题；但如果服务器上还部署了别的应用（尤其是别的项目也用 Postgres/Redis），**5432 是最容易撞车的**——它是 Postgres 的标准知名端口，很多项目都不改就直接用。建议部署前先查一下：
```bash
sudo ss -tlnp | grep -E '5432|6379|1883|18083'
```
如果已经被占用，改 `docker-compose.yml` 对应服务的 `ports` 映射（只改宿主机侧端口，容器内部端口不用动，比如 `"15432:5432"`），然后同步改 `backend/.env` 里的 `DATABASE_PORT`。MinIO 之所以在文件里已经从默认的 9000/9001 偏移到 9090/9091，就是同样的原因（历史上跟别的服务撞过）。

数据库和 MinIO 的数据都在 Docker **命名卷**里（`ai-testops-db-data` / `ai-testops-minio-data`），不是绑定宿主机目录——这意味着 `docker compose down`（不带 `-v`）是安全的，容器删了卷还在；但 **`docker compose down -v` 会把这两个卷一起删掉，数据库和文件全部清空且不可恢复**。日常重启/更新只用不带 `-v` 的 `down` + `up -d`，`-v` 只在你明确要清空重来时才加。

> `docker-compose.yml` 里没有 `backend` 服务，所以**不存在** `docker compose exec backend ...` 这种命令——后端的所有操作（迁移、跑脚本、启动）都在下面第 5 节里，直接在宿主机的 Python 虚拟环境里执行。

---

## 5. 后端部署

### 5.1 环境准备

```bash
cd backend
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

如果用到 UI 自动化测试功能，额外装一次 Playwright 浏览器：
```bash
playwright install --with-deps chromium
```

### 5.2 配置环境变量

```bash
cp .env.example .env
nano .env
```

真实需要的变量名（跟 `.env.example` 一致，注意不是 `SQLALCHEMY_DATABASE_URI`/`REDIS_URL` 这种拼法）：
```env
DATABASE_HOST=localhost
DATABASE_PORT=5432               # 如果第 4 节改了 Postgres 宿主机端口，这里要对应改
DATABASE_USER=postgres
DATABASE_PASSWORD=password       # 要跟 docker-compose.yml 里 POSTGRES_PASSWORD 一致
DATABASE_NAME=ai_testops
REDIS_HOST=localhost
REDIS_PORT=6379
REDIS_DB=0
SECRET_KEY=<生产环境务必换成随机值>
CERTIFICATE_ENCRYPTION_KEY=<生产环境务必换成随机值>
DATA_RETENTION_POLICY=6_months   # 3_months | 6_months | permanent
FRONTEND_URL=http://<新服务器地址>:9096
CICD_API_KEY=<用 openssl rand -hex 32 生成的随机值，或留空>
```

> `CICD_API_KEY` 是给 Jenkins/GitLab Runner 等 CI 节点用的长期密钥（跟登录用的 JWT 是两回事），
> 只在需要接入 CI/CD 流水线时才配（见 `需求文档/平台级CICD接入_实施方案.md` 和
> `scripts/cicd_runner.py`），不需要 CI 集成的话留空即可，不影响其他功能。

### 5.3 初始化数据库

```bash
# 1. 建表结构（按迁移历史把表结构建到最新版本）
alembic upgrade head

# 2. 补齐 Alembic 迁移链没能完全覆盖到的表/列（这套迁移历史里有一段（V4 前后）是从
#    "先用 create_all 建库、后补 Alembic 管理"过渡过来的，实测单跑 alembic upgrade head
#    在全新库上会有表结构缺列的情况，必须补跑这两个脚本才是完整的）
python safe_init_db.py
python repair_schema.py

# 3. 灌入全部提示词种子数据（AI 生成用例/场景/断言等功能依赖的 25 个系统提示词，
#    只有这一份是"唯一权威来源"，见文件头注释）
python seed_all_prompts.py

# 4. 灌入示例环境变量等默认业务数据（全局公共环境的 base_url/timeout 占位值、
#    默认缺陷严重程度等，非必需但建议跑一下，省得每个新环境都要从空白开始配）
python seed_defaults.py
```

> `repair_schema.py` 最后一步会对 `defects`/`projects` 表执行 `DROP COLUMN IF EXISTS`，删掉几个
> 判定为历史遗留废弃的列。**在全新库上这是安全的空操作**——这些列从来没被当前版本的模型定义过，
> 自然也不会有数据，`IF EXISTS` 判断后什么都不会发生。但如果你是从一个跑过老版本代码的库
> 迁移数据过来（不是全新库），执行前务必确认这几个列（`assignee_id`/`project_manager_id` 等）
> 真的没人在用，详见第 9 节。

不需要再单独跑 `seed_permissions.py`——它只是 `init_db()`+`init_data()` 的命令行包装，应用进程本身在每次启动时就会自动跑一遍（建表 + 灌默认权限、Admin 分组、`admin` 超级管理员账号，初始密码 `admin`）。

首次登录：`admin` / `admin`。如果想要跟旧环境一致的 `admin` / `123456`，额外跑一次：
```bash
python setup_admin.py
```

### 5.4 启动后端（Gunicorn + Uvicorn Worker）

```bash
nohup /path/to/AI-TestOps/backend/venv/bin/gunicorn app.main:app \
  -w 4 -k uvicorn.workers.UvicornWorker \
  -b 127.0.0.1:8986 --timeout 120 \
  > backend_output.log 2>&1 &
```

> 后端端口用 `8986`（而不是常见的 8000）是为了在同一台服务器部署多个应用时避开端口冲突，只监听
> `127.0.0.1`（不对外网暴露），外部只通过 Nginx 的 9096 端口访问，8986 本身不需要开放到公网。

验证：
```bash
curl http://127.0.0.1:8986/api/v1/health
```
返回 `{"status":"healthy",...}` 说明后端启动成功。

> 重启时先 `pkill -f 'gunicorn app.main:app'`，等进程完全退出（`ps aux | grep gunicorn` 确认没有残留）再重新执行上面的启动命令。

---

## 6. 前端部署

```bash
cd ../frontend
npm install
npm run build
```

构建产物在 `frontend/dist`。**实际部署不是让 Nginx 直接指向 `frontend/dist`**，而是同步到一个独立的静态目录，重新构建时用 `rsync --delete` 保证旧文件不残留：

```bash
sudo mkdir -p /var/www/html/ai-testops
sudo rsync -a --delete dist/ /var/www/html/ai-testops/
```

---

## 7. Nginx 配置

创建站点配置：
```bash
sudo nano /etc/nginx/sites-available/ai-testops
```

以下是实际线上验证过的配置，也是仓库里 [`nginx_local.conf`](./nginx_local.conf) 的内容（两者保持一致，可以直接 `cp nginx_local.conf /etc/nginx/sites-available/ai-testops` 用，不用手敲）。跟早期版本相比，`/api/` 这块新增了 `client_max_body_size`/超时设置——**这两项不是可选项**，专项测试模块的 ASR 压测要上传真实录音文件，Nginx 默认 `client_max_body_size` 只有 1m，漏配这两行会导致文件上传直接 413：

```nginx
server {
    listen 9096;   # 端口按你服务器的实际规划改，跟其他站点/服务不冲突即可
    server_name localhost;

    # 1. 静态单页面应用前端托管
    location / {
        root /var/www/html/ai-testops;
        index index.html;
        try_files $uri $uri/ /index.html;   # 支持 Vue Router history 模式
    }

    # 2. 后端 API 反向代理
    location /api/ {
        proxy_pass http://127.0.0.1:8986;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        # AI 解析等慢接口耗时可能超过 Nginx 默认 60s，放宽到 180s
        # （要大于前端 axios 自己的超时，否则慢请求会先被 Nginx 掐断成 504）
        proxy_read_timeout 180s;
        proxy_send_timeout 180s;
        # 专项测试的 ASR 压测要上传真实会议录音文件（multipart），
        # Nginx 默认 client_max_body_size 只有 1m，不配这行会 413
        client_max_body_size 200m;
    }

    # 3. 缺陷附件媒体文件代理（图片、视频等）—— 必须配置，否则附件无法加载
    location /media/ {
        proxy_pass http://127.0.0.1:8986;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 300s;
        proxy_send_timeout 300s;
        client_max_body_size 600m;
    }

    # 4. UI 测试截图静态文件代理
    location /static/ {
        proxy_pass http://127.0.0.1:8986;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }

    # 5. 实时消息通知 WebSocket 反向代理
    location /ws {
        proxy_pass http://127.0.0.1:8986;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "Upgrade";
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

激活站点：
```bash
sudo rm -f /etc/nginx/sites-enabled/default   # 解除默认站点冲突（如果占用了同一端口）
sudo ln -sf /etc/nginx/sites-available/ai-testops /etc/nginx/sites-enabled/
sudo nginx -t                                  # 看到 syntax is ok / test is successful 才继续
sudo systemctl reload nginx
```

---

## 8. 全系统验证

1. 浏览器访问 `http://服务器IP:9096/`（端口对应第 7 节里 `listen` 的值），能看到登录页
2. 访问 `http://服务器IP:9096/api/v1/health`，返回健康状态 JSON
3. 用 `admin` / `admin`（或跑过 `setup_admin.py` 后的 `admin` / `123456`）登录，创建一个项目、跑一次 AI 用例生成，确认能正常出结果并落库

---

## 9. ⚠️ 高危操作说明

`repair_schema.py` 在**全新部署**（第 5.3 节）里是必跑步骤，不在此列——它对空库/无历史数据的库是安全的，见 5.3 节说明。这里说的是另一种场景：**已经跑了一段时间、有真实数据的库**，这几个命令不要在日常运维里碰，误用会造成数据永久丢失：

| 命令/脚本 | 后果 | 什么时候才该用 |
|---|---|---|
| `docker compose down -v` | 删除数据库和 MinIO 的命名卷，**所有数据清空且不可恢复** | 只有你明确要把这台机器的数据全部推倒重来时 |
| `python reset_db.py` | `DROP ALL TABLES` 后重建空表，**清空整个数据库** | 只在纯本地开发环境需要重置时手动执行，绝不能对着有数据的库跑 |
| `python repair_schema.py`（对已有数据的库） | 最后一步会对 `defects`/`projects` 表执行 `DROP COLUMN IF EXISTS`，删掉几个被判定为"历史遗留废弃"的列（`assignee_id`/`project_manager_id` 等）。这套判定是基于"当前版本的模型已经不用这些列了"，如果你的库是从老版本代码跑起来积累的数据，这几列有可能还有值，会被永久删除 | 从老库升级前，先手动查一下这几列是不是真的没数据，确认后再跑；全新库不用管这条，直接跑没问题 |

---

## 10. 遗留脚本说明

`backend/` 目录下还有一些历史遗留的一次性脚本（老版本的提示词导入、api-test 项目数据迁移等），已经挪到 `backend/scripts/archive/`，跟正式部署步骤分开，避免混淆。里面每个脚本被谁取代、为什么不用了，见该目录下的 `README.md`。

---

## 11. 日常更新：拉新代码 + 重新部署

服务器已经跑起来之后，后续更新代码只需要下面这几步，不用重走第 3-9 节的完整初始化流程。

### 11.1 更新后端

```bash
cd AI-TestOps
git pull                                   # 或用你的源码同步方式覆盖代码

cd backend
source venv/bin/activate
pip install -r requirements.txt            # 依赖有变化才需要，没变化跑一遍也无害
alembic upgrade head                       # 有新迁移就应用，没有新迁移是空操作

pkill -f 'gunicorn app.main:app'
sleep 1
ps aux | grep gunicorn                     # 确认旧进程已经完全退出，没有残留再往下走

nohup /path/to/AI-TestOps/backend/venv/bin/gunicorn app.main:app \
  -w 4 -k uvicorn.workers.UvicornWorker \
  -b 127.0.0.1:8986 --timeout 120 \
  > backend_output.log 2>&1 &

nohup gunicorn app.main:app \
  -w 4 -k uvicorn.workers.UvicornWorker \
  -b 127.0.0.1:8986 --timeout 120 \
  > backend_output.log 2>&1 &


nohup gunicorn app.main:app \
  -w 4 -k uvicorn.workers.UvicornWorker \
  -b 0.0.0.0:8986 --timeout 120 \
  > backend_output.log 2>&1 &

curl http://127.0.0.1:8986/api/v1/health   # 确认新进程正常起来
```

> 如果这次更新加了新的系统提示词（`seed_all_prompts.py` 里的 `PROMPTS` 列表有新增/修改），
> 额外跑一次 `python seed_all_prompts.py`——这个脚本本身是幂等的，随时可以重跑，不会重复插入。

### 11.2 更新前端

```bash
cd AI-TestOps/frontend
npm install                                # 依赖有变化才需要
npm run build
sudo rsync -a --delete dist/ /var/www/html/ai-testops/
```

不需要重启 Nginx——静态文件更新后浏览器刷新页面就是新版本，除非你改了 `nginx_local.conf` 里的配置本身（这种情况下才需要 `sudo nginx -t && sudo systemctl reload nginx`）。

### 11.3 中间件（一般不需要动）

除非这次更新涉及中间件版本升级或 `docker-compose.yml` 配置变化，否则数据库/Redis/MinIO/EMQX 不需要跟着重启——它们是长期运行的独立容器，跟后端/前端代码更新没有关系。

---

## 12. CI/CD 对外服务

平台对外提供一组独立的 CI/CD 触发接口，专门给 Jenkins/GitLab Runner 这类没有登录态的
CI 节点用（跟网页登录用的账号密码/JWT 是完全两套东西，互不影响）。设计背景见
`需求文档/平台级CICD接入_实施方案.md`。已实测跑通（触发→轮询→拿到通过/失败结果，
退出码正确）。

### 12.1 需要的密钥/账号信息

**只需要一个东西：`CICD_API_KEY`**（第 5.2 节里配置的那个环境变量，生产环境要换成
`openssl rand -hex 32` 生成的随机值，不要用示例里的弱字符串）。CI 节点不需要
AI-TestOps 的登录账号，也不需要用户名密码。

这个密钥是**全局共享的一把钥匙**（不是每条流水线单独一个身份），所有 CI 集成都用同一个
值。要撤销/轮换：改 `.env` 里的 `CICD_API_KEY`，重启后端进程即可，旧密钥立即失效。

`plan_id`（要跑哪个测试计划）和 `environment_id`（用哪个环境的变量）这两个 ID，
**目前没有 API-Key 能查到的接口**，需要用正常账号登录网页版「接口测试 → 测试计划」
「接口测试 → 环境变量」页面，在浏览器地址栏/详情页里找到对应的 UUID，配到 CI 流水线的
参数里，不需要每次都查，配置好之后长期复用。

### 12.2 接口

| 接口 | 方法 | 鉴权 | 说明 |
|---|---|---|---|
| `/api/v1/executions/cicd/plan/{plan_id}/execute` | POST | `X-API-Key` 请求头 | 触发一次测试计划执行，立即返回 `execution_id`，不等测试跑完 |
| `/api/v1/executions/cicd/{execution_id}` | GET | `X-API-Key` 请求头 | 查询执行状态，`status` 为 `pending`/`running` 时还在跑，`passed` 是唯一的成功态，`failed`/`error`/`cancelled`/`timeout` 都算失败 |

触发接口请求体（可选）：
```json
{"environment_id": "<环境UUID>", "variables": {"覆盖用的变量名": "值"}}
```

**`environment_id` 强烈建议每次都显式传**——不传的话会退回用"当前在网页上激活的环境"，
这个状态可能被人在网页上手动切换掉，CI 流水线的结果就会变得不可复现（实测踩过这个坑：
同一个计划，不传 `environment_id` 因为环境变量不全直接报错，显式传了正确的环境 ID 之后
两个场景全部通过）。

### 12.3 调用示例（已实测跑通）

```bash
# 触发
curl -X POST "http://<服务器>:8986/api/v1/executions/cicd/plan/<plan_id>/execute" \
  -H "X-API-Key: <CICD_API_KEY>" \
  -H "Content-Type: application/json" \
  -d '{"environment_id": "<environment_id>"}'
# → {"execution_id": "...", "status": "pending", "message": "CI/CD 测试计划执行已异步拉起"}

# 轮询
curl "http://<服务器>:8986/api/v1/executions/cicd/<execution_id>" \
  -H "X-API-Key: <CICD_API_KEY>"
# → {"execution_id":"...","status":"passed","total_scenarios":2,"passed_scenarios":2,"failed_scenarios":0,...}
```

未配置 `CICD_API_KEY` 时这组接口直接返回 `503`；密钥错误返回 `401`；`execution_id` 不存在
返回 `404`。

### 12.4 客户端脚本（触发+轮询+退出码，一行接入流水线）

`scripts/cicd_runner.py` 把上面两步封装成一个命令，直接在 Jenkinsfile/
GitLab CI 里调用。这是独立脚本，只依赖 `requests`（`pip install requests`，
或者直接用 backend 的 venv 跑，那里面已经有）：

```bash
python3 scripts/cicd_runner.py \
  --host "http://<服务器>:8986" \
  --api-key "$CICD_API_KEY" \
  --plan-id "<plan_id>" \
  --env-id "<environment_id>" \
  --timeout 1200
```

退出码：`0`=全部通过，`1`=存在失败/超时，`2`=接口调用异常（密钥错误、计划不存在等配置问题）
——CI 系统按这个退出码判断是否拉红流水线。密钥建议通过 CI 系统的凭据/secret 管理传入
（如 Jenkins `withCredentials`），不要明文写进 Jenkinsfile。
