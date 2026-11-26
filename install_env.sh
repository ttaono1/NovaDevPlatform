#!/bin/bash

# 脚本：Ubuntu 20.04+ / Debian 11+ 开发者与生产环境一键安装
# 包含：Docker, Node.js 18, Python 3.12, Nginx
# 提示：本脚本内置安全防御机制，若检测到已有环境会自动跳过，严禁无脑 apt update 破坏服务器已有服务。

set -e

# ================= 配置区 =================
USE_MIRROR=true
FORCE_INSTALL=${FORCE_INSTALL:-false}
# ==========================================

# ================= 全局安全检查：已就绪工具检测 =================
if [ "$(uname -s)" != "Linux" ]; then
    echo "=========================================================="
    echo "✔ 当前系统非 Linux ($(uname -s))，本脚本仅用于 Ubuntu/Debian 目标服务器。"
    echo "✔ 安全保护策略生效：跳过全部底层安装与系统操作。"
    echo "=========================================================="
    exit 0
fi

has_tool() {
    local t=$1
    if [ "$t" = "nginx" ]; then
        command -v nginx >/dev/null 2>&1 || [ -f /usr/sbin/nginx ] || [ -f /usr/local/bin/nginx ]
    elif [ "$t" = "gnupg" ]; then
        command -v gpg >/dev/null 2>&1 || command -v gnupg >/dev/null 2>&1
    else
        command -v "$t" >/dev/null 2>&1
    fi
}

ALL_EXIST=true
for tool in docker node npm python3 nginx; do
    if ! has_tool "$tool"; then
        ALL_EXIST=false
    fi
done

if [ "$ALL_EXIST" = "true" ] && [ "$FORCE_INSTALL" != "true" ]; then
    echo "=========================================================="
    echo "✔ 系统检测到基础依赖环境已全部安装完毕："
    echo "  - Docker:  $(docker --version 2>/dev/null || echo '已就绪')"
    echo "  - Node.js: $(node -v 2>/dev/null || echo '已就绪')"
    echo "  - Python:  $(python3 --version 2>/dev/null || echo '已就绪')"
    echo "  - Nginx:   $(nginx -v 2>&1 | head -n 1 2>/dev/null || /usr/sbin/nginx -v 2>&1 | head -n 1 || echo '已就绪')"
    echo "✔ 安全保护策略生效：跳过所有底层安装与 apt update，避免影响现有服务与容器。"
    echo "=========================================================="
    exit 0
fi

echo "--- 1. 检查基础系统依赖 ---"
# 如果基础工具已存在，禁止直接执行全局 apt update
NEED_BASE=false
for base_pkg in curl gnupg git; do
    if ! has_tool "$base_pkg"; then
        NEED_BASE=true
    fi
done

if [ "$NEED_BASE" = "true" ] && [ "$FORCE_INSTALL" = "true" ]; then
    echo "系统缺少基础网络或版本工具，执行定向安装..."
    sudo apt update
    sudo apt install -y ca-certificates curl gnupg lsb-release build-essential git software-properties-common
else
    echo "✔ 基础系统工具检测完毕，跳过 apt update。"
fi

# 自动检测系统类型和代号
if [ -f /etc/os-release ]; then
    . /etc/os-release
    OS_ID=$ID
    CODENAME=${UBUNTU_CODENAME:-$VERSION_CODENAME}
    
    if [ "$OS_ID" = "deepin" ]; then
        OS_ID="debian"
        CODENAME="bookworm"
    elif [ "$OS_ID" = "uos" ]; then
        OS_ID="debian"
        CODENAME="bullseye"
    fi
    
    if [ "$OS_ID" != "ubuntu" ] && [ "$OS_ID" != "debian" ]; then
        if [ -n "$ID_LIKE" ]; then
            for like in $ID_LIKE; do
                if [ "$like" = "ubuntu" ] || [ "$like" = "debian" ]; then
                    OS_ID=$like
                    break
                fi
            done
        fi
    fi
else
    OS_ID="ubuntu"
    CODENAME="focal"
fi

if [ -z "$CODENAME" ]; then
    if command -v lsb_release >/dev/null 2>&1; then
        CODENAME=$(lsb_release -cs)
    else
        CODENAME="focal"
    fi
fi

echo "系统检测结果：OS=$OS_ID, Codename=$CODENAME"

echo "--- 2. 安装/检查 Docker & Docker Compose ---"
if command -v docker >/dev/null 2>&1 && [ "$FORCE_INSTALL" != "true" ]; then
    echo "✔ Docker 已安装 ($(docker --version))，跳过安装与重启，严禁覆盖现有配置与中断正在运行的容器。"
else
    sudo mkdir -p /etc/apt/keyrings
    if [ "$USE_MIRROR" = "true" ]; then
        DOCKER_GPG_URL="https://mirrors.aliyun.com/docker-ce/linux/$OS_ID/gpg"
        DOCKER_REPO_URL="https://mirrors.aliyun.com/docker-ce/linux/$OS_ID"
        echo "使用阿里云 Docker 镜像源..."
    else
        DOCKER_GPG_URL="https://download.docker.com/linux/$OS_ID/gpg"
        DOCKER_REPO_URL="https://download.docker.com/linux/$OS_ID"
        echo "使用 Docker 官方源..."
    fi

    curl -fsSL "$DOCKER_GPG_URL" | sudo gpg --dearmor --yes -o /etc/apt/keyrings/docker.gpg
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] $DOCKER_REPO_URL $CODENAME stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null

    sudo apt update
    sudo apt install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
    sudo usermod -aG docker $USER || true

    if [ "$USE_MIRROR" = "true" ] && [ ! -f /etc/docker/daemon.json ]; then
        echo "--- 初始化 Docker 国内镜像源加速 ---"
        sudo mkdir -p /etc/docker
        sudo tee /etc/docker/daemon.json <<-'EOF'
{
  "registry-mirrors": [
    "https://docker.m.daocloud.io",
    "https://dockerpull.cn",
    "https://docker.1panel.live",
    "https://hub.rat.dev"
  ]
}
EOF
        sudo systemctl daemon-reload
        sudo systemctl restart docker
    fi
fi

echo "--- 3. 安装/检查 Node.js 18 ---"
if command -v node >/dev/null 2>&1 && command -v npm >/dev/null 2>&1 && [ "$FORCE_INSTALL" != "true" ]; then
    echo "✔ Node.js 与 npm 已安装 ($(node -v), npm $(npm -v))，跳过安装。"
else
    NODE_VER="v18.20.2"
    ARCH="x64"
    if [ "$(uname -m)" = "aarch64" ]; then
        ARCH="arm64"
    fi

    if [ "$USE_MIRROR" = "true" ]; then
        NODE_URL="https://npmmirror.com/mirrors/node/$NODE_VER/node-$NODE_VER-linux-$ARCH.tar.xz"
        echo "使用 npmmirror 镜像源下载 Node.js..."
    else
        NODE_URL="https://nodejs.org/dist/$NODE_VER/node-$NODE_VER-linux-$ARCH.tar.xz"
        echo "使用 Node.js 官方源下载..."
    fi

    echo "正在下载 Node.js: $NODE_URL"
    curl -fsSL "$NODE_URL" -o /tmp/node.tar.xz
    echo "正在解压并安装 Node.js 到 /usr/local..."
    sudo tar -xJf /tmp/node.tar.xz -C /usr/local --strip-components=1
    rm -f /tmp/node.tar.xz
    echo "验证 Node.js 版本: $(node -v)"
fi

echo "--- 4. 安装/检查 Python 3.12 ---"
if (command -v python3.12 >/dev/null 2>&1 || (command -v python3 >/dev/null 2>&1 && python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)')) && [ "$FORCE_INSTALL" != "true" ]; then
    echo "✔ Python 环境已就绪 ($(python3 --version))，跳过安装，禁止执行 apt update。"
else
    if [ "$OS_ID" = "ubuntu" ]; then
        sudo add-apt-repository ppa:deadsnakes/ppa -y
        if [ "$USE_MIRROR" = "true" ]; then
            sudo sed -i 's/ppa.launchpadcontent.net/launchpad.proxy.ustclug.org/g' /etc/apt/sources.list.d/deadsnakes-ubuntu-ppa-*.list
        fi
        sudo apt update
        sudo apt install -y python3.12 python3.12-venv python3.12-dev
    else
        echo "当前系统为 Debian，正在尝试从标准源安装 python3.12..."
        sudo apt update
        sudo apt install -y python3.12 python3.12-venv python3.12-dev || {
            echo "警告：在 Debian 上直接安装 python3.12 失败，请手动编译或配置。"
        }
    fi
fi

echo "--- 5. 安装/检查 Nginx ---"
if command -v nginx >/dev/null 2>&1 && [ "$FORCE_INSTALL" != "true" ]; then
    echo "✔ Nginx 已安装 ($(nginx -v 2>&1 | head -n 1))，跳过安装。"
else
    sudo apt install -y nginx
    sudo systemctl enable nginx
    sudo systemctl start nginx
fi

echo "--- 环境检查完成！ ---"
echo "Node 版本:   $(node -v 2>/dev/null || echo '未安装')"
echo "Docker 版本: $(docker --version 2>/dev/null || echo '未安装')"
echo "Python 版本: $(python3 --version 2>/dev/null || echo '未安装')"
echo "Nginx 状态:  $(systemctl is-active nginx 2>/dev/null || echo '未运行')"
echo "--------------------------------------"
