# NovaDev 系统知识库模块（`knowledge`）需求与架构方案（v1.0）

> **文档状态**：草案 v1.0（供产品与架构评审）  
> **架构基线**：严格遵循 [NovaDev 全平台模块化架构演进方案（v2.3）](file:///Volumes/ugee/Documents/Project/GitProject/AI-testops/ai-testops/需求文档/NovaDev_全平台模块化架构演进方案_v1.md)（激活原预留的 `knowledge` 模块插槽），与 [NovaDev 项目管理模块现代化演进方案（v1.0）](file:///Volumes/ugee/Documents/Project/GitProject/AI-testops/ai-testops/需求文档/NovaDev_项目管理模块现代化演进方案_v1.md) 及现有 `ai_platform/knowledge/` RAG 引擎原生咬合。  
> **核心定位**：构建 **“人可读、AI 可查、业务可反向沉淀、权限严格隔离”** 的 AI 原生研发与质量系统知识库。

---

## 一、核心架构定调：知识库必须「独立成模块」，绝不塞进 `projects`

### 1.1 为什么不能把知识库放在「项目管理」模块里？

1. **超过一半的高价值企业知识并不归属某个具体项目**：
   - **公司/租户级公共知识**：研发规范、代码评审标准、安全红线、发布流程、新人入职指南；
   - **部门/职能级知识**：后端排障手册、测试方法论、前端组件库规范、端侧打包与真机调试指南；
   - **跨项目共用资产**：公共中台架构、统一 API 协议文档、通用踩坑复盘；
   - **个人工作笔记**：未定稿草稿、个人调研记录（整理成熟后再发布到公共/项目空间）。
   - 如果强塞进 `projects`，无归属项目的知识全无处安放，也会违背我们已确立的 **`project_id` 解耦与自治原则**。
2. **现代标杆（Confluence / 飞书知识库 / Notion / PingCode Wiki）的统一答案**：
   - **独立一级模块 `modules/knowledge/`（入口 `/knowledge`）**：统一承载全平台文档管理、空间权限、版本历史、导入同步、向量索引与知识问答；
   - **项目工作台原生嵌入（`/management/projects/:id` →「知识库」Tab）**：当某个项目关联了一个「项目知识空间（`space_type="project"`）」时，项目工作台通过 `isModuleEnabled('knowledge')` 原地嵌入该项目的文档树（浏览/新建/编辑不跳页），并自动继承项目的 `ProjectScopeResolver` 成员可见性；
   - **AI 中台零耦合直连**：NovaDev 的 `ai_platform/knowledge/service.py` 已经建好了 **`KnowledgeSourceProvider` IoC 协议 + Fail-Closed 权限复核 + pgvector 语义融合**，且 241 数据库已运行 `pgvector:pg16`——`knowledge` 独立成模块后只需注册 1 个 `WIKI_KB_PROVIDER`，**智能助手、业务详情页 AI 面板、Claude 会话台、飞书机器人立刻全链路拥有系统知识库检索能力！**

---

## 二、系统知识库 6 大合理化核心需求

避免做成“只能写 Markdown、半年后沦为文档坟场”的传统 Wiki，围绕 **「建得快、找得到、用得上、不腐烂、有隔离」** 规划 6 大核心能力：

### 2.1 四层知识空间与统一权限模型（解决“放哪儿 + 谁能看”）

| 空间类型 (`space_type`) | 归属与关联 | 默认可见性 | 典型内容 |
|---|---|---|---|
| **全局公共空间（`global`）** | 租户级，无 `project_id` | 租户内全员可读，授权人可写 | 公司研发规范、发布流程、新人手册、通用架构 |
| **部门空间（`department`）** | 关联 `iam_departments.id` | 部门成员可读/写（支持配置跨部门只读） | 后端/前端/QA/产品各职能团队操作手册、排障库 |
| **项目空间（`project`）** | 弱关联 `project_id`（可空） | 自动联动项目 `visibility`（`open` 或 `members_only` + 成员角色） | 项目 PRD、技术方案、联调文档、版本复盘、测试策略 |
| **个人空间（`personal`）** | 归属 `owner_user_id` | 仅本人可见（支持单篇分享或迁移发布至团队空间） | 个人调研笔记、未完成草稿、会议纪要 |

- **空间角色体系**：`admin`（管空间设置与成员）/ `editor`（新建、编辑、移动文档）/ `viewer`（只读、评论）。
- **单篇文档分享**：支持生成租户内只读链接，或将个人空间文档一键「发布/移动到」公共或项目空间。
- **严格 Fail-Closed 检索隔离**：无论是全局搜索、混合 RAG 检索还是 AI 回答引用，**全部经 `filter_visible_ids` 强制权限复核**，无权访问私密项目空间或他人个人空间的用户绝对搜不到任何正文片段。

### 2.2 现代化文档编辑与树形组织（解决“写得顺手”）

1. **无限级文档树与工作区体验**：
   - 左侧支持空间切换 + 文档树拖拽排序/改父节点 + 搜索过滤；
   - 快捷入口：**我的收藏（星标）**、**最近访问**、**我创建的**、**回收站（软删 30 天内可一键恢复）**；
   - 独立文档模板库：内置「PRD 需求文档」「技术设计方案」「缺陷根因复盘（Postmortem）」「接口排障手册」「会议纪要」5 套标准模板，支持团队自定义模板。
2. **现代富媒体 Markdown 编辑器**：
   - 支持 Markdown 语法 + 所见即所得混合编辑、`/` 斜杠快捷菜单插入块；
   - 原生支持：**代码块语法高亮**、**Mermaid 架构图/流程图/时序图**、**表格**、**Callout 提示框**、**Ctrl+V 直接贴图/拖拽上传附件**、自动生成右侧目录大纲（TOC）；
   - **安全清洗**：所有渲染输出强制复用既有 `safeHtml.ts` 白名单清洗，严防 XSS。
3. **NovaDev 业务实体双向嵌入（区别于普通 Wiki 的杀手锏）**：
   - 在文档正文中输入 `#DTS...` 或粘贴站内缺陷/项目/接口场景链接，自动渲染为**实时状态胶囊/卡片**（动态显示缺陷当前状态、严重度、责任人）；
   - 自动写入 Phase 1 已建好的 **`work_item_links`**（`source_type='kb_doc'`, `relation_type='relates_to'`, `target_type='defect'`），实现**文档 ↔ 缺陷 ↔ 项目 ↔ 用例**双向追溯（在缺陷详情页也能反查关联了哪些设计/复盘文档）。
4. **版本历史与协作评论**：
   - 每次发布/重要保存自动记录快照版本（`kb_document_revisions`），支持**任意两版本行级 Diff 对比**与**一键回滚**；
   - 支持文档底部评论与 `@提及`，统一接入 `notification_center`（站内信 + 飞书提醒）。

### 2.3 多源知识采集与业务反向沉淀（解决“冷启动没内容 + 没人爱写文档”）

知识库如果只靠人手工一字一字敲，90% 会空置。必须打通 **4 条自动化入库管道**：

1. **本地文档批量导入**：上传 `.md` / `.docx` / `.pdf` / `.txt` / `.html` / `.zip` 目录包，自动保留目录层级解析入库并提取图片附件。
2. **代码仓库文档自动同步（直连 `ai_platform/code_repo`）**：
   - 绑定已有项目代码仓后，可勾选同步 `README.md` 与 `docs/**/*.md` 到指定知识空间（标记为 `source="git_repo"` 只读镜像），定时或手动同步最新提交，彻底解决“代码改了、Wiki 还停在半年前”。
3. **飞书云文档快照导入（复用既有 `feishu_client`）**：
   - 粘贴飞书云文档/知识库链接一键导入为 NovaDev 知识库文档并进入统一检索。
4. **平台业务一键反向沉淀（最核心的活水来源）**：
   - **缺陷闭环一键沉淀经验**：在缺陷详情页（已修复/已关闭状态）点「沉淀到知识库」，自动把 **缺陷现象 + 根因分析 + 修复方案 + 关联 Commit** 组装成一篇标准《排障经验文档》草稿，确认即入库并自动建立 `work_item_links`；
   - **AI 对话/Claude 结论一键入库**：在智能助手或 Claude 会话台对高价值分析结论点「存入知识库」，直接生成文档草稿归档；
   - **文档反向驱动测试**：在需求/设计文档页点「交给 AI 生成测试用例」，一键带上下文跳入 `test_management` AI 用例生成。

### 2.4 混合检索引擎 + AI 知识问答（RAG 2.0，让知识“随叫随到”）

依托 241 现有 **`pgvector:pg16` + 统一 LLM 网关 `/gw/v1/embeddings` + `ai_platform/knowledge/service.py`**：

1. **异步智能分块与双索引管线（`EventBus` + Worker）**：
   - 文档发布/更新提交后发布 `KnowledgeDocPublishedEvent`；
   - 后台 Worker 按 Markdown 标题层级（`H1 > H2 > H3`）语义切块（每块 400~800 字，带 80 字重叠，并注入「空间名 > 文档路径 > 标题链」作为上下文头）；
   - 同步写入 **PostgreSQL 全文检索索引**（中文分词/三元组匹配，零外部依赖）+ **pgvector 向量索引**（当租户在 LLM 网关配置了 Embedding 路由时自动写入向量；未配置时静默降级为纯全文检索引擎，**零门槛开箱即用**）；
   - 采用 **RRF（倒数排名融合）** 合并全文召回与向量召回，兼顾精确报错码/接口路径匹配与自然语言语义理解。
2. **全平台统一速搜（`Cmd/Ctrl + K`）**：
   - 一键联合检索：**系统知识库文档** + **缺陷经验库** + **需求文档** + **项目长期记忆** + **代码仓文档**，按来源分组高亮命中片段，点击直达原文。
3. **知识库专属 AI 问答（Ask Knowledge）**：
   - 支持限定范围提问（全库 / 当前空间 / 当前目录及子文档）；
   - 严格遵循 **Grounded RAG 约束**：仅依据检索命中的带权限文档分块作答，回答中内嵌可点击的 **`[1] [2]` 原文段落引用徽章**；知识库未覆盖时明确告知“知识库暂无相关记录”，绝不编造；
   - 全平台所有 AI 入口（悬浮助手、`EntityAiPanel`、Claude 会话台 MCP 工具 `search_knowledge`、飞书 `/ai` 机器人）自动享受同一套检索能力。

### 2.5 知识治理与保鲜机制（防止半年后变成“文档坟场”）

1. **文档生命周期状态**：`draft`（草稿，仅作者与空间管理员可见）/ `published`（已发布，进入检索与 RAG 索引）/ `archived`（已归档/过时，默认降权或移出 AI 问答，保留历史可查）。
2. **有效期保鲜巡检**：关键规范/架构文档可设置 `review_cycle_days`（如 90/180 天），到期前经 `notification_center` 提醒维护人点一下「复核有效」或更新内容。
3. **轻量知识运营洞察（给管理员/团队负责人看真有用数据）**：
   - **索引健康度**：已发布文档数、向量化覆盖率、同步失败文档列表（支持一键重跑索引）；
   - **高频被引用文档 Top 10**：看哪些文档被人和 AI 引用最多；
   - **高频“无结果搜索词” Top 10（Knowledge Gaps）**：精准暴露大家都在搜但库里没有的内容，指导团队定向补文档！

### 2.6 与现有文档/记忆能力的边界划分（绝不重复造轮子）

| 现有/新增能力 | 所属模块 | 职责定位 | 协同关系 |
|---|---|---|---|
| **系统知识库（Wiki / 空间 / 规范 / 复盘）** | **`knowledge`（新独立模块）** | 面向人读写 + 面向 AI 检索的结构化知识资产真源 | 向 `ai_platform` 注册 `wiki` 知识源；向 `projects` 提供项目知识空间嵌入组件 |
| **测试需求文档上传（`requirement_docs`）** | `test_management` | 测试用例生成的原始输入附件（Word/PDF 原件） | 保留原功能零破坏；支持从 `knowledge` 直接选取文档送去生成用例 |
| **项目长期记忆（`AIScopeMemory`）** | `ai_platform` | AI 从长会话自动提炼的碎片级事实偏好/约定 | 作为轻量记忆知识源与 `knowledge` 联合检索；高价值记忆可一键“升格沉淀”为正式知识库文档 |
| **个人工作台文件（`FileManager`）** | `ai_platform` | Claude/终端执行产生的二进制文件、代码包与外链分享 | 管“原始文件存储”；其中的 `.md`/`.pdf` 可一键「导入知识库」 |

---

## 三、数据模型与模块架构设计（严守 v2.3 规范）

### 3.1 核心 5 张表（Alembic 迁移 `v87_knowledge_base_core`，全部带 `tenant_id`）

| 表名 | 核心字段 | 关键约束与索引 |
|---|---|---|
| **`kb_spaces`** | `id`, `tenant_id`, `name`, `code`, `description`, `icon`, `space_type`(`global`/`department`/`project`/`personal`), `visibility`(`tenant_open`/`space_members`/`inherit_project`/`private`), `department_id`(可空), `project_id`(可空弱引用), `owner_id`, `is_archived`, `settings_json` | `uq_kb_space_tenant_code(tenant_id, code)`；`ix_kb_spaces_project(project_id)`；`ix_kb_spaces_dept(department_id)` |
| **`kb_space_members`** | `id`, `tenant_id`, `space_id`, `user_id`, `role`(`admin`/`editor`/`viewer`) | `uq_kb_space_member(space_id, user_id)` |
| **`kb_documents`** | `id`, `tenant_id`, `space_id`, `parent_id`(自引用树), `title`, `slug`, `doc_type`(`doc`/`folder`/`template`), `content_md`(Text), `summary`(String 500), `status`(`draft`/`published`/`archived`), `source_type`(`manual`/`import`/`git_repo`/`feishu`/`defect_postmortem`), `source_ref`(String 300), `tags`(JSONB), `sort_order`, `version_no`(Int), `author_id`, `updated_by_id`, `review_cycle_days`(可空), `last_reviewed_at`, `index_status`(`pending`/`indexed`/`failed`), `is_deleted`, `deleted_at` | `ix_kb_docs_space_parent(space_id, parent_id, sort_order)`；`ix_kb_docs_tenant_status(tenant_id, status)` |
| **`kb_document_revisions`** | `id`, `tenant_id`, `document_id`, `version_no`, `title`, `content_md`, `change_summary`, `editor_id`, `created_at` | `uq_kb_doc_rev(document_id, version_no)` |
| **`kb_document_chunks`** | `id`, `tenant_id`, `space_id`, `document_id`, `project_id`(冗余可空 UUID，加速项目内过滤), `chunk_index`, `heading_path`(String 500), `content`(Text), `token_count`, `embedding`(`Vector`, 可空), `content_hash`(String 64，内容未变跳过重算 Embedding 省钱！) | `ix_kb_chunks_doc(document_id)`；`ix_kb_chunks_tenant_space(tenant_id, space_id)`；pgvector HNSW/IVFFlat 向量索引 + GIN 全文索引 |

> **附带轻量搜索日志表 `kb_search_logs`**（可选 Phase 3）：记录 `tenant_id`、`query_text`、`hit_count`、`created_at`，用于产出「高频无结果搜索词」补库清单。

### 3.2 模块目录结构（后端扁平 3 层 + 前端对称模块）

```text
backend/app/modules/knowledge/
├── __init__.py               # MODULE_MANIFEST（code="knowledge", optional_depends=("projects", "work_items", "ai_platform")）
├── models.py                 # 5 张 kb_* 表
├── schemas.py                # 空间、文档树、版本 Diff、导入与检索入出参
├── permissions.py            # 统一空间/文档权限裁决 + 联动 ProjectScopeResolver（Fail-Closed）
├── service.py                # 空间 CRUD、文档树维护、版本快照、回收站、多源导入、缺陷一键沉淀
├── indexer.py                # 按标题智能分块、content_hash 增量去重、Embedding 向量化与全文检索/RRF 融合
├── events.py                 # KnowledgeDocPublishedEvent / DeletedEvent -> 后台异步重建/清理索引
├── facade.py                 # 对外唯一公开口：create_doc_from_defect / get_project_space / search_docs
├── ai_adapter.py             # 向 ai_platform.domain_registry 注册 WIKI_KB_PROVIDER 与 WIKI_ENTITY_PROVIDER
└── api/
    ├── __init__.py           # 挂载 /api/v1/knowledge/*
    ├── spaces.py             # 空间 CRUD、成员管理、绑定项目空间
    ├── documents.py          # 文档树、CRUD、拖拽移动、星标、回收站、版本历史与 Diff、评论
    ├── import_sync.py        # 文件上传解析导入、Git 仓库 docs 同步、缺陷一键沉淀
    └── search_qa.py          # 混合检索、Ask Knowledge（带 Citations 的知识问答）、运营洞察

frontend/src/modules/knowledge/
├── manifest.ts               # 路由 /knowledge、/knowledge/spaces/:spaceId、/knowledge/docs/:docId
├── api/knowledgeApi.ts
├── components/
│   ├── KbDocTree.vue                 # 可复用的文档目录树（同时供知识库主界面与项目工作台嵌入！）
│   ├── KbMarkdownEditor.vue          # 现代 Markdown/Mermaid/贴图/业务卡片内链编辑器
│   ├── KbRevisionDiffDrawer.vue      # 历史版本对比与回滚抽屉
│   ├── KbAskDrawer.vue               # 知识库专属 AI 问答抽屉（带可点击原文引用）
│   ├── KbImportModal.vue             # 本地文件/飞书/Git 仓库导入弹窗
│   └── KbProjectEmbeddedTab.vue      # 嵌入到项目工作台 /management/projects/:id 的即插即用 Tab
└── views/
    ├── KnowledgeHome.vue             # 知识库首页（空间广场、最近访问、收藏、统一搜索框）
    └── KnowledgeSpaceView.vue        # 左树右文阅读/编辑工作区
```

---

## 四、分 3 期渐进实施路线图（小步快跑、零返工）

| 阶段 | 核心交付范围 | 预计投入 | 立即可得价值 |
|---|---|---|---|
| **Phase K1（核心系统知识库 + 项目空间嵌入）** | ① 建表 `v87_knowledge_base_core`（5 张表）；<br>② 落地 4 类空间（全局/部门/项目/个人）+ 空间权限（含联动 `ProjectScopeResolver`）；<br>③ 落地树形文档管理、现代 Markdown/Mermaid/贴图编辑器、版本历史 Diff、回收站、本地 `.md/.docx/.pdf` 导入；<br>④ 接入 `ai_platform` 统一知识源（先以 PostgreSQL 全文检索零成本上线）+ **嵌入项目工作台「知识库」Tab** | 4 ~ 5 天 | 立刻拥有企业级可用 Wiki，项目/部门/公共知识各归其位，且全局搜索和 AI 助手立即可查 |
| **Phase K2（pgvector 混合 RAG + 业务反向沉淀闭环）** | ① 落地 Worker 异步语义分块 + pgvector Embedding 增量索引（`content_hash` 防重复扣费）+ RRF 混合召回；<br>② 落地知识库专属 **Ask Knowledge AI 问答（带 `[1][2]` 引用定位）**；<br>③ 打通**缺陷详情一键沉淀排障经验**、**AI 对话结论一键入库**、文档正文 `#DTS` 实时状态卡片 + `work_item_links` 双向追溯 | 3 ~ 4 天 | 让知识库真正“活起来”——自动沉淀、精准问答、全面赋能研发测试提效 |
| **Phase K3（多源同步 + 知识保鲜治理）** | ① 代码仓 `README`/`docs/` 定时同步镜像；<br>② 飞书文档导入；<br>③ 文档保鲜周期到期提醒（走 `notification_center`）+ 知识库运营看板（高频引用 Top 10 + 高频无结果搜索词 Top 10） | 2 ~ 3 天 | 防止知识库腐烂，形成可持续演进的研发知识运营闭环 |

---

## 五、与现有模块的整体排期建议

结合你前面刚完成的「全平台模块化改造」和刚规划的「现代项目管理」，推荐最顺、零返工的落地顺序：

1. **先稳地基（1 天）**：修复上一轮模块化代码检视发现的 13 项高/中优问题，同步部署 `241` 跑通 `v82`~`v84` 迁移、全量单测与前端构建；
2. **项目管理 Phase A（3~4 天）**：落地项目工作台 + 里程碑 + 发布门禁 + **正式激活 `ProjectScopeResolver`（项目成员权限）**；
3. **系统知识库 Phase K1（4~5 天）**：独立落地 `modules/knowledge/`，并直接把 `KbProjectEmbeddedTab` 挂进刚做好的项目工作台里——**项目权限与项目空间一步天然打通，零返工**；
4. 随后按团队优先级推进 **项目管理 Phase B（敏捷迭代+甘特+风险）** 与 **知识库 Phase K2（pgvector 混合 RAG + 缺陷一键沉淀）**。
