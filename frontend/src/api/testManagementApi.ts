/**
 * 测试管理模块（test_management v2.6）专用前端 API 客户端
 *
 * 覆盖：
 * - 测试概览 3 层行动指挥台（/tm/overview/{action-queue,delivery-radar,insights}）
 * - 用例库升级接口（模块树 CRUD、动态回归集、飞书粘贴快录、连续评审、缺陷沉淀用例、执行历史/关联）
 * - 测试计划（/tm/plans）与多端并行轮次（/tm/suites）
 * - 测试设备台账与跨模块物理真机锁（/tm/devices）
 * - 开发自测 / 提测门禁（/tm/self-tests）
 * - 发布质量报告中心与受控脱敏外链（/tm/reports, /public/share/reports）
 */

import axios from 'axios'
import http from '@/api/index'

export interface CaseStepItem {
  step_no: number
  action: string
  expected: string
}

export interface TestCaseItem {
  id: string
  case_number: string
  title: string
  project_id?: string | null
  document_id?: string | null
  module_id?: string | null
  module?: string | null
  priority: string
  status: string // active | deprecated
  review_status: string // pending | approved | rejected
  review_comment?: string | null
  reviewed_by_id?: string | null
  reviewed_at?: string | null
  precondition?: string | null
  steps: string
  expected_result: string
  steps_json?: CaseStepItem[] | null
  case_type?: string | null
  platforms: string[]
  tags: string[]
  applicable_version?: string | null
  requirement_id?: string | null
  source_defect_id?: string | null
  created_by_id?: string | null
  updated_by_id?: string | null
  created_by?: { id: string; username: string; full_name?: string } | null
  updated_by?: { id: string; username: string; full_name?: string } | null
  reviewed_by?: { id: string; username: string; full_name?: string } | null
  created_at?: string | null
  updated_at?: string | null
}

export interface CaseModuleNode {
  id: string
  project_id?: string | null
  module_name: string
  parent_id?: string | null
  sort_order: number
  case_count: number
  created_at?: string | null
}

export interface CaseSetItem {
  id: string
  name: string
  project_id?: string | null
  kind: 'filter' | 'snapshot'
  filter_json: Record<string, any>
  case_ids_json: string[]
  scope: 'shared' | 'personal'
  created_by_id?: string | null
  updated_at?: string | null
}

export interface TestPlanItem {
  id: string
  plan_code: string
  seq: number
  name: string
  description?: string | null
  project_id?: string | null
  project_name?: string
  version_ids: string[]
  milestone_id?: string | null
  sprint_id?: string | null
  requirement_ids?: string[]
  estimated_hours?: number | null
  owner_id?: string | null
  owner?: { id: string; username: string; full_name?: string } | null
  status: 'planned' | 'in_progress' | 'completed' | 'archived'
  lightweight: boolean
  require_self_test: boolean
  quality_gate_json?: Record<string, any> | null
  start_at?: string | null
  end_at?: string | null
  actual_start_at?: string | null
  actual_end_at?: string | null
  entry_criteria?: string | null
  exit_criteria?: string | null
  round_count: number
  platforms: string[]
  statistics: {
    total: number
    passed: number
    failed: number
    blocked: number
    not_executed: number
    execution_rate: number
    pass_rate: number
  }
  scope_summary?: {
    bound_requirements: Array<{
      id: string
      req_code: string
      title: string
      status: string
      priority: string
      case_count: number
    }>
    uncovered_requirements: Array<{
      id: string
      req_code: string
      title: string
      status: string
      priority: string
      case_count: number
    }>
    covered_count: number
    uncovered_count: number
  }
  created_at?: string | null
  updated_at?: string | null
}

export interface TestDeviceItem {
  id: string
  project_id?: string | null
  alias: string
  platform: 'android' | 'ios' | 'hardware' | 'desktop'
  model?: string | null
  os_version?: string | null
  device_uid: string
  register_mode: 'host_discovered' | 'manual'
  host_server_id?: string | null
  connection_uri?: string | null
  scope: 'shared' | 'personal'
  custodian_id?: string | null
  custodian?: { id: string; username: string; full_name?: string } | null
  status: 'online' | 'offline' | 'manual_only'
  tags: string[]
  notes?: string | null
  last_seen_at?: string | null
  lock_info?: {
    locked: boolean
    holder?: string
    source?: string
    suite_id?: string
    locked_at?: string
  } | null
  created_at?: string | null
}

export interface SelfTestItemRow {
  id: string
  self_test_id: string
  case_id?: string | null
  sort_order: number
  snap_title: string
  snap_steps?: string | null
  snap_steps_json?: CaseStepItem[] | null
  snap_expected?: string | null
  snap_priority?: string
  result: 'untested' | 'pass' | 'fail' | 'na'
  executor_id?: string | null
  executor?: { id: string; username: string; full_name?: string } | null
  remarks?: string | null
  attachments: any[]
  executed_at?: string | null
}

export interface SelfTestRecord {
  id: string
  self_test_code: string
  seq: number
  name: string
  project_id?: string | null
  project_name?: string
  plan_id?: string | null
  plan?: { id: string; plan_code: string; name: string } | null
  suite_id?: string | null
  version_id?: string | null
  requirement_ids?: string[]
  platform_type: 'web' | 'android' | 'ios' | 'api' | 'mixed'
  delivery_artifact_json: Record<string, any>
  status: 'pending' | 'in_progress' | 'submitted' | 'accepted' | 'rejected' | 'abandoned'
  assignee_ids: string[]
  assignees: Array<{ id: string; username: string; full_name?: string }>
  build_ref?: string | null
  submit_note?: string | null
  reject_reason?: string | null
  reject_count: number
  submitted_at?: string | null
  accepted_at?: string | null
  created_by_id?: string | null
  creator?: { id: string; username: string; full_name?: string } | null
  statistics: {
    total: number
    passed: number
    failed: number
    na: number
    untested: number
    done: number
    completion_rate: number
  }
  items?: SelfTestItemRow[]
  created_at?: string | null
  updated_at?: string | null
}

export interface TestReportRecord {
  id: string
  report_code: string
  seq: number
  title: string
  project_id?: string | null
  plan_id?: string | null
  suite_ids: string[]
  version_id?: string | null
  status: 'draft' | 'published'
  release_decision: 'go' | 'conditional_go' | 'no_go'
  platform_decisions_json: Record<string, any>
  gate_results_json: Array<{
    key: string
    label: string
    threshold: string
    actual: any
    passed: boolean
    severity: string
  }>
  extra_defect_ids: string[]
  auto_ref_json: Record<string, any>
  conclusion_md: string
  risks_md: string
  next_actions_md: string
  share: {
    enabled: boolean
    token?: string | null
    share_url?: string | null
    expires_at?: string | null
    has_passcode: boolean
  }
  snapshot_json?: Record<string, any>
  overview?: Record<string, any>
  scope?: Record<string, any>
  published_at?: string | null
  creator?: { id: string; username: string; full_name?: string } | null
  created_at?: string | null
  updated_at?: string | null
}

export const tmOverviewApi = {
  getActionQueue: (params?: { project_id?: string; version_id?: string }): Promise<any> =>
    http.get('/tm/overview/action-queue', { params }),
  getDeliveryRadar: (params?: { project_id?: string; version_id?: string }): Promise<any> =>
    http.get('/tm/overview/delivery-radar', { params }),
  getInsights: (params?: { project_id?: string }): Promise<any> =>
    http.get('/tm/overview/insights', { params }),
}

export const tmCaseApi = {
  list: (params?: Record<string, any>): Promise<{ total: number; items: TestCaseItem[] }> =>
    http.get('/test-cases', { params }),
  get: (id: string): Promise<TestCaseItem> => http.get(`/test-cases/${id}`),
  create: (data: Record<string, any>): Promise<TestCaseItem> => http.post('/test-cases', data),
  update: (id: string, data: Record<string, any>): Promise<TestCaseItem> => http.put(`/test-cases/${id}`, data),
  delete: (id: string): Promise<void> => http.delete(`/test-cases/${id}`),
  batchDelete: (ids: string[]): Promise<void> => http.post('/test-cases/batch/delete', { ids }),
  batchUpdate: (data: {
    ids: string[]
    status?: string
    review_status?: string
    review_comment?: string
    priority?: string
    module_id?: string
    platforms?: string[]
  }): Promise<void> => http.put('/test-cases/batch/update', data),
  batchPaste: (data: {
    project_id?: string | null
    module_id?: string | null
    document_id?: string | null
    platforms?: string[]
    items: Array<{
      title: string
      priority?: string
      precondition?: string | null
      steps?: string
      expected_result?: string
      steps_json?: CaseStepItem[]
      module?: string | null
      platforms?: string[]
    }>
  }): Promise<{ count: number; ids: string[] }> => http.post('/test-cases/batch/paste', data),
  reviewSingle: (
    caseId: string,
    data: { review_status: 'approved' | 'rejected' | 'pending'; review_comment?: string }
  ): Promise<TestCaseItem> => http.post(`/test-cases/${caseId}/review`, data),
  notifyReviewSummary: (data: { approved_ids: string[]; rejected_ids: string[] }): Promise<{ notified_authors: number }> =>
    http.post('/test-cases/review/notify-summary', data),
  createFromDefect: (data: {
    defect_id: string
    title?: string
    project_id?: string | null
    module_id?: string | null
    priority?: string
    precondition?: string
    steps?: string
    expected_result?: string
    platforms?: string[]
  }): Promise<TestCaseItem> => http.post('/test-cases/from-defect', data),
  getExecutions: (caseId: string, limit = 20): Promise<any[]> =>
    http.get(`/test-cases/${caseId}/executions`, { params: { limit } }),
  getLinks: (caseId: string): Promise<any[]> => http.get(`/test-cases/${caseId}/links`),

  // 模块树 CRUD
  listModules: (params?: { project_id?: string; public_only?: boolean }): Promise<CaseModuleNode[]> =>
    http.get('/test-cases/configs/modules', { params }),
  createModule: (data: {
    module_name: string
    project_id?: string | null
    parent_id?: string | null
    sort_order?: number
  }): Promise<CaseModuleNode> => http.post('/test-cases/configs/modules', data),
  updateModule: (
    moduleId: string,
    data: { module_name?: string; parent_id?: string | null; sort_order?: number }
  ): Promise<CaseModuleNode> => http.put(`/test-cases/configs/modules/${moduleId}`, data),
  deleteModule: (moduleId: string): Promise<void> => http.delete(`/test-cases/configs/modules/${moduleId}`),

  // 动态/静态回归用例集 CRUD
  listCaseSets: (projectId?: string): Promise<CaseSetItem[]> =>
    http.get('/test-cases/case-sets', { params: projectId ? { project_id: projectId } : undefined }),
  createCaseSet: (data: {
    name: string
    project_id?: string | null
    kind: 'filter' | 'snapshot'
    filter_json?: Record<string, any>
    case_ids_json?: string[]
    scope?: 'shared' | 'personal'
  }): Promise<CaseSetItem> => http.post('/test-cases/case-sets', data),
  updateCaseSet: (setId: string, data: Record<string, any>): Promise<CaseSetItem> =>
    http.put(`/test-cases/case-sets/${setId}`, data),
  deleteCaseSet: (setId: string): Promise<void> => http.delete(`/test-cases/case-sets/${setId}`),
  previewCaseSet: (
    setId: string,
    targetPlatform?: string
  ): Promise<{ matched_count: number; skipped_count: number; case_ids: string[] }> =>
    http.get(`/test-cases/case-sets/${setId}/preview`, {
      params: targetPlatform ? { target_platform: targetPlatform } : undefined,
    }),

  // Excel 导入导出
  downloadTemplate: (): Promise<Blob> => http.get('/test-cases/export/template', { responseType: 'blob' }),
  importCases: (file: File, opts?: { document_id?: string; project_id?: string; module_id?: string }): Promise<any> => {
    const formData = new FormData()
    formData.append('file', file)
    const params = new URLSearchParams()
    if (opts?.document_id) params.append('document_id', opts.document_id)
    if (opts?.project_id) params.append('project_id', opts.project_id)
    if (opts?.module_id) params.append('module_id', opts.module_id)
    const qs = params.toString()
    return http.post(`/test-cases/import${qs ? `?${qs}` : ''}`, formData, {
      headers: { 'Content-Type': undefined },
    })
  },
  exportAll: (opts?: { project_id?: string; document_id?: string; module_id?: string }): Promise<Blob> => {
    const params = new URLSearchParams()
    if (opts?.project_id) params.append('project_id', opts.project_id)
    if (opts?.document_id) params.append('document_id', opts.document_id)
    if (opts?.module_id) params.append('module_id', opts.module_id)
    return http.get(`/test-cases/export?${params.toString()}`, { responseType: 'blob' })
  },
}

export const tmPlanApi = {
  list: (params?: { project_id?: string; status?: string; search?: string; skip?: number; limit?: number }): Promise<{ total: number; items: TestPlanItem[] }> =>
    http.get('/tm/plans', { params }),
  get: (planId: string): Promise<any> => http.get(`/tm/plans/${planId}`),
  create: (data: Record<string, any>): Promise<any> => http.post('/tm/plans', data),
  update: (planId: string, data: Record<string, any>): Promise<any> => http.put(`/tm/plans/${planId}`, data),
  delete: (planId: string): Promise<void> => http.delete(`/tm/plans/${planId}`),
  createRound: (planId: string, data: Record<string, any>): Promise<any> =>
    http.post(`/tm/plans/${planId}/rounds`, data),
  attachSuite: (planId: string, suiteId: string): Promise<any> =>
    http.post(`/tm/plans/${planId}/attach-suite`, { suite_id: suiteId }),
  includeRequirement: (
    planId: string,
    data: { requirement_id: string; sync_cases_to_open_rounds?: boolean }
  ): Promise<{ plan_id: string; requirement_id: string; added_cases: number; synced_rounds: number }> =>
    http.post(`/tm/plans/${planId}/include-requirement`, data),
}

export const tmEvidenceApi = {
  upload: (file: File): Promise<{ filename: string; url: string; size: number }> => {
    const fd = new FormData()
    fd.append('file', file)
    return http.post('/tm/suites/upload-evidence', fd, {
      headers: { 'Content-Type': undefined },
    })
  },
}

export const tmSuiteApi = {
  get: (suiteId: string): Promise<any> => http.get(`/tm/suites/${suiteId}`),
  update: (suiteId: string, data: Record<string, any>): Promise<any> => http.put(`/tm/suites/${suiteId}`, data),
  delete: (suiteId: string): Promise<void> => http.delete(`/tm/suites/${suiteId}`),
  getCases: (suiteId: string): Promise<any[]> => http.get(`/tm/suites/${suiteId}/cases`),
  getStatistics: (suiteId: string): Promise<any> => http.get(`/tm/suites/${suiteId}/statistics`),
  addCases: (suiteId: string, caseIds: string[]): Promise<any> =>
    http.post(`/tm/suites/${suiteId}/cases/batch`, { case_ids: caseIds }),
  addCasesFromSet: (suiteId: string, data: { case_set_id: string; assignee_id?: string | null }): Promise<any> =>
    http.post(`/tm/suites/${suiteId}/cases/from-set`, data),
  removeCase: (suiteId: string, suiteCaseId: string): Promise<any> =>
    http.delete(`/tm/suites/${suiteId}/cases/${suiteCaseId}`),
  updateSuiteCase: (suiteId: string, suiteCaseId: string, data: Record<string, any>): Promise<any> =>
    http.put(`/tm/suites/${suiteId}/cases/${suiteCaseId}`, data),
  batchUpdateCases: (suiteId: string, data: Record<string, any>): Promise<any> =>
    http.put(`/tm/suites/${suiteId}/cases/batch`, data),
  syncCaseSnapshot: (suiteId: string, suiteCaseId: string): Promise<any> =>
    http.post(`/tm/suites/${suiteId}/cases/${suiteCaseId}/sync-snapshot`),
  getCaseLinks: (suiteId: string, suiteCaseId: string): Promise<{ defects: any[]; automations: any[] }> =>
    http.get(`/tm/suites/${suiteId}/cases/${suiteCaseId}/links`),
  getWorkload: (suiteId: string): Promise<any> => http.get(`/tm/suites/${suiteId}/workload`),
  smartAssign: (suiteId: string, data: { mode: 'even' | 'by_module'; user_ids: string[]; only_unassigned?: boolean; only_unexecuted?: boolean }): Promise<any> =>
    http.post(`/tm/suites/${suiteId}/smart-assign`, data),
  createRetestRound: (
    suiteId: string,
    data: {
      name?: string
      include_statuses?: string[]
      include_retest?: boolean
      include_unrunnable?: boolean
      inherit_assignees?: boolean
      build_ref?: string
      target_url?: string
    }
  ): Promise<any> => http.post(`/tm/suites/${suiteId}/retest-round`, data),
  getCloseCheck: (suiteId: string): Promise<any> => http.get(`/tm/suites/${suiteId}/close-check`),
  closeSuite: (suiteId: string, data: { force?: boolean; writeback_deprecated?: boolean; reason?: string }): Promise<any> =>
    http.post(`/tm/suites/${suiteId}/close`, data),
  compareRounds: (suiteId: string, baseSuiteId?: string): Promise<any> =>
    http.get(`/tm/suites/${suiteId}/compare`, { params: baseSuiteId ? { base_suite_id: baseSuiteId } : undefined }),
  getAIReviewBuckets: (suiteId: string): Promise<any> => http.get(`/tm/suites/${suiteId}/ai-review-buckets`),
  submitAIReview: (suiteId: string, data: { suite_case_ids: string[]; action: 'confirm' | 'reject' | 'waive'; reason?: string }): Promise<any> =>
    http.post(`/tm/suites/${suiteId}/ai-review`, data),
  getAIDispatchPrecheck: (suiteId: string): Promise<any> => http.get(`/tm/suites/${suiteId}/ai-dispatch-precheck`),
  dispatchToClaude: (suiteId: string, data: Record<string, any>): Promise<any> =>
    http.post(`/tm/suites/${suiteId}/ai-dispatch`, data),
  stopClaudeDispatch: (suiteId: string): Promise<any> =>
    http.post(`/tm/suites/${suiteId}/ai-stop`),
}

export const tmDeviceApi = {
  list: (params?: { project_id?: string; platform?: string; scope?: string; search?: string }): Promise<{ total: number; items: TestDeviceItem[] }> =>
    http.get('/tm/devices', { params }),
  create: (data: Record<string, any>): Promise<TestDeviceItem> => http.post('/tm/devices', data),
  update: (deviceId: string, data: Record<string, any>): Promise<TestDeviceItem> =>
    http.put(`/tm/devices/${deviceId}`, data),
  delete: (deviceId: string): Promise<void> => http.delete(`/tm/devices/${deviceId}`),
  getHostCapabilities: (): Promise<any> => http.get('/tm/devices/host-capabilities'),
  discover: (data: { server_id: string; auto_register?: boolean; project_id?: string | null }): Promise<any> =>
    http.post('/tm/devices/discover', data),
  probeRaw: (data: { host_server_id?: string | null; platform: string; device_uid: string; connection_uri?: string | null }): Promise<any> =>
    http.post('/tm/devices/probe', data),
  probeDevice: (deviceId: string): Promise<any> => http.post(`/tm/devices/${deviceId}/probe`),
  forceUnlock: (deviceId: string): Promise<any> => http.post(`/tm/devices/${deviceId}/force-unlock`),
}

export const tmSelfTestApi = {
  list: (params?: { project_id?: string; plan_id?: string; status?: string; platform_type?: string; mine_only?: boolean; search?: string }): Promise<{ total: number; items: SelfTestRecord[] }> =>
    http.get('/tm/self-tests', { params }),
  get: (id: string): Promise<SelfTestRecord> => http.get(`/tm/self-tests/${id}`),
  create: (data: Record<string, any>): Promise<SelfTestRecord> => http.post('/tm/self-tests', data),
  update: (id: string, data: Record<string, any>): Promise<SelfTestRecord> => http.put(`/tm/self-tests/${id}`, data),
  delete: (id: string): Promise<void> => http.delete(`/tm/self-tests/${id}`),
  aiGenerateChecklist: (data: { requirement_text?: string; change_summary?: string; platform_type?: string; doc_id?: string | null; count?: number }): Promise<{ items: Array<{ title: string; steps: string; expected: string; priority: string }>; model_name: string }> =>
    http.post('/tm/self-tests/ai-generate-checklist', data, { timeout: 120000 }),
  addItems: (id: string, data: Record<string, any>): Promise<{ added_count: number }> =>
    http.post(`/tm/self-tests/${id}/items`, data),
  updateItem: (id: string, itemId: string, data: Record<string, any>): Promise<{ item: SelfTestItemRow; self_test_status: string }> =>
    http.put(`/tm/self-tests/${id}/items/${itemId}`, data),
  deleteItem: (id: string, itemId: string): Promise<void> => http.delete(`/tm/self-tests/${id}/items/${itemId}`),
  submit: (id: string, data: { build_ref?: string; delivery_artifact_json?: Record<string, any>; submit_note?: string; allow_partial?: boolean }): Promise<SelfTestRecord> =>
    http.post(`/tm/self-tests/${id}/submit`, data),
  accept: (id: string, data: { create_suite?: boolean; suite_name?: string; owner_id?: string }): Promise<SelfTestRecord & { created_suite_id?: string | null }> =>
    http.post(`/tm/self-tests/${id}/accept`, data),
  reject: (id: string, data: { reject_reason: string }): Promise<SelfTestRecord> =>
    http.post(`/tm/self-tests/${id}/reject`, data),
}

export const tmReportApi = {
  list: (params?: { project_id?: string; plan_id?: string; status?: string; search?: string }): Promise<{ total: number; items: TestReportRecord[] }> =>
    http.get('/tm/reports', { params }),
  get: (id: string): Promise<TestReportRecord> => http.get(`/tm/reports/${id}`),
  create: (data: Record<string, any>): Promise<TestReportRecord> => http.post('/tm/reports', data),
  update: (id: string, data: Record<string, any>): Promise<TestReportRecord> => http.put(`/tm/reports/${id}`, data),
  delete: (id: string): Promise<void> => http.delete(`/tm/reports/${id}`),
  refresh: (id: string): Promise<TestReportRecord> => http.post(`/tm/reports/${id}/refresh`),
  aiAnalyze: (id: string, data?: { model_id?: string; overwrite_draft_md?: boolean }): Promise<{ conclusion_md: string; risks_md: string; next_actions_md: string; executive_one_liner: string; model_name: string }> =>
    http.post(`/tm/reports/${id}/ai-analyze`, data || { overwrite_draft_md: true }, { timeout: 120000 }),
  publish: (id: string, data?: { release_decision?: string; conclusion_md?: string; risks_md?: string; next_actions_md?: string; notify_user_ids?: string[] }): Promise<TestReportRecord> =>
    http.post(`/tm/reports/${id}/publish`, data || {}),
  createShare: (id: string, data: { expires_in: '7d' | '30d' | 'never'; passcode?: string }): Promise<{ enabled: boolean; token: string; share_url: string; expires_at?: string | null; has_passcode: boolean }> =>
    http.post(`/tm/reports/${id}/share`, data),
  revokeShare: (id: string): Promise<{ revoked: boolean }> => http.delete(`/tm/reports/${id}/share`),
}

// 受控脱敏外链免登录客户端（独立 axios 实例，严禁触发全局登录跳转，并规范化 422 错误数组）
const publicHttp = axios.create({ baseURL: '/api/v1', timeout: 20000 })
publicHttp.interceptors.response.use(
  (r) => r,
  (err) => {
    const d = err?.response?.data?.detail
    if (Array.isArray(d)) {
      err.response.data.detail = d.map((x: any) => (typeof x === 'string' ? x : x?.msg || JSON.stringify(x))).join('；')
    }
    return Promise.reject(err)
  }
)
export const tmPublicReportApi = {
  get: async (token: string): Promise<any> => {
    const res = await publicHttp.get(`/public/share/reports/${encodeURIComponent(token)}`)
    return res.data
  },
  verify: async (token: string, passcode: string): Promise<any> => {
    const res = await publicHttp.post(`/public/share/reports/${encodeURIComponent(token)}/verify`, { passcode })
    return res.data
  },
}
