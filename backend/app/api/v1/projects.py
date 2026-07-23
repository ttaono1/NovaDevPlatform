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

router = APIRouter()


@router.get("", response_model=list[ProjectRead])
async def list_projects(
    skip: int = 0,
    limit: int = 20,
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
            await upsert_shadow_project(db, item)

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
                await upsert_shadow_project(db, info)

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
    
    # 更新字段
    update_data = project_update.model_dump(exclude_unset=True)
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
    await db.refresh(db_project)
    return db_project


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
