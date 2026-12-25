<!--
AI生成记录审查页

历史生成任务列表 + 详情(按接口分组)+ 调试试跑 + 在线编辑 + 采纳/拒绝。
与"AI用例生成"触发页是两个独立页面:一个负责发起,一个负责审查。
-->

<script setup lang="ts">
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import { message, Modal } from 'ant-design-vue'
import { HistoryOutlined, LoadingOutlined, InfoCircleOutlined } from '@ant-design/icons-vue'
import { aiApiGenerateApi, projectApi } from '@/api'
import { apiAssetApi, environmentApi } from '@/modules/api-testing/api/apiTestApi'
import { useUserStore } from '@/stores/user'
import MonacoEditor from '@/components/common/MonacoEditor.vue'

const loading = ref(false)
const tasks = ref<any[]>([])
const pagination = ref({ current: 1, pageSize: 10, total: 0 })

async function fetchTasks(isSilent = false) {
  if (!isSilent) loading.value = true
  try {
    const res: any = await aiApiGenerateApi.listTasks({
      skip: (pagination.value.current - 1) * pagination.value.pageSize,
      limit: pagination.value.pageSize,
    })
    tasks.value = res.items || []
    pagination.value.total = res.total || 0
  } finally {
    if (!isSilent) loading.value = false
  }
}

// 生成任务是后台异步跑的(可能1~4分钟),这里轮询状态,不用用户手动刷新
let pollTimer: any = null

function startPolling() {
  if (pollTimer) return
  pollTimer = setInterval(() => {
    const hasActive = tasks.value.some(t => ['pending', 'running'].includes(t.status))
    if (hasActive) fetchTasks(true)
  }, 5000)
}

function stopPolling() {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
}

onMounted(() => {
  fetchTasks()
  startPolling()
})

onUnmounted(() => {
  stopPolling()
})

function handleTableChange(pag: any) {
  pagination.value.current = pag.current
  pagination.value.pageSize = pag.pageSize
  fetchTasks()
}

function interruptTask(record: any) {
  Modal.confirm({
    title: '确认中断该生成任务?',
    content: '中断后已生成的用例会保留,尚未处理的接口不会再生成,且无法恢复继续。',
    okText: '确认中断',
    okType: 'danger',
    cancelText: '取消',
    async onOk() {
      try {
        await aiApiGenerateApi.interruptTask(record.id)
        message.success('已中断')
        fetchTasks(true)
      } catch (e: any) {
        message.error('中断失败: ' + (e.response?.data?.detail || e.message || '未知错误'))
      }
    },
  })
}

function deleteTask(record: any) {
  Modal.confirm({
    title: '确认删除该生成记录?',
    content: '删除后该任务及其生成的所有用例都无法恢复。',
    okText: '确认删除',
    okType: 'danger',
    cancelText: '取消',
    async onOk() {
      try {
        await aiApiGenerateApi.deleteTask(record.id)
        message.success('已删除')
        fetchTasks(true)
      } catch (e: any) {
        message.error('删除失败: ' + (e.response?.data?.detail || e.message || '未知错误'))
      }
    },
  })
}

const taskStatusConfig: Record<string, { color: string; label: string }> = {
  pending: { color: 'default', label: '排队中' },
  running: { color: 'processing', label: '生成中' },
  completed: { color: 'success', label: '已完成' },
  partial: { color: 'warning', label: '部分成功' },
  failed: { color: 'error', label: '失败' },
}

function getProgressDoneCount(record: any): number {
  const items = record.progress?.items || []
  return items.filter((i: any) => ['completed', 'failed'].includes(i.status)).length
}

function getProgressTotal(record: any): number {
  const items = record.progress?.items || []
  return record.progress?.total || items.length
}

function getProgressPercent(record: any): number {
  const total = getProgressTotal(record)
  if (!total) return 0
  const done = getProgressDoneCount(record)
  return Math.round((done / total) * 100)
}



function getProgressSuccessCount(record: any): number {
  const items = record.progress?.items || []
  return items.filter((i: any) => i.status === 'completed').length
}

function getProgressFailedCount(record: any): number {
  const items = record.progress?.items || []
  return items.filter((i: any) => i.status === 'failed').length
}

// 任务级 error_message 只是"全部N个接口生成失败"这种笼统汇总,真正的失败原因在每个
// 接口自己的 progress.items[].error 里(比如AI配额耗尽/解析失败等),这里把具体原因拼出来
// 展示在状态标签的悬浮提示上,而不是只让用户去接口图标那里一个个hover
function failedTooltip(record: any): string {
  const failedItems = (record.progress?.items || []).filter((i: any) => i.status === 'failed')
  if (!failedItems.length) return record.error_message || ''
  return failedItems.map((i: any) => `${i.name}: ${i.error || '生成失败'}`).join('\n')
}

const taskColumns = [
  { title: '任务ID', dataIndex: 'id', key: 'id', ellipsis: true, width: 200 },
  { title: '来源', dataIndex: 'source_type', key: 'source_type', width: 90 },
  { title: '来源文档', dataIndex: 'document_name', key: 'document_name', ellipsis: true, width: 160 },
  { title: 'AI模型', dataIndex: 'model_name', key: 'model_name', ellipsis: true, width: 140 },
  { title: '提示词', dataIndex: 'prompt_name', key: 'prompt_name', ellipsis: true, width: 120 },
  { title: '接口数量', key: 'interface_count', width: 90 },
  { title: '涉及接口', key: 'interfaces', width: 100 },
  { title: '状态', dataIndex: 'status', key: 'status', width: 260 },
  { title: '用例数', dataIndex: 'case_count', key: 'case_count', width: 90 },
  { title: '创建时间', dataIndex: 'created_at', key: 'created_at', width: 180 },
  { title: '操作', key: 'action', width: 160, fixed: 'right' },
]

// ---- 详情 ----
const detailVisible = ref(false)
const detailLoading = ref(false)
const detailActiveTab = ref('cases')
const currentTask = ref<any>(null)

async function openDetail(taskId: string) {
  detailLoading.value = true
  detailVisible.value = true
  try {
    currentTask.value = await aiApiGenerateApi.getTask(taskId)
    await fetchEnvironments()
  } finally {
    detailLoading.value = false
  }
}

// ---- 涉及变量(从生成用例的 url/request/assertions/extractors 里提取 {{变量名}}) ----
const environments = ref<any[]>([])

async function fetchEnvironments() {
  try {
    const res: any = await environmentApi.list()
    environments.value = res.items || res || []
  } catch {
    /* 环境列表加载失败不影响用例查看,仅"涉及变量"页签会显示为全部未定义 */
  }
}

// 与后端 context.py 里的 VARIABLE_PATTERN 语义对齐: {{name}} / {{name(args)}} / {{$func}}
const VARIABLE_PATTERN = /\{\{\s*(\$?[\w.]+)(?:\(.*?\))?\s*\}\}/g

function extractVarsFromCase(c: any): string[] {
  const text = JSON.stringify({ url: c.url, request: c.request, assertions: c.assertions, extractors: c.extractors })
  const names = new Set<string>()
  let m
  VARIABLE_PATTERN.lastIndex = 0
  while ((m = VARIABLE_PATTERN.exec(text))) {
    const name = m[1]
    // 跳过内置函数($timestamp 等)和提取器嵌套引用(带 . 的),这些不是环境变量
    if (name.startsWith('$') || name.includes('.')) continue
    names.add(name)
  }
  return [...names]
}

const usedVariables = computed(() => {
  const map = new Map<string, Set<string>>()
  for (const c of currentTask.value?.cases || []) {
    for (const name of extractVarsFromCase(c)) {
      if (!map.has(name)) map.set(name, new Set())
      map.get(name)!.add(c.title || c.interface_name)
    }
  }
  return [...map.entries()]
    .map(([name, cases]) => ({ name, cases: [...cases] }))
    .sort((a, b) => a.name.localeCompare(b.name))
})

function findVarDefinition(name: string): { envName: string; value: string } | null {
  for (const env of environments.value) {
    const v = (env.variables || []).find((x: any) => x.key === name)
    if (v) return { envName: env.name, value: v.value }
  }
  return null
}

// 前置脚本里 variables['xxx'] = ... / variables["xxx"] = ... 赋值的变量名,
// 这些是脚本每次请求都会重新算出来的(时间戳/nonce/签名之类),不是需要人工维护的静态配置,
// 不应该出现在"一键写入环境变量"的候选里,涉及变量表格里也要单独标出来
const SCRIPT_ASSIGN_PATTERN = /variables\s*\[\s*['"]([\w]+)['"]\s*\]\s*=/g

const scriptProducedVars = computed(() => {
  const names = new Set<string>()
  for (const c of currentTask.value?.cases || []) {
    if (!c.pre_script) continue
    SCRIPT_ASSIGN_PATTERN.lastIndex = 0
    let m
    while ((m = SCRIPT_ASSIGN_PATTERN.exec(c.pre_script))) names.add(m[1])
  }
  return names
})

const missingVariables = computed(() =>
  usedVariables.value.filter(v => !findVarDefinition(v.name) && !scriptProducedVars.value.has(v.name))
)

// ---- 一键写入环境变量 ----
const writeVarsVisible = ref(false)
const writeVarsTargetEnv = ref('')
const writeVarsItems = ref<{ name: string; value: string }[]>([])
const writingVars = ref(false)

function openWriteVarsModal() {
  writeVarsTargetEnv.value = environments.value.find(e => e.is_active)?.id || environments.value[0]?.id || ''
  writeVarsItems.value = missingVariables.value.map(v => ({ name: v.name, value: '' }))
  writeVarsVisible.value = true
}

async function confirmWriteVars() {
  if (!writeVarsTargetEnv.value) {
    message.warning('请选择目标环境')
    return
  }
  writingVars.value = true
  try {
    const targetEnv = environments.value.find(e => e.id === writeVarsTargetEnv.value)
    const existingVars = (targetEnv?.variables || []).map((v: any) => ({ key: v.key, value: v.value, description: v.description }))
    const existingKeys = new Set(existingVars.map((v: any) => v.key))
    const toAdd = writeVarsItems.value
      .filter(v => !existingKeys.has(v.name))
      .map(v => ({ key: v.name, value: v.value, description: '' }))
    await environmentApi.update(writeVarsTargetEnv.value, { variables: [...existingVars, ...toAdd] })
    message.success(`已写入 ${toAdd.length} 个变量到 "${targetEnv?.name}"`)
    writeVarsVisible.value = false
    await fetchEnvironments()
  } catch (e: any) {
    message.error('写入失败: ' + (e.response?.data?.detail || e.message || '未知错误'))
  } finally {
    writingVars.value = false
  }
}

// ---- 编辑 ----
const editVisible = ref(false)
const editingCase = ref<any>(null)
const editRequestJson = ref('')
const editAssertionsJson = ref('')
const editExtractorsJson = ref('')
const editPreScript = ref('')

function openEdit(c: any) {
  editingCase.value = c
  editRequestJson.value = JSON.stringify(c.request || {}, null, 2)
  editAssertionsJson.value = JSON.stringify(c.assertions || [], null, 2)
  editExtractorsJson.value = JSON.stringify(c.extractors || [], null, 2)
  editPreScript.value = c.pre_script || ''
  editVisible.value = true
}

async function saveEdit() {
  try {
    const request = JSON.parse(editRequestJson.value)
    const assertions = JSON.parse(editAssertionsJson.value)
    const extractors = JSON.parse(editExtractorsJson.value)
    await aiApiGenerateApi.updateCase(editingCase.value.id, {
      request, assertions, extractors, pre_script: editPreScript.value || null,
    })
    message.success('已保存')
    editVisible.value = false
    if (currentTask.value) await openDetail(currentTask.value.id)
  } catch (e: any) {
    message.error('保存失败,请检查JSON格式: ' + (e.message || ''))
  }
}

// ---- 调试 ----
const debugVisible = ref(false)
const debugBaseUrl = ref('')
const debugResult = ref<any>(null)
const debugging = ref(false)
const debugCaseId = ref('')

function openDebug(c: any) {
  debugCaseId.value = c.id
  debugResult.value = null
  debugVisible.value = true
}

async function runDebug() {
  if (!debugBaseUrl.value) {
    message.warning('请输入目标环境 base_url')
    return
  }
  debugging.value = true
  try {
    debugResult.value = await aiApiGenerateApi.debugCase(debugCaseId.value, { base_url: debugBaseUrl.value })
  } catch (e: any) {
    message.error('调试失败: ' + (e.message || '未知错误'))
  } finally {
    debugging.value = false
  }
}

// ---- 采纳/拒绝 ----
// 生成用例的 url 是裸路径,不带 {{base_url}} 之类的变量前缀,直接采纳没法调试。
// 单条采纳和一键采纳都统一走这个弹窗,先问清楚要拼接的前缀,再真正调用采纳接口。
const adoptUrlModalVisible = ref(false)
const adoptUrlPrefix = ref('{{base_url}}')
const adoptModalTarget = ref<any>(null) // 单条采纳时是该用例对象,批量采纳时为 null
const adoptConfirming = ref(false)

// 采纳到哪个项目:默认带出生成任务本身的项目,弹窗里可以改选,不选就是"不关联项目"
const adoptProjects = ref<any[]>([])
const adoptProjectId = ref<string | undefined>(undefined)

// 采纳落点空间:dev 角色→开发空间(选文件夹)、test 角色→测试空间(选项目)、admin 可自选。
// 由 userStore.role 初始化,只有 admin 才能在弹窗里切换两者。
const userStore = useUserStore()
const adoptSpace = ref<'test' | 'dev'>('dev')
const adoptFolderId = ref<string | undefined>(undefined)
const adoptFolderTree = ref<any[]>([])
const canChooseSpace = computed(() => userStore.role === 'admin')

async function loadAdoptProjects() {
  if (adoptProjects.value.length) return
  try {
    const res: any = await projectApi.list({ page: 1, size: 200 })
    adoptProjects.value = res.items || res || []
  } catch {
    /* 项目列表加载失败不影响采纳,只是弹窗里选不了项目而已 */
  }
}

function defaultAdoptSpace(): 'test' | 'dev' {
  // 与后端 pick_adopt_space 一致:测试/管理员 → test,开发/未定角色 → dev(dev 恒可写兜底)
  return userStore.role === 'test' || userStore.role === 'admin' ? 'test' : 'dev'
}

async function loadAdoptFolders() {
  try {
    const res: any = await apiAssetApi.getPersonalFolderTree('my')
    adoptFolderTree.value = res || []
    adoptFolderId.value = (res || []).find((f: any) => f.is_default)?.id
  } catch {
    /* 文件夹树加载失败不影响采纳,后端会兜底到默认文件夹 */
  }
}

// 管理员在弹窗内切换 测试/开发 空间时,按需补加载另一侧的选择器数据(项目/文件夹)
watch(adoptSpace, (sp) => {
  if (sp === 'test') loadAdoptProjects()
  else loadAdoptFolders()
})

// 采纳过的用例(status=accepted)也允许重新采纳——比如上次填错了URL前缀或项目,
// 重新采纳同一条用例会用新的前缀/项目覆盖它已经对应的那个接口资产,不会变成重复资产。
// 只有"拒绝"过的用例不计入(那是用户明确不要的)
function adoptableCases(): any[] {
  return (currentTask.value?.cases || []).filter((c: any) => c.status !== 'rejected')
}

function openAdoptModal(c: any | null) {
  if (!c && !adoptableCases().length) {
    message.info('没有可采纳的用例')
    return
  }
  adoptModalTarget.value = c
  adoptSpace.value = defaultAdoptSpace()
  adoptProjectId.value = currentTask.value?.project_id || undefined
  adoptFolderId.value = undefined
  if (adoptSpace.value === 'dev') {
    loadAdoptFolders()
  } else {
    loadAdoptProjects()
  }
  adoptUrlModalVisible.value = true
}

async function confirmAdoptWithPrefix() {
  adoptConfirming.value = true
  const space = adoptSpace.value
  const projectParam = space === 'test' ? (adoptProjectId.value || 'none') : undefined
  const folderParam = space === 'dev' ? adoptFolderId.value : undefined
  try {
    if (adoptModalTarget.value) {
      const res: any = await aiApiGenerateApi.adoptCase(
        adoptModalTarget.value.id, adoptUrlPrefix.value, projectParam, space, folderParam,
      )
      message.success(res.is_new ? '已采纳为新资产' : '已更新已有资产')
    } else {
      let success = 0, failed = 0
      for (const c of adoptableCases()) {
        try {
          await aiApiGenerateApi.adoptCase(c.id, adoptUrlPrefix.value, projectParam, space, folderParam)
          success++
        } catch {
          failed++
        }
      }
      message.success(`批量采纳完成: 成功 ${success} 个${failed ? `, 失败 ${failed} 个` : ''}`)
    }
    adoptUrlModalVisible.value = false
    if (currentTask.value) await openDetail(currentTask.value.id)
  } catch (e: any) {
    message.error('采纳失败: ' + (e.response?.data?.detail || e.message || '未知错误'))
  } finally {
    adoptConfirming.value = false
  }
}

async function reject(c: any) {
  await aiApiGenerateApi.rejectCase(c.id)
  message.success('已拒绝')
  if (currentTask.value) await openDetail(currentTask.value.id)
}

const statusColor: Record<string, string> = { pending: 'default', accepted: 'success', rejected: 'error' }
const caseTypeColor: Record<string, string> = { positive: 'green', negative: 'red', boundary: 'gold', exception: 'orange' }

// ---- 批量注入前置脚本 ----
const batchInjectVisible = ref(false)
const batchInjectSelectedIds = ref<string[]>([])
const batchInjectScript = ref('')
const batchInjecting = ref(false)

const batchInjectRowSelection = {
  selectedRowKeys: batchInjectSelectedIds,
  onChange: (keys: string[]) => { batchInjectSelectedIds.value = keys },
}

const batchInjectColumns = [
  { title: '用例', key: 'title', ellipsis: true },
  { title: '接口', key: 'endpoint', width: 220, ellipsis: true },
  { title: '已有前置脚本', key: 'hasScript', width: 100 },
]

function openBatchInject() {
  batchInjectSelectedIds.value = (currentTask.value?.cases || []).map((c: any) => c.id)
  batchInjectScript.value = ''
  batchInjectVisible.value = true
}

async function confirmBatchInject() {
  if (!batchInjectSelectedIds.value.length) {
    message.warning('请至少勾选一个用例')
    return
  }
  if (!batchInjectScript.value.trim()) {
    message.warning('请输入要注入的前置脚本')
    return
  }
  batchInjecting.value = true
  let success = 0, failed = 0
  for (const caseId of batchInjectSelectedIds.value) {
    try {
      await aiApiGenerateApi.updateCase(caseId, { pre_script: batchInjectScript.value })
      success++
    } catch {
      failed++
    }
  }
  batchInjecting.value = false
  message.success(`批量注入完成: 成功 ${success} 个${failed ? `, 失败 ${failed} 个` : ''}`)
  batchInjectVisible.value = false
  if (currentTask.value) await openDetail(currentTask.value.id)
}
</script>

<template>
  <div class="api-generation-records">
    <div class="page-header">
      <HistoryOutlined class="header-icon" />
      <div>
        <h2>AI生成记录</h2>
        <p class="header-desc">审查历史生成任务的用例结果,支持调试试跑、在线编辑、采纳/拒绝</p>
      </div>
    </div>

    <a-card class="tasks-card">
      <a-table
        :columns="taskColumns"
        :data-source="tasks"
        :loading="loading"
        row-key="id"
        :pagination="pagination"
        :scroll="{ x: 1400, y: 'calc(100vh - 340px)' }"
        @change="handleTableChange"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'status'">
            <div style="display: flex; flex-direction: column; justify-content: center; gap: 4px;">
              <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap;">
                <a-tag :color="taskStatusConfig[record.status]?.color">
                  <template #icon v-if="record.status === 'running'">
                    <LoadingOutlined spin />
                  </template>
                  {{ taskStatusConfig[record.status]?.label || record.status }}
                </a-tag>
                <span v-if="['running', 'failed', 'partial'].includes(record.status) && record.progress" style="font-size: 13px; color: #8c8c8c; white-space: nowrap;">
                  已完成: {{ getProgressDoneCount(record) }}/{{ getProgressTotal(record) }} ({{ getProgressPercent(record) }}%)
                </span>
                <a-tooltip v-if="['failed', 'partial'].includes(record.status)" :title="failedTooltip(record)">
                  <InfoCircleOutlined style="color: #ff4d4f; cursor: help; white-space: pre-line" />
                </a-tooltip>
              </div>
              <div v-if="['running', 'failed', 'partial'].includes(record.status) && record.progress && getProgressFailedCount(record) > 0" style="font-size: 11px; display: flex; gap: 8px; align-items: center;">
                <span style="color: #52c41a;">成功 {{ getProgressSuccessCount(record) }}</span>
                <span style="color: #ff4d4f;">失败 {{ getProgressFailedCount(record) }}</span>
              </div>
            </div>
          </template>

          <template v-if="['document_name', 'model_name', 'prompt_name'].includes(column.key)">
            {{ record[column.key] || '-' }}
          </template>

          <template v-if="column.key === 'interface_count'">
            {{ record.selected_interfaces?.length || 0 }}
          </template>

          <template v-if="column.key === 'interfaces'">
            <a-tooltip v-if="record.selected_interfaces?.length">
              <template #title>
                <div v-for="(it, idx) in record.selected_interfaces" :key="idx">{{ it.name || it.path }}</div>
              </template>
              <span class="interfaces-hover">
                {{ record.selected_interfaces[0].name || record.selected_interfaces[0].path }}
                <template v-if="record.selected_interfaces.length > 1">等{{ record.selected_interfaces.length }}个</template>
              </span>
            </a-tooltip>
            <span v-else>-</span>
          </template>

          <template v-if="column.key === 'action'">
            <a-space size="mini">
              <a-button type="link" size="small" @click="openDetail(record.id)">查看</a-button>
              <a-button
                v-if="['pending', 'running'].includes(record.status)"
                type="link" size="small" danger
                @click="interruptTask(record)"
              >中断</a-button>
              <a-button
                type="link" size="small" danger
                :disabled="record.status === 'running'"
                @click="deleteTask(record)"
              >删除</a-button>
            </a-space>
          </template>
        </template>
      </a-table>
    </a-card>

    <!-- 任务详情 -->
    <a-drawer v-model:open="detailVisible" title="生成记录详情" width="1000" :body-style="{ paddingBottom: '30px', overflow: 'hidden' }">
      <a-spin :spinning="detailLoading">
        <div v-if="currentTask" style="max-height: calc(100vh - 150px); overflow-y: auto; padding-right: 12px; overflow-x: hidden;">
          <a-tabs v-model:active-key="detailActiveTab">
            <a-tab-pane key="cases" tab="生成用例">
              <div class="cases-toolbar">
                <a-button @click="openBatchInject" :disabled="!currentTask.cases?.length">批量注入前置脚本</a-button>
                <a-button
                  type="primary"
                  :disabled="!currentTask.cases?.some((c: any) => c.status !== 'rejected')"
                  @click="openAdoptModal(null)"
                >
                  一键(重新)采纳全部用例
                </a-button>
              </div>
              <a-collapse>
                <a-collapse-panel v-for="c in currentTask.cases" :key="c.id">
                  <template #header>
                    <a-tag :color="caseTypeColor[c.case_type]">{{ c.case_type }}</a-tag>
                    <a-tag :color="statusColor[c.status]">{{ c.status }}</a-tag>
                    <b>{{ c.title || c.interface_name }}</b>
                    <a-tag v-if="c.module" color="cyan">{{ c.module }}</a-tag>
                  <span style="color: #8c8c8c; margin-left: 8px">{{ c.interface_name }} · {{ c.method }} {{ c.url }}</span>
                  </template>
                  <p v-if="c.description" class="case-description">{{ c.description }}</p>
                  <pre class="case-json">{{ JSON.stringify({ request: c.request, assertions: c.assertions, extractors: c.extractors, pre_script: c.pre_script || null }, null, 2) }}</pre>
                  <a-space>
                    <a-button size="small" @click="openDebug(c)">调试试跑</a-button>
                    <a-button size="small" @click="openEdit(c)">编辑</a-button>
                    <a-button size="small" type="primary" :disabled="c.status === 'rejected'" @click="openAdoptModal(c)">{{ c.status === 'accepted' ? '重新采纳' : '采纳' }}</a-button>
                    <a-button size="small" danger :disabled="c.status !== 'pending'" @click="reject(c)">拒绝</a-button>
                  </a-space>
                </a-collapse-panel>
              </a-collapse>
            </a-tab-pane>

            <a-tab-pane key="vars" :tab="`涉及变量 (${usedVariables.length})`">
              <div class="cases-toolbar">
                <a-button type="primary" :disabled="!missingVariables.length" @click="openWriteVarsModal">
                  一键写入环境变量<template v-if="missingVariables.length">(未定义 {{ missingVariables.length }} 个)</template>
                </a-button>
              </div>
              <a-table :data-source="usedVariables" :pagination="false" row-key="name" size="small" :scroll="{ x: 800 }">
                <a-table-column title="变量名" key="name" width="200" :ellipsis="true">
                  <template #default="{ record }"><code>{{ record.name }}</code></template>
                </a-table-column>
                <a-table-column title="涉及接口" key="cases" :ellipsis="true">
                  <template #default="{ record }">
                    <a-tooltip :title="record.cases.join(', ')">
                      <span class="interfaces-hover">
                        {{ record.cases[0] }}<template v-if="record.cases.length > 1">等{{ record.cases.length }}个</template>
                      </span>
                    </a-tooltip>
                  </template>
                </a-table-column>
                <a-table-column title="状态" key="status" width="120">
                  <template #default="{ record }">
                    <a-tag v-if="scriptProducedVars.has(record.name)" color="purple">脚本动态生成</a-tag>
                    <a-tag v-else :color="findVarDefinition(record.name) ? 'success' : 'warning'">
                       {{ findVarDefinition(record.name) ? '已定义' : '未定义' }}
                    </a-tag>
                  </template>
                </a-table-column>
                <a-table-column title="当前值(只读预览)" key="value" :ellipsis="true">
                  <template #default="{ record }">
                    <span v-if="scriptProducedVars.has(record.name)" style="color: #8c8c8c">
                      由前置脚本每次请求实时计算,无需在环境变量里维护
                    </span>
                    <template v-else-if="findVarDefinition(record.name)">
                      <code>{{ findVarDefinition(record.name)!.value || '(空)' }}</code>
                      <span style="color: #8c8c8c; margin-left: 6px">@ {{ findVarDefinition(record.name)!.envName }}</span>
                    </template>
                    <span v-else style="color: #bfbfbf">-</span>
                  </template>
                </a-table-column>
              </a-table>
            </a-tab-pane>
          </a-tabs>
        </div>
      </a-spin>
    </a-drawer>

    <!-- 一键写入环境变量 -->
    <a-modal
      v-model:open="writeVarsVisible"
      title="一键写入环境变量"
      width="600px"
      ok-text="写入"
      :confirm-loading="writingVars"
      @ok="confirmWriteVars"
    >
      <a-form-item label="目标环境">
        <a-select v-model:value="writeVarsTargetEnv" style="width: 100%">
          <a-select-option v-for="env in environments" :key="env.id" :value="env.id">
            {{ env.name }}<template v-if="env.is_active"> (当前激活)</template>
          </a-select-option>
        </a-select>
      </a-form-item>
      <a-table :data-source="writeVarsItems" :pagination="false" row-key="name" size="small">
        <a-table-column title="变量名" key="name" width="200">
          <template #default="{ record }"><code>{{ record.name }}</code></template>
        </a-table-column>
        <a-table-column title="值" key="value">
          <template #default="{ record }">
            <a-input v-model:value="record.value" size="small" placeholder="留空则写入空值,后续可在环境变量页面维护" />
          </template>
        </a-table-column>
      </a-table>
    </a-modal>

    <!-- 采纳(拼接URL前缀) -->
    <a-modal
      v-model:open="adoptUrlModalVisible"
      :title="adoptModalTarget ? (adoptModalTarget.status === 'accepted' ? '重新采纳' : '采纳为接口资产') : '一键(重新)采纳全部用例'"
      ok-text="确认采纳"
      :confirm-loading="adoptConfirming"
      @ok="confirmAdoptWithPrefix"
    >
      <a-form-item label="导入空间">
        <a-radio-group v-if="canChooseSpace" v-model:value="adoptSpace" button-style="solid">
          <a-radio-button value="test">测试空间</a-radio-button>
          <a-radio-button value="dev">开发空间</a-radio-button>
        </a-radio-group>
        <span v-else style="color: #8c8c8c">{{ adoptSpace === 'test' ? '测试空间' : '开发空间' }}</span>
      </a-form-item>
      <a-form-item v-if="adoptSpace === 'test'" label="所属项目">
        <a-select
          v-model:value="adoptProjectId"
          placeholder="不关联任何项目"
          allow-clear
          show-search
          option-filter-prop="label"
          style="width: 100%"
        >
          <a-select-option v-for="p in adoptProjects" :key="p.id" :value="p.id" :label="p.name">
            <span>{{ p.name }}</span>
            <a-tag v-if="!p.webtmux_project_id" color="green" style="margin-left: 6px; font-size: 11px; line-height: 18px">自建</a-tag>
            <a-tag v-else color="default" style="margin-left: 6px; font-size: 11px; line-height: 18px">同步</a-tag>
          </a-select-option>
        </a-select>
      </a-form-item>
      <a-form-item v-else label="文件夹">
        <a-tree-select
          v-model:value="adoptFolderId"
          :tree-data="adoptFolderTree"
          :field-names="{ label: 'name', value: 'id', children: 'children' }"
          placeholder="默认文件夹"
          allow-clear
          tree-default-expand-all
        />
      </a-form-item>
      <a-form-item label="URL前缀">
        <a-input v-model:value="adoptUrlPrefix" placeholder="{{base_url}}" style="font-family: monospace" />
      </a-form-item>
      <p style="color: #8c8c8c; font-size: 12px">
        生成用例的接口路径通常是裸路径(如 <code>/api/v1/xxx</code>),不带变量前缀,直接采纳无法调试。
        这里填的内容会拼接到路径前面,比如填 <code>{<!-- -->{base_url}}</code>,采纳后 URL 就是
        <code>{<!-- -->{base_url}}/api/v1/xxx</code>,留空则不拼接。
      </p>
    </a-modal>

    <!-- 批量注入前置脚本 -->
    <a-modal
      v-model:open="batchInjectVisible"
      title="批量注入前置脚本"
      width="720px"
      ok-text="注入"
      :confirm-loading="batchInjecting"
      @ok="confirmBatchInject"
    >
      <p style="color: #8c8c8c; font-size: 12px; margin-bottom: 8px">
        勾选要注入的用例,下方脚本会整体覆盖写入这些用例的前置脚本(会覆盖用例已有的前置脚本)。
      </p>
      <a-table
        :data-source="currentTask?.cases || []"
        :columns="batchInjectColumns"
        :row-selection="batchInjectRowSelection"
        row-key="id"
        :pagination="false"
        size="small"
        :scroll="{ y: 240, x: 600 }"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'title'">{{ record.title || record.interface_name }}</template>
          <template v-if="column.key === 'endpoint'">{{ record.method }} {{ record.url }}</template>
          <template v-if="column.key === 'hasScript'">
            <a-tag v-if="record.pre_script" color="blue">已有</a-tag>
            <span v-else style="color: #bfbfbf">-</span>
          </template>
        </template>
      </a-table>
      <div style="margin-top: 12px">
        <MonacoEditor v-model="batchInjectScript" language="python" :height="220" />
      </div>
    </a-modal>

    <!-- 编辑弹窗 -->
    <a-modal v-model:open="editVisible" title="编辑生成结果" width="700px" @ok="saveEdit" ok-text="保存">
      <a-form layout="vertical">
        <a-form-item label="Request (JSON)">
          <MonacoEditor :model-value="editRequestJson" language="json" :height="180" @change="(v: string) => editRequestJson = v" />
        </a-form-item>
        <a-form-item label="Assertions (JSON)">
          <MonacoEditor :model-value="editAssertionsJson" language="json" :height="140" @change="(v: string) => editAssertionsJson = v" />
        </a-form-item>
        <a-form-item label="Extractors (JSON)">
          <MonacoEditor :model-value="editExtractorsJson" language="json" :height="120" @change="(v: string) => editExtractorsJson = v" />
        </a-form-item>
        <a-form-item label="前置脚本 (Python,可选)">
          <MonacoEditor :model-value="editPreScript" language="python" :height="140" @change="(v: string) => editPreScript = v" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 调试弹窗:不计入正式执行统计、不占用正式执行配额 -->
    <a-modal v-model:open="debugVisible" title="调试试跑" @ok="runDebug" ok-text="发送请求" :confirm-loading="debugging">
      <a-form layout="vertical">
        <a-form-item label="目标环境 base_url">
          <a-input v-model:value="debugBaseUrl" placeholder="https://test.example.com" />
        </a-form-item>
      </a-form>
      <div v-if="debugResult">
        <a-alert
          v-if="debugResult.error_message"
          type="error"
          :message="debugResult.error_message"
          show-icon
        />
        <template v-else>
          <p>状态码: <a-tag>{{ debugResult.status_code }}</a-tag> 耗时: {{ debugResult.elapsed_ms }}ms</p>
          <pre class="case-json">{{ JSON.stringify(debugResult.response_body, null, 2) }}</pre>
        </template>
      </div>
    </a-modal>
  </div>
</template>

<style lang="less" scoped>
// 外层 .content 是 overflow:hidden 的 flex 容器(MainLayout.vue),这个页面之前完全没设
// 自己的高度/滚动边界,任务多的时候表格自然撑高、超出可视区域的部分(比如分页条)会被
// 外层直接裁掉、既没有滚动条也够不着——跟 ApiProjectManager.vue(.api-asset-page)一样
// 的做法:限定页面高度,内部表格自己用 scroll.y 滚,分页条留在表格自身的滚动区域之外。
.api-generation-records {
  height: calc(100vh - 100px);
  margin: -16px;
  display: flex;
  flex-direction: column;

  .page-header {
    flex-shrink: 0;
    display: flex;
    align-items: center;
    gap: 12px;
    margin-bottom: 24px;

    .header-icon {
      font-size: 28px;
      color: #1890ff;
      background: rgba(24, 144, 255, 0.1);
      padding: 10px;
      border-radius: 10px;
    }

    h2 { margin: 0; font-size: 20px; font-weight: 600; }
    .header-desc { margin: 2px 0 0; color: #8c8c8c; font-size: 13px; }
  }

  .tasks-card {
    flex: 1;
    min-height: 0;

    :deep(.ant-card-body) {
      height: 100%;
      display: flex;
      flex-direction: column;
    }
  }

  .interfaces-hover {
    cursor: help;
    border-bottom: 1px dashed #8c8c8c;
  }

  .cases-toolbar {
    margin-bottom: 12px;
    display: flex;
    justify-content: flex-end;
    gap: 8px;
  }

  .task-progress {
    margin-top: 4px;

    .task-progress-text {
      font-size: 12px;
      color: #8c8c8c;
      white-space: nowrap;
    }
  }

  .case-description {
    color: #595959;
    font-size: 13px;
    margin: 0 0 8px;
  }

  .case-json {
    max-height: 300px;
    overflow: auto;
    background: #141414;
    color: rgba(255, 255, 255, 0.85);
    padding: 12px;
    border-radius: 6px;
    font-size: 12px;
  }
}
</style>
