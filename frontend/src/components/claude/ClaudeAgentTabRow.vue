<script setup lang="ts">
/**
 * 主对话时间线中的「子 Agent / 后台任务」紧凑跳转行（对标 ai-work ClaudeAgentTabRow）
 * 点击直接切换到顶部对应子 Agent Tab 查看完整输出，避免主时间线刷屏。
 */
import { computed } from 'vue'

export interface ClaudeSubagentTaskItem {
  id: string
  task_kind?: string
  name: string
  description?: string
  status?: string
  exit_code?: number | null
  output?: string
  steps?: any[]
}

const props = defineProps<{
  task: ClaudeSubagentTaskItem
}>()

const emit = defineEmits<{
  (e: 'select', taskId: string): void
}>()

const kindLabel = computed(() => {
  const k = String(props.task.task_kind || 'subagent').toLowerCase()
  if (k === 'shell' || k === 'bash') return 'Shell'
  if (k === 'subagent') return '子 Agent'
  return k
})

const statusClass = computed(() => {
  const st = String(props.task.status || '').toLowerCase()
  if (st === 'failed' || st === 'error') return 'is-failed'
  if (st === 'running' || st === 'pending') return 'is-running'
  return 'is-done'
})

const statusLabel = computed(() => {
  const st = String(props.task.status || '').toLowerCase()
  if (st === 'running') return '运行中'
  if (st === 'completed' || st === 'done') return '已完成'
  if (st === 'failed' || st === 'error') return '失败'
  if (st === 'stopped' || st === 'killed') return '已停止'
  return st || '已完成'
})
</script>

<template>
  <button
    type="button"
    class="agent-tab-row"
    :title="task.description || '点击切换到对应子任务 Tab'"
    @click="emit('select', task.id)"
  >
    <span class="dot" :class="statusClass" />
    <span class="kind-pill">{{ kindLabel }}</span>
    <span class="task-name">{{ task.name }}</span>
    <span v-if="task.description" class="task-desc">{{ task.description }}</span>
    <span class="spacer" />
    <span v-if="task.exit_code !== undefined && task.exit_code !== null" class="exit-code">
      退出码 {{ task.exit_code }}
    </span>
    <span class="status-text" :class="statusClass">{{ statusLabel }}</span>
    <span class="open-hint">查看 →</span>
  </button>
</template>

<style scoped>
.agent-tab-row {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  margin: 6px 0;
  padding: 6px 10px;
  border-radius: 7px;
  border: 1px dashed rgba(88, 166, 255, 0.35);
  background: rgba(22, 27, 34, 0.8);
  color: #c9d1d9;
  font-size: 12px;
  cursor: pointer;
  text-align: left;
  transition: border-color 0.15s, background 0.15s;
}

.agent-tab-row:hover {
  border-color: #58a6ff;
  background: rgba(56, 139, 253, 0.1);
}

.dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
  background: #52c41a;
}

.dot.is-running {
  background: #58a6ff;
  box-shadow: 0 0 6px #58a6ff;
}

.dot.is-failed {
  background: #f85149;
}

.kind-pill {
  padding: 1px 6px;
  border-radius: 4px;
  background: rgba(110, 118, 129, 0.28);
  color: #c9d1d9;
  font-size: 11px;
  flex-shrink: 0;
}

.task-name {
  font-weight: 600;
  color: #e6edf3;
  flex-shrink: 0;
}

.task-desc {
  color: #8b949e;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  min-width: 0;
}

.spacer {
  flex: 1;
}

.exit-code {
  color: #8b949e;
  font-size: 11px;
  flex-shrink: 0;
}

.status-text {
  font-size: 11.5px;
  flex-shrink: 0;
  color: #52c41a;
}

.status-text.is-running {
  color: #58a6ff;
}

.status-text.is-failed {
  color: #f85149;
}

.open-hint {
  color: #58a6ff;
  font-size: 11.5px;
  flex-shrink: 0;
}
</style>
