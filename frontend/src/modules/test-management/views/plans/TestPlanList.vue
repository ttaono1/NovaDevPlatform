<script setup lang="ts">
/**
 * 测试计划主页面（/testing/plans）
 * - 默认页签：「测试计划」（TP-001 统筹多端多轮次 + 建计划默认连建第 1 轮，4 步压 1 步）
 * - 兼容页签：「独立执行套件」（嵌入存量 TestSuites.vue，100% 保留原有独立套件操作习惯）
 */
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  PlusOutlined,
  ReloadOutlined,
  PlayCircleOutlined,
  DeleteOutlined,
  FolderOpenOutlined,
  AppstoreOutlined,
} from '@ant-design/icons-vue'
import { projectApi, userApi, versionApi } from '@/api'
import { tmPlanApi, tmCaseApi, type CaseSetItem, type TestPlanItem } from '@/api/testManagementApi'
import { requirementApi, type WIRequirementItem } from '@/modules/work-items/api/reqTaskApi'
import { isModuleEnabled } from '@/core/moduleRegistry'
import TestSuites from '@/modules/test-management/views/cases/TestSuites.vue'
import CasePickerModal from '@/modules/test-management/components/CasePickerModal.vue'

const route = useRoute()
const router = useRouter()

const activeTab = ref<'plans' | 'standalone'>('plans')
const VIEW_MODE_KEY = 'novadev_tm_plan_view_mode_v1'
const viewMode = ref<'table' | 'card'>(
  (localStorage.getItem(VIEW_MODE_KEY) as 'table' | 'card') || 'table'
)
watch(viewMode, (val) => {
  localStorage.setItem(VIEW_MODE_KEY, val)
})

function formatDateTime(iso?: string | null): string {
  if (!iso) return '-'
  return iso.slice(0, 16).replace('T', ' ')
}
const loading = ref(false)
const plans = ref<TestPlanItem[]>([])
const projects = ref<Array<{ id: string; name: string }>>([])
const projectVersions = ref<Array<{ id: string; version_number: string; version_name: string }>>([])
const projectRequirements = ref<WIRequirementItem[]>([])
const users = ref<Array<{ id: string; username: string; full_name?: string }>>([])
const caseSets = ref<CaseSetItem[]>([])

const filters = reactive({
  project_id: undefined as string | undefined,
  status: undefined as string | undefined,
  search: '',
})

// 新建计划弹窗（默认勾选连建第 1 轮，支持关联版本、多端综合轮或按端并行拆分）
const createOpen = ref(false)
const creating = ref(false)
const pickerOpen = ref(false)
const createForm = reactive({
  name: '',
  description: '',
  project_id: undefined as string | undefined,
  version_ids: [] as string[],
  requirement_ids: [] as string[],
  estimated_hours: undefined as number | undefined,
  owner_id: undefined as string | undefined,
  require_self_test: false,
  entry_criteria: '',
  exit_criteria: '',
  create_initial_round: true,
  initial_round_name: '',
  initial_round_platforms: ['web'] as string[],
  initial_round_split_by_platform: false,
  initial_round_kind: 'full',
  start_at: undefined as string | undefined,
  end_at: undefined as string | undefined,
  initial_target_url: '',
  initial_build_ref: '',
  initial_case_ids: [] as string[],
  initial_case_set_id: undefined as string | undefined,
})

const pickerTargetPlatform = computed(() =>
  createForm.initial_round_platforms.length === 1 ? createForm.initial_round_platforms[0] : 'mixed'
)

async function loadProjectVersions(projectId?: string) {
  if (!projectId) {
    projectVersions.value = []
    projectRequirements.value = []
    return
  }
  try {
    const tasks: Promise<any>[] = [
      versionApi.list({ project_id: projectId }).then((res: any) => {
        projectVersions.value = Array.isArray(res) ? res : (res?.items || [])
      }),
    ]
    if (isModuleEnabled('work_items')) {
      tasks.push(
        requirementApi.list({ project_id: projectId, include_tasks: false, limit: 200 }).then((r) => {
          projectRequirements.value = r.items || []
        })
      )
    }
    await Promise.all(tasks)
  } catch {
    projectVersions.value = []
  }
}

watch(
  () => createForm.project_id,
  (pid) => {
    createForm.version_ids = []
    createForm.requirement_ids = []
    loadProjectVersions(pid)
  }
)

const statusMeta: Record<string, { color: string; label: string }> = {
  planned: { color: 'default', label: '规划中' },
  in_progress: { color: 'processing', label: '进行中' },
  completed: { color: 'success', label: '已完成' },
  archived: { color: 'default', label: '已归档' },
}

const platformLabels: Record<string, string> = {
  web: 'Web',
  android: 'Android',
  ios: 'iOS',
  api: 'API',
  mixed: '多端',
}

async function loadOptions() {
  try {
    const [pRes, uRes, sRes]: any[] = await Promise.all([
      projectApi.list({ limit: 200 }).catch(() => []),
      userApi.list().catch(() => []),
      tmCaseApi.listCaseSets().catch(() => []),
    ])
    projects.value = Array.isArray(pRes) ? pRes : (pRes?.items || [])
    users.value = Array.isArray(uRes) ? uRes : (uRes?.items || [])
    caseSets.value = Array.isArray(sRes) ? sRes : []
  } catch {
    // ignore
  }
}

async function fetchPlans() {
  loading.value = true
  try {
    const params: Record<string, any> = { limit: 100 }
    if (filters.project_id) params.project_id = filters.project_id
    if (filters.status) params.status = filters.status
    if (filters.search.trim()) params.search = filters.search.trim()
    const res = await tmPlanApi.list(params)
    plans.value = res.items || []
  } catch {
    message.error('加载测试计划列表失败')
  } finally {
    loading.value = false
  }
}

function openCreateModal() {
  createForm.name = ''
  createForm.description = ''
  createForm.project_id = filters.project_id
  createForm.version_ids = []
  createForm.requirement_ids = []
  createForm.estimated_hours = undefined
  createForm.owner_id = undefined
  createForm.require_self_test = false
  createForm.entry_criteria = ''
  createForm.exit_criteria = ''
  createForm.create_initial_round = true
  createForm.initial_round_name = ''
  createForm.initial_round_platforms = ['web']
  createForm.initial_round_split_by_platform = false
  createForm.initial_round_kind = 'full'
  createForm.start_at = undefined
  createForm.end_at = undefined
  createForm.initial_target_url = ''
  createForm.initial_build_ref = ''
  createForm.initial_case_ids = []
  createForm.initial_case_set_id = undefined
  loadProjectVersions(createForm.project_id)
  createOpen.value = true
}

function onPickedCases(payload: { mode: 'cases' | 'case_set'; caseIds: string[]; caseSetId?: string }) {
  if (payload.mode === 'case_set') {
    createForm.initial_case_set_id = payload.caseSetId
    createForm.initial_case_ids = []
  } else {
    createForm.initial_case_ids = payload.caseIds
    createForm.initial_case_set_id = undefined
  }
}

async function handleCreatePlan() {
  if (!createForm.name.trim()) {
    message.warning('请输入测试计划名称')
    return
  }
  if (createForm.create_initial_round && createForm.initial_round_platforms.length === 0) {
    message.warning('请至少勾选 1 个测试端别')
    return
  }
  creating.value = true
  try {
    const initial_target_context: Record<string, any> = {}
    if (createForm.initial_target_url.trim()) initial_target_context.url = createForm.initial_target_url.trim()
    if (createForm.initial_build_ref.trim()) initial_target_context.build_ref = createForm.initial_build_ref.trim()
    const res = await tmPlanApi.create({
      name: createForm.name.trim(),
      description: createForm.description,
      project_id: createForm.project_id,
      version_ids: createForm.version_ids,
      requirement_ids: createForm.requirement_ids,
      estimated_hours: createForm.estimated_hours ?? undefined,
      owner_id: createForm.owner_id,
      require_self_test: createForm.require_self_test,
      start_at: createForm.start_at || undefined,
      end_at: createForm.end_at || undefined,
      entry_criteria: createForm.entry_criteria,
      exit_criteria: createForm.exit_criteria,
      create_initial_round: createForm.create_initial_round,
      initial_round_name: createForm.initial_round_name.trim() || undefined,
      initial_round_platform: createForm.initial_round_platforms[0] || 'web',
      initial_round_platforms: createForm.initial_round_platforms,
      initial_round_split_by_platform: createForm.initial_round_split_by_platform,
      initial_round_kind: createForm.initial_round_kind,
      initial_target_context: Object.keys(initial_target_context).length ? initial_target_context : undefined,
      initial_case_ids: createForm.initial_case_ids,
      initial_case_set_id: createForm.initial_case_set_id,
    })
    message.success('测试计划创建成功')
    createOpen.value = false
    const planId = res?.plan?.id || res?.id
    if (planId) {
      router.push(`/testing/plans/${planId}`)
    } else {
      fetchPlans()
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建测试计划失败')
  } finally {
    creating.value = false
  }
}

function handleDeletePlan(plan: TestPlanItem) {
  Modal.confirm({
    title: `确认删除测试计划「${plan.name}」？`,
    content: '删除计划不会销毁已关联的轮次执行历史，原轮次将保留为独立执行套件。',
    okText: '确认删除',
    okType: 'danger',
    cancelText: '取消',
    onOk: async () => {
      await tmPlanApi.delete(plan.id)
      message.success('已删除测试计划')
      fetchPlans()
    },
  })
}

onMounted(async () => {
  if (route.query.project_id) {
    filters.project_id = String(route.query.project_id)
  }
  await loadOptions()
  await fetchPlans()
  if (route.query.create === '1') {
    openCreateModal()
  }
})
</script>

<template>
  <div class="tm-plan-page">
    <div class="page-head">
      <div>
        <h2>测试计划</h2>
        <p class="sub-desc">统筹版本多端并行轮次（Web / Android / iOS / API）、开发自测门禁与发布质量报告</p>
      </div>
      <div class="head-actions">
        <a-button @click="fetchPlans"><ReloadOutlined /> 刷新</a-button>
        <a-button type="primary" @click="openCreateModal">
          <PlusOutlined /> 新建测试计划
        </a-button>
      </div>
    </div>

    <a-tabs v-model:activeKey="activeTab" class="main-tabs">
      <a-tab-pane key="plans">
        <template #tab>
          <span><AppstoreOutlined /> 测试计划 ({{ plans.length }})</span>
        </template>

        <div class="filter-bar">
          <a-select
            v-model:value="filters.project_id"
            placeholder="按项目筛选（支持跨项目计划）"
            style="width: 220px"
            allow-clear
            show-search
            option-filter-prop="label"
            @change="fetchPlans"
          >
            <a-select-option v-for="p in projects" :key="p.id" :value="p.id" :label="p.name">
              {{ p.name }}
            </a-select-option>
          </a-select>
          <a-select
            v-model:value="filters.status"
            placeholder="计划状态"
            style="width: 140px"
            allow-clear
            @change="fetchPlans"
          >
            <a-select-option value="planned">规划中</a-select-option>
            <a-select-option value="in_progress">进行中</a-select-option>
            <a-select-option value="completed">已完成</a-select-option>
            <a-select-option value="archived">已归档</a-select-option>
          </a-select>
          <a-input-search
            v-model:value="filters.search"
            placeholder="搜索计划名称或说明..."
            style="width: 260px"
            allow-clear
            @search="fetchPlans"
          />
          <div class="view-switch">
            <a-segmented
              v-model:value="viewMode"
              :options="[
                { label: '表格视图', value: 'table' },
                { label: '卡片视图', value: 'card' },
              ]"
            />
          </div>
        </div>

        <a-spin :spinning="loading">
          <a-empty v-if="!loading && plans.length === 0" description="暂无测试计划，点击右上角「新建测试计划」快速开启首轮执行">
            <a-button type="primary" @click="openCreateModal">立即新建测试计划</a-button>
          </a-empty>

          <!-- 表格视图 -->
          <a-table
            v-else-if="viewMode === 'table'"
            :data-source="plans"
            row-key="id"
            size="middle"
            :pagination="{ pageSize: 20, showSizeChanger: true, showTotal: (t: number) => `共 ${t} 条` }"
            :scroll="{ x: 1740 }"
          >
            <a-table-column title="编号" data-index="plan_code" :width="105">
              <template #default="{ text }">
                <a-tag color="geekblue">{{ text }}</a-tag>
              </template>
            </a-table-column>
            <a-table-column title="测试计划名称" :width="260">
              <template #default="{ record }">
                <div class="tbl-title-cell">
                  <a class="tbl-plan-link" @click="router.push(`/testing/plans/${record.id}`)">
                    {{ record.name }}
                  </a>
                  <a-tag v-if="record.require_self_test" color="orange" size="small">自测门禁</a-tag>
                </div>
                <div v-if="record.description" class="tbl-plan-desc">{{ record.description }}</div>
              </template>
            </a-table-column>
            <a-table-column title="状态" data-index="status" :width="100">
              <template #default="{ text }">
                <a-badge
                  :status="(statusMeta[text]?.color || 'default') as any"
                  :text="statusMeta[text]?.label || text"
                />
              </template>
            </a-table-column>
            <a-table-column title="所属项目" :width="140" :ellipsis="true">
              <template #default="{ record }">
                <a-tag v-if="record.project_name" color="blue">{{ record.project_name }}</a-tag>
                <a-tag v-else>跨项目计划</a-tag>
              </template>
            </a-table-column>
            <a-table-column title="涉及端别" :width="150">
              <template #default="{ record }">
                <div class="tbl-plat-wrap">
                  <a-tag v-for="plat in (record.platforms || [])" :key="plat" color="cyan" style="margin: 0">
                    {{ platformLabels[plat] || plat }}
                  </a-tag>
                  <span v-if="!(record.platforms || []).length" class="hint-text">-</span>
                </div>
              </template>
            </a-table-column>
            <a-table-column title="轮次" data-index="round_count" :width="72" align="center">
              <template #default="{ text }">
                <b>{{ text }}</b> 轮
              </template>
            </a-table-column>
            <a-table-column title="执行进度" :width="175">
              <template #default="{ record }">
                <div class="tbl-prog-cell">
                  <div class="tbl-prog-top">
                    <span>{{ record.statistics.total - record.statistics.not_executed }}/{{ record.statistics.total }}</span>
                    <b>{{ record.statistics.execution_rate }}%</b>
                  </div>
                  <a-progress :percent="record.statistics.execution_rate" :show-info="false" size="small" />
                </div>
              </template>
            </a-table-column>
            <a-table-column title="已确认通过率" :width="160">
              <template #default="{ record }">
                <div class="tbl-pass-cell">
                  <b class="pass-num">{{ record.statistics.pass_rate }}%</b>
                  <span v-if="record.statistics.failed > 0" class="fail-num">失 {{ record.statistics.failed }}</span>
                  <span v-if="record.statistics.blocked > 0" class="block-num">阻 {{ record.statistics.blocked }}</span>
                </div>
              </template>
            </a-table-column>
            <a-table-column title="负责人" :width="110" :ellipsis="true">
              <template #default="{ record }">
                {{ record.owner?.full_name || record.owner?.username || '未指定' }}
              </template>
            </a-table-column>
            <a-table-column title="计划开始时间" :width="140">
              <template #default="{ record }">
                <span class="hint-text">{{ formatDateTime(record.start_at) }}</span>
              </template>
            </a-table-column>
            <a-table-column title="计划结束时间" :width="140">
              <template #default="{ record }">
                <span class="hint-text">{{ formatDateTime(record.end_at) }}</span>
              </template>
            </a-table-column>
            <a-table-column title="实际开始时间" :width="140">
              <template #default="{ record }">
                <span class="hint-text">{{ formatDateTime(record.actual_start_at) }}</span>
              </template>
            </a-table-column>
            <a-table-column title="实际结束时间" :width="140">
              <template #default="{ record }">
                <span class="hint-text">{{ formatDateTime(record.actual_end_at) }}</span>
              </template>
            </a-table-column>
            <a-table-column title="更新时间" :width="145">
              <template #default="{ record }">
                <span class="hint-text">{{ formatDateTime(record.updated_at || record.created_at) }}</span>
              </template>
            </a-table-column>
            <a-table-column title="操作" :width="140" fixed="right">
              <template #default="{ record }">
                <a-space size="small">
                  <a-button type="link" size="small" @click="router.push(`/testing/plans/${record.id}`)">
                    <PlayCircleOutlined /> 进入
                  </a-button>
                  <a-button type="text" danger size="small" @click="handleDeletePlan(record)">
                    <DeleteOutlined />
                  </a-button>
                </a-space>
              </template>
            </a-table-column>
          </a-table>

          <!-- 卡片视图 -->
          <div v-else class="plan-grid">
            <div
              v-for="plan in plans"
              :key="plan.id"
              class="plan-card"
              @click="router.push(`/testing/plans/${plan.id}`)"
            >
              <div class="card-top">
                <div class="code-row">
                  <a-tag color="geekblue">{{ plan.plan_code }}</a-tag>
                  <a-badge
                    :status="(statusMeta[plan.status]?.color || 'default') as any"
                    :text="statusMeta[plan.status]?.label || plan.status"
                  />
                  <a-tag v-if="plan.require_self_test" color="orange">自测门禁</a-tag>
                </div>
                <a-button
                  type="text"
                  danger
                  size="small"
                  @click.stop="handleDeletePlan(plan)"
                >
                  <DeleteOutlined />
                </a-button>
              </div>

              <h3 class="plan-title">{{ plan.name }}</h3>
              <p class="plan-desc">{{ plan.description || '暂无计划说明' }}</p>

              <div class="meta-tags">
                <a-tag v-if="plan.project_name" color="blue">{{ plan.project_name }}</a-tag>
                <a-tag v-else>跨项目计划</a-tag>
                <a-tag v-for="plat in (plan.platforms || [])" :key="plat" color="cyan">
                  {{ platformLabels[plat] || plat }}
                </a-tag>
                <span class="round-chip">{{ plan.round_count }} 个轮次</span>
              </div>

              <div class="progress-block">
                <div class="prog-row">
                  <span>执行进度 ({{ plan.statistics.total - plan.statistics.not_executed }}/{{ plan.statistics.total }})</span>
                  <b>{{ plan.statistics.execution_rate }}%</b>
                </div>
                <a-progress :percent="plan.statistics.execution_rate" :show-info="false" size="small" />
                <div class="prog-row" style="margin-top: 6px">
                  <span>
                    已确认通过率
                    <span v-if="plan.statistics.failed > 0" class="fail-num"> · 失败 {{ plan.statistics.failed }}</span>
                    <span v-if="plan.statistics.blocked > 0" class="block-num"> · 阻塞 {{ plan.statistics.blocked }}</span>
                  </span>
                  <b class="pass-num">{{ plan.statistics.pass_rate }}%</b>
                </div>
                <a-progress
                  :percent="plan.statistics.pass_rate"
                  :show-info="false"
                  size="small"
                  stroke-color="#52c41a"
                />
              </div>

              <div class="card-footer">
                <span>负责人：{{ plan.owner?.full_name || plan.owner?.username || '未指定' }}</span>
                <a-button type="link" size="small" @click.stop="router.push(`/testing/plans/${plan.id}`)">
                  <PlayCircleOutlined /> 进入计划
                </a-button>
              </div>
              <div class="card-times">
                <span>计划：{{ formatDateTime(plan.start_at) }} ~ {{ formatDateTime(plan.end_at) }}</span>
                <span>实际：{{ formatDateTime(plan.actual_start_at) }} ~ {{ formatDateTime(plan.actual_end_at) }}</span>
              </div>
            </div>
          </div>
        </a-spin>
      </a-tab-pane>

      <a-tab-pane key="standalone">
        <template #tab>
          <span><FolderOpenOutlined /> 独立执行套件</span>
        </template>
        <div class="standalone-tab-wrap">
          <TestSuites :standalone-only="true" />
        </div>
      </a-tab-pane>
    </a-tabs>

    <!-- 新建测试计划弹窗 -->
    <a-modal
      v-model:open="createOpen"
      title="新建测试计划"
      width="680px"
      :confirm-loading="creating"
      ok-text="创建测试计划"
      @ok="handleCreatePlan"
    >
      <a-form layout="vertical">
        <a-form-item label="测试计划名称" required>
          <a-input v-model:value="createForm.name" placeholder="例如：v2.6 核心支付与设备台账版本测试计划" />
        </a-form-item>

        <div class="form-row-2">
          <a-form-item label="所属项目（留空支持跨项目统筹）">
            <a-select
              v-model:value="createForm.project_id"
              placeholder="可选所属项目"
              allow-clear
              show-search
              option-filter-prop="label"
            >
              <a-select-option v-for="p in projects" :key="p.id" :value="p.id" :label="p.name">
                {{ p.name }}
              </a-select-option>
            </a-select>
          </a-form-item>

          <a-form-item label="关联版本（自动继承至轮次与质量报告）">
            <a-select
              v-model:value="createForm.version_ids"
              mode="multiple"
              :disabled="!createForm.project_id"
              :placeholder="createForm.project_id ? '选择本次提测关联版本' : '请先选择所属项目'"
              allow-clear
              show-search
              option-filter-prop="label"
            >
              <a-select-option
                v-for="v in projectVersions"
                :key="v.id"
                :value="v.id"
                :label="`${v.version_name || ''} ${v.version_number || ''}`"
              >
                {{ v.version_name || v.version_number }} ({{ v.version_number }})
              </a-select-option>
            </a-select>
          </a-form-item>
        </div>

        <div class="form-row-2">
          <a-form-item label="计划开始时间">
            <a-date-picker
              v-model:value="createForm.start_at"
              show-time
              value-format="YYYY-MM-DDTHH:mm:ssZ"
              placeholder="选择计划开始时间"
              style="width: 100%"
            />
          </a-form-item>
          <a-form-item label="计划结束时间">
            <a-date-picker
              v-model:value="createForm.end_at"
              show-time
              value-format="YYYY-MM-DDTHH:mm:ssZ"
              placeholder="选择计划结束时间"
              style="width: 100%"
            />
          </a-form-item>
        </div>

        <div class="form-row-2">
          <a-form-item label="测试负责人">
            <a-select
              v-model:value="createForm.owner_id"
              placeholder="默认当前用户"
              allow-clear
              show-search
              option-filter-prop="label"
            >
              <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
                {{ u.full_name || u.username }}
              </a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="预估测试总工时 (h，供项目负载热力图汇总)">
            <a-input-number v-model:value="createForm.estimated_hours" :min="0" :step="4" placeholder="如 32h" style="width: 100%" />
          </a-form-item>
        </div>

        <a-form-item v-if="projectRequirements.length" label="本计划覆盖需求范围（自动将关联用例带入首轮并开启漏测提醒）">
          <a-select
            v-model:value="createForm.requirement_ids"
            mode="multiple"
            allow-clear
            show-search
            option-filter-prop="label"
            placeholder="选择本次测试计划覆盖验证的业务需求 REQ"
          >
            <a-select-option
              v-for="r in projectRequirements"
              :key="r.id"
              :value="r.id"
              :label="`${r.req_code} ${r.title}`"
            >
              {{ r.req_code }} · {{ r.title }} ({{ r.status }})
            </a-select-option>
          </a-select>
        </a-form-item>

        <a-form-item label="计划目标与说明">
          <a-textarea v-model:value="createForm.description" :rows="2" placeholder="版本测试范围、重点风险关注项..." />
        </a-form-item>

        <a-form-item>
          <a-checkbox v-model:checked="createForm.require_self_test">
            开启开发自测提测门禁（纳入质量报告发布门禁体检）
          </a-checkbox>
        </a-form-item>

        <div class="init-round-box">
          <a-checkbox v-model:checked="createForm.create_initial_round">
            <strong>同时创建第 1 轮测试（推荐：建完即可直接执行）</strong>
          </a-checkbox>

          <div v-if="createForm.create_initial_round" class="init-round-fields">
            <a-form-item label="首轮涉及端别（可多选，如 App + Web + 服务端一起测）">
              <a-checkbox-group v-model:value="createForm.initial_round_platforms">
                <a-checkbox value="web">🌐 Web 端</a-checkbox>
                <a-checkbox value="android">🤖 Android 端</a-checkbox>
                <a-checkbox value="ios">🍎 iOS 端</a-checkbox>
                <a-checkbox value="api">⚡ API / 服务端</a-checkbox>
              </a-checkbox-group>
            </a-form-item>

            <a-form-item v-if="createForm.initial_round_platforms.length > 1" label="多端轮次组织方式">
              <a-radio-group v-model:value="createForm.initial_round_split_by_platform">
                <a-radio :value="false">合并为 1 个综合测试轮次（推荐：多端一起测试、统一回归）</a-radio>
                <a-radio :value="true">按端拆分为独立并行轮次（各端分开跑、各自独立计 R1/R2）</a-radio>
              </a-radio-group>
            </a-form-item>

            <div class="form-row-2">
              <a-form-item label="首轮类型">
                <a-select v-model:value="createForm.initial_round_kind">
                  <a-select-option value="smoke">冒烟测试</a-select-option>
                  <a-select-option value="full">全量功能</a-select-option>
                  <a-select-option value="regression">回归验证</a-select-option>
                </a-select>
              </a-form-item>

              <a-form-item label="首轮名称（留空自动生成）">
                <a-input v-model:value="createForm.initial_round_name" placeholder="默认如：Web+Android 第 1 轮 · 全量功能" />
              </a-form-item>
            </div>

            <div class="form-row-2">
              <a-form-item label="被测地址 / 安装包（可选）">
                <a-input v-model:value="createForm.initial_target_url" placeholder="https://staging.example.com 或 APK/IPA" />
              </a-form-item>

              <a-form-item label="提测分支 / 构建号（可选）">
                <a-input v-model:value="createForm.initial_build_ref" placeholder="release/v2.6 #1024" />
              </a-form-item>
            </div>

            <a-form-item label="首轮初始用例来源">
              <div class="case-pick-row">
                <a-button @click="pickerOpen = true">从用例库 / 回归集挑选</a-button>
                <a-tag v-if="createForm.initial_case_set_id" color="geekblue">
                  已选回归集：{{ caseSets.find((c) => c.id === createForm.initial_case_set_id)?.name || '已选' }}
                </a-tag>
                <a-tag v-else-if="createForm.initial_case_ids.length > 0" color="green">
                  已选 {{ createForm.initial_case_ids.length }} 条用例
                </a-tag>
                <span v-else class="hint-text">也可先创建空轮次，进工作台后再导入</span>
              </div>
            </a-form-item>
          </div>
        </div>
      </a-form>
    </a-modal>

    <CasePickerModal
      v-model:open="pickerOpen"
      :project-id="createForm.project_id"
      :target-platform="pickerTargetPlatform"
      title="为第 1 轮挑选测试用例或回归集"
      @confirm="onPickedCases"
    />
  </div>
</template>

<style scoped>
.tm-plan-page {
  flex: 1;
  min-height: 0;
  height: 100%;
  overflow-y: auto;
  padding: 20px 24px;
}
.standalone-tab-wrap {
  height: calc(100vh - 210px);
  min-height: 520px;
}
.page-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  margin-bottom: 16px;
  gap: 12px;
}
.page-head h2 {
  margin: 0 0 4px;
  font-size: 20px;
}
.sub-desc {
  margin: 0;
  opacity: 0.72;
  font-size: 13px;
}
.head-actions {
  display: flex;
  gap: 8px;
}
.filter-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin-bottom: 16px;
}
.view-switch {
  margin-left: auto;
}
.tbl-title-cell {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.tbl-plan-link {
  font-weight: 600;
}
.tbl-plan-desc {
  font-size: 12px;
  opacity: 0.65;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 240px;
}
.tbl-plat-wrap {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.tbl-prog-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.tbl-prog-top {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
}
.tbl-pass-cell {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
}
.plan-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(340px, 1fr));
  gap: 16px;
}
.plan-card {
  border: 1px solid rgba(140, 149, 159, 0.25);
  border-radius: 12px;
  padding: 16px;
  background: var(--card-bg, rgba(255, 255, 255, 0.03));
  cursor: pointer;
  transition: all 0.2s;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.plan-card:hover {
  border-color: #1677ff;
  transform: translateY(-2px);
}
.card-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.code-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.plan-title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
}
.plan-desc {
  margin: 0;
  font-size: 12.5px;
  opacity: 0.72;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.meta-tags {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.round-chip {
  font-size: 12px;
  opacity: 0.75;
  margin-left: auto;
}
.progress-block {
  padding: 10px;
  border-radius: 8px;
  background: rgba(140, 149, 159, 0.08);
}
.prog-row {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  margin-bottom: 2px;
}
.fail-num {
  color: #ff4d4f;
}
.block-num {
  color: #faad14;
}
.pass-num {
  color: #52c41a;
}
.card-footer {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12px;
  opacity: 0.8;
  border-top: 1px solid rgba(140, 149, 159, 0.16);
  padding-top: 8px;
}
.card-times {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 11.5px;
  opacity: 0.65;
}
.form-row-2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}
.init-round-box {
  padding: 14px;
  border-radius: 10px;
  background: rgba(22, 119, 255, 0.06);
  border: 1px dashed rgba(22, 119, 255, 0.35);
}
.init-round-fields {
  margin-top: 12px;
}
.case-pick-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.hint-text {
  font-size: 12px;
  opacity: 0.65;
}
</style>
