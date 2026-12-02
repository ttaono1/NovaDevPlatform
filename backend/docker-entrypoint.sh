#!/usr/bin/env bash
set -e

mkdir -p /app/storage /app/media /app/static /app/logs

# 兼容从宿主机直接迁移过来的 .env：
# 容器内的 localhost/127.0.0.1 指向容器自身，若未显式指定外部 IP 或 host.docker.internal，
# 自动映射到同一 docker-compose 网络内的 db / redis 服务。
if [ -z "${DATABASE_HOST:-}" ] || [ "${DATABASE_HOST}" = "localhost" ] || [ "${DATABASE_HOST}" = "127.0.0.1" ]; then
    export DATABASE_HOST="db"
    echo "[entrypoint] DATABASE_HOST redirected to compose service 'db'"
fi

if [ -z "${REDIS_HOST:-}" ] || [ "${REDIS_HOST}" = "localhost" ] || [ "${REDIS_HOST}" = "127.0.0.1" ]; then
    export REDIS_HOST="redis"
    if [ "${REDIS_PORT:-6379}" = "6380" ]; then
        export REDIS_PORT="6379"
    fi
    echo "[entrypoint] REDIS_HOST redirected to compose service 'redis:${REDIS_PORT:-6379}'"
fi

# 等待数据库端口就绪（最多 30 秒）
python - <<'PY'
import os, socket, sys, time

host = os.environ.get("DATABASE_HOST", "db")
port = int(os.environ.get("DATABASE_PORT", "5432"))

for i in range(30):
    try:
        with socket.create_connection((host, port), timeout=2):
            print(f"[entrypoint] Database {host}:{port} is reachable.")
            sys.exit(0)
    except OSError:
        time.sleep(1)

print(f"[entrypoint] WARNING: Database {host}:{port} not reachable after 30s, continuing startup...", file=sys.stderr)
PY

# 幂等表结构增量迁移（对已有数据的生产库 100% 安全：若已是最新结构则秒级跳过，不改动任何业务数据）
if [ "${SKIP_DB_MIGRATION:-false}" != "true" ]; then
    echo "[entrypoint] Running idempotent schema check (alembic upgrade head & safe_init_db)..."
    alembic upgrade head
    python safe_init_db.py
fi

# 仅在【全新空库首次初始化】且显式设置 INIT_SEED_DATA=true 时才灌入默认种子和重置默认管理员
if [ "${INIT_SEED_DATA:-false}" = "true" ]; then
    echo "[entrypoint] INIT_SEED_DATA=true: seeding initial permissions, prompts, and default admin..."
    python repair_schema.py
    python seed_permissions.py
    python seed_defaults.py
    python seed_all_prompts.py
    python setup_admin.py
fi

echo "[entrypoint] Starting backend server..."
exec "$@"
