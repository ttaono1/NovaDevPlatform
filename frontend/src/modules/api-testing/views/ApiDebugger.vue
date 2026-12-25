<!--
接口调试页面 (Postman 风格)

功能：
- HTTP 请求 (GET/POST/PUT/DELETE/PATCH)
- WebSocket 连接和消息
- MQTT 订阅/发布
- 请求/响应区域
- 环境变量引用
-->

<script setup lang="ts">
import { ref, reactive, watch, onUnmounted, computed } from 'vue'
import { message } from 'ant-design-vue'
import {
  SendOutlined,
  PlusOutlined,
  DeleteOutlined,
  BugOutlined,
  DisconnectOutlined,
  LinkOutlined,
  SaveOutlined,
  ClearOutlined,
  UndoOutlined,
  QuestionCircleOutlined,
  PlayCircleOutlined,
  UploadOutlined,
} from '@ant-design/icons-vue'
import { debugApi, apiAssetApi, scenarioApi, stepApi, environmentApi, testFileApi } from '@/modules/api-testing/api/apiTestApi'
import { projectApi } from '@/api'
import { useProjectStore } from '@/stores/project'
import { useUserStore } from '@/stores/user'
import { useSpaceStore, type SpaceType } from '@/stores/space'
import EnvironmentSelector from '@/components/common/EnvironmentSelector.vue'
import LogViewer from '@/components/console/LogViewer.vue'

const projectStore = useProjectStore()
const userStore = useUserStore()
const spaceStore = useSpaceStore()
const currentSpace = computed<SpaceType>(() => spaceStore.currentSpace)

// 断言执行结果里的 operator 是后端存的原始值(eq/ne/...),只读展示时映射成中文,
// 避免用户在调试结果面板里看到 "ne" 这种看不懂的英文缩写
const ASSERTION_OPERATOR_LABELS: Record<string, string> = {
  eq: '等于', '==': '等于', equals: '等于',
  ne: '不等于', '!=': '不等于', not_equals: '不等于',
  gt: '大于', '>': '大于',
  lt: '小于', '<': '小于',
  gte: '大于等于', '>=': '大于等于',
  lte: '小于等于', '<=': '小于等于',
  contains: '包含', not_contains: '不包含', regex: '正则匹配',
  exists: '存在', not_exists: '不存在',
  is_null: '为null', not_null: '不为null', is_empty: '为空',
}
function operatorLabel(op: string) {
  return ASSERTION_OPERATOR_LABELS[op] || op
}

// ============ 环境变量 ============
const selectedEnvId = ref<string | undefined>(undefined)
const selectedEnvName = ref<string>('')
const envVariables = ref<Record<string, string>>({})
const regenerateTokenBeforeRun = ref(false)

const ENV_CACHE_PREFIX = 'api_debugger_env_cache'
function loadCachedEnvForSpace(space: string) {
  try {
    const cachedEnvId = localStorage.getItem(`${ENV_CACHE_PREFIX}_${space}`)
    selectedEnvId.value = cachedEnvId || undefined
  } catch (e) {
    console.error('加载环境变量缓存失败', e)
  }
}
loadCachedEnvForSpace(currentSpace.value)
watch(currentSpace, (newSpace) => {
  loadCachedEnvForSpace(newSpace)
})
watch(selectedEnvId, (val) => {
  const key = `${ENV_CACHE_PREFIX}_${currentSpace.value}`
  if (val) localStorage.setItem(key, val)
  else localStorage.removeItem(key)
})

function handleEnvChange(env: { id: string; name: string; variables: Record<string, string> } | null) {
  envVariables.value = env?.variables || {}
  selectedEnvName.value = env?.name || ''
}

// 勾选了「执行前重新生成Token」时,先跑一遍该环境认证配置里的登录请求,把新 token 写回
// 环境变量,再刷新本地 envVariables,让接下来的请求用上最新值。返回 false 表示应中止本次发送。
async function ensureFreshToken(): Promise<boolean> {
  if (!regenerateTokenBeforeRun.value) return true
  if (!selectedEnvId.value) {
    message.warning('请先选择一个环境')
    return false
  }
  try {
    const tokRes: any = await environmentApi.generateToken(selectedEnvId.value)
    const env: any = await environmentApi.get(selectedEnvId.value)
    const variables: Record<string, string> = {}
    ;(env.variables || []).forEach((v: any) => { if (v.key) variables[v.key] = v.value })
    // 无基线/他空间写权限时后端仅在内存返回新 token，不会落库，需用返回值覆盖本地变量
    if (tokRes?.variable && tokRes?.value) {
      variables[tokRes.variable] = tokRes.value
    }
    envVariables.value = variables
    return true
  } catch (e: any) {
    message.error('生成Token失败: ' + (e.response?.data?.detail || e.message || '未知错误'))
    return false
  }
}

// ============ 协议切换 ============
const activeProtocol = ref<'http' | 'websocket' | 'mqtt'>('http')

// ============ HTTP ============
const httpMethod = ref('GET')
const httpUrl = ref('https://api.example.com/users')
const httpSending = ref(false)
const httpActiveTab = ref('params')
const httpResponseTab = ref('body')
const verifySSL = ref(true)

const httpMethods = ['GET', 'POST', 'PUT', 'DELETE', 'PATCH', 'HEAD', 'OPTIONS']
const methodColors: Record<string, string> = {
  GET: '#52c41a', POST: '#faad14', PUT: '#1890ff',
  DELETE: '#ff4d4f', PATCH: '#722ed1', HEAD: '#8c8c8c', OPTIONS: '#13c2c2',
}

const httpParams = ref([
  { key: 'page', value: '1', enabled: true },
  { key: 'size', value: '20', enabled: true },
])

const httpHeaders = ref([
  { key: 'Content-Type', value: 'application/json', enabled: true },
  { key: 'Authorization', value: 'Bearer {{token}}', enabled: true },
])

const httpBody = ref('{\n  "username": "admin",\n  "password": "123456"\n}')
const httpFormBody = ref([
  { key: 'username', value: 'admin', enabled: true },
  { key: 'password', value: '123456', enabled: true },
])
const httpBodyType = ref('json')
// multipart/form-data 的文件字段:选中文件后立即调 testFileApi.upload() 拿到 fileId,
// 后面发请求/保存资产/保存步骤时只带 fileId 引用,不重复上传——跟证书上传(handleUploadCert)
// "选完立即上传拿id"是同一个交互模式
const httpBodyFiles = ref<{ key: string; fileId?: string; filename?: string; uploading?: boolean }[]>([
  { key: 'file' },
])

// 三处(发送/保存资产/保存步骤)都要按 httpBodyType 把 body 转成最终payload,统一到这一个函数,
// 不再各自重复实现一遍(之前"保存为步骤"那处甚至漏了form类型的转换,body_type='form'时会把
// 表单行数组本身错当body发出去——顺带修掉)
function buildHttpBodyConfig(): { body: any; body_type: string; body_files?: { field_name: string; file_id: string }[] } {
  if (httpBodyType.value === 'form') {
    const b: any = {}
    httpFormBody.value.forEach(p => { if (p.enabled && p.key) b[p.key] = p.value })
    return { body: b, body_type: 'form' }
  }
  if (httpBodyType.value === 'multipart') {
    const b: any = {}
    httpFormBody.value.forEach(p => { if (p.enabled && p.key) b[p.key] = p.value })
    const body_files = httpBodyFiles.value
      .filter(f => f.fileId && f.key)
      .map(f => ({ field_name: f.key, file_id: f.fileId! }))
    return { body: b, body_type: 'multipart', body_files }
  }
  if (httpBodyType.value === 'none') {
    return { body: undefined, body_type: 'none' }
  }
  return { body: httpBody.value, body_type: httpBodyType.value }
}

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
  return false // 阻止 a-upload 自己再发一次请求,上传已经在这里手动做完了
}

// 前置脚本 / 后置脚本 / 断言 / 提取
const preScript = ref('')
const postScript = ref('')
const assertions = ref<{ field: string; operator: string; expected: string; enabled: boolean; type?: string }[]>([
  { field: 'status_code', operator: 'eq', expected: '200', enabled: true },
])
const extractors = ref<{ name: string; source: string; expression: string; type: string; enabled: boolean }[]>([])

// 响应
const httpResponse = reactive({
  status: 0,
  statusText: '',
  time: 0,
  size: '',
  headers: [] as { key: string; value: string }[],
  body: '',
  assertionResults: [] as { field: string; operator: string; expected: any; actual: any; passed: boolean }[],
  extractedVariables: {} as Record<string, any>,
  scriptLogs: [] as string[],
})

function buildDetailedConsoleLogs(config: any, _payload: any, data: any, errMessage?: string): string[] {
  const logs: string[] = []
  const timestamp = new Date().toISOString().replace('T', ' ').substring(0, 19)

  const reqObj = data?.request || {}
  const sentMethod = reqObj.method || config.method
  const sentUrl = reqObj.url || config.url
  const sentHeaders = reqObj.headers || config.headers || {}
  const sentParams = reqObj.params || config.params || {}
  const sentBody = reqObj.body ?? config.body

  logs.push(`================ [ HTTP Request ] ${sentMethod} ${sentUrl} ================`)
  logs.push(`[Time]: ${timestamp}`)
  if (selectedEnvId.value) {
    const envDisp = selectedEnvName.value ? `${selectedEnvName.value} (${selectedEnvId.value})` : selectedEnvId.value
    logs.push(`[Environment]: ${envDisp}`)
  }

  // 1. 前置脚本与日志
  const scriptLogs = data?.logs || []
  logs.push(`▶ 1. Pre-Script Logs (前置处理与脚本日志: ${scriptLogs.length} 条)`)
  if (scriptLogs.length > 0) {
    scriptLogs.forEach((l: string) => logs.push(`   ${l}`))
  } else {
    logs.push(`   (无前置脚本输出)`)
  }

  // 2. 完整请求参数
  logs.push(`▶ 2. Request Details (完整请求参数)`)
  logs.push(`   Method: ${sentMethod}`)
  logs.push(`   URL: ${sentUrl}`)

  if (Object.keys(sentParams).length > 0) {
    logs.push(`   Query Params: ${JSON.stringify(sentParams)}`)
  }
  logs.push(`   Headers:`)
  Object.entries(sentHeaders).forEach(([k, v]) => {
    logs.push(`     ${k}: ${v}`)
  })

  if (sentBody !== undefined && sentBody !== null && sentBody !== '') {
    const bodyStr = typeof sentBody === 'object' ? JSON.stringify(sentBody, null, 2) : String(sentBody)
    logs.push(`   Body:`)
    bodyStr.split('\n').forEach(line => logs.push(`     ${line}`))
  } else {
    logs.push(`   Body: (Empty / 无请求体)`)
  }

  // 3. 完整响应详情
  const respObj = data?.response || {}
  const statusCode = respObj.status_code || data?.status_code || 0
  const statusText = statusCode === 200 ? 'OK' : statusCode ? `HTTP ${statusCode}` : 'Error'
  const durationMs = data?.duration_ms || 0
  const sizeBytes = respObj.text ? respObj.text.length : 0

  logs.push(`▶ 3. Response Details (完整响应详情)`)
  if (errMessage && !statusCode) {
    logs.push(`   Status: ❌ 系统/网络故障`)
    logs.push(`   Error Detail: ${errMessage}`)
  } else {
    const statusIcon = statusCode >= 200 && statusCode < 300 ? '✅' : '❌'
    logs.push(`   Status: ${statusIcon} ${statusCode} ${statusText}  |  Time: ${durationMs}ms  |  Size: ${sizeBytes} B`)

    const respHeaders = respObj.headers || {}
    if (Object.keys(respHeaders).length > 0) {
      logs.push(`   Response Headers:`)
      Object.entries(respHeaders).forEach(([k, v]) => {
        logs.push(`     ${k}: ${v}`)
      })
    }
  }

  // 4. 断言结果
  const assertions = data?.assertion_results || []
  logs.push(`▶ 4. Assertion Results (断言校验结果: ${assertions.length})`)
  if (assertions.length > 0) {
    assertions.forEach((ar: any) => {
      const icon = ar.passed ? '✅ [PASS]' : '❌ [FAIL]'
      const op = operatorLabel(ar.operator)
      const hideExp = ['is_null', 'not_null', 'is_empty', 'exists', 'not_exists'].includes(ar.operator)
      const expStr = hideExp ? '' : ` "${ar.expected}"`
      const actualStr = ar.actual === null ? 'null' : (typeof ar.actual === 'object' ? JSON.stringify(ar.actual) : ar.actual)
      logs.push(`   ${icon} ${ar.field} ${op}${expStr}${!ar.passed ? ` (实际提取值: ${actualStr})` : ''}`)
    })
  } else {
    logs.push(`   (无生效断言)`)
  }

  // 5. 变量提取与后置处理
  const extracted = data?.extracted_variables || {}
  const extractedKeys = Object.keys(extracted)
  logs.push(`▶ 5. Post-Script & Variable Extraction (变量提取与后置处理: ${extractedKeys.length})`)
  if (extractedKeys.length > 0) {
    extractedKeys.forEach(k => {
      logs.push(`   [Extract] ${k} = ${JSON.stringify(extracted[k])}`)
    })
  } else {
    logs.push(`   (无变量被提取)`)
  }

  logs.push(`================================================================================`)
  return logs
}

async function handleSendHttp() {
  if (!(await ensureFreshToken())) return

  httpSending.value = true

  // 转换 Params 和 Headers 为对象
  const params: Record<string, any> = {}
  httpParams.value.forEach(p => { if (p.enabled && p.key) params[p.key] = p.value })

  const headers: Record<string, any> = {}
  httpHeaders.value.forEach(h => { if (h.enabled && h.key) headers[h.key] = h.value })

  const config = {
    method: httpMethod.value,
    url: httpUrl.value.trim(),
    params,
    headers,
    ...buildHttpBodyConfig(),
    verify_ssl: verifySSL.value
  }

  const payload = {
    protocol_type: 'http',
    config,
    env_id: selectedEnvId.value,
    variables: { ...envVariables.value }, // 注入环境变量
    pre_script: preScript.value || undefined,
    post_script: postScript.value || undefined,
    assertions: assertions.value.filter(a => a.enabled && a.field).map(a => ({
      field: a.field, operator: a.operator, expected: a.expected,
    })),
    extractors: extractors.value.filter(e => e.enabled && e.name).map(e => ({
      name: e.name, source: e.source, expression: e.expression, type: e.type,
    })),
  }

  try {
    const res: any = await debugApi.execute(payload)
    // axios wraps in .data; our unified http already returns the data directly
    const data = res.data ?? res

    if (data.status === 'success' && data.response) {
      httpResponse.status = data.response.status_code || 200
      httpResponse.statusText = 'OK'
      httpResponse.time = data.duration_ms
      httpResponse.size = (data.response.text?.length || 0) + ' B'

      const respHeaders = data.response.headers || {}
      httpResponse.headers = Object.keys(respHeaders).map(k => ({ key: k, value: respHeaders[k] }))

      let bodyText = data.response.text || ''
      if (typeof data.response.json === 'object') {
        bodyText = JSON.stringify(data.response.json, null, 2)
      }
      httpResponse.body = bodyText
      httpResponse.assertionResults = data.assertion_results || []
      httpResponse.extractedVariables = data.extracted_variables || {}

      // 生成全面的结构化控制台日志
      httpResponse.scriptLogs = buildDetailedConsoleLogs(config, payload, data)

      // 同时也在浏览器开发者工具 Console 打印结构化数据
      try {
        console.groupCollapsed(`[NovaDev API Debug] ${config.method} ${config.url}`)
        console.log('Request Config:', config)
        console.log('Backend Payload:', payload)
        console.log('Execution Result Data:', data)
        console.groupEnd()
      } catch {}

      message.success('请求成功')
    } else {
      const resp = data.response || {}
      httpResponse.status = resp.status_code || 500
      httpResponse.statusText = resp.status_code ? 'Error' : 'Execution Failed'
      httpResponse.time = data.duration_ms || 0
      httpResponse.size = (resp.text?.length || 0) + ' B'

      // 优先显示响应体里的错误详情 (针对 404/422 等)
      let errorBody = data.error || ''
      if (resp.text) {
        errorBody = resp.text
      } else if (resp.json) {
        errorBody = JSON.stringify(resp.json, null, 2)
      }

      httpResponse.body = errorBody || 'Unknown Error'
      const respHeaders = resp.headers || {}
      httpResponse.headers = Object.keys(respHeaders).map(k => ({ key: k, value: respHeaders[k] }))
      httpResponse.assertionResults = data.assertion_results || []
      httpResponse.extractedVariables = {}

      httpResponse.scriptLogs = buildDetailedConsoleLogs(config, payload, data, data.error)

      try {
        console.groupCollapsed(`[NovaDev API Debug Error] ${config.method} ${config.url}`)
        console.error('Error Detail:', data.error)
        console.log('Backend Data:', data)
        console.groupEnd()
      } catch {}

      message.error('请求执行失败: ' + (data.error || ''))
    }
  } catch (e: any) {
    const errText = e.message || '系统内部异常'
    httpResponse.scriptLogs = buildDetailedConsoleLogs(config, payload, null, errText)
    message.error('请求系统错误: ' + errText)
  } finally {
    httpSending.value = false
  }
}

function addParam(list: any[]) {
  list.push({ key: '', value: '', enabled: true })
}

function removeParam(list: any[], index: number) {
  list.splice(index, 1)
}

// ============ 保存资产 ============
const saveModalVisible = ref(false)
const saveForm = ref({
  name: '',
  project_id: undefined as string | undefined,
  module_id: undefined as string | undefined,
  service_id: undefined as string | undefined,
  space: 'dev' as 'baseline' | 'dev' | 'test',
  folder_id: undefined as string | undefined,
})
const saveFolders = ref<any[]>([])

const saveSpaceOptions = computed(() => {
  const role = userStore.role
  const opts: { value: string; label: string }[] = [
    { value: 'dev', label: '开发空间' },
  ]
  if (role === 'test' || role === 'admin') opts.push({ value: 'test', label: '测试空间' })
  if (role === 'admin') opts.push({ value: 'baseline', label: '基线空间' })
  return opts
})

function findDefaultFolder(tree: any[]): any | undefined {
  for (const n of tree || []) {
    if (n.is_default) return n
    if (n.children && n.children.length) {
      const found = findDefaultFolder(n.children)
      if (found) return found
    }
  }
  return undefined
}

const saveProjects = ref<any[]>([])
const saveModules = ref<any[]>([])
const saveServices = ref<any[]>([])

async function handleOpenSaveDialog() {
  saveModalVisible.value = true
  saveForm.value.project_id = undefined
  saveForm.value.module_id = undefined
  saveForm.value.service_id = undefined
  saveForm.value.name = ''
  const canUseCurrent = saveSpaceOptions.value.some(o => o.value === currentSpace.value)
  saveForm.value.space = canUseCurrent ? currentSpace.value : 'dev'
  saveForm.value.folder_id = undefined
  try {
    const res: any = await projectApi.list({ page: 1, size: 100 })
    saveProjects.value = res.items || res
    const mRes: any = await apiAssetApi.getModuleTree(undefined)
    saveModules.value = mRes || []
    // 服务树是全局的，不随项目切换刷新
    const sRes: any = await apiAssetApi.getServiceTree()
    saveServices.value = sRes || []
    const fRes: any = await apiAssetApi.getPersonalFolderTree('my')
    saveFolders.value = fRes || []
    saveForm.value.folder_id = findDefaultFolder(saveFolders.value)?.id
  } catch (error) {
    console.error(error)
  }
}

async function handleProjectChange(projectId?: string) {
  saveForm.value.module_id = undefined
  try {
    const mRes: any = await apiAssetApi.getModuleTree(projectId)
    saveModules.value = mRes || []
  } catch (error) {
    console.error(error)
  }
}

async function handleSaveAsset() {
  if (!saveForm.value.name.trim()) {
    message.warning('请输入资产名称')
    return
  }
  if (saveForm.value.space === 'dev' && !saveForm.value.folder_id) {
    message.warning('请选择个人文件夹')
    return
  }

  const payload: any = {
    name: saveForm.value.name,
    protocol_type: activeProtocol.value,
    project_id: saveForm.value.project_id,
    module_id: saveForm.value.module_id,
    service_id: saveForm.value.service_id,
    space: saveForm.value.space,
    ...(saveForm.value.space === 'dev' ? { folder_id: saveForm.value.folder_id } : {}),
    config: {}
  }

  if (activeProtocol.value === 'http') {
     const params: Record<string, any> = {}
     httpParams.value.forEach(p => { if (p.enabled && p.key) params[p.key] = p.value })
     const headers: Record<string, any> = {}
     httpHeaders.value.forEach(h => { if (h.enabled && h.key) headers[h.key] = h.value })
     
     payload.config = {
       method: httpMethod.value,
       url: httpUrl.value,
       params,
       headers,
       ...buildHttpBodyConfig(),
       verify_ssl: verifySSL.value,
       pre_script: preScript.value || undefined,
       post_script: postScript.value || undefined,
       assertions: assertions.value.filter(a => a.enabled && a.field).map(a => ({
         field: a.field, operator: a.operator, expected: a.expected,
       })),
       extractors: extractors.value.filter(e => e.enabled && e.name).map(e => ({
         name: e.name, source: e.source, expression: e.expression, type: e.type,
       })),
     }
  } else if (activeProtocol.value === 'mqtt') {
    // 保存 MQTT 完整配置为资产（包含 Broker 连接、发布、订阅、脚本、断言等）
    payload.config = {
      // Broker 连接信息
      broker: mqttBroker.value,
      client_id: mqttClientId.value,
      username: mqttUsername.value || undefined,
      password: mqttPassword.value || undefined,
      // TLS/mTLS
      tls_insecure: mqttTlsInsecure.value || undefined,
      ca_cert_id: mqttCaCertId.value || undefined,
      client_cert_id: mqttClientCertId.value || undefined,
      client_key_id: mqttClientKeyId.value || undefined,
      // 发布配置
      pub_topic: mqttPubTopic.value,
      pub_payload: mqttPubPayload.value,
      pub_qos: mqttPubQos.value,
      pub_retain: mqttPubRetain.value,
      // 订阅配置
      sub_topic: mqttSubTopic.value,
      sub_qos: mqttSubQos.value,
      // 自动化步骤类型
      step_type: mqttStepType.value,
      wait_timeout: mqttWaitTimeout.value,
      // 脚本 & 断言 & 提取
      pre_script: preScript.value || undefined,
      post_script: postScript.value || undefined,
      assertions: assertions.value.filter(a => a.enabled && a.field).map(a => ({
        field: a.field, operator: a.operator, expected: a.expected,
      })),
      extractors: extractors.value.filter(e => e.enabled && e.name).map(e => ({
        name: e.name, source: e.source, expression: e.expression, type: e.type,
      })),
    }
  } else {
    message.warning('当前仅支持保存 HTTP / MQTT 类型的资产')
    return
  }

  try {
    await apiAssetApi.createAsset(payload)
    message.success('保存成功')
    saveModalVisible.value = false
  } catch (err: any) {
    message.error((err.response?.data?.detail) || err.message || '保存失败')
  }
}

// ============ 保存为场景步骤 ============
const saveStepModalVisible = ref(false)
const saveStepForm = ref({
  scenario_id: undefined as string | undefined,
  name: '',
})
const scenarios = ref<any[]>([])
const scenariosLoading = ref(false)

async function handleOpenSaveStepDialog() {
  saveStepModalVisible.value = true
  saveStepForm.value = { scenario_id: undefined, name: httpUrl.value.split('/').pop() || '新步骤' }
  scenariosLoading.value = true
  try {
    const res: any = await scenarioApi.list({ page: 1, size: 100, space: currentSpace.value })
    scenarios.value = res.items || res || []
  } catch { /* ignore */ }
  finally { scenariosLoading.value = false }
}

async function handleSaveAsStep() {
  if (!saveStepForm.value.scenario_id) { message.warning('请选择目标场景'); return }
  if (!saveStepForm.value.name.trim()) { message.warning('请输入步骤名称'); return }

  const params: Record<string, any> = {}
  httpParams.value.forEach(p => { if (p.enabled && p.key) params[p.key] = p.value })
  const headers: Record<string, any> = {}
  httpHeaders.value.forEach(h => { if (h.enabled && h.key) headers[h.key] = h.value })

  const payload: any = {
    scenario_id: saveStepForm.value.scenario_id,
    name: saveStepForm.value.name,
    step_type: 'http',
    order_index: 999,
    enabled: true,
    step_config: {},
    pre_script: undefined as string | undefined,
    post_script: undefined as string | undefined,
    assertions: [] as any[],
    extractors: [] as any[],
  }

  if (activeProtocol.value === 'http') {
    const params: Record<string, any> = {}
    httpParams.value.forEach(p => { if (p.enabled && p.key) params[p.key] = p.value })
    const headers: Record<string, any> = {}
    httpHeaders.value.forEach(h => { if (h.enabled && h.key) headers[h.key] = h.value })
    payload.step_type = 'http'
    payload.step_config = {
      type: 'http',
      method: httpMethod.value,
      url: httpUrl.value,
      params,
      headers,
      ...buildHttpBodyConfig(),
    }
    payload.pre_script = preScript.value || undefined
    payload.post_script = postScript.value || undefined
    payload.assertions = assertions.value.filter(a => a.enabled && a.field).map(a => ({
      field: a.field, operator: a.operator, expected: a.expected,
    }))
    payload.extractors = extractors.value.filter(e => e.enabled && e.name).map(e => ({
      name: e.name, source: e.source, expression: e.expression, type: e.type,
    }))
  } else if (activeProtocol.value === 'mqtt') {
    payload.step_type = 'mqtt_publish'
    payload.step_config = {
      type: 'mqtt_publish',
      broker: mqttBroker.value,
      client_id: mqttClientId.value,
      username: mqttUsername.value || undefined,
      password: mqttPassword.value || undefined,
      topic: mqttPubTopic.value,
      payload: mqttPubPayload.value,
      qos: mqttPubQos.value,
      retain: mqttPubRetain.value,
    }
  } else {
    message.warning('当前仅支持保存 HTTP / MQTT 类型的场景步骤')
    return
  }

  try {
    await stepApi.create(payload)
    message.success('已保存为场景步骤')
    saveStepModalVisible.value = false
  } catch (err: any) {
    message.error((err.response?.data?.detail) || err.message || '保存失败')
  }
}

// ============ WebSocket ============
const wsUrl = ref('ws://localhost:8080/ws')
const wsConnected = ref(false)
const wsMessage = ref('')
const wsMessages = ref<{ type: 'sent' | 'received'; content: string; time: string }[]>([
  { type: 'received', content: '{"type":"welcome","message":"Connected"}', time: '14:30:15' },
])

function handleWsConnect() {
  wsConnected.value = true
  message.success('WebSocket 已连接')
  wsMessages.value.push({ type: 'received', content: '{"type":"welcome","message":"Connected successfully"}', time: new Date().toLocaleTimeString() })
}

function handleWsDisconnect() {
  wsConnected.value = false
  message.info('WebSocket 已断开')
}

function handleWsSend() {
  if (!wsMessage.value.trim()) return
  wsMessages.value.push({ type: 'sent', content: wsMessage.value, time: new Date().toLocaleTimeString() })
  // Mock reply
  setTimeout(() => {
    wsMessages.value.push({ type: 'received', content: `{"type":"echo","data":${wsMessage.value}}`, time: new Date().toLocaleTimeString() })
  }, 300)
  wsMessage.value = ''
}

// ============ MQTT ============
const mqttBroker = ref('mqtt://broker.emqx.io:1883')
const mqttClientId = ref(`aitops-debug-${Date.now().toString(36)}`)
const mqttUsername = ref('')
const mqttPassword = ref('')
const mqttConnected = ref(false)
const mqttConnecting = ref(false)
const mqttSubTopic = ref('device/+/status')
const mqttSubQos = ref(1)
const mqttPubTopic = ref('device/cmd/control')
const mqttPubPayload = ref('{"cmd": "restart"}')
const mqttPubQos = ref(1)
const mqttPubRetain = ref(false)
const mqttMessages = ref<{ topic: string; payload: string; time: string; qos: number; direction: 'recv' | 'sent' }[]>([])
const mqttSubscriptions = ref<string[]>([])
const mqttStatusMessage = ref('未连接')

// MQTT 自动化测试步骤调试变量
const mqttStepType = ref<'mqtt_publish' | 'mqtt_subscribe' | 'mqtt_wait'>('mqtt_publish')
const mqttWaitTimeout = ref<number>(10)
const mqttWaitCondition = ref<string>('{}')
const mqttResponseTab = ref<string>('body')
const mqttActiveTab = ref<string>('pre-script')
const mqttSending = ref<boolean>(false)
const mqttResponse = reactive({
  status: 0,
  statusText: '',
  time: 0,
  size: '',
  headers: [] as { key: string; value: string }[],
  body: '',
  assertionResults: [] as { field: string; operator: string; expected: any; actual: any; passed: boolean }[],
  extractedVariables: {} as Record<string, any>,
  scriptLogs: [] as string[],
})

// TLS/mTLS 证书配置
const mqttTlsEnabled = computed(() => {
  return mqttBroker.value.startsWith('mqtts://') || 
         !!mqttCaCertId.value || 
         !!mqttClientCertId.value || 
         !!mqttClientKeyId.value
})
const mqttTlsInsecure = ref(false)
const mqttCaCertId = ref<string | undefined>(undefined)
const mqttClientCertId = ref<string | undefined>(undefined)
const mqttClientKeyId = ref<string | undefined>(undefined)

// 证书列表（用于下拉选择）
const certificates = ref<{ id: string; name: string; cert_type: string }[]>([])
async function loadCertificates() {
  try {
    const res = await fetch(`/api/v1/certificates/?_t=${Date.now()}`, {
      headers: { Authorization: `Bearer ${localStorage.getItem('token') || ''}` }
    })
    if (res.ok) {
      const data = await res.json()
      certificates.value = data
    }
  } catch { /* 加载失败不影响功能 */ }
}
loadCertificates()

// ============ 证书上传和管理 ============
const certModalVisible = ref(false)
const certSubmitting = ref(false)
const newCert = ref({
  name: '',
  cert_type: 'ca',
  content: '',
})

const certColumns = [
  { title: '证书名称', dataIndex: 'name', key: 'name' },
  { title: '类型', dataIndex: 'cert_type', key: 'cert_type', width: 160 },
  { title: '操作', key: 'action', width: 80 }
]

function openCertModal() {
  certModalVisible.value = true
  newCert.value = { name: '', cert_type: 'ca', content: '' }
  loadCertificates()
}

function handleCertFileBeforeUpload(file: File) {
  const reader = new FileReader()
  reader.onload = (e) => {
    if (e.target?.result) {
      const content = e.target.result as string
      newCert.value.content = content
      if (!newCert.value.name) {
        newCert.value.name = file.name.substring(0, file.name.lastIndexOf('.')) || file.name
      }
      
      const contentUpper = content.toUpperCase()
      const nameLower = file.name.toLowerCase()
      
      // 1. 如果内容包含 PRIVATE KEY，或者文件名包含 key，必然是私钥
      if (contentUpper.includes('PRIVATE KEY') || nameLower.includes('key')) {
        newCert.value.cert_type = 'client_key'
      }
      // 2. 如果文件名包含 ca、server 或 trust，则推导为 CA 根证书
      else if (nameLower.includes('ca') || nameLower.includes('server') || nameLower.includes('trust')) {
        newCert.value.cert_type = 'ca'
      }
      // 3. 否则默认推导为客户端证书（比如 C1.pem）
      else {
        newCert.value.cert_type = 'client_cert'
      }
    }
  }
  reader.readAsText(file)
  return false
}

async function handleUploadCert() {
  if (!newCert.value.name.trim()) {
    message.warning('请输入证书名称')
    return
  }
  if (!newCert.value.content.trim()) {
    message.warning('请输入或选择证书内容')
    return
  }

  certSubmitting.value = true
  try {
    const res = await fetch('/api/v1/certificates/', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${localStorage.getItem('token') || ''}`,
      },
      body: JSON.stringify({
        name: newCert.value.name,
        cert_type: newCert.value.cert_type,
        content: newCert.value.content,
        project_id: projectStore.currentProjectId || null,
      }),
    })
    
    if (res.ok) {
      message.success('证书上传成功')
      newCert.value = { name: '', cert_type: 'ca', content: '' }
      loadCertificates()
    } else {
      const errData = await res.json()
      message.error(errData.detail || '证书上传失败')
    }
  } catch (err: any) {
    message.error(err.message || '证书上传失败')
  } finally {
    certSubmitting.value = false
  }
}

async function handleDeleteCert(id: string) {
  try {
    const res = await fetch(`/api/v1/certificates/${id}`, {
      method: 'DELETE',
      headers: { Authorization: `Bearer ${localStorage.getItem('token') || ''}` },
    })
    if (res.ok) {
      message.success('证书删除成功')
      if (mqttCaCertId.value === id) mqttCaCertId.value = undefined
      if (mqttClientCertId.value === id) mqttClientCertId.value = undefined
      if (mqttClientKeyId.value === id) mqttClientKeyId.value = undefined
      loadCertificates()
    } else {
      const errData = await res.json()
      message.error(errData.detail || '证书删除失败')
    }
  } catch (err: any) {
    message.error(err.message || '证书删除失败')
  }
}

// 证书过滤助手
const caCerts = computed(() => certificates.value.filter(c => c.cert_type === 'ca'))
const clientCerts = computed(() => certificates.value.filter(c => c.cert_type === 'client_cert'))
const clientKeys = computed(() => certificates.value.filter(c => c.cert_type === 'client_key'))

// WebSocket 连接实例（调试会话）
let mqttWs: WebSocket | null = null

function getMqttWsUrl(): string {
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  const host = window.location.host
  return `${proto}//${host}/api/v1/executions/debugger/mqtt/ws`
}

async function handleMqttConnect() {
  if (mqttConnecting.value) return
  if (!(await ensureFreshToken())) return
  mqttConnecting.value = true

  // Clear previous response/logs
  mqttResponse.scriptLogs = []
  mqttResponse.extractedVariables = {}
  mqttResponse.assertionResults = []

  // 关闭旧连接
  if (mqttWs) {
    mqttWs.close()
    mqttWs = null
  }

  const ws = new WebSocket(getMqttWsUrl())
  mqttWs = ws

  ws.onopen = () => {
    // 建立 WS 后立即发送 connect 指令
    const connectCmd: any = {
      action: 'connect',
      broker: mqttBroker.value,
      client_id: mqttClientId.value,
      username: mqttUsername.value || undefined,
      password: mqttPassword.value || undefined,
      pre_script: preScript.value || undefined,
      variables: { ...envVariables.value },
    }
    // 携带 TLS 配置
    if (mqttTlsEnabled.value) {
      connectCmd.tls_insecure = mqttTlsInsecure.value
      if (mqttCaCertId.value) connectCmd.ca_cert_id = mqttCaCertId.value
      if (mqttClientCertId.value) connectCmd.client_cert_id = mqttClientCertId.value
      if (mqttClientKeyId.value) connectCmd.client_key_id = mqttClientKeyId.value
    }
    ws.send(JSON.stringify(connectCmd))
  }

  ws.onmessage = (event) => {
    try {
      const msg = JSON.parse(event.data)
      if (msg.type === 'script_executed') {
        if (msg.logs) mqttResponse.scriptLogs = msg.logs
        if (msg.extracted_variables) mqttResponse.extractedVariables = msg.extracted_variables
      } else if (msg.type === 'status') {
        mqttConnected.value = msg.connected
        mqttConnecting.value = false
        mqttStatusMessage.value = msg.message || (msg.connected ? '已连接' : '已断开')
        if (msg.logs) mqttResponse.scriptLogs = msg.logs
        if (msg.connected) message.success('MQTT 连接成功')
        else if (!msg.connected && msg.message && !msg.message.includes('启动')) message.info('MQTT 连接已断开')
      } else if (msg.type === 'message') {
        mqttMessages.value.unshift({
          topic: msg.topic,
          payload: msg.payload,
          qos: msg.qos ?? 0,
          time: msg.time || new Date().toLocaleTimeString(),
          direction: 'recv',
        })
        // 最多保留 200 条
        if (mqttMessages.value.length > 200) mqttMessages.value.pop()
      } else if (msg.type === 'subscribed') {
        if (!mqttSubscriptions.value.includes(msg.topic)) {
          mqttSubscriptions.value.push(msg.topic)
        }
        message.success(`已订阅: ${msg.topic}`)
      } else if (msg.type === 'published') {
        message.success(msg.message || `消息已发布到 ${msg.topic}`)
        // 也在消息列表中显示已发送的消息
        const actualPayload = msg.payload || mqttPubPayload.value
        mqttMessages.value.unshift({
          topic: msg.topic,
          payload: actualPayload,
          qos: mqttPubQos.value,
          time: new Date().toLocaleTimeString(),
          direction: 'sent',
        })
        if (msg.logs) mqttResponse.scriptLogs = msg.logs
        if (msg.assertion_results) mqttResponse.assertionResults = msg.assertion_results
        if (msg.extracted_variables) mqttResponse.extractedVariables = msg.extracted_variables
        mqttResponse.status = msg.status === 'success' ? 200 : 500
        mqttResponse.body = actualPayload
      } else if (msg.type === 'error') {
        message.error(msg.message || 'MQTT 操作失败')
        mqttConnecting.value = false
        if (msg.logs) mqttResponse.scriptLogs = msg.logs
      }
    } catch (e) {
      console.error('MQTT WS message parse error:', e)
    }
  }

  ws.onerror = () => {
    mqttConnected.value = false
    mqttConnecting.value = false
    mqttStatusMessage.value = 'WebSocket 连接失败'
    message.error('MQTT 调试通道连接失败，请检查服务是否正常')
  }

  ws.onclose = () => {
    mqttConnected.value = false
    mqttConnecting.value = false
    mqttSubscriptions.value = []
    if (mqttStatusMessage.value === '已连接') {
      mqttStatusMessage.value = '连接已关闭'
    }
  }
}

function handleMqttDisconnect() {
  if (mqttWs) {
    mqttWs.send(JSON.stringify({ action: 'disconnect' }))
    mqttWs.close()
    mqttWs = null
  }
  mqttConnected.value = false
  mqttConnecting.value = false
  mqttStatusMessage.value = '已主动断开'
  mqttSubscriptions.value = []
  message.info('MQTT 已断开')
}

function handleMqttSubscribe() {
  const topic = mqttSubTopic.value.trim()
  if (!topic) { message.warning('请输入 Topic'); return }
  if (!mqttWs || !mqttConnected.value) { message.warning('请先连接 Broker'); return }
  mqttWs.send(JSON.stringify({
    action: 'subscribe',
    topic,
    qos: mqttSubQos.value,
    variables: { ...envVariables.value }
  }))
}

function handleMqttUnsubscribe(topic: string) {
  if (mqttWs && mqttConnected.value) {
    mqttWs.send(JSON.stringify({
      action: 'unsubscribe',
      topic,
      variables: { ...envVariables.value }
    }))
  }
  mqttSubscriptions.value = mqttSubscriptions.value.filter(s => s !== topic)
}

function handleMqttPublish() {
  const topic = mqttPubTopic.value.trim()
  if (!topic) { message.warning('请输入发布 Topic'); return }
  if (!mqttWs || !mqttConnected.value) { message.warning('请先连接 Broker'); return }
  
  mqttResponse.scriptLogs = []
  mqttResponse.extractedVariables = {}
  mqttResponse.assertionResults = []

  mqttWs.send(JSON.stringify({
    action: 'publish',
    topic,
    payload: mqttPubPayload.value,
    qos: mqttPubQos.value,
    retain: mqttPubRetain.value,
    pre_script: preScript.value || undefined,
    post_script: postScript.value || undefined,
    assertions: assertions.value.filter(a => a.enabled && a.field).map(a => ({
      field: a.field, operator: a.operator, expected: a.expected, type: a.type,
    })),
    extractors: extractors.value.filter(e => e.enabled && e.name).map(e => ({
      name: e.name, source: e.source, expression: e.expression, type: e.type,
    })),
    variables: { ...envVariables.value },
  }))
}

async function handleSendMqttTest() {
  if (!mqttBroker.value.trim()) {
    message.warning('请输入 Broker 地址')
    return
  }
  if (!(await ensureFreshToken())) return

  mqttSending.value = true
  
  // Build step config based on mqttStepType
  const config: Record<string, any> = {
    type: mqttStepType.value,
    broker: mqttBroker.value.trim(),
    client_id: mqttClientId.value.trim(),
    username: mqttUsername.value.trim() || undefined,
    password: mqttPassword.value.trim() || undefined,
    tls_ca_cert_id: mqttCaCertId.value || undefined,
    tls_client_cert_id: mqttClientCertId.value || undefined,
    tls_client_key_id: mqttClientKeyId.value || undefined,
    tls_insecure: mqttTlsInsecure.value || false,
  }

  if (mqttStepType.value === 'mqtt_publish') {
    if (!mqttPubTopic.value.trim()) { message.warning('请输入发布 Topic'); mqttSending.value = false; return }
    config.topic = mqttPubTopic.value.trim()
    config.payload = mqttPubPayload.value
    config.qos = mqttPubQos.value
    config.retain = mqttPubRetain.value
  } else if (mqttStepType.value === 'mqtt_subscribe') {
    if (!mqttSubTopic.value.trim()) { message.warning('请输入订阅 Topic'); mqttSending.value = false; return }
    config.topic = mqttSubTopic.value.trim()
    config.qos = mqttSubQos.value
  } else if (mqttStepType.value === 'mqtt_wait') {
    if (!mqttSubTopic.value.trim()) { message.warning('请输入等待 Topic'); mqttSending.value = false; return }
    config.topic = mqttSubTopic.value.trim()
    config.timeout_seconds = Number(mqttWaitTimeout.value) || 10
    try {
      config.match_condition = mqttWaitCondition.value.trim() ? JSON.parse(mqttWaitCondition.value) : undefined
    } catch (e) {
      config.match_condition = mqttWaitCondition.value
    }
  }

  const payload = {
    protocol_type: 'mqtt',
    config,
    env_id: selectedEnvId.value,
    variables: { ...envVariables.value },
    pre_script: preScript.value || undefined,
    post_script: postScript.value || undefined,
    assertions: assertions.value.filter(a => a.enabled && a.field).map(a => ({
      field: a.field, operator: a.operator, expected: a.expected, type: a.type,
    })),
    extractors: extractors.value.filter(e => e.enabled && e.name).map(e => ({
      name: e.name, source: e.source, expression: e.expression, type: e.type,
    })),
  }

  try {
    const res: any = await debugApi.execute(payload)
    const data = res.data ?? res

    if (data.status === 'success' || (data.status === 'error' && data.response)) {
      mqttResponse.status = data.status === 'success' ? 200 : 500
      mqttResponse.statusText = data.status === 'success' ? 'SUCCESS' : 'FAILED'
      mqttResponse.time = data.duration_ms || 0
      mqttResponse.size = 'N/A'
      
      const resp = data.response || {}
      const respHeaders = resp.headers || {}
      mqttResponse.headers = Object.keys(respHeaders).map(k => ({ key: k, value: String(respHeaders[k]) }))
      
      let bodyText = resp.text || ''
      if (typeof resp.json === 'object') {
        bodyText = JSON.stringify(resp.json, null, 2)
      } else if (typeof resp.body === 'object') {
        bodyText = JSON.stringify(resp.body, null, 2)
      } else if (resp.body !== undefined) {
        bodyText = String(resp.body)
      } else if (resp.payload !== undefined) {
        bodyText = String(resp.payload)
      } else if (data.response_data) {
        bodyText = typeof data.response_data === 'object' ? JSON.stringify(data.response_data, null, 2) : String(data.response_data)
      }
      
      mqttResponse.body = bodyText
      mqttResponse.assertionResults = data.assertion_results || []
      mqttResponse.extractedVariables = data.extracted_variables || {}
      mqttResponse.scriptLogs = data.logs || []
      if (data.status === 'success') {
        message.success('测试执行成功')
      } else {
        message.error(`测试执行失败: ${data.error_message || ''}`)
      }
    } else {
      mqttResponse.status = 500
      mqttResponse.statusText = 'ERROR'
      mqttResponse.time = data.duration_ms || 0
      mqttResponse.body = data.error_message || '未知错误'
      mqttResponse.assertionResults = []
      mqttResponse.extractedVariables = {}
      mqttResponse.scriptLogs = data.logs || []
      message.error(data.error_message || '测试执行出错')
    }
  } catch (err: any) {
    console.error(err)
    mqttResponse.status = 500
    mqttResponse.statusText = 'ERROR'
    mqttResponse.time = 0
    mqttResponse.body = err.response?.data?.detail || err.message || '请求失败'
    mqttResponse.assertionResults = []
    mqttResponse.extractedVariables = {}
    mqttResponse.scriptLogs = []
    message.error(mqttResponse.body)
  } finally {
    mqttSending.value = false
  }
}

// 页面卸载时清理 WS 连接
onUnmounted(() => {
  if (mqttWs) {
    try { mqttWs.close() } catch (_) { /* ignore */ }
    mqttWs = null
  }
})

// ============ 缓存与重置逻辑 ============
const CACHE_KEY = 'api_debugger_cache'

// 从 LocalStorage 加载缓存数据
try {
  const cached = localStorage.getItem(CACHE_KEY)
  if (cached) {
    const parsed = JSON.parse(cached)
    if (parsed) {
      if (parsed.selectedEnvId !== undefined) selectedEnvId.value = parsed.selectedEnvId
      // websocket 面板还没接真实功能(是mock),即使缓存里存的是它也不要恢复,避免用户刷新后
      // 停在一个禁用状态的假面板上
      if (parsed.activeProtocol !== undefined && parsed.activeProtocol !== 'websocket') activeProtocol.value = parsed.activeProtocol
      if (parsed.httpMethod !== undefined) httpMethod.value = parsed.httpMethod
      if (parsed.httpUrl !== undefined) httpUrl.value = parsed.httpUrl
      if (parsed.httpActiveTab !== undefined) httpActiveTab.value = parsed.httpActiveTab
      if (parsed.httpResponseTab !== undefined) httpResponseTab.value = parsed.httpResponseTab
      if (parsed.verifySSL !== undefined) verifySSL.value = parsed.verifySSL
      if (parsed.httpParams !== undefined) httpParams.value = parsed.httpParams
      if (parsed.httpHeaders !== undefined) httpHeaders.value = parsed.httpHeaders
      if (parsed.httpBody !== undefined) httpBody.value = parsed.httpBody
      if (parsed.httpFormBody !== undefined) httpFormBody.value = parsed.httpFormBody
      if (parsed.httpBodyType !== undefined) httpBodyType.value = parsed.httpBodyType
      if (parsed.preScript !== undefined) preScript.value = parsed.preScript
      if (parsed.postScript !== undefined) postScript.value = parsed.postScript
      if (parsed.assertions !== undefined) {
        assertions.value = (parsed.assertions || []).map((a: any) => {
          let op = a.operator || 'eq'
          if (op === '==' || op === 'equals') op = 'eq'
          else if (op === '!=' || op === 'not_equals') op = 'ne'
          return {
            field: a.field || a.expression || a.name || '',
            operator: op,
            expected: a.expected !== undefined && a.expected !== null ? String(a.expected) : '',
            enabled: a.enabled !== false,
            type: a.type || 'jsonpath',
          }
        })
      }
      if (parsed.extractors !== undefined) extractors.value = parsed.extractors
      
      // WebSocket
      if (parsed.wsUrl !== undefined) wsUrl.value = parsed.wsUrl
      if (parsed.wsMessage !== undefined) wsMessage.value = parsed.wsMessage
      
      // MQTT
      if (parsed.mqttBroker !== undefined) mqttBroker.value = parsed.mqttBroker
      if (parsed.mqttClientId !== undefined) mqttClientId.value = parsed.mqttClientId
      if (parsed.mqttUsername !== undefined) mqttUsername.value = parsed.mqttUsername
      if (parsed.mqttSubTopic !== undefined) mqttSubTopic.value = parsed.mqttSubTopic
      if (parsed.mqttPubTopic !== undefined) mqttPubTopic.value = parsed.mqttPubTopic
      if (parsed.mqttPubPayload !== undefined) mqttPubPayload.value = parsed.mqttPubPayload
    }
  }
} catch (e) {
  console.error('加载接口调试缓存失败', e)
}

// 上面只从缓存恢复了 selectedEnvId 本身,下拉框会显示回之前选的环境,但 envVariables
// 并没有跟着恢复(只有用户手动触发下拉框 @change 才会调 handleEnvChange 去填充)——
// 这导致"看起来已经选中了环境,但变量其实没生效",必须重新切一下才会真正应用。
// 这里在恢复 selectedEnvId 后主动补一次变量拉取,让缓存恢复的环境立刻生效。
if (selectedEnvId.value) {
  environmentApi.get(selectedEnvId.value).then((env: any) => {
    const variables: Record<string, string> = {}
    ;(env.variables || []).forEach((v: any) => { if (v.key) variables[v.key] = v.value })
    envVariables.value = variables
  }).catch((e) => console.error('恢复环境变量失败', e))
}

// 监听变量变更并写入 LocalStorage
watch(
    [
    selectedEnvId, activeProtocol, httpMethod, httpUrl, httpActiveTab, httpResponseTab,
    verifySSL, httpParams, httpHeaders, httpBody, httpFormBody, httpBodyType,
    preScript, postScript, assertions, extractors, wsUrl, wsMessage,
    mqttBroker, mqttClientId, mqttUsername, mqttSubTopic, mqttPubTopic, mqttPubPayload
  ],
  () => {
    try {
      const cacheData = {
        selectedEnvId: selectedEnvId.value,
        activeProtocol: activeProtocol.value,
        httpMethod: httpMethod.value,
        httpUrl: httpUrl.value,
        httpActiveTab: httpActiveTab.value,
        httpResponseTab: httpResponseTab.value,
        verifySSL: verifySSL.value,
        httpParams: httpParams.value,
        httpHeaders: httpHeaders.value,
        httpBody: httpBody.value,
        httpFormBody: httpFormBody.value,
        httpBodyType: httpBodyType.value,
        preScript: preScript.value,
        postScript: postScript.value,
        assertions: assertions.value,
        extractors: extractors.value,
        wsUrl: wsUrl.value,
        wsMessage: wsMessage.value,
        mqttBroker: mqttBroker.value,
        mqttClientId: mqttClientId.value,
        mqttUsername: mqttUsername.value,
        mqttSubTopic: mqttSubTopic.value,
        mqttPubTopic: mqttPubTopic.value,
        mqttPubPayload: mqttPubPayload.value,
      }
      localStorage.setItem(CACHE_KEY, JSON.stringify(cacheData))
    } catch (e) {
      console.error('保存接口调试缓存失败', e)
    }
  },
  { deep: true }
)

// 重置配置为默认值
function handleReset() {
  localStorage.removeItem(CACHE_KEY)
  
  selectedEnvId.value = undefined
  activeProtocol.value = 'http'
  
  // HTTP 重置
  httpMethod.value = 'GET'
  httpUrl.value = 'https://api.example.com/users'
  httpActiveTab.value = 'params'
  httpResponseTab.value = 'body'
  verifySSL.value = true
  httpParams.value = [
    { key: 'page', value: '1', enabled: true },
    { key: 'size', value: '20', enabled: true },
  ]
  httpHeaders.value = [
    { key: 'Content-Type', value: 'application/json', enabled: true },
    { key: 'Authorization', value: 'Bearer {{token}}', enabled: true },
  ]
  httpBody.value = '{\n  "username": "admin",\n  "password": "123456"\n}'
  httpFormBody.value = [
    { key: 'username', value: 'admin', enabled: true },
    { key: 'password', value: '123456', enabled: true },
  ]
  httpBodyType.value = 'json'
  preScript.value = ''
  postScript.value = ''
  assertions.value = [
    { field: 'status_code', operator: 'eq', expected: '200', enabled: true },
  ]
  extractors.value = []
  
  // WebSocket 重置
  wsUrl.value = 'ws://localhost:8080/ws'
  wsMessage.value = ''
  
  // MQTT 重置
  mqttBroker.value = 'mqtt://broker.emqx.io:1883'
  mqttClientId.value = `aitops-debug-${Date.now().toString(36)}`
  mqttUsername.value = ''
  mqttPassword.value = ''
  mqttTlsInsecure.value = false
  mqttCaCertId.value = undefined
  mqttClientCertId.value = undefined
  mqttClientKeyId.value = undefined
  mqttSubTopic.value = 'device/+/status'
  mqttPubTopic.value = 'device/cmd/control'
  mqttPubPayload.value = '{"cmd": "restart"}'
  mqttMessages.value = []
  mqttSubscriptions.value = []
  
  message.success('配置已重置')
}
</script>

<template>
  <div class="api-debugger">
    <div class="page-header">
      <div class="header-title">
        <BugOutlined class="header-icon" />
        <div>
          <h2>接口调试</h2>
          <p class="header-desc">支持 HTTP / WebSocket / MQTT 协议的接口调试</p>
        </div>
      </div>
      <div style="display: flex; align-items: center; gap: 12px">
        <EnvironmentSelector
          v-model="selectedEnvId"
          :space="currentSpace"
          size="middle"
          width="200px"
          @change="handleEnvChange"
        />
        <a-checkbox v-model:checked="regenerateTokenBeforeRun">执行前重新生成Token</a-checkbox>
        <a-button @click="handleReset" style="color: #fa8c16; border-color: #ffd591">
          <UndoOutlined /> 重置配置
        </a-button>
        <a-dropdown>
          <a-button><SaveOutlined /> 💾 保存</a-button>
          <template #overlay>
            <a-menu>
              <a-menu-item key="asset" @click="handleOpenSaveDialog">📦 保存为接口资产</a-menu-item>
              <a-menu-item key="step" @click="handleOpenSaveStepDialog">📋 保存为场景步骤</a-menu-item>
            </a-menu>
          </template>
        </a-dropdown>
      </div>
    </div>

    <!-- 协议切换 -->
    <a-radio-group v-model:value="activeProtocol" class="protocol-switch" button-style="solid">
      <a-radio-button value="http">
        <span class="protocol-label http">HTTP</span>
      </a-radio-button>
      <a-tooltip title="WebSocket 调试暂未实现,敬请期待">
        <a-radio-button value="websocket" disabled>
          <span class="protocol-label ws">WebSocket</span>
        </a-radio-button>
      </a-tooltip>
      <a-radio-button value="mqtt">
        <span class="protocol-label mqtt">MQTT</span>
      </a-radio-button>
    </a-radio-group>

    <!-- 变量与脚本使用帮助 -->
    <a-collapse ghost style="margin-bottom: 16px">
      <a-collapse-panel key="help" style="border: 1px solid #303030; border-radius: 8px; background: #141414">
        <template #header>
          <span style="font-weight: 600; color: #177ddc">
            <QuestionCircleOutlined style="margin-right: 8px" /> 💡 变量与脚本使用帮助手册（设置、优先级与打印示例）
          </span>
        </template>
        <div class="help-content-grid" style="padding: 12px 16px; color: rgba(255, 255, 255, 0.85); display: flex; flex-direction: column; gap: 16px">
          <!-- Item 1 -->
          <div style="border-left: 3px solid #1890ff; padding-left: 12px">
            <div style="font-weight: 600; font-size: 14px; color: #40a9ff; margin-bottom: 6px">1. 如何获取/设置普通与局部变量</div>
            <p style="margin-bottom: 6px; font-size: 13px; color: rgba(255, 255, 255, 0.8)">
              在<b>前置/后置脚本</b>中，可以通过 <code>variables.get('var_name')</code> 安全地获取变量值，使用 <code>variables['var_name'] = value</code> 对变量进行赋值。例如：
            </p>
            <pre style="background: #2b2b2b; color: #f8f8f2; padding: 8px 12px; border-radius: 6px; font-size: 12px; margin-bottom: 8px; font-family: monospace; border: 1px solid #3d3d3d"># 获取已有变量 (若不存在则返回 None)
base_url = variables.get("baseUrl")

# 赋值普通/局部变量
variables['my_temp_var'] = 'hello_world'</pre>
            <p style="margin-bottom: 6px; font-size: 13px; color: rgba(255, 255, 255, 0.8)">在<b>“变量提取”</b>选项卡中添加规则（支持 JSONPath/正则/Header），可从接口响应内容中自动提取并保存到局部变量中：</p>
            <div style="background: #2b2b2b; padding: 8px 12px; border-radius: 6px; border: 1px solid #3d3d3d; font-size: 12px; color: rgba(255, 255, 255, 0.9)">
              <ul style="margin: 0; padding-left: 16px; line-height: 1.6">
                <li><b>JSONPath 提取示例</b>：
                  <br/>类型选择 <code>JSONPath</code>，数据来源选择 <code>body</code>，提取表达式填写 <code>$.data.token</code>（假设响应体为 <code>{"data": {"token": "xyz"}}</code>，将自动提取出 <code>xyz</code>）
                </li>
                <li style="margin-top: 6px"><b>正则提取示例</b>：
                  <br/>类型选择 <code>正则</code>，数据来源选择 <code>body</code>，提取表达式填写 <code>"sid":"([^"]+)"</code>（提取响应体文本中匹配捕获组的内容）
                </li>
                <li style="margin-top: 6px"><b>Header 提取示例</b>：
                  <br/>类型选择 <code>Header</code>，数据来源选择 <code>header</code>，提取表达式填写 <code>Set-Cookie</code>（提取响应头中指定 Key 的 Header 值）
                </li>
              </ul>
            </div>
          </div>

          <!-- Item 2 -->
          <div style="border-left: 3px solid #52c41a; padding-left: 12px">
            <div style="font-weight: 600; font-size: 14px; color: #73d13d; margin-bottom: 6px">2. 如何设置全局变量 (用于跨场景/步骤传递)</div>
            <p style="margin-bottom: 6px; font-size: 13px; color: rgba(255, 255, 255, 0.8)">在<b>前置/后置脚本</b>中通过上下文对象 <code>ctx</code> 指定全局作用域设置：</p>
            <pre style="background: #2b2b2b; color: #f8f8f2; padding: 8px 12px; border-radius: 6px; font-size: 12px; margin-bottom: 6px; font-family: monospace; border: 1px solid #3d3d3d">ctx.set('token', 'my_token_value', scope='global')</pre>
            <p style="margin-bottom: 0; font-size: 12px; color: #8c8c8c">注：写入全局作用域（global）的变量不会在当前接口/步骤结束时被清理，后续的任何场景或单接口都可以使用它。</p>
          </div>

          <!-- Item 3 -->
          <div style="border-left: 3px solid #fadb14; padding-left: 12px">
            <div style="font-weight: 600; font-size: 14px; color: #ffec3d; margin-bottom: 6px">3. 如何使用变量</div>
            <p style="margin-bottom: 0; font-size: 13px; color: rgba(255, 255, 255, 0.8)">
              在接口的 URL、Headers、Params、Body、MQTT 主题等任意输入框中，使用双大括号或花括号语法引用变量：<br/>
              <code v-pre style="color: #ff7875; font-weight: bold; background: #3f1a1a; padding: 2px 6px; border-radius: 4px; font-size: 12px; margin-right: 8px; border: 1px solid #5c2223">{{变量名}}</code> 或 <code v-pre style="color: #ff7875; font-weight: bold; background: #3f1a1a; padding: 2px 6px; border-radius: 4px; font-size: 12px; border: 1px solid #5c2223">${变量名}</code>
            </p>
          </div>

          <!-- Item 4 -->
          <div style="border-left: 3px solid #ff9c6e; padding-left: 12px">
            <div style="font-weight: 600; font-size: 14px; color: #ffa940; margin-bottom: 6px">4. 脚本中打印调试日志</div>
            <p style="margin-bottom: 6px; font-size: 13px; color: rgba(255, 255, 255, 0.8)">在前置/后置脚本中可直接使用标准 Python <code>print()</code> 打印调试信息，日志会实时呈呈现至右侧的<b>“运行日志 (Script Logs)”</b>中：</p>
            <pre style="background: #2b2b2b; color: #f8f8f2; padding: 8px 12px; border-radius: 6px; font-size: 12px; margin-bottom: 0; font-family: monospace; border: 1px solid #3d3d3d">print("当前提取的 Token 为:", variables.get("token"))
print("HTTP 响应状态码为:", response.status_code)</pre>
          </div>

          <!-- Item 5 -->
          <div style="border-left: 3px solid #b37feb; padding-left: 12px">
            <div style="font-weight: 600; font-size: 14px; color: #d3adf7; margin-bottom: 6px">5. 变量优先级与覆盖规则</div>
            <p style="margin-bottom: 8px; font-size: 13px; color: rgba(255, 255, 255, 0.8)">当存在同名变量时，系统将按照以下优先级从高到低进行查找和覆盖：</p>
            <div style="display: flex; flex-direction: column; gap: 8px">
              <div style="display: flex; align-items: center; gap: 8px; font-size: 13px"><a-tag color="purple" style="min-width: 100px; text-align: center">① 系统动态变量</a-tag> <span style="color: rgba(255, 255, 255, 0.7)">系统内置变量，如 <code>$timestamp</code>, <code>$uuid</code>, <code>$random_int</code> 等</span></div>
              <div style="display: flex; align-items: center; gap: 8px; font-size: 13px"><a-tag color="red" style="min-width: 100px; text-align: center">② 数据驱动变量</a-tag> <span style="color: rgba(255, 255, 255, 0.7)">在测试计划中通过 DataTable 注入的当前行数据</span></div>
              <div style="display: flex; align-items: center; gap: 8px; font-size: 13px"><a-tag color="orange" style="min-width: 100px; text-align: center">③ 提取变量</a-tag> <span style="color: rgba(255, 255, 255, 0.7)">接口执行时由 Extractors 提取，或脚本直接赋值给 <code>variables</code> 的临时变量</span></div>
              <div style="display: flex; align-items: center; gap: 8px; font-size: 13px"><a-tag color="blue" style="min-width: 100px; text-align: center">④ 场景局部变量</a-tag> <span style="color: rgba(255, 255, 255, 0.7)">在场景或测试计划的计划项中配置的变量或覆盖值</span></div>
              <div style="display: flex; align-items: center; gap: 8px; font-size: 13px"><a-tag color="green" style="min-width: 100px; text-align: center">⑤ 全局环境变量</a-tag> <span style="color: rgba(255, 255, 255, 0.7)">当前选择的环境（Environment）中注入的全局键值对</span></div>
            </div>
          </div>

          <!-- Item 6 -->
          <div style="border-left: 3px solid #ff7875; padding-left: 12px">
            <div style="font-weight: 600; font-size: 14px; color: #ff7875; margin-bottom: 6px">6. 复杂签名/加密场景 Python 示例脚本</div>
            <p style="margin-bottom: 6px; font-size: 13px; color: rgba(255, 255, 255, 0.8)">
              在部分需要做 HMAC-SHA256 签名校验、动态添加 Header、格式化紧凑 JSON 请求体等复杂场景下，前置脚本可以按如下结构编写：
            </p>
            <pre v-pre style="background: #2b2b2b; color: #f8f8f2; padding: 12px; border-radius: 6px; font-size: 12px; margin-bottom: 0; font-family: monospace; border: 1px solid #3d3d3d; max-height: 350px; overflow-y: auto; overflow-x: auto; white-space: pre">
import time
import hmac
import hashlib
import random
import string
import json
import re

# ================= 1. 配置签名基本信息 =================
app_key = variables.get("app_key")
secret_key = variables.get("secret_key")

# ================= 2. 准备基础请求参数并安全获取 Body =================
body = request.body
if isinstance(body, str) and body.strip():
    try:
        body = json.loads(body)
    except Exception:
        pass

body_for_sign = {}
password_hash_val = None

# 仅当 body 是正常的 dict 字典时，才去解析字段
if isinstance(body, dict):
    body_for_sign = dict(body)
    
    # 🌟 核心升级：通用解析并替换 Body 中所有的 {{变量名}} 占位符 🌟
    for k, v in list(body_for_sign.items()):
        if isinstance(v, str):
            # 找出所有的 {{变量名}}，例如 "{{phone}}"
            matches = re.findall(r"\{\{(\w+)\}\}", v)
            for var_name in matches:
                real_val = variables.get(var_name)
                if real_val is not None:
                    # 如果整个值就是占位符，且 variables 里的真实值可能是数值，直接替换其类型
                    if v == f"{{{{{var_name}}}}}":
                        body_for_sign[k] = real_val
                        v = real_val
                    else:
                        v = v.replace(f"{{{{{var_name}}}}}", str(real_val))
                        body_for_sign[k] = v
    
    # 自动识别密码：如果 Body 里含有 password 或 pwd 字段，且它还不是 64 位哈希，则自动加密
    for k in list(body_for_sign.keys()):
        kl = k.lower()
        if "password" in kl or "pwd" in kl:
            pwd_val = body_for_sign[k]
            if isinstance(pwd_val, str) and len(pwd_val) != 64:
                # 此时 pwd_val 已经是上面通用替换后的真实明文密码了
                password_hash_val = hashlib.sha256(pwd_val.encode("utf-8")).hexdigest()
                variables["password_hash"] = password_hash_val
                body_for_sign[k] = password_hash_val

# ================= 3. 严格计算 X-Sign 签名 =================
timestamp = str(int(time.time() * 1000))
nonce = "".join(random.choices(string.ascii_letters + string.digits, k=32))

params = {
    "appKey": app_key,
    "nonce": nonce,
    "timestamp": timestamp,
}

# 只有当有 Body 时，才把标量字段放进 params 参与签名排序
if body_for_sign:
    for k, v in body_for_sign.items():
        if v is None or isinstance(v, (dict, list)):
            continue
        sv = str(v).lower() if isinstance(v, bool) else str(v)
        if sv != "":
            params[k] = sv

# 将参数按 ASCII 升序排序并拼接
sorted_str = "&".join(f"{k}={v}" for k, v in sorted(params.items()))
sign_str = f"{sorted_str}&secretKey={secret_key}"

signature = hmac.new(
    secret_key.encode("utf-8"),
    sign_str.encode("utf-8"),
    hashlib.sha256
).hexdigest()

# ================= 4. 写入变量，并强行替换实际发送的 Body =================
variables["xtimestamp"] = timestamp
variables["xnonce"] = nonce
variables["xsign"] = signature

# 🌟 核心升级：将已完全渲染和加密的整个 Body 回写发送请求，保证发出去的数据与签名完全对齐
if isinstance(body, dict):
    if password_hash_val:
        for k in list(body_for_sign.keys()):
            kl = k.lower()
            if "password" in kl or "pwd" in kl:
                body_for_sign[k] = password_hash_val
    request.body = body_for_sign  # 覆盖真实发送的 body 

print(f"[pre-script] 变量存入及密码加密成功。签名: {signature[:10]}...")
</pre>
          </div>
        </div>
      </a-collapse-panel>
    </a-collapse>

    <!-- ==================== HTTP ==================== -->
    <template v-if="activeProtocol === 'http'">
      <!-- 请求行 -->
      <div class="request-bar">
        <a-select v-model:value="httpMethod" style="width: 120px" class="method-select">
          <a-select-option v-for="m in httpMethods" :key="m" :value="m">
            <span :style="{ color: methodColors[m], fontWeight: 600 }">{{ m }}</span>
          </a-select-option>
        </a-select>
        <a-input v-model:value="httpUrl" placeholder="输入请求 URL..." class="url-input" @pressEnter="handleSendHttp" />
        <a-checkbox v-model:checked="verifySSL" style="margin: 0 12px; white-space: nowrap">
          SSL校验
        </a-checkbox>
        <a-button type="primary" :loading="httpSending" @click="handleSendHttp" class="send-btn">
          <SendOutlined /> 发送
        </a-button>
      </div>

      <a-row :gutter="16" style="margin-top: 16px">
        <!-- 请求配置 -->
        <a-col :span="12">
          <a-card size="small" class="panel-card">
            <a-tabs v-model:activeKey="httpActiveTab" size="small">
              <a-tab-pane key="params" tab="Params">
                <div class="kv-editor">
                  <div v-for="(p, i) in httpParams" :key="i" class="kv-row">
                    <a-checkbox v-model:checked="p.enabled" />
                    <a-input v-model:value="p.key" placeholder="Key" size="small" />
                    <a-input v-model:value="p.value" placeholder="Value" size="small" />
                    <a-button type="text" size="small" danger @click="removeParam(httpParams, i)"><DeleteOutlined /></a-button>
                  </div>
                  <a-button type="dashed" size="small" block @click="addParam(httpParams)"><PlusOutlined /> 添加参数</a-button>
                </div>
              </a-tab-pane>

              <a-tab-pane key="headers" tab="Headers">
                <div class="kv-editor">
                  <div v-for="(h, i) in httpHeaders" :key="i" class="kv-row">
                    <a-checkbox v-model:checked="h.enabled" />
                    <a-input v-model:value="h.key" placeholder="Key" size="small" />
                    <a-input v-model:value="h.value" placeholder="Value" size="small" />
                    <a-button type="text" size="small" danger @click="removeParam(httpHeaders, i)"><DeleteOutlined /></a-button>
                  </div>
                  <a-button type="dashed" size="small" block @click="addParam(httpHeaders)"><PlusOutlined /> 添加 Header</a-button>
                </div>
              </a-tab-pane>

              <a-tab-pane key="body" tab="Body">
                <a-radio-group v-model:value="httpBodyType" size="small" style="margin-bottom: 8px">
                  <a-radio-button value="json">JSON</a-radio-button>
                  <a-radio-button value="form">Form</a-radio-button>
                  <a-radio-button value="multipart">文件上传</a-radio-button>
                  <a-radio-button value="raw">Raw</a-radio-button>
                  <a-radio-button value="none">None</a-radio-button>
                </a-radio-group>

                <template v-if="httpBodyType === 'form'">
                  <div class="kv-editor" style="margin-top: 8px">
                    <div v-for="(p, i) in httpFormBody" :key="i" class="kv-row">
                      <a-checkbox v-model:checked="p.enabled" />
                      <a-input v-model:value="p.key" placeholder="Key" size="small" />
                      <a-input v-model:value="p.value" placeholder="Value" size="small" />
                      <a-button type="text" size="small" danger @click="removeParam(httpFormBody, i)"><DeleteOutlined /></a-button>
                    </div>
                    <a-button type="dashed" size="small" block @click="addParam(httpFormBody)"><PlusOutlined /> 添加表单项</a-button>
                  </div>
                </template>
                <template v-else-if="httpBodyType === 'multipart'">
                  <div style="margin-top: 8px; font-size: 12px; color: #8c8c8c">文本字段</div>
                  <div class="kv-editor" style="margin-top: 4px">
                    <div v-for="(p, i) in httpFormBody" :key="i" class="kv-row">
                      <a-checkbox v-model:checked="p.enabled" />
                      <a-input v-model:value="p.key" placeholder="Key" size="small" />
                      <a-input v-model:value="p.value" placeholder="Value" size="small" />
                      <a-button type="text" size="small" danger @click="removeParam(httpFormBody, i)"><DeleteOutlined /></a-button>
                    </div>
                    <a-button type="dashed" size="small" block @click="addParam(httpFormBody)"><PlusOutlined /> 添加表单项</a-button>
                  </div>
                  <div style="margin-top: 12px; font-size: 12px; color: #8c8c8c">文件字段</div>
                  <div class="kv-editor" style="margin-top: 4px">
                    <div v-for="(f, i) in httpBodyFiles" :key="i" class="kv-row" style="align-items: center">
                      <a-input v-model:value="f.key" placeholder="字段名,如 file" size="small" style="width: 140px" />
                      <a-upload
                        :show-upload-list="false"
                        :before-upload="(file: File) => handleUploadBodyFile(f, file)"
                      >
                        <a-button size="small" :loading="f.uploading">
                          <UploadOutlined /> {{ f.filename || '选择文件' }}
                        </a-button>
                      </a-upload>
                      <a-button type="text" size="small" danger @click="httpBodyFiles.splice(i, 1)"><DeleteOutlined /></a-button>
                    </div>
                    <a-button type="dashed" size="small" block @click="httpBodyFiles.push({ key: '' })"><PlusOutlined /> 添加文件字段</a-button>
                  </div>
                </template>
                <template v-else-if="httpBodyType !== 'none'">
                  <a-textarea v-model:value="httpBody" :rows="8" class="body-editor" style="font-family: monospace; font-size: 12px" />
                </template>
              </a-tab-pane>

              <a-tab-pane key="pre-script" tab="前置脚本">
                <p style="font-size: 12px; color: #8c8c8c; margin-bottom: 8px">在请求发送前执行的 Python 脚本，可通过 variables 对象设置变量</p>
                <a-textarea v-model:value="preScript" :rows="8" placeholder="# 例如：生成时间戳\nimport time\nvariables['timestamp'] = str(int(time.time()))" style="font-family: monospace; font-size: 12px" />
              </a-tab-pane>

              <a-tab-pane key="assertions" tab="断言">
                <div class="kv-editor">
                  <div v-for="(a, i) in assertions" :key="i" class="kv-row">
                    <a-checkbox v-model:checked="a.enabled" />
                    <a-input v-model:value="a.field" placeholder="字段 (status_code / $.data.id)" size="small" style="width: 35%" />
                    <a-select v-model:value="a.operator" size="small" style="width: 100px">
                      <a-select-option value="eq">等于</a-select-option>
                      <a-select-option value="ne">不等于</a-select-option>
                      <a-select-option value="is_null">为null</a-select-option>
                      <a-select-option value="not_null">不为null</a-select-option>
                      <a-select-option value="is_empty">为空</a-select-option>
                      <a-select-option value="contains">包含</a-select-option>
                      <a-select-option value="not_contains">不包含</a-select-option>
                      <a-select-option value="exists">存在</a-select-option>
                      <a-select-option value="not_exists">不存在</a-select-option>
                      <a-select-option value="gt">大于</a-select-option>
                      <a-select-option value="lt">小于</a-select-option>
                      <a-select-option value="gte">大于等于</a-select-option>
                      <a-select-option value="lte">小于等于</a-select-option>
                      <a-select-option value="regex">正则匹配</a-select-option>
                    </a-select>
                    <a-input
                      v-if="!['is_null', 'not_null', 'is_empty', 'exists', 'not_exists'].includes(a.operator)"
                      v-model:value="a.expected"
                      placeholder="期望值"
                      size="small"
                      style="flex: 1"
                    />
                    <a-button type="text" size="small" danger @click="assertions.splice(i, 1)"><DeleteOutlined /></a-button>
                  </div>
                  <a-button type="dashed" size="small" block @click="assertions.push({ field: '', operator: 'eq', expected: '', enabled: true })">
                    <PlusOutlined /> 添加断言
                  </a-button>
                </div>
              </a-tab-pane>

              <a-tab-pane key="extractors" tab="变量提取">
                <div class="kv-editor">
                  <div v-for="(e, i) in extractors" :key="i" class="kv-row">
                    <a-checkbox v-model:checked="e.enabled" />
                    <a-input v-model:value="e.name" placeholder="变量名" size="small" style="width: 25%" />
                    <a-select v-model:value="e.type" size="small" style="width: 100px">
                      <a-select-option value="jsonpath">JSONPath</a-select-option>
                      <a-select-option value="regex">正则</a-select-option>
                      <a-select-option value="header">Header</a-select-option>
                    </a-select>
                    <a-input v-model:value="e.expression" placeholder="提取表达式 ($.data.token)" size="small" style="flex: 1" />
                    <a-button type="text" size="small" danger @click="extractors.splice(i, 1)"><DeleteOutlined /></a-button>
                  </div>
                  <a-button type="dashed" size="small" block @click="extractors.push({ name: '', source: 'body', expression: '', type: 'jsonpath', enabled: true })">
                    <PlusOutlined /> 添加提取规则
                  </a-button>
                </div>
              </a-tab-pane>

              <a-tab-pane key="post-script" tab="后置脚本">
                <p style="font-size: 12px; color: #8c8c8c; margin-bottom: 8px">在请求完成后执行的 Python 脚本，可读取 response 数据</p>
                <a-textarea v-model:value="postScript" :rows="8" placeholder="# 例如：打印响应\nprint(response)" style="font-family: monospace; font-size: 12px" />
              </a-tab-pane>
            </a-tabs>
          </a-card>
        </a-col>

        <!-- 响应区 -->
        <a-col :span="12">
          <a-card size="small" class="panel-card">
            <template #title>
              <div class="response-title" v-if="httpResponse.status">
                <a-tag :color="httpResponse.status < 300 ? 'success' : httpResponse.status < 400 ? 'warning' : 'error'">
                  {{ httpResponse.status }} {{ httpResponse.statusText }}
                </a-tag>
                <span class="response-meta">{{ httpResponse.time }}ms · {{ httpResponse.size }}</span>
              </div>
              <span v-else>响应</span>
            </template>
            <a-tabs v-model:activeKey="httpResponseTab" size="small">
              <a-tab-pane key="body" tab="Body">
                <pre v-if="httpResponse.body" class="response-body">{{ httpResponse.body }}</pre>
                <a-empty v-else description="发送请求查看响应" />
              </a-tab-pane>
              <a-tab-pane key="headers" tab="Headers">
                <div v-if="httpResponse.headers.length" class="response-headers">
                  <div v-for="h in httpResponse.headers" :key="h.key" class="header-row">
                    <span class="header-key">{{ h.key }}:</span>
                    <span>{{ h.value }}</span>
                  </div>
                </div>
                <a-empty v-else description="暂无响应头" />
              </a-tab-pane>

              <a-tab-pane key="assertions-result" :tab="'断言 (' + httpResponse.assertionResults.length + ')'">
                <div v-if="httpResponse.assertionResults.length" style="max-height: 280px; overflow-y: auto;">
                  <div v-for="(ar, i) in httpResponse.assertionResults" :key="i" style="padding: 6px 0; border-bottom: 1px solid rgba(255,255,255,0.06)">
                    <a-tag :color="ar.passed ? 'success' : 'error'" style="margin-right: 8px">
                      {{ ar.passed ? '✅ PASS' : '❌ FAIL' }}
                    </a-tag>
                    <span style="font-size: 13px; word-break: break-all; white-space: pre-wrap;">
                      <code>{{ ar.field }}</code> {{ operatorLabel(ar.operator) }} <code v-if="!['is_null', 'not_null', 'is_empty', 'exists', 'not_exists'].includes(ar.operator)">{{ ar.expected }}</code>
                      <span v-if="!ar.passed" style="color: #ff4d4f; margin-left: 8px">实际: {{ ar.actual === null ? 'null' : ar.actual }}</span>
                    </span>
                  </div>
                </div>
                <a-empty v-else description="无断言结果" />
              </a-tab-pane>

              <a-tab-pane key="extracted" :tab="'提取变量 (' + Object.keys(httpResponse.extractedVariables).length + ')'">
                <div v-if="Object.keys(httpResponse.extractedVariables).length" style="max-height: 280px; overflow-y: auto;">
                  <div v-for="(val, key) in httpResponse.extractedVariables" :key="key" style="padding: 4px 0; font-size: 13px; word-break: break-all;">
                    <code style="color: #1890ff">{{ key }}</code>
                    <span style="margin: 0 8px; color: #8c8c8c">=</span>
                    <code>{{ val }}</code>
                  </div>
                </div>
                <a-empty v-else description="无提取变量" />
              </a-tab-pane>

              <a-tab-pane key="console" :tab="'Console (' + httpResponse.scriptLogs.length + ')'">
                <div class="resizable-console-wrapper">
                  <LogViewer
                    v-if="httpResponse.scriptLogs.length"
                    :logs="httpResponse.scriptLogs"
                    :height="360"
                    title="调试控制台日志"
                  />
                  <a-empty v-else description="无脚本输出 (尝试在脚本中使用 print())" />
                </div>
              </a-tab-pane>
            </a-tabs>
          </a-card>
        </a-col>
      </a-row>
    </template>

    <!-- ==================== WebSocket ==================== -->
    <template v-if="activeProtocol === 'websocket'">
      <div class="request-bar">
        <a-input v-model:value="wsUrl" placeholder="ws://..." class="url-input" />
        <a-button v-if="!wsConnected" type="primary" @click="handleWsConnect">
          <LinkOutlined /> ??
        </a-button>
        <a-button v-else danger @click="handleWsDisconnect">
          <DisconnectOutlined /> ??
        </a-button>
      </div>

      <a-row :gutter="16" style="margin-top: 16px">
        <a-col :span="12">
          <a-card title="????" size="small" class="panel-card">
            <a-textarea v-model:value="wsMessage" :rows="8" placeholder="????..." />
            <div style="margin-top: 12px; text-align: right">
              <a-button type="primary" :disabled="!wsConnected" @click="handleWsSend">??</a-button>
            </div>
          </a-card>
        </a-col>

        <a-col :span="12">
          <a-card title="????" size="small" class="panel-card">
            <template #extra>
              <a-button type="link" size="small" @click="wsMessages = []">??</a-button>
            </template>
            <div class="ws-messages">
              <div v-for="(msg, i) in wsMessages" :key="i" class="ws-msg" :class="msg.type">
                <div class="msg-header">
                  <a-tag :color="msg.type === 'sent' ? 'blue' : 'green'" size="small">{{ msg.type === 'sent' ? '??' : '??' }}</a-tag>
                  <span class="msg-time">{{ msg.time }}</span>
                </div>
                <pre class="msg-body">{{ msg.content }}</pre>
              </div>
            </div>
          </a-card>
        </a-col>
      </a-row>
    </template>

    <!-- ==================== MQTT (Unified Page) ==================== -->
    <template v-if="activeProtocol === 'mqtt'">
      <!-- Connection Configuration -->
      <a-card size="small" class="panel-card" style="margin-bottom: 16px">
        <template #title>
          🔌 Broker 连接配置
          <a-tooltip title="填写 Broker 地址和认证信息。连接时可先执行前置脚本以动态计算鉴权参数。">
            <QuestionCircleOutlined style="margin-left: 6px; color: #595959; font-size: 12px; cursor: help" />
          </a-tooltip>
        </template>
        <template #extra>
          <a-badge :status="mqttConnected ? 'success' : mqttConnecting ? 'processing' : 'default'" :text="mqttStatusMessage" />
        </template>
        <a-form layout="vertical">
          <a-row :gutter="12">
            <a-col :span="8">
              <a-form-item style="margin-bottom: 8px">
                <template #label>
                  Broker
                  <a-tooltip title="MQTT Broker 连接地址。支持以下格式：&#10;• mqtt://host:1883（明文，默认端口 1883）&#10;• mqtts://host:8883（TLS 加密，默认端口 8883）">
                    <QuestionCircleOutlined style="margin-left: 4px; color: #595959; cursor: help; font-size: 11px" />
                  </a-tooltip>
                </template>
                <a-input v-model:value="mqttBroker" placeholder="mqtt://host:1883 或 mqtts://host:8883" size="small" />
              </a-form-item>
            </a-col>
            <a-col :span="5">
              <a-form-item style="margin-bottom: 8px">
                <template #label>
                  Client ID
                </template>
                <a-input v-model:value="mqttClientId" size="small" />
              </a-form-item>
            </a-col>
            <a-col :span="4">
              <a-form-item label="用户名" style="margin-bottom: 8px">
                <a-input v-model:value="mqttUsername" placeholder="可选 (支持 {{var}})" size="small" />
              </a-form-item>
            </a-col>
            <a-col :span="4">
              <a-form-item label="密码" style="margin-bottom: 8px">
                <a-input-password v-model:value="mqttPassword" placeholder="可选 (支持 {{var}})" size="small" />
              </a-form-item>
            </a-col>
            <a-col :span="3" style="display: flex; align-items: flex-end; padding-bottom: 8px">
              <a-button
                v-if="!mqttConnected"
                type="primary"
                :loading="mqttConnecting"
                @click="handleMqttConnect"
                block
                size="small"
              >
                <LinkOutlined /> {{ mqttConnecting ? '连接中...' : '连接' }}
              </a-button>
              <a-button v-else danger @click="handleMqttDisconnect" block size="small">
                <DisconnectOutlined /> 断开
              </a-button>
            </a-col>
          </a-row>

          <!-- TLS/mTLS 证书配置（折叠区域） -->
          <a-collapse ghost style="margin-top: 4px">
            <a-collapse-panel key="tls" style="padding: 0">
              <template #header>
                <span style="font-size: 12px; color: #8c8c8c">🔒 TLS / mTLS 证书配置</span>
              </template>
              <template #extra>
                <a-button type="link" size="small" style="padding: 0; font-size: 11px; margin-right: 16px" @click.stop="openCertModal">
                  ⚙️ 管理证书
                </a-button>
              </template>
              <a-row :gutter="12" style="margin-top: 4px">
                <a-col :span="7">
                  <a-form-item label="CA 根证书" style="margin-bottom: 8px">
                    <a-select v-model:value="mqttCaCertId" allow-clear placeholder="选择 CA 证书" size="small">
                      <a-select-option v-for="c in caCerts" :key="c.id" :value="c.id">{{ c.name }}</a-select-option>
                    </a-select>
                  </a-form-item>
                </a-col>
                <a-col :span="7">
                  <a-form-item label="客户端证书" style="margin-bottom: 8px">
                    <a-select v-model:value="mqttClientCertId" allow-clear placeholder="选择客户端证书（mTLS）" size="small">
                      <a-select-option v-for="c in clientCerts" :key="c.id" :value="c.id">{{ c.name }}</a-select-option>
                    </a-select>
                  </a-form-item>
                </a-col>
                <a-col :span="7">
                  <a-form-item label="客户端私钥" style="margin-bottom: 8px">
                    <a-select v-model:value="mqttClientKeyId" allow-clear placeholder="选择客户端私钥（mTLS）" size="small">
                      <a-select-option v-for="c in clientKeys" :key="c.id" :value="c.id">{{ c.name }}</a-select-option>
                    </a-select>
                  </a-form-item>
                </a-col>
                <a-col :span="3" style="display: flex; align-items: center; padding-top: 4px">
                  <a-form-item label="跳过验证" style="margin-bottom: 0">
                    <a-switch v-model:checked="mqttTlsInsecure" size="small" />
                  </a-form-item>
                </a-col>
              </a-row>
            </a-collapse-panel>
          </a-collapse>
        </a-form>
      </a-card>

      <!-- Main Columns -->
      <a-row :gutter="16">
        <!-- Left Column: Operations & Scripts -->
        <a-col :span="12">
          <!-- Scripts & Rules Panel -->
          <a-card size="small" class="panel-card" style="margin-bottom: 16px">
            <template #title>
              📜 脚本与规则 (前置/后置/断言/提取)
            </template>
            <a-tabs v-model:activeKey="mqttActiveTab" size="small">
              <a-tab-pane key="pre-script" tab="前置脚本">
                <div style="font-size: 11px; color: #8c8c8c; margin-bottom: 6px">在连接或发布消息前执行，可通过 variables 设置鉴权参数或变量</div>
                <a-textarea v-model:value="preScript" :rows="6" placeholder="# 例如：生成时间戳&#10;import time&#10;variables['timestamp'] = str(int(time.time()))" style="font-family: monospace; font-size: 11px" />
              </a-tab-pane>
              <a-tab-pane key="assertions" tab="断言">
                <div class="kv-editor">
                  <div v-for="(a, i) in assertions" :key="i" class="kv-row" style="margin-bottom: 6px">
                    <a-checkbox v-model:checked="a.enabled" />
                    <a-select v-model:value="a.type" style="width: 120px" size="small">
                      <a-select-option value="jsonpath">JSONPath</a-select-option>
                      <a-select-option value="contains">Contains</a-select-option>
                      <a-select-option value="regex">Regex</a-select-option>
                    </a-select>
                    <a-input v-model:value="a.field" placeholder="字段/路径 (e.g. $.status)" size="small" style="flex: 1" />
                    <a-select v-model:value="a.operator" style="width: 100px" size="small">
                      <a-select-option value="eq">等于</a-select-option>
                      <a-select-option value="ne">不等于</a-select-option>
                      <a-select-option value="is_null">为null</a-select-option>
                      <a-select-option value="not_null">不为null</a-select-option>
                      <a-select-option value="is_empty">为空</a-select-option>
                      <a-select-option value="contains">包含</a-select-option>
                      <a-select-option value="not_contains">不包含</a-select-option>
                      <a-select-option value="exists">存在</a-select-option>
                      <a-select-option value="not_exists">不存在</a-select-option>
                    </a-select>
                    <a-input
                      v-if="!['is_null', 'not_null', 'is_empty', 'exists', 'not_exists'].includes(a.operator)"
                      v-model:value="a.expected"
                      placeholder="期望值"
                      size="small"
                      style="flex: 1"
                    />
                    <a-button type="text" size="small" danger @click="removeParam(assertions, i)"><DeleteOutlined /></a-button>
                  </div>
                  <a-button type="dashed" size="small" block @click="assertions.push({ type: 'jsonpath', field: '', operator: 'eq', expected: '', enabled: true })"><PlusOutlined /> 添加断言</a-button>
                </div>
              </a-tab-pane>
              <a-tab-pane key="extractors" tab="变量提取">
                <div class="kv-editor">
                  <div v-for="(e, i) in extractors" :key="i" class="kv-row" style="margin-bottom: 6px">
                    <a-checkbox v-model:checked="e.enabled" />
                    <a-input v-model:value="e.name" placeholder="变量名" size="small" style="flex: 1" />
                    <a-select v-model:value="e.type" style="width: 100px" size="small">
                      <a-select-option value="jsonpath">JSONPath</a-select-option>
                      <a-select-option value="regex">Regex</a-select-option>
                    </a-select>
                    <a-input v-model:value="e.expression" placeholder="表达式" size="small" style="flex: 2" />
                    <a-button type="text" size="small" danger @click="removeParam(extractors, i)"><DeleteOutlined /></a-button>
                  </div>
                  <a-button type="dashed" size="small" block @click="extractors.push({ name: '', type: 'jsonpath', expression: '', source: 'body', enabled: true })"><PlusOutlined /> 添加变量提取</a-button>
                </div>
              </a-tab-pane>
              <a-tab-pane key="post-script" tab="后置脚本">
                <div style="font-size: 11px; color: #8c8c8c; margin-bottom: 6px">在发布消息后执行，用于处理返回或打印调试日志</div>
                <a-textarea v-model:value="postScript" :rows="6" placeholder="# 例如：打印提取的变量&#10;print('extracted token:', variables.get('token'))" style="font-family: monospace; font-size: 11px" />
              </a-tab-pane>
            </a-tabs>
          </a-card>

          <!-- Interactive Actions -->
          <a-card size="small" class="panel-card" style="margin-bottom: 16px">
            <template #title>
              📡 交互与调试操作
            </template>
            <a-tabs size="small">
              <a-tab-pane key="publish" tab="📤 发布消息 (Publish)">
                <a-form layout="vertical" style="margin-top: 8px">
                  <a-form-item label="Topic" style="margin-bottom: 8px">
                    <a-input v-model:value="mqttPubTopic" placeholder="device/cmd/control（支持 {{变量}} 插值）" size="small" />
                  </a-form-item>
                  <a-form-item label="Payload" style="margin-bottom: 8px">
                    <a-textarea v-model:value="mqttPubPayload" :rows="4" placeholder='{"cmd": "restart"}' style="font-family: monospace; font-size: 12px" />
                  </a-form-item>
                  <div style="display: flex; align-items: center; gap: 8px; margin-bottom: 12px">
                    <a-select v-model:value="mqttPubQos" size="small" style="width: 100px">
                      <a-select-option :value="0">QoS 0</a-select-option>
                      <a-select-option :value="1">QoS 1</a-select-option>
                      <a-select-option :value="2">QoS 2</a-select-option>
                    </a-select>
                    <a-checkbox v-model:checked="mqttPubRetain">Retain</a-checkbox>
                  </div>
                  <div style="display: flex; gap: 8px;">
                    <a-button type="primary" style="flex: 1" :disabled="!mqttConnected" @click="handleMqttPublish">
                      <SendOutlined /> 实时发布 (WebSocket)
                    </a-button>
                    <a-button type="default" :loading="mqttSending" @click="mqttStepType = 'mqtt_publish'; handleSendMqttTest()">
                      🧪 模拟引擎发布 (REST)
                    </a-button>
                  </div>
                </a-form>
              </a-tab-pane>
              
              <a-tab-pane key="subscribe" tab="📡 订阅与等待消息 (Subscribe & Wait)">
                <div style="display: flex; gap: 8px; margin-top: 8px; margin-bottom: 12px">
                  <a-input v-model:value="mqttSubTopic" placeholder="device/+/status（+单层通配 / #多层通配）" size="small" style="flex: 1" />
                  <a-select v-model:value="mqttSubQos" size="small" style="width: 90px">
                    <a-select-option :value="0">QoS 0</a-select-option>
                    <a-select-option :value="1">QoS 1</a-select-option>
                    <a-select-option :value="2">QoS 2</a-select-option>
                  </a-select>
                  <a-button type="primary" size="small" :disabled="!mqttConnected" @click="handleMqttSubscribe">
                    实时订阅 (WS)
                  </a-button>
                  <a-button type="default" size="small" :loading="mqttSending" @click="mqttStepType = 'mqtt_subscribe'; handleSendMqttTest()">
                    🧪 模拟引擎订阅 (REST)
                  </a-button>
                </div>
                
                <div v-if="mqttSubscriptions.length" style="display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 12px">
                  <a-tag v-for="sub in mqttSubscriptions" :key="sub" color="cyan" closable @close="handleMqttUnsubscribe(sub)">
                    {{ sub }}
                  </a-tag>
                </div>

                <div style="margin: 12px 0; border-top: 1px dashed rgba(255, 255, 255, 0.08);"></div>

                <!-- ⏳ 自动化消息等待策略 (Wait Step) -->
                <div style="font-size: 12px; font-weight: 600; margin-bottom: 8px; color: #1890ff;">⏳ 自动化消息等待策略 (Wait Step)</div>
                <a-form layout="vertical">
                  <a-row :gutter="12">
                    <a-col :span="24">
                      <a-form-item label="等待超时时间 (秒)" style="margin-bottom: 8px">
                        <a-input-number v-model:value="mqttWaitTimeout" :min="1" style="width: 100%" size="small" />
                      </a-form-item>
                    </a-col>
                  </a-row>
                  <a-form-item label="等待匹配条件 (JSON格式)" style="margin-bottom: 12px">
                    <a-textarea v-model:value="mqttWaitCondition" :rows="3" placeholder='{"cmd": "status"}' style="font-family: monospace; font-size: 11px" />
                  </a-form-item>
                  <a-button type="primary" block :loading="mqttSending" @click="mqttStepType = 'mqtt_wait'; handleSendMqttTest()">
                    <PlayCircleOutlined /> 运行等待匹配测试 (REST Wait)
                  </a-button>
                </a-form>
              </a-tab-pane>
            </a-tabs>
          </a-card>
        </a-col>

        <!-- Right Column: Outputs and Results -->
        <a-col :span="12" style="display: flex; flex-direction: column;">
          <a-card size="small" class="panel-card flex-card" style="flex: 1; min-height: 580px;">
            <a-tabs size="small">
              <a-tab-pane key="messages" tab="📨 实时消息历史">
                <template #tab>
                  <span>📨 实时消息历史 <a-badge :count="mqttMessages.length" :overflow-count="99" style="margin-left: 4px" /></span>
                </template>
                <div style="text-align: right; margin-bottom: 8px">
                  <a-button type="link" size="small" @click="mqttMessages = []" style="padding: 0"><ClearOutlined /> 清空</a-button>
                </div>
                <div class="mqtt-messages" style="height: 480px; overflow-y: auto;">
                  <div v-for="(msg, i) in mqttMessages" :key="i" class="mqtt-msg" :class="msg.direction">
                    <div class="msg-header">
                      <a-tag :color="msg.direction === 'sent' ? 'blue' : 'green'" size="small">
                        {{ msg.direction === 'sent' ? '↑ 发送' : '↓ 接收' }}
                      </a-tag>
                      <a-tag color="cyan" size="small">{{ msg.topic }}</a-tag>
                      <span class="msg-time">{{ msg.time }}</span>
                      <a-tag size="small" style="margin-left: auto">QoS {{ msg.qos }}</a-tag>
                    </div>
                    <pre class="msg-body">{{ msg.payload }}</pre>
                  </div>
                  <a-empty v-if="mqttMessages.length === 0" description="暂无消息" />
                </div>
              </a-tab-pane>

              <a-tab-pane key="debug-result" tab="📊 调试执行结果">
                <a-tabs v-model:activeKey="mqttResponseTab" size="small">
                  <a-tab-pane key="body" tab="Body">
                    <pre v-if="mqttResponse.body" class="response-body">{{ mqttResponse.body }}</pre>
                    <a-empty v-else description="无内容" />
                  </a-tab-pane>
                  <a-tab-pane key="assertions-result" :tab="'断言 (' + mqttResponse.assertionResults.length + ')'">
                    <div v-if="mqttResponse.assertionResults.length" style="max-height: 400px; overflow-y: auto;">
                      <div v-for="(ar, i) in mqttResponse.assertionResults" :key="i" style="padding: 6px 0; border-bottom: 1px solid rgba(255,255,255,0.06)">
                        <a-tag :color="ar.passed ? 'success' : 'error'" style="margin-right: 8px">
                          {{ ar.passed ? '✅ PASS' : '❌ FAIL' }}
                        </a-tag>
                        <span style="font-size: 13px; word-break: break-all; white-space: pre-wrap;">
                          <code>{{ ar.field }}</code> {{ operatorLabel(ar.operator) }} <code v-if="!['is_null', 'not_null', 'is_empty', 'exists', 'not_exists'].includes(ar.operator)">{{ ar.expected }}</code>
                          <span v-if="!ar.passed" style="color: #ff4d4f; margin-left: 8px">实际: {{ ar.actual === null ? 'null' : ar.actual }}</span>
                        </span>
                      </div>
                    </div>
                    <a-empty v-else description="无断言结果" />
                  </a-tab-pane>
                  <a-tab-pane key="extracted" :tab="'提取变量 (' + Object.keys(mqttResponse.extractedVariables).length + ')'">
                    <div v-if="Object.keys(mqttResponse.extractedVariables).length" style="max-height: 400px; overflow-y: auto;">
                      <div v-for="(val, key) in mqttResponse.extractedVariables" :key="key" style="padding: 4px 0; font-size: 13px; word-break: break-all;">
                        <code style="color: #1890ff">{{ key }}</code>
                        <span style="margin: 0 8px; color: #8c8c8c">=</span>
                        <code>{{ val }}</code>
                      </div>
                    </div>
                    <a-empty v-else description="无提取变量" />
                  </a-tab-pane>
                  <a-tab-pane key="console" :tab="'Console (' + mqttResponse.scriptLogs.length + ')'">
                    <div v-if="mqttResponse.scriptLogs.length" style="background: #0d0d0d; border-radius: 6px; padding: 12px; max-height: 400px; overflow-y: auto;">
                      <div v-for="(log, i) in mqttResponse.scriptLogs" :key="i"
                        :style="{ fontFamily: 'monospace', fontSize: '12px', lineHeight: '1.7', color: log.startsWith('[ERROR]') ? '#ff4d4f' : '#a6e22e', borderBottom: '1px solid #1a1a1a', paddingBottom: '2px', whiteSpace: 'pre-wrap', wordBreak: 'break-all' }">
                        <span style="color: #555; margin-right: 8px; user-select: none;">{{ (i + 1).toString().padStart(2, '0') }}</span>{{ log }}
                      </div>
                    </div>
                    <a-empty v-else description="无脚本日志" />
                  </a-tab-pane>
                </a-tabs>
              </a-tab-pane>
            </a-tabs>
          </a-card>
        </a-col>
      </a-row>
    </template>

    <!-- 保存资产弹窗 -->
    <a-modal v-model:open="saveModalVisible" title="保存为接口资产" @ok="handleSaveAsset">
      <a-form layout="vertical">
        <a-form-item label="资产名称" required>
          <a-input v-model:value="saveForm.name" placeholder="例如：获取用户信息" />
        </a-form-item>
        <a-form-item label="保存到空间" required>
          <a-select v-model:value="saveForm.space">
            <a-select-option v-for="opt in saveSpaceOptions" :key="opt.value" :value="opt.value">{{ opt.label }}</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item v-if="saveForm.space === 'dev'" label="个人文件夹" required>
          <a-tree-select
            v-model:value="saveForm.folder_id"
            :tree-data="saveFolders"
            :field-names="{ label: 'name', value: 'id', children: 'children' }"
            placeholder="请选择文件夹"
            tree-default-expand-all
          />
        </a-form-item>
        <a-form-item label="归属项目 (选填)">
          <a-select 
            v-model:value="saveForm.project_id" 
            placeholder="如果不选，将存入全局公共资产库" 
            allow-clear
            @change="handleProjectChange"
          >
            <a-select-option v-for="p in saveProjects" :key="p.id" :value="p.id">{{ p.name }}</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="归属模块 (选填)">
          <a-tree-select
            v-model:value="saveForm.module_id"
            :tree-data="saveModules"
            :field-names="{ label: 'name', value: 'id', children: 'children' }"
            placeholder="请选择模块"
            allow-clear
            tree-default-expand-all
          />
        </a-form-item>
        <a-form-item label="所属服务 (选填)">
          <a-tree-select
            v-model:value="saveForm.service_id"
            :tree-data="saveServices"
            :field-names="{ label: 'name', value: 'id', children: 'children' }"
            placeholder="请选择服务"
            allow-clear
            tree-default-expand-all
          />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 保存为场景步骤弹窗 -->
    <a-modal v-model:open="saveStepModalVisible" title="保存为场景步骤" @ok="handleSaveAsStep">
      <a-form layout="vertical">
        <a-form-item label="步骤名称" required>
          <a-input v-model:value="saveStepForm.name" placeholder="步骤名称" />
        </a-form-item>
        <a-form-item label="目标场景" required>
          <a-select
            v-model:value="saveStepForm.scenario_id"
            placeholder="选择要添加步骤的场景"
            :loading="scenariosLoading"
            show-search
            :filter-option="(input: string, option: any) => (option.label || '').toLowerCase().includes(input.toLowerCase())"
            allow-clear
          >
            <a-select-option v-for="s in scenarios" :key="s.id" :value="s.id" :label="s.name">
              {{ s.name }}
            </a-select-option>
          </a-select>
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 证书管理弹窗 -->
    <a-modal
      v-model:open="certModalVisible"
      title="🔒 证书管理"
      :footer="null"
      width="700px"
      @cancel="certModalVisible = false"
    >
      <div style="margin-bottom: 16px; border-bottom: 1px solid #303030; padding-bottom: 16px">
        <h4 style="margin-top: 0">新增证书</h4>
        <a-form layout="vertical">
          <a-row :gutter="12">
            <a-col :span="10">
              <a-form-item label="证书名称" required style="margin-bottom: 12px">
                <a-input v-model:value="newCert.name" placeholder="例如：server-ca, client-cert" size="small" />
              </a-form-item>
            </a-col>
            <a-col :span="8">
              <a-form-item label="证书类型" required style="margin-bottom: 12px">
                <a-select v-model:value="newCert.cert_type" size="small">
                  <a-select-option value="ca">CA 根证书 (ca)</a-select-option>
                  <a-select-option value="client_cert">客户端证书 (client_cert)</a-select-option>
                  <a-select-option value="client_key">客户端私钥 (client_key)</a-select-option>
                </a-select>
              </a-form-item>
            </a-col>
            <a-col :span="6" style="display: flex; align-items: flex-end; margin-bottom: 12px">
              <a-upload
                :before-upload="handleCertFileBeforeUpload"
                :show-upload-list="false"
                accept=".pem,.crt,.key,.txt"
              >
                <a-button size="small" type="dashed">📁 选择文件</a-button>
              </a-upload>
            </a-col>
          </a-row>
          <a-form-item label="证书内容 (PEM 格式文本)" required style="margin-bottom: 12px">
            <a-textarea
              v-model:value="newCert.content"
              placeholder="-----BEGIN CERTIFICATE-----\n...\n-----END CERTIFICATE-----"
              :rows="5"
              style="font-family: monospace; font-size: 11px"
            />
          </a-form-item>
          <div style="text-align: right">
            <a-button type="primary" size="small" :loading="certSubmitting" @click="handleUploadCert">上传并保存</a-button>
          </div>
        </a-form>
      </div>

      <div>
        <h4 style="margin-top: 0">已上传证书列表</h4>
        <a-table
          :data-source="certificates"
          :columns="certColumns"
          size="small"
          :pagination="{ pageSize: 5 }"
          row-key="id"
        >
          <template #bodyCell="{ column, record }">
            <template v-if="column.key === 'cert_type'">
              <a-tag :color="record.cert_type === 'ca' ? 'blue' : record.cert_type === 'client_cert' ? 'green' : 'orange'">
                {{ record.cert_type === 'ca' ? 'CA 根证书' : record.cert_type === 'client_cert' ? '客户端证书' : '客户端私钥' }}
              </a-tag>
            </template>
            <template v-else-if="column.key === 'action'">
              <a-popconfirm
                title="确定要删除该证书吗？"
                ok-text="确定"
                cancel-text="取消"
                @confirm="handleDeleteCert(record.id)"
              >
                <a-button type="link" size="small" danger style="padding: 0">删除</a-button>
              </a-popconfirm>
            </template>
          </template>
        </a-table>
      </div>
    </a-modal>
  </div>
</template>

<style lang="less" scoped>
.api-debugger {
  height: 100%;
  overflow-y: auto;
  padding-right: 6px;

  &::-webkit-scrollbar {
    width: 6px;
  }

  &::-webkit-scrollbar-thumb {
    background: rgba(255, 255, 255, 0.15);
    border-radius: 3px;
  }

  &::-webkit-scrollbar-track {
    background: transparent;
  }

  .page-header {
    display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 20px;
    .header-title {
      display: flex; align-items: center; gap: 12px;
      .header-icon { font-size: 28px; color: #13c2c2; background: rgba(19, 194, 194, 0.1); padding: 10px; border-radius: 10px; }
      h2 { margin: 0; font-size: 20px; font-weight: 600; }
      .header-desc { margin: 2px 0 0; color: #8c8c8c; font-size: 13px; }
    }
  }

  .protocol-switch {
    margin-bottom: 16px;
    .protocol-label { font-weight: 600; }
  }

  .request-bar {
    display: flex; gap: 8px; align-items: center;
    .url-input { flex: 1; font-family: monospace; }
    .send-btn { min-width: 100px; }
  }

  .panel-card {
    border-radius: 8px;
    &.flex-card {
      display: flex;
      flex-direction: column;
      height: 100%;
      :deep(.ant-card-body) {
        flex: 1;
        display: flex;
        flex-direction: column;
        min-height: 0;
        padding: 12px;
      }
    }
  }

  .kv-editor {
    .kv-row {
      display: flex; gap: 8px; align-items: center; margin-bottom: 6px;
    }
  }

  .response-title {
    display: flex; align-items: center; gap: 8px;
    .response-meta { font-size: 12px; color: #8c8c8c; font-weight: normal; }
  }

  .response-body {
    padding: 12px; background: #141414; border-radius: 6px;
    font-family: monospace; font-size: 12px; white-space: pre-wrap;
    word-break: break-all;
    max-height: 300px; overflow-y: auto; margin: 0; color: #52c41a;
  }

  .response-headers {
    .header-row {
      padding: 4px 0; font-size: 13px;
      word-break: break-all;
      .header-key { color: #1890ff; margin-right: 8px; }
    }
  }

  .ws-messages, .mqtt-messages {
    flex: 1;
    overflow-y: auto;
    min-height: 300px;
    .ws-msg, .mqtt-msg {
      padding: 8px 12px; border: 1px solid rgba(255,255,255,0.06); border-radius: 6px; margin-bottom: 8px;
      .msg-header { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; }
      .msg-time { font-size: 11px; color: #595959; }
      .msg-body {
        margin: 0; padding: 8px; background: #141414; border-radius: 4px;
        font-family: monospace; font-size: 12px; white-space: pre-wrap; color: rgba(255,255,255,0.85);
      }
    }
  }

  .mqtt-sub-bar { display: flex; gap: 8px; margin-bottom: 8px; }
  .sub-list { margin-top: 4px; }

  .resizable-console-wrapper {
    resize: vertical;
    overflow: hidden;
    min-height: 250px;
    max-height: 80vh;
    height: 380px;
    border-radius: 8px;
    position: relative;
    border: 1px solid rgba(255, 255, 255, 0.12);

    :deep(.log-viewer) {
      height: 100% !important;
      display: flex;
      flex-direction: column;
      border: none;
      border-radius: 0;
    }

    :deep(.log-container) {
      flex: 1;
      overflow-x: auto;
    }
  }
}
</style>
