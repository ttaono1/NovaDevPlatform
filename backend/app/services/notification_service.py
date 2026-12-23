import json
import time
import hmac
import hashlib
import base64
import uuid
from typing import Any, Dict, List, Optional
import httpx
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession
from datetime import datetime

from app.models.defect import Defect, DefectNotificationConfig, UserDefectPreference, DefectState
from app.models.config import NotificationChannel
from app.models.user import User
from app.core.config import settings

class NotificationService:
    DEFAULT_TEMPLATES = {
        "defect_created": "【新缺陷提醒】\n编号: {{编号}}\n标题: {{标题}}\n等级: {{等级}}\n创建人: {{创建人}}\n时间: {{创建时间}}\n详情: {{详情链接}}\n请关注: {{当前责任人}}",
        "defect_opened": "【新缺陷提醒】\n编号: {{编号}}\n标题: {{标题}}\n等级: {{等级}}\n创建人: {{创建人}}\n时间: {{创建时间}}\n详情: {{详情链接}}\n请关注: {{当前责任人}}",
        "status_changed": "【缺陷状态变更】\n编号: {{编号}}\n标题: {{标题}}\n状态: {{状态}}\n更新时间: {{创建时间}}\n详情: {{详情链接}}\n请关注: {{当前责任人}}",
        "manual_notify": "【缺陷催办提醒】\n您有一个缺陷需要及时处理：\n编号: {{编号}}\n标题: {{标题}}\n等级: {{等级}}\n状态: {{状态}}\n详情: {{详情链接}}\n请关注: {{当前责任人}}",
        "todo_reminder": "【今日缺陷待办汇总】\n各成员待办统计如下：\n{{汇总列表}}\n\n请各负责人及时跟进处理。"
    }

    @classmethod
    async def _get_tenant_frontend_url(cls, tenant_id, db: AsyncSession) -> str:
        """
        获取租户全局的前端链接基准地址。
        扫描该租户所有通知配置的 extra_config.frontend_url，
        只要任意一个模板保存过该地址，所有通知类型都共享使用，
        避免用户必须逐个保存每个模板才能生效的问题。
        """
        import logging
        logger = logging.getLogger(__name__)
        
        target_tenant_id = tenant_id
        if isinstance(tenant_id, str):
            try:
                target_tenant_id = uuid.UUID(tenant_id)
            except Exception as e:
                logger.error(f"Failed to convert tenant_id '{tenant_id}' to UUID: {e}")
                
        logger.info(f"🔍 [get_frontend_url] Querying notification configs for tenant: {target_tenant_id}")
        
        stmt = select(DefectNotificationConfig).where(
            DefectNotificationConfig.tenant_id == target_tenant_id
        )
        result = await db.execute(stmt)
        configs = result.scalars().all()
        
        logger.info(f"🔍 [get_frontend_url] Found {len(configs)} configs for tenant {target_tenant_id}")
        for c in configs:
            extra = c.extra_config or {}
            url = extra.get("frontend_url", "").strip()
            logger.info(f"🔍 [get_frontend_url] Config ID: {c.id}, Event: {c.event_type}, url in db: '{url}'")
            if url:
                resolved_url = url.rstrip("/")
                logger.info(f"🔍 [get_frontend_url] Resolved to URL from database: {resolved_url}")
                return resolved_url
        
        # 所有配置都没有设置，回退到环境变量
        fallback_url = settings.frontend_url.rstrip("/")
        logger.info(f"🔍 [get_frontend_url] No valid URL found in db, fallback to settings.frontend_url: {fallback_url}")
        return fallback_url

    @staticmethod
    def _render_template(template: str, variables: Dict[str, Any]) -> str:
        """
        简单的模版渲染逻辑，支持 {{var}} 格式
        """
        for key, value in variables.items():
            placeholder = f"{{{{{key}}}}}"
            template = template.replace(placeholder, str(value if value is not None else ""))
        return template

    @staticmethod
    def _gen_sign(secret: str, timestamp: int) -> str:
        """
        生成飞书 Webhook 签名
        """
        string_to_sign = f"{timestamp}\n{secret}"
        hmac_code = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
        sign = base64.b64encode(hmac_code).decode("utf-8")
        return sign

    @classmethod
    async def send_feishu_webhook(
        cls, 
        webhook_url: str, 
        content: str, 
        event_type: str,
        title: str = "缺陷通知",
        secret: Optional[str] = None
    ):
        """
        发送飞书 Webhook 通知 (标准文本格式，作为备选/回退方案)
        """
        if not webhook_url:
            return None

        # 确保首行包含关键词以绕过飞书 Webhook 校验
        keyword = "【缺陷】"
        header_title = title if keyword in title else f"{keyword}{title}"
        
        import re
        processed_content = content
        # 将 <at email="..." name="..."> 转换为飞书标准文本 @
        processed_content = re.sub(
            r'<at email="([^"]+)" name="([^"]+)"></at>',
            r'<at email="\1">\2</at>',
            processed_content
        )

        full_text = f"{header_title}\n{'-'*20}\n{processed_content}"

        payload = {
            "msg_type": "text",
            "content": {
                "text": full_text
            }
        }
        
        if secret:
            timestamp = int(time.time())
            payload["timestamp"] = str(timestamp)
            payload["sign"] = cls._gen_sign(secret, timestamp)

        async with httpx.AsyncClient() as client:
            try:
                print(f"DEBUG: Sending Feishu Text to {webhook_url}, Payload: {json.dumps(payload, ensure_ascii=False)}")
                resp = await client.post(webhook_url, json=payload, timeout=10.0)
                print(f"DEBUG: Feishu Response: {resp.status_code} - {resp.text}")
                resp.raise_for_status()
                return resp.json()
            except Exception as e:
                print(f"Failed to send Feishu notification: {e}")
                return None

    @classmethod
    def _sanitize_card_at_tags(cls, data: Any, *, force_downgrade: bool = False) -> Any:
        """
        处理飞书卡片中的 at 标签。
        - 默认保留所有合法企业邮箱的 `<at email="..."></at>`，以支持在飞书群内真正 @ 到责任人；
        - 若设置了环境变量 `FEISHU_AT_EMAIL_DOMAINS`（逗号分隔白名单域名），则仅放行白名单域名；
        - 对明显的测试/占位邮箱（`.local`、`localhost`、`example.com`、`test.com` 等）或 `force_downgrade=True` 时，
          优雅降级替换为 `**@name**`，避免因通讯录查无此人（如 ErrCode: 11246）导致整条卡片发送失败。
        """
        if isinstance(data, dict):
            return {k: cls._sanitize_card_at_tags(v, force_downgrade=force_downgrade) for k, v in data.items()}
        elif isinstance(data, list):
            return [cls._sanitize_card_at_tags(item, force_downgrade=force_downgrade) for item in data]
        elif isinstance(data, str):
            import os
            import re

            raw_domains = os.getenv("FEISHU_AT_EMAIL_DOMAINS", "").strip()
            allowed_domains = [
                d.strip().lower().lstrip("@")
                for d in raw_domains.split(",")
                if d.strip()
            ]
            placeholder_domains = {
                "example.com",
                "example.org",
                "example.net",
                "test.com",
                "localhost",
                "invalid",
            }

            def replace_match(match):
                email = match.group(1).lower().strip()
                name = match.group(2)
                if force_downgrade or not email or "@" not in email:
                    return f"**@{name}**"

                local_part, _, domain = email.partition("@")
                is_invalid_domain = (
                    not local_part
                    or not domain
                    or "." not in domain
                    or domain.endswith(".local")
                    or domain.endswith(".localhost")
                    or domain.endswith(".invalid")
                    or domain in placeholder_domains
                    or "example.com" in domain
                    or domain.startswith("test.")
                    or "testops" in domain
                )
                if is_invalid_domain:
                    return f"**@{name}**"

                if allowed_domains and not any(
                    domain == d or domain.endswith(f".{d}") for d in allowed_domains
                ):
                    return f"**@{name}**"

                return f'<at email="{email}" name="{name}"></at>'

            return re.sub(
                r'<at email="([^"]+)" name="([^"]+)"></at>',
                replace_match,
                data,
            )
        return data

    @classmethod
    async def send_feishu_interactive_card(
        cls,
        webhook_url: str,
        card_content: Dict[str, Any],
        secret: Optional[str] = None
    ):
        """
        发送飞书交互式卡片消息 (推荐方案，外观最精美)。
        若因通讯录查无某邮箱触发飞书错误码 11246，自动降级为纯文本 **@name** 重试一次，确保 100% 送达。
        """
        if not webhook_url:
            return None

        async def _post_card(card_obj: Dict[str, Any]):
            payload: Dict[str, Any] = {
                "msg_type": "interactive",
                "card": card_obj,
            }
            if secret:
                timestamp = int(time.time())
                payload["timestamp"] = str(timestamp)
                payload["sign"] = cls._gen_sign(secret, timestamp)
            print(f"DEBUG: Sending Feishu Card to {webhook_url}, Payload: {json.dumps(payload, ensure_ascii=False)}")
            resp = await client.post(webhook_url, json=payload, timeout=10.0)
            print(f"DEBUG: Feishu Response: {resp.status_code} - {resp.text}")
            resp.raise_for_status()
            return resp.json()

        sanitized_card = cls._sanitize_card_at_tags(card_content)

        async with httpx.AsyncClient() as client:
            try:
                res_json = await _post_card(sanitized_card)
                # 若飞书返回 ErrCode 11246（卡片中 <at email=...> 查无此人），自动降级为 **@name** 重试一次
                err_code = res_json.get("code") if isinstance(res_json, dict) else None
                if err_code is None and isinstance(res_json, dict):
                    err_code = res_json.get("StatusCode")
                if err_code == 11246:
                    print("WARN: Feishu card rejected with code 11246 (unmatched @email), retrying with downgraded @name")
                    fallback_card = cls._sanitize_card_at_tags(card_content, force_downgrade=True)
                    return await _post_card(fallback_card)
                return res_json
            except Exception as e:
                print(f"Failed to send Feishu card: {e}")
                return None

    @classmethod
    def _build_defect_card_payload(
        cls, 
        defect: Defect, 
        title: str, 
        message_text: str,
        at_mentions: str,
        frontend_url: str = None,
        event_type: str = None
    ) -> Dict[str, Any]:
        """
        构造缺陷消息卡片 JSON 结构
        """
        # 根据严重程度选择颜色模板
        color_map = {
            "P0": "red",
            "P1": "orange",
            "P2": "yellow",
            "P3": "blue",
            "P4": "grey",
            "紧急": "red",
            "高": "orange",
            "中": "blue",
            "低": "grey"
        }
        header_color = color_map.get(defect.severity, "wathet")

        # 处理细节链接
        base_url = (frontend_url or settings.frontend_url).rstrip("/")
        detail_url = f"{base_url}/defects/{defect.defect_num or defect.id}"

        # 构造卡片结构，采用与待办汇总一致的单 Markdown 块渲染样式，使大段内容格式呈现更加整齐、自然
        card = {
            "header": {
                "title": {
                    "tag": "plain_text",
                    "content": f"【缺陷】{title}"
                },
                "template": header_color
            },
            "elements": [
                {
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": message_text
                    }
                },
                {
                    "tag": "action",
                    "actions": [
                        {
                            "tag": "button",
                            "text": {
                                "tag": "plain_text",
                                "content": "查看详情"
                            },
                            "type": "primary",
                            "url": detail_url
                        }
                    ]
                }
            ],
            "config": {
                "wide_screen_mode": True
            }
        }
        return card

    @staticmethod
    def _hex_to_emoji(hex_color: str) -> str:
        """
        将颜色值（十六进制或单词）转换为最接近的圆形 Emoji
        """
        if not hex_color:
            return "⚪"
        color_str = hex_color.upper().strip()
        
        # 1. 精确匹配常见颜色单词或十六进制
        mapping = {
            "RED": "🔴", "#F5222D": "🔴", "#FF4D4F": "🔴", "#CF1322": "🔴", "#A8071A": "🔴",
            "ORANGE": "🟠", "#FA8C16": "🟠", "#FFA940": "🟠",
            "YELLOW": "🟡", "#FADB14": "🟡", "#FFEC3D": "🟡",
            "GREEN": "🟢", "#52C41A": "🟢", "#73D13D": "🟢",
            "BLUE": "🔵", "#1890FF": "🔵", "#40A9FF": "🔵", "#096DD9": "🔵",
            "PURPLE": "🟣", "#722ED1": "🟣", "#9254DE": "🟣",
        }
        if color_str in mapping:
            return mapping[color_str]

        # 2. 如果是十六进制，尝试基于 RGB 分量的简易逻辑判断
        if color_str.startswith('#'):
            try:
                clean_hex = color_str.lstrip('#')
                if len(clean_hex) == 3:
                    clean_hex = ''.join([c*2 for c in clean_hex])
                if len(clean_hex) == 6:
                    r = int(clean_hex[0:2], 16)
                    g = int(clean_hex[2:4], 16)
                    b = int(clean_hex[4:6], 16)
                    if r > 150 and r > g * 1.5 and r > b * 1.5: return "🔴"
                    if b > 150 and b > r * 1.2 and b > g * 1.2: return "🔵"
                    if g > 150 and g > r * 1.2 and g > b * 1.2: return "🟢"
                    if r > 200 and g > 100:
                        return "🟠" if r > g * 1.2 else "🟡"
            except Exception:
                pass

        # 3. 最后的兜底
        if color_str.startswith("#F") or color_str.startswith("#E") or color_str.startswith("#D") or color_str.startswith("#C"): 
            return "🔴" 
        
        return "⚪"

    @classmethod
    async def trigger_defect_notification(
        cls, 
        defect: Defect, 
        event_type: str, 
        db: AsyncSession
    ):
        """
        触发缺陷相关通知
        """
        # 1. 获取该租户下针对此事件的模版配置
        print(f"DEBUG: Triggering defect notification. Event: {event_type}, Defect ID: {defect.id}, Tenant ID: {defect.tenant_id}")
        stmt = select(DefectNotificationConfig).where(
            DefectNotificationConfig.tenant_id == defect.tenant_id,
            DefectNotificationConfig.event_type == event_type
        )
        res = await db.execute(stmt)
        config = res.scalar_one_or_none()
        print(f"DEBUG: Found custom config: {config is not None}")
        
        # 1.1 确定使用的模版内容
        if config and not config.enabled:
            print(f"DEBUG: Notification for event {event_type} is disabled. Skipping.")
            return

        template_content = None
        if event_type == "defect_opened":
            # 如果有自定义配置且模板内容非空，使用其自定义内容；否则默认使用 defect_created 的配置/模版
            if config and config.template_content and config.template_content.strip():
                template_content = config.template_content
            else:
                created_stmt = select(DefectNotificationConfig).where(
                    DefectNotificationConfig.tenant_id == defect.tenant_id,
                    DefectNotificationConfig.event_type == "defect_created"
                )
                created_res = await db.execute(created_stmt)
                created_config = created_res.scalar_one_or_none()
                if created_config and created_config.template_content and created_config.template_content.strip():
                    template_content = created_config.template_content
                else:
                    template_content = cls.DEFAULT_TEMPLATES.get("defect_created")
        else:
            if config:
                template_content = config.template_content
            else:
                template_content = cls.DEFAULT_TEMPLATES.get(event_type)
            
        if not template_content:
            return

        # 2. 准备变量
        reporter_name = defect.reporter.full_name or defect.reporter.username if defect.reporter else "未知"
        testers_name = ", ".join([u.full_name or u.username for u in defect.testers])
        developers_name = ", ".join([u.full_name or u.username for u in defect.developers])

        # 处理 @当前责任人 (@assignees)
        at_mentions = ""
        target_users = list(defect.assignees)
        
        # 补全逻辑：如果是状态变更且没有指定下一步责任人，则提及报告人或测试人关注
        if not target_users and event_type == "status_changed":
            if defect.reporter:
                target_users.append(defect.reporter)
            # 也可以根据业务逻辑增加 testers
        
        for user in target_users:
            if user.email:
                name = user.full_name or user.username
                at_mentions += f"<at email=\"{user.email}\" name=\"{name}\"></at> "
        
        # 1.3 动态获取系统中配置的等级与状态颜色标识
        from app.models.defect import DefectSeverity, DefectState
        
        # 获取所有严重程度配置
        severity_stmt = select(DefectSeverity)
        sev_res = await db.execute(severity_stmt)
        severities = sev_res.scalars().all()
        level_icons = {s.name: f"{cls._hex_to_emoji(s.color)} {s.name}" for s in severities}
        
        # 获取所有状态配置
        state_stmt = select(DefectState)
        st_res = await db.execute(state_stmt)
        states = st_res.scalars().all()
        # 预设一些状态特有的 Emoji 覆盖
        status_icon_map = {"新建": "🆕", "已修复": "✅", "已完成": "🏁", "已关闭": "❌", "挂起": "⏳"}
        status_icons = {s.name: f"{status_icon_map.get(s.name, cls._hex_to_emoji(s.color))} {s.name}" for s in states}
        # 3. 获取消息展示格式 (默认回退到富文本以减少打扰)
        extra = config.extra_config or {} if config else {}
        msg_format = extra.get("msg_format") or extra.get("format") or "text"
        
        # 使用租户全局共享的前端链接地址（从任意一个通知配置中读取）
        custom_frontend_url = await cls._get_tenant_frontend_url(defect.tenant_id, db)

        variables = {
            "编号": defect.defect_num or "N/A",
            "标题": defect.title,
            "状态": status_icons.get(defect.status, defect.status),
            "等级": level_icons.get(defect.severity, defect.severity),
            "创建时间": defect.created_at.strftime("%Y-%m-%d %H:%M:%S") if defect.created_at else "N/A",
            "创建人": reporter_name,
            "测试责任人": testers_name,
            "开发责任人": developers_name,
            "详情链接": f"{custom_frontend_url}/defects/{defect.defect_num or defect.id}",
            "当前责任人": at_mentions.strip()
        }

        # 4. 渲染消息内容 (不同场景)
        message_text = cls._render_template(template_content, variables)
        
        # 5. 准备标题
        is_custom_opened = False
        if event_type == "defect_opened" and config and config.template_content and config.template_content.strip():
            is_custom_opened = True

        title_map = {
            "defect_created": "新缺陷创建",
            "defect_opened": "缺陷打开提醒" if is_custom_opened else "新缺陷创建",
            "status_changed": "缺陷状态变更",
            "manual_notify": "缺陷催办提醒"
        }
        msg_title = title_map.get(event_type, "缺陷通知")
        
        # 6. 构造卡片 JSON (如果启用卡片模式)
        card_payload = None
        if msg_format == "interactive":
            card_payload = cls._build_defect_card_payload(
                defect, 
                msg_title, 
                message_text, 
                at_mentions.strip(),
                frontend_url=custom_frontend_url,
                event_type=event_type
            )

        # 7. 查找并发送到启用了 "defect_notification" 或对应事件的飞书渠道
        channel_stmt = select(NotificationChannel).where(
            NotificationChannel.tenant_id == defect.tenant_id,
            NotificationChannel.enabled == True,
            NotificationChannel.type == "feishu"
        )
        channels_res = await db.execute(channel_stmt)
        channels = channels_res.scalars().all()
        
        for channel in channels:
            # 检查渠道是否订阅了该事件。如果配置了细粒度开关，则以细粒度为准；否则以总开关为准。
            has_fine_grained = any(sub in channel.events for sub in ["defect_created", "status_changed", "defect_opened", "manual_notify", "todo_reminder"])
            if has_fine_grained:
                is_subscribed = event_type in channel.events
            else:
                is_subscribed = "defect_notification" in channel.events

            if is_subscribed:
                if msg_format == "interactive":
                    await cls.send_feishu_interactive_card(
                        webhook_url=channel.webhook,
                        card_content=card_payload,
                        secret=channel.secret
                    )
                else:
                    await cls.send_feishu_webhook(
                        webhook_url=channel.webhook, 
                        content=message_text, 
                        event_type=event_type,
                        title=msg_title,
                        secret=channel.secret
                    )

    @classmethod
    async def send_tenant_todo_summaries(cls, db: Optional[AsyncSession] = None, tenant_id: Optional[uuid.UUID] = None):
        """
        全量执行租户待办汇总定时任务
        1. 获取所有(或指定)租户的 todo_reminder 配置
        2. 聚合该租户下所有未关闭缺陷
        3. 过滤退订用户
        4. 发送汇总消息
        """
        if db is None:
            # 如果没有传入 db，则内部开启新 session
            from app.core.database import async_session_factory
            async with async_session_factory() as session:
                return await cls.send_tenant_todo_summaries(session, tenant_id)
                
        # 1. 查找启用了 todo_reminder 的配置
        stmt = select(DefectNotificationConfig).where(
            DefectNotificationConfig.event_type == "todo_reminder",
            DefectNotificationConfig.enabled == True
        )
        if tenant_id:
            stmt = stmt.where(DefectNotificationConfig.tenant_id == tenant_id)
        
        configs_res = await db.execute(stmt)
        configs = configs_res.scalars().all()
        
        for config in configs:
            tid = config.tenant_id
            extra = config.extra_config or {}
            msg_format = extra.get("msg_format") or extra.get("format") or "text"  # 兼容 format 并回退到富文本
            
            # 2. 获取该租户所有未关闭状态
            state_stmt = select(DefectState).where(
                DefectState.tenant_id == tid,
                DefectState.is_closed == False
            )
            state_res = await db.execute(state_stmt)
            open_states = [s.name for s in state_res.scalars().all()]
            if not open_states:
                continue
                
            # 3. 获取所有未关闭缺陷，并预加载负责人
            defect_stmt = select(Defect).where(
                Defect.tenant_id == tid,
                Defect.status.in_(open_states)
            ).options(selectinload(Defect.assignees))
            defect_res = await db.execute(defect_stmt)
            all_open_defects = defect_res.scalars().all()
            
            if not all_open_defects:
                continue
                
            # 4. 统计每位成员的待办数
            user_counts = {} # {user_id: {"name": str, "email": str, "count": int}}
            for d in all_open_defects:
                for user in d.assignees:
                    if user.id not in user_counts:
                        user_counts[user.id] = {
                            "name": user.full_name or user.username,
                            "email": user.email,
                            "count": 0,
                            "status_counts": {}
                        }
                    user_counts[user.id]["count"] += 1
                    status_name = d.status
                    user_counts[user.id]["status_counts"][status_name] = user_counts[user.id]["status_counts"].get(status_name, 0) + 1
            
            if not user_counts:
                continue
                
            # 5. 过滤退订设置
            pref_stmt = select(UserDefectPreference).where(
                UserDefectPreference.tenant_id == tid,
                UserDefectPreference.user_id.in_(list(user_counts.keys()))
            )
            pref_res = await db.execute(pref_stmt)
            prefs = {p.user_id: p.todo_reminder_enabled for p in pref_res.scalars().all()}
            
            final_summaries = []
            for uid, info in user_counts.items():
                if prefs.get(uid, True): # 默认开启
                    at_tag = f"<at email=\"{info['email']}\" name=\"{info['name']}\"></at>" if info['email'] else info['name']
                    
                    status_details = []
                    for st, ct in sorted(info['status_counts'].items(), key=lambda x: x[1], reverse=True):
                        status_details.append(f"{st} {ct}条")
                    detail_str = "，".join(status_details)
                    
                    final_summaries.append(f"{at_tag} (共{info['count']}条：{detail_str})")
            
            if not final_summaries:
                continue
            
            # 6. 渲染内容
            template = config.template_content or cls.DEFAULT_TEMPLATES["todo_reminder"]
            summary_content = "\n".join(final_summaries)
            message_text = cls._render_template(template, {"汇总列表": summary_content})
            
            # 7. 构造卡片 (如果需要)
            card_payload = None
            if msg_format == "interactive":
                card_payload = {
                    "header": {
                        "title": {"tag": "plain_text", "content": "【缺陷】每日待办汇总"},
                        "template": "blue"
                    },
                    "elements": [
                        {
                            "tag": "div",
                            "text": {"tag": "lark_md", "content": message_text}
                        }
                    ]
                }

            # 8. 发送
            channel_stmt = select(NotificationChannel).where(
                NotificationChannel.tenant_id == tid,
                NotificationChannel.enabled == True,
                NotificationChannel.type == "feishu"
            )
            channels_res = await db.execute(channel_stmt)
            channels = channels_res.scalars().all()
            
            for channel in channels:
                has_fine_grained = any(sub in channel.events for sub in ["defect_created", "status_changed", "defect_opened", "manual_notify", "todo_reminder"])
                if has_fine_grained:
                    is_subscribed = "todo_reminder" in channel.events
                else:
                    is_subscribed = "defect_notification" in channel.events

                if is_subscribed:
                    if msg_format == "interactive":
                        await cls.send_feishu_interactive_card(
                            webhook_url=channel.webhook,
                            card_content=card_payload,
                            secret=channel.secret
                        )
                    else:
                        await cls.send_feishu_webhook(
                            webhook_url=channel.webhook,
                            content=message_text,
                            event_type="todo_reminder",
                            title="每日待办汇总",
                            secret=channel.secret
                        )

notification_service = NotificationService()
