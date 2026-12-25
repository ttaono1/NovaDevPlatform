<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { message, Modal } from 'ant-design-vue'
import dayjs from 'dayjs'
import {
  SyncOutlined,
  CloudDownloadOutlined,
  UploadOutlined,
  PlusOutlined,
  CheckCircleOutlined,
  DiffOutlined,
  HistoryOutlined,
  LockOutlined,
  WarningOutlined,
  DeleteOutlined,
  SwapOutlined,
} from '@ant-design/icons-vue'
import {
  apiSyncApi,
  type ApiSyncSourceItem,
  type OpenAPIPreviewResult,
  type PortalRequirementItem,
  type ApiSyncVersionItem,
  type EndpointDiffItem,
} from '@/modules/api-testing/api/apiSyncApi'

const props = defineProps<{
  open: boolean
  projectId?: string
  projectName?: string
  space: string
}>()

const emit = defineEmits<{
  (e: 'update:open', val: boolean): void
  (e: 'synced', payload?: { requirementId?: string; requirementTitle?: string; goFilter?: boolean }): void
}>()

const visible = computed({
  get: () => props.open,
  set: (v) => emit('update:open', v),
})

const activeTab = ref<'sync' | 'diff' | 'versions'>('sync')
const loadingSources = ref(false)
const sources = ref<ApiSyncSourceItem[]>([])
const activeSourceId = ref<string>('')

const activeSource = computed(() => sources.value.find((s) => s.id === activeSourceId.value) || null)

// === 新建/编辑同步源表单 ===
const createFormVisible = ref(false)
const savingSource = ref(false)
const sourceForm = ref({
  name: 'UG Platform Mock',
  spec_url: 'http://172.16.14.201:3000/openapi.yaml',
  meta_url: '',
})

// === Tab 1: 预览 & 按服务/模块/需求导入 ===
const importMode = ref<'url' | 'file'>('url')
const syncScopeMode = ref<'service' | 'requirement'>('service')
const previewLoading = ref(false)
const previewData = ref<OpenAPIPreviewResult | null>(null)
const uploadedFile = ref<File | null>(null)
const selectedServices = ref<string[]>([])
const selectedDomains = ref<string[]>([])
const selectedSides = ref<string[]>([])
const versionLabelDraft = ref('')
const genGlobalMockCases = ref<string[]>([])
const genBizMockCases = ref(false)
const overwriteExisting = ref(false)
const importing = ref(false)
const checkingDiff = ref(false)

// === 按需求同步状态 ===
const selectedReqId = ref<string>('')
const showArchivedReqs = ref(false)
const selectedReqChangeTypes = ref<string[]>(['added', 'changed'])
const checkedReqOpKeys = ref<string[]>([])
const reqMergeSafe = ref(true)
const reqMarkRemoved = ref(true)
const lastSyncBanner = ref<{
  text: string
  requirementId?: string
  requirementTitle?: string
} | null>(null)

// 核心三类 + 「其他」（YAML 里的调试运维/开放接口/商户开放接口/第三方回调/服务回调/外部平台对接/调用方待确认等，后端按非核心端类型统一匹配）
const ALL_SIDES = [
  { label: '客户端', value: '客户端' },
  { label: '管理端', value: '管理端' },
  { label: '内部接口', value: '内部接口' },
  { label: '其他（调试运维/开放接口/回调等）', value: '其他' },
]
const globalMockOptions = computed(() =>
  (previewData.value?.global_mock_cases || []).map((c: any) => ({
    label: `${c.key} ${c.label || c.message || ''}`.trim(),
    value: String(c.key),
  }))
)
const selectedMockBizEndpointCount = computed(() => {
  if (!previewData.value || !selectedServices.value.length) return 0
  const selectedSet = new Set(selectedServices.value)
  return previewData.value.services
    .filter((s) => selectedSet.has(s.name))
    .reduce((sum, s) => sum + (s.mock_biz_endpoint_count || 0), 0)
})

const availableDomains = computed(() => {
  if (!previewData.value || !selectedServices.value.length) return []
  const selectedSet = new Set(selectedServices.value)
  const items: { service: string; domain: string; count: number }[] = []
  for (const s of previewData.value.services) {
    if (!selectedSet.has(s.name)) continue
    Object.entries(s.domains || {}).forEach(([dom, cnt]) => {
      items.push({ service: s.name, domain: dom, count: Number(cnt || 0) })
    })
  }
  return items
})

const portalRequirements = computed<PortalRequirementItem[]>(() => previewData.value?.requirements || [])
const activeRequirements = computed(() => portalRequirements.value.filter((r) => !r.archived_on))
const archivedRequirements = computed(() => portalRequirements.value.filter((r) => Boolean(r.archived_on)))
const selectedRequirement = computed(() =>
  portalRequirements.value.find((r) => r.id === selectedReqId.value) || null
)

function sideMatchesClient(epSide: string | undefined, sides: string[]): boolean {
  if (!sides.length) return true
  const s = (epSide || '').trim()
  const core = new Set(['客户端', '管理端', '内部接口'])
  return sides.includes(s) || (sides.includes('其他') && !core.has(s))
}

const filteredReqActiveOps = computed(() => {
  const req = selectedRequirement.value
  if (!req) return []
  const cSet = new Set(selectedReqChangeTypes.value)
  return (req.operations || []).filter(
    (op) =>
      op.change !== 'removed' &&
      op.in_spec !== false &&
      (!cSet.size || cSet.has(op.change)) &&
      sideMatchesClient(op.side, selectedSides.value)
  )
})

const selectedReqRemovedKeys = computed(() => {
  const req = selectedRequirement.value
  if (!req) return []
  return (req.operations || [])
    .filter((op) => op.change === 'removed')
    .map((op) => op.operation_key)
})

watch(
  () => [selectedReqId.value, selectedReqChangeTypes.value.join(','), selectedSides.value.join(',')],
  () => {
    checkedReqOpKeys.value = filteredReqActiveOps.value.map((op) => op.operation_key)
  }
)

watch(selectedServices, () => {
  const valid = new Set(availableDomains.value.map((d) => d.domain))
  selectedDomains.value = selectedDomains.value.filter((d) => valid.has(d))
})

// === Tab 2: 三方差异查看与确认合入 ===
const loadingDiff = ref(false)
const activeDiffVersionId = ref<string>('')
const diffVersionMeta = ref<{ seq: number; label: string; status: string } | null>(null)
const diffSummary = ref<Record<string, number>>({})
const diffItems = ref<EndpointDiffItem[]>([])
const diffFilterType = ref<'all' | 'added' | 'modified' | 'deprecated'>('all')
const diffFilterService = ref<string>('all')
const itemActions = ref<Record<string, string>>({})
const fieldActions = ref<Record<string, Record<string, string>>>({})
const expandedKeys = ref<string[]>([])
const applyingDiff = ref(false)
const showAppliedSnapshot = ref(false)

// === 对比范围查看与调整 ===
const scopeEditVisible = ref(false)
const savingScope = ref(false)
const scopeForm = ref({
  mode: 'requirement' as 'requirement' | 'service' | 'mixed' | 'bound_only',
  subscribed_services: [] as string[],
  subscribed_sides: [] as string[],
  requirement_ids: [] as string[],
})

const scopeRequirementOptions = computed(() => {
  const map = new Map<string, string>()
  for (const r of activeSource.value?.requirements || []) {
    if (r.id) map.set(r.id, r.title || r.id)
  }
  for (const r of previewData.value?.requirements || []) {
    if (r.id && !map.has(r.id)) map.set(r.id, r.title || r.id)
  }
  return Array.from(map.entries()).map(([value, label]) => ({ value, label }))
})

const scopeServiceOptions = computed(() => {
  const set = new Set<string>(activeSource.value?.subscribed_services || [])
  for (const s of previewData.value?.services || []) {
    if (s.name) set.add(s.name)
  }
  const latestVer = versions.value?.[0]
  if (latestVer?.service_summary) {
    Object.keys(latestVer.service_summary).forEach((k) => set.add(k))
  }
  return Array.from(set).sort().map((s) => ({ value: s, label: s }))
})

const scopeSummaryTags = computed(() => {
  const src = activeSource.value
  if (!src) return []
  const tags: { color: string; text: string }[] = []
  const sc = src.sync_scope || {}
  const mode = sc.mode || (src.subscribed_services?.length ? 'service' : 'bound_only')
  const modeTextMap: Record<string, string> = {
    requirement: '按需求拉取',
    service: '按服务拉取',
    mixed: '按需求 + 按服务',
    bound_only: '仅已绑定接口',
  }
  tags.push({ color: mode === 'requirement' ? 'cyan' : 'blue', text: `模式: ${modeTextMap[mode] || mode}` })

  const reqNames = (sc.requirement_ids || []).map((id) => {
    const hit = scopeRequirementOptions.value.find((o) => o.value === id)
    return hit ? hit.label : id
  })
  if (reqNames.length) {
    tags.push({ color: 'purple', text: `需求: ${reqNames.join('、')}` })
  }
  if (src.subscribed_services?.length) {
    tags.push({ color: 'geekblue', text: `服务: ${src.subscribed_services.join('、')}` })
  }
  if (src.subscribed_sides?.length && (mode === 'service' || mode === 'mixed')) {
    tags.push({ color: 'default', text: `端: ${src.subscribed_sides.join('、')}` })
  }
  if (sc.domains?.length) {
    tags.push({ color: 'default', text: `业务域: ${sc.domains.join('、')}` })
  }
  if (sc.operation_keys?.length) {
    tags.push({ color: 'default', text: `精确绑定追踪: ${sc.operation_keys.length} 条` })
  }
  return tags
})

function openScopeEditor() {
  const src = activeSource.value
  if (!src) return
  const sc = src.sync_scope || {}
  const defaultMode = (sc.mode as any) || (src.subscribed_services?.length ? 'service' : 'requirement')
  scopeForm.value = {
    mode: defaultMode,
    subscribed_services: [...(src.subscribed_services || [])],
    subscribed_sides: [...(src.subscribed_sides || [])],
    requirement_ids: [...(sc.requirement_ids || [])],
  }
  scopeEditVisible.value = true
}

async function handleSaveScope() {
  if (!activeSource.value) return
  savingScope.value = true
  try {
    const m = scopeForm.value.mode
    await apiSyncApi.updateScope(activeSource.value.id, {
      mode: m,
      subscribed_services: m === 'requirement' || m === 'bound_only' ? [] : scopeForm.value.subscribed_services,
      subscribed_sides: m === 'requirement' || m === 'bound_only' ? [] : scopeForm.value.subscribed_sides,
      requirement_ids: m === 'service' || m === 'bound_only' ? [] : scopeForm.value.requirement_ids,
    })
    scopeEditVisible.value = false
    message.success('对比范围已更新并重算差异')
    await loadSources()
    if (activeDiffVersionId.value) {
      await loadDiffForVersion(activeDiffVersionId.value)
    }
  } catch (e: any) {
    message.error('保存对比范围失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    savingScope.value = false
  }
}

const filteredDiffItems = computed(() =>
  diffItems.value.filter((it) => {
    if (diffFilterType.value !== 'all' && it.change_type !== diffFilterType.value) return false
    if (diffFilterService.value !== 'all' && it.service !== diffFilterService.value) return false
    return true
  })
)

const diffServices = computed(() => Array.from(new Set(diffItems.value.map((i) => i.service))).sort())

// === Tab 3: 版本管理 & 跨版本对比 ===
const loadingVersions = ref(false)
const versions = ref<ApiSyncVersionItem[]>([])
const editingLabelId = ref<string | null>(null)
const editingLabelText = ref('')
const compareFrom = ref<number | undefined>(undefined)
const compareTo = ref<number | undefined>(undefined)
const compareService = ref<string | undefined>(undefined)
const comparing = ref(false)
const compareResult = ref<any>(null)

async function loadSources() {
  if (!props.projectId || props.projectId === 'all' || props.projectId === 'none') {
    sources.value = []
    return
  }
  loadingSources.value = true
  try {
    const list = await apiSyncApi.listSources({ project_id: props.projectId, space: props.space })
    sources.value = list || []
    if (sources.value.length > 0) {
      if (!activeSourceId.value || !sources.value.some((s) => s.id === activeSourceId.value)) {
        activeSourceId.value = sources.value[0].id
      }
      createFormVisible.value = false
      await loadVersions()
      const pending = activeSource.value?.pending_version_id
      if (pending) {
        activeDiffVersionId.value = pending
      }
    } else {
      activeSourceId.value = ''
      createFormVisible.value = true
    }
  } catch (e: any) {
    message.error('加载同步源失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    loadingSources.value = false
  }
}

async function handleCreateSource() {
  if (!props.projectId || props.projectId === 'all' || props.projectId === 'none') {
    message.warning('请先在左侧选择一个具体的测试项目')
    return
  }
  if (!sourceForm.value.name.trim()) {
    message.warning('请输入同步源名称')
    return
  }
  savingSource.value = true
  try {
    const created = await apiSyncApi.createSource({
      name: sourceForm.value.name.trim(),
      source_type: sourceForm.value.spec_url.trim() ? 'openapi_url' : 'local_yaml',
      spec_url: sourceForm.value.spec_url.trim() || undefined,
      meta_url: sourceForm.value.meta_url.trim() || undefined,
      target_space: props.space || 'test',
      target_project_id: props.projectId,
    })
    message.success('同步源已创建')
    createFormVisible.value = false
    await loadSources()
    activeSourceId.value = created.id
  } catch (e: any) {
    message.error('创建失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    savingSource.value = false
  }
}

async function handleDeleteSource(src: ApiSyncSourceItem) {
  Modal.confirm({
    title: `删除同步源「${src.name}」？`,
    content: '不会删除已导入的接口资产，仅解除同步源配置与版本记录。',
    okType: 'danger',
    onOk: async () => {
      await apiSyncApi.deleteSource(src.id)
      message.success('已删除')
      await loadSources()
    },
  })
}

async function handlePreviewUrl() {
  const url = activeSource.value?.spec_url || sourceForm.value.spec_url
  if (!url?.trim()) {
    message.warning('请先填写 OpenAPI YAML 地址')
    return
  }
  previewLoading.value = true
  lastSyncBanner.value = null
  try {
    previewData.value = await apiSyncApi.previewUrl(url.trim(), activeSource.value?.meta_url || undefined)
    const scMode = activeSource.value?.sync_scope?.mode
    if (scMode !== 'requirement' && activeSource.value?.subscribed_services?.length) {
      selectedServices.value = [...activeSource.value.subscribed_services]
    } else {
      selectedServices.value = []
    }
    selectedDomains.value = []
    const reqs = previewData.value.requirements || []
    if (scMode === 'requirement' && reqs.length) {
      syncScopeMode.value = 'requirement'
    }
    const firstActive = reqs.find((r) => !r.archived_on) || reqs[0]
    if (firstActive) {
      selectedReqId.value = firstActive.id
      const hasAddOrChange = (firstActive.counts?.added || 0) + (firstActive.counts?.changed || 0) > 0
      selectedReqChangeTypes.value = hasAddOrChange ? ['added', 'changed'] : ['reused']
      checkedReqOpKeys.value = filteredReqActiveOps.value.map((op) => op.operation_key)
    } else if (syncScopeMode.value === 'requirement') {
      syncScopeMode.value = 'service'
    }
    const reqHint = reqs.length ? `，含 ${reqs.length} 个需求` : ''
    message.success(`解析成功：共 ${previewData.value.services.length} 个服务、${previewData.value.endpoint_count} 个接口${reqHint}`)
  } catch (e: any) {
    message.error('拉取预览失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    previewLoading.value = false
  }
}

function handleFileBeforeUpload(file: File) {
  uploadedFile.value = file
  previewLoading.value = true
  apiSyncApi
    .previewFile(file)
    .then((res) => {
      previewData.value = res
      message.success(`本地文件解析成功：${res.services.length} 个服务、${res.endpoint_count} 个接口`)
    })
    .catch((e: any) => {
      message.error('文件解析失败: ' + (e.response?.data?.detail || e.message))
    })
    .finally(() => {
      previewLoading.value = false
    })
  return false
}

function selectRequirementCard(req: PortalRequirementItem) {
  selectedReqId.value = req.id
  const hasAddOrChange = (req.counts?.added || 0) + (req.counts?.changed || 0) > 0
  selectedReqChangeTypes.value = hasAddOrChange ? ['added', 'changed'] : ['reused']
}

function goFilterRequirementInList() {
  if (!lastSyncBanner.value?.requirementId) return
  emit('synced', {
    requirementId: lastSyncBanner.value.requirementId,
    requirementTitle: lastSyncBanner.value.requirementTitle,
    goFilter: true,
  })
  visible.value = false
}

async function handleImport() {
  const isReqMode = syncScopeMode.value === 'requirement' && Boolean(selectedRequirement.value)
  if (!isReqMode && !selectedServices.value.length) {
    message.warning('请至少勾选一个服务')
    return
  }
  if (isReqMode && !checkedReqOpKeys.value.length && !(reqMarkRemoved.value && selectedReqRemovedKeys.value.length)) {
    message.warning('当前筛选条件下没有可同步的接口')
    return
  }
  if (!props.projectId || props.projectId === 'all' || props.projectId === 'none') {
    message.warning('请先在左侧选择一个具体的测试项目后再导入')
    return
  }
  importing.value = true
  lastSyncBanner.value = null
  try {
    let targetSourceId = activeSource.value?.id
    // 用户填写了同步源表单并直接拉取预览后点导入时，自动先保存同步源，无需多点一次「保存同步源」
    if (!targetSourceId) {
      const srcName = sourceForm.value.name.trim() || previewData.value?.title || 'OpenAPI 同步源'
      const specUrl = importMode.value === 'url' ? sourceForm.value.spec_url.trim() : ''
      const created = await apiSyncApi.createSource({
        name: srcName,
        source_type: specUrl ? 'openapi_url' : 'local_yaml',
        spec_url: specUrl || undefined,
        meta_url: sourceForm.value.meta_url.trim() || undefined,
        target_space: props.space || 'test',
        target_project_id: props.projectId,
      })
      targetSourceId = created.id
      createFormVisible.value = false
      await loadSources()
      activeSourceId.value = created.id
    }

    const opts = isReqMode
      ? {
          services: [],
          sides: selectedSides.value,
          operation_keys: checkedReqOpKeys.value,
          requirement_id: selectedRequirement.value!.id,
          requirement_title: selectedRequirement.value!.title,
          merge_existing_safe: reqMergeSafe.value,
          mark_removed_operation_keys: reqMarkRemoved.value ? selectedReqRemovedKeys.value : [],
          version_label: versionLabelDraft.value.trim() || undefined,
          generate_global_mock_cases: genGlobalMockCases.value,
          generate_biz_mock_cases: genBizMockCases.value,
          overwrite_existing: overwriteExisting.value,
        }
      : {
          services: selectedServices.value,
          sides: selectedSides.value,
          domains: selectedDomains.value,
          version_label: versionLabelDraft.value.trim() || undefined,
          generate_global_mock_cases: genGlobalMockCases.value,
          generate_biz_mock_cases: genBizMockCases.value,
          overwrite_existing: overwriteExisting.value,
        }

    const res: any =
      importMode.value === 'file' && uploadedFile.value
        ? await apiSyncApi.importFileToSource(targetSourceId, uploadedFile.value, opts)
        : await apiSyncApi.importFromSource(targetSourceId, opts)

    const summaryText =
      `同步完成（v${res.version_seq}）：新增 ${res.imported_positive} 条` +
      (res.merged_existing ? `，安全合入更新 ${res.merged_existing} 条` : '') +
      (res.marked_deprecated ? `，标废弃 ${res.marked_deprecated} 条` : '') +
      (res.imported_mock_cases ? `，Mock异常 ${res.imported_mock_cases} 条` : '') +
      (res.skipped ? `，无变化/跳过 ${res.skipped} 条` : '')

    message.success(summaryText)
    if (isReqMode && selectedRequirement.value) {
      lastSyncBanner.value = {
        text: summaryText,
        requirementId: selectedRequirement.value.id,
        requirementTitle: selectedRequirement.value.title,
      }
    }
    await loadSources()
    emit('synced', isReqMode && selectedRequirement.value ? {
      requirementId: selectedRequirement.value.id,
      requirementTitle: selectedRequirement.value.title,
      goFilter: false,
    } : undefined)
  } catch (e: any) {
    message.error('导入失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    importing.value = false
  }
}

async function handleCheckDiff(force = false) {
  if (!activeSource.value) return
  checkingDiff.value = true
  try {
    const res: any = await apiSyncApi.checkDiff(activeSource.value.id, { force })
    if (!res.changed) {
      message.info(res.message || '远端规范无变化')
      return
    }
    message.success(`已生成新版本 v${res.version_seq}：新增 ${res.summary.added} / 修改 ${res.summary.modified} / 废弃 ${res.summary.deprecated}`)
    await loadSources()
    activeDiffVersionId.value = res.version_id
    activeTab.value = 'diff'
    await loadDiffForVersion(res.version_id)
  } catch (e: any) {
    message.error('检查更新失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    checkingDiff.value = false
  }
}

function handleCheckDiffUpload(file: File) {
  if (!activeSource.value) return false
  checkingDiff.value = true
  apiSyncApi
    .checkDiffFile(activeSource.value.id, file, { force: true })
    .then(async (res: any) => {
      message.success(`基于上传文件生成 v${res.version_seq}：新增 ${res.summary.added} / 修改 ${res.summary.modified} / 废弃 ${res.summary.deprecated}`)
      await loadSources()
      activeDiffVersionId.value = res.version_id
      activeTab.value = 'diff'
      await loadDiffForVersion(res.version_id)
    })
    .catch((e: any) => {
      message.error('差异对比失败: ' + (e.response?.data?.detail || e.message))
    })
    .finally(() => {
      checkingDiff.value = false
    })
  return false
}

async function loadVersions() {
  if (!activeSourceId.value) {
    versions.value = []
    return
  }
  loadingVersions.value = true
  try {
    versions.value = await apiSyncApi.listVersions(activeSourceId.value)
    if (versions.value.length >= 2) {
      compareTo.value = versions.value[0].version_seq
      compareFrom.value = versions.value[1].version_seq
    } else if (versions.value.length === 1) {
      compareFrom.value = versions.value[0].version_seq
      compareTo.value = versions.value[0].version_seq
    }
  } finally {
    loadingVersions.value = false
  }
}

async function loadDiffForVersion(versionId: string) {
  if (!versionId) return
  loadingDiff.value = true
  showAppliedSnapshot.value = false
  try {
    const res = await apiSyncApi.getVersionDiff(versionId, true)
    diffVersionMeta.value = { seq: res.version_seq, label: res.version_label, status: res.status }
    diffSummary.value = res.summary || {}
    diffItems.value = res.items || []
    const actMap: Record<string, string> = {}
    const fMap: Record<string, Record<string, string>> = {}
    for (const it of diffItems.value) {
      actMap[it.operation_key] = it.default_action
      fMap[it.operation_key] = {}
      for (const fd of it.field_diffs || []) {
        fMap[it.operation_key][`${fd.location}:${fd.field}`] = fd.default_action
      }
    }
    itemActions.value = actMap
    fieldActions.value = fMap
    expandedKeys.value = diffItems.value.filter((i) => i.change_type === 'modified').slice(0, 3).map((i) => i.operation_key)
  } catch (e: any) {
    message.error('加载差异失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    loadingDiff.value = false
  }
}

async function handleApplyDiff() {
  if (!activeDiffVersionId.value || !diffItems.value.length) return
  applyingDiff.value = true
  try {
    const decisions = diffItems.value.map((it) => ({
      operation_key: it.operation_key,
      action: itemActions.value[it.operation_key] || 'ignore',
      field_decisions: fieldActions.value[it.operation_key] || {},
    }))
    const res: any = await apiSyncApi.applyVersionDiff(activeDiffVersionId.value, decisions)
    const c = res.counts || {}
    message.success(
      `合入完成：新增 ${c.imported || 0} / 安全合并 ${c.merged || 0} / 覆盖示例 ${c.overwritten || 0} / 标记废弃 ${c.deprecated || 0}`
    )
    await loadSources()
    await loadDiffForVersion(activeDiffVersionId.value)
    emit('synced')
  } catch (e: any) {
    message.error('应用同步失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    applyingDiff.value = false
  }
}

async function handleSaveVersionLabel(ver: ApiSyncVersionItem) {
  try {
    await apiSyncApi.updateVersion(ver.id, { version_label: editingLabelText.value })
    editingLabelId.value = null
    message.success('版本标签已更新')
    await loadVersions()
  } catch (e: any) {
    message.error('更新失败: ' + (e.response?.data?.detail || e.message))
  }
}

async function handleCompareVersions() {
  if (!activeSourceId.value || !compareFrom.value || !compareTo.value) return
  comparing.value = true
  try {
    compareResult.value = await apiSyncApi.compareVersions(
      activeSourceId.value,
      compareFrom.value,
      compareTo.value,
      compareService.value
    )
  } catch (e: any) {
    message.error('跨版本对比失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    comparing.value = false
  }
}

function toggleSelectAllServices(checked: boolean) {
  if (!previewData.value) return
  selectedServices.value = checked ? previewData.value.services.map((s) => s.name) : []
}

function formatVal(v: any): string {
  if (v === undefined || v === null) return '—'
  if (typeof v === 'object') return JSON.stringify(v)
  return String(v)
}

watch(
  () => props.open,
  async (val) => {
    if (val) {
      await loadSources()
      if (activeTab.value === 'diff' && activeDiffVersionId.value) {
        await loadDiffForVersion(activeDiffVersionId.value)
      }
    }
  }
)

watch(activeTab, async (tab) => {
  if (tab === 'versions') {
    await loadVersions()
  } else if (tab === 'diff') {
    if (!activeDiffVersionId.value && versions.value.length > 0) {
      activeDiffVersionId.value = activeSource.value?.pending_version_id || versions.value[0].id
    }
    if (activeDiffVersionId.value) {
      await loadDiffForVersion(activeDiffVersionId.value)
    }
  }
})
</script>

<template>
  <a-drawer
    v-model:open="visible"
    :title="`接口同步中心 · ${projectName || '当前测试项目'}`"
    width="960"
    :body-style="{ padding: '16px 20px' }"
  >
    <!-- 顶部同步源选择条 -->
    <div style="display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 12px; flex-wrap: wrap">
      <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap">
        <span style="font-weight: 500; opacity: 0.85">同步源:</span>
        <a-select
          v-if="sources.length"
          v-model:value="activeSourceId"
          style="width: 240px"
          size="small"
          @change="loadVersions"
        >
          <a-select-option v-for="s in sources" :key="s.id" :value="s.id">
            {{ s.name }} (v{{ s.current_version_seq || 0 }})
          </a-select-option>
        </a-select>
        <a-tag v-if="activeSource" color="blue">已绑定 {{ activeSource.bound_asset_count }} 条接口</a-tag>
        <a-tag v-if="activeSource && activeSource.pending_change_count > 0" color="orange">
          {{ activeSource.pending_change_count }} 项变更待确认
        </a-tag>
      </div>
      <div style="display: flex; gap: 8px">
        <a-button size="small" @click="createFormVisible = !createFormVisible">
          <PlusOutlined /> {{ createFormVisible ? '收起新建' : '新建同步源' }}
        </a-button>
        <a-button
          v-if="activeSource"
          size="small"
          danger
          @click="handleDeleteSource(activeSource)"
        >
          <DeleteOutlined />
        </a-button>
      </div>
    </div>

    <!-- 新建同步源折叠卡片 -->
    <a-card v-if="createFormVisible" size="small" style="margin-bottom: 14px; background: rgba(148, 163, 184, 0.08)">
      <a-form layout="vertical" size="small">
        <a-row :gutter="12">
          <a-col :span="8">
            <a-form-item label="同步源名称" required>
              <a-input v-model:value="sourceForm.name" placeholder="如：UG Platform Mock" />
            </a-form-item>
          </a-col>
          <a-col :span="16">
            <a-form-item label="OpenAPI YAML / JSON 在线地址">
              <a-input v-model:value="sourceForm.spec_url" placeholder="http://172.16.14.201:3000/openapi.yaml" />
            </a-form-item>
          </a-col>
        </a-row>
        <div style="display: flex; justify-content: flex-end; gap: 8px">
          <a-button size="small" @click="createFormVisible = false">取消</a-button>
          <a-button size="small" type="primary" :loading="savingSource" @click="handleCreateSource">保存同步源</a-button>
        </div>
      </a-form>
    </a-card>

    <a-tabs v-model:activeKey="activeTab" size="small">
      <!-- ==================== TAB 1: 同步数据 ==================== -->
      <a-tab-pane key="sync">
        <template #tab><CloudDownloadOutlined /> 同步数据</template>

        <div v-if="activeSource" style="margin-bottom: 12px; display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; padding: 10px 12px; background: rgba(148, 163, 184, 0.08); border-radius: 6px; border: 1px solid rgba(148, 163, 184, 0.25)">
          <div style="font-size: 12.5px; opacity: 0.9">
            <div><strong>拉取地址：</strong><code>{{ activeSource.spec_url || '（仅本地上传模式）' }}</code></div>
            <div style="margin-top: 4px; color: #64748b">
              当前版本：<strong>v{{ activeSource.current_version_seq || 0 }}</strong>
              <span style="margin-left: 12px">最近检查：{{ activeSource.last_synced_at ? dayjs(activeSource.last_synced_at).format('YYYY-MM-DD HH:mm:ss') : '尚未同步' }}</span>
            </div>
          </div>
          <div style="display: flex; gap: 8px; flex-wrap: wrap">
            <a-button type="primary" size="small" :loading="checkingDiff" :disabled="!activeSource.spec_url" @click="handleCheckDiff(false)">
              <SyncOutlined /> 检查更新 (拉取Diff)
            </a-button>
            <a-upload :show-upload-list="false" accept=".yaml,.yml,.json" :before-upload="handleCheckDiffUpload">
              <a-button size="small" :loading="checkingDiff">
                <UploadOutlined /> 上传新版 YAML 对比
              </a-button>
            </a-upload>
          </div>
        </div>

        <!-- 预览 & 按服务导入区 -->
        <a-card size="small" title="按服务拉取与导入（落入当前测试项目三级模块树，零影响基线）">
          <template #extra>
            <a-radio-group v-model:value="importMode" size="small" button-style="solid">
              <a-radio-button value="url">在线 URL 拉取</a-radio-button>
              <a-radio-button value="file">本地上传 YAML</a-radio-button>
            </a-radio-group>
          </template>

          <div style="display: flex; gap: 8px; align-items: center; margin-bottom: 12px">
            <template v-if="importMode === 'url'">
              <a-input
                :value="activeSource?.spec_url || sourceForm.spec_url"
                disabled
                size="small"
                style="flex: 1"
              />
              <a-button type="primary" ghost size="small" :loading="previewLoading" @click="handlePreviewUrl">
                <CloudDownloadOutlined /> 拉取并解析服务清单
              </a-button>
            </template>
            <template v-else>
              <a-upload :show-upload-list="false" accept=".yaml,.yml,.json" :before-upload="handleFileBeforeUpload">
                <a-button size="small" :loading="previewLoading">
                  <UploadOutlined /> 选择 OpenAPI YAML / JSON 文件
                </a-button>
              </a-upload>
              <span v-if="uploadedFile" style="font-size: 12px; opacity: 0.8">已选：{{ uploadedFile.name }}</span>
            </template>
          </div>

          <div v-if="previewData">
            <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; gap: 8px; flex-wrap: wrap">
              <div style="display: flex; align-items: center; gap: 10px; flex-wrap: wrap">
                <span style="font-size: 13px; font-weight: 500">
                  {{ previewData.title }} · {{ previewData.services.length }} 服务 / {{ previewData.endpoint_count }} 接口
                </span>
                <a-radio-group
                  v-if="portalRequirements.length"
                  v-model:value="syncScopeMode"
                  size="small"
                  button-style="solid"
                >
                  <a-radio-button value="service">按服务 / 模块</a-radio-button>
                  <a-radio-button value="requirement">按需求同步 ({{ activeRequirements.length }})</a-radio-button>
                </a-radio-group>
              </div>
              <a-space v-if="syncScopeMode === 'service'" size="small">
                <a-button size="small" type="link" @click="toggleSelectAllServices(true)">全选</a-button>
                <a-button size="small" type="link" @click="toggleSelectAllServices(false)">清空</a-button>
              </a-space>
            </div>

            <!-- 视图 A：按服务 / 接口模块同步 -->
            <template v-if="syncScopeMode === 'service'">
              <a-checkbox-group v-model:value="selectedServices" style="display: block; width: 100%; margin-bottom: 10px">
                <div style="display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; width: 100%">
                  <div
                    v-for="svc in previewData.services"
                    :key="svc.name"
                    style="min-width: 0; border: 1px solid rgba(148, 163, 184, 0.25); border-radius: 6px; padding: 8px 10px; background: rgba(148, 163, 184, 0.06); display: flex; flex-direction: column; justify-content: flex-start"
                  >
                    <a-checkbox :value="svc.name" style="margin-inline-start: 0">
                      <strong>{{ svc.name }}</strong>
                      <a-tag style="margin-left: 4px" color="blue">{{ svc.count }}</a-tag>
                      <a-tag
                        v-if="svc.mock_biz_endpoint_count > 0"
                        color="purple"
                        style="margin-left: 4px"
                        :title="`其中 ${svc.mock_biz_endpoint_count} 个接口声明了 x-mock-cases 专属业务异常`"
                      >
                        x-mock:{{ svc.mock_biz_endpoint_count }}
                      </a-tag>
                    </a-checkbox>
                    <div
                      style="display: flex; flex-wrap: wrap; gap: 2px 8px; white-space: normal; font-size: 11px; color: #94a3b8; margin-top: 4px; padding-left: 24px; line-height: 1.5"
                    >
                      <span v-for="(cnt, side) in svc.sides" :key="side" style="white-space: nowrap">{{ side }}:{{ cnt }}</span>
                    </div>
                  </div>
                </div>
              </a-checkbox-group>

              <!-- 按业务域/接口模块细选 -->
              <div
                v-if="availableDomains.length > 1"
                style="margin-bottom: 10px; padding: 8px 10px; border: 1px dashed rgba(148, 163, 184, 0.35); border-radius: 6px"
              >
                <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px">
                  <span style="font-size: 12px; opacity: 0.85">
                    按业务域模块细选（{{ selectedDomains.length ? `已选 ${selectedDomains.length} 个` : '不选表示同步所选服务全部模块' }}）：
                  </span>
                  <a-space size="small">
                    <a-button size="small" type="link" @click="selectedDomains = availableDomains.map((d) => d.domain)">全选模块</a-button>
                    <a-button size="small" type="link" @click="selectedDomains = []">清空</a-button>
                  </a-space>
                </div>
                <a-checkbox-group v-model:value="selectedDomains" style="display: flex; flex-wrap: wrap; gap: 4px 12px">
                  <a-checkbox
                    v-for="d in availableDomains"
                    :key="`${d.service}::${d.domain}`"
                    :value="d.domain"
                    style="margin-inline-start: 0; font-size: 12px"
                  >
                    <span style="color: #94a3b8">[{{ d.service }}]</span> {{ d.domain }} ({{ d.count }})
                  </a-checkbox>
                </a-checkbox-group>
              </div>
            </template>

            <!-- 视图 B：按 Mock 平台需求同步 -->
            <template v-else>
              <div style="margin-bottom: 10px">
                <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px">
                  <span style="font-size: 12px; opacity: 0.85">
                    选择 Mock 平台需求（进行中 {{ activeRequirements.length }}）：
                  </span>
                  <a-button
                    v-if="archivedRequirements.length"
                    size="small"
                    type="link"
                    @click="showArchivedReqs = !showArchivedReqs"
                  >
                    {{ showArchivedReqs ? '收起已归档' : `查看已归档 (${archivedRequirements.length})` }}
                  </a-button>
                </div>
                <div style="display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; margin-bottom: 10px">
                  <div
                    v-for="req in (showArchivedReqs ? portalRequirements : activeRequirements)"
                    :key="req.id"
                    @click="selectRequirementCard(req)"
                    :style="{
                      cursor: 'pointer',
                      borderRadius: '6px',
                      padding: '8px 10px',
                      border: selectedReqId === req.id ? '1.5px solid #38bdf8' : '1px solid rgba(148, 163, 184, 0.25)',
                      background: selectedReqId === req.id ? 'rgba(56, 189, 248, 0.08)' : 'rgba(148, 163, 184, 0.05)',
                    }"
                  >
                    <div style="display: flex; justify-content: space-between; align-items: center; gap: 6px">
                      <strong style="font-size: 13px">{{ req.title }}</strong>
                      <a-tag :color="req.archived_on ? 'default' : 'cyan'" style="margin: 0">
                        {{ req.archived_on ? '已归档' : '进行中' }}
                      </a-tag>
                    </div>
                    <div style="font-size: 11.5px; color: #94a3b8; margin-top: 4px; display: flex; gap: 8px; flex-wrap: wrap; align-items: center">
                      <span v-if="req.owner">负责人: {{ req.owner }}</span>
                      <code v-if="req.branch" style="font-size: 11px">{{ req.branch }}</code>
                      <a
                        v-for="srcLink in (req.sources || [])"
                        :key="srcLink.url"
                        :href="srcLink.url"
                        target="_blank"
                        rel="noopener noreferrer"
                        @click.stop
                      >
                        {{ srcLink.label }} ↗
                      </a>
                    </div>
                    <div style="margin-top: 6px; display: flex; gap: 4px; flex-wrap: wrap">
                      <a-tag v-if="req.counts?.added" color="green">新增 {{ req.counts.added }}</a-tag>
                      <a-tag v-if="req.counts?.changed" color="orange">修改 {{ req.counts.changed }}</a-tag>
                      <a-tag v-if="req.counts?.reused" color="blue">直接复用 {{ req.counts.reused }}</a-tag>
                      <a-tag v-if="req.counts?.removed" color="red">下线 {{ req.counts.removed }}</a-tag>
                    </div>
                  </div>
                </div>

                <!-- 当前选中需求的接口过滤与确认列表 -->
                <div
                  v-if="selectedRequirement"
                  style="border: 1px solid rgba(148, 163, 184, 0.25); border-radius: 6px; padding: 8px 10px; background: rgba(148, 163, 184, 0.04)"
                >
                  <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; margin-bottom: 8px">
                    <a-checkbox-group v-model:value="selectedReqChangeTypes" style="display: flex; gap: 10px; flex-wrap: wrap">
                      <a-checkbox value="added" style="margin-inline-start: 0">
                        新增 ({{ selectedRequirement.counts?.added || 0 }})
                      </a-checkbox>
                      <a-checkbox value="changed" style="margin-inline-start: 0">
                        修改 ({{ selectedRequirement.counts?.changed || 0 }})
                      </a-checkbox>
                      <a-checkbox value="reused" style="margin-inline-start: 0">
                        直接复用 ({{ selectedRequirement.counts?.reused || 0 }})
                      </a-checkbox>
                    </a-checkbox-group>
                    <span style="font-size: 12px; color: #94a3b8">
                      命中 {{ filteredReqActiveOps.length }} 条，已勾选 {{ checkedReqOpKeys.length }} 条
                    </span>
                  </div>

                  <a-checkbox-group v-model:value="checkedReqOpKeys" style="display: block; max-height: 210px; overflow-y: auto">
                    <div
                      v-for="op in filteredReqActiveOps"
                      :key="`${op.change}:${op.operation_key}`"
                      style="display: flex; align-items: flex-start; gap: 6px; padding: 4px 2px; border-bottom: 1px dashed rgba(148, 163, 184, 0.15); font-size: 12px"
                    >
                      <a-checkbox :value="op.operation_key" style="margin-inline-start: 0; margin-top: 2px" />
                      <div style="min-width: 0; flex: 1">
                        <div style="display: flex; align-items: center; gap: 6px; flex-wrap: wrap">
                          <a-tag
                            :color="op.change === 'added' ? 'green' : op.change === 'changed' ? 'orange' : 'blue'"
                            style="margin: 0"
                          >
                            {{ op.change_label }}
                          </a-tag>
                          <code>{{ op.method }} {{ op.path }}</code>
                          <span style="font-weight: 500">{{ op.title }}</span>
                          <span v-if="op.service" style="color: #94a3b8">· {{ op.service }}/{{ op.side }}</span>
                        </div>
                        <div v-if="op.change_summary" style="color: #94a3b8; font-size: 11px; margin-top: 2px">
                          {{ op.change_summary }}
                        </div>
                      </div>
                    </div>
                  </a-checkbox-group>
                  <div v-if="!filteredReqActiveOps.length" style="font-size: 12px; color: #94a3b8; padding: 8px 0">
                    当前变更类型与端类型过滤下暂无在用接口
                  </div>
                </div>
              </div>
            </template>

            <a-divider style="margin: 10px 0" />

            <a-row :gutter="12" align="middle">
              <a-col :span="14">
                <div style="font-size: 12px; opacity: 0.8; margin-bottom: 6px">按端类型过滤（不选表示全部）：</div>
                <a-checkbox-group
                  v-model:value="selectedSides"
                  :options="ALL_SIDES"
                  style="display: flex; flex-wrap: wrap; gap: 6px 12px"
                />
              </a-col>
              <a-col :span="10">
                <div style="font-size: 12px; opacity: 0.8; margin-bottom: 6px">首版/本次版本标签（可选）：</div>
                <a-input v-model:value="versionLabelDraft" size="small" placeholder="如：v1-初始基线" />
              </a-col>
            </a-row>

            <div style="margin-top: 10px; padding: 8px 10px; background: rgba(148, 163, 184, 0.08); border-radius: 6px">
              <div style="font-size: 12px; opacity: 0.9; font-weight: 500; margin-bottom: 6px">
                可选：同步时顺便派生独立 Mock 异常资产（推荐默认不勾选，保持目录清爽，调试时用「Mock 场景切换/异常矩阵」动态跑）：
              </div>
              <a-checkbox-group v-if="globalMockOptions.length" v-model:value="genGlobalMockCases" :options="globalMockOptions" />
              <span v-else style="font-size: 12px; color: #94a3b8">当前 OpenAPI 规范未声明 x-mock-global-cases 通用异常</span>
              <div style="margin-top: 6px; display: flex; flex-wrap: wrap; gap: 6px 16px">
                <a-checkbox v-model:checked="genBizMockCases" style="margin-inline-start: 0">
                  同时派生接口专属业务异常（x-mock-cases）
                  <span v-if="syncScopeMode === 'service' && selectedServices.length" style="font-size: 11px; margin-left: 4px; color: #94a3b8">
                    {{ selectedMockBizEndpointCount > 0 ? `(所选服务含 ${selectedMockBizEndpointCount} 个接口)` : '(所选服务均无)' }}
                  </span>
                </a-checkbox>
                <a-checkbox
                  v-if="syncScopeMode === 'requirement'"
                  v-model:checked="reqMergeSafe"
                  style="margin-inline-start: 0"
                >
                  已存在接口安全合入更新（护真数与断言）
                </a-checkbox>
                <a-checkbox
                  v-if="syncScopeMode === 'requirement' && selectedReqRemovedKeys.length"
                  v-model:checked="reqMarkRemoved"
                  style="margin-inline-start: 0"
                >
                  标记已下线接口为废弃（{{ selectedReqRemovedKeys.length }}）
                </a-checkbox>
                <a-checkbox v-model:checked="overwriteExisting" style="margin-inline-start: 0">覆盖已绑定的同名接口</a-checkbox>
              </div>
            </div>

            <div
              v-if="lastSyncBanner"
              style="margin-top: 10px; padding: 8px 12px; border-radius: 6px; background: rgba(34, 197, 94, 0.12); border: 1px solid rgba(34, 197, 94, 0.35); display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap"
            >
              <span style="font-size: 12.5px"><CheckCircleOutlined style="color: #22c55e; margin-right: 6px" />{{ lastSyncBanner.text }}</span>
              <a-button v-if="lastSyncBanner.requirementId" type="primary" size="small" @click="goFilterRequirementInList">
                立即筛选该需求接口并去测试 →
              </a-button>
            </div>

            <div style="margin-top: 12px; display: flex; justify-content: flex-end; align-items: center; gap: 10px">
              <span
                v-if="!projectId || projectId === 'all' || projectId === 'none'"
                style="font-size: 12px; color: #f59e0b"
              >
                请先在左侧选择一个具体测试项目后才能导入
              </span>
              <span
                v-else-if="!activeSource"
                style="font-size: 12px; color: #94a3b8"
              >
                点击将自动保存同步源「{{ sourceForm.name || previewData.title || 'OpenAPI 同步源' }}」并导入
              </span>
              <a-button
                v-if="syncScopeMode === 'requirement'"
                type="primary"
                :loading="importing"
                :disabled="!selectedRequirement || (!checkedReqOpKeys.length && !(reqMarkRemoved && selectedReqRemovedKeys.length))"
                @click="handleImport"
              >
                按需求同步 ({{ checkedReqOpKeys.length }} 条)
              </a-button>
              <a-button
                v-else
                type="primary"
                :loading="importing"
                :disabled="!selectedServices.length"
                @click="handleImport"
              >
                一键导入已选 {{ selectedServices.length }} 个服务
              </a-button>
            </div>
          </div>
        </a-card>
      </a-tab-pane>

      <!-- ==================== TAB 2: 查看差异 ==================== -->
      <a-tab-pane key="diff">
        <template #tab>
          <DiffOutlined /> 查看差异
          <a-badge v-if="activeSource && activeSource.pending_change_count > 0" :count="activeSource.pending_change_count" :offset="[6, -2]" size="small" />
        </template>

        <div
          v-if="activeSource"
          style="display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 10px; padding: 7px 10px; border-radius: 6px; background: rgba(148, 163, 184, 0.08); border: 1px solid rgba(148, 163, 184, 0.22)"
        >
          <div style="display: flex; align-items: center; gap: 6px; flex-wrap: wrap; font-size: 12px">
            <span style="color: #94a3b8">当前对比范围：</span>
            <a-tag v-for="(t, idx) in scopeSummaryTags" :key="idx" :color="t.color" style="margin: 0">
              {{ t.text }}
            </a-tag>
          </div>
          <a-button size="small" type="link" @click="openScopeEditor" style="padding: 0 4px">
            调整对比范围
          </a-button>
        </div>

        <div style="display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 12px; flex-wrap: wrap">
          <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap">
            <a-select
              v-model:value="activeDiffVersionId"
              size="small"
              style="width: 210px"
              placeholder="选择版本"
              @change="loadDiffForVersion"
            >
              <a-select-option v-for="v in versions" :key="v.id" :value="v.id">
                v{{ v.version_seq }} · {{ v.version_label }} ({{ v.status === 'applied' ? '已合入' : '待确认' }})
              </a-select-option>
            </a-select>
            <a-radio-group v-model:value="diffFilterType" size="small">
              <a-radio-button value="all">全部 ({{ diffItems.length }})</a-radio-button>
              <a-radio-button value="added">新增 ({{ diffSummary.added || 0 }})</a-radio-button>
              <a-radio-button value="modified">变更 ({{ diffSummary.modified || 0 }})</a-radio-button>
              <a-radio-button value="deprecated">废弃 ({{ diffSummary.deprecated || 0 }})</a-radio-button>
            </a-radio-group>
            <a-select v-model:value="diffFilterService" size="small" style="width: 130px">
              <a-select-option value="all">全部服务</a-select-option>
              <a-select-option v-for="s in diffServices" :key="s" :value="s">{{ s }}</a-select-option>
            </a-select>
          </div>
          <a-button
            v-if="diffVersionMeta?.status !== 'applied'"
            type="primary"
            size="small"
            :loading="applyingDiff"
            :disabled="!diffItems.length"
            @click="handleApplyDiff"
          >
            <CheckCircleOutlined /> 确认合入所选变更
          </a-button>
          <a-space v-else size="small">
            <a-tag color="green" style="margin: 0"><CheckCircleOutlined /> 已全部合入</a-tag>
            <a-button
              v-if="diffItems.length"
              size="small"
              type="link"
              style="padding: 0 4px"
              @click="showAppliedSnapshot = !showAppliedSnapshot"
            >
              {{ showAppliedSnapshot ? '收起历史明细' : `查看历史合入明细 (${diffItems.length})` }}
            </a-button>
          </a-space>
        </div>

        <a-alert
          v-if="diffVersionMeta?.status === 'applied'"
          type="success"
          show-icon
          style="margin-bottom: 10px; font-size: 12px"
          :message="`v${diffVersionMeta.seq} 的变更已全部合入本地接口资产，当前无待确认差异。${diffItems.length && !showAppliedSnapshot ? '如需追溯本次合入了哪些字段，可点击右上方「查看历史合入明细」。' : ''}`"
        />
        <a-alert
          v-else
          type="info"
          show-icon
          style="margin-bottom: 10px; font-size: 12px"
          message="三方合并安全保护：测试已改为真实数据或 {{变量}} 的字段默认自动锁定保留（Keep Local）；前置/后置脚本、变量提取器与自定义断言永不覆盖。"
        />

        <a-spin :spinning="loadingDiff">
          <a-empty
            v-if="diffVersionMeta?.status === 'applied' && !showAppliedSnapshot"
            description="该版本变更已全部合入，当前无待确认差异"
          />
          <a-empty v-else-if="!filteredDiffItems.length" description="当前版本暂无待处理差异" />
          <div v-else style="display: flex; flex-direction: column; gap: 10px; max-height: 540px; overflow-y: auto">
            <div
              v-for="item in filteredDiffItems"
              :key="item.operation_key"
              style="border: 1px solid rgba(148, 163, 184, 0.25); border-radius: 8px; padding: 10px 12px; background: rgba(148, 163, 184, 0.06)"
            >
              <div style="display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap">
                <div style="display: flex; align-items: center; gap: 6px; flex-wrap: wrap">
                  <a-tag :color="item.change_type === 'added' ? 'green' : item.change_type === 'deprecated' ? 'red' : 'orange'">
                    {{ item.change_type === 'added' ? '新增' : item.change_type === 'deprecated' ? '废弃' : '变更' }}
                  </a-tag>
                  <a-tag v-if="item.breaking" color="volcano"><WarningOutlined /> 破坏性</a-tag>
                  <a-tag color="blue">{{ item.service }}</a-tag>
                  <a-tag v-if="item.side" color="cyan">{{ item.side }}</a-tag>
                  <code style="font-size: 12px; font-weight: 600">{{ item.method }} {{ item.path }}</code>
                  <span style="font-size: 12px; color: #64748b">{{ item.summary }}</span>
                </div>
                <a-select
                  v-model:value="itemActions[item.operation_key]"
                  size="small"
                  style="width: 155px"
                  :disabled="diffVersionMeta?.status === 'applied'"
                >
                  <a-select-option v-if="item.change_type === 'added'" value="import_new">导入为新接口</a-select-option>
                  <a-select-option v-if="item.change_type === 'modified'" value="merge_safe">安全合并(护真数)</a-select-option>
                  <a-select-option v-if="item.change_type === 'modified'" value="overwrite_sample">覆盖为新示例</a-select-option>
                  <a-select-option v-if="item.change_type === 'deprecated'" value="mark_deprecated">标记废弃(不删)</a-select-option>
                  <a-select-option value="ignore">暂不处理(忽略)</a-select-option>
                </a-select>
              </div>

              <div v-if="item.meta_changes && item.meta_changes.length" style="margin-top: 6px; font-size: 12px; color: #b45309">
                元信息变化：{{ item.meta_changes.join('；') }}
              </div>

              <!-- 字段级三方 Diff 表格 -->
              <div v-if="item.field_diffs && item.field_diffs.length" style="margin-top: 8px">
                <table style="width: 100%; border-collapse: collapse; font-size: 12px">
                  <thead>
                    <tr style="background: rgba(148, 163, 184, 0.12); text-align: left">
                      <th style="padding: 4px 6px; border: 1px solid rgba(148, 163, 184, 0.25)">位置/字段</th>
                      <th style="padding: 4px 6px; border: 1px solid rgba(148, 163, 184, 0.25)">变化说明</th>
                      <th style="padding: 4px 6px; border: 1px solid rgba(148, 163, 184, 0.25)">本地当前值</th>
                      <th style="padding: 4px 6px; border: 1px solid rgba(148, 163, 184, 0.25)">远端新版示例</th>
                      <th style="padding: 4px 6px; border: 1px solid rgba(148, 163, 184, 0.25); width: 135px">合入决策</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="fd in item.field_diffs" :key="`${fd.location}:${fd.field}`">
                      <td style="padding: 4px 6px; border: 1px solid rgba(148, 163, 184, 0.25)">
                        <a-tag size="small">{{ fd.location }}</a-tag>
                        <code>{{ fd.field }}</code>
                        <a-tag v-if="fd.local_customized" color="purple" style="margin-left: 4px"><LockOutlined />真实值</a-tag>
                      </td>
                      <td style="padding: 4px 6px; border: 1px solid rgba(148, 163, 184, 0.25); color: #94a3b8">{{ fd.reason }}</td>
                      <td style="padding: 4px 6px; border: 1px solid rgba(148, 163, 184, 0.25); max-width: 150px; overflow: hidden; text-overflow: ellipsis">
                        <code>{{ formatVal(fd.local_value) }}</code>
                      </td>
                      <td style="padding: 4px 6px; border: 1px solid rgba(148, 163, 184, 0.25); max-width: 150px; overflow: hidden; text-overflow: ellipsis">
                        <code>{{ formatVal(fd.remote_value) }}</code>
                      </td>
                      <td style="padding: 4px 6px; border: 1px solid rgba(148, 163, 184, 0.25)">
                        <a-select
                          v-if="fieldActions[item.operation_key]"
                          v-model:value="fieldActions[item.operation_key][`${fd.location}:${fd.field}`]"
                          size="small"
                          style="width: 125px"
                          :disabled="diffVersionMeta?.status === 'applied' || itemActions[item.operation_key] !== 'merge_safe'"
                        >
                          <a-select-option value="keep_local">保留本地值</a-select-option>
                          <a-select-option v-if="fd.change_type !== 'removed'" value="apply_remote">采用远端值</a-select-option>
                          <a-select-option v-if="fd.change_type === 'removed'" value="apply_remove">移除该字段</a-select-option>
                        </a-select>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </a-spin>
      </a-tab-pane>

      <!-- ==================== TAB 3: 版本管理 & 跨版本对比 ==================== -->
      <a-tab-pane key="versions">
        <template #tab><HistoryOutlined /> 版本管理 ({{ versions.length }})</template>

        <!-- 跨版本演进对比工具栏 -->
        <div style="display: flex; align-items: center; gap: 8px; margin-bottom: 12px; padding: 8px 12px; background: rgba(148, 163, 184, 0.08); border-radius: 6px; flex-wrap: wrap">
          <SwapOutlined style="color: #2563eb" />
          <span style="font-size: 12.5px; font-weight: 500">跨版本演进对比：</span>
          <a-select v-model:value="compareFrom" size="small" style="width: 120px" placeholder="起始版本">
            <a-select-option v-for="v in versions" :key="v.id" :value="v.version_seq">v{{ v.version_seq }}</a-select-option>
          </a-select>
          <span>→</span>
          <a-select v-model:value="compareTo" size="small" style="width: 120px" placeholder="目标版本">
            <a-select-option v-for="v in versions" :key="v.id" :value="v.version_seq">v{{ v.version_seq }}</a-select-option>
          </a-select>
          <a-select v-model:value="compareService" size="small" allow-clear style="width: 140px" placeholder="按服务筛选">
            <a-select-option v-for="s in activeSource?.subscribed_services || []" :key="s" :value="s">{{ s }}</a-select-option>
          </a-select>
          <a-button size="small" type="primary" :loading="comparing" :disabled="!compareFrom || !compareTo" @click="handleCompareVersions">
            对比演进差异
          </a-button>
        </div>

        <a-card v-if="compareResult" size="small" style="margin-bottom: 12px; border-color: #93c5fd">
          <template #title>
            演进对比：v{{ compareResult.from_version.seq }} → v{{ compareResult.to_version.seq }}
            <a-tag color="green" style="margin-left: 8px">新增 {{ compareResult.summary.added }}</a-tag>
            <a-tag color="orange">修改 {{ compareResult.summary.modified }}</a-tag>
            <a-tag color="red">移除 {{ compareResult.summary.removed }}</a-tag>
          </template>
          <template #extra>
            <a-button type="link" size="small" @click="compareResult = null">关闭</a-button>
          </template>
          <div style="max-height: 200px; overflow-y: auto; font-size: 12px">
            <div v-for="a in compareResult.added" :key="'a-' + a.operation_key" style="color: #15803d">+ [{{ a.service }}] {{ a.operation_key }} · {{ a.summary }}</div>
            <div v-for="m in compareResult.modified" :key="'m-' + m.operation_key" style="color: #b45309">
              ~ [{{ m.service }}] {{ m.operation_key }} · {{ m.summary }} ({{ m.field_diffs.length }} 字段变动)
            </div>
            <div v-for="r in compareResult.removed" :key="'r-' + r.operation_key" style="color: #b91c1c">- [{{ r.service }}] {{ r.operation_key }} · {{ r.summary }}</div>
            <div v-if="!compareResult.added.length && !compareResult.modified.length && !compareResult.removed.length" style="color: #64748b">
              两个版本在所选范围内完全一致
            </div>
          </div>
        </a-card>

        <a-spin :spinning="loadingVersions">
          <a-table
            :data-source="versions"
            row-key="id"
            size="small"
            :pagination="{ pageSize: 10 }"
          >
            <a-table-column title="版本" data-index="version_seq" width="80">
              <template #default="{ record }">
                <a-tag color="geekblue">v{{ record.version_seq }}</a-tag>
              </template>
            </a-table-column>
            <a-table-column title="迭代标签" data-index="version_label" width="180">
              <template #default="{ record }">
                <div v-if="editingLabelId === record.id" style="display: flex; gap: 4px">
                  <a-input v-model:value="editingLabelText" size="small" @pressEnter="handleSaveVersionLabel(record)" />
                  <a-button size="small" type="link" @click="handleSaveVersionLabel(record)">存</a-button>
                </div>
                <span v-else style="cursor: pointer" @click="editingLabelId = record.id; editingLabelText = record.version_label">
                  {{ record.version_label }}
                </span>
              </template>
            </a-table-column>
            <a-table-column title="变更摘要" width="220">
              <template #default="{ record }">
                <a-space size="small">
                  <a-tag color="green">+{{ record.diff_from_prev_summary?.added || 0 }}</a-tag>
                  <a-tag color="orange">~{{ record.diff_from_prev_summary?.modified || 0 }}</a-tag>
                  <a-tag color="red">-{{ record.diff_from_prev_summary?.deprecated || 0 }}</a-tag>
                </a-space>
              </template>
            </a-table-column>
            <a-table-column title="状态" width="90">
              <template #default="{ record }">
                <a-tag :color="record.status === 'applied' ? 'green' : 'orange'">
                  {{ record.status === 'applied' ? '已合入' : '待确认' }}
                </a-tag>
              </template>
            </a-table-column>
            <a-table-column title="拉取时间" width="145">
              <template #default="{ record }">
                {{ dayjs(record.created_at).format('MM-DD HH:mm:ss') }}
              </template>
            </a-table-column>
            <a-table-column title="操作" width="90">
              <template #default="{ record }">
                <a-button
                  type="link"
                  size="small"
                  @click="activeDiffVersionId = record.id; activeTab = 'diff'; loadDiffForVersion(record.id)"
                >
                  看差异
                </a-button>
              </template>
            </a-table-column>
          </a-table>
        </a-spin>
      </a-tab-pane>
    </a-tabs>

    <!-- 调整对比范围弹窗 -->
    <a-modal
      v-model:open="scopeEditVisible"
      title="调整同步与差异对比范围"
      :confirm-loading="savingScope"
      @ok="handleSaveScope"
    >
      <a-form layout="vertical" size="small">
        <a-form-item label="对比模式">
          <a-radio-group v-model:value="scopeForm.mode" button-style="solid" size="small">
            <a-radio-button value="requirement">按需求拉取</a-radio-button>
            <a-radio-button value="service">按服务拉取</a-radio-button>
            <a-radio-button value="mixed">需求 + 服务</a-radio-button>
            <a-radio-button value="bound_only">仅跟踪已绑定</a-radio-button>
          </a-radio-group>
        </a-form-item>

        <a-form-item
          v-if="scopeForm.mode === 'requirement' || scopeForm.mode === 'mixed'"
          label="订阅的需求（仅检测这些需求下的新增与变更，不混入整服务无关接口）"
        >
          <a-select
            v-model:value="scopeForm.requirement_ids"
            mode="multiple"
            :options="scopeRequirementOptions"
            placeholder="选择要追踪的需求"
            allow-clear
          />
        </a-form-item>

        <template v-if="scopeForm.mode === 'service' || scopeForm.mode === 'mixed'">
          <a-form-item label="订阅的服务">
            <a-select
              v-model:value="scopeForm.subscribed_services"
              mode="multiple"
              :options="scopeServiceOptions"
              placeholder="选择要全量对比的服务"
              allow-clear
            />
          </a-form-item>
          <a-form-item label="端类型过滤（不选表示全部端）" style="margin-bottom: 0">
            <a-checkbox-group v-model:value="scopeForm.subscribed_sides" :options="ALL_SIDES" />
          </a-form-item>
        </template>
      </a-form>
    </a-modal>
  </a-drawer>
</template>
