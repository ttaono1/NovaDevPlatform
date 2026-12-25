/**
 * Vue Router 配置
 *
 * 路由结构（按需求文档6大模块）：
 * - /dashboard          - 仪表盘
 * - /ai/*               - AI 测试用例生成
 * - /cases/*            - 测试用例库
 * - /api-test/*         - 接口测试
 * - /ui-test/*          - UI 自动化测试
 * - /tools/*            - 其他工具
 * - /settings/*         - 统一配置中心
 */

import { h } from 'vue'
import { createRouter, createWebHistory, RouteRecordRaw, RouterView } from 'vue-router'
import MainLayout from '@/layouts/MainLayout.vue'
import { isModuleEnabled } from '@/core/moduleRegistry'
import { iamModuleManifest } from '@/modules/iam/manifest'
import { workItemsModuleManifest } from '@/modules/work-items/manifest'

const routes: RouteRecordRaw[] = [
    {
        path: '/',
        component: MainLayout,
        redirect: () => '/dashboard',  // 默认项，路由守卫会做智能跳转
        children: [
            // ==================== 仪表盘 ====================
            {
                path: 'dashboard',
                name: 'Dashboard',
                component: () => import('@/views/Dashboard.vue'),
                meta: { title: '仪表盘', permission: 'dashboard:view' }
            },

            // ==================== 1. AI 测试用例生成 ====================
            {
                path: 'ai/documents',
                name: 'AIDocuments',
                component: () => import('@/views/ai/DocumentManager.vue'),
                meta: { title: '文档管理', permission: 'ai:docs:view' }
            },
            {
                path: 'ai/generate',
                name: 'AIGenerate',
                component: () => import('@/views/ai/AIGenerate.vue'),
                meta: { title: 'AI 用例生成', permission: 'ai:generate:view' }
            },
            {
                path: 'ai/review',
                name: 'AIReview',
                component: () => import('@/views/ai/AIReview.vue'),
                meta: { title: 'AI 用例评审', permission: 'ai:review:view' }
            },
            {
                path: 'ai/records',
                name: 'AIRecords',
                component: () => import('@/views/ai/GenerationRecords.vue'),
                meta: { title: '生成记录', permission: 'ai:records:view' }
            },
            {
                path: 'ai/records/:id',
                name: 'AIRecordDetails',
                component: () => import('@/views/ai/RecordDetails.vue'),
                meta: { title: '生成记录详情', permission: 'ai:records:view' }
            },
            {
                path: 'ai/review-records',
                name: 'AIReviewRecords',
                component: () => import('@/views/ai/ReviewRecords.vue'),
                meta: { title: '评审记录', permission: 'ai:review_records:view' }
            },

            // ==================== 1.5 AI 工作台（7 大核心入口） ====================
            {
                path: 'ai/terminal',
                name: 'AITerminalWorkbench',
                component: () => import('@/views/ai/TerminalWorkbench.vue'),
                meta: { title: '终端', moduleCode: 'ai_platform' }
            },
            {
                path: 'ai/my-servers',
                name: 'AIMyServersWorkbench',
                component: () => import('@/views/ai/MyServersWorkbench.vue'),
                meta: { title: '我的服务器', moduleCode: 'ai_platform' }
            },
            {
                path: 'ai/files',
                name: 'AIFileManagerWorkbench',
                component: () => import('@/views/ai/FileManagerWorkbench.vue'),
                meta: { title: '文件', moduleCode: 'ai_platform' }
            },
            {
                path: 'ai/usage',
                name: 'AIUsageAndKeys',
                component: () => import('@/views/ai/UsageAndKeys.vue'),
                meta: { title: 'Token 用量', moduleCode: 'ai_platform' }
            },
            {
                path: 'ai/assistant',
                name: 'AIAssistantWorkbench',
                component: () => import('@/views/ai/AssistantWorkbench.vue'),
                meta: { title: '智能助手', moduleCode: 'ai_platform' }
            },
            {
                path: 'ai/claude',
                name: 'AIClaudeWorkbench',
                component: () => import('@/views/ai/ClaudeWorkbench.vue'),
                meta: { title: 'Claude 会话台', moduleCode: 'ai_platform' }
            },
            {
                path: 'ai/batch',
                name: 'AIBatchDispatchWorkbench',
                component: () => import('@/views/ai/BatchDispatchWorkbench.vue'),
                meta: { title: '批量执行', moduleCode: 'ai_platform' }
            },
            {
                path: 'ai/approvals',
                name: 'AIApprovalsAndBatch',
                component: () => import('@/views/ai/ApprovalsAndBatch.vue'),
                meta: { title: '草稿箱与审批', moduleCode: 'ai_platform' }
            },
            {
                path: 'ai/audit-reports',
                name: 'AIAuditReports',
                component: () => import('@/views/settings/AIAuditAndReports.vue'),
                meta: { title: 'AI 审计与报表', permission: 'config:ai:view', moduleCode: 'ai_platform' }
            },

            // ==================== 2. 测试用例库 ====================
            {
                path: 'cases',
                name: 'CaseManagement',
                component: { render: () => h(RouterView) },
                meta: { title: '测试用例库' },
                redirect: '/cases/list',
                children: [
                    {
                        path: 'list',
                        name: 'CaseList',
                        component: () => import('@/views/cases/CaseList.vue'),
                        meta: { title: '用例管理', permission: 'case:list:view' }
                    },
                    {
                        path: 'suites',
                        name: 'TestSuites',
                        component: () => import('@/views/cases/TestSuites.vue'),
                        meta: { title: '测试套件', permission: 'case:suite:view' }
                    },
                    {
                        path: 'suites/:id/execute',
                        name: 'SuiteExecution',
                        component: () => import('@/views/cases/SuiteExecution.vue'),
                        meta: { title: '执行测试套件', permission: 'case:suite:run' }
                    },
                    {
                        path: 'executions',
                        name: 'CaseExecutions',
                        component: () => import('@/views/cases/CaseExecutions.vue'),
                        meta: { title: '执行结果', permission: 'case:execution:view' }
                    }
                ]
            },

            // ==================== 3. 接口测试 ====================
            {
                path: 'api-test',
                name: 'ApiTestRoot',
                component: () => import('@/layouts/ApiTestLayout.vue'),
                redirect: '/api-test/scenarios',
                children: [
                    {
                        path: 'projects',
                        name: 'ApiProjects',
                        component: () => import('@/views/api-test/ApiProjectManager.vue'),
                        meta: { title: '项目与集合', permission: 'api:asset:view', showSpaceRail: true, flushLayout: true }
                    },
                    {
                        path: 'debug',
                        name: 'ApiDebug',
                        component: () => import('@/views/api-test/ApiDebugger.vue'),
                        meta: { title: '接口调试', permission: 'api:debug:view', showSpaceRail: true }
                    },
                    {
                        path: 'scenarios',
                        name: 'ApiScenarios',
                        component: () => import('@/views/api-test/ScenarioList.vue'),
                        meta: { title: '测试场景', permission: 'api:scenario:view', showSpaceRail: true }
                    },
                    {
                        path: 'scenarios/:id/edit',
                        name: 'ScenarioEditor',
                        component: () => import('@/views/api-test/ScenarioEditor.vue'),
                        meta: { title: '场景编辑', permission: 'api:scenario:view' }
                    },
                    {
                        path: 'plans',
                        name: 'ApiPlans',
                        component: () => import('@/views/api-test/TestPlanList.vue'),
                        meta: { title: '测试计划', permission: 'api:plan:view', showSpaceRail: true }
                    },
                    {
                        path: 'plans/:id',
                        name: 'PlanDetail',
                        component: () => import('@/views/api-test/PlanDetail.vue'),
                        meta: { title: '测试计划详情', permission: 'api:plan:view' }
                    },
                    {
                        path: 'executions',
                        name: 'ApiExecutions',
                        component: () => import('@/views/api-test/ApiExecutions.vue'),
                        meta: { title: '执行记录', permission: 'api:execution:view' }
                    },
                    {
                        path: 'environments',
                        name: 'ApiEnvironments',
                        component: () => import('@/views/api-test/EnvironmentManager.vue'),
                        meta: { title: '环境变量', permission: 'api:env:view', showSpaceRail: true }
                    },
                    {
                        path: 'schedules',
                        name: 'ApiSchedules',
                        component: () => import('@/views/api-test/ApiSchedules.vue'),
                        meta: { title: '定时任务', permission: 'api:schedule:view' }
                    },
                    {
                        path: 'documents',
                        name: 'ApiDocuments',
                        component: () => import('@/views/api-test/ApiDocumentManager.vue'),
                        meta: { title: '接口文档管理', permission: 'api:asset:view' }
                    },
                    {
                        path: 'generate',
                        name: 'ApiCaseGenerator',
                        component: () => import('@/views/api-test/ApiCaseGenerator.vue'),
                        meta: { title: 'AI用例生成', permission: 'api:asset:view' }
                    },
                    {
                        path: 'generation-records',
                        name: 'ApiGenerationRecords',
                        component: () => import('@/views/api-test/ApiGenerationRecords.vue'),
                        meta: { title: 'AI生成记录', permission: 'api:asset:view' }
                    },
                    {
                        path: 'settings',
                        name: 'ApiTestSettings',
                        component: () => import('@/views/api-test/ApiTestSettings.vue'),
                        meta: { title: '接口测试配置', permission: 'api:asset:view' }
                    },
                    // 3.5 专项测试（收在接口测试下的子模块）
                    {
                        path: 'specialized-test',
                        name: 'SpecializedTest',
                        component: () => import('@/views/specialized-test/SpecializedTest.vue'),
                        meta: { title: '专项测试', permission: 'specialized:test:view' }
                    },
                ]
            },

            // ==================== 4. UI 自动化测试 ====================
            {
                path: 'ui-test/ai-automation',
                name: 'AIUIAutomation',
                component: () => import('@/views/ui-test/AIUIAutomation.vue'),
                meta: { title: 'AI 自动化', permission: 'ui:ai:view' }
            },
            {
                path: 'ui-test/elements',
                name: 'UIElements',
                component: () => import('@/views/ui-test/PageManager.vue'),
                meta: { title: '元素管理', permission: 'ui:element:view' }
            },
            {
                path: 'ui-test/suites',
                name: 'UISuites',
                component: () => import('@/views/ui-test/UICaseManagement.vue'),
                meta: { title: '自动化用例管理', permission: 'ui:suite:view' }
            },
            {
                path: 'ui-test/executions',
                name: 'UIExecutions',
                component: () => import('@/views/ui-test/UIExecutions.vue'),
                meta: { title: '执行记录', permission: 'ui:execution:view' }
            },
            {
                path: 'ui-test/comparison',
                name: 'UIComparisonWorkbench',
                component: () => import('@/views/ui-test/UIComparisonWorkbench.vue'),
                meta: { title: 'UI 比对测试', permission: 'ui:comparison:view' }
            },
            {
                path: 'ui-test/comparison-profiles',
                name: 'UIComparisonProfile',
                component: () => import('@/views/ui-test/UIComparisonProfile.vue'),
                meta: { title: '比对容差规则', permission: 'ui:comparison:profile:manage' }
            },
            {
                path: 'ui-test/agents',
                name: 'UIAgents',
                component: () => import('@/views/ui-test/UIAgents.vue'),
                meta: { title: 'Agent 管理', permission: 'ui:agent:view' }
            },
            {
                path: 'ui-test/devices',
                name: 'UIDevices',
                component: () => import('@/views/ui-test/UIDevices.vue'),
                meta: { title: '设备管理', permission: 'ui:device:view' }
            },

            // ==================== 5. 其他工具 ====================
            {
                path: 'tools/scripts',
                name: 'ToolsScripts',
                component: () => import('@/views/tools/ToolsScripts.vue'),
                meta: { title: '扩展脚本', permission: 'tools:script:view' }
            },

            // ==================== 6. 统一配置中心 ====================
            {
                path: 'settings/ai-models',
                name: 'SettingsAI',
                component: () => import('@/views/settings/AIModelConfig.vue'),
                meta: { title: 'AI 模型配置', permission: 'config:ai:view' }
            },
            {
                path: 'settings/prompts',
                name: 'SettingsPrompts',
                component: () => import('@/views/settings/PromptConfig.vue'),
                meta: { title: '提示词管理', permission: 'config:prompt:view' }
            },
            {
                path: 'settings/notifications',
                name: 'SettingsNotifications',
                component: () => import('@/views/settings/NotificationConfig.vue'),
                meta: { title: '通知管理', permission: 'config:notify:view' }
            },
            {
                path: 'settings/ai-gateway',
                name: 'SettingsAIGateway',
                component: () => import('@/views/settings/AIGatewayAdmin.vue'),
                meta: { title: 'LLM 网关管理', permission: 'config:ai:view', moduleCode: 'ai_platform' }
            },
            {
                path: 'settings/ai-skills',
                name: 'SettingsAISkills',
                component: () => import('@/views/settings/AISkillsAndAgents.vue'),
                meta: { title: 'Skill 与 Agent 配置', permission: 'config:ai:view', moduleCode: 'ai_platform' }
            },
            {
                path: 'settings/ai-servers',
                name: 'SettingsAIServers',
                component: () => import('@/views/settings/AIHostAndUsers.vue'),
                meta: { title: '执行服务器与审计', permission: 'config:ai:view', moduleCode: 'ai_platform' }
            },
            {
                path: 'settings/ai-audit-reports',
                redirect: '/ai/audit-reports'
            },
            {
                path: 'settings/feishu-bot',
                name: 'SettingsFeishuBot',
                component: () => import('@/views/settings/FeishuBotConfig.vue'),
                meta: { title: '飞书自建应用', permission: 'config:notify:view' }
            },
            {
                path: 'sys/users',
                name: 'UserManagement',
                component: () => import('@/views/sys/UserList.vue'),
                meta: { title: '用户管理', permission: 'sys:user:view' }
            },
            {
                path: 'sys/groups',
                name: 'GroupManagement',
                component: () => import('@/views/sys/GroupList.vue'),
                meta: { title: '权限组管理', permission: 'sys:group:view' }
            },

            // ==================== 7. 项目管理 (独立模块) ====================
            {
                path: 'management/projects',
                name: 'ProjectManagement',
                component: () => import('@/views/management/ProjectList.vue'),
                meta: { title: '项目管理', permission: 'mgmt:project:view' }
            },
            {
                path: 'management/versions',
                name: 'VersionManagement',
                component: () => import('@/views/management/VersionList.vue'),
                meta: { title: '版本管理', permission: 'mgmt:version:view' }
            },

            // ==================== 8. 工作项域（一期：缺陷管理，由 work_items 模块清单声明） ====================
            ...workItemsModuleManifest.routes,

            // ==================== 9. 租户账号与个人中心（由 iam 模块清单声明） ====================
            ...iamModuleManifest.routes,
        ]
    },

    // 个人文件外链公开访问页（免登录持链即可预览/下载）
    {
        path: '/embed/ai/:mode',
        name: 'AIEmbedShell',
        component: () => import('@/views/ai/EmbedShell.vue'),
        meta: { title: 'NovaDev AI 嵌入中台' }
    },
    {
        path: '/share/:token',
        name: 'SharedFileView',
        component: () => import('@/views/ai/SharedFileView.vue'),
        meta: { title: '文件分享' }
    },

    // 登录
    {
        path: '/login',
        name: 'Login',
        component: () => import('@/views/Login.vue'),
        meta: { title: '登录' }
    },

    // 403
    {
        path: '/403',
        name: 'Forbidden',
        component: () => import('@/views/Forbidden.vue'),
        meta: { title: '无权访问' }
    },

    // 无任何权限
    {
        path: '/no-permission',
        name: 'NoPermission',
        component: () => import('@/views/NoPermission.vue'),
        meta: { title: '暂无权限' }
    },

    // 404
    {
        path: '/:pathMatch(.*)*',
        name: 'NotFound',
        component: () => import('@/views/NotFound.vue'),
        meta: { title: '页面不存在' }
    }
]

const router = createRouter({
    history: createWebHistory(),
    routes
})

// 展展所有子路由的完整列表，按优先级排序用于智能跳转
const ORDERED_PERMISSION_ROUTES: Array<{ path: string; permission?: string; moduleCode?: string }> = [
    { path: '/dashboard', permission: 'dashboard:view' },
    { path: '/defects', permission: 'defect:list:view', moduleCode: 'work_items' },
    { path: '/cases', permission: 'case:list:view', moduleCode: 'test_management' },
    { path: '/ai', permission: 'ai:generate:view', moduleCode: 'test_management' },
    { path: '/api-test', permission: 'api:scenario:view', moduleCode: 'api_testing' },
    { path: '/api-test/specialized-test', permission: 'specialized:test:view', moduleCode: 'specialized_testing' },
    { path: '/ui-test', permission: 'uitest:task:view', moduleCode: 'ui_testing' },
    { path: '/tools', permission: 'tools:view' },
    { path: '/management/projects', permission: 'mgmt:project:view', moduleCode: 'projects' },
    { path: '/settings/ai-models', permission: 'config:ai:view' },
    { path: '/settings/groups', permission: 'sys:group:view' },
]

// 路由守卫
router.beforeEach(async (to, _from, next) => {
    // 设置页面标题
    const brand = import.meta.env.VITE_APP_NAME || 'NovaDev'
    document.title = to.meta.title ? `${to.meta.title} - ${brand}` : brand

    const token = localStorage.getItem('token')
    const { useUserStore } = await import('@/stores/user')
    const userStore = useUserStore()

    // 1. 公共页面直接访问
    if (
        to.path === '/login' ||
        to.path === '/403' ||
        to.path === '/404' ||
        to.path === '/no-permission' ||
        to.path.startsWith('/share/') ||
        to.path.startsWith('/embed/')
    ) {
        return next()
    }

    // 2. 无 Token 重定向到登录
    if (!token) {
        return next('/login')
    }

    // 3. 有 Token 但无用户信息（刷新或首次进入），需获取
    if (!userStore.userInfo) {
        try {
            await userStore.fetchUserInfo()
        } catch (error: any) {
            const errorInfo = {
                message: error.message,
                status: error.response?.status,
                data: error.response?.data,
                url: error.config?.url,
                time: new Date().toISOString()
            }
            sessionStorage.setItem('last_router_error', JSON.stringify(errorInfo))
            return next('/login')
        }
    }

    // 4. 处理根路径 / 的智能重定向
    if (to.path === '/' || to.path === '/dashboard') {
        if (userStore.hasPermission('dashboard:view')) {
            // 如果直接访问 '/'  才重定向，已经是 '/dashboard' 则放行
            if (to.path === '/') {
                return next('/dashboard')
            }
            return next()
        }
        // 没有仪表盘权限，尝试找到第一个有权限且模块已启用的路由
        const firstAccessible = ORDERED_PERMISSION_ROUTES.find(r =>
            (!r.moduleCode || isModuleEnabled(r.moduleCode)) &&
            (!r.permission || userStore.hasPermission(r.permission))
        )
        if (firstAccessible) {
            return next(firstAccessible.path)
        }
        // 完全无权限，显示友好提示页
        return next('/no-permission')
    }

    // 4.1 进入接口测试模块时，根据角色初始化默认空间(dev->开发, test->测试, admin/其余->基线)
    if (to.path.startsWith('/api-test')) {
        const { useSpaceStore } = await import('@/stores/space')
        useSpaceStore().initForCurrentRoute()
    }

    // 4.5 模块启用态守卫（未启用模块拒绝直达并回退到首个可用模块）
    const routeModuleCode = to.meta.moduleCode as string | undefined
    if (routeModuleCode && !isModuleEnabled(routeModuleCode)) {
        const firstAccessible = ORDERED_PERMISSION_ROUTES.find(r =>
            r.path !== to.path &&
            (!r.moduleCode || isModuleEnabled(r.moduleCode)) &&
            (!r.permission || userStore.hasPermission(r.permission))
        )
        if (firstAccessible) {
            return next(firstAccessible.path)
        }
        return next('/404')
    }

    // 5. 权限校验
    const requiredPermission = to.meta.permission as string
    if (requiredPermission && !userStore.hasPermission(requiredPermission)) {
        // 尝试找到第一个有权限且模块已启用的路由
        const firstAccessible = ORDERED_PERMISSION_ROUTES.find(r =>
            r.path !== to.path &&
            (!r.moduleCode || isModuleEnabled(r.moduleCode)) &&
            (!r.permission || userStore.hasPermission(r.permission))
        )
        if (firstAccessible) {
            return next(firstAccessible.path)
        }
        return next('/no-permission')
    }

    next()
})

export default router
