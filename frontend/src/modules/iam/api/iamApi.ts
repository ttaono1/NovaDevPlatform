/**
 * IAM 模块 API（个人中心 / 部门组织 / 外部身份 / 安全审计 / 账号生命周期操作）
 */

import http from '@/api/index'

export interface ProfileData {
  id: string
  username: string
  email: string
  full_name?: string | null
  avatar_url?: string | null
  mobile?: string | null
  job_title?: string | null
  department_id?: string | null
  department_name?: string | null
  status: string
  is_active: boolean
  is_superuser: boolean
  must_change_password: boolean
  last_login?: string | null
  last_login_ip?: string | null
  groups: { id: string; name: string; group_code?: string | null }[]
}

export interface IAMDepartment {
  id: string
  name: string
  code?: string | null
  parent_id?: string | null
  leader_id?: string | null
  sort_order: number
  is_active: boolean
  created_at?: string
}

export interface IAMIdentity {
  id: string
  user_id: string
  provider: string
  external_id: string
  union_id?: string | null
  external_user_id?: string | null
  display_name?: string | null
  bind_method: string
  notify_enabled: boolean
  extra_meta: Record<string, any>
  created_at?: string
}

export interface IAMLoginAudit {
  id: string
  user_id?: string | null
  username: string
  action: string
  ip_address?: string | null
  user_agent?: string | null
  success: boolean
  detail?: string | null
  created_at: string
}

export const iamApi = {
  // 个人中心
  getProfile: (): Promise<ProfileData> => http.get('/iam/profile'),
  updateProfile: (data: {
    full_name?: string | null
    email?: string
    mobile?: string | null
    job_title?: string | null
    avatar_url?: string | null
  }): Promise<ProfileData> => http.put('/iam/profile', data),
  getMyAudits: (params?: { skip?: number; limit?: number }): Promise<{ items: IAMLoginAudit[]; total: number }> =>
    http.get('/iam/profile/audits', { params }),

  // 部门管理
  listDepartments: (): Promise<IAMDepartment[]> => http.get('/iam/departments'),
  createDepartment: (data: {
    name: string
    code?: string
    parent_id?: string | null
    leader_id?: string | null
    sort_order?: number
  }): Promise<IAMDepartment> => http.post('/iam/departments', data),
  updateDepartment: (id: string, data: Partial<IAMDepartment>): Promise<IAMDepartment> =>
    http.put(`/iam/departments/${id}`, data),
  deleteDepartment: (id: string): Promise<any> => http.delete(`/iam/departments/${id}`),

  // 外部身份联邦
  listMyIdentities: (): Promise<IAMIdentity[]> => http.get('/iam/identities/me'),
  listIdentities: (params?: { user_id?: string; provider?: string }): Promise<IAMIdentity[]> =>
    http.get('/iam/identities', { params }),
  upsertIdentity: (data: {
    user_id: string
    provider: string
    external_id: string
    display_name?: string
    notify_enabled?: boolean
  }): Promise<IAMIdentity> => http.post('/iam/identities', data),
  deleteIdentity: (id: string): Promise<any> => http.delete(`/iam/identities/${id}`),

  // 安全审计日志（管理员）
  listAudits: (params?: {
    username?: string
    action?: string
    success?: boolean
    skip?: number
    limit?: number
  }): Promise<{ items: IAMLoginAudit[]; total: number }> => http.get('/iam/audits', { params }),

  // 账号生命周期管理（管理员）
  resetUserPassword: (
    userId: string,
    payload: { new_password: string; must_change_password?: boolean }
  ): Promise<any> => http.post(`/sys/users/${userId}/reset-password`, payload),
  forceLogoutUser: (userId: string): Promise<any> => http.post(`/sys/users/${userId}/force-logout`),
  offboardUser: (
    userId: string,
    payload: { handover_to_user_id?: string | null; reason?: string }
  ): Promise<any> => http.post(`/sys/users/${userId}/offboard`, payload),

  // 账号批量导出 CSV
  exportUsersCsv: (): Promise<Blob> => http.get('/iam/users/export', { responseType: 'blob' }),
}
