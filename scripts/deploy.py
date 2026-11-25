import getpass
import os
import sys
import time
import urllib.parse
import paramiko

# Ensure system stdout/stderr doesn't crash on Windows GBK console when printing Unicode spinner/emojis
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(errors='replace')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(errors='replace')

# ==================== 部署配置区域 ====================
DEFAULT_IP = os.environ.get("DEPLOY_IP", "172.16.14.123")      # 默认目标服务器 IP
DEFAULT_USER = os.environ.get("DEPLOY_USER", "tong")           # 默认登录用户名
REMOTE_DIR = os.environ.get("DEPLOY_REMOTE_DIR", "/home/tong/project/AI-TestOps")   # 虚拟机部署的目标路径
STATIC_DIR = "/var/www/html/ai-testops"                        # nginx 实际托管的前端静态目录
NGINX_PORT = 9096                                              # 前端访问端口
BACKEND_PORT = 8986                                            # 后端服务端口 (Gunicorn 监听端口)
GIT_REPO_URL = os.environ.get("GIT_REPO_URL", "https://git.ugeecloud.com/default/testing/ai-testops.git")
GIT_BRANCH = os.environ.get("GIT_BRANCH", "tongtao")           # 部署分支
# ====================================================

# 脚本放在 scripts/ 下，install_env.sh 在仓库根目录，要往上一级找
CURRENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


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


def must_run(client, step, command, password=None, retries=1):
    for attempt in range(1, retries + 1):
        status = run_cmd(client, command, password=password)
        if status == 0:
            return
        if attempt < retries:
            print(f"{step} 第 {attempt} 次失败，5 秒后重试...")
            time.sleep(5)
    print(f"\nError: {step} 失败，中止部署。")
    client.close()
    sys.exit(1)


def upload_file(client, local_path, remote_dir, remote_name=None):
    sftp = client.open_sftp()
    try:
        sftp.stat(remote_dir)
    except FileNotFoundError:
        print(f"Creating remote directory: {remote_dir}")
        parts = remote_dir.split('/')
        current = ""
        for part in parts:
            if not part:
                continue
            current += "/" + part
            try:
                sftp.stat(current)
            except FileNotFoundError:
                sftp.mkdir(current)

    remote_path = f"{remote_dir}/{remote_name or os.path.basename(local_path)}"
    print(f"Uploading {local_path} -> {remote_path}")
    sftp.put(local_path, remote_path)
    sftp.close()


def main():
    print("=" * 60)
    print("           AI-TestOps 远程自动化部署")
    print("=" * 60)

    # 1. 目标服务器连接凭据（支持环境变量或交互式输入，代码中不保留明文密码）
    ip = os.environ.get("DEPLOY_IP")
    if not ip:
        input_ip = input(f"请输入目标服务器 IP [默认: {DEFAULT_IP}]: ").strip()
        ip = input_ip if input_ip else DEFAULT_IP

    user = os.environ.get("DEPLOY_USER")
    if not user:
        input_user = input(f"请输入服务器登录用户名 [默认: {DEFAULT_USER}]: ").strip()
        user = input_user if input_user else DEFAULT_USER

    password = os.environ.get("DEPLOY_PASSWORD")
    if not password:
        password = getpass.getpass(f"请输入用户 '{user}' 的登录/Sudo密码 (输入不回显): ")
    if not password:
        print("错误: 密码不能为空，部署中止。")
        sys.exit(1)

    # 2. Git 仓库拉取鉴权配置（若远程机器需要 Git 账号密码）
    repo_url_with_auth = GIT_REPO_URL
    git_user = os.environ.get("GIT_USER")
    git_password = os.environ.get("GIT_PASSWORD")
    if not git_user and "http" in GIT_REPO_URL and "@" not in GIT_REPO_URL:
        need_git_auth = input("\n远程拉取 Git 仓库是否需要输入 Git 账号密码? (y/N) [默认: N]: ").strip().lower()
        if need_git_auth in ("y", "yes"):
            git_user = input("请输入 Git 用户名/账号: ").strip()
            git_password = getpass.getpass("请输入 Git 密码/访问令牌 (输入不回显): ").strip()

    if git_user and git_password:
        enc_user = urllib.parse.quote(git_user, safe='')
        enc_pass = urllib.parse.quote(git_password, safe='')
        if "://" in GIT_REPO_URL:
            protocol, rest = GIT_REPO_URL.split("://", 1)
            repo_url_with_auth = f"{protocol}://{enc_user}:{enc_pass}@{rest}"

    client = create_ssh_client(ip, user, password)

    # 1. 上传 install_env.sh（此时机器上还没有代码，git 也可能没装，所以这一步只能靠 sftp 直传单个脚本）
    print("\n=== STEP 1: 上传 install_env.sh ===")
    upload_file(client, os.path.join(CURRENT_DIR, "install_env.sh"), REMOTE_DIR)

    # 2. 运行 install_env.sh，装好 Docker / Node / Python 3.12 / Nginx / git
    print("\n=== STEP 2: 运行 install_env.sh（初始化系统环境）===")
    must_run(client, "转换换行符", f"sed -i 's/\\r$//' {REMOTE_DIR}/install_env.sh")
    must_run(client, "赋予执行权限", f"chmod +x {REMOTE_DIR}/install_env.sh")
    must_run(
        client,
        "install_env.sh",
        f"sudo -S -p '' bash -c 'cd {REMOTE_DIR} && ./install_env.sh'",
        password=password,
    )

    # 3. 拉取代码：目录不存在/不是 git 仓库就 clone，已经是 git 仓库就 pull（脚本可重复执行）
    print("\n=== STEP 3: 拉取源代码 ===")
    pull_code_cmd = (
        f"if [ -d {REMOTE_DIR}/.git ]; then "
        f"cd {REMOTE_DIR} && git checkout {GIT_BRANCH} && git pull; "
        f"else "
        f"rm -rf {REMOTE_DIR} && git clone -b {GIT_BRANCH} {repo_url_with_auth} {REMOTE_DIR}; "
        f"fi"
    )
    must_run(client, "拉取代码", pull_code_cmd)

    # 4. 启动 Docker Compose 中间件（PostgreSQL / Redis / MinIO / EMQX，代码里带的 docker-compose.yml）
    print("\n=== STEP 4: 启动 Docker Compose 中间件 ===")
    must_run(
        client,
        "docker compose up -d",
        f"sudo -S -p '' bash -c 'cd {REMOTE_DIR} && docker compose up -d'",
        password=password,
        retries=3,
    )
    print("Waiting 8 seconds for database service to initialize...")
    time.sleep(8)

    # 5. 后端虚拟环境 + 依赖
    print("\n=== STEP 5: 设置后端虚拟环境 ===")
    setup_backend_cmd = (
        f"cd {REMOTE_DIR}/backend && "
        "python3.12 -m venv venv && "
        "source venv/bin/activate && "
        "pip install --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple && "
        "pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple && "
        "PLAYWRIGHT_DOWNLOAD_HOST=https://npmmirror.com/mirrors/playwright/ playwright install chromium"
    )
    must_run(client, "后端依赖安装", setup_backend_cmd)

    # 6. 初始化配置和数据库（全新库，见 DEPLOY.md 第 5.3/9 节：repair_schema.py 在全新库上是安全的）
    print("\n=== STEP 6: 初始化数据库 ===")
    must_run(client, "生成 .env", f"cd {REMOTE_DIR}/backend && cp -n .env.example .env")
    init_db_cmd = (
        f"cd {REMOTE_DIR}/backend && "
        "source venv/bin/activate && "
        "alembic upgrade head && "
        "python safe_init_db.py && "
        "python repair_schema.py && "
        "python seed_permissions.py && "
        "python seed_defaults.py && "
        # 唯一权威来源的提示词种子（25 个系统提示词），漏了这一步等于大半 AI 功能没有默认提示词可用
        "python seed_all_prompts.py && "
        "python setup_admin.py"
    )
    must_run(client, "数据库初始化", init_db_cmd)

    # 7. 用 systemd 托管后端（新机器上从零建立，跟当前线上那台"裸 nohup"跑法不是一回事，
    #    systemd 有自动重启、开机自启、journalctl 查日志，是更稳的做法）
    print("\n=== STEP 7: 用 systemd 启动后端 ===")
    service_content = f"""[Unit]
Description=AI-TestOps Backend Service
After=network.target

[Service]
User={user}
WorkingDirectory={REMOTE_DIR}/backend
ExecStart={REMOTE_DIR}/backend/venv/bin/gunicorn app.main:app -w 4 -k uvicorn.workers.UvicornWorker -b 127.0.0.1:{BACKEND_PORT} --timeout 120
Restart=always

[Install]
WantedBy=multi-user.target
"""
    sftp = client.open_sftp()
    service_path = f"{REMOTE_DIR}/ai-testops-backend.service"
    print(f"Uploading systemd service file to {service_path}")
    with sftp.file(service_path, "w") as f:
        f.write(service_content)
    sftp.close()

    systemd_cmd = (
        'pkill -f "[g]unicorn" || true; '
        f"sudo -S -p '' cp {REMOTE_DIR}/ai-testops-backend.service /etc/systemd/system/ai-testops-backend.service && "
        "sudo -S -p '' systemctl daemon-reload && "
        "sudo -S -p '' systemctl enable ai-testops-backend.service && "
        "sudo -S -p '' systemctl restart ai-testops-backend.service"
    )
    must_run(client, "启动后端 systemd 服务", systemd_cmd, password=password)

    # 8. 构建前端，并同步到 nginx 实际托管的静态目录（不是让 nginx 直接指向 frontend/dist）
    print("\n=== STEP 8: 构建并部署前端 ===")
    build_frontend_cmd = (
        f"cd {REMOTE_DIR}/frontend && "
        "npm install --registry=https://registry.npmmirror.com && "
        "npm run build"
    )
    must_run(client, "前端构建", build_frontend_cmd)
    must_run(
        client,
        "同步静态文件",
        f"sudo -S -p '' mkdir -p {STATIC_DIR} && "
        f"sudo -S -p '' rsync -a --delete {REMOTE_DIR}/frontend/dist/ {STATIC_DIR}/",
        password=password,
    )

    # 9. 配置并重启 Nginx
    print("\n=== STEP 9: 配置 Nginx ===")
    nginx_config_content = """server {
    listen %d;
    server_name _;

    # 1. 静态单页面应用前端托管
    location / {
        root %s;
        index index.html;
        try_files $uri $uri/ /index.html;

        # 禁用 HTML 缓存，保证版本更新后刷新立即生效
        if ($request_uri ~* .*(?:htm|html)$) {
            add_header Cache-Control "no-cache, no-store, must-revalidate, proxy-revalidate, max-age=0";
        }
    }

    # 2. 后端 API 反向代理
    location /api/ {
        proxy_pass http://127.0.0.1:%d;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        # AI 解析等慢接口耗时可能超过 Nginx 默认 60s，放宽到 180s
        proxy_read_timeout 180s;
        proxy_send_timeout 180s;
        # 专项测试的 ASR 压测要上传真实录音文件，Nginx 默认 client_max_body_size 只有 1m，
        # 不配这行会 413（之前踩过这个坑，见 DEPLOY.md 第 7 节）
        client_max_body_size 200m;
    }

    # 3. 缺陷附件媒体文件代理（图片、视频等）
    location /media/ {
        proxy_pass http://127.0.0.1:%d;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 300s;
        proxy_send_timeout 300s;
        client_max_body_size 600m;
    }

    # 4. UI 测试截图静态文件代理
    location /static/ {
        proxy_pass http://127.0.0.1:%d;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }

    # 5. 实时消息通知 WebSocket 反向代理
    location /ws {
        proxy_pass http://127.0.0.1:%d;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "Upgrade";
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
""" % (NGINX_PORT, STATIC_DIR, BACKEND_PORT, BACKEND_PORT, BACKEND_PORT, BACKEND_PORT)

    sftp = client.open_sftp()
    nginx_config_path = f"{REMOTE_DIR}/nginx_config"
    print(f"Uploading Nginx config to {nginx_config_path}")
    with sftp.file(nginx_config_path, "w") as f:
        f.write(nginx_config_content)
    sftp.close()

    nginx_setup_cmd = (
        f"sudo -S -p '' bash -c '"
        f"cp {REMOTE_DIR}/nginx_config /etc/nginx/sites-available/ai-testops && "
        "rm -f /etc/nginx/sites-enabled/default && "
        "ln -sf /etc/nginx/sites-available/ai-testops /etc/nginx/sites-enabled/ && "
        "nginx -t && "
        "systemctl restart nginx'"
    )
    must_run(client, "Nginx 配置", nginx_setup_cmd, password=password)

    # 10. 验证部署
    print("\n=== STEP 10: 验证部署 ===")
    time.sleep(2)
    run_cmd(client, f"curl -s http://127.0.0.1:{BACKEND_PORT}/api/v1/health")

    client.close()
    print("\n=== DEPLOYMENT COMPLETED SUCCESSFULLY ===")


if __name__ == "__main__":
    main()
