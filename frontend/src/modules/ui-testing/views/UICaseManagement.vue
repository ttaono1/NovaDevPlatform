<!--
  自动化用例管理（原"UI 场景管理"/"测试套件"）

  以前维护一个用例要跨两层弹层：UIScenarios.vue 表格里点"编辑步骤"开一个 900px 抽屉
  （UIStepEditor.vue），改完关掉才能看用例本身信息、点执行、切到"执行记录"看结果——
  维护/执行/调试分散在不同弹层里，来回切换成本高。

  改成单页面主从布局：顶部项目下拉 + 新建按钮，左侧快速浏览用例列表（含最近执行状态），
  右侧同一屏完成用例基本信息编辑 + 执行 + 调试模式开关 + 步骤表格编辑（内嵌
  UIStepTable.vue，不再是抽屉）。布局骨架参照 views/api-test/ApiProjectManager.vue 的
  sider+content 模式，项目筛选按用户要求做成顶部下拉（不是 ApiProjectManager.vue 那种
  左侧菜单式）。
-->
<script setup lang="ts">
import { ref, computed, onMounted, onUnmounted, watch } from 'vue'
import { useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  AppstoreOutlined, PlusOutlined, DeleteOutlined, PlayCircleOutlined, StopOutlined,
  ReloadOutlined, SearchOutlined, RobotOutlined, ThunderboltOutlined,
  CheckCircleOutlined, CloseCircleOutlined, ClockCircleOutlined, LoadingOutlined,
  SettingOutlined, InfoCircleOutlined, CopyOutlined,
} from '@ant-design/icons-vue'
import { uiScenarioApi, settingsApi, uiModelFamilyRuleApi, uiDeviceApi, uiAgentApi } from '@/api'
import { executionDrillApi } from '@/modules/api-testing/api/apiTestApi'
import { designFrameApi } from '@/modules/ui-testing/api/uiComparisonApi'
import { useProjectStore } from '@/stores/project'
import dayjs from 'dayjs'
import UIStepTable from './UIStepTable.vue'

interface Scenario {
  id: string
  name: string
  description?: string
  project_id?: string
  platform?: string
  device_requirement?: { debug_visible?: boolean; auto_grant_permissions?: string[]; device_id?: string; agent_id?: string } | null
  app_launch_policy?: { reset_mode?: 'no_reset' | 'full_reset'; app_install_url?: string } | null
  created_at: string
  updated_at: string
}

const platformOptions = [
  { label: 'Web', value: 'web' },
  { label: 'Android', value: 'android' },
  { label: 'iOS', value: 'ios' },
]

const appLaunchResetModeOptions = [
  { label: '不重置(保留登录态)', value: 'no_reset' },
  { label: '完全重置(每次清空 App 数据)', value: 'full_reset' },
]

const router = useRouter()
const projectStore = useProjectStore()
const selectedProjectId = ref<string | undefined>(projectStore.currentProjectId)

// ============ 用例列表（左侧）============
const loading = ref(false)
const scenarios = ref<Scenario[]>([])
const searchText = ref('')
const selectedScenarioId = ref<string | null>(null)
const executingIds = ref<Set<string>>(new Set())
const copyingIds = ref<Set<string>>(new Set())
// scenario_id -> 最近一次执行摘要，来自 /executions/list 一次性批量拉取，不逐条用例单独查
const recentExecutions = ref<Record<string, any>>({})

const filteredScenarios = computed(() => {
  if (!searchText.value.trim()) return scenarios.value
  const q = searchText.value.trim().toLowerCase()
  return scenarios.value.filter(s => s.name.toLowerCase().includes(q))
})

// ============ 预选设备（移动端场景可以指定在哪台已登记设备上执行，不指定则按平台自动分配）============
const devices = ref<any[]>([])
async function loadDevices() {
  try {
    devices.value = await uiDeviceApi.list()
  } catch {
    // 加载失败不影响用例维护主流程，静默即可，下拉框会是空的
  }
}
const deviceOptionsForSelectedScenario = computed(() => {
  const platform = selectedScenario.value?.platform
  if (!platform || platform === 'web') return []
  // 设备本身在「设备管理」页登记时就填了 name（比如"测试机-Pixel7"），不像 Agent
  // 那样需要额外的 alias 兜底——这里直接用 name 展示即可
  return devices.value
    .filter(d => d.platform === platform)
    .map(d => ({
      label: `${d.name}${d.is_enabled ? '' : '（已禁用）'}`,
      value: d.id,
      disabled: !d.is_enabled,
    }))
})

// ============ 预选 Agent（Web 场景可以指定用哪台在线 Worker 执行，不指定则按能力
// 自动分配；勾了调试模式后，没有 has_display 能力的 Agent 会显示为不可选——见
// backend/app/modules/ui_automation/runner.py::execute() 的 pinned_agent_id 分支，
// has_display 由 ui-worker 自动探测上报，不需要人工配置）============
const agents = ref<any[]>([])
async function loadAgents() {
  try {
    agents.value = await uiAgentApi.listOnline()
  } catch {
    // 加载失败不影响用例维护主流程，静默即可，下拉框会是空的
  }
}
const agentOptionsForSelectedScenario = computed(() => {
  const platform = selectedScenario.value?.platform || 'web'
  if (platform !== 'web') return []
  const debugVisible = !!selectedScenario.value?.device_requirement?.debug_visible
  return agents.value.map(a => {
    const hasDisplay = (a.capabilities || []).includes('has_display')
    const disabled = debugVisible && !hasDisplay
    return {
      label: `${a.name}${disabled ? '（不支持调试模式）' : ''}`,
      value: a.agent_id,
      disabled,
    }
  })
})

const selectedScenario = computed(() => scenarios.value.find(s => s.id === selectedScenarioId.value) || null)

async function loadScenarios() {
  loading.value = true
  try {
    const params: any = { category: 'ui' }
    if (selectedProjectId.value) params.project_id = selectedProjectId.value
    scenarios.value = await uiScenarioApi.list(params)

    if (scenarios.value.length && !scenarios.value.some(s => s.id === selectedScenarioId.value)) {
      selectedScenarioId.value = scenarios.value[0].id
    } else if (!scenarios.value.length) {
      selectedScenarioId.value = null
    }

    loadRecentExecutions()
  } catch {
    message.error('加载用例列表失败')
  } finally {
    loading.value = false
  }
}

async function loadRecentExecutions() {
  try {
    // 按项目筛选后的用例数量一般不大（几十条量级），一次性拉最近 100 条执行记录
    // 分组取每个用例最新一条，比逐条用例单独查询省请求数
    const res: any = await executionDrillApi.list({ category: 'ui', limit: 100 })
    const items: any[] = res.items || []
    const map: Record<string, any> = {}
    for (const item of items) {
      if (item.scenario_id && !map[item.scenario_id]) map[item.scenario_id] = item
    }
    recentExecutions.value = map
  } catch {
    // 最近执行状态加载失败不影响用例维护主流程，静默即可
  }
}

// ============ 当前默认 UI 自动化模型（提示 + 快捷入口，不在本页重做模型管理）============
// Midscene 是视觉驱动，执行时用的模型必须支持多模态（能读图），不是随便哪个模型都行——
// 这里只做"当前用的是哪个、点了去哪改"，多模态校验/筛选这类更细的能力交给
// 「AI 模型配置」页自己做，这里不重复
const defaultUiModel = ref<{ name: string; provider: string; model: string } | null>(null)
async function loadDefaultUiModel() {
  try {
    const models: any[] = await settingsApi.listAiModels()
    defaultUiModel.value = models.find((m: any) => m.is_default_ui_automation) || null
  } catch {
    // 加载失败不影响用例维护主流程，静默即可，顶部提示位置就是空的
  }
}
function goToAiModelSettings() {
  router.push({ name: 'SettingsAI' })
}

// ============ 模型家族匹配规则（模型名 -> MIDSCENE_MODEL_FAMILY）============
// 选了哪个模型只是个字符串，Midscene 视觉定位还需要知道这个模型属于哪个"家族"
// 才能正确解析返回的坐标格式——这个映射关系不写死在代码/前端下拉里（每加一个新
// 模型都要改代码），做成用户能自己维护的规则表，页面上直接增删改，见后端
// app/modules/ui_automation/models.py::UIModelFamilyRule 的说明
const familyRuleModalVisible = ref(false)
const familyRules = ref<any[]>([])
const familyRuleLoading = ref(false)
const familyRuleSaving = ref(false)

async function loadFamilyRules() {
  familyRuleLoading.value = true
  try {
    familyRules.value = await uiModelFamilyRuleApi.list()
  } catch {
    message.error('加载模型家族匹配规则失败')
  } finally {
    familyRuleLoading.value = false
  }
}

function openFamilyRuleModal() {
  familyRuleModalVisible.value = true
  loadFamilyRules()
}

function addFamilyRuleRow() {
  familyRules.value.push({ id: null, keyword: '', model_family: '', order_index: familyRules.value.length * 10 })
}

async function saveFamilyRule(rule: any) {
  if (!rule.keyword?.trim() || !rule.model_family?.trim()) {
    message.warning('关键字和 family 值都不能为空')
    return
  }
  familyRuleSaving.value = true
  try {
    const payload = { keyword: rule.keyword.trim(), model_family: rule.model_family.trim(), order_index: rule.order_index ?? 0 }
    if (rule.id) {
      await uiModelFamilyRuleApi.update(rule.id, payload)
    } else {
      const created: any = await uiModelFamilyRuleApi.create(payload)
      rule.id = created.id
    }
    message.success('已保存')
  } catch (e: any) {
    message.error('保存失败: ' + (e?.response?.data?.detail || e?.message || ''))
  } finally {
    familyRuleSaving.value = false
  }
}

async function deleteFamilyRule(rule: any, index: number) {
  if (!rule.id) {
    familyRules.value.splice(index, 1)
    return
  }
  try {
    await uiModelFamilyRuleApi.delete(rule.id)
    familyRules.value.splice(index, 1)
    message.success('已删除')
  } catch {
    message.error('删除失败')
  }
}

const statusConfig: Record<string, { color: string; text: string; icon: any }> = {
  passed: { color: '#52c41a', text: '通过', icon: CheckCircleOutlined },
  failed: { color: '#ff4d4f', text: '失败', icon: CloseCircleOutlined },
  error: { color: '#ff4d4f', text: '错误', icon: CloseCircleOutlined },
  running: { color: '#1890ff', text: '执行中', icon: LoadingOutlined },
  pending: { color: '#faad14', text: '等待中', icon: ClockCircleOutlined },
}
function getStatusConfig(status: string | undefined) {
  if (!status) return null
  return statusConfig[status] || { color: '#8c8c8c', text: status, icon: ClockCircleOutlined }
}

watch(selectedProjectId, () => {
  const project = projectStore.projects.find(p => p.id === selectedProjectId.value)
  projectStore.setCurrentProject(project || null)
  selectedScenarioId.value = null
  loadScenarios()
})

onMounted(async () => {
  if (!projectStore.projects.length) await projectStore.fetchProjects()
  loadDefaultUiModel()
  loadDevices()
  loadAgents()
  await loadScenarios()
})

onUnmounted(stopExecutionPoll)

function selectScenario(s: Scenario) {
  selectedScenarioId.value = s.id
}

async function handleCreate() {
  try {
    const created: any = await uiScenarioApi.create({
      name: '未命名用例',
      description: '',
      platform: 'web',
      category: 'ui',
      project_id: selectedProjectId.value,
    })
    message.success('用例已创建，可以直接在右侧编排步骤了')
    await loadScenarios()
    selectedScenarioId.value = created.id
  } catch (e: any) {
    message.error('创建失败: ' + (e?.response?.data?.detail || e?.message || ''))
  }
}

async function handleCopy(s: Scenario) {
  if (copyingIds.value.has(s.id)) return
  copyingIds.value.add(s.id)
  try {
    const created: any = await uiScenarioApi.copy(s.id)
    message.success(`已复制为「${created.name}」`)
    await loadScenarios()
    selectedScenarioId.value = created.id
  } catch (e: any) {
    message.error('复制失败: ' + (e?.response?.data?.detail || e?.message || ''))
  } finally {
    copyingIds.value.delete(s.id)
  }
}

function handleDelete(s: Scenario) {
  Modal.confirm({
    title: '删除用例',
    content: `确定删除用例「${s.name}」？步骤会一并删除，不可恢复。`,
    okType: 'danger',
    async onOk() {
      try {
        await uiScenarioApi.delete(s.id)
        message.success('已删除')
        if (selectedScenarioId.value === s.id) selectedScenarioId.value = null
        await loadScenarios()
      } catch {
        message.error('删除失败')
      }
    },
  })
}

// ============ 右侧头部：用例基本信息内联编辑（失焦/切换即保存，不用弹窗）============
async function patchSelectedScenario(patch: Record<string, any>) {
  if (!selectedScenario.value) return
  try {
    await uiScenarioApi.update(selectedScenario.value.id, patch)
    Object.assign(selectedScenario.value, patch)
  } catch (e: any) {
    message.error('保存失败: ' + (e?.response?.data?.detail || e?.message || ''))
  }
}

function handleNameBlur() {
  if (selectedScenario.value) patchSelectedScenario({ name: selectedScenario.value.name })
}
function handleDescriptionBlur() {
  if (selectedScenario.value) patchSelectedScenario({ description: selectedScenario.value.description })
}
function handlePlatformChange(val: string) {
  patchSelectedScenario({ platform: val })
}
async function handleProjectChange(val: string | undefined) {
  // 改到当前顶部筛选之外的项目后，这条用例理论上不该再出现在当前列表里——
  // 但不强制把它从 scenarios 里摘掉打断编辑，等下次筛选变化/手动刷新自然生效即可
  await patchSelectedScenario({ project_id: val || null })
}
function handleDebugVisibleChange(e: any) {
  // device_requirement 现在同时装 debug_visible 和 auto_grant_permissions（二期移动端
  // 权限预授权列表），改其中一个字段要合并不能整个覆盖，不然会把另一个字段冲掉
  const current = selectedScenario.value?.device_requirement || {}
  const next = { ...current, debug_visible: e.target.checked || undefined }
  patchSelectedScenario({ device_requirement: Object.values(next).some(v => v) ? next : null })
}
function handleAutoGrantPermissionsChange(permissions: string[]) {
  const current = selectedScenario.value?.device_requirement || {}
  const next = { ...current, auto_grant_permissions: permissions.length ? permissions : undefined }
  patchSelectedScenario({ device_requirement: Object.values(next).some(v => v) ? next : null })
}
// ============ 打开调试页面（手动开一个可见浏览器窗口，不是场景步骤，不落库）============
const debugUrl = ref('')
const openingDebugPage = ref(false)

async function handleOpenDebugPage(s: Scenario) {
  if (!debugUrl.value.trim()) { message.warning('先填一下要打开的调试页面 URL'); return }
  openingDebugPage.value = true
  try {
    // 打开调试页面用的是 debug_visible=true 的会话；场景本身保存的 device_requirement
    // 如果还不是 true，下次点"执行"会因为 debug_visible 不一致导致 Worker 把这个会话
    // 关掉重开，所以这里要顺带把它持久化成 true，跟"调试模式"勾选框保持一致
    if (!s.device_requirement?.debug_visible) {
      await patchSelectedScenario({ device_requirement: { ...s.device_requirement, debug_visible: true } })
    }
    await uiScenarioApi.openDebugPage(s.id, debugUrl.value.trim(), s.device_requirement?.agent_id)
    message.success('调试页面已打开，去 Worker 所在机器上查看浏览器窗口')
  } catch (e: any) {
    message.error('打开调试页面失败: ' + (e?.response?.data?.detail || e?.message || ''))
  } finally {
    openingDebugPage.value = false
  }
}

const savingStorageState = ref(false)
async function handleSaveStorageState(s: Scenario) {
  savingStorageState.value = true
  try {
    const res = await uiScenarioApi.saveStorageState(s.id)
    if (res?.success !== false) {
      message.success('当前调试浏览器的登录凭证 (Cookie/Token) 已成功保存为 storage_state.json！下次打开页面免登录')
    } else {
      message.error('保存登录态失败: ' + (res?.message || ''))
    }
  } catch (e: any) {
    message.error('保存登录态失败: ' + (e?.message || ''))
  } finally {
    savingStorageState.value = false
  }
}

function handleDeviceIdChange(deviceId: string | undefined) {
  // 预选一台具体设备后，执行会严格定向到这台设备归属的 Agent，不再走负载均衡自动分配
  // （见 backend/app/modules/ui_automation/runner.py::execute() 的 pinned_device_id 分支）
  const current = selectedScenario.value?.device_requirement || {}
  const next = { ...current, device_id: deviceId || undefined }
  patchSelectedScenario({ device_requirement: Object.values(next).some(v => v) ? next : null })
}
function handleAgentIdChange(agentId: string | undefined) {
  // Web 场景预选一台具体 Agent 后，执行/打开调试页面会严格定向到这台 Agent，不再走
  // 负载均衡自动分配（见 runner.py::execute() 的 pinned_agent_id 分支）
  const current = selectedScenario.value?.device_requirement || {}
  const next = { ...current, agent_id: agentId || undefined }
  patchSelectedScenario({ device_requirement: Object.values(next).some(v => v) ? next : null })
}
function handleResetModeChange(val: string) {
  patchSelectedScenario({ app_launch_policy: { ...selectedScenario.value?.app_launch_policy, reset_mode: val } })
}
function handleAppInstallUrlBlur() {
  if (!selectedScenario.value) return
  patchSelectedScenario({
    app_launch_policy: {
      ...selectedScenario.value.app_launch_policy,
      app_install_url: selectedScenario.value.app_launch_policy?.app_install_url || undefined,
    },
  })
}

// ============ 执行结果（内嵌在右侧面板展示，不跳转页面——调试时来回跳页面/丢上下文
// 体验很差，执行完直接在原地看结果，包括 token 消耗）============
const rightTab = ref<'steps' | 'result'>('steps')
const resultLoading = ref(false)
const latestExecution = ref<any>(null)
const executionSteps = ref<any[]>([])

// 汇总这次执行各步骤的 token 消耗——数据来自 ui-worker 用 Midscene 官方"_unstable"
// 的 agent._unstableLogContent() API 读出来的，字段结构官方自己都说未来可能变，
// 读不到就是 null，不是 0，界面上要区分"没有数据"和"确实消耗为 0"
const totalTokenUsage = computed(() => {
  let total = 0
  let found = false
  for (const step of executionSteps.value) {
    const t = step.response_data?.token_usage?.total_tokens
    if (typeof t === 'number') {
      total += t
      found = true
    }
  }
  return found ? total : null
})

async function loadExecutionResult(scenarioId: string) {
  resultLoading.value = true
  latestExecution.value = null
  executionSteps.value = []
  try {
    const res: any = await executionDrillApi.list({ scenario_id: scenarioId, limit: 1 })
    const execution = (res.items || [])[0]
    if (!execution) return
    latestExecution.value = execution
    // 一期 UI 场景是单场景直接执行、非数据驱动，正常只有 1 个 scenario + 1 个
    // iteration，直接拍平取第一个即可，不用做多级树形下钻 UI
    const scenarios: any[] = await executionDrillApi.getScenarios(execution.id) as any
    if (!scenarios.length) return
    const iterations: any[] = await executionDrillApi.getIterations(execution.id, scenarios[0].id) as any
    if (!iterations.length) return
    executionSteps.value = await executionDrillApi.getSteps(execution.id, iterations[0].id) as any
  } catch {
    // 静默，界面上 a-empty 自然展示"暂无执行记录"
  } finally {
    resultLoading.value = false
  }
}

function uiArtifactUrl(relativePath: string): string {
  const token = localStorage.getItem('token')
  const base = `/api/v1/ui-automation/artifacts/${relativePath}`
  return token ? `${base}?token=${encodeURIComponent(token)}` : base
}

// 设计稿参考图直接复用"UI 比对"独立模块已有的 designFrameApi.referenceImageUrl()
// （同一套 ?token= 鉴权方式），不重复实现一遍 token 拼接逻辑
const designReferenceUrl = designFrameApi.referenceImageUrl

const getDesignFrameId = (step: any) => {
  if (!step) return null
  return (
    step.request_data?.design_frame_id ||
    step.response_data?.design_comparison?.design_frame_id ||
    step.step_config?.design_frame_id ||
    step.design_frame_id ||
    null
  )
}

watch([selectedScenarioId, rightTab], ([scenarioId, tab]) => {
  if (scenarioId && tab === 'result') loadExecutionResult(scenarioId)
})

// ============ 执行 ============
let pollTimer: any = null
function stopExecutionPoll() {
  if (pollTimer) { clearInterval(pollTimer); pollTimer = null }
}

async function handleExecute(s: Scenario) {
  if (executingIds.value.has(s.id)) return
  executingIds.value.add(s.id)
  try {
    await uiScenarioApi.execute(s.id)
    message.success(`用例「${s.name}」执行已提交`)

    // 切到"执行结果"页签，原地看结果，不跳走；UI 步骤靠 AI 视觉执行，没有实时推送，
    // 这里做轮询。之前这里最多轮询 10 次(30 秒)就自动停——单个 ui_action 步骤
    // 本身就可能跑到 120 秒(见 UIStepTable.vue::handleSaveAll 的 timeout_seconds
    // 说明)，一个场景有好几步的话轻松超过 30 秒，轮询提前停掉导致页面看起来"卡在
    // 执行中"，其实只是不再刷新了、不是真的卡死。放宽到每 3 秒一次、最多 200 次
    // (10 分钟)，覆盖多步骤场景的现实执行时长；到点了还没结束就先停，用户可以
    // 手动点"刷新"继续看
    if (selectedScenarioId.value === s.id) rightTab.value = 'result'
    stopExecutionPoll()
    let attempts = 0
    pollTimer = setInterval(async () => {
      attempts++
      // 终止条件必须查这次执行的 s.id 本身的状态，不能只在"当前选中的场景恰好还是
      // s"时才查——之前这里跟 loadExecutionResult(s.id) 共用同一个判断条件，用户如果
      // 点的是列表里非当前选中行的"执行"按钮（或者轮询过程中切换了选中项），
      // latestExecution 就永远不会为这次执行更新，终止条件永远达不成，轮询会空转到
      // 200 次(10分钟)才停——页面看起来"一直在刷新、跑完了也不停"，其实是没查对场景
      let status: string | undefined
      if (selectedScenarioId.value === s.id) {
        await loadExecutionResult(s.id)
        status = latestExecution.value?.status
      } else {
        try {
          const res: any = await executionDrillApi.list({ scenario_id: s.id, limit: 1 })
          status = (res.items || [])[0]?.status
        } catch {
          // 查询失败不影响轮询本身，等下一个 3 秒 tick 再试
        }
      }
      loadRecentExecutions()
      const terminal = ['passed', 'failed', 'error', 'cancelled', 'timeout']
      if ((status && terminal.includes(status)) || attempts >= 200) {
        stopExecutionPoll()
      }
    }, 3000)
  } catch (e: any) {
    message.error('执行失败: ' + (e?.response?.data?.detail || e?.message || ''))
  } finally {
    setTimeout(() => executingIds.value.delete(s.id), 1500)
  }
}

async function handleStopExecution(s: Scenario) {
  try {
    await uiScenarioApi.stopExecution(s.id)
    message.warning(`已发送停止信号，用例「${s.name}」停止执行`)
  } catch (e: any) {
    message.error('停止执行失败: ' + (e?.response?.data?.detail || e?.message || ''))
  } finally {
    stopExecutionPoll()
    executingIds.value.delete(s.id)
    if (selectedScenarioId.value === s.id) {
      await loadExecutionResult(s.id)
    }
    await loadRecentExecutions()
  }
}

function stepTableSaved() {
  // 步骤保存完之后左侧列表暂时不需要联动刷新（步骤数没在左侧列表展示），
  // 预留这个回调是为了以后要展示步骤数时不用改调用方
}
</script>

<template>
  <div class="case-management">
    <!-- 顶部工具栏 -->
    <div class="top-bar">
      <div class="top-bar-left">
        <AppstoreOutlined class="header-icon" />
        <h2>自动化用例管理</h2>
      </div>
      <div class="top-bar-right">
        <a-tooltip title="Midscene 视觉引擎依赖多模态（识图定位）模型。推荐 Qwen3.6-35B-A3B / Qwen2.5-VL / GLM-4V / 豆包视觉，点击切换默认模型">
          <a-tag class="model-tag" @click="goToAiModelSettings">
            <RobotOutlined />
            {{ defaultUiModel ? `${defaultUiModel.name}` : '未配置默认 UI 自动化模型' }}
          </a-tag>
        </a-tooltip>
        <a-tooltip title="维护「模型名 → MIDSCENE_MODEL_FAMILY」匹配规则，换模型不用改代码">
          <a-button size="small" @click="openFamilyRuleModal"><SettingOutlined /> 家族匹配规则</a-button>
        </a-tooltip>
        <span class="project-label">项目</span>
        <a-select
          v-model:value="selectedProjectId"
          style="width: 220px"
          placeholder="全部项目"
          allow-clear
          show-search
          :filter-option="(input: string, option: any) => option.label.toLowerCase().includes(input.toLowerCase())"
          :options="projectStore.projects.map((p: any) => ({ label: p.name, value: p.id }))"
        />
        <a-button type="primary" @click="handleCreate"><PlusOutlined /> 新建用例</a-button>
      </div>
    </div>

    <div class="body">
      <!-- 左侧：用例列表 -->
      <div class="sider">
        <div class="sider-toolbar">
          <a-input v-model:value="searchText" placeholder="搜索用例名称" allow-clear>
            <template #prefix><SearchOutlined style="color: rgba(255,255,255,0.3)" /></template>
          </a-input>
          <a-button size="small" :loading="loading" @click="loadScenarios"><ReloadOutlined /></a-button>
        </div>

        <a-spin :spinning="loading">
          <a-empty v-if="!filteredScenarios.length && !loading" description="暂无用例" style="margin-top: 40px" />
          <div v-else class="scenario-list">
            <div
              v-for="s in filteredScenarios"
              :key="s.id"
              class="scenario-item"
              :class="{ active: s.id === selectedScenarioId }"
              @click="selectScenario(s)"
            >
              <div class="scenario-item-main">
                <div class="scenario-name">{{ s.name }}</div>
                <div class="scenario-meta">
                  <a-tag size="small">{{ s.platform || 'web' }}</a-tag>
                  <template v-if="getStatusConfig(recentExecutions[s.id]?.status)">
                    <component
                      :is="getStatusConfig(recentExecutions[s.id]?.status)!.icon"
                      :style="{ color: getStatusConfig(recentExecutions[s.id]?.status)!.color, fontSize: '12px' }"
                    />
                    <span class="meta-text" :style="{ color: getStatusConfig(recentExecutions[s.id]?.status)!.color }">
                      {{ getStatusConfig(recentExecutions[s.id]?.status)!.text }}
                    </span>
                  </template>
                  <span v-else class="meta-text">未执行过</span>
                </div>
              </div>
              <div class="scenario-item-actions">
                <a
                  v-if="executingIds.has(s.id) || recentExecutions[s.id]?.status === 'running' || recentExecutions[s.id]?.status === 'pending'"
                  class="danger"
                  @click.stop="handleStopExecution(s)"
                  title="停止执行"
                >
                  <StopOutlined />
                </a>
                <a
                  v-else
                  @click.stop="handleExecute(s)"
                  title="执行"
                >
                  <PlayCircleOutlined />
                </a>
                <a @click.stop="handleCopy(s)" title="复制用例">
                  <LoadingOutlined v-if="copyingIds.has(s.id)" spin />
                  <CopyOutlined v-else />
                </a>
                <a class="danger" @click.stop="handleDelete(s)" title="删除"><DeleteOutlined /></a>
              </div>
            </div>
          </div>
        </a-spin>
      </div>

      <!-- 右侧：选中用例的详情 + 步骤编辑 -->
      <div class="main">
        <a-empty
          v-if="!selectedScenario"
          description="从左侧选择一个用例，或点「新建用例」开始"
          style="margin-top: 80px"
        />
        <template v-else>
          <div class="case-header">
            <a-input
              v-model:value="selectedScenario.name"
              class="case-name-input"
              placeholder="用例名称"
              @blur="handleNameBlur"
            />
            <div class="case-header-controls">
              <a-select
                :value="selectedScenario.project_id"
                placeholder="未关联项目"
                allow-clear
                show-search
                size="small"
                style="width: 160px"
                :filter-option="(input: string, option: any) => option.label.toLowerCase().includes(input.toLowerCase())"
                :options="projectStore.projects.map((p: any) => ({ label: p.name, value: p.id }))"
                @change="handleProjectChange"
              />
              <a-select
                :value="selectedScenario.platform || 'web'"
                :options="platformOptions"
                size="small"
                style="width: 100px"
                @change="handlePlatformChange"
              />
              <a-checkbox
                v-if="(selectedScenario.platform || 'web') === 'web'"
                :checked="!!selectedScenario.device_requirement?.debug_visible"
                @change="handleDebugVisibleChange"
              >
                调试模式
              </a-checkbox>
              <a-tooltip
                v-if="(selectedScenario.platform || 'web') === 'web'"
                title="预选一台在线 Agent 执行/打开调试页面，不选则按能力自动分配；勾了调试模式后，不支持有头浏览器（无显示环境）的 Agent 会置灰"
              >
                <a-select
                  :value="selectedScenario.device_requirement?.agent_id"
                  :options="agentOptionsForSelectedScenario"
                  placeholder="自动分配 Agent"
                  allow-clear
                  size="small"
                  style="width: 160px"
                  @change="handleAgentIdChange"
                />
              </a-tooltip>
              <template v-if="(selectedScenario.platform || 'web') === 'web'">
                <a-input
                  v-model:value="debugUrl"
                  placeholder="调试页面 URL"
                  size="small"
                  style="width: 220px; font-family: monospace"
                />
                <a-tooltip title="手动打开一个可见浏览器窗口并导航到上面填的 URL——不是场景步骤，跑一次场景/再打开一次调试页面都会复用这同一个窗口，不会重新开关">
                  <a-button
                    size="small"
                    :loading="openingDebugPage"
                    @click="handleOpenDebugPage(selectedScenario)"
                  >打开调试页面</a-button>
                </a-tooltip>
                <a-tooltip title="手动在调试浏览器里登录成功后，点击此按钮将当前浏览器的 Cookie 与 LocalStorage 保存为免登录凭证">
                  <a-button
                    size="small"
                    :loading="savingStorageState"
                    @click="handleSaveStorageState(selectedScenario)"
                  >💾 保存登录态</a-button>
                </a-tooltip>
              </template>
              <a-button
                v-if="executingIds.has(selectedScenario.id) || latestExecution?.status === 'running' || latestExecution?.status === 'pending'"
                type="primary"
                danger
                @click="handleStopExecution(selectedScenario)"
              >
                <StopOutlined /> 停止执行
              </a-button>
              <a-button
                v-else
                type="primary"
                @click="handleExecute(selectedScenario)"
              >
                <PlayCircleOutlined /> 执行
              </a-button>
            </div>
          </div>

          <!-- App 初始化策略：只有移动端(android/ios)有意义，web 场景不显示。
          iOS 目前没有查到跟 Android runAdbShell 对等的"任意 shell 命令"能力，
          reset_mode=full_reset/app_install_url 对 iOS 暂不生效，下面给了提示 -->
          <div v-if="(selectedScenario.platform || 'web') !== 'web'" class="app-launch-policy">
            <span class="app-launch-policy-label">App 初始化策略</span>
            <a-select
              :value="selectedScenario.device_requirement?.device_id"
              :options="deviceOptionsForSelectedScenario"
              placeholder="执行设备（不选则按平台自动分配空闲设备）"
              allow-clear
              size="small"
              style="width: 220px"
              @change="handleDeviceIdChange"
            />
            <a-select
              :value="selectedScenario.app_launch_policy?.reset_mode || 'no_reset'"
              :options="appLaunchResetModeOptions"
              size="small"
              style="width: 200px"
              @change="handleResetModeChange"
            />
            <a-input
              :value="selectedScenario.app_launch_policy?.app_install_url"
              placeholder="App 安装包 URL（可选，留空用设备已装版本）"
              size="small"
              style="width: 280px; font-family: monospace"
              @update:value="(v: string) => { if (selectedScenario) selectedScenario.app_launch_policy = { ...selectedScenario.app_launch_policy, app_install_url: v } }"
              @blur="handleAppInstallUrlBlur"
            />
            <a-select
              mode="tags"
              :value="selectedScenario.device_requirement?.auto_grant_permissions || []"
              placeholder="自动授权的权限（仅 Android，如 android.permission.CAMERA）"
              size="small"
              style="min-width: 260px; flex: 1"
              @change="handleAutoGrantPermissionsChange"
            />
            <a-tooltip v-if="selectedScenario.platform === 'ios'" title="iOS 暂不支持完全重置/远程安装，仅支持启动 App；权限弹窗改用 AI 上下文提示自动处理，不需要在这里配权限列表">
              <InfoCircleOutlined style="color: #faad14" />
            </a-tooltip>
          </div>

          <a-textarea
            v-model:value="selectedScenario.description"
            class="case-description"
            placeholder="用例描述（可选）"
            :auto-size="{ minRows: 1, maxRows: 3 }"
            @blur="handleDescriptionBlur"
          />

          <div v-if="recentExecutions[selectedScenario.id]" class="case-last-run">
            最近一次执行：
            <component
              :is="getStatusConfig(recentExecutions[selectedScenario.id]?.status)?.icon"
              :style="{ color: getStatusConfig(recentExecutions[selectedScenario.id]?.status)?.color }"
            />
            <span :style="{ color: getStatusConfig(recentExecutions[selectedScenario.id]?.status)?.color }">
              {{ getStatusConfig(recentExecutions[selectedScenario.id]?.status)?.text }}
            </span>
            · {{ recentExecutions[selectedScenario.id]?.started_at ? dayjs(recentExecutions[selectedScenario.id].started_at).format('MM-DD HH:mm') : '-' }}
            · {{ recentExecutions[selectedScenario.id]?.passed_steps ?? 0 }}/{{ recentExecutions[selectedScenario.id]?.total_steps ?? 0 }} 步骤通过
          </div>

          <a-tabs v-model:activeKey="rightTab" class="right-tabs">
            <a-tab-pane key="steps" tab="步骤编排">
              <UIStepTable :scenario-id="selectedScenario.id" @saved="stepTableSaved" />
            </a-tab-pane>
            <a-tab-pane key="result">
              <template #tab><ThunderboltOutlined /> 执行结果</template>

              <div class="result-toolbar">
                <span v-if="totalTokenUsage !== null" class="token-usage">
                  Token 消耗: <strong>{{ totalTokenUsage }}</strong>
                </span>
                <div style="flex: 1"></div>
                <a-button
                  size="small"
                  :loading="resultLoading"
                  @click="selectedScenario && loadExecutionResult(selectedScenario.id)"
                >
                  <ReloadOutlined /> 刷新
                </a-button>
              </div>

              <a-spin :spinning="resultLoading">
                <a-empty v-if="!latestExecution && !resultLoading" description="暂无执行记录，点上面「执行」跑一次" />
                <template v-else-if="latestExecution">
                  <div class="result-summary">
                    <component
                      :is="getStatusConfig(latestExecution.status)?.icon"
                      :style="{ color: getStatusConfig(latestExecution.status)?.color }"
                    />
                    <span :style="{ color: getStatusConfig(latestExecution.status)?.color }">
                      {{ getStatusConfig(latestExecution.status)?.text }}
                    </span>
                    · {{ latestExecution.started_at ? dayjs(latestExecution.started_at).format('MM-DD HH:mm:ss') : '-' }}
                    · 耗时 {{ latestExecution.duration_ms ? (latestExecution.duration_ms / 1000).toFixed(1) + 's' : '-' }}
                  </div>

                  <a-timeline style="margin-top: 16px">
                    <a-timeline-item
                      v-for="step in executionSteps"
                      :key="step.id"
                      :color="step.status === 'passed' ? 'green' : step.status === 'failed' || step.status === 'error' ? 'red' : 'blue'"
                    >
                      <div class="step-item">
                        <a-tag color="blue" size="small">{{ step.step_type }}</a-tag>
                        <span class="step-name">{{ step.step_name }}</span>
                        <span v-if="typeof step.response_data?.token_usage?.total_tokens === 'number'" class="step-token">
                          {{ step.response_data.token_usage.total_tokens }} tokens
                        </span>
                      </div>
                      <div v-if="step.request_data?.instruction" class="step-detail">
                        {{ step.request_data.action_hint }} — {{ step.request_data.instruction }}
                      </div>
                      <a-alert
                        v-if="step.error_message"
                        type="error"
                        :message="step.error_message"
                        show-icon
                        size="small"
                        style="margin: 6px 0; max-width: 480px"
                      />
                      <div v-if="step.step_type === 'ui_action' && step.response_data?.screenshot_path" class="step-screenshot">
                        <!-- 绑了设计稿比对的步骤，实际截图和参考设计稿并排放，不然只看实际
                        截图完全不知道是拿它跟哪张图比的、比对结论从哪来 -->
                        <div class="step-screenshot-row">
                          <div v-if="getDesignFrameId(step)" class="step-screenshot-item">
                            <div class="step-screenshot-label">设计稿</div>
                            <img :src="designReferenceUrl(getDesignFrameId(step))" alt="设计稿参考图" />
                          </div>
                          <div class="step-screenshot-item">
                            <div v-if="getDesignFrameId(step)" class="step-screenshot-label">实际截图</div>
                            <img :src="uiArtifactUrl(step.response_data.screenshot_path)" alt="步骤截图" />
                          </div>
                        </div>
                        <div
                          v-if="step.response_data?.design_comparison"
                          class="step-comparison"
                        >
                          设计稿比对：{{ step.response_data.design_comparison.overall_verdict || '-' }}
                          <template v-if="step.response_data.design_comparison.summary">
                            （{{ step.response_data.design_comparison.summary.passed ?? 0 }} 通过 /
                            {{ step.response_data.design_comparison.summary.warning ?? 0 }} 警告 /
                            {{ step.response_data.design_comparison.summary.failed ?? 0 }} 失败）
                          </template>
                          <span v-if="step.response_data.design_comparison.error" style="color: #ff4d4f">
                            {{ step.response_data.design_comparison.error }}
                          </span>
                        </div>
                      </div>
                    </a-timeline-item>
                  </a-timeline>
                </template>
              </a-spin>
            </a-tab-pane>
          </a-tabs>
        </template>
      </div>
    </div>

    <a-modal
      v-model:open="familyRuleModalVisible"
      title="模型家族匹配规则"
      width="640px"
      :footer="null"
      wrap-class-name="family-rule-modal"
    >
      <p class="family-rule-hint">
        选了哪个 AI 模型只是个字符串，Midscene 视觉定位还需要知道这个模型属于哪个"家族"
        才能正确解析返回的坐标格式。模型名（不区分大小写）包含"关键字"就命中对应的
        family 值，多条规则按"优先级"从小到大依次匹配，命中第一条即用；一个都没匹配到
        就不设，Midscene 会报出清晰的"缺配置"错误，不会瞎猜。
      </p>
      <a-spin :spinning="familyRuleLoading">
        <a-table
          :data-source="familyRules"
          :pagination="false"
          row-key="id"
          size="small"
        >
          <a-table-column title="关键字" data-index="keyword" :width="180">
            <template #default="{ record }">
              <a-input v-model:value="record.keyword" placeholder="如 qwen3" @blur="saveFamilyRule(record)" />
            </template>
          </a-table-column>
          <a-table-column title="MIDSCENE_MODEL_FAMILY" data-index="model_family">
            <template #default="{ record }">
              <a-input v-model:value="record.model_family" placeholder="如 qwen3-vl" @blur="saveFamilyRule(record)" />
            </template>
          </a-table-column>
          <a-table-column title="优先级" data-index="order_index" :width="90">
            <template #default="{ record }">
              <a-input-number v-model:value="record.order_index" :min="0" style="width: 100%" @blur="saveFamilyRule(record)" />
            </template>
          </a-table-column>
          <a-table-column title="" :width="50">
            <template #default="{ record, index }">
              <a class="danger" @click="deleteFamilyRule(record, index)"><DeleteOutlined /></a>
            </template>
          </a-table-column>
        </a-table>
        <a-button type="dashed" block style="margin-top: 12px" @click="addFamilyRuleRow">
          <PlusOutlined /> 加一条规则
        </a-button>
      </a-spin>
    </a-modal>
  </div>
</template>

<style lang="less" scoped>
.case-management {
  height: 100%;
  display: flex;
  flex-direction: column;
}

.top-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding-bottom: 16px;
  flex-shrink: 0;

  .top-bar-left {
    display: flex;
    align-items: center;
    gap: 10px;

    .header-icon {
      font-size: 22px;
      color: #1890ff;
    }

    h2 { margin: 0; font-size: 18px; font-weight: 600; }
  }

  .top-bar-right {
    display: flex;
    align-items: center;
    gap: 10px;

    .project-label { font-size: 13px; color: #8c8c8c; }

    .model-tag {
      cursor: pointer;
      &:hover { border-color: #1890ff; color: #1890ff; }
    }
  }
}

.body {
  flex: 1;
  min-height: 0;
  display: flex;
  gap: 16px;
}

.sider {
  width: 300px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  border-right: 1px solid #262626;
  padding-right: 16px;

  .sider-toolbar {
    display: flex;
    gap: 8px;
    margin-bottom: 12px;
  }
}

.scenario-list {
  overflow-y: auto;
}

.scenario-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 10px;
  border-radius: 6px;
  cursor: pointer;
  margin-bottom: 4px;

  &:hover { background: rgba(255, 255, 255, 0.04); }

  &.active {
    background: rgba(24, 144, 255, 0.12);
    border: 1px solid rgba(24, 144, 255, 0.4);
  }

  .scenario-item-main {
    min-width: 0;
    flex: 1;

    .scenario-name {
      font-size: 13px;
      font-weight: 500;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }

    .scenario-meta {
      display: flex;
      align-items: center;
      gap: 4px;
      margin-top: 4px;

      .meta-text { font-size: 11px; color: #8c8c8c; }
    }
  }

  .scenario-item-actions {
    display: flex;
    gap: 8px;
    flex-shrink: 0;

    a {
      color: rgba(255, 255, 255, 0.5);
      &:hover { color: #1890ff; }
      &.danger:hover { color: #ff4d4f; }
    }
  }
}

.main {
  flex: 1;
  min-width: 0;
  overflow-y: auto;
}

.case-header {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 8px;

  .case-name-input {
    flex: 1;
    font-size: 16px;
    font-weight: 600;
  }

  .case-header-controls {
    display: flex;
    align-items: center;
    gap: 12px;
    flex-shrink: 0;
  }
}

.case-description {
  margin-bottom: 8px;
}

.app-launch-policy {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 8px;
  padding: 8px 10px;
  background: rgba(255, 255, 255, 0.03);
  border-radius: 6px;

  .app-launch-policy-label {
    font-size: 12px;
    color: #8c8c8c;
    flex-shrink: 0;
  }
}

.case-last-run {
  font-size: 12px;
  color: #8c8c8c;
  display: flex;
  align-items: center;
  gap: 4px;
}

.right-tabs {
  margin-top: 4px;
}

.result-toolbar {
  display: flex;
  align-items: center;
  margin-bottom: 12px;

  .token-usage {
    font-size: 12px;
    color: #8c8c8c;

    strong { color: #d4b106; }
  }
}

.result-summary {
  font-size: 13px;
  color: #8c8c8c;
  display: flex;
  align-items: center;
  gap: 6px;
}

.step-item {
  display: flex;
  align-items: center;
  gap: 8px;

  .step-name { font-weight: 500; }

  .step-token {
    font-size: 11px;
    color: #d4b106;
    background: rgba(212, 177, 6, 0.12);
    padding: 0 6px;
    border-radius: 4px;
  }
}

.step-detail {
  font-size: 12px;
  color: #8c8c8c;
  margin-top: 4px;
}

.step-screenshot {
  margin-top: 8px;

  .step-screenshot-row {
    display: flex;
    gap: 12px;
  }

  .step-screenshot-item {
    .step-screenshot-label {
      font-size: 11px;
      color: #8c8c8c;
      margin-bottom: 4px;
    }
  }

  img {
    max-width: 280px;
    border-radius: 4px;
    border: 1px solid #303030;
  }

  .step-comparison {
    font-size: 12px;
    color: #8c8c8c;
    margin-top: 4px;
  }
}

.family-rule-hint {
  font-size: 12px;
  color: #8c8c8c;
  margin-bottom: 12px;
  line-height: 1.6;
}
</style>

<style lang="less">
// a-modal 用 teleport 挂载到 body，不在 .case-management 的 scoped 作用域内；
// 用 wrap-class-name="family-rule-modal" 限定作用范围，不做成全局 .danger 规则
.family-rule-modal .danger {
  color: rgba(255, 255, 255, 0.5);
  &:hover { color: #ff4d4f; }
}
</style>
