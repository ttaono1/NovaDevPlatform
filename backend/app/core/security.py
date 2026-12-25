"""
安全模块

提供密码哈希、JWT 令牌生成与验证、证书加密等功能
"""

from datetime import datetime, timedelta, timezone
from typing import Any

from cryptography.fernet import Fernet
from jose import jwt
from passlib.context import CryptContext

from app.core.config import settings

# ============== 密码哈希 ==============
# 使用 pbkdf2_sha256 避免 bcrypt 的 72 字节限制
pwd_context = CryptContext(schemes=["pbkdf2_sha256"], deprecated="auto")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """验证密码"""
    return pwd_context.verify(plain_password, hashed_password)


def get_password_hash(password: str) -> str:
    """生成密码哈希"""
    return pwd_context.hash(password)


# ============== JWT 令牌 ==============
def create_access_token(
    subject: str | Any,
    expires_delta: timedelta | None = None,
    *,
    tenant_id: str | Any | None = None,
    extra_claims: dict[str, Any] | None = None,
) -> str:
    """
    创建 JWT 访问令牌（带唯一 jti、iat、typ='access' 及可选 tid 租户上下文）
    """
    import uuid

    now = datetime.now(timezone.utc)
    if expires_delta:
        expire = now + expires_delta
    else:
        expire = now + timedelta(minutes=720)  # 12 hours

    to_encode: dict[str, Any] = {
        "exp": expire,
        "iat": int(now.timestamp()),
        "jti": uuid.uuid4().hex,
        "typ": "access",
        "sub": str(subject),
    }
    if tenant_id is not None:
        to_encode["tid"] = str(tenant_id)
    if extra_claims:
        to_encode.update(extra_claims)
    return jwt.encode(
        to_encode,
        settings.secret_key,
        algorithm=settings.algorithm,
    )


def create_refresh_token(
    subject: str | Any,
    expires_delta: timedelta | None = None,
    *,
    tenant_id: str | Any | None = None,
) -> str:
    """创建 JWT 刷新令牌（typ='refresh'，严禁当作 access token 访问业务接口）"""
    import uuid

    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(days=settings.refresh_token_expire_days))
    to_encode: dict[str, Any] = {
        "exp": expire,
        "iat": int(now.timestamp()),
        "jti": uuid.uuid4().hex,
        "typ": "refresh",
        "sub": str(subject),
    }
    if tenant_id is not None:
        to_encode["tid"] = str(tenant_id)
    return jwt.encode(
        to_encode,
        settings.secret_key,
        algorithm=settings.algorithm,
    )


def decode_token(token: str, *, expected_type: str | None = None) -> dict[str, Any] | None:
    """
    解码并校验 JWT 令牌类型：
    - expected_type='access'：允许存量无 typ 字段的旧令牌平滑过渡，拒绝 typ='refresh'；
    - expected_type='refresh'：严格要求 typ == 'refresh'。
    """
    try:
        payload = jwt.decode(
            token,
            settings.secret_key,
            algorithms=[settings.algorithm],
        )
    except jwt.JWTError:
        return None

    tok_type = payload.get("typ")
    if expected_type == "access":
        if tok_type is not None and tok_type != "access":
            return None
    elif expected_type == "refresh":
        if tok_type != "refresh":
            return None
    return payload


def decode_access_token(token: str) -> dict[str, Any] | None:
    """解码 JWT 访问令牌（兼容旧调用签名，自动拒收 refresh token）"""
    return decode_token(token, expected_type="access")


# ============== 证书加密 ==============
def get_fernet() -> Fernet:
    """
    获取 Fernet 加密器实例
    
    注意：生产环境需要使用真正的 32 字节 Fernet 密钥
    """
    # 确保密钥是有效的 Fernet 密钥格式
    # 如果配置的密钥不是有效的 base64 编码，则生成一个确定性的密钥
    try:
        return Fernet(settings.certificate_encryption_key.encode())
    except Exception:
        # 使用 secret_key 派生一个 Fernet 密钥
        import base64
        import hashlib
        key = base64.urlsafe_b64encode(
            hashlib.sha256(settings.secret_key.encode()).digest()
        )
        return Fernet(key)


def encrypt_certificate(content: str) -> str:
    """
    加密证书内容
    
    Args:
        content: 原始证书内容（PEM 格式）
    
    Returns:
        加密后的 base64 字符串
    """
    fernet = get_fernet()
    encrypted = fernet.encrypt(content.encode())
    return encrypted.decode()


def decrypt_certificate(encrypted_content: str) -> str:
    """
    解密证书内容

    Args:
        encrypted_content: 加密后的证书字符串

    Returns:
        解密后的原始证书内容
    """
    fernet = get_fernet()
    decrypted = fernet.decrypt(encrypted_content.encode())
    return decrypted.decode()


def encrypt_secret(value: str | None) -> str | None:
    """
    通用敏感字段加密(复用 get_fernet 同一套密钥体系,不是重新造一套)。
    用于 AIModelConfig.api_key / sys_db_inspectors.db_password /
    apifox_integration_config.access_token / feishu_integration_config.app_secret 等字段。
    空值直接透传,不加密空字符串(避免解密时判断"是不是加密过的空值"这种麻烦)。
    """
    if not value:
        return value
    return get_fernet().encrypt(value.encode()).decode()


def decrypt_secret(value: str | None) -> str | None:
    """解密 encrypt_secret 加密过的值;传入未加密/空值时原样返回,不抛异常(方便迁移期兼容)"""
    if not value:
        return value
    try:
        return get_fernet().decrypt(value.encode()).decode()
    except Exception:
        # 兼容迁移期可能存在的未加密历史数据,不因为解密失败就整个崩掉
        return value
