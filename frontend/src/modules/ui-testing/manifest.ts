/**
 * ui_testing 前端模块声明（UI 自动化与 Figma 视觉比对）
 *
 * 8 条 /ui-test/* 路由路径与 name 100% 保持原状，全部挂载 moduleCode: 'ui_testing' 守卫。
 */

import { registerFrontendModule, type FrontendModuleManifest } from '@/core/moduleRegistry'

export const uiTestingModuleManifest: FrontendModuleManifest = {
  code: 'ui_testing',
  name: 'UI 自动化与视觉比对',
  menuParent: null,
  routes: [
    {
      path: 'ui-test/ai-automation',
      name: 'AIUIAutomation',
      component: () => import('@/modules/ui-testing/views/AIUIAutomation.vue'),
      meta: { title: 'AI 自动化', permission: 'ui:ai:view', moduleCode: 'ui_testing' },
    },
    {
      path: 'ui-test/elements',
      name: 'UIElements',
      component: () => import('@/modules/ui-testing/views/PageManager.vue'),
      meta: { title: '元素管理', permission: 'ui:element:view', moduleCode: 'ui_testing' },
    },
    {
      path: 'ui-test/suites',
      name: 'UISuites',
      component: () => import('@/modules/ui-testing/views/UICaseManagement.vue'),
      meta: { title: '自动化用例管理', permission: 'ui:suite:view', moduleCode: 'ui_testing' },
    },
    {
      path: 'ui-test/executions',
      name: 'UIExecutions',
      component: () => import('@/modules/ui-testing/views/UIExecutions.vue'),
      meta: { title: '执行记录', permission: 'ui:execution:view', moduleCode: 'ui_testing' },
    },
    {
      path: 'ui-test/comparison',
      name: 'UIComparisonWorkbench',
      component: () => import('@/modules/ui-testing/views/UIComparisonWorkbench.vue'),
      meta: { title: 'UI 比对测试', permission: 'ui:comparison:view', moduleCode: 'ui_testing' },
    },
    {
      path: 'ui-test/comparison-profiles',
      name: 'UIComparisonProfile',
      component: () => import('@/modules/ui-testing/views/UIComparisonProfile.vue'),
      meta: { title: '比对容差规则', permission: 'ui:comparison:profile:manage', moduleCode: 'ui_testing' },
    },
    {
      path: 'ui-test/agents',
      name: 'UIAgents',
      component: () => import('@/modules/ui-testing/views/UIAgents.vue'),
      meta: { title: 'Agent 管理', permission: 'ui:agent:view', moduleCode: 'ui_testing' },
    },
    {
      path: 'ui-test/devices',
      name: 'UIDevices',
      component: () => import('@/modules/ui-testing/views/UIDevices.vue'),
      meta: { title: '设备管理', permission: 'ui:device:view', moduleCode: 'ui_testing' },
    },
  ],
}

registerFrontendModule(uiTestingModuleManifest)
