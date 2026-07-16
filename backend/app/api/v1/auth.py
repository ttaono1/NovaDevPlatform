"""
认证路由

提供用户登录、注册、令牌刷新等功能
"""

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_async_session
from app.core.security import create_access_token, get_password_hash, verify_password
from app.models.user import User
from app.schemas.token import Token
from app.schemas.user import UserRead

router = APIRouter()


class RegisterRequest(BaseModel):
    """注册请求"""
    username: str
    email: str
    password: str
    full_name: str | None = None


@router.post("/login", response_model=Token)
async def login(
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: AsyncSession = Depends(get_async_session),
) -> Token:
    """
    用户登录
    """
    try:
        # 1. 查询用户
        print(f"DEBUG: login username = {form_data.username}")
        result = await db.execute(select(User).where(User.username == form_data.username))
        user = result.scalars().first()
        print(f"DEBUG: user found = {user is not None}")

        # 2. 验证用户和密码
        if not user:
            print("DEBUG: user not found")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="用户名或密码错误",
                headers={"WWW-Authenticate": "Bearer"},
            )
        
        # print(f"DEBUG: checking password...") # security risk to log password
        if not verify_password(form_data.password, user.hashed_password):
            print("DEBUG: password verification failed")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="用户名或密码错误",
                headers={"WWW-Authenticate": "Bearer"},
            )
        
        if not user.is_active:
             raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="用户未激活",
            )

        # 3. 创建访问令牌
        access_token_expires = timedelta(minutes=settings.access_token_expire_minutes)
        access_token = create_access_token(
            subject=user.id, # Use user.id as subject, consistent with registration
            expires_delta=access_token_expires,
        )
        print(f"DEBUG: access_token created for user {user.id}")
        
        return Token(
            access_token=access_token,
            token_type="bearer",
            expires_in=settings.access_token_expire_minutes * 60,
        )
    except HTTPException:
        raise
    except Exception as e:
        import traceback
        traceback.print_exc()
        print(f"DEBUG: Login exception: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"登录失败: {str(e)}",
        )


@router.post("/register", response_model=UserRead)
async def register(
    request: RegisterRequest,
    db: AsyncSession = Depends(get_async_session),
) -> UserRead:
    """
    用户注册
    """
    # 1. 检查用户名是否存在
    try:
        result = await db.execute(select(User).where(User.username == request.username))
        if result.scalars().first():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="用户名已存在",
            )

        # 2. 检查邮箱是否存在
        result = await db.execute(select(User).where(User.email == request.email))
        if result.scalars().first():
             raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="邮箱已注册",
            )

        # 3. 创建用户
        print(f"DEBUG: register password length = {len(request.password)}")
        # print(f"DEBUG: register password = {request.password}") # Do not print password in production logs
        
        db_user = User(
            username=request.username,
            email=request.email,
            hashed_password=get_password_hash(request.password),
            full_name=request.full_name,
            is_active=True,  # 默认激活
            is_superuser=False,
        )
        db.add(db_user)
        await db.commit()
        await db.refresh(db_user)
        
        return db_user
    except HTTPException:
        raise
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"注册失败: {str(e)}",
        )


@router.post("/refresh")
async def refresh_token() -> Token:
    """
    刷新令牌
    
    TODO: 实现令牌刷新逻辑
    """
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail="令牌刷新功能待实现",
    )
