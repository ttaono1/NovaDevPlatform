/**
 * 现代项目管理域前端 API 客户端（projects v2.4）
 */
import http from '@/api/index'
import type { Project, Version } from '@/types'

export interface ProjectTemplateItem {
  id: string
  name: string
  description?: string | null
  management_mode: string
  is_system: boolean
  milestones_count: number
  default_milestones_json: any[]
  default_gate_config_json: Record<string, any>
  default_checklist_json: any[]
  default_automation_json: Record<string, any>
}

export interface ProjectMemberItem {
  id: string
  project_id: string
  user_id: string
  role: 'project_owner' | 'project_admin' | 'member' | 'viewer' | string
  titles: string[]
  joined_at?: string | null
  user?: {
    id: string
    username: string
    full_name?: string | null
    email?: string | null
    avatar_url?: string | null
    is_superuser?: boolean
  } | null
}

export interface MilestoneNode {
  id: string
  node_type: string
  track: string
  editable: boolean
  name: string
  description?: string | null
  stage_type: string
  parallel_group?: string | null
  platform_tags: string[]
  depends_on_ids: string[]
  version_id?: string | null
  version_label?: string | null
  status: string
  raw_status?: string
  progress_pct: number
  delay_days: number
  stay_days: number
  owner_id?: string | null
  owner_name?: string | null
  planned_start?: string | null
  planned_end?: string | null
  planned_hours?: number | null
  baseline_end?: string | null
  actual_start?: string | null
  actual_end?: string | null
  sort_order: number
  checklist_json: Array<{
    id: string
    title: string
    required?: boolean
    done?: boolean
    link_url?: string | null
    checked_by?: string | null
    checked_at?: string | null
  }>
  deliverables_json: Array<{ title: string; url: string; doc_type?: string }>
  gate_binding_json?: Record<string, any> | null
  bound_test?: {
    instantiated: boolean
    test_plan_id?: string | null
    test_plan_code?: string | null
    test_plan_name?: string | null
    suite_id?: string | null
    suite_name?: string | null
    round_no?: number | null
    total_cases: number
    execution_rate: number
    pass_rate: number
    all_closed: boolean
  } | null
  linked_work_items?: {
    req_total: number
    req_done: number
    task_total: number
    task_done: number
    progress_pct: number
  } | null
  last_nudged_at?: string | null
}

export interface MasterPlanResponse {
  project: {
    id: string
    name: string
    code: string
    status: string
    progress_pct: number
    planned_start?: string | null
    planned_end?: string | null
    baseline_end?: string | null
    actual_start?: string | null
    actual_end?: string | null
  }
  today: string
  range_start: string
  range_end: string
  tracks: {
    project: MilestoneNode[]
    dev: any[]
    testing: any[]
  }
  versions: Array<{
    id: string
    version_number: string
    version_name: string
    status: string
    target_release_date?: string | null
    baseline_release_date?: string | null
    actual_release_date?: string | null
  }>
  collisions: Array<{
    source_id: string
    source_name: string
    target_id: string
    target_name: string
    overlap_start: string
    overlap_end: string
    squeeze_days: number
    label: string
  }>
}

export interface ExecutiveBriefResponse {
  facts: {
    project_id: string
    project_name: string
    project_code: string
    status: string
    health_status: 'green' | 'yellow' | 'red' | string
    system_health: 'green' | 'yellow' | 'red' | string
    health_override_mode: string
    health_reasons: Array<{ level: string; code: string; label: string; target_tab?: string; target_id?: string | null }>
    progress_pct: number
    planned_end_date?: string | null
    baseline_end_date?: string | null
    metrics: Record<string, any>
    collisions: any[]
    top_blockers: Array<{
      type: string
      entity_type?: 'requirement' | 'task' | 'defect' | string
      entity_id?: string
      severity: string
      title: string
      owner_name: string
      url: string
    }>
    latest_pulse?: { id: string; title: string; health_status: string; created_at?: string | null } | null
    generated_at: string
  }
  brief_md: string
  ai_powered: boolean
  ai_model?: string | null
  generated_at: string
}

export const projectWorkspaceApi = {
  // 项目列表与模板
  listProjects: (params?: {
    scope?: string
    health?: string
    keyword?: string
    include_archived?: boolean
    skip?: number
    limit?: number
  }): Promise<Project[]> => http.get('/projects', { params }),

  getProject: (id: string): Promise<Project> => http.get(`/projects/${id}`),
  createProject: (data: any): Promise<Project> => http.post('/projects', data),
  updateProject: (id: string, data: any): Promise<Project> => http.put(`/projects/${id}`, data),
  deleteCheck: (id: string): Promise<any> => http.get(`/projects/${id}/delete-check`),
  deleteProject: (id: string): Promise<void> => http.delete(`/projects/${id}`),
  toggleFavorite: (id: string): Promise<{ project_id: string; is_favorite: boolean }> =>
    http.post(`/projects/${id}/favorite`),

  // 模板
  listTemplates: (): Promise<ProjectTemplateItem[]> => http.get('/projects/templates'),
  createTemplate: (data: any): Promise<any> => http.post('/projects/templates', data),
  deleteTemplate: (id: string): Promise<any> => http.delete(`/projects/templates/${id}`),
  saveAsTemplate: (projectId: string, data: { name: string; description?: string }): Promise<any> =>
    http.post(`/projects/${projectId}/save-as-template`, data),
  applyTemplate: (projectId: string, templateId: string, initDefaultContainers = false): Promise<any> =>
    http.post(
      `/projects/${projectId}/apply-template/${templateId}`,
      { init_default_containers: initDefaultContainers },
      { params: { init_default_containers: initDefaultContainers } }
    ),

  // 基线 / 健康度 / 简报 / 甘特 / 待办 / 文档
  lockBaseline: (projectId: string, data: { reason?: string; reset_existing?: boolean; planned_end_date?: string | null }): Promise<any> =>
    http.post(`/projects/${projectId}/lock-baseline`, data),
  overrideHealth: (projectId: string, data: { mode: 'auto' | 'manual'; health_status?: string; reason?: string }): Promise<any> =>
    http.put(`/projects/${projectId}/health`, data),
  getExecutiveBrief: (projectId: string, params?: { refresh?: boolean; use_llm?: boolean }): Promise<ExecutiveBriefResponse> =>
    http.get(`/projects/${projectId}/executive-brief`, { params }),
  getMasterPlan: (projectId: string): Promise<MasterPlanResponse> =>
    http.get(`/projects/${projectId}/master-plan`),
  getMyTodos: (projectId: string): Promise<any> => http.get(`/projects/${projectId}/my-todos`),
  listDocuments: (projectId: string): Promise<any[]> => http.get(`/projects/${projectId}/documents`),

  // 质量门禁配置 & 确定性自动化选项
  getQualityGateConfig: (projectId: string): Promise<any> =>
    http.get(`/projects/${projectId}/quality-gate-config`),
  updateQualityGateConfig: (projectId: string, data: { config: Record<string, any>; bound_automation_json?: Record<string, any> }): Promise<any> =>
    http.put(`/projects/${projectId}/quality-gate-config`, data),
  listAutomationOptions: (): Promise<{ api_plans: any[]; ui_tasks: any[]; ui_comparisons: any[] }> =>
    http.get('/projects/automation-options'),

  // 成员与可见性
  listMembers: (projectId: string): Promise<ProjectMemberItem[]> => http.get(`/projects/${projectId}/members`),
  addMember: (projectId: string, data: { user_id: string; role: string; titles?: string[] }): Promise<ProjectMemberItem> =>
    http.post(`/projects/${projectId}/members`, data),
  batchImportMembers: (projectId: string, data: { user_ids?: string[]; group_id?: string; department_id?: string; role: string }): Promise<any> =>
    http.post(`/projects/${projectId}/members/batch`, data),
  updateMember: (projectId: string, userId: string, data: { role?: string; titles?: string[] }): Promise<ProjectMemberItem> =>
    http.put(`/projects/${projectId}/members/${userId}`, data),
  removeMember: (projectId: string, userId: string): Promise<any> =>
    http.delete(`/projects/${projectId}/members/${userId}`),
  transferOwner: (projectId: string, newOwnerUserId: string): Promise<any> =>
    http.post(`/projects/${projectId}/transfer-owner`, { new_owner_user_id: newOwnerUserId }),
  updateVisibility: (projectId: string, visibility: 'open' | 'members_only'): Promise<any> =>
    http.put(`/projects/${projectId}/visibility`, { visibility }),

  // 里程碑 / 节点流
  listMilestones: (projectId: string): Promise<MilestoneNode[]> => http.get(`/projects/${projectId}/milestones`),
  createMilestone: (projectId: string, data: any): Promise<MilestoneNode> =>
    http.post(`/projects/${projectId}/milestones`, data),
  updateMilestone: (projectId: string, milestoneId: string, data: any): Promise<MilestoneNode> =>
    http.put(`/projects/${projectId}/milestones/${milestoneId}`, data),
  toggleMilestoneChecklist: (projectId: string, milestoneId: string, data: { item_id: string; done: boolean; link_url?: string }): Promise<MilestoneNode> =>
    http.post(`/projects/${projectId}/milestones/${milestoneId}/checklist`, data),
  reorderMilestones: (projectId: string, orderedIds: string[]): Promise<any> =>
    http.post(`/projects/${projectId}/milestones/reorder`, { ordered_ids: orderedIds }),
  nudgeMilestone: (projectId: string, milestoneId: string, message?: string): Promise<any> =>
    http.post(`/projects/${projectId}/milestones/${milestoneId}/nudge`, { message }),
  deleteMilestone: (projectId: string, milestoneId: string): Promise<any> =>
    http.delete(`/projects/${projectId}/milestones/${milestoneId}`),
  instantiateMilestoneTest: (
    projectId: string,
    milestoneId: string,
    data: {
      mode?: 'auto' | 'new_plan' | 'bind_existing'
      plan_id?: string | null
      suite_id?: string | null
      name?: string
      suite_kind?: string
      platforms?: string[]
      requirement_ids?: string[]
      case_set_id?: string | null
      estimated_hours?: number | null
      owner_id?: string | null
    }
  ): Promise<{ milestone: MilestoneNode; instantiated: any }> =>
    http.post(`/projects/${projectId}/milestones/${milestoneId}/instantiate-test`, data),

  // 健康脉冲 / 变更审计 / 评论
  listUpdates: (projectId: string, limit = 30): Promise<any[]> =>
    http.get(`/projects/${projectId}/updates`, { params: { limit } }),
  draftPulse: (projectId: string): Promise<any> => http.post(`/projects/${projectId}/updates/draft`),
  createPulse: (projectId: string, data: { title: string; health_status: string; content_md: string; push_feishu: boolean }): Promise<any> =>
    http.post(`/projects/${projectId}/updates`, data),
  listActivities: (projectId: string, params?: { action_type?: string; actor_id?: string; limit?: number }): Promise<any[]> =>
    http.get(`/projects/${projectId}/activities`, { params }),
  listComments: (projectId: string, entityType: 'milestone' | 'pulse' | 'risk', entityId: string): Promise<any[]> =>
    http.get(`/projects/${projectId}/comments`, { params: { entity_type: entityType, entity_id: entityId } }),
  createComment: (projectId: string, data: { entity_type: 'milestone' | 'pulse' | 'risk'; entity_id: string; content: string; mentioned_user_ids?: string[] }): Promise<any> =>
    http.post(`/projects/${projectId}/comments`, data),

  // 版本发布中心与日历
  listVersions: (projectId?: string): Promise<Version[]> =>
    http.get('/versions', { params: projectId ? { project_id: projectId } : undefined }),
  getReleaseCalendar: (params?: { start_date?: string; end_date?: string; project_id?: string }): Promise<any[]> =>
    http.get('/versions/calendar', { params }),
  createVersion: (data: any): Promise<Version> => http.post('/versions', data),
  updateVersion: (id: string, data: any): Promise<Version> => http.put(`/versions/${id}`, data),
  deleteVersion: (id: string): Promise<any> => http.delete(`/versions/${id}`),
  copyVersion: (id: string, count = 1): Promise<Version[]> =>
    http.post(`/versions/${id}/copy`, null, { params: { count } }),
  getVersionQualityGate: (id: string): Promise<any> => http.get(`/versions/${id}/quality-gate`),
  publishVersion: (id: string, data: { force_override?: boolean; override_reason?: string; actual_release_date?: string; git_tag?: string; release_notes?: string; notify_feishu?: boolean }): Promise<any> =>
    http.post(`/versions/${id}/publish`, data),
  generateReleaseNotes: (id: string, data?: { include_known_risks?: boolean; use_ai?: boolean }): Promise<{ release_notes_md: string; ai_powered: boolean }> =>
    http.post(`/versions/${id}/release-notes`, data || { include_known_risks: true, use_ai: true }),

  // 迭代周期（Sprint / Cycle）与燃尽速率
  listSprints: (projectId: string): Promise<{ items: any[]; velocity: any[] }> =>
    http.get(`/projects/${projectId}/sprints`),
  createSprint: (projectId: string, data: any): Promise<any> =>
    http.post(`/projects/${projectId}/sprints`, data),
  updateSprint: (projectId: string, sprintId: string, data: any): Promise<any> =>
    http.put(`/projects/${projectId}/sprints/${sprintId}`, data),
  deleteSprint: (projectId: string, sprintId: string): Promise<any> =>
    http.delete(`/projects/${projectId}/sprints/${sprintId}`),
  startSprint: (projectId: string, sprintId: string): Promise<any> =>
    http.post(`/projects/${projectId}/sprints/${sprintId}/start`),
  getSprintBurndown: (projectId: string, sprintId: string): Promise<any> =>
    http.get(`/projects/${projectId}/sprints/${sprintId}/burndown`),
  completeSprint: (projectId: string, sprintId: string, data: { carryover_to_sprint_id?: string | null; retrospective_note?: string }): Promise<any> =>
    http.post(`/projects/${projectId}/sprints/${sprintId}/complete`, data),

  // 风险与阻塞跟进 & 实时内生阻塞聚合
  listRisks: (projectId: string, params?: { item_type?: string; status?: string; level?: string; only_mine?: boolean }): Promise<any[]> =>
    http.get(`/projects/${projectId}/risks`, { params }),
  getIntrinsicBlockers: (projectId: string, params?: { only_mine?: boolean }): Promise<{
    blocked_tasks: Array<{ id: string; task_code: string; title: string; priority: string; status: string; blocked_reason: string; assignee_id?: string | null; assignee_name: string }>
    high_defects: Array<{ id: string; defect_num: string; title: string; severity: string; status: string; assignee_ids?: string[]; assignee_name: string }>
    pending_changes: Array<{ id: string; requirement_id: string; req_code: string; title: string; reason: string; owner_id?: string | null }>
    collisions: Array<{ source_id: string; source_name: string; target_id: string; target_name: string; squeeze_days: number; label: string }>
    total_count: number
  }> => http.get(`/projects/${projectId}/intrinsic-blockers`, { params }),
  createRisk: (projectId: string, data: any): Promise<any> =>
    http.post(`/projects/${projectId}/risks`, data),
  updateRisk: (projectId: string, riskId: string, data: any): Promise<any> =>
    http.put(`/projects/${projectId}/risks/${riskId}`, data),
  deleteRisk: (projectId: string, riskId: string): Promise<any> =>
    http.delete(`/projects/${projectId}/risks/${riskId}`),
  nudgeRisk: (projectId: string, riskId: string): Promise<any> =>
    http.post(`/projects/${projectId}/risks/${riskId}/nudge`),

  // 代码仓异步活跃快照
  getCodeActivity: (projectId: string): Promise<any[]> =>
    http.get(`/projects/${projectId}/code-activity`),

  // 组合路线图 / 人员负载热力图 / 自定义保存视图
  getPortfolioRoadmap: (params?: { include_suspended?: boolean }): Promise<any> =>
    http.get('/projects/portfolio/roadmap', { params }),
  createCrossProjectDep: (data: { source_project_id: string; target_project_id: string; relation_type?: string }): Promise<any> =>
    http.post('/projects/portfolio/dependencies', data),
  getPortfolioWorkload: (params?: { project_id?: string }): Promise<any> =>
    http.get('/projects/portfolio/workload', { params }),
  listSavedViews: (scope = 'project_list'): Promise<any[]> =>
    http.get('/projects/saved-views', { params: { scope } }),
  createSavedView: (data: { scope?: string; name: string; is_shared?: boolean; filters_json: Record<string, any>; columns_json?: string[] }): Promise<any> =>
    http.post('/projects/saved-views', data),
  deleteSavedView: (viewId: string): Promise<any> =>
    http.delete(`/projects/saved-views/${viewId}`),
}
