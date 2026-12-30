<script setup lang="ts">
/**
 * 现代项目指挥工作台（/management/projects/:id · v2.3 对标飞书零门槛体验）
 *
 * 严格遵循全局固定视口滚动架构：flex: 1; min-height: 0; height: 100%;
 * - 顶栏去伪开关，`仅看我的` 仅在支持过滤的 Tab 智能显隐，项目 AI 与全局 AI 抽屉双向严格互斥；
 * - 外壳层统一托管按需懒加载工作项抽屉：任意 Tab（概览/甘特/迭代/风险带）点击单据原地滑出抽屉，零跳 Tab 迷路；
 * - 新项目 0 数据时展示 1→2→3 傻瓜式起步引导条（有首条数据或点关闭后永久退隐）。
 */
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import {
  ArrowLeftOutlined,
  CalendarOutlined,
  CloseOutlined,
  FileTextOutlined,
  FireOutlined,
  FundProjectionScreenOutlined,
  LockOutlined,
  PlusOutlined,
  RobotOutlined,
  RocketOutlined,
  SettingOutlined,
  StarFilled,
  StarOutlined,
  UnorderedListOutlined,
  UnlockOutlined,
} from '@ant-design/icons-vue'
import { useProjectStore } from '@/stores/project'
import { useUserStore } from '@/stores/user'
import { notifyEntityPanelOpened, unregisterEntityPanelCloser } from '@/stores/aiUiState'
import { isModuleEnabled } from '@/core/moduleRegistry'
import type { Project } from '@/types'
import { projectWorkspaceApi } from '@/modules/projects/api/projectApi'
import { requirementApi, taskApi } from '@/modules/work-items/api/reqTaskApi'
import EntityAiPanel from '@/components/ai/EntityAiPanel.vue'
import ProjectOverviewTab from '@/modules/projects/components/ProjectOverviewTab.vue'
import ProjectMasterGantt from '@/modules/projects/components/ProjectMasterGantt.vue'
import ProjectWorkItemsTab from '@/modules/projects/components/ProjectWorkItemsTab.vue'
import ProjectReleasesTab from '@/modules/projects/components/ProjectReleasesTab.vue'
import ProjectDocsTab from '@/modules/projects/components/ProjectDocsTab.vue'
import ProjectMembersSettingsTab from '@/modules/projects/components/ProjectMembersSettingsTab.vue'

const RequirementDetailContent = defineAsyncComponent(
  () => import('@/modules/work-items/requirements/components/RequirementDetailContent.vue')
)
const TaskDetailContent = defineAsyncComponent(
  () => import('@/modules/work-items/tasks/components/TaskDetailContent.vue')
)
const DefectDetailContent = defineAsyncComponent(
  () => import('@/modules/work-items/defects/components/DefectDetailContent.vue')
)

const route = useRoute()
const router = useRouter()
const projectStore = useProjectStore()
const userStore = useUserStore()

const projectId = computed(() => String(route.params.id || ''))
const loading = ref(false)
const project = ref<Project | null>(null)
const accessDeniedMsg = ref<string | null>(null)
const activeTabRef = ref<any>(null)

const validTabs = ['overview', 'plan', 'work_items', 'releases', 'docs', 'settings']
const activeTab = ref<string>(
  validTabs.includes(String(route.query.tab || '')) ? String(route.query.tab) : 'overview'
)
const onlyMine = ref(false)
const showOnlyMineSwitch = computed(() => ['plan', 'work_items', 'docs'].includes(activeTab.value))

// 项目 AI 抽屉与全局悬浮 AI 严格双向互斥
const aiDrawerOpen = ref(false)
const closeWorkspaceAi = () => {
  aiDrawerOpen.value = false
}
watch(aiDrawerOpen, (open) => {
  if (open) {
    if (wsDrawerOpen.value) closeWsDrawer()
    notifyEntityPanelOpened(closeWorkspaceAi)
  } else {
    unregisterEntityPanelCloser(closeWorkspaceAi)
  }
})
onBeforeUnmount(() => {
  unregisterEntityPanelCloser(closeWorkspaceAi)
  window.removeEventListener('keydown', onWorkspaceKeydown)
})

const currentUserId = computed(() => userStore.userInfo?.id || '')
const canManage = computed(() => {
  if (userStore.userInfo?.is_superuser) return true
  const r = project.value?.current_user_role
  return r === 'superuser' || r === 'project_owner' || r === 'project_admin'
})
const canCollaborate = computed(() => {
  if (userStore.userInfo?.is_superuser) return true
  const r = project.value?.current_user_role
  if (r === 'viewer') return false
  if (project.value?.visibility === 'members_only') {
    return r === 'project_owner' || r === 'project_admin' || r === 'member'
  }
  return true
})
const isOwnerOrSuper = computed(() => {
  if (userStore.userInfo?.is_superuser) return true
  const r = project.value?.current_user_role
  return r === 'superuser' || r === 'project_owner'
})
const isFrozen = computed(() => ['archived', 'terminated'].includes(String(project.value?.status || '')))

// ==================== 外壳层统一原地工作项抽屉（零跳 Tab 迷路） ====================
type WorkItemKind = 'requirement' | 'task' | 'defect'
const wsDrawerOpen = ref(false)
const wsDrawerType = ref<WorkItemKind>('requirement')
const wsActiveId = ref('')
const wsDrawerStack = ref<Array<{ type: WorkItemKind; id: string; label: string }>>([])
const wsReqDetailRef = ref<any>(null)
const wsTaskDetailRef = ref<any>(null)

const wsNavBackLabel = computed(() => {
  const top = wsDrawerStack.value[wsDrawerStack.value.length - 1]
  return top ? `返回 ${top.label}` : ''
})

function openWorkspaceWorkItem(type: WorkItemKind, id: string, fromStack = false, currentLabel?: string) {
  if (!id) return
  if (fromStack && wsDrawerOpen.value && wsActiveId.value && !(wsDrawerType.value === type && wsActiveId.value === id)) {
    wsDrawerStack.value.push({
      type: wsDrawerType.value,
      id: wsActiveId.value,
      label: currentLabel || (wsDrawerType.value === 'requirement' ? '关联需求' : wsDrawerType.value === 'task' ? '上一任务' : '上一缺陷'),
    })
  } else if (!fromStack) {
    wsDrawerStack.value = []
  }
  wsDrawerType.value = type
  wsActiveId.value = id
  aiDrawerOpen.value = false
  wsDrawerOpen.value = true
}

function popWsDrawerStack() {
  const prev = wsDrawerStack.value.pop()
  if (!prev) return
  wsDrawerType.value = prev.type
  wsActiveId.value = prev.id
}

function closeWsDrawer() {
  wsDrawerOpen.value = false
  wsDrawerStack.value = []
}

async function onWsWorkItemUpdated() {
  await loadProject()
  activeTabRef.value?.reload?.()
}

async function onWsWorkItemDeleted() {
  closeWsDrawer()
  await loadProject()
  activeTabRef.value?.reload?.()
}

// ==================== 新项目 1→2→3 傻瓜式起步引导条（有数据或点 × 永久消失） ====================
const guideDismissed = ref(false)
const guideCreatedAny = ref(false)
const guideQuickOpen = ref(false)
const guideQuickKind = ref<'requirement' | 'task'>('requirement')
const guideQuickTitle = ref('')
const guideQuickPriority = ref('P1')
const guideCreating = ref(false)

function syncGuideDismissState() {
  guideCreatedAny.value = false
  if (!projectId.value) return
  guideDismissed.value = localStorage.getItem(`novadev_proj_guide_hide_${projectId.value}`) === '1'
}

function dismissGuideBar() {
  guideDismissed.value = true
  if (projectId.value) {
    localStorage.setItem(`novadev_proj_guide_hide_${projectId.value}`, '1')
  }
}

const showQuickStartGuide = computed(() => {
  if (!project.value || isFrozen.value || !canCollaborate.value || guideDismissed.value || guideCreatedAny.value) return false
  if (!isModuleEnabled('work_items')) return false
  const reqCnt = Number(project.value.metrics_cache_json?.requirements?.total || 0)
  const taskCnt = Number(project.value.metrics_cache_json?.tasks?.total || 0)
  return reqCnt === 0 && taskCnt === 0
})

function openGuideQuickModal(kind: 'requirement' | 'task') {
  guideQuickKind.value = kind
  guideQuickTitle.value = ''
  guideQuickPriority.value = 'P1'
  guideQuickOpen.value = true
}

async function submitGuideQuickCreate() {
  const title = guideQuickTitle.value.trim()
  if (!title || !projectId.value) {
    message.warning('请输入标题')
    return
  }
  guideCreating.value = true
  try {
    // 自动匹配当前项目活跃/首个迭代以享受自动排期继承
    let defaultSprintId: string | null = null
    try {
      const spRes = await projectWorkspaceApi.listSprints(projectId.value)
      const activeSp = (spRes.items || []).find((s: any) => s.status === 'active') || (spRes.items || [])[0]
      if (activeSp && activeSp.status !== 'completed') defaultSprintId = activeSp.id
    } catch {
      /* optional */
    }
    if (guideQuickKind.value === 'requirement') {
      const created = await requirementApi.create({
        project_id: projectId.value,
        sprint_id: defaultSprintId,
        title,
        priority: guideQuickPriority.value,
        status: 'ready',
      })
      message.success(`已录入首条需求 ${created.req_code}`)
    } else {
      const created = await taskApi.create({
        project_id: projectId.value,
        sprint_id: defaultSprintId,
        title,
        priority: guideQuickPriority.value,
        status: 'todo',
      })
      message.success(`已创建首个任务 ${created.task_code}`)
    }
    guideCreatedAny.value = true
    guideQuickOpen.value = false
    await loadProject()
    activeTabRef.value?.reload?.()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建失败')
  } finally {
    guideCreating.value = false
  }
}

function handleGuideStep2() {
  const reqCnt = Number(project.value?.metrics_cache_json?.requirements?.total || 0)
  if (project.value?.management_mode === 'kanban' || reqCnt === 0) {
    handleTabChange('work_items', { sub: 'tasks' })
    if (reqCnt === 0 && project.value?.management_mode !== 'kanban') {
      message.info('可直接在此快速创建任务，或先录入需求再一键按端拆解任务')
    }
  } else {
    handleTabChange('work_items', { sub: 'requirements' })
  }
}

function handleGuideStep3() {
  const msCnt = Number(project.value?.metrics_cache_json?.milestones?.total || 0)
  if (msCnt > 0) {
    handleTabChange('plan')
  } else if (isModuleEnabled('test_management')) {
    router.push({ path: '/testing/plans', query: { project_id: projectId.value, create: '1' } })
  } else {
    handleTabChange('releases')
  }
}

async function loadProject() {
  if (!projectId.value) return
  loading.value = true
  accessDeniedMsg.value = null
  try {
    project.value = await projectWorkspaceApi.getProject(projectId.value)
  } catch (e: any) {
    if (e?.response?.status === 403) {
      accessDeniedMsg.value = e?.response?.data?.detail || '您不是该私密项目的成员，请联系项目管理员添加后再访问'
    } else {
      message.error(e?.response?.data?.detail || '加载项目失败')
    }
    project.value = null
  } finally {
    loading.value = false
  }
}

async function toggleFavorite() {
  if (!project.value) return
  try {
    const res = await projectWorkspaceApi.toggleFavorite(project.value.id)
    project.value = { ...project.value, is_favorite: res.is_favorite }
    message.success(res.is_favorite ? '已星标置顶该项目' : '已取消星标')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '收藏操作失败')
  }
}

function switchProject(nextId: any) {
  if (!nextId || String(nextId) === projectId.value) return
  closeWsDrawer()
  aiDrawerOpen.value = false
  router.push({ path: `/management/projects/${nextId}`, query: { tab: activeTab.value } })
}

function handleTabChange(k: any, extraQuery?: Record<string, string>) {
  const tab = String(k)
  closeWsDrawer()
  activeTab.value = tab
  router.replace({ path: `/management/projects/${projectId.value}`, query: { tab, ...(extraQuery || {}) } })
}

function handleHealthReasonClick(r: { code?: string; target_tab?: string; target_id?: string | null }) {
  const code = String(r.code || '')
  if (code === 'sprint_burndown_lag') {
    handleTabChange('plan', r.target_id ? { view: 'sprints', sprint: r.target_id } : { view: 'sprints' })
    return
  }
  if (code === 'high_risk_overdue' || code === 'high_risk_open') {
    handleTabChange('docs', r.target_id ? { risk: r.target_id } : undefined)
    return
  }
  if (code === 'open_p0_defects' || code === 'open_p1_defects') {
    handleTabChange('work_items', { sub: 'defects' })
    return
  }
  const tab = r.target_tab || 'plan'
  const extra = r.target_id && tab === 'plan' ? { milestone: r.target_id } : undefined
  handleTabChange(tab, extra)
}

function healthColor(h?: string | null) {
  if (h === 'red') return 'red'
  if (h === 'yellow') return 'orange'
  return 'green'
}

function healthText(h?: string | null) {
  if (h === 'red') return '🔴 风险'
  if (h === 'yellow') return '🟡 关注'
  return '🟢 正常'
}

watch(projectId, () => {
  syncGuideDismissState()
  closeWsDrawer()
  aiDrawerOpen.value = false
  loadProject()
})
watch(
  () => route.query.tab,
  (t) => {
    if (t && validTabs.includes(String(t)) && String(t) !== activeTab.value) {
      closeWsDrawer()
      activeTab.value = String(t)
    }
  }
)

function onWorkspaceKeydown(e: KeyboardEvent) {
  if (!wsDrawerOpen.value) return
  if (
    document.querySelector(
      '.ant-modal-wrap:not([style*="display: none"]), .ant-select-dropdown:not(.ant-select-dropdown-hidden), .ant-popover:not(.ant-popover-hidden), .ant-dropdown:not(.ant-dropdown-hidden)'
    )
  ) {
    return
  }
  const target = e.target as HTMLElement | null
  if (
    target &&
    (['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName) ||
      target.isContentEditable ||
      target.closest('.ql-editor'))
  ) {
    return
  }
  if (e.key === 'Escape') {
    closeWsDrawer()
  } else if ((e.key === 'c' || e.key === 'C') && !e.metaKey && !e.ctrlKey && !e.altKey) {
    e.preventDefault()
    if (wsDrawerType.value === 'requirement') wsReqDetailRef.value?.focusComment?.()
    else if (wsDrawerType.value === 'task') wsTaskDetailRef.value?.focusComment?.()
  }
}

onMounted(async () => {
  window.addEventListener('keydown', onWorkspaceKeydown)
  syncGuideDismissState()
  await Promise.all([
    loadProject(),
    projectStore.projects.length ? Promise.resolve() : projectStore.fetchProjects(),
    projectStore.users.length ? Promise.resolve() : projectStore.fetchUsers(),
  ])
})
</script>

<template>
  <div class="workspace-root">
    <!-- 无权访问私密项目 Fail-Closed 清晰提示 -->
    <div v-if="accessDeniedMsg" class="denied-box">
      <a-result status="403" title="私密项目访问受限" :sub-title="accessDeniedMsg">
        <template #extra>
          <a-button type="primary" @click="router.push('/management/projects')">返回项目列表</a-button>
        </template>
      </a-result>
    </div>

    <template v-else>
      <!-- 固定顶部项目指挥栏 -->
      <div class="ws-header">
        <div class="wh-left">
          <a-button size="small" @click="router.push('/management/projects')">
            <template #icon><ArrowLeftOutlined /></template>
          </a-button>

          <!-- 项目下拉极速切换器 -->
          <a-select
            :value="projectId"
            show-search
            option-filter-prop="label"
            class="proj-switcher"
            :bordered="false"
            @change="switchProject"
          >
            <a-select-option
              v-for="p in projectStore.projects"
              :key="p.id"
              :value="p.id"
              :label="`${p.name} ${p.code}`"
            >
              {{ p.name }} <span style="color: #94a3b8; font-size: 12px">({{ p.code }})</span>
            </a-select-option>
          </a-select>

          <template v-if="project">
            <a-button type="text" size="small" @click="toggleFavorite">
              <StarFilled v-if="project.is_favorite" style="color: #f59e0b" />
              <StarOutlined v-else style="color: #94a3b8" />
            </a-button>
            <a-tag :color="healthColor(project.health_status)" style="margin: 0">
              {{ healthText(project.health_status) }}
            </a-tag>
            <a-tag
              v-for="(r, idx) in (project.health_reasons_json || []).slice(0, 2)"
              :key="idx"
              :color="r.level === 'red' ? 'error' : 'warning'"
              style="cursor: pointer; margin: 0"
              @click="handleHealthReasonClick(r)"
            >
              {{ r.label }}
            </a-tag>
            <a-tag v-if="project.visibility === 'members_only'" color="volcano" style="margin: 0">
              <LockOutlined /> 仅成员可见
            </a-tag>
            <a-tag v-else color="default" style="margin: 0">
              <UnlockOutlined /> 公开
            </a-tag>
            <a-tag v-if="isFrozen" color="purple" style="margin: 0">已归档·只读冻结</a-tag>
          </template>
        </div>

        <div class="wh-right">
          <a-switch
            v-if="showOnlyMineSwitch"
            v-model:checked="onlyMine"
            size="small"
            checked-children="仅看我的"
            un-checked-children="全项目"
          />
          <a-button v-if="isModuleEnabled('ai_platform')" type="primary" ghost size="small" @click="aiDrawerOpen = true">
            <template #icon><RobotOutlined /></template>项目 AI
          </a-button>
        </div>
      </div>

      <!-- 新项目 0 数据 1→2→3 起步引导条（一旦有首条需求/任务或手动关闭即永久退隐） -->
      <div v-if="showQuickStartGuide" class="ws-quickstart-bar">
        <div class="wqb-steps">
          <span class="wqb-greet">👋 3 步开启项目：</span>
          <a-button
            v-if="project?.management_mode === 'kanban'"
            type="primary"
            size="small"
            @click="openGuideQuickModal('task')"
          >
            <PlusOutlined /> ① 新建首个任务
          </a-button>
          <a-button v-else type="primary" size="small" @click="openGuideQuickModal('requirement')">
            <PlusOutlined /> ① 录入首批需求
          </a-button>
          <span class="wqb-arrow">➔</span>
          <a-button size="small" @click="handleGuideStep2">
            {{ project?.management_mode === 'kanban' ? '② 看板拖拽推进' : '② 拆任务并分派' }}
          </a-button>
          <span class="wqb-arrow">➔</span>
          <a-button size="small" @click="handleGuideStep3">
            <RocketOutlined /> ③ 一键建测试计划
          </a-button>
        </div>
        <a-button type="text" size="small" class="wqb-close" @click="dismissGuideBar">
          <CloseOutlined /> 关闭引导
        </a-button>
      </div>

      <!-- 6 大高内聚作战 Tab 栏（固定） -->
      <div class="ws-tabs-bar">
        <a-tabs :active-key="activeTab" @change="handleTabChange">
          <a-tab-pane key="overview">
            <template #tab><FireOutlined /> 概览</template>
          </a-tab-pane>
          <a-tab-pane key="plan">
            <template #tab><CalendarOutlined /> 计划与迭代</template>
          </a-tab-pane>
          <a-tab-pane key="work_items">
            <template #tab>
              <UnorderedListOutlined /> 工作项
              <a-tooltip
                v-if="(project?.metrics_cache_json?.defects?.open || 0) > 0"
                :title="`当前项目有 ${project?.metrics_cache_json?.defects?.open} 个未关闭缺陷`"
              >
                <a-badge
                  :count="project?.metrics_cache_json?.defects?.open"
                  :number-style="{ backgroundColor: '#ef4444', fontSize: '10px', height: '16px', lineHeight: '16px' }"
                  style="margin-left: 4px"
                />
              </a-tooltip>
            </template>
          </a-tab-pane>
          <a-tab-pane key="releases">
            <template #tab><FundProjectionScreenOutlined /> 版本与发布</template>
          </a-tab-pane>
          <a-tab-pane key="docs">
            <template #tab><FileTextOutlined /> 风险、文档与代码</template>
          </a-tab-pane>
          <a-tab-pane key="settings">
            <template #tab><SettingOutlined /> 成员与设置</template>
          </a-tab-pane>
        </a-tabs>
      </div>

      <!-- 独立滚动主内容区 -->
      <div class="ws-content" :class="{ 'is-gantt-mode': activeTab === 'plan' }">
        <a-spin v-if="loading && !project" style="margin: 60px auto; display: block" />
        <template v-else-if="project">
          <ProjectOverviewTab
            v-if="activeTab === 'overview'"
            ref="activeTabRef"
            :key="`ov-${projectId}`"
            :project-id="projectId"
            :project="project"
            :can-manage="canManage && !isFrozen"
            :is-frozen="isFrozen"
            :users="projectStore.users"
            @navigate-tab="handleTabChange"
            @open-work-item="openWorkspaceWorkItem"
            @changed="loadProject"
          />
          <ProjectMasterGantt
            v-else-if="activeTab === 'plan'"
            ref="activeTabRef"
            :key="`pl-${projectId}`"
            :project-id="projectId"
            :project="project"
            :can-manage="canManage && !isFrozen"
            :can-collaborate="canCollaborate && !isFrozen"
            :is-frozen="isFrozen"
            :current-user-id="currentUserId"
            :only-mine="onlyMine"
            :users="projectStore.users"
            @navigate-tab="handleTabChange"
            @open-work-item="openWorkspaceWorkItem"
            @update:only-mine="(v: boolean) => { onlyMine = v }"
            @changed="loadProject"
          />
          <ProjectWorkItemsTab
            v-else-if="activeTab === 'work_items'"
            ref="activeTabRef"
            :key="`wi-${projectId}`"
            :project-id="projectId"
            :project="project"
            :projects="projectStore.projects"
            :users="projectStore.users"
            :can-collaborate="canCollaborate && !isFrozen"
            :is-frozen="isFrozen"
            :only-mine="onlyMine"
            :current-user-id="currentUserId"
            @navigate-tab="handleTabChange"
            @changed="loadProject"
          />
          <ProjectReleasesTab
            v-else-if="activeTab === 'releases'"
            ref="activeTabRef"
            :key="`rl-${projectId}`"
            :project-id="projectId"
            :project="project"
            :can-manage="canManage && !isFrozen"
            :users="projectStore.users"
            @navigate-tab="handleTabChange"
            @open-work-item="openWorkspaceWorkItem"
            @changed="loadProject"
          />
          <ProjectDocsTab
            v-else-if="activeTab === 'docs'"
            ref="activeTabRef"
            :key="`dc-${projectId}`"
            :project-id="projectId"
            :can-collaborate="canCollaborate && !isFrozen"
            :can-manage="canManage && !isFrozen"
            :is-frozen="isFrozen"
            :only-mine="onlyMine"
            :users="projectStore.users"
            @navigate-tab="handleTabChange"
            @open-work-item="openWorkspaceWorkItem"
            @changed="loadProject"
          />
          <ProjectMembersSettingsTab
            v-else-if="activeTab === 'settings'"
            ref="activeTabRef"
            :key="`st-${projectId}`"
            :project-id="projectId"
            :project="project"
            :can-manage="canManage && !isFrozen"
            :is-owner-or-super="isOwnerOrSuper"
            :users="projectStore.users"
            @changed="loadProject"
          />
        </template>
      </div>

      <!-- 外壳层统一原地无遮罩分屏工作项抽屉（可边看背后甘特/概览/阻塞边点另一行丝滑切单，支持 Esc 关闭与 C 键评论） -->
      <a-drawer
        v-model:open="wsDrawerOpen"
        width="68%"
        :closable="false"
        :mask="false"
        :header-style="{ display: 'none' }"
        :content-wrapper-style="{
          boxShadow: '-14px 0 38px rgba(0, 0, 0, 0.65)',
          borderLeft: '1px solid rgba(255, 255, 255, 0.14)',
        }"
        :body-style="{ padding: 0, height: '100%', overflow: 'hidden' }"
        @close="wsDrawerStack = []"
      >
        <RequirementDetailContent
          v-if="wsDrawerOpen && wsDrawerType === 'requirement' && wsActiveId"
          ref="wsReqDetailRef"
          :requirement-id="wsActiveId"
          mode="drawer"
          :readonly="!canCollaborate || isFrozen"
          :nav-back-label="wsNavBackLabel"
          @close="closeWsDrawer"
          @nav-back="popWsDrawerStack"
          @open-fullscreen="(id: string) => router.push(`/requirements/${id}`)"
          @open-requirement="(id: string) => openWorkspaceWorkItem('requirement', id, true)"
          @open-task="(id: string) => openWorkspaceWorkItem('task', id, true)"
          @updated="onWsWorkItemUpdated"
          @deleted="onWsWorkItemDeleted"
        />
        <TaskDetailContent
          v-else-if="wsDrawerOpen && wsDrawerType === 'task' && wsActiveId"
          ref="wsTaskDetailRef"
          :task-id="wsActiveId"
          mode="drawer"
          :readonly="!canCollaborate || isFrozen"
          :nav-back-label="wsNavBackLabel"
          @close="closeWsDrawer"
          @nav-back="popWsDrawerStack"
          @open-fullscreen="(id: string) => router.push(`/tasks/${id}`)"
          @open-task="(id: string) => openWorkspaceWorkItem('task', id, true)"
          @open-requirement="(id: string) => openWorkspaceWorkItem('requirement', id, true)"
          @updated="onWsWorkItemUpdated"
          @deleted="onWsWorkItemDeleted"
        />
        <DefectDetailContent
          v-else-if="wsDrawerOpen && wsDrawerType === 'defect' && wsActiveId"
          :defect-id="wsActiveId"
          mode="drawer"
          :readonly="!canCollaborate || isFrozen"
          @close="closeWsDrawer"
          @open-fullscreen="(id: string) => router.push(`/defects/${id}`)"
          @updated="onWsWorkItemUpdated"
          @deleted="onWsWorkItemDeleted"
        />
      </a-drawer>

      <!-- 新项目起步条快速录入弹窗 -->
      <a-modal
        v-model:open="guideQuickOpen"
        :title="guideQuickKind === 'requirement' ? '录入首批项目需求（自动对齐当前迭代排期）' : '新建首个项目任务'"
        :confirm-loading="guideCreating"
        ok-text="立即创建"
        @ok="submitGuideQuickCreate"
      >
        <a-form layout="vertical">
          <a-form-item :label="guideQuickKind === 'requirement' ? '需求标题' : '任务标题'" required>
            <a-input
              v-model:value="guideQuickTitle"
              placeholder="输入标题，按 Enter 快速创建..."
              @press-enter="submitGuideQuickCreate"
            />
          </a-form-item>
          <a-form-item label="优先级">
            <a-radio-group v-model:value="guideQuickPriority" button-style="solid" size="small">
              <a-radio-button value="P0">P0</a-radio-button>
              <a-radio-button value="P1">P1</a-radio-button>
              <a-radio-button value="P2">P2</a-radio-button>
              <a-radio-button value="P3">P3</a-radio-button>
            </a-radio-group>
          </a-form-item>
        </a-form>
      </a-modal>

      <!-- 右侧 EntityAiPanel 抽屉（自动绑定当前项目上下文，与全局 AI 双向严格互斥） -->
      <a-drawer
        v-model:open="aiDrawerOpen"
        :title="`项目 AI 指挥官 · ${project?.name || ''}`"
        width="520"
        :body-style="{ padding: '12px', height: '100%', display: 'flex', flexDirection: 'column' }"
        destroy-on-close
      >
        <EntityAiPanel
          v-if="project"
          entity-type="project"
          :entity-id="project.id"
          :entity-title="project.name"
          :project-id="project.id"
          @draft-executed="() => { loadProject(); activeTabRef?.reload?.() }"
        />
      </a-drawer>
    </template>
  </div>
</template>

<style scoped>
.workspace-root {
  flex: 1;
  min-height: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  background: #141414;
  overflow: hidden;
}
.denied-box {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  background: #141414;
}
.ws-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  padding: 10px 18px;
  background: #1f1f1f;
  border-bottom: 1px solid #303030;
  flex-shrink: 0;
}
.wh-left,
.wh-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.proj-switcher {
  min-width: 200px;
  font-size: 16px;
  font-weight: 700;
}
.proj-switcher :deep(.ant-select-selection-item) {
  font-weight: 700;
  font-size: 15px;
  color: rgba(255, 255, 255, 0.92);
}
.ws-quickstart-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 7px 18px;
  background: linear-gradient(90deg, rgba(37, 99, 235, 0.16), rgba(16, 185, 129, 0.08));
  border-bottom: 1px solid rgba(59, 130, 246, 0.3);
  flex-shrink: 0;
}
.wqb-steps {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.wqb-greet {
  font-size: 13px;
  font-weight: 600;
  color: #93c5fd;
}
.wqb-arrow {
  color: rgba(255, 255, 255, 0.4);
  font-size: 12px;
}
.wqb-close {
  color: rgba(255, 255, 255, 0.55);
  font-size: 12px;
}
.ws-tabs-bar {
  background: #1f1f1f;
  padding: 0 18px;
  border-bottom: 1px solid #303030;
  flex-shrink: 0;
}
.ws-tabs-bar :deep(.ant-tabs-nav) {
  margin-bottom: 0;
}
.ws-content {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 14px 18px;
}
.ws-content.is-gantt-mode {
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
</style>
