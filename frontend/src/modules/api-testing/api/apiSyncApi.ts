/**
 * 外部 OpenAPI / Mock 平台接口同步、版本演进与 Mock 异常矩阵 API
 */

import http from '@/api/index'

export interface PortalRequirementOp {
  operation_key: string
  operation_id?: string | null
  method: string
  path: string
  title: string
  change: 'added' | 'changed' | 'reused' | 'removed' | string
  change_label: string
  change_summary?: string
  service?: string
  side?: string
  domain?: string
  in_spec?: boolean
}

export interface PortalRequirementItem {
  id: string
  title: string
  owner?: string
  branch?: string
  baseline_commit?: string | null
  review_commit?: string | null
  archived_on?: string | null
  sources?: { label: string; url: string }[]
  counts: { added?: number; changed?: number; reused?: number; removed?: number; active?: number }
  operations: PortalRequirementOp[]
  matched_asset_ids?: string[]
  matched_changed_asset_ids?: string[]
  asset_change_map?: Record<string, string>
  matched_count?: number
}

export interface ApiSyncSourceItem {
  id: string
  name: string
  source_type: string
  spec_url?: string | null
  meta_url?: string | null
  target_space: string
  target_project_id?: string | null
  subscribed_services: string[]
  subscribed_sides: string[]
  default_generate_options: Record<string, any>
  sync_cron?: string | null
  auto_notify: boolean
  current_version_seq: number
  last_spec_hash?: string | null
  last_synced_at?: string | null
  pending_version_id?: string | null
  pending_change_count: number
  bound_asset_count: number
  sync_scope?: {
    mode?: 'requirement' | 'service' | 'mixed' | 'bound_only' | string | null
    domains?: string[]
    requirement_ids?: string[]
    operation_keys?: string[]
  }
  requirements?: PortalRequirementItem[]
  created_at: string
  updated_at: string
}

export interface PreviewServiceInfo {
  name: string
  count: number
  hash: string
  sides: Record<string, number>
  domains: Record<string, number>
  mock_biz_endpoint_count: number
}

export interface OpenAPIPreviewResult {
  title: string
  version: string
  description: string
  spec_hash: string
  endpoint_count: number
  servers: { url: string; description?: string }[]
  global_mock_cases: { key: string; code: number; label: string; message: string; delayMs?: number }[]
  services: PreviewServiceInfo[]
  requirements?: PortalRequirementItem[]
  meta: Record<string, any>
}

export interface ApiSyncVersionItem {
  id: string
  source_id: string
  version_seq: number
  version_label: string
  spec_hash: string
  git_commit?: string | null
  endpoint_count: number
  service_summary: Record<string, { count: number; hash: string; changed?: boolean }>
  diff_from_prev_summary: { added?: number; modified?: number; deprecated?: number; breaking?: number; unchanged?: number }
  status: 'pending_review' | 'partially_applied' | 'applied' | 'ignored'
  created_at: string
  applied_at?: string | null
}

export interface FieldDiffItem {
  location: 'params' | 'headers' | 'body'
  field: string
  change_type: 'added' | 'removed' | 'schema_changed' | 'sample_updated'
  breaking: boolean
  local_customized: boolean
  base_value: any
  remote_value: any
  local_value: any
  default_action: 'apply_remote' | 'keep_local' | 'apply_remove'
  reason: string
}

export interface EndpointDiffItem {
  operation_key: string
  service: string
  side: string
  domain: string
  method: string
  path: string
  summary: string
  change_type: 'added' | 'modified' | 'deprecated'
  breaking: boolean
  asset_id?: string | null
  asset_name?: string | null
  safety_tier?: string
  meta_changes?: string[]
  field_diffs: FieldDiffItem[]
  customized_field_count?: number
  default_action: 'import_new' | 'merge_safe' | 'overwrite_sample' | 'mark_deprecated' | 'ignore'
}

export interface AssetSyncBindingInfo {
  bound: boolean
  source_id?: string
  mock_base_url?: string | null
  operation_key?: string
  case_variant?: string
  service_name?: string
  side?: string
  domain?: string
  auth_mode?: string
  sign_mode?: string
  safety_tier?: string
  synced_version_seq?: number
  is_deprecated?: boolean
  mock_cases: { case: string; code?: number; message?: string; status?: number }[]
  global_mock_cases: { key: string; code: number; label: string; message: string; delayMs?: number }[]
  last_synced_at?: string | null
}

export interface AssetRevisionItem {
  id: string
  revision_no: number
  sync_version_seq?: number | null
  change_type: string
  change_summary?: string | null
  field_diffs: any[]
  config_snapshot: Record<string, any>
  created_at: string
}

export const apiSyncApi = {
  listSources: (params?: { project_id?: string; space?: string }) =>
    http.get<any, ApiSyncSourceItem[]>('/api-sync/sources', { params }),

  createSource: (data: {
    name: string
    source_type?: string
    spec_url?: string
    meta_url?: string
    target_space?: string
    target_project_id?: string
    subscribed_services?: string[]
    subscribed_sides?: string[]
    sync_cron?: string
    auto_notify?: boolean
  }) => http.post<any, ApiSyncSourceItem>('/api-sync/sources', data),

  updateSource: (sourceId: string, data: Record<string, any>) =>
    http.put<any, ApiSyncSourceItem>(`/api-sync/sources/${sourceId}`, data),

  updateScope: (
    sourceId: string,
    data: {
      mode?: string
      subscribed_services?: string[]
      subscribed_sides?: string[]
      domains?: string[]
      requirement_ids?: string[]
      clear_operation_keys?: boolean
    }
  ) => http.put<any, ApiSyncSourceItem>(`/api-sync/sources/${sourceId}/scope`, data),

  deleteSource: (sourceId: string) => http.delete(`/api-sync/sources/${sourceId}`),

  previewUrl: (spec_url: string, meta_url?: string) =>
    http.post<any, OpenAPIPreviewResult>('/api-sync/preview-url', { spec_url, meta_url }, { timeout: 60000 }),

  previewFile: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return http.post<any, OpenAPIPreviewResult>('/api-sync/preview-file', fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 60000,
    })
  },

  importFromSource: (
    sourceId: string,
    data: {
      services: string[]
      sides?: string[]
      domains?: string[]
      operation_keys?: string[]
      requirement_id?: string
      requirement_title?: string
      merge_existing_safe?: boolean
      mark_removed_operation_keys?: string[]
      version_label?: string
      generate_global_mock_cases?: string[]
      generate_biz_mock_cases?: boolean
      overwrite_existing?: boolean
    }
  ) => http.post(`/api-sync/sources/${sourceId}/import`, data, { timeout: 120000 }),

  refreshRequirements: (sourceId: string) =>
    http.post<any, ApiSyncSourceItem>(`/api-sync/sources/${sourceId}/refresh-requirements`, {}, { timeout: 60000 }),

  backfillServices: (sourceId: string) =>
    http.post<any, { updated: number; total_checked: number }>(`/api-sync/sources/${sourceId}/backfill-services`),

  importFileToSource: (
    sourceId: string,
    file: File,
    options: {
      services: string[]
      sides?: string[]
      version_label?: string
      generate_global_mock_cases?: string[]
      generate_biz_mock_cases?: boolean
      overwrite_existing?: boolean
    }
  ) => {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('services_json', JSON.stringify(options.services || []))
    fd.append('sides_json', JSON.stringify(options.sides || []))
    if (options.version_label) fd.append('version_label', options.version_label)
    fd.append('generate_global_mock_cases_json', JSON.stringify(options.generate_global_mock_cases || []))
    fd.append('generate_biz_mock_cases', String(!!options.generate_biz_mock_cases))
    fd.append('overwrite_existing', String(!!options.overwrite_existing))
    return http.post(`/api-sync/sources/${sourceId}/import-file`, fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 120000,
    })
  },

  checkDiff: (sourceId: string, data?: { force?: boolean; version_label?: string }) =>
    http.post(`/api-sync/sources/${sourceId}/check-diff`, data || {}, { timeout: 90000 }),

  checkDiffFile: (sourceId: string, file: File, opts?: { force?: boolean; version_label?: string }) => {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('force', String(!!opts?.force))
    if (opts?.version_label) fd.append('version_label', opts.version_label)
    return http.post(`/api-sync/sources/${sourceId}/check-diff-file`, fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 90000,
    })
  },

  listVersions: (sourceId: string) =>
    http.get<any, ApiSyncVersionItem[]>(`/api-sync/sources/${sourceId}/versions`),

  updateVersion: (versionId: string, data: { version_label?: string; status?: string }) =>
    http.put(`/api-sync/versions/${versionId}`, data),

  getVersionDiff: (versionId: string, recompute = true) =>
    http.get<any, {
      version_id: string
      version_seq: number
      version_label: string
      status: string
      summary: Record<string, number>
      items: EndpointDiffItem[]
    }>(`/api-sync/versions/${versionId}/diff`, { params: { recompute }, timeout: 60000 }),

  applyVersionDiff: (
    versionId: string,
    decisions: { operation_key: string; action: string; field_decisions?: Record<string, string> }[]
  ) => http.post(`/api-sync/versions/${versionId}/apply`, { decisions }, { timeout: 120000 }),

  compareVersions: (sourceId: string, from_version: number, to_version: number, service?: string) =>
    http.get(`/api-sync/sources/${sourceId}/compare`, {
      params: { from_version, to_version, service: service || undefined },
      timeout: 60000,
    }),

  getAssetBinding: (assetId: string) =>
    http.get<any, AssetSyncBindingInfo>(`/api-sync/assets/${assetId}/binding`),

  listAssetRevisions: (assetId: string) =>
    http.get<any, AssetRevisionItem[]>(`/api-sync/assets/${assetId}/revisions`),

  rollbackAssetRevision: (assetId: string, revisionId: string) =>
    http.post(`/api-sync/assets/${assetId}/rollback/${revisionId}`),

  deriveMockCases: (
    sourceId: string,
    data: { asset_ids: string[]; global_cases: string[]; include_biz_cases: boolean }
  ) => http.post(`/api-sync/sources/${sourceId}/derive-mock-cases`, data, { timeout: 60000 }),

  runMockMatrix: (data: {
    asset_ids: string[]
    environment_id?: string
    base_url?: string
    global_cases: string[]
    include_biz_cases: boolean
    concurrency?: number
  }) => http.post('/api-sync/mock-matrix-run', data, { timeout: 180000 }),

  startAiAutoTest: (data: {
    asset_ids?: string[]
    project_id?: string
    environment_id: string
    refresh_token?: boolean
    read_only_only?: boolean
    max_heal_rounds?: number
    batch_size?: number
    model_id?: string
    space?: string
    scope_type?: string
    scope_id?: string
    scope_label?: string
  }) => http.post<any, { job_id: string; status: string }>('/api-sync/ai-auto-test/start', data, { timeout: 30000 }),

  getAiAutoTestStatus: (jobId: string) =>
    http.get<any, {
      job_id: string
      status: 'running' | 'completed' | 'failed'
      space?: string | null
      project_id?: string | null
      scope_type?: string | null
      scope_id?: string | null
      scope_label?: string | null
      runner_id?: string | null
      runner_name?: string | null
      created_at?: string | null
      progress?: { phase: string; completed: number; total: number; message: string; logs: string[]; token_usage?: any }
      report?: any
      error?: string
    }>(`/api-sync/ai-auto-test/status/${jobId}`, { timeout: 15000 }),

  listAiAutoTestJobs: (params?: {
    space?: string
    scope_type?: string
    scope_id?: string
    project_id?: string
    only_mine?: boolean
    include_unscoped?: boolean
    limit?: number
  }) =>
    http.get<any, {
      job_id: string
      status: 'running' | 'completed' | 'failed'
      space?: string | null
      project_id?: string | null
      scope_type?: string | null
      scope_id?: string | null
      scope_label?: string | null
      runner_id?: string | null
      runner_name?: string | null
      created_at?: string | null
      progress?: { phase: string; completed: number; total: number; message: string; logs: string[]; token_usage?: any }
      error?: string | null
      summary?: {
        environment_name?: string
        ai_model?: string
        total: number
        passed_direct: number
        passed_healed: number
        failed: number
        skipped: number
        duration_ms: number
        token_usage?: any
      } | null
    }[]>('/api-sync/ai-auto-test/jobs', { params, timeout: 15000 }),

  runAiAutoTest: (data: {
    asset_ids: string[]
    environment_id: string
    refresh_token?: boolean
    read_only_only?: boolean
    max_heal_rounds?: number
    model_id?: string
  }) => http.post('/api-sync/ai-auto-test/run', data, { timeout: 300000 }),

  saveAiAutoTestConfigs: (items: {
    asset_id: string
    config: Record<string, any>
    bound_pre_script_name?: string | null
    summary?: string
  }[]) => http.post('/api-sync/ai-auto-test/save', { items }, { timeout: 60000 }),

  precheckAiTestVariables: (data: {
    asset_ids?: string[]
    project_id?: string
    environment_id: string
  }) =>
    http.post<any, {
      environment_id: string
      environment_name: string
      can_edit_current: boolean
      total_scanned?: number
      affected_endpoint_count?: number
      gaps: any[]
    }>('/api-sync/ai-auto-test/variables/precheck', data, { timeout: 20000 }),

  diffAiTestVariables: (data: {
    environment_id: string
    job_id?: string
    suggestions?: any[]
    results?: any[]
  }) =>
    http.post<any, {
      environment_id: string
      environment_name: string
      space: string
      targets_meta: {
        current_env: { id: string; name: string; is_global: boolean; can_edit: boolean }
        global_env: { id: string | null; name: string; can_edit: boolean; same_as_current: boolean }
        sibling_envs: { id: string; name: string; space: string; can_edit: boolean }[]
        can_write_baseline: boolean
        baseline_envs: { id: string; name: string; is_global: boolean }[]
      }
      potential_boost_count: number
      already_matched_count: number
      suggestions: any[]
      external_blockers: { key: string; title: string; description: string; count: number; asset_ids: string[] }[]
    }>('/api-sync/ai-auto-test/variables/diff', data, { timeout: 30000 }),

  applyAiTestVariables: (data: {
    environment_id: string
    job_id?: string
    targets: {
      write_current: boolean
      write_global: boolean
      sibling_env_ids?: string[]
      baseline_env_id?: string | null
      write_baseline_global?: boolean
    }
    items: {
      key: string
      value: string
      description?: string
      is_encrypted?: boolean
      overwrite?: boolean
      expected_version_token?: string | null
      per_env_values?: Record<string, string> | null
    }[]
  }) =>
    http.post<any, {
      apply_id: string | null
      applied_count: number
      skipped_count: number
      target_count: number
      details: { env_id: string; env_name: string; key: string; status: string; reason: string }[]
      message: string
    }>('/api-sync/ai-auto-test/variables/apply', data, { timeout: 30000 }),

  undoAiTestVariables: (applyId: string) =>
    http.post<any, {
      apply_id: string
      reverted_count: number
      skipped_modified_count: number
      message: string
    }>('/api-sync/ai-auto-test/variables/undo', { apply_id: applyId }, { timeout: 30000 }),
}
