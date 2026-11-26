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
    # 只检查"已跟踪文件"有没有未提交改动：--untracked-files=no 排除未跟踪文件
    # （ui-worker/worker.pid、storage_state.json 这类运行时生成、没被 .gitignore 覆盖到的
    # 文件，不会被 git pull 影响，不该拦）；backend/.env 每台服务器都有专属改动（数据库密码
    # 等），属于正常漂移，用 pathspec 排除掉。注意用 git status 而不是 git diff——仓库
    # .gitattributes 配了 text=auto eol=lf，git diff 计算内容差异时会对每个文本文件做一次
    # 行尾归一化检查，磁盘上只要不是纯 LF 就会打印一堆 "CRLF will be replaced" 警告刷屏
    # （哪怕实际没有内容变化），git status 不会触发这个检查路径，效果一样但没有噪音。
    print("\n=== STEP 1: 拉取最新代码 ===")
    # 拉取前备份 .env，拉取后若被 git 误删则自动恢复
    run_cmd(client, f"test -f {REMOTE_DIR}/backend/.env && cp -p {REMOTE_DIR}/backend/.env {REMOTE_DIR}/backend/.env.deploy_bak || true")
    dirty_check = (
        f"cd {REMOTE_DIR} && "
        "if [ -n \"$(git status --porcelain --untracked-files=no -- . ':!backend/.env')\" ]; then "
        "echo 'ERROR: tracked files have uncommitted changes (除 backend/.env 外), abort'; exit 1; "
        "fi"
    )
    must_run(client, "工作区检查", dirty_check)
    must_run(client, "git pull", f"cd {REMOTE_DIR} && git pull")
    run_cmd(client, f"test ! -f {REMOTE_DIR}/backend/.env && test -f {REMOTE_DIR}/backend/.env.deploy_bak && cp -p {REMOTE_DIR}/backend/.env.deploy_bak {REMOTE_DIR}/backend/.env && echo '✔ 已自动恢复 .env 文件' || true")

    # 2. 更新后端：装依赖 + 数据库迁移
    print("\n=== STEP 2: 更新后端依赖与数据库 ===")
    backend_update_cmd = (
        f"cd {REMOTE_DIR}/backend && "
        "source venv/bin/activate && "
        "pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple && "
        "alembic upgrade head"
    )
    must_run(client, "后端依赖/迁移", backend_update_cmd)

    # 3. 重启后端服务（优先检测 systemd 服务，未配置时使用 nohup 运行）
    print("\n=== STEP 3: 重启后端服务 ===")
    has_systemd = run_cmd(client, f"sudo -S -p '' systemctl is-active ai-testops-backend.service >/dev/null 2>&1", password=PASSWORD) == 0
    if has_systemd:
        print("检测到远端 systemd 托管服务 (ai-testops-backend.service)，使用 systemctl 重启...")
        must_run(client, "重启后端服务", f"sudo -S -p '' systemctl restart ai-testops-backend.service", password=PASSWORD)
    else:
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
    time.sleep(2)

    # 4. 更新前端：装依赖 + 构建 + 同步到 nginx 实际指向的静态目录
    # 注意：仅同步静态文件并设置 755 权限，不碰 Nginx 配置文件，不重启 Nginx，100% 不影响其他服务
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
        f"sudo -S -p '' rsync -a --delete {REMOTE_DIR}/frontend/dist/ {STATIC_DIR}/ && "
        f"sudo -S -p '' chmod -R 755 {STATIC_DIR}",
        password=PASSWORD,
    )

    # 5. 验证
    print("\n=== STEP 5: 验证后端健康状态 ===")
    run_cmd(client, f"curl -s http://127.0.0.1:{BACKEND_PORT}/api/v1/health")

    client.close()
    print("\n=== 更新部署完成 ===")


if __name__ == "__main__":
    main()
