import argparse
import paramiko
import sys
import time

# SSH 远程版：从别的机器上通过 SSH 连到目标服务器执行更新，需要账号密码。
# 如果就在目标服务器本机上跑，用同目录下的 deploy_update.py（不需要账号密码）。
# 自动识别远端是否为 Docker Compose 部署，兼容 Docker 与传统宿主机模式（也可用 --mode docker|host 强制指定）。

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(errors='replace')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(errors='replace')

# ==================== 部署配置区域 ====================
IP = "172.16.14.121"                              # 目标服务器 IP
USER = "tong"                                     # 登录用户名
PASSWORD = "0909"                                 # 登录密码/Sudo密码
REMOTE_DIR = "/media/tong/wddata/project/GitProject/AI-testops/ai-testops"  # 线上实际在跑的代码路径
STATIC_DIR = "/var/www/html/ai-testops"           # 传统宿主机部署时 nginx root 指向这里
BACKEND_PORT = 8986                               # 后端服务端口
FRONTEND_PORT = 9096                              # Docker 前端 Nginx 端口
# ====================================================


def create_ssh_client(ip, user, password):
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    print(f"Connecting to {user}@{ip}...")
    client.connect(ip, username=user, password=password, timeout=10)
    print("Connected successfully!")
    return client


def run_cmd(client, command, password=None):
    print(f"\n[RUN] {command}")
    stdin, stdout, stderr = client.exec_command(command, get_pty=True)

    if password:
        stdin.write(f"{password}\n")
        stdin.flush()

    channel = stdout.channel
    while not channel.exit_status_ready():
        if channel.recv_ready():
            sys.stdout.write(channel.recv(4096).decode('utf-8', errors='ignore'))
            sys.stdout.flush()
        time.sleep(0.1)

    while channel.recv_ready():
        sys.stdout.write(channel.recv(4096).decode('utf-8', errors='ignore'))
        sys.stdout.flush()

    exit_status = channel.recv_exit_status()
    print(f"\nExit code: {exit_status}")
    return exit_status


def must_run(client, step, command, password=None):
    status = run_cmd(client, command, password=password)
    if status != 0:
        print(f"\nError: {step} 失败，中止部署。")
        client.close()
        sys.exit(1)


def detect_remote_compose(client):
    for cmd in ("docker compose", "docker-compose"):
        if run_cmd(client, f"{cmd} version >/dev/null 2>&1") == 0:
            return cmd
    return None


def detect_remote_mode(client, compose_cmd):
    if not compose_cmd:
        return "host"
    check_running = (
        f"cd {REMOTE_DIR} && test -f docker-compose.yml && "
        f"({compose_cmd} ps --services --filter status=running 2>/dev/null | grep -Eq '^(backend|frontend)$' || "
        "docker ps --format '{{.Names}}' 2>/dev/null | grep -Eq '(novadev|ai-testops)-(backend|frontend)')"
    )
    return "docker" if run_cmd(client, check_running) == 0 else "host"


def wait_remote_health(client, port, name, timeout_sec=40):
    print(f"\n=== 等待远端 {name} (:{port}) 健康检查通过 ===")
    check_cmd = (
        f"for i in $(seq 1 {timeout_sec // 2}); do "
        f"if curl -fsS http://127.0.0.1:{port}/api/v1/health; then echo ''; exit 0; fi; "
        "sleep 2; done; exit 1"
    )
    if run_cmd(client, check_cmd) == 0:
        print(f"✔ {name} 健康检查通过")
    else:
        print(f"Warning: {name} 在 {timeout_sec}s 内未返回健康状态，请登录服务器查看日志。")


def update_docker(client, compose_cmd):
    print("\n=== STEP 2 (Docker): 重建并重启远端 backend / ai-worker / frontend 容器 ===")
    must_run(
        client,
        "Docker 镜像构建与容器重启",
        f"cd {REMOTE_DIR} && {compose_cmd} up -d --build --no-deps backend ai-worker frontend",
    )
    run_cmd(client, f"cd {REMOTE_DIR} && {compose_cmd} ps")
    wait_remote_health(client, BACKEND_PORT, "后端 API")
    wait_remote_health(client, FRONTEND_PORT, "前端 Nginx")
    run_cmd(client, f"cd {REMOTE_DIR} && {compose_cmd} exec -T backend alembic current")
    run_cmd(client, "docker image prune -f")


def update_host(client, password):
    print("\n=== STEP 2 (Host): 更新后端依赖与数据库 ===")
    backend_update_cmd = (
        f"cd {REMOTE_DIR}/backend && "
        "source venv/bin/activate && "
        "pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple && "
        "alembic upgrade head"
    )
    must_run(client, "后端依赖/迁移", backend_update_cmd)

    print("\n=== STEP 3 (Host): 重启后端服务 ===")
    svc_name = None
    for cand in ("novadev-backend.service", "ai-testops-backend.service"):
        if run_cmd(client, f"sudo -S -p '' systemctl is-active {cand} >/dev/null 2>&1", password=password) == 0:
            svc_name = cand
            break
    if svc_name:
        print(f"检测到远端 systemd 托管服务 ({svc_name})，使用 systemctl 重启...")
        must_run(client, "重启后端服务", f"sudo -S -p '' systemctl restart {svc_name}", password=password)
    else:
        run_cmd(client, "pkill -f 'gunicorn app\\.(novadev|main):app' || true")
        time.sleep(2)
        restart_cmd = (
            f"cd {REMOTE_DIR}/backend && "
            "source venv/bin/activate && "
            "nohup gunicorn app.novadev:app --name novadev-api "
            "-w 4 -k uvicorn.workers.UvicornWorker "
            f"-b 0.0.0.0:{BACKEND_PORT} --timeout 120 "
            "> backend_output.log 2>&1 &"
        )
        must_run(client, "启动后端", restart_cmd)
    time.sleep(2)

    print("\n=== STEP 4 (Host): 更新前端 ===")
    frontend_update_cmd = (
        f"cd {REMOTE_DIR}/frontend && "
        "npm install --registry=https://registry.npmmirror.com && "
        "npm run build"
    )
    must_run(client, "前端构建", frontend_update_cmd)
    must_run(
        client,
        "同步静态文件",
        f"sudo -S -p '' rsync -a --delete {REMOTE_DIR}/frontend/dist/ {STATIC_DIR}/ && "
        f"sudo -S -p '' chmod -R 755 {STATIC_DIR}",
        password=password,
    )

    print("\n=== STEP 5 (Host): 验证后端健康状态 ===")
    wait_remote_health(client, BACKEND_PORT, "后端 API")


def main():
    parser = argparse.ArgumentParser(description="NovaDev 远程 SSH 一键更新部署脚本（兼容 Docker 与宿主机模式）")
    parser.add_argument(
        "--mode",
        choices=["auto", "docker", "host"],
        default="auto",
        help="部署模式：auto=自动检测（默认），docker=Docker Compose 更新，host=宿主机裸跑更新",
    )
    args = parser.parse_args()

    client = create_ssh_client(IP, USER, PASSWORD)

    print("\n=== STEP 1: 拉取最新代码 ===")
    run_cmd(client, f"test -f {REMOTE_DIR}/backend/.env && cp -p {REMOTE_DIR}/backend/.env {REMOTE_DIR}/backend/.env.deploy_bak || true")
    dirty_check = (
        f"cd {REMOTE_DIR} && "
        "if [ -n \"$(git status --porcelain --untracked-files=no -- . ':!backend/.env' ':!.env')\" ]; then "
        "echo 'ERROR: tracked files have uncommitted changes (除 .env 外), abort'; exit 1; "
        "fi"
    )
    must_run(client, "工作区检查", dirty_check)
    must_run(client, "git pull", f"cd {REMOTE_DIR} && git pull")
    run_cmd(client, f"test ! -f {REMOTE_DIR}/backend/.env && test -f {REMOTE_DIR}/backend/.env.deploy_bak && cp -p {REMOTE_DIR}/backend/.env.deploy_bak {REMOTE_DIR}/backend/.env && echo '✔ 已自动恢复 .env 文件' || true")

    compose_cmd = detect_remote_compose(client)
    mode = args.mode if args.mode != "auto" else detect_remote_mode(client, compose_cmd)
    print(f"\n>>> 远端部署模式: {mode.upper()} (compose={compose_cmd or 'N/A'})")

    if mode == "docker":
        if not compose_cmd:
            print("Error: 指定或检测到 Docker 模式，但远端未找到 docker compose / docker-compose 命令。")
            client.close()
            sys.exit(1)
        update_docker(client, compose_cmd)
    else:
        update_host(client, PASSWORD)

    client.close()
    print("\n=== 更新部署完成 ===")


if __name__ == "__main__":
    main()
