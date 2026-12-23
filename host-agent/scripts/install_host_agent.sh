#!/usr/bin/env bash
set -euo pipefail

# NovaDev 独立 Python Host Agent 一键检测与安装脚本（Ubuntu 22.04+ / Debian 12+ / CentOS Stream 9）

INSTALL_DIR="/opt/novadev-host-agent"
ENV_DIR="/etc/novadev-host-agent"
SCRIPT_DIR="$(cd "$(dirname "$0")/.." && pwd)"

echo "=== 1. 前置环境基线检测与预置安装 ==="
if ! command -v tmux >/dev/null 2>&1; then
  echo "📦 未检测到 tmux，正在自动安装..."
  if command -v apt-get >/dev/null 2>&1; then
    DEBIAN_FRONTEND=noninteractive apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq tmux
  elif command -v dnf >/dev/null 2>&1; then
    dnf install -y -q tmux
  fi
fi

for cmd in python3 tmux git; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "❌ 缺少必需命令: $cmd，请先安装"
    exit 1
  fi
done

PY_VER=$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
GIT_VER=$(git --version | awk '{print $3}')
echo "✅ Python: $PY_VER | Git: $GIT_VER | tmux: $(tmux -V)"

if ! command -v claude >/dev/null 2>&1; then
  if command -v npm >/dev/null 2>&1; then
    echo "📦 未检测到 claude CLI，正在通过 npmmirror 全局预置安装 @anthropic-ai/claude-code..."
    npm install -g @anthropic-ai/claude-code --registry="${NPM_REGISTRY:-https://registry.npmmirror.com}"
  else
    echo "⚠️ 未检测到 npm 与 claude CLI（如需Claude 会话台/终端 AI CLI 能力，请安装 Node.js 20+ 后执行 npm i -g @anthropic-ai/claude-code）"
  fi
fi

if command -v claude >/dev/null 2>&1; then
  echo "✅ Claude CLI: $(claude --version 2>/dev/null | head -n 1)"
fi

echo "=== 2. 安装 Host Agent 至 $INSTALL_DIR ==="
mkdir -p "$INSTALL_DIR" "$ENV_DIR" /archive/home /var/lib/novadev-agent-claude /var/lib/novadev-agent/journals
cp -r "$SCRIPT_DIR/host_agent" "$SCRIPT_DIR/pyproject.toml" "$INSTALL_DIR/"

python3 -m venv "$INSTALL_DIR/.venv"
"$INSTALL_DIR/.venv/bin/pip" install --upgrade pip -q
"$INSTALL_DIR/.venv/bin/pip" install -e "$INSTALL_DIR" -q

if [ ! -f "$ENV_DIR/agent.env" ]; then
  cp "$SCRIPT_DIR/agent.env.example" "$ENV_DIR/agent.env"
  chmod 600 "$ENV_DIR/agent.env"
  echo "📝 已生成配置模板: $ENV_DIR/agent.env，请填入 NOVADEV_MASTER_WS_URL 与 NOVADEV_AGENT_TOKEN"
fi

echo "=== 3. 注册 systemd 服务 ==="
cp "$SCRIPT_DIR/scripts/novadev-host-agent.service" /etc/systemd/system/novadev-host-agent.service
systemctl daemon-reload
systemctl enable novadev-host-agent.service
echo "✅ 安装完成！编辑 $ENV_DIR/agent.env 后执行: systemctl restart novadev-host-agent"
