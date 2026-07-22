import httpx
import asyncio
import json
import time
import hmac
import hashlib
import base64

def gen_sign(secret, timestamp):
    # 拼接timestamp + "\n" + secret
    string_to_sign = '{}\n{}'.format(timestamp, secret)
    hmac_code = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
    # 对结果进行base64编码
    sign = base64.b64encode(hmac_code).decode('utf-8')
    return sign

async def send_variant(webhook_url, secret, title, card_payload):
    timestamp = int(time.time())
    payload = {
        "msg_type": "interactive",
        "card": card_payload,
        "timestamp": str(timestamp),
        "sign": gen_sign(secret, timestamp)
    }
    async with httpx.AsyncClient() as client:
        resp = await client.post(webhook_url, json=payload)
        print(f"Sent Variant: {title} -> Status: {resp.status_code}, Body: {resp.text}")

async def main():
    webhook_url = "https://open.feishu.cn/open-apis/bot/v2/hook/3bd5c1ac-ccc3-452e-bbe8-972fc0c82d06"
    secret = "ZsxPwrSZjrjZKOE6GgOQkb"
    email = "tongtao@dreame.tech"
    name = "仝涛"

    # Variant 1: 标准正文 @ (对照组)
    card1 = {
        "header": {"title": {"tag": "plain_text", "content": "测试1: 标准正文 @"}, "template": "blue"},
        "elements": [
            {"tag": "div", "text": {"tag": "lark_md", "content": f"这是一条标准测试。请关注 <at email=\"{email}\" name=\"{name}\"></at>"}}
        ]
    }

    # Variant 2: 备注栏 (Note) @
    card2 = {
        "header": {"title": {"tag": "plain_text", "content": "测试2: 备注栏 @"}, "template": "orange"},
        "elements": [
            {"tag": "div", "text": {"tag": "lark_md", "content": "正文不带 @，看看备注栏效果。"}},
            {"tag": "note", "elements": [{"tag": "lark_md", "content": f"提到的相关人员: <at email=\"{email}\" name=\"{name}\"></at>"}]}
        ]
    }

    # Variant 3: 仅 ID 模式 @ (不带 name 属性)
    card3 = {
        "header": {"title": {"tag": "plain_text", "content": "测试3: 仅 ID @"}, "template": "green"},
        "elements": [
            {"tag": "div", "text": {"tag": "lark_md", "content": f"尝试通过精简语法提及: <at email=\"{email}\"></at>"}}
        ]
    }

    # Variant 4: 方案 A - 蓝色模拟 @ (无红点，无私聊)
    card4 = {
        "header": {"title": {"tag": "plain_text", "content": "测试4: 模拟 @ (蓝色加粗)"}, "template": "grey"},
        "elements": [
            {"tag": "div", "text": {"tag": "lark_md", "content": f"模拟样式，不会触发通知。请处理人 **[@{name}](https://www.feishu.cn)** 关注。"}}
        ]
    }

    print("开始发送对比测试消息，请在飞书端观察...")
    await send_variant(webhook_url, secret, "标准 @", card1)
    await asyncio.sleep(1)
    await send_variant(webhook_url, secret, "备注栏 @", card2)
    await asyncio.sleep(1)
    await send_variant(webhook_url, secret, "仅 ID @", card3)
    await asyncio.sleep(1)
    await send_variant(webhook_url, secret, "模拟 @", card4)

if __name__ == "__main__":
    asyncio.run(main())
