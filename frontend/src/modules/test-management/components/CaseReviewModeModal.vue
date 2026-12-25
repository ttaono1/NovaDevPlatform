<script setup lang="ts">
/**
 * 沉浸式「连续评审模式」弹窗（v2.6）
 *
 * 键盘流体验：
 * - A：评审通过并自动跳转下一条
 * - R：聚焦驳回理由框（Ctrl/Cmd+Enter 提交驳回并自动跳下一条）
 * - S：跳过当前条
 * - 退场时支持一键向用例作者合并发送 1 条汇总通知（杜绝逐条轰炸）
 */
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import { CheckOutlined, CloseOutlined, StepForwardOutlined, BellOutlined } from '@ant-design/icons-vue'
import { tmCaseApi, type TestCaseItem } from '@/api/testManagementApi'
import { sanitizeHtml } from '@/utils/safeHtml'

const props = defineProps<{
  open: boolean
  cases: TestCaseItem[]
}>()

const emit = defineEmits<{
  (e: 'update:open', val: boolean): void
  (e: 'reviewed'): void
}>()

const currentIndex = ref(0)
const rejectMode = ref(false)
const rejectComment = ref('')
const rejectInputRef = ref<any>(null)
const saving = ref(false)
const notifying = ref(false)
const approvedIds = ref<string[]>([])
const rejectedIds = ref<string[]>([])

const currentCase = computed(() => props.cases[currentIndex.value] || null)
const totalCount = computed(() => props.cases.length)
const isFinished = computed(() => totalCount.value > 0 && currentIndex.value >= totalCount.value)

watch(
  () => props.open,
  (val) => {
    if (val) {
      currentIndex.value = 0
      rejectMode.value = false
      rejectComment.value = ''
      approvedIds.value = []
      rejectedIds.value = []
      window.addEventListener('keydown', handleKeydown)
    } else {
      window.removeEventListener('keydown', handleKeydown)
    }
  }
)

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleKeydown)
})

function isEditable(el: EventTarget | null): boolean {
  if (!(el instanceof HTMLElement)) return false
  const tag = el.tagName.toUpperCase()
  return tag === 'INPUT' || tag === 'TEXTAREA' || el.isContentEditable
}

function handleKeydown(e: KeyboardEvent) {
  if (!props.open || isFinished.value || saving.value) return
  if (isEditable(e.target)) {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter' && rejectMode.value) {
      e.preventDefault()
      submitReject()
    }
    return
  }
  const key = e.key.toLowerCase()
  if (key === 'a') {
    e.preventDefault()
    submitApprove()
  } else if (key === 'r') {
    e.preventDefault()
    openRejectBox()
  } else if (key === 's') {
    e.preventDefault()
    skipCurrent()
  }
}

async function submitApprove() {
  if (!currentCase.value || saving.value) return
  saving.value = true
  try {
    await tmCaseApi.reviewSingle(currentCase.value.id, { review_status: 'approved' })
    approvedIds.value.push(currentCase.value.id)
    rejectMode.value = false
    rejectComment.value = ''
    currentIndex.value += 1
    emit('reviewed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '提交通过失败')
  } finally {
    saving.value = false
  }
}

function openRejectBox() {
  rejectMode.value = true
  nextTick(() => {
    rejectInputRef.value?.focus?.()
  })
}

async function submitReject() {
  if (!currentCase.value || saving.value) return
  const reason = rejectComment.value.trim()
  if (!reason) {
    message.warning('请填写驳回原因')
    return
  }
  saving.value = true
  try {
    await tmCaseApi.reviewSingle(currentCase.value.id, {
      review_status: 'rejected',
      review_comment: reason,
    })
    rejectedIds.value.push(currentCase.value.id)
    rejectMode.value = false
    rejectComment.value = ''
    currentIndex.value += 1
    emit('reviewed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '提交驳回失败')
  } finally {
    saving.value = false
  }
}

function skipCurrent() {
  rejectMode.value = false
  rejectComment.value = ''
  currentIndex.value += 1
}

async function handleSendSummaryAndClose() {
  if (!approvedIds.value.length && !rejectedIds.value.length) {
    emit('update:open', false)
    return
  }
  notifying.value = true
  try {
    const res = await tmCaseApi.notifyReviewSummary({
      approved_ids: approvedIds.value,
      rejected_ids: rejectedIds.value,
    })
    message.success(`评审已完成，已向 ${res.notified_authors} 位作者发送汇总通知`)
  } catch {
    message.warning('评审结果已保存，通知推送失败')
  } finally {
    notifying.value = false
    emit('update:open', false)
  }
}
</script>

<template>
  <a-modal
    :open="open"
    width="860px"
    :footer="null"
    :mask-closable="false"
    @cancel="emit('update:open', false)"
  >
    <template #title>
      <div style="display: flex; align-items: center; justify-content: space-between; padding-right: 28px">
        <span>🧐 沉浸式连续评审模式</span>
        <span style="font-size: 12px; opacity: 0.75">
          进度 {{ Math.min(currentIndex + 1, totalCount) }} / {{ totalCount }} · 已通过 {{ approvedIds.length }} · 已驳回 {{ rejectedIds.length }}
        </span>
      </div>
    </template>

    <div v-if="!totalCount" style="padding: 28px 0">
      <a-empty description="当前筛选下没有待评审用例" />
    </div>

    <div v-else-if="isFinished" style="padding: 20px 0">
      <a-result
        status="success"
        title="本轮连续评审已完成"
        :sub-title="`本次共评审 ${approvedIds.length + rejectedIds.length} 条（通过 ${approvedIds.length} 条，驳回 ${rejectedIds.length} 条）`"
      >
        <template #extra>
          <a-space>
            <a-button type="primary" :loading="notifying" @click="handleSendSummaryAndClose">
              <BellOutlined /> 发送汇总通知给作者并退出
            </a-button>
            <a-button @click="emit('update:open', false)">直接关闭</a-button>
          </a-space>
        </template>
      </a-result>
    </div>

    <div v-else-if="currentCase" class="review-body">
      <div class="review-meta">
        <a-tag color="blue">{{ currentCase.case_number }}</a-tag>
        <a-tag :color="currentCase.priority === 'P0' ? 'error' : currentCase.priority === 'P1' ? 'warning' : 'default'">
          {{ currentCase.priority }}
        </a-tag>
        <a-tag v-for="p in currentCase.platforms || ['web']" :key="p">{{ p }}</a-tag>
        <span class="meta-text">模块：{{ currentCase.module || '未分类' }}</span>
        <span class="meta-text">作者：{{ currentCase.created_by?.full_name || currentCase.created_by?.username || '-' }}</span>
      </div>

      <h3 class="review-title">{{ currentCase.title }}</h3>

      <div v-if="currentCase.precondition" class="review-block">
        <div class="block-label">前置条件</div>
        <div class="block-content">{{ currentCase.precondition }}</div>
      </div>

      <div class="review-block">
        <div class="block-label">操作步骤与预期结果</div>
        <div v-if="currentCase.steps_json && currentCase.steps_json.length" class="steps-list">
          <div v-for="s in currentCase.steps_json" :key="s.step_no" class="step-row">
            <div><b>步骤 {{ s.step_no }}：</b>{{ s.action }}</div>
            <div class="step-exp"><b>预期：</b>{{ s.expected || '-' }}</div>
          </div>
        </div>
        <div v-else class="legacy-grid">
          <div class="rich-box" v-html="sanitizeHtml(currentCase.steps || '-')" />
          <div class="rich-box" v-html="sanitizeHtml(currentCase.expected_result || '-')" />
        </div>
      </div>

      <div v-if="rejectMode" class="reject-box">
        <a-textarea
          ref="rejectInputRef"
          v-model:value="rejectComment"
          :rows="3"
          placeholder="请输入驳回原因（必填，按 Ctrl+Enter / Cmd+Enter 提交并自动跳转下一条）"
        />
        <div style="margin-top: 8px; display: flex; justify-content: flex-end; gap: 8px">
          <a-button size="small" @click="rejectMode = false">取消</a-button>
          <a-button size="small" type="primary" danger :loading="saving" @click="submitReject">
            确认驳回并下一条 (Ctrl+Enter)
          </a-button>
        </div>
      </div>

      <div class="review-footer">
        <span class="shortcut-tip">快捷键：A 通过 · R 驳回写原因 · S 跳过</span>
        <a-space>
          <a-button :disabled="saving" @click="skipCurrent"><StepForwardOutlined /> 跳过 (S)</a-button>
          <a-button danger :disabled="saving" @click="openRejectBox"><CloseOutlined /> 驳回 (R)</a-button>
          <a-button type="primary" :loading="saving" @click="submitApprove"><CheckOutlined /> 通过 (A)</a-button>
          <a-button
            v-if="approvedIds.length || rejectedIds.length"
            type="dashed"
            :loading="notifying"
            @click="handleSendSummaryAndClose"
          >
            提前结束并汇总通知
          </a-button>
        </a-space>
      </div>
    </div>
  </a-modal>
</template>

<style scoped>
.review-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.review-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.meta-text {
  font-size: 12px;
  opacity: 0.7;
  margin-left: 6px;
}
.review-title {
  margin: 0;
  font-size: 17px;
  font-weight: 600;
}
.review-block {
  padding: 10px 12px;
  border-radius: 8px;
  background: rgba(140, 140, 140, 0.08);
}
.block-label {
  font-size: 12px;
  font-weight: 600;
  opacity: 0.75;
  margin-bottom: 6px;
}
.steps-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.step-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
  padding: 8px 10px;
  border-radius: 6px;
  background: rgba(140, 140, 140, 0.08);
  font-size: 13px;
}
.step-exp {
  opacity: 0.9;
}
.legacy-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}
.rich-box {
  font-size: 13px;
  white-space: pre-wrap;
}
.reject-box {
  padding: 10px;
  border-radius: 8px;
  border: 1px solid rgba(255, 77, 79, 0.45);
  background: rgba(255, 77, 79, 0.06);
}
.review-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  padding-top: 12px;
  border-top: 1px solid rgba(140, 140, 140, 0.2);
}
.shortcut-tip {
  font-size: 12px;
  opacity: 0.65;
}
</style>
