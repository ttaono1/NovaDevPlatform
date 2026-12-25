# NovaDev 平台待办需求清单（Backlog）

> **维护说明**：本清单用于沉淀当前阶段**有意暂缓 / 后期按需评估**的功能优化、架构深度演进与体验升级项，避免时间久了遗忘；每个条目均标明「当前底座已做到哪」「未做部分」「建议触发时机」与「优先级评估」，方便后续迭代随时翻查排期。  
> **创建日期**：2026-12-25（基于全平台 11 模块化演进 Phase 0 ~ Phase 5 落地并部署 `241` 基线）  
> **关联归档文档**：
> - [NovaDev_全平台模块化架构演进方案_v1.md](./NovaDev_全平台模块化架构演进方案_v1.md)
> - [NovaDev_AI工作台_产品需求与功能归档.md](./NovaDev_AI工作台_产品需求与功能归档.md)
> - [NovaDev_缺陷模块体验重构_实施方案.md](./NovaDev_缺陷模块体验重构_实施方案.md)

---

## 状态图例

| 标记 | 含义 |
|---|---|
| `⏸️ 暂缓待评估` | 底座已预留或能力已明确，待业务排期/有痛点时再决定是否做 |
| `🟡 待触发` | 依赖明确外部前置条件（如第 2 个租户、飞书企业 OAuth 权限、Wiki 上线） |
| `🧊 长期观察` | 当前投入产出比不高，原则上不做，仅留档备查 |

---

## 一、统一配置中心与账号治理（`config_center` / `iam`）

| 编号 | 需求项 | 状态 | 价值 / 成本 | 当前底座现状 | 待做内容与触发时机 |
|---|---|---|---|---|---|
| **BL-01** | **系统参数页表单化（易用性优化）** | `⏸️ 暂缓待评估` | 中 / 低 | 已落地三级 KV 表 `config_kv_settings`（`project > tenant > platform`）及 `/settings/config-center` 通用管理页；当前仅 `iam.registration_mode`、`iam.invite_code` 已接入真实业务 | 把所有真实被消费的内置开关做成直观单选/开关表单（如「注册策略：开放 / 邀请码 / 关闭」），自由 Key 折叠进「高级参数」；当新增 3 个以上全局开关时一起做最划算 |
| **BL-02** | **基础数据字典接入业务表单** | `⏸️ 暂缓待评估` | 中 / 低~中 | 已落地 `config_dictionaries` 表与维护页（`/settings/config-center`）；现有缺陷严重度/模块仍走原「缺陷配置」，未受影响 | 预置常用默认字典项（`env_type` 环境、`terminal_platform` 终端、`product_line` 产品线、`common_tag` 通用标签），待后续改版需求/缺陷/测试计划页面时把公共下拉框切过来消费 |
| **BL-03** | **Phase 2B：SaaS 级真实多租户空间切换** | `🟡 待触发` | 高（多租户时）/ 中 | 全库 60+ 表已有 `tenant_id` 强制隔离，Phase 2A 已修齐鉴权与审计；当前单租户全零 UUID 稳定运行 | 建 `iam_tenants`、`iam_tenant_memberships`，活跃租户走 JWT `tid` / `X-Tenant-Id`（绝不改写 `users.tenant_id` 防多标签页串租户），接入 `ModuleManifest.on_tenant_created` 钩子。**触发时机**：需要接入第 2 个独立租户/外部私有化多空间时 |
| **BL-04** | **清理 `User.role` 历史兼容列** | `🧊 长期观察` | 低 / 低 | `User.projects` 已改为 `lazy="select"` 消除每请求隐式查表；`User.role` 仅作接口测试 dev/test 空间兜底并标记 deprecated | 待接口测试空间身份判断完全改用职能团队或个人偏好设置后再下线该列 |

---

## 二、AI 中台统一收口与知识库升级（`ai_platform`）

| 编号 | 需求项 | 状态 | 价值 / 成本 | 当前底座现状 | 待做内容与触发时机 |
|---|---|---|---|---|---|
| **BL-05** | **剩余 4 处旧 LLM 调用收口至 AI 中台网关** | `⏸️ 暂缓待评估` | 高 / 低~中 | `TestCaseGenerator._get_llm()`（用例生成/评审/接口用例生成/测试报告总结）已桥接 `GatewayFacadeLLM` 优先走中台网关；但 UI 视觉比对复核、UI 自动化模型解析、专项压测 AI 建议/自然语言生场景、接口自愈诊断仍直接读老 `AIModelConfig` | 把上述 4 处统一切到优先走 `ai_platform` LLM 网关（未配网关时降级旧配置），使全平台 AI 调用统一享受 Key 池轮询、熔断与 Token 用量审计 |
| **BL-06** | **旧文档解析与向量化并入 `ai_platform/knowledge/`** | `⏸️ 暂缓待评估` | 中~高 / 中 | 旧 `services/ai/ingestion.py` + `retriever.py` + `DocumentChunk(pgvector)` 仍在老目录（未配 Embedding 时走 Mock）；中台 `ai_platform/knowledge/service.py` 当前为 PG 关键词检索 + Fail-Closed 权限过滤 | 将通用 PDF/Word/MD 解析、分块、走中台网关调 Embedding 与 pgvector 向量召回收编进 `ai_platform/knowledge/`，与 `KnowledgeSourceProvider` 合体为「全文 + 向量」混合 RAG。**触发时机**：需求文档 / Wiki 知识积累到数百篇以上、关键词检索召回不够准时 |
| **BL-07** | **飞书文档个人 OAuth 只读工具（`read_feishu_doc`）** | `🟡 待触发` | 中 / 低 | 仅缺企业飞书应用 OAuth 权限与前端授权卡片 | 贴飞书文档/知识库/多维表格链接，以用户本人权限转 Markdown 供 AI 读取（未授权弹 `FeishuDocAuthCard.vue`）。**触发时机**：企业级飞书自建应用文档权限审批通过后 |
| **BL-08** | **公共 Agent 跨会话委托 & 离线多语言 LSP 分发** | `🧊 长期观察` | 低~中 / 高 | 已有 P0-4 只读代码仓检索 6 工具满足 90% 跨库查代码诉求 | 跨会话 Agent-to-Agent 委托（Token 翻倍 + 防死锁复杂）、离线 12 语言 LSP 二进制包运维重，仅在超大型多微服务强隔离团队且断外网场景下再评估 |

---

## 三、测试与质量业务域重构（`api_testing` / `test_management` / `ui_testing`）

| 编号 | 需求项 | 状态 | 价值 / 成本 | 当前底座现状 | 待做内容与触发时机 |
|---|---|---|---|---|---|
| **BL-09** | **接口测试 3 个巨型文件内部拆解重构** | `⏸️ 暂缓待评估` | 中~高 / 中 | `api_testing` 17 组路由已完整收归 `modules/api_testing/` 并支持开关隔离；但 `execution.py`（5,110 行）、`api_sync.py`（3,451 行）、`api_asset.py`（2,689 行）原样平移未内部拆行 | 按职责拆分执行引擎/自愈/AI报告/同步/资产子模块并补接口级单测。**触发时机**：正式排期整改接口测试模块时一并做 |
| **BL-10** | **接口 / UI 执行失败「一键转缺陷」前端入口** | `⏸️ 暂缓待评估` | 高 / 极低 | 后端已打通：`POST /api/v1/executions/{id}/create-defect`、`ui_testing.facade.create_defect_from_ui_failure` 及前端 `executionApi.createDefect`（走 `work_items.facade` + 自动落 `work_item_links`） | 在 `ApiExecutions.vue` / `UIExecutions.vue` / `UIComparisonWorkbench.vue` 失败记录行添加「一键转缺陷」按钮，预填标题/报错摘要并关联跳转。**触发时机**：整改接口或 UI 测试页面时顺手加上 |
| **BL-11** | **手工功能测试轮次计划 & 版本质量总览页** | `⏸️ 暂缓待评估` | 高 / 中 | `test_management.facade.get_plan_quality_summary` 已预留跨模块只读聚合雏形 | 在 `test_management` 补齐手工测试轮次计划（分工、验收、执行结果），并在版本维度聚合「手工通过率 + 接口通过率 + UI 通过率 + 关联缺陷数」输出发布质量报告 |

---

## 四、研测产一体化扩展与核心页面重塑（`work_items` / `projects` / `infra` / 新域）

| 编号 | 需求项 | 状态 | 价值 / 成本 | 当前底座现状 | 待做内容与触发时机 |
|---|---|---|---|---|---|
| **BL-12** | **首页 `Dashboard.vue` 重做为「个人研发工作台」** | `⏸️ 暂缓待评估` | 高 / 中 | `dashboard` 已归属 `infra` 聚合壳、补齐鉴权与租户隔离，且已上线 `GET /api/v1/dashboard/widgets` 插件聚合接口（`projects` / `work_items` / `test_management` / `api_testing` 卡片 Provider 均已注册） | 重新设计首页 UI 布局，按启用模块渲染「我的待办/逾期缺陷」「最近 AI 会话与待审批草稿」「今日自动化通过率」「我参与的项目与版本里程碑」 |
| **BL-13** | **项目成员隔离 UI + `members_only` 模式开启** | `🟡 待触发` | 中~高 / 中 | `projects.facade` 已预埋 `ProjectScopeResolver`（`get_visible_project_ids` / `apply_project_scope_filter`）并已接入 `work_items` 全链路（默认宽松模式零影响） | 建项目成员关系表与项目设置 UI（支持 `open` / `members_only` 切换），发布 `project.access_changed` 事件联动刷新缓存与 AI 检索权限。**触发时机**：团队项目增多、需要按项目隔离数据可见性时 |
| **BL-14** | **`work_items` 扩展需求（`requirement`）与研发任务（`task`）** | `⏸️ 暂缓待评估` | 高 / 中~高 | `work_items/shared/` 已沉淀通用关联表 `work_item_links`（支持 UUID 与 Commit SHA）、历史 Diff 与东八区逾期引擎 | 基于 `work_items` 平级新增需求池、研发任务与迭代看板，并将缺陷/需求/任务共性进一步上提至 `shared/`；同步补建 `DefectEmbeddedList.vue` 挂进项目/计划详情 Tab |
| **BL-15** | **项目管理下挂接 Wiki 文档知识库（`knowledge` 域）** | `⏸️ 暂缓待评估` | 高 / 中~高 | AI 中台知识库已按 IoC 插件化设计（注册 1 个 `WIKI_KB_PROVIDER` 即可全链路接入智能助手与 RAG） | 新增项目级 Wiki 文档树、在线编辑、权限继承，并注册至 AI 知识源与工作项关联 |
| **BL-16** | **`DefectList.vue` 内部 composables 瘦身** | `🧊 长期观察` | 低~中 / 低 | 缺陷体验重构 v3.1 已稳定运行并迁入 `modules/work-items/` | 后续如果要在缺陷列表继续叠大量复杂交互时，再抽离筛选/视图/分屏抽屉为独立 composables，当前保持稳定不强拆 |

---

## 变更记录

- **2026-12-25**：建立首版待办需求清单（汇总 BL-01 ~ BL-16），对应模块化演进 Phase 0 ~ Phase 5 已部署 `241` 基线。
