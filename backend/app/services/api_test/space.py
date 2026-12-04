"""
接口测试「三空间」公共逻辑

- require_space_write: 空间写权限校验(原 api_asset._require_space_write,抽成公共函数供多个路由复用)
- pick_writable_space: 按当前用户能写的空间挑一个落点(AI 采纳等不由用户显式选空间的场景用)
- get_or_create_default_folder: 取/惰性创建某用户的开发空间默认文件夹(并发安全)
"""

import uuid

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_user_role
from app.models.api_asset import ApiPersonalFolder
from app.models.user import User

DEFAULT_FOLDER_NAME = "默认文件夹"


def require_space_write(
    user: User,
    space: str,
    owner_id: uuid.UUID | None = None,
    *,
    allow_test_on_baseline: bool = False,
) -> None:
    """接口测试空间写权限校验。

    baseline/test 走权限点(baseline -> api:asset:baseline:edit,test -> api:asset:test:edit);
    dev 空间走 owner 归属(仅本人 owner_id 可写);superuser 直通。
    test 空间额外放行有效角色为 test 的用户(即便没有单独的权限点);
    当 allow_test_on_baseline=True（用于测试场景/步骤/测试计划/定时任务等编排对象）时，
    同样放行有效角色为 test 的用户在 baseline 空间创建/编辑/删除。
    """
    if user.is_superuser:
        return
    if space == "dev":
        if owner_id is None or owner_id != user.id:
            raise HTTPException(
                status_code=403,
                detail="RBAC_ERROR: 只能编辑本人开发空间资产",
            )
        return
    required = "api:asset:baseline:edit" if space == "baseline" else "api:asset:test:edit"
    if required not in user.all_permissions:
        if space == "test" and get_user_role(user) == "test":
            return
        if space == "baseline" and allow_test_on_baseline and get_user_role(user) == "test":
            return
        raise HTTPException(
            status_code=403,
            detail=f"RBAC_ERROR: 无 {space} 空间编辑权限",
        )


def can_write_space(
    user: User,
    space: str,
    owner_id: uuid.UUID | None = None,
    *,
    allow_test_on_baseline: bool = False,
) -> bool:
    """require_space_write 的布尔版本(不抛异常)"""
    try:
        require_space_write(
            user,
            space,
            owner_id,
            allow_test_on_baseline=allow_test_on_baseline,
        )
        return True
    except HTTPException:
        return False


def pick_writable_space(user: User) -> str:
    """挑一个当前用户能写的空间:baseline > test > dev(dev 恒可写,owner=本人)。"""
    if can_write_space(user, "baseline"):
        return "baseline"
    if can_write_space(user, "test"):
        return "test"
    return "dev"


def pick_adopt_space(user: User) -> str:
    """AI 采纳的落点空间:测试/管理员 → test,其余(开发等) → dev。永不返回 baseline。

    采纳入口不允许直接落到基线空间(基线只能靠「合入基线」进入),所以这里跟
    pick_writable_space 不同,去掉了 baseline 分支,也不要求 api:asset:test:edit 权限点,
    纯按有效角色划分,跟前端 useUserStore().role 保持一致。
    """
    role = get_user_role(user)
    return "test" if role in ("test", "admin") else "dev"


async def get_or_create_default_folder(db: AsyncSession, owner_id: uuid.UUID) -> ApiPersonalFolder:
    """取某用户的默认文件夹,不存在则创建。

    并发安全:表上有 (owner_id) WHERE is_default 的部分唯一索引,并发创建时后到者在
    SAVEPOINT 里撞唯一约束,回滚该 SAVEPOINT 后重新查询已存在的那条,不影响外层事务。
    """
    stmt = select(ApiPersonalFolder).where(
        ApiPersonalFolder.owner_id == owner_id,
        ApiPersonalFolder.is_default.is_(True),
    ).limit(1)
    folder = (await db.execute(stmt)).scalars().first()
    if folder:
        return folder

    folder = ApiPersonalFolder(name=DEFAULT_FOLDER_NAME, owner_id=owner_id, is_default=True)
    try:
        async with db.begin_nested():
            db.add(folder)
            await db.flush()
    except IntegrityError:
        folder = (await db.execute(stmt)).scalars().first()
        if folder is None:
            raise
    return folder
