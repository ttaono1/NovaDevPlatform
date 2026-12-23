<script setup lang="ts">
/**
 * Claude 会话统一顶部提醒条（对标 ai-work ClaudeAttentionBar）
 * 同一时刻只显示 1 条最高优先级提醒：未确认 unknown 异常 > 断连/异常 > 待审批 > 队列等待 > 会话已归档
 */
import { computed } from 'vue'

const props = withDefaults(
  defineProps<{
    pendingCount: number
    hasUnknownOrError: boolean
    hasUnresolvedUnknown?: boolean
    queuedCount: number
    closed: boolean
    resolvingUnknown?: boolean
  }>(),
  {
    pendingCount: 0,
    hasUnknownOrError: false,
    hasUnresolvedUnknown: false,
    queuedCount: 0,
    closed: false,
    resolvingUnknown: false,
  }
)

const emit = defineEmits<{
  (e: 'open-approvals'): void
  (e: 'open-queue'): void
  (e: 'recover'): void
  (e: 'resolve-unknown'): void
  (e: 'reconcile'): void
  (e: 'create'): void
}>()

type Kind = 'unknown' | 'error' | 'approvals' | 'queue' | 'closed' | 'none'

const kind = computed<Kind>(() => {
  if (props.hasUnresolvedUnknown) return 'unknown'
  if (props.hasUnknownOrError) return 'error'
  if (props.pendingCount > 0) return 'approvals'
  if (props.queuedCount > 0) return 'queue'
  if (props.closed) return 'closed'
  return 'none'
})

const icon = computed(() => {
  if (kind.value === 'unknown' || kind.value === 'error') return '⚠'
  if (kind.value === 'approvals') return '⏸'
  if (kind.value === 'queue') return '⏳'
  return '·'
})

const text = computed(() => {
  if (kind.value === 'unknown') {
    return '上一轮因服务重启或进程失联处于 unknown 态，已暂停自动消费后续队列防误执行'
  }
  if (kind.value === 'error') return '会话状态异常或执行机断连，建议先执行权威状态对账或重启恢复'
  if (kind.value === 'approvals') return `${props.pendingCount} 项工具调用等待你的审批决定`
  if (kind.value === 'queue') return `当前队列还有 ${props.queuedCount} 条待执行指令`
  if (kind.value === 'closed') return '该会话已归档结束，仅支持查看历史记录'
  return ''
})

const actionLabel = computed(() => {
  if (kind.value === 'unknown') return props.resolvingUnknown ? '处理中...' : '确认解除异常并恢复队列'
  if (kind.value === 'error') return '重启恢复'
  if (kind.value === 'approvals') return '立即审批'
  if (kind.value === 'queue') return '查看队列'
  if (kind.value === 'closed') return '新建会话'
  return ''
})

function onAction() {
  if (kind.value === 'unknown') emit('resolve-unknown')
  else if (kind.value === 'error') emit('recover')
  else if (kind.value === 'approvals') emit('open-approvals')
  else if (kind.value === 'queue') emit('open-queue')
  else if (kind.value === 'closed') emit('create')
}
</script>

<template>
  <div v-if="kind !== 'none'" class="cc-attention-bar" :class="`kind-${kind === 'unknown' ? 'error' : kind}`">
    <div class="att-left">
      <span class="att-icon">{{ icon }}</span>
      <span class="att-text">{{ text }}</span>
    </div>
    <div class="att-actions">
      <button
        v-if="kind === 'unknown' || kind === 'error'"
        type="button"
        class="att-btn secondary"
        @click="emit('reconcile')"
      >
        状态对账
      </button>
      <button type="button" class="att-btn" :disabled="resolvingUnknown" @click="onAction">
        {{ actionLabel }}
      </button>
    </div>
  </div>
</template>

<style scoped>
.cc-attention-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 7px 14px;
  font-size: 12.5px;
  border-bottom: 1px solid rgba(48, 54, 61, 0.8);
}

.kind-error {
  background: rgba(248, 81, 73, 0.12);
  color: #ff7b72;
}

.kind-approvals {
  background: rgba(210, 153, 34, 0.14);
  color: #f0ad4e;
}

.kind-queue {
  background: rgba(56, 139, 253, 0.12);
  color: #79c0ff;
}

.kind-closed {
  background: rgba(110, 118, 129, 0.12);
  color: #8b949e;
}

.att-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.att-text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.att-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.att-btn {
  border: 1px solid currentColor;
  background: transparent;
  color: inherit;
  border-radius: 5px;
  padding: 2px 10px;
  font-size: 12px;
  cursor: pointer;
  flex-shrink: 0;
}

.att-btn.secondary {
  opacity: 0.82;
}

.att-btn:hover {
  background: rgba(255, 255, 255, 0.08);
}
</style>
