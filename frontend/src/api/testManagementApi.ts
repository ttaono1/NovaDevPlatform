/**
 * 测试管理模块（test_management v2.6）专用前端 API 客户端
 *
 * 覆盖：
 * - 测试概览 3 层行动指挥台（/tm/overview/{action-queue,delivery-radar,insights}）
 * - 用例库升级接口（模块树 CRUD、动态回归集、飞书粘贴快录、连续评审与汇总通知、缺陷沉淀用例、执行历史/关联）
 */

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

  // Excel 导入导出（不强绑需求文档）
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
