<script setup lang="ts">
/**
 * 轮次内嵌 Claude 控盘条：
 * - 实时展示绑定的 Claude 会话状态、待审批工具、已拦截的旧代次僵尸回包计数
 * - 会话 Owner 可直接放行/拒绝审批；协作者显示只读状态与提醒
 * - 一键「⛔ 强停并解锁」调用 /tm/suites/{id}/ai-stop（代次递增 + 中断 Run + 释放统一物理真机锁）
 * - 支持内联追发纠偏指令（Steer）与打开完整会话台
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  RobotOutlined,
  StopOutlined,
  SendOutlined,
  ExportOutlined,
  CheckOutlined,
  CloseOutlined,
  ReloadOutlined,
} from '@ant-design/icons-vue'
import { aiPlatformApi } from '@/modules/ai-platform/api/aiPlatformApi'
import { tmSuiteApi } from '@/api/testManagementApi'
import { useUserStore } from '@/stores/user'

const props = defineProps<{
  suiteId: string
  sessionId?: string | null
  dispatchGeneration?: number
  staleIgnoredCount?: number
  lockedDevice?: Record<string, any> | null
  aiProgress?: {
    queued?: number
    running?: number
    done?: number
    unrunnable?: number
    error?: number
    total_dispatched?: number
  } | null
}>()

const emit = defineEmits<{
  (e: 'stopped'): void
  (e: 'updated'): void
}>()

const router = useRouter()
const userStore = useUserStore()

const loading = ref(false)
const stopping = ref(false)
const steering = ref(false)
const steerPrompt = ref('')
const sessionDetail = ref<any>(null)
const pendingApprovals = ref<any[]>([])
let timer: number | null = null
let lastSessionStatus = ''

const isOwner = computed(() => {
  if (!sessionDetail.value) return false
  if (userStore.userInfo?.is_superuser) return true
  return String(sessionDetail.value.owner_id || '') === String(userStore.userInfo?.id || '')
})

const statusMeta = computed(() => {
  const st = sessionDetail.value?.status || 'idle'
  if (st === 'running') return { color: 'processing', text: 'AI 执行中' }
  if (st === 'waiting_approval') return { color: 'warning', text: '等待工具审批' }
  if (st === 'error') return { color: 'error', text: '会话异常' }
  return { color: 'default', text: '空闲待命' }
})

async function pollStatus(isAutoPoll = false) {
  if (!props.sessionId) {
    sessionDetail.value = null
    pendingApprovals.value = []
    return
  }
  loading.value = true
  try {
    const [sessionsRes, apprsRes]: any[] = await Promise.all([
      aiPlatformApi.listClaudeSessions(true).catch(() => []),
      aiPlatformApi.listClaudeApprovals({ session_id: props.sessionId, status: 'pending' }).catch(() => []),
    ])
    const sList = Array.isArray(sessionsRes) ? sessionsRes : (sessionsRes?.items || [])
    const found = sList.find((s: any) => String(s.id) === String(props.sessionId)) || null
    sessionDetail.value = found
    pendingApprovals.value = Array.isArray(apprsRes) ? apprsRes : (apprsRes?.items || [])

    const curSt = String(found?.status || 'idle')
    const wasActive = lastSessionStatus === 'running' || lastSessionStatus === 'waiting_approval'
    const isActive = curSt === 'running' || curSt === 'waiting_approval'
    lastSessionStatus = curSt
    // 运行中每次自动轮询或刚从运行态收敛为空闲态时，主动通知工作台无感刷新用例结果与统计进度
    if (isAutoPoll && (isActive || wasActive || (props.aiProgress?.queued || 0) > 0)) {
      emit('updated')
    }
  } finally {
    loading.value = false
  }
}

async function handleDecide(approvalId: string, decision: 'allow' | 'deny') {
  try {
    await aiPlatformApi.decideClaudeApproval(approvalId, { decision })
    message.success(decision === 'allow' ? '已放行工具调用' : '已拒绝该工具调用')
    await pollStatus()
    emit('updated')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '审批操作失败')
  }
}

async function handleSteer() {
  if (!props.sessionId || !steerPrompt.value.trim()) return
  steering.value = true
  try {
    await aiPlatformApi.sendClaudePrompt(props.sessionId, steerPrompt.value.trim())
    message.success('已向 Claude 发送纠偏指令')
    steerPrompt.value = ''
    await pollStatus()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '发送指令失败')
  } finally {
    steering.value = false
  }
}

function handleForceStop() {
  Modal.confirm({
    title: '确认强制停止本轮 Claude AI 执行？',
    content: '系统将原子递增派发代次（拦截迟到的旧回包）、中断运行中的 Claude 任务、释放当前锁定的实体设备，并将尚未跑完的用例标为“中断未跑”。',
    okText: '确认强停并解锁',
    okType: 'danger',
    cancelText: '取消',
    onOk: async () => {
      stopping.value = true
      try {
        const res = await tmSuiteApi.stopClaudeDispatch(props.suiteId)
        message.success(
          `已强制停止（代次 #${res.ai_dispatch_generation}，停止 ${res.stopped_cases} 条${res.unlocked_device ? '，已释放真机锁' : ''}）`
        )
        await pollStatus()
        emit('stopped')
      } catch (e: any) {
        message.error(e?.response?.data?.detail || '强制停止失败')
      } finally {
        stopping.value = false
      }
    },
  })
}

function openFullSession() {
  if (!props.sessionId) return
  router.push({ path: '/ai/claude', query: { sessionId: props.sessionId } })
}

watch(
  () => props.sessionId,
  () => {
    pollStatus()
  }
)

let pollTick = 0

onMounted(() => {
  pollStatus(false)
  timer = window.setInterval(() => {
    if (!props.sessionId || loading.value) return
    pollTick += 1
    const st = sessionDetail.value?.status
    if (st === 'running' || st === 'waiting_approval' || (props.aiProgress?.queued || 0) > 0) {
      pollStatus(true)
    } else if (pollTick % 2 === 0) {
      // idle/未知状态下按较低频（10s）轮询，避免新派发会话错过状态切换
      pollStatus(true)
    }
  }, 5000)
})

onBeforeUnmount(() => {
  if (timer) window.clearInterval(timer)
})
</script>

<template>
  <div v-if="sessionId" class="claude-ctrl-bar">
    <div class="ctrl-top">
      <div class="ctrl-left">
        <RobotOutlined class="bot-icon" />
        <span class="ctrl-title">Claude AI 执行控盘</span>
        <a-badge :status="statusMeta.color as any" :text="statusMeta.text" />
        <a-tag color="blue">代次 #{{ dispatchGeneration || 0 }}</a-tag>
        <a-tag v-if="(aiProgress?.total_dispatched || 0) > 0" color="cyan">
          AI 已回报 {{ (aiProgress?.done || 0) + (aiProgress?.unrunnable || 0) }}/{{ aiProgress?.total_dispatched }}
          <span v-if="(aiProgress?.queued || 0) > 0"> · 待执行 {{ aiProgress?.queued }}</span>
          <span v-if="(aiProgress?.error || 0) > 0"> · 异常 {{ aiProgress?.error }}</span>
        </a-tag>
        <a-tag v-if="lockedDevice?.alias" color="purple">
          🔒 {{ lockedDevice.alias }} ({{ lockedDevice.platform }})
        </a-tag>
        <a-tag v-if="(staleIgnoredCount || 0) > 0" color="orange">
          已拦截旧回包 {{ staleIgnoredCount }} 次
        </a-tag>
      </div>

      <div class="ctrl-actions">
        <a-input
          v-model:value="steerPrompt"
          size="small"
          placeholder="向当前执行会话追加纠偏指令..."
          style="width: 240px"
          @pressEnter="handleSteer"
        />
        <a-button size="small" :loading="steering" @click="handleSteer">
          <SendOutlined /> 纠偏
        </a-button>
        <a-button size="small" :loading="loading" @click="() => { pollStatus(false); emit('updated') }">
          <ReloadOutlined />
        </a-button>
        <a-button size="small" @click="openFullSession">
          <ExportOutlined /> 完整会话
        </a-button>
        <a-button size="small" danger :loading="stopping" @click="handleForceStop">
          <StopOutlined /> 强停并解锁
        </a-button>
      </div>
    </div>

    <div v-if="pendingApprovals.length > 0" class="approval-strip">
      <div v-for="ap in pendingApprovals.slice(0, 2)" :key="ap.id" class="approval-row">
        <span class="ap-text">
          ⏸ 待审批工具 <code>{{ ap.tool_name }}</code>
          <span class="ap-preview">{{ JSON.stringify(ap.tool_input || {}).slice(0, 120) }}</span>
        </span>
        <div v-if="isOwner" class="ap-btns">
          <a-button size="small" type="primary" @click="handleDecide(ap.id, 'allow')">
            <CheckOutlined /> 放行
          </a-button>
          <a-button size="small" danger @click="handleDecide(ap.id, 'deny')">
            <CloseOutlined /> 拒绝
          </a-button>
        </div>
        <a-tag v-else color="warning">仅会话 Owner 可审批（请提醒发起人处理）</a-tag>
      </div>
    </div>
  </div>
</template>

<style scoped>
.claude-ctrl-bar {
  padding: 10px 14px;
  border-radius: 8px;
  background: linear-gradient(90deg, rgba(114, 46, 209, 0.12), rgba(22, 119, 255, 0.08));
  border: 1px solid rgba(114, 46, 209, 0.35);
}
.ctrl-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
}
.ctrl-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.bot-icon {
  font-size: 16px;
  color: #b37feb;
}
.ctrl-title {
  font-weight: 600;
}
.ctrl-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.approval-strip {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed rgba(210, 153, 34, 0.35);
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.approval-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  font-size: 12.5px;
}
.ap-preview {
  margin-left: 8px;
  opacity: 0.7;
  font-family: monospace;
}
.ap-btns {
  display: flex;
  gap: 6px;
  flex-shrink: 0;
}
</style>
