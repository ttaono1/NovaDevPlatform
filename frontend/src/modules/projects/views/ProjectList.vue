<script setup lang="ts">
/**
 * 现代项目管理列表与红黑榜视图（ProjectList.vue）
 *
 * 升级亮点：
 * - 表格视图（默认，支持行内快捷编辑状态/优先级）+ 卡片红黑榜视图双切（持久化 localStorage）
 * - 快捷视角芯片：全部 / 星标置顶 / 我参与的 / 进行中 / 红黄灯风险 / 已归档
 * - 多段彩色微进度条 + 红黄灯可点击原因胶囊（直达工作台对应 Tab）+ 可见性徽章
 * - 开箱模板向导新建项目 + 软删除资产影响确认
 */
import { computed, onActivated, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  AppstoreOutlined,
  DeleteOutlined,
  EditOutlined,
  LockOutlined,
  PlusOutlined,
  RobotOutlined,
  SearchOutlined,
  StarFilled,
  StarOutlined,
  TableOutlined,
} from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import { useProjectStore } from '@/stores/project'
import { useUserStore } from '@/stores/user'
import { notifyEntityPanelOpened, unregisterEntityPanelCloser } from '@/stores/aiUiState'
import { ProjectPriority, ProjectStatus, type Project } from '@/types'
import { projectWorkspaceApi, type ProjectTemplateItem } from '@/modules/projects/api/projectApi'
import EntityAiPanel from '@/components/ai/EntityAiPanel.vue'
import PortfolioViewsPanel from '@/modules/projects/components/PortfolioViewsPanel.vue'

const router = useRouter()
const projectStore = useProjectStore()
const userStore = useUserStore()

const loading = ref(false)
const projects = ref<Project[]>([])
const templates = ref<ProjectTemplateItem[]>([])

const viewMode = ref<'table' | 'card' | 'roadmap' | 'workload'>(
  (localStorage.getItem('novadev_project_list_view') as 'table' | 'card' | 'roadmap' | 'workload') || 'table'
)
const scopeFilter = ref<string>('all')
const searchKeyword = ref('')
const savedViews = ref<any[]>([])
const saveViewOpen = ref(false)
const saveViewName = ref('')
const saveViewShared = ref(false)

// AI 抽屉（与全局悬浮 AI 助手双向严格互斥）
const aiProject = ref<Project | null>(null)
const aiDrawerOpen = ref(false)
const closeListAiPanel = () => {
  aiDrawerOpen.value = false
}
watch(aiDrawerOpen, (open) => {
  if (open) notifyEntityPanelOpened(closeListAiPanel)
  else unregisterEntityPanelCloser(closeListAiPanel)
})
onBeforeUnmount(() => {
  unregisterEntityPanelCloser(closeListAiPanel)
})

// 新建/编辑项目弹窗（新建态 5 秒极简 4 场景卡向导）
const modalVisible = ref(false)
const isEditing = ref(false)
const originalEditStatus = ref<string>('')
const originalBaselineEnd = ref<string | null>(null)
const saving = ref(false)
const sceneCard = ref<'scrum' | 'milestone' | 'kanban' | 'blank'>('scrum')
const codeManuallyEdited = ref(false)
const autoCodeSuffix = ref('')
const showCreateMore = ref(false)
const initDefaultContainers = ref(true)

const SCENE_CARDS = [
  {
    key: 'scrum' as const,
    icon: '🚀',
    title: '敏捷迭代研发',
    badge: '推荐',
    desc: '自动生成阶段节点、首发版本 v1.0.0 与首期迭代 Sprint 1',
    mode: 'scrum',
  },
  {
    key: 'milestone' as const,
    icon: '🏁',
    title: '阶段节点管控',
    badge: '',
    desc: '按关键阶段交付物与门禁推进，适合大版本或端侧项目',
    mode: 'milestone',
  },
  {
    key: 'kanban' as const,
    icon: '📋',
    title: '轻量日常看板',
    badge: '',
    desc: '直接进入清爽任务看板，免去复杂迭代仪式，适合日常优化/运维',
    mode: 'kanban',
  },
  {
    key: 'blank' as const,
    icon: '📄',
    title: '空白项目',
    badge: '',
    desc: '不预置阶段节点与容器，按需自由搭建',
    mode: 'scrum',
  },
]

const formModel = ref<any>({
  id: '',
  name: '',
  code: '',
  description: '',
  status: ProjectStatus.NEW,
  priority: ProjectPriority.P2,
  management_mode: 'scrum',
  visibility: 'open',
  template_id: undefined as string | undefined,
  apply_template_milestones: true,
  product_module: '',
  product_category: '',
  project_manager_ids: [] as string[],
  product_owner_ids: [] as string[],
  dev_lead_ids: [] as string[],
  test_lead_ids: [] as string[],
  planned_start_date: '',
  planned_end_date: '',
  schedule_change_reason: '',
  is_reviewed: true,
})

function buildAutoProjectCode(rawName: string): string {
  const ascii = (rawName || '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 18)
  const mmdd = dayjs().format('MMDD')
  const sfx = autoCodeSuffix.value || Math.random().toString(36).slice(2, 5)
  const base = ascii ? `proj-${ascii}-${sfx}` : `proj-${mmdd}-${sfx}`
  return base.slice(0, 40)
}

function onNameInputForAutoCode() {
  if (isEditing.value || codeManuallyEdited.value) return
  formModel.value.code = buildAutoProjectCode(formModel.value.name)
}

function pickDefaultTemplateForMode(mode: 'scrum' | 'milestone' | 'kanban'): string | undefined {
  const modeMatches = templates.value.filter((t) => t.management_mode === mode)
  return modeMatches[0]?.id || templates.value[0]?.id
}

function selectSceneCard(cardKey: 'scrum' | 'milestone' | 'kanban' | 'blank') {
  sceneCard.value = cardKey
  if (cardKey === 'blank') {
    formModel.value.management_mode = 'scrum'
    formModel.value.template_id = undefined
    formModel.value.apply_template_milestones = false
    initDefaultContainers.value = false
    return
  }
  formModel.value.management_mode = cardKey
  formModel.value.apply_template_milestones = true
  formModel.value.template_id = pickDefaultTemplateForMode(cardKey)
  initDefaultContainers.value = true
}

const sceneCompatibleTemplates = computed(() => {
  if (sceneCard.value === 'blank') return []
  const sameMode = templates.value.filter((t) => t.management_mode === sceneCard.value)
  const customOthers = templates.value.filter((t) => !t.is_system && t.management_mode !== sceneCard.value)
  return [...sameMode, ...customOthers, ...templates.value.filter((t) => t.is_system && t.management_mode !== sceneCard.value)]
})

function setViewMode(m: 'table' | 'card' | 'roadmap' | 'workload') {
  viewMode.value = m
  localStorage.setItem('novadev_project_list_view', m)
}

async function loadSavedViews() {
  try {
    savedViews.value = await projectWorkspaceApi.listSavedViews('project_list')
  } catch {
    savedViews.value = []
  }
}

function applySavedView(v: any) {
  const f = v.filters_json || {}
  if (f.scope) scopeFilter.value = f.scope
  if (f.keyword !== undefined) searchKeyword.value = f.keyword
  if (f.viewMode) setViewMode(f.viewMode)
  fetchList()
}

async function handleSaveCurrentView() {
  if (!saveViewName.value.trim()) {
    message.warning('请输入视图名称')
    return
  }
  await projectWorkspaceApi.createSavedView({
    scope: 'project_list',
    name: saveViewName.value.trim(),
    is_shared: saveViewShared.value,
    filters_json: { scope: scopeFilter.value, keyword: searchKeyword.value, viewMode: viewMode.value },
  })
  message.success('自定义视图已保存')
  saveViewOpen.value = false
  saveViewName.value = ''
  await loadSavedViews()
}

async function handleDeleteSavedView(id: string) {
  await projectWorkspaceApi.deleteSavedView(id)
  message.success('视图已删除')
  await loadSavedViews()
}

async function fetchList() {
  loading.value = true
  try {
    projects.value = await projectWorkspaceApi.listProjects({
      scope: scopeFilter.value === 'all' ? undefined : scopeFilter.value,
      keyword: searchKeyword.value.trim() || undefined,
      include_archived: scopeFilter.value === 'archived' || scopeFilter.value === 'all',
    })
    if (scopeFilter.value === 'all' && !searchKeyword.value.trim()) {
      projectStore.projects = projects.value
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '获取项目列表失败')
  } finally {
    loading.value = false
  }
}

async function loadTemplates() {
  try {
    templates.value = await projectWorkspaceApi.listTemplates()
    if (
      modalVisible.value &&
      !isEditing.value &&
      sceneCard.value !== 'blank' &&
      !formModel.value.template_id
    ) {
      formModel.value.template_id = pickDefaultTemplateForMode(sceneCard.value)
    }
  } catch {
    templates.value = []
  }
}

onMounted(async () => {
  await Promise.all([fetchList(), loadTemplates(), loadSavedViews(), projectStore.fetchUsers()])
})
onActivated(fetchList)

function canManageProject(p: Project): boolean {
  if (userStore.userInfo?.is_superuser) return true
  const r = p.current_user_role
  return r === 'superuser' || r === 'project_owner' || r === 'project_admin'
}

function canOwnerProject(p: Project): boolean {
  if (userStore.userInfo?.is_superuser) return true
  const r = p.current_user_role
  return r === 'superuser' || r === 'project_owner'
}

function openWorkspace(p: Project, tab = 'overview', extraQuery?: Record<string, string>) {
  router.push({ path: `/management/projects/${p.id}`, query: { tab, ...(extraQuery || {}) } })
}

function getProjectTableCustomRow(record: Project) {
  return {
    style: { cursor: 'pointer' },
    onClick: (e: MouseEvent) => {
      const target = e.target as HTMLElement | null
      if (target?.closest('button, a, input, .ant-select, .ant-dropdown-trigger')) {
        return
      }
      openWorkspace(record)
    },
  }
}

async function handleToggleFavorite(p: Project) {
  try {
    const res = await projectWorkspaceApi.toggleFavorite(p.id)
    p.is_favorite = res.is_favorite
    projects.value = [...projects.value].sort((a, b) => (a.is_favorite ? 0 : 1) - (b.is_favorite ? 0 : 1))
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '操作失败')
  }
}

async function handleInlineStatus(p: Project, nextStatus: ProjectStatus) {
  try {
    await projectWorkspaceApi.updateProject(p.id, { status: nextStatus })
    p.status = nextStatus
    message.success('状态已更新')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '更新失败（仅项目管理员及以上可操作）')
  }
}

function handleCreate() {
  isEditing.value = false
  originalEditStatus.value = ''
  originalBaselineEnd.value = null
  codeManuallyEdited.value = false
  autoCodeSuffix.value = Math.random().toString(36).slice(2, 5)
  showCreateMore.value = false
  const myUid = userStore.userInfo?.id
  formModel.value = {
    id: '',
    name: '',
    code: buildAutoProjectCode(''),
    description: '',
    status: ProjectStatus.IN_PROGRESS,
    priority: ProjectPriority.P2,
    management_mode: 'scrum',
    visibility: 'open',
    template_id: pickDefaultTemplateForMode('scrum'),
    apply_template_milestones: true,
    product_module: '',
    product_category: '',
    project_manager_ids: myUid ? [myUid] : [],
    product_owner_ids: [],
    dev_lead_ids: [],
    test_lead_ids: [],
    planned_start_date: dayjs().format('YYYY-MM-DD'),
    planned_end_date: dayjs().add(28, 'day').format('YYYY-MM-DD'),
    schedule_change_reason: '',
    is_reviewed: true,
  }
  selectSceneCard('scrum')
  if (!templates.value.length) {
    loadTemplates()
  }
  modalVisible.value = true
}

function handleEdit(record: Project) {
  isEditing.value = true
  originalEditStatus.value = String(record.status || '')
  originalBaselineEnd.value = record.baseline_end_date || null
  formModel.value = {
    id: record.id,
    name: record.name,
    code: record.code,
    description: record.description || '',
    status: record.status,
    priority: record.priority || ProjectPriority.P2,
    management_mode: record.management_mode || 'scrum',
    visibility: record.visibility || 'open',
    product_module: record.product_module || '',
    product_category: record.product_category || '',
    planned_start_date: record.planned_start_date || record.start_date || '',
    planned_end_date: record.planned_end_date || record.end_date || '',
    project_manager_ids: record.project_managers?.map((u) => u.id) || [],
    product_owner_ids: record.product_owners?.map((u) => u.id) || [],
    dev_lead_ids: record.dev_leads?.map((u) => u.id) || [],
    test_lead_ids: record.test_leads?.map((u) => u.id) || [],
    schedule_change_reason: '',
    is_reviewed: record.is_reviewed ?? true,
  }
  modalVisible.value = true
}

const isExtendingOverBaseline = computed(() => {
  if (!isEditing.value || !originalBaselineEnd.value || !formModel.value.planned_end_date) return false
  return dayjs(formModel.value.planned_end_date).isAfter(dayjs(originalBaselineEnd.value))
})

async function handleSave() {
  if (!isEditing.value && !formModel.value.code?.trim() && formModel.value.name?.trim()) {
    formModel.value.code = buildAutoProjectCode(formModel.value.name)
  }
  if (!formModel.value.name?.trim() || !formModel.value.code?.trim()) {
    message.warning('请填写项目名称')
    return
  }
  if (isExtendingOverBaseline.value && !formModel.value.schedule_change_reason?.trim()) {
    message.warning(`计划结束日期超出锁定基线 ${originalBaselineEnd.value}，请填写排期变更原因`)
    return
  }
  saving.value = true
  try {
    if (isEditing.value) {
      const payload: Record<string, any> = {
        name: formModel.value.name.trim(),
        code: formModel.value.code.trim(),
        description: formModel.value.description,
        priority: formModel.value.priority,
        management_mode: formModel.value.management_mode,
        product_module: formModel.value.product_module || null,
        product_category: formModel.value.product_category || null,
        project_manager_ids: formModel.value.project_manager_ids || [],
        product_owner_ids: formModel.value.product_owner_ids || [],
        dev_lead_ids: formModel.value.dev_lead_ids || [],
        test_lead_ids: formModel.value.test_lead_ids || [],
        planned_start_date: formModel.value.planned_start_date || null,
        planned_end_date: formModel.value.planned_end_date || null,
        start_date: formModel.value.planned_start_date || null,
        end_date: formModel.value.planned_end_date || null,
      }
      if (formModel.value.status && formModel.value.status !== originalEditStatus.value) {
        payload.status = formModel.value.status
      }
      if (formModel.value.schedule_change_reason?.trim()) {
        payload.schedule_change_reason = formModel.value.schedule_change_reason.trim()
      }
      await projectWorkspaceApi.updateProject(formModel.value.id, payload)
      message.success('项目已更新')
    } else {
      const hasTpl = sceneCard.value !== 'blank' && Boolean(formModel.value.template_id)
      const payload = {
        name: formModel.value.name.trim(),
        code: formModel.value.code.trim(),
        description: formModel.value.description,
        status: formModel.value.status,
        priority: formModel.value.priority,
        management_mode: formModel.value.management_mode,
        visibility: formModel.value.visibility,
        template_id: hasTpl ? formModel.value.template_id : null,
        apply_template_milestones: hasTpl,
        init_default_containers: hasTpl && initDefaultContainers.value,
        product_module: formModel.value.product_module || null,
        product_category: formModel.value.product_category || null,
        project_manager_ids: formModel.value.project_manager_ids || [],
        product_owner_ids: formModel.value.product_owner_ids || [],
        dev_lead_ids: formModel.value.dev_lead_ids || [],
        test_lead_ids: formModel.value.test_lead_ids || [],
        planned_start_date: formModel.value.planned_start_date || null,
        planned_end_date: formModel.value.planned_end_date || null,
        start_date: formModel.value.planned_start_date || null,
        end_date: formModel.value.planned_end_date || null,
        is_reviewed: formModel.value.is_reviewed,
      }
      const created = await projectWorkspaceApi.createProject(payload)
      message.success(
        payload.init_default_containers
          ? '项目已创建，已自动就绪阶段节点与首发版本/迭代'
          : '项目已创建'
      )
      modalVisible.value = false
      await fetchList()
      openWorkspace(created)
      return
    }
    modalVisible.value = false
    await fetchList()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '保存失败')
  } finally {
    saving.value = false
  }
}

async function handleDelete(record: Project) {
  try {
    const check = await projectWorkspaceApi.deleteCheck(record.id)
    Modal.confirm({
      title: `确认软删除项目「${record.name}」？`,
      content: `该项目关联 ${check.milestones_count} 个里程碑、${check.versions_count} 个版本、${check.requirements_count ?? 0} 条需求、${check.tasks_count ?? 0} 条研发任务、${check.open_defects_count} 个未关缺陷、${check.test_plans_count} 个测试计划。${check.soft_delete_note}`,
      okType: 'danger',
      onOk: async () => {
        await projectWorkspaceApi.deleteProject(record.id)
        message.success('项目已软删除')
        await fetchList()
      },
    })
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '无权删除该项目（仅项目所有者或超管可删除）')
  }
}

function getSegments(p: Project) {
  const ms = p.metrics_cache_json?.milestones || { total: 0, completed: 0, in_progress: 0, delayed: 0 }
  const total = Math.max(ms.total || 0, 1)
  return {
    done: Math.round(((ms.completed || 0) / total) * 100),
    active: Math.round(((ms.in_progress || 0) / total) * 100),
    delayed: Math.round(((ms.delayed || 0) / total) * 100),
  }
}

const statusOptions = [
  { value: ProjectStatus.NEW, label: '新建' },
  { value: ProjectStatus.PLANNED, label: '规划中' },
  { value: ProjectStatus.IN_PROGRESS, label: '进行中' },
  { value: ProjectStatus.PUBLISHED, label: '已发布' },
  { value: ProjectStatus.SUSPENDED, label: '已暂停' },
  { value: ProjectStatus.ARCHIVED, label: '已归档' },
]

const columns = [
  { title: '', key: 'fav', width: 40 },
  { title: '项目名称 / 编码', key: 'name', width: 235 },
  { title: '健康灯与根因', key: 'health', width: 210 },
  { title: '阶段综合进度', key: 'progress', width: 160 },
  { title: '需求 / 研发·测试任务', key: 'work_items', width: 195 },
  { title: '测试执行 / 去重通过率', key: 'testing', width: 145 },
  { title: '未关缺陷', key: 'defects', width: 110 },
  { title: '状态', key: 'status', width: 115 },
  { title: '计划 / 基线结束日', key: 'dates', width: 148 },
  { title: '操作', key: 'action', width: 180, fixed: 'right' as const },
]

const healthSummaryCounts = computed(() => ({
  red: projects.value.filter((p) => p.health_status === 'red').length,
  yellow: projects.value.filter((p) => p.health_status === 'yellow').length,
  green: projects.value.filter((p) => !p.health_status || p.health_status === 'green').length,
}))
</script>

<template>
  <div class="proj-list-root">
    <!-- 顶部栏 -->
    <div class="pl-header">
      <div class="pl-left">
        <h2 class="pl-title">项目管理</h2>
        <div class="health-summary-pills">
          <a-tag color="red">🔴 风险 {{ healthSummaryCounts.red }}</a-tag>
          <a-tag color="orange">🟡 关注 {{ healthSummaryCounts.yellow }}</a-tag>
          <a-tag color="green">🟢 正常 {{ healthSummaryCounts.green }}</a-tag>
        </div>
      </div>
      <div class="pl-right">
        <a-input
          v-model:value="searchKeyword"
          placeholder="搜索项目名/编码"
          allow-clear
          style="width: 200px"
          @press-enter="fetchList"
          @change="!searchKeyword && fetchList()"
        >
          <template #prefix><SearchOutlined /></template>
        </a-input>
        <a-radio-group :value="viewMode" button-style="solid" size="middle" @change="(e: any) => setViewMode(e.target.value)">
          <a-radio-button value="table"><TableOutlined /> 列表</a-radio-button>
          <a-radio-button value="card"><AppstoreOutlined /> 红黑榜</a-radio-button>
          <a-radio-button value="roadmap">组合路线图</a-radio-button>
          <a-radio-button value="workload">人员负载</a-radio-button>
        </a-radio-group>
        <a-button
          v-if="userStore.hasPermission('mgmt:project:edit')"
          type="primary"
          @click="handleCreate"
        >
          <template #icon><PlusOutlined /></template>新建项目
        </a-button>
      </div>
    </div>

    <!-- 快捷视角芯片 + 自定义保存视图（路线图与负载视图由子面板管理活跃项目范围） -->
    <div v-if="viewMode === 'table' || viewMode === 'card'" class="scope-bar" style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px">
      <a-radio-group v-model:value="scopeFilter" size="small" @change="fetchList">
        <a-radio-button value="all">全部项目</a-radio-button>
        <a-radio-button value="favorite">⭐ 星标置顶</a-radio-button>
        <a-radio-button value="mine">我参与的</a-radio-button>
        <a-radio-button value="active">进行中</a-radio-button>
        <a-radio-button value="risk">红黄灯预警</a-radio-button>
        <a-radio-button value="archived">已归档</a-radio-button>
      </a-radio-group>
      <div style="display: flex; align-items: center; gap: 6px; flex-wrap: wrap">
        <a-tag
          v-for="sv in savedViews"
          :key="sv.id"
          :color="sv.is_shared ? 'purple' : 'blue'"
          :closable="sv.is_mine"
          style="cursor: pointer; margin: 0"
          @click="applySavedView(sv)"
          @close.prevent="handleDeleteSavedView(sv.id)"
        >
          {{ sv.is_shared ? '团队·' : '' }}{{ sv.name }}
        </a-tag>
        <a-button size="small" type="dashed" @click="saveViewOpen = true">保存当前视图</a-button>
      </div>
    </div>

    <!-- 主列表 / 卡片 / 组合路线图 / 人员负载热力图区 -->
    <div class="pl-body">
      <PortfolioViewsPanel v-if="viewMode === 'roadmap'" mode="roadmap" />
      <PortfolioViewsPanel v-else-if="viewMode === 'workload'" mode="workload" />
      <a-table
        v-else-if="viewMode === 'table'"
        :columns="columns"
        :data-source="projects"
        :loading="loading"
        row-key="id"
        size="middle"
        :custom-row="getProjectTableCustomRow"
        :scroll="{ x: 1320 }"
        :pagination="{ pageSize: 15, showSizeChanger: true, showTotal: (t: number) => `共 ${t} 个项目` }"
      >
        <template #bodyCell="{ column, record }">
          <template v-if="column.key === 'fav'">
            <a-button type="text" size="small" @click.stop="handleToggleFavorite(record)">
              <StarFilled v-if="record.is_favorite" style="color: #f59e0b" />
              <StarOutlined v-else style="color: rgba(255, 255, 255, 0.3)" />
            </a-button>
          </template>
          <template v-else-if="column.key === 'name'">
            <div class="proj-name-cell" @click="openWorkspace(record)">
              <div class="pn-main">
                <a class="pn-link">{{ record.name }}</a>
                <a-tag v-if="record.visibility === 'members_only'" color="volcano" size="small" style="margin: 0">
                  <LockOutlined /> 私密
                </a-tag>
              </div>
              <div class="pn-sub">
                <span>{{ record.code }}</span>
                <span>·</span>
                <span>{{ record.management_mode || 'scrum' }}</span>
                <span v-if="record.product_module">· {{ record.product_module }}</span>
              </div>
            </div>
          </template>
          <template v-else-if="column.key === 'health'">
            <div style="display: flex; flex-wrap: wrap; gap: 4px; align-items: center">
              <a-tag :color="record.health_status === 'red' ? 'red' : record.health_status === 'yellow' ? 'orange' : 'green'" style="margin: 0">
                {{ record.health_status === 'red' ? '🔴 风险' : record.health_status === 'yellow' ? '🟡 关注' : '🟢 正常' }}
              </a-tag>
              <a-tag
                v-for="(r, idx) in (record.health_reasons_json || []).slice(0, 1)"
                :key="idx"
                :color="r.level === 'red' ? 'error' : 'warning'"
                style="cursor: pointer; margin: 0; font-size: 11px"
                @click.stop="openWorkspace(record, r.code === 'sprint_burndown_lag' ? 'plan' : (r.code === 'high_risk_overdue' || r.code === 'high_risk_open') ? 'docs' : (r.code === 'open_p0_defects' || r.code === 'open_p1_defects') ? 'work_items' : (r.target_tab || 'plan'), r.code === 'sprint_burndown_lag' ? (r.target_id ? { view: 'sprints', sprint: r.target_id } : { view: 'sprints' }) : (r.code === 'high_risk_overdue' || r.code === 'high_risk_open') ? (r.target_id ? { risk: r.target_id } : undefined) : (r.code === 'open_p0_defects' || r.code === 'open_p1_defects') ? { sub: 'defects' } : (r.target_id && (r.target_tab || 'plan') === 'plan' ? { milestone: r.target_id } : undefined))"
              >
                {{ r.label }}
              </a-tag>
            </div>
          </template>
          <template v-else-if="column.key === 'progress'">
            <div style="display: flex; align-items: center; gap: 8px">
              <div class="mini-multi-bar">
                <div class="mm-done" :style="{ width: `${getSegments(record).done}%` }" />
                <div class="mm-act" :style="{ width: `${getSegments(record).active}%` }" />
                <div class="mm-del" :style="{ width: `${getSegments(record).delayed}%` }" />
              </div>
              <span v-if="record.metrics_cache_json && record.metrics_cache_json.has_plan === false && !((record.progress_pct ?? 0) > 0)" style="font-size: 11px; color: rgba(255,255,255,0.45)">待排期</span>
              <span v-else style="font-size: 12px; font-weight: 600; min-width: 34px">{{ record.progress_pct ?? 0 }}%</span>
            </div>
          </template>
          <template v-else-if="column.key === 'work_items'">
            <div
              style="display: flex; flex-wrap: wrap; gap: 4px; cursor: pointer"
              @click.stop="openWorkspace(record, 'work_items')"
            >
              <a-tag color="cyan" size="small" style="margin: 0">
                需 {{ record.metrics_cache_json?.requirements?.done ?? 0 }}/{{ record.metrics_cache_json?.requirements?.total ?? 0 }}
              </a-tag>
              <a-tag color="blue" size="small" style="margin: 0">
                研 {{ record.metrics_cache_json?.tasks?.dev_done ?? record.metrics_cache_json?.tasks?.done ?? 0 }}/{{ record.metrics_cache_json?.tasks?.dev_total ?? record.metrics_cache_json?.tasks?.total ?? 0 }}
              </a-tag>
              <a-tag
                v-if="(record.metrics_cache_json?.tasks?.qa_total || 0) > 0"
                color="purple"
                size="small"
                style="margin: 0"
              >
                测 {{ record.metrics_cache_json?.tasks?.qa_done ?? 0 }}/{{ record.metrics_cache_json?.tasks?.qa_total }}
              </a-tag>
            </div>
          </template>
          <template v-else-if="column.key === 'status'">
            <a-select
              :value="record.status"
              size="small"
              style="width: 102px"
              :disabled="!canManageProject(record)"
              :options="statusOptions"
              @change="(v: any) => handleInlineStatus(record, v)"
            />
          </template>
          <template v-else-if="column.key === 'defects'">
            <div style="cursor: pointer" @click.stop="openWorkspace(record, 'work_items')">
              <span>{{ record.metrics_cache_json?.defects?.open ?? 0 }}</span>
              <a-tag v-if="(record.metrics_cache_json?.defects?.p0 || 0) > 0" color="red" size="small" style="margin-left: 4px">
                P0:{{ record.metrics_cache_json.defects.p0 }}
              </a-tag>
              <a-tag v-else-if="(record.metrics_cache_json?.defects?.p1 || 0) > 0" color="orange" size="small" style="margin-left: 4px">
                P1:{{ record.metrics_cache_json.defects.p1 }}
              </a-tag>
            </div>
          </template>
          <template v-else-if="column.key === 'testing'">
            <div
              v-if="(record.metrics_cache_json?.testing?.plan_count || 0) > 0"
              style="cursor: pointer; line-height: 1.35"
              @click.stop="openWorkspace(record, 'releases')"
            >
              <div style="font-weight: 600; color: #34d399">{{ record.metrics_cache_json.testing.pass_rate }}% 通过</div>
              <div style="font-size: 11px; color: #94a3b8">
                执 {{ record.metrics_cache_json.testing.execution_rate ?? 0 }}% · {{ record.metrics_cache_json.testing.plan_count }}计划
              </div>
            </div>
            <span v-else style="color: #94a3b8">未建计划</span>
          </template>
          <template v-else-if="column.key === 'dates'">
            <div style="font-size: 12px">
              <div>{{ record.planned_end_date || record.end_date || '未设' }}</div>
              <div v-if="record.baseline_end_date" style="font-size: 11px; color: #94a3b8">基线 {{ record.baseline_end_date }}</div>
            </div>
          </template>
          <template v-else-if="column.key === 'action'">
            <a-space size="small">
              <a-button type="link" size="small" style="padding: 0" @click="openWorkspace(record)">进入工作台</a-button>
              <a-button type="link" size="small" style="padding: 0" @click="aiProject = record; aiDrawerOpen = true">
                <RobotOutlined />
              </a-button>
              <a-button v-if="userStore.hasPermission('mgmt:project:edit') && canManageProject(record)" type="link" size="small" style="padding: 0" @click="handleEdit(record)">
                <EditOutlined />
              </a-button>
              <a-button v-if="userStore.hasPermission('mgmt:project:delete') && canOwnerProject(record)" type="link" size="small" danger style="padding: 0" @click="handleDelete(record)">
                <DeleteOutlined />
              </a-button>
            </a-space>
          </template>
        </template>
      </a-table>

      <!-- 红黑榜卡片视图 -->
      <div v-else class="card-grid">
        <div
          v-for="p in projects"
          :key="p.id"
          class="proj-card"
          :class="`h-${p.health_status || 'green'}`"
          @click="openWorkspace(p)"
        >
          <div class="pc-top">
            <div class="pc-name-wrap">
              <StarFilled v-if="p.is_favorite" style="color: #f59e0b" @click.stop="handleToggleFavorite(p)" />
              <StarOutlined v-else style="color: rgba(255, 255, 255, 0.3)" @click.stop="handleToggleFavorite(p)" />
              <span class="pc-name">{{ p.name }}</span>
            </div>
            <a-tag :color="p.health_status === 'red' ? 'red' : p.health_status === 'yellow' ? 'orange' : 'green'" style="margin: 0">
              {{ p.health_status === 'red' ? '🔴 风险' : p.health_status === 'yellow' ? '🟡 关注' : '🟢 正常' }}
            </a-tag>
          </div>
          <div class="pc-code">{{ p.code }} · {{ p.management_mode }} · {{ p.visibility === 'members_only' ? '🔒 私密' : '公开' }}</div>
          <div class="mini-multi-bar" style="width: 100%; height: 8px; margin: 10px 0 6px">
            <div class="mm-done" :style="{ width: `${getSegments(p).done}%` }" />
            <div class="mm-act" :style="{ width: `${getSegments(p).active}%` }" />
            <div class="mm-del" :style="{ width: `${getSegments(p).delayed}%` }" />
          </div>
          <div class="pc-metrics" style="flex-wrap: wrap; gap: 8px">
            <span>阶段 <b>{{ p.metrics_cache_json?.has_plan === false && !((p.progress_pct ?? 0) > 0) ? '待排期' : `${p.progress_pct ?? 0}%` }}</b></span>
            <span>需求 <b>{{ p.metrics_cache_json?.requirements?.done ?? 0 }}/{{ p.metrics_cache_json?.requirements?.total ?? 0 }}</b></span>
            <span>研发 <b>{{ p.metrics_cache_json?.tasks?.dev_done ?? p.metrics_cache_json?.tasks?.done ?? 0 }}/{{ p.metrics_cache_json?.tasks?.dev_total ?? p.metrics_cache_json?.tasks?.total ?? 0 }}</b></span>
            <span v-if="(p.metrics_cache_json?.tasks?.qa_total || 0) > 0">测试任务 <b>{{ p.metrics_cache_json?.tasks?.qa_done ?? 0 }}/{{ p.metrics_cache_json?.tasks?.qa_total }}</b></span>
            <span>通过率 <b>{{ p.metrics_cache_json?.testing?.pass_rate ?? 0 }}%</b></span>
            <span>未关缺陷 <b>{{ p.metrics_cache_json?.defects?.open ?? 0 }}</b></span>
          </div>
          <div class="pc-reasons">
            <a-tag
              v-for="(r, idx) in (p.health_reasons_json || []).slice(0, 2)"
              :key="idx"
              :color="r.level === 'red' ? 'error' : 'warning'"
              size="small"
              style="margin: 0; cursor: pointer"
              @click.stop="openWorkspace(p, r.code === 'sprint_burndown_lag' ? 'plan' : (r.code === 'high_risk_overdue' || r.code === 'high_risk_open') ? 'docs' : (r.code === 'open_p0_defects' || r.code === 'open_p1_defects') ? 'work_items' : (r.target_tab || 'plan'), r.code === 'sprint_burndown_lag' ? (r.target_id ? { view: 'sprints', sprint: r.target_id } : { view: 'sprints' }) : (r.code === 'high_risk_overdue' || r.code === 'high_risk_open') ? (r.target_id ? { risk: r.target_id } : undefined) : (r.code === 'open_p0_defects' || r.code === 'open_p1_defects') ? { sub: 'defects' } : (r.target_id && (r.target_tab || 'plan') === 'plan' ? { milestone: r.target_id } : undefined))"
            >
              {{ r.label }}
            </a-tag>
          </div>
        </div>
      </div>
    </div>

    <!-- 新建（5 秒极简 4 场景卡向导） / 编辑项目弹窗 -->
    <a-modal
      v-model:open="modalVisible"
      :title="isEditing ? '编辑项目信息' : '新建项目（填名称 + 选场景，5 秒开箱即用）'"
      width="680px"
      :confirm-loading="saving"
      :ok-text="isEditing ? '保存修改' : '立即创建并进入项目'"
      @ok="handleSave"
    >
      <!-- ==================== 新建态：5 秒零门槛极简向导 ==================== -->
      <a-form v-if="!isEditing" layout="vertical">
        <a-form-item label="项目名称" required style="margin-bottom: 14px">
          <a-input
            v-model:value="formModel.name"
            size="large"
            placeholder="输入项目名称，如：星云客户端 v3.2 研发..."
            @update:value="onNameInputForAutoCode"
            @press-enter="handleSave"
          />
        </a-form-item>

        <a-form-item label="选择项目协作方式" style="margin-bottom: 12px">
          <div class="scene-cards-grid">
            <div
              v-for="sc in SCENE_CARDS"
              :key="sc.key"
              class="scene-card"
              :class="{ active: sceneCard === sc.key }"
              @click="selectSceneCard(sc.key)"
            >
              <div class="sc-head">
                <span class="sc-icon">{{ sc.icon }}</span>
                <strong class="sc-title">{{ sc.title }}</strong>
                <a-tag v-if="sc.badge" color="blue" size="small" style="margin-left: auto; margin-right: 0">{{ sc.badge }}</a-tag>
              </div>
              <div class="sc-desc">{{ sc.desc }}</div>
            </div>
          </div>
        </a-form-item>

        <!-- 非空白场景：轻量模板切换（无损兼容团队另存自定义模板）+ 容器自动初始化勾选 -->
        <div v-if="sceneCard !== 'blank'" class="scene-tpl-bar">
          <div class="stb-row">
            <span class="stb-lbl">阶段模板：</span>
            <a-select
              v-model:value="formModel.template_id"
              size="small"
              style="flex: 1; min-width: 220px"
              placeholder="选择阶段节点模板"
            >
              <a-select-option v-for="t in sceneCompatibleTemplates" :key="t.id" :value="t.id">
                {{ t.is_system ? '' : '【团队模板】' }}{{ t.name }}（{{ t.milestones_count }} 个阶段节点）
              </a-select-option>
            </a-select>
          </div>
          <a-checkbox v-model:checked="initDefaultContainers" style="margin-top: 8px; font-size: 13px">
            {{
              sceneCard === 'kanban'
                ? '同步创建初始版本 (v1.0.0)'
                : '同步创建首发版本 (v1.0.0) 与首期双周迭代 (Sprint 1)'
            }}
          </a-checkbox>
        </div>

        <div class="create-more-wrap">
          <button type="button" class="create-more-toggle" @click="showCreateMore = !showCreateMore">
            <span>更多可选设置（负责人 / 起止日期 / 可见性 / 编码 {{ formModel.code }}）</span>
            <span>{{ showCreateMore ? '▴ 收起' : '▾ 展开微调' }}</span>
          </button>

          <div v-if="showCreateMore" class="create-more-body">
            <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px">
              <a-form-item label="项目编码（已自动生成，可微调）">
                <a-input
                  v-model:value="formModel.code"
                  placeholder="字母开头，如 proj-nebula-a7k"
                  @input="codeManuallyEdited = true"
                />
              </a-form-item>
              <a-form-item label="数据可见性">
                <a-select v-model:value="formModel.visibility">
                  <a-select-option value="open">全租户公开可见（默认）</a-select-option>
                  <a-select-option value="members_only">仅项目成员可见（私密隔离）</a-select-option>
                </a-select>
              </a-form-item>
              <a-form-item label="计划开始日期">
                <a-input v-model:value="formModel.planned_start_date" type="date" />
              </a-form-item>
              <a-form-item label="计划结束日期">
                <a-input v-model:value="formModel.planned_end_date" type="date" />
              </a-form-item>
              <a-form-item label="项目经理 (PM · 默认本人)">
                <a-select v-model:value="formModel.project_manager_ids" mode="multiple" show-search option-filter-prop="label">
                  <a-select-option v-for="u in projectStore.users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
                    {{ u.full_name || u.username }}
                  </a-select-option>
                </a-select>
              </a-form-item>
              <a-form-item label="测试负责人">
                <a-select v-model:value="formModel.test_lead_ids" mode="multiple" show-search option-filter-prop="label">
                  <a-select-option v-for="u in projectStore.users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
                    {{ u.full_name || u.username }}
                  </a-select-option>
                </a-select>
              </a-form-item>
              <a-form-item label="项目优先级">
                <a-select v-model:value="formModel.priority">
                  <a-select-option value="P0">P0</a-select-option>
                  <a-select-option value="P1">P1</a-select-option>
                  <a-select-option value="P2">P2</a-select-option>
                  <a-select-option value="P3">P3</a-select-option>
                </a-select>
              </a-form-item>
              <a-form-item label="归属产品线 / 模块">
                <a-input v-model:value="formModel.product_module" placeholder="可选产品线" />
              </a-form-item>
            </div>
            <a-form-item label="项目目标与简介" style="margin-bottom: 0">
              <a-textarea v-model:value="formModel.description" :rows="2" />
            </a-form-item>
          </div>
        </div>
      </a-form>

      <!-- ==================== 编辑态：100% 保留全量治理与基线校验字段 ==================== -->
      <a-form v-else layout="vertical">
        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px">
          <a-form-item label="项目名称" required>
            <a-input v-model:value="formModel.name" />
          </a-form-item>
          <a-form-item label="项目编码" required>
            <a-input v-model:value="formModel.code" />
          </a-form-item>
          <a-form-item label="项目状态">
            <a-select v-model:value="formModel.status" :options="statusOptions" />
          </a-form-item>
          <a-form-item label="管理模式">
            <a-select v-model:value="formModel.management_mode">
              <a-select-option value="scrum">敏捷迭代研发</a-select-option>
              <a-select-option value="milestone">阶段节点管控</a-select-option>
              <a-select-option value="kanban">轻量日常看板</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="计划开始日期">
            <a-input v-model:value="formModel.planned_start_date" type="date" />
          </a-form-item>
          <a-form-item label="计划结束日期">
            <a-input v-model:value="formModel.planned_end_date" type="date" />
          </a-form-item>
          <a-form-item label="项目优先级">
            <a-select v-model:value="formModel.priority">
              <a-select-option value="P0">P0</a-select-option>
              <a-select-option value="P1">P1</a-select-option>
              <a-select-option value="P2">P2</a-select-option>
              <a-select-option value="P3">P3</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="归属产品线 / 模块">
            <a-input v-model:value="formModel.product_module" placeholder="可选产品线" />
          </a-form-item>
        </div>

        <a-form-item v-if="isExtendingOverBaseline" label="超出锁定基线排期变更原因（必填）" required>
          <a-input
            v-model:value="formModel.schedule_change_reason"
            :placeholder="`新计划结束日晚于锁定基线 ${originalBaselineEnd}，请填写变更原因`"
          />
        </a-form-item>

        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 12px">
          <a-form-item label="项目经理 (PM · 自动授管理员权)">
            <a-select v-model:value="formModel.project_manager_ids" mode="multiple" show-search option-filter-prop="label">
              <a-select-option v-for="u in projectStore.users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
                {{ u.full_name || u.username }}
              </a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="测试负责人">
            <a-select v-model:value="formModel.test_lead_ids" mode="multiple" show-search option-filter-prop="label">
              <a-select-option v-for="u in projectStore.users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
                {{ u.full_name || u.username }}
              </a-select-option>
            </a-select>
          </a-form-item>
        </div>

        <a-form-item label="项目目标与简介">
          <a-textarea v-model:value="formModel.description" :rows="2" />
        </a-form-item>
      </a-form>
    </a-modal>

    <!-- AI 助手抽屉 -->
    <a-drawer
      v-model:open="aiDrawerOpen"
      :title="`AI 项目分析 · ${aiProject?.name || ''}`"
      width="500"
      :body-style="{ padding: '12px', height: '100%', display: 'flex', flexDirection: 'column' }"
      destroy-on-close
    >
      <EntityAiPanel
        v-if="aiProject"
        entity-type="project"
        :entity-id="aiProject.id"
        :entity-title="aiProject.name"
        :project-id="aiProject.id"
      />
    </a-drawer>
    <!-- 保存自定义视图弹窗 -->
    <a-modal v-model:open="saveViewOpen" title="保存当前筛选与视图为快捷入口" @ok="handleSaveCurrentView">
      <a-form layout="vertical">
        <a-form-item label="视图名称" required>
          <a-input v-model:value="saveViewName" placeholder="如：Q4 高风险项目看板" />
        </a-form-item>
        <a-checkbox v-model:checked="saveViewShared">共享给全租户团队成员可见</a-checkbox>
      </a-form>
    </a-modal>
  </div>
</template>

<style scoped>
.proj-list-root {
  flex: 1;
  min-height: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  padding: 16px 20px;
  background: #141414;
  overflow: hidden;
  gap: 12px;
}
.pl-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}
.pl-left,
.pl-right {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.pl-title {
  margin: 0;
  font-size: 18px;
  font-weight: 700;
  color: rgba(255, 255, 255, 0.92);
}
.health-summary-pills {
  display: flex;
  gap: 4px;
}
.scope-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.pl-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  background: #1f1f1f;
  border: 1px solid #303030;
  border-radius: 10px;
  padding: 12px;
}
.proj-name-cell {
  cursor: pointer;
}
.pn-main {
  display: flex;
  align-items: center;
  gap: 6px;
}
.pn-link {
  font-weight: 600;
  color: #60a5fa;
}
.pn-sub {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.45);
  display: flex;
  gap: 4px;
}
.mini-multi-bar {
  width: 96px;
  height: 8px;
  border-radius: 4px;
  background: rgba(255, 255, 255, 0.1);
  overflow: hidden;
  display: flex;
}
.mm-done {
  background: #10b981;
}
.mm-act {
  background: #3b82f6;
}
.mm-del {
  background: #ef4444;
}
.card-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(290px, 1fr));
  gap: 12px;
}
.proj-card {
  background: #262626;
  border: 1px solid #303030;
  border-top: 4px solid #10b981;
  border-radius: 10px;
  padding: 14px;
  cursor: pointer;
  transition: all 0.15s;
}
.proj-card.h-red {
  border-top-color: #ef4444;
  background: rgba(239, 68, 68, 0.08);
}
.proj-card.h-yellow {
  border-top-color: #f59e0b;
}
.proj-card:hover {
  box-shadow: 0 4px 14px rgba(0, 0, 0, 0.35);
  border-color: #434343;
  transform: translateY(-2px);
}
.pc-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}
.pc-name-wrap {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.pc-name {
  font-weight: 700;
  font-size: 14px;
  color: rgba(255, 255, 255, 0.92);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pc-code {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.5);
  margin-top: 4px;
}
.pc-metrics {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.65);
  margin-bottom: 8px;
}
.pc-metrics b {
  color: rgba(255, 255, 255, 0.92);
}
.pc-reasons {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  min-height: 22px;
}
.scene-cards-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
}
.scene-card {
  border: 1px solid #303030;
  background: rgba(255, 255, 255, 0.03);
  border-radius: 10px;
  padding: 11px 13px;
  cursor: pointer;
  transition: all 0.16s ease;
}
.scene-card:hover {
  border-color: rgba(59, 130, 246, 0.55);
  background: rgba(59, 130, 246, 0.06);
}
.scene-card.active {
  border-color: #3b82f6;
  background: rgba(37, 99, 235, 0.14);
  box-shadow: 0 0 0 1px rgba(59, 130, 246, 0.35);
}
.sc-head {
  display: flex;
  align-items: center;
  gap: 7px;
  margin-bottom: 5px;
}
.sc-icon {
  font-size: 16px;
}
.sc-title {
  font-size: 14px;
  color: rgba(255, 255, 255, 0.94);
}
.sc-desc {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.58);
  line-height: 1.45;
}
.scene-tpl-bar {
  background: rgba(255, 255, 255, 0.03);
  border: 1px solid #303030;
  border-radius: 8px;
  padding: 10px 12px;
  margin-bottom: 12px;
}
.stb-row {
  display: flex;
  align-items: center;
  gap: 8px;
}
.stb-lbl {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.65);
  white-space: nowrap;
}
.create-more-wrap {
  border-top: 1px dashed #303030;
  padding-top: 8px;
}
.create-more-toggle {
  width: 100%;
  display: flex;
  justify-content: space-between;
  align-items: center;
  background: transparent;
  border: none;
  padding: 6px 2px;
  font-size: 12px;
  color: #60a5fa;
  cursor: pointer;
}
.create-more-toggle:hover {
  color: #93c5fd;
}
.create-more-body {
  margin-top: 10px;
}
</style>
