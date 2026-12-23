<script setup lang="ts">
/**
 * 通用「一键派发给 Claude」按钮与弹窗（支持单条详情页与列表批量勾选）
 * 对接 DomainRegistry 驱动的 POST /ai-platform/claude/batch-tasks。
 */
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import { ThunderboltOutlined } from '@ant-design/icons-vue'
import { defaultAiPlatformClient, type AiPlatformClient } from '@/sdk/aiPlatformClient'
import { getDomainPreset, normalizeDomainType } from '@/components/ai/domainAiPresets'

const props = withDefaults(
  defineProps<{
    entityType: string
    entityIds: string[]
    entityTitle?: string
    buttonText?: string
    size?: 'small' | 'middle' | 'large'
    disabled?: boolean
    client?: AiPlatformClient
  }>(),
  {
    size: 'middle',
    disabled: false,
  }
)

const emit = defineEmits<{
  (e: 'dispatched', batchTask: any): void
}>()

const router = useRouter()
const apiClient = computed(() => props.client || defaultAiPlatformClient)
const canonicalType = computed(() => normalizeDomainType(props.entityType))
const domainLabel = computed(() => getDomainPreset(canonicalType.value)?.displayLabel || canonicalType.value)

const open = ref(false)
const loadingSessions = ref(false)
const submitting = ref(false)
const sessions = ref<any[]>([])

const selectedSessionId = ref<string | undefined>(undefined)
const strategy = ref<'merged' | 'per_item'>('merged')
const extraPrompt = ref('')

function extractErr(e: any, fallback: string): string {
  return e?.response?.data?.detail || e?.response?.data?.message || e?.message || fallback
}

async function openDialog() {
  if (!props.entityIds.length) {
    message.warning(`请先选择至少 1 条${domainLabel.value}`)
    return
  }
  open.value = true
  loadingSessions.value = true
  try {
    const list: any = await apiClient.value.listClaudeSessions(true)
    const arr = Array.isArray(list) ? list : []
    sessions.value = arr.filter((s: any) => s.status !== 'archived' && s.access_role !== 'view')
    if (!selectedSessionId.value && sessions.value.length) {
      selectedSessionId.value = sessions.value[0].id
    }
  } catch (e: any) {
    message.error(extractErr(e, '加载 Claude 会话列表失败'))
  } finally {
    loadingSessions.value = false
  }
}

async function handleSubmit() {
  if (!props.entityIds.length || submitting.value) return
  submitting.value = true
  try {
    const res: any = await apiClient.value.createClaudeBatchTask({
      session_id: selectedSessionId.value || null,
      entity_type: canonicalType.value,
      entity_ids: props.entityIds,
      strategy: strategy.value,
      extra_prompt: extraPrompt.value.trim(),
    })
    open.value = false
    emit('dispatched', res)
    message.success(
      `已派发 ${props.entityIds.length} 条${domainLabel.value}到 Claude 会话台，可在「批量执行」或目标会话查看实时进展`
    )
  } catch (e: any) {
    message.error(extractErr(e, '派发给 Claude 失败'))
  } finally {
    submitting.value = false
  }
}

function goClaudeWorkbench() {
  open.value = false
  const target = selectedSessionId.value ? `/ai/claude?session=${selectedSessionId.value}` : '/ai/claude'
  if (props.client) props.client.navigate(target)
  else void router.push(target)
}
</script>

<template>
  <span class="dispatch-claude-wrap">
    <a-button
      :size="size"
      :disabled="disabled || !entityIds.length"
      class="btn-dispatch-claude"
      @click="openDialog"
    >
      <ThunderboltOutlined />
      {{ buttonText || (entityIds.length > 1 ? `批量派发 Claude (${entityIds.length})` : '派发给 Claude') }}
    </a-button>

    <a-modal
      v-model:open="open"
      :title="`派发${domainLabel}给 Claude 自动分析与处理`"
      :confirm-loading="submitting"
      ok-text="立即派发执行"
      cancel-text="取消"
      :width="540"
      @ok="handleSubmit"
    >
      <a-spin :spinning="loadingSessions">
        <div class="dispatch-summary">
          即将派发 <strong>{{ entityIds.length }}</strong> 条{{ domainLabel }}
          <span v-if="entityTitle && entityIds.length === 1">（{{ entityTitle }}）</span>
        </div>

        <a-form layout="vertical" style="margin-top: 12px">
          <a-form-item label="目标 Claude 会话">
            <a-select
              v-model:value="selectedSessionId"
              allow-clear
              show-search
              option-filter-prop="label"
              placeholder="留空则自动选择最近活跃会话"
              :options="
                sessions.map((s: any) => ({
                  value: s.id,
                  label: `${s.title || '未命名会话'} (${s.work_dir || '-'})`,
                }))
              "
            />
            <div v-if="!sessions.length && !loadingSessions" class="empty-sess-tip">
              尚未创建 Claude 会话，请先
              <a @click="goClaudeWorkbench">前往 Claude 会话台创建一个会话</a>
            </div>
          </a-form-item>

          <a-form-item v-if="entityIds.length > 1" label="批量执行策略">
            <a-radio-group v-model:value="strategy">
              <a-radio value="merged">合并为 1 轮统一排查（推荐，上下文共享）</a-radio>
              <a-radio value="per_item">逐条串行执行（每条独立产出结论）</a-radio>
            </a-radio-group>
          </a-form-item>

          <a-form-item label="补充要求（可选）">
            <a-textarea
              v-model:value="extraPrompt"
              :rows="3"
              placeholder="例如：只定位根因并给出修复方案，不要直接 commit；排查完成后补充回归测试建议"
            />
          </a-form-item>
        </a-form>
      </a-spin>
    </a-modal>
  </span>
</template>

<style scoped>
.btn-dispatch-claude {
  border-color: rgba(46, 160, 143, 0.55);
  color: #2ea08f;
}

.btn-dispatch-claude:hover:not(:disabled) {
  border-color: #2ea08f;
  color: #36b5a2;
}

.dispatch-summary {
  padding: 8px 12px;
  border-radius: 6px;
  background: rgba(46, 160, 143, 0.1);
  border: 1px solid rgba(46, 160, 143, 0.3);
  font-size: 13px;
}

.empty-sess-tip {
  margin-top: 6px;
  font-size: 12px;
  color: #faad14;
}
</style>
