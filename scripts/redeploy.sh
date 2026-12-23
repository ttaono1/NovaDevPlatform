#!/bin/bash
# ==============================================================================
# redeploy.sh - 一键重新编译打包与部署服务脚本（适用于 160 macOS 部署环境）
# 
# 覆盖范围:
#   1. 环境准备检查 (Homebrew / Node.js / Python venv)
#   2. 前端编译打包 (Vue 3 + Vite -> frontend/dist)
#   3. 后端数据库迁移 (Alembic upgrade head)
#   4. 重启全部服务 (PostgreSQL / Redis / Gunicorn 后端 / Nginx)
#   5. 健康检查验证 (http://172.16.14.160:9096/api/v1/health)
#
# 用法:
#   ./redeploy.sh                 # 正常重新编译打包并重启
#   ./redeploy.sh --skip-build    # 跳过前端编译，仅更新数据库和重启服务
#   ./redeploy.sh --install-deps  # 包含安装/更新 npm 与 pip 依赖
# ==============================================================================

set -e

# 颜色定义
GREEN='\033[0;32m'
BLUE='\033[0;34m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

# 初始化 Homebrew 环境变量
eval "$(/opt/homebrew/bin/brew shellenv)"

# 基础目录定位
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NOVADEV_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
FRONTEND_DIR="${NOVADEV_DIR}/frontend"
BACKEND_DIR="${NOVADEV_DIR}/backend"
VENV_PYTHON="${BACKEND_DIR}/venv_mac/bin/python"
VENV_ALEMBIC="${BACKEND_DIR}/venv_mac/bin/alembic"
VENV_PIP="${BACKEND_DIR}/venv_mac/bin/pip"
LAUNCH_AGENT_PLIST="${HOME}/Library/LaunchAgents/com.ai-testops.backend.plist"

SKIP_BUILD=0
INSTALL_DEPS=0

for arg in "$@"; do
    case "$arg" in
        --skip-build)
            SKIP_BUILD=1
            ;;
        --install-deps)
            INSTALL_DEPS=1
            ;;
        -h|--help)
            echo "用法: ./redeploy.sh [--skip-build] [--install-deps]"
            exit 0
            ;;
    esac
done

echo -e "${BLUE}====================================================${NC}"
echo -e "${BLUE}   NovaDev 重新编译打包与部署脚本 (160 专属)      ${NC}"
echo -e "${BLUE}====================================================${NC}"

# 1. 检查基础命令
echo -e "\n${YELLOW}>>> [1/5] 检查系统环境与依赖工具...${NC}"
command -v node >/dev/null 2>&1 || { echo -e "${RED}[错误] 未找到 node 命令，请检查 Node.js 安装。${NC}"; exit 1; }
command -v npm >/dev/null 2>&1 || { echo -e "${RED}[错误] 未找到 npm 命令。${NC}"; exit 1; }
if [ ! -f "${VENV_PYTHON}" ]; then
    echo -e "${RED}[错误] 未找到后端虚拟环境: ${VENV_PYTHON}${NC}"
    exit 1
fi
echo -e "Node:   ${GREEN}$(node -v)${NC} (npm $(npm -v))"
echo -e "Python: ${GREEN}$(${VENV_PYTHON} --version)${NC}"

# 2. 前端编译打包
if [ "${SKIP_BUILD}" -eq 1 ]; then
    echo -e "\n${YELLOW}>>> [2/5] 跳过前端编译 (--skip-build)${NC}"
else
    echo -e "\n${YELLOW}>>> [2/5] 编译打包前端工程 (frontend)...${NC}"
    cd "${FRONTEND_DIR}"
    
    if [ "${INSTALL_DEPS}" -eq 1 ] || [ ! -d "node_modules" ]; then
        echo -e "正在安装前端依赖..."
        npm install --registry=https://registry.npmmirror.com
    fi
    
    echo -e "正在执行 npm run build..."
    npm run build
    
    if [ ! -f "${FRONTEND_DIR}/dist/index.html" ]; then
        echo -e "${RED}[错误] 前端构建产物 dist/index.html 不存在，构建可能失败！${NC}"
        exit 1
    fi
    echo -e "${GREEN}✓ 前端编译打包完成！产物路径: ${FRONTEND_DIR}/dist${NC}"
fi

# 3. 后端依赖与数据库迁移
echo -e "\n${YELLOW}>>> [3/5] 检查后端数据库迁移 (Alembic)...${NC}"
cd "${BACKEND_DIR}"

if [ "${INSTALL_DEPS}" -eq 1 ]; then
    echo -e "正在更新 Python 后端依赖 (pip install -r requirements.txt)..."
    "${VENV_PIP}" install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple/
fi

echo -e "执行数据库版本升级 (alembic upgrade head)..."
"${VENV_ALEMBIC}" upgrade head || {
    echo -e "${YELLOW}[警告] alembic upgrade head 返回非0状态，继续执行...${NC}"
}
echo -e "${GREEN}✓ 数据库架构检查完毕${NC}"

# 4. 重启基础中间件与核心服务
echo -e "\n${YELLOW}>>> [4/5] 重启后端与 Nginx 服务...${NC}"

# 确保 PostgreSQL 与 Redis 运行中
brew services list | grep "postgresql@16" | grep -q "started" || {
    echo -e "启动 PostgreSQL@16 服务..."
    brew services start postgresql@16
}
brew services list | grep "redis" | grep -q "started" || {
    echo -e "启动 Redis 服务..."
    brew services start redis
}

# 重启 Backend Gunicorn 进程 (LaunchAgent 管理)
echo -e "正在重启后端服务 (Gunicorn 端口 8986)..."
launchctl unload "${LAUNCH_AGENT_PLIST}" 2>/dev/null || true
pkill -f "gunicorn app\.(novadev|main):app" 2>/dev/null || true
sleep 1
launchctl load "${LAUNCH_AGENT_PLIST}"

# 检查 Nginx 配置并重启
echo -e "检查并重载 Nginx (端口 9096)..."
nginx -t
brew services restart nginx >/dev/null 2>&1 || nginx -s reload

echo -e "${GREEN}✓ 服务重载指令已全部下发${NC}"

# 5. 健康检查验证
echo -e "\n${YELLOW}>>> [5/5] 等待服务就绪并执行健康检查...${NC}"
HEALTH_URL="http://127.0.0.1:9096/api/v1/health"
MAX_ATTEMPTS=10
ATTEMPT=1
SUCCESS=0

while [ ${ATTEMPT} -le ${MAX_ATTEMPTS} ]; do
    HTTP_CODE=$(curl -s -o /dev/null -w "%{http_code}" "${HEALTH_URL}" || true)
    if [ "${HTTP_CODE}" = "200" ]; then
        SUCCESS=1
        break
    fi
    echo -e "等待接口响应中 (尝试 ${ATTEMPT}/${MAX_ATTEMPTS}, HTTP ${HTTP_CODE:-none})..."
    sleep 2
    ATTEMPT=$((ATTEMPT + 1))
done

if [ ${SUCCESS} -eq 1 ]; then
    HEALTH_RESP=$(curl -s "${HEALTH_URL}")
    echo -e "\n${GREEN}====================================================${NC}"
    echo -e "${GREEN}           🎉 重新部署成功！服务运行正常          ${NC}"
    echo -e "${GREEN}====================================================${NC}"
    echo -e "健康检查响应: ${GREEN}${HEALTH_RESP}${NC}"
    echo -e "前端访问地址: ${BLUE}http://172.16.14.160:9096${NC}"
    echo -e "接口文档地址: ${BLUE}http://172.16.14.160:9096/docs${NC}"
    echo -e "后端工作端口: 8986 (Gunicorn / Uvicorn)"
    echo -e "代理服务端口: 9096 (Nginx)"
    echo -e "${GREEN}====================================================${NC}\n"
else
    echo -e "\n${RED}====================================================${NC}"
    echo -e "${RED}[警告] 服务可能未完全就绪，请运行 ./scripts/status_services.sh 查看状态${NC}"
    echo -e "${RED}====================================================${NC}\n"
fi
