# 平台级 CI/CD 接口触发与集成实施方案

> 适用模块：`AI-TestOps` 后端 (FastAPI) & 自动化测试执行引擎
> 状态：规划中
> 最近更新：2026-07-15

---

## 一、 背景与设计痛点

在传统的本地化测试脚本执行中，CI/CD 节点（如 Jenkins/GitLab Runner）常通过直接运行本地 Python 测试脚本（如 `run_archived.py`）完成测试门禁。

但在 **平台化（Web 化）测试管理** 建设中，我们需要将测试的触发与执行收归到中心化服务器上运行（数据落地 PostgreSQL、支持 Web 页面实时渲染报告与下钻）。直接调用现有的 Web API 时存在以下设计痛点：

1. **鉴权时效限制**：现有 API 强依赖 JWT Bearer Token。CI/CD 系统为了调用接口，必须先调用登录接口获取临时 Token，增加了集成的复杂度，且增加了凭据泄露风险。
2. **长连接超时（504 Gateway Timeout）**：性能测试或大批量冒烟测试通常需要数分钟甚至数十分钟。如果接口采用“同步阻塞等待返回”的模式，连接会轻易被网关层（Nginx / ALB 等，通常默认超时为 60s）强行掐断，导致 CI 节点误判任务失败。

---

## 二、 总体技术设计方案

为了兼顾 **集成的极简性**、**网络层面的稳定性** 和 **鉴权的安全性**，本方案采用 **“异步触发 + 客户端轮询”** 的标准平台级集成架构：

```
[CI/CD 流水线节点]                                    [AI-TestOps 平台服务器]
     │                                                    │
     │ 1. 运行内置助手脚本 (cicd_runner.py)                │
     ├───────────────────────────────────────────────────>│
     │    X-API-Key: AITestOps-Secret-Key                 │
     │                                                    │
     │ 2. 瞬间返回 200 OK (含 execution_id)               │
     │<───────────────────────────────────────────────────┤ (连接释放，不占网关通道)
     │                                                    │
     │ 3. 后台线程池异步启动测试计划 (FastAPI Background)      │
     │                                                    ├─┐
     │                                                    │ │ 启动测试并写库
     │                                                    │<┘ (trigger_source='ci')
     │                                                    │
     │ 4. 助手脚本在 CI 节点本地循环，每 5s 轻量轮询状态     │
     ├───────────────────────────────────────────────────>│
     │    GET /api/v1/executions/{execution_id}           │
     │                                                    │
     │ 5. 返回当前运行状态 (running/pending)              │
     │<───────────────────────────────────────────────────┤
     │                                                    │
     │ 6. （继续轮询，直到状态更新为 passed/failed）      │
     ├───────────────────────────────────────────────────>│
     │                                                    │
     │ 7. 返回测试结束状态及结果                           │
     │<───────────────────────────────────────────────────┤
     │                                                    │
     │ 8. 助手脚本转换退出状态码（0为成功，1为失败）          │
     ▼                                                    ▼
```

---

## 三、 后端接口详细设计 (`backend`)

### 3.1 凭据配置管理 (`config.py`)
在 `backend/app/core/config.py` 中新增 CI/CD 专属 API Key，支持通过 `.env` 环境变量配置：

```python
# backend/app/core/config.py

class Settings(BaseSettings):
    # ... 现有配置项 ...
    
    # ============== CI/CD 配置 ==============
    cicd_api_key: str = Field(
        default="AITestOps-Default-CICD-Key-123456", 
        description="CI/CD 专用的长期有效接口触发密钥"
    )
```

### 3.2 请求参数与响应 Schema (`test_execution.py`)
在 `backend/app/schemas/test_execution.py` 中定义专用触发 Schema：

```python
# backend/app/schemas/test_execution.py
from pydantic import BaseModel, Field
from typing import Dict, Any, Optional

class CICDExecuteRequest(BaseModel):
    """CI/CD 专用触发计划执行请求"""
    plan_id: str = Field(..., description="要执行的测试计划 ID")
    environment_id: Optional[str] = Field(None, description="执行环境 ID")
    variables: Dict[str, Any] = Field(default_factory=dict, description="需要覆盖透传的环境变量")
```

### 3.3 路由接口实现 (`execution.py`)
在 `backend/app/api/v1/execution.py` 中，增加专门的开放接口路由 `/cicd/execute`：

```python
# backend/app/api/v1/execution.py
import uuid
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, Header, HTTPException, BackgroundTasks
from sqlalchemy.future import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.test_execution import TestExecution
from app.schemas.test_execution import CICDExecuteRequest, ExecuteResponse
from app.core.database import get_async_session

settings = get_settings()

@router.post("/cicd/execute", response_model=ExecuteResponse)
async def cicd_trigger_execution(
    request: CICDExecuteRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_async_session),
    x_api_key: str = Header(..., description="CI/CD 长期访问密钥")
):
    """
    CI/CD 专属测试触发接口 (免 JWT 登录，使用长期 API Key)
    """
    # 1. 安全校验
    if x_api_key != settings.cicd_api_key:
        raise HTTPException(status_code=401, detail="Invalid CI/CD API Key")

    # 2. 创建执行流水记录 (固定写入 trigger_by=ci)
    exc_id = uuid.uuid4()
    test_mode = await determine_test_mode(db, plan_id=request.plan_id)
    
    execution = TestExecution(
        id=exc_id,
        plan_id=uuid.UUID(request.plan_id),
        status="pending",
        test_mode=test_mode,
        trigger_by="CI_System",
        trigger_source="ci", # 明确记录为 CI 自动化触发
        environment_snapshot=request.variables,
        environment_id=uuid.UUID(request.environment_id) if request.environment_id else None,
        started_at=datetime.now(timezone.utc)
    )
    db.add(execution)
    await db.commit()

    # 3. 异步提交执行引擎
    background_tasks.add_task(
        run_plan_async,
        plan_id=request.plan_id,
        execution_id=str(exc_id),
        variables=request.variables,
        environment_id=request.environment_id
    )

    # 4. 瞬间响应 200 OK，释放 HTTP 连接
    return ExecuteResponse(
        execution_id=str(exc_id),
        status="pending",
        message="CI/CD 测试计划执行已异步拉起"
    )
```

---

## 四、 客户端流水线脚本设计 (`api-test`)

在 `api-test/scripts/` 下提供配套的 `cicd_runner.py` 辅助脚本，以保证 CI/CD 接入只需一行命令。

```python
# api-test/scripts/cicd_runner.py
import sys
import time
import requests
import argparse

def main():
    parser = argparse.ArgumentParser(description="AI-TestOps 平台级 CI/CD 触发与等待助手")
    parser.add_argument("--host", required=True, help="AI-TestOps 平台网页服务器地址 (如 http://192.168.1.100:8000)")
    parser.add_argument("--api-key", required=True, help="CI/CD 专属 API Key")
    parser.add_argument("--plan-id", required=True, help="要执行的计划 ID (UUID)")
    parser.add_argument("--env-id", help="测试环境 ID (UUID)")
    parser.add_argument("--timeout", type=int, default=600, help="最大超时等待时间 (秒)")
    args = parser.parse_args()

    headers = {
        "X-API-Key": args.api_key, 
        "Content-Type": "application/json"
    }
    
    # 1. 触发异步测试
    trigger_url = f"{args.host}/api/v1/executions/cicd/execute"
    payload = {
        "plan_id": args.plan_id, 
        "environment_id": args.env_id
    }
    
    try:
        res = requests.post(trigger_url, json=payload, headers=headers, timeout=15)
        res.raise_for_status()
        execution_id = res.json().get("execution_id")
        print(f"[CI/CD] 🚀 测试已在平台成功启动，执行 ID: {execution_id}")
    except Exception as e:
        print(f"[CI/CD] ❌ 接口触发失败，详情: {e}")
        sys.exit(2)  # 返回异常退出码 2

    # 2. 轮询轻量状态接口
    status_url = f"{args.host}/api/v1/executions/{execution_id}"
    start_time = time.time()
    
    print("[CI/CD] 开始轮询测试执行状态...")
    while time.time() - start_time < args.timeout:
        time.sleep(5)  # 每 5 秒轮询一次
        try:
            status_res = requests.get(status_url, headers=headers, timeout=10)
            status_res.raise_for_status()
            data = status_res.json()
            status = data.get("status")
            
            if status == "passed":
                print(f"[CI/CD] ✅ 测试跑通！通过率 100%。详情见: {args.host}/reports/{execution_id}")
                sys.exit(0)
            elif status in ("failed", "error"):
                print(f"[CI/CD] ❌ 测试未通过，状态: {status}")
                print(f"[CI/CD] 详情报告地址: {args.host}/reports/{execution_id}")
                sys.exit(1)  # 返回失败码 1，拉红流水线
            else:
                elapsed = int(time.time() - start_time)
                print(f"⏳ 测试执行中... 当前状态: {status} (已耗时 {elapsed} 秒)")
        except Exception as e:
            print(f"[CI/CD] ⚠️ 状态轮询发生网络异常: {e}，5秒后重试...")
            
    print(f"[CI/CD] ❌ 测试执行超时 (上限 {args.timeout} 秒)")
    sys.exit(1)

if __name__ == "__main__":
    main()
```

---

## 五、 集成配置示例 (以 Jenkinsfile 为例)

流水线管理员只需通过简单的一行 Python 调用，便可与平台实现联动且防超时：

```groovy
stage('平台级自动化回归') {
    steps {
        // 使用环境变量传递敏感的 API Key
        withCredentials([string(credentialsId: 'aitestops-cicd-key', variable: 'CICD_KEY')]) {
            sh """
                python3 scripts/cicd_runner.py \
                  --host "http://ai-testops.internal.company" \
                  --api-key "${CICD_KEY}" \
                  --plan-id "8af0d3df-8186-42d7-9eb5-8e8e604f5e04" \
                  --env-id "b1a134bf-4786-4cf8-8e99-4d2c88f11d04" \
                  --timeout 1200
            """
        }
    }
}
```

---

## 六、 验证与评估方案

### 6.1 异常场景验证清单
1. **API Key 校验**：使用错误的 `X-API-Key` 标头触发，确认后端应返回 `401 Unauthorized` 状态码，且 `cicd_runner.py` 应异常退出。
2. **测试超时处理**：故意将测试计划设置为长时间执行，并将 `--timeout` 缩短为 10 秒，确认 `cicd_runner.py` 在 10 秒后能够正常退出并抛出退出码 `1`。
3. **接口异常重试**：模拟测试期间网络偶发性丢包（如断网 10 秒），确认 `cicd_runner.py` 能打印 `轮询网络异常` 警告而不直接退出，当网络恢复后能够正常获取状态并退出。
