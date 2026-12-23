#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
NovaDev 自动化部署脚本
支持两种部署场景：
  1. [默认推荐] 服务器本机一键完整部署 (代码已 git clone 到服务器上，直接在服务器终端运行)
  2. 远程 SSH 自动化部署 (从开发机通过 SSH 远程部署到目标虚拟机)
"""

import argparse
import getpass
import os
import shutil
import subprocess
import sys
import time
import urllib.parse

# 保证 Windows GBK / 各种 Linux 终端不因 Unicode/表情符号崩溃
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(errors='replace')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(errors='replace')

# ==================== 默认部署配置 ====================
CURRENT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC_DIR = "/var/www/html/ai-testops"                        # nginx 实际托管的前端静态目录
NGINX_PORT = 9096                                              # 前端访问端口
BACKEND_PORT = 8986                                            # 后端服务端口 (Gunicorn 监听端口)
DEFAULT_REMOTE_IP = os.environ.get("DEPLOY_IP", "172.16.14.123")
DEFAULT_REMOTE_USER = os.environ.get("DEPLOY_USER", "tong")
DEFAULT_REMOTE_DIR = os.environ.get("DEPLOY_REMOTE_DIR", "/home/tong/project/AI-TestOps")
GIT_REPO_URL = os.environ.get("GIT_REPO_URL", "https://git.ugeecloud.com/default/testing/ai-testops.git")
GIT_BRANCH = os.environ.get("GIT_BRANCH", "tongtao")
# ====================================================


# ----------------------------------------------------
# 1. 本机执行辅助函数 (零外部依赖，标准库支持)
# ----------------------------------------------------
def run_cmd_local(command, cwd=None):
    print(f"\n[RUN-LOCAL] {command}")
    # 显式使用 /bin/bash 执行，兼容 source 等内置命令
    result = subprocess.run(command, shell=True, cwd=cwd, executable="/bin/bash")
    return result.returncode


def must_run_local(step, command, cwd=None, retries=1):
    for attempt in range(1, retries + 1):
        status = run_cmd_local(command, cwd=cwd)
        if status == 0:
            return
        if attempt < retries:
            print(f"[{step}] 第 {attempt} 次失败，5 秒后重试...")
            time.sleep(5)
    print(f"\n[ERROR] {step} 失败，部署中止。")
    sys.exit(1)


# ----------------------------------------------------
# 2. 远程 SSH 执行辅助函数 (按需延迟加载 paramiko)
# ----------------------------------------------------
def create_ssh_client(ip, user, password):
    try:
        import paramiko
    except ImportError:
        print("\n[ERROR] 远程部署模式需要 paramiko 库支持。请先在当前环境安装: pip install paramiko")
        sys.exit(1)

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    print(f"Connecting to {user}@{ip}...")
    client.connect(ip, username=user, password=password, timeout=10)
    print("Connected successfully!")
    return client


def run_cmd_remote(client, command, password=None):
    print(f"\n[RUN-REMOTE] {command}")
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
    print(f"Exit code: {exit_status}")
    return exit_status


def must_run_remote(client, step, command, password=None, retries=1):
    for attempt in range(1, retries + 1):
        status = run_cmd_remote(client, command, password=password)
        if status == 0:
            return
        if attempt < retries:
            print(f"[{step}] 第 {attempt} 次失败，5 秒后重试...")
            time.sleep(5)
    print(f"\n[ERROR] {step} 失败，部署中止。")
    client.close()
    sys.exit(1)


def upload_file_remote(client, local_path, remote_dir, remote_name=None):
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


def generate_nginx_config_content():
    return """server {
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
        # AI 解析等慢接口放宽超时时间
        proxy_read_timeout 180s;
        proxy_send_timeout 180s;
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
        proxy_read_timeout 86400s;
        proxy_send_timeout 86400s;
    }
}
""" % (NGINX_PORT, STATIC_DIR, BACKEND_PORT, BACKEND_PORT, BACKEND_PORT, BACKEND_PORT)


# ----------------------------------------------------
# 3. 本地部署流程 (Local Deploy)
# ----------------------------------------------------
def deploy_local(skip_env=True):
    print("\n" + "=" * 65)
    print("         NovaDev 服务器本机完整自动化部署 (Local Mode)")
    print("=" * 65)
    project_dir = CURRENT_DIR
    current_user = getpass.getuser()
    backend_dir = os.path.join(project_dir, "backend")
    frontend_dir = os.path.join(project_dir, "frontend")

    print(f"  当前部署项目目录: {project_dir}")
    print(f"  当前执行用户:     {current_user}")
    print(f"  前端托管端口:     {NGINX_PORT}")
    print(f"  后端核心端口:     {BACKEND_PORT}")
    print(f"  环境依赖安装策略: {'跳过安装 (安全保护，禁止 apt update)' if skip_env else '强制安装系统环境'}")

    # 提前预检 sudo 权限，确保后续启动中间件、注册服务与配置 Nginx 顺畅执行
    if shutil.which("sudo"):
        if subprocess.run("sudo -n true", shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
            print("  Sudo 管理权限:    ✔ 已就绪 (免密执行)")
        else:
            print("  正在预检 Sudo 权限 (若有密码提示请输入一次即可)...")
            must_run_local("验证 Sudo 权限", "sudo -v")
            print("  Sudo 管理权限:    ✔ 授权通过")
    print("=" * 65)

    # STEP 1: 检查基础环境
    print("\n=== STEP 1: 检查系统环境依赖 ===")
    missing_tools = []
    for tool in ["docker", "node", "npm", "python3", "nginx"]:
        if shutil.which(tool) is None:
            missing_tools.append(tool)

    if missing_tools:
        print(f"⚠ 检测到当前系统 PATH 缺少以下工具: {', '.join(missing_tools)}")
        if skip_env:
            print("✔ 安全策略已生效: 已跳过系统底层依赖自动安装，禁止执行 apt update，避免影响现有服务与容器。")
            print("提示: 若确实缺少工具，请联系管理员手动单独安装或检查 PATH 变量，不要全局覆盖系统环境。")
        else:
            install_script = os.path.join(project_dir, "install_env.sh")
            if os.path.exists(install_script):
                print("⚠ 警告: 准备运行底层安装脚本 (install_env.sh)，该操作可能会执行 apt update 并影响现有服务！")
                confirm = input("确认仍要在此机器上运行系统环境安装吗? (yes/NO) [默认: NO]: ").strip().lower()
                if confirm == "yes":
                    must_run_local("运行 install_env.sh", f"sudo bash {install_script}", cwd=project_dir)
                else:
                    print("已取消安装，继续后续步骤。")
            else:
                print("警告: 未找到 install_env.sh，请确保手动安装好缺少的基础软件。")
    else:
        print("✔ 系统基础依赖环境正常 (Docker, Node, Python, Nginx 均已就绪)")
        print("✔ 安全策略生效: 已自动跳过环境工具重复安装，不执行 apt update，确保已有服务安全稳定。")

    # STEP 2: 启动中间件容器
    print("\n=== STEP 2: 启动 Docker Compose 中间件 (PostgreSQL/Redis/MinIO/EMQX) ===")
    compose_file = os.path.join(project_dir, "docker-compose.yml")
    if os.path.exists(compose_file):
        must_run_local("启动中间件容器", "sudo docker compose up -d db redis emqx minio", cwd=project_dir, retries=2)
        print("等待中间件与数据库就绪 (8秒)...")
        time.sleep(8)
    else:
        print("未检测到 docker-compose.yml，跳过容器启动。请确保外部数据库已配置完毕。")

    # STEP 3: 设置后端 Python 虚拟环境与依赖
    print("\n=== STEP 3: 设置后端虚拟环境并安装依赖 ===")
    venv_dir = os.path.join(backend_dir, "venv")
    if not os.path.exists(venv_dir):
        py_bin = "python3.12" if shutil.which("python3.12") else "python3"
        must_run_local("创建 Python 虚拟环境", f"{py_bin} -m venv venv", cwd=backend_dir)
        print("✔ 已创建 venv 虚拟环境")

    setup_backend_cmd = (
        "source venv/bin/activate && "
        "pip install --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple && "
        "pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple"
    )
    must_run_local("安装后端依赖包", setup_backend_cmd, cwd=backend_dir)

    # 尝试安装 playwright 驱动 (若存在 playwright 命令)
    playwright_cmd = (
        "source venv/bin/activate && "
        "if command -v playwright >/dev/null 2>&1; then "
        "PLAYWRIGHT_DOWNLOAD_HOST=https://npmmirror.com/mirrors/playwright/ playwright install chromium || true; "
        "fi"
    )
    run_cmd_local(playwright_cmd, cwd=backend_dir)

    # STEP 4: 初始化配置与数据库
    print("\n=== STEP 4: 初始化配置文件与数据库 ===")
    env_file = os.path.join(backend_dir, ".env")
    if not os.path.exists(env_file):
        env_example = os.path.join(backend_dir, ".env.example")
        if os.path.exists(env_example):
            shutil.copyfile(env_example, env_file)
            print("✔ 已根据 .env.example 自动生成 backend/.env")

    init_db_cmd = (
        "source venv/bin/activate && "
        "alembic upgrade head && "
        "python safe_init_db.py && "
        "python repair_schema.py && "
        "python seed_permissions.py && "
        "python seed_defaults.py && "
        "python seed_all_prompts.py && "
        "python setup_admin.py"
    )
    must_run_local("数据库结构迁移与种子数据填充", init_db_cmd, cwd=backend_dir)

    # STEP 5: 托管并启动后端服务
    print("\n=== STEP 5: 托管并启动后端服务 ===")
    has_systemd = shutil.which("systemctl") is not None
    if has_systemd:
        service_content = f"""[Unit]
Description=NovaDev Backend Service
After=network.target

[Service]
User={current_user}
WorkingDirectory={backend_dir}
ExecStart={venv_dir}/bin/gunicorn app.novadev:app --name novadev-api -w 4 -k uvicorn.workers.UvicornWorker -b 127.0.0.1:{BACKEND_PORT} --timeout 120
Restart=always

[Install]
WantedBy=multi-user.target
"""
        service_temp = os.path.join(project_dir, "ai-testops-backend.service")
        with open(service_temp, "w", encoding="utf-8") as f:
            f.write(service_content)

        systemd_cmd = (
            "sudo pkill -f '[g]unicorn app\\.(novadev|main):app' || true; "
            f"sudo cp {service_temp} /etc/systemd/system/ai-testops-backend.service && "
            "sudo systemctl daemon-reload && "
            "sudo systemctl enable ai-testops-backend.service && "
            "sudo systemctl restart ai-testops-backend.service"
        )
        must_run_local("配置并启动 systemd 后端服务", systemd_cmd, cwd=project_dir)
    else:
        # 非 systemd 系统（如 macOS 开发环境），使用 nohup 运行
        run_cmd_local("pkill -f '[g]unicorn app\\.(novadev|main):app' || true")
        time.sleep(1)
        nohup_cmd = (
            f"source {venv_dir}/bin/activate && "
            f"nohup gunicorn app.novadev:app --name novadev-api -w 4 -k uvicorn.workers.UvicornWorker -b 0.0.0.0:{BACKEND_PORT} --timeout 120 > backend_output.log 2>&1 &"
        )
        must_run_local("以 nohup 方式启动后端服务", nohup_cmd, cwd=backend_dir)

    # STEP 6: 构建前端
    print("\n=== STEP 6: 构建前端静态工程 ===")
    frontend_cmd = "npm install --registry=https://registry.npmmirror.com && npm run build"
    must_run_local("前端依赖安装与打包构建", frontend_cmd, cwd=frontend_dir)

    # STEP 7: 配置 Nginx
    print("\n=== STEP 7: 配置并重启 Nginx ===")
    must_run_local("创建静态发布目录", f"sudo mkdir -p {STATIC_DIR}")
    must_run_local("同步前端静态文件", f"sudo rsync -a --delete {frontend_dir}/dist/ {STATIC_DIR}/")
    must_run_local("配置文件目录读权限", f"sudo chmod -R 755 {STATIC_DIR}")

    nginx_content = generate_nginx_config_content()
    nginx_temp = os.path.join(project_dir, "nginx_ai_testops.conf")
    with open(nginx_temp, "w", encoding="utf-8") as f:
        f.write(nginx_content)

    # 兼容 Ubuntu/Debian (sites-available) 与 CentOS/RHEL/其他发行版 (conf.d)
    # 注意：严禁删除 default 站点，严禁暴力 restart 导致其他正在运行的网站断连，优先平滑 reload
    if os.path.exists("/etc/nginx/sites-available"):
        nginx_cmd = (
            f"sudo cp {nginx_temp} /etc/nginx/sites-available/ai-testops && "
            "sudo ln -sf /etc/nginx/sites-available/ai-testops /etc/nginx/sites-enabled/ai-testops && "
            "sudo nginx -t && "
            "(sudo systemctl reload nginx 2>/dev/null || sudo nginx -s reload 2>/dev/null || sudo systemctl restart nginx)"
        )
    else:
        nginx_cmd = (
            f"sudo mkdir -p /etc/nginx/conf.d && "
            f"sudo cp {nginx_temp} /etc/nginx/conf.d/ai-testops.conf && "
            "sudo nginx -t && "
            "(sudo systemctl reload nginx 2>/dev/null || sudo nginx -s reload 2>/dev/null || sudo systemctl restart nginx)"
        )
    must_run_local("配置与重启 Nginx", nginx_cmd, cwd=project_dir)

    # STEP 8: 验证
    print("\n=== STEP 8: 验证服务健康检查 ===")
    time.sleep(2)
    run_cmd_local(f"curl -s http://127.0.0.1:{BACKEND_PORT}/api/v1/health")

    print("\n" + "=" * 65)
    print("🎉 NovaDev 服务器本机完整自动化部署已全部成功完成！")
    print(f"👉 前端访问地址:    http://<服务器IP>:{NGINX_PORT}")
    print(f"👉 后端 API 接口:  http://<服务器IP>:{NGINX_PORT}/api/v1/health")
    print("👉 默认管理员账号:  admin")
    print("👉 默认管理员密码:  admin123")
    print("=" * 65 + "\n")


# ----------------------------------------------------
# 4. 远程部署流程 (Remote SSH Deploy)
# ----------------------------------------------------
def deploy_remote(skip_env=True):
    print("\n" + "=" * 65)
    print("         NovaDev 远程 SSH 自动化部署 (Remote Mode)")
    print("=" * 65)

    ip = os.environ.get("DEPLOY_IP") or input(f"请输入目标服务器 IP [默认: {DEFAULT_REMOTE_IP}]: ").strip() or DEFAULT_REMOTE_IP
    user = os.environ.get("DEPLOY_USER") or input(f"请输入服务器登录用户名 [默认: {DEFAULT_REMOTE_USER}]: ").strip() or DEFAULT_REMOTE_USER
    remote_dir = os.environ.get("DEPLOY_REMOTE_DIR") or input(f"请输入目标部署路径 [默认: {DEFAULT_REMOTE_DIR}]: ").strip() or DEFAULT_REMOTE_DIR

    password = os.environ.get("DEPLOY_PASSWORD")
    if not password:
        password = getpass.getpass(f"请输入用户 '{user}' 的登录/Sudo密码 (输入不回显): ")
    if not password:
        print("错误: 密码不能为空，部署中止。")
        sys.exit(1)

    repo_url_with_auth = GIT_REPO_URL
    git_user = os.environ.get("GIT_USER")
    git_password = os.environ.get("GIT_PASSWORD")
    if not git_user and "http" in GIT_REPO_URL and "@" not in GIT_REPO_URL:
        need_git = input("\n远程拉取 Git 仓库是否需要输入 Git 账号密码? (y/N) [默认: N]: ").strip().lower()
        if need_git in ("y", "yes"):
            git_user = input("请输入 Git 用户名/账号: ").strip()
            git_password = getpass.getpass("请输入 Git 密码/访问令牌 (输入不回显): ").strip()

    if git_user and git_password:
        enc_u = urllib.parse.quote(git_user, safe='')
        enc_p = urllib.parse.quote(git_password, safe='')
        if "://" in GIT_REPO_URL:
            proto, rest = GIT_REPO_URL.split("://", 1)
            repo_url_with_auth = f"{proto}://{enc_u}:{enc_p}@{rest}"

    client = create_ssh_client(ip, user, password)

    # 1. 远端环境依赖检查与策略
    if skip_env:
        print("\n=== STEP 1: 检查远端环境 (跳过环境工具安装，禁止 apt update) ===")
        print("✔ 安全策略已生效: 已跳过远端底层环境自动安装，禁止执行 apt update 与 Docker 重启，确保已有服务与容器安全稳定。")
        run_cmd_remote(client, "echo '远端基础工具检查:' && which docker node npm python3 nginx || true")
    else:
        print("\n=== STEP 1: 上传并运行 install_env.sh (强制系统环境安装模式) ===")
        print("⚠ 警告: 正在远端执行系统底层软件安装，可能涉及 apt update 与服务重启...")
        upload_file_remote(client, os.path.join(CURRENT_DIR, "install_env.sh"), remote_dir)
        must_run_remote(client, "转换换行符", f"sed -i 's/\\r$//' {remote_dir}/install_env.sh")
        must_run_remote(client, "赋予执行权限", f"chmod +x {remote_dir}/install_env.sh")
        must_run_remote(
            client,
            "运行 install_env.sh",
            f"sudo -S -p '' bash -c 'cd {remote_dir} && ./install_env.sh'",
            password=password,
        )

    # 2. 拉取源代码
    print("\n=== STEP 2: 拉取源代码 ===")
    pull_code_cmd = (
        f"if [ -d {remote_dir}/.git ]; then "
        f"cd {remote_dir} && git checkout {GIT_BRANCH} && git pull; "
        f"else "
        f"rm -rf {remote_dir} && git clone -b {GIT_BRANCH} {repo_url_with_auth} {remote_dir}; "
        f"fi"
    )
    must_run_remote(client, "拉取代码", pull_code_cmd)

    # 3. 启动中间件容器
    print("\n=== STEP 3: 启动 Docker Compose 中间件 ===")
    must_run_remote(
        client,
        "启动中间件容器",
        f"sudo -S -p '' bash -c 'cd {remote_dir} && docker compose up -d db redis emqx minio'",
        password=password,
        retries=3,
    )
    print("等待中间件就绪 (8秒)...")
    time.sleep(8)

    # 4. 后端环境与依赖
    print("\n=== STEP 4: 后端虚拟环境与依赖 ===")
    setup_backend_cmd = (
        f"cd {remote_dir}/backend && "
        "python3.12 -m venv venv && "
        "source venv/bin/activate && "
        "pip install --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple && "
        "pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple && "
        "PLAYWRIGHT_DOWNLOAD_HOST=https://npmmirror.com/mirrors/playwright/ playwright install chromium || true"
    )
    must_run_remote(client, "后端依赖安装", setup_backend_cmd)

    # 5. 初始化数据库
    print("\n=== STEP 5: 初始化数据库与种子数据 ===")
    must_run_remote(client, "生成 .env", f"cd {remote_dir}/backend && cp -n .env.example .env")
    init_db_cmd = (
        f"cd {remote_dir}/backend && "
        "source venv/bin/activate && "
        "alembic upgrade head && "
        "python safe_init_db.py && "
        "python repair_schema.py && "
        "python seed_permissions.py && "
        "python seed_defaults.py && "
        "python seed_all_prompts.py && "
        "python setup_admin.py"
    )
    must_run_remote(client, "数据库初始化", init_db_cmd)

    # 6. 配置 systemd 服务
    print("\n=== STEP 6: 配置后端 systemd 服务 ===")
    service_content = f"""[Unit]
Description=NovaDev Backend Service
After=network.target

[Service]
User={user}
WorkingDirectory={remote_dir}/backend
ExecStart={remote_dir}/backend/venv/bin/gunicorn app.novadev:app --name novadev-api -w 4 -k uvicorn.workers.UvicornWorker -b 127.0.0.1:{BACKEND_PORT} --timeout 120
Restart=always

[Install]
WantedBy=multi-user.target
"""
    sftp = client.open_sftp()
    service_path = f"{remote_dir}/ai-testops-backend.service"
    with sftp.file(service_path, "w") as f:
        f.write(service_content)
    sftp.close()

    systemd_cmd = (
        'pkill -f "[g]unicorn" || true; '
        f"sudo -S -p '' cp {remote_dir}/ai-testops-backend.service /etc/systemd/system/ai-testops-backend.service && "
        "sudo -S -p '' systemctl daemon-reload && "
        "sudo -S -p '' systemctl enable ai-testops-backend.service && "
        "sudo -S -p '' systemctl restart ai-testops-backend.service"
    )
    must_run_remote(client, "启动后端服务", systemd_cmd, password=password)

    # 7. 构建前端并同步
    print("\n=== STEP 7: 构建前端并同步到静态目录 ===")
    build_frontend_cmd = (
        f"cd {remote_dir}/frontend && "
        "npm install --registry=https://registry.npmmirror.com && "
        "npm run build"
    )
    must_run_remote(client, "前端构建", build_frontend_cmd)
    must_run_remote(
        client,
        "同步前端静态文件",
        f"sudo -S -p '' mkdir -p {STATIC_DIR} && "
        f"sudo -S -p '' rsync -a --delete {remote_dir}/frontend/dist/ {STATIC_DIR}/ && "
        f"sudo -S -p '' chmod -R 755 {STATIC_DIR}",
        password=password,
    )

    # 8. Nginx 配置
    print("\n=== STEP 8: 配置并重启 Nginx ===")
    nginx_content = generate_nginx_config_content()
    sftp = client.open_sftp()
    nginx_path = f"{remote_dir}/nginx_config"
    with sftp.file(nginx_path, "w") as f:
        f.write(nginx_content)
    sftp.close()

    # 兼容 sites-available 与 conf.d，绝不删除原有 default 站点，优先平滑 reload
    nginx_cmd = (
        f"sudo -S -p '' bash -c '"
        f"if [ -d /etc/nginx/sites-available ]; then "
        f"  cp {remote_dir}/nginx_config /etc/nginx/sites-available/ai-testops && "
        f"  ln -sf /etc/nginx/sites-available/ai-testops /etc/nginx/sites-enabled/ai-testops; "
        f"else "
        f"  mkdir -p /etc/nginx/conf.d && "
        f"  cp {remote_dir}/nginx_config /etc/nginx/conf.d/ai-testops.conf; "
        f"fi && "
        "nginx -t && "
        "(systemctl reload nginx 2>/dev/null || nginx -s reload 2>/dev/null || systemctl restart nginx)'"
    )
    must_run_remote(client, "Nginx 配置生效与重载", nginx_cmd, password=password)

    # 9. 验证部署
    print("\n=== STEP 9: 验证部署状态 ===")
    time.sleep(2)
    run_cmd_remote(client, f"curl -s http://127.0.0.1:{BACKEND_PORT}/api/v1/health")

    client.close()
    print("\n" + "=" * 65)
    print("🎉 NovaDev 远程自动化部署已全部成功完成！")
    print(f"👉 前端访问地址:   http://{ip}:{NGINX_PORT}")
    print(f"👉 默认管理员账号: admin")
    print(f"👉 默认管理员密码: admin123")
    print("=" * 65 + "\n")


# ----------------------------------------------------
# 5. 主程序入口与模式选择
# ----------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="NovaDev 一键全自动部署脚本")
    parser.add_argument("--local", action="store_true", help="指定为服务器本机部署模式（默认推荐）")
    parser.add_argument("--remote", action="store_true", help="指定为远程 SSH 部署模式")
    parser.add_argument("--skip-env", action="store_true", default=None, help="跳过系统底层依赖安装(默认推荐，防破坏现有服务)")
    parser.add_argument("--install-env", action="store_true", help="强制执行系统底层环境工具安装(高危：会执行 apt update 并可能重启 Docker)")
    args = parser.parse_args()

    # 确定是否跳过环境安装：命令行优先判断
    if args.install_env:
        skip_env = False
    elif args.skip_env is True:
        skip_env = True
    else:
        skip_env = None  # 交互式向导决定

    if args.local:
        deploy_local(skip_env=True if skip_env is None else skip_env)
        return
    elif args.remote:
        deploy_remote(skip_env=True if skip_env is None else skip_env)
        return

    # 未带模式参数时，展示友好交互向导
    print("\n" + "=" * 55)
    print("         NovaDev 部署向导")
    print("=" * 55)
    print("步骤 1: 请选择部署模式")
    print("  [1] 服务器本机一键完整部署 (代码已在当前服务器上) [默认]")
    print("  [2] 远程 SSH 部署 (从当前电脑部署到远端目标服务器)")
    print("=" * 55)
    choice = input("请输入选项 [1/2, 默认: 1]: ").strip()

    # 步骤 2: 环境依赖安装策略选择（默认强制推荐跳过）
    if skip_env is None:
        print("\n" + "-" * 55)
        print("步骤 2: 请选择环境依赖安装策略 (Docker / Node / Python / Nginx)")
        print("  [1] 跳过底层环境工具安装 [默认推荐]")
        print("      (服务器已有环境，严禁执行 apt update，避免影响现有服务与容器)")
        print("  [2] 运行系统环境工具安装 (install_env.sh)")
        print("      (高危: 仅全新纯净机可用，会执行 apt update 并可能重启 Docker)")
        print("-" * 55)
        env_choice = input("是否跳过环境工具安装? [1/2, 默认: 1]: ").strip()
        if env_choice == "2":
            confirm_danger = input("⚠ 警告: 该操作可能会更新系统包或重启 Docker daemon，确认继续? (yes/NO) [默认: NO]: ").strip()
            skip_env = False if confirm_danger.lower() == "yes" else True
            if skip_env:
                print("已取消系统安装，自动切换为：跳过底层环境工具安装。")
        else:
            skip_env = True

    if choice in ("", "1", "local"):
        deploy_local(skip_env=skip_env)
    elif choice in ("2", "remote"):
        deploy_remote(skip_env=skip_env)
    else:
        print("无效选项，退出部署。")
        sys.exit(1)


if __name__ == "__main__":
    main()
