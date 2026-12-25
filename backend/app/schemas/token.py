from pydantic import BaseModel


class Token(BaseModel):
    """令牌响应（向后兼容旧客户端，新增可选 refresh_token 与强制改密标记）"""

    access_token: str
    refresh_token: str | None = None
    token_type: str = "bearer"
    expires_in: int
    must_change_password: bool = False


class TokenPayload(BaseModel):
    """令牌载荷"""

    sub: str | None = None
    user_id: str | None = None
    jti: str | None = None
    typ: str | None = None
    tid: str | None = None
