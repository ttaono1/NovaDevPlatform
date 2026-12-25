<script setup lang="ts">
/**
 * Claude 会话流内的「已生成草稿」确认入口卡（参考 ai-work 底部确认卡体验）
 * - 自动回查 /ai-platform/assistant/intents/:id 真实状态（防止刷新后显示过期的“待确认”）
 * - 点击「打开确认页」弹出完整的 DraftItemPanel 核对与编辑弹窗（支持在线改字段/补附件/Markdown 预览/采纳/跳过）
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import { FileTextOutlined, ExportOutlined } from '@ant-design/icons-vue'
import { aiPlatformApi } from '@/modules/ai-platform/api/aiPlatformApi'
import DraftItemPanel from '@/components/ai/DraftItemPanel.vue'

export interface ClaudeDraftSnapshot {
  intent_id: string
  intent_type: string
  title: string
  diff_preview?: Record<string, any>
  status?: string
  draft_url?: string
  message?: string
}

const props = defineProps<{
  draft: ClaudeDraftSnapshot
}>()

const router = useRouter()
const liveIntent = ref<any>(null)
const loadingDetail = ref(false)
const acting = ref(false)
const modalOpen = ref(false)

const INTENT_TYPE_LABELS: Record<string, string> = {
  create_defect: '新建缺陷',
  transition_defect: '缺陷状态流转',
  trigger_test_plan: '触发测试计划',
  dispatch_claude_batch: '派发 Claude 批量执行',
  propose_scope_memory: '新增项目记忆',
}

const STATUS_LABELS: Record<string, string> = {
  pending: '待确认',
  executed: '已导入',
  cancelled: '已跳过',
  failed: '执行失败',
}

const mergedIntent = computed<any>(() => {
  if (liveIntent.value) return liveIntent.value
  return {
    id: props.draft.intent_id,
    intent_type: props.draft.intent_type,
    title: props.draft.title,
    diff_preview: props.draft.diff_preview || {},
    action_payload: props.draft.diff_preview || {},
    status: props.draft.status || 'pending',
    executed_result: {},
  }
})

const currentStatus = computed<string>(() => mergedIntent.value.status || 'pending')
const isPending = computed(() => currentStatus.value === 'pending')
const isExecuted = computed(() => currentStatus.value === 'executed')
const isCancelled = computed(() => currentStatus.value === 'cancelled')

const intentType = computed<string>(() => mergedIntent.value.intent_type || '')
const typeLabel = computed<string>(() => INTENT_TYPE_LABELS[intentType.value] || '待确认草稿')

const displayTitle = computed<string>(() => {
  const p = preview.value
  const raw = String(p.title || mergedIntent.value.title || '').trim()
  return raw || '待确认操作'
})

const statusLabel = computed<string>(() => {
  if (currentStatus.value === 'executed' && intentType.value !== 'create_defect') return '已执行'
  return STATUS_LABELS[currentStatus.value] || currentStatus.value
})

const preview = computed<Record<string, any>>(() => {
  const ap = mergedIntent.value.action_payload && typeof mergedIntent.value.action_payload === 'object' ? mergedIntent.value.action_payload : {}
  const dp = mergedIntent.value.diff_preview && typeof mergedIntent.value.diff_preview === 'object' ? mergedIntent.value.diff_preview : {}
  return { ...dp, ...ap }
})

const defectAttachments = computed<string[]>(() => {
  const raw = preview.value.attachments
  return Array.isArray(raw) ? raw.filter((x) => typeof x === 'string' && x.trim()) : []
})

const executedDefectId = computed<string>(() => String(mergedIntent.value?.executed_result?.defect_id || ''))
const executedDefectNum = computed<string>(() => String(mergedIntent.value?.executed_result?.defect_num || ''))

const headerPrefix = computed<string>(() => {
  if (isExecuted.value) return '草稿已落库'
  if (isCancelled.value) return '草稿已跳过'
  return '已生成草稿'
})

const metaSummary = computed<string>(() => {
  const parts: string[] = [typeLabel.value]
  if (intentType.value === 'create_defect') {
    if (preview.value.project_name) parts.push(`项目：${preview.value.project_name}`)
    if (preview.value.severity) parts.push(`严重度：${preview.value.severity}`)
    if (defectAttachments.value.length) parts.push(`附件 ${defectAttachments.value.length} 个`)
  }
  return parts.join(' · ')
})

const descriptionSnippet = computed<string>(() => {
  if (intentType.value === 'create_defect') {
    return String(preview.value.description || '').trim()
  }
  if (intentType.value === 'transition_defect') {
    const oldSt = preview.value.old_status || '-'
    const newSt = preview.value.new_status || preview.value.target_status || '-'
    const cmt = preview.value.comment ? ` · ${preview.value.comment}` : ''
    return `状态变更：${oldSt} → ${newSt}${cmt}`
  }
  if (intentType.value === 'propose_scope_memory') {
    return String(preview.value.content || '').trim()
  }
  return ''
})

function extractErr(e: any, fallback: string): string {
  return e?.response?.data?.detail || e?.response?.data?.message || e?.message || fallback
}

async function fetchDetail() {
  if (!props.draft.intent_id) return
  loadingDetail.value = true
  try {
    const res: any = await aiPlatformApi.getIntent(props.draft.intent_id)
    if (res && typeof res === 'object') liveIntent.value = res
  } catch {
    // 静默回退工具快照
  } finally {
    loadingDetail.value = false
  }
}

async function openConfirmModal() {
  modalOpen.value = true
  await fetchDetail()
}

async function handleQuickSkip() {
  if (!props.draft.intent_id || acting.value) return
  acting.value = true
  try {
    await aiPlatformApi.cancelIntent(props.draft.intent_id)
    message.success('已跳过该草稿')
    await fetchDetail()
  } catch (e: any) {
    message.error(extractErr(e, '跳过草稿失败'))
  } finally {
    acting.value = false
  }
}

function onPanelUpdated(updated: any) {
  liveIntent.value = updated
}

function onPanelConfirmed(updated: any) {
  liveIntent.value = updated
  void fetchDetail()
}

function onPanelCancelled(updated: any) {
  liveIntent.value = updated
  modalOpen.value = false
}

function goApprovalsPage() {
  modalOpen.value = false
  void router.push({ path: '/ai/approvals', query: { intent_id: props.draft.intent_id } })
}

function goDefectDetail() {
  if (!executedDefectId.value) return
  modalOpen.value = false
  void router.push(`/defects/${executedDefectId.value}`)
}

onMounted(() => {
  void fetchDetail()
})

watch(
  () => props.draft.intent_id,
  () => {
    liveIntent.value = null
    void fetchDetail()
  }
)
</script>

<template>
  <div
    class="claude-draft-card"
    :class="{
      'is-pending': isPending,
      'is-executed': isExecuted,
      'is-cancelled': isCancelled,
    }"
  >
    <div class="draft-row">
      <div class="draft-main">
        <div class="draft-title">
          <FileTextOutlined class="draft-icon" />
          <span>{{ headerPrefix }}：{{ displayTitle }}</span>
        </div>
        <div class="draft-meta">
          <span>{{ metaSummary }}</span>
          <span class="dot">·</span>
          <span class="draft-status" :class="`st-${currentStatus}`">{{ statusLabel }}</span>
          <template v-if="isExecuted && executedDefectNum">
            <span class="dot">·</span>
            <a class="defect-link" @click="goDefectDetail">{{ executedDefectNum }}</a>
          </template>
        </div>
      </div>

      <div class="draft-actions">
        <template v-if="isPending">
          <a-popconfirm title="确定跳过该草稿？" ok-text="跳过" cancel-text="取消" @confirm="handleQuickSkip">
            <a-button size="small" :loading="acting">跳过</a-button>
          </a-popconfirm>
          <a-button size="small" type="primary" class="btn-confirm-open" @click="openConfirmModal">
            打开确认页
          </a-button>
        </template>
        <template v-else-if="isExecuted && executedDefectId">
          <a-button size="small" type="primary" ghost @click="goDefectDetail">
            查看缺陷 <ExportOutlined />
          </a-button>
        </template>
        <template v-else>
          <a-button size="small" @click="openConfirmModal">查看草稿</a-button>
        </template>
      </div>
    </div>

    <div v-if="descriptionSnippet" class="draft-desc-preview">
      <span class="desc-label">描述：</span>{{ descriptionSnippet }}
    </div>

    <a-modal
      v-model:open="modalOpen"
      :title="isPending ? '核对与编辑草稿' : '草稿详情'"
      :width="820"
      wrap-class-name="dark-draft-modal"
      :footer="null"
      :destroy-on-close="false"
    >
      <a-spin :spinning="loadingDetail">
        <DraftItemPanel
          :intent="mergedIntent"
          @updated="onPanelUpdated"
          @confirmed="onPanelConfirmed"
          @cancelled="onPanelCancelled"
        />
        <div class="modal-bottom-nav">
          <span class="modal-tip">提示：AI 生成的字段若不准确，可直接在上方点击「编辑」修正后再采纳落库。</span>
          <a-space>
            <a-button size="small" @click="goApprovalsPage">在草稿箱中打开 <ExportOutlined /></a-button>
            <a-button size="small" @click="modalOpen = false">关闭</a-button>
          </a-space>
        </div>
      </a-spin>
    </a-modal>
  </div>
</template>

<style scoped>
.claude-draft-card {
  margin-top: 10px;
  padding: 12px 14px;
  border-radius: 10px;
  border: 1px solid rgba(46, 160, 143, 0.42);
  background: rgba(22, 30, 38, 0.92);
}

.claude-draft-card.is-executed {
  border-color: rgba(82, 196, 26, 0.42);
}

.claude-draft-card.is-cancelled {
  border-color: rgba(139, 148, 158, 0.35);
  opacity: 0.78;
}

.draft-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.draft-main {
  min-width: 0;
  flex: 1;
}

.draft-title {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 13.5px;
  font-weight: 600;
  color: #e6edf3;
  word-break: break-word;
}

.draft-icon {
  color: #2ea08f;
  flex-shrink: 0;
}

.draft-meta {
  margin-top: 4px;
  font-size: 12px;
  color: #8b949e;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
}

.dot {
  opacity: 0.6;
}

.draft-status.st-pending {
  color: #f0ad4e;
  font-weight: 500;
}

.draft-status.st-executed {
  color: #52c41a;
  font-weight: 500;
}

.draft-status.st-cancelled {
  color: #8b949e;
}

.draft-status.st-failed {
  color: #ff4d4f;
}

.draft-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.btn-confirm-open {
  background: #2ea08f;
  border-color: #2ea08f;
}

.btn-confirm-open:hover {
  background: #36b5a2;
  border-color: #36b5a2;
}

.draft-desc-preview {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed rgba(139, 148, 158, 0.25);
  font-size: 12.5px;
  line-height: 1.5;
  color: #c9d1d9;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  white-space: pre-wrap;
}

.desc-label {
  color: #8b949e;
}

.defect-link {
  color: #58a6ff;
  cursor: pointer;
  text-decoration: underline;
}

.modal-bottom-nav {
  margin-top: 14px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.modal-tip {
  font-size: 12px;
  color: #8b949e;
}
</style>
