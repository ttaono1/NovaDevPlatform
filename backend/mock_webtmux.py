"""
【已废弃，不再被调用】AI-TestOps 不再直连 webtmux 主服务了（改成完全信任 ai-work-testing 转发过来
的身份 + 通过它的 /api/internal/webtmux/* 取 project/user 列表，见 app/services/webtmux_client.py
顶部注释），这个桩模拟的 introspect/projects/users 三个接口已经没有代码路径会打过来。留着仅作历史
参考，不要再基于它验证新的鉴权分支。

本地模拟 webtmux 主服务 —— 只实现 introspect + projects + users 这几个只读接口，
协议照抄 ai-work-testing/mainclient/client.go 的真实调用方式，用于在没有真实 webtmux
环境时，端到端跑通 AI-TestOps 这边新加的 widget-token 鉴权分支
（app/api/deps.py + app/services/webtmux_client.py）。

不是真的 webtmux，只是够用的桩：
- POST /api/widget/introspect：校验 X-Widget-Secret，任意 token 都当作合法，固定返回一个 admin 身份
- GET /api/projects / GET /api/users：返回固定的假数据，用于测试 Project/User 影子同步

跑法：venv/bin/python mock_webtmux.py（默认监听 127.0.0.1:8080，跟 main.go 里
--main-base-url 的开发默认值一致）
"""
from fastapi import FastAPI, Header, HTTPException, Request
import uvicorn

WIDGET_SECRET = "mock-widget-secret"

app = FastAPI()


@app.post("/api/widget/introspect")
async def introspect(request: Request, x_widget_secret: str = Header(default="")):
    if x_widget_secret != WIDGET_SECRET:
        raise HTTPException(status_code=401, detail="invalid widget secret")
    body = await request.json()
    if not body.get("token"):
        raise HTTPException(status_code=401, detail="missing token")
    # 任意 token 都当作合法 —— 这是本地联调用的桩，不是真校验
    return {"username": "admin", "full_name": "模拟管理员", "role": "admin"}


@app.get("/api/projects")
async def list_projects():
    return {"projects": [
        {"id": "mock-project-1", "name": "模拟项目一", "code": "MOCK1"},
        {"id": "mock-project-2", "name": "模拟项目二", "code": "MOCK2"},
    ]}


@app.get("/api/projects/{project_id}")
async def get_project(project_id: str):
    return {"project": {"id": project_id, "name": f"模拟项目 {project_id}"}, "components": []}


@app.get("/api/users")
async def list_users():
    return {"users": [
        {"username": "admin", "full_name": "模拟管理员", "role": "admin"},
    ]}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8080)
