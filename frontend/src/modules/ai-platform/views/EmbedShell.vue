<script setup lang="ts">
/**
 * 跨平台标准化纯净嵌入壳（`/embed/ai/:mode`）
 *
 * 支持模式：
 * - `entity-panel`：内嵌实体 AI 分析面板（EntityAiPanel）
 * - `drafts`：统一草稿箱与三层审批中心（ApprovalsAndBatch）
 * - `claude`：Claude 会话台（ClaudeWorkbench）
 * - `assistant`：智能助手（AssistantWorkbench）
 *
 * 安全契约（protocol: 'novadev-ai/v1'）：
 * - 严格校验 `event.origin` 白名单（来自服务端 /embed/config + 同源 window.location.origin）
 * - 严禁使用 targetOrigin = '*' 发送任何 postMessage
 * - auth_token 仅驻留内存里的独立 AiPlatformClient，绝不污染宿主 localStorage，401 不跳转 /login
 */
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { createAiPlatformClient } from '@/sdk/aiPlatformClient'
import EntityAiPanel from '@/components/ai/EntityAiPanel.vue'
import ApprovalsAndBatch from '@/modules/ai-platform/views/ApprovalsAndBatch.vue'
import ClaudeWorkbench from '@/modules/ai-platform/views/ClaudeWorkbench.vue'
import AssistantWorkbench from '@/modules/ai-platform/views/AssistantWorkbench.vue'
import type { DomainQuickPrompt } from '@/components/ai/domainAiPresets'

const PROTOCOL = 'novadev-ai/v1'
const route = useRoute()

const mode = computed(() => String(route.params.mode || 'entity-panel').toLowerCase())
const entityType = ref<string>(String(route.query.entity_type || ''))
const entityId = ref<string>(String(route.query.entity_id || ''))
const entityTitle = ref<string>(String(route.query.entity_title || ''))
const projectId = ref<string>(String(route.query.project_id || ''))
const theme = ref<'dark' | 'light'>(route.query.theme === 'light' ? 'light' : 'dark')
const customPrompts = ref<DomainQuickPrompt[] | undefined>(undefined)

// 内存态嵌入令牌（不碰 localStorage）
const embedToken = ref<string>('')
const allowedOrigins = ref<Set<string>>(new Set([window.location.origin]))
const hostOrigin = ref<string>('')
const originBlocked = ref(false)
const authReady = ref(false)

function resolveInitialHostOrigin(): string {
  const fromQuery = String(route.query.host_origin || '').trim().replace(/\/$/, '')
  if (fromQuery) return fromQuery
  try {
    if (document.referrer) return new URL(document.referrer).origin
  } catch {
    // ignore
  }
  return window.location.origin
}

function isOriginAllowed(origin: string): boolean {
  if (!origin || origin === 'null') return false
  return allowedOrigins.value.has(origin)
}

function postToHost(type: string, payload: Record<string, any> = {}) {
  if (!window.parent || window.parent === window) return
  const target = hostOrigin.value
  // 严格禁止 targetOrigin = '*'
  if (!target || !isOriginAllowed(target)) return
  window.parent.postMessage({ protocol: PROTOCOL, type, payload }, target)
}

const embedClient = createAiPlatformClient({
  baseUrl: '/api/v1',
  getToken: () => embedToken.value || null,
  onUnauthorized: () => {
    authReady.value = false
    postToHost('token_expired', { reason: '401' })
  },
  onNavigate: (path: string) => {
    postToHost('navigate', { path })
  },
  onDraftExecuted: (evt) => {
    postToHost('draft_executed', evt)
  },
})

function handleHostMessage(ev: MessageEvent) {
  if (!isOriginAllowed(ev.origin)) return
  const data = ev.data
  if (!data || typeof data !== 'object' || data.protocol !== PROTOCOL) return
  hostOrigin.value = ev.origin

  if (data.type === 'auth_token') {
    const tok = String(data.payload?.token || '').trim()
    if (tok) {
      embedToken.value = tok
      authReady.value = true
    }
  } else if (data.type === 'context_update') {
    const p = data.payload || {}
    if (p.entityType !== undefined) entityType.value = String(p.entityType || '')
    if (p.entityId !== undefined) entityId.value = String(p.entityId || '')
    if (p.entityTitle !== undefined) entityTitle.value = String(p.entityTitle || '')
    if (p.projectId !== undefined) projectId.value = String(p.projectId || '')
    if (Array.isArray(p.quickPrompts)) customPrompts.value = p.quickPrompts
  } else if (data.type === 'theme_change') {
    theme.value = data.payload?.theme === 'light' ? 'light' : 'dark'
  }
}

onMounted(async () => {
  try {
    const resp = await fetch('/api/v1/ai-platform/embed/config')
    if (resp.ok) {
      const cfg = await resp.json()
      const list: string[] = Array.isArray(cfg?.allowed_origins) ? cfg.allowed_origins : []
      for (const o of list) {
        if (o && o !== '*') allowedOrigins.value.add(o.replace(/\/$/, ''))
      }
    }
  } catch {
    // 退回仅允许同源
  }

  const candidateHost = resolveInitialHostOrigin()
  if (window.parent !== window && !isOriginAllowed(candidateHost)) {
    originBlocked.value = true
    return
  }
  hostOrigin.value = candidateHost
  window.addEventListener('message', handleHostMessage)

  // 同源直接打开测试时允许自动读当前会话态；跨域嵌入必须等待 postMessage 握手下发 auth_token
  if (window.parent === window) {
    const localTok = localStorage.getItem('token') || ''
    if (localTok) {
      embedToken.value = localTok
      authReady.value = true
    }
  }

  postToHost('ready', { mode: mode.value })
})

onBeforeUnmount(() => {
  window.removeEventListener('message', handleHostMessage)
})
</script>

<template>
  <div class="embed-shell" :class="`theme-${theme}`">
    <div v-if="originBlocked" class="embed-state">
      <h3>当前宿主站点未在嵌入白名单中</h3>
      <p>请在 NovaDev 服务端配置 <code>AI_EMBED_ALLOWED_ORIGINS</code> 后重试。</p>
    </div>

    <div v-else-if="!authReady && mode === 'entity-panel'" class="embed-state">
      <a-spin tip="正在与宿主平台完成安全鉴权握手..." />
    </div>

    <template v-else>
      <div v-if="mode === 'entity-panel'" class="embed-entity-wrap">
        <EntityAiPanel
          v-if="entityType && entityId"
          :entity-type="entityType"
          :entity-id="entityId"
          :entity-title="entityTitle"
          :project-id="projectId"
          :quick-prompts="customPrompts"
          :client="embedClient"
          @draft-executed="(evt) => postToHost('draft_executed', evt)"
        />
        <div v-else class="embed-state">等待宿主传入 entityType 与 entityId...</div>
      </div>

      <ApprovalsAndBatch v-else-if="mode === 'drafts'" />
      <ClaudeWorkbench v-else-if="mode === 'claude'" />
      <AssistantWorkbench v-else-if="mode === 'assistant'" />
      <div v-else class="embed-state">不支持的嵌入模式：{{ mode }}</div>
    </template>
  </div>
</template>

<style scoped>
.embed-shell {
  width: 100vw;
  height: 100vh;
  overflow: hidden;
  background: #0d1117;
  color: #e6edf3;
}

.embed-shell.theme-light {
  background: #ffffff;
  color: #1f2328;
}

.embed-entity-wrap {
  height: 100%;
  padding: 12px 14px;
  box-sizing: border-box;
}

.embed-state {
  height: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 24px;
  text-align: center;
  color: #8b949e;
}
</style>
