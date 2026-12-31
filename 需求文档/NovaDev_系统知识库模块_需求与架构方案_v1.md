# NovaDev 系统知识库模块（`knowledge`）需求与架构方案（v3.6 现网对齐与落地收口版）

> **v3.6 修订摘要（本次检视后更正与优化）**：① **更正与现网关系**：现网没有独立 Wiki，`ai_platform/knowledge` 仅是检索聚合层，新模块是其预留的 `wiki` provider（见 1.3）；PRD 文档属测试管理，不迁移、不收拢；② 发布模型改为 `publish_mode: auto|manual`（3.1.2.5）；③ 补齐 Yjs 内核 4 项缺口（3.1.2.6）；④ 中文检索落地方案（3.4）；⑤ 导入导出与上传安全红线（3.3.5）；⑥ 权限预设化与易用性收口（2.6）；⑦ 工期重估并拆分 K1A-1/K1A-2，P2 项后置（第五章）；⑧ 新增易用性验收（6.8）。

> **文档状态（v3.5 基线，以上 v3.6 修订优先）**：施工定稿终版 v3.5（在 v3.4 工程底座上，从真实用户全动线出发完成 **9 项易用性、逻辑自洽与可操作性闭环升级**：团队初稿共创可见性与「放弃草稿修改」后悔药、一键免弹窗极速新建与直发、图片签名时间桶缓存与超时静默续签、项目空间零配置懒初始化与 `ProjectDocsTab` 单入口收口、正文 `@` 发布时去重通知防半成品轰炸、未传完图片关页拦截、搜索/引用直达高亮段落、小屏嵌入防挤压与深浅主题语义底色、移动端卡片流式阅读）  
> **现网代码基线**：严格对齐已落地的全平台 11 模块架构（`registry_bootstrap.py`）、最新 Alembic 迁移头 **`v91_project_dev_qa_alignment`**（知识库接续为 **`v92_knowledge_base_core`**）、`iam`（`iam_departments` 部门树 + `sys_groups` 职能组 + `UserOffboardedEvent`）、`projects`（`ProjectWorkspace.vue` 工作台 + `ProjectScopeResolver` Redis 缓存与 4 级项目角色）、`work_items`（`requirement` / `task` / `defect` + `work_item_links`）及 `ai_platform/knowledge/service.py`（`KnowledgeSourceProvider` IoC + `pgvector:pg16`）。  
> **核心定位**：构建 **“能独立用、能联动用、零锁实时协同、排版美观、进出兼容、五层权限严密隔离、人可读、AI 可写可查、易维护不腐烂”** 的企业级 AI 原生研发与质量 Wiki 知识库。

---

## 零、主流知识库平台全维度对标与架构取舍

围绕「空间组织、编辑与协同、关联与复用、权限与安全、导入导出、检索与 AI」6 大核心维度，横向对标 **飞书知识库、语雀、Confluence、Notion、Outline**，明确 NovaDev 的设计取舍：

| 对标维度 | 主流标杆做法（飞书 / 语雀 / Confluence / Notion / Outline） | NovaDev `knowledge` 优化定稿方案（✅ 吸收并超越 / ❌ 规避包袱） |
|---|---|---|
| **1. 空间与目录组织** | **飞书/语雀/Confluence**：空间（Space）隔离 + 无限级目录树 + 文件夹本身可写导读正文；<br>**Notion**：无边界自由嵌套（团队大后极易迷路） | ✅ 采用 **「4 类标准空间（全局/部门/项目/个人）+ 无限级目录树」**；文件夹节点兼具**导读正文 + 自动子文档卡片目录**；支持目录置顶、拖拽改父节点、跨空间搬家 **URL 永久不死链**；<br>❌ 不搞无边界套娃多维数据库（结构化单据归 `work_items` / `projects`） |
| **2. 编辑器、排版美化与协同** | **飞书/Notion**：块级富媒体 + `/` 菜单 + `CRDT` 多人无锁实时协同；<br>**Outline**：Markdown 快捷键极度顺滑；<br>**Confluence**：旧富文本笨重、编辑锁经常卡死 | ✅ 一期直接落地 **`TipTap + Yjs`（后端 `pycrdt` + Redis WAL/PubSub）零锁多人实时协同**；支持 **WYSIWYG ↔ Markdown 双模**、宽窄版心、头部属性栏（维护人/阅读时长/标签）、分栏、多语言代码 Tab、Mermaid/脑图/公式、表格列宽与底色、图片缩放/环绕/替换/灯箱、**草稿协同态与已发布态双轨分离** |
| **3. 知识双链与业务融合** | **Notion/Outline/飞书**：`[[` 页面双向链接 + 底部反向引用（Backlinks）；<br>**Confluence + Jira**：插入 Jira 单据实时状态宏（但跨系统配置繁琐） | ✅ 原生内置 **`[[` 站内文档双链 + 自动「反向引用（Backlinks）」面板**；<br>✅ **单库零配置降维打击**：输入 `#` 或粘贴链接即可嵌入 **需求 / 任务 / 缺陷 / 测试用例 / 质量报告 / 接口资产** 实时状态胶囊，自动写 `work_item_links` 双向可查；关闭任一业务模块自动降级为快照纯文本，**独立当纯 Wiki 用也 100% 完整** |
| **4. 权限模型与企业防泄密** | **飞书/Confluence**：空间级（按人/部门/群组）4 级角色 + 单页面/子目录权限覆写（页面保护锁 / 私密子目录）+ 403 一键申请权限 + 动态水印与外链管控 | ✅ 升级为 **「五层纵深权限模型」**：平台 RBAC × 空间多主体授权（**人 / `iam_departments` 部门含下级 / `sys_groups` 职能组**）× **4 级角色（`space_admin` / `editor` / `commenter` / `viewer`）** × **目录/单篇权限覆写（编辑保护锁 / 私密子树）** × 三级分享与受控附件鉴权流 |
| **5. 多兼容导入导出** | **语雀/Outline**：Markdown + 图片 `.zip` 包整库导入导出；<br>**飞书/Confluence**：Word/PDF 导入导出、剪贴板图文直粘自动洗样式 | ✅ **进出自由零锁定**：支持 `.md` / `.docx` / `.pdf` / `.html` / `.txt` / **语雀·Confluence·Obsidian `.zip` 目录图片包** 异步导入（带成功/失败明细报告）；网页/飞书/Excel 粘贴自动洗样式并转存外链图；支持单篇 `.md/.docx/.pdf/.html` 与整空间 `.zip(含 assets/)` 导出 |
| **6. 检索、AI 写作与问答** | **Notion AI / 飞书智能伙伴**：编辑器内 `/ai` 排版润色摘要 + 基于权限隔离的全库知识问答（带原文引用） | ✅ **AI 读写双闭环**：编辑器内 **`/ai` 写作副驾驶**（乱格式一键美化排版、自然语言画 Mermaid 图、自动生成摘要、纪要一键转研发任务）+ **`pg_trgm` + 分词 `tsvector` + `pgvector` RRF 混合检索** + Grounded RAG `[1][2]` 引用问答 + 全平台助手/飞书机器人/Claude MCP 直连 |

---

## 一、核心架构定调：独立成模块 + 原生双向嵌入

1. **为什么 `knowledge` 必须是独立一级模块，绝不塞进 `projects`？**
   - 企业超过一半的高价值研发知识不归属单一项目：**公司级规范/安全红线/新人入职指南（`global`）**、**后端/前端/测试职能沉淀与排障手册（`department`）**、**跨项目公共架构与基础协议**、**个人调研笔记与草稿（`personal`）**；
   - **独立运行保障**：在 `registry_bootstrap.py` 注册 `MODULE_MANIFEST(code="knowledge")`（一级导航 `/knowledge`）。即使部署环境通过 `ENABLED_MODULES` 关闭了 `projects` / `work_items` / `test_management` / `ai_platform`，`/knowledge` 依然是一套功能完备、可独立交付的企业级协同 Wiki。
2. **与现有业务模块的无缝联动方式**：
   - **项目管理工作台单入口融合 + 零配置懒初始化**：对齐现网 `ProjectWorkspace.vue`（`/management/projects/:id?tab=docs` → `ProjectDocsTab.vue`），通过 `isModuleEnabled('knowledge')` 原地挂载 **`KbProjectEmbeddedTab.vue`** ，**与现有「本项目需求文档 / PRD 中心」并列保留**（v3.6 更正：该 PRD 区块读取的是 `test_management` 的 PRD 业务文档，作为 AI 用例生成的输入，**不迁移、不收拢进 Wiki**；页面分为「📖 项目知识空间（Wiki）」与「📄 需求 PRD（测试管理）」两个清晰区块，PRD 行提供可选动作「转为 Wiki 文档」）；**首次点进任意项目的知识库 Tab（或归档报告/沉淀缺陷）时自动懒初始化该项目专属知识空间与默认 3 个标准目录（PRD 需求 / 技术方案 / 测试与复盘）**，普通成员无需干等项目管理员手动点“开通”；系统初始化同步幂等预置 1 个「🏢 团队公共知识库」与 3 分钟上手示例文档，彻底告别冷启动空白页；
   - **工作项与测试管理联动**：缺陷结单/复盘一键生成《排障经验文档》草稿；测试管理《发布质量报告》定稿一键归档至项目知识空间；需求/设计 Wiki 文档一键送入 `test_management` AI 生成测试用例；文档内动作项一键转为 `wi_tasks`；
   - **AI 中台零耦合直连**：向 `ai_platform.domain_registry` 注册 `WIKI_KB_PROVIDER`（`source_type="wiki"`）与 `WIKI_ENTITY_PROVIDER`（`entity_type="kb_doc"`），悬浮助手、`EntityAiPanel`、飞书 `/ai`、Claude MCP `search_knowledge` 零改造立即获得系统知识库检索与上下文能力。

### 1.3 与现网 `ai_platform/knowledge` 的关系（v3.6 新增：现网核实结论）

**现网核实**：`ai_platform/knowledge/service.py` 仅是 **检索聚合层（IoC）**——自身无表、无文档存储，只通过 `domain_registry.list_kb_providers()` 向各知识源发查询并统一做 Fail-Closed 权限复核；今日已注册源：需求文档（测试管理 PRD）、缺陷经验库、项目长期记忆、代码仓文档。其文件头注释已预留「未来挂接 Wiki 只需注册 1 个 `wiki` provider」。**现网不存在独立的知识库/Wiki 产品，因此没有“存量 Wiki 文档迁移”问题，新模块是全新建设。**

| 议题 | 结论 |
|---|---|
| 命名与分工 | 后端模块 `knowledge`（内容生产与存储：空间/文档/协同/权限/导入导出）；`ai_platform/knowledge`（检索聚合）保持不变。对用户统一叫「知识库」，仅一个入口 `/knowledge`，不出现第二套知识库 |
| 现有 PRD 文档 | 继续由 `test_management` 持有，**不迁移**；通过现有需求文档 provider 在统一检索/RAG 中可被命中，**不复制数据**；Wiki 文档可一键送入用例生成，PRD 可一键「转为 Wiki 文档」（可选，复制而非搬迁） |
| `ProjectDocsTab` | 不拆除 PRD 区块，新增「项目知识空间」区块（见第一章第 2 点） |
| RAG 索引链路 | **只保留一条对外检索链路**：Wiki 仅注册 `WIKI_KB_PROVIDER`（`source_type="wiki"`）接入 `ai_platform/knowledge` 聚合；`kb_document_chunks` 仅作为该 provider 的内部索引数据，不另开对外检索入口；其他源（缺陷/记忆/代码仓）索引不动 |
| 代码仓镜像 | 代码仓 `docs/**/*.md` 现为 `CODE_REPO_KB_PROVIDER` 检索源；K3 镜像进 Wiki 后，需在聚合层按 `source_ref` 去重，避免同一文档双份命中 |

---

## 二、企业级五层纵深权限与安全防泄密设计（核心重点）

对标飞书知识库与 Confluence 企业版，同时 100% 复用 NovaDev 现有 `iam`（`User` / `IAMDepartment` / `Group` / `Permission`）与 `projects`（`ProjectScopeResolver`），建立 **好理解、好维护、无越权死角** 的五层权限架构：

```text
请求入口 ──▶ [L1 平台 RBAC 功能守卫] ──▶ [L2 空间可见性与 4 级角色裁决]
         ──▶ [L3 目录/文档级覆写与编辑保护锁] ──▶ [L4 受控分享与水印 DLP]
         ──▶ [L5 附件流 / Yjs WebSocket / RAG / 双链反查 四大旁路强制闭环]
```

### 2.1 第一层：平台级 RBAC 功能权限（接入 `init_db.py` `DEFAULT_PERMISSIONS`）

| 权限码 | 权限名称 | 默认授予策略与职责边界 |
|---|---|---|
| `kb:space:view` | 知识库：访问与阅读 | **全员默认授予**（决定能否进入 `/knowledge` 模块；具体能看哪些空间由 L2/L3 决定） |
| `kb:space:create` | 知识库：创建公共/部门空间 | 默认授部门负责人、PM、Tech/QA Lead（注：每位活跃员工首次访问自动拥有 1 个专属 `personal` 个人空间；项目空间由项目 `project_owner`/`project_admin` 一键开通） |
| `kb:space:manage_all` | 知识库：全局空间治理 | 仅平台管理员 / 知识库管理员持有：管理公共模板库、查看知识运营看板、接管离职员工无主团队空间（**隐私红线**：即使拥有 `manage_all`，也不默认在列表暴露他人未分享的 `personal` 个人私密空间，杜绝管理越界顾虑） |
| `kb:doc:export` | 知识库：文档与空间导出 | 默认授正式员工；外包/受限角色组可摘除此权限，禁止批量导出 `.zip/.pdf/.docx` |
| `kb:doc:share_external` | 知识库：创建外部公开分享链 | **默认仅管理员/授权角色开启**，且受 `config_center` 全局总开关 `kb.allow_public_share`（默认 `false`）双重管控 |

### 2.2 第二层：四类知识空间 × 多主体授权 × 四级空间角色

#### A. 四级空间角色定义（补齐“可评不可改”刚需）
| 空间角色 | 权重 | 阅读已发布文档 | 划词批注 & 底部评论 | 新建/协同编辑/移动文档 | 软删文档（进回收站） | 空间设置/授权/锁文档/清空回收站/整空间导出 |
|---|:---:|:---:|:---:|:---:|:---:|:---:|
| **`space_admin`（空间管理员）** | 40 | ✅（含空间内草稿元数据治理） | ✅ | ✅（含解锁受保护页） | ✅ 任意文档 | ✅ |
| **`editor`（可编辑成员）** | 30 | ✅ | ✅ | ✅（未锁定文档） | ✅ 仅本人创建且无他人子文档（或移入回收站可恢复） | ❌ |
| **`commenter`（可评论成员）** | 20 | ✅ | ✅ | ❌ | ❌ | ❌ |
| **`viewer`（纯只读成员）** | 10 | ✅ | ❌ | ❌ | ❌ | ❌ |

#### B. 多主体批量授权（拒绝几十人逐个手加）
`kb_space_members` 原生支持 3 类授权主体（同一用户命中多条授权时，按 **最高角色优先 `MAX(role_rank)`** 合并）：
1. **`user`（指定个人）**：精确到单个 `users.id`；
2. **`department`（指定部门，直连 `iam_departments`）**：支持勾选 `include_sub_depts=True`（**含所有下级子部门**），新员工入职划入该部门自动获得对应空间权限，调岗自动收回，**零人工维护**；
3. **`group`（指定职能团队/角色组，直连 `sys_groups`）**：如一键授权「测试团队 `QA`」为 `editor`、「开发团队 `DEV`」为 `commenter`。

#### C. 四类空间的默认可见性与 `ProjectScopeResolver` 精确映射
| 空间类型 (`space_type`) | 可见性模式 (`visibility`) | 默认权限映射规则（开箱即用，少配甚至免配） |
|---|---|---|
| **全局公共空间（`global`）** | `tenant_open`（默认）或 `space_members` | 租户全员默认 `commenter`（可读可批注，也可设为 `viewer`），仅 `kb_space_members` 授权的维护组为 `editor` / `space_admin` |
| **部门空间（`department`）** | `dept_members`（默认）或 `tenant_readonly` | 绑定 `department_id`：本部门（含下级）成员默认 `editor`，部门 `leader_id` 自动为 `space_admin`；若开启 `tenant_readonly`，跨部门同事默认 `commenter`/`viewer` |
| **项目空间（`project`）** | `inherit_project`（默认强联动 `projects`） | **实时联动 `projects/scope.py`**：<br>· 项目 `project_owner` / `project_admin` → **`space_admin`**<br>· 项目 `member` → **`editor`**<br>· 项目 `viewer` → **`commenter`**<br>· 若项目 `visibility='open'`：非项目成员的本租户同事默认享 **`commenter`**（可读可提批注，**严禁非项目成员直接乱改项目 PRD/方案**；空间设置可调为 `viewer` 或 `editor`）<br>· 若项目 `visibility='members_only'`：非项目成员**完全不可见**（`kb_space_members` 显式特批的跨组顾问除外）<br>· 若项目状态为 `archived` / `terminated`：项目知识空间**自动进入只读冻结态**！ |
| **个人空间（`personal`）** | `private`（严格私有） | 仅 `owner_id` 本人为 `space_admin`；他人默认完全不可见（除非作者对单篇文档显式添加协作者或一键“迁移发布”至团队/项目空间） |

### 2.3 第三层：目录/单文档级精细权限覆写（页面保护锁 & 私密子树）

95% 的文档保持 `acl_mode = 'inherit'`（直接继承空间角色，零额外查询负担）；针对剩余 5% 的关键治理场景，提供两种极简、无歧义的覆写模式（存储在 `kb_document_acl`）：

1. **🔒 页面编辑保护锁（`acl_mode = 'edit_restricted'` —— 对标飞书“保护文档” / Confluence“限制编辑”）**：
   - **场景**：《公司 Git 分支与发版红线》《核心网关接口规范》放在开放空间供全员查阅批注，但防止普通 `editor` 误删误改；
   - **效果**：空间内原有的读/评论权限不变；**仅文档作者、`space_admin` 及白名单指定主体可编辑**，其他 `editor` 打开时顶部显示“🔒 本文档已开启编辑保护”并自动以只读/批注模式浏览。
2. **🛡️ 私密子目录 / 机密单篇（`acl_mode = 'view_and_edit_restricted'` —— 对标 Confluence“限制查看和编辑”）**：
   - **场景**：项目空间下的《核心密钥与生产拓扑》《供应商商务合同》《架构选型未公开草案》仅限 Tech Lead 与 PM 可见；
   - **祖先路径冒泡继承铁律（防子文档越权漏出）**：`kb_documents` 维护物化祖先路径 `materialized_path`（如 `/root_uuid/folder_uuid/`）。**一旦父目录设为 `view_and_edit_restricted`，其下所有子孙文件夹与文档自动受该白名单交集约束**——无权限者在左侧目录树、全局搜索、RAG 向量问答、双链反查中均 **100% 不可见**（`space_admin` 始终保底可见以防死锁失管）。

### 2.4 第四层：友好权限申请闭环、三级受控分享与动态水印（DLP）

1. **拒绝冰冷 403 —— 一键申请访问/编辑权限**：
   - 当租户内登录员工点开同事发来的站内文档链接 `/knowledge/docs/:id` 却无空间/文档权限时（且该空间允许被申请，非他人 `personal` 私密草稿），前端不展示生硬报错，而是渲染 **「您暂无此文档访问权限 → [申请阅读权限] / [申请协同编辑]（附一句话说明）」**；
   - 点击后生成 `kb_access_requests` 记录并经 `notification_center` 推送站内信 + 飞书交互通知给 `space_admin` / 文档作者，管理员点「同意」即自动写入 `kb_document_acl` 或 `kb_space_members` 并通知申请人！
2. **三级分享管控**：
   - **L1 租户内受控链接（默认）**：仅已有权限成员可开，无权限走上方一键申请；
   - **L2 租户内凭链接可访问**：需本租户账号登录，凭链接获 `viewer` 或 `commenter` 权限（支持设过期时间与随时关闭）；
   - **L3 外部公开脱敏分享（`/share/kb/:token`，默认关闭）**：仅当全局配置开启 + 空间未禁外发 + 用户有 `kb:doc:share_external` 时可用；强制支持 **有效期（如 7 天 / 30 天）、`pbkdf2_sha256` 访问密码、Redis IP 5 次输错限流锁定、一键撤销**，且外链页面自动剥离内部评论批注、协作者邮箱与关联内部缺陷敏感详情。
3. **企业防泄密（水印与禁拷控制）**：
   - 空间或单篇文档可开启 **「网页防截屏暗/明水印（渲染当前阅读者姓名+账号+时间）」** 与 **「禁止非管理员导出 / 复制正文」** 开关。
4. **「👁️ 权限模拟器（谁能看预览）」—— 彻底治好飞书多级权限绕晕管理员的痛点**：
   - 空间/文档权限弹窗右上角内置轻量校验器：输入任意同事姓名，**1 秒算出该同事在本文档的最终有效角色（如 `editor`）及命中规则来源**（如 `来自：研发中心部门授权 + 未命中单页编辑锁`），管理员再也不用靠猜排查权限。

### 2.5 第五层：五大旁路零绕过安全红线（架构师必审防漏点）

1. **图片与附件流 100% 鉴权 + HMAC 短期签名（彻底解决原生 `<img>` 不带 JWT 报 401 的联调死坑）**：
   - 所有图片、视频、Office/PDF 附件统一存入 `backend` 与 `ai-worker` 共享存储卷 `/app/storage/knowledge/`（或 MinIO）并登记 `kb_assets`，严禁暴露静态裸路径；
   - **关键浏览器兼容与长时间停留不裂图机制**：由于前端 JWT 存于 `localStorage`，浏览器原生 `<img src>` / `<video src>` 不会携带 `Authorization` Header——后端统一生成 **按 2 小时时间桶对齐（`exp_bucket`，总有效窗 4 小时）的 HMAC-SHA256 签名 URL**（`/api/v1/knowledge/assets/{asset_id}?exp=...&sig=...`）：同一时间窗内 URL 恒定不变以 **100% 命中浏览器本地磁盘缓存**；同时前端挂载全局 `<img @error>` 静默续签重试钩子（页面挂机过夜导致签名过期时自动调 `POST /docs/{id}/refresh-asset-urls` 无感换签重载），做到**安全防盗链、原生懒加载缓存、挂机一天零裂图**三全其美！
2. **Yjs WebSocket 一次性票据握手与帧级写拦截**：
   - **禁止在 WebSocket URL 中拼接长效 JWT**（防 Nginx/网关日志泄露令牌）；完全对齐 NovaDev `terminal/api.py` 成熟模式：先调 `POST /api/v1/knowledge/docs/{id}/collab-ticket` 校验读写权限并签发 Redis 30 秒一次性 `kbtkt_...` 票据，再建立 WebSocket；
   - **服务端帧级权限强制**：若连接票据角色为 `viewer` / `commenter`（或文档处于 `edit_restricted` / 项目已归档），服务端仅允许下行广播文档与 Awareness 光标，**直接丢弃任何客户端伪造上行的 Yjs 文档修改帧**；
   - **权限变更实时踢出/降级**：当监听到 `ProjectAccessChangedEvent`、空间踢人、文档加锁或 `UserOffboardedEvent` 时，通过 Redis Pub/Sub 立即向对应用户的活跃 WebSocket 发送 `permission_revoked` 帧强制断开或切只读。
3. **草稿隔离与 RAG Fail-Closed 双重权限复核**：
   - **未发布初稿（`status='draft'`）与正在协同尚未点「发布」的增量改动，绝对不写入 `kb_document_chunks` 也不进入全文搜索**；
   - `WIKI_KB_PROVIDER.filter_visible_ids(db, user, doc_ids)` 统一调用同一个 `permissions.filter_readable_doc_ids(...)`（同时校验空间可见性、`ProjectScopeResolver` 与 `kb_document_acl` 祖先路径限制），任何异常一律 Fail-Closed 返回空集。
4. **双链反查（Backlinks）与跨空间快捷引用（`shortcut`）防提权/防标题泄密**：
   - 私密文档 A 引用了公开文档 B 时，在文档 B 底部的「反向引用」接口必须先过阅读者对 A 的可见性过滤——无 A 权限的用户既看不到 A 的标题，也看不到敏感计数提示；
   - **跨空间快捷引用节点（`doc_type='shortcut'`）绝不提权**：快捷节点仅复用目录位置，读写权限 100% 以目标原文档 `shortcut_target_id` 实时裁决；对原文档无读权限的用户在目录树默认隐藏该快捷节点，杜绝“挂快捷方式绕过私密空间”漏洞。
5. **跨空间粘图「源资产读权限前置校验」**：
   - 保存或协同写入引用了其他空间 `asset_id` 的文档时，服务端**必须先校验当前操作人本身对该源 `asset_id` 拥有合法读权限**，且源空间未开启 `watermark_enabled / allow_export=False` 防外泄锁，校验通过才写入 `kb_document_assets`，严防伪造 `asset_id` 窃取他人私密架构图。

---

### 2.6 权限易用性收口与「待我处理」（v3.6 新增）

1. **权限弹窗预设化**：对管理员只露 **3 个预设**——「🌐 全员可读（可评论）/ 👥 仅成员 / 🔒 私密」，人/部门/职能组细分、单页保护锁、私密子树、角色细调均折叠在「高级」；底层五层模型不变；
2. **分享收敛**：L1 与 L2 合并为「租户内链接分享」一级（可选仅已授权者 / 登录即可看，含过期时间）；L3 外部公开分享默认关闭，保持 K3；
3. **权限模拟器**后置至 K1B（K1A 先用预设 + 命中规则来源文案）；
4. **`KnowledgeHome`「待我处理」卡片**：待复核（保鲜到期）、@我的批注、待审批权限申请、未发布草稿提醒；计数同步接入「首页个人工作台」待办聚合。

---

## 三、核心产品体验与技术架构深度设计（易用 · 美观 · 多兼容 · 易维护）

### 3.1 `TipTap + Yjs` 实时协同的 4 大工程防坑设计（一期一步到位）

为确保多人实时协同既像飞书文档一样丝滑，又不给后端运维挖坑，确立以下 4 项工程实现标准：

1. **纯 Python 高性能协同内核（`pycrdt` + Redis Pub/Sub + Redis WAL 单锁合并，零新容器、零多 Worker 脑裂）**：
   - 前端：`@tiptap/vue-3` + `@tiptap/extension-collaboration` + `@tiptap/extension-collaboration-cursor` + `yjs` + `y-indexeddb`（断网本地秒级持久化）；
   - 后端（100% 适配现网 `docker-compose.yml` 多 Worker `backend` 拓扑，免改 Nginx 路由）：任意 API Worker 均可承接 WebSocket，收到客户端 Yjs 增量二进制帧时同步执行两步：① 经 **Redis Pub/Sub（`kb:collab:live:{doc_id}`）** 毫秒级跨 Worker 实时广播；② `RPUSH kb:collab:wal:{doc_id}` 追加写前日志；
   - **防双写覆盖（Lost Update）机制**：落盘绝不盲目用单 Worker 内存覆盖数据库！每隔 3~5 秒或房间空闲时，仅抢到 Redis 互斥锁 `SET kb:collab:flush_lock:{doc_id} NX EX 10` 的唯一 Worker 读取基准 `yjs_state` 并原子排空合并 Redis WAL 队列（利用 CRDT 数学交换律与幂等性无损 `apply_update`），写回 `kb_collab_states`。
2. **主表与高频协同二进制表物理分离（`kb_collab_states`，防 PG 表膨胀）**：
   - 高频协同状态独立存于 `kb_collab_states(document_id PK, tenant_id, collab_epoch, yjs_state BYTEA, draft_title, draft_content_md, draft_content_json, last_editor_id, updated_at)`；
   - `kb_documents` 主表只存低频变更的元数据与**已正式发布的 `content_md` / `content_json`**，既避免高频写主表造成 MVCC 膨胀拖慢目录树与搜索，又天然实现了 **「协同草稿态（随时自动保存）vs 线上正式发布版（点发布才更新版本与 RAG）」** 的双轨隔离（个人空间若开启 `auto_publish=True` 则保存时自动静默同步正式版）；
   - **初稿共创可见性、后悔药与零打断发布逻辑（消除双轨制操作困惑）**：
     1. **团队初稿共创**：团队/项目空间内尚未首次发布的初稿（`status='draft'`），对本空间 **`editor` / `space_admin` 在目录树中正常可见（标浅灰 `[草稿]`，支持多人从 0 到 1 协同共创初稿）**，仅对纯读者（`viewer` / `commenter`）、全局搜索与 AI RAG 隐藏；
     2. **未发布草稿阅读态提醒 + 一键放弃后悔药**：已发布文档若存在未发布协同修改（`has_unpublished_changes=True`），`editor` 打开阅读态时顶栏温和提醒 `📝 本文有未发布的协同草稿（XXX 刚刚修改） [继续编辑/预览草稿] [对比线上版] [立即发布]`；编辑器菜单提供 **「放弃未发布修改（重置回当前线上版 `vN`）」** 后悔药（一键重置草稿并 `collab_epoch + 1`，改乱了随时退回重来）；
     3. **一键免弹窗极速发布 + 同步状态防丢**：点击「发布（`Cmd/Ctrl+Enter`）」**默认一键直发不强弹窗打断**（版本说明 `change_summary` 为按钮旁可选轻下拉输入）；顶栏常驻 `☁️ 已同步 / 🔄 同步中 / 📴 离线暂存` 状态标，若存在**尚未上传完毕的图片队列或未确认 WAL 增量**时关闭标签页自动触发 `beforeunload` 防丢拦截；
     4. **正文 `@提及` 与批注 `@提及` 通知触发解耦（防半成品轰炸）**：评论与划词批注中的 `@同事` 提交即刻通知（点通知直达对应批注高亮处）；**正文编辑过程中的 `@同事` 仅在点击「正式发布」时对相对上一版新增的提及去重发送 1 次通知**（避免草稿反复删改轰炸同事、或同事点进来阅读态看不到半成品内容；如需立刻喊人进来一起写，点顶栏「邀请协同」发送即时协同链接）。
   5. **发布模型 `publish_mode`（v3.6 新增，消除“忘记点发布”）**：空间/文档可设 `publish_mode`：
      - **`auto`（普通团队/项目/个人空间默认）**：所有编辑者离开编辑态或空闲 5~10 分钟后自动静默发布（触发版本快照、搜索与 RAG 更新、正文 `@` 去重通知）；同一作者 N 分钟内的自动发布合并为一个版本，保留最近 50 个版本，更早按天抽稀；
      - **`manual`（规范类文档、`edit_restricted` 文档、空间管理员指定）**：保留手动「发布」+ 放弃草稿后悔药 + 未发布提醒；
      - 发布权限：`editor` 即可发布，`manual` 下可限定为作者与 `space_admin`；**不引入审批流**（避免过度设计）。
   6. **Yjs 内核 4 项补齐（v3.6 新增）**：① **连接首次同步**：新连接时服务端加载 `yjs_state` + 未合并 WAL 合并后下发（state-vector 同步），再进入增量广播；② **WAL 持久性**：Redis 需开 AOF `appendfsync everysec`，且「最后一个客户端断开 / 房间空闲」强制 flush 落盘；③ **状态膨胀治理**：长期编辑文档定期做 Yjs GC/压缩快照，`yjs_state` 超阈值告警；④ **纯文本冗余字段降频**：`draft_content_md/json` 仅在空闲/退出编辑/发布时生成，不在每次 3~5s 增量落盘时序列化。
3. **`collab_epoch` 协同代次防护（彻底解决回滚/导入被本地旧缓存覆盖）**：
   - 当执行「回滚到历史版本 `vK`」「单人源码模式应用修改」「重新导入覆盖」或「Git 仓库文档同步更新」时，后端在同一事务内清空旧 Redis WAL、将 `kb_collab_states.collab_epoch + 1` 并用新正文初始化全新 Yjs 状态，同时向 Redis 广播 `{type: "epoch_reset", epoch: new_epoch}`；
   - 在线或断网重连的前端发现本地 `IndexedDB` 的 `epoch < server_epoch` 时，自动丢弃旧代次本地缓存并加载服务端最新状态，**100% 杜绝旧浏览器标签页把回滚后的文档又覆盖回去**。
4. **无侵入防漂移划词批注（W3C `TextQuoteSelector` 上下文指纹，解耦只读角色与 Yjs 树）**：
   - 为同时支持 **`commenter`（无正文编辑权）在阅读态直接划词批注** 与 **多人协同编辑态批注不乱跳**，划词批注**不侵入修改 Yjs 正文树**，而是采用标准 W3C `TextQuoteSelector` 模型，在 `kb_doc_comments` 记录 **`anchor_version_no` + `quote_text`（选中文本）+ `prefix_text` / `suffix_text`（前后各 30 字上下文指纹）**；
   - 阅读态与编辑态均由前端 Decoration 层按精确匹配 → 上下文模糊匹配动态渲染高亮标记，增删其他段落完全不影响定位；若被批注原句被彻底删改无法匹配，该批注自动归入右侧边栏「原文已变更/删除」折叠分组，保留完整讨论记录且零权限冲突。

### 3.2 知识库组织、文档级功能与编辑易用性深度设计（决定“天天爱用”的魔鬼细节）

1. **知识库空间、0 弹窗极速新建与目录树生产力设计**：
   - **空间门户导读首页（Space Portal）**：进入任一空间拒绝右侧空白页，默认展示**可编辑的空间导读（Space Overview）+ 置顶必读文档卡 + 最近更新动态流 + 子目录卡片导航**，新人 5 秒找到入口；
   - **0 弹窗极速新建动线**：点击空间或任意目录节点旁 `+`，**0 表单弹窗、0.1 秒直接创建空白页并将光标停在大标题**；当正文为空时，标题下方内联展示轻量模板/导入快捷胶囊（`[📋 PRD 需求] [🏗️ 技术方案] [🐛 缺陷复盘] [🔌 接口排障] [📝 会议纪要] [📥 导入本地文档]`，一旦开始打字自动隐去）；顶栏常驻「随手记」一键写入个人空间，写熟后一键「迁移发布至团队/项目空间」（URL 自动重定向不死链）；
   - **目录树快捷与批量治理**：节点 `···` 菜单支持重命名、置顶、**连带子文档整树克隆 Duplicate**、移动、另存为模板；支持开启**多选批量模式**（一键批量移动目录、批量改标签、批量归档、批量导出）；
   - **跨空间快捷引用节点（`doc_type='shortcut'`，一处维护多处挂载）**：例如《统一发版与网关鉴权规范》存放在全局空间，各项目知识空间可在目录树创建指向它的快捷引用节点——无需复制两份导致内容分裂，原文档更新所有挂载处同步最新；
   - **搜索直达命中段落（复用平台**全局命令面板 `Cmd/Ctrl + K`**，知识库作为其中一个搜索范围，不再自建第二套速搜）与回收站防孤儿恢复**：速搜弹窗默认秒出「最近浏览 + 星标置顶」，输入时**标题前缀匹配优先置顶**，支持按 `空间 / 标签 / 作者 / 更新时间 / 附件文件名 / 代码块内容` 过滤；**点击搜索结果或 AI 问答 `[1][2]` 引用徽章时，直接自动滚动定位至命中的具体小节锚点并临时高亮关键词**（绝不只跳文档开头让用户二次 `Ctrl+F`）；回收站支持**整树恢复**，若单篇恢复时原父目录已删，自动安全挂回空间根目录并提示。
2. **文档标题、结构大纲体系与三重目录导航（对标并超越飞书大纲体验）**：
   - **独立主标题与正文 `H1~H4` 严格解耦**：顶部独立文档大标题（修改即与左侧空间目录树节点名**实时双向同步**），正文主推清晰的 `H1 ~ H4` 四级结构（兼容解析 `H5/H6`）；
   - **一键「自动章节多级编号（`1 / 1.1 / 1.1.1`）」开关**：文档属性可一键开启自动编号（由渲染层动态计算注入，不污染底层标题纯文本）——中间任意插入或调换小节，**全文编号、右侧大纲与导出的 PDF/Word 0 秒自动重排，彻底根治飞书手动编号与列表回车容易断号、串号的顽疾**；
   - **三重立体目录大纲（不抢左栏、秒级重构）**：
     1. **右侧迷你热力条 + 可固定浮动大纲（Outline）**：平时仅在正文右缘显示不挡视线的小横线缩进条（Mini-map），悬停即展开完整大纲树，支持 `📌` 一键固定常驻、滚动双向高亮（Scroll-Spy）、大纲子级折叠；点击任意标题跳过去时**若目标章节处于折叠态会自动展开，并以 1.5 秒淡蓝微闪高亮目标行**；在编辑态下更支持**直接在大纲里拖拽某个 `H2` 标题（连带其下整段正文与 `H3` 子节）上下整节搬家**（免去万字长文滚轮框选剪切漏字之苦）；
     2. **正文内嵌 `/toc` 动态目录卡片块**：可在文档首屏插入随正文标题实时更新的目录索引卡（可选展示至 `H2` 或 `H3`）；
     3. **滚出首屏后的顶栏「当前章节路径 + 2px 阅读进度条」**：长文下滑时顶栏紧凑呈现 `文档标题 > 2. 架构设计 > 2.2 协同内核` 及顶部极细阅读进度线，永远不迷失上下文；
   - **「纯净阅读态（默认）」↔「协同编辑态（按需）」丝滑双态**：
     - 点开文档**默认进入纯净阅读态**（零 WebSocket 连接、零 Yjs 初始化开销，**彻底杜绝飞书“点开即编辑态、复制代码不小心敲空格就弄脏线上正本”的痛点**；个人空间支持可选开启“随手记即改即存”模式）；
     - 点击「编辑」（或按 `E` / 双击段落自动定位光标）平滑切入 `TipTap + Yjs` 协同态（若他人正在编辑草稿，阅读态顶栏提示 `🟢 张三等 2 人正在协同编辑 [加入协同]`）；
   - **飞书高好评阅读联动细节吸收**：
     - **「✨ 距您上次阅读有新修改」提示（Catch-up Diff）**：重返已更新文档时顶栏轻提示，点一下直接高亮自上次阅读版本以来的新增/改动段落；
     - **页内效率与底部互动**：H1~H3 **章节一键折叠/展开**、页内查找替换（`Cmd/Ctrl+F/H`）、底部同目录 **「← 上一篇 / 下一篇 →」** 翻页条、页脚轻量 **「👍 有帮助」** 实用度反馈、归档文档顶栏强横幅一键跳替代新文档、以及一键「另存为模板」。
3. **编辑器微交互易用性 & 针对飞书 6 大难用痛点的专项改良**：
   - **块级悬停手柄（`+` 与 `⋮⋮`）+ 自然跨段选字优先**：左侧手柄支持拖拽调序、块类型转换、段落背景色与复制锚点直链；**专项改良飞书“跨段拖选文字突然变整块蓝框误选整表”的糟心手感**——鼠标在正文拖选始终保持原生连续精准选字，仅拖手柄或按 `Esc` 才切整块选择；
   - **`@` 万物提及 + `/` 中英简拼菜单 + 链接三态胶囊切换**：
     - **不必死记快捷键**：敲一个 **`@`** 即可分组唤出 **`@同事`（发通知）/ `@日期`（如 `@今天` `@明天` 生成高亮日期胶囊）/ `@文档`（同 `[[`）/ `@需求·任务·缺陷·用例`（同 `#`）**；
     - **链接智能三态切换（吸取飞书精髓）**：粘贴任何站内或外部链接（或选中文字直粘 URL 自动转链接）后，点击链接浮条可一键切换 **`纯文本链接` ↔ `带图标内联标题胶囊（默认推荐）` ↔ `展开摘要预览卡片`**；
     - 敲 `/` 支持中文、英文及拼音首字母速筛（`/bg` 插表、`/dm` 插代码、`/mmd` 插图、`/toc` 插目录）；
   - **真 Markdown 源码双模（补齐飞书最大程序员短板 + 多人在线安全保护）**：不仅支持 Markdown 输入即转，更保留飞书没有的 **「Markdown 源码模式（支持正则查找批量替换）」**；**并发防覆盖规则**：当协同房间有 **≥2 人同时在线编辑**时，源码模式自动锁定为**只读查看/复制源码**（提示当前有协作者在线，避免纯文本覆盖冲掉他人实时输入），单人编辑时应用源码修改自动通过 `collab_epoch + 1` 刷新状态，且严格保护代码块/列表退格边界不吞行；
   - **研发级代码块 & 无痛宽表格 & 多人撤销隔离**：代码块 `Tab` 缩进、30+ 语言搜索、自动换行/行号/一键复制、超 40 行折叠；表格边缘 `+` 快捷加行列、框选合并与浅色底色、末格 `Tab` 加行、**宽表格局部独立横滚 + 首列冻结 + 一键全屏看大表**；启用 `y-prosemirror` 本地独立 `UndoManager`（`Ctrl+Z` 只撤本人绝不误撤同事）。
4. **高颜值排版块、`[[` 知识双链与编辑器 `/ai` 副驾驶**：
   - **头部结构化属性区（Page Properties）**：可选渐变/自定义封面 + Emoji 图标 + 标题 + 元信息条（作者、**维护人 `maintainer`**、阅读量、字数与预计阅读分钟、关联项目/迭代标签、保鲜状态徽标）；
   - **丰富排版块、深浅主题配色安全与多尺寸屏幕自适应**：
     - 排版块：**2 列 / 3 列分栏（Columns）**、5 类语义 Callout 高亮框、**折叠块（Toggle）**、任务清单（Todo）、**多语言 Tab 代码组**、**Mermaid 图**（源码+渲染双栏编辑 + 灯箱无损缩放）、**原生在线脑图块（`/mindmap` & `.xmind` 免下载预览）**、**KaTeX 数学公式**、图片拖拽缩放/对齐环绕/图注/一键替换/灯箱、PDF/MP4/Office 附件内嵌预览卡；支持 **标准版心（820px）/ 宽屏版心（1280px）/ 全屏专注模式** 一键切换；
     - **深浅主题语义色防文字隐身**：所有单元格背景色、段落高亮色与荧光笔**严禁存储死 `#HEX` 色值**，统一存语义色 Token（如 `tint-yellow` / `tint-blue`），在亮色与暗黑（Dark Mode）主题下自动映射高对比度底色，绝不出现“暗黑模式下浅黄底配白字看不清”；
     - **13 寸笔记本、项目工作台嵌入与移动端飞书卡片防挤压适配**：在 `ProjectWorkspace` 嵌入模式或视口 `< 1440px` 时，右侧大纲默认收为不占宽度的悬停热力条（展开批注/AI 抽屉时自动互斥叠起），左树支持拖拽调宽、`Cmd/Ctrl+\` 一键折叠及 `↗ 全屏打开`；`< 768px` 手机端（从飞书通知卡片点入）自动收起左树为抽屉，正文 100% 流式自适应阅读与快捷回复批注；
   - **`[[` 知识双链 + `#` 业务实时卡片 + 底部「反向引用（Backlinks）」**：输入 `[[` 秒插站内 Wiki 双链并在目标页底部自动聚合权限过滤后的反向引用；输入 `#` 嵌入 **需求（`REQ`）/ 任务（`TASK`）/ 缺陷（`DTS`）/ 用例（`TC`）/ 报告（`TR`）/ 接口资产** 实时状态胶囊（写 `work_item_links`）；
   - **编辑器内嵌 `/ai` 写作与美化副驾驶**：① 杂乱会议速记/日志一键结构化排版美化（带 Diff 预览确认）；② 自然语言直接生成/修改 Mermaid 时序图与架构图；③ 发布时自动提炼 150 字 `summary` 摘要与推荐标签；④ 会议 Todo 行动项一键批量转为 `wi_tasks` 研发任务。

### 3.3 多格式无损兼容架构、导入导出深水区防坑与四路活水

1. **解决「富格式排版 ↔ Markdown 源码双模互转丢样式」的架构设计**：
   - **单一结构真源 + 扩展 GFM 无损序列化**：以 TipTap `ProseMirror JSON`（`content_json`）为无损结构真源；双向转换器采用**业界通用扩展 GFM 语义语法**（纯文本高可读、切回富文本零丢样式）：
     - Callout 提示框：兼容 **GitHub Alerts 标准语法** `> [!NOTE]` / `> [!TIP]` / `> [!WARNING]` / `> [!IMPORTANT]` / `> [!CAUTION]`（与 GitHub README 双向 100% 互通）；
     - 折叠块（Toggle）：标准 `<details><summary>标题</summary>...</details>`；
     - 图片尺寸与对齐：`![图注](/api/v1/knowledge/assets/{id}){width=560 align=center}`（同时兼容解析 HTML `<img width="...">`）；
     - 分栏与多语言代码 Tab：兼容 VitePress 容器语法 `::: columns` / `::: code-group`；
     - 复杂合并单元格/底色表格：纯简单表输出标准 GFM 管道表 `| a | b |`；含合并单元格或底色的高级表在切源码模式时自动保留扩展属性注释或提示无损保护，彻底杜绝“切一下源码模式把表格合并与图片尺寸全洗掉”的痛点。
2. **多格式高保真导入（覆盖 XMind、PDF 双模、编码、双链重写与复制防裂图）**：
   - 支持单文件与批量导入：**`.md` / `.markdown` / `.xmind` / `.opml` / `.docx` / `.pdf` / `.html` / `.txt` / `.zip` 整库目录包（原生兼容语雀、Confluence、Obsidian、Notion 导出包）**；
   - **原生 XMind（`.xmind` / `.opml`）全链路双向支持（超越现网纯 `.opml`）**：
     - 无需重型外部二进制库（标准 `.xmind` 本质是含 `content.json` + `resources/` 图片或 XMind 8 `content.xml` 的 ZIP 包，Python 标准库直解直生）：
     - **导入 `.xmind` 双模式可选**：① **转为结构化 Wiki 文档**（1~3 级主题自动转 `H1~H3` 标题、深层分支转有序/无序列表、节点备注 Notes 转正文 Callout、节点内嵌图片自动提取进 `kb_assets`）；② **作为交互式脑图块原样嵌入文档**（支持在线展开/折叠/搜索节点，免装桌面客户端直接看）；
   - **PDF 导入双模式（尊重 PDF 物理特性，绝不强转毁排版）**：
     - **模式 A · 高清原样内嵌 + 全文检索索引（默认推荐，适合多栏白皮书/扫描件/复杂图表 PDF）**：正文内嵌 100% 原始版式翻页阅读器，后台通过 `pypdf`（扫描件可选走现网已安装的 `easyocr`）提取文字层写入搜索与 RAG 向量库；
     - **模式 B · 解析转换为可编辑协同文档（适合单栏规范/方案）**：提取标题段落与内嵌图生成 TipTap 文档，支持可选勾选 **「AI 智能修复 PDF 断行与表格结构」**；
   - **`.docx` / `.zip` 与 4 类「文档复制」防坑细则**：
     1. **`.docx` 语义净化（`mammoth` 管线）**：保留 `Heading 1~6`、合并单元格表格、列表、超链接与全部内嵌图，剥离 Word 垃圾内联字体行距（注：对 Word 专有 SmartArt/浮动组合绘图在导入报告中明确提示建议转图片或 PDF 内嵌，透明不静默丢内容）；
     2. **`.zip` 中文编码自适应与 Obsidian/语雀方言转换**：自动探测 UTF-8 与 Windows `GBK/CP936` 文件名编码防中文乱码；拦截 `../` 穿越与 Zip Bomb；自动提取 YAML Frontmatter 并将 `![[图]]`、`[[双链|别名]]` 重写为站内 `kb_assets` 与 `[[` 双链；
     3. **站内克隆与跨空间复制防 403 裂图（`kb_document_assets` 多对多引用）**：整篇克隆（剥离旧批注锚点与阅读量，重置 `v1`）或从私密空间 A 复制带图段落粘贴到公共空间 B 时，TipTap 通过 `data-novadev-pm-slice` 100% 无损保留分栏/Callout/胶囊结构，并自动在 `kb_document_assets` 为目标文档登记附件引用授权——**既防止删原文档误删共用图，又彻底杜绝 B 空间同事看粘过来的图片报 403 裂图**；
     4. **外部粘贴与向外复制双保险**：从飞书/Word 粘贴时先由**浏览器前端**优先读取剪贴板二进制 `Blob` 流上传，遇飞书私有 Cookie 防盗链或浏览器沙箱 `file://` 限制时原地渲染**「1 秒截图 Ctrl+V 替换 / 建议走飞书链接或 .docx 导入」**清晰占位卡；向外提供右上角 **「复制全文为：富文本（适配飞书/Word/邮件，Mermaid 自动固化为 PNG） | 标准 Markdown | 带标题链接」**；
   - 导入完成后展示可视化诊断报告：`成功 N 篇 / 图片转存 M 张 / 跳过或需人工确认 K 项（附定位链接）`。
3. **像素级高保真多格式导出（跨格式预渲染管线 + `ai-worker` 隔离防 API OOM）**：
   - **严禁在 API Worker 进程内直接 `launch()` Chromium（防并发导出打爆 API 内存）**：
     - **`.pdf`（双路径导出）& 离线单文件 `.html`**：阅读页内快速导出支持直接调用前端优化版 `@media print` 零成本秒出；需要带服务端页眉水印与精确 PDF 书签目录的正式导出，投递至单实例 **`ai-worker`（`worker_main.py`）异步导出队列**（常驻复用单个 Chromium 实例 + `asyncio.Semaphore(2)` 并发限流渲染阅读态），**Mermaid 矢量架构图、在线脑图块、KaTeX 公式、分栏、彩色表格、Callout 与中文字体 100% 像素级保真，零方块乱码且 API 内存绝对安全**；
     - **`.docx`（前端直传 SVG→PNG 快路径 + Word 预渲染降级管线）**：页面内点击导出 `.docx` 时，前端直接将当前 DOM 已渲染好的 Mermaid / 脑图 SVG 转为 2x 高清 PNG 随请求提交（**无需服务端起浏览器，0.5 秒极速生成 Word**；后台离线批量导出才走 `ai-worker` 渲染）；同时将 2/3 分栏转为无边框并列表格、Callout 转为左色框底色表、`#DTS` 业务胶囊转为带超链接的彩色状态文字，打开即整洁美观；
     - **`.xmind`（原生双击即开）**：将文档 `H1~H6` 标题树与列表层级一键导出为标准 `.xmind` 文件（ZIP + `content.json`，非简陋 `.opml`），桌面 XMind 双击直开；
     - **`.md`（或 `.md + assets.zip`）**：输出干净通用 GFM + GitHub Alerts + Mermaid 代码块；
   - **整目录 / 整空间打包导出**（需 `kb:doc:export` 权限）：由 `ai-worker` 异步打包为保持完整目录树与相对路径 `assets/` 图片包的 `.zip`。
4. **四路自动化活水入库（含镜像文档可评不可改保护）**：
   - **代码仓 `README.md` / `docs/**/*.md` 定时只读镜像同步**（复用 `ai_platform/code_repo`）：镜像文档**锁定正文编辑**（防网页修改在下次 Git 同步时被覆盖，顶栏提供 `[立即同步]` 与 `[复制为可编辑副本]`），但**完整开放划词批注与底部评论**，团队可直接对着代码仓技术文档开展评审讨论；
   - 飞书云文档链接一键迁入（复用 `feishu_client`）；
   - 缺陷结单「一键沉淀排障经验」、质量报告「归档至项目知识库」、AI/Claude 高价值回答「一键存入草稿」（当 Ask Knowledge 问答未命中知识库时，一键「登记缺失文档需求 / 新建此主题草稿」形成补库飞轮）。

### 3.3.5 导入导出与上传安全红线（v3.6 新增）

1. **XSS 清洗**：`.html` / `.md` / `.docx` 导入及粘贴内容统一经 DOMPurify 白名单清洗；原始 HTML 仅放行白名单标签（含 `<details>`）；**SVG 附件禁止内联脚本**，以 `<img>` 方式加载或服务端净化；
2. **上传限制**：文件类型白名单、单文件大小上限、空间存储配额；`.zip` 限制文件数与解压后总大小（防 Zip Bomb，已含 `../` 拦截）；
3. **跨空间搬家规则**：移动文档须同时具备源/目标空间权限；自动迁移 `kb_document_assets` 引用、清理失效 ACL、保留 `shortcut`；
4. **回收站**：默认保留 30 天，到期物理删除并回收附件引用计数。

### 3.4 零外部扩展依赖的混合检索引擎（RAG 2.0）与防腐烂治理

1. **100% 兼容现网 `pgvector:pg16` 的混合检索管线**：
   - **不依赖第三方数据库编译扩展（免装 `zhparser` 防运维踩坑）**：采用 PostgreSQL 官方内置 **`pg_trgm`（GIN 三元组索引，精准召回中文词组、报错码、配置键名、API URL）** + **写入时 Python `jieba` 切词、存入 `search_tokens` 列并建 GIN 索引**（v3.6 落地：避免 `pg_trgm` 对 1~2 字中文词召回差；查询词 ≤2 字走 `ILIKE` 兜底，免装 `zhparser`） + **`pgvector` HNSW 语义向量索引**；
   - **智能语义切片**：按 `H1 > H2 > H3` 标题树切分（400~800 字/块，代码块与表格尽量保持完整不腰斩），每块头部自动拼接 `【空间名 / 目录路径 / 文档标题 / 章节标题】` 上下文前缀，并通过 `content_hash(SHA-256)` 增量比对——**未改动的段落绝不重复调用 Embedding 接口，大幅节省 Token 成本**；
   - **RRF 倒数排名融合 + 权威度加权**：合并关键词精确召回与向量语义召回，对 `is_pinned` 置顶规范文档适度提权，对 `archived` 归档过时文档默认排除出 AI 问答（支持历史搜索开关显式勾选查看），未配置 Embedding 模型时自动无缝降级为 `pg_trgm + tsvector` 全文检索。
2. **知识保鲜与反腐烂运营闭环**：
   - **保鲜周期巡检**：核心规范/架构文档可设 `review_cycle_days`（如 90 / 180 天）与 `maintainer_id`，到期未更新经 `notification_center` 推送提醒，维护人可一键点「内容仍有效（续期）」或标记「已过时归档（并指向替代新文档链接）」；
   - **损坏引用与孤儿附件巡检**：统一附件管理台展示空间附件总体积、未引用孤儿附件一键清理；文档被软删时引用它的其他文档双链自动标灰提示“目标在回收站”；
   - **知识缺口洞察（Knowledge Gaps）**：统计「高频无结果搜索词 Top 10」与「AI 回答无法命中知识库的高频提问」，指导团队靶向补齐最急需的文档。

### 3.5 页面性能与 60fps 大文档流畅度架构（防重包、防卡顿、防抖动硬设计）

针对富文本知识库最容易踩的“引入编辑器导致全站首包暴涨、千篇目录树卡死、万字多图长文档打字掉帧”三大性能顽疾，确立 **8 项前后端性能硬约束**：

1. **构建分包与重型渲染器 100% 动态按需加载（主包 0 膨胀）**：
   - `vite.config.ts` 将 `TipTap + Yjs` 独立拆包为异步 `kb-editor` chunk，非知识库路由零加载；
   - **`mermaid`、`katex`、代码语法高亮语言包、版本 `diff` 引擎一律采用动态 `import()` 按需加载**——打开一篇不含流程图或数学公式的常规文档时，绝不下载与初始化 Mermaid / KaTeX 脚本。
2. **「阅读态直出 + 编辑态按需挂载」秒开策略**：
   - 默认阅读态直接渲染轻量文档视图（配合 `ETag / version_no` 协商缓存与 Redis 热点缓存），**首屏可交互时间（TTI）`< 150ms`**；仅在用户进入编辑态时才挂载 `KbCollabEditor` 与 Yjs WebSocket，节省 90% 闲置连接与内存。
3. **5,000+ 节点大目录树极窄投影与虚拟滚动**：
   - 目录树接口 `GET /spaces/{id}/tree` **严禁 SELECT `content_md` / `content_json` / `summary` 大字段**，仅返回窄元数据（1,000 篇文档 Gzip 后 `< 8KB`）；
   - 前端 `KbDocTree.vue` 强制开启**虚拟滚动（Virtual Tree）**，无论空间积累 500 篇还是 5,000 篇文档，DOM 仅挂载视口内 ~30 个节点，展开、拖拽与过滤保持 60fps。
4. **连续快速切文档 `requestSeq / AbortController` 防串单**：
   - 在目录树连续快速点击切换文档时，立即利用树节点缓存的 `title + icon` 乐观渲染标题骨架（0ms 反馈），并通过 `AbortController` 取消上一篇未完成请求及安全关闭上一篇 WebSocket，绝不串单或泄漏连接。
5. **多图长文档零布局抖动（`CLS = 0`）与缩略预览流**：
   - 图片上传时 `kb_assets` 自动提取并持久化 `width` / `height` 像素尺寸；正文 `<img loading="lazy" decoding="async">` 预先按原始宽高比撑开占位容器，**长文滚动加载图片时页面绝不上下跳动**；
   - 对超过 `1920px` 的超清大图（如整屏截图），正文默认加载服务端轻量预览流（`?w=1280`），点击灯箱放大时再按需加载无损原图。
6. **Mermaid / 复杂图表视口懒渲染与 SVG 哈希缓存**：
   - 通过 `IntersectionObserver` 仅对进入视口（含上下 `400px` 预热区）的 Mermaid / 公式块执行渲染，并按代码内容 Hash 在内存中缓存 SVG 结果——**协同编辑文档其他段落时，绝不触发已有 Mermaid 图重复排版重绘**。
7. **高频打字主线程保护（严禁按键同步全量序列化）**：
   - 在 `TipTap` 的 `onUpdate` 输入热路径上**严禁同步执行整篇文档的 Markdown 序列化、全量字数正则统计或 TOC DOM 重建**！打字帧仅处理 Yjs 增量二进制同步；TOC 大纲刷新、双链提取与本地草稿快照统一放入 `requestIdleCallback` / `500ms debounce` 异步完成，确保 20,000 字长文档连续打字稳定 **60fps（单键响应 `< 16ms`）**。
8. **多图批量粘贴非阻塞并发上传 + 后端节流落盘**：
   - 一次性粘贴/拖入 10+ 张截图时，光标处立即插入本地 `Blob URL` 预览与轻量进度环（用户无需停顿等待即可继续打字），后台以 3 路并发队列上传并在成功后无感替换持久 URL；
   - 后端 `kb_collab_states` 在内存房间聚合高频击键增量，按 `3~5s` 节流 `UPSERT` 落盘，且列表/搜索 SQL 对大文本列严格延迟加载（`deferred`）。

---

## 四、数据模型与模块目录设计（对齐 `v92` 迁移与扁平 3 层规范）

### 4.1 核心数据表设计（Alembic 迁移 `v92_knowledge_base_core`，严格 `<= 32` 字符、幂等建表、全表带 `tenant_id`）

| 表名 | 职责定位 | 核心字段与关键约束 |
|---|---|---|
| **`kb_spaces`** | 知识空间主表（4 类空间） | `id`, `tenant_id`, `name`, `code`, `description`, `icon`, `space_type`(`global`/`department`/`project`/`personal`), `visibility`(`tenant_open`/`space_members`/`dept_members`/`tenant_readonly`/`inherit_project`/`private`), `default_tenant_role`(`commenter`/`viewer`/`none`), `department_id`(FK `iam_departments.id` SET NULL), `project_id`(弱关联可空 UUID), `owner_id`, `home_doc_id`(UUID NULL 空间门户导读页), `default_publish_mode`(`auto`/`manual` default `auto`，v3.6 取代 `auto_publish`), `watermark_enabled`(bool), `allow_export`(bool default true), `allow_share`(bool default true), `is_archived`, `settings_json` <br>索引：`uq_kb_space_tenant_code(tenant_id, code)`；`ix_kb_spaces_project(project_id)`；`ix_kb_spaces_dept(department_id)` |
| **`kb_space_members`** | 空间多主体授权表（支持人/部门/职能组） | `id`, `tenant_id`, `space_id`(FK CASCADE), `subject_type`(`user`/`department`/`group`), `subject_id`(UUID), `include_sub_depts`(bool default true), `role`(`space_admin`/`editor`/`commenter`/`viewer`), `granted_by_id` <br>唯一约束：`uq_kb_space_subject(space_id, subject_type, subject_id)`；`ix_kb_space_members_subj(tenant_id, subject_type, subject_id)` |
| **`kb_documents`** | 文档/目录/快捷引用/模板主表（存正式发布态与树结构） | `id`, `tenant_id`, `space_id`, `parent_id`(自引用 SET NULL，移动时强制空间级防环路事务校验), `materialized_path`(String 1000，如 `/root_id/parent_id/`，加速子树检索与祖先 ACL 继承), `doc_type`(`doc`/`folder`/`shortcut`/`template`), `shortcut_target_id`(UUID NULL 指向跨空间被引用原文档，严格校验原文档权限绝不提权), `title`, `slug`, `icon`, `cover_url`, `content_md`(Text 已发布扩展 Markdown，`deferred` 延迟加载), `content_json`(JSONB 已发布 TipTap JSON，`deferred` 延迟加载), `summary`(String 500), `doc_settings_json`(JSONB 持久化 `auto_number_headings` 自动章节编号 / `page_width` 默认宽窄版心 / `show_inline_toc`), `status`(`draft`/`published`/`archived`), `has_unpublished_changes`(bool default false), `acl_mode`(`inherit`/`edit_restricted`/`view_and_edit_restricted`), `source_type`(`manual`/`import`/`git_repo`/`feishu`/`defect_postmortem`/`test_report`), `source_ref`(String 300), `tags`(JSONB), `is_pinned`(bool), `sort_order`(Float default 1024.0 稀疏浮点步长，拖拽排序单行更新), `version_no`(int default 0), `word_count`(int), `view_count`(int default 0), `helpful_count`(int default 0), `author_id`, `maintainer_id`, `updated_by_id`, `published_at`, `review_cycle_days`(int NULL), `last_reviewed_at`, `superseded_by_doc_id`(UUID NULL 指向替代新文档), `publish_mode`(`auto`/`manual`/NULL 继承空间), `search_tokens`(Text jieba 切词，GIN 索引，deferred), `index_status`(`pending`/`indexed`/`failed`), `is_deleted`, `deleted_at` <br>索引：`ix_kb_docs_space_parent(space_id, parent_id, sort_order)`；`ix_kb_docs_path(tenant_id, materialized_path)`；`pg_trgm` GIN 标题与正文索引 |
| **`kb_document_acl`** | 目录/单文档精细权限覆写白名单 | `id`, `tenant_id`, `document_id`(FK CASCADE), `subject_type`(`user`/`department`/`group`), `subject_id`(UUID), `include_sub_depts`(bool default true), `perm_level`(`edit`/`comment`/`view`) <br>唯一约束：`uq_kb_doc_acl_subj(document_id, subject_type, subject_id)` |
| **`kb_collab_states`** | Yjs 实时协同高频状态表（与主表解耦防膨胀） | `document_id`(UUID PK FK CASCADE), `tenant_id`, `collab_epoch`(int default 1 防回滚/源码修改旧缓存反扑), `yjs_state`(BYTEA 经 Redis WAL 单锁合并的 CRDT 快照), `draft_title`(String 300 NULL), `draft_content_md`(Text NULL), `draft_content_json`(JSONB NULL), `last_editor_id`(UUID NULL), `updated_at` |
| **`kb_document_revisions`** | 不可篡改历史版本快照表 | `id`, `tenant_id`, `document_id`(FK CASCADE), `version_no`(int), `title`, `content_md`, `content_json`, `change_summary`(String 300), `word_count`, `editor_id`, `created_at` <br>唯一约束：`uq_kb_doc_rev(document_id, version_no)` |
| **`kb_assets`** | 受控图片与文件附件台账表（配合 `kb_document_assets` 多对多引用与 HMAC 短期签名 URL） | `id`, `tenant_id`, `space_id`, `document_id`(UUID NULL 创建源文档 FK SET NULL), `file_name`, `mime_type`, `file_size`(BigInt), `width`(int NULL 图片宽防 CLS 抖动), `height`(int NULL 图片高), `storage_key`(String 500 存共享卷 `/app/storage/knowledge/`), `sha256`(String 64 秒传去重), `ref_count`(int default 1 引用文档计数), `uploaded_by_id`, `is_orphan`(bool default false), `created_at` <br>关联表：`kb_document_assets(document_id, asset_id)` UNIQUE；索引：`ix_kb_assets_space_doc(space_id, document_id)`；`ix_kb_assets_tenant_sha(tenant_id, sha256)` |
| **`kb_document_chunks`** | 混合检索与 pgvector 语义分块表 | `id`, `tenant_id`, `space_id`, `document_id`(FK CASCADE), `project_id`(冗余可空 UUID), `chunk_index`(int), `heading_path`(String 500), `content`(Text), `token_count`(int), `content_hash`(String 64), `embedding`(`Vector` NULL) <br>索引：`ix_kb_chunks_doc(document_id)`；`pg_trgm` GIN + `pgvector` HNSW 索引 |
| **轻量互动与治理辅助表** | 阅读状态与点赞 / 收藏 / 划词批注评论 / 分享与权限申请 | · **`kb_doc_user_states(tenant_id, user_id, document_id, last_read_version_no, last_read_at, is_helpful, PRIMARY KEY(user_id, document_id))`**（支撑最近访问、距上次阅读 Catch-up Diff 高亮、👍 有帮助防重刷）<br>· `kb_doc_favorites(tenant_id, user_id, document_id, created_at)`<br>· `kb_doc_comments(id, tenant_id, document_id, parent_id, anchor_version_no, quote_text, prefix_text, suffix_text, content, author_id, mentions_json, is_resolved, resolved_by_id, created_at)`（W3C `TextQuoteSelector` 上下文指纹锚定）<br>· `kb_share_links(id, tenant_id, document_id, share_scope['tenant'|'public'], token UNIQUE, passcode_hash, allow_comment, expires_at, is_revoked, created_by_id)`<br>· `kb_access_requests(id, tenant_id, space_id, document_id, applicant_id, requested_role, reason, status['pending'|'approved'|'rejected'], reviewer_id, created_at)`<br>· `kb_search_logs(id, tenant_id, user_id, query_text, hit_count, created_at)` |

### 4.2 模块目录结构（严守后端扁平 3 层 + 前端对称模块规范）

```text
backend/app/modules/knowledge/
├── __init__.py               # MODULE_MANIFEST（code="knowledge", optional_depends=("projects", "work_items", "test_management", "ai_platform")）
├── models.py                 # kb_* ORM 模型定义
├── schemas.py                # Pydantic 契约
├── permissions.py            # 五层权限统一裁决器（空间多主体 + 部门树/组解析 + ProjectScopeResolver 联动 + 祖先路径 ACL + Redis 缓存）
├── collab_hub.py             # pycrdt + FastAPI WebSocket + Redis Pub/Sub 实时协同房间、一次性 ticket 鉴权、帧级写拦截与 epoch 广播
├── service.py                # 空间/文档树 CRUD、草稿发布、版本快照 Diff 与回滚（递增 collab_epoch）、附件管理、分享与权限申请
├── importer_exporter.py      # .md/.docx/.pdf/.html/.zip 导入（图片自动转存 kb_assets 与内链重写）及 .md/.html/.docx/.pdf/.zip 导出
├── indexer.py                # 标题树智能切片、content_hash 增量去重、pg_trgm + tsvector + pgvector RRF 混合检索
├── events.py                 # 发布 KnowledgeDocPublishedEvent/DeletedEvent；订阅 ProjectAccessChangedEvent / UserOffboardedEvent
├── facade.py                 # 对外唯一公开口：create_doc_draft / archive_test_report / get_project_space / search_docs
├── ai_adapter.py             # 注册 WIKI_KB_PROVIDER(source_type="wiki")、WIKI_ENTITY_PROVIDER(entity_type="kb_doc") 与编辑器 /ai 辅助接口
└── api/
    ├── __init__.py           # 挂载 /api/v1/knowledge/*（公开外链单独挂 /api/v1/public/share/kb/{token}）
    ├── spaces.py             # 空间 CRUD、人/部门/职能组批量授权、绑定项目空间、权限申请审批
    ├── documents.py          # 文档树、拖拽排序/跨空间搬家、ACL 锁定/私密配置、发布、历史版本 Diff 与回滚、星标、回收站
    ├── collab_ws.py          # POST /docs/{id}/collab-ticket 一次性票据 + WS /ws/collab/{doc_id} 实时协同端点
    ├── assets_comments.py    # 受控附件上传/鉴权读取流、空间附件台账与孤儿清理、底部评论与防漂移划词批注
    ├── import_export.py      # 多格式批量导入（含报告）、单篇/整空间导出、飞书导入、代码仓 docs 同步
    └── search_qa.py          # 混合检索、Ask Knowledge（Grounded Citations）、编辑器 /ai 副驾驶、知识缺口洞察

frontend/src/modules/knowledge/
├── manifest.ts               # 路由 /knowledge、/knowledge/spaces/:spaceId、/knowledge/docs/:docId（+ 独立外链页 /share/kb/:token）
├── api/knowledgeApi.ts
├── components/
│   ├── KbDocTree.vue                 # 支持空间切换、置顶、拖拽改父节点、私密锁图标、即时过滤的复用目录树
│   ├── KbCollabEditor.vue            # TipTap + Yjs 实时协同双模编辑器（多光标头像、/ 菜单、/ai 副驾驶、[[ 双链、# 业务卡、表格/图片增强）
│   ├── KbInlineCommentSidebar.vue    # 划词批注与底部评论侧栏（高亮联动定位、已解决折叠、@提及）
│   ├── KbRevisionDiffDrawer.vue      # 双栏/单栏彩色历史版本对比标记与安全回滚抽屉
│   ├── KbPermissionShareModal.vue    # 空间多主体（人/部门/组）授权、单页保护锁/私密设置、三级分享与水印开关弹窗
│   ├── KbAssetManagerDrawer.vue      # 文档/空间统一附件管理列表（预览、定位引用、替换、孤儿清理）
│   ├── KbImportExportModal.vue       # 多格式导入向导（含结果诊断明细）与单篇/整空间导出
│   ├── KbAskDrawer.vue               # 知识库专属 AI 问答抽屉（范围限定 + 可点击 [1][2] 段落引用）
│   └── KbProjectEmbeddedTab.vue      # 嵌入 ProjectWorkspace.vue -> ProjectDocsTab.vue 的项目知识空间原地工作区
└── views/
    ├── KnowledgeHome.vue             # 知识库门户（4 类空间广场、最近访问、收藏、草稿箱、待我复核、Cmd+K 速搜）
    ├── KnowledgeSpaceView.vue        # 左树 + 中间沉浸宽窄版心协同工作区 + 右侧 TOC / 批注 / AI 抽屉（含 403 一键申请权限卡）
    └── KnowledgePublicShareView.vue  # 受控免登录脱敏分享阅读页（密码校验 + 水印渲染）
```

---

## 五、分阶段稳态实施路线图（架构一次立稳，3 个里程碑平滑上线）

> **v3.6 范围与工期调整**：K1A 原 5~6 天严重低估，重估并拆分——**K1A-1**：空间/文档树、阅读与编辑、`publish_mode` 发布、版本与回滚、空间角色+预设权限、回收站、`ProjectDocsTab` 并列嵌入、`wiki` provider 接入检索；**K1A-2**：Yjs 协同、评论、标准导入导出、保护锁/私密子树、403 申请。**后置/削减（P2）**：PDF 模式 B 与 AI 断行修复（K1 仅做内嵌+全文索引）、`.xmind` 导出与可编辑脑图块（先导入+只读预览）、链接三态/分栏/Catch-up Diff（K1B 之后）、权限模拟器/知识缺口洞察/保鲜巡检（K1B 以后）、L3 外部分享与水印（K3）。

> **对齐现网进度说明**：全平台模块化收口（`v82`~`v85`）、测试管理 M1（`v86`~`v87`）、现代项目管理与需求任务（`v88`~`v91`）**均已在代码库落地**，无需等待前置阻塞，可直接基于 `v91` 启动知识库建设！

| 里程碑 | 核心交付内容 | 预计投入 | 阶段交付状态 |
|---|---|---|---|
| **🚀 Phase K1A（核心地基 + 五层权限 + `TipTap+Yjs` 实时协同 + 基础导入导出 + 项目嵌入）** | ① Alembic `v92_knowledge_base_core` 全套数据表（含 `kb_doc_user_states`）与 `init_db.py` `kb:*` RBAC 权限码；<br>② **五层权限体系完整落地**：4 类空间（全局/部门/项目/个人）、人/部门（含子部门）/职能组多主体 4 级角色、联动 `ProjectScopeResolver`、单页编辑保护锁 & 私密子树、**权限模拟器（谁能看预览）**、403 一键申请权限、**HMAC 短期签名受控附件流 `/assets/{id}`**；<br>③ **`TipTap + Yjs`（`pycrdt` + Redis Pub/Sub + Redis WAL 单锁合并）零锁多人实时协同**：阅读态/编辑态双态切换、一次性 `collab-ticket` 握手、草稿与发布双轨分离、`collab_epoch` 防回滚反扑、多人在线源码模式只读保护、独立主标题与一键自动多级编号、右侧浮动大纲、核心富排版块/表格（增删行列/列宽/底色/合并/横滚）/图片（缩放/环绕/替换/灯箱/统一附件列表）、底部评论、历史版本双栏/单栏彩色 Diff 与回滚、空间门户首页与回收站（含防环路稀疏排序）；<br>④ 标准格式导入导出（`.md` / `.docx` 含前端 SVG→PNG 快路径 / `.html` / `.zip` 含中文编码自适应与图片转存）+ 浏览器 `@media print` 单篇 PDF 秒导；<br>⑤ 接入 `ai_platform` 统一知识源（`pg_trgm + tsvector` 零配置即搜）+ **嵌入 `ProjectDocsTab.vue` 项目知识空间** | 3 ~ 4 周（K1A-1 ≈ 2 周 / K1A-2 ≈ 1.5~2 周） | **达到主力协同 Wiki 生产上线标准**：架构、五层权限与实时协同一次闭环，稳定零半吊子 |
| **🚀 Phase K1B（飞书级精修手感 + 原生 XMind + 划词批注 + Worker 异步高保真导出）** | ① **无侵入 `TextQuoteSelector` 划词批注**（支持 `commenter` 在阅读态直接划词批注 + 原文变更折叠兜底）+ **「✨ 距您上次阅读有新修改」高亮对比** + 页脚 `👍` 有帮助反馈；<br>② **大纲面板拖拽 `H2` 整节搬家** + 跨空间 **`shortcut` 快捷引用节点**（严格校验源文档权限不提权）+ 目录树多选批量治理；<br>③ **`@` 万物提及菜单**（人/日期胶囊/文档/工作项）+ **粘贴链接三态自由切换**；<br>④ **原生 `.xmind` / `.opml` 全链路**（导入转文档或在线脑图预览、正文 `/mindmap` 脑图块、导出真 `.xmind` 双击直开）+ **PDF 双模导入** + **`ai-worker` 单实例限流 Playwright 高保真带书签 PDF / 整空间异步打包导出** | 2 ~ 3 周 | 补齐全部高阶文档交互与全格式兼容护城河 |
| **🚀 Phase K2（`pgvector` 混合 RAG 2.0 + 双链反查 + `/ai` 副驾驶 + 业务反向沉淀）** | ① `ai-worker` 异步标题树智能切片 + `content_hash` 增量 Embedding + `pgvector` RRF 混合检索；<br>② 知识库专属 **Ask Knowledge AI 问答（`[1][2]` 精确段落引用）** + **编辑器 `/ai` 写作美化副驾驶**（一键排版美化、自然语言生 Mermaid、自动摘要、纪要转 `wi_tasks`）；<br>③ **`[[` 站内文档双链 + 底部权限过滤「反向引用（Backlinks）」** + `#` 需求/任务/缺陷/用例/报告/接口实时状态胶囊；<br>④ **缺陷详情一键沉淀排障文档** + **质量报告一键归档知识库** + **AI/Claude 结论一键入库** | 1.5 ~ 2 周 | 放大 NovaDev 研测产 + AI 一体化护城河，知识自动活水沉淀 |
| **✨ Phase K3（外部生态同步 + 三级外链水印 + 知识保鲜运营）** | ① 代码仓 `README.md` / `docs/**/*.md` 定时只读镜像同步 + 飞书云文档链接一键迁入；<br>② L3 外部脱敏加密分享（`pbkdf2_sha256` 密码 + 限流 + 有效期）与网页动态防泄密水印；<br>③ 文档 `review_cycle_days` 保鲜到期提醒 + 知识运营看板（索引健康度、高频引用 Top 10、高频无结果搜索词 Top 10） | 1 ~ 1.5 周 | 外部生态打通与长期防腐烂治理闭环 |

---

## 六、核心体验与安全验收标准（上线硬卡点）

### 6.1 表格操作体验
- 支持在编辑器内直接 **增加/删除行与列**、插入/删除整表、合并/拆分单元格；
- 支持 **拖拽调整列宽**、表头行高亮固定与对齐方式（左/中/右）；
- 支持设置 **单元格背景色**（含常用浅色语义预设，深浅主题下均保持清晰对比度）；
- 支持从 **Excel / 飞书表格直接粘贴** 自动识别为结构化表格；
- 导出 `.md` / `.html` / `.docx` / `.pdf` 时完整保留表格结构与内容（富格式导出保留背景色与列宽比例）。

### 6.2 图片与附件维护
- 支持 `Ctrl+V` 截图直粘、拖拽上传、以及 `.zip`/网页/飞书粘贴时**自动抓取转存至站内受控存储 `kb_assets`**（杜绝外链失效与裸 URL 泄密）；
- 支持 **拖拽角标缩放图片尺寸**、设置 **居中 / 左对齐 / 右对齐 / 文字环绕** 排版及图片说明（Caption）；
- 支持 **一键替换图片**（不改变文档内排版与尺寸设置）与 **点击灯箱放大预览**（滚轮缩放与左右切换）；
- 提供 **文档/空间级「统一附件管理列表」**：集中查看所有图片与附件、大小、引用状态，支持一键定位引用位置、下载与清理无引用的孤立附件。

### 6.3 文档批注与评论功能
- **全文评论**：文档底部支持多级回复评论、`@提及` 团队成员（通过 `notification_center` 推送站内信 + 飞书提醒）；
- **无侵入防漂移划词批注（Inline Comment）**：基于 W3C `TextQuoteSelector`（`anchor_version_no` + `quote_text` + 前后各 30 字上下文指纹）锚定，**`commenter` 在纯净阅读态无需正文写权限即可直接划词批注**；多人协同增删其他段落时高亮精准匹配不乱跳，点击高亮即在右侧边栏定位讨论串；原句被彻底删改时批注自动归入“原文已变更”折叠区不丢记录；
- **状态闭环**：支持对批注/评论标记 **「已解决（Resolve）」** 或 **「重新打开」**，已解决批注默认折叠不干扰阅读；
- **权限约束**：仅 `commenter` / `editor` / `space_admin` 可发起评论与批注（纯 `viewer` 仅只读），仅作者本人或 `space_admin` 可编辑/删除对应评论。

### 6.4 历史版本修改记录与对比标记
- **完整版本留痕**：每次正式发布（或关键手动快照）生成不可篡改的 `kb_document_revisions` 记录（`vN`、修改人、时间、字数变化、变更摘要），支持按作者筛选；
- **可视化 Diff 对比标记**：支持任意两历史版本（或线上已发布版 vs 当前协同草稿）切换 **「双栏并排（Side-by-Side）」** 与 **「单栏内联（Unified）」** 视图，用醒目色块精准标记 **新增（绿底）/ 删除（红底删除线）/ 行内字符修改（高亮）**；
- **快速定位**：顶部展示 `+N / -M` 统计，提供 **「仅看有变更段落」** 折叠开关与 **「上一处 / 下一处改动」** 跳转按钮；
- **防反扑安全回滚**：一键「恢复为新版本」追加为 `vN+1`（不抹除历史），同时自动递增 `collab_epoch` 并通过 Redis 广播刷新所有在线协同客户端，绝不被浏览器旧 `IndexedDB` 缓存反扑覆盖。

### 6.5 多人实时协同（`TipTap + Yjs`）验收标准
- **零锁并发与无脑裂落盘**：3 个以上浏览器会话（跨不同 API Worker）同时编辑同一文档的同一段落/表格时，实时可见对方彩色光标与头像，输入毫秒级同步、CRDT 自动无冲突合并，经 Redis WAL 单锁合并落盘零丢字；当 ≥2 人同时在线时，Markdown 源码面板自动切为只读保护，防止纯文本覆盖冲掉他人输入；
- **草稿/发布双轨隔离**：协同编辑过程实时落入 `kb_collab_states` 草稿态，不影响其他读者正在阅读的线上已发布版与 AI RAG 回答，点击「发布」后线上版与索引才原子更新；
- **断网容错与代次防反扑**：客户端断网继续编辑后恢复联网，`IndexedDB` 修改自动无损合并（同 `collab_epoch` 下）；回滚或外部同步递增 `collab_epoch` 后旧缓存自动失效不反扑。

### 6.6 五层权限隔离与防泄密安全验收标准（新增硬红线）
- **多主体与部门树继承**：按 `iam_departments`（含子部门）或 `sys_groups` 授权空间后，对应成员无需逐个加人即可获得对应 4 级角色，命中多角色时严格取最高权限；权限弹窗内置「谁能看预览」模拟器计算结果与实际接口裁决 100% 一致；
- **项目空间实时联动**：项目切换 `open ↔ members_only`、增删成员或归档冻结时，关联项目知识空间立即同步生效（`open` 项目下非项目成员默认仅 `commenter`/`viewer`，不可篡改项目文档）；
- **单页保护锁、私密子树与 `shortcut` 零提权零漏出**：开启 `edit_restricted` 的文档拒绝普通 `editor` 的 REST 更新与 Yjs WebSocket 写帧；开启 `view_and_edit_restricted` 的父文件夹，其下全部子孙文档在目录树、全局搜索、RAG 问答引用、公开文档底部的 `Backlinks` 反向引用以及跨空间 `shortcut` 快捷方式中对无权用户 **100% 隐藏（零提权、零标题泄密）**；
- **五大旁路零绕过**：① 未带有效 HMAC 短期签名（或已过期）直接请求 `/api/v1/knowledge/assets/{asset_id}` 必须返回 `403`，正常文档内 `<img loading="lazy">` 100% 正常渲染与缓存；② 跨空间引用 `asset_id` 必须前置校验当前操作人对源图的读权限及源空间防外泄开关；③ WebSocket 仅接受 30s 一次性 `collab-ticket` 握手，URL 零长效 JWT 暴露，权限收回或员工离职（`UserOffboardedEvent`）时活跃连接实时踢出或降级只读；④ 未发布草稿内容在全局搜索与 AI RAG 问答中 100% 不可被检索召回；⑤ 租户内无权员工访问站内链接时展示友好「一键申请权限」页并打通 `notification_center` 审批闭环。

### 6.7 页面性能、编辑易用性与多格式无损兼容验收标准（新增硬指标）
- **首包零污染与按需加载**：前端主包（非 `/knowledge` 路由）体积零增长；进入纯文本/表格文档绝不发起 `mermaid` 或 `katex` chunk 网络请求；
- **大空间目录树与切页响应**：单空间 **2,000+ 篇文档**下，`GET /spaces/{id}/tree` 响应 `< 100ms`（Gzip `< 20KB`），目录树虚拟滚动、拖拽、过滤保持 **60fps**；阅读态切换已发布文档首屏渲染 **`< 150ms`**，连续快速连点 10 篇文档零串单、零残留 WebSocket；
- **大文档 60fps 打字与零抖动阅读**：单篇 **20,000 字 + 30 张高分图片 + 8 张 Mermaid 图 + 100 行表格** 的重型技术文档中，连续打字无卡顿掉帧（按键帧耗时 `< 16ms`，编辑其他段落时已有 Mermaid 图零重绘），长文滚动加载图片无上下跳动（`CLS = 0`），宽表容器内独立横滚不撑破版心；
- **多人撤销隔离与非阻塞贴图**：A、B 两人同时协同输入时，A 按 `Ctrl+Z` 仅撤销 A 本人操作；一次性粘贴 10 张截图立即本地预览可继续打字，后台队列自动完成受控上传替换；
- **双模、XMind 与多格式高保真往返**：含 Callout（`> [!NOTE]`）、折叠块、调整过尺寸/对齐的图片、代码块与表格的文档在「所见即所得 ↔ Markdown 源码」切换后**零样式丢失**；跨空间复制带图段落后目标空间读者看图零 403 裂图；支持原生 `.xmind` 导入（转结构化文档或在线脑图预览）与导出双击直开；导入含中文目录与图片的 `.zip` 及 `.docx` 零乱码；导出 `.docx` 自动将 Mermaid/脑图预渲染为高清 PNG 图片不露源码，导出 `.pdf` 完整保真渲染中文、矢量图表、公式与彩色表格。


### 6.8 日常易用性与现网融合验收标准（v3.6 新增）
- **零心智发布**：`auto` 空间内编辑后无需任何「发布」操作，退出编辑或空闲后其他读者、全局搜索与 RAG 在 1 分钟内看到最新内容；`manual` 文档保留发布按钮与放弃草稿后悔药；
- **上手步数**：点击 `+` 到光标可输入 ≤ 1 秒；新人 3 步内完成「新建 → 写 → 分享链接」；新建、移动、分享、导出等常用动作均 ≤ 2 次点击；
- **权限弹窗**：管理员仅凭 3 个预设即可完成 90% 常见授权；高级选项折叠且不影响默认流程；
- **单一知识入口**：用户界面仅一个「知识库」入口；全局 `Cmd/Ctrl+K` 可限定搜索范围为知识库；AI 问答与悬浮助手对 Wiki 与 PRD/缺陷经验库等现有知识源统一返回带 `[1][2]` 引用的结果，Wiki 文档与 PRD 同一内容不重复命中；
- **现网零回归**：`ProjectDocsTab` 原有 PRD 区块功能与链路（`/testing/ai-studio?tab=docs`）保持不变；关闭 `knowledge` 模块后，`ai_platform/knowledge` 聚合检索与现有 4 个知识源行为完全不变；
- **协同内核健壮性**：新连接首次同步含未合并 WAL 增量；Redis 重启后最多丢失 ≤ 1 秒增量（AOF everysec）；最后一人离开房间时必定落盘；
- **安全**：含 `<script>`/`onerror`/内联脚本 SVG 的导入内容渲染后无脚本执行；超限文件与 Zip Bomb 被拒并给出明确提示；
- **中文检索**：1~2 字中文词（如「接口」「权限」）可正常召回，无需向量模型。
