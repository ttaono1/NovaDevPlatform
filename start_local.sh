#!/bin/bash

# =====================================================================
# NovaDev 本地一键启动脚本 start_local.sh
# =====================================================================

# 颜色控制
GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # 无颜色

echo -e "${BLUE}=====================================================${NC}"
echo -e "${BLUE}          NovaDev 正在启动本地环境...                ${NC}"
echo -e "${BLUE}=====================================================${NC}"

# 获取脚本所在绝对路径
SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
cd "$SCRIPT_DIR"

# 1. 启动 Docker Compose 中间件
echo -e "\n${YELLOW}[1/4] 正在启动 Docker 中间件 (Postgres, Redis, EMQX, MinIO)...${NC}"
if sudo docker compose up -d; then
    echo -e "${GREEN}✓ Docker 中间件启动成功！${NC}"
else
    echo -e "${RED}✗ Docker 中间件启动失败，请检查 Docker 服务是否正常运行。${NC}"
    exit 1
fi

# 2. 检查并启动 Nginx 服务
echo -e "\n${YELLOW}[2/4] 正在检查并启动 Nginx 服务...${NC}"
if sudo systemctl start nginx; then
    echo -e "${GREEN}✓ Nginx 服务启动/运行中！${NC}"
else
    echo -e "${RED}✗ Nginx 启动失败，请尝试手动运行 'sudo systemctl restart nginx' 检查错误。${NC}"
    exit 1
fi

# 3. 启动后端 Python Gunicorn 服务
echo -e "\n${YELLOW}[3/4] 正在检查后端服务状态...${NC}"
# 检查 8986 端口是否已被占用
if lsof -i:8986 >/dev/null 2>&1; then
    echo -e "${GREEN}✓ 检测到端口 8986 已被占用，后端服务似乎已在运行。${NC}"
else
    echo -e "${YELLOW}端口 8986 未被占用，正在后台启动 Gunicorn 服务...${NC}"
    cd "$SCRIPT_DIR/backend"
    
    # 确保日志目录存在
    mkdir -p logs
    
    # 运行 Gunicorn 并重定向输出
    source venv/bin/activate
    venv/bin/gunicorn app.novadev:app --name novadev-api -w 4 -k uvicorn.workers.UvicornWorker -b 127.0.0.1:8986 --timeout 120 --daemon --error-logfile backend_error.log --access-logfile backend_access.log
    
    # 等待服务完全启动并检验
    sleep 3
    if lsof -i:8986 >/dev/null 2>&1; then
        echo -e "${GREEN}✓ 后端 Gunicorn 启动成功！${NC}"
    else
        echo -e "${RED}✗ 后端启动失败，请查看 backend/backend_output.log 获取错误日志。${NC}"
        exit 1
    fi
fi

# 4. 全系统健康状况验证
echo -e "\n${YELLOW}[4/4] 正在进行服务健康检查...${NC}"
cd "$SCRIPT_DIR"

# 检查后端 API 状态
HEALTH_STATUS=$(curl -s --connect-timeout 3 http://127.0.0.1:8986/api/v1/health | grep -o '"status":"healthy"')

if [ "$HEALTH_STATUS" = '"status":"healthy"' ]; then
    echo -e "${GREEN}✓ 后端健康检查通过！${NC}"
else
    echo -e "${RED}✗ 后端健康检查失败，服务可能处于异常状态。${NC}"
fi

# 检查 Nginx 前端反向代理状态
PROXY_STATUS=$(curl -s --connect-timeout 3 http://127.0.0.1:9096/api/v1/health | grep -o '"status":"healthy"')
if [ "$PROXY_STATUS" = '"status":"healthy"' ]; then
    echo -e "${GREEN}✓ Nginx 反代检查通过！${NC}"
else
    echo -e "${RED}✗ Nginx 前端反向代理检查失败，请检查 Nginx 配置。${NC}"
fi

echo -e "\n${BLUE}=====================================================${NC}"
echo -e "${GREEN}              🎉 启动流程完成！                       ${NC}"
echo -e "${BLUE}=====================================================${NC}"
echo -e "前端/统一访问入口: ${GREEN}http://localhost:9096${NC}"
echo -e "后端 API 健康检查: ${GREEN}http://localhost:8986/api/v1/health${NC}"
echo -e "默认登录账号密码:  ${YELLOW}admin / 123456${NC}"
echo -e "${BLUE}=====================================================${NC}"
