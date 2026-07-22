# Figma 设计稿 UI 比对测试 —— 实施方案

## 0. 文档信息

| 项 | 内容 |
|---|---|
| 功能名称 | Figma 设计稿采集 与 UI 视觉/结构比对测试 |
| 所属大模块 | 「UI 自动化测试」（路由前缀 `ui-test/*`）下新增的子模块，与「AI 自动化」「元素管理」「测试套件」「执行记录」同级，**不新增顶层导航项** |
| 关联现有模块 | UI 元素库（`ui_element.py`）、UI 自动化测试（`ui_test.py`）、专项测试（`specialized_testing.py`，仅作架构参考，非同级挂载）、AI 模型配置（`settings_api.py`） |
| 状态 | 待评审 |

---

## 1. 背景与目标

### 1.1 背景

当前 AI-TestOps 的 UI 测试模块只能验证"功能是否可操作"（AI 自动化点击/断言），**无法验证"界面是否长得对"**：字号是否被前端误改、控件坐标是否偏移、间距颜色是否符合设计规范，目前只能靠人工肉眼比对设计稿和实际页面，效率低、主观性强，回归成本高（每次改版都要重新人工过一遍）。

设计师产出的 Figma 设计稿本身携带**精确的结构化数据**（每个图层的坐标、尺寸、字号、颜色、圆角等），比单纯做两张图片的像素比对（pixel diff）更精确、更容易定位到具体是"哪个测试点"不达标，而不只是给一张模糊的"差异高亮图"。

### 1.2 目标

1. 支持从 Figma 拉取设计稿（Frame/图层树 + 导出图），沉淀为可复用的"设计基线"。
2. 支持把 APP 内实际截图（Web 页面截图，或后续扩展到 App 原生截图）与设计基线进行比对。
3. 输出结构化的比对报告，明确到"测试点"级别：位置偏移、尺寸偏差、字号偏差、文字内容不一致、颜色色差、间距偏差、整体视觉相似度。
4. 比对结果可设定容差规则（分项目/分场景可配置），超出容差判定为 `失败`，在容差边缘判定为 `警告`。
5. 与现有执行记录体系风格一致：可留痕、可追溯、可加入测试计划、可定时执行（回归）。

### 1.3 非目标（本期不做）

- 不做 Figma 设计稿的"自动生成前端代码"（design-to-code），只做"比对验证"。
- 不支持 Sketch / Adobe XD 等其他设计工具（预留扩展接口，架构上不锁死在 Figma）。
- 原生 App（iOS/Android）截图比对本期只做"图片模式"（OCR + 图像比对），不做 DOM 级精确比对（因为拿不到 DOM）；Web/H5 页面优先做 DOM 级精确比对。
- **本期不做原生 App 的自动化截图采集**。AI-TestOps 目前没有接入 Appium / uiautomator2 / XCTest 等原生 App 自动化能力，App 场景的截图**只能由测试人员手动截图后上传**，系统只负责"拿到一张图就能比"，不负责怎么拿到这张图。如果后续要做"自动跑 App、自动截图"，属于另一个独立的 App UI 自动化立项，与本方案解耦，不是本方案的依赖项。

---

## 2. 整体方案

### 2.1 核心设计思路：两种比对模式

单纯"两张图做像素 diff"只能告诉你"这里不一样"，答不出"字号差了几号、坐标偏了几像素"这种具体测试点。所以采用 **结构化数据比对为主、图像比对为辅** 的思路，提供两种比对模式，按被测对象的技术形态自动/手动选择：

#### 模式 A：DOM 结构比对（精度最高，推荐用于 Web / H5 页面）

AI-TestOps 的 UI 自动化模块已经基于 Playwright 做浏览器自动化和截图。在同一次截图时机，**额外用 `page.evaluate()` 采集页面的 DOM 快照**：每个可见元素的 `getBoundingClientRect()`（x/y/width/height）+ `getComputedStyle()` 的关键样式（font-size、font-weight、color、line-height、border-radius 等），连同截图一起存档。

比对时：Figma 图层树（结构化设计数据）与 DOM 快照（结构化实际数据）都是"树状 + 坐标 + 样式"的数据结构，**按文本内容 + 图层名称做匹配**后逐字段比对，不依赖任何图像识别，精度是像素级、样式字段是完全精确值（不是估算）。

#### 模式 B：视觉识别比对（兜底，用于原生 App / 无法获取 DOM 的场景）

截图来源如果是原生 App 截图（**本期仅支持测试人员手动截图后上传**，不含自动化采集，见 §1.3）或任何拿不到 DOM 的场景，退化为图像比对：
- **OCR 文字识别**（截图内文字 + 其像素包围盒）与 Figma 的 `TEXT` 图层按文字内容做模糊匹配；
- **模板匹配 / 特征点匹配**（OpenCV）定位非文字控件（按钮背景、图标）在截图中的实际位置；
- 匹配成功的元素对，同样落到"坐标、尺寸、颜色"等测试点上比对；
- 匹配不到的区域，用整体的结构相似度（SSIM）+ 像素差异热力图兜底展示，供人工复核。

两种模式产出的比对结果结构完全一致（见 §5 数据模型），前端展示层不需要区分模式。

### 2.2 关键概念：缩放比例（Scale Factor）

Figma 设计稿坐标是设计单位（一般 1x，如 375pt 宽度的 iPhone 画板），实际截图是设备像素（可能是 2x/3x Retina，或响应式布局下任意宽度）。比对前必须先确定 **缩放比例**：

```
scale = 实际截图宽度(px) / Figma Frame 设计宽度(pt)
```

比对时把 Figma 侧的坐标/尺寸/字号全部乘以 `scale` 换算成"期望像素值"，再与实际测得的像素值比较。`scale` 支持：
- 自动推断（用 Frame 设计宽度 和 截图宽度的比值）；
- 手动指定（应对非等比缩放、局部截图等场景）。

### 2.3 与现有模块的关系

```
                    ┌──────────────────┐
                    │  Figma 设计稿采集   │  （新增）
                    └─────────┬─────────┘
                              │ 设计基线（Frame + 图层树 + 导出图）
                              ▼
┌──────────────────┐   ┌──────────────────┐   ┌──────────────────┐
│  UI 场景 / 页面     │──▶│  UI 比对测试        │◀──│  容差规则配置      │  （新增，参考"接口测试配置"模式）
│ （复用现有 UI 测试） │   │  （新增）           │   └──────────────────┘
└──────────────────┘   └─────────┬─────────┘
                              │ 比对报告（测试点级）
                              ▼
                    ┌──────────────────┐
                    │  执行记录 / 定时任务 │  （复用现有执行体系）
                    └──────────────────┘
```

- **截图来源**：优先复用 `UITestTask` / `UIStep` 已产生的截图（自动化执行流程中顺带采集 DOM 快照），也支持独立"手动上传截图"发起一次性比对；
- **AI 增强**（可选）：比对完成后，调用视觉大模型（沿用 `settings_api.py` 的模型配置中心）对"未能自动判定"的差异区域做语义解读，生成人类可读的问题描述（复用 `specialized_testing.py` 的 `_resolve_llm` / `_resolve_advice_prompt` 模式）；
- **执行记录**：比对任务本身按"执行记录"的既有形态记录（状态、耗时、触发方式），可加入测试计划、可配定时任务做视觉回归。

---

## 3. Figma 采集方案细节

### 3.1 接入方式

**采用全局配置一份 Figma Personal Access Token**（管理员在「设置 → AI 模型配置」同级新增一个「Figma 集成」配置项，填一次即可，全平台共用），不做每用户/每项目各自配置。Token 加密存储（复用现有 `AIModelConfig.api_key` 一类敏感字段的加密方案）。

> 前提：负责填这个 Token 的账号（一般是设计负责人或团队通用账号）在 Figma 里要能访问到所有需要同步的设计文件；如果后续出现"有的项目设计稿这个账号看不到"的情况，再考虑升级为按项目配置。

### 3.2 采集流程

1. 用户粘贴 Figma 文件链接（`https://www.figma.com/file/{file_key}/...` 或 `design/{file_key}`），系统解析出 `file_key`；
2. 调用 Figma REST API：
   - `GET /v1/files/:file_key` 拉取完整图层树（document tree），提取所有 `FRAME` 节点作为可选择的"页面/画板"；
   - 弹窗里展示 Frame 勾选列表，**支持单选、多选，也支持顶部"全选"一键勾中当前文件下所有 Frame**——选多少同步多少，没有数量上限；只是默认不预先勾选，避免用户手滑把不需要的画板也同步进来，需要全部同步时自己点"全选"；
   - 对勾选的 Frame（无论一张还是全部）统一调用 `GET /v1/images/:file_key?ids=xxx&format=png&scale=2` 导出高清参考图（Figma 该接口支持批量传多个 node id，一次请求拿完，不用循环调用）；
3. 对每个勾选的 Frame 递归遍历其图层子树，提取比对所需的关键字段（见下表），落库为结构化设计数据；
4. 若单次勾选的 Frame 数量较多（比如几十个），同步走后台任务 + 进度条（复用专项测试的轮询模式），不会阻塞页面；
5. 支持"重新同步"：Figma 设计稿更新后重新拉取，保留历史版本（版本号递增，比对测试可选择"锁定某个版本"或"始终用最新版本"）。

### 3.3 从 Figma 节点提取的关键字段

| Figma 字段 | 说明 | 用于测试点 |
|---|---|---|
| `absoluteBoundingBox.{x,y,width,height}` | 图层在画板内的绝对坐标和尺寸 | 位置、尺寸 |
| `characters`（TEXT 节点） | 文本内容 | 文字内容匹配 |
| `style.fontSize`（TEXT 节点） | 字号 | 字号 |
| `style.fontWeight` / `fontFamily` | 字重、字体 | 字体样式 |
| `style.lineHeightPx` | 行高 | 行高 |
| `fills[0].color`（转换为 RGB/HEX） | 填充色（文字色/背景色） | 颜色 |
| `cornerRadius` | 圆角 | 圆角（可选高级项） |
| `strokes` / `strokeWeight` | 描边 | 边框（可选高级项） |
| `name` | 图层名称 | 结构匹配的辅助 key |
| 兄弟图层间距（由坐标推导） | 相邻图层坐标差 | 间距 |

---

## 4. 测试点定义与容差规则

这是本功能的核心——把"看起来像不像"变成"哪几项具体指标超没超阈值"。默认提供一套容差规则模板，同时支持仿照「接口测试配置」的模式，**按项目自定义容差规则**（宽松/严格模板可切换）。

| 测试点 | 度量方式 | 默认容差（可配置） | 判定 |
|---|---|---|---|
| **位置偏移**（X/Y） | \|实际坐标 − 设计坐标×scale\| | ≤2px 通过；2-6px 警告；>6px 失败 | 每个元素独立判定 |
| **尺寸偏差**（宽/高） | \|实际尺寸 − 设计尺寸×scale\| | ≤2px 通过；2-6px 警告；>6px 失败 | 同上 |
| **字号偏差** | \|实际字号 − 设计字号×scale\|（DOM 模式取 computed `font-size`，视觉模式取 OCR 文字包围盒高度换算估算值） | ≤0.5pt 通过；0.5-1.5pt 警告；>1.5pt 失败 | **视觉模式下该测试点固定标记 `is_estimated=true`**，报告/表格中带 ⓘ「估算值」角标+悬浮提示"该数值为图像识别估算，非精确测量，建议人工复核后再判定为缺陷"，与 DOM 模式的精确值做视觉区分 |
| **文字内容一致性** | 字符串精确匹配 / 编辑距离相似度 | 100% 通过；≥90% 警告（可能是动态数据/多语言）；<90% 失败 | 文案走查关键测试点 |
| **颜色色差** | CIEDE2000 / 简化 RGB 欧式距离 | ΔE ≤2 通过；2-5 警告；>5 失败 | 分别测文字色、背景色 |
| **间距偏差** | 相邻两元素间距差值 | 同"位置偏移"档位 | 用于验证 padding/margin |
| **整体视觉相似度** | SSIM（结构相似性）或感知哈希 | ≥98% 通过；95-98% 警告；<95% 失败 | 兜底指标，覆盖未能逐元素匹配的区域 |
| **字体样式**（字重/斜体） | 精确匹配 | 一致通过；不一致失败 | 仅 DOM 模式可精确判定 |

判定汇总规则：
- 单个比对测试下所有元素测试点中，**任一项"失败"** → 整体判定 `失败`；
- 无失败但存在"警告" → 整体判定 `警告`（需人工复核）；
- 全部通过 → `通过`。

容差规则以"规则模板"形式管理（类似接口测试配置的公共规则/项目规则），支持：默认模板、按项目覆盖、按单次比对测试临时覆盖。

---

## 5. 数据模型设计

沿用项目现有约定：UUID 主键、`tenant_id` 多租户隔离、`created_at/updated_at`、软删除 `is_deleted/deleted_at`、`created_by_id/updated_by_id`，明细类数据用 JSONB 而不是拆分成海量小表（参考 `SpecializedTestRun` 的做法）。

```
UIDesignSource（Figma 文件接入记录）
├── id, tenant_id, created_at, updated_at, created_by_id, is_deleted
├── name                      # 用户自定义名称，如"XX App 首页设计"
├── figma_file_key            # Figma file_key
├── figma_file_url            # 原始链接，便于跳转
├── project_id (FK, nullable) # 关联所属项目
├── access_token_ref          # 加密存储的 Token 引用（或复用全局配置）
├── last_synced_at
└── sync_status                # synced / syncing / error

UIDesignFrame（单个画板/页面的设计基线，带版本）
├── id, source_id (FK), tenant_id, created_at
├── figma_node_id             # Figma 内的 node id
├── frame_name                # 画板名称，如"首页-浅色"
├── version                   # 版本号，每次重新同步 +1
├── design_width, design_height   # 设计尺寸（pt）
├── reference_image_path      # 导出的高清参考图（本地存储路径，规则同 api_documents）
├── layer_tree                # JSONB：递归的图层树（§3.3 提取的字段）
├── theme_group_key           # 主题分组标识，同 source_id 下该字段相同的 Frame 视为"同一页面的不同主题变体"；
│                              # 同步时按命名规则自动识别（Frame 名去掉 "-浅色/-深色/-Light/-Dark" 等后缀作为 key），
│                              # 也支持在设计稿弹窗里手动把几个 Frame 标记为同一组
├── theme_label                # 主题展示名，如"浅色"/"深色"/"默认"（未识别到主题信息时为空，按独立设计稿处理）
└── is_latest                  # 是否为该 frame 的最新版本

UIComparisonProfile（容差规则模板，参考"接口测试配置"模式）
├── id, tenant_id, project_id (nullable=公共模板)
├── name                       # 如"默认严格模板"
├── rules                      # JSONB：{position: {warn, fail}, font_size: {...}, color: {...}, ...}
└── is_default

UIComparisonTest（一次比对测试的定义，可复用执行）
├── id, tenant_id, created_at, created_by_id
├── name, description
├── design_frame_id (FK)       # 对比哪个设计基线（可锁定版本或跟随最新）
├── frame_version_locked       # bool，是否锁定版本
├── source_type                 # ui_scenario（关联现有UI场景执行截图）/ manual_upload（手动上传截图）
├── ui_scenario_id (FK, nullable)
├── profile_id (FK)            # 容差规则模板
├── scale_mode                  # auto / manual；manual 时另有 scale_value 字段
├── design_region                # JSONB {x,y,width,height}，设计稿参考图上框选的局部区域坐标；null=整个 Frame
└── actual_region                 # JSONB {x,y,width,height}，实际截图上框选的局部区域坐标；null=整张截图

UIComparisonExecution（一次比对的执行记录，风格对齐现有"执行记录"）
├── id, tenant_id, test_id (FK, nullable)   # 未保存为测试的一次性比对，此字段为空
├── design_frame_id (FK)         # 冗余记录本次实际用的是哪个 frame/版本，便于一次性比对也能追溯
├── status                      # pending/running/passed/warning/failed/error
├── comparison_mode             # dom / visual
├── actual_screenshot_path
├── actual_dom_snapshot         # JSONB，DOM 模式下采集的实际元素树（无则为空）
├── design_region, actual_region  # JSONB，同 UIComparisonTest；一次性比对时直接记录当次框选值
├── overall_similarity          # SSIM 等整体相似度
├── summary                     # JSONB：{total, passed, warning, failed}
├── ai_analysis                 # 可选，AI 生成的问题解读文本
├── trigger_type                 # manual / scheduled
└── duration_ms

UIComparisonPoint（单个测试点结果，明细表，便于列表筛选/统计）
├── id, execution_id (FK)
├── design_layer_id             # 对应 Figma 图层的 node_id
├── design_layer_name
├── point_type                   # position / size / font_size / text / color / spacing / overall
├── expected_value               # JSONB，如 {x: 100, y: 200}
├── actual_value                 # JSONB
├── diff_value                   # 差值（数值型测试点）或相似度（文本/整体）
├── is_estimated                  # bool，视觉比对模式下的字号等估算值标记为 true，前端据此渲染"估算"角标
└── verdict                      # passed / warning / failed
```

> 说明：局部区域比对不单独建表，`design_region`/`actual_region` 就是两个可空的矩形坐标字段——为空按整图比对（当前行为不变），有值则比对逻辑只处理落在该矩形内的图层/元素，兼容现有全量比对，不引入新概念。

对应新增 Alembic 迁移：`v39_ui_design_comparison.py`（沿用现有迁移文件命名递增规则）。

---

## 6. 后端 API 设计

风格对齐现有 `/api/v1/*` 路由，返回结构、鉴权（`deps.py` 的 `get_current_user`）、分页方式与现有接口保持一致。

```
# Figma 采集（无独立菜单页，均由工作台内的"新建/管理设计稿"弹窗调用）
POST   /api/v1/ui-design-sources                    创建 Figma 接入（传 file_url，Token 走全局配置不用传）
GET    /api/v1/ui-design-sources                     列表（供工作台弹窗里的"已接入设计稿"展示）
GET    /api/v1/ui-design-sources/{id}/frames         拉取该文件下可选的 Frame 列表（预览，不落库）
POST   /api/v1/ui-design-sources/{id}/sync           勾选 Frame 后正式同步落库（后台任务，同步时自动做主题分组识别）
GET    /api/v1/ui-design-sources/{id}/sync-progress  同步进度轮询（复用专项测试的轮询模式）
DELETE /api/v1/ui-design-sources/{id}

GET    /api/v1/ui-design-frames                       画板列表（支持按 source_id 筛选，供工作台左侧选择器用）
GET    /api/v1/ui-design-frames/{id}                   画板详情（含图层树，供前端可视化/框选局部区域时展示）
GET    /api/v1/ui-design-frames/{id}/versions          该画板的历史版本列表
GET    /api/v1/ui-design-frames/{id}/theme-siblings     同一 theme_group_key 下的其他主题变体（供工作台"浅色/深色"切换用）
PUT    /api/v1/ui-design-frames/{id}/theme              手动设置/修正 theme_group_key、theme_label（自动识别不准时人工调整）

# 容差规则
GET    /api/v1/ui-comparison-profiles
POST   /api/v1/ui-comparison-profiles
PUT    /api/v1/ui-comparison-profiles/{id}
DELETE /api/v1/ui-comparison-profiles/{id}

# 比对测试（保存为可复用测试时才会创建）
POST   /api/v1/ui-comparison-tests                     创建比对测试
GET    /api/v1/ui-comparison-tests                      列表
GET    /api/v1/ui-comparison-tests/{id}
PUT    /api/v1/ui-comparison-tests/{id}
DELETE /api/v1/ui-comparison-tests/{id}
POST   /api/v1/ui-comparison-tests/{id}/run              重新运行一次已保存的测试

# 工作台一次性比对（不落 UIComparisonTest，直接产出 UIComparisonExecution）
POST   /api/v1/ui-comparison/quick-run                   请求体：design_frame_id、screenshot(文件或已有场景截图引用)、
                                                           profile_id、design_region？、actual_region？
                                                           返回：UIComparisonExecution 结果（同步或轮询进度均可）
POST   /api/v1/ui-comparison-executions/{id}/save-as-test  把某次一次性比对"另存为"可复用的 UIComparisonTest

# 执行记录与结果
GET    /api/v1/ui-comparison-executions                  列表（同"执行记录"风格，支持状态筛选，一次性/已保存测试的执行都在这里）
GET    /api/v1/ui-comparison-executions/{id}
GET    /api/v1/ui-comparison-executions/{id}/points       测试点明细列表（支持按 verdict / is_estimated 筛选）
GET    /api/v1/ui-comparison-executions/{id}/overlay-image  返回一张"设计稿+实际图叠加+差异框标注"的合成图
POST   /api/v1/ui-comparison-executions/{id}/ai-analyze    触发 AI 语义解读（可选功能）
```

---

## 7. 前端页面交互设计

不新增顶层导航，而是挂在现有「UI 自动化测试」模块（`ui-test/*`）下，与「AI 自动化」（`ui-test/ai-automation`）「元素管理」（`ui-test/elements`）「测试套件」（`ui-test/suites`）「执行记录」（`ui-test/executions`）同级，新增 **2 个子路由**（Figma 接入不单独占路由，合并进工作台弹窗）：

| 路由 | 页面 | 说明 |
|---|---|---|
| `ui-test/comparison` | `UIComparisonWorkbench.vue` | 比对工作台（核心页面，含 Figma 接入弹窗、历史记录标签页） |
| `ui-test/comparison-profiles` | `UIComparisonProfile.vue` | 容差规则配置 |

核心是**单页对比工作台**——左边选设计稿、右边放截图、一键出结果，不需要先"创建测试实体"再跳转查看，一次操作闭环完成。

### 7.1 比对工作台（`UIComparisonWorkbench.vue`）—— 核心页面

顶部两个标签页切换：「对比」（默认）「历史记录」。

#### 「对比」标签页：上中下三段

**上段：输入区（左右分栏）**
- **左侧「设计稿」**：
  - 下拉/搜索选择已同步的 Figma 画板（可选具体版本，默认"最新版本"），选中后显示该画板的参考图；
  - 下拉框顶部有「+ 新建/管理设计稿来源」入口，点开弹窗完成：粘贴 Figma 链接 → 拉取 Frame 预览列表（勾选框+缩略图，支持单选/多选/全选，见 §3.2）→ 确认同步（后台任务+进度条）；弹窗内每个已同步的设计稿旁边有「查看图层树」「重新同步」「设置主题分组」小操作；
  - 若选中的 Frame 有 `theme_group_key` 且存在其他主题变体（如"浅色/深色"），选择器下方出现主题切换 Chip（浅色 / 深色 / ...），点击直接切到同组的另一个 Frame，不用重新搜索选择；
  - 参考图上可拖拽画一个矩形框选**局部对比区域**，默认不框选=整个 Frame；框选后有「清除框选（对比整图）」按钮。
- **右侧「实际截图」**：
  - 拖拽/点击上传一张截图，或直接 `Ctrl+V` 粘贴剪贴板截图（贴图交互，对齐日常使用习惯）；
  - 若选择"关联 UI 场景"，则从该场景最近一次执行结果里自动带出截图 + DOM 快照（此时走模式 A，精度更高，右侧提示"已获取 DOM 数据，将使用精确比对模式"）；
  - 纯上传/粘贴图片（无 DOM 数据）则自动走模式 B 视觉比对，右侧提示"未获取到 DOM 数据，将使用图像识别比对模式，字号等测试点结果含估算值"；
  - 截图上同样可拖拽框选**局部对比区域**，与左侧设计稿框选相互独立（两边框的是"同一块 UI 区域"，但各自基于自己的图框选，不要求像素级对齐——比对时会各自换算坐标，见 §5 `design_region`/`actual_region`）。
- 顶部一个容差规则模板下拉（默认"标准"），一个「开始比对」按钮。

**中段：结果区**（点击「开始比对」后原地展开，不跳转页面）
- 顶部：整体判定（通过/警告/失败徽标）+ 相似度分数 + 测试点统计（通过 N / 警告 N / 失败 N）；若本次是局部区域比对，明确标注"本次仅比对框选区域，非整页"；
- 对比区三种查看方式可切换：
  - **叠加高亮模式（默认）**：以实际截图为底图，失败/警告的测试点用红/黄色框标注，点击框弹出该测试点的期望值 vs 实际值 vs 差值；字号等估算类测试点额外带 ⓘ「估算值」角标+悬浮说明（见 §4）；
  - **左右对照模式**：设计稿参考图与实际截图并排，鼠标悬停某个元素两侧联动高亮；
  - **滑块对比模式**：同一位置叠放两张图，可拖动滑块查看覆盖差异（适合发现细微像素级偏移）；
- 测试点明细表格（可按类型/判定结果/是否估算值筛选排序），列：图层名称、测试点类型、期望值、实际值、偏差、判定、估算标记；
- 若触发 AI 语义解读，展示一段自然语言总结；
- 支持导出报告（PDF/图片）、生成分享链接（复用现有执行记录的分享机制）。

**下段：保存操作**
- **「保存为比对测试」**（可选）：如果这次比对希望后续复用（比如加入定时任务做视觉回归），点击后把当前的"设计稿版本+局部区域框选+截图来源+容差模板"整套组合保存为一个 `UIComparisonTest` 实体，出现在「历史记录」标签页里，可再次触发/加入测试计划；不点保存的话，这次就是一次性比对，只在执行记录里留痕，不产生可复用的测试实体（对应 §6 的 `quick-run` / `save-as-test` 接口）。

#### 「历史记录」标签页
- 复用「执行记录」列表风格，展示过往所有比对（一次性的 + 已保存测试的历次执行），可按状态/设计稿/时间筛选；
- 点击某条记录跳回「对比」标签页，原样恢复当时的设计稿、区域框选、截图、结果，便于复查或重新比对。

### 7.2 容差规则配置（`UIComparisonProfile.vue`）
- 复用「接口测试配置」的项目切换 + 规则编辑器 UI 范式；
- 每类测试点（位置/尺寸/字号/颜色/文字/间距/整体相似度）一个配置卡片，滑块或输入框设定"警告阈值"和"失败阈值"；
- 提供「宽松」「标准」「严格」三档预设一键应用。

---

## 8. 与现有能力的集成点

| 集成点 | 说明 |
|---|---|
| UI 场景执行 | 执行 UI 场景时，若关联了比对测试，顺带采集 DOM 快照（无需额外操作用户成本） |
| 测试计划 / 定时任务 | 比对测试可作为一种新的 `item_type` 加入测试计划，纳入定时回归 |
| AI 模型配置中心 | 复用 `AIModelConfig`，新增 `is_default_ui_comparison` 默认模型标记位，用于语义解读功能 |
| 执行记录体系 | `UIComparisonExecution` 展示风格与「执行记录」模块保持一致，降低学习成本 |
| 通知模块 | 比对失败可复用现有通知机制推送（企业微信/飞书等，若已有该能力） |

---

## 9. 技术选型与新增依赖

**后端新增依赖**（`backend/requirements.txt`）：
```
opencv-python-headless>=4.8.0   # 模板匹配、SSIM 计算、颜色采样（headless 版避免服务器缺 GUI 依赖报错）
numpy>=1.24.0                    # OpenCV 依赖
easyocr>=1.7.0                   # 中英文 OCR（视觉比对模式用）
colormath>=3.0.0                 # CIEDE2000 色差计算
httpx（已存在）                   # 调用 Figma REST API
```

**前端新增依赖**（`frontend/package.json`）：
```
resemblejs 或 pixelmatch          # 前端侧像素级差异计算（若采用前端渲染叠加高亮，减轻后端压力）
```
（也可以完全后端计算好差异框坐标，前端只负责用 Canvas/SVG 画框，无需额外差异计算库——推荐此方案，前端更轻量、逻辑集中在后端便于测试）

**外部依赖**：
- Figma REST API（需用户提供 Personal Access Token，遵守 Figma API Rate Limit）

---

## 10. 分期实施建议

| 阶段 | 内容 | 产出 |
|---|---|---|
| 一期 | Figma 采集（§3）+ 数据模型 + 容差规则配置（简单版，仅默认模板）+ DOM 结构比对模式（模式 A） | 可对 Web/H5 页面做精确的坐标/字号/颜色比对 |
| 二期 | 视觉识别比对模式（模式 B：OCR + 模板匹配），补齐无法拿到 DOM 的场景 | 覆盖原生 App 截图等场景 |
| 三期 | AI 语义解读、报告分享、加入测试计划/定时任务、通知推送 | 与现有执行体系完全打通，形成回归闭环 |

一期是本方案的最小可行版本（MVP），优先级最高，因为：AI-TestOps 现有 UI 自动化已基于 Playwright，DOM 快照采集成本很低（一行 `page.evaluate`），且精度远高于图像比对，能最快验证方案价值。

---

## 11. 待评审问题

1. Figma Token 是全局配置一份（类似 AI 模型 Key），还是每个用户/项目各自配置？
2. "字号偏差"在视觉比对模式下是估算值，是否需要在 UI 上明确标注"该数值为 OCR 估算，仅供参考"以免误判？
3. 一期是否需要支持"局部区域比对"（只框选设计稿和截图的某个区域比对，而非整个 Frame）？这对长页面/列表页很实用，但会增加交互复杂度。
4. 颜色比对时，若页面存在深色模式（Dark Mode），设计稿是否会拆分多套 Frame？比对测试是否要支持"一个设计基线对应多个主题"？
