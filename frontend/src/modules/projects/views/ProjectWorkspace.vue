<script setup lang="ts">
/**
 * 现代项目指挥工作台（/management/projects/:id）
 *
 * 严格遵循全局固定视口滚动架构：flex: 1; min-height: 0; height: 100%;
 * 顶部指挥栏 + 6 大高内聚作战视角（概览 & AI 简报 / 综合计划 / 工作项 / 测试与发布 / 文档与风险 / 设置）
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import {
  ArrowLeftOutlined,
  CalendarOutlined,
  FileTextOutlined,
  FireOutlined,
  FundProjectionScreenOutlined,
  LockOutlined,
  RobotOutlined,
  SettingOutlined,
  StarFilled,
  StarOutlined,
  UnorderedListOutlined,
  UnlockOutlined,
} from '@ant-design/icons-vue'
import { useProjectStore } from '@/stores/project'
import { useUserStore } from '@/stores/user'
import type { Project } from '@/types'
import { projectWorkspaceApi } from '@/modules/projects/api/projectApi'
import EntityAiPanel from '@/components/ai/EntityAiPanel.vue'
import ProjectOverviewTab from '@/modules/projects/components/ProjectOverviewTab.vue'
import ProjectMasterGantt from '@/modules/projects/components/ProjectMasterGantt.vue'
import ProjectWorkItemsTab from '@/modules/projects/components/ProjectWorkItemsTab.vue'
import ProjectReleasesTab from '@/modules/projects/components/ProjectReleasesTab.vue'
import ProjectDocsTab from '@/modules/projects/components/ProjectDocsTab.vue'
import ProjectMembersSettingsTab from '@/modules/projects/components/ProjectMembersSettingsTab.vue'

const route = useRoute()
const router = useRouter()
const projectStore = useProjectStore()
const userStore = useUserStore()

const projectId = computed(() => String(route.params.id || ''))
const loading = ref(false)
const project = ref<Project | null>(null)
const accessDeniedMsg = ref<string | null>(null)

const validTabs = ['overview', 'plan', 'work_items', 'releases', 'docs', 'settings']
const activeTab = ref<string>(
  validTabs.includes(String(route.query.tab || '')) ? String(route.query.tab) : 'overview'
)
const roleView = ref<'overview' | 'dev' | 'qa' | 'exec'>(
  ((localStorage.getItem('novadev_proj_role_view') as any) || 'overview')
)
const onlyMine = ref(false)
const aiDrawerOpen = ref(false)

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
  const res = await projectWorkspaceApi.toggleFavorite(project.value.id)
  project.value = { ...project.value, is_favorite: res.is_favorite }
  message.success(res.is_favorite ? '已星标置顶该项目' : '已取消星标')
}

function switchProject(nextId: any) {
  if (!nextId || String(nextId) === projectId.value) return
  router.push({ path: `/management/projects/${nextId}`, query: { tab: activeTab.value } })
}

function handleTabChange(k: any, extraQuery?: Record<string, string>) {
  const tab = String(k)
  activeTab.value = tab
  router.replace({ path: `/management/projects/${projectId.value}`, query: { tab, ...(extraQuery || {}) } })
}

function handleRoleViewChange(val: any) {
  roleView.value = val
  localStorage.setItem('novadev_proj_role_view', String(val))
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

watch(projectId, loadProject)
watch(
  () => route.query.tab,
  (t) => {
    if (t && validTabs.includes(String(t))) activeTab.value = String(t)
  }
)

onMounted(async () => {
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
              @click="handleTabChange(r.target_tab || 'plan', r.target_id && (r.target_tab || 'plan') === 'plan' ? { milestone: r.target_id } : undefined)"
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
          <a-segmented
            :value="roleView"
            size="small"
            :options="[
              { label: '总览', value: 'overview' },
              { label: '研发', value: 'dev' },
              { label: '测试', value: 'qa' },
              { label: '管理', value: 'exec' },
            ]"
            @change="handleRoleViewChange"
          />
          <a-switch v-model:checked="onlyMine" size="small" checked-children="仅看我的" un-checked-children="全项目" />
          <a-button type="primary" ghost size="small" @click="aiDrawerOpen = true">
            <template #icon><RobotOutlined /></template>AI 助手
          </a-button>
        </div>
      </div>

      <!-- 6 大高内聚作战 Tab 栏（固定） -->
      <div class="ws-tabs-bar">
        <a-tabs :active-key="activeTab" @change="handleTabChange">
          <a-tab-pane key="overview">
            <template #tab><FireOutlined /> 概览 & AI 简报</template>
          </a-tab-pane>
          <a-tab-pane key="plan">
            <template #tab><CalendarOutlined /> 综合计划（甘特/节点流）</template>
          </a-tab-pane>
          <a-tab-pane key="work_items">
            <template #tab>
              <UnorderedListOutlined /> 工作项
              <a-badge
                v-if="(project?.metrics_cache_json?.defects?.open || 0) > 0"
                :count="project?.metrics_cache_json?.defects?.open"
                :number-style="{ backgroundColor: '#ef4444', fontSize: '10px', height: '16px', lineHeight: '16px' }"
                style="margin-left: 4px"
              />
            </template>
          </a-tab-pane>
          <a-tab-pane key="releases">
            <template #tab><FundProjectionScreenOutlined /> 测试与发布</template>
          </a-tab-pane>
          <a-tab-pane key="docs">
            <template #tab><FileTextOutlined /> 风险与文档</template>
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
            :key="`ov-${projectId}`"
            :project-id="projectId"
            :project="project"
            :can-manage="canManage && !isFrozen"
            :is-frozen="isFrozen"
            :role-view="roleView"
            :users="projectStore.users"
            @navigate-tab="handleTabChange"
            @changed="loadProject"
          />
          <ProjectMasterGantt
            v-else-if="activeTab === 'plan'"
            :key="`pl-${projectId}`"
            :project-id="projectId"
            :project="project"
            :can-manage="canManage && !isFrozen"
            :can-collaborate="canCollaborate && !isFrozen"
            :is-frozen="isFrozen"
            :current-user-id="currentUserId"
            :only-mine="onlyMine"
            :role-view="roleView"
            :users="projectStore.users"
            @changed="loadProject"
          />
          <ProjectWorkItemsTab
            v-else-if="activeTab === 'work_items'"
            :key="`wi-${projectId}`"
            :project-id="projectId"
            :project="project"
            :projects="projectStore.projects"
            :users="projectStore.users"
            :can-collaborate="canCollaborate && !isFrozen"
            :is-frozen="isFrozen"
            :only-mine="onlyMine"
            :role-view="roleView"
            :current-user-id="currentUserId"
            @changed="loadProject"
          />
          <ProjectReleasesTab
            v-else-if="activeTab === 'releases'"
            :key="`rl-${projectId}`"
            :project-id="projectId"
            :project="project"
            :can-manage="canManage && !isFrozen"
            :users="projectStore.users"
            @changed="loadProject"
          />
          <ProjectDocsTab
            v-else-if="activeTab === 'docs'"
            :key="`dc-${projectId}`"
            :project-id="projectId"
            :can-collaborate="canCollaborate && !isFrozen"
            :can-manage="canManage && !isFrozen"
            :is-frozen="isFrozen"
            :users="projectStore.users"
            @changed="loadProject"
          />
          <ProjectMembersSettingsTab
            v-else-if="activeTab === 'settings'"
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

      <!-- 右侧 EntityAiPanel 抽屉（自动绑定当前项目上下文） -->
      <a-drawer
        v-model:open="aiDrawerOpen"
        :title="`AI 项目指挥官 · ${project?.name || ''}`"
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
          @draft-executed="loadProject"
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
