<script setup lang="ts">
/**
 * 项目工作台 · 测试与发布中心（ProjectReleasesTab）
 *
 * 围绕每个版本提供完整交付闭环：
 * - 计划/基线/实际发版日、Git Tag、责任人
 * - 统一质量门禁体检卡（缺陷 + 测试计划/多端轮次 + 自测单 + 确定性可选绑定接口/UI 自动化 + Checklist）
 * - 软阻断与管理员特批放行（>=10字理由 + 不可变冻结快照 + 飞书通知）
 * - AI 一键起草 Release Notes 与导出 Markdown
 * - 一键跳往测试管理创建关联测试计划或查看测试轮次
 */
import { onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import {
  CheckCircleFilled,
  CloseCircleFilled,
  CopyOutlined,
  EditOutlined,
  FileTextOutlined,
  MinusCircleOutlined,
  PlusOutlined,
  RocketOutlined,
  SafetyCertificateOutlined,
} from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import type { Version } from '@/types'
import { projectWorkspaceApi } from '@/modules/projects/api/projectApi'

const props = defineProps<{
  projectId: string
  project: any
  canManage: boolean
  users: Array<{ id: string; username: string; full_name?: string | null }>
}>()

const emit = defineEmits<{
  (e: 'changed'): void
  (e: 'navigate-tab', tab: string, extraQuery?: Record<string, string>): void
  (e: 'open-work-item', type: 'requirement' | 'task' | 'defect', id: string): void
}>()
const router = useRouter()

const loading = ref(false)
const versions = ref<Version[]>([])
const autoOptions = ref<{ api_plans: any[]; ui_tasks: any[]; ui_comparisons: any[] }>({
  api_plans: [],
  ui_tasks: [],
  ui_comparisons: [],
})

// 版本创建/编辑弹窗
const formOpen = ref(false)
const editingId = ref<string | null>(null)
const editingWasPublished = ref(false)
const saving = ref(false)
const form = ref<any>({
  version_number: '',
  version_name: '',
  product_name: '',
  status: 'new',
  target_release_date: '',
  git_tag: '',
  pm_id: undefined,
  po_id: undefined,
  dev_lead_id: undefined,
  test_lead_id: undefined,
  api_plan_ids: [] as string[],
  ui_task_ids: [] as string[],
  ui_comparison_ids: [] as string[],
  checklist_text: '',
})

// 质量门禁体检抽屉 & 发布确认
const gateDrawerOpen = ref(false)
const gateLoading = ref(false)
const activeVersion = ref<Version | null>(null)
const gateReport = ref<any>(null)

// 特批放行弹窗
const overrideOpen = ref(false)
const overrideReason = ref('')
const publishing = ref(false)

// AI Release Notes 弹窗
const notesOpen = ref(false)
const notesLoading = ref(false)
const notesMd = ref('')

async function loadAll() {
  if (!props.projectId) return
  loading.value = true
  try {
    const [vers, opts] = await Promise.all([
      projectWorkspaceApi.listVersions(props.projectId),
      projectWorkspaceApi.listAutomationOptions().catch(() => ({ api_plans: [], ui_tasks: [], ui_comparisons: [] })),
    ])
    versions.value = vers
    autoOptions.value = opts
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载版本列表失败')
  } finally {
    loading.value = false
  }
}

watch(() => props.projectId, loadAll)
onMounted(loadAll)

function openCreate() {
  editingId.value = null
  editingWasPublished.value = false
  form.value = {
    version_number: '',
    version_name: '',
    product_name: props.project?.product_module || '',
    status: 'new',
    target_release_date: dayjs().add(14, 'day').format('YYYY-MM-DD'),
    git_tag: '',
    pm_id: undefined,
    po_id: undefined,
    dev_lead_id: undefined,
    test_lead_id: undefined,
    api_plan_ids: [...(props.project?.bound_automation_json?.api_plan_ids || [])],
    ui_task_ids: [...(props.project?.bound_automation_json?.ui_task_ids || [])],
    ui_comparison_ids: [...(props.project?.bound_automation_json?.ui_comparison_ids || [])],
    checklist_text: '数据库变更与回滚预案已确认\nRelease Notes 发布说明已审定',
  }
  formOpen.value = true
}

function openEdit(v: Version) {
  editingId.value = v.id
  editingWasPublished.value = v.status === 'published'
  form.value = {
    version_number: v.version_number,
    version_name: v.version_name,
    product_name: v.product_name || '',
    status: v.status || 'new',
    target_release_date: v.target_release_date || '',
    git_tag: v.git_tag || '',
    pm_id: v.pm_id || undefined,
    po_id: v.po_id || undefined,
    dev_lead_id: v.dev_lead_id || undefined,
    test_lead_id: v.test_lead_id || undefined,
    api_plan_ids: [...(v.bound_automation_json?.api_plan_ids || [])],
    ui_task_ids: [...(v.bound_automation_json?.ui_task_ids || [])],
    ui_comparison_ids: [...(v.bound_automation_json?.ui_comparison_ids || [])],
    checklist_text: (v.release_checklist || []).map((c) => c.title).join('\n'),
  }
  formOpen.value = true
}

async function saveVersion() {
  if (!form.value.version_number?.trim() || !form.value.version_name?.trim()) {
    message.warning('请填写版本号与版本名称')
    return
  }
  saving.value = true
  try {
    const existingChecklist = editingId.value
      ? versions.value.find((x) => x.id === editingId.value)?.release_checklist || []
      : []
    const doneByTitle = new Map(existingChecklist.map((c) => [c.title, c]))
    const release_checklist = (form.value.checklist_text || '')
      .split('\n')
      .map((s: string) => s.trim())
      .filter(Boolean)
      .map((title: string, idx: number) => {
        const prev = doneByTitle.get(title)
        return prev || { id: `vchk_${idx}_${Date.now()}`, title, required: true, done: false }
      })

    const payload: Record<string, any> = {
      project_id: props.projectId,
      version_number: form.value.version_number.trim(),
      version_name: form.value.version_name.trim(),
      product_name: form.value.product_name || null,
      target_release_date: form.value.target_release_date || null,
      git_tag: form.value.git_tag || null,
      pm_id: form.value.pm_id || null,
      po_id: form.value.po_id || null,
      dev_lead_id: form.value.dev_lead_id || null,
      test_lead_id: form.value.test_lead_id || null,
      bound_automation_json: {
        api_plan_ids: form.value.api_plan_ids || [],
        ui_task_ids: form.value.ui_task_ids || [],
        ui_comparison_ids: form.value.ui_comparison_ids || [],
      },
      release_checklist,
    }
    if (!editingWasPublished.value && form.value.status !== 'published') {
      payload.status = form.value.status
    }
    if (editingId.value) {
      await projectWorkspaceApi.updateVersion(editingId.value, payload)
      message.success('版本已更新')
    } else {
      await projectWorkspaceApi.createVersion(payload)
      message.success('版本已创建')
    }
    formOpen.value = false
    await loadAll()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '保存版本失败')
  } finally {
    saving.value = false
  }
}

async function openGateCheck(v: Version) {
  activeVersion.value = v
  gateDrawerOpen.value = true
  gateLoading.value = true
  try {
    gateReport.value = await projectWorkspaceApi.getVersionQualityGate(v.id)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '拉取质量门禁体检失败')
  } finally {
    gateLoading.value = false
  }
}

async function toggleVersionChecklist(itemId: string, done: boolean) {
  if (!activeVersion.value) return
  try {
    const next = (activeVersion.value.release_checklist || []).map((c) =>
      c.id === itemId ? { ...c, done } : c
    )
    await projectWorkspaceApi.updateVersion(activeVersion.value.id, { release_checklist: next })
    activeVersion.value = { ...activeVersion.value, release_checklist: next }
    gateReport.value = await projectWorkspaceApi.getVersionQualityGate(activeVersion.value.id)
    await loadAll()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '更新检查清单失败')
  }
}

async function handlePublish(forceOverride = false) {
  if (!activeVersion.value) return
  if (forceOverride && overrideReason.value.trim().length < 10) {
    message.warning('特批放行原因不少于 10 字以便合规审计')
    return
  }
  publishing.value = true
  try {
    await projectWorkspaceApi.publishVersion(activeVersion.value.id, {
      force_override: forceOverride,
      override_reason: forceOverride ? overrideReason.value.trim() : undefined,
      notify_feishu: true,
    })
    message.success(forceOverride ? '已特批放行发布并记录不可变审计快照' : '版本已通过质量门禁正式发布！')
    overrideOpen.value = false
    overrideReason.value = ''
    const publishedId = activeVersion.value.id
    await loadAll()
    activeVersion.value = versions.value.find((x) => x.id === publishedId) || activeVersion.value
    if (activeVersion.value) {
      gateReport.value = await projectWorkspaceApi.getVersionQualityGate(activeVersion.value.id)
    }
    emit('changed')
  } catch (e: any) {
    const detail = e?.response?.data?.detail
    if (e?.response?.status === 409) {
      const msg = typeof detail === 'string' ? detail : detail?.message || ''
      if (msg.includes('已发布')) {
        message.info(msg)
        await loadAll()
        activeVersion.value = versions.value.find((x) => x.id === activeVersion.value?.id) || activeVersion.value
      } else {
        message.warning('质量门禁存在红灯项，已软阻断发布；如需应急发版请由管理员填原因特批放行')
        overrideOpen.value = true
      }
    } else {
      message.error(typeof detail === 'string' ? detail : detail?.message || '发版失败')
    }
  } finally {
    publishing.value = false
  }
}

async function openReleaseNotes(v: Version) {
  activeVersion.value = v
  notesOpen.value = true
  notesMd.value = v.release_notes || ''
  if (!notesMd.value) {
    await runAiReleaseNotes(true)
  }
}

async function runAiReleaseNotes(useAi = true) {
  if (!activeVersion.value) return
  notesLoading.value = true
  try {
    const res = await projectWorkspaceApi.generateReleaseNotes(activeVersion.value.id, {
      include_known_risks: true,
      use_ai: useAi,
    })
    notesMd.value = res.release_notes_md
    message.success(res.ai_powered ? 'AI Release Notes 起草完成' : '已生成结构化 Release Notes 草稿')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '生成失败')
  } finally {
    notesLoading.value = false
  }
}

async function saveReleaseNotes() {
  if (!activeVersion.value) return
  try {
    await projectWorkspaceApi.updateVersion(activeVersion.value.id, { release_notes: notesMd.value })
    message.success('Release Notes 已保存到版本')
    await loadAll()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '保存 Release Notes 失败')
  }
}

async function copyNotes() {
  try {
    await navigator.clipboard.writeText(notesMd.value || '')
    message.success('已复制 Release Notes Markdown')
  } catch {
    message.error('复制失败，请手动选中复制')
  }
}

function goTestPlan(planId: string) {
  router.push(`/testing/plans/${planId}?from_project=${props.projectId}`)
}
function goTestSuite(suiteId: string) {
  router.push(`/testing/suites/${suiteId}?from_project=${props.projectId}&tab=releases`)
}

defineExpose({ reload: loadAll })
</script>

<template>
  <div class="releases-wrap">
    <div class="rel-head">
      <div>
        <strong>版本发布与质量门禁中心</strong>
        <span class="sub-tip">统一消费项目质量门禁真源（tm.quality_gate.default）与确定性可选自动化绑定</span>
      </div>
      <a-space>
        <a-button size="small" @click="router.push({ path: '/testing/plans', query: { project_id: projectId, create: '1' } })">
          <template #icon><RocketOutlined /></template>一键建测试计划
        </a-button>
        <a-button v-if="canManage" type="primary" size="small" @click="openCreate">
          <template #icon><PlusOutlined /></template>新建版本
        </a-button>
      </a-space>
    </div>

    <a-spin :spinning="loading">
      <a-empty v-if="!versions.length" description="当前项目暂无版本，点击右上角新建首个发布版本" />
      <div v-else class="version-cards">
        <div v-for="v in versions" :key="v.id" class="ver-card">
          <div class="vc-top">
            <div class="vc-title">
              <span class="ver-num">{{ v.version_number }}</span>
              <span class="ver-name">{{ v.version_name }}</span>
              <a-tag :color="v.status === 'published' ? 'green' : v.status === 'in_progress' ? 'blue' : 'default'">
                {{ v.status === 'published' ? '已发布' : v.status === 'in_progress' ? '进行中' : '新建' }}
              </a-tag>
              <a-tag v-if="v.gate_override_json" color="orange">已特批放行</a-tag>
              <a-tag v-if="v.git_tag" color="geekblue">{{ v.git_tag }}</a-tag>
            </div>
            <a-space>
              <a-button size="small" type="primary" ghost @click="openGateCheck(v)">
                <template #icon><SafetyCertificateOutlined /></template>发布门禁体检
              </a-button>
              <a-button size="small" @click="openReleaseNotes(v)">
                <template #icon><FileTextOutlined /></template>Release Notes
              </a-button>
              <a-button v-if="canManage" size="small" @click="openEdit(v)">
                <template #icon><EditOutlined /></template>编辑
              </a-button>
            </a-space>
          </div>
          <div class="vc-meta">
            <a-tag
              v-if="(v.requirement_metrics?.total || 0) > 0"
              :color="v.requirement_metrics!.accepted === v.requirement_metrics!.total ? 'success' : 'processing'"
              style="cursor: pointer; margin: 0"
              title="点击查看本版本关联需求列表"
              @click="emit('navigate-tab', 'work_items', { sub: 'requirements', version_id: v.id })"
            >
              交付需求：已验收 {{ v.requirement_metrics!.accepted }}/{{ v.requirement_metrics!.total }}
            </a-tag>
            <span
              v-else
              class="req-empty-link"
              style="cursor: pointer; color: #60a5fa"
              @click="emit('navigate-tab', 'work_items', { sub: 'requirements', version_id: v.id })"
            >
              交付需求：0（去关联）
            </span>
            <span>计划发版：<b>{{ v.target_release_date || '未设' }}</b></span>
            <span>实际发版：<b>{{ v.actual_release_date || '-' }}</b></span>
            <span>PM：{{ v.project_manager || '-' }}</span>
            <span>开发负责人：{{ v.dev_manager || '-' }}</span>
            <span>测试负责人：{{ v.test_manager || '-' }}</span>
            <span>
              已绑定自动化：接口 {{ v.bound_automation_json?.api_plan_ids?.length || 0 }} / UI {{ v.bound_automation_json?.ui_task_ids?.length || 0 }} / 视觉对比 {{ v.bound_automation_json?.ui_comparison_ids?.length || 0 }}
            </span>
          </div>
          <div v-if="v.gate_override_json" class="override-audit-note">
            特批审计：{{ v.gate_override_json.actor_name }} 于 {{ dayjs(v.gate_override_json.overridden_at).format('YYYY-MM-DD HH:mm') }} 特批放行 —— 原因：{{ v.gate_override_json.reason }}
          </div>
        </div>
      </div>
    </a-spin>

    <!-- 质量门禁体检抽屉 -->
    <a-drawer
      v-model:open="gateDrawerOpen"
      :title="activeVersion ? `发布质量门禁体检 · ${activeVersion.version_number}` : '发布门禁体检'"
      width="680"
      destroy-on-close
    >
      <a-spin :spinning="gateLoading">
        <template v-if="gateReport">
          <a-alert
            :type="gateReport.overall_passed ? 'success' : 'error'"
            show-icon
            style="margin-bottom: 14px"
            :message="gateReport.overall_passed ? '全部生效质量门禁已通过（全绿），具备发布条件！' : `存在 ${gateReport.failed_count} 项门禁未达标（红灯），默认软阻断发布`"
          >
            <template #action>
              <a-button
                v-if="canManage && activeVersion?.status !== 'published'"
                type="primary"
                size="small"
                :danger="!gateReport.overall_passed"
                :loading="publishing"
                @click="gateReport.overall_passed ? handlePublish(false) : (overrideOpen = true)"
              >
                {{ gateReport.overall_passed ? '正式发布版本' : '管理员特批放行' }}
              </a-button>
            </template>
          </a-alert>

          <div class="gate-list">
            <div v-for="c in gateReport.checks" :key="c.key" class="gate-row" :class="`g-${c.status}`">
              <div class="gr-left">
                <CheckCircleFilled v-if="c.status === 'pass'" style="color: #10b981; font-size: 16px" />
                <CloseCircleFilled v-else-if="c.status === 'fail'" style="color: #ef4444; font-size: 16px" />
                <MinusCircleOutlined v-else style="color: #94a3b8; font-size: 16px" />
                <div>
                  <div class="gr-label">{{ c.label }}</div>
                  <div class="gr-detail">{{ c.detail }}</div>
                </div>
              </div>
              <div class="gr-right">
                <span class="gr-actual">{{ c.actual }}</span>
                <span v-if="c.threshold" class="gr-th">要求 {{ c.threshold }}</span>
              </div>
            </div>
          </div>

          <!-- 本版本关联需求验收清单 -->
          <div v-if="gateReport.requirement_metrics?.items?.length" class="linked-tm-box">
            <div class="ltb-title">
              本版本关联需求交付概况（已验收 {{ gateReport.requirement_metrics.accepted }} / {{ gateReport.requirement_metrics.total }}）
            </div>
            <div class="ltb-chips">
              <a-tag
                v-for="rq in gateReport.requirement_metrics.items"
                :key="rq.id"
                :color="rq.is_accepted ? 'green' : rq.status === 'testing' ? 'purple' : 'blue'"
                style="cursor: pointer"
                @click="gateDrawerOpen = false; emit('open-work-item', 'requirement', rq.id)"
              >
                {{ rq.is_accepted ? '✓' : '·' }} {{ rq.req_code }} {{ rq.title }}
              </a-tag>
            </div>
          </div>

          <!-- 关联测试计划与多端轮次直达 -->
          <div v-if="gateReport.testing_metrics?.plans?.length || gateReport.testing_metrics?.suites?.length" class="linked-tm-box">
            <div class="ltb-title">关联测试计划与多端轮次</div>
            <div class="ltb-chips">
              <a-tag
                v-for="p in gateReport.testing_metrics.plans || []"
                :key="p.id"
                color="purple"
                style="cursor: pointer"
                @click="goTestPlan(p.id)"
              >
                📋 {{ p.plan_code }} {{ p.name }}
              </a-tag>
              <a-tag
                v-for="s in gateReport.testing_metrics.suites || []"
                :key="s.id"
                color="blue"
                style="cursor: pointer"
                @click="goTestSuite(s.id)"
              >
                🔄 R{{ s.round_no }} {{ s.name }} (通过率 {{ s.stats?.pass_rate ?? 0 }}%)
              </a-tag>
            </div>
          </div>

          <!-- 发布检查清单交互 -->
          <div v-if="activeVersion?.release_checklist?.length" class="linked-tm-box">
            <div class="ltb-title">发布检查清单（Checklist）</div>
            <div v-for="chk in activeVersion.release_checklist" :key="chk.id" style="margin-bottom: 6px">
              <a-checkbox
                :checked="Boolean(chk.done)"
                :disabled="!canManage"
                @change="(e: any) => toggleVersionChecklist(chk.id, e.target.checked)"
              >
                {{ chk.title }}
                <a-tag v-if="chk.required" size="small" color="red" style="margin-left: 6px">必选</a-tag>
              </a-checkbox>
            </div>
          </div>
        </template>
      </a-spin>
    </a-drawer>

    <!-- 新建/编辑版本弹窗（含确定性可选自动化绑定） -->
    <a-modal
      v-model:open="formOpen"
      :title="editingId ? '编辑版本与确定性自动化绑定' : '新建发布版本'"
      width="640px"
      :confirm-loading="saving"
      @ok="saveVersion"
    >
      <a-form layout="vertical">
        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px">
          <a-form-item label="版本号" required>
            <a-input v-model:value="form.version_number" placeholder="如 v2.4.0" />
          </a-form-item>
          <a-form-item label="版本名称" required>
            <a-input v-model:value="form.version_name" placeholder="如 Q1 融合大版本" />
          </a-form-item>
          <a-form-item label="计划发版日">
            <a-input v-model:value="form.target_release_date" type="date" />
          </a-form-item>
          <a-form-item label="Git Tag / 发布分支">
            <a-input v-model:value="form.git_tag" placeholder="如 release/v2.4.0" />
          </a-form-item>
          <a-form-item label="项目经理">
            <a-select v-model:value="form.pm_id" allow-clear show-search option-filter-prop="label">
              <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="开发负责人">
            <a-select v-model:value="form.dev_lead_id" allow-clear show-search option-filter-prop="label">
              <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="测试负责人">
            <a-select v-model:value="form.test_lead_id" allow-clear show-search option-filter-prop="label">
              <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">{{ u.full_name || u.username }}</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="状态（发版请通过质量门禁体检发布）">
            <a-select v-model:value="form.status" :disabled="editingWasPublished">
              <a-select-option value="new">新建</a-select-option>
              <a-select-option value="in_progress">进行中</a-select-option>
              <a-select-option v-if="editingWasPublished" value="published">已发布（已锁）</a-select-option>
            </a-select>
          </a-form-item>
        </div>

        <a-form-item label="确定性可选绑定 · 接口测试计划（未绑定则门禁自动跳过）">
          <a-select v-model:value="form.api_plan_ids" mode="multiple" allow-clear show-search option-filter-prop="label" placeholder="按需勾选大项目或指定回归接口计划">
            <a-select-option v-for="p in autoOptions.api_plans" :key="p.id" :value="p.id" :label="p.name">
              {{ p.name }} ({{ p.plan_type }})
            </a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="确定性可选绑定 · UI 自动化任务（未绑定则门禁自动跳过）">
          <a-select v-model:value="form.ui_task_ids" mode="multiple" allow-clear show-search option-filter-prop="label" placeholder="按需勾选确定性 UI 回归任务">
            <a-select-option v-for="t in autoOptions.ui_tasks" :key="t.id" :value="t.id" :label="t.name">
              {{ t.name }}
            </a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="确定性可选绑定 · UI 视觉对比任务（可选）">
          <a-select v-model:value="form.ui_comparison_ids" mode="multiple" allow-clear show-search option-filter-prop="label" placeholder="按需勾选 UI 视觉走查对比任务">
            <a-select-option v-for="c in autoOptions.ui_comparisons" :key="c.id" :value="c.id" :label="c.name">
              {{ c.name }}
            </a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="发布检查清单（每行一条）">
          <a-textarea v-model:value="form.checklist_text" :rows="3" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 管理员特批放行弹窗 -->
    <a-modal
      v-model:open="overrideOpen"
      title="质量门禁红灯 · 管理员特批放行确认"
      :confirm-loading="publishing"
      ok-text="确认特批放行并留审计"
      ok-type="danger"
      @ok="handlePublish(true)"
    >
      <a-alert
        type="warning"
        show-icon
        style="margin-bottom: 12px"
        message="特批放行后将永久冻结当前红灯门禁快照写入审计流，并自动经飞书通知项目 PM 与测试负责人。"
      />
      <a-textarea
        v-model:value="overrideReason"
        :rows="4"
        placeholder="请详细说明特批放行原因及后续兜底补救措施（不少于 10 字）"
      />
    </a-modal>

    <!-- AI Release Notes 弹窗 -->
    <a-modal v-model:open="notesOpen" title="版本发布说明（Release Notes）" width="720px" :footer="null">
      <div style="display: flex; justify-content: space-between; margin-bottom: 10px">
        <a-space>
          <a-button size="small" type="primary" ghost :loading="notesLoading" @click="runAiReleaseNotes(true)">
            AI 一键起草/润色
          </a-button>
          <a-button size="small" @click="copyNotes"><CopyOutlined /> 复制 Markdown</a-button>
        </a-space>
        <a-button v-if="canManage" type="primary" size="small" @click="saveReleaseNotes">保存到版本</a-button>
      </div>
      <a-spin :spinning="notesLoading">
        <a-textarea v-model:value="notesMd" :rows="14" style="font-family: ui-monospace, monospace" />
      </a-spin>
    </a-modal>
  </div>
</template>

<style scoped>
.releases-wrap {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.rel-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  color: rgba(255, 255, 255, 0.92);
}
.sub-tip {
  margin-left: 10px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.5);
}
.version-cards {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.ver-card {
  background: #1f1f1f;
  border: 1px solid #303030;
  border-radius: 10px;
  padding: 14px 16px;
}
.vc-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 8px;
}
.vc-title {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.ver-num {
  font-family: ui-monospace, monospace;
  font-weight: 700;
  font-size: 15px;
  color: #60a5fa;
}
.ver-name {
  font-weight: 600;
  color: rgba(255, 255, 255, 0.92);
}
.vc-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.65);
}
.vc-meta b {
  color: rgba(255, 255, 255, 0.9);
}
.override-audit-note {
  margin-top: 8px;
  padding: 6px 10px;
  background: rgba(245, 158, 11, 0.14);
  border: 1px solid rgba(245, 158, 11, 0.4);
  border-radius: 6px;
  font-size: 12px;
  color: #fbbf24;
}
.gate-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-bottom: 16px;
}
.gate-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 10px 12px;
  border: 1px solid #303030;
  border-radius: 8px;
  background: #262626;
}
.gate-row.g-fail {
  border-color: rgba(239, 68, 68, 0.45);
  background: rgba(239, 68, 68, 0.12);
}
.gate-row.g-skipped {
  opacity: 0.72;
  background: rgba(255, 255, 255, 0.03);
}
.gr-left {
  display: flex;
  align-items: center;
  gap: 10px;
}
.gr-label {
  font-weight: 600;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.92);
}
.gr-detail {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.55);
}
.gr-right {
  text-align: right;
}
.gr-actual {
  display: block;
  font-weight: 700;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.92);
}
.gr-th {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.5);
}
.linked-tm-box {
  margin-top: 12px;
  padding: 12px;
  background: rgba(255, 255, 255, 0.04);
  border: 1px solid #303030;
  border-radius: 8px;
}
.ltb-title {
  font-weight: 600;
  font-size: 13px;
  margin-bottom: 8px;
  color: rgba(255, 255, 255, 0.9);
}
.ltb-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
</style>
