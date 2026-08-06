import paramiko
import sys
import time

# SSH 远程版：从别的机器上通过 SSH 连到目标服务器执行更新，需要账号密码。
# 如果就在目标服务器本机上跑，用同目录下的 deploy_update.py（不需要账号密码）。

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(errors='replace')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(errors='replace')

# ==================== 部署配置区域 ====================
IP = "172.16.14.121"                              # tong-PC
USER = "tong"                                     # 登录用户名
PASSWORD = "0909"                                 # 登录密码/Sudo密码
REMOTE_DIR = "/media/tong/wddata/project/GitProject/AI-testops/ai-testops"  # 线上实际在跑的代码路径
STATIC_DIR = "/var/www/html/ai-testops"           # nginx root 指向这里，不是 frontend/dist 本身
BACKEND_PORT = 8986                               # 后端服务端口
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


def main():
    client = create_ssh_client(IP, USER, PASSWORD)

    # 1. 拉取最新代码
    # backend/.env 是被 git 追踪的文件，每台服务器上都有本地专属改动（数据库密码等），
    # 属于正常漂移，脏检查要排除它，否则每次都会被误判为"工作区不干净"而中止
    print("\n=== STEP 1: 拉取最新代码 ===")
    dirty_check = (
        f"cd {REMOTE_DIR} && "
        "if [ -n \"$(git status --porcelain -- . ':!backend/.env')\" ]; then "
        "echo 'ERROR: working tree not clean (除 backend/.env 外), abort'; exit 1; "
        "fi"
    )
    must_run(client, "工作区检查", dirty_check)
    must_run(client, "git pull", f"cd {REMOTE_DIR} && git pull")

    # 2. 更新后端：装依赖 + 数据库迁移
    print("\n=== STEP 2: 更新后端依赖与数据库 ===")
    backend_update_cmd = (
        f"cd {REMOTE_DIR}/backend && "
        "source venv/bin/activate && "
        "pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple && "
        "alembic upgrade head"
    )
    must_run(client, "后端依赖/迁移", backend_update_cmd)

    # 3. 重启后端（没有 systemd 服务，实际就是 nohup 起一个 gunicorn 丢后台）
    print("\n=== STEP 3: 重启后端服务 ===")
    run_cmd(client, "pkill -f 'gunicorn app.main:app' || true")
    time.sleep(2)
    restart_cmd = (
        f"cd {REMOTE_DIR}/backend && "
        "source venv/bin/activate && "
        "nohup gunicorn app.main:app "
        "-w 4 -k uvicorn.workers.UvicornWorker "
        f"-b 0.0.0.0:{BACKEND_PORT} --timeout 120 "
        "> backend_output.log 2>&1 &"
    )
    must_run(client, "启动后端", restart_cmd)
    time.sleep(3)

    # 4. 更新前端：装依赖 + 构建 + 同步到 nginx 实际指向的静态目录
    # nginx root 是 /var/www/html/ai-testops，不是 frontend/dist 本身，build 完必须 rsync 过去才生效
    print("\n=== STEP 4: 更新前端 ===")
    frontend_update_cmd = (
        f"cd {REMOTE_DIR}/frontend && "
        "npm install --registry=https://registry.npmmirror.com && "
        "npm run build"
    )
    must_run(client, "前端构建", frontend_update_cmd)
    must_run(
        client,
        "同步静态文件",
        f"sudo -S -p '' rsync -a --delete {REMOTE_DIR}/frontend/dist/ {STATIC_DIR}/",
        password=PASSWORD,
    )

    # 5. 验证
    print("\n=== STEP 5: 验证后端健康状态 ===")
    run_cmd(client, f"curl -s http://127.0.0.1:{BACKEND_PORT}/api/v1/health")

    client.close()
    print("\n=== 更新部署完成 ===")


if __name__ == "__main__":
    main()
