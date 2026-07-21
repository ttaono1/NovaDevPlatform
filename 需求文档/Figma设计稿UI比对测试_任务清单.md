# Figma 设计稿 UI 比对测试 - 任务清单

> 对应方案文档：`Figma设计稿UI比对测试_实施方案.md`。模块挂在「UI 自动化测试」（`ui-test/*`）下，新增 2 个子路由，不新增顶层导航。

## 一期 P0：数据库与基础设施
- [ ] 设计并新增 Alembic 迁移（沿用现有编号规则，接续最新一版）：`UIDesignSource` / `UIDesignFrame` / `UIComparisonProfile` / `UIComparisonTest` / `UIComparisonExecution` / `UIComparisonPoint` 六张表
- [ ] 新增 permission 字符串，对齐现有 `ui:xxx:view` 命名风格：`ui:comparison:view`（工作台/历史记录查看）、`ui:comparison:run`（发起比对）、`ui:comparison:profile:manage`（容差规则管理）、`ui:design:sync`（Figma 同步）
- [ ] 后端新增依赖安装与验证：`opencv-python-headless`、`numpy`、`easyocr`、`colormath`
- [ ] 「设置」新增「Figma 集成」配置项：全局 Personal Access Token 录入、加密存储、连通性测试按钮

## 一期 P0：核心匹配算法设计（先出伪代码/小样本验证，再正式编码）
- [ ] 设计 Figma 图层树 vs DOM 元素树 的结构化匹配算法：文本内容精确匹配优先 → 文本相似度次优 → 位置+尺寸最近邻兜底；明确重复文本（如列表中多个"查看详情"）的消歧规则（按同层级顺序 + 相对位置联合判断）
- [ ] 设计无文本元素（图标、纯色按钮背景）的匹配规则：位置+尺寸+图层名称相似度加权评分，给出可解释的匹配置信度，低于阈值的元素标记"未匹配"而非强行配对
- [ ] 设计 OCR 文字框 vs Figma `TEXT` 图层的模糊匹配算法（视觉模式用），含跨行文字合并规则（同一 Figma 文本节点可能被 OCR 拆成多行）
- [ ] 设计非文字元素在视觉模式下的定位方案：OpenCV 模板匹配 + 特征点匹配二选一/结合，明确置信度阈值
- [ ] 构造 3-5 组"已知正确答案"的样本（人工标注好期望匹配关系的 Figma 树 + DOM 树/截图），写成算法验证用例，匹配算法迭代时用它跑回归，不靠肉眼判断"感觉对不对"

## 一期 P0：Figma 采集
- [ ] 封装 Figma REST API 客户端（`files`、`images` 接口），处理限流（429）重试与超时
- [ ] 实现 `GET /ui-design-sources/{id}/frames` 预览接口（拉取 Frame 列表，不落库）
- [ ] 实现 `POST /ui-design-sources/{id}/sync` 同步落库：支持单选/多选/全选 Frame，后台任务 + 进度轮询，按 §3.3 字段表提取精简数据（不做 Figma 原始 JSON 全量镜像）
- [ ] 实现主题分组自动识别：先给一版后缀关键词表（"-浅色/-深色/-Light/-Dark/-Day/-Night"等），**同步后找团队要几个真实 Figma 文件核对识别准确率，再定稿关键词表**
- [ ] 实现 `PUT /ui-design-frames/{id}/theme` 手动设置/修正主题分组接口
- [ ] 实现设计稿版本管理：重新同步生成新版本、`is_latest` 维护、`GET .../versions` 历史版本列表

## 一期 P0：DOM 快照采集（模式 A，Web/H5）
- [ ] 编写 Playwright `page.evaluate()` DOM 快照采集脚本：采集可见元素的 `getBoundingClientRect()` + 关键 computed style；过滤规则明确为「跳过 `display:none`/`visibility:hidden`/宽高为 0 的元素、跳过 `<script>`/`<style>` 等非渲染标签」
- [ ] 接入现有 UI 场景执行流程：执行截图的同时顺带采集 DOM 快照，存入 `UIStep` 关联数据，不改变现有截图行为

## 一期 P0：容差规则与比对引擎（核心业务逻辑）
- [ ] `UIComparisonProfile` CRUD API + 「宽松/标准/严格」三档预设模板（按 §4 默认容差表定稿具体数值）
- [ ] 比对引擎：位置/尺寸/字号/颜色/间距 数值比对 + 三级判定（passed/warning/failed）落到 `UIComparisonPoint`
- [ ] 缩放比例（scale）计算：自动推断（设计宽度 vs 截图宽度）+ 手动指定两种模式
- [ ] 局部区域比对：`design_region`/`actual_region` 坐标裁剪 + 区域内相对坐标换算，为空时保持整图比对（默认行为不变）
- [ ] 颜色色差计算（CIEDE2000）、SSIM 整体相似度兜底计算
- [ ] 判定汇总规则实现：任一测试点失败→整体失败；无失败有警告→整体警告；全通过→通过

## 一期 P0：比对执行 API
- [ ] `POST /ui-comparison/quick-run` 一次性比对（接收截图文件或场景截图引用 + design_frame_id + region + profile_id）
- [ ] `POST /ui-comparison-executions/{id}/save-as-test` 另存为可复用 `UIComparisonTest`
- [ ] `UIComparisonTest` CRUD + `POST .../run`（重跑已保存测试）
- [ ] `UIComparisonExecution` 列表/详情/测试点明细（`points`，支持按 verdict / is_estimated 筛选）API
- [ ] `GET .../overlay-image` 差异标注合成图接口

## 一期 P0：前端 - 比对工作台（`UIComparisonWorkbench.vue`）
- [ ] 页面骨架：「对比」/「历史记录」双标签
- [ ] 设计稿选择器：下拉搜索已同步画板 + 版本选择 + 主题切换 Chip
- [ ] 「新建/管理设计稿来源」弹窗：粘贴链接 → Frame 勾选（含全选）→ 同步进度 → 图层树查看/重新同步/主题设置
- [ ] 实际截图区：拖拽上传 + `Ctrl+V` 粘贴 + 关联 UI 场景三种输入方式
- [ ] 局部区域框选交互组件（设计稿图 + 截图各一个独立框选）—— **技术选型待定：自绘 Canvas 还是引入现成裁剪库，需要前端评估后定稿**
- [ ] 「开始比对」触发 quick-run，结果区原地展开
- [ ] 结果区三种查看模式：叠加高亮 / 左右对照 / 滑块对比
- [ ] 测试点明细表格：类型/期望值/实际值/偏差/判定/估算角标，支持筛选排序
- [ ] 「保存为比对测试」交互
- [ ] 「历史记录」标签页（复用执行记录列表风格）

## 一期 P0：前端 - 容差规则配置页（`UIComparisonProfile.vue`）
- [ ] 复用「接口测试配置」项目切换 + 规则编辑器范式
- [ ] 三档预设一键应用 + 自定义阈值编辑

## 一期 P1：路由与导航
- [ ] 注册 `ui-test/comparison`、`ui-test/comparison-profiles` 路由
- [ ] 「UI 自动化测试」左侧导航新增两个子菜单项

## 一期 P0：存储与异常处理
- [ ] 参考图/截图存储路径规则（比照 `api_documents` 的本地磁盘方案）+ 清理策略（软删除的设计稿/执行记录多久后物理删除文件，避免磁盘无限增长）
- [ ] 异常兜底：Figma Token 失效/限流提示、OCR 无结果提示、scale 无法自动推断时的手动输入引导

## 一期验收
- [ ] 挑一个真实存在 Figma 设计稿的 Web 页面，跑通端到端：同步设计稿 → 执行 UI 场景采集 DOM → 工作台比对 → 出报告
- [ ] 人工故意改错 10 个测试点（改字号、挪位置、改颜色等），验证比对引擎能全部正确识别，不漏判不误判
- [ ] 局部区域比对、主题切换、保存为测试/历史记录 三个交互链路手动走查一遍

---

## 二期 P1：视觉比对模式（模式 B，App 手动截图场景）
- [ ] EasyOCR 集成与文字识别封装（中英文）
- [ ] OpenCV 模板匹配封装（非文字元素定位）
- [ ] 视觉模式比对流程接入：复用一期比对引擎，替换数据源为 OCR/CV 识别结果
- [ ] 估算值标注全链路生效：`is_estimated` 落库 + 前端 ⓘ 角标 + 悬浮说明
- [ ] 工作台"实际截图"区支持纯手动上传（无 DOM 场景）走该模式，UI 上明确提示当前使用的比对模式

## 三期 P2：AI 与生态打通
- [ ] AI 语义解读接入（复用 `specialized_testing.py` 的 `_resolve_llm`/`_resolve_advice_prompt` 模式）
- [ ] `AIModelConfig` 新增 `is_default_ui_comparison` 默认模型标记位
- [ ] 比对测试加入测试计划（新增 `item_type`）
- [ ] 比对测试接入定时任务，做视觉回归
- [ ] 报告导出（PDF/图片）与分享链接
- [ ] 失败结果接入现有通知模块（企业微信/飞书等）
