import argparse
import os
import shutil
import subprocess
import sys
import time

# 本机直接运行版：脚本放在仓库的 scripts/ 目录下，直接在目标服务器上执行，
# 不走 SSH，不需要账号密码。
# 自动识别 Docker Compose 部署 与 传统宿主机部署（也可用 --mode docker|host 强制指定）。

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 仓库根目录，在 scripts/ 上一级
STATIC_DIR = "/var/www/html/ai-testops"   # 传统宿主机部署时 nginx root 指向这里
BACKEND_PORT = 8986
FRONTEND_PORT = 9096


def run_cmd(command, cwd=None):
    print(f"\n[RUN] {command}")
    result = subprocess.run(command, shell=True, cwd=cwd, executable="/bin/bash")
    print(f"Exit code: {result.returncode}")
    return result.returncode


def must_run(step, command, cwd=None):
    if run_cmd(command, cwd=cwd) != 0:
        print(f"\nError: {step} 失败，中止部署。")
        sys.exit(1)


def detect_compose_cmd():
    """返回可用的 compose 命令（'docker compose' 或 'docker-compose'），不可用返回 None。"""
    for cmd in ("docker compose", "docker-compose"):
        if subprocess.run(
            f"{cmd} version",
            shell=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            executable="/bin/bash",
        ).returncode == 0:
            return cmd
    return None


def detect_deploy_mode(compose_cmd):
    """若当前项目 docker compose 中已有 backend/frontend 容器在运行，则判定为 docker 模式。"""
    compose_file = os.path.join(PROJECT_DIR, "docker-compose.yml")
    if not compose_cmd or not os.path.exists(compose_file):
        return "host"
    res = subprocess.run(
        f"{compose_cmd} ps --services --filter status=running",
        shell=True,
        cwd=PROJECT_DIR,
        capture_output=True,
        text=True,
        executable="/bin/bash",
    )
    if res.returncode == 0:
        running = {line.strip() for line in res.stdout.splitlines() if line.strip()}
        if running & {"backend", "frontend"}:
            return "docker"
    # 兜底：即使容器名未通过 compose filter 匹配，也检查 backend/frontend 容器是否存在
    ps_res = subprocess.run(
        "docker ps --format '{{.Names}}' | grep -E '(novadev|ai-testops)-(backend|frontend)'",
        shell=True,
        capture_output=True,
        text=True,
        executable="/bin/bash",
    )
    if ps_res.returncode == 0 and ps_res.stdout.strip():
        return "docker"
    return "host"


def wait_health(port, name, timeout_sec=40):
    print(f"\n=== 等待 {name} (:{port}) 健康检查通过 ===")
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        res = subprocess.run(
            f"curl -fsS http://127.0.0.1:{port}/api/v1/health",
            shell=True,
            capture_output=True,
            text=True,
            executable="/bin/bash",
        )
        if res.returncode == 0:
            print(f"✔ {name} 健康检查通过: {res.stdout.strip()}")
            return True
        time.sleep(2)
    print(f"Warning: {name} 在 {timeout_sec}s 内未返回健康状态，请检查容器或服务日志。")
    return False


def update_docker(compose_cmd):
    print("\n=== STEP 2 (Docker): 重建并重启 backend / ai-worker / frontend 容器 ===")
    # 使用 --no-deps 仅重建更新应用容器，不会误拉起跳过部署的内置 db 容器（防止抢占宿主机 5432 端口）
    # backend 容器入口 docker-entrypoint.sh 会自动等待 DB 并执行幂等 alembic upgrade head
    must_run(
        "Docker 镜像构建与容器重启",
        f"{compose_cmd} up -d --build --no-deps backend ai-worker frontend",
        cwd=PROJECT_DIR,
    )
    run_cmd(f"{compose_cmd} ps", cwd=PROJECT_DIR)
    wait_health(BACKEND_PORT, "后端 API")
    wait_health(FRONTEND_PORT, "前端 Nginx")
    run_cmd(f"{compose_cmd} exec -T backend alembic current", cwd=PROJECT_DIR)
    # 清理悬空镜像，避免反复更新占满磁盘
    run_cmd("docker image prune -f")


def update_host():
    print("\n=== STEP 2 (Host): 更新后端依赖与数据库 ===")
    backend_update_cmd = (
        "source venv/bin/activate && "
        "pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple && "
        "alembic upgrade head"
    )
    must_run("后端依赖/迁移", backend_update_cmd, cwd=f"{PROJECT_DIR}/backend")

    print("\n=== STEP 3 (Host): 重启后端服务 ===")
    svc_name = None
    for cand in ("novadev-backend.service", "ai-testops-backend.service"):
        if (
            subprocess.run(
                f"sudo systemctl is-active {cand}",
                shell=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ).returncode
            == 0
        ):
            svc_name = cand
            break
    if svc_name:
        print(f"检测到 systemd 托管服务 ({svc_name})，使用 systemctl 重启...")
        must_run("重启后端服务", f"sudo systemctl restart {svc_name}")
    else:
        run_cmd("pkill -f 'gunicorn app\\.(novadev|main):app' || true")
        time.sleep(2)
        restart_cmd = (
            "source venv/bin/activate && "
            "nohup gunicorn app.novadev:app --name novadev-api "
            "-w 4 -k uvicorn.workers.UvicornWorker "
            f"-b 0.0.0.0:{BACKEND_PORT} --timeout 120 "
            "> backend_output.log 2>&1 &"
        )
        must_run("启动后端", restart_cmd, cwd=f"{PROJECT_DIR}/backend")
    time.sleep(2)

    print("\n=== STEP 4 (Host): 更新前端 ===")
    frontend_update_cmd = "npm install --registry=https://registry.npmmirror.com && npm run build"
    must_run("前端构建", frontend_update_cmd, cwd=f"{PROJECT_DIR}/frontend")
    must_run(
        "同步静态文件",
        f"sudo rsync -a --delete {PROJECT_DIR}/frontend/dist/ {STATIC_DIR}/",
    )
    run_cmd(f"sudo chmod -R 755 {STATIC_DIR}")

    print("\n=== STEP 5 (Host): 验证后端健康状态 ===")
    wait_health(BACKEND_PORT, "后端 API")


def main():
    parser = argparse.ArgumentParser(description="NovaDev 本机一键更新部署脚本（兼容 Docker 与宿主机模式）")
    parser.add_argument(
        "--mode",
        choices=["auto", "docker", "host"],
        default="auto",
        help="部署模式：auto=自动检测（默认），docker=Docker Compose 更新，host=宿主机裸跑更新",
    )
    args = parser.parse_args()

    print("\n=== STEP 1: 拉取最新代码 ===")
    env_file = f"{PROJECT_DIR}/backend/.env"
    env_bak = f"{PROJECT_DIR}/backend/.env.deploy_bak"

    if os.path.exists(env_file):
        try:
            shutil.copyfile(env_file, env_bak)
        except Exception as e:
            print(f"Warning: 备份 .env 失败: {e}")

    dirty_check = (
        "if [ -n \"$(git status --porcelain --untracked-files=no -- . ':!backend/.env' ':!.env')\" ]; then "
        "echo 'ERROR: tracked files have uncommitted changes (除 .env 外), abort'; exit 1; fi"
    )
    must_run("工作区检查", dirty_check, cwd=PROJECT_DIR)
    must_run("git pull", "git pull", cwd=PROJECT_DIR)

    if not os.path.exists(env_file) and os.path.exists(env_bak):
        try:
            shutil.copyfile(env_bak, env_file)
            print("✔ 检测到 .env 脱管被移除，已自动恢复服务器真实配置文件！")
        except Exception as e:
            print(f"Error: 恢复 .env 失败: {e}")

    compose_cmd = detect_compose_cmd()
    mode = args.mode if args.mode != "auto" else detect_deploy_mode(compose_cmd)
    print(f"\n>>> 当前部署模式: {mode.upper()} (compose={compose_cmd or 'N/A'})")

    if mode == "docker":
        if not compose_cmd:
            print("Error: 指定或检测到 Docker 模式，但未找到 docker compose / docker-compose 命令。")
            sys.exit(1)
        update_docker(compose_cmd)
    else:
        update_host()

    print("\n=== 更新部署完成 ===")


if __name__ == "__main__":
    main()
