<script setup lang="ts">
/**
 * 主布局组件
 * 
 * 包含侧边栏菜单（6大功能模块）、顶部导航和内容区域
 */
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'

const appBrandName = import.meta.env.VITE_APP_NAME || 'NovaDev'
import {
  DashboardOutlined,
  FileTextOutlined,
  RobotOutlined,
  SettingOutlined,
  UserOutlined,
  TeamOutlined,
  LogoutOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  ApiOutlined,
  DesktopOutlined,
  CloudServerOutlined,
  MobileOutlined,
  ThunderboltOutlined,
  AuditOutlined,
  ToolOutlined,
  FolderOpenOutlined,
  BugOutlined,
  ClockCircleOutlined,
  PlayCircleOutlined,
  ExperimentOutlined,
  BlockOutlined,
  GlobalOutlined,
  BellOutlined,
  CodeOutlined,
  DatabaseOutlined,
  AppstoreOutlined,
  FormOutlined,
  HistoryOutlined,
  OrderedListOutlined,
  UnorderedListOutlined,
  BarChartOutlined,
  DiffOutlined,
  BookOutlined,
} from '@ant-design/icons-vue'

const route = useRoute()
const router = useRouter()

import { useUserStore } from '@/stores/user'
import { isModuleEnabled } from '@/core/moduleRegistry'

const userStore = useUserStore()

// 侧边栏折叠状态持久化
const SIDER_COLLAPSED_KEY = 'v_main_sider_collapsed'
const storedCollapsed = localStorage.getItem(SIDER_COLLAPSED_KEY)
const collapsed = ref(storedCollapsed === 'true')

// 监听状态变化并保存
watch(collapsed, (val) => {
  localStorage.setItem(SIDER_COLLAPSED_KEY, String(val))
})

// 记录展开的子菜单 (仅在非折叠状态下生效)
const SIDER_OPEN_KEYS_KEY = 'v_main_sider_open_keys'
const getStoredOpenKeys = () => {
  const stored = localStorage.getItem(SIDER_OPEN_KEYS_KEY)
  try {
    return stored ? JSON.parse(stored) : null
  } catch {
    return null
  }
}

// 默认展开所有或根据路由计算
const defaultOpenKeys = ['management', 'defects', 'ai-platform', 'ai', 'cases', 'api-test', 'ui-test', 'tools', 'settings']
const savedOpenKeys = ref<string[]>(getStoredOpenKeys() || defaultOpenKeys)
const openKeys = ref<string[]>([])

// 根据当前路由规律自动找出需要展开的 Key
function getOpenKeyFromRoute() {
  const path = route.path
  if (path.startsWith('/management')) return 'management'
  if (path.startsWith('/defects') || path.startsWith('/requirements') || path.startsWith('/tasks')) return 'defects'
  if (
    [
      '/ai/assistant',
      '/ai/claude',
      '/ai/terminal',
      '/ai/my-servers',
      '/ai/files',
      '/ai/batch',
      '/ai/approvals',
      '/ai/usage',
      '/ai/audit-reports',
    ].some((p) => path.startsWith(p))
  ) {
    return 'ai-platform'
  }
  if (
    path.startsWith('/testing') ||
    path.startsWith('/cases') ||
    path.startsWith('/ai/documents') ||
    path.startsWith('/ai/generate') ||
    path.startsWith('/ai/records') ||
    path.startsWith('/ai/review') ||
    path.startsWith('/api-test/specialized-test')
  ) {
    return 'cases'
  }
  if (path.startsWith('/api-test')) return 'api-test'
  if (path.startsWith('/ui-test')) return 'ui-test'
  if (path.startsWith('/tools')) return 'tools'
  if (path.startsWith('/settings') || path.startsWith('/sys')) return 'settings'
  return ''
}

// 初始化逻辑
if (!collapsed.value) {
  // 如果本地有存过偏好用本地的，否则按路由自动计算
  const stored = getStoredOpenKeys()
  if (stored) {
    openKeys.value = stored
  } else {
    const activeKey = getOpenKeyFromRoute()
    openKeys.value = activeKey ? [activeKey] : []
  }
}

// 监听 openKeys 变化并实时保存用户偏好 (仅在展开模式下保存有效操作)
watch(openKeys, (newKeys) => {
  if (!collapsed.value && newKeys.length > 0) {
    localStorage.setItem(SIDER_OPEN_KEYS_KEY, JSON.stringify(newKeys))
    savedOpenKeys.value = [...newKeys]
  }
}, { deep: true })

// 监听折叠状态，动态切换 openKeys 以防浮窗闪烁
watch(collapsed, (isCollapsed) => {
  if (isCollapsed) {
    // 折叠时备份当前真实状态并清空，防止 Ant Design 弹出浮窗
    savedOpenKeys.value = [...openKeys.value]
    openKeys.value = []
  } else {
    // 展开时：优先恢复备份的状态，如果备份为空则重新计算
    if (savedOpenKeys.value.length > 0) {
      openKeys.value = [...savedOpenKeys.value]
    } else {
      const activeKey = getOpenKeyFromRoute()
      openKeys.value = activeKey ? [activeKey] : []
    }
  }
})

// 当前选中的菜单
const selectedKeys = computed(() => {
  const path = route.path
  if (path === '/dashboard') return ['dashboard']
  if (path === '/ai/terminal') return ['ai-terminal']
  if (path === '/ai/my-servers') return ['ai-my-servers']
  if (path === '/ai/files') return ['ai-files']
  if (path === '/ai/usage') return ['ai-usage']
  if (path === '/ai/assistant') return ['ai-assistant']
  if (path === '/ai/claude') return ['ai-claude']
  if (path === '/ai/batch') return ['ai-batch']
  if (path === '/ai/approvals') return ['ai-approvals']
  if (path === '/ai/audit-reports') return ['ai-audit-reports']
  // 统一测试管理（8 入口）
  if (path === '/testing/overview') return ['tm-overview']
  if (path === '/cases/list') return ['case-list']
  if (path.startsWith('/testing/plans') || path.startsWith('/testing/suites') || path.startsWith('/cases/suites') || path === '/cases/executions') {
    return ['tm-plans']
  }
  if (path.startsWith('/testing/devices')) return ['tm-devices']
  if (path.startsWith('/testing/self-tests')) return ['tm-self-tests']
  if (path.startsWith('/testing/reports')) return ['tm-reports']
  if (
    path.startsWith('/testing/ai-studio') ||
    path === '/ai/documents' ||
    path === '/ai/generate' ||
    path.startsWith('/ai/records') ||
    path === '/ai/review' ||
    path === '/ai/review-records'
  ) {
    return ['tm-ai-studio']
  }
  // 接口测试
  if (path === '/api-test/projects') return ['api-projects']
  if (path === '/api-test/debug') return ['api-debug']
  if (path.startsWith('/api-test/scenarios')) return ['api-scenarios']
  if (path === '/api-test/plans') return ['api-plans']
  if (path === '/api-test/executions') return ['api-executions']
  if (path === '/api-test/environments') return ['api-environments']
  if (path === '/api-test/schedules') return ['api-schedules']
  if (path === '/api-test/documents') return ['api-documents']
  if (path === '/api-test/generate') return ['api-generate']
  if (path === '/api-test/generation-records') return ['api-generation-records']
  if (path === '/api-test/settings') return ['api-test-settings']
  if (path === '/api-test/specialized-test') return ['specialized-test']
  // UI 自动化
  if (path === '/ui-test/ai-automation') return ['ai-ui-automation']
  if (path === '/ui-test/elements') return ['ui-elements']
  if (path === '/ui-test/suites') return ['ui-suites']
  if (path === '/ui-test/executions') return ['ui-executions']
  if (path === '/ui-test/comparison') return ['ui-comparison']
  if (path === '/ui-test/comparison-profiles') return ['ui-comparison-profiles']
  if (path === '/ui-test/agents') return ['ui-agents']
  if (path === '/ui-test/devices') return ['ui-devices']
  // 其他工具
  if (path === '/tools/scripts') return ['tools-scripts']
  // 统一配置中心
  if (path === '/settings/config-center') return ['settings-config-center']
  if (path === '/settings/ai-models') return ['settings-ai']
  if (path === '/settings/ai-gateway') return ['settings-ai-gateway']
  if (path === '/settings/ai-skills') return ['settings-ai-skills']
  if (path === '/settings/ai-servers') return ['settings-ai-servers']
  if (path === '/settings/feishu-bot') return ['settings-feishu-bot']
  if (path === '/settings/prompts') return ['settings-prompts']
  if (path === '/settings/notifications') return ['settings-notifications']
  if (path === '/sys/users' || path.startsWith('/sys/users/')) return ['settings-users']
  if (path === '/sys/groups' || path.startsWith('/sys/groups/')) return ['settings-groups']
  if (path === '/profile' || path.startsWith('/profile/')) return []
  // 项目管理
  if (path === '/management/projects' || path.startsWith('/management/projects/')) return ['mgmt-projects']
  if (path === '/management/versions') return ['mgmt-versions']
  // 系统知识库
  if (path === '/knowledge' || path.startsWith('/knowledge/')) return ['knowledge']
  // 工作项（需求/任务/缺陷）
  if (path === '/requirements' || path.startsWith('/requirements/')) return ['wi-requirements']
  if (path === '/tasks' || path.startsWith('/tasks/')) return ['wi-tasks']
  if (path === '/defects' || path.startsWith('/defects/')) {
    if (path === '/defects/metrics') return ['defect-metrics']
    if (path === '/defects/config') return ['defect-config']
    return ['defect-list']
  }
  return ['dashboard']
})

// 菜单点击处理
function handleMenuClick({ key }: { key: string }) {
  const routes: Record<string, string> = {
    'dashboard': '/dashboard',
    // AI 工作台（7 大核心入口）
    'ai-terminal': '/ai/terminal',
    'ai-my-servers': '/ai/my-servers',
    'ai-files': '/ai/files',
    'ai-usage': '/ai/usage',
    'ai-assistant': '/ai/assistant',
    'ai-claude': '/ai/claude',
    'ai-batch': '/ai/batch',
    'ai-approvals': '/ai/approvals',
    'ai-audit-reports': '/ai/audit-reports',
    // 统一测试管理（8 入口）
    'tm-overview': '/testing/overview',
    'case-list': '/cases/list',
    'tm-plans': '/testing/plans',
    'tm-devices': '/testing/devices',
    'tm-self-tests': '/testing/self-tests',
    'tm-reports': '/testing/reports',
    'tm-ai-studio': '/testing/ai-studio',
    // 接口测试
    'api-projects': '/api-test/projects',
    'api-debug': '/api-test/debug',
    'api-scenarios': '/api-test/scenarios',
    'api-plans': '/api-test/plans',
    'api-executions': '/api-test/executions',
    'api-environments': '/api-test/environments',
    'api-schedules': '/api-test/schedules',
    'api-documents': '/api-test/documents',
    'api-generate': '/api-test/generate',
    'api-generation-records': '/api-test/generation-records',
    'api-test-settings': '/api-test/settings',
    // 专项测试
    'specialized-test': '/api-test/specialized-test',
    // UI 自动化
    'ai-ui-automation': '/ui-test/ai-automation',
    'ui-elements': '/ui-test/elements',
    'ui-suites': '/ui-test/suites',
    'ui-executions': '/ui-test/executions',
    'ui-comparison': '/ui-test/comparison',
    'ui-comparison-profiles': '/ui-test/comparison-profiles',
    'ui-agents': '/ui-test/agents',
    'ui-devices': '/ui-test/devices',
    // 工具
    'tools-scripts': '/tools/scripts',
    // 配置
    'settings-config-center': '/settings/config-center',
    'settings-ai': '/settings/ai-models',
    'settings-ai-gateway': '/settings/ai-gateway',
    'settings-ai-skills': '/settings/ai-skills',
    'settings-ai-servers': '/settings/ai-servers',
    'settings-feishu-bot': '/settings/feishu-bot',
    'settings-prompts': '/settings/prompts',
    'settings-notifications': '/settings/notifications',
    // 项目管理
    'mgmt-projects': '/management/projects',
    'mgmt-versions': '/management/versions',
    // 系统管理
    'settings-users': '/sys/users',
    'settings-groups': '/sys/groups',
    // 工作项管理
    'wi-requirements': '/requirements',
    'wi-tasks': '/tasks',
    'knowledge': '/knowledge',
    'defect-list': '/defects',
    'defect-metrics': '/defects/metrics',
    'defect-config': '/defects/config',
  }
  
  if (routes[key]) {
    router.push(routes[key])
  }
}

import { message } from 'ant-design-vue'
import { userApi } from '@/api'
import { useNotificationStore } from '@/stores/notification'
import NotificationBell from '@/components/NotificationBell.vue'
import NotificationToast from '@/components/NotificationToast.vue'
import AiChatDrawer from '@/components/ai/AiChatDrawer.vue'
import { globalAiDrawerOpen, openGlobalAiDrawer } from '@/stores/aiUiState'

const notifStore = useNotificationStore()
const aiDrawerOpen = globalAiDrawerOpen

onMounted(() => {
  if (userStore.isLoggedIn) notifStore.init()
})
onUnmounted(() => notifStore.stopPolling())

// 退出登录
function handleLogout() {
  userStore.logout()
  router.push('/login')
}

// 修改密码逻辑
const pwdModalVisible = ref(false)
const pwdLoading = ref(false)
const pwdFormRef = ref()
const pwdForm = ref({
  old_password: '',
  new_password: '',
  confirm_password: ''
})

const validateConfirmPwd = async (_rule: any, value: string) => {
  if (value && value !== pwdForm.value.new_password) {
    throw new Error('两次输入的新密码不一致')
  }
}

const handleCancelPwd = () => {
  pwdFormRef.value?.resetFields()
  pwdModalVisible.value = false
}

const handleUpdatePwd = async () => {
  try {
    await pwdFormRef.value.validate()
    pwdLoading.value = true
    await userApi.updatePassword({
      old_password: pwdForm.value.old_password,
      new_password: pwdForm.value.new_password
    })
    message.success('密码修改成功，请重新登录')
    pwdModalVisible.value = false
    // 强制重新登录
    setTimeout(() => {
      handleLogout()
    }, 1000)
  } catch (e: any) {
    if (e.errorFields) return // 表单校验失败
    // 接口报错拦截器已处理显示
  } finally {
    pwdLoading.value = false
  }
}
</script>

<template>
  <a-layout class="main-layout">
    <!-- 侧边栏 -->
    <a-layout-sider
      v-model:collapsed="collapsed"
      :trigger="null"
      collapsible
      :width="240"
      :collapsed-width="80"
      class="sider"
    >
      <!-- Logo -->
      <div class="logo">
        <div class="logo-icon">
          <svg viewBox="0 0 24 24" width="22" height="22" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
            <path d="M5.5 18.5V6.2C5.5 5.65 6.18 5.38 6.56 5.78L15.44 15.22C15.82 15.62 16.5 15.35 16.5 14.8V10.5" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round" />
            <path d="M17.5 3.2L18.45 5.55L20.8 6.5L18.45 7.45L17.5 9.8L16.55 7.45L14.2 6.5L16.55 5.55L17.5 3.2Z" fill="currentColor" />
          </svg>
        </div>
        <span v-if="!collapsed" class="logo-text">{{ appBrandName }}</span>
      </div>
      
      <!-- 菜单 -->
      <a-menu
        mode="inline"
        theme="dark"
        v-model:openKeys="openKeys"
        :selected-keys="selectedKeys"
        @click="handleMenuClick"
        class="menu"
      >
        <!-- 仪表盘 -->
        <a-menu-item key="dashboard" v-if="userStore.hasPermission('dashboard:view')">
          <DashboardOutlined />
          <span>仪表盘</span>
        </a-menu-item>
        
        <!-- 项目管理模块（projects 模块开关守卫） -->
        <a-sub-menu key="management" v-if="isModuleEnabled('projects') && (userStore.hasPermission('mgmt:project:view') || userStore.hasPermission('mgmt:version:view'))">
          <template #icon><AppstoreOutlined /></template>
          <template #title>项目管理</template>
          <a-menu-item key="mgmt-projects" v-if="userStore.hasPermission('mgmt:project:view')">
            <AppstoreOutlined />
            <span>项目管理</span>
          </a-menu-item>
          <a-menu-item key="mgmt-versions" v-if="userStore.hasPermission('mgmt:version:view')">
            <BlockOutlined />
            <span>版本管理</span>
          </a-menu-item>
        </a-sub-menu>
        
        <!-- 工作项管理（work_items 模块开关守卫：需求/任务/缺陷统一收口） -->
        <a-sub-menu
          key="defects"
          v-if="isModuleEnabled('work_items')"
        >
          <template #icon><BugOutlined /></template>
          <template #title>工作项</template>
          <a-menu-item key="wi-requirements">
            <FileTextOutlined />
            <span>需求池</span>
          </a-menu-item>
          <a-menu-item key="wi-tasks">
            <OrderedListOutlined />
            <span>研发任务</span>
          </a-menu-item>
          <a-menu-item key="defect-list" v-if="userStore.hasPermission('defect:list:view')">
            <UnorderedListOutlined />
            <span>缺陷列表</span>
          </a-menu-item>
          <a-menu-item key="defect-metrics" v-if="userStore.hasPermission('defect:metrics:view')">
            <BarChartOutlined />
            <span>度量报告</span>
          </a-menu-item>
          <a-menu-item key="defect-config" v-if="userStore.hasPermission('defect:config:view')">
            <SettingOutlined />
            <span>缺陷配置</span>
          </a-menu-item>
        </a-sub-menu>
        
        <!-- 系统知识库（knowledge 模块开关守卫，独立一级入口） -->
        <a-menu-item key="knowledge" v-if="isModuleEnabled('knowledge')">
          <BookOutlined />
          <span>知识库</span>
        </a-menu-item>

        <!-- AI 工作台（ai_platform 模块开关守卫） -->
        <a-sub-menu key="ai-platform" v-if="isModuleEnabled('ai_platform')">
          <template #icon><RobotOutlined /></template>
          <template #title>AI 工作台</template>
          <a-menu-item key="ai-terminal">
            <DesktopOutlined />
            <span>终端</span>
          </a-menu-item>
          <a-menu-item key="ai-files">
            <FolderOpenOutlined />
            <span>文件</span>
          </a-menu-item>
          <a-menu-item key="ai-usage">
            <BarChartOutlined />
            <span>Token 用量</span>
          </a-menu-item>
          <a-menu-item key="ai-assistant">
            <RobotOutlined />
            <span>智能助手</span>
          </a-menu-item>
          <a-menu-item key="ai-claude">
            <CodeOutlined />
            <span>Claude 会话台</span>
          </a-menu-item>
          <a-menu-item key="ai-batch">
            <ThunderboltOutlined />
            <span>批量执行</span>
          </a-menu-item>
          <a-menu-item key="ai-approvals">
            <AuditOutlined />
            <span>草稿箱与审批</span>
          </a-menu-item>
          <a-menu-item key="ai-audit-reports" v-if="userStore.hasPermission('config:ai:view')">
            <BarChartOutlined />
            <span>AI 审计与报表</span>
          </a-menu-item>
          <a-menu-item key="ai-my-servers">
            <CloudServerOutlined />
            <span>我的服务器</span>
          </a-menu-item>
        </a-sub-menu>

        <!-- 2. 统一测试管理（8 入口收口，test_management + specialized_testing 模块开关守卫） -->
        <a-sub-menu
          key="cases"
          v-if="
            isModuleEnabled('test_management') ||
            (isModuleEnabled('specialized_testing') && userStore.hasPermission('specialized:test:view'))
          "
        >
          <template #icon><ExperimentOutlined /></template>
          <template #title>测试管理</template>
          <a-menu-item key="tm-overview" v-if="isModuleEnabled('test_management')">
            <DashboardOutlined />
            <span>测试概览</span>
          </a-menu-item>
          <a-menu-item key="case-list" v-if="isModuleEnabled('test_management') && userStore.hasPermission('case:list:view')">
            <DatabaseOutlined />
            <span>用例库</span>
          </a-menu-item>
          <a-menu-item
            key="tm-plans"
            v-if="isModuleEnabled('test_management') && (userStore.hasPermission('case:suite:view') || userStore.hasPermission('case:plan:view'))"
          >
            <BlockOutlined />
            <span>测试计划</span>
          </a-menu-item>
          <a-menu-item
            key="tm-devices"
            v-if="isModuleEnabled('test_management') && (userStore.hasPermission('case:device:view') || userStore.hasPermission('case:suite:view'))"
          >
            <MobileOutlined />
            <span>测试设备</span>
          </a-menu-item>
          <a-menu-item
            key="tm-self-tests"
            v-if="isModuleEnabled('test_management') && (userStore.hasPermission('case:self_test:view') || userStore.hasPermission('case:self_test:submit') || userStore.hasPermission('case:suite:view'))"
          >
            <ToolOutlined />
            <span>开发自测</span>
          </a-menu-item>
          <a-menu-item
            key="tm-reports"
            v-if="isModuleEnabled('test_management') && (userStore.hasPermission('case:report:view') || userStore.hasPermission('case:suite:view'))"
          >
            <FileTextOutlined />
            <span>质量报告</span>
          </a-menu-item>
          <a-menu-item
            key="tm-ai-studio"
            v-if="isModuleEnabled('test_management') && (userStore.hasPermission('ai:docs:view') || userStore.hasPermission('ai:generate:view') || userStore.hasPermission('ai:records:view') || userStore.hasPermission('ai:review:view'))"
          >
            <RobotOutlined />
            <span>AI 用例工坊</span>
          </a-menu-item>
          <a-menu-item key="specialized-test" v-if="isModuleEnabled('specialized_testing') && userStore.hasPermission('specialized:test:view')">
            <ThunderboltOutlined />
            <span>专项测试</span>
          </a-menu-item>
        </a-sub-menu>
        
        <!-- 3. 接口测试（api_testing 模块开关守卫） -->
        <a-sub-menu key="api-test" v-if="isModuleEnabled('api_testing') && (userStore.hasPermission('api:asset:view') || userStore.hasPermission('api:scenario:view') || userStore.hasPermission('api:plan:view') || userStore.hasPermission('api:env:view') || userStore.hasPermission('api:schedule:view') || userStore.hasPermission('api:execution:view'))">
          <template #icon><ApiOutlined /></template>
          <template #title>接口测试</template>
          <a-menu-item key="api-projects" v-if="isModuleEnabled('api_testing') && userStore.hasPermission('api:asset:view')">
            <AppstoreOutlined />
            <span>接口资产</span>
          </a-menu-item>
          <a-menu-item key="api-debug" v-if="isModuleEnabled('api_testing') && userStore.hasPermission('api:debug:view')">
            <BugOutlined />
            <span>接口调试</span>
          </a-menu-item>
          <a-menu-item key="api-scenarios" v-if="isModuleEnabled('api_testing') && userStore.hasPermission('api:scenario:view')">
            <BlockOutlined />
            <span>测试场景</span>
          </a-menu-item>
          <a-menu-item key="api-plans" v-if="isModuleEnabled('api_testing') && userStore.hasPermission('api:plan:view')">
            <OrderedListOutlined />
            <span>测试计划</span>
          </a-menu-item>
          <a-menu-item key="api-environments" v-if="isModuleEnabled('api_testing') && userStore.hasPermission('api:env:view')">
            <GlobalOutlined />
            <span>环境变量</span>
          </a-menu-item>
          <a-menu-item key="api-schedules" v-if="isModuleEnabled('api_testing') && userStore.hasPermission('api:schedule:view')">
            <ClockCircleOutlined />
            <span>定时任务</span>
          </a-menu-item>
          <a-menu-item key="api-executions" v-if="isModuleEnabled('api_testing') && userStore.hasPermission('api:execution:view')">
            <PlayCircleOutlined />
            <span>执行记录</span>
          </a-menu-item>
          <a-menu-item key="api-documents" v-if="isModuleEnabled('api_testing') && userStore.hasPermission('api:asset:view')">
            <FileTextOutlined />
            <span>接口文档管理</span>
          </a-menu-item>
          <a-menu-item key="api-generate" v-if="isModuleEnabled('api_testing') && userStore.hasPermission('api:asset:view')">
            <RobotOutlined />
            <span>AI用例生成</span>
          </a-menu-item>
          <a-menu-item key="api-generation-records" v-if="isModuleEnabled('api_testing') && userStore.hasPermission('api:asset:view')">
            <HistoryOutlined />
            <span>AI生成记录</span>
          </a-menu-item>
          <a-menu-item key="api-test-settings" v-if="isModuleEnabled('api_testing') && userStore.hasPermission('api:asset:view')">
            <SettingOutlined />
            <span>接口测试配置</span>
          </a-menu-item>
        </a-sub-menu>

        <!-- 4. UI 自动化测试（ui_testing 模块开关守卫） -->
        <a-sub-menu key="ui-test" v-if="isModuleEnabled('ui_testing') && (userStore.hasPermission('ui:ai:view') || userStore.hasPermission('ui:element:view') || userStore.hasPermission('ui:suite:view') || userStore.hasPermission('ui:execution:view') || userStore.hasPermission('ui:comparison:view') || userStore.hasPermission('ui:comparison:profile:manage') || userStore.hasPermission('ui:agent:view') || userStore.hasPermission('ui:device:view'))">
          <template #icon><DesktopOutlined /></template>
          <template #title>UI自动化测试</template>
          <a-menu-item key="ai-ui-automation" v-if="userStore.hasPermission('ui:ai:view')">
            <ThunderboltOutlined />
            <span>AI 自动化</span>
          </a-menu-item>
          <a-menu-item key="ui-elements" v-if="userStore.hasPermission('ui:element:view')">
            <FormOutlined />
            <span>元素管理</span>
          </a-menu-item>
          <a-menu-item key="ui-suites" v-if="userStore.hasPermission('ui:suite:view')">
            <ExperimentOutlined />
            <span>自动化用例管理</span>
          </a-menu-item>
          <a-menu-item key="ui-executions" v-if="userStore.hasPermission('ui:execution:view')">
            <PlayCircleOutlined />
            <span>执行记录</span>
          </a-menu-item>
          <a-menu-item key="ui-comparison" v-if="userStore.hasPermission('ui:comparison:view')">
            <DiffOutlined />
            <span>UI 比对测试</span>
          </a-menu-item>
          <a-menu-item key="ui-comparison-profiles" v-if="userStore.hasPermission('ui:comparison:profile:manage')">
            <SettingOutlined />
            <span>比对容差规则</span>
          </a-menu-item>
          <a-menu-item key="ui-agents" v-if="userStore.hasPermission('ui:agent:view')">
            <DesktopOutlined />
            <span>Agent 管理</span>
          </a-menu-item>
          <a-menu-item key="ui-devices" v-if="userStore.hasPermission('ui:device:view')">
            <MobileOutlined />
            <span>设备管理</span>
          </a-menu-item>
        </a-sub-menu>
        
        <!-- 5. 其他工具 -->
        <a-sub-menu key="tools" v-if="userStore.hasPermission('tools:script:view')">
          <template #icon><ToolOutlined /></template>
          <template #title>其他工具</template>
          <a-menu-item key="tools-scripts" v-if="userStore.hasPermission('tools:script:view')">
            <CodeOutlined />
            <span>扩展脚本</span>
          </a-menu-item>
        </a-sub-menu>
        
        <!-- 6. 统一配置中心 -->
        <a-sub-menu key="settings" v-if="userStore.hasPermission('config:ai:view') || userStore.hasPermission('config:prompt:view') || userStore.hasPermission('config:notify:view') || userStore.hasPermission('sys:user:view') || userStore.hasPermission('sys:group:view')">
          <template #icon><SettingOutlined /></template>
          <template #title>统一配置中心</template>
          <a-menu-item key="settings-config-center" v-if="userStore.hasPermission('config:ai:view')">
            <DatabaseOutlined />
            <span>系统参数与字典</span>
          </a-menu-item>
          <a-menu-item key="settings-ai" v-if="userStore.hasPermission('config:ai:view')">
            <RobotOutlined />
            <span>AI模型配置</span>
          </a-menu-item>
          <a-menu-item key="settings-ai-gateway" v-if="isModuleEnabled('ai_platform') && userStore.hasPermission('config:ai:view')">
            <ApiOutlined />
            <span>LLM 网关管理</span>
          </a-menu-item>
          <a-menu-item key="settings-ai-skills" v-if="isModuleEnabled('ai_platform') && userStore.hasPermission('config:ai:view')">
            <ExperimentOutlined />
            <span>Skill与Agent配置</span>
          </a-menu-item>
          <a-menu-item key="settings-ai-servers" v-if="isModuleEnabled('ai_platform') && userStore.hasPermission('config:ai:view')">
            <DesktopOutlined />
            <span>执行服务器与审计</span>
          </a-menu-item>
          <a-menu-item key="settings-feishu-bot" v-if="userStore.hasPermission('config:notify:view')">
            <BellOutlined />
            <span>飞书自建应用</span>
          </a-menu-item>
          <a-menu-item key="settings-prompts" v-if="userStore.hasPermission('config:prompt:view')">
            <FileTextOutlined />
            <span>提示词管理</span>
          </a-menu-item>
          <a-menu-item key="settings-notifications" v-if="userStore.hasPermission('config:notify:view')">
            <BellOutlined />
            <span>通知管理</span>
          </a-menu-item>
          <a-menu-item key="settings-users" v-if="userStore.hasPermission('sys:user:view')">
            <UserOutlined />
            <span>团队成员</span>
          </a-menu-item>
          <a-menu-item key="settings-groups" v-if="userStore.hasPermission('sys:group:view')">
            <TeamOutlined />
            <span>职能团队</span>
          </a-menu-item>
        </a-sub-menu>
      </a-menu>
    </a-layout-sider>
    
    <!-- 右侧内容区 -->
    <a-layout>
      <!-- 顶部导航 -->
      <a-layout-header class="header">
        <div class="header-left">
          <!-- 折叠按钮 -->
          <a-button type="text" @click="collapsed = !collapsed" class="collapse-btn">
            <MenuUnfoldOutlined v-if="collapsed" />
            <MenuFoldOutlined v-else />
          </a-button>
          
          <!-- 面包屑 -->
          <a-breadcrumb class="breadcrumb">
            <a-breadcrumb-item>
              <router-link to="/">首页</router-link>
            </a-breadcrumb-item>
            <a-breadcrumb-item v-if="route.meta.title">
              {{ route.meta.title }}
            </a-breadcrumb-item>
          </a-breadcrumb>
        </div>
        
        <div class="header-right">
          <!-- 快速唤起悬浮 AI 助手抽屉（ai_platform 启用时展示） -->
          <a-button
            v-if="isModuleEnabled('ai_platform')"
            type="primary"
            ghost
            size="small"
            @click="openGlobalAiDrawer"
            style="margin-right: 8px"
          >
            <RobotOutlined /> AI 助手
          </a-button>
          <!-- 站内通知铃铛 -->
          <NotificationBell />
          <!-- 用户菜单 -->
          <a-dropdown>
            <a-button type="text" class="user-btn">
              <a-avatar :size="28" class="user-avatar">
                <template #icon><UserOutlined /></template>
              </a-avatar>
              <span class="username">{{ userStore.userInfo?.username || 'User' }}</span>
            </a-button>
            <template #overlay>
              <a-menu>
                <a-menu-item key="profile" @click="router.push('/profile')">
                  <UserOutlined />
                  <span style="margin-left: 8px">个人中心</span>
                </a-menu-item>
                <a-menu-item key="password" @click="pwdModalVisible = true">
                  <SettingOutlined />
                  <span style="margin-left: 8px">修改密码</span>
                </a-menu-item>
                <a-menu-divider />
                <a-menu-item key="logout" @click="handleLogout">
                  <LogoutOutlined />
                  <span style="margin-left: 8px">退出登录</span>
                </a-menu-item>
              </a-menu>
            </template>
          </a-dropdown>
        </div>
      </a-layout-header>

      <!-- 全局 Toast 弹窗 -->
      <NotificationToast />
      <!-- 上下文感知悬浮 AI 助手抽屉 -->
      <AiChatDrawer v-if="isModuleEnabled('ai_platform')" v-model:open="aiDrawerOpen" />
      
      <!-- 修改密码弹窗 -->
      <a-modal
        v-model:open="pwdModalVisible"
        title="修改登录密码"
        @ok="handleUpdatePwd"
        :confirm-loading="pwdLoading"
        @cancel="handleCancelPwd"
      >
        <a-form :model="pwdForm" layout="vertical" ref="pwdFormRef">
          <a-form-item 
            label="原密码" 
            name="old_password" 
            :rules="[{ required: true, message: '请输入原密码' }]"
          >
            <a-input-password v-model:value="pwdForm.old_password" placeholder="请输入当前使用的密码" />
          </a-form-item>
          <a-form-item 
            label="新密码" 
            name="new_password" 
            :rules="[
              { required: true, message: '请输入新密码' },
              { min: 6, message: '密码长度至少为 6 位' }
            ]"
          >
            <a-input-password v-model:value="pwdForm.new_password" placeholder="请输入新密码" />
          </a-form-item>
          <a-form-item 
            label="确认新密码" 
            name="confirm_password" 
            :rules="[
              { required: true, message: '请再次输入新密码' },
              { validator: validateConfirmPwd, trigger: 'change' }
            ]"
          >
            <a-input-password v-model:value="pwdForm.confirm_password" placeholder="请再次输入新密码" />
          </a-form-item>
        </a-form>
      </a-modal>
      
      <!-- 主内容区 -->
      <a-layout-content class="content">
        <router-view v-slot="{ Component }">
          <transition name="fade" mode="out-in">
            <component :is="Component" :key="route.matched[1]?.path || route.path" />
          </transition>
        </router-view>
      </a-layout-content>
    </a-layout>
  </a-layout>
</template>

<style lang="less" scoped>
.main-layout {
  height: 100vh;
  width: 100vw;
  overflow: hidden;
}

.sider {
  position: relative;
  overflow: hidden;
  box-shadow: 2px 0 8px rgba(0, 0, 0, 0.3);
  
  .logo {
    height: 64px;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 16px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.06);
    background: linear-gradient(135deg, rgba(24, 144, 255, 0.08), transparent);
    
    .logo-icon {
      width: 36px;
      height: 36px;
      border-radius: 8px;
      background: linear-gradient(135deg, #1890ff, #722ed1);
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 20px;
      color: #fff;
      flex-shrink: 0;
    }
    
    .logo-text {
      margin-left: 12px;
      font-size: 17px;
      font-weight: 700;
      color: #fff;
      white-space: nowrap;
      letter-spacing: 0.5px;
      background: linear-gradient(135deg, #fff, rgba(255,255,255,0.7));
      -webkit-background-clip: text;
      -webkit-text-fill-color: transparent;
    }
  }
  
  .menu {
    height: calc(100vh - 64px);
    overflow-y: auto;
    border-right: none;
    padding-top: 4px;
    
    &::-webkit-scrollbar {
      width: 4px;
    }
    
    &::-webkit-scrollbar-thumb {
      background: #404040;
      border-radius: 2px;
    }
  }
}

.header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 24px;
  height: 64px;
  backdrop-filter: blur(8px);
  flex-shrink: 0;
  
  .header-left {
    display: flex;
    align-items: center;
    gap: 12px;
  }
  
  .header-right {
    display: flex;
    align-items: center;
    gap: 16px;
  }
  
  .collapse-btn {
    font-size: 18px;
    color: rgba(255, 255, 255, 0.65);
    transition: color 0.3s;
    
    &:hover {
      color: #1890ff;
    }
  }
  
  .breadcrumb {
    margin: 0;
  }
  
  .user-btn {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 4px 12px;
    border-radius: 20px;
    transition: all 0.3s;
    
    &:hover {
      background: rgba(255, 255, 255, 0.06);
    }
    
    .user-avatar {
      background: linear-gradient(135deg, #1890ff, #722ed1);
    }
    
    .username {
      color: rgba(255, 255, 255, 0.85);
      font-weight: 500;
    }
  }
}

.content {
  flex: 1;
  min-height: 0;
  margin: 16px;
  padding: 24px;
  background: #1f1f1f;
  border-radius: 12px;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  border: 1px solid rgba(255, 255, 255, 0.04);
}

// 页面切换动画
.fade-enter-active,
.fade-leave-active {
  transition: opacity 0.2s ease;
}

.fade-enter-from,
.fade-leave-to {
  opacity: 0;
}
</style>
