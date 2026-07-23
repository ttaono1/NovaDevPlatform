import secrets
import uuid
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import APIKeyHeader, OAuth2PasswordBearer
from jose import JWTError, jwt
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_async_session
from app.core.security import decode_access_token
from app.models.user import User
from app.schemas.token import TokenPayload

# OAuth2 密码模式
oauth2_scheme = OAuth2PasswordBearer(
    tokenUrl=f"{settings.API_V1_STR}/auth/login" if hasattr(settings, "API_V1_STR") else "/api/v1/auth/login",
    auto_error=False
)


async def get_current_user(
    db: Annotated[AsyncSession, Depends(get_async_session)],
    token: str | None = Depends(oauth2_scheme),
) -> User:
    """
    获取当前登录用户

    先按本地 JWT 校验（AI-TestOps 自己登录态的原有逻辑，完全不动）；JWT 解码失败或
    没有 sub 字段时，兜底当作 webtmux 的 widget-token 处理——接口测试搬进
    ai-work-testing 后，浏览器带的就是这种 token（见 app/services/webtmux_client.py）。
    校验通过就在本地 upsert 一条影子 User 记录再返回（app/services/webtmux_sync.py），
    两条路径最终都返回同一个 User 模型，下游代码（权限检查、created_by_id 等）不用
    区分来源。webtmux_client 未配置（webtmux_base_url 为空）时直接跳过这条分支，
    不影响 JWT 用户。
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    if settings.debug and (not token or token == "mock-token" or token.startswith("wt_") or token == "undefined" or token == "null"):
        # 本地调试/独立开发模式下，当未登录或使用调试 token 时，直接使用内置的 admin 用户，方便直接进行 API / 配置页面调试
        try:
            stmt = select(User).where(User.username == "admin")
            result = await db.execute(stmt)
            user = result.scalars().first()
            if user is not None:
                return user
        except Exception as e:
            print(f"DEBUG AUTH: Failed to fetch mock admin user in debug mode: {e}")

    user_id_str: str | None = None
    if token is not None:
        try:
            payload = decode_access_token(token)
            if payload is not None:
                user_id_str = payload.get("sub")
        except (JWTError, ValidationError) as e:
            print(f"DEBUG AUTH: JWT/Validation error: {e}")
            user_id_str = None

    if user_id_str is not None:
        # 原有 JWT 分支，查询用户, 预加载角色组及其权限以及直接权限——逻辑不动
        try:
            from sqlalchemy.orm import selectinload
            from app.models.sys_admin import Group  # Import Group for nested selectinload

            # 确保使用 UUID 对象进行查询
            user_id = uuid.UUID(user_id_str)
            # 预加载 groups -> permissions 和 direct_permissions
            stmt = (
                select(User)
                .where(User.id == user_id)
                .options(
                    selectinload(User.groups).selectinload(Group.permissions),
                    selectinload(User.direct_permissions)
                )
            )
            result = await db.execute(stmt)
            user = result.scalars().first()

            if user is None:
                print(f"DEBUG AUTH: User not found in DB for ID: {user_id}")
                raise credentials_exception

            return user
        except ValueError as e:
            print(f"DEBUG AUTH: Invalid UUID format: {user_id_str}")
            raise credentials_exception
        except Exception as e:
            print(f"DEBUG AUTH: Unexpected DB error: {e}")
            raise credentials_exception

    # JWT 解码失败/无 sub —— 兜底尝试 widget-token
    from app.services.webtmux_client import webtmux_client
    from app.services.webtmux_sync import upsert_shadow_user

    info = await webtmux_client.introspect_widget_token(token)
    if info is not None:
        return await upsert_shadow_user(db, info)

    print(f"DEBUG AUTH: payload is None for token prefix: {(token or '')[:10]}...")
    raise credentials_exception


async def get_current_active_user(
    current_user: Annotated[User, Depends(get_current_user)],
) -> User:
    """
    获取当前激活用户
    """
    if not current_user.is_active:
        raise HTTPException(status_code=400, detail="Inactive user")
    return current_user


async def get_current_superuser(
    current_user: Annotated[User, Depends(get_current_user)],
) -> User:
    """
    获取当前超级管理员
    """
    if not current_user.is_superuser:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="RBAC_ERROR: Strict Superuser access required.",
        )
    return current_user

def check_permission(required_permission: str):
    """
    检查用户是否拥有特定权限的依赖项工厂
    """
    async def permission_checker(current_user: User = Depends(get_current_active_user)):
        if current_user.is_superuser:
            return current_user
        
        user_perms = current_user.all_permissions
        print(f"DEBUG PERM: User {current_user.username} (superuser={current_user.is_superuser}) has perms: {user_perms}")
        print(f"DEBUG PERM: Checking for: {required_permission}")
        
        if required_permission in user_perms:
            return current_user
            
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"RBAC_ERROR: Permission '{required_permission}' missing for user '{current_user.username}'.",
        )
    return permission_checker


# ============== CI/CD 触发接口专用鉴权 ==============
#
# 跟上面 JWT 会话鉴权是完全不同的信任级别：这是给 Jenkins/GitLab Runner 这类
# 没有登录态的 CI 节点用的长期有效密钥，不走 OAuth2/JWT 那一套。见
# 需求文档/平台级CICD接入_实施方案.md。

_cicd_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


async def verify_cicd_api_key(api_key: str | None = Depends(_cicd_api_key_header)) -> None:
    """校验 CI/CD 触发接口的 X-API-Key 请求头。

    未配置 settings.cicd_api_key 时直接 503——不给一个"看起来能用、实际人人都
    知道"的弱默认密钥形同虚设，宁可明确报错让部署方自己去配一个真实随机值。
    密钥比对用 secrets.compare_digest 常量时间比较，避免时间侧信道泄露密钥内容。
    """
    if not settings.cicd_api_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="CI/CD 触发接口未配置密钥，请先在服务端 .env 里设置 CICD_API_KEY",
        )
    if not api_key or not secrets.compare_digest(api_key, settings.cicd_api_key):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid CI/CD API Key")
