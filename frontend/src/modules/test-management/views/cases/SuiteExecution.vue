<script setup lang="ts">
/**
 * 专注执行工作台（/testing/suites/:id & /cases/suites/:id/execute）
 *
 * 核心能力（v2.6 M2）：
 * - 双视图切换：专注分屏执行台（默认） | 批量表格模式
 * - 分步勾选 ✓/✗ + 实际结果 + Ctrl+V 截图直传证据 + 键盘快捷键（P/F/B/N/D/J/K，严格 isEditableTarget 防误触）
 * - 缺陷双向闭环：一键预填失败步骤与截图提缺陷（双写 suite_case + test_case 关联）；待复测用例通过时快捷弹窗一键关闭已解决缺陷
 * - 成员负载条 + 智能一键均分（SuiteWorkloadBar）
 * - Claude 派发执行 + 嵌入式控盘条（审批/纠偏/强停解锁/旧代次防回包计数）+ 4 级风险分桶 AI 复核台
 * - 两轮精准 Diff 对比（SuiteCompareDrawer）+ 派生复测轮次 + 结轮体检与废弃回写
 */
import { computed, h, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Button, message, notification } from 'ant-design-vue'
import {
  ArrowLeftOutlined,
  BugOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  ExclamationCircleOutlined,
  LockOutlined,
  UnlockOutlined,
  PaperClipOutlined,
  PlusOutlined,
  ReloadOutlined,
  RobotOutlined,
  SafetyCertificateOutlined,
  SwapOutlined,
  SyncOutlined,
  DeleteOutlined,
  ForwardOutlined,
} from '@ant-design/icons-vue'
import { projectApi, userApi, versionApi } from '@/api'
import {
  tmDeviceApi,
  tmEvidenceApi,
  tmPlanApi,
  tmSuiteApi,
  type TestDeviceItem,
} from '@/api/testManagementApi'
import {
  defectApi,
  defectConfigApi,
  type DefectModule,
  type DefectSeverity,
  type DefectState,
  type WorkItemLinkCreatePayload,
} from '@/modules/work-items/defects/api/defectApi'
import DefectQuickCreateModal, {
  type QuickDefectDefaultContext,
} from '@/modules/work-items/defects/components/DefectQuickCreateModal.vue'
import CasePickerModal from '@/modules/test-management/components/CasePickerModal.vue'
import SuiteWorkloadBar from '@/modules/test-management/components/SuiteWorkloadBar.vue'
import SuiteClaudeControlBar from '@/modules/test-management/components/SuiteClaudeControlBar.vue'
import SuiteCompareDrawer from '@/modules/test-management/components/SuiteCompareDrawer.vue'
import { sanitizeHtml } from '@/utils/safeHtml'

const props = defineProps<{
  suiteId?: string
}>()

const emits = defineEmits<{
  (e: 'back'): void
}>()

const route = useRoute()
const router = useRouter()

const targetSuiteId = computed(() => props.suiteId || String(route.params.id || ''))
const loading = ref(false)
const suite = ref<any>(null)
const suiteCases = ref<any[]>([])
const statistics = ref<any>(null)
const workload = ref<any[]>([])
const workloadUnassigned = ref<any>(null)
const staleIgnoredCount = ref(0)
const users = ref<any[]>([])
const projects = ref<any[]>([])
const devices = ref<TestDeviceItem[]>([])
const siblingRounds = ref<any[]>([])

// 视图与筛选
const viewMode = ref<'focus' | 'table'>('focus')
const quickFilter = ref<'all' | 'not_executed' | 'retest' | 'ai_pending' | 'failed' | 'unrunnable'>('all')
const searchText = ref('')
const assigneeFilter = ref<string | null | undefined>(undefined)
const activeSuiteCaseId = ref<string | null>(null)
const savingCase = ref(false)
const uploadingAtt = ref(false)

// 当前聚焦用例的可编辑工作态
const curRemarks = ref('')
const curAttachments = ref<string[]>([])
const curStepResults = ref<Array<{ step_no: number; action: string; expected: string; status: string; actual: string }>>([])
const curCaseLinks = ref<{ defects: any[]; automations: any[] }>({ defects: [], automations: [] })

// 批量表格模式勾选
const selectedRowKeys = ref<string[]>([])
const bulkStatus = ref<string | undefined>(undefined)
const bulkAssignee = ref<string | undefined>(undefined)

// 弹窗与抽屉
const pickerOpen = ref(false)
const compareOpen = ref(false)

// 派发 Claude 弹窗（含前置环境预检、执行宿主机选择、被测地址/账号记忆）
const dispatchOpen = ref(false)
const dispatching = ref(false)
const precheckLoading = ref(false)
const dispatchPrecheck = ref<any>(null)
const aiProgress = ref<any>(null)
const dispatchForm = reactive({
  scope: 'unexecuted' as 'unexecuted' | 'p0' | 'failed' | 'selected',
  server_id: undefined as string | undefined,
  device_id: undefined as string | undefined,
  target_url: '',
  test_account: '',
  extra_prompt: '',
  auto_create_session: true,
})

// AI 4 级风险复核台抽屉
const reviewDrawerOpen = ref(false)
const reviewLoading = ref(false)
const reviewBuckets = ref<any>({
  counts: { conflict: 0, failed: 0, evidence_missing: 0, normal: 0, unrunnable: 0, total_pending_review: 0 },
  buckets: { conflict: [], failed: [], evidence_missing: [], normal: [] },
  unrunnable: [],
})
const reviewTab = ref<'conflict' | 'failed' | 'evidence_missing' | 'normal' | 'unrunnable'>('conflict')
const waiveReasons = reactive<Record<string, string>>({})
const lastQueryAppliedSuiteId = ref<string | null>(null)
const reopeningSuite = ref(false)

// 派生复测轮次弹窗
const retestModalOpen = ref(false)
const creatingRetest = ref(false)
const retestForm = reactive({
  name: '',
  scope: 'failed_blocked' as 'failed_blocked' | 'not_passed' | 'all',
  build_ref: '',
  target_url: '',
  inherit_assignees: true,
})

// 结轮体检弹窗
const closeModalOpen = ref(false)
const closeCheckData = ref<any>(null)
const closeCheckLoading = ref(false)
const closingSuite = ref(false)
const writebackDeprecated = ref(true)
const closeNote = ref('')

// 一键提缺陷弹窗（复用 work_items DefectQuickCreateModal）
const defectModalOpen = ref(false)
const defectModules = ref<DefectModule[]>([])
const defectSeverities = ref<DefectSeverity[]>([])
const defectStates = ref<DefectState[]>([])
const defectDefaultCtx = ref<QuickDefectDefaultContext | null>(null)
const defectInitialLinks = ref<WorkItemLinkCreatePayload[] | null>(null)
const defectConfigLoaded = ref(false)

function normalizeStatus(raw: string | undefined | null): string {
  const v = String(raw || 'not_executed').toLowerCase()
  if (v === 'executed' || v === 'passed' || v === 'pass') return 'pass'
  if (v === 'failed' || v === 'fail') return 'fail'
  if (v === 'blocked') return 'blocked'
  if (v === 'next_version' || v === 'skip' || v === 'skipped' || v === 'na') return 'na'
  if (v === 'deprecated') return 'deprecated'
  return 'not_executed'
}

function getUserDisplayName(uid?: string | null): string {
  if (!uid) return '未指派'
  const u = users.value.find((x) => String(x.id) === String(uid))
  return u ? (u.full_name || u.username) : '未知成员'
}

function formatDateTime(iso?: string | null): string {
  if (!iso) return '-'
  return String(iso).slice(0, 16).replace('T', ' ')
}

async function updateCaseAssignee(sc: any, assigneeId: string | undefined | null) {
  if (!sc || isSuiteClosed.value) return
  try {
    const updated = await tmSuiteApi.updateSuiteCase(targetSuiteId.value, sc.id, {
      assignee_id: assigneeId || null,
    })
    Object.assign(sc, updated)
    refreshStatsAndWorkload()
    message.success('已更新责任人')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '更新责任人失败')
  }
}

const isSuiteClosed = computed(() => String(suite.value?.status || '').toLowerCase() === 'closed')

const statusMeta: Record<string, { label: string; color: string }> = {
  pass: { label: '通过', color: 'green' },
  fail: { label: '失败', color: 'red' },
  blocked: { label: '阻塞', color: 'orange' },
  na: { label: '不适用', color: 'default' },
  deprecated: { label: '已废弃', color: 'default' },
  not_executed: { label: '未执行', color: 'blue' },
}

const filteredCases = computed(() => {
  let list = suiteCases.value
  if (quickFilter.value === 'not_executed') {
    list = list.filter((c) => normalizeStatus(c.execution_status) === 'not_executed')
  } else if (quickFilter.value === 'retest') {
    list = list.filter((c) => Boolean(c.needs_retest))
  } else if (quickFilter.value === 'ai_pending') {
    list = list.filter((c) => c.source === 'ai' && c.review_status === 'pending')
  } else if (quickFilter.value === 'failed') {
    list = list.filter((c) => ['fail', 'blocked'].includes(normalizeStatus(c.execution_status)))
  } else if (quickFilter.value === 'unrunnable') {
    list = list.filter((c) => c.ai_exec_status === 'unrunnable')
  }
  if (assigneeFilter.value !== undefined) {
    if (assigneeFilter.value === null) {
      list = list.filter((c) => !c.assignee_id)
    } else {
      list = list.filter((c) => String(c.assignee_id || '') === String(assigneeFilter.value))
    }
  }
  if (searchText.value.trim()) {
    const kw = searchText.value.trim().toLowerCase()
    list = list.filter((c) => {
      const num = String(c.snap_case_number || c.case_info?.case_number || '').toLowerCase()
      const title = String(c.snap_title || c.case_info?.title || '').toLowerCase()
      const mod = String(c.snap_module || c.case_info?.module || '').toLowerCase()
      return num.includes(kw) || title.includes(kw) || mod.includes(kw)
    })
  }
  return list
})

const activeCase = computed(() => {
  if (!filteredCases.value.length) return null
  return filteredCases.value.find((c) => c.id === activeSuiteCaseId.value) || filteredCases.value[0]
})

const activeIndex = computed(() => {
  if (!activeCase.value) return -1
  return filteredCases.value.findIndex((c) => c.id === activeCase.value.id)
})

const filterCounts = computed(() => ({
  all: suiteCases.value.length,
  not_executed: suiteCases.value.filter((c) => normalizeStatus(c.execution_status) === 'not_executed').length,
  retest: suiteCases.value.filter((c) => Boolean(c.needs_retest)).length,
  ai_pending: suiteCases.value.filter((c) => c.source === 'ai' && c.review_status === 'pending').length,
  failed: suiteCases.value.filter((c) => ['fail', 'blocked'].includes(normalizeStatus(c.execution_status))).length,
  unrunnable: suiteCases.value.filter((c) => c.ai_exec_status === 'unrunnable').length,
}))

function buildStepListForCase(sc: any) {
  const snapStepsJson = sc.snap_steps_json || sc.case_info?.steps_json
  const existingResults: any[] = Array.isArray(sc.step_results_json) ? sc.step_results_json : []
  if (Array.isArray(snapStepsJson) && snapStepsJson.length > 0) {
    return snapStepsJson.map((st: any, idx: number) => {
      const old = existingResults[idx] || {}
      return {
        step_no: st.step_no || idx + 1,
        action: String(st.action || ''),
        expected: String(st.expected || ''),
        status: old.status || old.result || 'untested',
        actual: String(old.actual || ''),
      }
    })
  }
  const rawSteps = String(sc.snap_steps || sc.case_info?.steps || '').replace(/<[^>]+>/g, '\n')
  const rawExp = String(sc.snap_expected || sc.case_info?.expected_result || '').replace(/<[^>]+>/g, '\n')
  const sLines = rawSteps.split('\n').map((s) => s.trim()).filter(Boolean)
  const eLines = rawExp.split('\n').map((s) => s.trim()).filter(Boolean)
  if (!sLines.length) return []
  return sLines.map((line, idx) => {
    const old = existingResults[idx] || {}
    return {
      step_no: idx + 1,
      action: line,
      expected: eLines[idx] || (idx === sLines.length - 1 ? eLines.join('\n') : ''),
      status: old.status || old.result || 'untested',
      actual: String(old.actual || ''),
    }
  })
}

async function syncActiveCaseState(sc: any | null) {
  if (!sc) {
    curRemarks.value = ''
    curAttachments.value = []
    curStepResults.value = []
    curCaseLinks.value = { defects: [], automations: [] }
    return
  }
  curRemarks.value = sc.remarks || ''
  curAttachments.value = Array.isArray(sc.attachments)
    ? sc.attachments.map((a: any) => (typeof a === 'string' ? a : a?.url || '')).filter(Boolean)
    : []
  curStepResults.value = buildStepListForCase(sc)
  try {
    curCaseLinks.value = await tmSuiteApi.getCaseLinks(targetSuiteId.value, sc.id)
  } catch {
    curCaseLinks.value = { defects: [], automations: [] }
  }
}

watch(
  () => activeCase.value?.id,
  () => {
    syncActiveCaseState(activeCase.value)
  }
)

async function fetchData() {
  if (!targetSuiteId.value) return
  loading.value = true
  try {
    const [suiteRes, casesRes, statsRes, wlRes, usersRes, devRes]: any[] = await Promise.all([
      tmSuiteApi.get(targetSuiteId.value),
      tmSuiteApi.getCases(targetSuiteId.value),
      tmSuiteApi.getStatistics(targetSuiteId.value),
      tmSuiteApi.getWorkload(targetSuiteId.value).catch(() => ({ items: [] })),
      userApi.list().catch(() => []),
      tmDeviceApi.list().catch(() => ({ items: [] })),
    ])
    suite.value = suiteRes
    suiteCases.value = Array.isArray(casesRes) ? casesRes : []
    statistics.value = statsRes
    workload.value = wlRes?.items || []
    workloadUnassigned.value = wlRes?.unassigned || null
    users.value = Array.isArray(usersRes) ? usersRes : (usersRes?.items || [])
    devices.value = devRes?.items || []
    if (suiteRes?.ai_session_id) {
      tmSuiteApi.getAIReviewBuckets(targetSuiteId.value).then((b) => {
        staleIgnoredCount.value = b?.stale_ignored_count || 0
        aiProgress.value = b?.ai_progress || null
      }).catch(() => {})
    } else {
      aiProgress.value = null
    }

    if (suiteRes?.plan_id) {
      tmPlanApi.get(suiteRes.plan_id).then((p) => {
        siblingRounds.value = p?.rounds || []
      }).catch(() => {})
    }

    // 处理 URL query 直达定位（每个轮次仅首载应用一次，避免手动刷新覆盖用户当前筛选）
    let shouldOpenDefect = false
    if (lastQueryAppliedSuiteId.value !== targetSuiteId.value) {
      lastQueryAppliedSuiteId.value = targetSuiteId.value
      if (route.query.filter === 'retest') quickFilter.value = 'retest'
      else if (route.query.filter === 'ai_pending') quickFilter.value = 'ai_pending'
      else if (route.query.filter === 'unrunnable') quickFilter.value = 'unrunnable'
      if (route.query.suiteCaseId) {
        activeSuiteCaseId.value = String(route.query.suiteCaseId)
      }
      shouldOpenDefect = route.query.openDefect === '1'
    }
    if (!activeSuiteCaseId.value && suiteCases.value.length > 0) {
      activeSuiteCaseId.value = suiteCases.value[0].id
    }
    await syncActiveCaseState(activeCase.value)
    if (shouldOpenDefect && activeCase.value) {
      openDefectModalForCase(activeCase.value)
    }
  } catch {
    message.error('获取执行轮次详情失败')
  } finally {
    loading.value = false
  }
}

async function refreshStatsAndWorkload() {
  const [st, wl] = await Promise.all([
    tmSuiteApi.getStatistics(targetSuiteId.value).catch(() => statistics.value),
    tmSuiteApi.getWorkload(targetSuiteId.value).catch(() => ({ items: workload.value })),
  ])
  statistics.value = st
  workload.value = wl?.items || workload.value
  if (wl?.unassigned !== undefined) workloadUnassigned.value = wl.unassigned
}

async function setCaseResult(targetStatus: 'pass' | 'fail' | 'blocked' | 'na' | 'deprecated' | 'not_executed', record?: any) {
  const sc = record || activeCase.value
  if (!sc || isSuiteClosed.value) return
  const wasRetest = Boolean(sc.needs_retest)
  savingCase.value = true
  try {
    const payload: Record<string, any> = {
      execution_status: targetStatus,
    }
    if (sc.updated_at) {
      payload.expected_updated_at = sc.updated_at
    }
    if (!record || record.id === activeCase.value?.id) {
      payload.remarks = curRemarks.value
      payload.attachments = curAttachments.value
      payload.step_results_json = curStepResults.value
    }
    const updated = await tmSuiteApi.updateSuiteCase(targetSuiteId.value, sc.id, payload)
    Object.assign(sc, updated)
    refreshStatsAndWorkload()

    // 若原本为待复测项且本次通过，且存在已解决未关闭的关联缺陷，弹出快捷关缺陷 Toast
    if (wasRetest && targetStatus === 'pass') {
      const linksObj =
        record && record.id !== activeCase.value?.id
          ? await tmSuiteApi.getCaseLinks(targetSuiteId.value, sc.id).catch(() => ({ defects: [], automations: [] }))
          : curCaseLinks.value
      const resolvable = (linksObj?.defects || []).filter((d) => d.is_resolved && !d.is_closed)
      if (resolvable.length > 0) {
        const targetDef = resolvable[0]
        notification.success({
          message: '复测通过！发现关联已解决缺陷',
          description: `缺陷 [${targetDef.defect_num}] ${targetDef.title} 当前处于「${targetDef.status}」，是否顺手关闭？`,
          duration: 8,
          btn: () =>
            h(
              Button,
              {
                type: 'primary',
                size: 'small',
                onClick: async () => {
                  try {
                    await defectApi.transitionStatus(targetDef.id, '已关闭', `用例 ${sc.snap_case_number || ''} 复测通过自动闭环`)
                    message.success(`已关闭缺陷 ${targetDef.defect_num}`)
                    if (activeCase.value?.id === sc.id) {
                      syncActiveCaseState(sc)
                    }
                  } catch (e: any) {
                    message.error(e?.response?.data?.detail || '关闭缺陷失败，请前往缺陷详情流转')
                  }
                },
              },
              { default: () => '一键关闭缺陷' }
            ),
        })
      }
    }

    // 专注模式下自动跳转下一条（非失败时顺滑推进）
    if (!record && targetStatus !== 'fail' && activeIndex.value >= 0 && activeIndex.value < filteredCases.value.length - 1) {
      activeSuiteCaseId.value = filteredCases.value[activeIndex.value + 1].id
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '保存执行结果失败')
  } finally {
    savingCase.value = false
  }
}

async function saveRemarksOnly() {
  const sc = activeCase.value
  if (!sc || isSuiteClosed.value) return
  savingCase.value = true
  try {
    const updated = await tmSuiteApi.updateSuiteCase(targetSuiteId.value, sc.id, {
      remarks: curRemarks.value,
      attachments: curAttachments.value,
      step_results_json: curStepResults.value,
      expected_updated_at: sc.updated_at || undefined,
    })
    Object.assign(sc, updated)
    message.success('执行备注与证据已保存')
  } catch {
    message.error('保存失败')
  } finally {
    savingCase.value = false
  }
}

async function handlePasteEvidence(e: ClipboardEvent) {
  if (isSuiteClosed.value || !activeCase.value) return
  const items = e.clipboardData?.items
  if (!items) return
  for (const item of Array.from(items)) {
    if (item.type.startsWith('image/')) {
      const file = item.getAsFile()
      if (!file) continue
      uploadingAtt.value = true
      try {
        const res = await tmEvidenceApi.upload(file)
        if (res?.url) {
          curAttachments.value.push(res.url)
          message.success('截图证据已上传，请点击保存或标记结果')
        }
      } catch {
        message.error('上传截图证据失败')
      } finally {
        uploadingAtt.value = false
      }
    }
  }
}

async function handleSyncSnapshot(sc: any) {
  try {
    await tmSuiteApi.syncCaseSnapshot(targetSuiteId.value, sc.id)
    message.success('已同步最新用例库内容')
    fetchData()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '同步快照失败')
  }
}

async function handleImportCases(payload: { mode: 'cases' | 'case_set'; caseIds: string[]; caseSetId?: string }) {
  try {
    if (payload.mode === 'case_set' && payload.caseSetId) {
      const res = await tmSuiteApi.addCasesFromSet(targetSuiteId.value, { case_set_id: payload.caseSetId })
      message.success(`已从回归集导入 ${res.added_count || 0} 条用例（跳过重复/不适用 ${res.skipped_count || 0} 条）`)
    } else if (payload.caseIds.length > 0) {
      await tmSuiteApi.addCases(targetSuiteId.value, payload.caseIds)
      message.success(`已导入 ${payload.caseIds.length} 条用例`)
    }
    fetchData()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '导入用例失败')
  }
}

async function ensureDefectConfigs() {
  if (defectConfigLoaded.value) return
  try {
    const [pRes, mods, sevs, states]: any[] = await Promise.all([
      projectApi.list({ limit: 200 }).catch(() => []),
      defectConfigApi.getModules().catch(() => []),
      defectConfigApi.getSeverities().catch(() => []),
      defectConfigApi.getStates().catch(() => []),
    ])
    projects.value = Array.isArray(pRes) ? pRes : (pRes?.items || [])
    defectModules.value = mods || []
    defectSeverities.value = sevs || []
    defectStates.value = states || []
    defectConfigLoaded.value = true
  } catch {
    // ignore
  }
}

async function loadProjectVersions(projectId: string): Promise<any[]> {
  try {
    const res: any = await versionApi.list({ project_id: projectId })
    return Array.isArray(res) ? res : (res?.items || [])
  } catch {
    return []
  }
}

async function openDefectModalForCase(sc: any) {
  if (!sc) return
  await ensureDefectConfigs()
  const fullSc = suiteCases.value.find((c) => c.id === sc.id) || sc
  const isCurrentActive = activeCase.value?.id === fullSc.id
  const stepsToUse = isCurrentActive ? curStepResults.value : buildStepListForCase(fullSc)
  const remarksToUse = isCurrentActive ? curRemarks.value : String(fullSc.remarks || '')
  const attachmentsToUse = isCurrentActive
    ? [...curAttachments.value]
    : (Array.isArray(fullSc.attachments)
        ? fullSc.attachments.map((a: any) => (typeof a === 'string' ? a : a?.url || '')).filter(Boolean)
        : [])

  const num = fullSc.snap_case_number || fullSc.case_info?.case_number || ''
  const title = fullSc.snap_title || fullSc.case_info?.title || ''
  const failedSteps = stepsToUse
    .filter((s) => s.status === 'fail')
    .map((s) => `步骤 ${s.step_no}：${s.action}\n- 预期：${s.expected}\n- 实际：${s.actual || '未通过'}`)
    .join('\n\n')
  const descParts = [
    `【关联轮次】${suite.value?.name || ''} (${suite.value?.platform_type || 'web'})`,
    `【关联用例】${num} ${title}`,
    fullSc.snap_precondition ? `【前置条件】\n${fullSc.snap_precondition}` : '',
    failedSteps ? `【失败步骤】\n${failedSteps}` : (fullSc.snap_steps ? `【操作步骤】\n${fullSc.snap_steps}` : ''),
    remarksToUse ? `【执行备注 / 实际现象】\n${remarksToUse}` : '',
  ].filter(Boolean)

  defectDefaultCtx.value = {
    projectId: suite.value?.project_id || undefined,
    title: `[${num || '测试失败'}] ${title}`.slice(0, 180),
    description: descParts.join('\n\n'),
    attachments: attachmentsToUse,
  }
  const links: WorkItemLinkCreatePayload[] = [
    { target_type: 'suite_case', target_id: fullSc.id, relation_type: 'blocks' },
  ]
  if (fullSc.case_id) {
    links.push({ target_type: 'test_case', target_id: fullSc.case_id, relation_type: 'relates_to' })
  }
  defectInitialLinks.value = links
  defectModalOpen.value = true
}

function onDefectCreated() {
  // DefectQuickCreateModal 内部已弹出创建成功提示，这里仅刷新关联缺陷列表
  if (activeCase.value) syncActiveCaseState(activeCase.value)
}

async function refreshLiveProgress() {
  if (!targetSuiteId.value) return
  try {
    const [suiteRes, casesRes, statsRes, bucketsRes]: any[] = await Promise.all([
      tmSuiteApi.get(targetSuiteId.value).catch(() => suite.value),
      tmSuiteApi.getCases(targetSuiteId.value).catch(() => suiteCases.value),
      tmSuiteApi.getStatistics(targetSuiteId.value).catch(() => statistics.value),
      tmSuiteApi.getAIReviewBuckets(targetSuiteId.value).catch(() => null),
    ])
    if (suiteRes) suite.value = suiteRes
    if (Array.isArray(casesRes)) suiteCases.value = casesRes
    if (statsRes) statistics.value = statsRes
    if (bucketsRes) {
      staleIgnoredCount.value = bucketsRes.stale_ignored_count || 0
      aiProgress.value = bucketsRes.ai_progress || null
    }
  } catch {
    // silent poll refresh
  }
}

async function openDispatchModal() {
  dispatchForm.scope = selectedRowKeys.value.length > 0 ? 'selected' : 'unexecuted'
  dispatchForm.target_url = suite.value?.target_context_json?.url || ''
  dispatchForm.test_account = suite.value?.target_context_json?.test_account || ''
  dispatchOpen.value = true
  precheckLoading.value = true
  try {
    const pre = await tmSuiteApi.getAIDispatchPrecheck(targetSuiteId.value)
    dispatchPrecheck.value = pre
    if (pre?.recommended_server_id) {
      dispatchForm.server_id = pre.recommended_server_id
    }
    if (!dispatchForm.target_url && pre?.target_context?.url) {
      dispatchForm.target_url = pre.target_context.url
    }
    if (!dispatchForm.test_account && pre?.target_context?.test_account) {
      dispatchForm.test_account = pre.target_context.test_account
    }
  } catch {
    dispatchPrecheck.value = null
  } finally {
    precheckLoading.value = false
  }
}

// AI 派发
async function handleDispatchClaude() {
  dispatching.value = true
  try {
    const res = await tmSuiteApi.dispatchToClaude(targetSuiteId.value, {
      scope: dispatchForm.scope,
      suite_case_ids: dispatchForm.scope === 'selected' ? selectedRowKeys.value : [],
      server_id: dispatchForm.server_id || null,
      device_id: dispatchForm.device_id || null,
      target_url: dispatchForm.target_url.trim() || null,
      test_account: dispatchForm.test_account.trim() || null,
      extra_prompt: dispatchForm.extra_prompt,
      auto_create_session: dispatchForm.auto_create_session,
    })
    message.success(`已向 Claude 派发 ${res.dispatched_case_count} 条用例（代次 #${res.ai_dispatch_generation}），工作台将自动同步回传进度`)
    dispatchOpen.value = false
    fetchData()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '派发 Claude 执行失败')
  } finally {
    dispatching.value = false
  }
}

// 重新打开已结轮次
async function handleReopenSuite() {
  reopeningSuite.value = true
  try {
    await tmSuiteApi.update(targetSuiteId.value, { status: 'in_progress' })
    message.success('已重新打开本测试轮次')
    await fetchData()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '重新打开轮次失败（仅负责人或超管可操作）')
  } finally {
    reopeningSuite.value = false
  }
}

// AI 复核台
async function openAIReviewDrawer() {
  reviewDrawerOpen.value = true
  reviewLoading.value = true
  try {
    reviewBuckets.value = await tmSuiteApi.getAIReviewBuckets(targetSuiteId.value)
    const c = reviewBuckets.value?.counts || {}
    if (c.conflict > 0) reviewTab.value = 'conflict'
    else if (c.failed > 0) reviewTab.value = 'failed'
    else if (c.evidence_missing > 0) reviewTab.value = 'evidence_missing'
    else if (c.normal > 0) reviewTab.value = 'normal'
    else reviewTab.value = 'unrunnable'
  } catch {
    message.error('加载 AI 复核台失败')
  } finally {
    reviewLoading.value = false
  }
}

async function submitReview(ids: string[], action: 'confirm' | 'reject' | 'waive', reason?: string) {
  if (!ids.length) return
  try {
    const res = await tmSuiteApi.submitAIReview(targetSuiteId.value, {
      suite_case_ids: ids,
      action,
      reason,
    })
    message.success(`复核操作已完成（处理 ${res.updated_count} 条）`)
    for (const id of ids) delete waiveReasons[id]
    await Promise.all([openAIReviewDrawer(), fetchData()])
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '复核提交失败')
  }
}

// 派生复测轮次
async function handleCreateRetestRound() {
  creatingRetest.value = true
  try {
    const statusMap: Record<string, string[]> = {
      failed_blocked: ['fail', 'blocked'],
      not_passed: ['fail', 'blocked', 'not_executed'],
      all: ['pass', 'fail', 'blocked', 'not_executed', 'na'],
    }
    const res = await tmSuiteApi.createRetestRound(targetSuiteId.value, {
      name: retestForm.name.trim() || undefined,
      include_statuses: statusMap[retestForm.scope] || ['fail', 'blocked'],
      include_retest: true,
      include_unrunnable: true,
      inherit_assignees: retestForm.inherit_assignees,
      build_ref: retestForm.build_ref.trim() || undefined,
      target_url: retestForm.target_url.trim() || undefined,
    })
    message.success(`已派生第 ${res.round_no} 轮（带入 ${res.case_count} 条用例）`)
    retestModalOpen.value = false
    if (res?.id) {
      router.push(`/testing/suites/${res.id}`)
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '派生复测轮次失败')
  } finally {
    creatingRetest.value = false
  }
}

// 结轮体检
async function openCloseCheck() {
  closeModalOpen.value = true
  closeCheckLoading.value = true
  closeCheckData.value = null
  try {
    closeCheckData.value = await tmSuiteApi.getCloseCheck(targetSuiteId.value)
  } catch {
    message.error('获取结轮体检失败')
  } finally {
    closeCheckLoading.value = false
  }
}

async function handleCloseSuite() {
  closingSuite.value = true
  try {
    await tmSuiteApi.closeSuite(targetSuiteId.value, {
      force: true,
      writeback_deprecated: writebackDeprecated.value,
      reason: closeNote.value,
    })
    message.success('本轮次已正式结轮锁定')
    closeModalOpen.value = false
    fetchData()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '结轮失败')
  } finally {
    closingSuite.value = false
  }
}

// 批量表格更新
async function handleBulkUpdate() {
  if (!selectedRowKeys.value.length) return
  if (!bulkStatus.value && !bulkAssignee.value) {
    message.warning('请选择要批量修改的状态或执行人')
    return
  }
  try {
    const payload: Record<string, any> = { suite_case_ids: selectedRowKeys.value }
    if (bulkStatus.value) payload.execution_status = bulkStatus.value
    if (bulkAssignee.value) payload.assignee_id = bulkAssignee.value
    await tmSuiteApi.batchUpdateCases(targetSuiteId.value, payload)
    message.success('批量更新成功')
    selectedRowKeys.value = []
    bulkStatus.value = undefined
    bulkAssignee.value = undefined
    fetchData()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '批量更新失败')
  }
}

// 全局键盘快捷键（严格 isEditableTarget 防误触）
function isEditableTarget(el: EventTarget | null): boolean {
  if (!(el instanceof HTMLElement)) return false
  const tag = el.tagName.toUpperCase()
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true
  if (el.isContentEditable) return true
  if (el.closest('.ant-modal-root') || el.closest('.ant-drawer')) return true
  return false
}

function handleKeydown(e: KeyboardEvent) {
  if (viewMode.value !== 'focus' || isSuiteClosed.value || savingCase.value) return
  if (
    pickerOpen.value ||
    compareOpen.value ||
    dispatchOpen.value ||
    reviewDrawerOpen.value ||
    retestModalOpen.value ||
    closeModalOpen.value ||
    defectModalOpen.value ||
    Boolean(document.querySelector('.ant-modal-wrap:not([style*="display: none"]), .ant-drawer-open'))
  ) {
    return
  }
  if (e.ctrlKey || e.metaKey || e.altKey) return
  if (isEditableTarget(e.target)) return
  const key = e.key.toLowerCase()
  if (key === 'j' || e.key === 'ArrowDown') {
    e.preventDefault()
    if (activeIndex.value < filteredCases.value.length - 1) {
      activeSuiteCaseId.value = filteredCases.value[activeIndex.value + 1].id
    }
  } else if (key === 'k' || e.key === 'ArrowUp') {
    e.preventDefault()
    if (activeIndex.value > 0) {
      activeSuiteCaseId.value = filteredCases.value[activeIndex.value - 1].id
    }
  } else if (key === 'p') {
    e.preventDefault()
    setCaseResult('pass')
  } else if (key === 'f') {
    e.preventDefault()
    setCaseResult('fail')
  } else if (key === 'b') {
    e.preventDefault()
    setCaseResult('blocked')
  } else if (key === 'n') {
    e.preventDefault()
    setCaseResult('na')
  } else if (key === 'd') {
    e.preventDefault()
    if (activeCase.value) openDefectModalForCase(activeCase.value)
  }
}

function handleBack() {
  if (props.suiteId) {
    emits('back')
  } else if (route.query.from_project) {
    const tab = route.query.tab ? String(route.query.tab) : 'plan'
    router.push({ path: `/management/projects/${route.query.from_project}`, query: { tab } })
  } else if (suite.value?.plan_id) {
    router.push(`/testing/plans/${suite.value.plan_id}`)
  } else {
    router.push('/testing/plans')
  }
}

watch(
  () => targetSuiteId.value,
  () => {
    quickFilter.value = 'all'
    searchText.value = ''
    assigneeFilter.value = undefined
    selectedRowKeys.value = []
    activeSuiteCaseId.value = null
    siblingRounds.value = []
    staleIgnoredCount.value = 0
    fetchData()
  }
)

onMounted(() => {
  fetchData()
  window.addEventListener('keydown', handleKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleKeydown)
})
</script>

<template>
  <div class="focus-workbench">
    <!-- 顶部操作栏 -->
    <div class="wb-topbar">
      <div class="wb-title-area">
        <a-button type="text" @click="handleBack"><ArrowLeftOutlined /> 返回</a-button>
        <a-tag color="cyan">R{{ suite?.round_no || 1 }}</a-tag>
        <a-tag color="blue">{{ suite?.platform_type || 'web' }}</a-tag>
        <h2 class="wb-title">{{ suite?.name || '测试执行工作台' }}</h2>
        <a-tag v-if="isSuiteClosed" color="green"><LockOutlined /> 已结轮锁定</a-tag>
      </div>

      <div class="wb-actions">
        <a-segmented
          v-model:value="viewMode"
          :options="[
            { label: '专注工作台', value: 'focus' },
            { label: '批量表格', value: 'table' },
          ]"
        />
        <a-button v-if="!isSuiteClosed" @click="pickerOpen = true"><PlusOutlined /> 导入用例</a-button>
        <a-button v-if="!isSuiteClosed" type="primary" ghost @click="openDispatchModal">
          <RobotOutlined /> 派发 Claude
        </a-button>
        <a-badge :count="filterCounts.ai_pending + filterCounts.unrunnable" :offset="[-4, 2]">
          <a-button @click="openAIReviewDrawer"><SafetyCertificateOutlined /> AI 复核台</a-button>
        </a-badge>
        <a-button @click="compareOpen = true"><SwapOutlined /> 两轮 Diff</a-button>
        <a-button @click="retestModalOpen = true"><ForwardOutlined /> 派生复测轮次</a-button>
        <a-button v-if="!isSuiteClosed" danger @click="openCloseCheck"><LockOutlined /> 结轮体检</a-button>
        <a-button v-else :loading="reopeningSuite" @click="handleReopenSuite"><UnlockOutlined /> 重新打开轮次</a-button>
        <a-button :loading="loading" @click="fetchData"><ReloadOutlined /></a-button>
      </div>
    </div>

    <!-- 实时统计条 -->
    <div v-if="statistics" class="stats-strip">
      <span>总计 <b>{{ statistics.total }}</b></span>
      <span>执行率 <b>{{ statistics.execution_rate }}%</b></span>
      <span class="st-pass">已确认通过 <b>{{ statistics.passed }}</b> ({{ statistics.pass_rate }}%)</span>
      <span v-if="statistics.ai_pending_passed > 0" class="st-ai">AI 待复核通过 <b>{{ statistics.ai_pending_passed }}</b></span>
      <span class="st-fail">失败 <b>{{ statistics.failed }}</b></span>
      <span class="st-block">阻塞 <b>{{ statistics.blocked }}</b></span>
      <span>未执行 <b>{{ statistics.not_executed }}</b></span>
    </div>

    <!-- 成员负载条 + Claude 控盘条 -->
    <SuiteWorkloadBar
      v-if="workload.length > 0 || (workloadUnassigned?.total || 0) > 0"
      :suite-id="targetSuiteId"
      :workload="workload"
      :unassigned="workloadUnassigned"
      :users="users"
      :active-assignee-id="assigneeFilter"
      :disabled="isSuiteClosed"
      @assigned="fetchData"
      @filter-assignee="(uid) => (assigneeFilter = assigneeFilter === uid ? undefined : uid)"
    />

    <SuiteClaudeControlBar
      v-if="suite?.ai_session_id"
      :suite-id="targetSuiteId"
      :session-id="suite.ai_session_id"
      :dispatch-generation="suite.ai_dispatch_generation"
      :stale-ignored-count="staleIgnoredCount"
      :locked-device="suite.target_context_json?.locked_device || null"
      :ai-progress="aiProgress"
      @stopped="fetchData"
      @updated="refreshLiveProgress"
    />

    <!-- ==================== 视图 A：专注分屏执行工作台 ==================== -->
    <div v-if="viewMode === 'focus'" class="split-body">
      <!-- 左侧队列 -->
      <aside class="queue-pane">
        <div class="queue-controls">
          <a-input-search v-model:value="searchText" placeholder="搜索编号 / 标题 / 模块" size="small" allow-clear />
          <div class="quick-pills">
            <a-tag :color="quickFilter === 'all' ? 'blue' : undefined" class="q-pill" @click="quickFilter = 'all'">
              全部 {{ filterCounts.all }}
            </a-tag>
            <a-tag :color="quickFilter === 'not_executed' ? 'blue' : undefined" class="q-pill" @click="quickFilter = 'not_executed'">
              未跑 {{ filterCounts.not_executed }}
            </a-tag>
            <a-tag v-if="filterCounts.retest > 0" :color="quickFilter === 'retest' ? 'red' : 'volcano'" class="q-pill" @click="quickFilter = 'retest'">
              🔥 待复测 {{ filterCounts.retest }}
            </a-tag>
            <a-tag v-if="filterCounts.ai_pending > 0" :color="quickFilter === 'ai_pending' ? 'purple' : undefined" class="q-pill" @click="quickFilter = 'ai_pending'">
              AI复核 {{ filterCounts.ai_pending }}
            </a-tag>
            <a-tag :color="quickFilter === 'failed' ? 'red' : undefined" class="q-pill" @click="quickFilter = 'failed'">
              失/阻 {{ filterCounts.failed }}
            </a-tag>
            <a-tag v-if="filterCounts.unrunnable > 0" :color="quickFilter === 'unrunnable' ? 'orange' : undefined" class="q-pill" @click="quickFilter = 'unrunnable'">
              转人工 {{ filterCounts.unrunnable }}
            </a-tag>
          </div>
        </div>

        <div class="queue-list">
          <a-empty v-if="filteredCases.length === 0" description="当前筛选下无用例" />
          <div
            v-for="sc in filteredCases"
            :key="sc.id"
            class="queue-item"
            :class="{ active: activeCase?.id === sc.id }"
            @click="activeSuiteCaseId = sc.id"
          >
            <div class="qi-top">
              <span class="qi-num">{{ sc.snap_case_number || sc.case_info?.case_number || '-' }}</span>
              <a-tag size="small" :color="statusMeta[normalizeStatus(sc.execution_status)]?.color">
                {{ statusMeta[normalizeStatus(sc.execution_status)]?.label }}
              </a-tag>
            </div>
            <div class="qi-title">{{ sc.snap_title || sc.case_info?.title }}</div>
            <div class="qi-badges">
              <a-tag size="small">{{ sc.snap_priority || sc.case_info?.priority || 'P2' }}</a-tag>
              <a-tag v-if="sc.needs_retest" size="small" color="red">🔥 缺陷已修待复测</a-tag>
              <a-tag v-if="sc.source === 'ai' && sc.review_status === 'pending'" size="small" color="purple">AI 待复核</a-tag>
              <a-tag v-if="sc.ai_exec_status === 'unrunnable'" size="small" color="orange">转人工</a-tag>
            </div>
            <div class="qi-meta">
              <span>{{ getUserDisplayName(sc.assignee_id) }}</span>
              <span>{{ sc.executed_at ? formatDateTime(sc.executed_at) : '未执行' }}</span>
            </div>
          </div>
        </div>
      </aside>

      <!-- 右侧执行详情区 -->
      <main class="detail-pane" @paste="handlePasteEvidence">
        <a-empty v-if="!activeCase" description="请从左侧选择一条用例开始专注执行" />
        <template v-else>
          <div class="case-head">
            <div>
              <div class="case-meta-line">
                <a-tag color="geekblue">{{ activeCase.snap_case_number || activeCase.case_info?.case_number }}</a-tag>
                <a-tag :color="activeCase.snap_priority === 'P0' ? 'red' : activeCase.snap_priority === 'P1' ? 'orange' : 'blue'">
                  {{ activeCase.snap_priority || activeCase.case_info?.priority || 'P2' }}
                </a-tag>
                <a-tag v-if="activeCase.snap_module || activeCase.case_info?.module">
                  {{ activeCase.snap_module || activeCase.case_info?.module }}
                </a-tag>
                <a-tag v-if="activeCase.prev_result" color="cyan">
                  上轮结果：{{ statusMeta[normalizeStatus(activeCase.prev_result)]?.label || activeCase.prev_result }}
                </a-tag>
                <a-tag v-if="activeCase.needs_retest" color="red">🔥 关联缺陷已修复，请复测</a-tag>
                <span class="case-assignee-inline">
                  责任人：
                  <a-select
                    :value="activeCase.assignee_id || undefined"
                    size="small"
                    style="width: 120px"
                    allow-clear
                    show-search
                    option-filter-prop="label"
                    placeholder="未指派"
                    :disabled="isSuiteClosed"
                    @change="(v: any) => updateCaseAssignee(activeCase, v)"
                  >
                    <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
                      {{ u.full_name || u.username }}
                    </a-select-option>
                  </a-select>
                </span>
                <span v-if="activeCase.executed_at" class="case-time-txt">
                  执行时间：{{ formatDateTime(activeCase.executed_at) }}
                </span>
              </div>
              <h3 class="case-title">{{ activeCase.snap_title || activeCase.case_info?.title }}</h3>
            </div>

            <div class="case-head-btns">
              <a-button v-if="!isSuiteClosed && activeCase.case_id" size="small" @click="handleSyncSnapshot(activeCase)">
                <SyncOutlined /> 同步最新快照
              </a-button>
              <a-button danger size="small" @click="openDefectModalForCase(activeCase)">
                <BugOutlined /> 提缺陷 (D)
              </a-button>
            </div>
          </div>

          <a-alert
            v-if="activeCase.ai_exec_status === 'unrunnable'"
            type="warning"
            show-icon
            style="margin-bottom: 12px"
            :message="`AI 判定不可自动执行，已转交人工：${activeCase.ai_skip_reason || '需实体操作或视觉核验'}`"
          />

          <!-- 前置条件 -->
          <div v-if="activeCase.snap_precondition || activeCase.case_info?.precondition" class="block-box">
            <div class="block-label">前置条件</div>
            <div class="html-content" v-html="sanitizeHtml(activeCase.snap_precondition || activeCase.case_info?.precondition || '')" />
          </div>

          <!-- 分步执行表 -->
          <div class="block-box">
            <div class="block-label">分步执行与逐项核验</div>
            <div v-if="curStepResults.length > 0" class="steps-table">
              <div v-for="(st, idx) in curStepResults" :key="idx" class="step-row">
                <div class="step-no">#{{ st.step_no }}</div>
                <div class="step-col">
                  <div class="step-act">{{ st.action }}</div>
                  <div class="step-exp">预期：{{ st.expected || '-' }}</div>
                  <a-input
                    v-model:value="st.actual"
                    size="small"
                    :disabled="isSuiteClosed"
                    placeholder="实际结果/偏差补充（可选）"
                    style="margin-top: 6px"
                  />
                </div>
                <div class="step-toggle">
                  <a-button
                    size="small"
                    :type="st.status === 'pass' ? 'primary' : 'default'"
                    :disabled="isSuiteClosed"
                    @click="st.status = st.status === 'pass' ? 'untested' : 'pass'"
                  >
                    ✓
                  </a-button>
                  <a-button
                    size="small"
                    danger
                    :type="st.status === 'fail' ? 'primary' : 'default'"
                    :disabled="isSuiteClosed"
                    @click="st.status = st.status === 'fail' ? 'untested' : 'fail'"
                  >
                    ✗
                  </a-button>
                </div>
              </div>
            </div>
            <div v-else class="fallback-steps">
              <div class="html-content" v-html="sanitizeHtml(activeCase.snap_steps || activeCase.case_info?.steps || '无步骤描述')" />
              <div class="block-label" style="margin-top: 10px">预期结果</div>
              <div class="html-content" v-html="sanitizeHtml(activeCase.snap_expected || activeCase.case_info?.expected_result || '-')" />
            </div>
          </div>

          <!-- 备注与 Ctrl+V 截图证据 -->
          <div class="block-box">
            <div class="block-label-row">
              <span>执行备注与证据（直接 Ctrl+V 粘贴截图自动上传）</span>
              <a-button v-if="!isSuiteClosed" size="small" :loading="savingCase" @click="saveRemarksOnly">仅保存备注与证据</a-button>
            </div>
            <a-textarea
              v-model:value="curRemarks"
              :rows="3"
              :disabled="isSuiteClosed"
              placeholder="输入实际现象、接口报错片段或环境信息，或直接 Ctrl+V 粘贴截图证据..."
            />
            <div v-if="curAttachments.length > 0 || uploadingAtt" class="att-strip">
              <div v-for="(url, i) in curAttachments" :key="url + i" class="att-chip">
                <a :href="url" target="_blank" rel="noopener noreferrer"><PaperClipOutlined /> {{ url.split('/').pop() }}</a>
                <DeleteOutlined v-if="!isSuiteClosed" class="att-del" @click="curAttachments.splice(i, 1)" />
              </div>
              <span v-if="uploadingAtt" class="uploading-txt">正在上传截图...</span>
            </div>
          </div>

          <!-- 关联缺陷面板 -->
          <div v-if="curCaseLinks.defects.length > 0" class="block-box">
            <div class="block-label">关联缺陷 ({{ curCaseLinks.defects.length }})</div>
            <div class="linked-defects">
              <div v-for="d in curCaseLinks.defects" :key="d.id" class="defect-pill" @click="router.push(`/defects/${d.id}`)">
                <a-tag color="red">{{ d.defect_num }}</a-tag>
                <span>{{ d.title }}</span>
                <a-tag :color="d.is_closed ? 'green' : d.is_resolved ? 'blue' : 'orange'">{{ d.status }}</a-tag>
              </div>
            </div>
          </div>

          <!-- 底部快捷键执行工具栏 -->
          <div v-if="!isSuiteClosed" class="exec-footer-bar">
            <div class="shortcut-btns">
              <a-button type="primary" style="background: #52c41a; border-color: #52c41a" :loading="savingCase" @click="setCaseResult('pass')">
                <CheckCircleOutlined /> 通过 (P)
              </a-button>
              <a-button danger type="primary" :loading="savingCase" @click="setCaseResult('fail')">
                <CloseCircleOutlined /> 失败 (F)
              </a-button>
              <a-button style="border-color: #faad14; color: #faad14" :loading="savingCase" @click="setCaseResult('blocked')">
                <ExclamationCircleOutlined /> 阻塞 (B)
              </a-button>
              <a-button :loading="savingCase" @click="setCaseResult('na')">不适用 (N)</a-button>
              <a-button :loading="savingCase" @click="setCaseResult('deprecated')">标为已废弃</a-button>
            </div>
            <span class="hotkey-hint">快捷键：J/K 切换 · P 通过 · F 失败 · B 阻塞 · N 不适用 · D 提缺陷</span>
          </div>
        </template>
      </main>
    </div>

    <!-- ==================== 视图 B：批量表格模式 ==================== -->
    <div v-else class="table-mode-wrap">
      <div v-if="!isSuiteClosed && selectedRowKeys.length > 0" class="bulk-bar">
        <span>已勾选 <b>{{ selectedRowKeys.length }}</b> 条：</span>
        <a-select v-model:value="bulkStatus" placeholder="批量设状态" style="width: 130px" size="small" allow-clear>
          <a-select-option value="pass">通过</a-select-option>
          <a-select-option value="fail">失败</a-select-option>
          <a-select-option value="blocked">阻塞</a-select-option>
          <a-select-option value="na">不适用</a-select-option>
          <a-select-option value="not_executed">未执行</a-select-option>
        </a-select>
        <a-select v-model:value="bulkAssignee" placeholder="批量指派执行人" style="width: 160px" size="small" allow-clear show-search option-filter-prop="label">
          <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
            {{ u.full_name || u.username }}
          </a-select-option>
        </a-select>
        <a-button type="primary" size="small" @click="handleBulkUpdate">应用批量修改</a-button>
      </div>

      <a-table
        :data-source="filteredCases"
        row-key="id"
        size="small"
        :pagination="{ pageSize: 30 }"
        :row-selection="isSuiteClosed ? undefined : {
          selectedRowKeys,
          onChange: (keys: any[]) => (selectedRowKeys = keys.map(String)),
        }"
      >
        <a-table-column title="编号" :width="120">
          <template #default="{ record }">{{ record.snap_case_number || record.case_info?.case_number }}</template>
        </a-table-column>
        <a-table-column title="模块" :width="120">
          <template #default="{ record }">{{ record.snap_module || record.case_info?.module || '-' }}</template>
        </a-table-column>
        <a-table-column title="用例标题" :ellipsis="true">
          <template #default="{ record }">
            <a @click="activeSuiteCaseId = record.id; viewMode = 'focus'">{{ record.snap_title || record.case_info?.title }}</a>
          </template>
        </a-table-column>
        <a-table-column title="优先级" :width="80">
          <template #default="{ record }">
            <a-tag>{{ record.snap_priority || record.case_info?.priority || 'P2' }}</a-tag>
          </template>
        </a-table-column>
        <a-table-column title="状态" :width="130">
          <template #default="{ record }">
            <a-select
              :value="normalizeStatus(record.execution_status)"
              size="small"
              style="width: 105px"
              :disabled="isSuiteClosed"
              @change="(v: any) => setCaseResult(v, record)"
            >
              <a-select-option value="not_executed">未执行</a-select-option>
              <a-select-option value="pass">通过</a-select-option>
              <a-select-option value="fail">失败</a-select-option>
              <a-select-option value="blocked">阻塞</a-select-option>
              <a-select-option value="na">不适用</a-select-option>
              <a-select-option value="deprecated">已废弃</a-select-option>
            </a-select>
          </template>
        </a-table-column>
        <a-table-column title="责任人" :width="145">
          <template #default="{ record }">
            <a-select
              :value="record.assignee_id || undefined"
              size="small"
              style="width: 120px"
              allow-clear
              show-search
              option-filter-prop="label"
              placeholder="未指派"
              :disabled="isSuiteClosed"
              @change="(v: any) => updateCaseAssignee(record, v)"
            >
              <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
                {{ u.full_name || u.username }}
              </a-select-option>
            </a-select>
          </template>
        </a-table-column>
        <a-table-column title="执行时间" :width="145">
          <template #default="{ record }">
            <span class="case-time-txt">{{ formatDateTime(record.executed_at) }}</span>
          </template>
        </a-table-column>
        <a-table-column title="备注" data-index="remarks" :ellipsis="true" />
      </a-table>
    </div>

    <!-- 派发 Claude 执行弹窗 -->
    <a-modal
      v-model:open="dispatchOpen"
      title="派发 Claude 会话自动执行本轮用例"
      width="620px"
      :confirm-loading="dispatching"
      :ok-button-props="{ disabled: Boolean(dispatchPrecheck && !dispatchPrecheck.ready) }"
      ok-text="立即派发执行"
      @ok="handleDispatchClaude"
    >
      <a-spin :spinning="precheckLoading">
        <a-alert
          v-if="dispatchPrecheck && !dispatchPrecheck.ready"
          type="error"
          show-icon
          style="margin-bottom: 12px"
          :message="dispatchPrecheck.blocking_reason || '执行环境未就绪，暂不可派发'"
        />
        <a-alert
          v-else-if="dispatchPrecheck?.ready"
          type="success"
          show-icon
          style="margin-bottom: 12px"
          :message="`执行环境已就绪 · 生效权限模式：${dispatchPrecheck.effective_permission_mode} · MCP 载体：${dispatchPrecheck.mcp_carrier_mode === 'agent' ? 'novadev 子 Agent' : '主会话直连'}`"
        />

        <a-form layout="vertical">
          <a-form-item label="执行范围（精准传给 Claude，不会误跑未选中项）">
            <a-radio-group v-model:value="dispatchForm.scope">
              <a-radio value="unexecuted">全部未执行 ({{ filterCounts.not_executed }})</a-radio>
              <a-radio value="p0">仅 P0 未执行</a-radio>
              <a-radio value="failed">失败与阻塞项 ({{ filterCounts.failed }})</a-radio>
              <a-radio v-if="selectedRowKeys.length > 0" value="selected">表格已勾选 ({{ selectedRowKeys.length }})</a-radio>
            </a-radio-group>
          </a-form-item>

          <a-form-item v-if="(dispatchPrecheck?.servers || []).length > 0" label="执行宿主机">
            <a-select v-model:value="dispatchForm.server_id" placeholder="选择一台在线且已开通账号映射的执行机">
              <a-select-option
                v-for="s in dispatchPrecheck.servers"
                :key="s.id"
                :value="s.id"
                :disabled="!s.ready"
              >
                {{ s.online ? '🟢' : '🔴' }} {{ s.name }} ({{ s.host }})
                {{ s.has_user_mapping ? `· 账号 ${s.linux_username}` : '· 未开通映射' }}
              </a-select-option>
            </a-select>
          </a-form-item>

          <a-form-item label="被测地址 / 安装包路径（自动保存至本轮环境）">
            <a-input
              v-model:value="dispatchForm.target_url"
              placeholder="如 https://staging.demo.com 或 http://192.168.0.117:9096"
            />
          </a-form-item>

          <a-form-item label="测试账号 / 凭据说明（可选）">
            <a-input
              v-model:value="dispatchForm.test_account"
              placeholder="如 admin / 123456（将随环境上下文下发给 Claude）"
            />
          </a-form-item>

          <a-form-item label="锁定实体测试设备（Android/iOS 选填，自动加跨模块排他锁）">
            <a-select v-model:value="dispatchForm.device_id" allow-clear placeholder="Web/API 可留空；移动端建议选定真机">
              <a-select-option v-for="d in devices" :key="d.id" :value="d.id" :disabled="Boolean(d.lock_info?.locked)">
                {{ d.alias }} ({{ d.platform }} · {{ d.device_uid }}) {{ d.lock_info?.locked ? '[占用中]' : '' }}
              </a-select-option>
            </a-select>
          </a-form-item>

          <a-form-item label="补充执行指令（可选）">
            <a-textarea v-model:value="dispatchForm.extra_prompt" :rows="2" placeholder="例如：重点验证登录和列表加载，每条用例附 Playwright 截图或 curl 响应日志" />
          </a-form-item>
        </a-form>
      </a-spin>
    </a-modal>

    <!-- AI 4 级风险复核台抽屉 -->
    <a-drawer v-model:open="reviewDrawerOpen" title="AI 执行结果复核台（4 级风险分桶）" width="820px">
      <a-spin :spinning="reviewLoading">
        <a-alert
          type="info"
          show-icon
          style="margin-bottom: 12px"
          message="AI 写入的结果均强制待人工复核确认，未确认项不计入正式通过率；「缺证据通过」桶禁止批量盲点确认。"
        />

        <a-tabs v-model:activeKey="reviewTab" size="small">
          <a-tab-pane key="conflict" :tab="`🔴 矛盾高危 (${reviewBuckets.counts.conflict})`">
            <a-empty v-if="!reviewBuckets.buckets.conflict.length" description="无矛盾高危项" />
            <div v-for="item in reviewBuckets.buckets.conflict" :key="item.suite_case_id" class="rev-card danger">
              <div class="rev-head">
                <b>{{ item.case_number }} · {{ item.title }}</b>
                <a-tag color="red">步骤失败却标通过</a-tag>
              </div>
              <p class="rev-rem">{{ item.remarks || '无备注' }}</p>
              <a-space>
                <a-button size="small" danger @click="submitReview([item.suite_case_id], 'reject', '存在失败步骤，打回重测')">打回重测</a-button>
                <a-button size="small" @click="submitReview([item.suite_case_id], 'confirm')">核实无误后确认</a-button>
              </a-space>
            </div>
          </a-tab-pane>

          <a-tab-pane key="failed" :tab="`🟠 AI 失败/阻塞 (${reviewBuckets.counts.failed})`">
            <a-empty v-if="!reviewBuckets.buckets.failed.length" description="无 AI 失败项" />
            <div v-for="item in reviewBuckets.buckets.failed" :key="item.suite_case_id" class="rev-card">
              <div class="rev-head">
                <b>{{ item.case_number }} · {{ item.title }}</b>
                <a-tag color="orange">{{ item.execution_status }}</a-tag>
              </div>
              <p class="rev-rem">{{ item.remarks || '无备注' }}</p>
              <a-space>
                <a-button size="small" type="primary" @click="submitReview([item.suite_case_id], 'confirm')">确认该失败结果</a-button>
                <a-button size="small" danger @click="submitReview([item.suite_case_id], 'reject', 'AI 误报，打回重测')">误报打回</a-button>
              </a-space>
            </div>
          </a-tab-pane>

          <a-tab-pane key="evidence_missing" :tab="`🟡 缺证据通过 (${reviewBuckets.counts.evidence_missing})`">
            <a-empty v-if="!reviewBuckets.buckets.evidence_missing.length" description="无缺证据通过项" />
            <div v-for="item in reviewBuckets.buckets.evidence_missing" :key="item.suite_case_id" class="rev-card warn">
              <div class="rev-head">
                <b>{{ item.case_number }} · {{ item.title }}</b>
                <a-tag color="gold">未附截图/日志证据</a-tag>
              </div>
              <p class="rev-rem">{{ item.remarks || '无备注' }}</p>
              <div class="waive-row">
                <a-input v-model:value="waiveReasons[item.suite_case_id]" size="small" placeholder="豁免原因（如口头核对无误）" style="width: 240px" />
                <a-button size="small" @click="submitReview([item.suite_case_id], 'waive', waiveReasons[item.suite_case_id] || '')">单条豁免通过</a-button>
                <a-button size="small" danger @click="submitReview([item.suite_case_id], 'reject', '缺少执行证据，请补证')">打回补证</a-button>
              </div>
            </div>
          </a-tab-pane>

          <a-tab-pane key="normal" :tab="`🟢 有证据正常通过 (${reviewBuckets.counts.normal})`">
            <div v-if="reviewBuckets.buckets.normal.length > 0" style="margin-bottom: 10px">
              <a-button
                type="primary"
                size="small"
                @click="submitReview(reviewBuckets.buckets.normal.map((x: any) => x.suite_case_id), 'confirm')"
              >
                批量确认全部 {{ reviewBuckets.buckets.normal.length }} 条有证据通过项
              </a-button>
            </div>
            <a-empty v-if="!reviewBuckets.buckets.normal.length" description="无待确认正常通过项" />
            <div v-for="item in reviewBuckets.buckets.normal" :key="item.suite_case_id" class="rev-card">
              <div class="rev-head">
                <b>{{ item.case_number }} · {{ item.title }}</b>
                <a-tag color="green">已附 {{ (item.attachments || []).length }} 份证据</a-tag>
              </div>
              <p class="rev-rem">{{ item.remarks || '执行通过' }}</p>
              <a-space>
                <a-button size="small" type="primary" @click="submitReview([item.suite_case_id], 'confirm')">确认通过</a-button>
                <a-button size="small" danger @click="submitReview([item.suite_case_id], 'reject', '打回重测')">打回</a-button>
              </a-space>
            </div>
          </a-tab-pane>

          <a-tab-pane key="unrunnable" :tab="`🤖 转人工接管 (${reviewBuckets.counts.unrunnable})`">
            <a-empty v-if="!reviewBuckets.unrunnable.length" description="暂无 AI 不可执行转人工项" />
            <div v-for="item in reviewBuckets.unrunnable" :key="item.suite_case_id" class="rev-card">
              <div class="rev-head">
                <b>{{ item.case_number }} · {{ item.title }}</b>
                <a-tag color="orange">需人工执行</a-tag>
              </div>
              <p class="rev-rem">跳过原因：{{ item.ai_skip_reason }}</p>
              <a-button
                size="small"
                type="primary"
                @click="activeSuiteCaseId = item.suite_case_id; reviewDrawerOpen = false; viewMode = 'focus'"
              >
                立即在工作台接管执行
              </a-button>
            </div>
          </a-tab-pane>
        </a-tabs>
      </a-spin>
    </a-drawer>

    <!-- 派生复测轮次弹窗 -->
    <a-modal
      v-model:open="retestModalOpen"
      title="派生复测轮次（保留本轮历史快照并携带上轮结果）"
      :confirm-loading="creatingRetest"
      ok-text="生成新一轮"
      @ok="handleCreateRetestRound"
    >
      <a-form layout="vertical">
        <a-form-item label="新轮次名称（留空自动编号）">
          <a-input v-model:value="retestForm.name" placeholder="默认：<原轮次名> · 第 N+1 轮复测" />
        </a-form-item>
        <a-form-item label="带入用例范围">
          <a-radio-group v-model:value="retestForm.scope">
            <a-radio value="failed_blocked">失败 + 阻塞 + 缺陷已修待复测项（推荐快速复测）</a-radio>
            <a-radio value="not_passed">所有未通过项（含未执行/失败/阻塞）</a-radio>
            <a-radio value="all">全部用例（整轮回归）</a-radio>
          </a-radio-group>
        </a-form-item>
        <a-form-item label="本次提测构建号（可选更新）">
          <a-input v-model:value="retestForm.build_ref" placeholder="如 release/v2.6 #1032" />
        </a-form-item>
        <a-form-item label="被测地址 / 安装包（可选更新）">
          <a-input v-model:value="retestForm.target_url" placeholder="如 https://staging.demo.com" />
        </a-form-item>
        <a-form-item>
          <a-checkbox v-model:checked="retestForm.inherit_assignees">沿用原执行责任人分配</a-checkbox>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 结轮体检弹窗 -->
    <a-modal
      v-model:open="closeModalOpen"
      title="结轮前置健康体检"
      :confirm-loading="closingSuite"
      ok-text="确认结轮锁定"
      ok-type="danger"
      @ok="handleCloseSuite"
    >
      <a-spin :spinning="closeCheckLoading">
        <div v-if="closeCheckData" class="close-check-box">
          <a-descriptions bordered size="small" :column="2">
            <a-descriptions-item label="未执行用例">{{ closeCheckData.not_executed ?? 0 }} 条</a-descriptions-item>
            <a-descriptions-item label="AI 待复核">{{ closeCheckData.ai_pending_review ?? 0 }} 条</a-descriptions-item>
            <a-descriptions-item label="失败未关联缺陷">{{ closeCheckData.failed_without_defect ?? 0 }} 条</a-descriptions-item>
            <a-descriptions-item label="AI 不可执行待人工">{{ closeCheckData.unrunnable_pending ?? 0 }} 条</a-descriptions-item>
            <a-descriptions-item label="标为已废弃" :span="2">{{ (closeCheckData.deprecated_cases || []).length }} 条</a-descriptions-item>
          </a-descriptions>

          <a-alert
            v-if="!closeCheckData.can_close_cleanly"
            type="warning"
            show-icon
            style="margin-top: 12px"
            message="本轮尚有失败未提缺陷项、待人工接管项或待复核 AI 记录，确认结轮后将锁定为只读快照。"
          />

          <div v-if="(closeCheckData.deprecated_cases || []).length > 0" style="margin-top: 12px">
            <a-checkbox v-model:checked="writebackDeprecated">
              同步将本轮标记的 {{ (closeCheckData.deprecated_cases || []).length }} 条“已废弃”用例回写至用例库生命周期
            </a-checkbox>
          </div>

          <a-textarea
            v-model:value="closeNote"
            :rows="2"
            style="margin-top: 12px"
            placeholder="结轮备注（可选）"
          />
        </div>
      </a-spin>
    </a-modal>

    <!-- 公共复用组件 -->
    <CasePickerModal
      v-model:open="pickerOpen"
      :project-id="suite?.project_id"
      :target-platform="suite?.platform_type || 'web'"
      title="导入用例或回归用例集到本轮"
      @confirm="handleImportCases"
    />

    <SuiteCompareDrawer
      v-model:open="compareOpen"
      :suite-id="targetSuiteId"
      :candidate-suites="siblingRounds"
      @create-defect="(item) => openDefectModalForCase({ id: item.suite_case_id, case_id: item.case_id, snap_case_number: item.case_number, snap_title: item.title })"
    />

    <DefectQuickCreateModal
      v-model:open="defectModalOpen"
      :projects="projects"
      :modules="defectModules"
      :severities="defectSeverities"
      :states="defectStates"
      :users="users"
      :default-project-id="suite?.project_id"
      :default-context="defectDefaultCtx"
      :initial-links="defectInitialLinks"
      :get-project-versions="loadProjectVersions"
      @created="onDefectCreated"
    />
  </div>
</template>

<style scoped>
.focus-workbench {
  flex: 1;
  min-height: 0;
  height: 100%;
  padding: 16px 20px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  overflow: hidden;
}
.wb-topbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}
.wb-title-area {
  display: flex;
  align-items: center;
  gap: 8px;
}
.wb-title {
  margin: 0;
  font-size: 18px;
}
.wb-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.stats-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  font-size: 13px;
  padding: 8px 14px;
  border-radius: 8px;
  background: rgba(140, 149, 159, 0.08);
}
.st-pass { color: #52c41a; }
.st-ai { color: #b37feb; }
.st-fail { color: #ff4d4f; }
.st-block { color: #faad14; }

.split-body {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: 330px 1fr;
  gap: 14px;
}
.queue-pane {
  border: 1px solid rgba(140, 149, 159, 0.25);
  border-radius: 10px;
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow: hidden;
}
.queue-controls {
  padding: 10px;
  border-bottom: 1px solid rgba(140, 149, 159, 0.2);
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.quick-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.q-pill {
  cursor: pointer;
  margin: 0;
}
.queue-list {
  flex: 1;
  overflow-y: auto;
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.queue-item {
  padding: 10px;
  border-radius: 8px;
  border: 1px solid rgba(140, 149, 159, 0.18);
  cursor: pointer;
  transition: all 0.15s;
}
.queue-item:hover {
  border-color: #1677ff;
}
.queue-item.active {
  border-color: #1677ff;
  background: rgba(22, 119, 255, 0.12);
}
.qi-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 4px;
}
.qi-num {
  font-size: 12px;
  font-family: monospace;
  opacity: 0.75;
}
.qi-title {
  font-weight: 500;
  font-size: 13.5px;
  margin-bottom: 6px;
}
.qi-badges {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.qi-meta {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-top: 6px;
  font-size: 11.5px;
  opacity: 0.65;
}
.case-assignee-inline {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  opacity: 0.85;
}
.case-time-txt {
  font-size: 12px;
  opacity: 0.72;
}

.detail-pane {
  border: 1px solid rgba(140, 149, 159, 0.25);
  border-radius: 10px;
  padding: 16px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.case-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
}
.case-meta-line {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 6px;
}
.case-title {
  margin: 0;
  font-size: 17px;
}
.case-head-btns {
  display: flex;
  gap: 6px;
  flex-shrink: 0;
}
.block-box {
  padding: 12px;
  border-radius: 8px;
  background: rgba(140, 149, 159, 0.06);
  border: 1px solid rgba(140, 149, 159, 0.18);
}
.block-label {
  font-weight: 600;
  font-size: 13px;
  margin-bottom: 8px;
}
.block-label-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
  font-weight: 600;
  font-size: 13px;
}
.steps-table {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.step-row {
  display: grid;
  grid-template-columns: 36px 1fr 78px;
  gap: 10px;
  padding: 10px;
  border-radius: 8px;
  background: rgba(0, 0, 0, 0.12);
  align-items: start;
}
.step-no {
  font-weight: 700;
  opacity: 0.7;
}
.step-act {
  font-weight: 500;
}
.step-exp {
  font-size: 12.5px;
  opacity: 0.78;
  margin-top: 2px;
}
.step-toggle {
  display: flex;
  gap: 4px;
}
.att-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 8px;
  align-items: center;
}
.att-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 10px;
  border-radius: 6px;
  background: rgba(22, 119, 255, 0.12);
  font-size: 12px;
}
.att-del {
  cursor: pointer;
  color: #ff4d4f;
}
.uploading-txt {
  font-size: 12px;
  color: #4096ff;
}
.linked-defects {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.defect-pill {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 10px;
  border-radius: 6px;
  border: 1px solid rgba(140, 149, 159, 0.2);
  cursor: pointer;
}
.defect-pill:hover {
  border-color: #1677ff;
}
.exec-footer-bar {
  margin-top: auto;
  padding-top: 12px;
  border-top: 1px solid rgba(140, 149, 159, 0.22);
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}
.shortcut-btns {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.hotkey-hint {
  font-size: 12px;
  opacity: 0.65;
}
.table-mode-wrap {
  flex: 1;
  overflow-y: auto;
}
.bulk-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
  padding: 8px 12px;
  border-radius: 8px;
  background: rgba(22, 119, 255, 0.1);
}
.rev-card {
  padding: 12px;
  border-radius: 8px;
  border: 1px solid rgba(140, 149, 159, 0.25);
  margin-bottom: 10px;
}
.rev-card.danger {
  border-color: rgba(255, 77, 79, 0.5);
  background: rgba(255, 77, 79, 0.06);
}
.rev-card.warn {
  border-color: rgba(250, 173, 20, 0.5);
  background: rgba(250, 173, 20, 0.06);
}
.rev-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 6px;
}
.rev-rem {
  margin: 0 0 8px;
  font-size: 12.5px;
  opacity: 0.8;
}
.waive-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}
.html-content :deep(img) {
  max-width: 100%;
  border-radius: 6px;
}
</style>
