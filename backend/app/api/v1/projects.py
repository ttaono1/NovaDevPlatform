import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_user
from app.core.database import get_async_session
from app.models.project import Project
from app.models.user import User
from app.schemas.project import ProjectCreate, ProjectRead, ProjectUpdate
from app.services.webtmux_client import webtmux_client
from app.services.webtmux_sync import upsert_shadow_project

logger = logging.getLogger(__name__)

router = APIRouter()


async def _sync_shadow_project(db: AsyncSession, item) -> None:
    """upsert_shadow_project 的容错包装——真实事故复盘：本地 projects.code 有唯一约束，
    如果 webtmux 项目的 code 跟本地一条非影子记录（手工建的老项目）撞了，upsert 时
    db.commit() 会抛 IntegrityError；这个函数本来没被 try 包住，异常直接冒泡到
    list_projects/get_project 顶层，把 JWT 登录、widget-token 登录两条路的用户全部
    连累 500——包括从来没碰过 webtmux 集成的独立部署用户。影子同步本来就该是"同步失败
    不影响主功能"，这里补上：单条同步失败只记日志、回滚这条的事务，不影响其它项目
    同步和后续的项目列表查询（asyncpg 的事务一旦某条语句失败就会整个 abort，不 rollback
    的话后面随便一个 SELECT 都会跟着报错，所以这里必须显式 rollback）。"""
    try:
        await upsert_shadow_project(db, item)
    except Exception:
        logger.warning(f"影子同步项目失败，跳过 (webtmux_id={item.id})", exc_info=True)
        await db.rollback()


@router.get("", response_model=list[ProjectRead])
async def list_projects(
    skip: int = 0,
    # 项目选择器需要全量项目;前端多处用 {page,size} 调用,但本端点只认 skip/limit,
    # page/size 会被 FastAPI 静默忽略,若默认 limit 太小会静默截断列表,导致「所属项目」
    # 下拉/左侧导航对不上数据库里的项目。放大默认值以覆盖全部项目。
    limit: int = 1000,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> list[ProjectRead]:
    """
    获取项目列表

    webtmux_client 已配置时，先按 webtmux 当前的项目集合影子同步本地记录（见
    app/services/webtmux_sync.py），保证接口测试搬进 ai-work-testing 后项目选择器
    里看到的项目跟 webtmux 一致；未配置（独立部署场景）时这一步直接跳过，行为
    跟改动前完全一样。本地原生项目（无 webtmux_project_id）不受影响，继续保留。
    """
    if webtmux_client.enabled:
        for item in await webtmux_client.list_projects():
            await _sync_shadow_project(db, item)

    stmt = (
        select(Project)
        .options(
            selectinload(Project.created_by),
            selectinload(Project.updated_by),
            selectinload(Project.project_managers),
            selectinload(Project.product_owners),
            selectinload(Project.dev_leads),
            selectinload(Project.test_leads)
        )
        .offset(skip)
        .limit(limit)
        .order_by(Project.created_at.desc())
    )
    result = await db.execute(stmt)
    return result.scalars().all()


@router.post("", response_model=ProjectRead, status_code=status.HTTP_201_CREATED)
async def create_project(
    project: ProjectCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> ProjectRead:
    """
    创建项目
    """
    try:
        # 1. 检查项目名是否存在
        print(f"DEBUG: Received project data: name={project.name}, code={project.code}, desc={project.description}")
        result = await db.execute(select(Project).where(Project.name == project.name))
        if result.scalars().first():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="项目名已存在",
            )
        
        # 1.1 检查项目code是否存在
        result = await db.execute(select(Project).where(Project.code == project.code))
        if result.scalars().first():
             raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="项目编码已存在",
            )

        # 2. 创建项目
        db_project = Project(
            name=project.name,
            code=project.code,
            description=project.description,
            owner_id=current_user.id,
            created_by_id=current_user.id,
            duration=project.duration,
            start_date=project.start_date,
            end_date=project.end_date,
            status=project.status,
            priority=project.priority,
            product_module=project.product_module,
            product_category=project.product_category,
            related_requirements=project.related_requirements,
            is_reviewed=project.is_reviewed
        )
        
        # 处理多选角色
        if project.project_manager_ids:
            res = await db.execute(select(User).where(User.id.in_(project.project_manager_ids)))
            db_project.project_managers = list(res.scalars().all())
        if project.product_owner_ids:
            res = await db.execute(select(User).where(User.id.in_(project.product_owner_ids)))
            db_project.product_owners = list(res.scalars().all())
        if project.dev_lead_ids:
            res = await db.execute(select(User).where(User.id.in_(project.dev_lead_ids)))
            db_project.dev_leads = list(res.scalars().all())
        if project.test_lead_ids:
            res = await db.execute(select(User).where(User.id.in_(project.test_lead_ids)))
            db_project.test_leads = list(res.scalars().all())

        db.add(db_project)
        await db.commit()
        await db.refresh(db_project)
        
        return db_project
    except HTTPException:
        raise
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"创建项目失败: {str(e)}",
        )


@router.get("/{project_id}", response_model=ProjectRead)
async def get_project(
    project_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> ProjectRead:
    """
    获取项目详情

    project_id 命中一条本地 webtmux 影子记录时，webtmux_client 已配置的话顺带刷新一次
    （见 list_projects 的同样处理）；project_id 是本地原生项目或 webtmux_client 未配置
    时，这一步是无操作，直接走原有查询。
    """
    if webtmux_client.enabled:
        existing = await db.execute(select(Project).where(Project.id == project_id))
        existing_project = existing.scalars().first()
        if existing_project is not None and existing_project.webtmux_project_id:
            info = await webtmux_client.get_project(existing_project.webtmux_project_id)
            if info is not None:
                await _sync_shadow_project(db, info)

    stmt = (
        select(Project)
        .options(
            selectinload(Project.created_by),
            selectinload(Project.updated_by),
            selectinload(Project.project_managers),
            selectinload(Project.product_owners),
            selectinload(Project.dev_leads),
            selectinload(Project.test_leads)
        )
        .where(Project.id == project_id)
    )
    result = await db.execute(stmt)
    db_project = result.scalars().first()
    if not db_project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="项目不存在",
        )
    return db_project


@router.put("/{project_id}", response_model=ProjectRead)
async def update_project(
    project_id: UUID,
    project_update: ProjectUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> ProjectRead:
    """
    更新项目
    """
    result = await db.execute(select(Project).where(Project.id == project_id))
    db_project = result.scalars().first()
    if not db_project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="项目不存在",
        )
    
    update_data = project_update.model_dump(exclude_unset=True)

    # 校验项目名和编码唯一性，避免触发数据库 IntegrityError
    if "name" in update_data and update_data["name"] is not None and update_data["name"] != db_project.name:
        dup_name = await db.execute(
            select(Project).where(Project.name == update_data["name"], Project.id != project_id)
        )
        if dup_name.scalars().first():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="项目名已存在",
            )
    if "code" in update_data and update_data["code"] is not None and update_data["code"] != db_project.code:
        dup_code = await db.execute(
            select(Project).where(Project.code == update_data["code"], Project.id != project_id)
        )
        if dup_code.scalars().first():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="项目编码已存在",
            )

    # 更新字段
    for field, value in update_data.items():
        if field not in ["project_manager_ids", "product_owner_ids", "dev_lead_ids", "test_lead_ids"]:
            setattr(db_project, field, value)
    
    # 处理多选角色更新
    if project_update.project_manager_ids is not None:
        res = await db.execute(select(User).where(User.id.in_(project_update.project_manager_ids)))
        db_project.project_managers = list(res.scalars().all())
    if project_update.product_owner_ids is not None:
        res = await db.execute(select(User).where(User.id.in_(project_update.product_owner_ids)))
        db_project.product_owners = list(res.scalars().all())
    if project_update.dev_lead_ids is not None:
        res = await db.execute(select(User).where(User.id.in_(project_update.dev_lead_ids)))
        db_project.dev_leads = list(res.scalars().all())
    if project_update.test_lead_ids is not None:
        res = await db.execute(select(User).where(User.id.in_(project_update.test_lead_ids)))
        db_project.test_leads = list(res.scalars().all())
    
    db_project.updated_by_id = current_user.id
    
    await db.commit()
    stmt = (
        select(Project)
        .options(
            selectinload(Project.created_by),
            selectinload(Project.updated_by),
            selectinload(Project.project_managers),
            selectinload(Project.product_owners),
            selectinload(Project.dev_leads),
            selectinload(Project.test_leads),
        )
        .where(Project.id == project_id)
    )
    refreshed = await db.execute(stmt)
    return refreshed.scalars().first()


@router.delete("/{project_id}")
async def delete_project(
    project_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
) -> dict:
    """
    删除项目
    """
    result = await db.execute(select(Project).where(Project.id == project_id))
    db_project = result.scalars().first()
    if not db_project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="项目不存在",
        )
    
    await db.delete(db_project)
    await db.commit()
    
    return {"message": "项目已删除", "id": str(project_id)}
