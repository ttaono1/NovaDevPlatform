"""
飞书交互式卡片构建器（NovaDev 交互卡片规范）

覆盖 6 类核心卡片：
1. 缺陷/任务 1v1 指派交互卡（带「开始处理」「标记已解决」「派发给 Claude」「查看详情」原地 Patch 按钮）
2. 临近到期（橙色）& 任务已逾期（红色）提醒卡（对齐截图「任务已逾期」）
3. 每日个人任务状态汇总卡（对齐截图「今日任务状态」：未完成数、逾期清单、3天内到期清单、底部指标栏）
4. 执行自愈补丁验证通过审批卡（「采纳补丁并重跑」/「拒绝补丁」）
5. AI 助手 / Claude 会话台 2s 节流流式进度与结果卡
6. Claude 会话台 200ms 聚合交互审批卡（「允许一次」「本会话允许」「拒绝」及 AskUserQuestion 作答）
"""

from __future__ import annotations

from typing import Any


def build_task_assigned_card(
    *,
    entity_type: str,
    entity_id: str,
    display_num: str,
    title: str,
    status_label: str,
    priority: str,
    project_name: str = "",
    due_str: str = "未设置",
    actor_name: str = "",
    detail_url: str = "",
    actioned_note: str | None = None,
) -> dict[str, Any]:
    """1v1 私聊任务/缺陷指派交互卡片"""
    header_title = f"📌 新指派{'缺陷' if entity_type == 'defect' else '测试任务'} · {display_num}"
    elements: list[dict[str, Any]] = [
        {
            "tag": "div",
            "text": {
                "tag": "lark_md",
                "content": f"**{title}**" + (f"\n来自：{actor_name}" if actor_name else ""),
            },
        },
        {
            "tag": "div",
            "fields": [
                {"is_short": True, "text": {"tag": "lark_md", "content": f"**状态**\n{status_label}"}},
                {"is_short": True, "text": {"tag": "lark_md", "content": f"**优先级**\n{priority}"}},
                {"is_short": True, "text": {"tag": "lark_md", "content": f"**所属项目**\n{project_name or '-'}"}},
                {"is_short": True, "text": {"tag": "lark_md", "content": f"**截止时间**\n{due_str}"}},
            ],
        },
    ]

    if actioned_note:
        elements.append({"tag": "hr"})
        elements.append(
            {
                "tag": "note",
                "elements": [{"tag": "plain_text", "content": f"✅ {actioned_note}"}],
            }
        )
        if detail_url:
            elements.append(
                {
                    "tag": "action",
                    "actions": [
                        {
                            "tag": "button",
                            "text": {"tag": "plain_text", "content": "在 NovaDev 查看"},
                            "type": "default",
                            "url": detail_url,
                        }
                    ],
                }
            )
    else:
        actions: list[dict[str, Any]] = []
        if entity_type == "defect":
            actions.append(
                {
                    "tag": "button",
                    "text": {"tag": "plain_text", "content": "开始处理"},
                    "type": "primary",
                    "value": {
                        "action": "defect_transition",
                        "defect_id": entity_id,
                        "target_status": "处理中",
                    },
                }
            )
            actions.append(
                {
                    "tag": "button",
                    "text": {"tag": "plain_text", "content": "派发给 Claude"},
                    "type": "default",
                    "value": {
                        "action": "dispatch_to_claude",
                        "entity_type": "defect",
                        "entity_id": entity_id,
                    },
                }
            )
        if detail_url:
            actions.append(
                {
                    "tag": "button",
                    "text": {"tag": "plain_text", "content": "在 NovaDev 查看"},
                    "type": "default",
                    "url": detail_url,
                }
            )
        if actions:
            elements.append({"tag": "action", "actions": actions})

    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "wathet" if actioned_note else "blue",
            "title": {"tag": "plain_text", "content": header_title},
        },
        "elements": elements,
    }


def build_batch_defects_assigned_card(
    *,
    items: list[dict[str, str]],
    total_count: int,
    actor_name: str = "",
    todo_url: str = "",
    action_label: str = "批量指派",
) -> dict[str, Any]:
    """批量缺陷指派汇总 1v1 私聊卡片（同一接收人命中 >= 3 条时合并防刷屏）"""
    lines = []
    for item in items[:5]:
        num = item.get("defect_num") or "-"
        title = (item.get("title") or "").strip()
        if len(title) > 48:
            title = title[:47] + "…"
        sev = item.get("severity") or ""
        sev_badge = f"[{sev}] " if sev else ""
        lines.append(f"• **{num}** {sev_badge}{title}")
    if total_count > 5:
        lines.append(f"• ……另有 **{total_count - 5}** 条缺陷")

    elements: list[dict[str, Any]] = [
        {
            "tag": "div",
            "text": {
                "tag": "lark_md",
                "content": f"{actor_name or '同事'}向您{action_label}了 **{total_count} 条缺陷**：\n" + "\n".join(lines),
            },
        }
    ]
    if todo_url:
        elements.append(
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "前往我的待办处理"},
                        "type": "primary",
                        "url": todo_url,
                    }
                ],
            }
        )
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "blue",
            "title": {"tag": "plain_text", "content": f"📌 批量指派缺陷汇总 · 共 {total_count} 条"},
        },
        "elements": elements,
    }


def build_due_reminder_card(
    *,
    stage: str,  # "overdue" | "pre"
    title: str,
    status_label: str,
    priority: str,
    due_str: str,
    detail_url: str = "",
) -> dict[str, Any]:
    """临近到期（橙色）与任务已逾期（红色）提醒卡片（严格还原用户截图样式）"""
    is_overdue = stage == "overdue"
    header_text = "任务已逾期" if is_overdue else "任务临近到期"
    tip_text = "你有任务已逾期，请尽快处理。" if is_overdue else "你有任务将在 24 小时内到期，请及时跟进。"

    elements: list[dict[str, Any]] = [
        {"tag": "div", "text": {"tag": "plain_text", "content": tip_text}},
        {
            "tag": "div",
            "fields": [
                {"is_short": True, "text": {"tag": "lark_md", "content": f"**标题**\n{title}"}},
                {"is_short": True, "text": {"tag": "lark_md", "content": f"**状态**\n{status_label}"}},
                {"is_short": True, "text": {"tag": "lark_md", "content": f"**优先级**\n{priority}"}},
                {"is_short": True, "text": {"tag": "lark_md", "content": f"**截止时间**\n{due_str}"}},
            ],
        },
    ]
    if detail_url:
        elements.append(
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "在 NovaDev 查看"},
                        "type": "default",
                        "url": detail_url,
                    }
                ],
            }
        )

    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "red" if is_overdue else "orange",
            "title": {"tag": "plain_text", "content": header_text},
        },
        "elements": elements,
    }


def build_daily_task_digest_card(
    *,
    user_display_name: str,
    total_open: int,
    status_distribution_text: str,
    overdue_items: list[dict[str, str]],
    upcoming_items: list[dict[str, str]],
    dashboard_url: str = "",
) -> dict[str, Any]:
    """每日个人任务状态私聊汇总卡（严格还原用户截图「今日任务状态」布局）"""
    lines = [
        f"**{user_display_name}，你有 {total_open} 项未完成测试/缺陷工作项。**",
        f"状态分布：{status_distribution_text}",
    ]

    if overdue_items:
        lines.append(f"\n⚠️ **已逾期 {len(overdue_items)} 项**")
        for it in overdue_items[:10]:
            lines.append(f"· {it['title']}（{it['code']}，{it['status']}，截止 {it['due']}）")

    if upcoming_items:
        lines.append(f"\n⏰ **3 天内到期 {len(upcoming_items)} 项**")
        for it in upcoming_items[:10]:
            lines.append(f"· {it['title']}（{it['code']}，{it['status']}，截止 {it['due']}）")

    elements: list[dict[str, Any]] = [
        {"tag": "div", "text": {"tag": "lark_md", "content": "\n".join(lines)}},
        {"tag": "hr"},
        {
            "tag": "div",
            "fields": [
                {"is_short": True, "text": {"tag": "lark_md", "content": f"**未完成数**\n{total_open}"}},
                {"is_short": True, "text": {"tag": "lark_md", "content": f"**逾期数**\n{len(overdue_items)}"}},
                {"is_short": True, "text": {"tag": "lark_md", "content": f"**临近到期数**\n{len(upcoming_items)}"}},
            ],
        },
    ]
    if dashboard_url:
        elements.append(
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "打开工作台处理"},
                        "type": "primary",
                        "url": dashboard_url,
                    }
                ],
            }
        )

    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "blue",
            "title": {"tag": "plain_text", "content": "今日任务状态"},
        },
        "elements": elements,
    }


def build_self_healing_approval_card(
    *,
    attempt_id: str,
    execution_id: str,
    scenario_or_plan_name: str,
    failure_type: str,
    patch_summary_md: str,
    detail_url: str = "",
    decision_note: str | None = None,
) -> dict[str, Any]:
    """执行自愈补丁沙盒验证通过后的 1v1 责任人审批卡"""
    elements: list[dict[str, Any]] = [
        {
            "tag": "div",
            "text": {
                "tag": "lark_md",
                "content": (
                    f"**执行对象**：{scenario_or_plan_name}\n"
                    f"**失败分类**：`{failure_type}`（沙盒无回归验证已通过）\n\n"
                    f"**候选补丁摘要**：\n{patch_summary_md}"
                ),
            },
        }
    ]

    if decision_note:
        elements.append({"tag": "hr"})
        elements.append({"tag": "note", "elements": [{"tag": "plain_text", "content": decision_note}]})
    else:
        actions: list[dict[str, Any]] = [
            {
                "tag": "button",
                "text": {"tag": "plain_text", "content": "✅ 采纳补丁并重跑"},
                "type": "primary",
                "value": {
                    "action": "self_healing_decision",
                    "attempt_id": attempt_id,
                    "decision": "accepted",
                },
            },
            {
                "tag": "button",
                "text": {"tag": "plain_text", "content": "❌ 拒绝补丁"},
                "type": "danger",
                "value": {
                    "action": "self_healing_decision",
                    "attempt_id": attempt_id,
                    "decision": "rejected",
                },
            },
        ]
        if detail_url:
            actions.append(
                {
                    "tag": "button",
                    "text": {"tag": "plain_text", "content": "查看完整 Diff"},
                    "type": "default",
                    "url": detail_url,
                }
            )
        elements.append({"tag": "action", "actions": actions})

    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "green" if decision_note and "采纳" in decision_note else ("grey" if decision_note else "turquoise"),
            "title": {"tag": "plain_text", "content": "🩹 AI 自愈补丁待人工审批"},
        },
        "elements": elements,
    }


def build_ai_streaming_reply_card(
    *,
    title: str,
    actor_name: str,
    status: str,  # "running" | "done" | "failed"
    markdown_body: str,
    footer_note: str = "",
) -> dict[str, Any]:
    """内置助手与Claude 会话台 2s 节流流式更新结果卡（正文上限保护 ≤28KB）"""
    template_map = {"running": "blue", "done": "green", "failed": "red"}
    safe_md = (markdown_body or "正在思考并检索平台数据…")[:26000]
    elements: list[dict[str, Any]] = [
        {"tag": "markdown", "content": safe_md},
    ]
    if footer_note or actor_name:
        note_str = " · ".join(x for x in [f"发起人: {actor_name}" if actor_name else "", footer_note] if x)
        elements.append({"tag": "hr"})
        elements.append({"tag": "note", "elements": [{"tag": "plain_text", "content": note_str}]})

    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": template_map.get(status, "blue"),
            "title": {"tag": "plain_text", "content": title},
        },
        "elements": elements,
    }


def build_claude_aggregated_approval_card(
    *,
    session_title: str,
    run_id: str,
    pending_items: list[dict[str, Any]],
    resolved_items: list[dict[str, Any]],
) -> dict[str, Any]:
    """Claude 会话台单轮 Run 200ms 去抖聚合交互审批卡片（最多展示 3 条待审 + 3 条已处理）"""
    elements: list[dict[str, Any]] = []

    for item in pending_items[:3]:
        appr_id = str(item["id"])
        tool_name = item.get("tool_name") or "Tool"
        summary = (item.get("summary") or "")[:600]
        is_readonly = bool(item.get("allow_session_scope", False))
        elements.append(
            {
                "tag": "div",
                "text": {"tag": "lark_md", "content": f"🔒 **待审批工具：`{tool_name}`**\n```text\n{summary}\n```"},
            }
        )
        btns: list[dict[str, Any]] = [
            {
                "tag": "button",
                "text": {"tag": "plain_text", "content": "允许一次"},
                "type": "primary",
                "value": {"action": "claude_approval", "approval_id": appr_id, "decision": "allow_once"},
            }
        ]
        if is_readonly:
            btns.append(
                {
                    "tag": "button",
                    "text": {"tag": "plain_text", "content": "本会话总允许"},
                    "type": "default",
                    "value": {"action": "claude_approval", "approval_id": appr_id, "decision": "allow_session"},
                }
            )
        btns.append(
            {
                "tag": "button",
                "text": {"tag": "plain_text", "content": "拒绝"},
                "type": "danger",
                "value": {"action": "claude_approval", "approval_id": appr_id, "decision": "deny"},
            }
        )
        elements.append({"tag": "action", "actions": btns})
        elements.append({"tag": "hr"})

    if resolved_items:
        hist_lines = [
            f"· `{r.get('tool_name')}` → **{r.get('decision_label')}**（{r.get('by', '')}）"
            for r in resolved_items[-3:]
        ]
        elements.append({"tag": "div", "text": {"tag": "lark_md", "content": "\n".join(hist_lines)}})

    if not elements:
        elements.append({"tag": "div", "text": {"tag": "plain_text", "content": "当前所有工具审批已处理完毕。"}})

    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "orange" if pending_items else "green",
            "title": {
                "tag": "plain_text",
                "content": f"🛡️ Claude 审批 · {session_title}（待审 {len(pending_items)}）",
            },
        },
        "elements": elements,
    }
