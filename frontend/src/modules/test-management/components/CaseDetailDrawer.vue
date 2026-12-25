<script setup lang="ts">
/**
 * 测试用例分屏详情抽屉（Master-Detail 58% 宽）
 *
 * 特性（v2.6）：
 * - 列表点开即秒显 initialRow，同时异步加载详情 + 执行历史 + 关联工作项（严格 requestSeq 防 J/K 串单）
 * - 单列融合状态徽标（已生效 / 待评审 / 已驳回 / 已废弃）+ 驳回原因横幅 + 来源缺陷一键直达
 * - 结构化测试步骤（steps_json）表格式查看与行内增删改/上移下移，兼容旧富文本安全清洗渲染
 * - 右侧双 Tab「属性（行内即改即存）| AI 助手（v-if 懒挂载，entity-type="test_case"）」
 * - 顶部快速「通过评审 / 驳回」与 J/K 上下切单，404/已删优雅兜底绝不卡死黑屏
 */
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  LeftOutlined,
  RightOutlined,
  CloseOutlined,
  CopyOutlined,
  CheckOutlined,
  CloseCircleOutlined,
  DeleteOutlined,
  EditOutlined,
  PlusOutlined,
  ArrowUpOutlined,
  ArrowDownOutlined,
  RobotOutlined,
  ProfileOutlined,
  BugOutlined,
  HistoryOutlined,
  LinkOutlined,
} from '@ant-design/icons-vue'
import {
  tmCaseApi,
  type CaseModuleNode,
  type CaseStepItem,
  type TestCaseItem,
} from '@/api/testManagementApi'
import { useModuleEnabled } from '@/core/moduleRegistry'
import EntityAiPanel from '@/components/ai/EntityAiPanel.vue'
import { sanitizeHtml } from '@/utils/safeHtml'

const props = withDefaults(
  defineProps<{
    open: boolean
    caseId: string | null
    initialRow?: Partial<TestCaseItem> | null
    modules: CaseModuleNode[]
    projects: any[]
    documents: any[]
    canEdit: boolean
    canReview: boolean
    canDelete: boolean
    canPrev?: boolean
    canNext?: boolean
    indexLabel?: string
  }>(),
  {
    initialRow: null,
    canPrev: false,
    canNext: false,
    indexLabel: '',
  }
)

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'prev'): void
  (e: 'next'): void
  (e: 'updated', item: TestCaseItem): void
  (e: 'deleted', id: string): void
}>()

const router = useRouter()
const aiPlatformEnabled = useModuleEnabled('ai_platform')

// 响应式抽屉宽度（58% 且 >= 680px, <= 96vw）
const viewportWidth = ref(typeof window !== 'undefined' ? window.innerWidth : 1440)
const drawerWidth = computed(() => {
  const target = Math.round(viewportWidth.value * 0.58)
  const clamped = Math.max(680, Math.min(target, Math.round(viewportWidth.value * 0.96)))
  return `${clamped}px`
})

function onWindowResize() {
  viewportWidth.value = window.innerWidth
}

onMounted(() => {
  window.addEventListener('resize', onWindowResize)
})

onBeforeUnmount(() => {
  window.removeEventListener('resize', onWindowResize)
})

const fullCase = ref<TestCaseItem | null>(null)
const detailLoading = ref(false)
const loadErrorMsg = ref('')
const executions = ref<any[]>([])
const links = ref<any[]>([])
const activeBottomTab = ref<'executions' | 'links'>('executions')
const rightTab = ref<'props' | 'ai'>('props')
const savingField = ref<string | null>(null)
let requestSeq = 0

const displayCase = computed<TestCaseItem | null>(() => {
  if (fullCase.value) return fullCase.value
  if (props.initialRow && props.initialRow.id === props.caseId) {
    return props.initialRow as TestCaseItem
  }
  return null
})

// 标题行内编辑
const editingTitle = ref(false)
const titleDraft = ref('')
const titleInputRef = ref<any>(null)

// 前置条件行内编辑
const editingPrecondition = ref(false)
const preconditionDraft = ref('')

// 结构化步骤编辑
const editingSteps = ref(false)
const stepsDraft = ref<CaseStepItem[]>([])

// 顶部快速驳回弹窗
const rejectPopoverOpen = ref(false)
const rejectReasonDraft = ref('')
const reviewing = ref(false)

// 融合状态（单列直观表达）
const fusedStatus = computed(() => {
  const c = displayCase.value
  if (!c) return { text: '', color: 'default' }
  if (c.status === 'deprecated') return { text: '已废弃', color: 'default' }
  if (c.review_status === 'rejected') return { text: '已驳回', color: 'error' }
  if (c.review_status === 'pending') return { text: '待评审', color: 'warning' }
  return { text: '已生效', color: 'success' }
})

const priorityColorMap: Record<string, string> = {
  P0: 'red',
  P1: 'orange',
  P2: 'blue',
  P3: 'default',
}

const platformOptions = [
  { label: 'Web', value: 'web' },
  { label: 'Android', value: 'android' },
  { label: 'iOS', value: 'ios' },
  { label: 'API', value: 'api' },
]

const caseTypeOptions = ['功能测试', '冒烟测试', '边界异常', '兼容测试', '性能安全', '回归测试', 'UI交互']

const parsedSteps = computed<CaseStepItem[]>(() => {
  const c = displayCase.value
  if (!c) return []
  if (Array.isArray(c.steps_json) && c.steps_json.length > 0) {
    return c.steps_json.map((s, idx) => ({
      step_no: s.step_no || idx + 1,
      action: s.action || '',
      expected: s.expected || '',
    }))
  }
  return []
})

const hasRichHtmlSteps = computed(() => {
  const c = displayCase.value
  if (!c) return false
  return /<[a-z][\s\S]*>/i.test(c.steps || '') || /<[a-z][\s\S]*>/i.test(c.expected_result || '')
})

const hasRichHtmlPrecondition = computed(() => {
  return /<[a-z][\s\S]*>/i.test(displayCase.value?.precondition || '')
})

// 模块选项（带层级缩进路径）
const moduleOptions = computed(() => {
  const byId = new Map<string, CaseModuleNode>()
  for (const m of props.modules) byId.set(m.id, m)
  const buildPath = (m: CaseModuleNode): string => {
    const parts: string[] = [m.module_name]
    let cur = m
    let guard = 0
    while (cur.parent_id && byId.has(cur.parent_id) && guard++ < 10) {
      cur = byId.get(cur.parent_id)!
      parts.unshift(cur.module_name)
    }
    return parts.join(' / ')
  }
  return props.modules.map((m) => ({ value: m.id, label: buildPath(m) }))
})

const nonFolderDocs = computed(() => (props.documents || []).filter((d: any) => !d.is_folder))

async function loadCaseDetail(id: string) {
  const seq = ++requestSeq
  loadErrorMsg.value = ''
  editingTitle.value = false
  editingPrecondition.value = false
  editingSteps.value = false
  rejectPopoverOpen.value = false
  rejectReasonDraft.value = ''
  executions.value = []
  links.value = []

  // 若 initialRow 匹配先展示，避免闪烁
  if (!props.initialRow || props.initialRow.id !== id) {
    fullCase.value = null
  } else {
    fullCase.value = null
  }
  detailLoading.value = true

  try {
    const [detail, execs, linkList] = await Promise.all([
      tmCaseApi.get(id),
      tmCaseApi.getExecutions(id, 20).catch(() => []),
      tmCaseApi.getLinks(id).catch(() => []),
    ])
    if (seq !== requestSeq) return
    fullCase.value = detail
    executions.value = Array.isArray(execs) ? execs : []
    links.value = Array.isArray(linkList) ? linkList : []
  } catch (e: any) {
    if (seq !== requestSeq) return
    fullCase.value = null
    loadErrorMsg.value = e?.response?.data?.detail || '该测试用例不存在、已被删除或无权访问'
  } finally {
    if (seq === requestSeq) {
      detailLoading.value = false
    }
  }
}

watch(
  () => [props.open, props.caseId] as const,
  ([isOpen, id]) => {
    if (isOpen && id) {
      loadCaseDetail(id)
    } else if (!isOpen) {
      requestSeq++
      editingTitle.value = false
      editingPrecondition.value = false
      editingSteps.value = false
      rejectPopoverOpen.value = false
    }
  },
  { immediate: true }
)

async function patchCase(field: string, payload: Record<string, any>) {
  if (!displayCase.value || !props.canEdit) return
  const targetId = displayCase.value.id
  savingField.value = field
  try {
    const updated = await tmCaseApi.update(targetId, payload)
    if (displayCase.value?.id === targetId) {
      fullCase.value = updated
    }
    emit('updated', updated)
    message.success({ content: '已保存', duration: 1.2 })
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '保存失败')
  } finally {
    savingField.value = null
  }
}

function startEditTitle() {
  if (!props.canEdit || !displayCase.value) return
  titleDraft.value = displayCase.value.title
  editingTitle.value = true
  nextTick(() => titleInputRef.value?.focus?.())
}

async function saveTitle() {
  if (!editingTitle.value || !displayCase.value) return
  const next = titleDraft.value.trim()
  editingTitle.value = false
  if (!next || next === displayCase.value.title) return
  await patchCase('title', { title: next })
}

function startEditPrecondition() {
  if (!props.canEdit || !displayCase.value) return
  // 去掉旧富文本 HTML 标签方便纯文本编辑（如有纯文本直接保留）
  const raw = displayCase.value.precondition || ''
  preconditionDraft.value = raw.replace(/<[^>]+>/g, '').trim()
  editingPrecondition.value = true
}

async function savePrecondition() {
  if (!displayCase.value) return
  editingPrecondition.value = false
  if (preconditionDraft.value === (displayCase.value.precondition || '')) return
  await patchCase('precondition', { precondition: preconditionDraft.value })
}

function startEditSteps() {
  if (!props.canEdit || !displayCase.value) return
  if (parsedSteps.value.length > 0) {
    stepsDraft.value = parsedSteps.value.map((s, idx) => ({
      step_no: idx + 1,
      action: s.action,
      expected: s.expected,
    }))
  } else {
    const plainSteps = (displayCase.value.steps || '').replace(/<[^>]+>/g, '').trim()
    const plainExp = (displayCase.value.expected_result || '').replace(/<[^>]+>/g, '').trim()
    const sLines = plainSteps.split('\n').map((l) => l.replace(/^\s*\d+[\.、)）]\s*/, '').trim()).filter(Boolean)
    const eLines = plainExp.split('\n').map((l) => l.replace(/^\s*\d+[\.、)）]\s*/, '').trim()).filter(Boolean)
    if (sLines.length > 0) {
      stepsDraft.value = sLines.map((act, idx) => ({
        step_no: idx + 1,
        action: act,
        expected: eLines[idx] ?? (eLines.length === 1 && idx === sLines.length - 1 ? eLines[0] : ''),
      }))
    } else {
      stepsDraft.value = [{ step_no: 1, action: '', expected: plainExp }]
    }
  }
  editingSteps.value = true
}

function addStepRow(afterIdx?: number) {
  const newItem: CaseStepItem = { step_no: 1, action: '', expected: '' }
  if (afterIdx === undefined) {
    stepsDraft.value.push(newItem)
  } else {
    stepsDraft.value.splice(afterIdx + 1, 0, newItem)
  }
  renumberSteps()
}

function removeStepRow(idx: number) {
  if (stepsDraft.value.length <= 1) {
    stepsDraft.value[0] = { step_no: 1, action: '', expected: '' }
    return
  }
  stepsDraft.value.splice(idx, 1)
  renumberSteps()
}

function moveStepRow(idx: number, delta: -1 | 1) {
  const target = idx + delta
  if (target < 0 || target >= stepsDraft.value.length) return
  const arr = [...stepsDraft.value]
  const tmp = arr[idx]
  arr[idx] = arr[target]
  arr[target] = tmp
  stepsDraft.value = arr
  renumberSteps()
}

function renumberSteps() {
  stepsDraft.value.forEach((s, i) => {
    s.step_no = i + 1
  })
}

async function saveSteps() {
  if (!displayCase.value) return
  const cleaned = stepsDraft.value
    .map((s, idx) => ({
      step_no: idx + 1,
      action: (s.action || '').trim(),
      expected: (s.expected || '').trim(),
    }))
    .filter((s) => s.action || s.expected)
  editingSteps.value = false
  await patchCase('steps_json', { steps_json: cleaned })
}

async function handleQuickReview(status: 'approved' | 'rejected') {
  if (!displayCase.value || reviewing.value) return
  if (status === 'rejected' && !rejectReasonDraft.value.trim()) {
    message.warning('请填写驳回原因')
    return
  }
  reviewing.value = true
  try {
    const updated = await tmCaseApi.reviewSingle(displayCase.value.id, {
      review_status: status,
      review_comment: status === 'rejected' ? rejectReasonDraft.value.trim() : undefined,
    })
    fullCase.value = updated
    rejectPopoverOpen.value = false
    rejectReasonDraft.value = ''
    emit('updated', updated)
    message.success(status === 'approved' ? '已评审通过' : '已驳回该用例')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '评审操作失败')
  } finally {
    reviewing.value = false
  }
}

function confirmDelete() {
  if (!displayCase.value) return
  const target = displayCase.value
  Modal.confirm({
    title: `删除用例「${target.case_number}」？`,
    content: '删除后该用例将从用例库中隐藏，已执行的测试历史快照不受影响。',
    okText: '确认删除',
    okType: 'danger',
    cancelText: '取消',
    onOk: async () => {
      try {
        await tmCaseApi.delete(target.id)
        message.success('用例已删除')
        emit('deleted', target.id)
      } catch (e: any) {
        message.error(e?.response?.data?.detail || '删除失败')
      }
    },
  })
}

async function copyCaseNumber() {
  if (!displayCase.value?.case_number) return
  try {
    await navigator.clipboard.writeText(displayCase.value.case_number)
    message.success(`已复制 ${displayCase.value.case_number}`)
  } catch {
    message.error('复制失败')
  }
}

function jumpToDefect(defectId: string) {
  router.push(`/defects/${defectId}`)
}

function jumpToLinkTarget(link: any) {
  if (!link) return
  const isSource = link.source_type === 'test_case' && link.source_id === displayCase.value?.id
  const targetType = isSource ? link.target_type : link.source_type
  const targetId = isSource ? link.target_id : link.source_id
  if (targetType === 'defect') {
    router.push(`/defects/${targetId}`)
  } else if (targetType === 'api_scenario') {
    router.push(`/api-test/scenarios/${targetId}`)
  }
}

function formatLinkLabel(link: any): { rel: string; typeLabel: string; targetId: string } {
  const isSource = link.source_type === 'test_case' && link.source_id === displayCase.value?.id
  const targetType = isSource ? link.target_type : link.source_type
  const targetId = isSource ? link.target_id : link.source_id
  const relMap: Record<string, string> = {
    automated_by: '自动化覆盖',
    relates_to: '关联',
    derived_from: '源自',
    blocks: '阻塞',
  }
  const typeMap: Record<string, string> = {
    defect: '缺陷',
    api_scenario: '接口场景',
    test_case: '测试用例',
    requirement: '需求',
  }
  return {
    rel: relMap[link.relation_type] || link.relation_type,
    typeLabel: typeMap[targetType] || targetType,
    targetId,
  }
}

function resultBadgeColor(res?: string): string {
  const m: Record<string, string> = {
    passed: 'success',
    failed: 'error',
    blocked: 'warning',
    skipped: 'default',
    pending: 'processing',
  }
  return m[String(res || '').toLowerCase()] || 'default'
}

function formatDateTime(dt?: string | null): string {
  if (!dt) return '-'
  const d = new Date(dt)
  if (Number.isNaN(d.getTime())) return dt
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

async function handleAiDraftExecuted() {
  if (props.caseId) {
    await loadCaseDetail(props.caseId)
    if (fullCase.value) emit('updated', fullCase.value)
  }
}
</script>

<template>
  <a-drawer
    :open="open"
    placement="right"
    :width="drawerWidth"
    :mask="false"
    :closable="false"
    :header-style="{ display: 'none' }"
    :body-style="{ padding: 0, height: '100%', overflow: 'hidden' }"
    class="case-detail-split-drawer"
    @close="emit('close')"
  >
    <div class="case-drawer-shell">
      <template v-if="displayCase">
        <!-- 1. 顶部 44px 导航条 -->
        <div class="drawer-topbar">
          <div class="topbar-left">
            <a-tooltip title="上一条 (K)">
              <a-button type="text" size="small" :disabled="!canPrev" @click="emit('prev')">
                <LeftOutlined />
              </a-button>
            </a-tooltip>
            <span v-if="indexLabel" class="pager-label">{{ indexLabel }}</span>
            <a-tooltip title="下一条 (J)">
              <a-button type="text" size="small" :disabled="!canNext" @click="emit('next')">
                <RightOutlined />
              </a-button>
            </a-tooltip>
            <a-divider type="vertical" />
            <a-tooltip title="点击复制用例编号">
              <span class="case-num-badge" @click="copyCaseNumber">
                {{ displayCase.case_number }}
                <CopyOutlined class="copy-ico" />
              </span>
            </a-tooltip>
          </div>

          <div class="topbar-right">
            <template v-if="canReview && displayCase.status !== 'deprecated'">
              <a-button
                v-if="displayCase.review_status !== 'approved'"
                type="primary"
                size="small"
                :loading="reviewing"
                @click="handleQuickReview('approved')"
              >
                <CheckOutlined /> 评审通过
              </a-button>
              <a-popover v-model:open="rejectPopoverOpen" trigger="click" placement="bottomRight">
                <template #content>
                  <div style="width: 260px; display: flex; flex-direction: column; gap: 8px">
                    <a-textarea
                      v-model:value="rejectReasonDraft"
                      :rows="3"
                      placeholder="填写驳回理由（将透传给用例作者）..."
                    />
                    <div style="display: flex; justify-content: flex-end; gap: 6px">
                      <a-button size="small" @click="rejectPopoverOpen = false">取消</a-button>
                      <a-button danger type="primary" size="small" :loading="reviewing" @click="handleQuickReview('rejected')">
                        确认驳回
                      </a-button>
                    </div>
                  </div>
                </template>
                <a-button v-if="displayCase.review_status !== 'rejected'" danger size="small" ghost>
                  <CloseCircleOutlined /> 驳回
                </a-button>
              </a-popover>
            </template>

            <a-button
              v-if="aiPlatformEnabled"
              size="small"
              :type="rightTab === 'ai' ? 'primary' : 'default'"
              ghost
              @click="rightTab = rightTab === 'ai' ? 'props' : 'ai'"
            >
              <RobotOutlined /> AI 助手
            </a-button>

            <a-tooltip v-if="canDelete" title="删除用例">
              <a-button type="text" size="small" danger @click="confirmDelete">
                <DeleteOutlined />
              </a-button>
            </a-tooltip>

            <a-tooltip title="关闭 (Esc)">
              <a-button type="text" size="small" @click="emit('close')">
                <CloseOutlined />
              </a-button>
            </a-tooltip>
          </div>
        </div>

        <!-- 2. 标题与状态摘要条 -->
        <div class="drawer-header-block">
          <div class="title-line">
            <a-input
              v-if="editingTitle"
              ref="titleInputRef"
              v-model:value="titleDraft"
              size="middle"
              @pressEnter="saveTitle"
              @blur="saveTitle"
              @keydown.esc.stop="editingTitle = false"
            />
            <div v-else class="title-view" :class="{ editable: canEdit }" @click="startEditTitle">
              <span class="title-text">{{ displayCase.title }}</span>
              <EditOutlined v-if="canEdit" class="edit-pen" />
            </div>
          </div>

          <div class="badges-line">
            <a-tag :color="fusedStatus.color">{{ fusedStatus.text }}</a-tag>
            <a-tag :color="priorityColorMap[displayCase.priority] || 'default'">{{ displayCase.priority }}</a-tag>
            <a-tag v-for="p in displayCase.platforms || ['web']" :key="p" color="geekblue">
              {{ p.toUpperCase() }}
            </a-tag>
            <a-tag v-if="displayCase.module" color="cyan">{{ displayCase.module }}</a-tag>
            <a-tag
              v-if="displayCase.source_defect_id"
              color="volcano"
              class="clickable-tag"
              @click="jumpToDefect(displayCase.source_defect_id)"
            >
              <BugOutlined /> 缺陷沉淀回归 · 查看原缺陷 →
            </a-tag>
          </div>

          <!-- 驳回原因横幅 -->
          <a-alert
            v-if="displayCase.review_status === 'rejected'"
            type="error"
            show-icon
            banner
            class="reject-banner"
          >
            <template #message>
              <strong>评审已驳回：</strong>{{ displayCase.review_comment || '请按评审意见完善步骤与预期结果' }}
            </template>
            <template #description>
              修改标题、前置条件或测试步骤并保存后，系统将自动重置为「待评审」。
            </template>
          </a-alert>
        </div>

        <!-- 3. 左右分栏主体 -->
        <div class="drawer-split-body">
          <!-- 左主内容区 -->
          <div class="body-main">
            <!-- 前置条件 -->
            <section class="content-card">
              <div class="card-head">
                <span class="card-title">前置条件</span>
                <a-button v-if="canEdit && !editingPrecondition" type="link" size="small" @click="startEditPrecondition">
                  <EditOutlined /> 编辑
                </a-button>
                <a-space v-if="editingPrecondition" :size="6">
                  <a-button size="small" @click="editingPrecondition = false">取消</a-button>
                  <a-button type="primary" size="small" :loading="savingField === 'precondition'" @click="savePrecondition">
                    保存
                  </a-button>
                </a-space>
              </div>
              <template v-if="editingPrecondition">
                <a-textarea
                  v-model:value="preconditionDraft"
                  :auto-size="{ minRows: 2, maxRows: 6 }"
                  placeholder="输入执行该用例前需要满足的环境、账号或数据前置条件..."
                />
              </template>
              <template v-else>
                <div
                  v-if="hasRichHtmlPrecondition"
                  class="rich-text-view"
                  v-html="sanitizeHtml(displayCase.precondition || '')"
                />
                <div v-else class="plain-text-view">
                  {{ displayCase.precondition || '无特殊前置条件' }}
                </div>
              </template>
            </section>

            <!-- 结构化测试步骤 -->
            <section class="content-card">
              <div class="card-head">
                <span class="card-title">测试步骤与预期结果</span>
                <a-button v-if="canEdit && !editingSteps" type="link" size="small" @click="startEditSteps">
                  <EditOutlined /> 编辑步骤
                </a-button>
                <a-space v-if="editingSteps" :size="6">
                  <a-button size="small" @click="addStepRow()">
                    <PlusOutlined /> 加一步
                  </a-button>
                  <a-button size="small" @click="editingSteps = false">取消</a-button>
                  <a-button type="primary" size="small" :loading="savingField === 'steps_json'" @click="saveSteps">
                    保存步骤
                  </a-button>
                </a-space>
              </div>

              <!-- 编辑态：结构化步骤表 -->
              <div v-if="editingSteps" class="steps-editor-table">
                <div v-for="(row, idx) in stepsDraft" :key="idx" class="step-edit-row">
                  <div class="step-idx">{{ idx + 1 }}</div>
                  <div class="step-inputs">
                    <a-textarea
                      v-model:value="row.action"
                      :auto-size="{ minRows: 1, maxRows: 4 }"
                      placeholder="操作步骤..."
                    />
                    <a-textarea
                      v-model:value="row.expected"
                      :auto-size="{ minRows: 1, maxRows: 4 }"
                      placeholder="预期结果..."
                    />
                  </div>
                  <div class="step-row-ops">
                    <a-button type="text" size="small" :disabled="idx === 0" @click="moveStepRow(idx, -1)">
                      <ArrowUpOutlined />
                    </a-button>
                    <a-button
                      type="text"
                      size="small"
                      :disabled="idx === stepsDraft.length - 1"
                      @click="moveStepRow(idx, 1)"
                    >
                      <ArrowDownOutlined />
                    </a-button>
                    <a-button type="text" size="small" @click="addStepRow(idx)">
                      <PlusOutlined />
                    </a-button>
                    <a-button type="text" size="small" danger @click="removeStepRow(idx)">
                      <DeleteOutlined />
                    </a-button>
                  </div>
                </div>
              </div>

              <!-- 展示态：优先 steps_json 结构化表，兜底兼容富文本 -->
              <template v-else>
                <div v-if="parsedSteps.length > 0" class="steps-view-table">
                  <div class="steps-table-head">
                    <span class="col-no">#</span>
                    <span class="col-act">操作步骤</span>
                    <span class="col-exp">预期结果</span>
                  </div>
                  <div v-for="s in parsedSteps" :key="s.step_no" class="steps-table-row">
                    <span class="col-no">{{ s.step_no }}</span>
                    <span class="col-act">{{ s.action || '-' }}</span>
                    <span class="col-exp">{{ s.expected || '-' }}</span>
                  </div>
                </div>
                <div v-else-if="hasRichHtmlSteps" class="legacy-steps-grid">
                  <div>
                    <div class="sub-label">操作步骤</div>
                    <div class="rich-text-view" v-html="sanitizeHtml(displayCase.steps || '')" />
                  </div>
                  <div>
                    <div class="sub-label">预期结果</div>
                    <div class="rich-text-view" v-html="sanitizeHtml(displayCase.expected_result || '')" />
                  </div>
                </div>
                <div v-else class="legacy-steps-grid">
                  <div>
                    <div class="sub-label">操作步骤</div>
                    <div class="plain-text-view">{{ displayCase.steps || '暂无步骤' }}</div>
                  </div>
                  <div>
                    <div class="sub-label">预期结果</div>
                    <div class="plain-text-view">{{ displayCase.expected_result || '暂无预期结果' }}</div>
                  </div>
                </div>
              </template>
            </section>

            <!-- 底部：执行历史 + 关联工作项 -->
            <section class="content-card">
              <a-tabs v-model:activeKey="activeBottomTab" size="small">
                <a-tab-pane key="executions">
                  <template #tab>
                    <HistoryOutlined /> 执行历史 ({{ executions.length }})
                  </template>
                  <a-empty v-if="!executions.length" description="该用例尚无执行记录" :image-style="{ height: '42px' }" />
                  <div v-else class="history-list">
                    <div v-for="rec in executions" :key="rec.id" class="history-item">
                      <a-tag :color="resultBadgeColor(rec.result)">{{ rec.result }}</a-tag>
                      <span class="hist-suite">{{ rec.suite_name || '测试套件' }}</span>
                      <span class="hist-meta">
                        {{ rec.executor_name || '-' }} · {{ formatDateTime(rec.executed_at) }}
                      </span>
                      <div v-if="rec.comments || rec.comment" class="hist-comment">{{ rec.comments || rec.comment }}</div>
                    </div>
                  </div>
                </a-tab-pane>

                <a-tab-pane key="links">
                  <template #tab>
                    <LinkOutlined /> 关联缺陷 / 自动化 ({{ links.length }})
                  </template>
                  <a-empty v-if="!links.length" description="暂无关联工作项" :image-style="{ height: '42px' }" />
                  <div v-else class="links-list">
                    <div v-for="lk in links" :key="lk.id" class="link-item" @click="jumpToLinkTarget(lk)">
                      <a-tag color="purple">{{ formatLinkLabel(lk).rel }}</a-tag>
                      <a-tag>{{ formatLinkLabel(lk).typeLabel }}</a-tag>
                      <span class="link-id">{{ formatLinkLabel(lk).targetId }}</span>
                    </div>
                  </div>
                </a-tab-pane>
              </a-tabs>
            </section>
          </div>

          <!-- 右侧栏：属性 | AI 助手 -->
          <aside class="body-side">
            <div class="side-tab-bar">
              <button
                type="button"
                class="side-tab-btn"
                :class="{ active: rightTab === 'props' }"
                @click="rightTab = 'props'"
              >
                <ProfileOutlined /> 属性
              </button>
              <button
                v-if="aiPlatformEnabled"
                type="button"
                class="side-tab-btn"
                :class="{ active: rightTab === 'ai' }"
                @click="rightTab = 'ai'"
              >
                <RobotOutlined /> AI 助手
              </button>
            </div>

            <!-- 属性行内即改即存 -->
            <div v-show="rightTab === 'props'" class="side-props-scroll">
              <div class="prop-item">
                <label>优先级</label>
                <a-select
                  :value="displayCase.priority"
                  size="small"
                  style="width: 100%"
                  :disabled="!canEdit"
                  :loading="savingField === 'priority'"
                  @change="(val: any) => patchCase('priority', { priority: val })"
                >
                  <a-select-option value="P0">P0 · 阻塞/核心</a-select-option>
                  <a-select-option value="P1">P1 · 高优</a-select-option>
                  <a-select-option value="P2">P2 · 中等</a-select-option>
                  <a-select-option value="P3">P3 · 低</a-select-option>
                </a-select>
              </div>

              <div class="prop-item">
                <label>适用端</label>
                <a-select
                  :value="displayCase.platforms || ['web']"
                  mode="multiple"
                  size="small"
                  style="width: 100%"
                  :disabled="!canEdit"
                  :options="platformOptions"
                  placeholder="选择适用端"
                  @change="(val: any) => patchCase('platforms', { platforms: val?.length ? val : ['web'] })"
                />
              </div>

              <div class="prop-item">
                <label>所属模块</label>
                <a-select
                  :value="displayCase.module_id || undefined"
                  size="small"
                  style="width: 100%"
                  allow-clear
                  show-search
                  option-filter-prop="label"
                  placeholder="未分类"
                  :disabled="!canEdit"
                  :options="moduleOptions"
                  @change="(val: any) => patchCase('module_id', { module_id: val || null })"
                />
              </div>

              <div class="prop-item">
                <label>所属项目</label>
                <a-select
                  :value="displayCase.project_id || undefined"
                  size="small"
                  style="width: 100%"
                  allow-clear
                  show-search
                  option-filter-prop="label"
                  placeholder="公共用例（不绑项目）"
                  :disabled="!canEdit"
                  @change="(val: any) => patchCase('project_id', { project_id: val || null })"
                >
                  <a-select-option v-for="p in projects" :key="p.id" :value="p.id" :label="p.name">
                    {{ p.name }}
                  </a-select-option>
                </a-select>
              </div>

              <div class="prop-item">
                <label>关联需求文档</label>
                <a-select
                  :value="displayCase.document_id || undefined"
                  size="small"
                  style="width: 100%"
                  allow-clear
                  show-search
                  option-filter-prop="label"
                  placeholder="未关联需求文档"
                  :disabled="!canEdit"
                  @change="(val: any) => patchCase('document_id', { document_id: val || null })"
                >
                  <a-select-option v-for="d in nonFolderDocs" :key="d.id" :value="d.id" :label="d.name">
                    {{ d.name }}
                  </a-select-option>
                </a-select>
              </div>

              <div class="prop-item">
                <label>用例类型</label>
                <a-select
                  :value="displayCase.case_type || '功能测试'"
                  size="small"
                  style="width: 100%"
                  :disabled="!canEdit"
                  @change="(val: any) => patchCase('case_type', { case_type: val })"
                >
                  <a-select-option v-for="t in caseTypeOptions" :key="t" :value="t">{{ t }}</a-select-option>
                </a-select>
              </div>

              <div class="prop-item">
                <label>生命周期</label>
                <a-select
                  :value="displayCase.status || 'active'"
                  size="small"
                  style="width: 100%"
                  :disabled="!canEdit"
                  @change="(val: any) => patchCase('status', { status: val })"
                >
                  <a-select-option value="active">有效 (Active)</a-select-option>
                  <a-select-option value="deprecated">已废弃 (Deprecated)</a-select-option>
                </a-select>
              </div>

              <div class="prop-item">
                <label>标签</label>
                <a-select
                  :value="displayCase.tags || []"
                  mode="tags"
                  size="small"
                  style="width: 100%"
                  placeholder="回车添加标签"
                  :disabled="!canEdit"
                  @change="(val: any) => patchCase('tags', { tags: val || [] })"
                />
              </div>

              <a-divider style="margin: 10px 0" />

              <div class="meta-kv">
                <span>创建人</span>
                <span>{{ displayCase.created_by?.full_name || displayCase.created_by?.username || '-' }}</span>
              </div>
              <div class="meta-kv">
                <span>更新时间</span>
                <span>{{ formatDateTime(displayCase.updated_at) }}</span>
              </div>
              <div v-if="displayCase.reviewed_by" class="meta-kv">
                <span>评审人</span>
                <span>{{ displayCase.reviewed_by?.full_name || displayCase.reviewed_by?.username }}</span>
              </div>
            </div>

            <!-- AI 助手懒挂载 -->
            <div v-if="aiPlatformEnabled && rightTab === 'ai' && displayCase.id" class="side-ai-wrap">
              <EntityAiPanel
                entity-type="test_case"
                :entity-id="displayCase.id"
                :entity-title="displayCase.title"
                :project-id="displayCase.project_id || undefined"
                :show-dispatch-button="false"
                embedded
                @draft-executed="handleAiDraftExecuted"
                @close-requested="rightTab = 'props'"
              />
            </div>
          </aside>
        </div>
      </template>

      <div v-else-if="detailLoading" class="drawer-state-box">
        <a-spin size="large" />
      </div>

      <!-- 404 / 已删兜底态 -->
      <div v-else class="drawer-not-found">
        <div class="drawer-topbar">
          <span class="pager-label">测试用例详情</span>
          <a-button type="text" size="small" @click="emit('close')">
            <CloseOutlined />
          </a-button>
        </div>
        <div class="drawer-state-box">
          <a-empty :description="loadErrorMsg || '未找到该测试用例'" />
          <a-button type="primary" style="margin-top: 12px" @click="emit('close')">关闭抽屉</a-button>
        </div>
      </div>
    </div>
  </a-drawer>
</template>

<style scoped>
.case-drawer-shell {
  display: flex;
  flex-direction: column;
  height: 100%;
  background: var(--ant-color-bg-container, #141414);
}
.drawer-topbar {
  height: 44px;
  padding: 0 14px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.16);
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-shrink: 0;
}
.topbar-left,
.topbar-right {
  display: flex;
  align-items: center;
  gap: 6px;
}
.pager-label {
  font-size: 12px;
  opacity: 0.72;
  min-width: 36px;
  text-align: center;
}
.case-num-badge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px;
  border-radius: 4px;
  background: rgba(56, 189, 248, 0.14);
  color: #38bdf8;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}
.copy-ico {
  font-size: 11px;
  opacity: 0.75;
}
.drawer-header-block {
  padding: 12px 16px;
  border-bottom: 1px solid rgba(148, 163, 184, 0.14);
  flex-shrink: 0;
}
.title-view {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 16px;
  font-weight: 600;
  line-height: 1.4;
}
.title-view.editable {
  cursor: pointer;
}
.title-view.editable:hover .edit-pen {
  opacity: 1;
}
.edit-pen {
  font-size: 13px;
  opacity: 0.35;
  transition: opacity 0.15s;
}
.badges-line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}
.clickable-tag {
  cursor: pointer;
}
.reject-banner {
  margin-top: 10px;
  border-radius: 6px;
}
.drawer-split-body {
  flex: 1;
  min-height: 0;
  display: flex;
  overflow: hidden;
}
.body-main {
  flex: 1;
  min-width: 0;
  overflow-y: auto;
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.body-side {
  width: 268px;
  flex-shrink: 0;
  border-left: 1px solid rgba(148, 163, 184, 0.16);
  display: flex;
  flex-direction: column;
  min-height: 0;
}
.side-tab-bar {
  display: grid;
  grid-template-columns: 1fr 1fr;
  border-bottom: 1px solid rgba(148, 163, 184, 0.14);
  flex-shrink: 0;
}
.side-tab-btn {
  border: none;
  background: transparent;
  padding: 9px 0;
  font-size: 12px;
  cursor: pointer;
  opacity: 0.65;
  border-bottom: 2px solid transparent;
  color: inherit;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
}
.side-tab-btn.active {
  opacity: 1;
  color: #38bdf8;
  border-bottom-color: #38bdf8;
  font-weight: 600;
}
.side-props-scroll {
  flex: 1;
  overflow-y: auto;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 11px;
}
.side-ai-wrap {
  flex: 1;
  min-height: 0;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}
.prop-item label {
  display: block;
  font-size: 12px;
  opacity: 0.65;
  margin-bottom: 4px;
}
.meta-kv {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  opacity: 0.72;
}
.content-card {
  border: 1px solid rgba(148, 163, 184, 0.16);
  border-radius: 8px;
  padding: 12px 14px;
  background: rgba(148, 163, 184, 0.03);
}
.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}
.card-title {
  font-size: 13px;
  font-weight: 600;
}
.plain-text-view {
  font-size: 13px;
  line-height: 1.6;
  white-space: pre-wrap;
  opacity: 0.88;
}
.rich-text-view {
  font-size: 13px;
  line-height: 1.6;
}
.rich-text-view :deep(img) {
  max-width: 100%;
  border-radius: 4px;
}
.steps-view-table {
  border: 1px solid rgba(148, 163, 184, 0.16);
  border-radius: 6px;
  overflow: hidden;
  font-size: 13px;
}
.steps-table-head,
.steps-table-row {
  display: grid;
  grid-template-columns: 34px 1fr 1fr;
  gap: 10px;
  padding: 8px 10px;
}
.steps-table-head {
  background: rgba(148, 163, 184, 0.08);
  font-weight: 600;
  font-size: 12px;
}
.steps-table-row {
  border-top: 1px solid rgba(148, 163, 184, 0.12);
  white-space: pre-wrap;
  line-height: 1.55;
}
.col-no {
  opacity: 0.6;
  text-align: center;
  font-weight: 600;
}
.steps-editor-table {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.step-edit-row {
  display: grid;
  grid-template-columns: 24px 1fr auto;
  gap: 8px;
  align-items: start;
  padding: 8px;
  border-radius: 6px;
  background: rgba(148, 163, 184, 0.05);
}
.step-idx {
  font-size: 12px;
  font-weight: 600;
  opacity: 0.7;
  padding-top: 4px;
  text-align: center;
}
.step-inputs {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}
.step-row-ops {
  display: flex;
  gap: 2px;
}
.legacy-steps-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}
.sub-label {
  font-size: 12px;
  font-weight: 600;
  opacity: 0.65;
  margin-bottom: 4px;
}
.history-list,
.links-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.history-item {
  padding: 8px 10px;
  border-radius: 6px;
  background: rgba(148, 163, 184, 0.05);
  font-size: 12px;
}
.hist-suite {
  font-weight: 600;
  margin-right: 8px;
}
.hist-meta {
  opacity: 0.65;
}
.hist-comment {
  margin-top: 4px;
  opacity: 0.85;
}
.link-item {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 10px;
  border-radius: 6px;
  background: rgba(148, 163, 184, 0.05);
  cursor: pointer;
  font-size: 12px;
}
.link-item:hover {
  background: rgba(56, 189, 248, 0.1);
}
.link-id {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  opacity: 0.8;
}
.drawer-state-box {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
}
.drawer-not-found {
  height: 100%;
  display: flex;
  flex-direction: column;
}
</style>
