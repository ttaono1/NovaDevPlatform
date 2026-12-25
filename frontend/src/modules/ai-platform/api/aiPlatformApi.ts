/**
 * NovaDev 独立 AI 平台（ai_platform）统一前端 API 客户端
 * 覆盖：内置助手（SSE 断线续传）、Claude 会话台、Host Agent/文件、Web 终端、
 * 统一 LLM 网关、Skill/Agent 配置、飞书自建应用、统一三层审批与安全审计。
 */

import http from '@/api/index'

const BASE = '/ai-platform'

export interface SseHandlers {
  onEvent: (data: any) => void
  onHeaders?: (headers: Headers) => void
  onError?: (err: any) => void
  onClose?: () => void
}

function _runFetchSSE(url: string, init: RequestInit, handlers: SseHandlers): AbortController {
  const controller = new AbortController()
  const token = localStorage.getItem('token') || ''
  const headers: Record<string, string> = {
    Accept: 'text/event-stream',
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...((init.headers as Record<string, string>) || {}),
  }

  fetch(url, {
    ...init,
    headers,
    signal: controller.signal,
  })
    .then(async (resp) => {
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
          const lines = chunk.split('\n')
          for (const line of lines) {
            if (line.startsWith('data:')) {
              const raw = line.slice(5).trim()
              if (!raw) continue
              try {
                handlers.onEvent(JSON.parse(raw))
              } catch {
                // 忽略非 JSON 心跳或注释行
              }
            }
          }
        }
      }
      handlers.onClose?.()
    })
    .catch((err) => {
      if (err?.name !== 'AbortError') {
        handlers.onError?.(err)
      }
    })

  return controller
}

/** 带 Bearer Token 鉴权的 GET Fetch-SSE 消费器（支持 `after_seq` 断线续传与 AbortController 取消） */
export function consumeAuthSSE(url: string, handlers: SseHandlers): AbortController {
  return _runFetchSSE(url, { method: 'GET' }, handlers)
}

/** 带 Bearer Token 鉴权的 POST Fetch-SSE 消费器（直连 POST /assistant/chat SSE 流） */
export function consumeAuthPostSSE(url: string, body: any, handlers: SseHandlers): AbortController {
  return _runFetchSSE(
    url,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    },
    handlers,
  )
}

export const aiPlatformApi = {
  // ==================== 1. 内置快速对话助手 ====================
  listAssistantProjects: () => http.get(`${BASE}/assistant/scopes/projects`),
  getEntityContext: (entityType: string, entityId: string) =>
    http.get(`${BASE}/assistant/context/${encodeURIComponent(entityType)}/${encodeURIComponent(entityId)}`),
  ensureEntitySession: (data: { entity_type: string; entity_id: string; title?: string }) =>
    http.post(`${BASE}/assistant/entity-session`, data),
  listConversations: (params?: { scope_type?: string; scope_id?: string; include_entity?: boolean }) =>
    http.get(`${BASE}/assistant/conversations`, { params }),
  createConversation: (data: { scope_type?: string; scope_id?: string | null; title?: string; entry?: string }) =>
    http.post(`${BASE}/assistant/conversations`, data),
  getConversationDetail: (id: string) => http.get(`${BASE}/assistant/conversations/${id}`),
  getConversationDigest: (id: string) => http.get(`${BASE}/assistant/conversations/${id}/digest`),
  compactConversationDigest: (id: string) => http.post(`${BASE}/assistant/conversations/${id}/digest/compact`),
  renameConversation: (id: string, data: { title?: string; pinned?: boolean }) =>
    http.patch(`${BASE}/assistant/conversations/${id}`, data),
  deleteConversation: (id: string) => http.delete(`${BASE}/assistant/conversations/${id}`),
  streamAssistantChat: (
    data: {
      conversation_id?: string | null
      scope_type?: string
      scope_id?: string | null
      message: string
      page_context?: Record<string, any>
    },
    handlers: SseHandlers,
  ) => consumeAuthPostSSE(`/api/v1${BASE}/assistant/chat`, data, handlers),
  sendAssistantChat: (data: {
    conversation_id?: string | null
    scope_type?: string
    scope_id?: string | null
    message: string
    page_context?: Record<string, any>
  }) => http.post(`${BASE}/assistant/chat`, data),
  cancelAssistantJob: (jobId: string) => http.post(`${BASE}/assistant/chat/${jobId}/cancel`),
  streamAssistantJob: (jobId: string, afterSeq: number, handlers: SseHandlers) =>
    consumeAuthSSE(`/api/v1${BASE}/assistant/chat/events?job_id=${encodeURIComponent(jobId)}&after_seq=${afterSeq}`, handlers),
  listIntents: (params?: { status?: string }) => http.get(`${BASE}/assistant/intents`, { params }),
  getIntent: (id: string) => http.get(`${BASE}/assistant/intents/${id}`),
  updateIntent: (id: string, payload: Record<string, any>) =>
    http.patch(`${BASE}/assistant/intents/${id}`, { payload }),
  batchDecideIntents: (data: { intent_ids: string[]; action: 'confirm' | 'cancel' }) =>
    http.post(`${BASE}/assistant/intents/batch-decide`, data),
  confirmIntent: (id: string) => http.post(`${BASE}/assistant/intents/${id}/confirm`),
  cancelIntent: (id: string) => http.post(`${BASE}/assistant/intents/${id}/cancel`),
  listScopeMemories: (projectId: string) =>
    http.get(`${BASE}/assistant/scope-memory`, { params: { project_id: projectId } }),
  createScopeMemory: (data: { project_id: string; category: string; title: string; content: string }) =>
    http.post(`${BASE}/assistant/scope-memory`, data),
  deleteScopeMemory: (id: string) => http.delete(`${BASE}/assistant/scope-memory/${id}`),

  // ==================== 2. Claude 会话台 ====================
  getCarrierMode: () => http.get(`${BASE}/claude/settings/carrier-mode`),
  setCarrierMode: (mode: 'main' | 'agent') => http.put(`${BASE}/claude/settings/carrier-mode`, { mode }),
  listClaudeSessions: (includeShared = true) =>
    http.get(`${BASE}/claude/sessions`, { params: { include_shared: includeShared } }),
  createClaudeSession: (data: {
    server_id: string
    project_id?: string | null
    title?: string
    work_dir?: string
    repo_url?: string
    repo_branch?: string
    permission_mode?: string
    model?: string
    subagent_view?: string
    project_config_mode?: string
    mcp_carrier_mode?: 'inherit' | 'main' | 'agent'
    custom_instructions?: string
  }) => http.post(`${BASE}/claude/sessions`, data),
  updateClaudeSession: (id: string, data: Record<string, any>) => http.patch(`${BASE}/claude/sessions/${id}`, data),
  updateClaudeWritableDirs: (id: string, dirs: string[]) =>
    http.put(`${BASE}/claude/sessions/${id}/writable-dirs`, { dirs }),
  clearClaudeSession: (id: string) => http.post(`${BASE}/claude/sessions/${id}/clear`),
  restartClaudeSession: (id: string) => http.post(`${BASE}/claude/sessions/${id}/restart`),
  archiveClaudeSession: (id: string, opts?: { force?: boolean; discard_children?: boolean }) =>
    http.delete(`${BASE}/claude/sessions/${id}`, {
      params: {
        ...(opts?.force ? { force: true } : {}),
        ...(opts?.discard_children ? { discard_children: true } : {}),
      },
    }),
  sendClaudePrompt: (sessionId: string, prompt: string) =>
    http.post(`${BASE}/claude/sessions/${sessionId}/messages`, { prompt }),
  uploadClaudeAttachment: (sessionId: string, file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return http.post(`${BASE}/claude/sessions/${sessionId}/attachments`, fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
  },
  listClaudeRuns: (sessionId: string) => http.get(`${BASE}/claude/sessions/${sessionId}/runs`),
  listClaudeQueue: (sessionId: string) => http.get(`${BASE}/claude/sessions/${sessionId}/queue`),
  deleteClaudeQueueItem: (sessionId: string, queueId: string) =>
    http.delete(`${BASE}/claude/sessions/${sessionId}/queue/${queueId}`),
  streamClaudeRun: (runId: string, afterSeq: number, handlers: SseHandlers) =>
    consumeAuthSSE(`/api/v1${BASE}/claude/runs/${encodeURIComponent(runId)}/stream?after_seq=${afterSeq}`, handlers),
  interruptClaudeSession: (sessionId: string) => http.post(`${BASE}/claude/sessions/${sessionId}/interrupt`),
  stopClaudeBackgroundTask: (sessionId: string, taskId: string) =>
    http.post(`${BASE}/claude/sessions/${sessionId}/background-tasks/${encodeURIComponent(taskId)}/stop`),
  listClaudeApprovals: (params?: { session_id?: string; status?: string }) =>
    http.get(`${BASE}/claude/approvals`, { params }),
  decideClaudeApproval: (
    approvalId: string,
    data: { decision: 'allow' | 'allow_session' | 'deny'; updated_input?: Record<string, any>; note?: string }
  ) => http.post(`${BASE}/claude/approvals/${approvalId}/decide`, data),
  getClaudeConfigCatalog: (sessionId: string) => http.get(`${BASE}/claude/sessions/${sessionId}/config-catalog`),
  syncClaudeConfigItems: (sessionId: string, items: any[]) =>
    http.put(`${BASE}/claude/sessions/${sessionId}/config-items`, { items }),
  listClaudeShares: (sessionId: string) => http.get(`${BASE}/claude/sessions/${sessionId}/shares`),
  createClaudeShare: (
    sessionId: string,
    data: { shared_with_user_id?: string; shared_with_group_id?: string; permission: 'view' | 'operate' }
  ) => http.post(`${BASE}/claude/sessions/${sessionId}/shares`, data),
  revokeClaudeShare: (sessionId: string, shareId: string) =>
    http.delete(`${BASE}/claude/sessions/${sessionId}/shares/${shareId}`),
  createWorktree: (sessionId: string, data: { slug: string; title?: string }) =>
    http.post(`${BASE}/claude/sessions/${sessionId}/worktrees`, data),
  checkWorktreeMerge: (sessionId: string) => http.get(`${BASE}/claude/sessions/${sessionId}/worktree/merge-check`),
  mergeWorktree: (sessionId: string) => http.post(`${BASE}/claude/sessions/${sessionId}/worktree/merge`),
  discardWorktree: (sessionId: string) => http.post(`${BASE}/claude/sessions/${sessionId}/worktree/discard`),
  listBatchTasks: () => http.get(`${BASE}/claude/batch-tasks`),
  createBatchTask: (data: {
    session_id?: string | null
    entity_type: 'defect' | 'execution' | 'plan' | 'suite'
    entity_ids: string[]
    strategy?: 'merged' | 'per_item'
    extra_prompt?: string
  }) => http.post(`${BASE}/claude/batch-tasks`, data),
  getBatchTaskDetail: (batchId: string) => http.get(`${BASE}/claude/batch-tasks/${batchId}`),
  retryBatchItem: (batchId: string, itemId: string) =>
    http.post(`${BASE}/claude/batch-tasks/${batchId}/items/${itemId}/retry`),

  // ==================== 3. 执行服务器、隔离文件与 Web 终端 ====================
  listManagedServers: () => http.get(`${BASE}/host/servers`),
  registerManagedServer: (data: Record<string, any>) => http.post(`${BASE}/host/servers`, data),
  updateManagedServer: (id: string, data: Record<string, any>) => http.put(`${BASE}/host/servers/${id}`, data),
  resetManagedServerToken: (id: string) => http.post(`${BASE}/host/servers/${id}/reset-token`),
  listServerProvisionedUsers: (id: string) => http.get(`${BASE}/host/servers/${id}/users`),
  deleteManagedServer: (id: string) => http.delete(`${BASE}/host/servers/${id}`),
  listMyServers: (includeDisabled = false) =>
    http.get(`${BASE}/host/my-servers`, { params: includeDisabled ? { include_disabled: true } : {} }),
  listShareableHostUsers: () => http.get(`${BASE}/host/shareable-users`),
  registerMyPersonalServer: (data: {
    name: string
    host: string
    description?: string
    home_base_dir?: string
    shared_user_ids?: string[]
  }) => http.post(`${BASE}/host/my-servers/personal`, data),
  updateMyPersonalServer: (
    id: string,
    data: {
      name?: string
      host?: string
      description?: string
      home_base_dir?: string
      shared_user_ids?: string[]
      enabled?: boolean
    }
  ) => http.put(`${BASE}/host/my-servers/${id}`, data),
  deleteMyPersonalServer: (id: string) => http.delete(`${BASE}/host/my-servers/${id}`),
  getHostInstallScriptDownloadUrl: () => `/api/v1${BASE}/host/install-script`,
  getHostPackageDownloadUrl: () => `/api/v1${BASE}/host/agent-package.tar.gz`,
  provisionUserHost: (userId: string, data: Record<string, any>) =>
    http.post(`${BASE}/host/admin/users/${userId}/provision`, data),
  listPersonalFiles: (serverId: string, path = '') =>
    http.get(`${BASE}/host/files/list`, { params: { server_id: serverId, path } }),
  readPersonalFile: (serverId: string, path: string) =>
    http.get(`${BASE}/host/files/read`, { params: { server_id: serverId, path } }),
  writePersonalFile: (data: { server_id: string; path: string; content: string }) =>
    http.post(`${BASE}/host/files/write`, data),
  uploadPersonalFile: (serverId: string, dirPath: string, file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return http.post(`${BASE}/host/files/upload`, fd, {
      params: { server_id: serverId, dir_path: dirPath },
      headers: { 'Content-Type': 'multipart/form-data' },
    })
  },
  downloadPersonalFile: (serverId: string, path: string) =>
    http.get(`${BASE}/host/files/download`, { params: { server_id: serverId, path }, responseType: 'blob' }),
  renamePersonalFile: (data: { server_id: string; path: string; new_path: string }) =>
    http.post(`${BASE}/host/files/rename`, data),
  copyPersonalFile: (data: { server_id: string; path: string; new_path: string }) =>
    http.post(`${BASE}/host/files/copy`, data),
  mkdirPersonalDir: (data: { server_id: string; path: string }) => http.post(`${BASE}/host/files/mkdir`, data),
  deletePersonalFile: (data: { server_id: string; path: string }) => http.post(`${BASE}/host/files/delete`, data),
  listShareableDepartments: () => http.get(`${BASE}/host/files/departments`),
  createFileShare: (data: {
    server_id: string
    file_path: string
    file_name?: string
    file_size?: number
    share_type: 'department' | 'link'
    group_id?: string | null
    permission?: 'read' | 'write'
    description?: string
    expires_days?: number
  }) => http.post(`${BASE}/host/files/shares`, data),
  listMyFileShares: (shareType?: 'department' | 'link') =>
    http.get(`${BASE}/host/files/shares/mine`, { params: shareType ? { share_type: shareType } : {} }),
  listDepartmentSharedFiles: (groupId?: string) =>
    http.get(`${BASE}/host/files/shares/department`, { params: groupId ? { group_id: groupId } : {} }),
  revokeFileShare: (shareId: string) => http.delete(`${BASE}/host/files/shares/${shareId}`),
  readSharedFile: (shareId: string) => http.get(`${BASE}/host/files/shares/${shareId}/read`),
  downloadSharedFile: (shareId: string) =>
    http.get(`${BASE}/host/files/shares/${shareId}/download`, { responseType: 'blob' }),
  listGitCredentials: () => http.get(`${BASE}/host/git-credentials`),
  upsertGitCredential: (data: Record<string, any>) => http.post(`${BASE}/host/git-credentials`, data),
  deleteGitCredential: (id: string) => http.delete(`${BASE}/host/git-credentials/${id}`),

  listTerminalSessions: (serverId?: string) =>
    http.get(`${BASE}/terminal/sessions`, { params: serverId ? { server_id: serverId } : {} }),
  createTerminalSession: (data: { server_id: string; title?: string; cwd?: string; cols?: number; rows?: number }) =>
    http.post(`${BASE}/terminal/sessions`, data),
  renameTerminalSession: (id: string, title: string) =>
    http.patch(`${BASE}/terminal/sessions/${id}`, { title }),
  closeTerminalSession: (id: string) => http.delete(`${BASE}/terminal/sessions/${id}`),
  issueTerminalTicket: (terminalSessionId: string) =>
    http.post(`${BASE}/terminal/tickets`, { terminal_session_id: terminalSessionId }),
  buildTerminalWsUrl: (ticket: string) => {
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    return `${proto}//${window.location.host}/api/v1${BASE}/terminal/ws?ticket=${encodeURIComponent(ticket)}`
  },

  // ==================== 4. 统一 LLM 网关、个人密钥与 MCP 令牌 ====================
  getMyGatewayInfo: () => http.get(`${BASE}/gateway/my/info`),
  listMyGatewayKeys: () => http.get(`${BASE}/gateway/my/keys`),
  createMyGatewayKey: (data: { name: string; source_tag?: string }) => http.post(`${BASE}/gateway/my/keys`, data),
  toggleMyGatewayKey: (id: string, is_active: boolean) =>
    http.patch(`${BASE}/gateway/my/keys/${id}`, null, { params: { is_active } }),
  deleteMyGatewayKey: (id: string) => http.delete(`${BASE}/gateway/my/keys/${id}`),
  getMyGatewayUsage: (days = 7) => http.get(`${BASE}/gateway/my/usage`, { params: { days } }),
  listGatewayProviders: () => http.get(`${BASE}/gateway/providers`),
  createGatewayProvider: (data: Record<string, any>) => http.post(`${BASE}/gateway/providers`, data),
  updateGatewayProvider: (id: string, data: Record<string, any>) => http.put(`${BASE}/gateway/providers/${id}`, data),
  deleteGatewayProvider: (id: string) => http.delete(`${BASE}/gateway/providers/${id}`),
  probeGatewayProvider: (id: string) => http.post(`${BASE}/gateway/providers/${id}/probe`),
  importLegacyProviders: () => http.post(`${BASE}/gateway/providers/import-legacy`),
  listGatewayRoutes: () => http.get(`${BASE}/gateway/routes`),
  upsertGatewayRoute: (data: Record<string, any>) => http.post(`${BASE}/gateway/routes`, data),
  deleteGatewayRoute: (id: string) => http.delete(`${BASE}/gateway/routes/${id}`),
  listGatewaySourceRules: () => http.get(`${BASE}/gateway/source-rules`),
  createGatewaySourceRule: (data: Record<string, any>) => http.post(`${BASE}/gateway/source-rules`, data),
  deleteGatewaySourceRule: (id: string) => http.delete(`${BASE}/gateway/source-rules/${id}`),
  listGatewayPricing: () => http.get(`${BASE}/gateway/pricing`),
  upsertGatewayPricing: (data: Record<string, any>) => http.post(`${BASE}/gateway/pricing`, data),
  listQuotaDefaults: () => http.get(`${BASE}/gateway/quotas/defaults`),
  upsertQuotaDefault: (data: Record<string, any>) => http.post(`${BASE}/gateway/quotas/defaults`, data),
  createQuotaAdjustment: (data: Record<string, any>) => http.post(`${BASE}/gateway/quotas/adjustments`, data),
  listGatewayUsersSimple: () => http.get(`${BASE}/gateway/users/simple`),
  getAdminGatewayUsage: (days = 7) => http.get(`${BASE}/gateway/admin/usage`, { params: { days } }),
  getAdminUsageReport: (params?: { days?: number; user_id?: string; source?: string; model?: string }) =>
    http.get(`${BASE}/gateway/admin/usage/report`, { params }),
  exportAdminUsageCsv: (params?: { days?: number; user_id?: string; source?: string; model?: string }) =>
    http.get(`${BASE}/gateway/admin/usage/export.csv`, { params, responseType: 'blob' }),

  listMyMcpTokens: () => http.get(`${BASE}/mcp/tokens`),
  createMyMcpToken: (data: { name: string; expires_days?: number }) => http.post(`${BASE}/mcp/tokens`, data),
  revokeMyMcpToken: (id: string) => http.delete(`${BASE}/mcp/tokens/${id}`),

  // ==================== 5. Skill 与 Agent 配置 ====================
  listPlatformTools: () => http.get(`${BASE}/skills/tools/catalog`),
  listSkills: (params?: { include_disabled?: boolean; surface?: string }) =>
    http.get(`${BASE}/skills`, { params }),
  upsertSkill: (data: Record<string, any>) => http.post(`${BASE}/skills`, data),
  listSkillVersions: (id: string) => http.get(`${BASE}/skills/${id}/versions`),
  rollbackSkill: (id: string, ver: number) => http.post(`${BASE}/skills/${id}/rollback/${ver}`),
  previewSkillClaudeMd: (id: string) => http.get(`${BASE}/skills/${id}/claude-preview`),
  listAgents: () => http.get(`${BASE}/skills/agents/list`),
  createAgent: (data: Record<string, any>) => http.post(`${BASE}/skills/agents`, data),
  updateAgent: (code: string, data: Record<string, any>) => http.put(`${BASE}/skills/agents/${code}`, data),
  deleteAgent: (code: string) => http.delete(`${BASE}/skills/agents/${code}`),
  syncTerminalPlatformConfigs: () => http.post(`${BASE}/skills/sync-terminal-hosts`),

  // ==================== 6. 飞书自建应用与个人绑定 ====================
  getFeishuConfig: () => http.get(`${BASE}/im/feishu/config`),
  saveFeishuConfig: (data: Record<string, any>) => http.put(`${BASE}/im/feishu/config`, data),
  testFeishuConfig: (data?: {
    app_id?: string
    app_secret?: string
    bot_name?: string
    send_test_dm_to_me?: boolean
  }) => http.post(`${BASE}/im/feishu/config/test`, data || {}),
  listFeishuBindings: () => http.get(`${BASE}/im/feishu/bindings`),
  upsertFeishuBinding: (data: Record<string, any>) => http.put(`${BASE}/im/feishu/bindings`, data),
  automatchFeishuBindings: () => http.post(`${BASE}/im/feishu/bindings/automatch`),
  deleteFeishuBinding: (userId: string) => http.delete(`${BASE}/im/feishu/bindings/${userId}`),
  triggerFeishuReminders: (kind: 'due_scan' | 'daily_digest') =>
    http.post(`${BASE}/im/feishu/reminders/trigger`, null, { params: { kind } }),
  getMyFeishuBinding: () => http.get(`${BASE}/im/feishu/my-binding`),
  updateMyFeishuPrefs: (data: Record<string, any>) => http.put(`${BASE}/im/feishu/my-binding/preferences`, data),
  startFeishuDocOAuth: () => http.post(`${BASE}/im/feishu/docs/authorize/start`),

  // ==================== 7. 治理、三层审批与审计 ====================
  getMyUserPolicy: () => http.get(`${BASE}/governance/policies/me`),
  listUserPolicies: () => http.get(`${BASE}/governance/policies`),
  upsertGlobalPolicy: (data: Record<string, any>) =>
    http.put(`${BASE}/governance/policies/global`, data),
  upsertUserPolicy: (userId: string, data: Record<string, any>) =>
    http.put(`${BASE}/governance/policies/${userId}`, data),
  listUnifiedApprovals: (status = 'pending') =>
    http.get(`${BASE}/governance/approvals/unified`, { params: { status } }),
  decideGovernanceApproval: (id: string, data: { decision: 'approved' | 'rejected'; comment?: string }) =>
    http.post(`${BASE}/governance/approvals/${id}/decide`, data),
  listAuditLogs: (params?: { event_type?: string; keyword?: string; days?: number; limit?: number }) =>
    http.get(`${BASE}/governance/audit-logs`, { params }),
  syncTerminalCliAudits: () => http.post(`${BASE}/governance/audit/conversations/sync-terminal`),
  listAuditConversations: (params?: {
    kind?: 'all' | 'assistant' | 'claude' | 'terminal_cli'
    user_id?: string
    keyword?: string
    days?: number
    limit?: number
  }) => http.get(`${BASE}/governance/audit/conversations`, { params }),
  getAuditConversationDetail: (kind: string, sessionId: string) =>
    http.get(`${BASE}/governance/audit/conversations/${kind}/${sessionId}`),
  getAdminStorageUsage: (params?: { server_id?: string; force_refresh?: boolean }) =>
    http.get(`${BASE}/governance/audit/storage-usage`, { params }),
  getAdminResourceUsage: (params?: {
    server_id?: string
    mem_warn_pct?: number
    mem_crit_pct?: number
    cpu_warn_pct?: number
    cpu_crit_pct?: number
    proc_crit_count?: number
  }) => http.get(`${BASE}/governance/audit/resource-usage`, { params }),
  killUserServerResources: (data: {
    server_id: string
    user_id: string
    scope: 'pid' | 'ai_sessions' | 'all_user_procs'
    pid?: number
    reason?: string
  }) => http.post(`${BASE}/governance/audit/resource-kill`, data),

  // ==================== 8. P0-4 只读代码仓库、P2-2 崩溃对账、P1-4 统一知识库检索 ====================
  listCodeRepos: (params?: { project_id?: string; include_disabled?: boolean }) =>
    http.get(`${BASE}/code-repos`, { params }),
  createCodeRepo: (data: {
    project_id?: string | null
    name: string
    git_url: string
    branch?: string
    description?: string
    visibility?: 'project' | 'tenant' | 'admin'
    auth_username?: string
    auth_token?: string
    enabled?: boolean
  }) => http.post(`${BASE}/code-repos`, data),
  updateCodeRepo: (repoId: string, data: Record<string, any>) =>
    http.patch(`${BASE}/code-repos/${repoId}`, data),
  deleteCodeRepo: (repoId: string) => http.delete(`${BASE}/code-repos/${repoId}`),
  syncCodeRepo: (repoId: string) => http.post(`${BASE}/code-repos/${repoId}/sync`),

  reconcileClaudeSession: (sessionId: string) =>
    http.post(`${BASE}/claude/sessions/${sessionId}/reconcile`),
  resolveUnknownClaudeRun: (runId: string, resolution: 'acknowledged' | 'aborted' = 'acknowledged') =>
    http.post(`${BASE}/claude/runs/${runId}/resolve-unknown`, { resolution }),

  listKnowledgeSources: () => http.get(`${BASE}/knowledge/sources`),
  searchKnowledge: (data: {
    query: string
    project_id?: string | null
    source_types?: string[]
    top_k?: number
    include_vector?: boolean
  }) => http.post(`${BASE}/knowledge/search`, data),
}
