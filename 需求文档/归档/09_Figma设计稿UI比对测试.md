# Figma 设计稿 UI 比对测试

> **一句话概述**：从 Figma 设计稿的结构化图层数据出发，与 Web/App 实际界面（DOM 快照或 OCR/CV 视觉识别结果）逐元素比对，产出可定位到"哪个测试点"的结构化报告（位置/尺寸/字号/颜色/文字/整体相似度），替代纯人工肉眼比对设计稿与实现。一期（DOM 精确比对 + 视觉识别比对两种模式）已完成基线实现，随后又完成了一轮核心匹配算法的精度优化。

---

## 1. 背景与目标

AI-TestOps 原有 UI 测试只能验证"功能是否可操作"，无法验证"界面是否长得对"（字号误改、坐标偏移、间距颜色不符规范），过去只能靠人工肉眼比对，效率低、主观性强。Figma 设计稿自带精确的结构化图层数据（坐标/尺寸/字号/颜色/圆角），比单纯的像素 diff 更容易定位到具体测试点，而不是只给一张模糊的差异高亮图。

**目标**：从 Figma 拉取设计基线 → 与实际截图/DOM 比对 → 输出测试点级别的结构化报告（位置/尺寸/字号/文字/颜色/间距/整体相似度）→ 结果可配置容差规则（宽松/标准/严格）→ 与现有执行记录体系（留痕、可加入测试计划、可定时回归）风格一致。

**非目标**：不做 design-to-code；本期不支持 Sketch/XD；原生 App 截图只做视觉比对模式且仅支持人工上传截图（不做自动化采集，这是独立的 App UI 自动化立项）。

---

## 2. 整体方案

### 2.1 两种比对模式

采用"结构化数据比对为主、图像比对为辅"的思路：

- **模式 A：DOM 结构比对**（精度最高，用于 Web/H5）—— Playwright 采集时用 `page.evaluate()` 额外抓取每个可见元素的 `getBoundingClientRect()` + 关键 `getComputedStyle()`（font-size、color、line-height 等），与 Figma 图层树都是"树状+坐标+样式"结构，逐字段精确比对，无需任何图像识别。
- **模式 B：视觉识别比对**（兜底，用于原生 App 手动截图等拿不到 DOM 的场景）—— OCR 识别文字 + OpenCV 定位非文字色块，匹配后同样落到"坐标/尺寸/颜色"测试点；匹配不到的区域用整体 SSIM + 差异热力图兜底。

两种模式产出结构完全一致，前端展示层无需区分。

### 2.2 缩放比例（Scale Factor）

Figma 坐标是设计单位，实际截图是设备像素，比对前需要 `scale = 实际截图宽度 / Figma Frame 设计宽度`，Figma 侧坐标/尺寸/字号乘以 `scale` 换算成期望像素值。支持自动推断（宽度比值）和手动指定两种模式。

### 2.3 与现有模块的关系

新增「Figma 设计稿采集」「UI 比对测试」「容差规则配置」，挂在现有「UI 自动化测试」模块下，不新增顶层导航；比对任务按"执行记录"既有形态记录，可复用现有执行体系（测试计划、定时任务、AI 语义解读）。

---

## 3. 数据模型

沿用项目既有约定（UUID 主键、`tenant_id` 隔离、软删除、JSONB 存明细）：

| 表 | 用途 |
|---|---|
| `UIDesignSource` | Figma 文件接入记录（file_key、Token 引用、同步状态） |
| `UIDesignFrame` | 单个画板的设计基线，带版本号、`layer_tree`（JSONB 图层树）、`reference_image_path`、主题分组（`theme_group_key`/`theme_label`） |
| `UIComparisonProfile` | 容差规则模板（宽松/标准/严格，`rules` JSONB） |
| `UIComparisonTest` | 一次比对测试的可复用定义（关联设计基线版本、容差模板、局部区域框选） |
| `UIComparisonExecution` | 一次比对的执行记录（状态、比对模式、整体相似度、汇总统计） |
| `UIComparisonPoint` | 单个测试点结果明细（类型、期望值、实际值、差值、判定、是否估算值） |

局部区域比对不单独建表，`design_region`/`actual_region` 是两个可空矩形坐标字段，为空按整图比对。

---

## 4. 后端 API（节选）

```
POST   /api/v1/ui-design-sources                    创建 Figma 接入
POST   /api/v1/ui-design-sources/{id}/sync          勾选 Frame 后同步落库（后台任务）
GET    /api/v1/ui-design-frames/{id}                 画板详情（含图层树）
GET/POST/PUT/DELETE /api/v1/ui-comparison-profiles   容差规则 CRUD
POST   /api/v1/ui-comparison/quick-run               一次性比对（核心入口）
POST   /api/v1/ui-comparison-executions/{id}/save-as-test
GET    /api/v1/ui-comparison-executions/{id}/points  测试点明细
GET    /api/v1/ui-comparison-executions/{id}/overlay-image  差异标注合成图
```

## 5. 前端页面

挂在「UI 自动化测试」（`ui-test/*`）下新增 2 个子路由：`ui-test/comparison`（`UIComparisonWorkbench.vue`，核心单页对比工作台：左设计稿/右截图/一键出结果，支持局部区域框选、叠加高亮/左右对照/滑块对比三种结果查看模式）、`ui-test/comparison-profiles`（`UIComparisonProfile.vue`，容差规则配置）。

## 6. 测试点与容差规则

| 测试点 | 度量方式 | 默认容差 |
|---|---|---|
| 位置偏移 | 中心点欧氏距离 | ≤2px 通过 / 2-6px 警告 / >6px 失败（标准档） |
| 尺寸偏差 | 宽高差最大值 | 同上档位 |
| 字号偏差 | 绝对值差；视觉模式下为 OCR 估算值，标 `is_estimated=true` | ≤0.5pt / 0.5-1.5pt / >1.5pt |
| 文字内容 | Levenshtein 编辑距离归一化 | 100% 通过 / ≥90% 警告 |
| 颜色色差 | CIEDE2000（降级 RGB 欧氏距离） | ΔE ≤2 / 2-5 / >5 |
| 整体相似度 | SSIM | ≥98% / 95-98% / <95% |

容差规则以模板形式管理，支持宽松/标准/严格三档预设。

---

## 7. 核心比对算法：实现现状与优化历程

比对流水线：`Figma client.py`(设计稿图层提取) + `ocr_cv.py`(截图元素识别) → `matcher.py`(设计稿↔截图元素配对) → `scorer.py`(逐项属性打分) → `engine.py`(汇总判定)。

### 7.1 一期/二期基线实现

- **matcher.py**：三级匹配策略——文本精确匹配 → 文本模糊匹配（编辑距离相似度 ≥0.6）→ 非文字元素位置+尺寸最近邻兜底（贪心，面积从大到小抢配）。
- **ocr_cv.py**：EasyOCR 识别文字，OpenCV Canny 边缘检测 + 外轮廓定位非文字色块。
- **scorer.py**：位置用中心点欧氏距离（比左上角更稳健）、颜色用 CIEDE2000、文字用编辑距离，`visual_tolerance_multiplier` 给视觉模式单独放宽阈值。
- **engine.py**：任一测试点失败 → 整体失败；未匹配节点直接判 `failed`。

### 7.2 算法分析发现的问题

基线跑通后做了一轮成熟度评估（约 40%，MVP 阶段），发现的核心问题：

| 环节 | 问题 | 严重度 |
|---|---|:---:|
| 识别层 | Canny 轮廓检测太粗糙，一个按钮可能被拆成多个轮廓或多元素被合并 | 🔴 高 |
| 识别层 | OCR 置信度阈值仅 0.3，噪音文字多；无语义分割，色块与图层匹配基本靠运气 | 🔴/🟡 |
| 配对层 | 非文字元素配对完全依赖位置+尺寸最近邻，没有视觉特征 | 🔴 高 |
| 配对层 | 文字匹配没有距离约束，页面多处相同文案（如多个"确定"按钮）可能交叉配错 | 🟡 中 |
| 配对层 | 匹配是一对一贪心，没有全局优化（如匈牙利算法），局部最优可能导致后续元素无最优解可选 | 🟡 中 |
| 汇总层 | "一刀切"聚合：只要 1 个失败就整体失败；未匹配节点无条件判 failed（含大量纯装饰/占位图层） | 🔴/🟡 |

某次真实测试结果（通过26/警告7/失败36，宽松模式）里，未匹配设计节点（~40%）和非文字元素错配（~30%）合计占了失败原因的大头，真实的还原差异只占约 10%——核心问题是**假阳性**，不在打分逻辑本身。

### 7.3 优化实施（S1-S4 短期调参 + M1-M3 中期算法增强）

按优先级拆成短期（调参/小幅逻辑改进）和中期（算法增强）两批，均已落地：

| 编号 | 内容 | 涉及文件 |
|---|---|---|
| S1 | 未匹配节点由 `failed` 改为 `warning`；新增 `unmatched_fail_ratio`（默认 0.4），超比例才追加整体 failed | engine.py |
| S2 | 聚合逻辑从"任一失败→失败"改为失败率阈值化，`overall_fail_ratio_threshold`（默认 0.3）以内降级为 warning | engine.py |
| S3 | OCR 置信度阈值提高、轮廓最小面积提高、新增宽高比过滤（细长条/分割线跳过） | ocr_cv.py |
| S4 | 装饰性 Figma 图层过滤增强：面积阈值提高、过滤 `LINE`/`VECTOR`/`BOOLEAN_OPERATION` 类型、过滤 <3px 细边框 | matcher.py |
| M1 | 文字精确匹配加距离上限（画板对角线 30%），超阈值不强行配对，防止跨页面配错 | matcher.py |
| M2 | 非文字元素改用 `scipy.optimize.linear_sum_assignment`（匈牙利算法）做全局最优配对，替代贪心 | matcher.py |
| M3 | 引入 OpenCV ORB 特征点描述子，匹配代价矩阵中混入特征相似度加权 | ocr_cv.py / matcher.py |

`scorer.py` 同步补充了 `unmatched_fail_ratio`、`overall_fail_ratio_threshold` 两个默认规则字段（宽松/标准/严格三档取值不同）。

### 7.4 优化落地后的代码审查：发现并修复两处实现缺陷

M1-M3 实施完成后做了一次代码审查（对照 M2/M3 的设计意图逐行核对代价矩阵的实际取数来源），发现两处"实现出来的代码"和"设计意图"不一致，均已修复：

**问题一：M3 的 ORB 特征加权实际上是死代码。** ORB 描述子此前只在截图侧的 `ocr_cv.detect_visual_blocks` 里产出，设计侧节点来自 Figma 图层树（`flatten_design_tree`），其 `raw` 字典里从来不会有 `_orb_descriptor` 字段。原实现读的正是 `dn.raw.get("_orb_descriptor")`，恒为 `None` → 代价矩阵混入的特征距离恒为中性值 0.5 → 相当于给所有候选对加了一个统一常数偏置，把本该 100% 权重的位置/尺寸距离打了 7 折，对精度是零贡献甚至轻微负贡献。

修复方案：
- `ocr_cv.py` 新增公开函数 `extract_region_descriptor(img_bgr, x, y, w, h)`，裁剪 bbox 区域并复用现有 `_extract_orb_descriptor`。
- `matcher.py` 新增 `attach_design_orb_descriptors(design_nodes, reference_image, image_scale, region)`，把设计侧非文字节点的帧内相对坐标换算回参考图像素坐标后裁剪提取真实描述子，写入 `FlatNode.orb_descriptor` 字段（此前该字段在设计侧从未被真正赋值，是个字段使用不一致的疏漏）。
- 代价矩阵合成逻辑改为"机会性"生效：只有两侧都有真实描述子时才按 `(1-w)*norm_dist + w*orb_dist` 混合，任一侧缺失直接退化为纯位置/尺寸距离，避免再次出现"没有真实特征却被打折"的稀释问题。
- `engine.run_comparison` 新增 `design_reference_image_path`/`design_image_scale` 参数，视觉模式下加载一次参考图并调用上述函数；`ui_comparison.py` 里原本只在框选了 `design_region` 时才计算的 `design_scale`，挪到该分支外面，不依赖是否框选区域都能拿到正确换算比例。

**问题二：文字匹配没有吃到 M2 的全局最优红利。** `match()` 里文字节点的精确/模糊匹配仍按面积从大到小顺序贪心抢最近候选，和 M2 要解决的"贪心抢配导致交叉误配"是同一类问题，只是发生在文字节点上没被覆盖到。

修复方案：把原贪心循环抽成 `_match_text_greedy`（作为 scipy 不可用时的降级方案），新增 `_match_text_hungarian`，代价矩阵设计为：文案完全相同 → `cost = 归一化位置距离`（0~1）；文案不同但编辑距离相似度 ≥0.6 → `cost = 1.0 + (1-similarity) + norm_dist*0.5`（恒大于任何精确匹配代价，保持"精确优先于模糊"的原有语义）；其余记为 `INF`，不强制配对。`match()` 内文字/非文字两类元素都统一走"scipy 可用则匈牙利、否则贪心"的一致写法。

### 7.5 已知遗留问题（未在本轮处理，留作后续方向）

- `_position_size_distance` 把位置差 (dx,dy) 和尺寸差 (dw,dh) 混在同一个欧氏距离里，未分别按各自量纲归一化，尺寸差异较大的大元素可能在总距离里占主导，被误判超阈值成"未匹配"。
- M3 文档设想的"ORB 不可用时降级为 SSIM 局部窗口匹配"兜底，目前只有整体 SSIM（`scorer.compute_ssim`，用于页面级 `overall_similarity`），元素级的局部窗口兜底从未实现。
- `_ORB_FEATURE_WEIGHT`（默认 0.3）等超参数目前是经验值，尚未基于真实回归样本调优——问题一修复后应先观察 ORB 特征是否真的在提升匹配质量，再决定是否调整权重。
- 间距（spacing）测试点仍未实现（展平后丢失了兄弟节点关系，需要在 matcher 里额外维护父子/兄弟结构）。

---

## 8. 涉及的核心代码文件

```
backend/app/services/ui_comparison/
├── client.py    # Figma REST API 客户端，图层树提取
├── ocr_cv.py    # 截图侧 OCR 文字识别 + OpenCV 轮廓/ORB 特征识别
├── matcher.py   # 设计稿↔截图元素配对（匈牙利算法 + 贪心降级）
├── scorer.py    # 逐项属性打分与判定 + 默认容差规则模板
└── engine.py    # 串联 matcher/scorer，产出测试点与整体判定
backend/app/api/v1/ui_comparison.py   # 比对相关 API 入口
```

---

## 归档说明

- **归档日期**：2026-07-20
- **合并来源**：`需求文档/Figma设计稿UI比对测试_实施方案.md`、`需求文档/Figma设计稿UI比对测试_任务清单.md`、`tpm/visual_comparison_algorithm_analysis.md`、`tpm/implementation_plan.md`、`tpm/task.md`，共 5 个原始文件
- **原始文件保留**：以上原始 MD 文件保持不变，未做任何修改；`tpm/` 目录下的三个文件是本轮优化工作的过程性草稿，本文档是其归档后的定稿版本
