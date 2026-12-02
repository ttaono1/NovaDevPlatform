# AI-TestOps 全容器化（Docker Compose）运维部署指南

本指南面向服务端运维人员，覆盖 **前端（Nginx）+ 后端（FastAPI/Gunicorn）+ 数据库/中间件（PostgreSQL+pgvector / Redis / EMQX / MinIO）** 的全套容器化部署，以及与 **`ai-work-testing` 容器** 的跨容器通信配置。

---

## 一、文件结构与外部持久化说明

```text
ai-testops/
├── docker-compose.yml             # 全栈编排（db / redis / emqx / minio / backend / frontend）
├── backend/
│   ├── Dockerfile                 # 后端镜像构建文件（Python 3.12 + Gunicorn）
│   ├── docker-entrypoint.sh       # 启动入口（自动等待 DB + 幂等表结构增量检查）
│   ├── .dockerignore              # 排除 .env、venv、历史附件进入镜像
│   ├── .env                       # 【宿主机外部配置文件】不打入镜像，挂载进容器
│   ├── storage/                   # 【宿主机持久化】接口文档、AI 报告、UI 截图等
│   ├── media/                     # 【宿主机持久化】缺陷图片/视频附件
│   ├── static/                    # 【宿主机持久化】UI 自动化产物
│   └── logs/                      # 【宿主机持久化】后端运行日志
└── frontend/
    ├── Dockerfile                 # 前端多阶段构建（Node 20 编译 -> Nginx 1.26）
    ├── nginx.docker.conf          # 容器内 Nginx 反代配置（监听 9096 -> backend:8986）
    └── .dockerignore
```

> **重要特性**：`backend/.env` 及所有附件目录均挂载在 **Docker 容器外部**。运维修改宿主机上的 `backend/.env` 后，无需重打镜像，仅需执行 `docker compose up -d --force-recreate backend`（或 `docker compose restart backend`）即可生效。

---

## 二、关于「服务器已有数据库」是否需要再次迁移？

**不需要重新导出/导入业务数据！** 请根据服务器上现有数据库的部署形态对号入座：

### 情况 A：服务器现有数据库就是之前启动的 `ai-testops-db` 容器（最常见）
- `docker-compose.yml` 完整保留了原有的容器名 `ai-testops-db` 和命名数据卷 `ai-testops-db-data`。
- 在**原项目目录**下执行 `docker compose up -d` 时，Docker 会直接复用已有的 `ai-testops-db` 容器和全部历史数据，**零数据丢失、无需再次恢复备份**。
- `backend` 容器启动时会自动执行幂等的 `alembic upgrade head`（若表结构已是最新则秒级跳过；若新代码有新增字段则自动补齐，绝不删改任何现有数据和管理员密码）。

### 情况 B：服务器现有数据库是宿主机原生 PostgreSQL 或外部独立数据库
- 在宿主机 `backend/.env` 中将 `DATABASE_HOST` 设为实际地址：
  - 本机宿主机原生库：`DATABASE_HOST=host.docker.internal`
  - 独立数据库服务器：`DATABASE_HOST=<数据库内网IP>`
- 启动时**跳过内置 `db` 容器**（避免占用宿主机 5432 端口）：
  ```bash
  docker compose up -d --build redis emqx minio backend frontend
  ```

---

## 三、部署步骤（服务端执行）

### 第 1 步：停掉宿主机旧的非容器化进程（若之前跑过宿主机版）
如果该服务器之前通过 systemd 或 nohup 在宿主机直接跑过 `8986`（Gunicorn）或 `9096`（宿主机 Nginx 站点），先释放端口（**不要停 `ai-testops-db` 数据库容器**）：
```bash
# 停止宿主机后端进程（系统级或用户级 systemd + nohup 进程）
sudo systemctl stop ai-testops-backend.service 2>/dev/null || true
sudo systemctl disable ai-testops-backend.service 2>/dev/null || true
systemctl --user stop ai-testops-backend.service 2>/dev/null || true
systemctl --user disable ai-testops-backend.service 2>/dev/null || true
pkill -f 'gunicorn app.main:app' || true

# 若宿主机 Nginx 曾监听 9096，移除对应站点配置并平滑 reload（不影响其他业务站点）
sudo rm -f /etc/nginx/sites-enabled/ai-testops /etc/nginx/conf.d/ai-testops.conf
sudo nginx -t && sudo systemctl reload nginx || true
```

### 第 2 步：准备外部 `backend/.env` 配置文件
确保项目目录下存在 `backend/.env`（若无，可从模板复制：`cp backend/.env.production.example backend/.env`），重点核对以下配置：

```env
DEBUG=false
ENVIRONMENT=production

# 数据库配置（若使用本 compose 内的 ai-testops-db，填 db 或保持 localhost 均可，入口脚本会自动映射到 db）
DATABASE_HOST=db
DATABASE_PORT=5432
DATABASE_USER=postgres
DATABASE_PASSWORD=password
DATABASE_NAME=ai_testops

# Redis 配置（容器内自动连接到 compose 内的 redis:6379）
REDIS_HOST=redis
REDIS_PORT=6379

# 安全密钥
SECRET_KEY=请替换为生产随机强密钥

# 前端外部访问地址
FRONTEND_URL=https://你的前端访问域名或IP:9096

# ============== 与 ai-work-testing 对接（避免 401 的核心配置） ==============
# 1. INTERNAL_PROXY_SECRET 必须与 ai-work-testing 容器的 --internal-proxy-secret 完全一致！
INTERNAL_PROXY_SECRET=4f2a9c7e1b6d3850fa9c2e7b1d6f4a83c5e0b7d2f9a1c6e8b3d5f0a4c7e2b9d6
# 2. 主 webtmux 反代地址（用于项目影子同步，需带 /testing 前缀）
TESTING_SERVICE_BASE_URL=https://你的webtmux域名/testing
TESTING_SERVICE_INSECURE_SKIP_VERIFY=true
```

> *注：如果是**全新空服务器首次部署**（没有任何历史数据备份需要恢复），可在首次启动时执行 `INIT_SEED_DATA=true docker compose up -d` 自动初始化权限字典与默认管理员账号；已有数据库的服务器请勿加 `INIT_SEED_DATA=true`。*

### 第 3 步：构建并启动容器

#### 方式一：服务器联网直接构建启动（推荐）
```bash
docker compose up -d --build
```

#### 方式二：离线镜像整包导入启动（适用于无外网生产环境）
1. 在可联网的打包机（Linux x86_64，或 Mac 上加 `--platform linux/amd64`）构建并导出整包：
   ```bash
   docker buildx build --platform linux/amd64 -t ai-testops-backend:latest ./backend --load
   docker buildx build --platform linux/amd64 -t ai-testops-frontend:latest ./frontend --load
   docker save ai-testops-backend:latest ai-testops-frontend:latest | gzip > ai-testops-images.tar.gz
   ```
2. 上传 `ai-testops-images.tar.gz` 到目标服务器后导入并启动（无需 `--build`）：
   ```bash
   docker load -i ai-testops-images.tar.gz
   docker compose up -d --no-build
   ```

---

## 四、配置与 `ai-work-testing`（Docker 部署）的通信

两边均为 Docker 容器时，**`ai-work-testing` 容器内不能填 `127.0.0.1:8986`**（容器内 `127.0.0.1` 指向其自身）。任选以下一种方式打通：

### 推荐方式 A：容器网络直连（同宿主机最稳妥）
将 `ai-testops-backend` 连入 `ai-work-testing` 所在的 Docker 网络：
```bash
# 1. 查看 ai-work-testing 容器所在的网络名（假设为 webtmux_default）
docker inspect <ai-work-testing容器名> --format '{{json .NetworkSettings.Networks}}'

# 2. 将 ai-testops-backend 接入该网络
docker network connect <ai-work-testing网络名> ai-testops-backend
```
然后将 `ai-work-testing` 的后端转发参数设为容器名：
```text
--interface-test-backend=http://ai-testops-backend:8986
```

### 方式 B：通过宿主机映射端口访问（跨机器或不想改网络时）
`docker-compose.yml` 默认已将后端映射至宿主机 `8986` 端口（`8986:8986`），直接将 `ai-work-testing` 的转发地址指向宿主机内网 IP：
```text
--interface-test-backend=http://<宿主机内网IP>:8986
```

---

## 五、部署后验证命令

```bash
# 1. 查看所有容器健康状态
docker compose ps

# 2. 查看后端启动及数据库迁移日志
docker logs --tail 50 ai-testops-backend

# 3. 验证后端健康检查
curl -i http://127.0.0.1:8986/api/v1/health

# 4. 验证前端 Nginx 静态页及反向代理
curl -i http://127.0.0.1:9096/api/v1/health

# 5. 验证 ai-work-testing 内部密钥鉴权通道（返回 200 OK 即代表不会再出 401）
curl -i http://127.0.0.1:8986/api/v1/auth/me \
  -H "X-Internal-Secret: <你的INTERNAL_PROXY_SECRET>" \
  -H "X-Webtmux-Username: admin" \
  -H "X-Webtmux-Full-Name: Admin" \
  -H "X-Webtmux-Role: admin"
```
