/**
 * 缺陷管理 API（归属 modules/work-items/defects）
 */

import http from '@/api/index'

// ---------- 类型定义 ----------

export interface DefectModule {
  id: string
  name: string
  parent_id?: string
  sort_order: number
  children?: DefectModule[]
  parent?: DefectModule
  created_at: string
  updated_at: string
}

export interface DefectFieldConfig {
  id: string
  field_key: string
  field_name: string
  field_type: 'input' | 'select' | 'multi_select' | 'date' | 'textarea'
  options?: string[]
  is_filterable: boolean
  is_required: boolean
  sort_order: number
}

export interface DefectState {
  id: string
  name: string
  color: string
  is_default: boolean
  is_closed: boolean
  include_in_di: boolean
  sort_order: number
  is_unsolved: boolean
  responsible_role?: string
}

export interface DefectSeverity {
  id: string
  name: string
  weight: number
  color: string
  sort_order: number
}

export interface DefectWorkflowRule {
  id: string
  from_state: string
  to_state: string
  allowed_group_codes: string[]
}

export interface DefectTemplate {
  id: string
  name: string
  content: string
  is_default: boolean
}

export interface DefectNotificationConfig {
  id: string
  event_type: string
  template_content: string | null
  enabled: boolean
  extra_config?: {
    time?: string
    format?: 'text' | 'interactive'
  }
}

export interface UserDefectPreference {
  user_id: string
  tenant_id: string
  todo_reminder_enabled: boolean
  custom_views_config?: Record<string, any> | null
}

export interface UserDefectView {
  id: string
  user_id: string
  tenant_id: string
  name: string
  filter_query: Record<string, any>
  is_public: boolean
  created_at: string
  updated_at: string
  creator_name?: string
}

export interface AttachmentInfo {
  url: string
  name: string
  exists: boolean
}

export interface UserBrief {
  id: string
  username: string
  full_name?: string
}

export interface VersionBrief {
  id: string
  version_number: string
  version_name: string
}

export interface DefectHistory {
  id: string
  from_status?: string
  to_status: string
  comment?: string
  operator?: UserBrief
  created_at: string
}

export interface DefectComment {
  id: string
  defect_id: string
  user_id?: string
  parent_id?: string | null
  is_deleted?: boolean
  deleted_at?: string | null
  deleted_by?: UserBrief | null
  edited_at?: string | null
  edited_by?: UserBrief | null
  content: string
  created_at: string
  updated_at: string
  user?: UserBrief
}

export interface WorkItemLink {
  id: string
  source_type: string
  source_id: string
  source_project_id?: string | null
  target_type: string
  target_id: string
  target_project_id?: string | null
  relation_type: string
  target_meta: Record<string, any>
  created_by?: string | null
  created_at: string
}

export interface WorkItemLinkCreatePayload {
  target_type: string
  target_id: string
  relation_type?: string
  target_project_id?: string | null
  target_meta?: Record<string, any>
}

export interface Defect {
  id: string
  defect_num?: string
  tenant_id: string
  project_id: string
  module_id?: string
  title: string
  description?: string
  status: string
  severity: string
  assignee_ids?: string[]
  tester_ids?: string[]
  developer_ids?: string[]
  reporter_id?: string
  affected_version_id?: string
  fix_version_id?: string
  project_manager_ids?: string[]
  product_manager_ids?: string[]
  root_cause?: string
  commit_records?: string
  fix_suggestion?: string
  due_date?: string | null
  attachments: string[]
  attachment_details?: AttachmentInfo[]
  custom_data: Record<string, any>
  resolved_at?: string
  created_at: string
  updated_at: string
  module?: DefectModule
  assignees?: UserBrief[]
  testers?: UserBrief[]
  developers?: UserBrief[]
  project_managers?: UserBrief[]
  product_managers?: UserBrief[]
  reporter?: UserBrief
  affected_version?: VersionBrief
  fix_version?: VersionBrief
  histories: DefectHistory[]
  comments: DefectComment[]
  comment_count?: number
}

export interface UserStatusDistribution {
  name: string
  status_data: Record<string, number>
}

export interface DefectSummary {
  total: number
  unclosed: number
  serious: number
  resolved: number
  closed: number
  di_value: number
}

// ---------- API ----------

export const defectConfigApi = {
  // 模块配置
  getModules: () =>
    http.get('/defects/config/modules') as Promise<DefectModule[]>,
  createModule: (data: any) => http.post('/defects/config/modules', data) as Promise<DefectModule>,
  updateModule: (id: string, data: any) => http.put(`/defects/config/modules/${id}`, data) as Promise<DefectModule>,
  deleteModule: (id: string) => http.delete(`/defects/config/modules/${id}`),

  // 自定义字段
  getFields: () =>
    http.get('/defects/config/fields') as Promise<DefectFieldConfig[]>,
  createField: (data: any) => http.post('/defects/config/fields', data) as Promise<DefectFieldConfig>,
  updateField: (id: string, data: any) => http.put(`/defects/config/fields/${id}`, data) as Promise<DefectFieldConfig>,
  deleteField: (id: string) => http.delete(`/defects/config/fields/${id}`),

  // 状态字典
  getStates: () =>
    http.get('/defects/config/states') as Promise<DefectState[]>,
  createState: (data: any) => http.post('/defects/config/states', data) as Promise<DefectState>,
  updateState: (id: string, data: any) => http.put(`/defects/config/states/${id}`, data) as Promise<DefectState>,
  deleteState: (id: string) => http.delete(`/defects/config/states/${id}`),
  reorderStates: (stateIds: string[]) => http.post('/defects/config/states/reorder', stateIds),
  initDefaultStates: () =>
    http.post('/defects/config/states/init', null),

  // 严重程度
  getSeverities: () =>
    http.get('/defects/config/severities') as Promise<DefectSeverity[]>,
  createSeverity: (data: any) => http.post('/defects/config/severities', data) as Promise<DefectSeverity>,
  updateSeverity: (id: string, data: any) => http.put(`/defects/config/severities/${id}`, data) as Promise<DefectSeverity>,
  deleteSeverity: (id: string) => http.delete(`/defects/config/severities/${id}`),
  initDefaultSeverities: () =>
    http.post('/defects/config/severities/init', null),

  // 工作流规则
  getWorkflowRules: () =>
    http.get('/defects/config/workflow-rules') as Promise<DefectWorkflowRule[]>,
  createWorkflowRule: (data: any) => http.post('/defects/config/workflow-rules', data) as Promise<DefectWorkflowRule>,
  updateWorkflowRule: (id: string, data: any) =>
    http.put(`/defects/config/workflow-rules/${id}`, data) as Promise<DefectWorkflowRule>,
  deleteWorkflowRule: (id: string) => http.delete(`/defects/config/workflow-rules/${id}`),

  // 描述模板
  getTemplates: () =>
    http.get('/defects/config/templates') as Promise<DefectTemplate[]>,
  createTemplate: (data: any) => http.post('/defects/config/templates', data) as Promise<DefectTemplate>,
  updateTemplate: (id: string, data: any) => http.put(`/defects/config/templates/${id}`, data) as Promise<DefectTemplate>,
  deleteTemplate: (id: string) => http.delete(`/defects/config/templates/${id}`),

  // 通知配置
  getNotificationConfigs: () =>
    http.get('/defects/config/notification-configs') as Promise<DefectNotificationConfig[]>,
  updateNotificationConfig: (eventType: string, data: Partial<DefectNotificationConfig>) =>
    http.put(`/defects/config/notification-configs/${eventType}`, data) as Promise<DefectNotificationConfig>,
}

export const defectApi = {
  // 缺陷 CRUD
  list: (params: {
    project_id?: string
    status?: string | string[]
    severity?: string | string[]
    module_id?: string
    assignee_id?: string
    tester_id?: string
    developer_id?: string
    affected_version_id?: string
    fix_version_id?: string
    keyword?: string
    defect_num?: string
    scope?: string
    exclude_closed?: boolean
    overdue_only?: boolean
    skip?: number
    limit?: number
    [key: string]: any
  }) => http.get('/defects', { params }) as Promise<{ items: Defect[]; total: number }>,
  get: (id: string) => http.get(`/defects/${id}`) as Promise<Defect>,
  create: (data: any) => http.post('/defects', data) as Promise<Defect>,
  update: (id: string, data: any) => http.put(`/defects/${id}`, data) as Promise<Defect>,
  delete: (id: string) => http.delete(`/defects/${id}`),
  batchUpdate: (data: {
    defect_ids: string[]
    assignee_ids?: string[]
    severity?: string
    status?: string
    comment?: string
    notify?: boolean
  }) =>
    http.post('/defects/batch-update', data) as Promise<{
      succeeded_ids: string[]
      failed: { id: string; defect_num?: string; reason: string }[]
    }>,

  // 状态流转
  transitionStatus: (id: string, targetStatus: string, comment?: string, notify: boolean = true) =>
    http.put(`/defects/${id}/status`, { to_status: targetStatus, comment, notify }) as Promise<Defect>,

  // 附件上传 - 限 100MB
  uploadAttachment: (file: File, config?: any) => {
    const formData = new FormData()
    formData.append('file', file)
    return http.post('/defects/upload', formData, {
      headers: { 'Content-Type': undefined },
      ...config,
    }) as Promise<{ filename: string; url: string }>
  },

  // 评论/备注接口（支持 parentId 父子层级回复）
  createComment: (defectId: string, content: string, parentId?: string | null) =>
    http.post(`/defects/${defectId}/comments`, {
      content,
      ...(parentId ? { parent_id: parentId } : {}),
    }) as Promise<DefectComment>,
  getComments: (defectId: string) =>
    http.get(`/defects/${defectId}/comments`) as Promise<DefectComment[]>,
  updateComment: (defectId: string, commentId: string, content: string) =>
    http.put(`/defects/${defectId}/comments/${commentId}`, { content }) as Promise<DefectComment>,
  deleteComment: (defectId: string, commentId: string) =>
    http.delete(`/defects/${defectId}/comments/${commentId}`) as Promise<DefectComment>,

  // 跨模块弱关联（work_item_links）
  getLinks: (defectId: string) =>
    http.get(`/defects/${defectId}/links`) as Promise<WorkItemLink[]>,
  createLink: (defectId: string, data: WorkItemLinkCreatePayload) =>
    http.post(`/defects/${defectId}/links`, data) as Promise<WorkItemLink>,
  deleteLink: (defectId: string, linkId: string) =>
    http.delete(`/defects/${defectId}/links/${linkId}`),

  // 度量
  getTrend: (projectId: string, days = 30) =>
    http.get('/defects/metrics/trend', { params: { project_id: projectId, days } }) as Promise<any>,
  getModuleDistribution: (projectId: string) =>
    http.get('/defects/metrics/module-distribution', { params: { project_id: projectId } }) as Promise<any>,
  getVersionDistribution: (projectId: string) =>
    http.get('/defects/metrics/version-distribution', { params: { project_id: projectId } }) as Promise<any>,
  getSummary: (projectId: string) =>
    http.get('/defects/metrics/summary', { params: { project_id: projectId } }) as Promise<DefectSummary>,
  getSeverityDistribution: (projectId: string, mode: 'unsolved' | 'unclosed' = 'unclosed') =>
    http.get('/defects/metrics/severity-distribution', {
      params: { project_id: projectId, mode },
    }) as Promise<{ name: string; value: number }[]>,
  getResponsibleDistribution: (projectId: string, mode: 'unsolved' = 'unsolved') =>
    http.get('/defects/metrics/responsible-distribution', {
      params: { project_id: projectId, mode },
    }) as Promise<UserStatusDistribution[]>,
  getStatusDistribution: (projectId: string) =>
    http.get('/defects/metrics/status-distribution', {
      params: { project_id: projectId },
    }) as Promise<{ name: string; value: number }[]>,

  // 附件管理（管理员）
  getAttachmentStats: () =>
    http.get('/defects/attachments/stats') as Promise<{
      total_size: number
      total_files: number
      months: { month: string; size: number; files: number }[]
    }>,
  cleanupAttachments: (monthsAgo: number) =>
    http.delete('/defects/attachments/cleanup', {
      params: { months_ago: monthsAgo },
    }) as Promise<{ deleted_files: number; freed_size: number; deleted_months: string[] }>,

  // 主动通知
  notifyAssignee: (id: string) => http.post(`/defects/${id}/notify`, null),

  // 个人偏好
  getMyPreference: () => http.get('/defects/my-preference') as Promise<UserDefectPreference>,
  updateMyPreference: (data: Partial<UserDefectPreference>) =>
    http.put('/defects/my-preference', data) as Promise<UserDefectPreference>,

  // 自定义视图
  getCustomViews: () => http.get('/defects/custom-views') as Promise<UserDefectView[]>,
  getCustomViewDetail: (id: string) => http.get(`/defects/custom-views/${id}`) as Promise<UserDefectView>,
  createCustomView: (data: { name: string; filter_query: Record<string, any>; is_public?: boolean }) =>
    http.post('/defects/custom-views', data) as Promise<UserDefectView>,
  updateCustomView: (id: string, data: { name: string; filter_query: Record<string, any>; is_public?: boolean }) =>
    http.put(`/defects/custom-views/${id}`, data) as Promise<UserDefectView>,
  deleteCustomView: (id: string) => http.delete(`/defects/custom-views/${id}`),
}
