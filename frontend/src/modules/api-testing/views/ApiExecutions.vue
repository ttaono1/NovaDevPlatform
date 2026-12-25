<!--
接口测试 - 执行记录与报告 (V19 - 场景隔离与高密诊断版)

核心对齐：
1. 场景几何独立：取消场景间的贯穿线，每个场景节点作为独立根部开启脉络，避免视觉连通。
2. 终至叶子节点：接口节点（Leaf）的 L-线严格收口，不再向下延伸。
3. 压缩诊断空间：大幅压缩详情页签上方的占位与边距，最大化 JSON 内容展示区域。
4. 后端就绪：准备启动服务。
-->

<script setup lang="ts">
import { ref, onMounted, onBeforeUnmount, computed, nextTick } from 'vue'
import { message } from 'ant-design-vue'
import dayjs from 'dayjs'
import * as echarts from 'echarts'
import {
  PlayCircleOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  LoadingOutlined,
  ReloadOutlined,
  FolderOutlined,
  RetweetOutlined,
  ApiOutlined,
  BarChartOutlined,
  RightOutlined,
  DownOutlined,
  RobotOutlined,
} from '@ant-design/icons-vue'
import { executionDrillApi, aiReportApi } from '@/modules/api-testing/api/apiTestApi'
import AiParseFallbackModal from '@/components/api-test/AiParseFallbackModal.vue'
import SelfHealingPanel from '@/components/api-test/SelfHealingPanel.vue'
import AiReportEditor from '@/components/api-test/AiReportEditor.vue'
import ExecutionStepDebugDrawer from './ExecutionStepDebugDrawer.vue'

interface Execution {
  id: string; plan_name?: string; scenario_name?: string; status: string;
  total_scenarios: number; passed_scenarios: number; failed_scenarios: number;
  total_steps?: number; passed_steps?: number; failed_steps?: number;
  test_mode?: string; avg_iteration_duration_ms?: number | null;
  duration_ms: number; trigger_type?: string; started_at: string;
  completed_at: string | null; plan_id?: string; scenario_id?: string;
  trigger_by?: string; trigger_source?: string;
  environment_name?: string | null; error_message?: string | null;
  scheduled_task_id?: string | null;
  space?: string;
  has_manual_override?: boolean;
  manual_override_count?: number;
  // null=从没生成过 AI 审查报告；pending/generating/completed/failed 见
  // AiReport.status（后端 list_executions 现在批量带出来，不用逐条查）
  ai_report_status?: string | null;
}

const testModeConfig: Record<string, { color: string; text: string }> = {
  normal: { color: 'default', text: '普通' },
  data_driven: { color: 'blue', text: '数据驱动' },
  perf_test: { color: 'orange', text: '压测' },
}

const perfModeConfig: Record<string, { color: string; text: string }> = {
  link: { color: 'purple', text: '链路混合' },
  individual: { color: 'geekblue', text: '独立单接口' },
}

const loading = ref(false)
const statusFilter = ref<string|undefined>(undefined)
const executions = ref<Execution[]>([])
const executionsTotal = ref(0)
const executionStatusCounts = ref<Record<string, number>>({})
const currentPage = ref(1)
const pageSize = ref(20)
const drillVisible = ref(false)
const drillExecution = ref<Execution | null>(null)
const drillScenarios = ref<any[]>([])
const drillLoading = ref(false)
const expandedKeys = ref<string[]>([])

// ============ 执行自愈 (Self-Healing) 诊断面板 ============
const selfHealingVisible = ref(false)
const selfHealingStepIds = ref<string[] | undefined>(undefined)
const selfHealingScenarioId = ref<string | undefined>(undefined)

function openSelfHealing(stepIds?: string[], scenarioId?: string) {
  selfHealingStepIds.value = stepIds
  selfHealingScenarioId.value = scenarioId || drillExecution.value?.scenario_id
  selfHealingVisible.value = true
}

// ============ P1/P2/P3: 当前页内嵌调试抽屉 + 结果写回 + 原始快照对比还原 ============
const jumpingToDebug = ref<Record<string, boolean>>({})
const revertingStep = ref<Record<string, boolean>>({})
const stepSnapshotViewMode = ref<Record<string, 'current' | 'original'>>({})

const stepDebugDrawerOpen = ref(false)
const stepDebugContext = ref<any>(null)
const activeDebugStepNode = ref<any>(null)

async function handleJumpToDebug(stepNodeOrRecord: any) {
  if (!drillExecution.value) return
  const stepNode = getStepNode(stepNodeOrRecord)
  const stepKey = stepNode.step_id || stepNode.id
  const stepExecId = stepNode.id
  if (!stepKey) return

  jumpingToDebug.value[stepExecId] = true
  try {
    const res: any = await executionDrillApi.getStepDebugContext(
      drillExecution.value.id,
      stepKey,
      stepExecId,
    )
    const data = res?.data ?? res
    activeDebugStepNode.value = stepNode
    stepDebugContext.value = data
    stepDebugDrawerOpen.value = true
  } catch (e: any) {
    message.error('加载步骤调试上下文失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    jumpingToDebug.value[stepExecId] = false
  }
}

async function handleStepManualFixed(payload: any) {
  if (!drillExecution.value) return
  // 重新加载当前详情树以同步四级状态和人工改过标记
  await handleViewDetail(drillExecution.value)
  await fetchMainData(true)
  if (reportVisible.value && currentExecutionId.value === drillExecution.value.id && payload?.report) {
    reportData.value = payload.report
  }
}

async function handleStepConfigSynced(_payload: any) {
  // 配置已同步到场景/资产，静默刷新当前树节点
  if (drillExecution.value) {
    await handleViewDetail(drillExecution.value)
  }
}

async function handleRevertStepFix(record: any) {
  if (!drillExecution.value) return
  const stepNode = getStepNode(record)
  const stepKey = stepNode.step_id || stepNode.id
  const stepExecId = stepNode.id
  revertingStep.value[stepExecId] = true
  try {
    const res: any = await executionDrillApi.revertStepFix(drillExecution.value.id, stepKey, stepExecId)
    const data = res?.data ?? res
    message.success('已还原为原始失败结果并重算报告')
    stepSnapshotViewMode.value[stepExecId] = 'current'
    await handleViewDetail(drillExecution.value)
    await fetchMainData(true)
    if (reportVisible.value && currentExecutionId.value === drillExecution.value.id && data?.report) {
      reportData.value = data.report
    }
  } catch (e: any) {
    message.error('还原失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    revertingStep.value[stepExecId] = false
  }
}

function isViewingOriginal(stepNode: any): boolean {
  return Boolean(stepNode?.manually_debugged && stepSnapshotViewMode.value[stepNode.id] === 'original')
}

function getEffectiveStepView(record: any) {
  const s = getStepNode(record)
  if (!s) return {}
  if (isViewingOriginal(s)) {
    return {
      ...s,
      status: s.original_status || s.status,
      duration_ms: s.original_duration_ms ?? s.duration_ms,
      request_data: s.original_request_data ?? s.request_data,
      response_data: s.original_response_data ?? s.response_data,
      extracted_vars: s.original_extracted_vars ?? s.extracted_vars,
      assertions_result: s.original_assertions_result ?? s.assertions_result,
      error_message: s.original_error_message ?? s.error_message,
    }
  }
  return s
}

function handleSelfHealingMerged() {
  message.success('补丁已合并，重新加载结果详情查看最新场景配置')
  if (drillExecution.value) handleViewDetail(drillExecution.value)
}
const pollingTimer = ref<any>(null)

const drillTableColumns = [
  { title: '执行过程透视 (场景独立脉络)', key: 'name' },
  { title: '状态', dataIndex: 'status', key: 'status', width: 150 },
  { title: '耗时', key: 'duration', width: 100 },
]

const formatDuration = (ms: number): string => {
  if (!ms || ms <= 0) return '-'
  if (ms < 1000) return `${Math.round(ms)}ms`
  const s = Math.round(ms / 1000)
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`
}

// ============ 测试报告(普通/数据驱动/压测通用,按 test_mode 调整展示口径) ============
const reportVisible = ref(false)
const reportLoading = ref(false)
const reportData = ref<any>(null)
const trendChartRef = ref<HTMLElement | null>(null)
let trendChartInstance: echarts.ECharts | null = null

const stepStatsColumns = [
  { title: '接口名称', dataIndex: 'step_name', key: 'step_name', width: 160, ellipsis: true },
  { title: '请求数', dataIndex: 'count', key: 'count', width: 90 },
  { title: '成功率', dataIndex: 'success_rate', key: 'success_rate', width: 80 },
  { title: 'TPS', dataIndex: 'tps', key: 'tps', width: 80 },
  { title: '成功', dataIndex: 'passed', key: 'passed', width: 80 },
  { title: '失败', dataIndex: 'failed', key: 'failed', width: 80 },
  { title: '平均耗时', dataIndex: 'avg_ms', key: 'avg_ms', width: 90 },
  { title: '最快', dataIndex: 'min_ms', key: 'min_ms', width: 80 },
  { title: '最慢', dataIndex: 'max_ms', key: 'max_ms', width: 80 },
  { title: 'P90', dataIndex: 'p90_ms', key: 'p90_ms', width: 80 },
  { title: 'P95', dataIndex: 'p95_ms', key: 'p95_ms', width: 80 },
  { title: 'P99', dataIndex: 'p99_ms', key: 'p99_ms', width: 80 },
]

// 非压测模式(普通/数据驱动)只跑 1~N 次,TPS/成功率(%)/P90-P99 百分位数这些统计量
// 在样本量这么小时没有意义(百分位数会全部退化成同一个值),所以只展示朴素的
// 请求数/成功/失败/耗时,压测模式才展示下面 stepStatsColumns 那套完整统计表
const simpleStepStatsColumns = [
  { title: '接口名称', dataIndex: 'step_name', key: 'step_name', width: 200, ellipsis: true },
  { title: '请求数', dataIndex: 'count', key: 'count', width: 90 },
  { title: '成功', dataIndex: 'passed', key: 'passed', width: 90 },
  { title: '失败', dataIndex: 'failed', key: 'failed', width: 90 },
  { title: '平均耗时', dataIndex: 'avg_ms', key: 'avg_ms', width: 100 },
  { title: '最快', dataIndex: 'min_ms', key: 'min_ms', width: 90 },
  { title: '最慢', dataIndex: 'max_ms', key: 'max_ms', width: 90 },
]

const streamStatsColumns = [
  { title: '接口名称', dataIndex: 'step_name', key: 'step_name', width: 160, ellipsis: true },
  { title: '请求数', dataIndex: 'count', key: 'count', width: 90 },
  { title: '成功率', dataIndex: 'success_rate', key: 'success_rate', width: 80 },
  { title: 'TPS', dataIndex: 'tps', key: 'tps', width: 80 },
  { title: 'Avg 首字延迟(TTFB)', dataIndex: 'avg_ttfb_ms', key: 'avg_ttfb_ms', width: 130 },
  { title: 'P95 首字延迟', dataIndex: 'p95_ttfb_ms', key: 'p95_ttfb_ms', width: 110 },
  { title: '平均出字速度(Tokens/s)', dataIndex: 'avg_token_speed', key: 'avg_token_speed', width: 150 },
  { title: 'Avg 接收总耗时(TTC)', dataIndex: 'avg_ttc_ms', key: 'avg_ttc_ms', width: 130 },
]

const onlyFailed = ref(false)
const stepStatsPageSize = ref(20)

const normalStepStats = computed(() => {
  const list = (reportData.value?.step_stats || []).filter((s: any) => !s.is_stream)
  return onlyFailed.value ? list.filter((s: any) => (s.failed ?? 0) > 0) : list
})
const streamStepStats = computed(() => (reportData.value?.step_stats || []).filter((s: any) => s.is_stream))

function handleStepStatsPageChange(pag: { current?: number; pageSize?: number }) {
  if (pag.pageSize) stepStatsPageSize.value = pag.pageSize
}

const dataRowColumns = computed(() => {
  const rows = reportData.value?.data_rows || []
  if (!rows.length) return []
  return Object.keys(rows[0]).map((k) => ({ title: k, dataIndex: k, key: k, ellipsis: true }))
})

async function handleViewReport(exec: Execution) {
  reportVisible.value = true
  reportLoading.value = true
  reportData.value = null
  currentExecutionId.value = exec.id
  try {
    const data: any = await executionDrillApi.getReport(exec.id)
    reportData.value = data
    if (data.test_mode === 'perf_test' && data.trend?.length) {
      await nextTick()
      renderTrendChart(data.trend)
    }
  } catch (e) {
    message.error('加载测试报告失败')
  } finally {
    reportLoading.value = false
  }
  await refreshAiReportStatus()
}

// ============ AI 分析(异步生成HTML报告 + 免登录脱敏分享) ============
const currentExecutionId = ref<string>('')
const aiReportStatus = ref<any>(null) // { exists, status, error_message, share_token, share_url }
const aiReportModalOpen = ref(false)
// 编辑 AI 报告 HTML 原稿弹窗
const aiReportEditorOpen = ref(false)
let aiReportPollTimer: ReturnType<typeof setInterval> | null = null

async function refreshAiReportStatus() {
  if (!currentExecutionId.value) return
  try {
    const data: any = await aiReportApi.getStatus(currentExecutionId.value)
    aiReportStatus.value = data
    if (data.exists && (data.status === 'pending' || data.status === 'generating')) {
      startAiReportPolling()
    } else {
      stopAiReportPolling()
    }
  } catch (e) {
    console.warn('加载AI报告状态失败', e)
  }
}

function startAiReportPolling() {
  if (aiReportPollTimer) return
  aiReportPollTimer = setInterval(refreshAiReportStatus, 3000)
}

function stopAiReportPolling() {
  if (aiReportPollTimer) {
    clearInterval(aiReportPollTimer)
    aiReportPollTimer = null
  }
}

async function handleAiReportConfirm(payload: { modelId: string; promptContent: string }) {
  aiReportModalOpen.value = false
  try {
    await aiReportApi.generate(currentExecutionId.value, {
      model_id: payload.modelId,
      prompt_content: payload.promptContent,
    })
    message.success('已开始生成,请稍候')
    await refreshAiReportStatus()
  } catch (e: any) {
    message.error('触发AI分析失败: ' + (e.message || '未知错误'))
  }
}

function fallbackCopyText(text: string) {
  const textArea = document.createElement('textarea')
  textArea.value = text
  textArea.style.position = 'fixed'
  textArea.style.left = '-999999px'
  document.body.appendChild(textArea)
  textArea.focus()
  textArea.select()
  try {
    document.execCommand('copy')
    message.success('分享链接已复制到剪贴板(免登录访问)')
  } catch (err) {
    message.error('复制链接失败,请手动复制: ' + text)
  }
  document.body.removeChild(textArea)
}

function copyToClipboard(text: string) {
  // Clipboard API 只在安全上下文(HTTPS/localhost)可用,这个环境是纯 HTTP 内网访问,
  // navigator.clipboard 在浏览器里是 undefined,必须走 execCommand 兜底
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text)
      .then(() => message.success('分享链接已复制到剪贴板(免登录访问)'))
      .catch(() => fallbackCopyText(text))
  } else {
    fallbackCopyText(text)
  }
}

async function handleDownloadAiReport() {
  try {
    const blob = await aiReportApi.download(currentExecutionId.value)
    const url = window.URL.createObjectURL(new Blob([blob as any]))
    const link = document.createElement('a')
    link.href = url
    // 之前这里自己硬编码了一个旧格式的文件名(AI测试报告_{execution_id}.html),完全没读
    // 后端 Content-Disposition 实际算出来的名字(带场景/计划名+时间戳),下载出来的名字
    // 因为 <a download> 属性优先级高于服务端响应头,永远对不上。现在改成读轮询状态里的
    // display_name(跟服务端 build_ai_report_display_name 是同一个函数算出来的),
    // 保证下载文件名和在线查看标题真正统一
    const fallbackName = `接口测试报告_${currentExecutionId.value.slice(0, 5)}`
    link.setAttribute('download', `${aiReportStatus.value?.display_name || fallbackName}.html`)
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    window.URL.revokeObjectURL(url)
  } catch (e: any) {
    message.error('下载失败: ' + (e.message || '未知错误'))
  }
}

async function handleShareAiReport() {
  try {
    const data: any = await aiReportApi.share(currentExecutionId.value)
    aiReportStatus.value = { ...aiReportStatus.value, share_token: data.share_token, share_url: data.share_url }
    // share_url 现在后端直接下发绝对地址(见 execution.py::_ai_report_share_url)——
    // 这个页面被复制进 ai-work-testing 后是嵌在 webtmux 里跑的，window.location.origin
    // 会变成 webtmux 自己的地址而不是 AI-TestOps 的，分享链接会失效，所以改成后端统一
    // 拼好绝对地址，两边前端都不再自己拼。
    copyToClipboard(data.share_url)
  } catch (e: any) {
    message.error('生成分享链接失败: ' + (e.message || '未知错误'))
  }
}

async function handleUnshareAiReport() {
  try {
    await aiReportApi.unshare(currentExecutionId.value)
    aiReportStatus.value = { ...aiReportStatus.value, share_token: null, share_url: null }
    message.success('已撤销分享')
  } catch (e: any) {
    message.error('撤销分享失败: ' + (e.message || '未知错误'))
  }
}

function renderTrendChart(trend: any[]) {
  if (!trendChartRef.value) return
  // 抽屉每次关闭重开，v-if 都会把图表容器 DOM 节点整个换掉，之前 echarts 实例还绑在
  // 旧的(已被移除的)节点上——不重新 init 的话 setOption 相当于对着一个不在页面里的
  // 节点画图，页面上什么都不会显示。这里每次渲染都先 dispose 旧实例，保证绑定的是当前
  // 真实挂载的 DOM 节点。
  if (trendChartInstance) {
    trendChartInstance.dispose()
    trendChartInstance = null
  }
  trendChartInstance = echarts.init(trendChartRef.value, 'dark')
  trendChartInstance.setOption({
    tooltip: { trigger: 'axis' },
    legend: { data: ['TPS', '响应时间(ms)', '并发数'], textStyle: { color: '#ccc' } },
    grid: { left: 50, right: 50, top: 40, bottom: 30 },
    xAxis: { type: 'category', name: '耗时(秒)', data: trend.map((p) => p.t) },
    yAxis: [
      { type: 'value', name: 'TPS / 并发数', position: 'left' },
      { type: 'value', name: '响应时间(ms)', position: 'right' },
    ],
    series: [
      { name: 'TPS', type: 'line', yAxisIndex: 0, data: trend.map((p) => p.tps), smooth: true },
      { name: '并发数', type: 'line', yAxisIndex: 0, data: trend.map((p) => p.concurrency), smooth: true },
      { name: '响应时间(ms)', type: 'line', yAxisIndex: 1, data: trend.map((p) => p.rt_avg_ms), smooth: true },
    ],
  })
}

async function handleViewDetail(exec: Execution) {
  drillExecution.value = exec; drillVisible.value = true; drillLoading.value = true
  try {
    const data = await executionDrillApi.getScenarios(exec.id)
    drillScenarios.value = (data as unknown as any[] || []).map((s, idx, arr) => ({
      ...s, key: `s_${s.id}`, name: s.scenario_name || s.scenario_id, _type: 'scenario', level: 0,
      isLast: idx === arr.length - 1, ancestorsLast: [idx === arr.length - 1], 
      is_single_api: s.scenario_name?.includes('[接口') || s.scenario_id?.startsWith('api-'), children: []
    }))
    expandedKeys.value = drillScenarios.value.map(s => s.key)
    for (const s of drillScenarios.value) await load_tree_nodes(s)
  } catch (e) { message.error('加载结果详情失败') } finally { drillLoading.value = false }
}

// 级联全景报告的步骤节点显示名——真实bug复盘：之前优先用 step_name 当"用例名称"，
// 但 step_name(TestStep.name) 不可靠：场景编辑器从资产库导入步骤时
// (ScenarioEditor.vue::handleConfirmAssetImport)直接把 asset.name(接口名称)拿来
// 当步骤名，没手动改过名字的步骤 step_name 跟接口名称是同一个字符串——优先用它会拼出
// "1.1.3 密码登录（1.1.3 密码登录）"这种重复。真正的"用例名称"是 ApiAsset.case_name
// (区分同一接口下不同用例，见 api_asset.py 的字段说明)，后端 GET .../steps 现在顺带
// outer join 出了 asset_case_name/asset_name，优先取它；取不到才退回 step_name。
// 最后跟 asset_name 相同就不重复拼——覆盖了"step_name 本来就等于接口名称"这种情况
function stepDisplayName(st: any): string {
  const caseName = st.asset_case_name || st.step_name || '未命名'
  if (!st.asset_name || st.asset_name === caseName) return caseName
  return `${caseName}（${st.asset_name}）`
}

async function load_tree_nodes(record: any, silent = false) {
  if (!record || record.loading) return
  if (!silent && (!record.children || record.children.length === 0) && !record.is_leaf) {
    record.loading = true
  }
  
  try {
    if (record._type === 'scenario') {
      const data = await executionDrillApi.getIterations(drillExecution.value!.id, record.id)
      const its = (data as unknown as any[] || []).map((it, idx, arr) => {
        const mIdx = (it.iteration_index === -1) ? 0 : (it.iteration_index ?? idx + 1);
        return {
          ...it, key: `i_${it.id}`, _type: 'iteration', level: 1,
          name: `数据迭代 #${mIdx}`,
          // 注意: record.id 是 ScenarioExecution 的主键(下钻查迭代要用这个),不是真实场景id;
          // 自愈诊断要传的是 TestScenario.id,得用 record.scenario_id(后端 getScenarios 接口
          // 单独返回的字段),两者混用会导致诊断报"场景不存在"
          _parent_scenario_id: record.scenario_id,
          isLast: idx === arr.length - 1, ancestorsLast: [...(record.ancestorsLast || []), idx === arr.length - 1],
          is_single_api: record.is_single_api, children: []
        }
      })
      if (record.is_single_api && its.length === 1) {
        const sD = await executionDrillApi.getSteps(drillExecution.value!.id, its[0].id)
        const ss = (sD as unknown as any[] || []).map((st, i, a) => ({ ...st, key: `st_${st.id}`, name: stepDisplayName(st), _type: 'step', level: 1, iteration_id: its[0].id, _parent_scenario_id: record.scenario_id, isLast: i === a.length - 1, ancestorsLast: [...(record.ancestorsLast || []), i === a.length - 1] }))
        if (ss.length === 1) { 
          record.step_data = ss[0]; record.is_step_proxy = true; 
          record.children = [];
          return 
        }
        record.children = ss
      } else { record.children = its }
    } else if (record._type === 'iteration') {
      const d = await executionDrillApi.getSteps(drillExecution.value!.id, record.id)
      record.children = (d as unknown as any[] || []).map((s, i, a) => ({ ...s, key: `st_${s.id}`, name: stepDisplayName(s), _type: 'step', level: 2, iteration_id: record.id, _parent_scenario_id: record._parent_scenario_id, isLast: i === a.length - 1, ancestorsLast: [...(record.ancestorsLast || []), i === a.length - 1] }))
    }
  } catch (e) {
    console.error('Failed to load tree nodes', e)
  } finally { record.loading = false }
}

const toggleRow = (record: any, event?: Event) => {
  if (event) event.stopPropagation()
  if (!record || !record.key) return

  if (expandedKeys.value.includes(record.key)) {
    expandedKeys.value = expandedKeys.value.filter(k => k !== record.key)
  } else {
    expandedKeys.value = [...expandedKeys.value, record.key]
    load_tree_nodes(record)
  }
}

const getStepNode = (r: any) => r.is_step_proxy ? (r.step_data || r) : r

// UI 自动化步骤(step_type=ui_action)的截图路径是相对路径(如 {ui_task_id}/after.png)，
// <img> 标签发不出 Authorization 请求头，同 uiComparisonApi 的图片接口一样在 URL 上带 token
function uiArtifactUrl(relativePath: string): string {
  const token = localStorage.getItem('token')
  const base = `/api/v1/ui-automation/artifacts/${relativePath}`
  return token ? `${base}?token=${encodeURIComponent(token)}` : base
}

const itDataStr = (r: any) => {
  const d = r.data_row || r.iteration_data || r.data
  if (d && typeof d === 'object' && Object.keys(d).length > 0) {
    if (Object.keys(d).length === 1 && d._type === 'run_once') return null
    return JSON.stringify(d)
  }
  return null
}

const statusConfig: Record<string, { color: string; text: string; icon?: any }> = {
  passed: { color: 'success', text: '通过', icon: CheckCircleOutlined },
  failed: { color: 'error', text: '失败', icon: CloseCircleOutlined },
  running: { color: 'processing', text: '执行中', icon: LoadingOutlined },
  pending: { color: 'default', text: '等待', icon: ReloadOutlined },
  error: { color: 'warning', text: '异常', icon: CloseCircleOutlined },
}

const mainCols = ref([
  { title: '任务ID', key: 'id', width: 220 }, 
  { title: '名称', key: 'name', width: 200 },
  { title: '类型', key: 'type', width: 80 },
  { title: '运行环境', key: 'environment', width: 120 },
  { title: '空间', dataIndex: 'space', key: 'space', width: 90 },
  { title: '总状态', dataIndex: 'status', key: 'status', width: 140 },
  { title: '模式', key: 'test_mode', width: 90 },
  { title: '通过/失败', key: 'scenarios', width: 120 },
  { title: '用例/压测指标', key: 'case_stats', width: 200 },
  { title: '触发类型', key: 'trigger_source', width: 100 },
  { title: '执行人', key: 'trigger_by', width: 120 },
  { title: '开始时间', dataIndex: 'started_at', key: 'started_at', width: 180 },
  { title: '结果详情', key: 'action', width: 170, fixed: 'right' },
])

// 统计卡片读全量分状态计数(executionStatusCounts,后端聚合查询,不受分页影响),
// 不能再用 executions.value(现在只是当前页的最多20条)来算,否则翻页后卡片数字会跳着变
const statsDataList = computed(() => [
  { key: 't', label: '运行总数', val: executionsTotal.value, col: '#1890ff', ico: BarChartOutlined },
  { key: 'p', label: '已通过', val: executionStatusCounts.value.passed || 0, col: '#52c41a', ico: CheckCircleOutlined },
  { key: 'f', label: '已失败', val: executionStatusCounts.value.failed || 0, col: '#ff4d4f', ico: CloseCircleOutlined },
  { key: 'r', label: '执行中', val: executionStatusCounts.value.running || 0, col: '#faad14', ico: LoadingOutlined },
])

async function fetchMainData(silent = false) {
  if (!silent) loading.value = true
  try {
    const d: any = await executionDrillApi.list({
      skip: (currentPage.value - 1) * pageSize.value,
      limit: pageSize.value,
      category: 'api',
    })
    executions.value = d?.items || []
    executionsTotal.value = d?.total || 0
    executionStatusCounts.value = d?.status_counts || {}

    // 如果详情抽屉打开且任务仍在进行，刷新详情状态
    if (drillVisible.value && drillExecution.value && (drillExecution.value.status === 'running' || drillExecution.value.status === 'pending')) {
      const latest = executions.value.find(e => e.id === drillExecution.value?.id)
      if (latest) {
        drillExecution.value = latest
        // 刷新树节点 (仅刷新已展开且标记为 running 的节点)
        for (const s of drillScenarios.value) {
          if (s.status === 'running' || s.status === 'pending') {
            await refresh_node_data(s)
          }
        }
      }
    }
  } finally { loading.value = false }
}

async function refresh_node_data(node: any) {
  try {
    const data: any = await (node._type === 'scenario' 
      ? executionDrillApi.getScenarios(drillExecution.value!.id)
      : node._type === 'iteration' 
        ? executionDrillApi.getIterations(drillExecution.value!.id, node._parent_scenario_id) // 假设有父ID
        : executionDrillApi.getSteps(drillExecution.value!.id, node.iteration_id))
    
    if (Array.isArray(data)) {
      const latest = data.find(n => n.id === node.id)
      if (latest) {
        node.status = latest.status
        node.duration_ms = latest.duration_ms
        node.error_message = latest.error_message
        node.response_data = latest.response_data
      }
    }
  } catch (e) {
    console.warn('Silent refresh node failed', e)
  }
}

function handleTableChange(pag: { current?: number; pageSize?: number }) {
  currentPage.value = pag.current || 1
  pageSize.value = pag.pageSize || 20
  fetchMainData()
}

function startPolling() {
  if (pollingTimer.value) return
  pollingTimer.value = setInterval(() => {
    fetchMainData(true)
  }, 5000)
}

function stopPolling() {
  if (pollingTimer.value) {
    clearInterval(pollingTimer.value)
    pollingTimer.value = null
  }
}

onMounted(() => {
  fetchMainData()
  startPolling()
})

onBeforeUnmount(() => {
  stopPolling()
  stopAiReportPolling()
  trendChartInstance?.dispose()
})

const getStepTypeInfo = (stepType?: string) => {
  if (!stepType) return null
  const t = stepType.toLowerCase()
  if (t === 'http') {
    return { label: 'HTTP', color: 'blue' }
  }
  if (t.startsWith('mqtt')) {
    let sub = ''
    if (t === 'mqtt_publish') sub = ' (Pub)'
    else if (t === 'mqtt_wait') sub = ' (Sub)'
    else if (t === 'mqtt_pub_sub') sub = ' (PubSub)'
    return { label: `MQTT${sub}`, color: 'orange' }
  }
  if (t.startsWith('websocket')) {
    let sub = ''
    if (t === 'websocket_connect') sub = ' (Conn)'
    else if (t === 'websocket_send') sub = ' (Send)'
    else if (t === 'websocket_receive') sub = ' (Recv)'
    else if (t === 'websocket_close') sub = ' (Close)'
    return { label: `WebSocket${sub}`, color: 'green' }
  }
  return { label: stepType.toUpperCase(), color: 'default' }
}
</script>

<template>
  <div class="api-executions">
    <div class="page-header"><div class="header-title"><PlayCircleOutlined class="h-icon" /><div><h2>接口测试 - 执行记录</h2></div></div><a-button @click="fetchMainData" type="primary" ghost>刷新</a-button></div>
    
    <a-row :gutter="16" class="stats-row">
      <a-col :span="6" v-for="s in statsDataList" :key="s.key">
        <a-card class="stat-card" :bordered="false"><a-statistic :title="s.label" :value="s.val" :value-style="{ color: s.col }"><template #prefix><component :is="s.ico" /></template></a-statistic></a-card>
      </a-col>
    </a-row>

    <a-card class="main-list-card" :bordered="false">
      <a-table :columns="mainCols" :data-source="statusFilter ? executions.filter(e => e.status === statusFilter) : executions" :loading="loading" row-key="id" :scroll="{ y: 'calc(100vh - 460px)' }" :pagination="{ current: currentPage, pageSize: pageSize, total: executionsTotal, showSizeChanger: true, pageSizeOptions: ['20', '50', '100'], showTotal: (t: number) => `共 ${t} 条` }" @change="handleTableChange" size="middle">
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'id'"><a-typography-text code copyable>{{ record.id }}</a-typography-text></template>
          <template v-if="column.key === 'name'">
            <span>{{ record.plan_name || record.scenario_name || '-' }}</span>
            <span v-if="record.trigger_source === 'scheduled' && record.scheduled_task_id" style="color: #8c8c8c; margin-left: 4px; font-size: 12px;">
              ({{ record.scheduled_task_id.substring(0, 8) }})
            </span>
            <a-tooltip v-if="record.ai_report_status === 'completed'" title="已生成 AI 审查报告">
              <RobotOutlined style="margin-left: 6px; color: #722ed1" />
            </a-tooltip>
            <a-tooltip v-else-if="record.ai_report_status === 'generating' || record.ai_report_status === 'pending'" title="AI 审查报告生成中">
              <LoadingOutlined style="margin-left: 6px; color: #1890ff" />
            </a-tooltip>
            <a-tooltip v-else-if="record.ai_report_status === 'failed'" title="AI 审查报告生成失败">
              <RobotOutlined style="margin-left: 6px; color: #ff4d4f" />
            </a-tooltip>
          </template>
          <template v-if="column.key === 'type'"><a-tag :color="record.plan_id ? 'blue' : 'green'">{{ record.plan_id ? '计划' : '场景' }}</a-tag></template>
          <template v-if="column.key === 'environment'">
            <a-tag v-if="record.environment_name" color="cyan">{{ record.environment_name }}</a-tag>
            <span v-else>-</span>
          </template>
          <template v-if="column.key === 'space'">
            <a-tag :color="record.space === 'dev' ? 'orange' : record.space === 'test' ? 'green' : 'blue'">
              {{ record.space === 'dev' ? '开发' : record.space === 'test' ? '测试' : '基线' }}
            </a-tag>
          </template>
          <template v-if="column.key === 'status'">
            <div class="status-cell-wrap">
              <a-tag :color="statusConfig[record.status]?.color" style="margin: 0">{{ statusConfig[record.status]?.text }}</a-tag>
              <a-tooltip v-if="record.has_manual_override" :title="`包含 ${record.manual_override_count || 1} 个人工改过的步骤`">
                <a-tag color="warning" size="small" style="margin: 0; cursor: pointer">人工改过</a-tag>
              </a-tooltip>
            </div>
          </template>
          <template v-if="column.key === 'test_mode'">
            <a-tag :color="testModeConfig[record.test_mode || 'normal']?.color">{{ testModeConfig[record.test_mode || 'normal']?.text }}</a-tag>
          </template>
          <template v-if="column.key === 'scenarios'"><span style="color: #52c41a">✓ {{ record.passed_scenarios }}</span> / <span style="color: #ff4d4f">✗ {{ record.failed_scenarios }}</span></template>
          <template v-if="column.key === 'case_stats'">
            <template v-if="record.test_mode === 'perf_test'">
              <div style="font-size: 12px; line-height: 1.6">
                <div>总请求 {{ record.total_steps ?? 0 }}</div>
                <div>
                  成功率 {{ record.total_steps ? ((record.passed_steps ?? 0) / record.total_steps * 100).toFixed(1) : '0.0' }}%
                  · 平均耗时 {{ record.avg_iteration_duration_ms ?? '-' }}ms
                </div>
              </div>
            </template>
            <template v-else>
              <span style="color: #52c41a">成功用例 {{ record.passed_steps ?? 0 }}</span> /
              <span style="color: #ff4d4f">失败用例 {{ record.failed_steps ?? 0 }}</span>
            </template>
          </template>
          <template v-if="column.key === 'trigger_source'">
            <a-tag :color="record.trigger_source === 'scheduled' ? 'purple' : 'orange'">
              {{ record.trigger_source === 'scheduled' ? '定时' : '手动' }}
            </a-tag>
          </template>
          <template v-if="column.key === 'trigger_by'">{{ record.trigger_by || '-' }}</template>
          <template v-if="column.key === 'started_at'">{{ record.started_at ? dayjs(record.started_at).format('YYYY-MM-DD HH:mm:ss') : '-' }}</template>
          <template v-if="column.key === 'action'">
            <a-button type="link" size="small" @click="handleViewDetail(record)">结果详情</a-button>
            <a-button type="link" size="small" @click="handleViewReport(record)">测试报告</a-button>
          </template>
        </template>
      </a-table>
    </a-card>

    <a-drawer :open="drillVisible" width="900" @close="drillVisible = false">
      <template #title>
        <div style="display: flex; justify-content: space-between; align-items: center">
          <span>结果详情 - 级联全景报告</span>
          <a-button
            v-if="drillExecution && drillExecution.status !== 'passed' && drillExecution.status !== 'running' && drillExecution.status !== 'pending'"
            size="small"
            @click="openSelfHealing()"
          >批量AI诊断</a-button>
        </div>
      </template>
      <div v-if="drillExecution?.status === 'error' && drillScenarios.length === 0" style="padding: 24px;">
        <a-alert type="error" message="执行异常中断" :description="drillExecution.error_message || '系统运行中发生未知错误，未能生成执行数据。'" show-icon />
      </div>
      <div v-else class="drill-tree-container">
        <a-table tableLayout="fixed" :columns="drillTableColumns" :data-source="drillScenarios" :loading="drillLoading" :pagination="false" :expand-icon-column-index="-1" row-key="key" v-model:expandedRowKeys="expandedKeys" :row-class-name="(r: any) => r._type === 'scenario' ? 'row-kind-prime' : 'row-kind-sub'" size="middle">
          <template #bodyCell="{ column, record }">
            <template v-if="column.key === 'name'">
              <div class="v19-node-cell">
                <!-- 场景物理隔离：祖先竖线 -->
                <template v-for="(_, lv) in (record.ancestorsLast || [])" :key="record.key + '_lv_' + lv">
                  <div v-if="!record.ancestorsLast[lv+1] && lv < record.level - 1" class="v-line inherited" :style="{ left: (lv * 24 + 10) + 'px' }"></div>
                </template>
                <!-- 当前 L-接头：仅在 Level > 0 时显示，根场景无接头 -->
                <div v-if="record.level > 0" :class="['v-line', { 'is-last': record.isLast }]" :style="{ left: (record.level * 24 - 14) + 'px' }"></div>
                <div v-if="record.level > 0" class="h-line" :style="{ left: (record.level * 24 - 14) + 'px' }"></div>
                
                <div class="node-flex-row" :style="{ paddingLeft: (record.level * 24) + 'px' }" @click="toggleRow(record, $event)">
                  <div class="trigger-box" @click.stop="toggleRow(record)">
                    <template v-if="!record.is_leaf && record._type !== 'step'">
                      <DownOutlined v-if="expandedKeys.includes(record.key)" class="ico-main" />
                      <RightOutlined v-else class="ico-main" />
                    </template>
                    <span v-else class="ico-dot">•</span>
                  </div>
                  
                  <ApiOutlined v-if="record._type === 'step'" style="color: #faad14; margin: 0 8px" />
                  <FolderOutlined v-else-if="record._type === 'scenario'" style="color: #1890ff; margin: 0 8px" />
                  <RetweetOutlined v-else style="color: #52c41a; margin: 0 8px" />
                  
                  <div class="node-labels">
                    <a-tag 
                      v-if="record._type === 'step' && getStepTypeInfo(record.step_type)" 
                      :color="getStepTypeInfo(record.step_type)?.color"
                      size="small"
                      style="margin-right: 6px; font-weight: 500;"
                    >
                      {{ getStepTypeInfo(record.step_type)?.label }}
                    </a-tag>
                    <span class="l-major" :class="{ 'is-root': record.level === 0 }">{{ record.name }}</span>
                    <span class="l-minor-green" v-if="itDataStr(record)">({{ itDataStr(record) }})</span>
                    <span class="l-minor-gray once" v-else-if="record._type === 'iteration' && (record.iteration_index === -1 || (record.data_row?._type === 'run_once'))">(仅运行一次)</span>
                    <span class="l-minor-gray once" v-else-if="record._type === 'iteration' && !itDataStr(record)">(单次执行)</span>
                  </div>
                  <a-spin v-if="record.loading" size="small" style="margin-left: 8px" />
                </div>
              </div>
            </template>
            <template v-if="column.key === 'status'">
              <div class="status-cell-wrap">
                <a-tag size="small" :color="statusConfig[record.status]?.color" style="margin: 0">{{ statusConfig[record.status]?.text }}</a-tag>
                <a-tag v-if="getStepNode(record).manually_debugged" size="small" color="warning" style="margin: 0">人工改过</a-tag>
              </div>
            </template>
            <template v-if="column.key === 'duration'">{{ formatDuration(record.duration_ms) }}</template>
          </template>
          
          <template #expandedRowRender="{ record }">
            <div v-if="record._type === 'step' || record.is_step_proxy" class="phys-integrated-area">
              <!-- 详情区脉络贯穿：仅限非末端路径 -->
              <template v-for="(_, lv) in record.ancestorsLast" :key="lv">
                <div v-if="!record.ancestorsLast[lv+1] && lv < record.level - 1" class="v-line inherited inner" :style="{ left: (lv * 24 + 10) + 'px' }"></div>
              </template>
              <!-- 叶子节点（接口）完全不向下延伸竖线，实现 L-收口 -->
              <div v-if="!record.isLast && record.level > 0" class="v-line inner" :style="{ left: (record.level * 24 - 14) + 'px' }"></div>

              <div class="diag-detail-full" :style="{ paddingLeft: (record.level * 24 + 48) + 'px' }">
                <div class="main-tabs-content">
                  <!-- 步骤详情顶栏：状态、耗时、人工改过标记与原始结果切换、内嵌调试入口 -->
                  <div class="condensed-header" style="height: auto; min-height: 28px; display: flex; align-items: center; flex-wrap: wrap; gap: 6px; padding: 4px 8px; font-style: normal">
                    <span style="color: #888; font-size: 12px">结果详情</span>
                    <template v-if="getEffectiveStepView(record).status">
                      <a-tag :color="statusConfig[getEffectiveStepView(record).status]?.color" size="small" style="margin: 0">
                        {{ statusConfig[getEffectiveStepView(record).status]?.text }}
                      </a-tag>
                      <a-tooltip
                        v-if="getStepNode(record).manually_debugged"
                        :title="`由 ${getStepNode(record).debugged_by_name || '当前用户'} 于 ${getStepNode(record).debugged_at ? dayjs(getStepNode(record).debugged_at).format('YYYY-MM-DD HH:mm:ss') : ''} 人工调试修正`"
                      >
                        <a-tag color="warning" size="small" style="margin: 0">人工改过</a-tag>
                      </a-tooltip>
                      <span v-if="getEffectiveStepView(record).duration_ms !== undefined" style="font-size: 12px; color: #888">
                        耗时: {{ formatDuration(getEffectiveStepView(record).duration_ms) }}
                      </span>

                      <!-- 修正后结果 vs 原始失败结果切换 & 还原 -->
                      <template v-if="getStepNode(record).manually_debugged && getStepNode(record).original_status">
                        <a-segmented
                          :value="stepSnapshotViewMode[getStepNode(record).id] || 'current'"
                          size="small"
                          :options="[
                            { label: '修正后结果', value: 'current' },
                            { label: '原始失败快照', value: 'original' },
                          ]"
                          @change="(val: any) => (stepSnapshotViewMode[getStepNode(record).id] = val)"
                        />
                        <a-popconfirm
                          title="确认将该步骤还原为原始失败结果并重算报告吗？"
                          ok-text="还原"
                          cancel-text="取消"
                          @confirm="handleRevertStepFix(record)"
                        >
                          <a-button
                            size="small"
                            danger
                            ghost
                            :loading="revertingStep[getStepNode(record).id]"
                          >
                            还原原始结果
                          </a-button>
                        </a-popconfirm>
                      </template>

                      <div style="margin-left: auto; display: flex; align-items: center; gap: 6px">
                        <a-button
                          v-if="getStepNode(record).status !== 'passed' && getStepNode(record).step_id"
                          size="small"
                          @click="openSelfHealing([getStepNode(record).step_id], record._parent_scenario_id)"
                        >单独诊断</a-button>
                        <a-button
                          v-if="getStepNode(record).step_type !== 'ui_action'"
                          size="small"
                          type="primary"
                          ghost
                          :loading="jumpingToDebug[getStepNode(record).id]"
                          @click="handleJumpToDebug(record)"
                        >调试</a-button>
                      </div>
                    </template>
                  </div>

                  <!-- 显式错误提示：当接口无法执行或报错时 -->
                  <div v-if="getEffectiveStepView(record).error_message" style="margin-bottom: 8px;">
                    <a-alert type="error" :message="getEffectiveStepView(record).error_message" banner size="small" />
                  </div>

                  <!-- multipart文件上传型步骤:回显这次实际上传的文件名(不含二进制内容) -->
                  <div v-if="getEffectiveStepView(record).request_data?.body_files?.length" style="margin-bottom: 8px; font-size: 12px; color: #8c8c8c">
                    上传文件:
                    <a-tag v-for="f in getEffectiveStepView(record).request_data?.body_files || []" :key="f.field_name" size="small">
                      {{ f.field_name }}={{ f.filename }}
                    </a-tag>
                  </div>

                  <a-tabs size="small" type="card" class="compact-tabs" :defaultActiveKey="getEffectiveStepView(record).error_message ? 'err' : (getEffectiveStepView(record).step_type === 'ui_action' && getEffectiveStepView(record).response_data?.screenshot_path ? 'shot' : (getEffectiveStepView(record).response_data ? 'res' : 'asrt'))">
                    <a-tab-pane key="err" tab="控制台异常" v-if="getEffectiveStepView(record).error_message">
                      <div class="error-detail-box">{{ getEffectiveStepView(record).error_message }}</div>
                    </a-tab-pane>
                    <a-tab-pane
                      key="shot"
                      tab="步骤截图"
                      v-if="getEffectiveStepView(record).step_type === 'ui_action' && getEffectiveStepView(record).response_data?.screenshot_path"
                    >
                      <img
                        :src="uiArtifactUrl(getEffectiveStepView(record).response_data?.screenshot_path || '')"
                        alt="UI 自动化步骤截图"
                        style="max-width: 100%; border-radius: 4px; border: 1px solid #333"
                      />
                      <div
                        v-if="getEffectiveStepView(record).response_data?.design_comparison"
                        style="margin-top: 8px; font-size: 12px; color: #8c8c8c"
                      >
                        设计稿比对结果：{{ getEffectiveStepView(record).response_data?.design_comparison?.overall_verdict || '-' }}
                      </div>
                    </a-tab-pane>
                    <a-tab-pane key="res" tab="接口快照" v-if="getEffectiveStepView(record).response_data">
                      <pre class="json-code-box">{{ JSON.stringify(getEffectiveStepView(record).response_data, null, 2) }}</pre>
                    </a-tab-pane>
                    <a-tab-pane key="req" tab="请求参数" v-if="getEffectiveStepView(record).request_data">
                      <pre class="json-code-box">{{ JSON.stringify(getEffectiveStepView(record).request_data, null, 2) }}</pre>
                    </a-tab-pane>
                    <a-tab-pane key="asrt" tab="断言" v-if="getEffectiveStepView(record).assertions_result">
                      <pre class="json-code-box">{{ JSON.stringify(getEffectiveStepView(record).assertions_result, null, 2) }}</pre>
                    </a-tab-pane>
                    <a-tab-pane key="ext" tab="提取变量" v-if="getEffectiveStepView(record).extracted_vars && Object.keys(getEffectiveStepView(record).extracted_vars).length">
                      <pre class="json-code-box">{{ JSON.stringify(getEffectiveStepView(record).extracted_vars, null, 2) }}</pre>
                    </a-tab-pane>
                  </a-tabs>
                </div>
              </div>
            </div>
          </template>
        </a-table>
      </div>
    </a-drawer>

    <SelfHealingPanel
      v-if="drillExecution"
      v-model:open="selfHealingVisible"
      :execution-id="drillExecution.id"
      :step-ids="selfHealingStepIds"
      :scenario-id="selfHealingScenarioId"
      @merged="handleSelfHealingMerged"
    />

    <!-- P1/P2/P3: 当前页轻量内嵌调试抽屉 -->
    <ExecutionStepDebugDrawer
      v-if="drillExecution"
      v-model:open="stepDebugDrawerOpen"
      :execution-id="drillExecution.id"
      :step-id="activeDebugStepNode?.step_id || activeDebugStepNode?.id || ''"
      :step-execution-id="activeDebugStepNode?.id"
      :step-name="activeDebugStepNode ? stepDisplayName(activeDebugStepNode) : ''"
      :asset-id="activeDebugStepNode?.asset_id || stepDebugContext?.asset_id"
      :asset-name="activeDebugStepNode?.asset_name || stepDebugContext?.asset_name"
      :space="stepDebugContext?.space || drillExecution.space"
      :debug-context="stepDebugContext"
      @fixed="handleStepManualFixed"
      @synced="handleStepConfigSynced"
    />

    <!-- 测试报告:普通/数据驱动/压测通用,按 test_mode 调整口径展示 -->
    <a-drawer
      :open="reportVisible"
      width="960"
      @close="reportVisible = false; stopAiReportPolling(); trendChartInstance?.dispose(); trendChartInstance = null"
    >
      <template #title>
        <div style="display: flex; justify-content: space-between; align-items: center">
          <div>
            <span>{{ reportData?.report_title || '测试报告' }}</span>
            <span v-if="reportData?.report_title_detail" style="font-size: 12px; color: #999; margin-left: 10px">
              {{ reportData.report_title_detail }}
            </span>
          </div>
          <div style="margin-right: 24px">
            <a-button
              v-if="!aiReportStatus?.exists || aiReportStatus.status === 'failed'"
              size="small"
              type="primary"
              ghost
              @click="aiReportModalOpen = true"
            >
              {{ aiReportStatus?.status === 'failed' ? '重新生成 AI 分析' : 'AI 分析' }}
            </a-button>
            <a-tag v-else-if="aiReportStatus.status === 'pending' || aiReportStatus.status === 'generating'" color="processing">
              <LoadingOutlined /> AI 报告生成中...
            </a-tag>
            <a-space v-else-if="aiReportStatus.status === 'completed'">
              <a-button size="small" @click="aiReportEditorOpen = true">编辑报告</a-button>
              <a-button size="small" @click="handleDownloadAiReport">下载报告</a-button>
              <a-button v-if="!aiReportStatus.share_token" size="small" @click="handleShareAiReport">生成分享链接</a-button>
              <template v-else>
                <a-button size="small" @click="handleShareAiReport">复制分享链接</a-button>
                <a-button size="small" danger @click="handleUnshareAiReport">撤销分享</a-button>
              </template>
              <a-button size="small" @click="aiReportModalOpen = true">重新生成</a-button>
            </a-space>
          </div>
        </div>
      </template>
      <a-alert
        v-if="aiReportStatus?.status === 'failed' && aiReportStatus.error_message"
        type="error"
        :message="`AI报告生成失败: ${aiReportStatus.error_message}`"
        show-icon
        closable
        style="margin-bottom: 16px"
      />
      <AiParseFallbackModal
        v-model:open="aiReportModalOpen"
        title="AI 分析生成报告"
        category="api_report"
        default-prompt-type="report_ai_analysis"
        @confirm="handleAiReportConfirm"
      />
      <a-spin :spinning="reportLoading">
        <template v-if="reportData">
          <a-descriptions bordered size="small" :column="2" style="margin-bottom: 20px">
            <a-descriptions-item label="测试环境">{{ reportData.environment_name || '-' }}</a-descriptions-item>
            <a-descriptions-item label="域名">{{ reportData.domain || '-' }}</a-descriptions-item>
            <a-descriptions-item label="开始时间">{{ reportData.started_at ? dayjs(reportData.started_at).format('YYYY-MM-DD HH:mm:ss') : '-' }}</a-descriptions-item>
            <a-descriptions-item label="结束时间">{{ reportData.finished_at ? dayjs(reportData.finished_at).format('YYYY-MM-DD HH:mm:ss') : '-' }}</a-descriptions-item>
            <a-descriptions-item label="模式">
              <a-tag :color="testModeConfig[reportData.test_mode || 'normal']?.color">
                {{ testModeConfig[reportData.test_mode || 'normal']?.text }}
              </a-tag>
              <a-tag v-if="reportData.test_mode === 'perf_test' && reportData.perf_mode" :color="perfModeConfig[reportData.perf_mode]?.color">
                {{ perfModeConfig[reportData.perf_mode]?.text || reportData.perf_mode }}
              </a-tag>
            </a-descriptions-item>
            <a-descriptions-item label="状态">
              <a-tag :color="statusConfig[reportData.status]?.color">{{ statusConfig[reportData.status]?.text }}</a-tag>
              <a-tag v-if="reportData.has_manual_override" color="warning" style="margin-left: 6px">
                人工改过 ({{ reportData.manual_override_count || 1 }}步)
              </a-tag>
            </a-descriptions-item>
            <a-descriptions-item label="总用例数">{{ reportData.case_count ?? reportData.total_steps ?? 0 }}</a-descriptions-item>
            <a-descriptions-item label="涉及接口数">{{ reportData.interface_count ?? '-' }}</a-descriptions-item>
            <template v-if="reportData.test_mode !== 'perf_test'">
              <a-descriptions-item label="总请求数">{{ reportData.total_steps ?? 0 }}</a-descriptions-item>
              <a-descriptions-item label="通过率">{{ reportData.pass_rate ?? 0 }}%</a-descriptions-item>
              <a-descriptions-item label="成功数">{{ reportData.passed_steps ?? 0 }}</a-descriptions-item>
              <a-descriptions-item label="失败数">
                <span :style="{ color: reportData.failed_steps > 0 ? '#ff4d4f' : undefined }">{{ reportData.failed_steps ?? 0 }}</span>
              </a-descriptions-item>
            </template>

            <template v-if="reportData.test_mode === 'perf_test' && reportData.overall_perf_stats">
              <a-descriptions-item label="请求总数">{{ reportData.overall_perf_stats.total_requests }}</a-descriptions-item>
              <a-descriptions-item label="通过率">{{ reportData.overall_perf_stats.success_rate ?? 0 }}%</a-descriptions-item>
              <a-descriptions-item label="成功请求数">{{ reportData.overall_perf_stats.passed ?? 0 }}</a-descriptions-item>
              <a-descriptions-item label="失败请求数">
                <span :style="{ color: reportData.overall_perf_stats.failed > 0 ? '#ff4d4f' : undefined }">{{ reportData.overall_perf_stats.failed ?? 0 }}</span>
              </a-descriptions-item>
              <a-descriptions-item label="TPS">{{ reportData.overall_perf_stats.tps }}</a-descriptions-item>
              <a-descriptions-item label="平均耗时(Avg)">{{ reportData.overall_perf_stats.avg_ms }}ms</a-descriptions-item>
              <a-descriptions-item label="最小耗时(Min)">{{ reportData.overall_perf_stats.min_ms }}ms</a-descriptions-item>
              <a-descriptions-item label="最大耗时(Max)">{{ reportData.overall_perf_stats.max_ms }}ms</a-descriptions-item>
              <a-descriptions-item label="P90 耗时">{{ reportData.overall_perf_stats.p90_ms }}ms</a-descriptions-item>
              <a-descriptions-item label="P95 耗时">{{ reportData.overall_perf_stats.p95_ms }}ms</a-descriptions-item>
              <a-descriptions-item label="P99 耗时">{{ reportData.overall_perf_stats.p99_ms }}ms</a-descriptions-item>
            </template>
          </a-descriptions>

          <template v-if="reportData.test_mode === 'perf_test' && reportData.trend?.length">
            <a-divider orientation="left" style="font-size: 13px">TPS / 响应时间 / 并发数趋势</a-divider>
            <div ref="trendChartRef" style="height: 320px; margin-bottom: 20px"></div>
          </template>

          <a-divider orientation="left" style="font-size: 13px">
            {{ reportData.test_mode === 'perf_test' ? '普通接口性能指标' : '接口执行明细' }}
          </a-divider>
          <div style="display: flex; justify-content: flex-end; align-items: center; margin-bottom: 8px">
            <a-checkbox v-model:checked="onlyFailed">只看失败</a-checkbox>
          </div>
          <a-table
            :columns="reportData.test_mode === 'perf_test' ? stepStatsColumns : simpleStepStatsColumns"
            :data-source="normalStepStats"
            row-key="step_id"
            size="small"
            :scroll="{ x: 'max-content' }"
            :pagination="{ pageSize: stepStatsPageSize, showSizeChanger: true, pageSizeOptions: ['20', '50', '100'], showTotal: (t: number) => `共 ${t} 条` }"
            @change="handleStepStatsPageChange"
          >
            <template #bodyCell="{ column, record }">
              <template v-if="column.key === 'step_name'">
                <span>{{ record.step_name }}</span>
                <a-tag v-if="record.manually_debugged" color="warning" size="small" style="margin-left: 6px">人工改过</a-tag>
              </template>
              <template v-if="column.key === 'failed'">
                <span :style="{ color: record.failed > 0 ? '#ff4d4f' : undefined }">{{ record.failed }}</span>
              </template>
              <template v-if="column.key === 'success_rate'">{{ record.success_rate ?? '-' }}%</template>
              <template v-if="['avg_ms', 'min_ms', 'max_ms', 'p90_ms', 'p95_ms', 'p99_ms'].includes(column.key)">{{ record[column.key] }}ms</template>
            </template>
          </a-table>

          <template v-if="streamStepStats.length">
            <a-divider orientation="left" style="font-size: 13px">流式接口性能指标</a-divider>
            <a-table
              :columns="streamStatsColumns"
              :data-source="streamStepStats"
              row-key="step_id"
              size="small"
              :scroll="{ x: 'max-content' }"
              :pagination="{ pageSize: 20 }"
            >
              <template #bodyCell="{ column, record }">
                <template v-if="column.key === 'success_rate'">{{ record.success_rate ?? '-' }}%</template>
                <template v-if="['avg_ttfb_ms', 'p95_ttfb_ms', 'avg_ttc_ms'].includes(column.key)">{{ record[column.key] ?? '-' }}ms</template>
                <template v-if="column.key === 'avg_token_speed'">{{ record.avg_token_speed ?? '-' }}</template>
              </template>
            </a-table>
          </template>

          <template v-if="reportData.test_mode === 'data_driven' && reportData.data_rows?.length">
            <a-divider orientation="left" style="font-size: 13px">测试数据范围(数据驱动表)</a-divider>
            <a-table
              :columns="dataRowColumns"
              :data-source="reportData.data_rows"
              size="small"
              :pagination="{ pageSize: 10 }"
              :row-key="(_record: any, index: number) => index"
            />
          </template>
        </template>
      </a-spin>

      <AiReportEditor v-model:open="aiReportEditorOpen" :execution-id="currentExecutionId" />
    </a-drawer>
  </div>
</template>

<style scoped>
.status-cell-wrap {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.api-executions { padding: 24px; background: #000; min-height: 100vh; color: #eee; }
.page-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 24px; color: #fff; }
.header-title h2 { margin: 0; color: #fff; letter-spacing: 1px; }

.stats-row { margin-bottom: 24px; }
.stat-card { 
  background: linear-gradient(145deg, #1a1a1a, #0d0d0d) !important; 
  border: 1px solid #333 !important; 
  border-radius: 8px;
  box-shadow: 0 4px 12px rgba(0,0,0,0.5);
  transition: transform 0.2s, box-shadow 0.2s;
}
.stat-card:hover {
  transform: translateY(-2px);
  box-shadow: 0 6px 16px rgba(24, 144, 255, 0.15);
  border-color: #444 !important;
}

.stat-card :deep(.ant-statistic-title) { color: #888; font-size: 14px; margin-bottom: 8px; }
.stat-card :deep(.ant-statistic-content) { font-weight: 700; }
.stat-card :deep(.ant-statistic-content-prefix) { margin-right: 12px; font-size: 20px; }

.main-list-card { 
  background: #0d0d0d !important; 
  border: 1px solid #222 !important; 
  border-radius: 8px;
}

/* 诊断大屏 */
.drill-tree-container :deep(.ant-table-tbody > tr > td) { border: none !important; padding: 0 !important; background: #1d1d1d !important; }
.drill-tree-container :deep(.row-kind-prime > td) { background: #1a1a1a !important; border-top: 1px solid #333 !important; } /* 场景根部边框加强隔离 */

/* 详情区：高密融合 */
.drill-tree-container :deep(.ant-table-expanded-row > td) { padding: 0 !important; background: #000 !important; }
.phys-integrated-area { position: relative; width: 100%; display: flex; }
.diag-detail-full { flex: 1; padding: 4px 24px 12px 0; position: relative; display: flex; min-height: 100px; } /* 压缩填充 */

.main-tabs-content { flex: 1; min-width: 0; width: 0; }
.condensed-header { font-size: 10px; color: #333; height: 16px; border-bottom: 1px solid #222; margin-bottom: 4px; padding-left: 8px; font-style: italic; }

/* 物理连线：V19 隔离引擎 */
.v-line { position: absolute; top: 0; bottom: 0; width: 1px; border-left: 1px solid #444; z-index: 10; }
.v-line.inherited { border-left-color: #333; }
.v-line.is-last { height: 24px; bottom: auto; } /* 叶子节点收口 */
.v-line.inner { top: -1px; }
.h-line { position: absolute; top: 24px; height: 1px; width: 14px; border-top: 1px solid #444; z-index: 10; }

.node-flex-row { cursor: pointer; display: flex; align-items: center; min-height: 48px; padding: 12px 0; z-index: 20; position: relative; transition: all 0.2s; }
.node-flex-row:hover { background: rgba(255,255,255,0.02); }

.trigger-box { width: 24px; display: flex; justify-content: center; align-items: center; color: #888; }
.ico-dot { color: #333; }

.node-labels { flex: 1; display: flex; align-items: baseline; gap: 8px; overflow: hidden; padding-right: 200px; }
.l-major { color: #aaa; font-size: 13px; transition: color 0.2s; }
.l-major.is-root { color: #1890ff; font-weight: 600; font-size: 14px; }
.l-minor-green { color: #52c41a; font-size: 11px; font-family: monospace; opacity: 0.8; font-weight: 500; }
.l-minor-gray { color: #555; font-size: 11px; font-style: italic; }
.node-flex-row:hover .l-major { color: #fff; }

.compact-tabs :deep(.ant-tabs-nav) { margin-bottom: 0 !important; }

/* JSON 对齐与全轴滚动支持 */
.json-code-box { 
  background: #000 !important; 
  color: #9eccfa; 
  padding: 12px; 
  font-size: 12px; 
  border: 1px solid #222; 
  border-radius: 0 0 4px 4px; 
  margin: 0; 
  border-top: none; 
  max-height: 600px;
  overflow: auto; 
  white-space: pre; 
  font-family: 'JetBrains Mono', 'Fira Code', monospace;
  line-height: 1.5;
}

.error-detail-box { color: #ff4d4f; padding: 12px; background: rgba(255,0,0,0.05); border: 1px solid #333; }
</style>
