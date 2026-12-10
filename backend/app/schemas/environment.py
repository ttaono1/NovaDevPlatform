"""
环境变量相关的 Pydantic Schemas
"""
from datetime import datetime
from typing import Optional, List
from uuid import UUID
from pydantic import BaseModel, Field


class VariableBase(BaseModel):
    """变量基础 Schema"""
    key: str = Field(..., min_length=1, max_length=255, description="变量键")
    value: str = Field(..., description="变量值")
    description: Optional[str] = Field(None, description="变量描述")
    is_encrypted: bool = Field(default=False, description="是否加密(接口层打码,对非本空间授权者返回 ****)")


class VariableCreate(VariableBase):
    """创建变量 Schema"""
    pass


class VariableResponse(VariableBase):
    """变量响应 Schema"""
    id: UUID
    environment_id: UUID

    class Config:
        from_attributes = True


class AuthLoginRequest(BaseModel):
    """认证配置里的登录请求定义,字段形状对齐 HttpRunner.execute 的 step_config 约定"""
    method: str = Field(default="POST", description="HTTP方法")
    url: str = Field(..., description="登录接口地址,可引用 {{变量}}")
    headers: dict = Field(default_factory=dict, description="请求头,可引用 {{变量}}")
    params: dict = Field(default_factory=dict, description="URL参数,可引用 {{变量}}")
    body: Optional[dict] = Field(None, description="请求体,可引用 {{变量}}")
    body_type: str = Field(default="json", description="请求体类型")
    pre_script: Optional[str] = Field(
        None, description="登录请求自己的前置脚本(Python),用于登录接口本身也需要时间戳/签名等动态头的场景"
    )


class AuthTokenExtractor(BaseModel):
    """认证配置里的 token 提取规则,字段名对齐 ExtractorConfig(source/path/extractor_type)"""
    source: str = Field(default="body", description="提取来源: body/header/status")
    path: str = Field(..., description="JSONPath/XPath/正则,如 $.data.token")
    extractor_type: str = Field(default="jsonpath", description="提取方式: jsonpath/xpath/regex/header")


class EnvironmentAuthConfig(BaseModel):
    """环境认证配置: 登录请求 + token 提取规则 + 写回的目标变量名"""
    login_request: AuthLoginRequest
    token_extractor: AuthTokenExtractor
    target_variable: str = Field(default="token", description="提取到的 token 写回哪个环境变量")


class EnvironmentBase(BaseModel):
    """环境基础 Schema"""
    name: str = Field(..., min_length=1, max_length=100, description="环境名称")
    description: Optional[str] = Field(None, description="环境描述")
    is_active: bool = Field(default=False, description="是否为当前激活环境")
    is_global: bool = Field(default=False, description="是否为全局环境")
    env_tier: str = Field(
        default="shared_test",
        description="环境等级: mock/isolated/shared_test/staging/prod",
    )


class EnvironmentCreate(EnvironmentBase):
    """创建环境 Schema"""
    project_id: Optional[UUID] = Field(None, description="所属项目 ID")
    space: str = Field(default="dev", description="空间: baseline/dev/test(dev=个人环境,归属人=当前用户)")
    variables: List[VariableCreate] = Field(default_factory=list, description="初始变量列表")
    auth_config: Optional[EnvironmentAuthConfig] = Field(None, description="认证配置")


class EnvironmentUpdate(BaseModel):
    """更新环境 Schema(space/owner_id 不可通过更新修改)"""
    name: Optional[str] = Field(None, min_length=1, max_length=100)
    description: Optional[str] = None
    is_active: Optional[bool] = None
    env_tier: Optional[str] = None
    variables: Optional[List[VariableCreate]] = None
    auth_config: Optional[EnvironmentAuthConfig] = Field(None, description="认证配置")


class EnvironmentResponse(EnvironmentBase):
    """环境响应 Schema(加密变量对无值可见权限者为 ****,auth_config 对其为 None)"""
    id: UUID
    project_id: Optional[UUID] = None
    space: str = "baseline"
    owner_id: Optional[UUID] = None
    owner_name: Optional[str] = None
    variables: List[VariableResponse] = Field(default_factory=list)
    auth_config: Optional[EnvironmentAuthConfig] = None
    has_auth_config: bool = False
    can_edit: bool = False
    can_view_secrets: bool = False
    can_refresh_token: bool = False
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class EnvironmentCopyRequest(BaseModel):
    """整套环境复制: → 基线(test/dev → baseline) 或 基线/测试 → 我的 dev(模板拷贝)"""
    target_space: str = Field(..., description="目标空间: baseline / dev")
    name: Optional[str] = Field(None, max_length=100, description="目标环境名,默认同源名")
    merge_into_env_id: Optional[UUID] = Field(
        None, description="合并更新到目标空间已有环境(同名时使用):变量同 key 覆盖、新 key 追加"
    )


class EnvironmentVariableCopyRequest(BaseModel):
    """单变量(可多选)复制到目标环境:同 key 覆盖(前端二次确认)"""
    keys: List[str] = Field(..., min_length=1, description="要复制的变量 key")
    target_env_id: UUID = Field(..., description="目标环境")
    with_value: bool = Field(default=True, description="是否带值;加密变量无值可见权限时强制不带值")


class EnvironmentCopyResult(BaseModel):
    environment: EnvironmentResponse
    skipped_value_keys: List[str] = Field(default_factory=list, description="因无值可见权限只带键未带值的加密变量")


class ResolvedVariablesResponse(BaseModel):
    """合并后变量响应 Schema"""
    variables: dict


class GenerateTokenRequest(BaseModel):
    """一键生成token请求: 不传则使用环境已保存的认证配置,传了则用这份覆盖(用于保存前先测试)"""
    auth_config: Optional[EnvironmentAuthConfig] = None


class GenerateTokenResponse(BaseModel):
    """一键生成token响应"""
    variable: str
    value: str


class CertificateItem(BaseModel):
    """证书变量下的单个证书"""
    id: UUID
    filename: str
    is_default: bool
    size: int
    created_at: datetime

    class Config:
        from_attributes = True


class CertVariableGroup(BaseModel):
    """按 variable_key 分组的证书变量"""
    variable_key: str
    certs: List[CertificateItem]
