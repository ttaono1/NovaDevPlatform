<script setup lang="ts">
/**
 * 项目工作台 · 成员权限、可见性、质量门禁 UI 与变更审计 Tab（ProjectMembersSettingsTab）
 */
import { onMounted, ref, watch } from 'vue'
import { message, Modal } from 'ant-design-vue'
import {
  DeleteOutlined,
  HistoryOutlined,
  LockOutlined,
  PlusOutlined,
  SafetyCertificateOutlined,
  SaveOutlined,
  UnlockOutlined,
} from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import {
  projectWorkspaceApi,
  type ProjectMemberItem,
} from '@/modules/projects/api/projectApi'
import { ProjectStatus } from '@/types'

const props = defineProps<{
  projectId: string
  project: any
  canManage: boolean
  isOwnerOrSuper: boolean
  users: Array<{ id: string; username: string; full_name?: string | null }>
}>()

const emit = defineEmits<{ (e: 'changed'): void }>()

const subSection = ref<'members' | 'gate' | 'governance'>('members')

const DEFAULT_AUTOMATION: Record<string, boolean> = {
  p0_auto_blocker: true,
  submit_test_notify_qa: true,
  milestone_overdue_daily_alert: true,
  report_go_release_ready: true,
  milestone_auto_actual_dates: true,
  sprint_burndown_alert: true,
  weekly_pulse_reminder: false,
}
const automationConfig = ref<Record<string, boolean>>({ ...DEFAULT_AUTOMATION })
const savingAutomation = ref(false)
const AUTOMATION_RULE_ITEMS = [
  { key: 'p0_auto_blocker', title: 'P0 致命缺陷自动登记为阻塞问题', desc: '项目内新增 P0/致命缺陷时，自动在风险与阻塞跟进中登记高优阻塞项并触发健康灯评估。' },
  { key: 'submit_test_notify_qa', title: '提测节点启动/完成自动通知测试负责人', desc: '阶段节点中联调提测状态流转时，通过站内信+飞书通知测试负责人准备首轮冒烟。' },
  { key: 'milestone_overdue_daily_alert', title: '阶段节点与高优风险到期每日聚合提醒', desc: '纳入统一通知中心每日汇总，防高频单条刷屏（归档/暂停项目自动静默）。' },
  { key: 'report_go_release_ready', title: '测试报告签发 GO 且 0 高危缺陷触发可发版提醒', desc: '测试报告发布 Go 结论且无未闭环 P0/P1 时，自动提醒 PM 前往发版中心体检发布。' },
  { key: 'milestone_auto_actual_dates', title: '节点状态流转自动回填实际起止时间', desc: '阶段节点进入进行中或完成态时，自动填充实际开始与完成日期。' },
  { key: 'sprint_burndown_alert', title: '迭代燃尽滞后 >20% 每日告警', desc: '每日 23:55 冻结燃尽快照，若进行中迭代剩余工时落后理想线超过 20% 则自动告警。' },
  { key: 'weekly_pulse_reminder', title: '每周五项目周报发送提醒', desc: '每周五在待办汇总中提醒项目管理员一键定稿并推送项目周报。' },
]
const loading = ref(false)
const members = ref<ProjectMemberItem[]>([])
const activities = ref<any[]>([])
const activityFilter = ref<string | undefined>(undefined)
const activityActorFilter = ref<string | undefined>(undefined)

// 添加成员 / 批量导入 / 移交所有者
const addUserId = ref<string | undefined>(undefined)
const addRole = ref<string>('member')
const addTitles = ref<string[]>([])
const batchOpen = ref(false)
const batchUserIds = ref<string[]>([])
const batchRole = ref<string>('member')
const batchSaving = ref(false)
const transferOpen = ref(false)
const transferTargetId = ref<string | undefined>(undefined)
const transferSaving = ref(false)

// 质量门禁可视化配置 UI（统一真源 tm.quality_gate.default）
const gateConfig = ref<Record<string, any>>({
  max_open_p0: 0,
  max_open_p1: 0,
  min_execution_rate: 100,
  min_pass_rate: 95,
  max_blocked_cases: 0,
  max_ai_pending_review: 0,
  require_self_test_accepted: false,
  require_report_go: false,
  require_requirements_accepted: false,
  min_api_pass_rate: 98,
  min_ui_pass_rate: 90,
  require_checklist_done: true,
})
const gateScopeMatched = ref<string | null>(null)
const boundApiPlanIds = ref<string[]>([])
const boundUiTaskIds = ref<string[]>([])
const boundUiComparisonIds = ref<string[]>([])
const autoOptions = ref<{ api_plans: any[]; ui_tasks: any[]; ui_comparisons: any[] }>({
  api_plans: [],
  ui_tasks: [],
  ui_comparisons: [],
})
const savingGate = ref(false)
const savingMode = ref(false)

// 治理操作：锁基线 / 另存模板
const baselineReason = ref('')
const tplName = ref('')
const tplDesc = ref('')

const ROLE_OPTIONS = [
  { value: 'project_owner', label: '项目所有者 (Owner)' },
  { value: 'project_admin', label: '项目管理员 (Admin)' },
  { value: 'member', label: '项目成员 (Member)' },
  { value: 'viewer', label: '只读成员 (Viewer)' },
]
const TITLE_OPTIONS = [
  { value: 'pm', label: 'PM 项目经理' },
  { value: 'po', label: 'PO 产品负责人' },
  { value: 'dev_lead', label: 'DevLead 开发负责人' },
  { value: 'test_lead', label: 'TestLead 测试负责人' },
]

async function loadAll() {
  if (!props.projectId) return
  loading.value = true
  try {
    const [mList, gData, aOpts, acts] = await Promise.all([
      projectWorkspaceApi.listMembers(props.projectId),
      projectWorkspaceApi.getQualityGateConfig(props.projectId),
      projectWorkspaceApi.listAutomationOptions().catch(() => ({ api_plans: [], ui_tasks: [], ui_comparisons: [] })),
      projectWorkspaceApi.listActivities(props.projectId, {
        action_type: activityFilter.value,
        actor_id: activityActorFilter.value,
        limit: 80,
      }),
    ])
    members.value = mList
    gateConfig.value = { ...gateConfig.value, ...(gData.effective || {}) }
    gateScopeMatched.value = gData.matched_scope
    boundApiPlanIds.value = [...(gData.bound_automation_json?.api_plan_ids || [])]
    boundUiTaskIds.value = [...(gData.bound_automation_json?.ui_task_ids || [])]
    boundUiComparisonIds.value = [...(gData.bound_automation_json?.ui_comparison_ids || [])]
    autoOptions.value = aOpts
    activities.value = acts
    automationConfig.value = {
      ...DEFAULT_AUTOMATION,
      ...(props.project?.automation_config_json || {}),
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载项目设置失败')
  } finally {
    loading.value = false
  }
}

watch(() => props.projectId, loadAll)
watch(
  () => props.project?.automation_config_json,
  (cfg) => {
    automationConfig.value = { ...DEFAULT_AUTOMATION, ...(cfg || {}) }
  },
  { deep: true }
)
onMounted(loadAll)

async function handleBatchImport() {
  if (!batchUserIds.value.length) {
    message.warning('请至少选择一名用户')
    return
  }
  batchSaving.value = true
  try {
    const res: any = await projectWorkspaceApi.batchImportMembers(props.projectId, {
      user_ids: batchUserIds.value,
      role: batchRole.value,
    })
    message.success(`批量导入完成：新增 ${res.added_count ?? res.added ?? batchUserIds.value.length} 人`)
    batchOpen.value = false
    batchUserIds.value = []
    await loadAll()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '批量导入失败')
  } finally {
    batchSaving.value = false
  }
}

async function handleTransferOwner() {
  if (!transferTargetId.value) {
    message.warning('请选择新的项目所有者')
    return
  }
  transferSaving.value = true
  try {
    await projectWorkspaceApi.transferOwner(props.projectId, transferTargetId.value)
    message.success('项目所有者已移交，原所有者自动降为项目管理员')
    transferOpen.value = false
    transferTargetId.value = undefined
    await loadAll()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '移交失败')
  } finally {
    transferSaving.value = false
  }
}

async function handleManagementModeChange(mode: string) {
  savingMode.value = true
  try {
    await projectWorkspaceApi.updateProject(props.projectId, { management_mode: mode })
    message.success('项目管理模式已更新')
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '更新管理模式失败')
  } finally {
    savingMode.value = false
  }
}

async function handleAddMember() {
  if (!addUserId.value) {
    message.warning('请选择要添加的成员')
    return
  }
  try {
    await projectWorkspaceApi.addMember(props.projectId, {
      user_id: addUserId.value,
      role: addRole.value,
      titles: addTitles.value,
    })
    message.success('成员已加入项目')
    addUserId.value = undefined
    addTitles.value = []
    await loadAll()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '添加成员失败')
  }
}

async function handleUpdateMember(m: ProjectMemberItem, patch: { role?: string; titles?: string[] }) {
  try {
    await projectWorkspaceApi.updateMember(props.projectId, m.user_id, patch)
    message.success('成员权限已更新')
    await loadAll()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '更新失败')
  }
}

function handleRemoveMember(m: ProjectMemberItem) {
  Modal.confirm({
    title: `移除成员「${m.user?.full_name || m.user?.username}」？`,
    okType: 'danger',
    onOk: async () => {
      try {
        await projectWorkspaceApi.removeMember(props.projectId, m.user_id)
        message.success('已移除成员')
        await loadAll()
        emit('changed')
      } catch (e: any) {
        message.error(e?.response?.data?.detail || '移除失败')
      }
    },
  })
}

async function handleVisibilityChange(vis: 'open' | 'members_only') {
  try {
    await projectWorkspaceApi.updateVisibility(props.projectId, vis)
    message.success(
      vis === 'members_only'
        ? '已切换为「仅成员可见」：全平台 5 域与 AI 检索权限缓存已即时收口！'
        : '已切换为「全租户公开可见」'
    )
    await loadAll()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '切换可见性失败')
  }
}

async function handleSaveGateConfig() {
  savingGate.value = true
  try {
    await projectWorkspaceApi.updateQualityGateConfig(props.projectId, {
      config: gateConfig.value,
      bound_automation_json: {
        api_plan_ids: boundApiPlanIds.value,
        ui_task_ids: boundUiTaskIds.value,
        ui_comparison_ids: boundUiComparisonIds.value,
      },
    })
    message.success('统一质量门禁配置已保存（测试管理报告与版本发布门禁同步生效）')
    await loadAll()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '保存门禁配置失败')
  } finally {
    savingGate.value = false
  }
}

async function handleLockBaseline(resetExisting: boolean) {
  if (resetExisting && !baselineReason.value.trim()) {
    message.warning('重设已锁定基线必须填写原因')
    return
  }
  try {
    const res = await projectWorkspaceApi.lockBaseline(props.projectId, {
      reset_existing: resetExisting,
      reason: baselineReason.value.trim() || undefined,
    })
    message.success(`基线已${resetExisting ? '重设' : '锁定'}（共锁定 ${res.milestones_locked} 个里程碑）`)
    baselineReason.value = ''
    await loadAll()
    emit('changed')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '基线操作失败')
  }
}

async function handleSaveTemplate() {
  if (!tplName.value.trim()) {
    message.warning('请输入模板名称')
    return
  }
  try {
    await projectWorkspaceApi.saveAsTemplate(props.projectId, {
      name: tplName.value.trim(),
      description: tplDesc.value.trim() || undefined,
    })
    message.success('已将本项目里程碑与规则另存为项目模板')
    tplName.value = ''
    tplDesc.value = ''
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '另存模板失败')
  }
}

async function handleLifecycleStatus(nextStatus: ProjectStatus, label: string) {
  Modal.confirm({
    title: `确认将项目设为「${label}」？`,
    content:
      nextStatus === ProjectStatus.ARCHIVED
        ? '归档后项目进入只读冻结态，不再触发逾期提醒且自动从活跃列表与负载视图中隐藏（所有者可随时恢复）。'
        : undefined,
    onOk: async () => {
      try {
        await projectWorkspaceApi.updateProject(props.projectId, { status: nextStatus })
        message.success(`项目已设为${label}`)
        await loadAll()
        emit('changed')
      } catch (e: any) {
        message.error(e?.response?.data?.detail || `设置项目状态失败`)
      }
    },
  })
}

async function handleToggleAutomationRule(key: string, checked: boolean) {
  const prev = automationConfig.value[key]
  automationConfig.value[key] = checked
  savingAutomation.value = true
  try {
    await projectWorkspaceApi.updateProject(props.projectId, {
      automation_config_json: automationConfig.value,
    })
    message.success('协同规则已实时生效')
    emit('changed')
  } catch (e: any) {
    automationConfig.value[key] = prev
    message.error(e?.response?.data?.detail || '更新规则失败')
  } finally {
    savingAutomation.value = false
  }
}

async function reloadActivities() {
  try {
    activities.value = await projectWorkspaceApi.listActivities(props.projectId, {
      action_type: activityFilter.value,
      actor_id: activityActorFilter.value,
      limit: 80,
    })
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '刷新操作记录失败')
  }
}

defineExpose({ reload: loadAll })
</script>

<template>
  <div class="settings-wrap">
    <a-segmented
      v-model:value="subSection"
      :options="[
        { label: '成员与可见性', value: 'members' },
        { label: '质量门禁与自动化', value: 'gate' },
        { label: '项目治理与审计', value: 'governance' },
      ]"
    />

    <!-- 1. 成员与可见性 -->
    <div v-if="subSection === 'members'" class="panel-card">
      <div class="vis-banner">
        <div>
          <div class="vb-title">
            <LockOutlined v-if="project?.visibility === 'members_only'" style="color: #f87171" />
            <UnlockOutlined v-else style="color: #10b981" />
            项目数据可见性：
            <strong>{{ project?.visibility === 'members_only' ? '仅项目成员可见（已隔离）' : '全租户公开可见（默认）' }}</strong>
          </div>
          <div class="vb-sub">
            切换为「仅成员可见」后，项目及其下工作项、测试计划/报告、接口计划与 AI 代码仓检索立即按成员列表收口（系统超管全局穿透兜底）。
          </div>
        </div>
        <a-radio-group
          :value="project?.visibility || 'open'"
          button-style="solid"
          size="small"
          :disabled="!canManage"
          @change="(e: any) => handleVisibilityChange(e.target.value)"
        >
          <a-radio-button value="open">全租户公开</a-radio-button>
          <a-radio-button value="members_only">仅成员可见</a-radio-button>
        </a-radio-group>
      </div>

      <div v-if="canManage" class="add-member-bar">
        <a-select
          v-model:value="addUserId"
          show-search
          option-filter-prop="label"
          placeholder="选择成员加入项目"
          style="width: 220px"
        >
          <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
            {{ u.full_name || u.username }} ({{ u.username }})
          </a-select-option>
        </a-select>
        <a-select v-model:value="addRole" style="width: 185px" :options="ROLE_OPTIONS" />
        <a-select
          v-model:value="addTitles"
          mode="multiple"
          placeholder="可选业务职能标签"
          style="min-width: 200px"
          :options="TITLE_OPTIONS"
        />
        <a-button type="primary" @click="handleAddMember">
          <template #icon><PlusOutlined /></template>添加成员
        </a-button>
        <a-button @click="batchOpen = true">批量导入</a-button>
        <a-button v-if="isOwnerOrSuper" danger ghost @click="transferOpen = true">移交所有者</a-button>
      </div>

      <a-table :data-source="members" :loading="loading" row-key="id" size="small" :pagination="false">
        <a-table-column title="成员" key="user">
          <template #default="{ record }">
            <strong>{{ record.user?.full_name || record.user?.username }}</strong>
            <span style="color: #94a3b8; margin-left: 6px">{{ record.user?.username }}</span>
            <a-tag v-if="record.user?.is_superuser" color="purple" size="small" style="margin-left: 6px">系统超管</a-tag>
          </template>
        </a-table-column>
        <a-table-column title="项目权限等级（决定治理权）" key="role" width="210">
          <template #default="{ record }">
            <a-select
              :value="record.role"
              size="small"
              style="width: 185px"
              :disabled="!canManage || (record.role === 'project_owner' && !isOwnerOrSuper)"
              :options="ROLE_OPTIONS"
              @change="(val: any) => handleUpdateMember(record, { role: String(val) })"
            />
          </template>
        </a-table-column>
        <a-table-column title="业务职能标签（派单 / @通知）" key="titles">
          <template #default="{ record }">
            <a-select
              :value="record.titles || []"
              mode="multiple"
              size="small"
              style="width: 260px"
              :disabled="!canManage"
              :options="TITLE_OPTIONS"
              placeholder="无职能标签"
              @change="(val: any) => handleUpdateMember(record, { titles: val })"
            />
          </template>
        </a-table-column>
        <a-table-column title="操作" key="action" width="80">
          <template #default="{ record }">
            <a-button
              v-if="canManage"
              type="link"
              size="small"
              danger
              @click="handleRemoveMember(record)"
            >
              <DeleteOutlined />
            </a-button>
          </template>
        </a-table-column>
      </a-table>
    </div>

    <!-- 2. 统一质量门禁可视化配置 UI -->
    <div v-else-if="subSection === 'gate'" class="panel-card">
      <div class="sec-head">
        <div>
          <SafetyCertificateOutlined style="color: #60a5fa" />
          <strong> 项目统一质量门禁与自动化</strong>
          <a-tag color="blue" style="margin-left: 8px">单一真源：tm.quality_gate.default（当前命中：{{ gateScopeMatched || '平台默认' }}）</a-tag>
          <a-tag v-if="!canManage" color="default" style="margin-left: 6px">只读浏览（仅项目管理员可修改）</a-tag>
        </div>
        <a-button v-if="canManage" type="primary" :loading="savingGate" @click="handleSaveGateConfig">
          <template #icon><SaveOutlined /></template>保存门禁阈值与自动化绑定
        </a-button>
      </div>
      <div class="gate-grid">
        <a-form-item label="P0 致命缺陷上限（个）">
          <a-input-number v-model:value="gateConfig.max_open_p0" :min="0" :disabled="!canManage" style="width: 100%" />
        </a-form-item>
        <a-form-item label="P1 严重缺陷上限（个）">
          <a-input-number v-model:value="gateConfig.max_open_p1" :min="0" :disabled="!canManage" style="width: 100%" />
        </a-form-item>
        <a-form-item label="手工用例最低执行率（%）">
          <a-input-number v-model:value="gateConfig.min_execution_rate" :min="0" :max="100" :disabled="!canManage" style="width: 100%" />
        </a-form-item>
        <a-form-item label="手工用例最低通过率（%）">
          <a-input-number v-model:value="gateConfig.min_pass_rate" :min="0" :max="100" :disabled="!canManage" style="width: 100%" />
        </a-form-item>
        <a-form-item label="阻塞用例上限（条）">
          <a-input-number v-model:value="gateConfig.max_blocked_cases" :min="0" :disabled="!canManage" style="width: 100%" />
        </a-form-item>
        <a-form-item label="AI 待复核用例上限（条）">
          <a-input-number v-model:value="gateConfig.max_ai_pending_review" :min="0" :disabled="!canManage" style="width: 100%" />
        </a-form-item>
        <a-form-item label="已绑定接口自动化最低通过率（%）">
          <a-input-number v-model:value="gateConfig.min_api_pass_rate" :min="0" :max="100" :disabled="!canManage" style="width: 100%" />
        </a-form-item>
        <a-form-item label="已绑定 UI 自动化最低通过率（%）">
          <a-input-number v-model:value="gateConfig.min_ui_pass_rate" :min="0" :max="100" :disabled="!canManage" style="width: 100%" />
        </a-form-item>
      </div>
      <a-space size="large" wrap style="margin-bottom: 16px">
        <a-checkbox v-model:checked="gateConfig.require_requirements_accepted" :disabled="!canManage">要求版本关联需求全部验收通过（默认不硬拦）</a-checkbox>
        <a-checkbox v-model:checked="gateConfig.require_self_test_accepted" :disabled="!canManage">强制要求研发自测单全部验收</a-checkbox>
        <a-checkbox v-model:checked="gateConfig.require_report_go" :disabled="!canManage">强制要求已签发测试报告结论为 Go</a-checkbox>
        <a-checkbox v-model:checked="gateConfig.require_checklist_done" :disabled="!canManage">强制要求发布 Checklist 必选项全部勾选</a-checkbox>
      </a-space>

      <a-divider>项目默认 · 确定性可选自动化绑定（未绑定则发版门禁自动跳过）</a-divider>
      <div style="display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px">
        <a-form-item label="绑定接口测试计划">
          <a-select v-model:value="boundApiPlanIds" mode="multiple" allow-clear show-search option-filter-prop="label" :disabled="!canManage" placeholder="按需勾选接口回归计划">
            <a-select-option v-for="p in autoOptions.api_plans" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="绑定 UI 自动化任务">
          <a-select v-model:value="boundUiTaskIds" mode="multiple" allow-clear show-search option-filter-prop="label" :disabled="!canManage" placeholder="按需勾选 UI 自动化任务">
            <a-select-option v-for="t in autoOptions.ui_tasks" :key="t.id" :value="t.id" :label="t.name">{{ t.name }}</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="绑定 UI 视觉对比任务">
          <a-select v-model:value="boundUiComparisonIds" mode="multiple" allow-clear show-search option-filter-prop="label" :disabled="!canManage" placeholder="按需勾选 UI 视觉走查任务">
            <a-select-option v-for="c in autoOptions.ui_comparisons" :key="c.id" :value="c.id" :label="c.name">{{ c.name }}</a-select-option>
          </a-select>
        </a-form-item>
      </div>

      <a-divider>项目协同自动化规则（切换开关即刻生效 · 归档/暂停项目自动静默）</a-divider>
      <div style="display: flex; flex-direction: column; gap: 10px">
        <div
          v-for="rule in AUTOMATION_RULE_ITEMS"
          :key="rule.key"
          class="auto-rule-row"
        >
          <div>
            <div class="ar-title">{{ rule.title }}</div>
            <div class="ar-desc">{{ rule.desc }}</div>
          </div>
          <a-switch
            :checked="Boolean(automationConfig[rule.key])"
            :loading="savingAutomation"
            :disabled="!canManage"
            @change="(val: any) => handleToggleAutomationRule(rule.key, Boolean(val))"
          />
        </div>
      </div>
    </div>

    <!-- 3. 项目治理与审计（合并模式/基线/模板/生命周期 + Append-Only 变更审计流） -->
    <div v-else class="panel-card">
      <div class="gov-block">
        <h4>项目管理模式（控制敏捷迭代轨与看板视图显隐）</h4>
        <p class="vb-sub">切换为「看板模式」时，综合计划默认隐藏开发迭代冲刺视图，更适合轻量持续交付团队。</p>
        <a-radio-group
          :value="project?.management_mode || 'scrum'"
          button-style="solid"
          size="small"
          :disabled="!canManage || savingMode"
          @change="(e: any) => handleManagementModeChange(e.target.value)"
        >
          <a-radio-button value="scrum">敏捷迭代 (Scrum)</a-radio-button>
          <a-radio-button value="milestone">阶段里程碑 (Milestone)</a-radio-button>
          <a-radio-button value="kanban">持续看板 (Kanban)</a-radio-button>
        </a-radio-group>
      </div>

      <a-divider />
      <div class="gov-block">
        <h4>排期基线锁定（防改日期抹平延期）</h4>
        <p class="vb-sub">
          当前锁定基线：<strong>{{ project?.baseline_end_date || '尚未锁定' }}</strong>
          <span v-if="project?.baseline_locked_at">（锁定于 {{ dayjs(project.baseline_locked_at).format('YYYY-MM-DD HH:mm') }}）</span>
        </p>
        <div v-if="canManage" style="display: flex; gap: 8px; flex-wrap: wrap">
          <a-input v-model:value="baselineReason" placeholder="锁定备注 / 重设基线原因（重设必填）" style="width: 320px" />
          <a-button v-if="!project?.baseline_end_date" type="primary" @click="handleLockBaseline(false)">
            <LockOutlined /> 一键锁定项目与里程碑基线
          </a-button>
          <a-button v-else @click="handleLockBaseline(true)">重设基线（记入审计）</a-button>
        </div>
      </div>

      <a-divider />
      <div class="gov-block">
        <h4>将当前项目阶段结构另存为复用模板</h4>
        <div v-if="canManage" style="display: flex; gap: 8px; flex-wrap: wrap">
          <a-input v-model:value="tplName" placeholder="模板名称，如：移动端双周大版本标准模板" style="width: 280px" />
          <a-input v-model:value="tplDesc" placeholder="模板说明（可选）" style="width: 260px" />
          <a-button type="primary" ghost @click="handleSaveTemplate">存为项目模板</a-button>
        </div>
        <p v-else class="vb-sub">仅项目管理员可将当前项目另存为模板。</p>
      </div>

      <a-divider />
      <div class="gov-block">
        <h4>项目生命周期治理（仅项目所有者或超管）</h4>
        <a-space>
          <a-button
            v-if="project?.status !== 'suspended' && project?.status !== 'archived'"
            :disabled="!isOwnerOrSuper"
            @click="handleLifecycleStatus(ProjectStatus.SUSPENDED, '暂停')"
          >
            暂停项目（暂停逾期提醒）
          </a-button>
          <a-button
            v-if="project?.status !== 'archived'"
            :disabled="!isOwnerOrSuper"
            danger
            @click="handleLifecycleStatus(ProjectStatus.ARCHIVED, '归档')"
          >
            归档项目（只读冻结）
          </a-button>
          <a-button
            v-if="project?.status === 'archived' || project?.status === 'suspended'"
            type="primary"
            :disabled="!isOwnerOrSuper"
            @click="handleLifecycleStatus(ProjectStatus.IN_PROGRESS, '恢复进行中')"
          >
            恢复项目为进行中
          </a-button>
        </a-space>
      </div>

      <a-divider />
      <div class="sec-head">
        <span><HistoryOutlined /> 高价值治理与排期变更审计流（Append-Only 只追加）</span>
        <a-space>
          <a-select
            v-model:value="activityActorFilter"
            size="small"
            allow-clear
            show-search
            option-filter-prop="label"
            placeholder="按操作人筛选"
            style="width: 160px"
            @change="reloadActivities"
          >
            <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
              {{ u.full_name || u.username }}
            </a-select-option>
          </a-select>
          <a-select
            v-model:value="activityFilter"
            size="small"
            allow-clear
            placeholder="按动作类型筛选"
            style="width: 190px"
            @change="reloadActivities"
          >
            <a-select-option value="project_created">项目创建</a-select-option>
            <a-select-option value="schedule_changed">排期调整</a-select-option>
            <a-select-option value="milestone_status_changed">里程碑状态流转</a-select-option>
            <a-select-option value="baseline_locked">锁基线</a-select-option>
            <a-select-option value="baseline_reset">重设基线</a-select-option>
            <a-select-option value="sprint_started">启动迭代</a-select-option>
            <a-select-option value="sprint_completed">结项迭代</a-select-option>
            <a-select-option value="risk_updated">风险台账变更</a-select-option>
            <a-select-option value="gate_overridden">质量门禁特批放行</a-select-option>
            <a-select-option value="version_published">版本发布</a-select-option>
            <a-select-option value="gate_config_changed">门禁配置修改</a-select-option>
            <a-select-option value="member_updated">成员与角色变更</a-select-option>
            <a-select-option value="visibility_changed">可见性切换</a-select-option>
            <a-select-option value="health_overridden">健康灯覆写</a-select-option>
            <a-select-option value="project_status_changed">项目状态变更</a-select-option>
          </a-select>
        </a-space>
      </div>
      <a-empty v-if="!activities.length" description="暂无高价值变更审计记录" />
      <a-timeline v-else style="margin-top: 12px">
        <a-timeline-item
          v-for="a in activities"
          :key="a.id"
          :color="a.action_type === 'gate_overridden' ? 'red' : a.action_type.includes('baseline') ? 'orange' : 'blue'"
        >
          <div class="audit-summary">{{ a.summary }}</div>
          <div class="audit-meta">
            {{ a.actor_name }} · {{ a.action_type }} · {{ a.created_at ? dayjs(a.created_at).format('YYYY-MM-DD HH:mm:ss') : '' }}
          </div>
        </a-timeline-item>
      </a-timeline>
    </div>

    <!-- 批量导入成员弹窗 -->
    <a-modal v-model:open="batchOpen" title="批量导入项目成员" :confirm-loading="batchSaving" @ok="handleBatchImport">
      <a-form layout="vertical">
        <a-form-item label="选择用户（可多选）" required>
          <a-select v-model:value="batchUserIds" mode="multiple" show-search option-filter-prop="label" placeholder="搜索并勾选要导入的成员">
            <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
              {{ u.full_name || u.username }} ({{ u.username }})
            </a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="默认项目角色">
          <a-select v-model:value="batchRole" :options="ROLE_OPTIONS.filter((r) => r.value !== 'project_owner')" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- 移交项目所有者弹窗 -->
    <a-modal v-model:open="transferOpen" title="移交项目所有者（Owner）" ok-type="danger" :confirm-loading="transferSaving" @ok="handleTransferOwner">
      <a-alert
        type="warning"
        show-icon
        style="margin-bottom: 12px"
        message="移交后，新所有者将拥有最高项目治理权，原所有者自动降为项目管理员（project_admin）。"
      />
      <a-select v-model:value="transferTargetId" show-search option-filter-prop="label" placeholder="选择新项目所有者" style="width: 100%">
        <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
          {{ u.full_name || u.username }} ({{ u.username }})
        </a-select-option>
      </a-select>
    </a-modal>
  </div>
</template>

<style scoped>
.settings-wrap {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding-bottom: 16px;
}
.panel-card {
  background: #1f1f1f;
  border: 1px solid #303030;
  border-radius: 10px;
  padding: 16px;
  color: rgba(255, 255, 255, 0.88);
}
.vis-banner {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  padding: 12px 14px;
  background: rgba(255, 255, 255, 0.04);
  border: 1px solid #303030;
  border-radius: 8px;
  margin-bottom: 14px;
}
.vb-title {
  font-size: 14px;
  color: rgba(255, 255, 255, 0.92);
}
.vb-sub {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.55);
  margin-top: 4px;
}
.sub-muted {
  color: rgba(255, 255, 255, 0.5);
  font-size: 12px;
  margin-left: 8px;
}
.add-member-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 14px;
}
.sec-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 14px;
}
.gate-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}
@media (max-width: 1100px) {
  .gate-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
.auto-rule-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 10px 12px;
  border: 1px solid #303030;
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.04);
}
.ar-title {
  font-weight: 600;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.92);
}
.ar-desc {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.55);
  margin-top: 2px;
}
.gov-block h4 {
  font-weight: 600;
  margin-bottom: 6px;
  color: rgba(255, 255, 255, 0.92);
}
.audit-summary {
  font-size: 13px;
  color: rgba(255, 255, 255, 0.88);
}
.audit-meta {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.45);
  margin-top: 2px;
}
</style>
