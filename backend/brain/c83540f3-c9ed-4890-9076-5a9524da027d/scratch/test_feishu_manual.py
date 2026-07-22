import hmac
import hashlib
import base64
import time
import requests
import json

def gen_sign(secret, timestamp):
    string_to_sign = f"{timestamp}\n{secret}"
    hmac_code = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
    sign = base64.b64encode(hmac_code).decode("utf-8")
    return sign

def test_feishu():
    webhook_url = "https://open.feishu.cn/open-apis/bot/v2/hook/3bd5c1ac-ccc3-452e-bbe8-972fc0c82d06"
    secret = "ZsxPwrSZjrjZKOE6GgOQkb"
    timestamp = int(time.time())
    
    sign = gen_sign(secret, timestamp)
    
    payload = {
        "msg_type": "text",
        "content": {
            "text": "【缺陷】测试 @ 提到某人： <at email='test_952003@example.com'>QA Tester</at>时间：" + time.strftime("%Y-%m-%d %H:%M:%S")
        },
        "timestamp": str(timestamp),
        "sign": sign
    }
    
    print(f"Sending payload: {json.dumps(payload, indent=2, ensure_ascii=False)}")
    # Use proxy if available
    proxies = {
        "http": "http://127.0.0.1:7897",
        "https": "http://127.0.0.1:7897",
    }
    try:
        resp = requests.post(webhook_url, json=payload, timeout=10, proxies=proxies)
        print(f"Response: {resp.status_code} - {resp.text}")
    except Exception as e:
        print(f"Error: {e}")

if __name__ == "__main__":
    test_feishu()
