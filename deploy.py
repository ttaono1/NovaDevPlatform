import paramiko
import os
import sys
import time

# Ensure system stdout/stderr doesn't crash on Windows GBK console when printing Unicode spinner/emojis
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(errors='replace')
if hasattr(sys.stderr, 'reconfigure'):
    sys.stderr.reconfigure(errors='replace')

# ==================== 部署配置区域 ====================
IP = "172.16.14.123"                           # 虚拟机 IP 地址
USER = "tong"                                  # 登录用户名
PASSWORD = "0909"                              # 登录密码/Sudo密码
REMOTE_DIR = "/home/tong/project/AI-TestOps"   # 虚拟机部署的目标路径
NGINX_PORT = 9096                              # 前端访问端口
BACKEND_PORT = 8986                            # 后端服务端口 (Gunicorn 监听端口，只监听 127.0.0.1，
                                                # 用非常见端口是为了跟这台服务器上其他应用避免冲突)
# ====================================================

CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))

def create_ssh_client(ip, user, password):
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    print(f"Connecting to {user}@{ip}...")
    client.connect(ip, username=user, password=password, timeout=10)
    print("Connected successfully!")
    return client

def run_cmd(client, command, use_sudo=False, password=None):
    if use_sudo:
        full_command = f"sudo -S -p '' {command}"
        print(f"\n[SUDO] Executing: {command}")
    else:
        full_command = command
        print(f"\n[USER] Executing: {command}")
        
    stdin, stdout, stderr = client.exec_command(full_command, get_pty=True)
    
    if password:
        stdin.write(f"{password}\n")
        stdin.flush()
        
    # Read output in real-time
    channel = stdout.channel
    while not channel.exit_status_ready():
        if channel.recv_ready():
            data = channel.recv(4096).decode('utf-8', errors='ignore')
            sys.stdout.write(data)
            sys.stdout.flush()
        time.sleep(0.1)
        
    # Read remaining
    while channel.recv_ready():
        data = channel.recv(4096).decode('utf-8', errors='ignore')
        sys.stdout.write(data)
        sys.stdout.flush()
        
    exit_status = channel.recv_exit_status()
    print(f"\nExit code: {exit_status}")
    return exit_status

def upload_files(client, local_files, remote_dir):
    sftp = client.open_sftp()
    
    # Ensure remote directory exists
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
                
    for local_file in local_files:
        filename = os.path.basename(local_file)
        remote_path = f"{remote_dir}/{filename}"
        print(f"Uploading {local_file} -> {remote_path}")
        sftp.put(local_file, remote_path)
    sftp.close()
    print("Upload complete!")

def main():
    client = create_ssh_client(IP, USER, PASSWORD)
    
    # 1. Upload install_env.sh, .gitattributes and docker-compose.yml
    print("\n=== STEP 1: Uploading scripts and docker configuration ===")
    local_files = [
        os.path.join(CURRENT_DIR, "install_env.sh"),
        os.path.join(CURRENT_DIR, ".gitattributes"),
        os.path.join(CURRENT_DIR, "docker-compose.yml")
    ]
    upload_files(client, local_files, REMOTE_DIR)
    
    # 2. Run install_env.sh
    print("\n=== STEP 2: Running install_env.sh ===")
    run_cmd(client, f"sed -i 's/\\r$//' {REMOTE_DIR}/install_env.sh")
    run_cmd(client, f"chmod +x {REMOTE_DIR}/install_env.sh")
    
    # Use sudo bash -c to run the script inside a root shell
    status = run_cmd(
        client, 
        f"sudo -S -p '' bash -c 'cd {REMOTE_DIR} && ./install_env.sh'", 
        use_sudo=False, 
        password=PASSWORD
    )
    if status != 0:
        print("Error: install_env.sh failed!")
        client.close()
        sys.exit(1)
        
    # 3. Spin up Docker Compose middleware (with up to 3 retries)
    print("\n=== STEP 3: Starting Docker Compose ===")
    for attempt in range(1, 4):
        print(f"Docker Compose attempt {attempt} of 3...")
        status = run_cmd(
            client, 
            f"sudo -S -p '' bash -c 'cd {REMOTE_DIR} && docker compose up -d'", 
            use_sudo=False, 
            password=PASSWORD
        )
        if status == 0:
            break
        print(f"Docker Compose failed on attempt {attempt}. Retrying in 5 seconds...")
        time.sleep(5)
        
    if status != 0:
        print("Error: Docker Compose failed after 3 attempts!")
        client.close()
        sys.exit(1)
        
    # Wait for PostgreSQL database container to fully start up and accept connections
    print("Waiting 8 seconds for database service to initialize...")
    time.sleep(8)
        
    # 4. Setup Python Virtual Environment and dependencies
    print("\n=== STEP 4: Setting up backend virtual environment ===")
    setup_backend_commands = (
        f"cd {REMOTE_DIR}/backend && "
        "python3.12 -m venv venv && "
        "source venv/bin/activate && "
        "pip install --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple && "
        "pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple && "
        "PLAYWRIGHT_DOWNLOAD_HOST=https://npmmirror.com/mirrors/playwright/ playwright install chromium"
    )
    status = run_cmd(client, setup_backend_commands)
    if status != 0:
        print("Error: Backend dependencies installation failed!")
        client.close()
        sys.exit(1)
        
    # 5. Initialize configuration and Database
    print("\n=== STEP 5: Initializing Database ===")
    run_cmd(client, f"cd {REMOTE_DIR}/backend && cp -n .env.example .env")
    
    init_db_commands = (
        f"cd {REMOTE_DIR}/backend && "
        "source venv/bin/activate && "
        "alembic upgrade head || true && "  # Run migration; if tables exist, let safe_init_db handle it
        "python safe_init_db.py && "
        "python repair_schema.py && "
        "python seed_permissions.py && "
        "python seed_defaults.py && "
        # 唯一权威来源的提示词种子（25 个系统提示词）——上面几个脚本合起来只覆盖
        # generate/review/ui_automation 等少数几个，接口测试用例生成/场景生成/自愈等
        # 依赖的其余 20+ 个提示词只有这个脚本会灌，漏了这一步等于大半 AI 功能没有默认提示词可用
        "python seed_all_prompts.py && "
        "python setup_admin.py"
    )
    status = run_cmd(client, init_db_commands)
    if status != 0:
        print("Error: Database initialization failed!")
        client.close()
        sys.exit(1)
        
    # 6. Start backend using systemd service
    print("\n=== STEP 6: Starting backend with systemd ===")
    service_content = f"""[Unit]
Description=AI-TestOps Backend Service
After=network.target

[Service]
User=tong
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

    systemd_cmds = (
        'pkill -f "[g]unicorn" || true; '
        f"sudo -S -p '' cp {REMOTE_DIR}/ai-testops-backend.service /etc/systemd/system/ai-testops-backend.service && "
        "sudo -S -p '' systemctl daemon-reload && "
        "sudo -S -p '' systemctl enable ai-testops-backend.service && "
        "sudo -S -p '' systemctl restart ai-testops-backend.service"
    )
    status = run_cmd(client, systemd_cmds, use_sudo=False, password=PASSWORD)
    if status != 0:
        print("Error: Starting backend systemd service failed!")
        client.close()
        sys.exit(1)
    print("Backend systemd service started successfully!")
    
    # 7. Build frontend
    print("\n=== STEP 7: Building frontend ===")
    build_frontend_cmd = (
        f"cd {REMOTE_DIR}/frontend && "
        "npm install --registry=https://registry.npmmirror.com && "
        "npm run build"
    )
    status = run_cmd(client, build_frontend_cmd)
    if status != 0:
        print("Error: Frontend build failed!")
        client.close()
        sys.exit(1)
        
    # 8. Configure and restart Nginx
    print("\n=== STEP 8: Configuring Nginx ===")
    nginx_config_content = """server {
    listen %d;
    server_name _;

    # 1. 静态单页面应用前端托管
    location / {
        root %s/frontend/dist;
        index index.html;
        try_files $uri $uri/ /index.html;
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
""" % (NGINX_PORT, REMOTE_DIR, BACKEND_PORT, BACKEND_PORT, BACKEND_PORT, BACKEND_PORT)

    # Upload local Nginx config to REMOTE_DIR/nginx_config
    sftp = client.open_sftp()
    nginx_config_path = f"{REMOTE_DIR}/nginx_config"
    print(f"Uploading Nginx config to {nginx_config_path}")
    with sftp.file(nginx_config_path, "w") as f:
        f.write(nginx_config_content)
    sftp.close()
    
    # Run the Nginx configuration commands
    nginx_setup_cmd = (
        f"sudo -S -p '' bash -c '"
        f"cp {REMOTE_DIR}/nginx_config /etc/nginx/sites-available/ai-testops && "
        "rm -f /etc/nginx/sites-enabled/default && "
        "ln -sf /etc/nginx/sites-available/ai-testops /etc/nginx/sites-enabled/ && "
        "nginx -t && "
        "systemctl restart nginx'"
    )
    status = run_cmd(client, nginx_setup_cmd, use_sudo=False, password=PASSWORD)
    if status != 0:
        print("Error: Nginx setup failed!")
        client.close()
        sys.exit(1)
        
    # 9. Verify deployment
    print("\n=== STEP 9: Verifying deployment ===")
    time.sleep(2)
    run_cmd(client, f"curl -s http://127.0.0.1:{BACKEND_PORT}/api/v1/health")
    
    client.close()
    print("\n=== DEPLOYMENT COMPLETED SUCCESSFULY ===")

if __name__ == "__main__":
    main()
