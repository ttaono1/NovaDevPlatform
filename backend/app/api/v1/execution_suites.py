"""
执行套件管理 API
"""
from pydantic import BaseModel
from typing import Optional
from uuid import UUID
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, func, and_, delete
from sqlalchemy.orm import selectinload, joinedload
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_async_session
from app.api.deps import get_current_user
from app.models.user import User
from app.models.execution_suite import ExecutionSuite
from app.models.test_case import TestCase
from app.models.suite_case import SuiteCase
from app.models.case_execution import CaseExecutionRecord
from app.models.version import Version
from app.schemas.execution_suite import (
    ExecutionSuiteCreate,
    ExecutionSuiteUpdate,
    ExecutionSuiteResponse,
    ExecutionSuiteListResponse,
    SuiteCaseCreate,
    SuiteCaseUpdate,
    BatchSuiteCaseUpdate,
    BatchSuiteCaseAdd,
    SuiteCaseResponse,
    CaseExecutionRecordCreate,
    CaseExecutionRecordResponse,
)

router = APIRouter(tags=["execution-suites"])


# ============== ExecutionSuite CRUD ==============

@router.post("", response_model=ExecutionSuiteResponse, status_code=201)
async def create_execution_suite(
    suite_data: ExecutionSuiteCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
):
    """创建执行套件"""
    
    # 获取关联版本
    versions = []
    if suite_data.version_ids:
        vl_result = await db.execute(select(Version).where(Version.id.in_(suite_data.version_ids)))
        versions = vl_result.scalars().all()
        
    # 生成套件编号
    # Check for existing suites to generate ID
    stmt = select(func.max(ExecutionSuite.suite_id))
    result = await db.execute(stmt)
    max_id = result.scalar() or 10000 # Start from 10001 if none exists
    new_suite_id = max_id + 1

    # 创建套件
    suite = ExecutionSuite(
        suite_id=new_suite_id,
        name=suite_data.name,
        description=suite_data.description,
        project_id=suite_data.project_id,
        owner_id=suite_data.owner_id,
        responsible_person_id=suite_data.responsible_person_id,
        status=suite_data.status,
        created_by_id=current_user.id,
    )
    
    suite.versions = versions # Relationship assignment
    
    db.add(suite)
    await db.flush()
    
    # 添加用例
    for case_id in suite_data.case_ids:
        suite_case = SuiteCase(
            suite_id=suite.id,
            case_id=case_id,
            execution_status="not_executed",
        )
        db.add(suite_case)
    
    await db.commit()
    
    # Reload with metadata for response
    stmt = (
        select(ExecutionSuite)
        .options(
            selectinload(ExecutionSuite.versions),
            selectinload(ExecutionSuite.project),
            selectinload(ExecutionSuite.created_by),
            selectinload(ExecutionSuite.updated_by)
        )
        .where(ExecutionSuite.id == suite.id)
    )
    result = await db.execute(stmt)
    return result.scalars().first()


@router.post("/{suite_id}/execute", status_code=202)
async def execute_suite(
    suite_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """
    开始执行套件
    
    重置套件下所有用例的执行状态为 not_executed
    """
    # 检查套件是否存在
    result = await db.execute(
        select(ExecutionSuite).where(ExecutionSuite.id == suite_id)
    )
    suite = result.scalar_one_or_none()
    
    if not suite:
        raise HTTPException(status_code=404, detail="Execution suite not found")
        
    # 重置所有用例状态
    # Update logic - SQLAlchmey bulk update
    # Note: simple iteration for now to ensure correctness with async
    result = await db.execute(
        select(SuiteCase).where(SuiteCase.suite_id == suite_id)
    )
    suite_cases = result.scalars().all()
    
    for sc in suite_cases:
        sc.execution_status = "not_executed"
        sc.executed_at = None
        
    await db.commit()
    
    return {"message": "Execution started", "suite_id": suite_id}


@router.get("", response_model=ExecutionSuiteListResponse)
async def list_execution_suites(
    project_id: Optional[UUID] = Query(None, description="项目ID筛选"),
    version_id: Optional[str] = Query(None, description="版本ID筛选 (null表示无版本)"),
    status: Optional[str] = Query(None, description="状态筛选"),
    owner_id: Optional[UUID] = Query(None, description="负责人ID筛选"),
    responsible_person_id: Optional[UUID] = Query(None, description="责任人ID筛选"),
    search: Optional[str] = Query(None, description="搜索名称或描述"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """获取执行套件列表"""
    conditions = [ExecutionSuite.is_deleted == False]
    
    if project_id:
        conditions.append(ExecutionSuite.project_id == project_id)
        
    if version_id:
        if version_id == 'null':
            conditions.append(~ExecutionSuite.versions.any()) # Filter for empty versions
        else:
            try:
                v_uuid = UUID(version_id)
                conditions.append(ExecutionSuite.versions.any(Version.id == v_uuid))
            except ValueError:
                pass # Ignore invalid UUIDs

    if status:
        conditions.append(ExecutionSuite.status == status)

    if owner_id:
        conditions.append(ExecutionSuite.owner_id == owner_id)
    
    if responsible_person_id:
        conditions.append(ExecutionSuite.responsible_person_id == responsible_person_id)

    if search:
        search_kw = f"%{search}%"
        conditions.append(
            (ExecutionSuite.name.ilike(search_kw)) | 
            (ExecutionSuite.description.ilike(search_kw))
        )
    
    # 查询总数
    count_query = select(func.count(ExecutionSuite.id)).where(and_(*conditions))
    count_result = await db.execute(count_query)
    total = count_result.scalar() or 0
    
    # 查询数据
    query = (
        select(ExecutionSuite)
        .options(
            selectinload(ExecutionSuite.versions),
            selectinload(ExecutionSuite.project),
            selectinload(ExecutionSuite.created_by),
            selectinload(ExecutionSuite.updated_by)
        )
        .where(and_(*conditions))
        .offset(skip)
        .limit(limit)
        .order_by(ExecutionSuite.created_at.desc())
    )
    result = await db.execute(query)
    items = result.scalars().all()
    
    return ExecutionSuiteListResponse(total=total, items=items)


@router.get("/{suite_id}", response_model=ExecutionSuiteResponse)
async def get_execution_suite(
    suite_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """获取单个执行套件"""
    result = await db.execute(
        select(ExecutionSuite)
        .options(
            selectinload(ExecutionSuite.versions),
            selectinload(ExecutionSuite.project),
            selectinload(ExecutionSuite.created_by),
            selectinload(ExecutionSuite.updated_by)
        )
        .where(ExecutionSuite.id == suite_id)
    )
    suite = result.scalar_one_or_none()
    
    if not suite or suite.is_deleted:
        raise HTTPException(status_code=404, detail="Execution suite not found")
    
    return suite


@router.put("/{suite_id}", response_model=ExecutionSuiteResponse)
async def update_execution_suite(
    suite_id: UUID,
    suite_data: ExecutionSuiteUpdate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """更新执行套件"""
    result = await db.execute(
        select(ExecutionSuite)
        .options(
            selectinload(ExecutionSuite.versions),
            selectinload(ExecutionSuite.project)
        )
        .where(ExecutionSuite.id == suite_id)
    )
    suite = result.scalar_one_or_none()
    
    if not suite or suite.is_deleted:
        raise HTTPException(status_code=404, detail="Execution suite not found")
    
    # 更新关联版本
    if suite_data.version_ids is not None:
        vl_result = await db.execute(select(Version).where(Version.id.in_(suite_data.version_ids)))
        versions = vl_result.scalars().all()
        suite.versions = versions
        
    # 更新字段
    update_data = suite_data.model_dump(exclude_unset=True)
    if 'version_ids' in update_data:
        del update_data['version_ids']
        
    for key, value in update_data.items():
        setattr(suite, key, value)
    
    suite.updated_by_id = current_user.id
    
    await db.commit()
    
    # Reload with metadata for response
    stmt = (
        select(ExecutionSuite)
        .options(
            selectinload(ExecutionSuite.versions),
            selectinload(ExecutionSuite.project),
            selectinload(ExecutionSuite.created_by),
            selectinload(ExecutionSuite.updated_by)
        )
        .where(ExecutionSuite.id == suite_id)
    )
    result = await db.execute(stmt)
    return result.scalars().first()


@router.delete("/{suite_id}", status_code=204)
async def delete_execution_suite(
    suite_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """删除执行套件（软删除）"""
    result = await db.execute(
        select(ExecutionSuite).where(ExecutionSuite.id == suite_id)
    )
    suite = result.scalar_one_or_none()
    
    if not suite:
        raise HTTPException(status_code=404, detail="Execution suite not found")
    
    suite.is_deleted = True
    suite.deleted_at = datetime.now(timezone.utc)
    suite.updated_by_id = current_user.id
    
    await db.commit()


# ============== SuiteCase Management ==============

@router.get("/{suite_id}/cases", response_model=list[SuiteCaseResponse])
async def list_suite_cases(
    suite_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """获取套件中的用例列表"""
    result = await db.execute(
        select(SuiteCase)
        .options(
            selectinload(SuiteCase.case).selectinload(TestCase.created_by),
            selectinload(SuiteCase.case).selectinload(TestCase.updated_by)
        )
        .where(SuiteCase.suite_id == suite_id)
        .order_by(SuiteCase.created_at)
    )
    return result.scalars().all()


@router.post("/{suite_id}/cases", response_model=SuiteCaseResponse, status_code=201)
async def add_case_to_suite(
    suite_id: UUID,
    case_id: UUID = Query(..., description="用例ID"),
    assignee_id: Optional[UUID] = Query(None, description="责任人ID"),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """添加用例到套件"""
    suite_case = SuiteCase(
        suite_id=suite_id,
        case_id=case_id,
        execution_status="not_executed",
        assignee_id=assignee_id,
    )
    
    db.add(suite_case)
    await db.commit()
    await db.refresh(suite_case)
    
    return suite_case


@router.delete("/{suite_id}/cases/{case_id}", status_code=204)
async def remove_case_from_suite(
    suite_id: UUID,
    case_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """从套件中移除用例"""
    await db.execute(
        delete(SuiteCase).where(
            and_(
                SuiteCase.suite_id == suite_id,
                SuiteCase.case_id == case_id
            )
        )
    )
    await db.commit()




@router.post("/{suite_id}/cases/batch", status_code=204)
async def batch_add_cases_to_suite(
    suite_id: UUID,
    data: BatchSuiteCaseAdd,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """批量添加用例到套件"""
    # 获取已有的用例，避免重复添加
    result = await db.execute(select(SuiteCase.case_id).where(SuiteCase.suite_id == suite_id))
    existing_ids = set(result.scalars().all())
    
    for cid in data.case_ids:
        if cid not in existing_ids:
            sc = SuiteCase(
                suite_id=suite_id,
                case_id=cid,
                execution_status="not_executed"
            )
            db.add(sc)
            
    await db.commit()


@router.put("/{suite_id}/cases/batch", status_code=204)
async def batch_update_suite_cases(
    suite_id: UUID,
    update_data: BatchSuiteCaseUpdate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """批量更新套件用例状态或责任人"""
    result = await db.execute(
        select(SuiteCase).where(
            and_(
                SuiteCase.id.in_(update_data.suite_case_ids),
                SuiteCase.suite_id == suite_id
            )
        )
    )
    suite_cases = result.scalars().all()
    
    now = datetime.now(timezone.utc)
    for sc in suite_cases:
        if update_data.execution_status:
            sc.execution_status = update_data.execution_status
            if update_data.execution_status == "executed" and not sc.executed_at:
                sc.executed_at = now
        if update_data.assignee_id:
            sc.assignee_id = update_data.assignee_id
            
    await db.commit()


@router.put("/{suite_id}/cases/{suite_case_id}", status_code=200, response_model=SuiteCaseResponse)
async def update_suite_case(
    suite_id: UUID,
    suite_case_id: UUID,
    update_data: SuiteCaseUpdate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """更新套件中的单个用例状态或信息"""
    result = await db.execute(
        select(SuiteCase)
        .options(selectinload(SuiteCase.case))
        .where(
            and_(
                SuiteCase.id == suite_case_id,
                SuiteCase.suite_id == suite_id
            )
        )
    )
    sc = result.scalar_one_or_none()
    if not sc:
        raise HTTPException(status_code=404, detail="Suite case not found")
        
    if update_data.execution_status is not None:
        sc.execution_status = update_data.execution_status
        if update_data.execution_status == "executed" and not sc.executed_at:
            sc.executed_at = datetime.now(timezone.utc)
            
    if update_data.assignee_id is not None:
        sc.assignee_id = update_data.assignee_id
        
    if update_data.bug_url is not None:
        sc.bug_url = update_data.bug_url
        
    if update_data.remarks is not None:
        sc.remarks = update_data.remarks
        
    await db.commit()
    
    # Reload with metadata for response
    stmt = (
        select(SuiteCase)
        .options(
            selectinload(SuiteCase.case).selectinload(TestCase.created_by),
            selectinload(SuiteCase.case).selectinload(TestCase.updated_by)
        )
        .where(SuiteCase.id == suite_case_id)
    )
    result = await db.execute(stmt)
    return result.scalars().first()



# ============== Execution Records ==============

@router.post("/{suite_id}/records", response_model=CaseExecutionRecordResponse, status_code=201)
async def create_execution_record(
    suite_id: UUID,
    record_data: CaseExecutionRecordCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
):
    """创建执行记录"""
    record = CaseExecutionRecord(
        suite_id=record_data.suite_id,
        case_id=record_data.case_id,
        result=record_data.result,
        executor_id=current_user.id,
        executed_at=datetime.now(timezone.utc),
        duration_ms=record_data.duration_ms,
        comments=record_data.comments,
        attachments=record_data.attachments,
    )
    
    db.add(record)
    await db.commit()
    
    # Reload with metadata for response
    stmt = (
        select(CaseExecutionRecord)
        .options(
            selectinload(CaseExecutionRecord.case),
            selectinload(CaseExecutionRecord.executor)
        )
        .where(CaseExecutionRecord.id == record.id)
    )
    result = await db.execute(stmt)
    return result.scalars().first()


@router.get("/{suite_id}/records", response_model=list[CaseExecutionRecordResponse])
async def list_execution_records(
    suite_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """获取执行记录列表"""
    result = await db.execute(
        select(CaseExecutionRecord)
        .options(
            selectinload(CaseExecutionRecord.case),
            selectinload(CaseExecutionRecord.executor)
        )
        .where(CaseExecutionRecord.suite_id == suite_id)
        .order_by(CaseExecutionRecord.executed_at.desc())
    )
    records = result.scalars().all()
    return records

@router.get("/{suite_id}/statistics", response_model=dict)
async def get_suite_statistics(
    suite_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """获取套件执行统计信息"""
    # 获取该套件下所有用例及其当前状态
    result = await db.execute(
        select(SuiteCase.execution_status, func.count(SuiteCase.id))
        .where(SuiteCase.suite_id == suite_id)
        .group_by(SuiteCase.execution_status)
    )
    
    stats = result.all()
    total = 0
    distribution = {
        "not_executed": 0,
        "executed": 0,
        "blocked": 0,
        "next_version": 0
    }
    
    for status, count in stats:
        # status could be string or enum
        s_val = status.value if hasattr(status, 'value') else status
        distribution[s_val] = count
        total += count
        
    pass_rate = 0.0
    if total > 0:
        # 总体进度的统计维度修改为 非未执行状态的 / 总用例树
        not_executed_count = distribution.get("not_executed", 0)
        executed_total = total - not_executed_count
        pass_rate = round((executed_total / total) * 100, 1)
        
    return {
        "total": total,
        "executed_count": total - distribution.get("not_executed", 0),
        "pass_rate": pass_rate,
        "distribution": distribution,
        "passed": distribution.get("executed", 0),
        "failed": distribution.get("failed", 0),
        "blocked": distribution.get("blocked", 0),
        "next_version": distribution.get("next_version", 0),
        "not_executed": distribution.get("not_executed", 0)
    }
