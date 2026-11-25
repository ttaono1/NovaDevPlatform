# AI-TestOps 数据库备份与跨服务器迁移操作手册

> **文档适用场景**：AI-TestOps 业务服务已停机状态下的数据库全量冷备份、完整性校验、跨服务器迁移与恢复。  
> **涉及核心组件**：PostgreSQL 16 + `pgvector` 扩展插件（容器名：`ai-testops-db`，库名：`ai_testops`）。

---

## 目录
- [一、迁移环境基本信息](#一迁移环境基本信息)
- [二、阶段一：源服务器全量备份](#二阶段一源服务器全量备份)
- [三、阶段二：备份完整性校验与数据对账准备](#三阶段二备份完整性校验与数据对账准备)
- [四、阶段三：数据传输至新服务器](#四阶段三数据传输至新服务器)
- [五、阶段四：新服务器恢复与启动数据库](#五阶段四新服务器恢复与启动数据库)
- [六、阶段五：最终数据验收与核对](#六阶段五最终数据验收与核对)
- [七、常见排查与故障处理](#七常见排查与故障处理)

---

## 一、迁移环境基本信息

| 参数项 | 标准配置值 / 说明 |
| :--- | :--- |
| **容器名称** | `ai-testops-db` |
| **基础镜像** | `pgvector/pgvector:pg16` |
| **默认库名** | `ai_testops` |
| **数据库用户** | `postgres` |
| **默认端口** | `5432` |
| **备份格式** | 自定义压缩归档格式（`-Fc`，带校验块、跨平台、保留 pgvector 向量扩展与索引） |

---

## 二、阶段一：源服务器全量备份

在**源服务器（老服务器）**终端中按顺序执行以下命令：

### 1. 确保数据库容器运行
由于应用服务已停机，只需单独确保数据库容器处于可用状态：
```bash
# 检查容器状态
docker ps -a | grep ai-testops-db

# 如果容器显示 Exited，单独启动数据库容器
docker start ai-testops-db
```

### 2. 执行全量逻辑导出
创建专用备份目录并导出数据库（包含大对象、模式结构与完整表数据）：
```bash
# 1. 创建备份目录
mkdir -p ~/db_backup && cd ~/db_backup

# 2. 导出全量自定义归档文件
docker exec -t ai-testops-db pg_dump -U postgres -d ai_testops -Fc -b -v > ai_testops_backup.dump
```

### 3. 备份后端核心环境配置文件（backend/.env）
> [!IMPORTANT]
> `backend/.env` 中包含 **`SECRET_KEY`**。如果在新机器上更换了该密钥，所有已有用户的 JWT 登录凭据将直接失效被踢出，因此必须原样备份。此外该文件还包含数据库连接凭证、`CICD_API_KEY` 及外部模型密钥。

```bash
# 复制后端 .env 至备份目录（请根据您实际工程路径调整）
cp /path/to/AI-TestOps/backend/.env ~/db_backup/backend.env
```

### 4. 生成 MD5 校验和文件
```bash
md5sum ai_testops_backup.dump backend.env > checksums.md5
```

---

## 三、阶段二：备份完整性校验与数据对账准备

在将备份传输到新服务器前，必须在源机上验证备份文件的健康度，并记录关键表的记录数，供迁移后比对。

### 1. 检查备份文件大小
```bash
ls -lh ~/db_backup/ai_testops_backup.dump
```
> 文件大小通常在几百 KB 到数百 MB 之间（视业务积累量而定），**若小于 10KB 或为 0 字节则必须立即停止并检查导出报错**。

### 2. 校验文件内部目录块与元数据
PostgreSQL 的 `-Fc` 格式内置元数据目录结构。如果文件下载不全或被截断，运行下述命令会直接抛出 `unexpected end of file` 错误：
```bash
# 验证目录块并过滤核心数据块（若能正常输出且无报错，表明文件 100% 完好）
docker exec -i ai-testops-db pg_restore --list < ~/db_backup/ai_testops_backup.dump | grep -E "TABLE DATA|EXTENSION" | head -n 30
```
> 必须能看到类似 `EXTENSION - vector` 以及 `TABLE DATA public ...` 的记录。

### 3. 查询源库各表实时行数并导出备忘
执行下述命令并保留输出结果，用于迁移后核实是否漏数据：
```bash
docker exec -it ai-testops-db psql -U postgres -d ai_testops -c "
SELECT relname AS table_name, n_live_tup AS row_count
FROM pg_stat_user_tables
ORDER BY n_live_tup DESC;
" > ~/db_backup/source_table_counts.txt

# 查看前 20 张核心表行数
cat ~/db_backup/source_table_counts.txt | head -n 25
```

---

## 四、阶段三：数据传输至新服务器

通过安全拷贝（`scp`）将数据库归档文件、环境配置文件与 MD5 校验文件一同发送至目标机器：

### 1. 在源服务器推送
```bash
cd ~/db_backup
scp ai_testops_backup.dump backend.env checksums.md5 user@<新服务器IP>:~/
```

### 2. 在新服务器校验传输完整性
登录**新服务器**终端，校验是否损坏：
```bash
cd ~
md5sum -c checksums.md5
```
> 终端必须明确回显两行：
> ```
> ai_testops_backup.dump: OK
> backend.env: OK
> ```
> 若提示 FAILED，说明网络传输中断，必须重新传输。

---

## 五、阶段四：新服务器恢复与启动数据库

### 1. 恢复后端配置文件（backend/.env）
将备份的 `backend.env` 恢复到新工程的 `backend/.env`，并根据新环境检查网络配置：
```bash
# 复制到新服务器代码工程的 backend 目录下
cp ~/backend.env /path/to/AI-TestOps/backend/.env
```
> [!TIP]
> 打开新服务器上的 `backend/.env` 检查以下几项：
> 1. **`SECRET_KEY`**：必须与源服务器保持**绝对一致**（切勿重新生成！）；
> 2. **`DATABASE_HOST` / `DATABASE_PORT`**：若数据库依然以本机 Docker 运行，保持 `localhost` 和 `5432` 即可；若有端口映射偏移，按需修改；
> 3. **`FRONTEND_URL`**：修改为新服务器的实际外部访问 IP 或域名（如 `http://新IP:9096`）。

### 2. 在新机器拉起干净的数据库容器
进入新机器上的工程代码目录（必须使用自带 pgvector 镜像的 `docker-compose.yml`）：
```bash
cd /path/to/AI-TestOps

# 只拉起数据库服务
docker compose up -d db

# 确认容器正常健康运行
docker compose ps db
```

### 3. 执行数据全量灌入
通过 `pg_restore` 恢复数据到新容器中：
```bash
docker exec -i ai-testops-db pg_restore -U postgres -d ai_testops \
    --clean \
    --if-exists \
    --no-owner \
    --no-privileges \
    -v < ~/ai_testops_backup.dump
```
> **参数释义**：
> - `--clean --if-exists`：恢复前安全清理新容器初始化生成的空表，避免主键冲突；
> - `--no-owner --no-privileges`：忽略不同服务器宿主机系统用户 UID 差异，防止因角色名不同导致恢复中断。

---

## 六、阶段五：最终数据验收与核对

### 1. 比对各表行数
在新服务器上再次查询表统计信息：
```bash
docker exec -it ai-testops-db psql -U postgres -d ai_testops -c "
SELECT relname AS table_name, n_live_tup AS row_count
FROM pg_stat_user_tables
ORDER BY n_live_tup DESC;
"
```
> 将查询结果与第三阶段的 `source_table_counts.txt` 逐项对照，确认各核心表记录数完全一致。

### 2. 抽查核心业务表与向量扩展
```bash
# 1. 验证用户表与项目表
docker exec -it ai-testops-db psql -U postgres -d ai_testops -c "SELECT count(*) AS user_count FROM users;"
docker exec -it ai-testops-db psql -U postgres -d ai_testops -c "SELECT count(*) AS project_count FROM projects;"

# 2. 验证 pgvector 扩展及向量索引函数
docker exec -it ai-testops-db psql -U postgres -d ai_testops -c "\dx vector"
```
若 `vector` 扩展状态为 installed，且表数据全部匹配，即代表**数据库迁移 100% 成功完成**。

此时在新机器上启动前端与后端应用服务即可正常使用。

---

## 七、常见排查与故障处理

1. **执行 `docker compose up -d db` 报端口冲突 (5432:5432)**：
   - 原因：新服务器上可能原本装有宿主机 Postgres。
   - 解决：修改新服务器的 `docker-compose.yml` 中的端口映射，例如 `"15432:5432"`（容器内仍为 5432），并同步修改后端 `.env` 的 `DATABASE_PORT=15432`。
2. **导入提示 `relation "xxx" already exists`**：
   - 解决：`pg_restore` 命令务必加上 `--clean --if-exists` 参数。
3. **恢复过程中提示缺少 `vector` 扩展**：
   - 原因：新机器使用了普通的 `postgres:16` 镜像而非 `pgvector/pgvector:pg16`。
   - 解决：确认新机器 `docker-compose.yml` 中的 image 为 `pgvector/pgvector:pg16`。
