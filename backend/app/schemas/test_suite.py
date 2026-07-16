"""
测试集合 Schema
"""

from uuid import UUID

from pydantic import Field

from app.models.test_suite import SuiteType
from app.schemas.base import BaseSchema, IDMixin, TimestampMixin


class TestSuiteBase(BaseSchema):
    """测试集合基础字段"""
    name: str = Field(..., min_length=1, max_length=200, description="集合名称")
    code: str = Field(..., min_length=2, max_length=50, pattern=r"^[a-zA-Z][a-zA-Z0-9_-]*$", description="集合编码")
    description: str | None = Field(None, description="集合描述")
    suite_type: SuiteType = Field(default=SuiteType.API, description="集合类型")
    tags: list[str] | None = Field(None, description="标签列表")


class TestSuiteCreate(TestSuiteBase):
    """创建测试集合"""
    project_id: UUID = Field(..., description="所属项目 ID")
    environment_config: dict | None = Field(None, description="环境配置")


class TestSuiteUpdate(BaseSchema):
    """更新测试集合"""
    name: str | None = Field(None, min_length=1, max_length=200)
    description: str | None = None
    tags: list[str] | None = None
    environment_config: dict | None = None


from app.schemas.user import UserSimple


class TestSuiteRead(TestSuiteBase, IDMixin, TimestampMixin):
    """测试集合读取"""
    project_id: UUID
    environment_config: dict | None = None
    created_by_id: UUID | None = None
    updated_by_id: UUID | None = None
    created_by: UserSimple | None = None
    updated_by: UserSimple | None = None
    created_by_id: UUID | None = None
    updated_by_id: UUID | None = None
    created_by: UserSimple | None = None
    updated_by: UserSimple | None = None
