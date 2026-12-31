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

import { createRouter, createWebHistory, RouteRecordRaw } from 'vue-router'
import MainLayout from '@/layouts/MainLayout.vue'
import { ensureModuleRegistryLoaded, isModuleEnabled } from '@/core/moduleRegistry'
import { iamModuleManifest } from '@/modules/iam/manifest'
import { configCenterModuleManifest } from '@/modules/config-center/manifest'
import { projectsModuleManifest } from '@/modules/projects/manifest'
import { workItemsModuleManifest } from '@/modules/work-items/manifest'
import { testManagementModuleManifest, testManagementStandaloneRoutes } from '@/modules/test-management/manifest'
import { apiTestingModuleManifest } from '@/modules/api-testing/manifest'
import { specializedTestingModuleManifest } from '@/modules/specialized-testing/manifest'
import { uiTestingModuleManifest } from '@/modules/ui-testing/manifest'
import { aiPlatformModuleManifest, aiPlatformStandaloneRoutes } from '@/modules/ai-platform/manifest'
import { knowledgeModuleManifest, knowledgeStandaloneRoutes } from '@/modules/knowledge/manifest'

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

            // ==================== 1 & 2. 测试管理（由 test_management 模块清单声明） ====================
            ...testManagementModuleManifest.routes,

            // ==================== 1.5 AI 工作台与 AI 配置（由 ai_platform 模块清单声明） ====================
            ...aiPlatformModuleManifest.routes,

            // ==================== 3. 接口测试（由 api_testing + specialized_testing 模块清单声明） ====================
            {
                path: 'api-test',
                name: 'ApiTestRoot',
                component: () => import('@/layouts/ApiTestLayout.vue'),
                redirect: '/api-test/scenarios',
                children: [
                    ...apiTestingModuleManifest.routes,
                    // 3.5 专项测试（由 specialized_testing 模块清单声明，挂于 /api-test/specialized-test）
                    ...specializedTestingModuleManifest.routes,
                ]
            },

            // ==================== 4. UI 自动化测试（由 ui_testing 模块清单声明） ====================
            ...uiTestingModuleManifest.routes,

            // ==================== 5. 其他工具 ====================
            {
                path: 'tools/scripts',
                name: 'ToolsScripts',
                component: () => import('@/views/tools/ToolsScripts.vue'),
                meta: { title: '扩展脚本', permission: 'tools:script:view' }
            },

            // ==================== 6. 统一配置中心（核心路由由 config_center 清单声明） ====================
            ...configCenterModuleManifest.routes,

            // ==================== 7. 项目管理（由 projects 模块清单声明） ====================
            ...projectsModuleManifest.routes,

            // ==================== 8. 工作项域（一期：缺陷管理，由 work_items 模块清单声明） ====================
            ...workItemsModuleManifest.routes,

            // ==================== 8.5 系统知识库（由 knowledge 模块清单声明） ====================
            ...knowledgeModuleManifest.routes,

            // ==================== 9. 租户账号与个人中心（由 iam 模块清单声明） ====================
            ...iamModuleManifest.routes,
        ]
    },

    // AI 独立嵌入页与个人文件外链公开访问页（由 ai_platform 清单声明）
    ...aiPlatformStandaloneRoutes,
    // 测试管理受控脱敏发布质量报告公开访问页
    ...testManagementStandaloneRoutes,
    // 知识库受控脱敏外链分享访问页
    ...knowledgeStandaloneRoutes,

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
    { path: '/ai/generate', permission: 'ai:generate:view', moduleCode: 'test_management' },
    { path: '/api-test', permission: 'api:scenario:view', moduleCode: 'api_testing' },
    { path: '/api-test/specialized-test', permission: 'specialized:test:view', moduleCode: 'specialized_testing' },
    { path: '/ui-test/ai-automation', permission: 'ui:ai:view', moduleCode: 'ui_testing' },
    { path: '/tools/scripts', permission: 'tools:script:view' },
    { path: '/management/projects', permission: 'mgmt:project:view', moduleCode: 'projects' },
    { path: '/settings/ai-models', permission: 'config:ai:view' },
    { path: '/sys/groups', permission: 'sys:group:view' },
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

    // 2. 无 Token 重定向到登录（保留原目标路由用于登录后回跳直达）
    if (!token) {
        const redirectTarget = to.fullPath && to.fullPath !== '/' ? to.fullPath : undefined
        return next(redirectTarget ? { path: '/login', query: { redirect: redirectTarget } } : '/login')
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
            const redirectTarget = to.fullPath && to.fullPath !== '/' ? to.fullPath : undefined
            return next(redirectTarget ? { path: '/login', query: { redirect: redirectTarget } } : '/login')
        }
    }

    // 3.5 等待首次模块启用清单拉取完成，防止冷启动直达已禁用模块 URL 穿透守卫
    await ensureModuleRegistryLoaded()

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

    // 5. 权限校验（同时支持单权限 meta.permission 与多权限 OR 集合 meta.permissions）
    const requiredPermission = to.meta.permission as string | undefined
    const requiredAnyPermissions = to.meta.permissions as string[] | undefined
    const hasAccess =
        (!requiredPermission || userStore.hasPermission(requiredPermission)) &&
        (!requiredAnyPermissions?.length || requiredAnyPermissions.some(p => userStore.hasPermission(p)))
    if (!hasAccess) {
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
