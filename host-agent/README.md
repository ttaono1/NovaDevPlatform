# NovaDev Host Agent 部署与运维指南

`novadev-host-agent` 是运行在 Linux 执行服务器上的轻量级 Python 守护进程，通过 **反向 WebSocket 长连接** 接入 NovaDev 平台（无需目标机开放 SSH 端口或托管 SSH 密码），为 **Web 终端 / 文件空间 / Claude 会话台** 提供操作系统级多用户隔离执行环境。

---

## 一、快速接入步骤

1. 在 NovaDev 平台注册服务器获取一次性令牌 `tpagent_...`：
   - **全局共享服务器 / 指定归属人的个人服务器**：`统一配置中心 → 执行服务器管理 → 注册新执行服务器`
   - **成员个人专属服务器**：`AI 工作台 → 我的服务器 → 添加个人服务器`
2. 在目标 Linux 机器（Ubuntu 22.04+ / Debian 12+ / CentOS Stream 9）使用 `root` / `sudo` 执行平台生成的一键安装命令；
   - 如使用离线安装包，请将 `install_novadev_host_agent.sh` 与 `novadev-host-agent.tar.gz` 放在同一目录后执行：
     ```bash
     sudo LOCAL_PACKAGE="./novadev-host-agent.tar.gz" \
       MASTER_WS_URL="ws://<平台地址>:9096/api/v1/ai-platform/host/connect" \
       AGENT_TOKEN="tpagent_你的令牌" \
       bash install_novadev_host_agent.sh
     ```
3. 等待 3~5 秒刷新平台页面，状态变为绿色 **「在线」** 即可使用。

---

## 二、运维预置环境建议（初始化宿主机推荐）

平台采用 **「共享系统只读底座 + 个人 `0700` 目录独立虚拟环境」** 的隔离模型：

### 1. 建议运维一次性预装的公共只读基础工具
```bash
# Ubuntu / Debian（CentOS/Rocky 请使用 dnf）
sudo apt-get update && sudo apt-get install -y \
  python3 python3-venv python3-pip git tmux curl jq ripgrep openssh-client sshpass android-tools-adb

# Node.js 20+ 与 Claude Code CLI（全局只读供全员调用）
npm install -g @anthropic-ai/claude-code --registry=https://registry.npmmirror.com

# 可选：全局预装 uv（用户可在个人目录免 root 极速创建任意 Python 版本的虚拟环境）
curl -LsSf https://astral.sh/uv/install.sh | sudo env UV_INSTALL_DIR="/usr/local/bin" sh
```

### 2. 多用户目录与 Python/Node 环境隔离规范
* **自动建号与 `0700` 隔离**：用户（含全局机全员及个人机被授权的协作成员）首次访问在线服务器时，Agent 自动创建独立非 root Linux 账号 `ai_<username>` 及 `0700` 个人主目录（默认 `/archive/home/ai_<username>`），并自动写入指向平台网关的 `~/.claude/settings.json` 与 `~/.claude.json`。
* **依赖隔离原则**：普通用户无系统 `/usr`、`/etc`、`/opt` 写权限，**不会互相污染全局环境**；个人业务依赖统一在自己目录内通过 `python3 -m venv .venv`、`uv venv` 或 `miniconda` 独立维护。
* **磁盘挂载建议**：生产/多人共享服务器建议将 `/archive/home` 挂载到独立大容量数据盘，防止个人代码和虚拟环境写满系统根分区。

---

## 三、常用运维与排障命令

```bash
# 查看服务状态
systemctl status novadev-host-agent

# 实时查看连接与执行日志
journalctl -u novadev-host-agent -f

# 查看或修改接入配置（修改后需 restart）
cat /etc/novadev-host-agent/agent.env
systemctl restart novadev-host-agent
```
