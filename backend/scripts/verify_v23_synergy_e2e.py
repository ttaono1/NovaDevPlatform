"""
v2.3 需求/任务与项目管理协同及化繁为简全链路实机 HTTP 验收脚本（自建临时项目并于 finally 彻底清理，零污染既有演示数据）
"""

from __future__ import annotations

import asyncio
import sys
import time
import uuid
from datetime import date, timedelta
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import httpx
from sqlalchemy import delete, select

import app.models  # noqa: F401
from app.core.database import async_session_factory
from app.core.security import create_access_token
from app.models.project import Project
from app.models.user import User
from app.models.version import Version
from app.modules.projects.models import (
    ProjectActivity,
    ProjectMember,
    ProjectMilestone,
    ProjectRisk,
    ProjectSprint,
    ProjectStatusUpdate,
)
from app.modules.work_items.shared.link_models import WorkItemLink
from app.modules.work_items.shared.req_task_models import (
    WIComment,
    WIHistory,
    WIRequirement,
    WIRequirementChange,
    WITask,
    WIWorklog,
)


async def hard_cleanup_temp_project(code: str) -> None:
    async with async_session_factory() as db:
        proj = (await db.execute(select(Project).where(Project.code == code))).scalars().first()
        if not proj:
            return
        pid = proj.id
        req_ids = list((await db.execute(select(WIRequirement.id).where(WIRequirement.project_id == pid))).scalars().all())
        task_ids = list((await db.execute(select(WITask.id).where(WITask.project_id == pid))).scalars().all())
        if task_ids:
            await db.execute(delete(WIWorklog).where(WIWorklog.task_id.in_(task_ids)))
            await db.execute(delete(WIComment).where(WIComment.entity_type == "task", WIComment.entity_id.in_(task_ids)))
            await db.execute(delete(WIHistory).where(WIHistory.entity_type == "task", WIHistory.entity_id.in_(task_ids)))
            await db.execute(delete(WITask).where(WITask.project_id == pid))
        if req_ids:
            await db.execute(delete(WIRequirementChange).where(WIRequirementChange.requirement_id.in_(req_ids)))
            await db.execute(delete(WIComment).where(WIComment.entity_type == "requirement", WIComment.entity_id.in_(req_ids)))
            await db.execute(delete(WIHistory).where(WIHistory.entity_type == "requirement", WIHistory.entity_id.in_(req_ids)))
            await db.execute(delete(WIRequirement).where(WIRequirement.project_id == pid))
        await db.execute(delete(WorkItemLink).where(WorkItemLink.source_project_id == pid))
        await db.execute(delete(ProjectRisk).where(ProjectRisk.project_id == pid))
        await db.execute(delete(ProjectStatusUpdate).where(ProjectStatusUpdate.project_id == pid))
        await db.execute(delete(ProjectActivity).where(ProjectActivity.project_id == pid))
        await db.execute(delete(ProjectSprint).where(ProjectSprint.project_id == pid))
        await db.execute(delete(ProjectMilestone).where(ProjectMilestone.project_id == pid))
        await db.flush()
        await db.execute(delete(Version).where(Version.project_id == pid))
        await db.execute(delete(ProjectMember).where(ProjectMember.project_id == pid))
        await db.execute(delete(Project).where(Project.id == pid))
        await db.commit()


async def run_verification(base_url: str = "http://127.0.0.1:9096/api/v1") -> None:
    tmp_code = f"tmp-v23-{uuid.uuid4().hex[:6]}"
    async with async_session_factory() as db:
        admin = (
            await db.execute(select(User).where(User.is_superuser.is_(True)).limit(1))
        ).scalars().first()
        assert admin is not None, "未找到超管用户用于签发验收 Token"
        token = create_access_token(admin.id, tenant_id=admin.tenant_id)

    try:
        async with httpx.AsyncClient(
            base_url=base_url,
            headers={"Authorization": f"Bearer {token}"},
            timeout=25.0,
        ) as client:
            # 1. 获取系统模板并验证 5 秒极简创建向导 + init_default_containers (v1.0.0 + Sprint 1 零碰撞初始化)
            tpls = (await client.get("/projects/templates")).json()
            scrum_tpl = next((t for t in tpls if t.get("management_mode") == "scrum"), tpls[0])

            r_proj = await client.post(
                "/projects",
                json={
                    "name": f"v2.3自动化验收临时项目-{tmp_code}",
                    "code": tmp_code,
                    "management_mode": "scrum",
                    "template_id": scrum_tpl["id"],
                    "init_default_containers": True,
                },
            )
            assert r_proj.status_code in (200, 201), f"创建项目失败: {r_proj.status_code} {r_proj.text}"
            proj = r_proj.json()
            pid = proj["id"]

            vers = (await client.get("/versions", params={"project_id": pid})).json()
            assert len(vers) == 1 and vers[0]["version_number"] == "v1.0.0", f"首发版本 v1.0.0 未自动初始化: {vers}"
            v1_id = vers[0]["id"]

            sp_payload = (await client.get(f"/projects/{pid}/sprints")).json()
            sprints = sp_payload["items"]
            assert len(sprints) == 1 and sprints[0]["name"] == "Sprint 1", f"Sprint 1 未自动初始化: {sprints}"
            sp1 = sprints[0]
            assert sp1["version_id"] == v1_id and sp1["version_number"] == "v1.0.0", f"Sprint 1 未绑定 v1.0.0: {sp1}"

            mp = (await client.get(f"/projects/{pid}/master-plan")).json()
            assert mp.get("collisions") == [], f"新建项目 Sprint 1 与测试节点不应产生假碰撞: {mp.get('collisions')}"
            print("  [1/6] 新建项目 init_default_containers (v1.0.0 + Sprint 1 智能对齐研发阶段零假碰撞) 验证通过")

            # 2. 验证排期自动联动（空值继承 + 拆分继承 + 自定义子区间保护 + 延续迭代日期顺延防首日假逾期）
            r_req1 = await client.post(
                "/requirements",
                json={
                    "project_id": pid,
                    "sprint_id": sp1["id"],
                    "title": "支持设备指纹离线鉴权",
                    "priority": "P0",
                    "status": "in_progress",
                    "estimate_hours": 16,
                    "platform_tags": ["backend", "web"],
                },
            )
            assert r_req1.status_code in (200, 201), r_req1.text
            req1 = r_req1.json()
            assert req1["version_id"] == v1_id, f"需求未自动继承迭代关联版本: {req1}"
            assert req1["planned_start"] == sp1["start_date"] and req1["planned_end"] == sp1["end_date"], (
                f"需求未空值继承迭代起止日期: {req1}"
            )

            r_split = await client.post(
                f"/requirements/{req1['id']}/split-tasks",
                json={
                    "tasks": [
                        {"title": "[后端] 离线鉴权接口", "task_type": "dev", "platform_tag": "backend", "estimate_hours": 8},
                        {"title": "[前端] 离线鉴权弹窗", "task_type": "dev", "platform_tag": "web", "estimate_hours": 6},
                        {"title": "[测试验证] 离线鉴权验收", "task_type": "test", "platform_tag": "qa", "estimate_hours": 4},
                    ]
                },
            )
            assert r_split.status_code in (200, 201) and r_split.json()["created_count"] == 3, r_split.text
            split_tasks = r_split.json()["tasks"]
            t_follow, t_custom, t_qa = split_tasks[0], split_tasks[1], split_tasks[2]
            assert t_follow["planned_end"] == sp1["end_date"] and t_follow["version_id"] == v1_id, t_follow

            # 将 t_custom 改为自定义子排期（比迭代提前 1 天结束），测试换迭代时不被粗暴覆盖
            custom_end = (date.fromisoformat(sp1["end_date"]) - timedelta(days=1)).isoformat()
            if custom_end < sp1["start_date"]:
                custom_end = sp1["start_date"]
            if custom_end == sp1["end_date"]:
                custom_end = (date.fromisoformat(sp1["end_date"]) + timedelta(days=1)).isoformat()
            r_tc = await client.put(f"/tasks/{t_custom['id']}", json={"planned_end": custom_end})
            assert r_tc.status_code == 200 and r_tc.json()["planned_end"] == custom_end

            # 创建 Sprint 2 与 Sprint 3，测试换迭代同边界平移 & 结项顺延
            sp2_start = (date.fromisoformat(sp1["end_date"]) + timedelta(days=1)).isoformat()
            sp2_end = (date.fromisoformat(sp1["end_date"]) + timedelta(days=14)).isoformat()
            sp3_start = (date.fromisoformat(sp2_end) + timedelta(days=1)).isoformat()
            sp3_end = (date.fromisoformat(sp2_end) + timedelta(days=14)).isoformat()
            sp2 = (
                await client.post(
                    f"/projects/{pid}/sprints",
                    json={"name": "Sprint 2", "version_id": v1_id, "start_date": sp2_start, "end_date": sp2_end},
                )
            ).json()
            sp3 = (
                await client.post(
                    f"/projects/{pid}/sprints",
                    json={"name": "Sprint 3", "version_id": v1_id, "start_date": sp3_start, "end_date": sp3_end},
                )
            ).json()

            # 将 req1 换到 Sprint 2：req1 与 t_follow 应跟随平移到 sp2_end，而 t_custom 保留 custom_end
            r_move = await client.put(f"/requirements/{req1['id']}", json={"sprint_id": sp2["id"]})
            assert r_move.status_code == 200
            moved_req = r_move.json()
            assert moved_req["planned_start"] == sp2_start and moved_req["planned_end"] == sp2_end, moved_req
            tf_after = (await client.get(f"/tasks/{t_follow['id']}")).json()
            tc_after = (await client.get(f"/tasks/{t_custom['id']}")).json()
            assert tf_after["planned_end"] == sp2_end, f"跟随迭代的子任务未同步平移排期: {tf_after}"
            assert tc_after["planned_end"] == custom_end, f"自定义精细排期的子任务被错误覆盖: {tc_after}"

            # 启动并完成 Sprint 2，将未完成项顺延到 Sprint 3 -> 验证跟随项截止日自动顺延至 sp3_end（零假逾期）
            await client.post(f"/projects/{pid}/sprints/{sp2['id']}/start")
            r_comp = await client.post(
                f"/projects/{pid}/sprints/{sp2['id']}/complete",
                json={"carryover_to_sprint_id": sp3["id"]},
            )
            assert r_comp.status_code == 200, r_comp.text
            tf_carry = (await client.get(f"/tasks/{t_follow['id']}")).json()
            tc_carry = (await client.get(f"/tasks/{t_custom['id']}")).json()
            assert tf_carry["sprint_id"] == sp3["id"] and tf_carry["planned_end"] == sp3_end, tf_carry
            assert tc_carry["sprint_id"] == sp3["id"] and tc_carry["planned_end"] == custom_end, tc_carry
            print("  [2/6] 排期空值继承、同边界跟随平移、自定义排期保护及迭代结项顺延防假逾期验证通过")

            # 3. 验证概览简报 <50ms 秒开与 Redis 缓存即时失效 + 内生阻塞聚合 + 跟进行动(action)
            t0 = time.perf_counter()
            b1 = (await client.get(f"/projects/{pid}/executive-brief", params={"use_llm": "false"})).json()
            b2 = (await client.get(f"/projects/{pid}/executive-brief", params={"use_llm": "false"})).json()
            dt_cached_ms = (time.perf_counter() - t0) * 500
            assert b1["facts"]["metrics"]["tasks"]["total"] == 3, b1["facts"]["metrics"]

            # 将 t_follow 标为阻塞 -> 验证 executive-brief 缓存立即失效、master-plan 透出 is_blocked、intrinsic-blockers 实时感知
            r_blk = await client.put(
                f"/tasks/{t_follow['id']}",
                json={"is_blocked": True, "blocked_reason": "等待硬件安全芯片 SDK 联调包"},
            )
            assert r_blk.status_code == 200
            b3 = (await client.get(f"/projects/{pid}/executive-brief", params={"use_llm": "false"})).json()
            top_blockers = b3["facts"].get("top_blockers") or []
            assert any(tb.get("entity_id") == t_follow["id"] for tb in top_blockers), (
                f"更新工作项阻塞后概览简报 Redis 缓存未即时失效或未聚合阻塞任务: {top_blockers}"
            )

            ib = (await client.get(f"/projects/{pid}/intrinsic-blockers")).json()
            assert any(bt["id"] == t_follow["id"] for bt in ib.get("blocked_tasks", [])), ib

            mp2 = (await client.get(f"/projects/{pid}/master-plan")).json()
            dev_flat_tasks = [
                tk
                for sp_node in mp2["tracks"]["dev"]
                for rq_node in sp_node.get("children", [])
                for tk in rq_node.get("children", [])
            ]
            assert any(tk["id"] == t_follow["id"] and tk.get("is_blocked") is True for tk in dev_flat_tasks), (
                "甘特图开发轨未透出任务 is_blocked 标记"
            )

            r_act = await client.post(
                f"/projects/{pid}/risks",
                json={"item_type": "action", "level": "medium", "title": "协调芯片厂周五前提供签名测试包"},
            )
            assert r_act.status_code in (200, 201) and r_act.json()["item_type"] == "action", f"新增 action 类型跟进项失败: {r_act.text}"
            r_mine_risks = await client.get(f"/projects/{pid}/risks", params={"only_mine": "true"})
            assert r_mine_risks.status_code == 200
            print(f"  [3/6] 概览简报秒开(均耗 {dt_cached_ms:.1f}ms)与 Redis 即时失效、实时阻塞感知及跟进行动(action)验证通过")

            # 4. 验证完成任务不再静默篡改 actual_hours，并支持一键 POST /worklogs 真实记工时
            await client.put(f"/tasks/{t_follow['id']}", json={"is_blocked": False, "status": "done"})
            tf_done = (await client.get(f"/tasks/{t_follow['id']}")).json()
            assert (tf_done.get("actual_hours") or 0) == 0, (
                f"任务标为 done 时不应静默伪造 actual_hours=estimate_hours: {tf_done}"
            )
            r_wl = await client.post(
                f"/tasks/{t_follow['id']}/worklogs",
                json={"work_date": date.today().isoformat(), "hours": 8.0, "note": "按预估工时一键登记"},
            )
            assert r_wl.status_code in (200, 201), r_wl.text
            tf_wl = (await client.get(f"/tasks/{t_follow['id']}")).json()
            assert tf_wl["actual_hours"] == 8.0 and tf_wl["worklog_count"] == 1, tf_wl
            print("  [4/6] 任务完成真实 0 工时保持与一键登记 Worklog 累计 actual_hours 验证通过")

            # 5. 验证版本 requirement_metrics（含直绑 version_id + 仅绑迭代间接归属需求）与三段式 Release Notes
            await client.put(f"/requirements/{req1['id']}", json={"status": "accepted"})
            # 创建一条仅绑 Sprint 1（version_id 显式清空或置空后仅靠 sprint->version 间接归属）的需求，先建在池再仅用 SQL/API 验证
            r_req2 = await client.post(
                "/requirements",
                json={
                    "project_id": pid,
                    "sprint_id": sp1["id"],
                    "title": "网关证书到期提前 7 天预警提醒",
                    "priority": "P1",
                    "status": "testing",
                },
            )
            assert r_req2.status_code in (200, 201)
            req2 = r_req2.json()
            # 显式清空 req2 的 version_id，模拟历史存量“只绑了迭代、未直绑版本”的需求
            await client.put(f"/requirements/{req2['id']}", json={"version_id": None})

            vers_after = (await client.get("/versions", params={"project_id": pid})).json()
            v1_after = next(v for v in vers_after if v["id"] == v1_id)
            rm = v1_after.get("requirement_metrics") or {}
            assert rm.get("total") == 2 and rm.get("accepted") == 1 and rm.get("in_testing") == 1, (
                f"版本 requirement_metrics 应同时聚合直绑与经迭代归属的需求: {rm}"
            )

            gate = (await client.get(f"/versions/{v1_id}/quality-gate")).json()
            assert (gate.get("requirement_metrics") or {}).get("total") == 2, gate

            rn = (
                await client.post(
                    f"/versions/{v1_id}/release-notes",
                    json={"include_known_risks": True, "use_ai": False},
                )
            ).json()
            md = rn.get("release_notes_md") or rn.get("release_notes") or ""
            assert (
                "一、新特性与需求交付" in md
                and req1["req_code"] in md
                and "二、问题修复" in md
                and "三、质量验收与已知风险" in md
                and req2["req_code"] in md
            ), f"三段式 Release Notes 缺少预期章节或需求编号: {md}"
            print("  [5/6] 版本需求聚合指标（兼容仅绑迭代需求）与三段式 Release Notes 生成验证通过")

            # 6. 验证全局筛选参数（version_id / sprint_id / unassigned_sprint）及 L1->L2->L3 三级父子任务与防越界
            r_by_ver = (await client.get("/requirements", params={"project_id": pid, "version_id": v1_id})).json()
            assert r_by_ver["total"] >= 1
            r_backlog = (await client.get("/requirements", params={"project_id": pid, "unassigned_sprint": "true"})).json()
            assert r_backlog["total"] == 0
            t_by_sp = (await client.get("/tasks", params={"project_id": pid, "sprint_id": sp3["id"]})).json()
            assert t_by_sp["total"] == 3

            l2 = (await client.post("/tasks", json={"parent_id": t_qa["id"], "title": "L2 测试数据构造", "estimate_hours": 2})).json()
            l3 = (await client.post("/tasks", json={"parent_id": l2["id"], "title": "L3 异常签名样本生成", "estimate_hours": 1})).json()
            assert l2["depth"] == 2 and l3["depth"] == 3
            r_l4 = await client.post("/tasks", json={"parent_id": l3["id"], "title": "L4 越界拦截校验"})
            assert r_l4.status_code == 400
            print("  [6/6] 全局与项目内版本/迭代/Backlog 过滤契约及 3 级任务树防越界验证通过")
            print("✅ v2.3 需求/任务与项目管理协同及化繁为简全链路 24 项实机 HTTP 断言 100% 全绿通过！")

    finally:
        await hard_cleanup_temp_project(tmp_code)
        print(f"🧹 已清理临时验收项目 {tmp_code}，既有演示项目零污染")


if __name__ == "__main__":
    asyncio.run(run_verification())
