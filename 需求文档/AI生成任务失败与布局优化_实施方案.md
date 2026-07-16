# 生成记录详情页功能增强

## 需求概述

增强 RecordDetails 页面的用例管理功能，包括序号显示、编辑对比、保留/弃用标记、全部采纳和部分采纳。

## Proposed Changes

### 1. 前端 - RecordDetails.vue

#### [MODIFY] [RecordDetails.vue](file:///media/tong/WinD/testproject/AI-TestOps/frontend/src/views/ai/RecordDetails.vue)

**1.1 每条用例前增加序号**
- 在 `v-for` 中使用 `(item, index)` 获取索引
- 在卡片标题行前显示 `#1`, `#2` 等序号

**1.2 编辑后显示对比（编辑前 vs 编辑后）**
- 新增 `originalCases` ref 保存原始数据（深拷贝）
- 编辑保存后，对比 `originalCases[index]` 与 `cases[index]`
- 当某个字段被修改过，在该字段下方用 diff 风格显示原始值（删除线 + 灰色）

**1.3 右上角按钮改造**
- ~~"采纳"~~ → **"保留"**（图标保持 ✓ ，默认状态，绿色高亮）
- ~~"弃用"~~ → **"弃用"**（图标保持 ✗，点击后标记为弃用，红色高亮）
- 加载时默认所有用例状态为 `retained`（保留），标签显示"保留"
- 点击"弃用"后切换为 `rejected`，标签显示"已弃用"
- 再次点击"保留"可恢复

**1.4 页面头部增加功能按钮**
- **全部采纳**：调用现有 `acceptResults` API（采纳所有用例，不区分保留/弃用标记）
  - 提示文案：*"全部采纳会将本次生成的所有用例（不区分保留/弃用标记）导入测试用例库，并新建关联文档。"*
- **部分采纳**：新增后端 API，只导入标记为"保留"的用例
  - 提示文案：*"部分采纳仅将标记为'保留'的用例导入测试用例库，已标记为'弃用'的用例将被跳过。"*

---

### 2. 前端 - GenerationRecords.vue

#### [MODIFY] [GenerationRecords.vue](file:///media/tong/WinD/testproject/AI-TestOps/frontend/src/views/ai/GenerationRecords.vue)

**2.1 一键采纳增加功能提示**
- 修改 `handleAccept` 的 `Modal.confirm` 弹窗内容
- 新提示：*"全部采纳会将本次生成的所有用例（不区分保留/弃用标记）导入测试用例库，并新建关联文档。确定继续吗？"*

---

### 3. 后端 - 新增部分采纳 API

#### [MODIFY] [ai_generate.py](file:///media/tong/WinD/testproject/AI-TestOps/backend/app/api/v1/ai_generate.py)

**3.1 新增 `POST /records/{record_id}/accept-retained` 端点**
- 逻辑与现有 `accept` 端点一致
- 唯一区别：只筛选 `status == 'accepted'`（保留）的用例导入
- 复用现有的文档创建和用例迁移逻辑

---

### 4. API 客户端

#### [MODIFY] [index.ts](file:///media/tong/WinD/testproject/AI-TestOps/frontend/src/api/index.ts)

- 新增 `acceptRetained: (recordId: string) => http.post(\`/ai/records/${recordId}/accept-retained\`)`

---

## 状态流转设计

```
加载时 → 默认 "retained"（保留） 
用户点弃用 → "rejected"（弃用）
用户点保留 → "retained"（保留）

全部采纳 → 导入所有用例（忽略标记）
部分采纳 → 只导入 status != "rejected" 的用例
```

## Verification Plan

### Manual Verification
1. 加载页面 → 确认每条用例前有序号
2. 编辑用例 → 保存后确认显示编辑前/后对比
3. 点击弃用/保留 → 确认状态切换和视觉反馈
4. 全部采纳 → 确认提示文案，确认所有用例被导入
5. 部分采纳 → 确认只有保留的用例被导入
6. 生成记录列表的一键采纳 → 确认提示文案更新
