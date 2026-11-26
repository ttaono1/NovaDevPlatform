import os
import subprocess
import sys
import time

# 本机直接运行版：脚本放在仓库的 scripts/ 目录下，直接在 172.16.14.121 上执行，
# 不走 SSH，不需要账号密码。
# 涉及 sudo 的步骤（rsync 到 /var/www/html）会用当前终端交互式要密码，正常输入即可。

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 仓库根目录，在 scripts/ 上一级
STATIC_DIR = "/var/www/html/ai-testops"   # nginx root 指向这里，不是 frontend/dist 本身
BACKEND_PORT = 8986


def run_cmd(command, cwd=None):
    print(f"\n[RUN] {command}")
    # shell=True 默认走 /bin/sh，Ubuntu/Debian 上 /bin/sh 是 dash，没有 source 这个 bash
    # 内置命令（source venv/bin/activate 会报 "source: not found"），显式指定用 bash 执行
    result = subprocess.run(command, shell=True, cwd=cwd, executable="/bin/bash")
    print(f"Exit code: {result.returncode}")
    return result.returncode


def must_run(step, command, cwd=None):
    if run_cmd(command, cwd=cwd) != 0:
        print(f"\nError: {step} 失败，中止部署。")
        sys.exit(1)


def main():
    # 1. 拉取最新代码
    # 只检查"已跟踪文件"有没有未提交改动：--untracked-files=no 排除未跟踪文件
    # （ui-worker/worker.pid、storage_state.json 这类运行时生成、没被 .gitignore 覆盖到的
    # 文件，不会被 git pull 影响，不该拦）；backend/.env 每台服务器都有专属改动（数据库密码
    # 等），属于正常漂移，用 pathspec 排除掉。注意用 git status 而不是 git diff——仓库
    # .gitattributes 配了 text=auto eol=lf，git diff 计算内容差异时会对每个文本文件做一次
    # 行尾归一化检查，磁盘上只要不是纯 LF 就会打印一堆 "CRLF will be replaced" 警告刷屏
    # （哪怕实际没有内容变化），git status 不会触发这个检查路径，效果一样但没有噪音。
    print("\n=== STEP 1: 拉取最新代码 ===")
    env_file = f"{PROJECT_DIR}/backend/.env"
    env_bak = f"{PROJECT_DIR}/backend/.env.deploy_bak"

    # 拉取前保护：若存在真实 .env，先自动备份
    if os.path.exists(env_file):
        try:
            import shutil
            shutil.copyfile(env_file, env_bak)
        except Exception as e:
            print(f"Warning: 备份 .env 失败: {e}")

    dirty_check = "if [ -n \"$(git status --porcelain --untracked-files=no -- . ':!backend/.env')\" ]; then " \
                  "echo 'ERROR: tracked files have uncommitted changes (除 backend/.env 外), abort'; exit 1; fi"
    must_run("工作区检查", dirty_check, cwd=PROJECT_DIR)
    must_run("git pull", "git pull", cwd=PROJECT_DIR)

    # 拉取后防护：若 .env 遭 git pull 误删，立刻自动恢复
    if not os.path.exists(env_file) and os.path.exists(env_bak):
        try:
            import shutil
            shutil.copyfile(env_bak, env_file)
            print("✔ 检测到 .env 脱管被移除，已自动恢复服务器真实配置文件！")
        except Exception as e:
            print(f"Error: 恢复 .env 失败: {e}")

    # 2. 更新后端：装依赖 + 数据库迁移
    print("\n=== STEP 2: 更新后端依赖与数据库 ===")
    backend_update_cmd = (
        "source venv/bin/activate && "
        "pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple && "
        "alembic upgrade head"
    )
    must_run("后端依赖/迁移", backend_update_cmd, cwd=f"{PROJECT_DIR}/backend")

    # 3. 重启后端（优先走 systemd，未配置时走 nohup）
    print("\n=== STEP 3: 重启后端服务 ===")
    has_systemd_service = (
        subprocess.run("sudo systemctl is-active ai-testops-backend.service", shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    )
    if has_systemd_service:
        print("检测到 systemd 托管服务 (ai-testops-backend.service)，使用 systemctl 重启...")
        must_run("重启后端服务", "sudo systemctl restart ai-testops-backend.service")
    else:
        run_cmd("pkill -f 'gunicorn app.main:app' || true")
        time.sleep(2)
        restart_cmd = (
            "source venv/bin/activate && "
            "nohup gunicorn app.main:app "
            "-w 4 -k uvicorn.workers.UvicornWorker "
            f"-b 0.0.0.0:{BACKEND_PORT} --timeout 120 "
            "> backend_output.log 2>&1 &"
        )
        must_run("启动后端", restart_cmd, cwd=f"{PROJECT_DIR}/backend")
    time.sleep(2)

    # 4. 更新前端：装依赖 + 构建 + 同步到 nginx 实际指向的静态目录
    # 注意：仅同步静态文件并设置 755 权限，不碰 Nginx 配置文件，不重启 Nginx，100% 不影响其他服务
    print("\n=== STEP 4: 更新前端 ===")
    frontend_update_cmd = "npm install --registry=https://registry.npmmirror.com && npm run build"
    must_run("前端构建", frontend_update_cmd, cwd=f"{PROJECT_DIR}/frontend")
    must_run(
        "同步静态文件",
        f"sudo rsync -a --delete {PROJECT_DIR}/frontend/dist/ {STATIC_DIR}/",
    )
    run_cmd(f"sudo chmod -R 755 {STATIC_DIR}")

    # 5. 验证
    print("\n=== STEP 5: 验证后端健康状态 ===")
    run_cmd(f"curl -s http://127.0.0.1:{BACKEND_PORT}/api/v1/health")

    print("\n=== 更新部署完成 ===")


if __name__ == "__main__":
    main()
