<!--
评审记录页面 (修订版)

新增：
- 任务状态列 (queuing / in_progress / completed / failed)
- 评审AI模型列
-->

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { message, Modal } from 'ant-design-vue'
import {
  HistoryOutlined,
  EyeOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  ReloadOutlined,
  WarningOutlined,
  ExclamationCircleOutlined,
  SyncOutlined,
  ClockCircleOutlined,
} from '@ant-design/icons-vue'
import { aiApi } from '@/api'
import dayjs from 'dayjs'

// ============ 状态 ============
const loading = ref(false)
const records = ref<any[]>([])
const pagination = ref({
  current: 1,
  pageSize: 20,
  total: 0,
  showSizeChanger: true,
  showTotal: (total: number) => `共 ${total} 条`,
})

// ============ 详情抽屉 ============
const detailVisible = ref(false)
const detailRecord = ref<any>(null)
const detailLoading = ref(false)

// ============ 数据加载 ============
async function fetchRecords() {
  loading.value = true
  try {
    const res = await aiApi.listReviewRecords({
      page: pagination.value.current,
      page_size: pagination.value.pageSize,
    })
    records.value = res.items || []
    pagination.value.total = res.total || 0
  } catch (e) {
    console.error('Failed to fetch review records:', e)
  } finally {
    loading.value = false
  }
}

function handleTableChange(pag: any) {
  pagination.value.current = pag.current
  pagination.value.pageSize = pag.pageSize
  fetchRecords()
}

onMounted(fetchRecords)

// ============ 查看详情 ============
async function handleViewDetail(record: any) {
  detailLoading.value = true
  detailVisible.value = true
  try {
    const res = await aiApi.getReviewRecord(record.id)
    detailRecord.value = res
  } catch (e: any) {
    message.error('获取详情失败')
  } finally {
    detailLoading.value = false
  }
}

// ============ 标记采纳 ============
async function handleAdopt(record: any) {
  try {
    await aiApi.adoptRecord(record.id)
    message.success('已标记为已采纳')
    record.adoption_status = 'adopted'
  } catch (e: any) {
    message.error('操作失败')
  }
}

// ============ 标记未采纳 ============
async function handleReject(record: any) {
  try {
    await aiApi.rejectRecord(record.id)
    message.success('已标记为未采纳')
    record.adoption_status = 'rejected'
  } catch (e: any) {
    message.error('操作失败')
  }
}

// ============ 重新评审 ============
async function handleReReview(record: any) {
  if (record.document_deleted || record.cases_deleted) {
    const reasons: string[] = []
    if (record.document_deleted) reasons.push('关联文档已被删除')
    if (record.cases_deleted) reasons.push('部分关联用例已被删除')
    message.error(`无法重新评审：${reasons.join('，')}`)
    return
  }

  Modal.confirm({
    title: '确认重新评审',
    content: '将使用原有的文档和用例重新发起 AI 评审，原评审结果将被覆盖。',
    icon: () => null,
    async onOk() {
      try {
        await aiApi.reReview(record.id)
        message.success('重新评审任务已提交')
        await fetchRecords()
      } catch (e: any) {
        message.error(e.response?.data?.detail || '重新评审失败')
        await fetchRecords()
      }
    },
  })
}

// ============ 表格配置 ============
const columns = [
  { title: '评审任务 ID', dataIndex: 'id', key: 'id', width: 160, ellipsis: true, resizable: true },
  { title: '任务状态', dataIndex: 'status', key: 'status', width: 110, resizable: true },
  { title: '用例集', dataIndex: 'case_set_name', key: 'case_set_name', width: 150, ellipsis: true, resizable: true },
  { title: '关联文档', key: 'document', width: 180, ellipsis: true, resizable: true },
  { title: '用例数', dataIndex: 'case_count', key: 'case_count', width: 80, resizable: true },
  { title: '评审AI模型', dataIndex: 'model_name', key: 'model_name', width: 140, ellipsis: true, resizable: true },
  { title: '提示词', dataIndex: 'prompt_name', key: 'prompt_name', width: 140, ellipsis: true, resizable: true },
  { title: '评审评分', dataIndex: 'score', key: 'score', width: 90, resizable: true },
  { title: '采纳状态', dataIndex: 'adoption_status', key: 'adoption_status', width: 100, resizable: true },
  { title: '评审时间', dataIndex: 'reviewed_at', key: 'reviewed_at', width: 165, resizable: true },
  { title: '操作', key: 'action', fixed: 'right' as const, width: 200 },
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

const statusConfig: Record<string, { color: string; icon: any; label: string }> = {
  queuing: { color: 'default', icon: ClockCircleOutlined, label: '排队中' },
  in_progress: { color: 'processing', icon: SyncOutlined, label: '进行中' },
  completed: { color: 'success', icon: CheckCircleOutlined, label: '已完成' },
  failed: { color: 'error', icon: CloseCircleOutlined, label: '失败' },
}

const adoptionConfig: Record<string, { color: string; label: string }> = {
  pending: { color: 'default', label: '未采纳' },
  adopted: { color: 'success', label: '已采纳' },
  rejected: { color: 'error', label: '未采纳' },
}

const caseSourceConfig: Record<string, { color: string; label: string }> = {
  ai_generated: { color: 'purple', label: 'AI 生成' },
  case_library: { color: 'cyan', label: '用例库' },
}

const typeConfig: Record<string, { color: string; icon: any; label: string }> = {
  pass: { color: '#52c41a', icon: CheckCircleOutlined, label: '通过' },
  warning: { color: '#faad14', icon: WarningOutlined, label: '警告' },
  error: { color: '#ff4d4f', icon: CloseCircleOutlined, label: '缺陷' },
  suggestion: { color: '#1890ff', icon: ExclamationCircleOutlined, label: '建议' },
}

function getScoreColor(score: number) {
  if (score >= 80) return '#52c41a'
  if (score >= 60) return '#faad14'
  return '#ff4d4f'
}
</script>

<template>
  <div class="review-records">
    <!-- 页面标题 -->
    <div class="page-header">
      <div class="header-title">
        <HistoryOutlined class="header-icon" />
        <div>
          <h2>评审记录</h2>
          <p class="header-desc">查看所有 AI 用例评审的历史记录、任务状态及采纳情况</p>
        </div>
      </div>
      <a-button type="primary" @click="fetchRecords">
        <ReloadOutlined /> 刷新
      </a-button>
    </div>

    <!-- 表格 -->
    <a-card :bordered="false" class="table-card">
      <a-table
        :loading="loading"
        :columns="columns"
        :data-source="records"
        row-key="id"
        size="middle"
        :scroll="{ x: 1500, y: 'calc(100vh - 320px)' }"
        :pagination="pagination"
        @change="handleTableChange"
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

        <template #bodyCell="{ column, record, text }">
          <!-- 任务 ID -->
          <template v-if="column.key === 'id'">
            <code class="task-id">{{ text }}</code>
          </template>

          <!-- 任务状态 -->
          <template v-if="column.key === 'status'">
            <a-tag :color="statusConfig[record.status]?.color || 'default'">
              <component :is="statusConfig[record.status]?.icon" :spin="record.status === 'in_progress'" />
              {{ statusConfig[record.status]?.label || record.status }}
            </a-tag>
          </template>

          <!-- 用例来源 -->
          <template v-if="column.key === 'case_source'">
            <a-tag :color="caseSourceConfig[record.case_source]?.color || 'default'">
              {{ caseSourceConfig[record.case_source]?.label || record.case_source }}
            </a-tag>
          </template>

          <!-- 关联文档 -->
          <template v-if="column.key === 'document'">
            <a-space v-if="record.document_name || record.uploaded_doc_name">
              <span>{{ record.document_name || record.uploaded_doc_name }}</span>
              <a-tooltip v-if="record.document_deleted" title="关联文档已被删除">
                <WarningOutlined style="color: #ff4d4f" />
              </a-tooltip>
            </a-space>
            <span v-else style="color: #8c8c8c">—</span>
          </template>

          <!-- 评审AI模型 -->
          <template v-if="column.key === 'model_name'">
            <span>{{ record.model_name || '—' }}</span>
          </template>

          <!-- 评审评分 -->
          <template v-if="column.key === 'score'">
            <span
              v-if="record.status === 'completed'"
              :style="{ color: getScoreColor(record.score), fontWeight: 600, fontSize: '16px' }"
            >
              {{ record.score }}
            </span>
            <span v-else style="color: #8c8c8c">—</span>
          </template>

          <!-- 采纳状态 -->
          <template v-if="column.key === 'adoption_status'">
            <a-tag
              v-if="record.status === 'completed'"
              :color="adoptionConfig[record.adoption_status]?.color || 'default'"
            >
              {{ adoptionConfig[record.adoption_status]?.label || record.adoption_status }}
            </a-tag>
            <span v-else style="color: #8c8c8c">—</span>
          </template>

          <!-- 评审时间 -->
          <template v-if="column.key === 'reviewed_at'">
            {{ record.reviewed_at ? dayjs(record.reviewed_at).format('YYYY-MM-DD HH:mm:ss') : '—' }}
          </template>

          <!-- 操作 -->
          <template v-if="column.key === 'action'">
            <a-space size="small">
              <a-tooltip title="查看详情">
                <a-button type="link" size="small" @click="handleViewDetail(record)">
                  <EyeOutlined />
                </a-button>
              </a-tooltip>
              <a-tooltip title="标记已采纳">
                <a-button
                  type="link"
                  size="small"
                  :disabled="record.status !== 'completed' || record.adoption_status === 'adopted'"
                  @click="handleAdopt(record)"
                >
                  <CheckCircleOutlined style="color: #52c41a" />
                </a-button>
              </a-tooltip>
              <a-tooltip title="标记未采纳">
                <a-button
                  type="link"
                  size="small"
                  :disabled="record.status !== 'completed' || record.adoption_status === 'rejected'"
                  @click="handleReject(record)"
                >
                  <CloseCircleOutlined style="color: #ff4d4f" />
                </a-button>
              </a-tooltip>
              <a-tooltip :title="record.document_deleted || record.cases_deleted ? '文档或用例已删除，无法重新评审' : '重新评审'">
                <a-button
                  type="link"
                  size="small"
                  :disabled="record.status !== 'completed' || record.document_deleted || record.cases_deleted"
                  @click="handleReReview(record)"
                >
                  <ReloadOutlined />
                </a-button>
              </a-tooltip>
            </a-space>
          </template>
        </template>
      </a-table>
    </a-card>

    <!-- 详情抽屉 -->
    <a-drawer
      v-model:open="detailVisible"
      title="评审详情"
      width="600"
      placement="right"
    >
      <a-spin :spinning="detailLoading">
        <template v-if="detailRecord">
          <a-descriptions :column="1" bordered size="small">
            <a-descriptions-item label="评审 ID">{{ detailRecord.id }}</a-descriptions-item>
            <a-descriptions-item label="任务状态">
              <a-tag :color="statusConfig[detailRecord.status]?.color">
                {{ statusConfig[detailRecord.status]?.label || detailRecord.status }}
              </a-tag>
            </a-descriptions-item>
            <a-descriptions-item label="用例集">{{ detailRecord.case_set_name || '—' }}</a-descriptions-item>
            <a-descriptions-item label="用例来源">
              <a-tag :color="caseSourceConfig[detailRecord.case_source]?.color">
                {{ caseSourceConfig[detailRecord.case_source]?.label }}
              </a-tag>
            </a-descriptions-item>
            <a-descriptions-item label="关联文档">
              {{ detailRecord.document_name || detailRecord.uploaded_doc_name || '—' }}
              <WarningOutlined v-if="detailRecord.document_deleted" style="color: #ff4d4f; margin-left: 4px" />
            </a-descriptions-item>
            <a-descriptions-item label="用例数">{{ detailRecord.case_count }}</a-descriptions-item>
            <a-descriptions-item label="评审AI模型">{{ detailRecord.model_name || '—' }}</a-descriptions-item>
            <a-descriptions-item label="提示词">{{ detailRecord.prompt_name || '系统默认' }}</a-descriptions-item>
            <a-descriptions-item v-if="detailRecord.status === 'completed'" label="评审评分">
              <span :style="{ color: getScoreColor(detailRecord.score), fontWeight: 600, fontSize: '18px' }">
                {{ detailRecord.score }}
              </span>
            </a-descriptions-item>
            <a-descriptions-item v-if="detailRecord.status === 'completed'" label="采纳状态">
              <a-tag :color="adoptionConfig[detailRecord.adoption_status]?.color">
                {{ adoptionConfig[detailRecord.adoption_status]?.label }}
              </a-tag>
            </a-descriptions-item>
            <a-descriptions-item v-if="detailRecord.error_message" label="错误信息">
              <span style="color: #ff4d4f">{{ detailRecord.error_message }}</span>
            </a-descriptions-item>
            <a-descriptions-item label="评审时间">
              {{ detailRecord.reviewed_at ? dayjs(detailRecord.reviewed_at).format('YYYY-MM-DD HH:mm:ss') : '—' }}
            </a-descriptions-item>
          </a-descriptions>

          <!-- 评审总结（仅已完成） -->
          <template v-if="detailRecord.status === 'completed'">
            <div class="detail-section" style="margin-top: 16px">
              <h4>💡 评审总结</h4>
              <div class="detail-summary">{{ detailRecord.summary }}</div>
            </div>

            <div class="detail-section" style="margin-top: 16px">
              <h4>📋 评审明细</h4>
              <div class="detail-items">
                <div
                  v-for="(item, idx) in (detailRecord.review_items || [])"
                  :key="idx"
                  class="detail-item"
                >
                  <div class="detail-item-header">
                    <a-tag :color="typeConfig[item.category]?.color || '#999'" size="small">
                      {{ typeConfig[item.category]?.label || item.category }}
                    </a-tag>
                    <strong>{{ item.title }}</strong>
                  </div>
                  <p>{{ item.description || item.content }}</p>
                </div>
              </div>
            </div>
          </template>
        </template>
      </a-spin>
    </a-drawer>
  </div>
</template>

<style lang="less" scoped>
.review-records {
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
        color: #fa8c16;
        background: rgba(250, 140, 22, 0.1);
        padding: 10px;
        border-radius: 10px;
      }
      h2 { margin: 0; font-size: 20px; font-weight: 600; }
      .header-desc { margin: 2px 0 0; color: #8c8c8c; font-size: 13px; }
    }
  }

  .table-card {
    flex: 1;
    min-height: 0;
    border-radius: 8px;
    overflow: hidden;
  }

  .task-id {
    font-size: 12px;
    background: rgba(255, 255, 255, 0.06);
    padding: 2px 6px;
    border-radius: 4px;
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

.detail-section {
  h4 { margin: 0 0 8px; color: #1890ff; }

  .detail-summary {
    background: rgba(24, 144, 255, 0.06);
    border: 1px solid rgba(24, 144, 255, 0.15);
    border-radius: 8px;
    padding: 12px;
    line-height: 1.8;
    font-size: 14px;
  }

  .detail-items {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .detail-item {
    border: 1px solid rgba(255, 255, 255, 0.06);
    border-radius: 6px;
    padding: 10px;

    .detail-item-header {
      display: flex;
      align-items: center;
      gap: 8px;
      margin-bottom: 4px;
    }

    p {
      margin: 0;
      font-size: 13px;
      line-height: 1.6;
      color: rgba(255, 255, 255, 0.7);
    }
  }
}
</style>
