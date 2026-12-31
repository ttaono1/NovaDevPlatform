/**
 * 系统知识库（knowledge）完整前端 API 客户端（K1A / K1B / K2 / K3 全量契约）
 */
import axios from 'axios'
import http from '@/api/index'

export interface KbSpaceItem {
  id: string
  name: string
  code: string
  description?: string | null
  icon?: string | null
  space_type: 'global' | 'department' | 'project' | 'personal'
  visibility: string
  default_tenant_role: 'commenter' | 'viewer' | 'none'
  department_id?: string | null
  project_id?: string | null
  owner_id?: string | null
  home_doc_id?: string | null
  default_publish_mode: 'auto' | 'manual'
  watermark_enabled: boolean
  allow_export: boolean
  allow_share: boolean
  is_archived: boolean
  my_role?: 'space_admin' | 'editor' | 'commenter' | 'viewer' | null
  doc_count?: number | null
}

export interface KbTreeNode {
  id: string
  parent_id: string | null
  doc_type: 'doc' | 'folder' | 'shortcut' | 'template'
  shortcut_target_id?: string | null
  title: string
  icon?: string | null
  status: 'draft' | 'published' | 'archived'
  is_pinned: boolean
  sort_order: number
  has_unpublished_changes: boolean
  acl_mode: string
  updated_at?: string | null
  children?: KbTreeNode[]
}

export interface KbOnlinePeer {
  conn_id: string
  user_id: string
  user_name: string
  role: string
  can_write: boolean
  color: string
}

export interface KbDocDetail {
  id: string
  space_id: string
  parent_id: string | null
  doc_type: 'doc' | 'folder' | 'shortcut'
  shortcut_target_id?: string | null
  is_shortcut?: boolean
  shortcut_target_title?: string | null
  shortcut_target_space_id?: string | null
  source_type?: string
  source_ref?: string | null
  title: string
  icon?: string | null
  summary?: string | null
  status: 'draft' | 'published' | 'archived'
  has_unpublished_changes: boolean
  acl_mode: 'inherit' | 'edit_restricted' | 'view_and_edit_restricted'
  publish_mode?: 'auto' | 'manual' | null
  effective_publish_mode: 'auto' | 'manual'
  tags: string[]
  is_pinned: boolean
  version_no: number
  word_count: number
  view_count: number
  helpful_count: number
  is_helpful: boolean
  review_cycle_days?: number | null
  last_reviewed_at?: string | null
  superseded_by_doc_id?: string | null
  watermark_enabled?: boolean
  online_peers?: KbOnlinePeer[]
  last_read_version_no?: number | null
  has_new_updates_since_last_read?: boolean
  author_id?: string | null
  author_name?: string | null
  maintainer_id?: string | null
  maintainer_name?: string | null
  updated_by_id?: string | null
  updated_by_name?: string | null
  doc_settings: Record<string, any>
  published_at?: string | null
  updated_at?: string | null
  created_at?: string | null
  my_role: 'space_admin' | 'editor' | 'commenter' | 'viewer'
  can_edit: boolean
  space: { id: string; name: string; space_type: string; project_id?: string | null }
  content_json: Record<string, any> | null
  content_md: string | null
  outline: Array<{ level: number; text: string; index: number }>
  draft: {
    title?: string | null
    content_json?: Record<string, any> | null
    last_editor_id?: string | null
    last_editor_name?: string | null
    updated_at?: string | null
    collab_epoch: number
  } | null
  breadcrumbs: Array<{ id: string; title: string }>
  backlinks?: Array<{ id: string; title: string; space_id: string; space_name: string; updated_at?: string | null }>
  prev_doc?: { id: string; title: string } | null
  next_doc?: { id: string; title: string } | null
  children: Array<{
    id: string
    title: string
    icon?: string | null
    doc_type: string
    summary?: string | null
    status: string
    updated_at?: string | null
  }>
  is_favorite: boolean
}

export interface KbBriefDoc {
  id: string
  title: string
  icon?: string | null
  space_id: string
  space_name: string
  status: string
  updated_at?: string | null
}

export interface KbAccessRequestItem {
  id: string
  space_id: string
  space_name: string
  document_id?: string | null
  document_title?: string | null
  applicant_id: string
  applicant_name: string
  requested_role: string
  reason?: string | null
  status: string
  created_at?: string | null
}

export interface KbReviewDueItem {
  id: string
  title: string
  icon?: string | null
  space_id: string
  space_name: string
  days_since: number
  review_cycle_days: number
}

export interface KbMentionCommentItem {
  id: string
  document_id: string
  document_title: string
  space_id: string
  space_name: string
  content: string
  quote_text?: string
  created_at?: string | null
}

export interface KbHomeOverview {
  spaces: KbSpaceItem[]
  recent: KbBriefDoc[]
  favorites: KbBriefDoc[]
  my_drafts: KbBriefDoc[]
  pending_requests?: KbAccessRequestItem[]
  review_due_docs?: KbReviewDueItem[]
  mentioned_comments?: KbMentionCommentItem[]
  todo_count: number
}

export interface KbRevisionItem {
  id: string
  version_no: number
  title: string
  change_summary?: string | null
  word_count: number
  editor_id?: string | null
  editor_name?: string | null
  created_at?: string | null
}

export interface KbDiffResult {
  from: string
  to: string
  added: number
  removed: number
  ops: Array<{ op: 'equal' | 'add' | 'del'; text: string }>
}

export interface KbSpaceMemberItem {
  id: string
  subject_type: 'user' | 'department' | 'group'
  subject_id: string
  subject_name?: string
  include_sub_depts: boolean
  role: 'space_admin' | 'editor' | 'commenter' | 'viewer'
}

export interface KbTrashItem {
  id: string
  title: string
  doc_type: string
  deleted_at?: string | null
  author_id?: string | null
  days_left: number
}

export interface KbSearchHit {
  id: string
  title: string
  icon?: string | null
  space_id: string
  space_name: string
  snippet: string
  score: number
  updated_at?: string | null
}

export interface KbAssetItem {
  id: string
  space_id: string
  document_id?: string | null
  file_name: string
  mime_type: string
  file_size: number
  width?: number | null
  height?: number | null
  ref_count: number
  is_orphan: boolean
  url: string
  created_at?: string | null
}

export interface KbCommentItem {
  id: string
  document_id: string
  parent_id?: string | null
  anchor_version_no?: number | null
  quote_text?: string | null
  prefix_text?: string | null
  suffix_text?: string | null
  content: string
  author_id: string
  author_name: string
  mentions: string[]
  is_resolved: boolean
  resolved_by_name?: string | null
  created_at?: string | null
}

export interface KbShareLinkItem {
  id: string
  document_id: string
  share_scope: 'tenant' | 'public'
  token: string
  has_passcode: boolean
  allow_comment: boolean
  expires_at?: string | null
  is_revoked: boolean
  share_url: string
  created_at?: string | null
}

export interface KbAclDetail {
  document_id: string
  acl_mode: 'inherit' | 'edit_restricted' | 'view_and_edit_restricted'
  entries: Array<{
    id?: string
    subject_type: 'user' | 'department' | 'group'
    subject_id: string
    subject_name?: string
    include_sub_depts: boolean
    perm_level: 'view' | 'comment' | 'edit'
  }>
}

export interface KbAskResponse {
  answer: string
  citations: Array<{
    index: number
    document_id: string
    title: string
    space_name: string
    heading_path: string
    snippet: string
    url_path: string
  }>
  missing_knowledge: boolean
}

export interface KbOpsInsights {
  total_docs: number
  published_docs: number
  indexed_docs: number
  stale_docs: Array<{
    id: string
    title: string
    space_id: string
    days_since_review: number
    review_cycle_days: number
    is_mine: boolean
  }>
  zero_hit_queries: Array<{ query: string; count: number }>
  orphan_assets_count: number
  total_assets_bytes: number
  broken_links_count?: number
  broken_links?: Array<{ source_doc_id: string; source_title: string; target_doc_id: string }>
}

function triggerBlobDownload(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  URL.revokeObjectURL(url)
}

export const knowledgeApi = {
  home: (): Promise<KbHomeOverview> => http.get('/knowledge/home'),
  listTemplates: (): Promise<Array<{ key: string; label: string }>> => http.get('/knowledge/templates'),
  listSpaces: (): Promise<KbSpaceItem[]> => http.get('/knowledge/spaces'),
  createSpace: (data: {
    name: string
    space_type: 'global' | 'department' | 'project'
    description?: string
    icon?: string
    visibility?: string
    default_tenant_role?: 'commenter' | 'viewer' | 'none'
    department_id?: string | null
    project_id?: string | null
    default_publish_mode?: 'auto' | 'manual'
  }): Promise<KbSpaceItem> => http.post('/knowledge/spaces', data),
  getProjectSpace: (projectId: string): Promise<KbSpaceItem> => http.get(`/knowledge/project-space/${projectId}`),
  updateSpace: (spaceId: string, data: Partial<KbSpaceItem>): Promise<KbSpaceItem> =>
    http.put(`/knowledge/spaces/${spaceId}`, data),
  getTree: (spaceId: string): Promise<{ space: KbSpaceItem; nodes: KbTreeNode[] }> =>
    http.get(`/knowledge/spaces/${spaceId}/tree`),
  listMembers: (spaceId: string): Promise<KbSpaceMemberItem[]> =>
    http.get(`/knowledge/spaces/${spaceId}/members`),
  setMember: (
    spaceId: string,
    data: {
      subject_type: 'user' | 'department' | 'group'
      subject_id: string
      role: 'space_admin' | 'editor' | 'commenter' | 'viewer'
      include_sub_depts?: boolean
    },
  ): Promise<{ id: string }> => http.post(`/knowledge/spaces/${spaceId}/members`, data),
  removeMember: (spaceId: string, memberId: string): Promise<{ ok: boolean }> =>
    http.delete(`/knowledge/spaces/${spaceId}/members/${memberId}`),
  listTrash: (spaceId: string): Promise<KbTrashItem[]> => http.get(`/knowledge/spaces/${spaceId}/trash`),

  search: (params: { q: string; space_id?: string; project_id?: string; limit?: number }): Promise<KbSearchHit[]> =>
    http.get('/knowledge/search', { params }),
  createDoc: (data: {
    space_id: string
    parent_id?: string | null
    title?: string
    doc_type?: 'doc' | 'folder'
    template?: string | null
    content_json?: Record<string, any> | null
    source_type?: string
    source_ref?: string
  }): Promise<{ id: string; title: string; doc_type: string; space_id: string; parent_id: string | null }> =>
    http.post('/knowledge/docs', data),
  getDoc: (docId: string, touch = false, signal?: AbortSignal): Promise<KbDocDetail> =>
    http.get(`/knowledge/docs/${docId}`, { params: touch ? { touch: true } : undefined, signal }),
  updateDocMeta: (
    docId: string,
    data: {
      title?: string
      icon?: string
      is_pinned?: boolean
      publish_mode?: 'auto' | 'manual' | null
      tags?: string[]
      review_cycle_days?: number | null
      doc_settings?: Record<string, any>
    },
  ): Promise<{ id: string; title: string }> => http.patch(`/knowledge/docs/${docId}`, data),
  saveDraft: (
    docId: string,
    data: {
      title?: string
      content_json?: Record<string, any>
      base_epoch?: number
      finalize?: boolean
      change_summary?: string
    },
  ): Promise<{ saved: boolean; published: boolean; collab_epoch: number; version_no: number }> =>
    http.put(`/knowledge/docs/${docId}/draft`, data),
  publish: (docId: string, change_summary?: string): Promise<{ published: boolean; version_no: number; status?: string }> =>
    http.post(`/knowledge/docs/${docId}/publish`, change_summary ? { change_summary } : {}),
  discardDraft: (docId: string): Promise<{ collab_epoch: number; version_no: number }> =>
    http.post(`/knowledge/docs/${docId}/discard-draft`),
  listRevisions: (docId: string): Promise<KbRevisionItem[]> => http.get(`/knowledge/docs/${docId}/revisions`),
  diffRevisions: (docId: string, fromVersion: number, toVersion?: number | null): Promise<KbDiffResult> =>
    http.get(`/knowledge/docs/${docId}/diff`, {
      params: toVersion != null ? { from: fromVersion, to: toVersion } : { from: fromVersion },
    }),
  revert: (docId: string, version_no: number): Promise<{ version_no: number; collab_epoch: number }> =>
    http.post(`/knowledge/docs/${docId}/revert`, { version_no }),
  moveDoc: (
    docId: string,
    parent_id: string | null,
    before_id?: string | null,
    target_space_id?: string | null,
  ): Promise<{ id: string; space_id?: string; parent_id: string | null; sort_order: number }> =>
    http.post(`/knowledge/docs/${docId}/move`, {
      parent_id,
      before_id: before_id ?? null,
      target_space_id: target_space_id ?? null,
    }),
  duplicateDoc: (docId: string): Promise<{ id: string; title: string }> =>
    http.post(`/knowledge/docs/${docId}/duplicate`),
  deleteDoc: (docId: string): Promise<{ deleted: number }> => http.delete(`/knowledge/docs/${docId}`),
  restoreDoc: (docId: string): Promise<{ id: string; parent_id: string | null }> =>
    http.post(`/knowledge/docs/${docId}/restore`),
  toggleFavorite: (docId: string): Promise<{ is_favorite: boolean }> =>
    http.post(`/knowledge/docs/${docId}/favorite`),
  toggleHelpful: (docId: string): Promise<{ is_helpful: boolean; helpful_count: number }> =>
    http.post(`/knowledge/docs/${docId}/helpful`),
  createShortcut: (data: { space_id: string; parent_id?: string | null; target_doc_id: string }): Promise<any> =>
    http.post('/knowledge/shortcuts', data),
  batchDocs: (data: {
    doc_ids: string[]
    action: 'delete' | 'move' | 'add_tag'
    target_parent_id?: string | null
    target_space_id?: string | null
    tag?: string
  }): Promise<{ processed: number }> => http.post('/knowledge/docs/batch', data),

  // 实时协同 Yjs 一次性票据
  createCollabTicket: (
    docId: string,
  ): Promise<{ ticket: string; expires_in: number; epoch: number; can_write: boolean; peers: KbOnlinePeer[] }> =>
    http.post(`/knowledge/docs/${docId}/collab-ticket`),

  // 受控图片与附件
  uploadAsset: (spaceId: string, file: File, documentId?: string | null): Promise<KbAssetItem> => {
    const fd = new FormData()
    fd.append('file', file)
    if (documentId) fd.append('document_id', documentId)
    return http.post(`/knowledge/spaces/${spaceId}/assets`, fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
  },
  listAssets: (spaceId: string, params?: { document_id?: string; orphan_only?: boolean }): Promise<KbAssetItem[]> =>
    http.get(`/knowledge/spaces/${spaceId}/assets`, { params }),
  replaceAsset: (assetId: string, file: File): Promise<KbAssetItem> => {
    const fd = new FormData()
    fd.append('file', file)
    return http.put(`/knowledge/assets/${assetId}/replace`, fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
  },
  cleanOrphanAssets: (spaceId: string): Promise<{ cleaned: number; freed_bytes: number }> =>
    http.post(`/knowledge/spaces/${spaceId}/assets/clean-orphans`),
  refreshAssetUrls: (docId: string): Promise<{ urls: Record<string, string> }> =>
    http.post(`/knowledge/docs/${docId}/refresh-asset-urls`),

  // 评论与划词批注
  listComments: (docId: string): Promise<KbCommentItem[]> => http.get(`/knowledge/docs/${docId}/comments`),
  createComment: (
    docId: string,
    data: {
      content: string
      parent_id?: string | null
      quote_text?: string | null
      prefix_text?: string | null
      suffix_text?: string | null
      mentions?: string[]
    },
  ): Promise<KbCommentItem> => http.post(`/knowledge/docs/${docId}/comments`, data),
  updateComment: (commentId: string, content: string): Promise<{ id: string; content: string }> =>
    http.patch(`/knowledge/comments/${commentId}`, { content }),
  resolveComment: (commentId: string, is_resolved: boolean): Promise<{ id: string; is_resolved: boolean }> =>
    http.patch(`/knowledge/comments/${commentId}/resolve`, { is_resolved }),
  deleteComment: (commentId: string): Promise<{ ok: boolean }> => http.delete(`/knowledge/comments/${commentId}`),

  // ACL 精细保护、权限模拟器与 403 权限申请
  getDocAcl: (docId: string): Promise<KbAclDetail> => http.get(`/knowledge/docs/${docId}/acl`),
  updateDocAcl: (docId: string, data: { acl_mode: KbAclDetail['acl_mode']; entries?: KbAclDetail['entries'] }): Promise<KbAclDetail> =>
    http.put(`/knowledge/docs/${docId}/acl`, data),
  simulatePermission: (data: { target_user_id: string; space_id: string; doc_id?: string | null }): Promise<{
    user_id: string
    user_name: string
    effective_role: string | null
    can_read: boolean
    can_comment: boolean
    can_edit: boolean
    reasons: string[]
  }> => http.post('/knowledge/permissions/simulate', data),
  requestAccess: (data: { space_id?: string | null; document_id?: string | null; requested_role?: 'viewer' | 'commenter' | 'editor'; reason?: string }): Promise<{ id: string; status: string }> =>
    http.post('/knowledge/access-requests', data),
  listPendingAccessRequests: (spaceId?: string): Promise<KbAccessRequestItem[]> =>
    http.get('/knowledge/access-requests/pending', { params: spaceId ? { space_id: spaceId } : undefined }),
  reviewAccessRequest: (requestId: string, data: { approve: boolean; grant_role?: 'viewer' | 'commenter' | 'editor' }): Promise<{ id: string; status: string }> =>
    http.post(`/knowledge/access-requests/${requestId}/review`, data),

  // 受控分享与公开外链
  listShares: (docId: string): Promise<KbShareLinkItem[]> => http.get(`/knowledge/docs/${docId}/shares`),
  createShare: (
    docId: string,
    data: { share_scope: 'tenant' | 'public'; passcode?: string; expires_days?: number | null; allow_comment?: boolean },
  ): Promise<KbShareLinkItem> => http.post(`/knowledge/docs/${docId}/shares`, data),
  revokeShare: (shareId: string): Promise<{ ok: boolean }> => http.delete(`/knowledge/shares/${shareId}`),
  getTenantShare: (token: string): Promise<any> => http.get(`/knowledge/shares/tenant/${token}`),
  verifyTenantShare: (token: string, passcode: string): Promise<any> =>
    http.post(`/knowledge/shares/tenant/${token}/verify`, { passcode }),
  getPublicShare: async (token: string): Promise<any> => {
    const resp = await axios.get(`/api/v1/public/share/kb/${token}`)
    return resp.data
  },
  verifyPublicShare: async (token: string, passcode: string): Promise<any> => {
    const resp = await axios.post(`/api/v1/public/share/kb/${token}/verify`, { passcode })
    return resp.data
  },

  // 多格式导入导出与代码仓同步
  importFile: (
    spaceId: string,
    file: File,
    opts?: { parentId?: string | null; xmindMode?: 'doc' | 'mindmap' },
  ): Promise<{ created: Array<{ id: string; title: string }>; assets_saved: number; skipped: string[]; warnings: string[] }> => {
    const fd = new FormData()
    fd.append('file', file)
    if (opts?.parentId) fd.append('parent_id', opts.parentId)
    if (opts?.xmindMode) fd.append('xmind_mode', opts.xmindMode)
    return http.post(`/knowledge/spaces/${spaceId}/import`, fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 120000,
    })
  },
  downloadExport: async (docId: string, fallbackTitle: string, fmt: 'md' | 'html' | 'xmind' = 'md'): Promise<void> => {
    const resp = await http.get(`/knowledge/docs/${docId}/export`, { params: { fmt }, responseType: 'blob' })
    const blob = resp instanceof Blob ? resp : new Blob([String(resp)])
    triggerBlobDownload(blob, `${fallbackTitle || 'document'}.${fmt}`)
  },
  downloadMarkdown: (docId: string, fallbackTitle: string) => knowledgeApi.downloadExport(docId, fallbackTitle, 'md'),
  exportDocx: async (docId: string, fallbackTitle: string, diagramPngs: string[] = []): Promise<void> => {
    const resp = await http.post(`/knowledge/docs/${docId}/export-docx`, { diagram_pngs: diagramPngs }, { responseType: 'blob' })
    const blob = resp instanceof Blob ? resp : new Blob([String(resp)])
    triggerBlobDownload(blob, `${fallbackTitle || 'document'}.docx`)
  },
  exportSpaceZip: async (spaceId: string, spaceName: string): Promise<void> => {
    const resp = await http.get(`/knowledge/spaces/${spaceId}/export-zip`, { responseType: 'blob' })
    const blob = resp instanceof Blob ? resp : new Blob([String(resp)])
    triggerBlobDownload(blob, `${spaceName || 'knowledge-space'}.zip`)
  },
  syncCodeRepo: (spaceId: string, repoId: string): Promise<{ synced: number; repo_name?: string; message?: string }> =>
    http.post(`/knowledge/spaces/${spaceId}/sync-repo/${repoId}`),

  // AI 问答 / 副驾驶 / 保鲜运营
  askKnowledge: (data: { question: string; space_id?: string | null; project_id?: string | null }): Promise<KbAskResponse> =>
    http.post('/knowledge/ask', data),
  runCopilot: (data: { action: 'beautify' | 'summarize' | 'mermaid' | 'extract_todos'; text: string; instruction?: string }): Promise<any> =>
    http.post('/knowledge/ai/copilot', data),
  todosToTasks: (docId: string, data: { todos: string[]; project_id?: string | null }): Promise<{ created: any[]; count: number }> =>
    http.post(`/knowledge/docs/${docId}/ai/todos-to-tasks`, data),
  reviewDoc: (docId: string, review_cycle_days?: number | null): Promise<any> =>
    http.post(`/knowledge/docs/${docId}/review`, review_cycle_days != null ? { review_cycle_days } : {}),
  supersedeDoc: (docId: string, superseded_by_doc_id?: string | null): Promise<any> =>
    http.post(`/knowledge/docs/${docId}/supersede`, { superseded_by_doc_id: superseded_by_doc_id ?? null }),
  getOpsInsights: (spaceId?: string): Promise<KbOpsInsights> =>
    http.get('/knowledge/ops/insights', { params: spaceId ? { space_id: spaceId } : undefined }),
}
