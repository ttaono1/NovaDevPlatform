<script setup lang="ts">
import { ref, reactive, onMounted, computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import {
  FileSearchOutlined,
  EditOutlined,
  CheckOutlined,
  CloseOutlined,
  LeftOutlined,
  ImportOutlined,
  FilterOutlined,
} from '@ant-design/icons-vue'
import { aiApi, requirementDocApi } from '@/api'

const route = useRoute()
const router = useRouter()
const recordId = route.params.id as string

// ============ 状态 ============
const loading = ref(false)
const cases = ref<any[]>([])
const originalCases = ref<any[]>([]) // 保存原始数据用于编辑对比

// ============ 统计 ============
const retainedCount = computed(() => cases.value.filter(c => c.status !== 'rejected').length)
const rejectedCount = computed(() => cases.value.filter(c => c.status === 'rejected').length)

// ============ 数据加载 ============
async function fetchData() {
  loading.value = true
  try {
    const c = await aiApi.listRecordCases(recordId)
    // 默认所有非 rejected 的用例视为"保留"
    cases.value = c.map((item: any) => ({
      ...item,
      status: item.status === 'rejected' ? 'rejected' : 'accepted'
    }))
    // 深拷贝保存原始数据
    originalCases.value = JSON.parse(JSON.stringify(cases.value))
    console.log(`[RecordDetails] 加载了 ${c.length} 条用例数据`, c)
  } catch (e: any) {
    message.error('加载失败: ' + e.message)
    console.error('[RecordDetails] 加载失败:', e)
  } finally {
    loading.value = false
  }
}

const docTreeData = ref<any[]>([])

async function fetchDocs() {
  try {
    const res: any = await requirementDocApi.list()
    const folders = res.filter((doc: any) => doc.is_folder)
    const map = new Map()
    const roots: any[] = []
    folders.forEach((doc: any) => {
        map.set(doc.id, { 
            ...doc, 
            children: [], 
            key: doc.id, 
            title: doc.name
        })
    })
    folders.forEach((doc: any) => {
        const node = map.get(doc.id)
        if (doc.parent_id && map.has(doc.parent_id)) {
            map.get(doc.parent_id).children.push(node)
        } else {
            roots.push(node)
        }
    })
    docTreeData.value = roots
  } catch (e) {
    console.error('获取文件夹失败', e)
  }
}

onMounted(() => {
  fetchData()
  fetchDocs()
})

// ============ 编辑逻辑 ============
const editModalVisible = ref(false)
const editingCase = reactive<any>({
  id: '', title: '', precondition: '', steps: '', expected: '', priority: 'P1', module: '', case_type: '功能测试'
})

function handleEdit(item: any) {
  Object.assign(editingCase, item)
  editModalVisible.value = true
}

async function handleSave() {
  try {
    await aiApi.updateGeneratedCase(editingCase.id, editingCase)
    const index = cases.value.findIndex(c => c.id === editingCase.id)
    if (index !== -1) {
      cases.value[index] = { ...editingCase }
    }
    editModalVisible.value = false
    message.success('更新成功')
  } catch (e: any) {
    message.error('保存失败: ' + e.message)
  }
}

// ============ 字段修改检测 ============
function isFieldModified(item: any, field: string): boolean {
  const original = originalCases.value.find(c => c.id === item.id)
  if (!original) return false
  return original[field] !== item[field]
}

function getOriginalValue(item: any, field: string): string {
  const original = originalCases.value.find(c => c.id === item.id)
  if (!original) return ''
  return original[field] || ''
}

// ============ 保留/弃用状态 ============
async function toggleRetain(item: any) {
  try {
    await aiApi.updateGeneratedCase(item.id, { status: 'accepted' })
    item.status = 'accepted'
    message.success('已标记为保留')
  } catch (e: any) {
    message.error('更新失败: ' + e.message)
  }
}

async function toggleReject(item: any) {
  try {
    await aiApi.updateGeneratedCase(item.id, { status: 'rejected' })
    item.status = 'rejected'
    message.success('已标记为弃用')
  } catch (e: any) {
    message.error('更新失败: ' + e.message)
  }
}

const acceptModalVisible = ref(false)
const acceptType = ref<'all' | 'retained'>('all')
const selectedFolderId = ref<string | null>(null)
const acceptLoading = ref(false)

function handleAcceptAll() {
  acceptType.value = 'all'
  selectedFolderId.value = null
  acceptModalVisible.value = true
}

function handleAcceptRetained() {
  const count = retainedCount.value
  if (count === 0) {
    message.warning('没有标记为"保留"的用例可供采纳')
    return
  }
  acceptType.value = 'retained'
  selectedFolderId.value = null
  acceptModalVisible.value = true
}

async function confirmAccept() {
  acceptLoading.value = true
  try {
    const payload = { folder_id: selectedFolderId.value }
    if (acceptType.value === 'all') {
      await aiApi.acceptAllResults(recordId, payload)
    } else {
      await aiApi.acceptResults(recordId, payload)
    }
    message.success('已成功导入用例并创建关联文档')
    acceptModalVisible.value = false
    fetchData()
  } catch (e: any) {
    message.error('采纳失败: ' + e.message)
  } finally {
    acceptLoading.value = false
  }
}

const priorityColors: Record<string, string> = {
  P0: '#f5222d',
  P1: '#fa8c16',
  P2: '#1890ff',
  P3: '#8c8c8c',
}
</script>

<template>
  <div class="record-details">
    <div class="page-header">
      <div class="header-left">
        <a-button type="text" @click="router.back()">
          <template #icon><LeftOutlined /></template>
        </a-button>
        <div class="header-title">
          <FileSearchOutlined class="header-icon" />
          <div>
            <h2>生成记录详情</h2>
            <p class="header-desc">
              任务 ID: {{ recordId }} | 已加载 {{ cases.length }} 条用例
              <template v-if="cases.length > 0 && cases[0].record">
                | 模型: {{ cases[0].record.model_name || '未知' }}
                | 提示词: {{ cases[0].record.prompt_name || '未知' }}
              </template>
              <span class="status-summary">
                （<span class="retained-count">{{ retainedCount }} 保留</span> / <span class="rejected-count">{{ rejectedCount }} 弃用</span>）
              </span>
            </p>
          </div>
        </div>
      </div>
      <div class="header-actions">
        <a-tooltip>
          <template #title>
            <div>
              <p style="margin: 0 0 4px 0; font-weight: 600;">全部采纳</p>
              <p style="margin: 0;">将所有用例（不区分保留/弃用标记）导入测试用例库，并新建关联文档。</p>
            </div>
          </template>
          <a-button type="primary" @click="handleAcceptAll" :disabled="cases.length === 0">
            <template #icon><ImportOutlined /></template>
            全部采纳
          </a-button>
        </a-tooltip>
        <a-tooltip>
          <template #title>
            <div>
              <p style="margin: 0 0 4px 0; font-weight: 600;">部分采纳</p>
              <p style="margin: 0;">仅将标记为"保留"的用例导入测试用例库，已标记为"弃用"的用例将被跳过。</p>
            </div>
          </template>
          <a-button @click="handleAcceptRetained" :disabled="retainedCount === 0">
            <template #icon><FilterOutlined /></template>
            部分采纳 ({{ retainedCount }})
          </a-button>
        </a-tooltip>
      </div>
    </div>

    <!-- 用例列表 -->
    <a-spin :spinning="loading" class="content-spin">
      <div class="case-list-wrapper">
        <div v-if="cases.length" class="case-list">
          <div
            v-for="(item, index) in cases"
            :key="item.id"
            class="case-card"
            :class="{ 
              'case-retained': item.status !== 'rejected',
              'case-rejected': item.status === 'rejected'
            }"
          >
            <div class="case-main">
              <div class="case-top">
                <div class="case-title-row">
                  <span class="case-index">#{{ index + 1 }}</span>
                  <a-tag :color="priorityColors[item.priority]" class="priority-tag">{{ item.priority }}</a-tag>
                  <span class="case-title">{{ item.title }}</span>
                  <a-tag v-if="item.module" size="small" style="margin-left: 8px">模块: {{ item.module }}</a-tag>
                  <a-tag v-if="item.case_type" color="blue" style="margin-left: 8px">{{ item.case_type }}</a-tag>
                  <a-tag v-if="item.status !== 'rejected'" color="success" style="margin-left: 8px">保留</a-tag>
                  <a-tag v-if="item.status === 'rejected'" color="error" style="margin-left: 8px">已弃用</a-tag>
                </div>
                <div class="case-actions">
                  <a-tooltip title="编辑">
                    <a-button type="text" size="small" @click="handleEdit(item)">
                      <EditOutlined />
                    </a-button>
                  </a-tooltip>
                  <a-tooltip title="保留">
                    <a-button type="text" size="small" :style="{ color: item.status !== 'rejected' ? '#52c41a' : undefined }" @click="toggleRetain(item)">
                      <CheckOutlined />
                    </a-button>
                  </a-tooltip>
                  <a-tooltip title="弃用">
                    <a-button type="text" size="small" :style="{ color: item.status === 'rejected' ? '#ff4d4f' : undefined }" @click="toggleReject(item)">
                      <CloseOutlined />
                    </a-button>
                  </a-tooltip>
                </div>
              </div>
              <div class="case-body">
                <div class="case-field">
                  <span class="field-label">前置条件：</span>
                  <span>{{ item.precondition || '无' }}</span>
                  <div v-if="isFieldModified(item, 'precondition')" class="field-diff">
                    <span class="diff-label">原始：</span>
                    <span class="diff-old">{{ getOriginalValue(item, 'precondition') || '无' }}</span>
                  </div>
                </div>
                <div class="case-field">
                  <span class="field-label">测试步骤：</span>
                  <div class="steps-content">{{ item.steps }}</div>
                  <div v-if="isFieldModified(item, 'steps')" class="field-diff">
                    <span class="diff-label">原始：</span>
                    <div class="diff-old steps-content">{{ getOriginalValue(item, 'steps') }}</div>
                  </div>
                </div>
                <div class="case-field">
                  <span class="field-label">预期结果：</span>
                  <span>{{ item.expected || '无' }}</span>
                  <div v-if="isFieldModified(item, 'expected')" class="field-diff">
                    <span class="diff-label">原始：</span>
                    <span class="diff-old">{{ getOriginalValue(item, 'expected') || '无' }}</span>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
        <a-empty v-else description="暂无用例数据" />
      </div>
    </a-spin>

    <!-- 编辑弹窗 -->
    <a-modal
      v-model:open="editModalVisible"
      title="编辑测试用例"
      width="640px"
      @ok="handleSave"
    >
      <a-form layout="vertical">
        <a-form-item label="用例标题">
          <a-input v-model:value="editingCase.title" />
        </a-form-item>
        <a-row :gutter="16">
          <a-col :span="12">
            <a-form-item label="所属模块">
              <a-input v-model:value="editingCase.module" />
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="优先级">
              <a-select v-model:value="editingCase.priority">
                <a-select-option value="P0">P0 - 最高</a-select-option>
                <a-select-option value="P1">P1 - 高</a-select-option>
                <a-select-option value="P2">P2 - 中</a-select-option>
                <a-select-option value="P3">P3 - 低</a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="用例类型">
              <a-select v-model:value="editingCase.case_type">
                <a-select-option value="功能测试">功能测试</a-select-option>
                <a-select-option value="异常测试">异常测试</a-select-option>
                <a-select-option value="安全测试">安全测试</a-select-option>
                <a-select-option value="性能测试">性能测试</a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
        </a-row>
        <a-form-item label="前置条件">
          <a-textarea v-model:value="editingCase.precondition" :rows="2" />
        </a-form-item>
        <a-form-item label="测试步骤">
          <a-textarea v-model:value="editingCase.steps" :rows="4" />
        </a-form-item>
        <a-form-item label="预期结果">
          <a-textarea v-model:value="editingCase.expected" :rows="2" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 采纳配置弹窗 -->
    <a-modal
      v-model:open="acceptModalVisible"
      :title="acceptType === 'all' ? '全部采纳' : '部分采纳'"
      @ok="confirmAccept"
      :confirmLoading="acceptLoading"
    >
      <a-alert :type="acceptType === 'all' ? 'warning' : 'info'" show-icon style="margin-bottom: 20px">
        <template #message>
          <span v-if="acceptType === 'all'">全部采纳会将本次生成的所有用例导入测试用例库。</span>
          <span v-else>部分采纳仅将标记为"保留"的用例导入测试用例库。</span>
        </template>
        <template #description>
          <span v-if="acceptType === 'all'" style="color: #faad14;">共 {{ cases.length }} 条用例将被导入。</span>
          <span v-else style="color: #52c41a;">共 {{ retainedCount }} 条保留用例将被导入，{{ rejectedCount }} 条弃用用例将被跳过。</span>
        </template>
      </a-alert>
      
      <a-form layout="vertical">
        <a-form-item label="保存至文件夹 (可选)">
          <a-tree-select
            v-model:value="selectedFolderId"
            show-search
            style="width: 100%"
            :dropdown-style="{ maxHeight: '400px', overflow: 'auto' }"
            placeholder="选择目标文件夹 (留空则放置在根目录)"
            allow-clear
            tree-default-expand-all
            :tree-data="docTreeData"
            :field-names="{ label: 'title', value: 'id', children: 'children' }"
          />
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<style lang="less" scoped>
.record-details {
  height: 100%;
  width: 100%;
  background: #141414;
  padding: 0;
  
  /* 使用 Grid 布局作为顶层结构 */
  display: grid;
  grid-template-rows: max-content minmax(0, 1fr);
  overflow: hidden;

  /* Header 放在第一行 */
  .page-header {
    margin: 16px;
    padding: 16px 20px;
    background: #1f1f1f;
    border-radius: 8px;
    box-shadow: 0 2px 8px rgba(0,0,0,0.3);
    border: 1px solid #333;
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 12px;

    .header-left {
      display: flex;
      gap: 16px;
      align-items: center;

      .header-icon {
        font-size: 24px;
        color: #1890ff;
        background: rgba(24, 144, 255, 0.1);
        padding: 8px;
        border-radius: 8px;
      }

      h2 {
        margin: 0;
        font-size: 20px;
        font-weight: 600;
        color: #fff;
        line-height: 1.2;
      }

      .header-desc {
        color: rgba(255, 255, 255, 0.45);
        margin: 4px 0 0 0;
        font-size: 13px; 
      }

      .status-summary {
        .retained-count { color: #52c41a; }
        .rejected-count { color: #ff4d4f; }
      }
    }

    .header-actions {
      display: flex;
      gap: 8px;
      flex-shrink: 0;
    }
  }

  /* Spin 组件放在第二行 */
  .content-spin {
    margin: 0 16px 16px 16px; 
    overflow: hidden; 
    display: flex;
    flex-direction: column;
    min-height: 0;
    height: 100%;

    :deep(.ant-spin-container) {
      height: 100%;
      width: 100%;
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }
    
    :deep(.ant-spin-nested-loading) {
      height: 100%;
      width: 100%;
    }
  }

  /* 内部结构 */
  .case-list-wrapper {
    flex: 1;
    min-height: 0;
    overflow: hidden;
  }

  .case-list {
    max-height: calc(100vh - 280px);
    overflow-y: auto;
    overflow-x: hidden;
    padding-right: 8px;
    display: flex;
    flex-direction: column;
    gap: 12px;
    
    /* 滚动条样式 */
    &::-webkit-scrollbar {
      width: 10px;
    }
    
    &::-webkit-scrollbar-track {
      background: rgba(255, 255, 255, 0.05);
      border-radius: 5px;
    }
    
    &::-webkit-scrollbar-thumb {
      background: rgba(255, 255, 255, 0.2);
      border-radius: 5px;
      border: 2px solid #141414;
      
      &:hover {
        background: rgba(255, 255, 255, 0.3);
      }
    }

    scrollbar-width: thin;
    scrollbar-color: rgba(255, 255, 255, 0.2) rgba(255, 255, 255, 0.05);
  }

  .case-card {
    background: #1f1f1f;
    border: 1px solid #303030;
    border-radius: 8px;
    padding: 16px 20px;
    transition: all 0.3s;
    color: #e8e8e8;
    flex-shrink: 0;

    &:hover {
      box-shadow: 0 4px 16px rgba(0,0,0,0.4);
      border-color: #404040;
      background: #252525;
    }

    &.case-retained {
      border-left: 4px solid #52c41a;
      background: linear-gradient(90deg, rgba(82, 196, 26, 0.08) 0%, #1f1f1f 10%);
    }

    &.case-rejected {
      opacity: 0.6;
      background: linear-gradient(90deg, rgba(255, 77, 79, 0.08) 0%, #1f1f1f 10%);
      border-left: 4px solid #ff4d4f;
    }

    .case-top {
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      margin-bottom: 16px;
      flex-wrap: wrap;
      gap: 8px;
    }

    .case-title-row {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px;
      flex: 1;
    }

    .case-index {
      font-weight: 700;
      font-size: 14px;
      color: #1890ff;
      background: rgba(24, 144, 255, 0.15);
      padding: 2px 8px;
      border-radius: 4px;
      font-family: 'Courier New', monospace;
      flex-shrink: 0;
    }

    .case-title {
      font-weight: 600;
      font-size: 16px;
      color: #fff;
    }

    .case-actions {
      display: flex;
      gap: 4px;
      flex-shrink: 0;
    }

    .case-body {
      .case-field {
        margin-bottom: 12px;
        font-size: 14px;
        line-height: 1.6;

        .field-label {
          color: #999;
          font-weight: 500;
          display: inline-block;
          width: 90px;
          flex-shrink: 0;
        }

        .steps-content {
          margin-top: 6px;
          white-space: pre-wrap;
          background: rgba(255,255,255,0.05);
          padding: 12px;
          border-radius: 6px;
          color: #d9d9d9;
          border: 1px solid #333;
        }

        /* 编辑对比样式 */
        .field-diff {
          margin-top: 6px;
          padding: 8px 12px;
          background: rgba(255, 77, 79, 0.06);
          border: 1px dashed rgba(255, 77, 79, 0.3);
          border-radius: 6px;

          .diff-label {
            color: #ff7875;
            font-weight: 500;
            font-size: 12px;
            margin-right: 8px;
          }

          .diff-old {
            text-decoration: line-through;
            color: #8c8c8c;
            font-size: 13px;
          }

          .steps-content {
            background: rgba(255, 77, 79, 0.04);
            border-color: rgba(255, 77, 79, 0.2);
            text-decoration: line-through;
            color: #8c8c8c;
          }
        }
      }
    }
  }

  /* 响应式设计 */
  @media (max-width: 768px) {
    .page-header {
      flex-direction: column;
      align-items: flex-start;
      
      .header-left {
        width: 100%;
      }
      
      .header-actions {
        width: 100%;
        justify-content: flex-end;
      }
    }
    
    .case-card .case-top {
      flex-direction: column; 
    }
  }
}

/* 深色主题覆盖 */
:deep(.ant-spin) { color: #fff; }
:deep(.ant-empty-description) { color: #8c8c8c; }
:deep(.ant-modal) {
  .ant-modal-content { background: #1f1f1f; color: #e8e8e8; }
  .ant-modal-header { background: #1f1f1f; border-bottom-color: #303030; }
  .ant-modal-title { color: #fff; }
  .ant-modal-close { color: #8c8c8c; &:hover { color: #fff; } }
  .ant-form-item-label > label { color: #e8e8e8; }
  .ant-input, .ant-textarea, .ant-select-selector { 
    background: #141414; border-color: #303030; color: #e8e8e8; 
  }
}
</style>
