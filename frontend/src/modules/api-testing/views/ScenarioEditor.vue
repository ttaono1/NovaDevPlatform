<!--
测试场景编辑器 - 支持接口步骤编排

功能：
- 加载场景信息和步骤列表（真实 API）
- 新增、编辑、删除步骤
- 配置步骤：选择接口资产 or 手动输入接口
- 执行场景并查看日志
-->

<script setup lang="ts">
import { ref, reactive, onMounted, onUnmounted, computed, watch, nextTick, h } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import draggable from 'vuedraggable'
import dayjs from 'dayjs'
import { message, Modal } from 'ant-design-vue'
import {
  PlayCircleOutlined,
  ArrowLeftOutlined,
  PlusOutlined,
  DeleteOutlined,
  ApiOutlined,
  SettingOutlined,
  UploadOutlined,
  LockOutlined,
} from '@ant-design/icons-vue'
import { scenarioApi, stepApi, apiAssetApi, testFileApi, environmentApi } from '@/modules/api-testing/api/apiTestApi'
import { projectApi, settingsApi } from '@/api'
import EnvironmentSelector from '@/components/common/EnvironmentSelector.vue'
import EnvTokenControl, { type EnvTokenInfo } from '@/components/common/EnvTokenControl.vue'
import AiParseFallbackModal from '@/components/api-test/AiParseFallbackModal.vue'
import { useUserStore } from '@/stores/user'

const userStore = useUserStore()
const currentUserId = computed(() => userStore.userInfo?.id)
const canEdit = ref(true)
const scenarioOwnerId = ref<string | null>(null)
const scenarioOwnerName = ref<string | null>(null)

// ============ 辅助函数：断言格式转换 ============
function normalizeAssertionToForm(a: any) {
  let field = ''
  if (a.assertion_type === 'status_code' || a.type === 'status_code' || a.field === 'status_code') {
    field = 'status_code'
  } else if (a.assertion_type === 'jsonpath' || a.type === 'jsonpath') {
    field = a.path || a.field || ''
  } else {
    field = a.field || a.path || a.type || a.assertion_type || ''
  }
  return {
    field: field,
    operator: a.operator || 'eq',
    expected: a.expected === null ? null : (a.expected !== undefined ? String(a.expected) : ''),
    enabled: a.enabled !== false,
  }
}

function normalizeAssertionToPayload(a: any) {
  const isStatusCode = a.field === 'status_code'
  return {
    assertion_type: isStatusCode ? 'status_code' : 'jsonpath',
    path: isStatusCode ? null : a.field,
    operator: a.operator || 'eq',
    expected: a.expected,
  }
}

// multipart文件字段:选完立即上传拿fileId,跟接口调试/接口资产两处是同一个交互模式,
// 不重新发明一套
async function handleUploadBodyFile(row: { key: string; fileId?: string; filename?: string; uploading?: boolean }, file: File) {
  row.uploading = true
  try {
    const res: any = await testFileApi.upload(file)
    row.fileId = res.id
    row.filename = res.filename
    message.success(`文件已上传: ${res.filename}`)
  } catch (e: any) {
    message.error('文件上传失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    row.uploading = false
  }
  return false
}

// ============ 环境变量 ============
const selectedEnvId = ref<string | undefined>(undefined)
const selectedEnvInfo = ref<EnvTokenInfo | null>(null)
const refreshTokenBeforeRun = ref(false)
const tempToken = ref('')

// 场景自配执行环境用的候选列表
const environments = ref<any[]>([])
async function fetchEnvironments() {
  try {
    const data: any = await environmentApi.list({ space: settingsForm.value.space, selectable: true })
    environments.value = data || []
  } catch {}
}

function handleEnvChange(env: EnvTokenInfo | null) {
  selectedEnvInfo.value = env
}

// 记住上次选的环境,切换页面再回来不用重新选(EnvironmentSelector 收到已有的
// modelValue 后会自动重新拉取一遍变量并 emit change,不需要在这里手动再拉一次)
const ENV_CACHE_PREFIX = 'scenario_editor_env_cache'
function loadCachedEnvForSpace(space?: string) {
  try {
    const key = `${ENV_CACHE_PREFIX}_${space || 'baseline'}`
    const cachedEnvId = localStorage.getItem(key)
    selectedEnvId.value = cachedEnvId || undefined
  } catch (e) {
    console.error('加载环境变量缓存失败', e)
  }
}
watch(selectedEnvId, (val) => {
  const key = `${ENV_CACHE_PREFIX}_${settingsForm.value.space || 'baseline'}`
  if (val) localStorage.setItem(key, val)
  else localStorage.removeItem(key)
})

const route = useRoute()
const router = useRouter()

const scenarioId = computed(() => route.params.id as string)
const scenarioName = ref('')
const scenarioCreatedAt = ref('')
const running = ref(false)
const loadingSteps = ref(false)

// 步骤列表
const steps = ref<any[]>([])

// 批量删除：勾选的步骤 id 集合（后端暂无批量删除接口，前端逐个调单条删除）
const selectedStepIds = ref<string[]>([])

// 涉及的接口数:按"接口身份"(HTTP 的 method+url、MQTT 的 broker+topic)去重,
// 同一接口的多个用例(正向/逆向)只算一个接口;脚本/等待/断言等非接口步骤不计入
const interfaceCount = computed(() => {
  const identities = new Set<string>()
  for (const s of steps.value) {
    const cfg = s.step_config || {}
    let key = ''
    if (s.step_type === 'http') {
      const method = String(cfg.method || '').toUpperCase()
      const url = String(cfg.url || '').trim()
      if (url) key = `http|${method}|${url}`
    } else if (s.step_type === 'mqtt_publish') {
      const broker = String(cfg.broker || '').trim()
      const topic = String(cfg.topic || '').trim()
      if (broker || topic) key = `mqtt|${broker}|${topic}`
    } else if (s.step_type === 'mqtt_pub_sub') {
      const broker = String(cfg.broker || '').trim()
      const topic = String(cfg.pub_topic || '').trim()
      if (broker || topic) key = `mqtt|${broker}|${topic}`
    }
    if (key) identities.add(key)
  }
  return identities.size
})

// 预估用例数 = 步骤数 x 数据驱动行数(没配数据驱动就是步骤数本身);压测模式不用这个,显示"压测模式"标签
const estimatedCaseCount = computed(() => {
  const rowCount = settingsForm.value.data_table?.length || 0
  return steps.value.length * Math.max(1, rowCount)
})

// 步骤编辑弹窗
const stepModalVisible = ref(false)
const isCreatingStep = ref(true)
const editingStep = ref<any>(null)
const stepForm = ref({
  name: '',
  asset_id: undefined as string | undefined,
  step_type: 'http',
  method: 'GET',
  url: '',
  headers: [] as { key: string; value: string }[],
  params: [] as { key: string; value: string }[],
  body: '',
  body_type: 'none',
  body_form: [] as { key: string; value: string }[],
  body_files: [{ key: 'file' }] as { key: string; fileId?: string; filename?: string; uploading?: boolean }[],
  pre_script: '',
  post_script: '',
  extractors: [] as { name: string; path: string; source: string; type: string }[],
  assertions: [] as { field: string; operator: string; expected: string; enabled: boolean }[],
  verify_ssl: true,
  is_stream: false,
  is_run_once: false,
  // MQTT specific
  mqtt_broker: '',
  mqtt_topic: '',
  mqtt_pub_topic: '',
  mqtt_sub_topic: '',
  mqtt_payload: '',
  mqtt_qos: 1,
  mqtt_sub_qos: 1,
  mqtt_retain: false,
  mqtt_timeout_seconds: 30,
  mqtt_client_id: '',
  mqtt_username: '',
  mqtt_password: '',
  mqtt_ca_cert_id: undefined as string | undefined,
  mqtt_client_cert_id: undefined as string | undefined,
  mqtt_client_key_id: undefined as string | undefined,
  mqtt_tls_insecure: false,
})

// 接口资产选择（用于步骤关联）
const assets = ref<any[]>([])
const assetsLoading = ref(false)
const stepFormMode = ref<'asset' | 'manual'>('manual')

// 资产按项目/模块筛选(导入资产弹窗 + 添加步骤"选择资产库"共用同一份 assets 列表和筛选条件,
// 全部资产已经一次性加载好,筛选直接在客户端做,不用每次切筛选条件都重新请求接口)
const assetFilterProjectId = ref<string | undefined>(undefined)
const assetFilterModuleId = ref<string | undefined>(undefined)
const assetFilterTag = ref<string[]>([])
const assetFilterCaseType = ref<string | undefined>(undefined)
// 用例类型值域/文案/颜色,与 ApiProjectManager.vue 保持一致
const caseTypeLabel: Record<string, string> = { positive: '正向', negative: '反向', boundary: '边界', exception: '异常' }
const caseTypeColor: Record<string, string> = { positive: 'green', negative: 'red', boundary: 'gold', exception: 'orange' }
const caseTypeOptions = Object.entries(caseTypeLabel).map(([value, label]) => ({ value, label }))
const filterProjects = ref<{ id: string; name: string; webtmux_project_id?: string | null }[]>([])
const filterModules = ref<any[]>([])

// 资产统计数据，用于按接口资产规则过滤项目
const assetCounts = ref<{ total: number; by_project: Record<string, number>; by_module: Record<string, number>; by_service: Record<string, number> }>({ total: 0, by_project: {}, by_module: {}, by_service: {} })
async function loadAssetCounts() {
  try {
    const data: any = await apiAssetApi.getCounts(settingsForm.value.space)
    assetCounts.value = {
      total: data.total || 0,
      by_project: data.by_project || {},
      by_module: data.by_module || {},
      by_service: data.by_service || {},
    }
  } catch { /* ignore */ }
}

// 按照接口资产规则过滤项目：
// 影子同步项目(webtmux_project_id 非空)若接口数为 0 则默认隐藏;
// 本地自建项目(webtmux_project_id 为空)即使接口数为 0 也显示。
const visibleFilterProjects = computed(() => filterProjects.value.filter(p => {
  if (!p.webtmux_project_id) return true
  const count = assetCounts.value.by_project[p.id] ?? assets.value.filter(a => a.project_id === p.id).length
  return (count || 0) > 0
}))

// 预设标签候选,与 ApiProjectManager.vue 同一套聚合接口(现有接口资产已用过的标签,
// 按使用频率降序),两个导入入口共用同一份
const presetTags = ref<string[]>([])
const presetTagOptions = computed(() => presetTags.value.map(t => ({ value: t, label: t })))
async function loadPresetTags() {
  try {
    const data: any = await apiAssetApi.getTags()
    presetTags.value = (data || []).map((t: any) => t.name)
  } catch { /* ignore */ }
}

function flattenModules(list: any[]): any[] {
  const result: any[] = []
  for (const m of list) {
    result.push(m)
    if (m.children?.length) result.push(...flattenModules(m.children))
  }
  return result
}

async function loadFilterProjects() {
  try {
    const res: any = await projectApi.list({ page: 1, size: 100 })
    filterProjects.value = res.items || res
  } catch { /* ignore */ }
}

async function loadFilterModules() {
  try {
    const data: any = await apiAssetApi.getModuleTree('all')
    filterModules.value = flattenModules(data || [])
  } catch { /* ignore */ }
}

// 选了具体项目时，模块下拉也只列该项目下的模块；未选具体项目时，只列可见项目下的模块或全局模块
const filterModuleOptions = computed(() => {
  if (assetFilterProjectId.value) {
    return filterModules.value.filter(m => m.project_id === assetFilterProjectId.value)
  }
  const visibleProjectIds = new Set(visibleFilterProjects.value.map(p => p.id))
  return filterModules.value.filter(m => !m.project_id || visibleProjectIds.has(m.project_id))
})

// 切换项目筛选后，如果当前选中的模块不属于新项目，清空模块筛选
watch(assetFilterProjectId, () => {
  if (assetFilterModuleId.value && !filterModuleOptions.value.some(m => m.id === assetFilterModuleId.value)) {
    assetFilterModuleId.value = undefined
  }
})

// 若可见项目列表变化导致当前选中的项目不再可见，清空项目筛选
watch(visibleFilterProjects, (newVisible) => {
  if (assetFilterProjectId.value && !newVisible.some(p => p.id === assetFilterProjectId.value)) {
    assetFilterProjectId.value = undefined
  }
})

const filteredAssets = computed(() => {
  const targetOwner = scenarioOwnerId.value || currentUserId.value
  return assets.value.filter(a => {
    if (settingsForm.value.space === 'dev' && a.owner_id !== targetOwner) return false
    if (assetFilterProjectId.value && a.project_id !== assetFilterProjectId.value) return false
    if (assetFilterModuleId.value && a.module_id !== assetFilterModuleId.value) return false
    if (assetFilterTag.value.length && !assetFilterTag.value.every(t => a.tags?.includes(t))) return false
    if (assetFilterCaseType.value && a.case_type !== assetFilterCaseType.value) return false
    return true
  })
})

// "选择资产库"下拉框的展示文案——同一个接口名称下常有多条 case_name 不同的资产记录
// (区分不同用例)，光显示接口名称在下拉列表里会出现一堆看起来一样的选项分不清。
// 这个值同时也是 a-select-option 的 label，收起下拉框后选中项摘要显示的就是这个，
// 顺带也会被搜索框(filter-option 比对的是 option.label)用来匹配，用例名称也能搜到
function assetDisplayLabel(a: any): string {
  return a.case_name ? `${a.case_name}（${a.name}）` : a.name
}

// 步骤列表同时展示「接口名称」和「用例名称」：步骤本身只存 asset_id 和 name
// （name 在导入资产时被写成 case_name || name，分不清是接口名还是用例名），
// 所以从已加载的 assets 里反查关联资产的 name（接口名称）/ case_name（用例名称）。
// 手动录入（无 asset_id）或资产已被删除的步骤没有接口/用例之分，退回用步骤名展示。
const assetMap = computed<Record<string, any>>(() => {
  const m: Record<string, any> = {}
  for (const a of assets.value) m[a.id] = a
  return m
})
function stepInterfaceName(step: any): string {
  const asset = step.asset_id ? assetMap.value[step.asset_id] : undefined
  return asset ? (asset.name || step.name || '') : (step.name || '')
}
function stepCaseName(step: any): string {
  const asset = step.asset_id ? assetMap.value[step.asset_id] : undefined
  return asset ? (asset.case_name || '') : ''
}
function stepRemark(step: any): string {
  const asset = step.asset_id ? assetMap.value[step.asset_id] : undefined
  return asset ? (asset.remark || '') : ''
}

// 场景设置
const settingsDrawerVisible = ref(false)
const settingsSaving = ref(false)
const settingsForm = ref({
  name: '',
  description: '',
  variables: [] as { key: string; value: string }[],
  data_source_type: 'manual',
  data_table: [] as any[],
  data_table_keys: [] as string[],
  is_perf_test: false,
  perf_mode: 'link' as 'link' | 'individual',
  concurrency_count: 1,
  perf_iteration_count: 1,
  perf_stop_mode: 'iterations' as 'iterations' | 'duration',
  ramp_up_seconds: 0,
  duration_seconds: 10,
  continue_on_failure: true,
  enable_self_healing: false,
  self_healing_model_id: undefined as string | undefined,
  self_healing_prompt_content: undefined as string | undefined,
  environment_id: undefined as string | undefined,
  space: 'baseline',
})

// 已保存的场景自配环境(执行时优先于顶部选择的环境)
const scenarioEnvironmentId = ref<string | undefined>(undefined)

// "按迭代数"模式下渐进加压没有意义(没有持续的稳态可以渐进爬升),强制置0并在模板里禁用输入
watch(() => settingsForm.value.perf_stop_mode, (mode) => {
  if (mode === 'iterations') settingsForm.value.ramp_up_seconds = 0
})

// ============== 执行自愈:模型/提示词绑定 ==============
// 开启自愈时必须显式绑定AI模型+提示词,不依赖容易被忽略的全局默认模型配置(之前吃过
// "开了自愈但没有可用模型,执行失败后台静默跳过诊断"的亏)
const selfHealingModalOpen = ref(false)
const selfHealingModels = ref<any[]>([])

async function loadSelfHealingModels() {
  try {
    selfHealingModels.value = (await settingsApi.listAiModels()) || []
  } catch {
    // 模型列表加载失败不阻塞设置面板打开
  }
}

const selfHealingModelName = computed(() => {
  const m = selfHealingModels.value.find((x: any) => x.id === settingsForm.value.self_healing_model_id)
  return m ? `${m.name}(${m.provider}/${m.model})` : ''
})

function handleSelfHealingBindConfirm(payload: { modelId: string; promptContent: string }) {
  settingsForm.value.self_healing_model_id = payload.modelId
  settingsForm.value.self_healing_prompt_content = payload.promptContent
  selfHealingModalOpen.value = false
}

// 执行日志
const executionLogs = ref<string[]>([])
const executionStatus = ref<'idle' | 'running' | 'success' | 'failed'>('idle')

async function loadScenario() {
  try {
    const data: any = await scenarioApi.get(scenarioId.value)
    scenarioName.value = data.name || '未命名场景'
    scenarioCreatedAt.value = data.created_at || ''
    canEdit.value = data.can_edit !== false
    scenarioOwnerId.value = data.owner_id || null
    scenarioOwnerName.value = data.owner_name || null
    
    // 初始化设置表单
    const vars = data.variables || {}
    const dT = data.data_table || []
    let dKeys: string[] = []
    if (dT.length > 0) dKeys = Object.keys(dT[0])
    
    settingsForm.value = {
      name: data.name || '',
      description: data.description || '',
      variables: Object.entries(vars).map(([k, v]) => ({ key: k, value: String(v) })),
      data_source_type: data.data_source_type || 'manual',
      data_table: dT,
      data_table_keys: dKeys,
      is_perf_test: data.is_perf_test || false,
      perf_mode: data.perf_mode || 'link',
      concurrency_count: data.concurrency_count || 1,
      perf_iteration_count: data.perf_iteration_count || 1,
      perf_stop_mode: data.perf_stop_mode || 'iterations',
      ramp_up_seconds: data.ramp_up_seconds || 0,
      duration_seconds: data.duration_seconds || 10,
      continue_on_failure: data.continue_on_failure || false,
      enable_self_healing: data.enable_self_healing || false,
      self_healing_model_id: data.self_healing_model_id || undefined,
      self_healing_prompt_content: data.self_healing_prompt_content || undefined,
      environment_id: data.environment_id || undefined,
      space: data.space || 'baseline',
    }
    if (settingsForm.value.variables.length === 0) settingsForm.value.variables.push({ key: '', value: '' })
    scenarioEnvironmentId.value = data.environment_id || undefined
    loadCachedEnvForSpace(settingsForm.value.space)
    await fetchEnvironments()
    await loadAssets()
    await loadAssetCounts()
  } catch {
    message.error('加载场景失败')
  }
}

async function loadSteps(preserveScroll = false) {
  const mainEl = (document.querySelector('.ant-layout-content') || document.documentElement || document.body) as HTMLElement
  const savedTop = preserveScroll && mainEl ? (mainEl.scrollTop || window.scrollY || 0) : 0

  if (!preserveScroll) {
    loadingSteps.value = true
  }
  try {
    const data: any = await stepApi.list(scenarioId.value)
    steps.value = data || []
    const stepIds = new Set((data || []).map((s: any) => s.id))
    selectedStepIds.value = selectedStepIds.value.filter(id => stepIds.has(id))
  } catch {
    message.error('加载步骤失败')
  } finally {
    loadingSteps.value = false
    if (preserveScroll && mainEl) {
      nextTick(() => {
        if (mainEl.scrollTop !== undefined) mainEl.scrollTop = savedTop
        window.scrollTo(0, savedTop)
      })
    }
  }
}

async function handleDragEnd() {
  try {
    const stepIds = steps.value.map((s: any) => s.id)
    await stepApi.reorder(scenarioId.value, stepIds)
    message.success('步骤排序已保存')
  } catch (err: any) {
    message.error(err.message || '保存排序失败')
  }
}

const certificatesList = ref<any[]>([])

async function loadCertificates() {
  try {
    const res = await fetch(`/api/v1/certificates/?_t=${Date.now()}`, {
      headers: {
        'Authorization': `Bearer ${localStorage.getItem('token') || ''}`
      }
    })
    if (res.ok) {
      certificatesList.value = await res.json()
    }
  } catch { /* ignore */ }
}

async function loadAssets() {
  assetsLoading.value = true
  try {
    const data: any = await apiAssetApi.listAssets({ project_id: 'all', space: settingsForm.value.space })
    assets.value = data || []
  } catch { /* ignore */ }
  finally { assetsLoading.value = false }
}

onMounted(async () => {
  await loadScenario()
  await loadSteps()
  loadCertificates()
  loadFilterProjects()
  loadFilterModules()
  loadPresetTags()
  loadAssetCounts()
})

onUnmounted(() => {
  // cleanup if needed
})

function handleBack() {
  router.push('/api-test/scenarios')
}

// ============== 场景设置 ==============
function handleOpenSettings() {
  settingsDrawerVisible.value = true
  loadSelfHealingModels()
}

async function handleSaveSettings() {
  if (!settingsForm.value.name.trim()) { message.warning('情景名称不能为空'); return }
  if (settingsForm.value.enable_self_healing && !settingsForm.value.self_healing_model_id) {
    message.warning('开启执行自愈需要先绑定AI模型')
    return
  }

  settingsSaving.value = true
  try {
    const variablesObj: Record<string, string> = {}
    settingsForm.value.variables.forEach(v => {
      if (v.key) variablesObj[v.key] = v.value
    })

    // 过滤掉完全为空的数据行
    const validDataTable = settingsForm.value.data_table.filter(row => {
      return settingsForm.value.data_table_keys.some(k => row[k] !== undefined && row[k] !== '')
    })

    await scenarioApi.update(scenarioId.value, {
      name: settingsForm.value.name,
      description: settingsForm.value.description,
      variables: variablesObj,
      data_source_type: settingsForm.value.data_source_type,
      data_table: validDataTable,
      is_perf_test: settingsForm.value.is_perf_test,
      perf_mode: settingsForm.value.perf_mode,
      concurrency_count: settingsForm.value.concurrency_count,
      perf_iteration_count: settingsForm.value.perf_iteration_count,
      perf_stop_mode: settingsForm.value.perf_stop_mode,
      ramp_up_seconds: settingsForm.value.ramp_up_seconds,
      duration_seconds: settingsForm.value.duration_seconds,
      continue_on_failure: settingsForm.value.continue_on_failure,
      enable_self_healing: settingsForm.value.enable_self_healing,
      self_healing_model_id: settingsForm.value.enable_self_healing ? settingsForm.value.self_healing_model_id : null,
      self_healing_prompt_content: settingsForm.value.enable_self_healing ? (settingsForm.value.self_healing_prompt_content || null) : null,
      environment_id: settingsForm.value.environment_id || null,
      space: settingsForm.value.space,
    })
    scenarioEnvironmentId.value = settingsForm.value.environment_id || undefined
    message.success('场景设置已保存')
    settingsDrawerVisible.value = false
    await loadScenario() // 刷新场景名称等信息及对应空间的接口资产
  } catch (e: any) {
    message.error('保存失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    settingsSaving.value = false
  }
}

// 动态列管理
function addDataColumn() {
  const newKey = prompt('请输入新列名 (例如 username, pwd)')
  if (newKey && !settingsForm.value.data_table_keys.includes(newKey)) {
    settingsForm.value.data_table_keys.push(newKey)
  }
}

function removeDataColumn(key: string) {
  settingsForm.value.data_table_keys = settingsForm.value.data_table_keys.filter(k => k !== key)
  settingsForm.value.data_table.forEach(row => delete row[key])
}

// ============== 快捷导入资产 ==============
const assetImportVisible = ref(false)
const assetImportSelectedRowKeys = ref<string[]>([])
const assetImportLoading = ref(false)

const assetColumns = [
  { title: '接口名称', dataIndex: 'name', key: 'name' },
  { title: '用例名称', dataIndex: 'case_name', key: 'case_name', ellipsis: true },
  { title: '用例类型', key: 'case_type', width: 80 },
  { title: '请求方式', key: 'method', width: 90 },
  { title: '路径', key: 'url', ellipsis: true },
]

// 真实bug复盘(跟 ApiProjectManager.vue 资产表格同样的坑)::pagination 之前直接传
// 字面量对象 { pageSize: 10 },每次父组件重新渲染(比如勾选行触发 row-selection 的
// onChange)都会生成一个全新对象，把用户刚选好的"每页条数"冲掉，表现为"选了没反应"。
// 改成绑定这个稳定的响应式对象，配合 @change 写回即可保留选择
const assetImportPagination = reactive({
  current: 1,
  pageSize: 10,
  showSizeChanger: true,
  pageSizeOptions: ['10', '20', '50', '100'],
  showTotal: (total: number) => `共 ${total} 条`,
})
function handleAssetImportTableChange(pag: { current?: number; pageSize?: number }) {
  if (pag.current) assetImportPagination.current = pag.current
  if (pag.pageSize) assetImportPagination.pageSize = pag.pageSize
}

function handleOpenAssetImport() {
  assetImportVisible.value = true
  assetImportSelectedRowKeys.value = []
  loadAssetCounts()
  loadFilterProjects()
}

async function importCreateStep(payload: any): Promise<{ ok: boolean; reason?: string }> {
  try {
    await stepApi.create(payload)
    return { ok: true }
  } catch (e: any) {
    return { ok: false, reason: e?.response?.data?.detail || e?.message || '未知错误' }
  }
}

async function handleConfirmAssetImport() {
  if (assetImportSelectedRowKeys.value.length === 0) {
    message.warning('请选择要导入的资产')
    return
  }
  assetImportLoading.value = true
  try {
    let currentStepCount = steps.value.length
    const failedAssets: { id: string; name: string; reason: string }[] = []
    const emptyExtractorAssets: { id: string; name: string }[] = []
    for (let i = 0; i < assetImportSelectedRowKeys.value.length; i++) {
      const assetId = assetImportSelectedRowKeys.value[i]
      const asset = assets.value.find(a => a.id === assetId)
      if (!asset) continue

      // 检测 name/path 为空的提取器行（导入时会被 filter 自动跳过），记录下来以便提示定位
      const _rawExtractors = ((asset.config || {}).extractors || asset.extractors || []) as any[]
      if (_rawExtractors.some((e: any) => !(e.name && (e.path || e.expression)))) {
        emptyExtractorAssets.push({ id: asset.id, name: asset.name })
      }

      if (asset.protocol_type === 'mqtt') {
        const cfg = asset.config || {}
        
        if (cfg.pub_topic && cfg.sub_topic) {
          // 1. 发布并等待回复 (Pub & Sub) 双向单一步骤
          const pubSubStepPayload: any = {
            scenario_id: scenarioId.value,
            name: asset.case_name || asset.name,
            step_type: 'mqtt_pub_sub',
            asset_id: asset.id,
            order_index: currentStepCount,
            enabled: true,
            step_config: {
              type: 'mqtt_pub_sub',
              broker: cfg.broker || '',
              pub_topic: cfg.pub_topic,
              pub_payload: cfg.pub_payload,
              pub_qos: cfg.pub_qos || 1,
              pub_retain: cfg.pub_retain || false,
              sub_topic: cfg.sub_topic,
              sub_qos: cfg.sub_qos || 1,
              timeout_seconds: 30,
              client_id: cfg.client_id || '',
              username: cfg.username || undefined,
              password: cfg.password || undefined,
              tls_insecure: cfg.tls_insecure || undefined,
              ca_cert_id: cfg.ca_cert_id || undefined,
              client_cert_id: cfg.client_cert_id || undefined,
              client_key_id: cfg.client_key_id || undefined,
            },
            extractors: (cfg.extractors || asset.extractors || []).filter((e: any) => e.name && (e.path || e.expression)).map((e: any) => ({
              name: e.name || '',
              path: e.path || e.expression || '',
              source: e.source || 'body',
              extractor_type: e.type || e.extractor_type || 'jsonpath',
            })),
            assertions: (cfg.assertions || asset.assertions || []).filter((a: any) => a.enabled !== false).map((a: any) => {
              const formA = normalizeAssertionToForm(a)
              return normalizeAssertionToPayload(formA)
            }),
            pre_script: cfg.pre_script || asset.pre_script || undefined,
            post_script: cfg.post_script || asset.post_script || undefined,
          }
          const _res = await importCreateStep(pubSubStepPayload)
          if (_res.ok) {
            currentStepCount++
          } else {
            failedAssets.push({ id: asset.id, name: asset.name, reason: _res.reason || '未知错误' })
          }
        } else if (cfg.pub_topic) {
          // 2. 仅发布步骤
          const pubStepPayload: any = {
            scenario_id: scenarioId.value,
            name: asset.case_name || asset.name,
            step_type: 'mqtt_publish',
            asset_id: asset.id,
            order_index: currentStepCount,
            enabled: true,
            step_config: {
              type: 'mqtt_publish',
              broker: cfg.broker || '',
              client_id: cfg.client_id || '',
              username: cfg.username || undefined,
              password: cfg.password || undefined,
              tls_insecure: cfg.tls_insecure || undefined,
              ca_cert_id: cfg.ca_cert_id || undefined,
              client_cert_id: cfg.client_cert_id || undefined,
              client_key_id: cfg.client_key_id || undefined,
              topic: cfg.pub_topic,
              payload: cfg.pub_payload,
              qos: cfg.pub_qos || 1,
              retain: cfg.pub_retain || false,
            },
            extractors: (cfg.extractors || asset.extractors || []).filter((e: any) => e.name && (e.path || e.expression)).map((e: any) => ({
              name: e.name || '',
              path: e.path || e.expression || '',
              source: e.source || 'body',
              extractor_type: e.type || e.extractor_type || 'jsonpath',
            })),
            assertions: (cfg.assertions || asset.assertions || []).filter((a: any) => a.enabled !== false).map((a: any) => {
              const formA = normalizeAssertionToForm(a)
              return normalizeAssertionToPayload(formA)
            }),
            pre_script: cfg.pre_script || asset.pre_script || undefined,
            post_script: cfg.post_script || asset.post_script || undefined,
          }
          const _res = await importCreateStep(pubStepPayload)
          if (_res.ok) {
            currentStepCount++
          } else {
            failedAssets.push({ id: asset.id, name: asset.name, reason: _res.reason || '未知错误' })
          }
        } else if (cfg.sub_topic) {
          // 3. 仅等待/订阅消息步骤
          const waitStepPayload: any = {
            scenario_id: scenarioId.value,
            name: asset.case_name || asset.name,
            step_type: 'mqtt_wait',
            asset_id: asset.id,
            order_index: currentStepCount,
            enabled: true,
            step_config: {
              type: 'mqtt_wait',
              broker: cfg.broker || '',
              topic: cfg.sub_topic,
              qos: cfg.sub_qos || 1,
              timeout_seconds: 30,
              client_id: cfg.client_id || '',
              username: cfg.username || undefined,
              password: cfg.password || undefined,
              tls_insecure: cfg.tls_insecure || undefined,
              ca_cert_id: cfg.ca_cert_id || undefined,
              client_cert_id: cfg.client_cert_id || undefined,
              client_key_id: cfg.client_key_id || undefined,
            },
            extractors: (cfg.extractors || asset.extractors || []).filter((e: any) => e.name && (e.path || e.expression)).map((e: any) => ({
              name: e.name || '',
              path: e.path || e.expression || '',
              source: e.source || 'body',
              extractor_type: e.type || e.extractor_type || 'jsonpath',
            })),
            assertions: (cfg.assertions || asset.assertions || []).filter((a: any) => a.enabled !== false).map((a: any) => {
              const formA = normalizeAssertionToForm(a)
              return normalizeAssertionToPayload(formA)
            }),
            pre_script: cfg.pre_script || asset.pre_script || undefined,
            post_script: cfg.post_script || asset.post_script || undefined,
          }
          const _res = await importCreateStep(waitStepPayload)
          if (_res.ok) {
            currentStepCount++
          } else {
            failedAssets.push({ id: asset.id, name: asset.name, reason: _res.reason || '未知错误' })
          }
        }
      } else {
        const cfg = asset.config || {}
        const stepPayload: any = {
          scenario_id: scenarioId.value,
          name: asset.case_name || asset.name,
          step_type: 'http',
          asset_id: asset.id,
          order_index: currentStepCount,
          enabled: true,
          step_config: {
            type: 'http',
            method: cfg.method || 'GET',
            url: cfg.url || '',
            headers: cfg.headers || {},
            params: cfg.params || {},
            body: cfg.body || undefined,
            body_type: cfg.body_type || 'none',
            body_files: cfg.body_files || undefined,
            verify_ssl: cfg.verify_ssl !== false,
            is_stream: cfg.is_stream || false,
          },
          extractors: (cfg.extractors || asset.extractors || []).filter((e: any) => e.name && (e.path || e.expression)).map((e: any) => ({
            name: e.name || '',
            path: e.path || e.expression || '',
            source: e.source || 'body',
            extractor_type: e.type || e.extractor_type || 'jsonpath',
          })),
          assertions: (cfg.assertions || asset.assertions || []).filter((a: any) => a.enabled !== false).map((a: any) => {
            const formA = normalizeAssertionToForm(a)
            const payloadA = normalizeAssertionToPayload(formA)
            if (payloadA.assertion_type === 'status_code' && !payloadA.expected) {
              payloadA.expected = '200'
            }
            return payloadA
          }),
          pre_script: cfg.pre_script || asset.pre_script || undefined,
          post_script: cfg.post_script || asset.post_script || undefined,
        }
        const _res = await importCreateStep(stepPayload)
        if (_res.ok) {
          currentStepCount++
        } else {
          failedAssets.push({ id: asset.id, name: asset.name, reason: _res.reason || '未知错误' })
        }
      }
    }
    loadSteps()
    const importedCount = currentStepCount - steps.value.length
    if (failedAssets.length === 0 && emptyExtractorAssets.length === 0) {
      message.success(`成功导入 ${importedCount} 个步骤`)
      assetImportVisible.value = false
    } else {
      const lines: string[] = []
      if (failedAssets.length > 0) {
        lines.push(`以下 ${failedAssets.length} 个接口导入失败：`)
        failedAssets.forEach(f => lines.push(`  · [ID: ${f.id}] ${f.name} —— ${f.reason}`))
      }
      if (emptyExtractorAssets.length > 0) {
        if (lines.length) lines.push('')
        lines.push(`以下 ${emptyExtractorAssets.length} 个接口存在空提取器（已自动跳过空行）：`)
        emptyExtractorAssets.forEach(a => lines.push(`  · [ID: ${a.id}] ${a.name}`))
      }
      Modal.warning({
        title: `导入完成：成功 ${importedCount} 个步骤`,
        width: 640,
        content: h('div', {
          style: 'white-space: pre-wrap; text-align: left; max-height: 420px; overflow: auto; font-family: monospace',
        }, lines.join('\n')),
      })
      if (failedAssets.length === 0) {
        assetImportVisible.value = false
      }
    }
  } catch (e: any) {
    message.error('导入失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    assetImportLoading.value = false
  }
}

// ============== 步骤管理 ==============
function handleAddStep() {
  isCreatingStep.value = true
  editingStep.value = null
  stepFormMode.value = 'manual'
  stepForm.value = {
    name: `步骤 ${steps.value.length + 1}`,
    asset_id: undefined,
    step_type: 'http',
    method: 'GET',
    url: '',
    headers: [],
    params: [],
    body: '',
    body_type: 'none',
    body_form: [],
    body_files: [{ key: 'file' }],
    pre_script: '',
    post_script: '',
    extractors: [],
    assertions: [],
    verify_ssl: true,
    is_stream: false,
    is_run_once: false,

    // MQTT
    mqtt_broker: '',
    mqtt_topic: '',
    mqtt_pub_topic: '',
    mqtt_sub_topic: '',
    mqtt_payload: '',
    mqtt_qos: 1,
    mqtt_sub_qos: 1,
    mqtt_retain: false,
    mqtt_timeout_seconds: 30,
    mqtt_client_id: '',
    mqtt_username: '',
    mqtt_password: '',
    mqtt_ca_cert_id: undefined,
    mqtt_client_cert_id: undefined,
    mqtt_client_key_id: undefined,
    mqtt_tls_insecure: false,
  }
  stepModalVisible.value = true
}

// 打开编辑步骤弹窗
function handleEditStep(step: any) {
  isCreatingStep.value = false
  editingStep.value = step
  const cfg = step.step_config || {}
  stepFormMode.value = step.asset_id ? 'asset' : 'manual'
  stepForm.value = {
    name: step.name,
    asset_id: step.asset_id,
    step_type: step.step_type || 'http',
    method: cfg.method || 'GET',
    url: cfg.url || '',
    headers: Object.entries(cfg.headers || {}).map(([k, v]) => ({ key: k, value: v as string })),
    params: Object.entries(cfg.params || {}).map(([k, v]) => ({ key: k, value: v as string })),
    body: typeof cfg.body === 'object' ? JSON.stringify(cfg.body, null, 2) : (cfg.body || ''),
    body_type: cfg.body_type || 'none',
    body_form: (cfg.body_type === 'form' || cfg.body_type === 'multipart') && typeof cfg.body === 'object'
      ? Object.entries(cfg.body).map(([k, v]) => ({ key: k, value: v as string }))
      : [],
    body_files: Array.isArray(cfg.body_files) && cfg.body_files.length
      ? cfg.body_files.map((f: any) => ({ key: f.field_name, fileId: f.file_id, filename: '已选择文件' }))
      : [{ key: 'file' }],
    pre_script: step.pre_script || cfg.pre_script || '',
    post_script: step.post_script || cfg.post_script || '',
    extractors: (step.extractors || []).map((e: any) => ({
      ...e,
      name: e.name || '',
      path: e.path || e.expression || '',
      expression: e.expression || e.path || '',
      source: e.source || 'body',
      type: e.type || e.extractor_type || 'jsonpath',
    })),
    assertions: (step.assertions || []).map((a: any) => normalizeAssertionToForm(a)),
    verify_ssl: cfg.verify_ssl !== false,
    is_stream: cfg.is_stream || false,
    is_run_once: step.is_run_once || false,

    // MQTT specific
    mqtt_broker: cfg.broker || '',
    mqtt_topic: cfg.topic || '',
    mqtt_pub_topic: cfg.pub_topic || (step.step_type === 'mqtt_pub_sub' ? cfg.topic : ''),
    mqtt_sub_topic: cfg.sub_topic || '',
    mqtt_payload: typeof (cfg.pub_payload || cfg.payload) === 'object' ? JSON.stringify(cfg.pub_payload || cfg.payload, null, 2) : (cfg.pub_payload || cfg.payload || ''),
    mqtt_qos: cfg.pub_qos ?? cfg.qos ?? 1,
    mqtt_sub_qos: cfg.sub_qos ?? 1,
    mqtt_retain: cfg.pub_retain || cfg.retain || false,
    mqtt_timeout_seconds: cfg.timeout_seconds ?? 30,
    mqtt_client_id: cfg.client_id || '',
    mqtt_username: cfg.username || '',
    mqtt_password: cfg.password || '',
    mqtt_ca_cert_id: cfg.ca_cert_id || undefined,
    mqtt_client_cert_id: cfg.client_cert_id || undefined,
    mqtt_client_key_id: cfg.client_key_id || undefined,
    mqtt_tls_insecure: cfg.tls_insecure || false,
  }
  stepModalVisible.value = true
}

// 从资产自动填充（含继承脚本/断言/提取器）
function handleAssetSelected(assetId: string) {
  const asset = assets.value.find((a: any) => a.id === assetId)
  if (!asset) return
  const cfg = asset.config || {}
  stepForm.value.name = asset.name
  
  if (asset.protocol_type === 'mqtt') {
    if (cfg.pub_topic && cfg.sub_topic) {
      stepForm.value.step_type = 'mqtt_pub_sub'
    } else if (cfg.sub_topic) {
      stepForm.value.step_type = 'mqtt_subscribe'
    } else {
      stepForm.value.step_type = 'mqtt_publish'
    }
    stepForm.value.mqtt_broker = cfg.broker || ''
    stepForm.value.mqtt_topic = cfg.pub_topic || cfg.sub_topic || ''
    stepForm.value.mqtt_pub_topic = cfg.pub_topic || ''
    stepForm.value.mqtt_sub_topic = cfg.sub_topic || ''
    stepForm.value.mqtt_payload = typeof cfg.pub_payload === 'object' ? JSON.stringify(cfg.pub_payload, null, 2) : (cfg.pub_payload || '')
    stepForm.value.mqtt_qos = cfg.pub_qos ?? cfg.qos ?? 1
    stepForm.value.mqtt_sub_qos = cfg.sub_qos ?? 1
    stepForm.value.mqtt_retain = cfg.pub_retain || false
    stepForm.value.mqtt_timeout_seconds = cfg.timeout_seconds ?? 30
    stepForm.value.mqtt_client_id = cfg.client_id || ''
    stepForm.value.mqtt_username = cfg.username || ''
    stepForm.value.mqtt_password = cfg.password || ''
    stepForm.value.mqtt_ca_cert_id = cfg.ca_cert_id || undefined
    stepForm.value.mqtt_client_cert_id = cfg.client_cert_id || undefined
    stepForm.value.mqtt_client_key_id = cfg.client_key_id || undefined
    stepForm.value.mqtt_tls_insecure = cfg.tls_insecure || false
    
    // 继承断言，MQTT 不用 200 默认值
    stepForm.value.assertions = (cfg.assertions || asset.assertions || []).map((a: any) => normalizeAssertionToForm(a))
  } else {
    stepForm.value.step_type = 'http'
    stepForm.value.method = cfg.method || 'GET'
    stepForm.value.url = cfg.url || ''
    stepForm.value.headers = Object.entries(cfg.headers || {}).map(([k, v]) => ({ key: k, value: v as string }))
    stepForm.value.params = Object.entries(cfg.params || {}).map(([k, v]) => ({ key: k, value: v as string }))
    stepForm.value.body = typeof cfg.body === 'object' ? JSON.stringify(cfg.body, null, 2) : (cfg.body || '')
    stepForm.value.body_type = cfg.body_type || 'none'
    stepForm.value.body_form = (cfg.body_type === 'form' || cfg.body_type === 'multipart') && typeof cfg.body === 'object'
      ? Object.entries(cfg.body).map(([k, v]) => ({ key: k, value: v as string }))
      : []
    stepForm.value.body_files = Array.isArray(cfg.body_files) && cfg.body_files.length
      ? cfg.body_files.map((f: any) => ({ key: f.field_name, fileId: f.file_id, filename: '已选择文件' }))
      : [{ key: 'file' }]
    stepForm.value.verify_ssl = cfg.verify_ssl !== false
    stepForm.value.is_stream = cfg.is_stream || false

    // 继承断言
    stepForm.value.assertions = (cfg.assertions || asset.assertions || []).map((a: any) => {
      const norm = normalizeAssertionToForm(a)
      if (norm.field === 'status_code' && !norm.expected) {
        norm.expected = '200'
      }
      return norm
    })
  }
  
  // 继承脚本
  stepForm.value.pre_script = cfg.pre_script || asset.pre_script || ''
  stepForm.value.post_script = cfg.post_script || asset.post_script || ''
  
  // 继承提取器
  stepForm.value.extractors = (cfg.extractors || asset.extractors || []).map((e: any) => ({
    name: e.name || '',
    path: e.path || e.expression || '',
    expression: e.expression || e.path || '',
    source: e.source || 'body',
    type: e.type || e.extractor_type || 'jsonpath',
  }))
  stepForm.value.is_run_once = false
}

async function handleSaveStep() {
  if (!stepForm.value.name.trim()) { message.warning('请输入步骤名称'); return }
  
  const stepType = stepForm.value.step_type || 'http'
  const isMqttStep = ['mqtt_publish', 'mqtt_subscribe', 'mqtt_wait', 'mqtt_pub_sub'].includes(stepType)
  
  if (stepType === 'http') {
    if (!stepForm.value.url.trim() && stepFormMode.value === 'manual') { message.warning('请输入接口 URL'); return }
  } else if (stepType === 'mqtt_publish' || stepType === 'mqtt_subscribe') {
    if (!stepForm.value.mqtt_broker.trim()) { message.warning('请输入 Broker 地址'); return }
    if (!stepForm.value.mqtt_topic.trim()) { message.warning('请输入 Topic'); return }
  } else if (stepType === 'mqtt_pub_sub') {
    if (!stepForm.value.mqtt_broker.trim()) { message.warning('请输入 Broker 地址'); return }
    if (!stepForm.value.mqtt_pub_topic.trim() && !stepForm.value.mqtt_topic.trim()) { message.warning('请输入发布 Topic'); return }
    if (!stepForm.value.mqtt_sub_topic.trim()) { message.warning('请输入订阅 Topic'); return }
  } else if (stepType === 'mqtt_wait') {
    if (!stepForm.value.mqtt_topic.trim()) { message.warning('请输入 Topic'); return }
  }

  let stepConfigPayload: any = {}
  
  if (isMqttStep) {
    if (stepType === 'mqtt_publish') {
      let parsedPayload: any = stepForm.value.mqtt_payload
      try { parsedPayload = JSON.parse(stepForm.value.mqtt_payload) } catch { /* keep str */ }
      stepConfigPayload = {
        type: 'mqtt_publish',
        broker: stepForm.value.mqtt_broker,
        topic: stepForm.value.mqtt_topic,
        payload: parsedPayload,
        qos: stepForm.value.mqtt_qos,
        retain: stepForm.value.mqtt_retain,
        client_id: stepForm.value.mqtt_client_id || undefined,
        username: stepForm.value.mqtt_username || undefined,
        password: stepForm.value.mqtt_password || undefined,
        ca_cert_id: stepForm.value.mqtt_ca_cert_id || undefined,
        client_cert_id: stepForm.value.mqtt_client_cert_id || undefined,
        client_key_id: stepForm.value.mqtt_client_key_id || undefined,
        tls_insecure: stepForm.value.mqtt_tls_insecure || undefined,
      }
    } else if (stepType === 'mqtt_pub_sub') {
      let parsedPayload: any = stepForm.value.mqtt_payload
      try { parsedPayload = JSON.parse(stepForm.value.mqtt_payload) } catch { /* keep str */ }
      stepConfigPayload = {
        type: 'mqtt_pub_sub',
        broker: stepForm.value.mqtt_broker,
        pub_topic: stepForm.value.mqtt_pub_topic || stepForm.value.mqtt_topic,
        pub_payload: parsedPayload,
        pub_qos: stepForm.value.mqtt_qos,
        pub_retain: stepForm.value.mqtt_retain,
        sub_topic: stepForm.value.mqtt_sub_topic,
        sub_qos: stepForm.value.mqtt_sub_qos ?? 1,
        timeout_seconds: stepForm.value.mqtt_timeout_seconds || 30,
        client_id: stepForm.value.mqtt_client_id || undefined,
        username: stepForm.value.mqtt_username || undefined,
        password: stepForm.value.mqtt_password || undefined,
        ca_cert_id: stepForm.value.mqtt_ca_cert_id || undefined,
        client_cert_id: stepForm.value.mqtt_client_cert_id || undefined,
        client_key_id: stepForm.value.mqtt_client_key_id || undefined,
        tls_insecure: stepForm.value.mqtt_tls_insecure || undefined,
      }
    } else if (stepType === 'mqtt_subscribe') {
      stepConfigPayload = {
        type: 'mqtt_subscribe',
        broker: stepForm.value.mqtt_broker,
        topic: stepForm.value.mqtt_topic,
        qos: stepForm.value.mqtt_qos,
        client_id: stepForm.value.mqtt_client_id || undefined,
        username: stepForm.value.mqtt_username || undefined,
        password: stepForm.value.mqtt_password || undefined,
        ca_cert_id: stepForm.value.mqtt_ca_cert_id || undefined,
        client_cert_id: stepForm.value.mqtt_client_cert_id || undefined,
        client_key_id: stepForm.value.mqtt_client_key_id || undefined,
        tls_insecure: stepForm.value.mqtt_tls_insecure || undefined,
      }
    } else if (stepType === 'mqtt_wait') {
      stepConfigPayload = {
        type: 'mqtt_wait',
        topic: stepForm.value.mqtt_topic,
        timeout_seconds: stepForm.value.mqtt_timeout_seconds || 30,
      }
    }
  } else {
    const headersObj: Record<string, string> = {}
    stepForm.value.headers.forEach(h => { if (h.key) headersObj[h.key] = h.value })
    const paramsObj: Record<string, string> = {}
    stepForm.value.params.forEach(p => { if (p.key) paramsObj[p.key] = p.value })

    let parsedBody: any = stepForm.value.body
    let bodyFiles: { field_name: string; file_id: string }[] | undefined
    if (stepForm.value.body_type === 'json' && stepForm.value.body) {
      try { parsedBody = JSON.parse(stepForm.value.body) } catch { /* keep as string */ }
    } else if (stepForm.value.body_type === 'form') {
      const b: Record<string, any> = {}
      stepForm.value.body_form.forEach(v => { if (v.key) b[v.key] = v.value })
      parsedBody = b
    } else if (stepForm.value.body_type === 'multipart') {
      const b: Record<string, any> = {}
      stepForm.value.body_form.forEach(v => { if (v.key) b[v.key] = v.value })
      parsedBody = b
      bodyFiles = stepForm.value.body_files
        .filter(f => f.fileId && f.key)
        .map(f => ({ field_name: f.key, file_id: f.fileId! }))
    }

    stepConfigPayload = {
      type: 'http',
      method: stepForm.value.method,
      url: stepForm.value.url,
      headers: headersObj,
      params: paramsObj,
      body: stepForm.value.body_type !== 'none' ? parsedBody : undefined,
      body_type: stepForm.value.body_type,
      body_files: bodyFiles,
      verify_ssl: stepForm.value.verify_ssl,
      is_stream: stepForm.value.is_stream,
    }
  }

  const payload: any = {
    scenario_id: scenarioId.value,
    name: stepForm.value.name,
    step_type: stepType,
    asset_id: stepFormMode.value === 'asset' ? (stepForm.value.asset_id || null) : null,
    order_index: isCreatingStep.value ? steps.value.length : (editingStep.value?.order_index ?? 0),
    enabled: true,
    step_config: stepConfigPayload,
    extractors: stepForm.value.extractors.map((e: any) => ({
      name: e.name || '',
      path: e.path || e.expression || '',
      expression: e.path || e.expression || '',
      source: e.source || 'body',
      extractor_type: e.type || e.extractor_type || 'jsonpath',
      type: e.type || e.extractor_type || 'jsonpath',
    })),
    assertions: stepForm.value.assertions.filter(a => a.enabled && a.field).map((a: any) => normalizeAssertionToPayload(a)),
    pre_script: stepForm.value.pre_script || undefined,
    post_script: stepForm.value.post_script || undefined,
    is_run_once: stepForm.value.is_run_once,
  }

  try {
    if (isCreatingStep.value) {
      await stepApi.create(payload)
      message.success('步骤已添加')
    } else {
      await stepApi.update(editingStep.value.id, payload)
      message.success('步骤已更新')
    }
    stepModalVisible.value = false
    loadSteps(true)
  } catch (e: any) {
    message.error(e.response?.data?.detail || '操作失败')
  }
}

function handleDeleteStep(step: any) {
  Modal.confirm({
    title: '删除步骤',
    content: `确定删除步骤「${step.name}」？`,
    okType: 'danger',
    async onOk() {
      try {
        await stepApi.delete(step.id)
        message.success('删除成功')
        loadSteps(true)
      } catch { message.error('删除失败') }
    },
  })
}

// ============== 批量删除步骤 ==============
function toggleStepSelected(id: string, checked: boolean) {
  selectedStepIds.value = checked
    ? Array.from(new Set([...selectedStepIds.value, id]))
    : selectedStepIds.value.filter(x => x !== id)
}
function toggleSelectAll(checked?: boolean) {
  const allIds = steps.value.map((s: any) => s.id)
  const wantAll = checked !== undefined ? checked : selectedStepIds.value.length !== allIds.length
  selectedStepIds.value = wantAll ? allIds : []
}
function handleBatchDeleteSteps() {
  const count = selectedStepIds.value.length
  if (count === 0) return
  Modal.confirm({
    title: '批量删除步骤',
    content: `确定删除选中的 ${count} 个步骤？删除后不可恢复。`,
    okType: 'danger',
    async onOk() {
      const ids = [...selectedStepIds.value]
      const failed: string[] = []
      for (const id of ids) {
        try { await stepApi.delete(id) } catch { failed.push(id) }
      }
      const deleted = ids.length - failed.length
      selectedStepIds.value = []
      await loadSteps(true)
      if (failed.length === 0) message.success(`已删除 ${deleted} 个步骤`)
      else message.warning(`已删除 ${deleted} 个步骤，${failed.length} 个删除失败`)
    },
  })
}

async function handleRun() {
  running.value = true
  executionStatus.value = 'running'
  executionLogs.value = ['🚀 开始执行场景...']
  try {
    // 场景自配环境 > 顶部选择的环境(他人 dev 场景不传本人顶部环境) > 后端激活环境兜底
    const isOtherDev = settingsForm.value.space === 'dev' && !!scenarioOwnerId.value && scenarioOwnerId.value !== currentUserId.value
    const envId = scenarioEnvironmentId.value || (isOtherDev ? undefined : selectedEnvId.value)
    const trimmedTok = tempToken.value.trim()
    const matchSelectedEnv = !isOtherDev && (!scenarioEnvironmentId.value || scenarioEnvironmentId.value === selectedEnvId.value)
    const vars = (matchSelectedEnv && trimmedTok) ? { token: trimmedTok, auth_token: trimmedTok } : {}
    const res: any = await scenarioApi.execute(scenarioId.value, envId, vars, refreshTokenBeforeRun.value)
    executionLogs.value.push(`✅ 执行已启动，execution_id: ${res.execution_id || res.id || ''}`)
    executionStatus.value = 'success'
    message.success('执行已启动')
  } catch (e: any) {
    const err = e.response?.data?.detail || e.message
    executionLogs.value.push(`❌ 执行失败: ${err}`)
    executionStatus.value = 'failed'
    message.error('执行失败: ' + err)
  } finally {
    running.value = false
  }
}

const METHODS = ['GET', 'POST', 'PUT', 'DELETE', 'PATCH', 'HEAD', 'OPTIONS']
const methodColors: Record<string, string> = {
  GET: '#52c41a', POST: '#1890ff', PUT: '#faad14', DELETE: '#ff4d4f',
  PATCH: '#722ed1', HEAD: '#13c2c2', OPTIONS: '#8c8c8c'
}
</script>

<template>
  <div class="scenario-editor">
    <!-- 顶部导航 -->
    <div class="page-header">
      <div class="header-left">
        <a-button @click="handleBack"><ArrowLeftOutlined /> 返回</a-button>
        <div class="title-block">
          <h2>{{ scenarioName || '加载中...' }}</h2>
          <a-tag :color="settingsForm.space === 'dev' ? 'orange' : settingsForm.space === 'test' ? 'green' : 'blue'">
            {{ settingsForm.space === 'dev' ? '开发空间' : settingsForm.space === 'test' ? '测试空间' : '基线空间' }}
          </a-tag>
          <a-tag v-if="settingsForm.space === 'dev' && scenarioOwnerName" color="default">归属人: {{ scenarioOwnerName }}</a-tag>
          <a-tag v-if="!canEdit" color="warning"><LockOutlined /> 只读查看</a-tag>
          <a-tag color="blue">{{ steps.length }} 个步骤</a-tag>
          <a-tag color="green">{{ interfaceCount }} 个接口</a-tag>
          <a-tag v-if="settingsForm.is_perf_test" color="orange">压测模式</a-tag>
          <a-tag v-else color="purple">{{ estimatedCaseCount }} 个用例</a-tag>
          <span v-if="scenarioCreatedAt" style="font-size: 12px; color: #8c8c8c; margin-left: 10px;">
            创建于: {{ dayjs(scenarioCreatedAt).format('YYYY-MM-DD HH:mm:ss') }}
          </span>
        </div>
      </div>
      <a-space>
        <EnvironmentSelector
          v-if="!(settingsForm.space === 'dev' && scenarioOwnerId && scenarioOwnerId !== currentUserId)"
          v-model="selectedEnvId"
          :space="settingsForm.space"
          size="middle"
          width="200px"
          @change="handleEnvChange"
        />
        <EnvTokenControl
          v-if="!(settingsForm.space === 'dev' && scenarioOwnerId && scenarioOwnerId !== currentUserId)"
          :env-info="selectedEnvInfo"
          v-model:refresh-token="refreshTokenBeforeRun"
          v-model:temp-token="tempToken"
        />
        <a-button @click="handleOpenSettings" style="color:#faad14; border-color:#faad14">
          <SettingOutlined /> {{ canEdit ? '场景设置' : '查看设置' }}
        </a-button>
        <a-button v-if="canEdit" @click="handleOpenAssetImport" style="background:#13c2c2; color:#fff; border:none">
          <ApiOutlined /> 导入资产
        </a-button>
        <a-button v-if="canEdit" @click="handleAddStep" type="dashed">
          <PlusOutlined /> 添加步骤
        </a-button>
        <a-button type="primary" @click="handleRun" :loading="running">
          <PlayCircleOutlined /> 执行场景
        </a-button>
      </a-space>
    </div>

    <div class="editor-body">
      <!-- 左侧步骤列表 -->
      <div class="steps-panel">
        <a-card title="📋 步骤列表" :loading="loadingSteps" class="steps-card">
          <template #extra>
            <a-space v-if="canEdit && steps.length > 0" size="small">
              <a-checkbox
                :checked="selectedStepIds.length > 0 && selectedStepIds.length === steps.length"
                :indeterminate="selectedStepIds.length > 0 && selectedStepIds.length < steps.length"
                @change="(e: any) => toggleSelectAll(e.target.checked)"
              >全选</a-checkbox>
              <a-button v-if="selectedStepIds.length > 0" size="small" danger @click="handleBatchDeleteSteps">
                <DeleteOutlined /> 批量删除({{ selectedStepIds.length }})
              </a-button>
            </a-space>
          </template>
          <a-empty v-if="steps.length === 0" :description="canEdit ? '暂无步骤，点击「添加步骤」开始编排' : '暂无步骤'" />

          <!-- 步骤列头：接口与请求 / 用例名称 / 备注（复用 .step-item 的 flex 结构保证列宽对齐） -->
          <div v-if="steps.length > 0" class="step-item step-column-header">
            <span v-if="canEdit" class="hdr-checkbox"></span>
            <span v-if="canEdit" class="hdr-drag"></span>
            <span class="hdr-index"></span>
            <div class="step-info">
              <div class="col-interface header-col">接口 / 请求</div>
              <div class="col-case header-col">用例名称</div>
              <div class="col-remark header-col">备注</div>
            </div>
            <span class="hdr-actions"></span>
          </div>

          <draggable
            v-model="steps"
            @end="handleDragEnd"
            item-key="id"
            handle=".drag-handle"
            :disabled="!canEdit"
            class="steps-drag-list"
          >
            <template #item="{ element: step, index: idx }">
              <div class="step-item">
                <a-checkbox
                  v-if="canEdit"
                  class="step-checkbox"
                  :checked="selectedStepIds.includes(step.id)"
                  @change="(e: any) => toggleStepSelected(step.id, e.target.checked)"
                />
                <div v-if="canEdit" class="drag-handle" title="按住拖动以排序" style="cursor: move; padding: 0 4px; color: rgba(255,255,255,0.3); font-size: 14px;">
                  ☰
                </div>
                <div class="step-index">{{ idx + 1 }}</div>
                <div class="step-info">
                  <!-- 第一列：接口名称与请求信息（ID 放名称右侧，请求方式与 URL 独占第二行居左） -->
                  <div class="col-interface">
                    <div class="step-interface-head">
                      <span class="step-interface-title" :title="stepInterfaceName(step)">{{ stepInterfaceName(step) }}</span>
                      <a-typography-text
                        v-if="step.asset_id"
                        :copyable="{ text: step.asset_id.substring(0, 8) }"
                        style="font-family: monospace; font-size: 11px; color: #8c8c8c; flex-shrink: 0;"
                      >ID {{ step.asset_id.substring(0, 8) }}</a-typography-text>
                    </div>
                    <div class="step-meta">
                      <template v-if="step.step_type === 'mqtt_publish'">
                        <a-tag color="cyan" style="font-size:11px;padding:0 5px; flex-shrink: 0;">PUBLISH</a-tag>
                        <span class="step-url" :title="step.step_config?.topic || ''">Topic: {{ step.step_config?.topic || '' }} ({{ step.step_config?.broker || '' }})</span>
                      </template>
                      <template v-else-if="step.step_type === 'mqtt_subscribe'">
                        <a-tag color="purple" style="font-size:11px;padding:0 5px; flex-shrink: 0;">SUBSCRIBE</a-tag>
                        <span class="step-url" :title="step.step_config?.topic || ''">Topic: {{ step.step_config?.topic || '' }} ({{ step.step_config?.broker || '' }})</span>
                      </template>
                      <template v-else-if="step.step_type === 'mqtt_wait'">
                        <a-tag color="orange" style="font-size:11px;padding:0 5px; flex-shrink: 0;">WAIT MSG</a-tag>
                        <span class="step-url" :title="step.step_config?.topic || ''">Topic: {{ step.step_config?.topic || '' }} (Timeout: {{ step.step_config?.timeout_seconds || 30 }}s)</span>
                      </template>
                      <template v-else-if="step.step_type === 'mqtt_pub_sub'">
                        <a-tag color="blue" style="font-size:11px;padding:0 5px; flex-shrink: 0;">PUB & SUB</a-tag>
                        <span class="step-url" :title="step.step_config?.pub_topic || ''">Pub: {{ step.step_config?.pub_topic || step.step_config?.topic || '' }} ➔ Sub: {{ step.step_config?.sub_topic || '' }}</span>
                      </template>
                      <template v-else>
                        <a-tag :color="methodColors[step.step_config?.method] || '#8c8c8c'" style="font-size:11px;padding:0 5px; flex-shrink: 0; font-weight: 600;">
                          {{ step.step_config?.method || 'HTTP' }}
                        </a-tag>
                        <span class="step-url" :title="step.step_config?.url">{{ step.step_config?.url || '' }}</span>
                      </template>
                      <a-tag v-if="step.is_run_once" color="orange" style="font-size:10px; padding:0 4px; margin-left: 4px; flex-shrink: 0;">
                        仅执行一次
                      </a-tag>
                    </div>
                  </div>

                  <!-- 第二列：用例名称 -->
                  <div class="col-case">
                    <span class="step-case-name" :title="stepCaseName(step)">{{ stepCaseName(step) || '-' }}</span>
                  </div>

                  <!-- 第三列：备注 -->
                  <div class="col-remark">
                    <span class="step-remark" :title="stepRemark(step)">{{ stepRemark(step) || '-' }}</span>
                  </div>
                </div>
                <div class="step-actions">
                  <a-button type="text" size="small" :title="canEdit ? '编辑步骤' : '查看步骤'" @click="handleEditStep(step)"><SettingOutlined /></a-button>
                  <a-button v-if="canEdit" type="text" size="small" danger @click="handleDeleteStep(step)"><DeleteOutlined /></a-button>
                </div>
              </div>
            </template>
          </draggable>
        </a-card>
      </div>

      <!-- 右侧执行日志 -->
      <div class="log-panel">
        <a-card title="🖥️ 执行日志" class="log-card">
          <div class="exec-status" v-if="executionStatus !== 'idle'">
            <a-tag :color="executionStatus === 'running' ? 'blue' : executionStatus === 'success' ? 'green' : 'red'">
              {{ { running: '执行中', success: '执行成功', failed: '执行失败' }[executionStatus] }}
            </a-tag>
          </div>
          <div class="log-output" v-if="executionLogs.length > 0">
            <div v-for="(log, i) in executionLogs" :key="i" class="log-line">{{ log }}</div>
          </div>
          <a-empty v-else description="点击「执行场景」查看日志" :image-size="40" />
        </a-card>
      </div>
    </div>

    <!-- 步骤编辑弹窗 -->
    <a-modal
      v-model:open="stepModalVisible"
      :title="!canEdit ? '查看步骤（只读）' : (isCreatingStep ? '添加步骤' : '编辑步骤')"
      width="760px"
      @ok="handleSaveStep"
      ok-text="保存步骤"
      :ok-button-props="{ style: canEdit ? {} : { display: 'none' } }"
    >
      <a-form layout="vertical" :disabled="!canEdit">
        <a-form-item label="步骤名称" required>
          <a-input v-model:value="stepForm.name" placeholder="步骤名称" />
        </a-form-item>

        <a-form-item label="接口来源">
          <a-radio-group v-model:value="stepFormMode" button-style="solid" size="small">
            <a-radio-button value="manual"><ApiOutlined /> 手动输入</a-radio-button>
            <a-radio-button value="asset">🗂️ 选择资产库</a-radio-button>
          </a-radio-group>
        </a-form-item>

        <!-- 从资产选择 -->
        <a-form-item v-if="stepFormMode === 'asset'" label="选择接口资产">
          <a-space style="margin-bottom: 8px">
            <a-select v-model:value="assetFilterProjectId" placeholder="按项目筛选" allow-clear style="width: 160px" size="small">
              <a-select-option v-for="p in visibleFilterProjects" :key="p.id" :value="p.id">{{ p.name }}</a-select-option>
            </a-select>
            <a-select v-model:value="assetFilterModuleId" placeholder="按模块筛选" allow-clear style="width: 160px" size="small">
              <a-select-option v-for="m in filterModuleOptions" :key="m.id" :value="m.id">{{ m.name }}</a-select-option>
            </a-select>
            <a-select
              v-model:value="assetFilterTag"
              mode="tags"
              :options="presetTagOptions"
              show-search
              allow-clear
              placeholder="按标签筛选"
              style="width: 160px"
              size="small"
            />
            <a-select v-model:value="assetFilterCaseType" placeholder="按用例类型筛选" allow-clear style="width: 140px" size="small">
              <a-select-option v-for="opt in caseTypeOptions" :key="opt.value" :value="opt.value">{{ opt.label }}</a-select-option>
            </a-select>
          </a-space>
          <a-select
            v-model:value="stepForm.asset_id"
            placeholder="选择接口资产（会自动填充配置）"
            show-search
            :loading="assetsLoading"
            :filter-option="(input: string, option: any) => (option.label || '').toLowerCase().includes(input.toLowerCase())"
            @change="handleAssetSelected"
            allow-clear
          >
            <a-select-option v-for="a in filteredAssets" :key="a.id" :value="a.id" :label="assetDisplayLabel(a)">
              <a-tag v-if="a.protocol_type === 'mqtt'" color="cyan" style="font-size:10px;padding:0 4px">
                MQTT
              </a-tag>
              <a-tag v-else :color="methodColors[a.config?.method] || '#8c8c8c'" style="font-size:10px;padding:0 4px">
                {{ a.config?.method || 'HTTP' }}
              </a-tag>
              {{ assetDisplayLabel(a) }}
            </a-select-option>
          </a-select>
        </a-form-item>

        <a-form-item label="步骤类型" required>
          <a-select v-model:value="stepForm.step_type" style="width: 100%" :disabled="stepFormMode === 'asset'">
            <a-select-option value="http">HTTP 请求</a-select-option>
            <a-select-option value="mqtt_publish">MQTT 发布 (Publish)</a-select-option>
            <a-select-option value="mqtt_subscribe">MQTT 订阅 (Subscribe)</a-select-option>
            <a-select-option value="mqtt_wait">MQTT 等待消息 (Wait Message)</a-select-option>
            <a-select-option value="mqtt_pub_sub">MQTT 发布并等待回复 (Pub & Sub)</a-select-option>
          </a-select>
        </a-form-item>

        <!-- HTTP 配置 -->
        <div v-if="stepForm.step_type === 'http'">
          <a-row :gutter="8">
            <a-col :span="5">
              <a-form-item label="方法">
                <a-select v-model:value="stepForm.method" style="width:100%">
                  <a-select-option v-for="m in METHODS" :key="m" :value="m">
                    <span :style="{ color: methodColors[m] }">{{ m }}</span>
                  </a-select-option>
                </a-select>
              </a-form-item>
            </a-col>
            <a-col :span="19">
              <a-form-item label="URL">
                <a-input v-model:value="stepForm.url" placeholder="https://api.example.com/endpoint">
                  <template #suffix>
                    <a-checkbox v-model:checked="stepForm.verify_ssl">SSL 校验</a-checkbox>
                  </template>
                </a-input>
              </a-form-item>
            </a-col>
          </a-row>
          <a-form-item label="流式响应">
            <a-switch v-model:checked="stepForm.is_stream" />
            <span style="margin-left: 10px; color: #8c8c8c">开启后按 SSE/Stream 方式读取响应，压测报告会记录首字延迟(TTFB)与出字速度</span>
          </a-form-item>
        </div>

        <!-- MQTT 发布与订阅配置 -->
        <div v-else-if="['mqtt_publish', 'mqtt_subscribe', 'mqtt_pub_sub'].includes(stepForm.step_type)">
          <a-row :gutter="16">
            <a-col :span="12">
              <a-form-item label="Broker 地址" required>
                <a-input v-model:value="stepForm.mqtt_broker" placeholder="mqtts://broker.example.com:8883" />
              </a-form-item>
            </a-col>
            <a-col :span="12">
              <a-form-item label="客户端 ID (Client ID)">
                <a-input v-model:value="stepForm.mqtt_client_id" placeholder="可不填，默认为随机 UUID" />
              </a-form-item>
            </a-col>
          </a-row>

          <template v-if="stepForm.step_type === 'mqtt_pub_sub'">
            <a-divider style="margin: 10px 0; font-size: 13px">⬆️ 发布配置 (Publish)</a-divider>
            <a-row :gutter="16">
              <a-col :span="16">
                <a-form-item label="发布 Topic" required>
                  <a-input v-model:value="stepForm.mqtt_pub_topic" placeholder="device/control" />
                </a-form-item>
              </a-col>
              <a-col :span="8">
                <a-form-item label="发布 QoS">
                  <a-select v-model:value="stepForm.mqtt_qos" style="width:100%">
                    <a-select-option :value="0">0</a-select-option>
                    <a-select-option :value="1">1</a-select-option>
                    <a-select-option :value="2">2</a-select-option>
                  </a-select>
                </a-form-item>
              </a-col>
            </a-row>
            <a-form-item label="Payload (消息体)">
              <a-textarea v-model:value="stepForm.mqtt_payload" placeholder="请输入 JSON 或文本 Payload" :rows="4" style="font-family: monospace" />
              <a-checkbox v-model:checked="stepForm.mqtt_retain" style="margin-top: 8px">Retain (保留消息)</a-checkbox>
            </a-form-item>

            <a-divider style="margin: 10px 0; font-size: 13px">⬇️ 接收与等待配置 (Subscribe/Wait)</a-divider>
            <a-row :gutter="16">
              <a-col :span="12">
                <a-form-item label="订阅 Topic" required>
                  <a-input v-model:value="stepForm.mqtt_sub_topic" placeholder="device/status" />
                </a-form-item>
              </a-col>
              <a-col :span="6">
                <a-form-item label="订阅 QoS">
                  <a-select v-model:value="stepForm.mqtt_sub_qos" style="width:100%">
                    <a-select-option :value="0">0</a-select-option>
                    <a-select-option :value="1">1</a-select-option>
                    <a-select-option :value="2">2</a-select-option>
                  </a-select>
                </a-form-item>
              </a-col>
              <a-col :span="6">
                <a-form-item label="等待超时时间 (秒)">
                  <a-input-number v-model:value="stepForm.mqtt_timeout_seconds" :min="1" style="width: 100%" />
                </a-form-item>
              </a-col>
            </a-row>
          </template>

          <template v-else>
            <a-row :gutter="16">
              <a-col :span="16">
                <a-form-item label="Topic (主题)" required>
                  <a-input v-model:value="stepForm.mqtt_topic" placeholder="device/control" />
                </a-form-item>
              </a-col>
              <a-col :span="8">
                <a-form-item label="QoS">
                  <a-select v-model:value="stepForm.mqtt_qos" style="width:100%">
                    <a-select-option :value="0">0 (最多一次)</a-select-option>
                    <a-select-option :value="1">1 (至少一次)</a-select-option>
                    <a-select-option :value="2">2 (只有一次)</a-select-option>
                  </a-select>
                </a-form-item>
              </a-col>
            </a-row>

            <!-- Payload (仅发布) -->
            <a-form-item v-if="stepForm.step_type === 'mqtt_publish'" label="Payload (消息体)">
              <a-textarea v-model:value="stepForm.mqtt_payload" placeholder="请输入 JSON 或文本 Payload" :rows="4" style="font-family: monospace" />
              <a-checkbox v-model:checked="stepForm.mqtt_retain" style="margin-top: 8px">Retain (保留消息)</a-checkbox>
            </a-form-item>
          </template>

          <!-- 身份认证与安全设置 (mTLS / TLS) -->
          <a-collapse size="small" style="margin-bottom: 16px">
            <a-collapse-panel key="security" header="🔒 身份认证与安全设置 (mTLS / TLS)">
              <a-row :gutter="16">
                <a-col :span="12">
                  <a-form-item label="用户名 (Username)">
                    <a-input v-model:value="stepForm.mqtt_username" placeholder="Username" />
                  </a-form-item>
                </a-col>
                <a-col :span="12">
                  <a-form-item label="密码 (Password)">
                    <a-input-password v-model:value="stepForm.mqtt_password" placeholder="Password" />
                  </a-form-item>
                </a-col>
              </a-row>

              <a-row :gutter="16">
                <a-col :span="8">
                  <a-form-item label="CA 证书">
                    <a-select v-model:value="stepForm.mqtt_ca_cert_id" placeholder="CA 证书" allow-clear style="width: 100%">
                      <a-select-option v-for="c in certificatesList.filter((x: any) => x.cert_type === 'ca')" :key="c.id" :value="c.id">
                        {{ c.name }}
                      </a-select-option>
                    </a-select>
                  </a-form-item>
                </a-col>
                <a-col :span="8">
                  <a-form-item label="客户端证书">
                    <a-select v-model:value="stepForm.mqtt_client_cert_id" placeholder="Client Cert" allow-clear style="width: 100%">
                      <a-select-option v-for="c in certificatesList.filter((x: any) => x.cert_type === 'client_cert')" :key="c.id" :value="c.id">
                        {{ c.name }}
                      </a-select-option>
                    </a-select>
                  </a-form-item>
                </a-col>
                <a-col :span="8">
                  <a-form-item label="客户端私钥">
                    <a-select v-model:value="stepForm.mqtt_client_key_id" placeholder="Client Key" allow-clear style="width: 100%">
                      <a-select-option v-for="c in certificatesList.filter((x: any) => x.cert_type === 'client_key')" :key="c.id" :value="c.id">
                        {{ c.name }}
                      </a-select-option>
                    </a-select>
                  </a-form-item>
                </a-col>
              </a-row>

              <a-form-item label="忽略证书校验 (Insecure TLS)" style="margin-top: 8px">
                <a-switch v-model:checked="stepForm.mqtt_tls_insecure" />
              </a-form-item>
            </a-collapse-panel>
          </a-collapse>
        </div>

        <!-- MQTT 等待消息配置 -->
        <div v-else-if="stepForm.step_type === 'mqtt_wait'">
          <a-row :gutter="16">
            <a-col :span="16">
              <a-form-item label="Topic (等待此主题消息)" required>
                <a-input v-model:value="stepForm.mqtt_topic" placeholder="device/status" />
              </a-form-item>
            </a-col>
            <a-col :span="8">
              <a-form-item label="超时时间 (秒)">
                <a-input-number v-model:value="stepForm.mqtt_timeout_seconds" :min="1" style="width: 100%" />
              </a-form-item>
            </a-col>
          </a-row>
        </div>

        <a-row :gutter="8" style="margin-top: 12px">
          <a-col :span="24">
            <a-form-item label="启用状态" v-if="stepForm.step_type === 'http'">
              <a-switch v-model:checked="stepForm.verify_ssl" checked-children="SSL 验证开启" un-checked-children="SSL 验证关闭" />
              <a-checkbox v-model:checked="stepForm.is_run_once" style="margin-left: 20px">
                仅执行一次 (不受 DDT 循环影响)
              </a-checkbox>
            </a-form-item>
            <a-form-item label="配置选项" v-else>
              <a-checkbox v-model:checked="stepForm.is_run_once">
                仅执行一次 (不受 DDT 循环影响)
              </a-checkbox>
            </a-form-item>
          </a-col>
        </a-row>

        <a-tabs size="small" style="margin-top: 12px">
          <!-- HTTP 专属标签页 -->
          <template v-if="stepForm.step_type === 'http'">
            <!-- 请求参数 -->
            <a-tab-pane key="params" tab="Query 参数">
              <div v-for="(p, i) in stepForm.params" :key="i" style="display:flex;gap:8px;margin-bottom:6px">
                <a-input v-model:value="p.key" placeholder="Key" style="flex:1" size="small" />
                <a-input v-model:value="p.value" placeholder="Value" style="flex:1" size="small" />
                <a-button type="text" danger size="small" @click="stepForm.params.splice(i, 1)"><DeleteOutlined /></a-button>
              </div>
              <a-button size="small" @click="stepForm.params.push({ key: '', value: '' })"><PlusOutlined /> 添加参数</a-button>
            </a-tab-pane>

            <!-- 请求头 -->
            <a-tab-pane key="headers" tab="Headers">
              <div v-for="(h, i) in stepForm.headers" :key="i" style="display:flex;gap:8px;margin-bottom:6px">
                <a-input v-model:value="h.key" placeholder="Header Key" style="flex:1" size="small" />
                <a-input v-model:value="h.value" placeholder="Value" style="flex:1" size="small" />
                <a-button type="text" danger size="small" @click="stepForm.headers.splice(i, 1)"><DeleteOutlined /></a-button>
              </div>
              <a-button size="small" @click="stepForm.headers.push({ key: '', value: '' })"><PlusOutlined /> 添加 Header</a-button>
            </a-tab-pane>

            <!-- 请求体 -->
            <a-tab-pane key="body" tab="Body">
              <a-radio-group v-model:value="stepForm.body_type" size="small" style="margin-bottom:8px">
                <a-radio-button value="none">None</a-radio-button>
                <a-radio-button value="json">JSON</a-radio-button>
                <a-radio-button value="form">Form</a-radio-button>
                <a-radio-button value="multipart">文件上传</a-radio-button>
                <a-radio-button value="raw">Raw</a-radio-button>
              </a-radio-group>
              <a-textarea
                v-if="stepForm.body_type === 'json' || stepForm.body_type === 'raw'"
                v-model:value="stepForm.body"
                placeholder="请求体内容"
                :rows="4"
                style="font-family: monospace; font-size: 12px"
              />
              <div v-if="stepForm.body_type === 'form'" class="kv-editor" style="margin-top: 8px">
                <div v-for="(p, i) in stepForm.body_form" :key="i" style="display:flex;gap:8px;margin-bottom:6px">
                  <a-input v-model:value="p.key" placeholder="Key" style="flex:1" size="small" />
                  <a-input v-model:value="p.value" placeholder="Value" style="flex:1" size="small" />
                  <a-button type="text" danger size="small" @click="stepForm.body_form.splice(i, 1)"><DeleteOutlined /></a-button>
                </div>
                <a-button size="small" @click="stepForm.body_form.push({ key: '', value: '' })"><PlusOutlined /> 添加表单项</a-button>
              </div>
              <template v-if="stepForm.body_type === 'multipart'">
                <div style="font-size: 12px; color: #8c8c8c; margin-top: 8px">文本字段</div>
                <div class="kv-editor" style="margin-top: 4px">
                  <div v-for="(p, i) in stepForm.body_form" :key="i" style="display:flex;gap:8px;margin-bottom:6px">
                    <a-input v-model:value="p.key" placeholder="Key" style="flex:1" size="small" />
                    <a-input v-model:value="p.value" placeholder="Value" style="flex:1" size="small" />
                    <a-button type="text" danger size="small" @click="stepForm.body_form.splice(i, 1)"><DeleteOutlined /></a-button>
                  </div>
                  <a-button size="small" @click="stepForm.body_form.push({ key: '', value: '' })"><PlusOutlined /> 添加表单项</a-button>
                </div>
                <div style="font-size: 12px; color: #8c8c8c; margin-top: 12px">文件字段</div>
                <div class="kv-editor" style="margin-top: 4px">
                  <div v-for="(f, i) in stepForm.body_files" :key="i" style="display:flex;gap:8px;margin-bottom:6px;align-items:center">
                    <a-input v-model:value="f.key" placeholder="字段名,如 file" size="small" style="width: 140px" />
                    <a-upload :show-upload-list="false" :before-upload="(file: File) => handleUploadBodyFile(f, file)">
                      <a-button size="small" :loading="f.uploading"><UploadOutlined /> {{ f.filename || '选择文件' }}</a-button>
                    </a-upload>
                    <a-button type="text" danger size="small" @click="stepForm.body_files.splice(i, 1)"><DeleteOutlined /></a-button>
                  </div>
                  <a-button size="small" @click="stepForm.body_files.push({ key: '' })"><PlusOutlined /> 添加文件字段</a-button>
                </div>
              </template>
            </a-tab-pane>
          </template>

          <!-- 断言 -->
          <a-tab-pane key="assert" tab="断言">
            <div v-for="(a, i) in stepForm.assertions" :key="i" style="display:flex;gap:8px;margin-bottom:6px;align-items:center">
              <a-checkbox v-model:checked="a.enabled" />
              <a-input v-model:value="a.field" :placeholder="stepForm.step_type === 'http' ? 'status_code / $.data.id' : '$.topic / $.payload.state'" style="width:35%" size="small" />
              <a-select v-model:value="a.operator" size="small" style="width:100px">
                <a-select-option value="eq">等于</a-select-option>
                <a-select-option value="ne">不等于</a-select-option>
                <a-select-option value="contains">包含</a-select-option>
                <a-select-option value="not_contains">不包含</a-select-option>
                <a-select-option value="gt">大于</a-select-option>
                <a-select-option value="lt">小于</a-select-option>
                <a-select-option value="exists">存在</a-select-option>
                <a-select-option value="not_exists">不存在</a-select-option>
                <a-select-option value="is_null">为null</a-select-option>
                <a-select-option value="not_null">非null</a-select-option>
                <a-select-option value="is_empty">为空</a-select-option>
              </a-select>
              <a-input v-if="!['exists', 'not_exists', 'is_null', 'not_null', 'is_empty'].includes(a.operator)" v-model:value="a.expected" placeholder="期望值" style="flex:1" size="small" />
              <a-button type="text" danger size="small" @click="stepForm.assertions.splice(i, 1)"><DeleteOutlined /></a-button>
            </div>
            <a-button size="small" @click="stepForm.assertions.push({ field: stepForm.step_type === 'http' ? 'status_code' : '$.payload', operator: 'eq', expected: '', enabled: true })">
              <PlusOutlined /> 添加断言
            </a-button>
          </a-tab-pane>

          <!-- 变量提取 -->
          <a-tab-pane key="extract" tab="变量提取">
            <div v-for="(e, i) in stepForm.extractors" :key="i" style="display:flex;gap:8px;margin-bottom:6px">
              <a-input v-model:value="e.name" placeholder="变量名" style="width:120px" size="small" />
              <a-select v-model:value="e.type" placeholder="类型" style="width:100px" size="small">
                <a-select-option value="jsonpath">JSONPath</a-select-option>
                <a-select-option value="regex">正则</a-select-option>
                <a-select-option value="header" v-if="stepForm.step_type === 'http'">Header</a-select-option>
              </a-select>
              <a-select v-model:value="e.source" placeholder="来源" style="width:100px" size="small">
                <a-select-option value="body">Body</a-select-option>
                <a-select-option value="header" v-if="stepForm.step_type === 'http'">Header</a-select-option>
              </a-select>
              <a-input v-model:value="e.path" :placeholder="stepForm.step_type === 'http' ? '提取表达式 ($.data.token)' : '提取表达式 ($.payload.uid)'" style="flex:1" size="small" />
              <a-button type="text" danger size="small" @click="stepForm.extractors.splice(i, 1)"><DeleteOutlined /></a-button>
            </div>
            <a-button size="small" @click="stepForm.extractors.push({ name: '', source: 'body', path: '', type: 'jsonpath' })">
              <PlusOutlined /> 添加提取器
            </a-button>
          </a-tab-pane>

          <!-- 前置脚本 -->
          <a-tab-pane key="pre-script" tab="前置脚本">
            <p style="font-size: 12px; color: #8c8c8c; margin-bottom: 8px">在步骤执行前运行的 Python 脚本</p>
            <a-textarea v-model:value="stepForm.pre_script" :rows="6" placeholder="# 例如: variables['token'] = '...'" style="font-family: monospace; font-size: 12px" />
          </a-tab-pane>

          <!-- 后置脚本 -->
          <a-tab-pane key="post-script" tab="后置脚本">
            <p style="font-size: 12px; color: #8c8c8c; margin-bottom: 8px">在步骤执行后运行的 Python 脚本</p>
            <a-textarea v-model:value="stepForm.post_script" :rows="6" placeholder="# 例如: print(response)" style="font-family: monospace; font-size: 12px" />
          </a-tab-pane>
        </a-tabs>
      </a-form>
    </a-modal>

    <!-- 场景全局设置抽屉 -->
    <a-drawer
      v-model:open="settingsDrawerVisible"
      title="⚙️ 场景全局设置"
      width="700"
      placement="right"
    >
      <!-- 场景基础设置 -->
      <a-divider orientation="left">基础设置</a-divider>
      <a-form layout="vertical" :disabled="!canEdit">
        <a-form-item label="场景名称" required>
          <a-input v-model:value="settingsForm.name" placeholder="请输入场景名称" />
        </a-form-item>
        <a-form-item label="描述">
          <a-textarea v-model:value="settingsForm.description" :rows="2" placeholder="场景描述" />
        </a-form-item>
        <a-form-item label="执行环境">
          <a-select v-model:value="settingsForm.environment_id" placeholder="不配置则跟随顶部选择的环境" allow-clear show-search
            :filter-option="(input: string, option: any) => (option?.label ?? '').toLowerCase().includes(input.toLowerCase())">
            <a-select-option v-for="env in environments" :key="env.id" :value="env.id" :label="env.name">
              <div style="display: flex; justify-content: space-between">
                <span>{{ env.name }}</span>
                <a-tag v-if="env.is_active" color="green" size="small">当前激活</a-tag>
              </div>
            </a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="所属空间">
          <a-tag :color="settingsForm.space === 'dev' ? 'orange' : settingsForm.space === 'test' ? 'green' : 'blue'">
            {{ settingsForm.space === 'dev' ? '开发空间' : settingsForm.space === 'test' ? '测试空间' : '基线空间' }}
          </a-tag>
          <span style="color: #8c8c8c; font-size: 12px; margin-left: 8px">空间不可直接修改，请通过复制或合入流转</span>
        </a-form-item>
        <a-form-item label="失败时继续执行">
          <a-switch v-model:checked="settingsForm.continue_on_failure" />
          <span style="margin-left: 10px; color: #8c8c8c">开启后，若前置步骤执行失败，将继续运行后面的步骤（例如 MQTT 步骤）。</span>
        </a-form-item>
        <a-form-item label="开启执行自愈">
          <a-switch v-model:checked="settingsForm.enable_self_healing" />
          <span style="margin-left: 10px; color: #8c8c8c">开启后，场景执行失败时允许 AI 诊断失败原因并生成候选补丁，在"结果详情"页人工审批后才会合并生效。</span>
        </a-form-item>
        <a-form-item v-if="settingsForm.enable_self_healing" label="自愈用AI模型/提示词" required>
          <template v-if="settingsForm.self_healing_model_id">
            <span>已绑定模型: {{ selfHealingModelName || settingsForm.self_healing_model_id }}</span>
            <span style="margin-left: 10px; color: #8c8c8c">提示词: {{ settingsForm.self_healing_prompt_content ? '已自定义' : '跟随系统默认模板' }}</span>
            <a-button type="link" size="small" @click="selfHealingModalOpen = true">修改</a-button>
          </template>
          <template v-else>
            <a-alert type="warning" show-icon message="尚未绑定模型，开启自愈后必须选定才能保存" style="margin-bottom: 8px" />
            <a-button size="small" @click="selfHealingModalOpen = true">选择模型和提示词</a-button>
          </template>
        </a-form-item>

      <!-- 性能测试设置 -->
      <a-divider orientation="left">性能测试 (压测模式)</a-divider>
        <a-form-item label="开启性能测试">
          <a-switch v-model:checked="settingsForm.is_perf_test" />
          <span style="margin-left: 10px; color: #8c8c8c">开启后，场景将按下方设置并发执行。</span>
        </a-form-item>

        <a-form-item v-if="settingsForm.is_perf_test" label="压测模式">
          <a-radio-group v-model:value="settingsForm.perf_mode" button-style="solid">
            <a-radio-button value="link">链路混合压测</a-radio-button>
            <a-radio-button value="individual">独立单接口依次压测</a-radio-button>
          </a-radio-group>
          <div style="font-size: 11px; color: #8c8c8c; margin-top: 4px;">
            链路混合：所有接口的压测流量混在一起跑；独立单接口：登录等前置步骤跑完后，对每个接口依次单独拉满并发压测，互不干扰。
          </div>
        </a-form-item>

        <div v-if="settingsForm.is_perf_test"
             style="background: rgba(24, 144, 255, 0.04); 
                    backdrop-filter: blur(8px); 
                    border: 1px solid rgba(24, 144, 255, 0.1); 
                    padding: 20px; 
                    border-radius: 8px;
                    margin-bottom: 24px;">
          <a-row :gutter="24">
            <a-col :span="12">
              <a-form-item label="并发数">
                <a-input-number v-model:value="settingsForm.concurrency_count" :min="1" :max="500" style="width: 100%" />
                <div style="font-size: 11px; color: #8c8c8c; margin-top: 4px;">模拟的同时运行的虚拟用户数</div>
              </a-form-item>
            </a-col>
            <a-col :span="12">
              <a-form-item label="渐进加压（秒）">
                <a-input-number
                  v-model:value="settingsForm.ramp_up_seconds"
                  :min="0"
                  :disabled="settingsForm.perf_stop_mode === 'iterations'"
                  style="width: 100%"
                />
                <div style="font-size: 11px; color: #8c8c8c; margin-top: 4px;">
                  {{ settingsForm.perf_stop_mode === 'iterations' ? '按迭代数模式下并发瞬间拉满，不支持渐进加压' : '并发数从 0 逐步爬升到设定值所用的时间' }}
                </div>
              </a-form-item>
            </a-col>
          </a-row>

          <a-form-item label="停止条件">
            <a-radio-group v-model:value="settingsForm.perf_stop_mode" button-style="solid">
              <a-radio-button value="iterations">按迭代数</a-radio-button>
              <a-radio-button value="duration">按时长</a-radio-button>
            </a-radio-group>
          </a-form-item>

          <a-row :gutter="24">
            <a-col :span="12" v-if="settingsForm.perf_stop_mode === 'iterations'">
              <a-form-item label="总迭代次数">
                <a-input-number v-model:value="settingsForm.perf_iteration_count" :min="1" style="width: 100%" />
                <div style="font-size: 11px; color: #8c8c8c; margin-top: 4px;">所有并发共同完成的总请求数，跑完即停</div>
              </a-form-item>
            </a-col>
            <a-col :span="12" v-else>
              <a-form-item label="时长（秒）">
                <a-input-number v-model:value="settingsForm.duration_seconds" :min="1" style="width: 100%" />
                <div style="font-size: 11px; color: #8c8c8c; margin-top: 4px;">每个并发持续循环执行，直到达到这个时长才停止（优雅停止，不打断正在跑的请求）</div>
              </a-form-item>
            </a-col>
          </a-row>
          
          <a-alert v-if="settingsForm.data_source_type !== 'manual'" 
                   type="info" 
                   show-icon 
                   style="margin-top: 12px; background: rgba(255,255,255,0.4); border: 1px dashed #91d5ff">
            <template #message>
              <span style="font-size: 12px">
                <b>💡 提示：</b>性能模式下，引擎将**仅读取 DDT 数据表的第一行**（如果有）作为请求参数，以确保压测环境的基准一致性。
              </span>
            </template>
          </a-alert>
        </div>

      <a-divider orientation="left">数据驱动 (DDT)</a-divider>

        <!-- 全局变量 -->
        <h3 style="margin-bottom: 12px; font-weight: 500;">🌐 全局变量</h3>
        <p style="font-size: 12px; color: #8c8c8c; margin-bottom: 8px">提取或定义的变量可供后续步骤通过 <code>${var_name}</code> 或 <code>variables['var_name']</code> 引用</p>
        <div class="kv-editor" style="margin-bottom: 24px;">
          <div v-for="(v, i) in settingsForm.variables" :key="i" style="display:flex;gap:8px;margin-bottom:6px">
            <a-input v-model:value="v.key" placeholder="变量名 (如 token)" style="flex:1" size="small" />
            <a-input v-model:value="v.value" placeholder="默认值" style="flex:1" size="small" />
            <a-button type="text" danger size="small" @click="settingsForm.variables.splice(i, 1)"><DeleteOutlined /></a-button>
          </div>
          <a-button size="small" @click="settingsForm.variables.push({ key: '', value: '' })"><PlusOutlined /> 添加变量</a-button>
        </div>

        <a-divider />

        <!-- 数据驱动 -->
        <h3 style="margin-bottom: 12px; font-weight: 500;">📊 数据驱动 (DDT)</h3>
        <p style="font-size: 12px; color: #8c8c8c; margin-bottom: 8px">定义多组测试数据，引擎将自动循环执行该场景并注入到每行变量中。</p>
        
        <a-form-item label="数据来源">
          <a-radio-group v-model:value="settingsForm.data_source_type" size="small">
            <a-radio-button value="manual">无/手动</a-radio-button>
            <a-radio-button value="inline">内联数据表</a-radio-button>
          </a-radio-group>
        </a-form-item>

        <div v-if="settingsForm.data_source_type === 'inline'">
          <div style="margin-bottom: 8px; display: flex; gap: 8px;">
            <a-button size="small" type="primary" ghost @click="addDataColumn"><PlusOutlined /> 添加列</a-button>
            <a-button size="small" @click="settingsForm.data_table.push({})"><PlusOutlined /> 添加行</a-button>
          </div>
          
          <div style="overflow-x: auto; border: 1px solid rgba(255,255,255,0.06); border-radius: 4px;">
            <table class="data-table" style="width: 100%; border-collapse: collapse; text-align: left; font-size: 12px;">
              <thead style="background: rgba(255,255,255,0.04);">
                <tr>
                  <th style="padding: 8px; width: 40px; border-bottom: 1px solid rgba(255,255,255,0.06);">#</th>
                  <th v-for="k in settingsForm.data_table_keys" :key="k" style="padding: 8px; border-bottom: 1px solid rgba(255,255,255,0.06);">
                    {{ k }}
                    <a-button type="text" danger size="small" style="padding:0; height:auto; margin-left:4px;" @click="removeDataColumn(k)"><DeleteOutlined /></a-button>
                  </th>
                  <th style="padding: 8px; width: 50px; border-bottom: 1px solid rgba(255,255,255,0.06);">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(row, rIdx) in settingsForm.data_table" :key="rIdx" style="border-bottom: 1px solid rgba(255,255,255,0.02);">
                  <td style="padding: 8px;">{{ rIdx + 1 }}</td>
                  <td v-for="k in settingsForm.data_table_keys" :key="k" style="padding: 4px 8px;">
                    <a-input v-model:value="row[k]" size="small" placeholder="值" style="background: transparent; border: 1px solid rgba(255,255,255,0.1);" />
                  </td>
                  <td style="padding: 8px;">
                    <a-button type="text" danger size="small" style="padding:0; height:auto" @click="settingsForm.data_table.splice(rIdx, 1)"><DeleteOutlined /></a-button>
                  </td>
                </tr>
                <tr v-if="settingsForm.data_table.length === 0">
                  <td :colspan="settingsForm.data_table_keys.length + 2" style="padding: 16px; text-align: center; color: #8c8c8c;">
                    暂无数据行，请点击上方「添加行」和「添加列」
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </a-form>
      <template #footer>
        <a-space style="display: flex; justify-content: flex-end;">
          <a-button @click="settingsDrawerVisible = false">{{ canEdit ? '取消' : '关闭' }}</a-button>
          <a-button v-if="canEdit" type="primary" @click="handleSaveSettings" :loading="settingsSaving">保存设置</a-button>
        </a-space>
      </template>
    </a-drawer>

    <AiParseFallbackModal
      v-model:open="selfHealingModalOpen"
      title="选择执行自愈用的AI模型/提示词"
      ok-text="确定"
      category="api_self_healing"
      default-prompt-type="self_healing_diagnose"
      @confirm="handleSelfHealingBindConfirm"
    />

    <!-- 导入资产弹窗 -->
    <a-modal
      v-model:open="assetImportVisible"
      title="🗂️ 快捷导入接口资产"
      width="800px"
      @ok="handleConfirmAssetImport"
      :confirm-loading="assetImportLoading"
      ok-text="确认导入"
    >
      <div style="margin-bottom: 12px; color: #8c8c8c; font-size: 13px;">
        勾选需要导入的接口资产，它们将被添加到当前场景步骤列表的末尾。
      </div>
      <a-space style="margin-bottom: 12px">
        <a-select v-model:value="assetFilterProjectId" placeholder="按项目筛选" allow-clear style="width: 180px" size="small">
          <a-select-option v-for="p in visibleFilterProjects" :key="p.id" :value="p.id">{{ p.name }}</a-select-option>
        </a-select>
        <a-select v-model:value="assetFilterModuleId" placeholder="按模块筛选" allow-clear style="width: 180px" size="small">
          <a-select-option v-for="m in filterModuleOptions" :key="m.id" :value="m.id">{{ m.name }}</a-select-option>
        </a-select>
        <a-select
          v-model:value="assetFilterTag"
          mode="tags"
          :options="presetTagOptions"
          show-search
          allow-clear
          placeholder="按标签筛选"
          style="width: 180px"
          size="small"
        />
        <a-select v-model:value="assetFilterCaseType" placeholder="按用例类型筛选" allow-clear style="width: 140px" size="small">
          <a-select-option v-for="opt in caseTypeOptions" :key="opt.value" :value="opt.value">{{ opt.label }}</a-select-option>
        </a-select>
      </a-space>
      <a-table
        :columns="assetColumns"
        :data-source="filteredAssets"
        :row-key="(record: any) => record.id"
        :loading="assetsLoading"
        size="small"
        :pagination="assetImportPagination"
        @change="handleAssetImportTableChange"
        :scroll="{ y: 360 }"
        :row-selection="{
          selectedRowKeys: assetImportSelectedRowKeys,
          onChange: (keys: string[]) => assetImportSelectedRowKeys = keys,
        }"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'method'">
            <a-tag v-if="record.protocol_type === 'mqtt'" color="cyan" style="font-size:11px;padding:0 5px">
              MQTT
            </a-tag>
            <a-tag v-else :color="methodColors[record.config?.method] || '#8c8c8c'" style="font-size:11px;padding:0 5px">
              {{ record.config?.method || 'HTTP' }}
            </a-tag>
          </template>
          <template v-else-if="column.key === 'url'">
            <span v-if="record.protocol_type === 'mqtt'" style="font-family: monospace; font-size: 12px;">
              {{ record.config?.broker || '' }}
            </span>
            <span v-else style="font-family: monospace; font-size: 12px;">
              {{ record.config?.url || '' }}
            </span>
          </template>
          <template v-else-if="column.key === 'case_type'">
            <a-tag v-if="record.case_type" :color="caseTypeColor[record.case_type]">{{ caseTypeLabel[record.case_type] || record.case_type }}</a-tag>
            <span v-else style="color: #8c8c8c">-</span>
          </template>
        </template>
      </a-table>
    </a-modal>
  </div>
</template>

<style lang="less" scoped>
.scenario-editor {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 100px);
  margin: -16px;
  padding: 24px;
  background: #141414;
  box-sizing: border-box;
}

.page-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 20px;

  .header-left {
    display: flex;
    align-items: center;
    gap: 16px;

    .title-block {
      display: flex;
      align-items: center;
      gap: 10px;
      h2 { margin: 0; font-size: 20px; color: rgba(255,255,255,0.85); }
    }
  }
}

.editor-body {
  display: flex;
  gap: 16px;
  flex: 1;
  min-height: 0;
}

.steps-panel {
  flex: 1;
  overflow-y: auto;

  .steps-card {
    background: #1f1f1f;
    border: 1px solid rgba(255,255,255,0.06);
    height: 100%;
  }

  .step-item {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 10px 12px;
    border-radius: 6px;
    margin-bottom: 6px;
    border: 1px solid rgba(255,255,255,0.06);
    transition: all 0.2s;
    cursor: pointer;

    &:hover { border-color: #1890ff; background: rgba(24,144,255,0.04); }

    .step-checkbox { flex-shrink: 0; width: 16px; }

    // 列头占位：与 checkbox / drag-handle / step-index / step-actions 等宽，保证列头对齐
    .hdr-checkbox { flex-shrink: 0; width: 16px; }
    .hdr-drag { flex-shrink: 0; width: 16px; }
    .hdr-index { flex-shrink: 0; width: 28px; }
    .hdr-actions { flex-shrink: 0; width: 60px; }

    .drag-handle {
      display: flex;
      align-items: center;
      justify-content: center;
      width: 16px;
      color: rgba(255, 255, 255, 0.3);
      cursor: grab;
      font-size: 14px;
      transition: color 0.2s;

      &:hover {
        color: #1890ff;
      }
      &:active {
        cursor: grabbing;
      }
    }

    .step-index {
      width: 28px;
      height: 28px;
      border-radius: 50%;
      background: rgba(24,144,255,0.15);
      color: #1890ff;
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 13px;
      font-weight: 600;
      flex-shrink: 0;
    }

    .step-info {
      flex: 1;
      min-width: 0;
      display: flex;
      align-items: center;
      gap: 16px;

      .col-interface {
        flex: 2.2;
        min-width: 0;
        display: flex;
        flex-direction: column;
        justify-content: center;
        gap: 3px;
        padding-right: 12px;

        .step-interface-head {
          display: flex;
          align-items: center;
          gap: 8px;
          min-width: 0;

          .step-interface-title {
            font-size: 14px;
            font-weight: 500;
            color: rgba(255, 255, 255, 0.85);
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
            min-width: 0;
          }
        }

        .step-meta {
          display: flex;
          align-items: center;
          gap: 6px;
          min-width: 0;

          .step-url {
            font-size: 11px;
            color: rgba(255, 255, 255, 0.45);
            font-family: monospace;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
            min-width: 0;
            flex: 1;
          }
        }
      }

      .col-case {
        flex: 1.2;
        min-width: 0;

        .step-case-name {
          font-size: 13px;
          color: rgba(255, 255, 255, 0.65);
          font-weight: 400;
          white-space: nowrap;
          overflow: hidden;
          text-overflow: ellipsis;
          display: block;
        }
      }

      .col-remark {
        flex: 0.8;
        min-width: 0;

        .step-remark {
          font-size: 13px;
          color: rgba(255, 255, 255, 0.45);
          font-weight: 400;
          white-space: nowrap;
          overflow: hidden;
          text-overflow: ellipsis;
          display: block;
        }
      }
    }

    .step-actions {
      display: flex;
      gap: 2px;
      width: 60px;
      flex-shrink: 0;
      opacity: 0;
      transition: opacity 0.2s;
    }

    &:hover .step-actions { opacity: 1; }

    &.step-column-header {
      cursor: default;
      margin-bottom: 2px;
      padding-top: 2px;
      padding-bottom: 2px;
      border: none;
      background: transparent;
      &:hover { border-color: transparent; background: transparent; }

      .header-col {
        font-size: 12px;
        font-weight: 500;
        color: rgba(255, 255, 255, 0.4);
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
      }
    }
  }
}

.log-panel {
  width: 360px;
  flex-shrink: 0;

  .log-card {
    background: #1f1f1f;
    border: 1px solid rgba(255,255,255,0.06);
    height: 100%;

    .exec-status { margin-bottom: 10px; }

    .log-output {
      background: #0a0a0a;
      border-radius: 6px;
      padding: 12px;
      font-family: monospace;
      font-size: 12px;
      max-height: calc(100vh - 260px);
      overflow-y: auto;

      .log-line {
        line-height: 1.8;
        color: rgba(255,255,255,0.75);
        word-break: break-all;
      }
    }
  }
}
</style>
