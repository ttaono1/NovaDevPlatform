"""
测试用例管理 API
"""
from datetime import datetime
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File
from fastapi.responses import StreamingResponse
import pandas as pd
import io
from sqlalchemy import select, func, and_, or_, delete, update
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_async_session
from app.api.deps import get_current_user
from app.models.user import User
from app.models.test_case import TestCase
from app.models.project import Project
from app.models.requirement_document import RequirementDocument
from app.models.case_config import CaseStatusConfig, CaseModuleConfig
from app.schemas.test_case import (
    TestCaseCreate,
    TestCaseUpdate,
    TestCaseResponse,
    TestCaseListResponse,
    CaseStatusConfigCreate,
    CaseStatusConfigResponse,
    CaseModuleConfigCreate,
    CaseModuleConfigResponse,
    BatchOperation,
    TestCaseResponseInList,
)

router = APIRouter(tags=["test-cases"])


# ============== Import & Export ==============

@router.get("/export/template")
async def download_template():
    """下载测试用例导入模板"""
    df = pd.DataFrame(columns=[
        "模块", "用例名称", "优先级", "前置条件", "测试步骤", "预期结果", "状态"
    ])
    
    # 添加示例数据
    df.loc[0] = ["登录模块", "用户成功登录", "P0", "账号已注册", "1.输入用户名\n2.输入密码\n3.点击登录", "进入首页", "已评审"]
    
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name='Sheet1')
    
    output.seek(0)
    
    headers = {
        'Content-Disposition': 'attachment; filename="test_case_template.xlsx"'
    }
    return StreamingResponse(output, headers=headers, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


@router.get("/export")
async def export_cases(
    project_id: Optional[UUID] = Query(None, description="项目ID"),
    document_id: Optional[UUID] = Query(None, description="需求文档ID"),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """导出项目（或指定文档）下的所有测试用例"""
    # 验证项目是否存在
    if project_id:
        project_result = await db.execute(select(Project).where(Project.id == project_id))
        project = project_result.scalar_one_or_none()
        if not project:
            raise HTTPException(status_code=404, detail="Project not found")
        filename_prefix = project.code
        conditions = [TestCase.project_id == project_id]
    else:
        filename_prefix = "ALL"
        conditions = []

    if document_id:
        conditions.append(TestCase.document_id == document_id)
        # If no project and no doc, what to do? Export EVERYTHING?
        # Maybe restrict to at least one filter?
        # For now, if both None, it exports everything. Paginator handles limit but export might be large.
        # But user will likely filter by doc.
    
    if not project_id and not document_id:
         # Prevent full DB dump if not intended
         # raise HTTPException(status_code=400, detail="Must specify project_id or document_id")
         pass # Allow for now

    result = await db.execute(
        select(TestCase)
        .options(
            selectinload(TestCase.created_by),
            selectinload(TestCase.updated_by)
        )
        .where(and_(*conditions))
        .order_by(TestCase.case_number)
    )
    cases = result.scalars().all()
    
    data = []
    for c in cases:
        data.append({
            "用例编号": c.case_number,
            "模块": c.module,
            "用例名称": c.title,
            "优先级": c.priority,
            "前置条件": c.precondition,
            "测试步骤": c.steps,
            "预期结果": c.expected_result,
            "状态": c.status,
            "创建人名": c.created_by.username if c.created_by else "",
            "更新人名": c.updated_by.username if c.updated_by else "",
            "更新时间": c.updated_at.strftime("%Y-%m-%d %H:%M:%S") if c.updated_at else ""
        })
    
    df = pd.DataFrame(data)
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df.to_excel(writer, index=False, sheet_name='Cases')
    
    output.seek(0)
    
    filename = f"Cases_{filename_prefix}_{datetime.now().strftime('%Y%m%d%H%M%S')}.xlsx"
    headers = {
        'Content-Disposition': f'attachment; filename="{filename}"'
    }
    return StreamingResponse(output, headers=headers, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


@router.post("/import")
async def import_cases(
    document_id: UUID = Query(..., description="所属需求文档ID"),
    project_id: Optional[UUID] = Query(None),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """从 Excel 导入测试用例"""
    print(f"DEBUG: import_cases called with document_id={document_id}, project_id={project_id}")
    if not file.filename.endswith(('.xlsx', '.xls')):
        raise HTTPException(status_code=400, detail="Only Excel files are supported")
    
    # 获取需求文档编码用于生成用例编号
    doc_result = await db.execute(select(RequirementDocument.code).where(RequirementDocument.id == document_id))
    doc_code = doc_result.scalar()
    if not doc_code:
        raise HTTPException(status_code=404, detail="Requirement Document not found")
    
    content = await file.read()
    df = pd.read_excel(io.BytesIO(content))
    
    # 映射表头
    columns_map = {
        "模块": "module",
        "用例名称": "title",
        "优先级": "priority",
        "前置条件": "precondition",
        "测试步骤": "steps",
        "预期结果": "expected_result",
        "状态": "status"
    }
    
    # 检查必要列
    required_cols = ["用例名称", "测试步骤", "预期结果"]
    for col in required_cols:
        if col not in df.columns:
            raise HTTPException(status_code=400, detail=f"Missing required column: {col}")

    # 获取当前最大编号
    prefix = f"TC_{doc_code.upper()}_"
    
    # 编号生成应该是基于文档的，而不是必须基于项目
    query = select(TestCase.case_number).where(TestCase.case_number.like(f"{prefix}%"))
    if project_id:
        query = query.where(TestCase.project_id == project_id)
    
    result = await db.execute(
        query.order_by(TestCase.case_number.desc()).limit(1)
    )
    last_number_str = result.scalar()
    
    current_num = 0
    if last_number_str:
        try:
            num_part = last_number_str[len(prefix):]
            if num_part.isdigit():
                current_num = int(num_part)
        except Exception:
            pass
    
    new_cases = []
    for _, row in df.iterrows():
        current_num += 1
        case_number = f"{prefix}{current_num:03d}"
        
        # 处理可能的 NaN
        def clean(val):
            return str(val) if pd.notna(val) else ""

        new_case = TestCase(
            project_id=project_id,
            document_id=document_id,
            case_number=case_number,
            title=clean(row.get("用例名称", "")),
            module=clean(row.get("模块", "")) or None,
            priority=clean(row.get("优先级", "P2")),
            precondition=clean(row.get("前置条件", "")) or None,
            steps=clean(row.get("测试步骤", "")),
            expected_result=clean(row.get("预期结果", "")),
            status=clean(row.get("状态", "待评审")),
            created_by_id=current_user.id
        )
        new_cases.append(new_case)
        db.add(new_case)
    
    await db.commit()
    return {"message": f"Successfully imported {len(new_cases)} cases", "count": len(new_cases), "document_id": str(document_id)}


# ============== TestCase CRUD ==============

@router.post("", response_model=TestCaseResponse, status_code=201)
async def create_test_case(
    case_data: TestCaseCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
):
    """创建测试用例"""
    # 获取需求文档编码
    doc_stmt = select(RequirementDocument.code).where(RequirementDocument.id == case_data.document_id)
    doc_result = await db.execute(doc_stmt)
    doc_code = doc_result.scalar()
    
    if not doc_code:
        # Fallback if doc not found or no code (shouldn't happen with valid FK)
        # Check if project has default doc? Or strict error?
        # Requirement says "Document ID uses 4-digit code". ID generation uses it.
        # If document invalid, we should error.
        # But let's check if document_id is valid first.
        raise HTTPException(status_code=400, detail="Invalid Requirement Document ID")
        
    # 格式: TC_[文档编码]_[三位升序数字] (如 TC_AUTH_001)
    # Ensure doc_code is upper
    prefix = f"TC_{doc_code.upper()}_"
    
    # 获取当前项目下符合该前缀的最大编号
    result = await db.execute(
        select(TestCase.case_number)
        .where(TestCase.project_id == case_data.project_id)
        .where(TestCase.case_number.like(f"{prefix}%"))
        .order_by(TestCase.case_number.desc())
        .limit(1)
    )
    last_number = result.scalar()
    
    new_num = 1
    if last_number:
        try:
            # 提取前缀之后的部分
            num_part = last_number[len(prefix):]
            if num_part.isdigit():
                new_num = int(num_part) + 1
        except (ValueError, IndexError):
            new_num = 1
    
    case_number = f"{prefix}{new_num:03d}"
    
    # 创建用例
    test_case = TestCase(
        **case_data.model_dump(exclude={"project_id"}),
        case_number=case_number,
        project_id=case_data.project_id,
        created_by_id=current_user.id,
    )
    
    db.add(test_case)
    await db.commit()
    
    # Reload with metadata for response
    stmt = (
        select(TestCase)
        .options(
            selectinload(TestCase.created_by),
            selectinload(TestCase.updated_by)
        )
        .where(TestCase.id == test_case.id)
    )
    result = await db.execute(stmt)
    return result.scalars().first()


@router.get("", response_model=TestCaseListResponse)
async def list_test_cases(
    project_id: Optional[UUID] = Query(None, description="项目ID"),
    status: Optional[str] = Query(None, description="状态筛选"),
    module: Optional[str] = Query(None, description="模块筛选"),
    document_id: Optional[UUID] = Query(None, description="需求文档筛选"),
    case_ids: Optional[list[UUID]] = Query(None, description="用例ID列表筛选"),
    search: Optional[str] = Query(None, description="搜索关键字"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=2000),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """获取测试用例列表 (可选项目/文档/ID列表筛选)"""
    # 构建查询条件
    conditions = []
    if project_id:
        conditions.append(TestCase.project_id == project_id)
    if status:
        conditions.append(TestCase.status == status)
    if module:
        conditions.append(TestCase.module == module)
    if document_id:
        conditions.append(TestCase.document_id == document_id)
    if case_ids:
        conditions.append(TestCase.id.in_(case_ids))
        
    # 添加搜索条件
    if search:
        search_kw = f"%{search}%"
        conditions.append(or_(
            TestCase.title.ilike(search_kw),
            TestCase.case_number.ilike(search_kw),
            TestCase.module.ilike(search_kw),
            TestCase.priority.ilike(search_kw),
            TestCase.status.ilike(search_kw),
            TestCase.expected_result.ilike(search_kw),
            TestCase.steps.ilike(search_kw),
            TestCase.precondition.ilike(search_kw)
        ))
    
    # 查询总数
    count_query = select(func.count()).select_from(TestCase).where(and_(*conditions))
    total = await db.scalar(count_query) or 0
    
    # 查询数据
    result = await db.execute(
        select(TestCase)
        .options(
            selectinload(TestCase.created_by),
            selectinload(TestCase.updated_by)
        )
        .where(and_(*conditions))
        .offset(skip)
        .limit(limit)
        .order_by(TestCase.case_number)
    )
    items = result.scalars().all()
    
    return TestCaseListResponse(total=total, items=items)


@router.get("/{case_id}", response_model=TestCaseResponse)
async def get_test_case(
    case_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """获取单个测试用例"""
    stmt = (
        select(TestCase)
        .options(
            selectinload(TestCase.created_by),
            selectinload(TestCase.updated_by)
        )
        .where(TestCase.id == case_id)
    )
    result = await db.execute(stmt)
    test_case = result.scalar_one_or_none()
    
    if not test_case:
        raise HTTPException(status_code=404, detail="Test case not found")
    
    return test_case


@router.put("/{case_id}", response_model=TestCaseResponse)
async def update_test_case(
    case_id: UUID,
    case_data: TestCaseUpdate,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """更新测试用例"""
    result = await db.execute(select(TestCase).where(TestCase.id == case_id))
    test_case = result.scalar_one_or_none()
    
    if not test_case:
        raise HTTPException(status_code=404, detail="Test case not found")
    
    # 更新字段
    update_data = case_data.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(test_case, key, value)
    
    test_case.updated_by_id = current_user.id
    
    await db.commit()
    await db.refresh(test_case)
    
    # Reload with metadata for response
    stmt = (
        select(TestCase)
        .options(
            selectinload(TestCase.created_by),
            selectinload(TestCase.updated_by)
        )
        .where(TestCase.id == case_id)
    )
    result = await db.execute(stmt)
    return result.scalars().first()


@router.delete("/{case_id}", status_code=204)
async def delete_test_case(
    case_id: UUID,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """删除测试用例"""
    result = await db.execute(select(TestCase).where(TestCase.id == case_id))
    test_case = result.scalar_one_or_none()
    
    if not test_case:
        raise HTTPException(status_code=404, detail="Test case not found")
    
    await db.delete(test_case)
    await db.commit()


@router.post("/batch/delete", status_code=204)
async def batch_delete_test_cases(
    data: BatchOperation,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """批量删除测试用例"""
    if not data.ids:
        return
    await db.execute(delete(TestCase).where(TestCase.id.in_(data.ids)))
    await db.commit()


@router.put("/batch/status", status_code=204)
async def batch_update_test_case_status(
    data: BatchOperation,
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """批量更新测试用例状态"""
    if not data.ids or not data.status:
        return
    await db.execute(
        update(TestCase)
        .where(TestCase.id.in_(data.ids))
        .values(status=data.status, updated_by_id=current_user.id)
    )
    await db.commit()


# ============== Case Status Config ==============

@router.post("/configs/statuses", response_model=CaseStatusConfigResponse, status_code=201)
async def create_status_config(
    config_data: CaseStatusConfigCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
):
    """创建状态配置"""
    config = CaseStatusConfig(**config_data.model_dump())
    db.add(config)
    await db.commit()
    await db.refresh(config)
    return config


@router.get("/configs/statuses", response_model=list[CaseStatusConfigResponse])
async def list_status_configs(
    project_id: UUID = Query(...),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """获取状态配置列表"""
    result = await db.execute(
        select(CaseStatusConfig)
        .where(CaseStatusConfig.project_id == project_id)
        .order_by(CaseStatusConfig.sort_order)
    )
    return result.scalars().all()


# ============== Case Module Config ==============

@router.post("/configs/modules", response_model=CaseModuleConfigResponse, status_code=201)
async def create_module_config(
    config_data: CaseModuleConfigCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_session),
):
    """创建模块配置"""
    config = CaseModuleConfig(**config_data.model_dump())
    db.add(config)
    await db.commit()
    await db.refresh(config)
    return config


@router.get("/configs/modules", response_model=list[CaseModuleConfigResponse])
async def list_module_configs(
    project_id: UUID = Query(...),
    db: AsyncSession = Depends(get_async_session),
    current_user: User = Depends(get_current_user),
):
    """获取模块配置列表"""
    result = await db.execute(
        select(CaseModuleConfig)
        .where(CaseModuleConfig.project_id == project_id)
        .order_by(CaseModuleConfig.sort_order)
    )
    return result.scalars().all()

