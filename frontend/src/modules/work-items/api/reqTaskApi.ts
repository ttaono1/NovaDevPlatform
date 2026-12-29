/**
 * 工作项域：需求池（REQ-xxx）、3 级父子任务（TASK-xxx）、需求变更（CR）、工时日志、通用附件与 3 级评论 API 客户端
 */
import http from '@/api/index'

export interface UserBriefItem {
  id: string
  username: string
  full_name?: string | null
  avatar_url?: string | null
}

export interface WIAttachmentItem {
  url: string
  filename: string
  size?: number
  content_type?: string
  uploaded_at?: string
  uploaded_by?: string
}

export interface WICheckItem {
  id: string
  title: string
  done: boolean
}

export interface WIWorklogItem {
  id: string
  task_id: string
  user_id?: string | null
  user?: UserBriefItem | null
  work_date: string
  hours: number
  note?: string | null
  created_at?: string | null
}

export interface WIHistoryItem {
  id: string
  entity_type: 'requirement' | 'task'
  entity_id: string
  action_type: string
  field_changes: Array<{ field: string; label: string; old?: string; new?: string }>
  summary?: string | null
  operator_id?: string | null
  operator?: UserBriefItem | null
  created_at?: string | null
}

export interface WILinkItem {
  id: string
  source_type: string
  source_id: string
  source_project_id?: string | null
  relation_type: string
  target_type: string
  target_id: string
  target_project_id?: string | null
  target_meta: Record<string, any>
  created_at?: string | null
}

export interface WIRequirementChangeItem {
  id: string
  requirement_id: string
  change_version: number
  change_code: string
  change_type: string
  change_type_label: string
  reason: string
  impact_summary?: string | null
  impact_hours?: number | null
  impact_days?: number | null
  before_snapshot: Record<string, any>
  after_snapshot: Record<string, any>
  status: 'pending' | 'approved' | 'rejected'
  proposer_id?: string | null
  proposer?: UserBriefItem | null
  approver_id?: string | null
  approver?: UserBriefItem | null
  approved_at?: string | null
  approve_note?: string | null
  created_at?: string | null
}

export interface WITaskItem {
  id: string
  seq: number
  task_code: string
  project_id?: string | null
  requirement_id?: string | null
  requirement_code?: string | null
  requirement_title?: string | null
  parent_id?: string | null
  parent_code?: string | null
  parent_title?: string | null
  depth?: number
  can_add_subtask?: boolean
  subtask_total?: number
  subtask_done?: number
  subtask_hours_total?: number
  version_id?: string | null
  sprint_id?: string | null
  milestone_id?: string | null
  title: string
  description?: string | null
  task_type: string
  priority: string
  status: string
  platform_tag?: string | null
  assignee_id?: string | null
  reporter_id?: string | null
  assignee?: UserBriefItem | null
  reporter?: UserBriefItem | null
  estimate_hours?: number | null
  actual_hours?: number | null
  story_points: number
  planned_start?: string | null
  planned_end?: string | null
  completed_at?: string | null
  is_overdue?: boolean
  tags?: string[]
  attachments?: WIAttachmentItem[]
  watcher_ids?: string[]
  checklist_json?: WICheckItem[]
  checklist_total?: number
  checklist_done?: number
  is_blocked?: boolean
  blocked_reason?: string | null
  branch_name?: string | null
  pr_url?: string | null
  commit_records?: string | null
  worklog_count?: number
  comment_count: number
  can_edit?: boolean
  all_dev_tasks_done?: boolean
  created_at?: string | null
  updated_at?: string | null
  // 详情聚合字段
  ancestors?: Array<{ id: string; task_code: string; title: string; status: string }>
  subtasks?: Array<WITaskItem & { children?: WITaskItem[] }>
  children?: WITaskItem[]
  parent_requirement?: { id: string; req_code: string; title: string; status: string; priority: string; spec_version: number } | null
  worklogs?: WIWorklogItem[]
  links?: WILinkItem[]
  histories?: WIHistoryItem[]
}

export interface WIRequirementItem {
  id: string
  seq: number
  req_code: string
  project_id?: string | null
  version_id?: string | null
  sprint_id?: string | null
  milestone_id?: string | null
  parent_id?: string | null
  parent_code?: string | null
  parent_title?: string | null
  children_count?: number
  requirement_doc_id?: string | null
  title: string
  description?: string | null
  req_type: string
  source?: string
  business_value?: string
  priority: string
  status: string
  owner_id?: string | null
  dev_owner_id?: string | null
  qa_owner_id?: string | null
  owner?: UserBriefItem | null
  dev_owner?: UserBriefItem | null
  qa_owner?: UserBriefItem | null
  estimate_hours?: number | null
  tasks_hours_total?: number
  story_points: number
  planned_start?: string | null
  planned_end?: string | null
  actual_end?: string | null
  is_overdue?: boolean
  platform_tags: string[]
  tags?: string[]
  attachments?: WIAttachmentItem[]
  watcher_ids?: string[]
  acceptance_criteria: Array<{ id?: string; title: string; done?: boolean }>
  acceptance_total?: number
  acceptance_done?: number
  is_scope_change: boolean
  review_status?: string
  review_note?: string | null
  reviewed_by_id?: string | null
  reviewed_by?: UserBriefItem | null
  reviewed_at?: string | null
  spec_version?: number
  change_count?: number
  pending_change_count?: number
  task_total: number
  task_done: number
  dev_task_total?: number
  dev_task_done?: number
  qa_task_total?: number
  qa_task_done?: number
  defect_total: number
  open_defect_count: number
  case_total?: number
  case_passed?: number
  case_failed?: number
  tasks_preview: WITaskItem[]
  comment_count: number
  can_edit?: boolean
  created_at?: string | null
  updated_at?: string | null
  // 详情聚合字段
  children?: Array<{ id: string; req_code: string; title: string; status: string; priority: string; estimate_hours: number; owner?: UserBriefItem | null }>
  linked_defects?: Array<{ id: string; defect_num: string; title: string; severity: string; status: string }>
  linked_cases?: Array<{ id: string; case_number: string; title: string; priority: string; module?: string; platforms?: string[]; latest_status: string }>
  linked_self_tests?: Array<{ id: string; self_test_code: string; name: string; status: string; platform_type?: string; build_ref?: string }>
  linked_doc?: { id: string; title: string; code?: string; link?: string; version?: string | number; updated_at?: string } | null
  links?: WILinkItem[]
  changes?: WIRequirementChangeItem[]
  histories?: WIHistoryItem[]
}

export interface WICommentItem {
  id: string
  entity_type: 'requirement' | 'task'
  entity_id: string
  parent_id?: string | null
  content: string
  mentioned_user_ids: string[]
  author_id?: string | null
  author?: UserBriefItem | null
  is_deleted?: boolean
  deleted_at?: string | null
  deleted_by?: UserBriefItem | null
  edited_at?: string | null
  edited_by?: UserBriefItem | null
  created_at?: string | null
  updated_at?: string | null
}

export const REQ_STATUS_OPTIONS = [
  { value: 'draft', label: '草稿', color: 'default' },
  { value: 'reviewing', label: '评审中', color: 'processing' },
  { value: 'ready', label: '待研发', color: 'cyan' },
  { value: 'in_progress', label: '研发中', color: 'blue' },
  { value: 'testing', label: '测试中', color: 'purple' },
  { value: 'accepted', label: '已验收', color: 'green' },
  { value: 'released', label: '已上线', color: 'success' },
  { value: 'rejected', label: '已拒绝', color: 'default' },
]

export const REQ_TYPE_OPTIONS = [
  { value: 'feature', label: '新功能', color: 'blue' },
  { value: 'enhancement', label: '体验优化', color: 'cyan' },
  { value: 'tech_debt', label: '技术债', color: 'orange' },
  { value: 'epic', label: '史诗 Epic', color: 'purple' },
]

export const REQ_SOURCE_OPTIONS = [
  { value: 'product_plan', label: '产品规划' },
  { value: 'customer', label: '客户反馈' },
  { value: 'internal', label: '内部优化' },
  { value: 'defect_derived', label: '缺陷衍生' },
  { value: 'tech_debt', label: '技术演进' },
]

export const REQ_VALUE_OPTIONS = [
  { value: 'high', label: '高价值', color: 'red' },
  { value: 'medium', label: '中价值', color: 'gold' },
  { value: 'low', label: '低价值', color: 'default' },
]

export const REQ_REVIEW_OPTIONS = [
  { value: 'pending', label: '待评审', color: 'default' },
  { value: 'approved', label: '评审通过', color: 'green' },
  { value: 'changes_requested', label: '需补充修改', color: 'orange' },
  { value: 'rejected', label: '评审不通过', color: 'red' },
]

export const REQ_CHANGE_TYPE_OPTIONS = [
  { value: 'scope', label: '范围变更' },
  { value: 'schedule', label: '排期调整' },
  { value: 'acceptance', label: '验收标准变更' },
  { value: 'design', label: '交互/方案变更' },
  { value: 'priority', label: '优先级调整' },
  { value: 'cancel', label: '需求裁剪/取消' },
]

export const TASK_STATUS_OPTIONS = [
  { value: 'todo', label: '待开始', color: 'default' },
  { value: 'in_progress', label: '进行中', color: 'blue' },
  { value: 'in_review', label: '评审/联调', color: 'purple' },
  { value: 'done', label: '已完成', color: 'green' },
  { value: 'cancelled', label: '已取消', color: 'default' },
]

export const TASK_TYPE_OPTIONS = [
  { value: 'dev', label: '研发任务', color: 'blue' },
  { value: 'test', label: '测试任务', color: 'purple' },
  { value: 'design', label: '设计任务', color: 'cyan' },
  { value: 'ops', label: '运维/支持', color: 'orange' },
  { value: 'doc', label: '文档任务', color: 'geekblue' },
]

export const PLATFORM_TAG_OPTIONS = [
  { value: 'web', label: 'Web 前端' },
  { value: 'android', label: 'Android' },
  { value: 'ios', label: 'iOS' },
  { value: 'backend', label: '后端服务' },
  { value: 'api', label: '接口联调' },
  { value: 'qa', label: '测试验证' },
]

export const LINK_RELATION_OPTIONS = [
  { value: 'relates_to', label: '相关联' },
  { value: 'blocks', label: '阻塞于/阻塞' },
  { value: 'generated_from', label: '衍生自' },
  { value: 'fixes', label: '修复/实现' },
]

export const workItemAttachmentApi = {
  upload: async (file: File): Promise<WIAttachmentItem> => {
    const form = new FormData()
    form.append('file', file)
    return http.post('/work-items/attachments/upload', form, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 120000,
    })
  },
}

export const requirementApi = {
  list: (params?: Record<string, any>): Promise<{ items: WIRequirementItem[]; total: number; facets?: Record<string, number> }> =>
    http.get('/requirements', { params }),
  listPrdDocs: (params?: { project_id?: string | null; keyword?: string }): Promise<Array<{ id: string; title: string; code?: string; link?: string; version?: number; project_id?: string | null }>> =>
    http.get('/requirements/prd-docs', { params }),
  exportExcel: async (params?: Record<string, any>): Promise<void> => {
    const resp: any = await http.get('/requirements/export', {
      params,
      responseType: 'blob',
      timeout: 60000,
    })
    const blob = resp instanceof Blob ? resp : new Blob([resp], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `需求清单_${new Date().toISOString().slice(0, 10)}.xlsx`
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  },
  get: (id: string): Promise<WIRequirementItem> => http.get(`/requirements/${id}`),
  create: (data: any): Promise<WIRequirementItem> => http.post('/requirements', data),
  update: (id: string, data: any): Promise<WIRequirementItem> => http.put(`/requirements/${id}`, data),
  delete: (id: string): Promise<any> => http.delete(`/requirements/${id}`),
  batchUpdate: (data: any): Promise<{ updated: number }> => http.post('/requirements/batch-update', data),
  splitTasks: (id: string, data: { platforms?: string[]; tasks?: any[] }): Promise<{ created_count: number; tasks: WITaskItem[] }> =>
    http.post(`/requirements/${id}/split-tasks`, data),
  review: (id: string, data: { review_status: string; review_note?: string; auto_transition?: boolean }): Promise<WIRequirementItem> =>
    http.post(`/requirements/${id}/review`, data),
  listChanges: (id: string): Promise<WIRequirementChangeItem[]> => http.get(`/requirements/${id}/changes`),
  createChange: (id: string, data: any): Promise<WIRequirementChangeItem> => http.post(`/requirements/${id}/changes`, data),
  decideChange: (id: string, changeId: string, data: { decision: 'approved' | 'rejected'; approve_note?: string }): Promise<WIRequirementChangeItem> =>
    http.post(`/requirements/${id}/changes/${changeId}/decide`, data),
  listHistories: (id: string): Promise<WIHistoryItem[]> => http.get(`/requirements/${id}/histories`),
  listLinks: (id: string): Promise<WILinkItem[]> => http.get(`/requirements/${id}/links`),
  createLink: (id: string, data: any): Promise<WILinkItem> => http.post(`/requirements/${id}/links`, data),
  deleteLink: (id: string, linkId: string): Promise<any> => http.delete(`/requirements/${id}/links/${linkId}`),
  listComments: (id: string): Promise<WICommentItem[]> => http.get(`/requirements/${id}/comments`),
  createComment: (id: string, data: { content: string; parent_id?: string | null; mentioned_user_ids?: string[] }): Promise<WICommentItem> =>
    http.post(`/requirements/${id}/comments`, data),
  updateComment: (id: string, commentId: string, data: { content: string }): Promise<WICommentItem> =>
    http.put(`/requirements/${id}/comments/${commentId}`, data),
  deleteComment: (id: string, commentId: string): Promise<WICommentItem> =>
    http.delete(`/requirements/${id}/comments/${commentId}`),
}

export const taskApi = {
  list: (params?: Record<string, any>): Promise<{ items: WITaskItem[]; total: number; facets?: Record<string, number>; summary?: Record<string, number> }> =>
    http.get('/tasks', { params }),
  get: (id: string): Promise<WITaskItem> => http.get(`/tasks/${id}`),
  create: (data: any): Promise<WITaskItem> => http.post('/tasks', data),
  update: (id: string, data: any): Promise<WITaskItem> => http.put(`/tasks/${id}`, data),
  delete: (id: string): Promise<any> => http.delete(`/tasks/${id}`),
  batchUpdate: (data: any): Promise<{ updated: number }> => http.post('/tasks/batch-update', data),
  listWorklogs: (id: string): Promise<WIWorklogItem[]> => http.get(`/tasks/${id}/worklogs`),
  createWorklog: (id: string, data: { work_date?: string; hours: number; note?: string }): Promise<WIWorklogItem & { task_actual_hours: number }> =>
    http.post(`/tasks/${id}/worklogs`, data),
  deleteWorklog: (id: string, logId: string): Promise<{ status: string; task_actual_hours: number }> =>
    http.delete(`/tasks/${id}/worklogs/${logId}`),
  listHistories: (id: string): Promise<WIHistoryItem[]> => http.get(`/tasks/${id}/histories`),
  listLinks: (id: string): Promise<WILinkItem[]> => http.get(`/tasks/${id}/links`),
  createLink: (id: string, data: any): Promise<WILinkItem> => http.post(`/tasks/${id}/links`, data),
  deleteLink: (id: string, linkId: string): Promise<any> => http.delete(`/tasks/${id}/links/${linkId}`),
  listComments: (id: string): Promise<WICommentItem[]> => http.get(`/tasks/${id}/comments`),
  createComment: (id: string, data: { content: string; parent_id?: string | null; mentioned_user_ids?: string[] }): Promise<WICommentItem> =>
    http.post(`/tasks/${id}/comments`, data),
  updateComment: (id: string, commentId: string, data: { content: string }): Promise<WICommentItem> =>
    http.put(`/tasks/${id}/comments/${commentId}`, data),
  deleteComment: (id: string, commentId: string): Promise<WICommentItem> =>
    http.delete(`/tasks/${id}/comments/${commentId}`),
}
