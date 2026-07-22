#!/usr/bin/env python3
"""cicd_runner.py — AI-TestOps 平台级 CI/CD 触发与等待助手。

纯 HTTP 客户端，不碰数据库、不需要本地项目配置——通过 AI-TestOps 平台的 CI/CD
专用接口（X-API-Key 鉴权，不需要登录态）远程拉起一个已经在平台上配置好的
"测试计划"，然后轮询直到它跑完，把平台侧的通过/失败结果转换成本地进程的退出码，
让 Jenkins/GitLab Runner 等 CI 系统能直接拿这个退出码判断门禁。

设计背景见 需求文档/平台级CICD接入_实施方案.md：
- 触发接口立即返回（不会被网关 60s 超时打断长耗时测试）
- 状态轮询走独立的只读接口，不需要登录态

用法:
    python3 scripts/cicd_runner.py \\
        --host http://ai-testops.internal.company:9096 \\
        --api-key "$CICD_API_KEY" \\
        --plan-id 8af0d3df-8186-42d7-9eb5-8e8e604f5e04 \\
        --env-id b1a134bf-4786-4cf8-8e99-4d2c88f11d04 \\
        --timeout 1200

退出码:
    0 = 测试计划全部通过
    1 = 存在失败用例 / 执行超时 / 执行状态为 error / cancelled
    2 = 接口触发失败（鉴权错误、计划不存在、网络问题等配置类错误）
"""
import argparse
import sys
import time

import requests

# 平台侧最终态：passed 是唯一的"成功"，其余都判定为失败退出（1），
# pending/running 视为仍在跑，继续轮询。
TERMINAL_FAILURE_STATUSES = {"failed", "error", "cancelled", "timeout"}
TERMINAL_SUCCESS_STATUS = "passed"


def main() -> None:
    parser = argparse.ArgumentParser(description="AI-TestOps 平台级 CI/CD 触发与等待助手")
    parser.add_argument("--host", required=True, help="AI-TestOps 平台地址（如 http://192.168.1.100:9096）")
    parser.add_argument("--api-key", required=True, help="CI/CD 专属 API Key（对应服务端 CICD_API_KEY）")
    parser.add_argument("--plan-id", required=True, help="要执行的测试计划 ID（UUID）")
    parser.add_argument("--env-id", help="执行环境 ID（UUID，可选）")
    parser.add_argument("--timeout", type=int, default=600, help="最大等待时间（秒），默认 600")
    parser.add_argument("--poll-interval", type=int, default=5, help="轮询间隔（秒），默认 5")
    args = parser.parse_args()

    headers = {"X-API-Key": args.api_key, "Content-Type": "application/json"}
    host = args.host.rstrip("/")

    # 1. 触发异步执行
    trigger_url = f"{host}/api/v1/executions/cicd/plan/{args.plan_id}/execute"
    payload = {"environment_id": args.env_id} if args.env_id else {}

    try:
        res = requests.post(trigger_url, json=payload, headers=headers, timeout=15)
        res.raise_for_status()
        execution_id = res.json().get("execution_id")
        if not execution_id:
            print(f"[CI/CD] ❌ 触发成功但响应里没有 execution_id，原始响应: {res.text}")
            sys.exit(2)
        print(f"[CI/CD] 🚀 测试计划已在平台启动，执行 ID: {execution_id}")
    except requests.exceptions.HTTPError as e:
        print(f"[CI/CD] ❌ 接口触发失败: HTTP {e.response.status_code} - {e.response.text}")
        sys.exit(2)
    except Exception as e:
        print(f"[CI/CD] ❌ 接口触发失败: {e}")
        sys.exit(2)

    # 2. 轮询状态
    status_url = f"{host}/api/v1/executions/cicd/{execution_id}"
    start_time = time.time()

    print("[CI/CD] 开始轮询测试执行状态...")
    while time.time() - start_time < args.timeout:
        time.sleep(args.poll_interval)
        try:
            status_res = requests.get(status_url, headers=headers, timeout=10)
            status_res.raise_for_status()
            data = status_res.json()
            status = data.get("status")

            if status == TERMINAL_SUCCESS_STATUS:
                total = data.get("total_scenarios")
                passed = data.get("passed_scenarios")
                print(f"[CI/CD] ✅ 测试通过！{passed}/{total} 个场景通过。")
                sys.exit(0)
            elif status in TERMINAL_FAILURE_STATUSES:
                total = data.get("total_scenarios")
                failed = data.get("failed_scenarios")
                print(f"[CI/CD] ❌ 测试未通过，状态: {status}（{failed}/{total} 个场景失败）")
                sys.exit(1)
            else:
                elapsed = int(time.time() - start_time)
                print(f"⏳ 测试执行中... 当前状态: {status}（已耗时 {elapsed} 秒）")
        except requests.exceptions.HTTPError as e:
            if e.response is not None and e.response.status_code == 404:
                print(f"[CI/CD] ❌ 执行记录不存在（execution_id={execution_id}），异常终止")
                sys.exit(2)
            print(f"[CI/CD] ⚠️ 状态轮询发生 HTTP 异常: {e}，{args.poll_interval} 秒后重试...")
        except Exception as e:
            print(f"[CI/CD] ⚠️ 状态轮询发生网络异常: {e}，{args.poll_interval} 秒后重试...")

    print(f"[CI/CD] ❌ 测试执行超时（上限 {args.timeout} 秒），执行 ID: {execution_id}")
    sys.exit(1)


if __name__ == "__main__":
    main()
