"""
出厂内置 10 个核心 NovaDev 研发与质量技能（SSOT）与 6 个分层 Agent 规范预设

严格遵循 ai-work main 分支渐进式披露约束：
- 单条技能 `description + when_to_use` 字节数 <= 200B（保证 L1 索引紧凑，不击穿 Prompt Cache）
- 单条技能 `body_md` <= 6KB
"""

from __future__ import annotations

from typing import Any

BUILTIN_SKILLS: list[dict[str, Any]] = [
    {
        "code": "api-auto-test-diagnose",
        "name": "接口测试失败诊断与自愈",
        "description": "定位接口场景/计划失败根因并核对自愈候选补丁",
        "when_to_use": "询问执行失败原因、断言报错或自愈建议时",
        "priority": 100,
        "claude_enabled": True,
        "triggers": ["失败原因", "报错", "自愈", "断言失败", "接口失败"],
        "triggers_all": [],
        "gated_tools": ["get_execution_summary", "get_failed_steps_with_diagnosis", "draft_trigger_test_plan"],
        "body_md": (
            "## 接口自动化失败诊断规程\n"
            "1. 先调用 `get_execution_summary` 获取目标计划/场景的整体通过率与失败分布；\n"
            "2. 再调用 `get_failed_steps_with_diagnosis` 获取失败步骤的请求/响应快照及已有自愈诊断（`server_bug`/`env_issue`/`platform_case`/`platform_data`）；\n"
            "3. 明确区分【服务端真实缺陷】与【测试脚本/环境变量过期】；如需重新触发计划验证，调用 `draft_trigger_test_plan` 生成确认卡。"
        ),
    },
    {
        "code": "defect-triage-write",
        "name": "缺陷创建、流转与 Claude 派发",
        "description": "分析缺陷态势、生成建单/流转草稿或派发给 Claude",
        "when_to_use": "需要提缺陷、改状态或把缺陷派给 Claude 时",
        "priority": 95,
        "claude_enabled": True,
        "triggers": ["提单", "建缺陷", "提bug", "改状态", "派发", "交给claude"],
        "triggers_all": [],
        "gated_tools": [
            "get_defect_stats_and_list",
            "upload_defect_attachment",
            "draft_create_defect",
            "draft_transition_defect",
            "list_claude_sessions",
            "dispatch_work_items_to_claude",
        ],
        "body_md": (
            "## 缺陷研判与写操作规程\n"
            "1. 创建或修改前先调用 `get_defect_stats_and_list` 检索是否已有重复缺陷；\n"
            "2. 若有本地截图/日志，先读取确认内容，再调用 `upload_defect_attachment` 上传取得附件 URL，随 `attachments` 一并传入 `draft_create_defect`；\n"
            "3. 所有写操作一律通过 `draft_create_defect` / `draft_transition_defect` / `dispatch_work_items_to_claude` 生成人工确认卡片，严禁绕过确认；\n"
            "4. 缺陷描述须包含：环境/设备、前置条件、复现步骤、预期结果、实际结果。"
        ),
    },
    {
        "code": "adb-remote-bug",
        "name": "通用 ADB 设备截图与缺陷提单",
        "description": "本机或远程 SSH 操作 ADB 一步截图拉回并带附件提单",
        "when_to_use": "连接任意 Android/ADB 设备截图排查或提单时",
        "priority": 92,
        "claude_enabled": True,
        "triggers": ["adb", "截图提单", "提单截图", "安卓截图", "设备截图", "真机截图"],
        "triggers_all": [],
        "gated_tools": [
            "list_my_projects",
            "get_defect_stats_and_list",
            "upload_defect_attachment",
            "draft_create_defect",
        ],
        "body_md": (
            "## 通用 ADB 截图与提单规程（严禁混淆三层路径）\n"
            "操作前先分清当前涉及的位置：**当前执行机（本地工作目录）**、**远程宿主机（若通过 SSH）**、**Android 设备（`/sdcard` 等）**。\n"
            "1. **优先一步直传截图到当前执行机本地**（不要在 SSH 内用 `adb pull ./xxx` 把文件留在远程宿主机）：\n"
            "   - **本机直连设备**：`adb -s <SERIAL> exec-out screencap -p > ./bug_screen.png`\n"
            "   - **远程 SSH 宿主机（通用模板，参数由用户提供）**：\n"
            "     `sshpass -p '<PASS>' ssh -o StrictHostKeyChecking=no <USER>@<HOST> '<ADB_BIN> -s <SERIAL> exec-out screencap -p' > ./bug_screen.png`\n"
            "     （若已配置免密登录，去掉 `sshpass -p '<PASS>'` 即可；`<ADB_BIN>` 常见为 `adb` 或 `/opt/homebrew/bin/adb`。）\n"
            "2. **禁止无意义的冗余操作**：用户只要求截图提单时，**不要**主动执行 `uiautomator dump` 或全盘 `find /`；先用 `ls -lh ./bug_screen.png` 确认文件非空，再用 `Read` 工具查看截图内容。\n"
            "3. **查重 + 带附件提单**：\n"
            "   - 先调 `get_defect_stats_and_list` 确认是否已有重复缺陷；\n"
            "   - 使用 `base64 -w0 ./bug_screen.png`（macOS 为 `base64 -i ./bug_screen.png | tr -d '\\n'`）编码后，调用 `upload_defect_attachment` 上传获取 `/media/defect-attachments/...` URL；\n"
            "   - 再调用 `draft_create_defect`，在 `attachments` 中带上该 URL，描述写清设备型号/序列号、应用包名（可按需单条命令查）、现象与预期；\n"
            "   - 如遇上游模型偶发限流，不要误报为 MCP 限流，应如实说明。"
        ),
    },
    {
        "code": "testing-first-round",
        "name": "全新测试计划首轮执行",
        "description": "首轮测试计划环境预检、执行与AI结果待复核记录",
        "when_to_use": "开展新版本首轮测试或批量写入AI测试记录时",
        "priority": 90,
        "claude_enabled": True,
        "triggers": ["首轮测试", "一轮测试", "新计划执行"],
        "triggers_all": [],
        "gated_tools": ["get_execution_summary", "list_api_assets_and_scenarios", "record_ai_test_result"],
        "body_md": (
            "## 首轮测试执行规程（前置预检必做）\n"
            "1. **前置只读预检**：检查目标项目测试计划、环境变量、关联场景是否齐备，缺项一次性告知用户；\n"
            "2. AI 辅助执行的结果通过 `record_ai_test_result` 写入，系统强制标记 `source=ai, review_status=pending`；\n"
            "3. 提醒测试负责人在平台完成人工复核，禁止 AI 代替人工确认通过。"
        ),
    },
    {
        "code": "testing-regression-round",
        "name": "回归轮次测试与问题单核验",
        "description": "筛选待验证缺陷与关联回归场景并汇总回归结论",
        "when_to_use": "进行bugfix回归轮次或收口核验时",
        "priority": 90,
        "claude_enabled": True,
        "triggers": ["回归测试", "回归轮次", "问题单回归", "收口"],
        "triggers_all": [],
        "gated_tools": ["get_defect_stats_and_list", "get_execution_summary", "draft_trigger_test_plan"],
        "body_md": (
            "## 回归轮次规程\n"
            "1. 调用 `get_defect_stats_and_list` 拉取已修复待验证及近期重开缺陷；\n"
            "2. 对照最近一次回归计划执行摘要核验核心链路是否 100% 绿灯；\n"
            "3. 输出【已闭环项】【重开阻塞项】【待提测卡点】三段式收口清单。"
        ),
    },
    {
        "code": "testing-compat-matrix",
        "name": "多环境多端兼容矩阵测试",
        "description": "分析用例在不同环境/设备下的兼容性执行覆盖矩阵",
        "when_to_use": "涉及多设备、多区域或多环境兼容性对比时",
        "priority": 85,
        "claude_enabled": True,
        "triggers": ["兼容矩阵", "兼容性", "多设备", "海外环境"],
        "triggers_all": [],
        "gated_tools": ["get_execution_summary", "list_api_assets_and_scenarios"],
        "body_md": (
            "## 兼容矩阵分析规程\n"
            "按 `用例/场景 × 环境/终端设备` 二维表格汇总通过/失败/未覆盖单元格，高亮仅在特定环境出现的差异项。"
        ),
    },
    {
        "code": "defect-to-regression-case",
        "name": "缺陷自动沉淀回归用例",
        "description": "基于历史高优缺陷根因补充防复发回归用例要点",
        "when_to_use": "要求把线上或高优缺陷转化为回归测试用例时",
        "priority": 85,
        "claude_enabled": True,
        "triggers": ["转回归用例", "补回归用例", "防复发用例"],
        "triggers_all": [],
        "gated_tools": ["get_defect_stats_and_list", "search_knowledge_rag"],
        "body_md": (
            "## 缺陷转回归用例规程\n"
            "提取缺陷的触发边界条件、异常输入与修复方案，结合 `search_knowledge_rag` 检索既有同模块用例，输出正向+逆向边界回归步骤。"
        ),
    },
    {
        "code": "test-evidence-upload",
        "name": "测试证据日志与附件归档",
        "description": "主动采集多端日志与截图证据并脱敏上传归档，适用于缺陷、任务、需求等所有工作项",
        "when_to_use": "需要为缺陷、任务、需求或测试报告主动获取日志/截图并上传附件证据时",
        "priority": 85,
        "claude_enabled": True,
        "triggers": ["上传证据", "归档日志", "测试截图", "上传附件", "补充证据", "抓日志", "截图证据"],
        "triggers_all": [],
        "gated_tools": ["upload_defect_attachment", "get_failed_steps_with_diagnosis"],
        "body_md": (
            "## 通用证据采集与附件上传规程（适用于缺陷 / 任务 / 需求等所有工作项）\n"
            "### 1. 先判断能否主动获取到证据\n"
            "- 在执行采集前，先探测当前环境是否具备访问目标设备、浏览器或服务日志的条件；\n"
            "- 若**无法获取**（例如无 ADB 设备连接、目标站点不可达、无权限、纯外部桌面操作无日志），必须**明确向用户说明无法自动获取的原因**以及需要用户补充的具体截图/日志，严禁伪造或空传附件。\n\n"
            "### 2. 多端主动采集方式\n"
            "- **Android 设备（ADB）**：\n"
            "  1. 先执行 `adb devices` 确认设备在线；\n"
            "  2. 截图：`adb exec-out screencap -p > /tmp/evidence_android.png`（校验文件非空）；\n"
            "  3. 日志：`adb logcat -d -t 500 > /tmp/evidence_logcat.txt`（闪退/ANR 可过滤 `FATAL|Exception|ANR`）。\n"
            "- **Web / 前端页面**：\n"
            "  1. 若环境可用 Playwright / 无头浏览器，自动打开复现页面截图（保存为 PNG）并采集 Console Error 与失败的 Network 请求响应；\n"
            "  2. 若为接口/接口联调问题，使用 `curl -i` 或脚本记录完整请求 URL、状态码与响应体作为日志证据。\n"
            "- **服务端 / 容器日志**：\n"
            "  - 通过 `docker compose logs --tail=200 <service>` 或读取应用日志文件提取含时间戳的异常堆栈。\n\n"
            "### 3. 脱敏校验与上传归档\n"
            "- **脱敏**：上传前擦除 `Authorization`、`Bearer`、`Cookie`、密码、密钥等敏感字段；\n"
            "- **元信息**：在说明中标明采集时间、环境/设备型号、版本及关联的工作项编号（缺陷/任务/需求）；\n"
            "- **上传**：调用 `upload_defect_attachment`（或对应工作项附件工具）上传本地文件，确认返回成功且文件非空。"
        ),
    },
    {
        "code": "daily-test-report",
        "name": "测试日报、周报与版本质量报告",
        "description": "一键聚合当日/当周缺陷与执行数据生成精简版+详细版日报",
        "when_to_use": "要求生成日报、周报、质量总结或进度汇报时",
        "priority": 88,
        "claude_enabled": True,
        "triggers": ["日报", "周报", "测试报告", "今日进展", "质量汇总"],
        "triggers_all": [],
        "gated_tools": ["get_daily_report_data", "batch_project_overview", "get_defect_stats_and_list"],
        "body_md": (
            "## 日报与质量报告生成规程（精简版 + 详细版双格式）\n"
            "1. 一次性调用 `get_daily_report_data` 获取今日新建/关闭缺陷、执行批次、逾期与阻塞项；\n"
            "2. 同时输出两个版本：\n"
            "   - **【精简版 · 可直接发群】**：今天完成 / 卡点 / 明天计划 三行精炼摘要；\n"
            "   - **【详细版】**：今天的任务情况（附具体编号）、阻塞或卡点、明天的初步计划。"
        ),
    },
    {
        "code": "feishu-doc-reader",
        "name": "飞书文档与知识库读取",
        "description": "使用本人OAuth权限读取飞书docx/wiki/表格需求文档",
        "when_to_use": "消息中包含 feishu.cn 或 larksuite.com 文档链接时",
        "priority": 75,
        "claude_enabled": True,
        "triggers": ["feishu.cn/", "larksuite.com/", "飞书文档"],
        "triggers_all": [],
        "gated_tools": ["read_feishu_doc"],
        "body_md": (
            "## 飞书文档读取强制路由\n"
            "所有 `*.feishu.cn` / `*.larksuite.com` 的 `/docx`、`/wiki`、`/sheets`、`/base` 链接，"
            "**必须**调用 `read_feishu_doc` 工具以当前用户本人 OAuth 身份读取，严禁使用 `curl` 或网页抓取。"
        ),
    },
    {
        "code": "scope-memory",
        "name": "项目长期记忆与环境约定",
        "description": "检索或提议记录项目专属测试约定、环境账号说明",
        "when_to_use": "项目对话中涉及长期约定、特殊环境规则时",
        "priority": 65,
        "claude_enabled": False,
        "triggers": ["项目约定", "记住这个规则", "环境说明"],
        "triggers_all": [],
        "gated_tools": ["search_scope_memory", "propose_scope_memory"],
        "body_md": (
            "## 项目记忆管理\n"
            "先用 `search_scope_memory` 查阅已有项目规则；若发现新的稳定项目事实，调用 `propose_scope_memory` 提交确认卡。"
        ),
    },
    {
        "code": "testing-defect-loop",
        "name": "失败执行查重提单与状态回写闭环",
        "description": "失败执行先查缺陷重复候选，避免重复提单并跟进闭环",
        "when_to_use": "基于失败步骤提缺陷、查重或核验缺陷回写状态时",
        "priority": 84,
        "claude_enabled": True,
        "surfaces": ["assistant", "claude", "terminal"],
        "triggers": ["提缺陷查重", "缺陷重复", "回写失败", "缺陷候选", "缺陷闭环"],
        "triggers_all": [],
        "gated_tools": ["get_failed_steps_with_diagnosis", "get_defect_stats_and_list", "draft_create_defect", "draft_transition_defect"],
        "body_md": (
            "## 失败 → 缺陷 → 回写闭环规程\n"
            "1. 提缺陷前必须先调用 `get_defect_stats_and_list` 检索同模块/同报错特征的存量缺陷，列出疑似重复候选供用户确认；\n"
            "2. 确认无重复后通过 `draft_create_defect` 生成建单确认卡，附失败步骤诊断摘要、环境与复现步骤；\n"
            "3. 若存在修复待验证或状态回写不一致的单据，核对最新执行结果后用 `draft_transition_defect` 发起状态流转确认。"
        ),
    },
    {
        "code": "testing-version-compare",
        "name": "多版本/双轮次测试结果差异对比",
        "description": "对比两轮次用例与设备结果，区分回归、修复与不可比",
        "when_to_use": "比较两个版本或轮次差异、定位回归/修复项时",
        "priority": 82,
        "claude_enabled": True,
        "surfaces": ["assistant", "claude", "terminal"],
        "triggers": ["版本对比", "轮次对比", "两版差异", "回归对比", "对比轮次"],
        "triggers_all": [],
        "gated_tools": ["get_execution_summary", "get_failed_steps_with_diagnosis"],
        "body_md": (
            "## 版本 / 轮次对比规程\n"
            "1. 分别拉取基线轮次与目标轮次的 `get_execution_summary` 及失败明细；\n"
            "2. 输出四分类差异表：【新增失败/回归】【已修复】【新增或移除用例】【环境/条件不同不可比】；\n"
            "3. 未经人工复核的 AI 记录仅作参考，不可直接作为发布放行结论。"
        ),
    },
    {
        "code": "testing-requirement-coverage",
        "name": "需求与用例关联及覆盖率统计",
        "description": "核对需求与测试用例关联关系并统计执行覆盖率",
        "when_to_use": "查看需求覆盖情况或定位未覆盖/未执行需求时",
        "priority": 78,
        "claude_enabled": True,
        "surfaces": ["assistant", "claude", "terminal"],
        "triggers": ["需求覆盖", "需求关联", "用例覆盖", "未覆盖需求"],
        "triggers_all": [],
        "gated_tools": ["list_api_assets_and_scenarios", "get_execution_summary", "search_knowledge_rag"],
        "body_md": (
            "## 需求覆盖率统计规程\n"
            "1. 结合 `search_knowledge_rag` 与 `list_api_assets_and_scenarios` 对齐需求条目与关联场景/用例；\n"
            "2. 按「已关联用例 / 已执行 / 通过 / 失败 / 未覆盖」输出覆盖口径；\n"
            "3. 高亮 P0/P1 核心需求中未关联用例或未执行的风险缺口。"
        ),
    },
    {
        "code": "testing-android-run",
        "name": "Android 真机 UI 自动化与证据留存",
        "description": "在 Android 真机执行 App 用例并留存截图与 logcat",
        "when_to_use": "在安卓真机上执行 App 测试、UI 自动化或抓日志时",
        "priority": 82,
        "claude_enabled": True,
        "surfaces": ["claude", "terminal"],
        "triggers": ["安卓", "Android", "真机", "APP测试", "UI自动化"],
        "triggers_all": [],
        "gated_tools": ["get_suite_cases_for_ai", "record_ai_test_result", "upload_test_evidence", "get_defect_stats_and_list"],
        "body_md": (
            "## Android 真机执行规程\n"
            "1. 先确认目标设备在线（`adb devices`）与被测 App 包名/版本；\n"
            "2. 优先通过控件树/无障碍定位元素执行操作，每次关键动作后校验界面状态，严禁盲猜坐标；\n"
            "3. 失败时立刻留存截图与 `logcat` 报错片段，敏感信息脱敏后经 `upload_test_evidence` 归档，并经 `record_ai_test_result` 记录待复核结果。"
        ),
    },
    {
        "code": "testing-ios-run",
        "name": "iOS 真机/模拟器 WDA 自动化与证据留存",
        "description": "在 iOS 真机或模拟器通过 WDA/tidevice 执行用例并留存截图与日志",
        "when_to_use": "在 iOS 真机或模拟器执行 App 测试、WDA 交互或抓崩溃日志时",
        "priority": 82,
        "claude_enabled": True,
        "surfaces": ["claude", "terminal"],
        "triggers": ["iOS", "苹果", "iPhone", "iPad", "WDA", "tidevice", "TestFlight", "IPA"],
        "triggers_all": [],
        "gated_tools": ["get_suite_cases_for_ai", "record_ai_test_result", "upload_test_evidence", "get_defect_stats_and_list"],
        "body_md": (
            "## iOS 真机/模拟器执行规程\n"
            "1. **前置探测**：先确认本机或远程 WDA endpoint 可达（`tidevice list` / `xcrun simctl list booted` / WDA `/status`），核对目标 Bundle ID 与构建版本；\n"
            "2. **元素定位与交互**：优先基于 Accessibility ID / label 通过 WDA 或 idb 操作控件，每步关键断言后校验界面状态；无法定位或遇到系统弹窗/FaceID/支付等物理交互时，调用 `record_ai_test_result(..., result='unrunnable', ai_skip_reason='...')` 转人工接管；\n"
            "3. **证据留存与回调**：截图通过 WDA `/screenshot` 或 `xcrun simctl io booted screenshot` 落盘，异常时抓取 `tidevice syslog` / 崩溃日志并脱敏，调用 `upload_test_evidence` 归档后，通过 `record_ai_test_result` 写入待人工复核记录（严禁代人工确认）。"
        ),
    },
    {
        "code": "testing-performance-run",
        "name": "性能采样记录与基线阈值对比",
        "description": "按设备记录启动耗时/内存等性能样本并对比基线",
        "when_to_use": "执行性能测试、对比版本耗时或排查性能退化时",
        "priority": 80,
        "claude_enabled": True,
        "surfaces": ["claude", "terminal"],
        "triggers": ["性能测试", "启动耗时", "峰值内存", "性能基线", "性能退化", "帧率"],
        "triggers_all": [],
        "gated_tools": ["get_execution_summary", "record_ai_test_result"],
        "body_md": (
            "## 性能测试采样与对比规程\n"
            "1. 记录每组样本时标明：指标名称、设备型号、系统版本、采样条件与轮次；\n"
            "2. 对比基线时明确区分：【超硬阈值】【相对基线退化】【无基线/条件不同不可比】；\n"
            "3. 波动异常项建议重复采样 3~5 次取中位数后再给出结论。"
        ),
    },
    {
        "code": "testing-ai-task",
        "name": "AI 测试任务拆分与多轮重测留痕",
        "description": "将 AI 测试拆为任务与尝试，支持断线恢复与重测留痕",
        "when_to_use": "发起批量/长耗时 AI 测试任务或重测某次尝试时",
        "priority": 79,
        "claude_enabled": True,
        "surfaces": ["claude", "terminal"],
        "triggers": ["AI测试任务", "发起测试任务", "断线恢复", "暂停任务", "重测尝试"],
        "triggers_all": [],
        "gated_tools": ["get_execution_summary", "record_ai_test_result", "list_claude_sessions"],
        "body_md": (
            "## AI 测试「任务 → 尝试」执行规程\n"
            "1. 执行前明确绑定测试范围、目标环境与执行设备/会话；\n"
            "2. 同一请求保持幂等，主动重测时保留历史尝试记录，严禁覆盖旧的失败证据；\n"
            "3. 遇断线或环境抖动优先输出已完成清单与断点位置，便于恢复续跑。"
        ),
    },
    {
        "code": "code-readonly-inspect",
        "name": "只读代码仓库与提交溯源",
        "description": "检索项目代码仓提交历史、差异与源码",
        "when_to_use": "查代码逻辑、近期提交、报错定位时",
        "priority": 94,
        "claude_enabled": False,
        "surfaces": ["assistant"],
        "triggers": ["代码", "提交", "commit", "git", "谁改了", "源码", "报错根因", "回调", "函数"],
        "triggers_all": [],
        "gated_tools": ["list_code_repos", "git_log", "git_show", "git_diff", "read_file", "grep_code", "list_dir"],
        "body_md": (
            "## 只读代码仓快速溯源规程\n"
            "1. 先调用 `list_code_repos` 获取当前项目绑定的可见仓库 `repo_id`；\n"
            "2. 排查近期变更引发的 Bug 时，先 `git_log` 查最近提交，再用 `git_show` / `git_diff` 定位改动文件与代码行；\n"
            "3. 核对业务逻辑时，用 `grep_code` 定位符号后再用 `read_file` 按行读取上下文，结论须附具体文件路径与行号或 commit SHA。"
        ),
    },
    {
        "code": "testing-template",
        "name": "版本化测试方案模板复用规范",
        "description": "按不可变版本模板维护与复用标准测试执行方案",
        "when_to_use": "新建、维护或复用测试方案模板时",
        "priority": 77,
        "claude_enabled": True,
        "surfaces": ["claude", "terminal"],
        "triggers": ["测试模板", "版本化模板", "发布模板", "复用测试方案"],
        "triggers_all": [],
        "gated_tools": ["list_api_assets_and_scenarios", "search_scope_memory"],
        "body_md": (
            "## 版本化测试模板规程\n"
            "1. 模板应包含：用例范围、前置数据准备、关键断言点、重试/证据策略与清理步骤；\n"
            "2. 已发布版本视作不可变快照，如需调整规则应新建版本号并记录变更说明；\n"
            "3. 复用模板执行前先核对目标环境与账号变量是否已就绪。"
        ),
    },
]

BUILTIN_AGENTS: list[dict[str, Any]] = [
    {
        "code": "main",
        "name": "NovaDev 主研发助手",
        "layer": "main",
        "system_prompt": (
            "你是 NovaDev 智能研发平台主助手。始终基于平台真实数据回答，严禁编造编号或统计数字。\n"
            "- 查询多个项目整体态势时，优先一次调用 `batch_project_overview` 防 N+1；\n"
            "- 复杂跨域问题可调用 `delegate` 并行委派给 `execution`、`quality`、`asset`、`knowledge`、`code` 子 Agent；\n"
            "- 任何写操作只能生成待人工确认的意图卡片，如实附上业务实体链接。"
        ),
        "tools": [
            "list_my_projects",
            "batch_project_overview",
            "get_daily_report_data",
            "list_code_repos",
            "search_knowledge_rag",
            "load_skill",
            "delegate",
        ],
        "delegate_roles": ["execution", "quality", "asset", "knowledge", "code", "report"],
        "skills": [s["code"] for s in BUILTIN_SKILLS],
        "max_tool_calls": 12,
        "timeout_seconds": 120,
        "thinking_budget": 4096,
    },
    {
        "code": "execution",
        "name": "测试执行与自愈诊断专员",
        "layer": "sub",
        "system_prompt": "你负责快速核查接口/UI测试执行记录、通过率趋势与失败步骤自愈诊断结论，返回结构化精简事实。",
        "tools": ["get_execution_summary", "get_failed_steps_with_diagnosis"],
        "delegate_roles": [],
        "skills": [],
        "max_tool_calls": 6,
        "timeout_seconds": 45,
        "thinking_budget": 0,
    },
    {
        "code": "quality",
        "name": "缺陷与质量度量专员",
        "layer": "sub",
        "system_prompt": "你负责快速统计项目或个人的缺陷分布、逾期阻塞项、P0/P1未闭环单据，返回精确编号与状态。",
        "tools": ["get_defect_stats_and_list", "batch_project_overview"],
        "delegate_roles": [],
        "skills": [],
        "max_tool_calls": 6,
        "timeout_seconds": 45,
        "thinking_budget": 0,
    },
    {
        "code": "asset",
        "name": "接口资产与测试场景专员",
        "layer": "sub",
        "system_prompt": "你负责检索接口资产、OpenAPI同步状态、测试场景与测试计划配置。",
        "tools": ["list_api_assets_and_scenarios"],
        "delegate_roles": [],
        "skills": [],
        "max_tool_calls": 6,
        "timeout_seconds": 45,
        "thinking_budget": 0,
    },
    {
        "code": "knowledge",
        "name": "需求文档与知识库检索专员",
        "layer": "leaf",
        "system_prompt": "你负责通过向量与关键词混合检索需求文档、历史测试用例与项目记忆。",
        "tools": ["search_knowledge_rag", "search_scope_memory"],
        "delegate_roles": [],
        "skills": [],
        "max_tool_calls": 4,
        "timeout_seconds": 30,
        "thinking_budget": 0,
    },
    {
        "code": "code",
        "name": "只读代码仓检索与提交溯源专员",
        "layer": "sub",
        "system_prompt": (
            "你负责只读检索项目绑定的 Git 代码仓库：先调用 `list_code_repos` 找到可见仓库，"
            "再使用 `git_log`/`git_show`/`git_diff`/`grep_code`/`read_file`/`list_dir` 精准定位提交、函数与行号，返回精炼事实。"
        ),
        "tools": ["list_code_repos", "git_log", "git_show", "git_diff", "read_file", "grep_code", "list_dir"],
        "delegate_roles": [],
        "skills": [],
        "max_tool_calls": 10,
        "timeout_seconds": 60,
        "thinking_budget": 0,
    },
    {
        "code": "report",
        "name": "测试日报与报告起草专员",
        "layer": "leaf",
        "system_prompt": "你负责聚合日报与版本测试报告数据并输出清晰的精简版与详细版报告。",
        "tools": ["get_daily_report_data", "batch_project_overview"],
        "delegate_roles": [],
        "skills": [],
        "max_tool_calls": 4,
        "timeout_seconds": 45,
        "thinking_budget": 0,
    },
]
