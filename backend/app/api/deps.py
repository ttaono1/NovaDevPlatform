import secrets
import time
import uuid
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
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


# ============== ai-work-testing 内部密钥校验的失败次数限制 ==============
#
# 照抄 ai-work-testing/server.go 里 extTokenLimiter 的思路（固定阈值 + 固定锁定时长的
# 内存字典，不用严格并发安全）——那边的注释是"挡对着公网服务猜 token 的人"，这里是同样
# 的威胁形状换了个端口：X-Internal-Secret 是静态密钥，AI-TestOps 的 8986 端口目前对局域网
# 开放，值得挡一下碰运气式的猜测。

_INTERNAL_SECRET_LOCK_THRESHOLD = 10
_INTERNAL_SECRET_LOCK_SECONDS = 300.0


class _InternalSecretLimiter:
    def __init__(self) -> None:
        self._failures: dict[str, tuple[int, float]] = {}  # ip -> (count, locked_until_monotonic)

    def check_locked(self, ip: str) -> float:
        """返回剩余锁定秒数，0 表示未锁定。"""
        count, locked_until = self._failures.get(ip, (0, 0.0))
        if locked_until and time.monotonic() < locked_until:
            return locked_until - time.monotonic()
        return 0.0

    def record_failure(self, ip: str) -> None:
        count, _ = self._failures.get(ip, (0, 0.0))
        count += 1
        locked_until = (
            time.monotonic() + _INTERNAL_SECRET_LOCK_SECONDS
            if count >= _INTERNAL_SECRET_LOCK_THRESHOLD
            else 0.0
        )
        self._failures[ip] = (count, locked_until)

    def record_success(self, ip: str) -> None:
        self._failures.pop(ip, None)


_internal_secret_limiter = _InternalSecretLimiter()


async def get_current_user(
    request: Request,
    db: Annotated[AsyncSession, Depends(get_async_session)],
    token: str | None = Depends(oauth2_scheme),
) -> User:
    """
    获取当前登录用户

    先按本地 JWT 校验（AI-TestOps 自己登录态的原有逻辑，完全不动）；JWT 解码失败或
    没有 sub 字段时，兜底信任 ai-work-testing 转发过来的已验证身份——接口测试搬进
    ai-work-testing 后，浏览器带的是 webtmux 签发的 widget-token，但 AI-TestOps 不再自己
    连 webtmux 校验它（webtmux 在另一台不可访问的服务器上），改成完全信任
    ai-work-testing：它自己已经在 requireAuth 中间件里校验过 widget-token 了，转发请求时
    会把已验证身份放进 X-Webtmux-Username/X-Webtmux-Full-Name/X-Webtmux-Role 三个 header，
    同时带 X-Internal-Secret 证明这是从 ai-work-testing 转发过来的（见
    app/services/webtmux_client.py 顶部注释）。校验通过就在本地 upsert 一条影子 User
    记录再返回（app/services/webtmux_sync.py），两条路径最终都返回同一个 User 模型，
    下游代码（权限检查、created_by_id 等）不用区分来源。internal_proxy_secret 未配置时
    直接跳过这条分支，不影响 JWT 用户——AI-TestOps 独立部署走 JWT 登录时本来就该留空。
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
    jwt_payload: dict | None = None
    if token is not None:
        try:
            payload = decode_access_token(token)
            if payload is not None:
                jwt_payload = payload
                user_id_str = payload.get("sub")
        except (JWTError, ValidationError) as e:
            print(f"DEBUG AUTH: JWT/Validation error: {e}")
            user_id_str = None

    if user_id_str is not None:
        # 校验多 Worker 共享 Redis 吊销清单（单个 JTI 吊销 + 用户全量踢下线水位）
        from app.modules.iam.token_store import is_jti_revoked, is_user_token_revoked

        if jwt_payload:
            if await is_jti_revoked(jwt_payload.get("jti")):
                raise credentials_exception
            if await is_user_token_revoked(user_id_str, jwt_payload.get("iat")):
                raise credentials_exception

        # 原有 JWT 分支，查询用户, 预加载角色组及其权限以及直接权限
        try:
            from sqlalchemy.orm import selectinload
            from app.models.sys_admin import Group  # Import Group for nested selectinload

            user_id = uuid.UUID(user_id_str)
            stmt = (
                select(User)
                .where(User.id == user_id, User.is_deleted == False)  # noqa: E712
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
            if not user.is_active or getattr(user, "status", "active") in ("disabled", "locked", "offboarded"):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="账号已停用、锁定或已离职",
                    headers={"WWW-Authenticate": "Bearer"},
                )

            return user
        except HTTPException:
            raise
        except ValueError:
            print(f"DEBUG AUTH: Invalid UUID format: {user_id_str}")
            raise credentials_exception
        except Exception as e:
            print(f"DEBUG AUTH: Unexpected DB error: {e}")
            raise credentials_exception

    # JWT 解码失败/无 sub —— 兜底信任 ai-work-testing 转发过来的已验证身份。
    # 只有请求真的带了 X-Internal-Secret 头才走这条"权威"分支（要么校验通过返回用户，要么
    # 硬拒绝 + 计入失败次数）。头完全没带——大概率是独立部署场景下 JWT 单纯过期/失效的正常
    # 浏览器请求，跟内部密钥机制毫无关系——直接落到下面的 credentials_exception，不能碰
    # _internal_secret_limiter：这里曾经不分青红皂白地把"没带头"也当一次失败记，结果独立
    # 部署的用户 token 一过期，页面并发打出去的好几个请求瞬间攒够失败阈值，把自己的 IP
    # 锁 5 分钟，导致前端"登录状态已失效，正在尝试恢复中"卡住起不来——真实事故，不是假设。
    if settings.internal_proxy_secret:
        internal_secret = request.headers.get("X-Internal-Secret")
        if internal_secret:
            client_ip = request.client.host if request.client else "unknown"
            locked_remaining = _internal_secret_limiter.check_locked(client_ip)
            if locked_remaining > 0:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="内部密钥校验失败次数过多，请稍后重试",
                    headers={"Retry-After": str(int(locked_remaining))},
                )

            if not secrets.compare_digest(internal_secret, settings.internal_proxy_secret):
                _internal_secret_limiter.record_failure(client_ip)
                print(f"DEBUG AUTH: X-Internal-Secret mismatch from {client_ip}")
                raise credentials_exception
            _internal_secret_limiter.record_success(client_ip)

            username = request.headers.get("X-Webtmux-Username") or ""
            if not username:
                raise credentials_exception

            from app.services.webtmux_client import WebtmuxUserInfo
            from app.services.webtmux_sync import upsert_shadow_user

            # Go 侧 interface_test_proxy 把 UTF-8 中文名按原始字节写进 header；HTTP header
            # 按规范是 Latin-1，uvicorn 也按 Latin-1 解码成乱码。这里 latin-1 编回字节、
            # 再 utf-8 解码即可还原（latin-1 双射无损）。errors="replace" 兜底异常字节，
            # 避免解码失败直接炸掉整个鉴权路径。
            raw_full_name = request.headers.get("X-Webtmux-Full-Name") or ""
            full_name = raw_full_name.encode("latin-1").decode("utf-8", errors="replace")

            info = WebtmuxUserInfo(
                username=username,
                full_name=full_name,
                role=request.headers.get("X-Webtmux-Role") or "",
            )
            return await upsert_shadow_user(db, info)

    print(f"DEBUG AUTH: payload is None for token prefix: {(token or '')[:10]}...")
    raise credentials_exception


async def get_current_active_user(
    current_user: Annotated[User, Depends(get_current_user)],
) -> User:
    """
    获取当前激活用户
    """
    if not current_user.is_active or getattr(current_user, "status", "active") in ("disabled", "locked", "offboarded"):
        raise HTTPException(status_code=401, detail="账号未激活或已停用")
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

        if required_permission in user_perms:
            return current_user
            
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"RBAC_ERROR: Permission '{required_permission}' missing for user '{current_user.username}'.",
        )
    return permission_checker


def get_user_role(user: User) -> str | None:
    """计算用户在「接口测试空间」下的有效角色。

    优先级:is_superuser -> 'admin';所属 Group.group_code 'DEV' -> 'dev';'QA' -> 'test';
    user.role(自选兜底) -> dev/test;否则 None(前端提示首次进入自选)。
    影子用户(widget-token)未预加载 groups,访问关系可能抛 MissingGreenlet,这里兜底跳过。
    """
    if user.is_superuser:
        return "admin"
    try:
        for g in user.groups:
            if g.group_code == "DEV":
                return "dev"
            if g.group_code == "QA":
                return "test"
    except Exception:
        pass
    if user.role in ("dev", "test"):
        return user.role
    return None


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
