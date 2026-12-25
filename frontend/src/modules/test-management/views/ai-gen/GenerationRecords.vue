<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  HistoryOutlined,
  StopOutlined,
  EyeOutlined,
  CheckCircleOutlined,
  LoadingOutlined,
  InfoCircleOutlined,
  ClearOutlined,
} from '@ant-design/icons-vue'
import { aiApi, requirementDocApi } from '@/api'
import { useProjectStore } from '@/stores/project'
import dayjs from 'dayjs'

const router = useRouter()
const projectStore = useProjectStore()

// ============ 状态 ============
const loading = ref(false)
const records = ref<any[]>([])

// ============ 定时刷新 ============
let pollTimer: any = null

function startPolling() {
  if (pollTimer) return
  pollTimer = setInterval(() => {
    // Only poll if there are active tasks
    const hasActive = records.value.some(r => ['queuing', 'in_progress'].includes(r.status))
    if (hasActive) {
      fetchRecords(true)
    }
  }, 5000)
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

// ============ 数据加载 ============
async function fetchRecords(isSilent = false) {
  if (!isSilent) loading.value = true
  try {
    const res = await aiApi.listRecords(projectStore.currentProjectId)
    records.value = res
  } catch (e: any) {
    if (!isSilent) message.error('获取记录失败: ' + e.message)
  } finally {
    if (!isSilent) loading.value = false
  }
}

onMounted(() => {
  fetchRecords()
  startPolling()
  fetchDocs()
})

const cleanupLoading = ref(false)
async function handleCleanup() {
  Modal.confirm({
    title: '清理僵尸任务',
    content: '此操作将强行终止所有处于“进行中”或“排队中”的任务，并将其标记为失败。通常用于系统重启后清理无效的状态。确定继续吗？',
    okText: '确定清理',
    cancelText: '取消',
    async onOk() {
      cleanupLoading.value = true
      try {
        const res = await aiApi.cleanupStuckTasks()
        message.success(res.message || '清理成功')
        fetchRecords()
      } catch (e: any) {
        message.error('清理失败: ' + e.message)
      } finally {
        cleanupLoading.value = false
      }
    }
  })
}

import { onUnmounted } from 'vue'
onUnmounted(() => {
  stopPolling()
})

// ============ 操作 ============
const statusConfig: Record<string, { color: string; label: string }> = {
  queuing: { color: 'default', label: '排队中' },
  in_progress: { color: 'processing', label: '进行中' },
  completed: { color: 'success', label: '已完成' },
  failed: { color: 'error', label: '失败' },
  terminated: { color: 'error', label: '已终止' },
}

async function handleControl(record: any, action: 'pause' | 'resume' | 'terminate') {
  try {
    await aiApi.controlTask(record.id, action)
    message.success(`操作成功: ${action}`)
    fetchRecords()
  } catch (e: any) {
    message.error('操作失败: ' + e.message)
  }
}

function handleViewDetails(record: any) {
  router.push(`/ai/records/${record.id}`)
}

// ============ 采纳配置弹窗状态与函数 ============
const acceptModalVisible = ref(false)
const selectedRecord = ref<any>(null)
const selectedFolderId = ref<string | null>(null)
const acceptLoading = ref(false)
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

function handleAccept(record: any) {
  selectedRecord.value = record
  selectedFolderId.value = null
  acceptModalVisible.value = true
}

async function confirmAccept() {
  if (!selectedRecord.value) return
  acceptLoading.value = true
  try {
    const payload = { folder_id: selectedFolderId.value }
    // 一键全部采纳
    await aiApi.acceptAllResults(selectedRecord.value.id, payload)
    message.success('已成功导入用例并创建关联文档')
    acceptModalVisible.value = false
    fetchRecords()
  } catch (e: any) {
    message.error('采纳失败: ' + e.message)
  } finally {
    acceptLoading.value = false
  }
}

async function handleDownloadXMind(record: any) {
    try {
        message.loading({ content: '正在准备下载...', key: 'downloading' })
        const blob = await aiApi.downloadXMind(record.id)
        const url = window.URL.createObjectURL(new Blob([blob]))
        const link = document.createElement('a')
        link.href = url
        
        // 提取文件名，如果没有则使用默认
        const docName = record.extra_config?.doc_name || '测试分析'
        link.setAttribute('download', `${docName}_分析.opml`)
        
        document.body.appendChild(link)
        link.click()
        document.body.removeChild(link)
        window.URL.revokeObjectURL(url)
        message.success({ content: '下载成功', key: 'downloading' })
    } catch (e: any) {
        message.error({ content: '下载失败: ' + e.message, key: 'downloading' })
    }
}

// ============ 表格配置 ============
const columns = [
  { title: '任务 ID', dataIndex: 'id', key: 'id', width: 200, ellipsis: true, resizable: true },
  { title: '关联文档', dataIndex: 'document_ids', key: 'documents', width: 120, resizable: true },
  { title: 'AI 模型', dataIndex: 'model_name', key: 'model_name', width: 140, resizable: true },
  { title: '提示词', dataIndex: 'prompt_name', key: 'prompt_name', width: 180, resizable: true },
  { title: '状态', dataIndex: 'status', key: 'status', width: 130, resizable: true },
  { title: '生成测试分析', dataIndex: 'xmind_requested', key: 'xmind_requested', width: 120, resizable: true },
  { title: '测试分析文档', key: 'xmind_doc', width: 140, resizable: true },
  { title: '用例数', dataIndex: 'case_count', key: 'case_count', width: 100, resizable: true },
  { title: '生成时间', dataIndex: 'created_at', key: 'created_at', width: 180, resizable: true },
  { title: '操作', key: 'action', fixed: 'right', width: 240 },
]

function handleResizeColumn(w: number, col: any) {
  col.width = w
}

const onResizeStart = (e: MouseEvent, column: any) => {
  const startX = e.pageX
  const startWidth = column.width || 100
  
  const onMouseMove = (moveEvent: MouseEvent) => {
    const deltaX = moveEvent.pageX - startX
    column.width = Math.max(startWidth + deltaX, 50)
  }
  
  const onMouseUp = () => {
    document.removeEventListener('mousemove', onMouseMove)
    document.removeEventListener('mouseup', onMouseUp)
    document.body.style.cursor = ''
  }
  
  document.addEventListener('mousemove', onMouseMove)
  document.addEventListener('mouseup', onMouseUp)
  document.body.style.cursor = 'col-resize'
}
</script>

<template>
  <div class="ai-records">
    <div class="page-header">
      <div class="header-title">
        <HistoryOutlined class="header-icon" />
        <div>
          <h2>用例生成记录</h2>
          <p class="header-desc">查看 AI 生成任务的历史记录及其状态</p>
        </div>
      </div>
      <a-space>
        <a-button @click="handleCleanup" :loading="cleanupLoading">
          <template #icon><ClearOutlined /></template>
          清理僵尸任务
        </a-button>
        <a-button type="primary" @click="fetchRecords">
          刷新
        </a-button>
      </a-space>
    </div>

    <a-card :bordered="false" class="table-card">
      <a-table
        :loading="loading"
        :columns="columns"
        :data-source="records"
        row-key="id"
        size="middle"
        :scroll="{ x: 1500, y: 'calc(100vh - 320px)' }"
        @resizeColumn="handleResizeColumn"
      >
        <template #headerCell="{ column }">
          <template v-if="column.resizable">
            <div class="header-cell-resizable">
              <span class="header-cell-text">{{ column.title }}</span>
              <div class="resize-handle" @mousedown.stop="e => onResizeStart(e, column)"></div>
            </div>
          </template>
        </template>

        <!-- 任务 ID -->
        <template #bodyCell="{ column, record, text }">
          <template v-if="column.key === 'id'">
            <code class="task-id">{{ text }}</code>
          </template>

          <!-- 文档数或详情 -->
          <template v-if="column.key === 'documents'">
            <div v-if="record.extra_config?.doc_name">
              <a-tag color="blue">{{ record.extra_config.doc_name }}</a-tag>
              <span v-if="record.document_ids && record.document_ids.length > 1" style="font-size: 12px; color: #888">
                等 {{ record.document_ids.length }} 个文档
              </span>
            </div>
            <span v-else>{{ record.document_ids?.length || 0 }} 个文档</span>
          </template>

          <!-- 模型名称 -->
          <template v-if="column.key === 'model_name'">
            <a-tag v-if="text" color="orange">{{ text }}</a-tag>
            <span v-else style="color: #888">-</span>
          </template>

          <!-- 提示词名称 -->
          <template v-if="column.key === 'prompt_name'">
            <span v-if="text">{{ text }}</span>
            <span v-else style="color: #888">-</span>
          </template>


          <!-- 状态 -->
          <template v-if="column.key === 'status'">
            <a-space size="mini">
              <a-tag :color="statusConfig[record.status]?.color">
                <template #icon v-if="record.status === 'in_progress'">
                  <LoadingOutlined spin />
                </template>
                {{ statusConfig[record.status]?.label }}
              </a-tag>
              
              <a-tooltip v-if="record.status === 'failed' && record.extra_config?.error" :title="record.extra_config.error">
                <InfoCircleOutlined style="color: #ff4d4f; cursor: help" />
              </a-tooltip>
            </a-space>
          </template>

          <!-- 生成测试分析 -->
          <template v-if="column.key === 'xmind_requested'">
            <a-tag :color="record.xmind_requested ? 'blue' : 'default'">
              {{ record.xmind_requested ? '是' : '否' }}
            </a-tag>
          </template>

          <!-- 测试分析文档下载 -->
          <template v-if="column.key === 'xmind_doc'">
            <template v-if="record.xmind_requested">
              <a-badge v-if="record.xmind_status === 'failed'" status="error" text="生成失败" />
              <a-button 
                v-else-if="record.xmind_status === 'success'" 
                type="link" 
                size="small" 
                style="padding: 0;"
                @click="handleDownloadXMind(record)"
              >
                下载文档
              </a-button>
              <span v-else style="color: #888">生成中...</span>
            </template>
            <span v-else style="color: #888">-</span>
          </template>

          <!-- 时间 -->
          <template v-if="column.key === 'created_at'">
            {{ dayjs(text).format('YYYY-MM-DD HH:mm:ss') }}
          </template>

          <!-- 操作 -->
          <template v-if="column.key === 'action'">
            <a-space size="small">
              <template v-if="record.status === 'completed'">
                <a-button type="link" size="small" @click="handleViewDetails(record)">
                  <template #icon><EyeOutlined /></template>
                  详情
                </a-button>
              </template>


              <template v-if="record.status === 'queuing'">
                <a-button type="link" danger size="small" @click="handleControl(record, 'terminate')">
                  <template #icon><StopOutlined /></template>
                  终止
                </a-button>
              </template>

              <template v-if="record.status === 'completed'">
                <a-tooltip title="全部采纳会将所有用例（不区分保留/弃用标记）导入测试用例库">
                  <a-button type="link" size="small" @click="handleAccept(record)">
                    <template #icon><CheckCircleOutlined /></template>
                    一键采纳
                  </a-button>
                </a-tooltip>
              </template>
            </a-space>
          </template>
        </template>
      </a-table>
    </a-card>

    <!-- 采纳配置弹窗 -->
    <a-modal
      v-model:open="acceptModalVisible"
      title="一键全部采纳"
      @ok="confirmAccept"
      :confirmLoading="acceptLoading"
    >
      <a-alert type="warning" show-icon style="margin-bottom: 20px">
        <template #message>
          <span>一键全部采纳会将本次生成的所有用例（不区分保留/弃用标记）导入测试用例库，并新建关联文档。</span>
        </template>
        <template #description>
          <span style="color: #faad14;">共 {{ selectedRecord?.case_count || 0 }} 条用例将被导入。</span>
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
.ai-records {
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;

  .page-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 16px;
    flex-shrink: 0;

    .header-title {
      display: flex;
      align-items: center;
      gap: 12px;

      .header-icon {
        font-size: 28px;
        color: #1890ff;
        background: rgba(24, 144, 255, 0.1);
        padding: 10px;
        border-radius: 10px;
      }

      h2 { margin: 0; font-size: 20px; font-weight: 600; }
      .header-desc { margin: 2px 0 0; color: #8c8c8c; font-size: 13px; }
    }
  }

  .table-card {
    border-radius: 8px;
    flex: 1;
    overflow: hidden;
    display: flex;
    flex-direction: column;

    :deep(.ant-card-body) {
      flex: 1;
      overflow: hidden;
      display: flex;
      flex-direction: column;
      padding: 0;
    }

    :deep(.ant-table-wrapper) {
      flex: 1;
      overflow: hidden;
      display: flex;
      flex-direction: column;
    }

    :deep(.ant-spin-nested-loading) {
      flex: 1;
      overflow: hidden;
      display: flex;
      flex-direction: column;
    }

    :deep(.ant-spin-container) {
      flex: 1;
      overflow: hidden;
      display: flex;
      flex-direction: column;
    }

    :deep(.ant-table) {
      flex: 1;
      overflow: hidden;
      display: flex;
      flex-direction: column;
    }

    :deep(.ant-table-container) {
      flex: 1;
      overflow: auto;
    }
  }

  .header-cell-resizable {
    position: relative;
    display: flex;
    align-items: center;

    .resize-handle {
      position: absolute;
      right: -12px;
      top: -8px;
      bottom: -8px;
      width: 20px;
      cursor: col-resize;
      z-index: 10;
      
      &:hover, &:active {
        border-right: 2px solid #1890ff;
      }
    }
  }

  .task-id {
    font-family: monospace;
    font-size: 12px;
    background: rgba(0,0,0,0.05);
    padding: 2px 4px;
    border-radius: 4px;
  }
}
</style>
