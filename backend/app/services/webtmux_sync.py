"""
webtmux 影子同步

widget-token 校验通过、或者拉取 webtmux 项目列表/详情时，按需在本地"影子记录"——
不删本地 Project/User 表、不动任何外键约束，查到就地更新，查不到就新建，本地 UUID
主键永不变，现有 relationship、外键、审计字段（created_by_id 等）代码一行不改。

匹配键：
- User 按 username（本地已有唯一列，webtmux introspect/用户目录接口本身就返回 username）
- Project 按 webtmux_project_id（本地新增的可空唯一列，见 v43 迁移；因为本地 Project.id
  是自己生成的 UUID，跟 webtmux 那边的项目 ID 不是一个 ID 空间，不能直接复用）

已知限制：username 是 webtmux 那边唯一暴露的稳定标识——如果 webtmux 允许改用户名，
旧记录会变孤儿、新用户名会被当成新用户。
"""
import secrets

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import get_password_hash
from app.models.project import Project
from app.models.user import User
from app.services.webtmux_client import WebtmuxProjectInfo, WebtmuxProjectListItem, WebtmuxUserInfo


async def upsert_shadow_user(db: AsyncSession, info: WebtmuxUserInfo) -> User:
    """按 username 查/建一条本地 User 影子记录，返回本地 ORM 对象（真实 UUID 主键，
    满足所有现存 created_by_id 等外键约束）。"""
    result = await db.execute(select(User).where(User.username == info.username))
    user = result.scalars().first()

    is_superuser = info.role == "admin"
    # 尝试把 webtmux role 映射成本地空间角色;识别不了就保留用户已自选的值(不覆盖)。
    # webtmux 主服务的角色常量是 developer/tester(见 ai-work-main/.../store.go),本地空间
    # 角色只有 dev/test,做显式映射;保留旧 dev/test 直传以兼容历史影子数据。
    webtmux_role = (info.role or "").lower()
    _webtmux_to_space = {"developer": "dev", "tester": "test", "dev": "dev", "test": "test"}
    space_role = _webtmux_to_space.get(webtmux_role)

    if user is not None:
        user.full_name = info.full_name or user.full_name
        user.is_active = True
        user.is_superuser = is_superuser
        if space_role is not None:
            user.role = space_role
        await db.commit()
        await db.refresh(user)
        return user

    # 影子用户永远不走密码登录，随机生成一个不可能被猜中/复用的密码哈希占位。
    user = User(
        username=info.username,
        email=f"{info.username}@webtmux.shadow",
        hashed_password=get_password_hash(secrets.token_urlsafe(32)),
        full_name=info.full_name or None,
        is_active=True,
        is_superuser=is_superuser,
        role=space_role,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def upsert_shadow_project(
    db: AsyncSession, info: WebtmuxProjectListItem | WebtmuxProjectInfo
) -> Project:
    """按 webtmux_project_id 查/建一条本地 Project 影子记录。本地原生项目（非同步而来）
    此列为空，不会被这里的查询命中，继续正常保留。"""
    result = await db.execute(
        select(Project).where(Project.webtmux_project_id == info.id)
    )
    project = result.scalars().first()

    if project is not None:
        project.name = info.name or project.name
        if info.code:
            project.code = info.code
        await db.commit()
        await db.refresh(project)
        return project

    # get_project() 单条详情接口本身不带 code 字段（对齐 Go 版 mainclient.ProjectInfo）；
    # 没有 code 时退化用 webtmux 的项目 ID 本身兜底，保证 Project.code 的 NOT NULL + UNIQUE
    # 约束不会被破坏。
    code = info.code or f"webtmux-{info.id}"
    project = Project(
        name=info.name or code,
        code=code,
        webtmux_project_id=info.id,
        owner_id=None,
    )
    db.add(project)
    await db.commit()
    await db.refresh(project)
    return project
