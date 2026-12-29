/**
 * 工作项域：轻量业务需求（REQ-xxx）与研发任务（TASK-xxx）API 客户端
 */
import http from '@/api/index'

export interface UserBriefItem {
  id: string
  username: string
  full_name?: string | null
  avatar_url?: string | null
}

export interface WITaskItem {
  id: string
  seq: number
  task_code: string
  project_id?: string | null
  requirement_id?: string | null
  requirement_code?: string | null
  requirement_title?: string | null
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
  comment_count: number
  all_dev_tasks_done?: boolean
  created_at?: string | null
  updated_at?: string | null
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
  requirement_doc_id?: string | null
  title: string
  description?: string | null
  req_type: string
  priority: string
  status: string
  owner_id?: string | null
  dev_owner_id?: string | null
  qa_owner_id?: string | null
  owner?: UserBriefItem | null
  dev_owner?: UserBriefItem | null
  qa_owner?: UserBriefItem | null
  story_points: number
  planned_start?: string | null
  planned_end?: string | null
  actual_end?: string | null
  platform_tags: string[]
  acceptance_criteria: Array<{ id?: string; title: string; done?: boolean }>
  is_scope_change: boolean
  task_total: number
  task_done: number
  dev_task_total?: number
  dev_task_done?: number
  qa_task_total?: number
  qa_task_done?: number
  defect_total: number
  open_defect_count: number
  tasks_preview: WITaskItem[]
  linked_defects?: Array<{ id: string; defect_num: string; title: string; severity: string; status: string }>
  comment_count: number
  created_at?: string | null
  updated_at?: string | null
}

export interface WICommentItem {
  id: string
  entity_type: 'requirement' | 'task'
  entity_id: string
  parent_id?: string | null
  content: string
  mentioned_user_ids: string[]
  author?: UserBriefItem | null
  created_at?: string | null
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
]

export const PLATFORM_TAG_OPTIONS = [
  { value: 'web', label: 'Web 前端' },
  { value: 'android', label: 'Android' },
  { value: 'ios', label: 'iOS' },
  { value: 'backend', label: '后端服务' },
  { value: 'api', label: '接口联调' },
  { value: 'qa', label: '测试验证' },
]

export const requirementApi = {
  list: (params?: Record<string, any>): Promise<{ items: WIRequirementItem[]; total: number }> =>
    http.get('/requirements', { params }),
  get: (id: string): Promise<WIRequirementItem> => http.get(`/requirements/${id}`),
  create: (data: any): Promise<WIRequirementItem> => http.post('/requirements', data),
  update: (id: string, data: any): Promise<WIRequirementItem> => http.put(`/requirements/${id}`, data),
  delete: (id: string): Promise<any> => http.delete(`/requirements/${id}`),
  batchUpdate: (data: any): Promise<{ updated: number }> => http.post('/requirements/batch-update', data),
  splitTasks: (id: string, data: { platforms?: string[]; tasks?: any[] }): Promise<{ created_count: number; tasks: WITaskItem[] }> =>
    http.post(`/requirements/${id}/split-tasks`, data),
  listComments: (id: string): Promise<WICommentItem[]> => http.get(`/requirements/${id}/comments`),
  createComment: (id: string, data: { content: string; mentioned_user_ids?: string[] }): Promise<WICommentItem> =>
    http.post(`/requirements/${id}/comments`, data),
}

export const taskApi = {
  list: (params?: Record<string, any>): Promise<{ items: WITaskItem[]; total: number }> =>
    http.get('/tasks', { params }),
  get: (id: string): Promise<WITaskItem> => http.get(`/tasks/${id}`),
  create: (data: any): Promise<WITaskItem> => http.post('/tasks', data),
  update: (id: string, data: any): Promise<WITaskItem> => http.put(`/tasks/${id}`, data),
  delete: (id: string): Promise<any> => http.delete(`/tasks/${id}`),
  batchUpdate: (data: any): Promise<{ updated: number }> => http.post('/tasks/batch-update', data),
  listComments: (id: string): Promise<WICommentItem[]> => http.get(`/tasks/${id}/comments`),
  createComment: (id: string, data: { content: string; mentioned_user_ids?: string[] }): Promise<WICommentItem> =>
    http.post(`/tasks/${id}/comments`, data),
}
