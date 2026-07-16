import hmac
import hashlib
import base64

def gen_sign(secret, timestamp):
    string_to_sign = f"{timestamp}\n{secret}"
    hmac_code = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
    sign = base64.b64encode(hmac_code).decode("utf-8")
    return sign

secret = "ZsxPwrSZjrjZKOE6GgOQkb"
timestamp = "1776657265"
print(f"Calculated sign: {gen_sign(secret, timestamp)}")
