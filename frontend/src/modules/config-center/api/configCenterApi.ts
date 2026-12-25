/**
 * 统一配置中心 API（分级 KV 系统参数 / 基础数据字典 / 平台模块状态 / 配置分区）
 */

import http from '@/api/index'

export interface ConfigKVItem {
  id: string
  scope_type: 'platform' | 'tenant' | 'project' | string
  scope_id: string
  key: string
  value: any
  is_secret: boolean
  description?: string | null
  updated_by_id?: string | null
  updated_at?: string | null
}

export interface ConfigDictItem {
  id: string
  dict_type: string
  code: string
  label: string
  color?: string | null
  sort_order: number
  is_enabled: boolean
  is_system: boolean
  extra_json?: Record<string, any>
  updated_at?: string | null
}

export interface PlatformModuleStatus {
  code: string
  name: string
  version: string
  required: boolean
  enabled: boolean
  menu_parent?: string | null
  depends_on: string[]
  optional_depends_on: string[]
  has_routes: boolean
  has_events: boolean
  has_ai_adapters: boolean
  has_schedulers: boolean
  has_dashboard_providers: boolean
}

export const configCenterApi = {
  listSections: (): Promise<{ sections: Array<Record<string, any>> }> =>
    http.get('/config-center/sections'),

  listModules: (): Promise<{
    env_enabled_modules: string
    total: number
    enabled_count: number
    modules: PlatformModuleStatus[]
  }> => http.get('/config-center/modules'),

  listKvs: (params?: { scope_type?: string; key_prefix?: string }): Promise<{ items: ConfigKVItem[] }> =>
    http.get('/config-center/kv', { params }),

  resolveKv: (key: string, project_id?: string): Promise<any> =>
    http.get('/config-center/kv/resolve', { params: { key, project_id } }),

  upsertKv: (data: {
    scope_type: string
    scope_id?: string | null
    key: string
    value: any
    is_secret?: boolean
    description?: string
  }): Promise<ConfigKVItem> => http.put('/config-center/kv', data),

  deleteKv: (id: string): Promise<{ deleted: boolean; id: string }> =>
    http.delete(`/config-center/kv/${id}`),

  listDictionaries: (params?: { dict_type?: string; enabled_only?: boolean }): Promise<{ items: ConfigDictItem[] }> =>
    http.get('/config-center/dictionaries', { params }),

  createDictionary: (data: {
    dict_type: string
    code: string
    label: string
    color?: string
    sort_order?: number
    is_enabled?: boolean
  }): Promise<ConfigDictItem> => http.post('/config-center/dictionaries', data),

  updateDictionary: (id: string, data: Partial<ConfigDictItem>): Promise<ConfigDictItem> =>
    http.put(`/config-center/dictionaries/${id}`, data),

  deleteDictionary: (id: string): Promise<{ deleted: boolean; id: string }> =>
    http.delete(`/config-center/dictionaries/${id}`),
}
