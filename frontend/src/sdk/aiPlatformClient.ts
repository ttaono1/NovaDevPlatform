/**
 * NovaDev 标准化独立 AI 平台客户端（AiPlatformClient）
 *
 * 设计约束（面向站内复用与 Phase 3 跨平台 /embed/ai/* SDK）：
 * 1. 内部使用独立的 axios.create() 实例，绝不复用全局 http 拦截器，
 *    避免在 iframe/外部平台嵌入时污染宿主 localStorage 或 401 强跳 /login；
 * 2. 鉴权令牌、401 续期回调、站内路由跳转与草稿落库回调全部可注入；
 * 3. 提供 defaultAiPlatformClient 供 NovaDev 站内页面开箱即用。
 */
import axios, { type AxiosInstance } from 'axios'

export interface AiSseHandlers {
  onEvent: (data: any) => void
  onHeaders?: (headers: Headers) => void
  onError?: (err: any) => void
  onClose?: () => void
}

export interface AiPlatformClientOptions {
  baseUrl?: string
  getToken?: () => string | null | Promise<string | null>
  onUnauthorized?: () => void
  onNavigate?: (path: string) => void
  onDraftExecuted?: (evt: { intent: any; result: any }) => void
}

export interface AiPlatformClient {
  readonly baseUrl: string
  readonly http: AxiosInstance
  navigate: (path: string) => void
  notifyDraftExecuted: (evt: { intent: any; result: any }) => void
  getEntityContext: (entityType: string, entityId: string) => Promise<any>
  ensureEntitySession: (data: { entity_type: string; entity_id: string; title?: string }) => Promise<any>
  chatStream: (
    data: {
      conversation_id?: string | null
      scope_type?: string
      scope_id?: string | null
      message: string
      page_context?: Record<string, any>
    },
    handlers: AiSseHandlers
  ) => AbortController
  cancelAssistantJob: (jobId: string) => Promise<any>
  getIntent: (id: string) => Promise<any>
  updateIntent: (id: string, payload: Record<string, any>) => Promise<any>
  confirmIntent: (id: string) => Promise<any>
  cancelIntent: (id: string) => Promise<any>
  listClaudeSessions: (includeShared?: boolean) => Promise<any[]>
  createClaudeBatchTask: (data: {
    session_id?: string | null
    entity_type: string
    entity_ids: string[]
    strategy?: 'merged' | 'per_item'
    extra_prompt?: string
  }) => Promise<any>
}

export function createAiPlatformClient(opts: AiPlatformClientOptions = {}): AiPlatformClient {
  const apiRoot = (opts.baseUrl || '/api/v1').replace(/\/$/, '')
  const aiBase = `${apiRoot}/ai-platform`
  const getToken = opts.getToken || (() => localStorage.getItem('token') || '')

  const inst = axios.create({
    baseURL: aiBase,
    timeout: 60000,
    headers: { 'Content-Type': 'application/json' },
  })

  inst.interceptors.request.use(async (config) => {
    const token = await Promise.resolve(getToken())
    if (token) {
      config.headers = config.headers || {}
      config.headers.Authorization = `Bearer ${token}`
    }
    return config
  })

  inst.interceptors.response.use(
    (resp) => resp.data,
    (err) => {
      if (err?.response?.status === 401) {
        opts.onUnauthorized?.()
      }
      return Promise.reject(err)
    }
  )

  function chatStream(
    data: {
      conversation_id?: string | null
      scope_type?: string
      scope_id?: string | null
      message: string
      page_context?: Record<string, any>
    },
    handlers: AiSseHandlers
  ): AbortController {
    const controller = new AbortController()
    ;(async () => {
      try {
        const token = await Promise.resolve(getToken())
        const resp = await fetch(`${aiBase}/assistant/chat`, {
          method: 'POST',
          headers: {
            Accept: 'text/event-stream',
            'Content-Type': 'application/json',
            ...(token ? { Authorization: `Bearer ${token}` } : {}),
          },
          body: JSON.stringify(data),
          signal: controller.signal,
        })
        if (resp.status === 401) {
          opts.onUnauthorized?.()
          throw new Error('鉴权已失效 (401)')
        }
        if (!resp.ok || !resp.body) {
          throw new Error(`SSE 连接失败 (${resp.status})`)
        }
        handlers.onHeaders?.(resp.headers)
        const reader = resp.body.getReader()
        const decoder = new TextDecoder('utf-8')
        let buffer = ''
        while (true) {
          const { done, value } = await reader.read()
          if (done) break
          buffer += decoder.decode(value, { stream: true })
          const chunks = buffer.split('\n\n')
          buffer = chunks.pop() || ''
          for (const chunk of chunks) {
            const lines = chunk.split('\n').filter((l) => l.startsWith('data:'))
            for (const line of lines) {
              const raw = line.slice(5).trim()
              if (!raw) continue
              try {
                handlers.onEvent(JSON.parse(raw))
              } catch {
                // ignore malformed keepalive frame
              }
            }
          }
        }
        handlers.onClose?.()
      } catch (err: any) {
        if (err?.name === 'AbortError') return
        handlers.onError?.(err)
      }
    })()
    return controller
  }

  return {
    baseUrl: aiBase,
    http: inst,
    navigate: (path: string) => opts.onNavigate?.(path),
    notifyDraftExecuted: (evt) => opts.onDraftExecuted?.(evt),
    getEntityContext: (entityType, entityId) =>
      inst.get(`/assistant/context/${encodeURIComponent(entityType)}/${encodeURIComponent(entityId)}`),
    ensureEntitySession: (data) => inst.post('/assistant/entity-session', data),
    chatStream,
    cancelAssistantJob: (jobId) => inst.post(`/assistant/chat/${encodeURIComponent(jobId)}/cancel`),
    getIntent: (id) => inst.get(`/assistant/intents/${encodeURIComponent(id)}`),
    updateIntent: (id, payload) => inst.patch(`/assistant/intents/${encodeURIComponent(id)}`, { payload }),
    confirmIntent: (id) => inst.post(`/assistant/intents/${encodeURIComponent(id)}/confirm`),
    cancelIntent: (id) => inst.post(`/assistant/intents/${encodeURIComponent(id)}/cancel`),
    listClaudeSessions: (includeShared = true) =>
      inst.get('/claude/sessions', { params: { include_shared: includeShared } }) as any,
    createClaudeBatchTask: (data) => inst.post('/claude/batch-tasks', data),
  }
}

export const defaultAiPlatformClient = createAiPlatformClient()
