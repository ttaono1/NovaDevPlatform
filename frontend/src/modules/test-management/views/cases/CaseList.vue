<script setup lang="ts">
/**
 * 测试用例库主页面（v2.6 Master-Detail 分屏重构版）
 *
 * 核心能力：
 * - 左侧可拖拽可折叠双视角树（功能模块树 / 需求文档树），默认即加载全部/当前项目用例，彻底摆脱强绑需求文档
 * - 顶部项目域切换器（全部用例 / 公共用例 / 指定项目）+ 高频筛选胶囊 + 适用端筛选 + 分组视图（不分组/适用端/优先级/评审态）
 * - 动态/静态回归用例集（tm_case_sets）保存、切换、预览匹配数与删除
 * - 飞书/Excel RFC-4180 多行粘贴快录 + 底部行内回车极速建用例 + 沉浸式 A/R/S 连续评审
 * - 右侧 58% 非阻塞分屏详情抽屉 + 列表行点击即显 + J/K/C/Esc 快捷键（带输入态与可见弹窗严格防误触）
 * - 完整保留 Excel 模板下载、导入（不强绑需求文档）、导出、需求文档新建与测试分析文档下载能力
 */
import { computed, onActivated, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal, theme } from 'ant-design-vue'
import {
  PlusOutlined,
  SearchOutlined,
  LeftOutlined,
  RightOutlined,
  DownOutlined,
  SnippetsOutlined,
  AuditOutlined,
  DownloadOutlined,
  UploadOutlined,
  ExportOutlined,
  DeleteOutlined,
  BookOutlined,
  BugOutlined,
  FolderAddOutlined,
  AppstoreOutlined,
  CheckCircleOutlined,
} from '@ant-design/icons-vue'
import { aiApi, projectApi, requirementDocApi } from '@/api'
import {
  tmCaseApi,
  type CaseModuleNode,
  type CaseSetItem,
  type TestCaseItem,
} from '@/api/testManagementApi'
import { useUserStore } from '@/stores/user'
import CaseModuleTree from '../../components/CaseModuleTree.vue'
import CaseDetailDrawer from '../../components/CaseDetailDrawer.vue'
import CaseQuickPasteModal from '../../components/CaseQuickPasteModal.vue'
import CaseReviewModeModal from '../../components/CaseReviewModeModal.vue'
import CaseFormModal from './CaseFormModal.vue'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()
const { useToken } = theme
const { token } = useToken()

const canEdit = computed(() => Boolean(userStore.hasPermission('case:list:edit')))
const canDelete = computed(() => Boolean(userStore.hasPermission('case:list:delete')))
const canExport = computed(() => Boolean(userStore.hasPermission('case:list:export')))
const canReview = computed(
  () => Boolean(userStore.hasPermission('case:list:review') || userStore.hasPermission('case:list:edit'))
)

// ============ 基础数据字典 ============
const projects = ref<any[]>([])
const modules = ref<CaseModuleNode[]>([])
const documents = ref<any[]>([])
const caseSets = ref<CaseSetItem[]>([])

// 项目范围：'__all__' | '__public__' | projectId
const projectScope = ref<string>('__all__')
const effectiveProjectId = computed(() =>
  projectScope.value !== '__all__' && projectScope.value !== '__public__' ? projectScope.value : undefined
)
const isPublicOnly = computed(() => projectScope.value === '__public__')

// 左侧树视角与选择
const treeMode = ref<'module' | 'document'>('module')
const selectedModuleId = ref<string | undefined>(undefined)
const unassignedModule = ref(false)
const selectedDocumentId = ref<string | undefined>(undefined)
const selectedDocument = computed(() => documents.value.find((d) => d.id === selectedDocumentId.value))

// 左侧栏拖拽宽与折叠
const SIDEBAR_WIDTH_KEY = 'tm_case_list_sidebar_width'
const sidebarWidth = ref(Number(localStorage.getItem(SIDEBAR_WIDTH_KEY)) || 264)
const sidebarCollapsed = ref(false)
const isResizingSidebar = ref(false)

function startSidebarResize(e: MouseEvent) {
  isResizingSidebar.value = true
  const startX = e.clientX
  const startWidth = sidebarWidth.value
  const onMove = (ev: MouseEvent) => {
    if (!isResizingSidebar.value) return
    sidebarWidth.value = Math.max(210, Math.min(520, startWidth + (ev.clientX - startX)))
  }
  const onUp = () => {
    isResizingSidebar.value = false
    localStorage.setItem(SIDEBAR_WIDTH_KEY, String(sidebarWidth.value))
    window.removeEventListener('mousemove', onMove)
    window.removeEventListener('mouseup', onUp)
  }
  window.addEventListener('mousemove', onMove)
  window.addEventListener('mouseup', onUp)
  e.preventDefault()
}

// ============ 筛选条件与分组 ============
const searchText = ref('')
const activeCapsule = ref<'all' | 'high' | 'pending' | 'rejected' | 'mine' | 'defect'>('all')
const platformFilter = ref<string | undefined>(undefined)
const groupBy = ref<'none' | 'platform' | 'priority' | 'review_status'>('none')
const selectedCaseSetId = ref<string | undefined>(undefined)

// ============ 用例列表与分页 ============
const cases = ref<TestCaseItem[]>([])
const loading = ref(false)
const selectedRowKeys = ref<string[]>([])
const pagination = reactive({
  current: 1,
  pageSize: 50,
  total: 0,
})

// 抽屉状态
const drawerOpen = ref(false)
const activeCaseId = ref<string | null>(null)
const activeInitialRow = ref<TestCaseItem | null>(null)

const activeCaseIndex = computed(() =>
  activeCaseId.value ? cases.value.findIndex((c) => c.id === activeCaseId.value) : -1
)
const canPrevCase = computed(() => activeCaseIndex.value > 0)
const canNextCase = computed(() => activeCaseIndex.value >= 0 && activeCaseIndex.value < cases.value.length - 1)
const drawerIndexLabel = computed(() =>
  activeCaseIndex.value >= 0 ? `${activeCaseIndex.value + 1}/${cases.value.length}` : ''
)

// 弹窗状态
const formModalOpen = ref(false)
const editingCaseId = ref<string | undefined>(undefined)
const pasteModalOpen = ref(false)
const reviewModalOpen = ref(false)
const reviewQueueCases = ref<TestCaseItem[]>([])

// 存为回归用例集弹窗
const saveSetModalOpen = ref(false)
const saveSetSaving = ref(false)
const saveSetForm = reactive({
  name: '',
  kind: 'filter' as 'filter' | 'snapshot',
  scope: 'shared' as 'shared' | 'personal',
})

// 批量操作弹窗
const batchModalOpen = ref(false)
const batchActionType = ref<'priority' | 'module' | 'platforms' | 'review'>('priority')
const batchTargetPriority = ref('P1')
const batchTargetModuleId = ref<string | undefined>(undefined)
const batchTargetPlatforms = ref<string[]>(['web'])
const batchTargetReviewStatus = ref<'approved' | 'rejected'>('approved')
const batchTargetReviewComment = ref('')
const batchSubmitting = ref(false)

// 新建需求文档弹窗（在需求文档视角下保留原能力）
const docModalOpen = ref(false)
const docForm = reactive({ name: '', code: '', is_folder: false })

// 底部行内回车极速创建
const inlineTitle = ref('')
const inlinePriority = ref('P2')
const inlineCreating = ref(false)
const inlineInputRef = ref<any>(null)

// 融合状态渲染工具
function getFusedStatus(c: TestCaseItem): { text: string; color: string } {
  if (c.status === 'deprecated') return { text: '已废弃', color: 'default' }
  if (c.review_status === 'rejected') return { text: '已驳回', color: 'error' }
  if (c.review_status === 'pending') return { text: '待评审', color: 'warning' }
  return { text: '已生效', color: 'success' }
}

const priorityColors: Record<string, string> = {
  P0: 'red',
  P1: 'orange',
  P2: 'blue',
  P3: 'default',
}

function formatShortDate(dt?: string | null): string {
  if (!dt) return '-'
  const d = new Date(dt)
  if (Number.isNaN(d.getTime())) return dt
  const now = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  const sameYear = d.getFullYear() === now.getFullYear()
  return sameYear
    ? `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
    : `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

// ============ 数据加载 ============
let listFetchSeq = 0

async function loadProjects() {
  try {
    const res: any = await projectApi.list({ limit: 200 })
    projects.value = Array.isArray(res) ? res : res?.items || []
  } catch {
    projects.value = []
  }
}

async function loadModules() {
  try {
    modules.value = await tmCaseApi.listModules({
      project_id: effectiveProjectId.value,
      public_only: isPublicOnly.value || undefined,
    })
  } catch {
    modules.value = []
  }
}

async function loadDocuments() {
  try {
    const res: any = await requirementDocApi.list()
    documents.value = Array.isArray(res) ? res : res?.items || []
  } catch {
    documents.value = []
  }
}

async function loadCaseSets() {
  try {
    caseSets.value = await tmCaseApi.listCaseSets(effectiveProjectId.value)
  } catch {
    caseSets.value = []
  }
}

function buildQueryParams(): Record<string, any> {
  const params: Record<string, any> = {
    skip: (pagination.current - 1) * pagination.pageSize,
    limit: pagination.pageSize,
  }
  if (isPublicOnly.value) {
    params.public_only = true
  } else if (effectiveProjectId.value) {
    params.project_id = effectiveProjectId.value
  }
  if (treeMode.value === 'module') {
    if (unassignedModule.value) params.unassigned_module = true
    else if (selectedModuleId.value) params.module_id = selectedModuleId.value
  } else if (selectedDocumentId.value) {
    params.document_id = selectedDocumentId.value
  }

  if (searchText.value.trim()) params.search = searchText.value.trim()
  if (platformFilter.value) params.platform = platformFilter.value
  if (selectedCaseSetId.value) params.case_set_id = selectedCaseSetId.value

  if (activeCapsule.value === 'high') params.priority = 'P0,P1'
  else if (activeCapsule.value === 'pending') params.review_status = 'pending'
  else if (activeCapsule.value === 'rejected') params.review_status = 'rejected'
  else if (activeCapsule.value === 'mine') params.created_by_me = true
  else if (activeCapsule.value === 'defect') params.source_defect_only = true

  return params
}

async function fetchCases() {
  const seq = ++listFetchSeq
  loading.value = true
  try {
    const res = await tmCaseApi.list(buildQueryParams())
    if (seq !== listFetchSeq) return
    cases.value = res.items || []
    pagination.total = res.total || 0
  } catch (e: any) {
    if (seq === listFetchSeq) {
      message.error(e?.response?.data?.detail || '获取用例列表失败')
      cases.value = []
    }
  } finally {
    if (seq === listFetchSeq) loading.value = false
  }
}

let searchTimer: ReturnType<typeof setTimeout> | null = null
function onSearchInput() {
  if (searchTimer) clearTimeout(searchTimer)
  searchTimer = setTimeout(() => {
    pagination.current = 1
    fetchCases()
  }, 300)
}

function handleProjectScopeChange() {
  selectedModuleId.value = undefined
  unassignedModule.value = false
  selectedCaseSetId.value = undefined
  pagination.current = 1
  Promise.all([loadModules(), loadCaseSets(), fetchCases()])
}

function handleTreeModeChange(nextMode: 'module' | 'document') {
  treeMode.value = nextMode
  pagination.current = 1
  fetchCases()
}

function handleSelectModule(payload: { moduleId?: string; unassigned?: boolean }) {
  selectedModuleId.value = payload.moduleId
  unassignedModule.value = Boolean(payload.unassigned)
  pagination.current = 1
  fetchCases()
}

function handleSelectDocument(docId?: string) {
  selectedDocumentId.value = docId
  pagination.current = 1
  fetchCases()
}

function setCapsule(cap: typeof activeCapsule.value) {
  activeCapsule.value = cap
  pagination.current = 1
  fetchCases()
}

function handleCaseSetChange(setId: string | undefined) {
  selectedCaseSetId.value = setId
  pagination.current = 1
  fetchCases()
}

// ============ 分组计算 ============
const collapsedGroups = reactive<Record<string, boolean>>({})

const groupedCases = computed<Array<{ key: string; label: string; items: TestCaseItem[] }>>(() => {
  if (groupBy.value === 'none') return []
  const buckets = new Map<string, { label: string; items: TestCaseItem[] }>()
  for (const c of cases.value) {
    if (groupBy.value === 'priority') {
      const k = c.priority || 'P2'
      if (!buckets.has(k)) buckets.set(k, { label: `优先级 ${k}`, items: [] })
      buckets.get(k)!.items.push(c)
    } else if (groupBy.value === 'review_status') {
      const fs = getFusedStatus(c)
      if (!buckets.has(fs.text)) buckets.set(fs.text, { label: fs.text, items: [] })
      buckets.get(fs.text)!.items.push(c)
    } else if (groupBy.value === 'platform') {
      const plats = c.platforms?.length ? c.platforms : ['web']
      for (const p of plats) {
        const k = p.toUpperCase()
        if (!buckets.has(k)) buckets.set(k, { label: `适用端 · ${k}`, items: [] })
        buckets.get(k)!.items.push(c)
      }
    }
  }
  return Array.from(buckets.entries()).map(([key, v]) => ({ key, label: v.label, items: v.items }))
})

// ============ 抽屉与 URL 同步 ============
function openDrawerForCase(item: TestCaseItem) {
  activeCaseId.value = item.id
  activeInitialRow.value = item
  drawerOpen.value = true
  syncCaseIdToUrl(item.id)
}

function closeDrawer() {
  drawerOpen.value = false
  activeCaseId.value = null
  activeInitialRow.value = null
  syncCaseIdToUrl(null)
}

function syncCaseIdToUrl(caseId: string | null) {
  const nextQuery: Record<string, any> = { ...route.query }
  if (caseId) nextQuery.caseId = caseId
  else delete nextQuery.caseId
  router.replace({ query: nextQuery }).catch(() => {})
}

function navigateDrawer(delta: -1 | 1) {
  const idx = activeCaseIndex.value
  if (idx < 0) return
  const target = cases.value[idx + delta]
  if (target) openDrawerForCase(target)
}

function handleCaseUpdated(updated: TestCaseItem) {
  const idx = cases.value.findIndex((c) => c.id === updated.id)
  if (idx >= 0) {
    cases.value[idx] = { ...cases.value[idx], ...updated }
  }
  loadModules()
}

function handleCaseDeleted(deletedId: string) {
  cases.value = cases.value.filter((c) => c.id !== deletedId)
  pagination.total = Math.max(0, pagination.total - 1)
  selectedRowKeys.value = selectedRowKeys.value.filter((id) => id !== deletedId)
  if (activeCaseId.value === deletedId) closeDrawer()
  loadModules()
}

// 表格行点击（过滤复选框/按钮防误触）
function customTableRow(record: TestCaseItem) {
  return {
    onClick: (e: MouseEvent) => {
      const target = e.target as HTMLElement | null
      if (
        target?.closest(
          '.ant-table-selection-column, .ant-checkbox-wrapper, input, button, a, .ant-select, .ant-dropdown-trigger'
        )
      ) {
        return
      }
      openDrawerForCase(record)
    },
  }
}

// ============ 底部行内回车极速创建 ============
async function handleInlineQuickCreate() {
  const title = inlineTitle.value.trim()
  if (!title || inlineCreating.value || !canEdit.value) return
  inlineCreating.value = true
  try {
    const created = await tmCaseApi.create({
      title,
      priority: inlinePriority.value,
      project_id: effectiveProjectId.value || null,
      module_id: treeMode.value === 'module' && !unassignedModule.value ? selectedModuleId.value || null : null,
      document_id: treeMode.value === 'document' ? selectedDocumentId.value || null : null,
      platforms: platformFilter.value ? [platformFilter.value] : ['web'],
      status: 'active',
      review_status: 'pending',
    })
    inlineTitle.value = ''
    cases.value.unshift(created)
    pagination.total += 1
    message.success(`已创建 ${created.case_number}`)
    loadModules()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '快速创建失败')
  } finally {
    inlineCreating.value = false
  }
}

// ============ 连续评审 ============
async function openReviewMode() {
  if (!canReview.value) {
    message.warning('当前账号无用例评审权限')
    return
  }
  if (selectedRowKeys.value.length > 0) {
    const selectedSet = new Set(selectedRowKeys.value)
    reviewQueueCases.value = cases.value.filter((c) => selectedSet.has(c.id))
  } else {
    const pendingInPage = cases.value.filter((c) => c.review_status === 'pending' && c.status !== 'deprecated')
    if (pendingInPage.length > 0) {
      reviewQueueCases.value = pendingInPage
    } else {
      try {
        const res = await tmCaseApi.list({
          project_id: effectiveProjectId.value,
          public_only: isPublicOnly.value || undefined,
          review_status: 'pending',
          status: 'active',
          limit: 100,
        })
        reviewQueueCases.value = res.items || []
      } catch {
        reviewQueueCases.value = []
      }
    }
  }
  if (!reviewQueueCases.value.length) {
    message.info('当前范围内没有待评审用例')
    return
  }
  reviewModalOpen.value = true
}

// ============ 动态/静态回归用例集 ============
function openSaveCaseSetModal(defaultKind: 'filter' | 'snapshot' = 'filter') {
  saveSetForm.name = ''
  saveSetForm.kind = defaultKind
  saveSetForm.scope = 'shared'
  saveSetModalOpen.value = true
}

async function submitSaveCaseSet() {
  const name = saveSetForm.name.trim()
  if (!name) {
    message.warning('请输入用例集名称')
    return
  }
  if (saveSetForm.kind === 'snapshot' && !selectedRowKeys.value.length) {
    message.warning('静态快照模式请先勾选至少 1 条用例')
    return
  }
  saveSetSaving.value = true
  try {
    const filterPayload: Record<string, any> = {}
    if (activeCapsule.value === 'high') filterPayload.priority = ['P0', 'P1']
    if (activeCapsule.value === 'pending') filterPayload.review_status = 'pending'
    if (platformFilter.value) filterPayload.platforms = [platformFilter.value]
    if (selectedModuleId.value) filterPayload.module_ids = [selectedModuleId.value]
    if (searchText.value.trim()) filterPayload.search = searchText.value.trim()
    filterPayload.status = 'active'

    const created = await tmCaseApi.createCaseSet({
      name,
      project_id: effectiveProjectId.value || null,
      kind: saveSetForm.kind,
      filter_json: saveSetForm.kind === 'filter' ? filterPayload : {},
      case_ids_json: saveSetForm.kind === 'snapshot' ? [...selectedRowKeys.value] : [],
      scope: saveSetForm.scope,
    })
    message.success(`已保存用例集「${created.name}」`)
    saveSetModalOpen.value = false
    await loadCaseSets()
    selectedCaseSetId.value = created.id
    fetchCases()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '保存用例集失败')
  } finally {
    saveSetSaving.value = false
  }
}

function confirmDeleteCurrentCaseSet() {
  const current = caseSets.value.find((s) => s.id === selectedCaseSetId.value)
  if (!current) return
  Modal.confirm({
    title: `删除回归用例集「${current.name}」？`,
    content: '仅删除该用例集规则，不会删除其中的测试用例。',
    okType: 'danger',
    onOk: async () => {
      try {
        await tmCaseApi.deleteCaseSet(current.id)
        message.success('用例集已删除')
        selectedCaseSetId.value = undefined
        await loadCaseSets()
        fetchCases()
      } catch (e: any) {
        message.error(e?.response?.data?.detail || '删除失败')
      }
    },
  })
}

// ============ 批量操作 ============
function openBatchModal(action: typeof batchActionType.value) {
  if (!selectedRowKeys.value.length) return
  batchActionType.value = action
  batchTargetReviewComment.value = ''
  batchModalOpen.value = true
}

async function submitBatchUpdate() {
  if (!selectedRowKeys.value.length) return
  batchSubmitting.value = true
  try {
    const payload: any = { ids: [...selectedRowKeys.value] }
    if (batchActionType.value === 'priority') payload.priority = batchTargetPriority.value
    else if (batchActionType.value === 'module') payload.module_id = batchTargetModuleId.value
    else if (batchActionType.value === 'platforms') payload.platforms = batchTargetPlatforms.value
    else if (batchActionType.value === 'review') {
      payload.review_status = batchTargetReviewStatus.value
      payload.review_comment = batchTargetReviewComment.value.trim() || undefined
    }
    await tmCaseApi.batchUpdate(payload)
    message.success(`已批量更新 ${selectedRowKeys.value.length} 条用例`)
    batchModalOpen.value = false
    selectedRowKeys.value = []
    await Promise.all([fetchCases(), loadModules()])
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '批量更新失败')
  } finally {
    batchSubmitting.value = false
  }
}

function confirmBatchDelete() {
  if (!selectedRowKeys.value.length) return
  Modal.confirm({
    title: `批量删除 ${selectedRowKeys.value.length} 条用例？`,
    content: '删除后用例将从列表中隐藏，已执行的测试历史记录不受影响。',
    okType: 'danger',
    onOk: async () => {
      try {
        await tmCaseApi.batchDelete(selectedRowKeys.value)
        message.success('批量删除成功')
        selectedRowKeys.value = []
        await Promise.all([fetchCases(), loadModules()])
      } catch (e: any) {
        message.error(e?.response?.data?.detail || '批量删除失败')
      }
    },
  })
}

// ============ Excel 导入导出 & 分析文档 ============
async function handleDownloadTemplate() {
  try {
    const blob = await tmCaseApi.downloadTemplate()
    const url = window.URL.createObjectURL(new Blob([blob]))
    const a = document.createElement('a')
    a.href = url
    a.download = 'test_case_template.xlsx'
    document.body.appendChild(a)
    a.click()
    a.remove()
    window.URL.revokeObjectURL(url)
  } catch {
    message.error('下载模板失败')
  }
}

async function handleExportExcel() {
  try {
    const blob = await tmCaseApi.exportAll({
      project_id: effectiveProjectId.value,
      document_id: treeMode.value === 'document' ? selectedDocumentId.value : undefined,
      module_id: treeMode.value === 'module' ? selectedModuleId.value : undefined,
    })
    const url = window.URL.createObjectURL(new Blob([blob]))
    const a = document.createElement('a')
    a.href = url
    a.download = `NovaDev_Cases_${Date.now()}.xlsx`
    document.body.appendChild(a)
    a.click()
    a.remove()
    window.URL.revokeObjectURL(url)
  } catch {
    message.error('导出 Excel 失败')
  }
}

async function handleExcelImport(options: any) {
  try {
    const res = await tmCaseApi.importCases(options.file, {
      project_id: effectiveProjectId.value,
      module_id: treeMode.value === 'module' ? selectedModuleId.value : undefined,
      document_id: treeMode.value === 'document' ? selectedDocumentId.value : undefined,
    })
    message.success(res?.message || 'Excel 导入成功')
    options.onSuccess?.(res)
    await Promise.all([fetchCases(), loadModules()])
  } catch (e: any) {
    message.error(e?.response?.data?.detail || 'Excel 导入失败')
    options.onError?.(e)
  }
}

async function submitCreateDoc() {
  if (!docForm.name.trim()) {
    message.warning('请输入文档名称')
    return
  }
  try {
    await requirementDocApi.create({
      name: docForm.name.trim(),
      code: docForm.code.trim() || undefined,
      project_id: effectiveProjectId.value || undefined,
      is_folder: docForm.is_folder,
    })
    message.success('需求文档已创建')
    docModalOpen.value = false
    docForm.name = ''
    docForm.code = ''
    await loadDocuments()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建失败')
  }
}

async function downloadSelectedDocAnalysis() {
  const doc = selectedDocument.value
  if (!doc?.link) return
  try {
    let blob: Blob
    let filename = `${doc.name}_测试分析.opml`
    if (doc.link.includes('/analysis/download')) {
      blob = await requirementDocApi.downloadAnalysis(doc.id, filename)
    } else {
      const parts = doc.link.split('/')
      const recordId = parts[parts.indexOf('records') + 1]
      if (!recordId) return
      blob = await aiApi.downloadXMind(recordId)
    }
    const url = window.URL.createObjectURL(new Blob([blob]))
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    document.body.appendChild(a)
    a.click()
    a.remove()
    window.URL.revokeObjectURL(url)
  } catch {
    message.error('下载测试分析文档失败')
  }
}

// ============ 键盘快捷键（防输入态 & 防可见弹窗误触） ============
function isEditableTarget(el: EventTarget | null): boolean {
  if (!(el instanceof HTMLElement)) return false
  const tag = el.tagName.toUpperCase()
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || el.isContentEditable
}

function hasVisibleModal(): boolean {
  const wraps = document.querySelectorAll('.ant-modal-wrap')
  for (const el of Array.from(wraps)) {
    if (window.getComputedStyle(el).display !== 'none') return true
  }
  return false
}

function handleGlobalKeydown(e: KeyboardEvent) {
  if (hasVisibleModal() || reviewModalOpen.value || pasteModalOpen.value || formModalOpen.value) return
  if (isEditableTarget(e.target)) return
  if (e.metaKey || e.ctrlKey || e.altKey) return

  if (e.key === 'Escape' && drawerOpen.value) {
    e.preventDefault()
    closeDrawer()
    return
  }
  const key = e.key.toLowerCase()
  if (key === 'j' && drawerOpen.value) {
    e.preventDefault()
    navigateDrawer(1)
  } else if (key === 'k' && drawerOpen.value) {
    e.preventDefault()
    navigateDrawer(-1)
  } else if (key === 'c' && canEdit.value) {
    e.preventDefault()
    inlineInputRef.value?.focus?.()
  }
}

// ============ 表格列定义（60fps 轻量 DOM） ============
const columns = [
  { title: '编号', dataIndex: 'case_number', key: 'case_number', width: 132 },
  { title: '用例标题', dataIndex: 'title', key: 'title', ellipsis: true },
  { title: '优先级', dataIndex: 'priority', key: 'priority', width: 78 },
  { title: '适用端', dataIndex: 'platforms', key: 'platforms', width: 138 },
  { title: '模块', dataIndex: 'module', key: 'module', width: 130, ellipsis: true },
  { title: '状态', dataIndex: 'status', key: 'status', width: 92 },
  { title: '更新时间', dataIndex: 'updated_at', key: 'updated_at', width: 126 },
]

function handleTableChange(pag: any) {
  pagination.current = pag.current
  pagination.pageSize = pag.pageSize
  fetchCases()
}

// ============ URL 参数初始化 ============
async function applyRouteQuery() {
  const q = route.query
  if (typeof q.projectId === 'string' && q.projectId) {
    projectScope.value = q.projectId
  }
  if (typeof q.moduleId === 'string' && q.moduleId) {
    treeMode.value = 'module'
    selectedModuleId.value = q.moduleId
  }
  if (typeof q.docId === 'string' && q.docId) {
    treeMode.value = 'document'
    selectedDocumentId.value = q.docId
  }
  if (q.reviewStatus === 'pending') {
    activeCapsule.value = 'pending'
  } else if (q.reviewStatus === 'rejected') {
    activeCapsule.value = 'rejected'
  }

  await Promise.all([loadProjects(), loadModules(), loadDocuments(), loadCaseSets()])
  await fetchCases()

  if (typeof q.caseId === 'string' && q.caseId) {
    const matched = cases.value.find((c) => c.id === q.caseId) || null
    activeCaseId.value = q.caseId
    activeInitialRow.value = matched
    drawerOpen.value = true
  }
  if (q.reviewMode === '1') {
    openReviewMode()
  }
  if (q.quickCreate === '1' && canEdit.value) {
    editingCaseId.value = undefined
    pendingRequirementId.value = typeof q.requirementId === 'string' && q.requirementId ? q.requirementId : null
    formModalOpen.value = true
    const nextQ = { ...route.query }
    delete nextQ.quickCreate
    delete nextQ.requirementId
    router.replace({ query: nextQ })
  }
}

const pendingRequirementId = ref<string | null>(null)
watch(formModalOpen, (opened) => {
  if (!opened) {
    pendingRequirementId.value = null
  }
})

watch(
  () => route.query.caseId,
  (val) => {
    if (typeof val === 'string' && val) {
      if (activeCaseId.value !== val || !drawerOpen.value) {
        activeCaseId.value = val
        activeInitialRow.value = cases.value.find((c) => c.id === val) || null
        drawerOpen.value = true
      }
    } else if (!val && drawerOpen.value) {
      drawerOpen.value = false
      activeCaseId.value = null
    }
  }
)

onMounted(() => {
  window.addEventListener('keydown', handleGlobalKeydown)
  applyRouteQuery()
})

onActivated(() => {
  loadModules()
  loadDocuments()
  fetchCases()
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleGlobalKeydown)
  if (searchTimer) clearTimeout(searchTimer)
})
</script>

<template>
  <div class="case-library-page">
    <!-- 左侧双视角目录树（可拖拽宽度 & 折叠） -->
    <aside
      class="left-tree-pane"
      :class="{ collapsed: sidebarCollapsed }"
      :style="{
        background: token.colorBgContainer,
        width: sidebarCollapsed ? '0px' : `${sidebarWidth}px`,
        minWidth: sidebarCollapsed ? '0px' : `${sidebarWidth}px`,
      }"
    >
      <div v-show="!sidebarCollapsed" class="left-pane-inner">
        <div class="project-scope-box">
          <a-select
            v-model:value="projectScope"
            size="small"
            style="width: 100%"
            show-search
            option-filter-prop="label"
            @change="handleProjectScopeChange"
          >
            <a-select-option value="__all__" label="全部用例">全部项目 + 公共用例</a-select-option>
            <a-select-option value="__public__" label="公共用例">仅看公共用例（无项目）</a-select-option>
            <a-select-option v-for="p in projects" :key="p.id" :value="p.id" :label="p.name">
              {{ p.name }}
            </a-select-option>
          </a-select>
        </div>

        <CaseModuleTree
          :mode="treeMode"
          :project-id="effectiveProjectId"
          :public-only="isPublicOnly"
          :modules="modules"
          :documents="documents"
          :selected-module-id="selectedModuleId"
          :unassigned-module="unassignedModule"
          :selected-document-id="selectedDocumentId"
          :total-case-count="pagination.total"
          :can-edit="canEdit"
          @update:mode="handleTreeModeChange"
          @select-module="handleSelectModule"
          @select-document="handleSelectDocument"
          @modules-changed="loadModules"
        />

        <div v-if="treeMode === 'document' && canEdit" class="doc-footer-btn">
          <a-button block size="small" type="dashed" @click="docModalOpen = true">
            <FolderAddOutlined /> 新建需求文档
          </a-button>
        </div>
      </div>

      <div v-show="!sidebarCollapsed" class="sidebar-resizer" @mousedown="startSidebarResize" />
      <button
        type="button"
        class="sidebar-collapse-btn"
        :title="sidebarCollapsed ? '展开目录树' : '收起目录树'"
        @click="sidebarCollapsed = !sidebarCollapsed"
      >
        <RightOutlined v-if="sidebarCollapsed" />
        <LeftOutlined v-else />
      </button>
    </aside>

    <!-- 右侧主工作区 -->
    <main class="right-main-pane" :style="{ background: token.colorBgContainer }">
      <!-- 顶部单行紧凑工具栏 -->
      <div class="toolbar-row-1">
        <div class="toolbar-left">
          <a-input
            v-model:value="searchText"
            placeholder="搜索编号 / 标题 / 前置条件 / 步骤..."
            allow-clear
            size="middle"
            style="width: 240px"
            @input="onSearchInput"
            @pressEnter="fetchCases"
          >
            <template #prefix><SearchOutlined /></template>
          </a-input>

          <a-select
            v-model:value="platformFilter"
            placeholder="适用端"
            allow-clear
            style="width: 112px"
            @change="() => { pagination.current = 1; fetchCases() }"
          >
            <a-select-option value="web">Web</a-select-option>
            <a-select-option value="android">Android</a-select-option>
            <a-select-option value="ios">iOS</a-select-option>
            <a-select-option value="api">API</a-select-option>
          </a-select>

          <a-select v-model:value="groupBy" style="width: 122px">
            <a-select-option value="none">不分组</a-select-option>
            <a-select-option value="platform">按适用端分组</a-select-option>
            <a-select-option value="priority">按优先级分组</a-select-option>
            <a-select-option value="review_status">按评审态分组</a-select-option>
          </a-select>

          <!-- 动态/静态回归用例集 -->
          <div class="case-set-picker">
            <a-select
              :value="selectedCaseSetId"
              placeholder="回归用例集"
              allow-clear
              style="width: 158px"
              @change="handleCaseSetChange"
            >
              <a-select-option v-for="s in caseSets" :key="s.id" :value="s.id">
                <BookOutlined style="margin-right: 4px" />
                {{ s.name }}
                <span class="set-kind-hint">{{ s.kind === 'filter' ? '动态' : '静态' }}</span>
              </a-select-option>
            </a-select>
            <a-tooltip v-if="canEdit" title="将当前筛选条件保存为动态回归集">
              <a-button size="middle" @click="openSaveCaseSetModal('filter')">存为集</a-button>
            </a-tooltip>
            <a-tooltip v-if="selectedCaseSetId && canEdit" title="删除当前选中的回归集">
              <a-button size="middle" danger type="text" @click="confirmDeleteCurrentCaseSet">
                <DeleteOutlined />
              </a-button>
            </a-tooltip>
          </div>
        </div>

        <div class="toolbar-right">
          <a-button v-if="canReview" @click="openReviewMode">
            <AuditOutlined /> 连续评审
          </a-button>
          <a-button v-if="canEdit" @click="pasteModalOpen = true">
            <SnippetsOutlined /> 粘贴快录
          </a-button>
          <a-button
            v-if="canEdit"
            type="primary"
            @click="() => { editingCaseId = undefined; formModalOpen = true }"
          >
            <PlusOutlined /> 新建用例
          </a-button>
          <a-dropdown placement="bottomRight" :trigger="['click']">
            <a-button>更多 <DownOutlined /></a-button>
            <template #overlay>
              <a-menu>
                <a-menu-item v-if="canEdit" key="tpl" @click="handleDownloadTemplate">
                  <DownloadOutlined /> 下载 Excel 模板
                </a-menu-item>
                <a-menu-item v-if="canEdit" key="import">
                  <a-upload :custom-request="handleExcelImport" :show-upload-list="false" accept=".xlsx,.xls">
                    <span><UploadOutlined /> Excel 导入用例</span>
                  </a-upload>
                </a-menu-item>
                <a-menu-item v-if="canExport" key="export" @click="handleExportExcel">
                  <ExportOutlined /> 导出当前视图 Excel
                </a-menu-item>
              </a-menu>
            </template>
          </a-dropdown>
        </div>
      </div>

      <!-- 第 2 行：高频筛选胶囊 + 需求分析文档快捷入口 -->
      <div class="toolbar-row-2">
        <div class="capsules-bar">
          <button
            v-for="cap in [
              { key: 'all', label: '全部' },
              { key: 'high', label: 'P0 / P1' },
              { key: 'pending', label: '待评审' },
              { key: 'rejected', label: '已驳回' },
              { key: 'mine', label: '我创建的' },
              { key: 'defect', label: '缺陷反哺' },
            ]"
            :key="cap.key"
            type="button"
            class="capsule-pill"
            :class="{ active: activeCapsule === cap.key }"
            @click="setCapsule(cap.key as any)"
          >
            {{ cap.label }}
          </button>
          <span class="total-hint">共 {{ pagination.total }} 条 · 键盘 J/K 切单 · C 极速建用例</span>
        </div>

        <div v-if="treeMode === 'document' && selectedDocument?.link" class="doc-analysis-pill">
          <a-tag color="purple" style="cursor: pointer; margin: 0" @click="downloadSelectedDocAnalysis">
            <DownloadOutlined /> 下载「{{ selectedDocument.name }}」测试分析文档
          </a-tag>
        </div>
      </div>

      <!-- 批量操作浮条 -->
      <div v-if="selectedRowKeys.length > 0" class="batch-action-bar">
        <span>已勾选 <strong>{{ selectedRowKeys.length }}</strong> 条用例</span>
        <a-space :size="8">
          <a-button v-if="canReview" size="small" type="primary" @click="openBatchModal('review')">
            <CheckCircleOutlined /> 批量评审
          </a-button>
          <a-button v-if="canEdit" size="small" @click="openBatchModal('priority')">改优先级</a-button>
          <a-button v-if="canEdit" size="small" @click="openBatchModal('module')">移动模块</a-button>
          <a-button v-if="canEdit" size="small" @click="openBatchModal('platforms')">改适用端</a-button>
          <a-button v-if="canEdit" size="small" @click="openSaveCaseSetModal('snapshot')">存为静态集</a-button>
          <a-button v-if="canDelete" size="small" danger @click="confirmBatchDelete">批量删除</a-button>
          <a-button size="small" type="link" @click="selectedRowKeys = []">取消勾选</a-button>
        </a-space>
      </div>

      <!-- 主表格区（普通表 / 分组表） -->
      <div class="table-scroll-area">
        <template v-if="groupBy === 'none'">
          <a-table
            :columns="columns"
            :data-source="cases"
            :loading="loading"
            row-key="id"
            size="small"
            :custom-row="customTableRow"
            :row-class-name="(r: TestCaseItem) => (r.id === activeCaseId && drawerOpen ? 'active-case-row' : '')"
            :row-selection="{
              selectedRowKeys,
              onChange: (keys: any[]) => (selectedRowKeys = keys as string[]),
            }"
            :pagination="{
              current: pagination.current,
              pageSize: pagination.pageSize,
              total: pagination.total,
              showSizeChanger: true,
              pageSizeOptions: ['20', '50', '100'],
              showTotal: (t: number) => `共 ${t} 条`,
            }"
            @change="handleTableChange"
          >
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'case_number'">
                <span class="mono-num">{{ record.case_number }}</span>
              </template>
              <template v-else-if="column.key === 'title'">
                <div class="title-cell">
                  <span class="title-main" :title="record.title">{{ record.title }}</span>
                  <a-tooltip v-if="record.source_defect_id" title="由线上/测试缺陷沉淀而来">
                    <BugOutlined class="defect-src-icon" />
                  </a-tooltip>
                </div>
              </template>
              <template v-else-if="column.key === 'priority'">
                <a-tag :color="priorityColors[record.priority] || 'default'" style="margin: 0">
                  {{ record.priority }}
                </a-tag>
              </template>
              <template v-else-if="column.key === 'platforms'">
                <div class="plat-tags">
                  <a-tag
                    v-for="p in record.platforms || ['web']"
                    :key="p"
                    color="geekblue"
                    class="mini-plat-tag"
                  >
                    {{ p.toUpperCase() }}
                  </a-tag>
                </div>
              </template>
              <template v-else-if="column.key === 'module'">
                <span class="muted-cell">{{ record.module || '未分类' }}</span>
              </template>
              <template v-else-if="column.key === 'status'">
                <a-tag :color="getFusedStatus(record).color" style="margin: 0">
                  {{ getFusedStatus(record).text }}
                </a-tag>
              </template>
              <template v-else-if="column.key === 'updated_at'">
                <span class="muted-cell">{{ formatShortDate(record.updated_at) }}</span>
              </template>
            </template>
          </a-table>
        </template>

        <!-- 分组视图 -->
        <div v-else class="grouped-view-container">
          <a-spin :spinning="loading">
            <a-empty v-if="!groupedCases.length" description="暂无符合条件的测试用例" />
            <div v-for="grp in groupedCases" :key="grp.key" class="group-block">
              <div
                class="group-block-head"
                @click="collapsedGroups[grp.key] = !collapsedGroups[grp.key]"
              >
                <AppstoreOutlined />
                <span class="grp-title">{{ grp.label }}</span>
                <a-badge :count="grp.items.length" :overflow-count="999" />
              </div>
              <div v-show="!collapsedGroups[grp.key]" class="group-rows">
                <div
                  v-for="item in grp.items"
                  :key="item.id"
                  class="group-case-row"
                  :class="{ active: item.id === activeCaseId && drawerOpen }"
                  @click="openDrawerForCase(item)"
                >
                  <span class="mono-num">{{ item.case_number }}</span>
                  <span class="grp-row-title">{{ item.title }}</span>
                  <a-tag :color="priorityColors[item.priority] || 'default'" style="margin: 0">
                    {{ item.priority }}
                  </a-tag>
                  <a-tag :color="getFusedStatus(item).color" style="margin: 0">
                    {{ getFusedStatus(item).text }}
                  </a-tag>
                </div>
              </div>
            </div>
          </a-spin>
        </div>
      </div>

      <!-- 底部行内回车极速创建条 -->
      <div v-if="canEdit" class="inline-quick-create-bar">
        <PlusOutlined class="quick-plus" />
        <a-input
          ref="inlineInputRef"
          v-model:value="inlineTitle"
          :bordered="false"
          placeholder="输入用例标题，按 Enter 回车极速创建到当前模块（快捷键 C 聚焦）..."
          :disabled="inlineCreating"
          @pressEnter="handleInlineQuickCreate"
        />
        <a-select v-model:value="inlinePriority" size="small" style="width: 72px">
          <a-select-option value="P0">P0</a-select-option>
          <a-select-option value="P1">P1</a-select-option>
          <a-select-option value="P2">P2</a-select-option>
          <a-select-option value="P3">P3</a-select-option>
        </a-select>
        <a-button
          type="primary"
          size="small"
          :loading="inlineCreating"
          :disabled="!inlineTitle.trim()"
          @click="handleInlineQuickCreate"
        >
          回车新建
        </a-button>
      </div>
    </main>

    <!-- 分屏详情抽屉 -->
    <CaseDetailDrawer
      :open="drawerOpen"
      :case-id="activeCaseId"
      :initial-row="activeInitialRow"
      :modules="modules"
      :projects="projects"
      :documents="documents"
      :can-edit="canEdit"
      :can-review="canReview"
      :can-delete="canDelete"
      :can-prev="canPrevCase"
      :can-next="canNextCase"
      :index-label="drawerIndexLabel"
      @close="closeDrawer"
      @prev="navigateDrawer(-1)"
      @next="navigateDrawer(1)"
      @updated="handleCaseUpdated"
      @deleted="handleCaseDeleted"
    />

    <!-- 新建/完整编辑用例弹窗 -->
    <CaseFormModal
      v-model:open="formModalOpen"
      :case-id="editingCaseId"
      :initial-project-id="effectiveProjectId || null"
      :initial-requirement-id="pendingRequirementId"
      :initial-module-id="treeMode === 'module' && !unassignedModule ? selectedModuleId || null : null"
      :initial-doc-id="treeMode === 'document' ? selectedDocumentId || null : null"
      :modules="modules"
      :projects="projects"
      :documents="documents"
      @success="() => { fetchCases(); loadModules() }"
    />

    <!-- 飞书/Excel RFC-4180 多行粘贴快录弹窗 -->
    <CaseQuickPasteModal
      v-model:open="pasteModalOpen"
      :project-id="effectiveProjectId || null"
      :module-id="treeMode === 'module' && !unassignedModule ? selectedModuleId || null : null"
      :document-id="treeMode === 'document' ? selectedDocumentId || null : null"
      @created="() => { fetchCases(); loadModules() }"
    />

    <!-- 沉浸式连续评审弹窗（A/R/S + 退场汇总通知） -->
    <CaseReviewModeModal
      v-model:open="reviewModalOpen"
      :cases="reviewQueueCases"
      @reviewed="fetchCases"
    />

    <!-- 保存为动态/静态回归用例集弹窗 -->
    <a-modal
      v-model:open="saveSetModalOpen"
      title="保存为回归用例集"
      :confirm-loading="saveSetSaving"
      width="460px"
      @ok="submitSaveCaseSet"
    >
      <a-form layout="vertical">
        <a-form-item label="用例集名称" required>
          <a-input v-model:value="saveSetForm.name" placeholder="例如：发版 P0-P1 核心冒烟集" />
        </a-form-item>
        <a-form-item label="集合类型">
          <a-radio-group v-model:value="saveSetForm.kind">
            <a-radio value="filter">动态筛选集（实时匹配当前筛选规则）</a-radio>
            <a-radio value="snapshot" :disabled="!selectedRowKeys.length">
              静态快照集（固化当前勾选的 {{ selectedRowKeys.length }} 条）
            </a-radio>
          </a-radio-group>
        </a-form-item>
        <a-form-item label="可见范围">
          <a-radio-group v-model:value="saveSetForm.scope">
            <a-radio value="shared">团队共享（建轮次可直接选用）</a-radio>
            <a-radio value="personal">仅个人可见</a-radio>
          </a-radio-group>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 批量更新弹窗 -->
    <a-modal
      v-model:open="batchModalOpen"
      :title="`批量修改（已选 ${selectedRowKeys.length} 条）`"
      :confirm-loading="batchSubmitting"
      width="420px"
      @ok="submitBatchUpdate"
    >
      <a-form layout="vertical">
        <a-form-item v-if="batchActionType === 'priority'" label="目标优先级">
          <a-select v-model:value="batchTargetPriority">
            <a-select-option value="P0">P0</a-select-option>
            <a-select-option value="P1">P1</a-select-option>
            <a-select-option value="P2">P2</a-select-option>
            <a-select-option value="P3">P3</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item v-else-if="batchActionType === 'module'" label="移动到功能模块">
          <a-select
            v-model:value="batchTargetModuleId"
            placeholder="选择目标模块"
            show-search
            option-filter-prop="label"
          >
            <a-select-option v-for="m in modules" :key="m.id" :value="m.id" :label="m.module_name">
              {{ m.module_name }}
            </a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item v-else-if="batchActionType === 'platforms'" label="目标适用端">
          <a-select v-model:value="batchTargetPlatforms" mode="multiple">
            <a-select-option value="web">Web</a-select-option>
            <a-select-option value="android">Android</a-select-option>
            <a-select-option value="ios">iOS</a-select-option>
            <a-select-option value="api">API</a-select-option>
          </a-select>
        </a-form-item>
        <template v-else-if="batchActionType === 'review'">
          <a-form-item label="评审结论">
            <a-radio-group v-model:value="batchTargetReviewStatus">
              <a-radio value="approved">批量通过评审</a-radio>
              <a-radio value="rejected">批量驳回</a-radio>
            </a-radio-group>
          </a-form-item>
          <a-form-item v-if="batchTargetReviewStatus === 'rejected'" label="驳回原因">
            <a-textarea v-model:value="batchTargetReviewComment" :rows="3" placeholder="填写统一驳回意见..." />
          </a-form-item>
        </template>
      </a-form>
    </a-modal>

    <!-- 新建需求文档弹窗 -->
    <a-modal v-model:open="docModalOpen" title="新建需求文档" width="440px" @ok="submitCreateDoc">
      <a-form layout="vertical">
        <a-form-item label="文档名称" required>
          <a-input v-model:value="docForm.name" placeholder="例如：V3.2 支付改版需求规格" />
        </a-form-item>
        <a-form-item label="文档编号（可选，留空自动生成）">
          <a-input v-model:value="docForm.code" placeholder="例如：PRD-2026-032" />
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<style scoped>
.case-library-page {
  display: flex;
  height: calc(100vh - 64px);
  overflow: hidden;
  gap: 12px;
}
.left-tree-pane {
  position: relative;
  border-radius: 10px;
  border: 1px solid rgba(148, 163, 184, 0.16);
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
  transition: width 0.2s ease;
}
.left-tree-pane.collapsed {
  border: none;
}
.left-pane-inner {
  display: flex;
  flex-direction: column;
  height: 100%;
  overflow: hidden;
}
.project-scope-box {
  padding: 10px 10px 8px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.12);
}
.doc-footer-btn {
  padding: 8px 10px;
  border-top: 1px solid rgba(148, 163, 184, 0.12);
}
.sidebar-resizer {
  position: absolute;
  top: 0;
  right: -3px;
  width: 6px;
  height: 100%;
  cursor: col-resize;
  z-index: 5;
}
.sidebar-collapse-btn {
  position: absolute;
  top: 50%;
  right: -13px;
  transform: translateY(-50%);
  width: 24px;
  height: 44px;
  border-radius: 0 8px 8px 0;
  border: 1px solid rgba(148, 163, 184, 0.22);
  border-left: none;
  background: var(--ant-color-bg-container, #1f1f1f);
  color: inherit;
  cursor: pointer;
  z-index: 6;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 11px;
  opacity: 0.78;
}
.sidebar-collapse-btn:hover {
  opacity: 1;
}
.right-main-pane {
  flex: 1;
  min-width: 0;
  border-radius: 10px;
  border: 1px solid rgba(148, 163, 184, 0.16);
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
.toolbar-row-1 {
  padding: 12px 14px 8px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.toolbar-left,
.toolbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.case-set-picker {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.set-kind-hint {
  font-size: 11px;
  opacity: 0.6;
  margin-left: 4px;
}
.toolbar-row-2 {
  padding: 0 14px 10px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.14);
  flex-wrap: wrap;
}
.capsules-bar {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.capsule-pill {
  border: 1px solid rgba(148, 163, 184, 0.24);
  background: transparent;
  color: inherit;
  border-radius: 999px;
  padding: 3px 11px;
  font-size: 12px;
  cursor: pointer;
  opacity: 0.8;
  transition: all 0.15s;
}
.capsule-pill:hover {
  border-color: #38bdf8;
  color: #38bdf8;
}
.capsule-pill.active {
  background: rgba(56, 189, 248, 0.16);
  border-color: #38bdf8;
  color: #38bdf8;
  font-weight: 600;
  opacity: 1;
}
.total-hint {
  font-size: 12px;
  opacity: 0.55;
  margin-left: 6px;
}
.batch-action-bar {
  padding: 8px 14px;
  background: rgba(56, 189, 248, 0.1);
  border-bottom: 1px solid rgba(56, 189, 248, 0.25);
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 13px;
}
.table-scroll-area {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 8px 12px;
}
.table-scroll-area :deep(.ant-table-row) {
  cursor: pointer;
}
.table-scroll-area :deep(.active-case-row > td) {
  background: rgba(56, 189, 248, 0.12) !important;
}
.mono-num {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  color: #38bdf8;
}
.title-cell {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.title-main {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.defect-src-icon {
  color: #fa541c;
  flex-shrink: 0;
}
.plat-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.mini-plat-tag {
  margin: 0;
  font-size: 11px;
  line-height: 18px;
  padding: 0 5px;
}
.muted-cell {
  font-size: 12px;
  opacity: 0.72;
}
.grouped-view-container {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.group-block {
  border: 1px solid rgba(148, 163, 184, 0.16);
  border-radius: 8px;
  overflow: hidden;
}
.group-block-head {
  padding: 8px 12px;
  background: rgba(148, 163, 184, 0.08);
  display: flex;
  align-items: center;
  gap: 8px;
  cursor: pointer;
  font-weight: 600;
  font-size: 13px;
}
.group-rows {
  display: flex;
  flex-direction: column;
}
.group-case-row {
  display: grid;
  grid-template-columns: 130px 1fr 56px 76px;
  align-items: center;
  gap: 10px;
  padding: 8px 12px;
  border-top: 1px solid rgba(148, 163, 184, 0.1);
  cursor: pointer;
}
.group-case-row:hover {
  background: rgba(56, 189, 248, 0.06);
}
.group-case-row.active {
  background: rgba(56, 189, 248, 0.14);
}
.grp-row-title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
}
.inline-quick-create-bar {
  padding: 8px 14px;
  border-top: 1px solid rgba(148, 163, 184, 0.16);
  display: flex;
  align-items: center;
  gap: 8px;
  background: rgba(148, 163, 184, 0.04);
  flex-shrink: 0;
}
.quick-plus {
  color: #38bdf8;
  font-size: 14px;
}
</style>
