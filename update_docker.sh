#!/bin/bash
set -e

# =====================================================================
# NovaDev Docker 一键增量更新脚本 update_docker.sh
# 用法:
#   ./update_docker.sh            # 更新并重启 backend + ai-worker + frontend + host-agent(若存在)
#   ./update_docker.sh backend    # 仅更新后端与 ai-worker（利用 Docker 缓存，不动依赖包）
#   ./update_docker.sh frontend   # 仅更新前端 Nginx 容器
#   ./update_docker.sh host-agent # 仅更新本机 novadev-host-agent 服务
# =====================================================================

GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
cd "$SCRIPT_DIR"

TARGET="${1:-all}"

echo -e "${BLUE}=====================================================${NC}"
echo -e "${BLUE}       NovaDev Docker 一键增量更新 (${TARGET})        ${NC}"
echo -e "${BLUE}=====================================================${NC}"

if [ ! -f "$SCRIPT_DIR/backend/.env" ]; then
    echo -e "${RED}✗ 未找到 backend/.env，请先确认配置文件存在。${NC}"
    exit 1
fi

update_host_agent() {
    if [ -d "/opt/novadev-host-agent/host_agent" ] && [ -d "$SCRIPT_DIR/host-agent/host_agent" ]; then
        echo -e "\n${YELLOW}[Host Agent] 正在同步宿主机 Agent 代码并重启服务...${NC}"
        sudo cp -r "$SCRIPT_DIR/host-agent/host_agent/"* /opt/novadev-host-agent/host_agent/
        sudo systemctl restart novadev-host-agent.service
        echo -e "${GREEN}✓ novadev-host-agent.service 已重启${NC}"
    fi
}

case "$TARGET" in
    backend)
        echo -e "\n${YELLOW}[1/2] 正在增量构建并重启 backend 与 ai-worker...${NC}"
        docker compose up -d --build backend ai-worker
        ;;
    frontend)
        echo -e "\n${YELLOW}[1/2] 正在增量构建并重启 frontend...${NC}"
        docker compose up -d --build frontend
        ;;
    host-agent)
        update_host_agent
        exit 0
        ;;
    all)
        update_host_agent
        echo -e "\n${YELLOW}[1/2] 正在增量构建并重启 backend、ai-worker 与 frontend（保留 db/redis 数据）...${NC}"
        docker compose up -d --build backend ai-worker frontend
        ;;
    *)
        echo -e "${RED}未知参数: $TARGET，可选值: all | backend | frontend | host-agent${NC}"
        exit 1
        ;;
esac

echo -e "\n${YELLOW}[2/2] 正在校验服务健康状态...${NC}"
sleep 2
python3 - <<'PYEOF'
import sys
import urllib.request

try:
    health = urllib.request.urlopen("http://127.0.0.1:8986/api/v1/health", timeout=10).read().decode()
    print(f"✓ 后端健康检查: {health}")
except Exception as e:
    print(f"✗ 后端健康检查失败: {e}")
    sys.exit(1)

try:
    code = urllib.request.urlopen("http://127.0.0.1:9096", timeout=10).status
    print(f"✓ 前端服务状态: HTTP {code}")
except Exception as e:
    print(f"✗ 前端服务检查失败: {e}")
    sys.exit(1)
PYEOF

echo -e "\n${GREEN}✓ NovaDev Docker 增量更新完成！${NC}"
