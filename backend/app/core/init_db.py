"""
数据库初始化与种子数据
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import get_password_hash
from app.models.user import User
from app.models.sys_admin import Group, Permission
from app.models.prompt import PromptTemplate
from app.modules.ui_testing.automation.models import UIModelFamilyRule
from seed_all_prompts import PROMPTS as SEED_PROMPTS

# 提示词正文只在 seed_all_prompts.py 里维护一份（"唯一权威来源"），这里按 type 查表取用，
# 不再各自硬编码一份重复内容——之前 init_db.py 和 seed_all_prompts.py 各存一份，
# 有人只在其中一边改了正文（比如后来给 SSE/ASR 性能建议提示词加了更详细的分析维度），
# 另一边没跟着改，导致冷启动种出来的是旧版本，直到人工比对才发现。
_SEED_PROMPTS_BY_TYPE = {p["type"]: p for p in SEED_PROMPTS}

# 默认权限列表（按导航模块分类，格式：{模块}:{子模块}:{操作}）
DEFAULT_PERMISSIONS = [

    # ==================== 1. 仪表盘 ====================
    {"module": "仪表盘", "name": "查看", "code": "dashboard:view"},
    {"module": "仪表盘", "name": "导出", "code": "dashboard:export"},

    # ==================== 2. 项目管理 ====================
    {"module": "项目管理", "name": "项目管理:查看", "code": "mgmt:project:view"},
    {"module": "项目管理", "name": "项目管理:新建/编辑", "code": "mgmt:project:edit"},
    {"module": "项目管理", "name": "项目管理:删除", "code": "mgmt:project:delete"},
    {"module": "项目管理", "name": "项目管理:成员与可见性管理", "code": "mgmt:project:member"},
    {"module": "项目管理", "name": "项目管理:门禁与自动化配置", "code": "mgmt:project:gate_config"},
    {"module": "项目管理", "name": "版本管理:查看", "code": "mgmt:version:view"},
    {"module": "项目管理", "name": "版本管理:新建/编辑", "code": "mgmt:version:edit"},
    {"module": "项目管理", "name": "版本管理:删除", "code": "mgmt:version:delete"},
    {"module": "项目管理", "name": "版本管理:门禁特批放行", "code": "mgmt:version:override_gate"},

    # ==================== 2.5 需求与任务管理 ====================
    {"module": "需求与任务", "name": "需求管理:查看", "code": "wi:requirement:view"},
    {"module": "需求与任务", "name": "需求管理:新建/编辑", "code": "wi:requirement:edit"},
    {"module": "需求与任务", "name": "需求管理:删除", "code": "wi:requirement:delete"},
    {"module": "需求与任务", "name": "研发任务:查看", "code": "wi:task:view"},
    {"module": "需求与任务", "name": "研发任务:新建/编辑", "code": "wi:task:edit"},
    {"module": "需求与任务", "name": "研发任务:删除", "code": "wi:task:delete"},

    # ==================== 3. 缺陷管理 ====================
    {"module": "缺陷管理", "name": "缺陷列表:查看", "code": "defect:list:view"},
    {"module": "缺陷管理", "name": "缺陷列表:新建/编辑", "code": "defect:list:edit"},
    {"module": "缺陷管理", "name": "缺陷列表:删除", "code": "defect:list:delete"},
    {"module": "缺陷管理", "name": "度量报告:查看", "code": "defect:metrics:view"},
    {"module": "缺陷管理", "name": "度量报告:导出", "code": "defect:metrics:export"},
    {"module": "缺陷管理", "name": "缺陷配置:查看", "code": "defect:config:view"},
    {"module": "缺陷管理", "name": "缺陷配置:编辑", "code": "defect:config:edit"},

    # ==================== 4. AI测试用例生成 ====================
    {"module": "AI测试用例生成", "name": "文档管理:查看", "code": "ai:docs:view"},
    {"module": "AI测试用例生成", "name": "文档管理:上传/编辑", "code": "ai:docs:edit"},
    {"module": "AI测试用例生成", "name": "文档管理:删除", "code": "ai:docs:delete"},
    {"module": "AI测试用例生成", "name": "用例生成:查看", "code": "ai:generate:view"},
    {"module": "AI测试用例生成", "name": "用例生成:执行", "code": "ai:generate:run"},
    {"module": "AI测试用例生成", "name": "生成记录:查看", "code": "ai:records:view"},
    {"module": "AI测试用例生成", "name": "用例评审:查看", "code": "ai:review:view"},
    {"module": "AI测试用例生成", "name": "用例评审:操作", "code": "ai:review:edit"},
    {"module": "AI测试用例生成", "name": "评审记录:查看", "code": "ai:review_records:view"},

    # ==================== 5. 测试管理（用例库 / 计划套件 / 设备 / 自测 / 质量报告） ====================
    {"module": "测试管理", "name": "用例管理:查看", "code": "case:list:view"},
    {"module": "测试管理", "name": "用例管理:新建/编辑", "code": "case:list:edit"},
    {"module": "测试管理", "name": "用例管理:删除", "code": "case:list:delete"},
    {"module": "测试管理", "name": "用例管理:导出", "code": "case:list:export"},
    {"module": "测试管理", "name": "用例管理:评审", "code": "case:list:review"},
    {"module": "测试管理", "name": "测试套件:查看", "code": "case:suite:view"},
    {"module": "测试管理", "name": "测试套件:新建/编辑", "code": "case:suite:edit"},
    {"module": "测试管理", "name": "测试套件:删除", "code": "case:suite:delete"},
    {"module": "测试管理", "name": "测试套件:执行", "code": "case:suite:run"},
    {"module": "测试管理", "name": "执行结果:查看", "code": "case:execution:view"},
    {"module": "测试管理", "name": "测试计划:查看", "code": "case:plan:view"},
    {"module": "测试管理", "name": "测试计划:新建/编辑", "code": "case:plan:edit"},
    {"module": "测试管理", "name": "测试计划:删除", "code": "case:plan:delete"},
    {"module": "测试管理", "name": "测试设备:查看", "code": "case:device:view"},
    {"module": "测试管理", "name": "测试设备:管理", "code": "case:device:manage"},
    {"module": "测试管理", "name": "开发自测:查看", "code": "case:self_test:view"},
    {"module": "测试管理", "name": "开发自测:新建/编辑", "code": "case:self_test:edit"},
    {"module": "测试管理", "name": "开发自测:勾选提测", "code": "case:self_test:submit"},
    {"module": "测试管理", "name": "开发自测:验收/打回", "code": "case:self_test:review"},
    {"module": "测试管理", "name": "质量报告:查看", "code": "case:report:view"},
    {"module": "测试管理", "name": "质量报告:编辑", "code": "case:report:edit"},
    {"module": "测试管理", "name": "质量报告:发布", "code": "case:report:publish"},

    # ==================== 6. 接口测试 ====================
    {"module": "接口测试", "name": "接口资产:查看", "code": "api:asset:view"},
    {"module": "接口测试", "name": "接口资产:新建/编辑", "code": "api:asset:edit"},
    {"module": "接口测试", "name": "接口资产:删除", "code": "api:asset:delete"},
    {"module": "接口测试", "name": "接口资产:基线空间编辑", "code": "api:asset:baseline:edit"},
    {"module": "接口测试", "name": "接口资产:测试空间编辑", "code": "api:asset:test:edit"},
    {"module": "接口测试", "name": "接口资产:服务维护", "code": "api:service:edit"},
    {"module": "接口测试", "name": "接口调试:查看", "code": "api:debug:view"},
    {"module": "接口测试", "name": "测试场景:查看", "code": "api:scenario:view"},
    {"module": "接口测试", "name": "测试场景:新建/编辑", "code": "api:scenario:edit"},
    {"module": "接口测试", "name": "测试场景:删除", "code": "api:scenario:delete"},
    {"module": "接口测试", "name": "测试场景:执行", "code": "api:scenario:run"},
    {"module": "接口测试", "name": "测试计划:查看", "code": "api:plan:view"},
    {"module": "接口测试", "name": "测试计划:新建/编辑", "code": "api:plan:edit"},
    {"module": "接口测试", "name": "测试计划:删除", "code": "api:plan:delete"},
    {"module": "接口测试", "name": "测试计划:执行", "code": "api:plan:run"},
    {"module": "接口测试", "name": "环境变量:查看", "code": "api:env:view"},
    {"module": "接口测试", "name": "环境变量:新建/编辑", "code": "api:env:edit"},
    {"module": "接口测试", "name": "环境变量:删除", "code": "api:env:delete"},
    {"module": "接口测试", "name": "定时任务:查看", "code": "api:schedule:view"},
    {"module": "接口测试", "name": "定时任务:新建/编辑", "code": "api:schedule:edit"},
    {"module": "接口测试", "name": "定时任务:删除", "code": "api:schedule:delete"},
    {"module": "接口测试", "name": "执行记录:查看", "code": "api:execution:view"},

    # ==================== 6.5 专项测试 ====================
    {"module": "专项测试", "name": "查看", "code": "specialized:test:view"},
    {"module": "专项测试", "name": "执行压测", "code": "specialized:test:run"},

    # ==================== 7. UI自动化测试 ====================
    {"module": "UI自动化测试", "name": "AI自动化:查看", "code": "ui:ai:view"},
    {"module": "UI自动化测试", "name": "AI自动化:执行", "code": "ui:ai:run"},
    {"module": "UI自动化测试", "name": "元素管理:查看", "code": "ui:element:view"},
    {"module": "UI自动化测试", "name": "元素管理:新建/编辑", "code": "ui:element:edit"},
    {"module": "UI自动化测试", "name": "元素管理:删除", "code": "ui:element:delete"},
    {"module": "UI自动化测试", "name": "测试套件:查看", "code": "ui:suite:view"},
    {"module": "UI自动化测试", "name": "测试套件:新建/编辑", "code": "ui:suite:edit"},
    {"module": "UI自动化测试", "name": "测试套件:删除", "code": "ui:suite:delete"},
    {"module": "UI自动化测试", "name": "测试套件:执行", "code": "ui:suite:run"},
    {"module": "UI自动化测试", "name": "执行记录:查看", "code": "ui:execution:view"},
    {"module": "UI自动化测试", "name": "UI比对:查看", "code": "ui:comparison:view"},
    {"module": "UI自动化测试", "name": "UI比对:执行比对", "code": "ui:comparison:run"},
    {"module": "UI自动化测试", "name": "UI比对:容差规则管理", "code": "ui:comparison:profile:manage"},
    {"module": "UI自动化测试", "name": "UI比对:Figma同步", "code": "ui:design:sync"},
    {"module": "UI自动化测试", "name": "Agent管理:查看", "code": "ui:agent:view"},
    {"module": "UI自动化测试", "name": "设备管理:查看", "code": "ui:device:view"},
    {"module": "UI自动化测试", "name": "设备管理:新建/编辑", "code": "ui:device:edit"},

    # ==================== 8. 其他工具 ====================
    {"module": "其他工具", "name": "扩展脚本:查看", "code": "tools:script:view"},
    {"module": "其他工具", "name": "扩展脚本:新建/编辑", "code": "tools:script:edit"},
    {"module": "其他工具", "name": "扩展脚本:删除", "code": "tools:script:delete"},

    # ==================== 9. 统一配置中心 ====================
    {"module": "统一配置中心", "name": "AI模型配置:查看", "code": "config:ai:view"},
    {"module": "统一配置中心", "name": "AI模型配置:编辑", "code": "config:ai:edit"},
    {"module": "统一配置中心", "name": "提示词管理:查看", "code": "config:prompt:view"},
    {"module": "统一配置中心", "name": "提示词管理:新建/编辑", "code": "config:prompt:edit"},
    {"module": "统一配置中心", "name": "提示词管理:删除", "code": "config:prompt:delete"},
    {"module": "统一配置中心", "name": "通知管理:查看", "code": "config:notify:view"},
    {"module": "统一配置中心", "name": "通知管理:编辑", "code": "config:notify:edit"},
    {"module": "统一配置中心", "name": "团队成员:查看", "code": "sys:user:view"},
    {"module": "统一配置中心", "name": "团队成员:新建/编辑", "code": "sys:user:edit"},
    {"module": "统一配置中心", "name": "团队成员:删除", "code": "sys:user:delete"},
    {"module": "统一配置中心", "name": "职能团队:查看", "code": "sys:group:view"},
    {"module": "统一配置中心", "name": "职能团队:新建/编辑", "code": "sys:group:edit"},
    {"module": "统一配置中心", "name": "职能团队:删除", "code": "sys:group:delete"},

    # ==================== 系统知识库 ====================
    {"module": "知识库", "name": "知识库:访问与阅读", "code": "kb:space:view"},
    {"module": "知识库", "name": "知识库:创建公共/部门空间", "code": "kb:space:create"},
    {"module": "知识库", "name": "知识库:全局空间治理", "code": "kb:space:manage_all"},
    {"module": "知识库", "name": "知识库:文档与空间导出", "code": "kb:doc:export"},
    {"module": "知识库", "name": "知识库:创建外部公开分享链", "code": "kb:doc:share_external"},
]

# 模型名 -> Midscene MIDSCENE_MODEL_FAMILY 匹配规则的默认值（keyword, model_family,
# order_index）。keyword 更具体的排前面（order_index 更小），避免 'qwen' 提前吃掉
# 'qwen3' 的匹配。用户可以在"自动化用例管理"页面自己改/删/加新的，见
# app/modules/ui_automation/models.py::UIModelFamilyRule；这里只是给个可编辑的起点。
DEFAULT_UI_MODEL_FAMILY_RULES = [
    ("qwen3", "qwen3-vl", 10),
    ("qwen", "qwen2.5-vl", 20),
    ("autoglm", "autoglm", 25),
    ("glm", "glm-v", 30),
    ("doubao", "doubao-vision", 40),
    ("ui-tars", "vlm-ui-tars-doubao-1.5", 50),
]


async def init_data(db: AsyncSession) -> None:
    """
    初始化种子数据: 权限、内置组、超级管理员
    """
    # 1. 初始化权限
    db_permissions = []
    for p in DEFAULT_PERMISSIONS:
        result = await db.execute(select(Permission).where(Permission.code == p["code"]))
        db_p = result.scalars().first()
        if not db_p:
            db_p = Permission(**p)
            db.add(db_p)
        db_permissions.append(db_p)
    
    await db.commit() # 先提交权限以便后续关联
    
    # 2. 初始化超级管理员组
    result = await db.execute(select(Group).where(Group.name == "Admin Group"))
    admin_group = result.scalars().first()
    if not admin_group:
        admin_group = Group(name="Admin Group", description="超级管理员组，拥有所有权限")
        db.add(admin_group)
    
    # 获取最新权限列表并全量赋予 Admin Group
    result = await db.execute(select(Permission))
    all_perms = list(result.scalars().all())
    admin_group.permissions = all_perms
    
    # 3. 初始化默认管理员
    result = await db.execute(select(User).where(User.username == "admin"))
    admin_user = result.scalars().first()
    
    if not admin_user:
        admin_user = User(
            username="admin",
            email="admin@example.com",
            hashed_password=get_password_hash("admin"),
            is_active=True,
            is_superuser=True,
            full_name="System Admin"
        )
        db.add(admin_user)
    else:
        # 如果已存在，确保其是超级管理员
        admin_user.is_superuser = True
    
    # 强制将 admin 关联到 Admin Group
    if admin_group not in admin_user.groups:
        admin_user.groups.append(admin_group)
        
    # 4-6. 初始化默认 UI 自动化提示词 + 专项测试相关提示词（会议纪要摘要 customPrompt
    # 参考默认值 + SSE/ASR 压测 AI 性能建议分析提示词）。正文统一从 seed_all_prompts.py
    # 按 type 取，只在数据库里还没有这个 type 时才插入（幂等冷启动，不覆盖用户已改的内容）；
    # description 是 init_db.py 自己补充的管理页说明文案，seed_all_prompts.py 不管这个字段。
    _INIT_PROMPT_TYPES = {
        "ui_automation": "用于驱动浏览器进行 UI 自动化测试的标准提示词",
        "specialized_sse_prompt": "专项测试 - SSE 流式压测（会议纪要摘要接口）customPrompt 参考默认值，"
                                   "留空走 AI 服务端内置模板；可在此基础上复制修改后用于压测对比",
        "specialized_sse_advice": "专项测试 - SSE 流式压测完成后，AI 分析统计数据给出的性能建议，用什么提示词分析",
        "specialized_asr_advice": "专项测试 - 离线 ASR 压测完成后，AI 分析统计数据给出的性能建议，用什么提示词分析",
        "ui_comparison_analysis": "UI视觉比对结果的AI二次复核（算法比对后触发用）",
        "ui_comparison_direct_vlm": "大模型直接UI对比（纯视觉/绕过算法对比用）",
        "ui_generate_steps": "「自动化用例管理」页面的「AI 生成步骤」功能用，把自然语言测试目标"
                              "转成一组 TestStep（ui_action）建议，没有这条种子数据时"
                              "app/modules/ui_automation/api.py 会退化用代码里硬编码的兜底版本",
        "api_generate_scenario_from_intent": "接口测试「AI快速新建场景」用，把自然语言意图转成"
                              "一组绑定真实 ApiAsset 的场景步骤，之前漏了同步进这个自动 seed 列表——"
                              "seed_all_prompts.py 里一直有这条种子内容，但没在这里注册就不会在"
                              "冷启动时自动落库，只能手动跑脚本或在设置页手动建",
    }
    for prompt_type, description in _INIT_PROMPT_TYPES.items():
        result = await db.execute(select(PromptTemplate).where(PromptTemplate.type == prompt_type))
        if result.scalars().first():
            continue
        seed = _SEED_PROMPTS_BY_TYPE[prompt_type]
        db.add(PromptTemplate(
            name=seed["name"],
            type=prompt_type,
            category=seed.get("category"),
            description=description,
            content=seed["content"],
            is_system=True,
            is_default=seed["is_default"],
        ))

    # 7. 初始化 UI 自动化"模型家族匹配规则"默认值——按 keyword 判断是否已存在，
    # 已存在就跳过（不覆盖用户在页面上已经改过/删过的规则，冷启动幂等）
    for keyword, model_family, order_index in DEFAULT_UI_MODEL_FAMILY_RULES:
        result = await db.execute(select(UIModelFamilyRule).where(UIModelFamilyRule.keyword == keyword))
        if result.scalars().first():
            continue
        db.add(UIModelFamilyRule(keyword=keyword, model_family=model_family, order_index=order_index))

    await db.commit()
    print("✅ Initial data seeded successfully.")
