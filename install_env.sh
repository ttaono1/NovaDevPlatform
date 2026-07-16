#!/bin/bash

# 脚本：Ubuntu 20.04+ / Debian 11+ 开发者与生产环境一键安装
# 包含：Docker, Node.js 18, Python 3.12, Nginx

set -e

# ================= 配置区 =================
# 是否使用国内镜像源（阿里云/清华大学/中科大），能极大提升国内虚拟机的下载速度和成功率
USE_MIRROR=true
# ==========================================

echo "--- 1. 更新系统软件包 ---"
sudo apt update
sudo apt install -y ca-certificates curl gnupg lsb-release build-essential git software-properties-common

# 自动检测系统类型和代号
if [ -f /etc/os-release ]; then
    . /etc/os-release
    OS_ID=$ID
    CODENAME=${UBUNTU_CODENAME:-$VERSION_CODENAME}
    
    # 显式映射常见衍生版到主流发行版
    if [ "$OS_ID" = "deepin" ]; then
        OS_ID="debian"
        CODENAME="bookworm"  # Deepin 23/25 (crimson) 基于 Debian 12 (bookworm)
    elif [ "$OS_ID" = "uos" ]; then
        OS_ID="debian"
        CODENAME="bullseye"
    fi
    
    # 处理 Debian/Ubuntu 衍生版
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

# 如果还是获取不到代号，尝试用 lsb_release
if [ -z "$CODENAME" ]; then
    if command -v lsb_release >/dev/null 2>&1; then
        CODENAME=$(lsb_release -cs)
    else
        CODENAME="focal"
    fi
fi

echo "系统检测结果：OS=$OS_ID, Codename=$CODENAME"

echo "--- 2. 安装 Docker & Docker Compose ---"
sudo mkdir -p /etc/apt/keyrings

# 确定 Docker 的 GPG 和 Repository 地址
if [ "$USE_MIRROR" = "true" ]; then
    DOCKER_GPG_URL="https://mirrors.aliyun.com/docker-ce/linux/$OS_ID/gpg"
    DOCKER_REPO_URL="https://mirrors.aliyun.com/docker-ce/linux/$OS_ID"
    echo "使用阿里云 Docker 镜像源..."
else
    DOCKER_GPG_URL="https://download.docker.com/linux/$OS_ID/gpg"
    DOCKER_REPO_URL="https://download.docker.com/linux/$OS_ID"
    echo "使用 Docker 官方源..."
fi

# 下载并导入 Docker GPG 密钥
curl -fsSL "$DOCKER_GPG_URL" | sudo gpg --dearmor --yes -o /etc/apt/keyrings/docker.gpg

# 添加 Apt 软件源
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] $DOCKER_REPO_URL $CODENAME stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null

sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin

# 免 sudo 执行 docker (需重启会话生效)
sudo usermod -aG docker $USER || true

if [ "$USE_MIRROR" = "true" ]; then
    echo "--- 配置 Docker 国内镜像源加速 ---"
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

echo "--- 3. 安装 Node.js 18 (通过二进制包极速安装) ---"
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

echo "验证 Node.js 接口..."
node -v
npm -v

echo "--- 4. 安装 Python 3.12 (通过 PPA 快速安全安装) ---"
if [ "$OS_ID" = "ubuntu" ]; then
    # deadsnakes PPA 仅支持 Ubuntu
    sudo add-apt-repository ppa:deadsnakes/ppa -y
    if [ "$USE_MIRROR" = "true" ]; then
        # 将 deadsnakes ppa 替换为中科大 Launchpad 代理源以加速下载
        sudo sed -i 's/ppa.launchpadcontent.net/launchpad.proxy.ustclug.org/g' /etc/apt/sources.list.d/deadsnakes-ubuntu-ppa-*.list
    fi
    sudo apt update
    sudo apt install -y python3.12 python3.12-venv python3.12-dev
else
    # Debian 等系统没有 PPA，直接尝试从官方源安装或提示编译
    echo "当前系统为 Debian，正在尝试直接从标准源安装 python3.12..."
    sudo apt update
    sudo apt install -y python3.12 python3.12-venv python3.12-dev || {
        echo "警告：在 Debian 上直接安装 python3.12 失败。"
        echo "如果您的 Debian 版本较旧，建议通过源码编译或升级系统以获取 Python 3.12。"
    }
fi

# 检查是否安装成功
if command -v python3.12 >/dev/null 2>&1; then
    python3.12 --version
fi

echo "--- 5. 安装 Nginx ---"
sudo apt install -y nginx
sudo systemctl enable nginx
sudo systemctl start nginx

echo "--- 安装完成！ ---"
echo "Node 版本: $(node -v 2>/dev/null || echo '未安装')"
echo "Docker 版本: $(docker --version 2>/dev/null || echo '未安装')"
if command -v python3.12 >/dev/null 2>&1; then
    echo "Python 版本: $(python3.12 --version)"
else
    echo "Python 版本: 未安装"
fi
echo "Nginx 状态: $(systemctl is-active nginx 2>/dev/null || echo '未运行')"
echo "--------------------------------------"
echo "提示：请运行 'source ~/.bashrc' 或重新连接 SSH 以激活 Docker 用户组权限。"
echo "创建 Python 虚拟环境推荐命令：python3.12 -m venv venv"