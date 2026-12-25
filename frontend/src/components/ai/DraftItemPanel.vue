<script setup lang="ts">
/**
 * 统一 AI 草稿核对与编辑卡片（用于草稿箱列表 & Claude 会话内确认弹窗）
 * 参考 ai-work 草稿详情页体验：
 * - 结构化字段逐行展示 + Markdown 渲染缺陷描述（告别原始 JSON）
 * - 区分草稿类型（新建缺陷 / 缺陷流转 / 触发测试计划 / 批量派发 / 项目记忆）提供对应编辑表单
 * - 支持直接增删附件（上传/粘贴图片）、实时修改后「保存修改」或「保存并采纳落库」
 * - 完成后展示落库结果与跳转链接（缺陷详情 / 执行记录 / 批量任务）
 */
import { computed, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import { marked } from 'marked'
import {
  CheckCircleOutlined,
  CloseCircleOutlined,
  DeleteOutlined,
  EditOutlined,
  ExportOutlined,
  PaperClipOutlined,
  SaveOutlined,
  UploadOutlined,
  WarningOutlined,
} from '@ant-design/icons-vue'
import { defaultAiPlatformClient, type AiPlatformClient } from '@/sdk/aiPlatformClient'
import { getDraftTypeMeta } from '@/components/ai/draftSchemas'
import { defectApi, defectConfigApi } from '@/modules/work-items/defects/api/defectApi'
import { isModuleEnabled } from '@/core/moduleRegistry'
import { projectApi, userApi, versionApi } from '@/api'
import { environmentApi } from '@/modules/api-testing/api/apiTestApi'

export interface DraftLookupOptions {
  projects?: any[]
  severities?: any[]
  modules?: any[]
  states?: any[]
  versions?: any[]
  users?: any[]
  environments?: any[]
}

const props = withDefaults(
  defineProps<{
    intent: any
    selectable?: boolean
    checked?: boolean
    highlighted?: boolean
    options?: DraftLookupOptions
    defaultEdit?: boolean
    client?: AiPlatformClient
  }>(),
  {
    selectable: false,
    checked: false,
    highlighted: false,
    defaultEdit: false,
  }
)

const emit = defineEmits<{
  (e: 'update:checked', val: boolean): void
  (e: 'updated', intent: any): void
  (e: 'confirmed', intent: any, result: any): void
  (e: 'cancelled', intent: any): void
}>()

const router = useRouter()
const apiClient = computed(() => props.client || defaultAiPlatformClient)

const editing = ref(false)
const descPreviewMode = ref(false)
const showAdvancedFields = ref(false)
const busy = ref(false)
const uploadingAtt = ref(false)
const loadingMeta = ref(false)
const fileInputRef = ref<HTMLInputElement | null>(null)

// 本地兜底选项（当父组件未传入 options 时按需懒加载）
const localOptions = reactive<Required<DraftLookupOptions>>({
  projects: [],
  severities: [],
  modules: [],
  states: [],
  versions: [],
  users: [],
  environments: [],
})
const metaLoaded = ref(false)

const projectsList = computed(() => (props.options?.projects?.length ? props.options.projects : localOptions.projects))
const severitiesList = computed(() => {
  const src = props.options?.severities?.length ? props.options.severities : localOptions.severities
  if (src.length) return src
  return [{ name: 'P0' }, { name: 'P1' }, { name: 'P2' }, { name: 'P3' }, { name: 'P4' }]
})
const modulesList = computed(() => (props.options?.modules?.length ? props.options.modules : localOptions.modules))
const statesList = computed(() => {
  const src = props.options?.states?.length ? props.options.states : localOptions.states
  if (src.length) return src
  return ['新建', '处理中', '已解决', '已验证', '重新打开', '已关闭'].map((name) => ({ name }))
})
const versionsList = computed(() => (props.options?.versions?.length ? props.options.versions : localOptions.versions))
const usersList = computed(() => (props.options?.users?.length ? props.options.users : localOptions.users))
const environmentsList = computed(() =>
  props.options?.environments?.length ? props.options.environments : localOptions.environments
)

// 合并 action_payload 和 diff_preview 作为权威视图数据
const payload = computed<Record<string, any>>(() => {
  const ap = props.intent?.action_payload && typeof props.intent.action_payload === 'object' ? props.intent.action_payload : {}
  const dp = props.intent?.diff_preview && typeof props.intent.diff_preview === 'object' ? props.intent.diff_preview : {}
  return { ...dp, ...ap }
})

const intentType = computed<string>(() => String(props.intent?.intent_type || ''))
const status = computed<string>(() => String(props.intent?.status || 'pending'))
const isPending = computed(() => status.value === 'pending')
const isExecuted = computed(() => status.value === 'executed')
const isCancelled = computed(() => status.value === 'cancelled')

const draftReg = computed(() => getDraftTypeMeta(intentType.value))
const actionMeta = computed(() => ({
  label: draftReg.value.actionLabel,
  color: draftReg.value.actionColor,
  typeText: draftReg.value.typeText,
}))

const statusBadge = computed(() => {
  if (status.value === 'pending') return { label: '待确认', color: 'orange' }
  if (status.value === 'executed') return { label: draftReg.value.adoptedLabel || '已执行', color: 'green' }
  if (status.value === 'cancelled') return { label: '已跳过', color: 'default' }
  return { label: status.value || '异常', color: 'red' }
})

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

const isDefectProjectInvalid = computed(() => {
  if (intentType.value !== 'create_defect' && intentType.value !== 'propose_scope_memory') return false
  const pid = String(payload.value.project_id || '').trim()
  return !pid || !UUID_RE.test(pid)
})

const resolvedProjectName = computed<string>(() => {
  if (payload.value.project_name) return String(payload.value.project_name)
  const pid = String(payload.value.project_id || '').trim()
  if (!pid) return ''
  const found = projectsList.value.find((p: any) => String(p.id) === pid)
  return found?.name || pid
})

const resolvedModuleName = computed<string>(() => {
  if (payload.value.module_name) return String(payload.value.module_name)
  const mid = String(payload.value.module_id || '').trim()
  if (!mid) return ''
  const found = modulesList.value.find((m: any) => String(m.id) === mid)
  return found?.name || mid
})

const resolvedVersionName = computed<string>(() => {
  if (payload.value.affected_version_name) return String(payload.value.affected_version_name)
  const vid = String(payload.value.affected_version_id || '').trim()
  if (!vid) return ''
  const found = versionsList.value.find((v: any) => String(v.id) === vid)
  return found?.name || vid
})

const resolvedEnvName = computed<string>(() => {
  if (payload.value.env_name) return String(payload.value.env_name)
  const eid = String(payload.value.environment_id || payload.value.env_id || '').trim()
  if (!eid) return '默认环境'
  const found = environmentsList.value.find((e: any) => String(e.id) === eid)
  return found?.name || eid
})

const assigneeNamesDisplay = computed<string>(() => {
  const names = payload.value.assignee_names
  if (Array.isArray(names) && names.length) return names.join('、')
  const ids = payload.value.assignee_ids
  if (Array.isArray(ids) && ids.length && usersList.value.length) {
    return ids
      .map((id: string) => {
        const u = usersList.value.find((x: any) => String(x.id) === String(id))
        return u ? u.full_name || u.username : id
      })
      .join('、')
  }
  return ''
})

const attachments = computed<string[]>(() => {
  const list = editing.value ? form.attachments : payload.value.attachments
  return Array.isArray(list) ? list.filter((x) => typeof x === 'string' && x.trim()) : []
})

const missingHints = computed<string[]>(() => {
  if (!isPending.value || intentType.value !== 'create_defect') return []
  const hints: string[] = []
  if (isDefectProjectInvalid.value) hints.push('所属项目（必填，当前无效，请点击编辑重新选择）')
  if (!String(payload.value.description || '').trim()) hints.push('缺陷描述')
  if (!payload.value.module_id) hints.push('所属模块')
  if (!Array.isArray(payload.value.assignee_ids) || !payload.value.assignee_ids.length) hints.push('责任人')
  return hints
})

const executedResult = computed<Record<string, any>>(() => {
  return props.intent?.executed_result && typeof props.intent.executed_result === 'object'
    ? props.intent.executed_result
    : {}
})

// 表单状态
const form = reactive<Record<string, any>>({
  project_id: undefined,
  title: '',
  severity: 'P2',
  module_id: undefined,
  affected_version_id: undefined,
  assignee_ids: [] as string[],
  due_date: '',
  description: '',
  root_cause: '',
  fix_suggestion: '',
  attachments: [] as string[],
  // transition_defect
  target_status: '',
  comment: '',
  // trigger_test_plan
  environment_id: undefined,
  // dispatch_claude_batch
  strategy: 'merged',
  extra_prompt: '',
  // propose_scope_memory
  category: 'convention',
  content: '',
})

const filteredVersions = computed(() => {
  const list = versionsList.value
  if (!form.project_id) return list
  const matched = list.filter((v: any) => !v.project_id || String(v.project_id) === String(form.project_id))
  return matched.length ? matched : list
})

function syncFormFromIntent() {
  const p = payload.value
  form.project_id = UUID_RE.test(String(p.project_id || '')) ? String(p.project_id) : undefined
  form.title = String(p.title || '')
  form.severity = String(p.severity || 'P2')
  form.module_id = p.module_id ? String(p.module_id) : undefined
  form.affected_version_id = p.affected_version_id ? String(p.affected_version_id) : undefined
  form.assignee_ids = Array.isArray(p.assignee_ids) ? [...p.assignee_ids] : []
  form.due_date = p.due_date ? String(p.due_date) : ''
  form.description = String(p.description || '')
  form.root_cause = String(p.root_cause || '')
  form.fix_suggestion = String(p.fix_suggestion || '')
  form.attachments = Array.isArray(p.attachments) ? [...p.attachments] : []
  form.target_status = String(p.target_status || p.new_status || '')
  form.comment = String(p.comment || '')
  form.environment_id = p.environment_id || p.env_id ? String(p.environment_id || p.env_id) : undefined
  form.strategy = String(p.strategy || 'merged')
  form.extra_prompt = String(p.extra_prompt || '')
  form.category = String(p.category || 'convention')
  form.content = String(p.content || '')
  showAdvancedFields.value = Boolean(form.root_cause || form.fix_suggestion || form.due_date)
}

function renderMd(src?: string | null): string {
  const text = String(src || '').trim()
  if (!text) return ''
  try {
    return String(marked.parse(text, { breaks: true }))
  } catch {
    return text.replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/\n/g, '<br/>')
  }
}

function formatRelativeTime(iso?: string | null): string {
  if (!iso) return ''
  const ts = new Date(iso).getTime()
  if (Number.isNaN(ts)) return iso.slice(0, 16).replace('T', ' ')
  const diffSec = Math.floor((Date.now() - ts) / 1000)
  if (diffSec < 60) return '刚刚'
  if (diffSec < 3600) return `${Math.floor(diffSec / 60)} 分钟前`
  if (diffSec < 86400) return `${Math.floor(diffSec / 3600)} 小时前`
  return iso.slice(0, 16).replace('T', ' ')
}

function isImageUrl(url: string): boolean {
  return /\.(png|jpe?g|gif|webp|bmp)$/i.test(url.split('?')[0] || '')
}

function attachmentName(url: string): string {
  const clean = url.split('?')[0] || url
  const idx = clean.lastIndexOf('/')
  return idx >= 0 ? clean.slice(idx + 1) : clean
}

function extractErr(e: any, fallback: string): string {
  return e?.response?.data?.detail || e?.response?.data?.message || e?.message || fallback
}

async function ensureLookupOptions() {
  if (metaLoaded.value) return
  // 若父组件已传齐主要选项则直接复用
  if (props.options?.projects?.length) {
    metaLoaded.value = true
    return
  }
  loadingMeta.value = true
  try {
    const workItemsOn = isModuleEnabled('work_items')
    const apiTestingOn = isModuleEnabled('api_testing')
    const [projs, sevs, mods, sts, vers, users, envs] = await Promise.allSettled([
      projectApi.list({ limit: 200 }),
      workItemsOn ? defectConfigApi.getSeverities() : Promise.resolve([]),
      workItemsOn ? defectConfigApi.getModules() : Promise.resolve([]),
      workItemsOn ? defectConfigApi.getStates() : Promise.resolve([]),
      versionApi.list({ limit: 200 }),
      userApi.list(),
      apiTestingOn ? environmentApi.list({ limit: 200 }) : Promise.resolve([]),
    ])
    const toArr = (r: PromiseSettledResult<any>) => {
      if (r.status !== 'fulfilled') return []
      const v = r.value
      if (Array.isArray(v)) return v
      if (Array.isArray(v?.items)) return v.items
      if (Array.isArray(v?.data)) return v.data
      return []
    }
    localOptions.projects = toArr(projs)
    localOptions.severities = toArr(sevs)
    localOptions.modules = toArr(mods)
    localOptions.states = toArr(sts)
    localOptions.versions = toArr(vers)
    localOptions.users = toArr(users)
    localOptions.environments = toArr(envs)
    metaLoaded.value = true
  } finally {
    loadingMeta.value = false
  }
}

async function enterEdit() {
  syncFormFromIntent()
  editing.value = true
  descPreviewMode.value = false
  await ensureLookupOptions()
}

function cancelEdit() {
  editing.value = false
  syncFormFromIntent()
}

function buildUpdatePayload(): Record<string, any> {
  if (intentType.value === 'create_defect') {
    return {
      project_id: form.project_id || '',
      title: form.title,
      severity: form.severity,
      module_id: form.module_id || null,
      affected_version_id: form.affected_version_id || null,
      assignee_ids: form.assignee_ids || [],
      due_date: form.due_date || null,
      description: form.description,
      root_cause: form.root_cause || null,
      fix_suggestion: form.fix_suggestion || null,
      attachments: form.attachments || [],
    }
  }
  if (intentType.value === 'transition_defect') {
    return {
      target_status: form.target_status,
      comment: form.comment,
    }
  }
  if (intentType.value === 'trigger_test_plan') {
    return {
      environment_id: form.environment_id || null,
    }
  }
  if (intentType.value === 'dispatch_claude_batch') {
    return {
      strategy: form.strategy,
      extra_prompt: form.extra_prompt,
    }
  }
  if (intentType.value === 'propose_scope_memory') {
    return {
      project_id: form.project_id || '',
      category: form.category,
      title: form.title,
      content: form.content,
    }
  }
  return {}
}

async function saveEdit(andConfirm = false) {
  if (busy.value) return
  if (intentType.value === 'create_defect') {
    if (!form.project_id) {
      message.warning('请先选择所属项目')
      return
    }
    if (!String(form.title || '').trim()) {
      message.warning('缺陷标题不能为空')
      return
    }
  }
  busy.value = true
  try {
    const updated: any = await apiClient.value.updateIntent(props.intent.id, buildUpdatePayload())
    editing.value = false
    emit('updated', updated)
    if (!andConfirm) {
      message.success('草稿修改已保存')
      return
    }
    const res: any = await apiClient.value.confirmIntent(props.intent.id)
    message.success(intentType.value === 'create_defect' ? '已保存并创建缺陷落库' : '已保存并采纳执行')
    const executedIntent = { ...updated, status: 'executed', executed_result: res?.result || {} }
    apiClient.value.notifyDraftExecuted({ intent: executedIntent, result: res?.result })
    emit('confirmed', executedIntent, res?.result)
  } catch (e: any) {
    message.error(extractErr(e, andConfirm ? '保存并采纳失败' : '保存草稿失败'))
  } finally {
    busy.value = false
  }
}

async function handleConfirm() {
  if (busy.value) return
  if (isDefectProjectInvalid.value) {
    message.warning('该草稿的所属项目无效，请先点击「编辑」选择真实项目后再采纳')
    await enterEdit()
    return
  }
  busy.value = true
  try {
    const res: any = await apiClient.value.confirmIntent(props.intent.id)
    message.success(intentType.value === 'create_defect' ? '缺陷已采纳并创建落库' : '草稿已采纳并执行')
    const executedIntent = { ...props.intent, status: 'executed', executed_result: res?.result || {} }
    apiClient.value.notifyDraftExecuted({ intent: executedIntent, result: res?.result })
    emit('confirmed', executedIntent, res?.result)
  } catch (e: any) {
    message.error(extractErr(e, '采纳落库失败'))
  } finally {
    busy.value = false
  }
}

async function handleSkip() {
  if (busy.value) return
  busy.value = true
  try {
    await apiClient.value.cancelIntent(props.intent.id)
    message.success('已跳过该草稿')
    emit('cancelled', { ...props.intent, status: 'cancelled' })
  } catch (e: any) {
    message.error(extractErr(e, '跳过草稿失败'))
  } finally {
    busy.value = false
  }
}

function triggerFilePick() {
  fileInputRef.value?.click()
}

async function uploadFiles(files: FileList | File[]) {
  const list = Array.from(files)
  if (!list.length) return
  if (!isModuleEnabled('work_items')) {
    message.warning('缺陷模块未启用，暂不支持附件上传')
    return
  }
  uploadingAtt.value = true
  try {
    const added: string[] = []
    for (const f of list) {
      const res = await defectApi.uploadAttachment(f)
      if (res?.url) added.push(res.url)
    }
    if (!added.length) return
    if (editing.value) {
      form.attachments = [...form.attachments, ...added]
      message.success(`已添加 ${added.length} 个附件（保存后生效）`)
    } else {
      // 查看态直接追加附件并持久化到草稿
      const next = [...attachments.value, ...added]
      const updated: any = await apiClient.value.updateIntent(props.intent.id, { attachments: next })
      emit('updated', updated)
      message.success(`已上传并关联 ${added.length} 个附件`)
    }
  } catch (e: any) {
    message.error(extractErr(e, '上传附件失败'))
  } finally {
    uploadingAtt.value = false
    if (fileInputRef.value) fileInputRef.value.value = ''
  }
}

function onFileChange(e: Event) {
  const input = e.target as HTMLInputElement
  if (input?.files?.length) void uploadFiles(input.files)
}

function onPasteAttachments(e: ClipboardEvent) {
  if (!isPending.value || intentType.value !== 'create_defect') return
  const items = e.clipboardData?.files
  if (items?.length) {
    e.preventDefault()
    void uploadFiles(items)
  }
}

async function removeAttachment(url: string) {
  if (editing.value) {
    form.attachments = form.attachments.filter((u: string) => u !== url)
    return
  }
  busy.value = true
  try {
    const next = attachments.value.filter((u) => u !== url)
    const updated: any = await apiClient.value.updateIntent(props.intent.id, { attachments: next })
    emit('updated', updated)
    message.success('已移除附件')
  } catch (e: any) {
    message.error(extractErr(e, '移除附件失败'))
  } finally {
    busy.value = false
  }
}

function goDefectDetail(defectId?: string) {
  const id = defectId || executedResult.value.defect_id || payload.value.defect_id
  if (!id) return
  void router.push(`/defects/${id}`)
}

function goExecutions() {
  void router.push('/api-test/executions')
}

function goBatchTasks() {
  void router.push('/ai/batch')
}

watch(
  () => props.intent,
  () => {
    if (!editing.value) syncFormFromIntent()
  },
  { immediate: true, deep: true }
)

if (props.defaultEdit && isPending.value) {
  void enterEdit()
}
</script>

<template>
  <div
    class="draft-item-panel"
    :class="{
      'is-highlighted': highlighted,
      'is-executed': isExecuted,
      'is-cancelled': isCancelled,
      'is-editing': editing,
    }"
    @paste="onPasteAttachments"
  >
    <!-- 顶部标题行 -->
    <div class="panel-header">
      <div class="header-left">
        <a-checkbox
          v-if="selectable"
          :checked="checked"
          :disabled="!isPending || busy"
          @update:checked="(v: boolean) => emit('update:checked', v)"
        />
        <a-tag :color="actionMeta.color" class="action-tag">{{ actionMeta.label }}</a-tag>
        <span class="panel-title">{{ payload.title || intent.title || '待确认草稿' }}</span>
        <a-tag :color="statusBadge.color">{{ statusBadge.label }}</a-tag>
      </div>

      <div class="header-right">
        <span class="meta-text">
          <template v-if="intent.creator_name">发起人：{{ intent.creator_name }} · </template>
          {{ formatRelativeTime(intent.created_at) }}
        </span>

        <template v-if="isPending && !editing">
          <a-button size="small" :disabled="busy" @click="enterEdit">
            <EditOutlined /> 编辑
          </a-button>
          <a-popconfirm
            title="确定跳过该草稿？跳过后不会落库。"
            ok-text="确认跳过"
            cancel-text="取消"
            @confirm="handleSkip"
          >
            <a-button size="small" :loading="busy">
              <CloseCircleOutlined /> 跳过
            </a-button>
          </a-popconfirm>
          <a-button size="small" type="primary" class="btn-adopt" :loading="busy" @click="handleConfirm">
            <CheckCircleOutlined /> 采纳落库
          </a-button>
        </template>

        <template v-else-if="isExecuted">
          <a-button
            v-if="executedResult.defect_id"
            size="small"
            type="primary"
            ghost
            @click="goDefectDetail()"
          >
            查看缺陷 <ExportOutlined />
          </a-button>
          <a-button
            v-else-if="executedResult.execution_id"
            size="small"
            type="primary"
            ghost
            @click="goExecutions"
          >
            查看执行记录 <ExportOutlined />
          </a-button>
          <a-button
            v-else-if="executedResult.batch_task_id"
            size="small"
            type="primary"
            ghost
            @click="goBatchTasks"
          >
            查看批量任务 <ExportOutlined />
          </a-button>
        </template>
      </div>
    </div>

    <!-- ===== 查看态：结构化字段键值对（参考 ai-work） ===== -->
    <div v-if="!editing" class="kv-body">
      <div class="kv-row">
        <span class="kv-label">类型</span>
        <span class="kv-val muted-code">{{ actionMeta.typeText }}</span>
      </div>

      <!-- 1. 新建缺陷 -->
      <template v-if="intentType === 'create_defect'">
        <div class="kv-row">
          <span class="kv-label">标题</span>
          <span class="kv-val strong">{{ payload.title || '-' }}</span>
        </div>
        <div class="kv-row">
          <span class="kv-label">严重程度</span>
          <span class="kv-val">
            <a-tag :color="payload.severity === 'P0' || payload.severity === 'P1' ? 'red' : payload.severity === 'P2' ? 'orange' : 'blue'">
              {{ payload.severity || 'P2' }}
            </a-tag>
          </span>
        </div>
        <div class="kv-row">
          <span class="kv-label">所属项目</span>
          <span class="kv-val">
            <template v-if="isDefectProjectInvalid">
              <a-tag color="red"><WarningOutlined /> 项目无效（{{ payload.project_id || '未填写' }}），请点「编辑」重新选择</a-tag>
            </template>
            <template v-else>{{ resolvedProjectName }}</template>
          </span>
        </div>
        <div v-if="resolvedModuleName" class="kv-row">
          <span class="kv-label">所属模块</span>
          <span class="kv-val">{{ resolvedModuleName }}</span>
        </div>
        <div v-if="resolvedVersionName" class="kv-row">
          <span class="kv-label">影响版本</span>
          <span class="kv-val">{{ resolvedVersionName }}</span>
        </div>
        <div v-if="assigneeNamesDisplay" class="kv-row">
          <span class="kv-label">责任人</span>
          <span class="kv-val">{{ assigneeNamesDisplay }}</span>
        </div>
        <div v-if="payload.due_date" class="kv-row">
          <span class="kv-label">截止时间</span>
          <span class="kv-val">{{ payload.due_date }}</span>
        </div>

        <div class="kv-row kv-row-block">
          <span class="kv-label">描述</span>
          <div class="kv-md-box">
            <div
              v-if="payload.description"
              class="md-render"
              v-html="renderMd(payload.description)"
            />
            <span v-else class="muted-empty">（暂无描述，点击右上角「编辑」可补充复现步骤与现场证据）</span>
          </div>
        </div>

        <div v-if="payload.root_cause" class="kv-row">
          <span class="kv-label">问题原因</span>
          <span class="kv-val pre-wrap">{{ payload.root_cause }}</span>
        </div>
        <div v-if="payload.fix_suggestion" class="kv-row">
          <span class="kv-label">修复建议</span>
          <span class="kv-val pre-wrap">{{ payload.fix_suggestion }}</span>
        </div>

        <!-- 附件区域 -->
        <div class="kv-row kv-row-block">
          <span class="kv-label">附件</span>
          <div class="att-section">
            <div class="att-list">
              <div v-for="url in attachments" :key="url" class="att-chip">
                <a :href="url" target="_blank" rel="noopener noreferrer" class="att-link">
                  <img v-if="isImageUrl(url)" :src="url" :alt="attachmentName(url)" class="att-thumb" />
                  <PaperClipOutlined v-else />
                  <span class="att-name">{{ attachmentName(url) }}</span>
                </a>
                <a-popconfirm v-if="isPending" title="移除该附件？" @confirm="removeAttachment(url)">
                  <a-button type="text" danger size="small" class="att-del-btn"><DeleteOutlined /></a-button>
                </a-popconfirm>
              </div>
              <a-button
                v-if="isPending"
                size="small"
                type="dashed"
                :loading="uploadingAtt"
                @click="triggerFilePick"
              >
                <UploadOutlined /> 添加附件
              </a-button>
              <span v-else-if="!attachments.length" class="muted-empty">无附件</span>
            </div>
            <div v-if="isPending" class="att-tip">支持点击上传或直接 Ctrl/Cmd+V 粘贴截图</div>
          </div>
        </div>

        <div v-if="missingHints.length" class="missing-hint">
          <WarningOutlined /> 建议核对/补充：{{ missingHints.join('、') }}
        </div>
      </template>

      <!-- 2. 缺陷状态流转 -->
      <template v-else-if="intentType === 'transition_defect'">
        <div class="kv-row">
          <span class="kv-label">缺陷编号</span>
          <span class="kv-val">
            <a class="inline-link" @click="goDefectDetail(payload.defect_id)">
              {{ payload.defect_num || payload.defect_id }}
            </a>
          </span>
        </div>
        <div class="kv-row">
          <span class="kv-label">状态变更</span>
          <span class="kv-val">
            <a-tag>{{ payload.old_status || '-' }}</a-tag>
            <span style="margin: 0 6px; color: #8b949e">→</span>
            <a-tag color="processing">{{ payload.target_status || payload.new_status || '-' }}</a-tag>
          </span>
        </div>
        <div class="kv-row kv-row-block">
          <span class="kv-label">流转备注</span>
          <div class="kv-md-box">
            <div v-if="payload.comment" class="md-render" v-html="renderMd(payload.comment)" />
            <span v-else class="muted-empty">（无备注）</span>
          </div>
        </div>
      </template>

      <!-- 3. 触发测试计划 -->
      <template v-else-if="intentType === 'trigger_test_plan'">
        <div class="kv-row">
          <span class="kv-label">测试计划</span>
          <span class="kv-val strong">{{ payload.plan_name || payload.plan_id }}</span>
        </div>
        <div class="kv-row">
          <span class="kv-label">目标环境</span>
          <span class="kv-val">{{ resolvedEnvName }}</span>
        </div>
      </template>

      <!-- 4. 批量派发 Claude -->
      <template v-else-if="intentType === 'dispatch_claude_batch'">
        <div class="kv-row">
          <span class="kv-label">目标类型</span>
          <span class="kv-val">{{ payload.entity_type || 'defect' }}（共 {{ (payload.entity_ids || []).length || payload.count || 0 }} 条）</span>
        </div>
        <div class="kv-row">
          <span class="kv-label">执行策略</span>
          <span class="kv-val">
            <a-tag color="geekblue">{{ payload.strategy === 'per_item' ? '逐条独立会话' : '合并单会话' }}</a-tag>
          </span>
        </div>
        <div v-if="payload.extra_prompt" class="kv-row kv-row-block">
          <span class="kv-label">附加指令</span>
          <div class="kv-md-box">
            <div class="md-render" v-html="renderMd(payload.extra_prompt)" />
          </div>
        </div>
      </template>

      <!-- 5. 项目长期记忆 -->
      <template v-else-if="intentType === 'propose_scope_memory'">
        <div class="kv-row">
          <span class="kv-label">所属项目</span>
          <span class="kv-val">{{ resolvedProjectName }}</span>
        </div>
        <div class="kv-row">
          <span class="kv-label">分类</span>
          <span class="kv-val"><a-tag color="gold">{{ payload.category || 'convention' }}</a-tag></span>
        </div>
        <div class="kv-row">
          <span class="kv-label">标题</span>
          <span class="kv-val strong">{{ payload.title || '-' }}</span>
        </div>
        <div class="kv-row kv-row-block">
          <span class="kv-label">记忆内容</span>
          <div class="kv-md-box">
            <div class="md-render" v-html="renderMd(payload.content)" />
          </div>
        </div>
      </template>

      <!-- 兜底/自定义扩展查看组件 -->
      <component
        :is="draftReg.viewBodyComponent"
        v-else-if="draftReg.viewBodyComponent"
        :intent="intent"
        :payload="payload"
      />
      <template v-else>
        <pre class="fallback-json">{{ JSON.stringify(payload, null, 2) }}</pre>
      </template>

      <!-- 已落库结果栏（对标 ai-work 底部「已导入工作项」行） -->
      <div v-if="isExecuted" class="result-footer">
        <CheckCircleOutlined style="color: #52c41a" />
        <template v-if="executedResult.defect_id">
          <span>已导入缺陷：</span>
          <a class="inline-link" @click="goDefectDetail()">
            {{ executedResult.title || payload.title }} ({{ executedResult.defect_num || executedResult.defect_id }})
          </a>
        </template>
        <template v-else-if="executedResult.execution_id">
          <span>已启动测试计划执行：</span>
          <a class="inline-link" @click="goExecutions">
            {{ executedResult.plan_name || payload.plan_name }} · 执行 ID {{ String(executedResult.execution_id).slice(0, 8) }}
          </a>
        </template>
        <template v-else-if="executedResult.batch_task_id">
          <span>已创建批量任务：</span>
          <a class="inline-link" @click="goBatchTasks">查看批量执行进度</a>
        </template>
        <template v-else-if="executedResult.memory_id">
          <span>已写入项目长期记忆（{{ executedResult.title || payload.title }}）</span>
        </template>
        <template v-else>
          <span>已确认并执行完成</span>
        </template>
      </div>
    </div>

    <!-- ===== 编辑态：按草稿类型差异化表单 ===== -->
    <a-spin v-else :spinning="loadingMeta">
      <div class="edit-form-body">
        <!-- 1. 编辑新建缺陷 -->
        <template v-if="intentType === 'create_defect'">
          <div class="form-row">
            <div class="form-col grow">
              <label class="form-label required">缺陷标题</label>
              <a-input v-model:value="form.title" placeholder="请输入准确的缺陷标题" />
            </div>
          </div>

          <div class="form-row grid-3">
            <div class="form-col">
              <label class="form-label required">所属项目</label>
              <a-select
                v-model:value="form.project_id"
                show-search
                option-filter-prop="label"
                placeholder="请选择所属项目"
                :options="projectsList.map((p: any) => ({ value: String(p.id), label: p.name }))"
              />
            </div>
            <div class="form-col">
              <label class="form-label">严重程度</label>
              <a-select
                v-model:value="form.severity"
                :options="severitiesList.map((s: any) => ({ value: s.name, label: s.name }))"
              />
            </div>
            <div class="form-col">
              <label class="form-label">所属模块</label>
              <a-select
                v-model:value="form.module_id"
                allow-clear
                show-search
                option-filter-prop="label"
                placeholder="可选模块"
                :options="modulesList.map((m: any) => ({ value: String(m.id), label: m.name }))"
              />
            </div>
          </div>

          <div class="form-row grid-3">
            <div class="form-col">
              <label class="form-label">影响版本</label>
              <a-select
                v-model:value="form.affected_version_id"
                allow-clear
                show-search
                option-filter-prop="label"
                placeholder="可选影响版本"
                :options="filteredVersions.map((v: any) => ({ value: String(v.id), label: v.name }))"
              />
            </div>
            <div class="form-col">
              <label class="form-label">责任人</label>
              <a-select
                v-model:value="form.assignee_ids"
                mode="multiple"
                allow-clear
                show-search
                option-filter-prop="label"
                placeholder="选择处理责任人"
                :options="usersList.map((u: any) => ({ value: String(u.id), label: u.full_name ? `${u.full_name} (${u.username})` : u.username }))"
              />
            </div>
            <div class="form-col">
              <label class="form-label">截止时间（可选）</label>
              <a-input v-model:value="form.due_date" placeholder="例如 2026-12-30 18:00" />
            </div>
          </div>

          <div class="form-row">
            <div class="form-col grow">
              <div class="label-between">
                <label class="form-label">缺陷描述（支持 Markdown）</label>
                <a-segmented
                  v-model:value="descPreviewMode"
                  size="small"
                  :options="[
                    { label: '编辑', value: false },
                    { label: '预览', value: true },
                  ]"
                />
              </div>
              <a-textarea
                v-if="!descPreviewMode"
                v-model:value="form.description"
                :auto-size="{ minRows: 5, maxRows: 16 }"
                placeholder="建议包含：环境信息、前置条件、复现步骤、预期结果、实际结果"
              />
              <div v-else class="kv-md-box">
                <div class="md-render" v-html="renderMd(form.description) || '（无内容）'" />
              </div>
            </div>
          </div>

          <div class="form-row">
            <a-button type="link" size="small" style="padding: 0" @click="showAdvancedFields = !showAdvancedFields">
              {{ showAdvancedFields ? '▾ 收起分析字段（问题原因 / 修复建议）' : '▸ 展开分析字段（问题原因 / 修复建议）' }}
            </a-button>
          </div>
          <div v-if="showAdvancedFields" class="form-row grid-2">
            <div class="form-col">
              <label class="form-label">问题原因</label>
              <a-textarea v-model:value="form.root_cause" :rows="2" placeholder="可选：根因分析" />
            </div>
            <div class="form-col">
              <label class="form-label">修复与测试建议</label>
              <a-textarea v-model:value="form.fix_suggestion" :rows="2" placeholder="可选：修复方法及回归建议" />
            </div>
          </div>

          <!-- 编辑态附件管理 -->
          <div class="form-row">
            <div class="form-col grow">
              <label class="form-label">附件清单（{{ form.attachments.length }}）</label>
              <div class="att-list">
                <div v-for="url in form.attachments" :key="url" class="att-chip">
                  <a :href="url" target="_blank" rel="noopener noreferrer" class="att-link">
                    <img v-if="isImageUrl(url)" :src="url" :alt="attachmentName(url)" class="att-thumb" />
                    <PaperClipOutlined v-else />
                    <span class="att-name">{{ attachmentName(url) }}</span>
                  </a>
                  <a-button type="text" danger size="small" class="att-del-btn" @click="removeAttachment(url)">
                    <DeleteOutlined />
                  </a-button>
                </div>
                <a-button size="small" type="dashed" :loading="uploadingAtt" @click="triggerFilePick">
                  <UploadOutlined /> 上传/追加附件
                </a-button>
              </div>
            </div>
          </div>
        </template>

        <!-- 2. 编辑缺陷状态流转 -->
        <template v-else-if="intentType === 'transition_defect'">
          <div class="form-row grid-2">
            <div class="form-col">
              <label class="form-label required">目标状态</label>
              <a-select
                v-model:value="form.target_status"
                show-search
                :options="statesList.map((s: any) => ({ value: s.name, label: s.name }))"
              />
            </div>
          </div>
          <div class="form-row">
            <div class="form-col grow">
              <label class="form-label">流转备注</label>
              <a-textarea v-model:value="form.comment" :rows="3" placeholder="可选：补充流转说明，将同时记录到缺陷历史和评论" />
            </div>
          </div>
        </template>

        <!-- 3. 编辑触发测试计划 -->
        <template v-else-if="intentType === 'trigger_test_plan'">
          <div class="form-row grid-2">
            <div class="form-col">
              <label class="form-label">目标执行环境（留空则使用计划默认环境）</label>
              <a-select
                v-model:value="form.environment_id"
                allow-clear
                show-search
                option-filter-prop="label"
                placeholder="选择执行环境"
                :options="environmentsList.map((e: any) => ({ value: String(e.id), label: e.name }))"
              />
            </div>
          </div>
        </template>

        <!-- 4. 编辑批量派发 Claude -->
        <template v-else-if="intentType === 'dispatch_claude_batch'">
          <div class="form-row">
            <div class="form-col">
              <label class="form-label">执行策略</label>
              <a-radio-group v-model:value="form.strategy">
                <a-radio value="merged">合并单会话依次处理</a-radio>
                <a-radio value="per_item">逐条创建独立会话并行</a-radio>
              </a-radio-group>
            </div>
          </div>
          <div class="form-row">
            <div class="form-col grow">
              <label class="form-label">附加提示词指令</label>
              <a-textarea v-model:value="form.extra_prompt" :rows="3" placeholder="补充给 Claude 的具体排查或修复要求" />
            </div>
          </div>
        </template>

        <!-- 5. 编辑项目长期记忆 -->
        <template v-else-if="intentType === 'propose_scope_memory'">
          <div class="form-row grid-2">
            <div class="form-col">
              <label class="form-label required">所属项目</label>
              <a-select
                v-model:value="form.project_id"
                show-search
                option-filter-prop="label"
                :options="projectsList.map((p: any) => ({ value: String(p.id), label: p.name }))"
              />
            </div>
            <div class="form-col">
              <label class="form-label">分类</label>
              <a-select
                v-model:value="form.category"
                :options="[
                  { value: 'convention', label: '团队规范 (convention)' },
                  { value: 'architecture', label: '架构约定 (architecture)' },
                  { value: 'pitfall', label: '避坑经验 (pitfall)' },
                  { value: 'business', label: '业务口径 (business)' },
                ]"
              />
            </div>
          </div>
          <div class="form-row">
            <div class="form-col grow">
              <label class="form-label required">标题</label>
              <a-input v-model:value="form.title" />
            </div>
          </div>
          <div class="form-row">
            <div class="form-col grow">
              <label class="form-label required">记忆内容</label>
              <a-textarea v-model:value="form.content" :rows="4" />
            </div>
          </div>
        </template>

        <!-- 6. 自定义扩展业务域表单子组件（如未来 Wiki / 需求 / 项目计划） -->
        <component
          :is="draftReg.editFormComponent"
          v-else-if="draftReg.editFormComponent"
          :intent="intent"
          :form="form"
          :options="options"
        />

        <div class="edit-footer">
          <a-button size="small" :disabled="busy" @click="cancelEdit">取消</a-button>
          <a-button size="small" :loading="busy" @click="saveEdit(false)">
            <SaveOutlined /> 仅保存修改
          </a-button>
          <a-button size="small" type="primary" class="btn-adopt" :loading="busy" @click="saveEdit(true)">
            <CheckCircleOutlined /> 保存并采纳落库
          </a-button>
        </div>
      </div>
    </a-spin>

    <input ref="fileInputRef" type="file" multiple style="display: none" @change="onFileChange" />
  </div>
</template>

<style scoped>
.draft-item-panel {
  border: 1px solid #30363d;
  border-radius: 10px;
  background: #161b22;
  padding: 14px 16px;
  transition: border-color 0.2s, box-shadow 0.2s;
}

.draft-item-panel.is-highlighted {
  border-color: #2ea08f;
  box-shadow: 0 0 0 2px rgba(46, 160, 143, 0.28);
}

.draft-item-panel.is-executed {
  border-color: rgba(82, 196, 26, 0.38);
}

.draft-item-panel.is-cancelled {
  opacity: 0.72;
}

.draft-item-panel.is-editing {
  border-color: #58a6ff;
}

.panel-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding-bottom: 10px;
  border-bottom: 1px solid rgba(48, 54, 61, 0.8);
}

.header-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex: 1;
  flex-wrap: wrap;
}

.action-tag {
  margin-right: 0;
  font-weight: 600;
}

.panel-title {
  font-size: 14.5px;
  font-weight: 600;
  color: #e6edf3;
  word-break: break-word;
}

.header-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
  flex-wrap: wrap;
}

.meta-text {
  font-size: 12px;
  color: #8b949e;
  margin-right: 4px;
}

.btn-adopt {
  background: #2ea08f;
  border-color: #2ea08f;
}

.btn-adopt:hover {
  background: #36b5a2;
  border-color: #36b5a2;
}

.kv-body {
  margin-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.kv-row {
  display: grid;
  grid-template-columns: 78px 1fr;
  gap: 10px;
  align-items: baseline;
  font-size: 13px;
}

.kv-row-block {
  align-items: start;
}

.kv-label {
  color: #8b949e;
  font-size: 12.5px;
  user-select: none;
}

.kv-val {
  color: #e6edf3;
  word-break: break-word;
}

.kv-val.strong {
  font-weight: 600;
}

.kv-val.muted-code {
  color: #c9d1d9;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12.5px;
}

.kv-val.pre-wrap {
  white-space: pre-wrap;
}

.kv-md-box {
  background: #0d1117;
  border: 1px solid #262c36;
  border-radius: 8px;
  padding: 10px 14px;
  max-height: 360px;
  overflow-y: auto;
}

.md-render {
  color: #d0d7de;
  font-size: 13px;
  line-height: 1.65;
  word-break: break-word;
}

.md-render :deep(h1),
.md-render :deep(h2),
.md-render :deep(h3),
.md-render :deep(h4) {
  color: #f0f6fc;
  margin: 10px 0 6px;
  font-weight: 600;
}

.md-render :deep(h1) { font-size: 16px; }
.md-render :deep(h2) { font-size: 14.5px; }
.md-render :deep(h3) { font-size: 13.5px; }

.md-render :deep(p) {
  margin: 0 0 8px;
}

.md-render :deep(p:last-child) {
  margin-bottom: 0;
}

.md-render :deep(ul),
.md-render :deep(ol) {
  margin: 4px 0 8px;
  padding-left: 20px;
}

.md-render :deep(code) {
  background: rgba(110, 118, 129, 0.28);
  padding: 1px 5px;
  border-radius: 4px;
  font-size: 12px;
}

.md-render :deep(pre) {
  background: #161b22;
  padding: 8px 10px;
  border-radius: 6px;
  overflow-x: auto;
}

.md-render :deep(a) {
  color: #58a6ff;
}

.muted-empty {
  color: #8b949e;
  font-size: 12.5px;
}

.att-section {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.att-list {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.att-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 8px;
  border-radius: 6px;
  background: #0d1117;
  border: 1px solid #30363d;
}

.att-link {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: #58a6ff;
  text-decoration: none;
  font-size: 12.5px;
}

.att-thumb {
  width: 34px;
  height: 34px;
  object-fit: cover;
  border-radius: 4px;
}

.att-name {
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.att-del-btn {
  padding: 0 4px;
  height: 20px;
}

.att-tip {
  font-size: 11.5px;
  color: #8b949e;
}

.missing-hint {
  margin-top: 4px;
  padding: 6px 10px;
  border-radius: 6px;
  background: rgba(240, 173, 78, 0.1);
  border: 1px solid rgba(240, 173, 78, 0.3);
  color: #f0ad4e;
  font-size: 12px;
  display: flex;
  align-items: center;
  gap: 6px;
}

.result-footer {
  margin-top: 6px;
  padding: 8px 12px;
  border-radius: 6px;
  background: rgba(82, 196, 26, 0.08);
  border: 1px solid rgba(82, 196, 26, 0.28);
  color: #c9d1d9;
  font-size: 12.5px;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.inline-link {
  color: #58a6ff;
  cursor: pointer;
  text-decoration: underline;
}

.fallback-json {
  margin: 0;
  padding: 10px;
  border-radius: 6px;
  background: #0d1117;
  color: #c9d1d9;
  font-size: 12px;
  overflow: auto;
}

/* 编辑表单 */
.edit-form-body {
  margin-top: 14px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.form-row {
  display: flex;
  gap: 12px;
}

.form-row.grid-3 {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.form-row.grid-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.form-col {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
}

.form-col.grow {
  flex: 1;
}

.form-label {
  font-size: 12px;
  color: #8b949e;
}

.form-label.required::after {
  content: ' *';
  color: #ff4d4f;
}

.label-between {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.edit-footer {
  display: flex;
  justify-content: flex-end;
  align-items: center;
  gap: 8px;
  padding-top: 10px;
  border-top: 1px solid rgba(48, 54, 61, 0.8);
}

@media (max-width: 768px) {
  .form-row.grid-3,
  .form-row.grid-2 {
    grid-template-columns: 1fr;
  }
}
</style>
