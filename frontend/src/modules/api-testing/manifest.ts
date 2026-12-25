/**
 * api_testing 前端模块声明（接口自动化测试）
 *
 * 13 条 /api-test/* 子路由路径、name、showSpaceRail / flushLayout meta 100% 保持原状，
 * 全部挂载 moduleCode: 'api_testing' 守卫。
 */

import { registerFrontendModule, type FrontendModuleManifest } from '@/core/moduleRegistry'

export const apiTestingModuleManifest: FrontendModuleManifest = {
  code: 'api_testing',
  name: '接口自动化测试',
  menuParent: null,
  routes: [
    {
      path: 'projects',
      name: 'ApiProjects',
      component: () => import('@/modules/api-testing/views/ApiProjectManager.vue'),
      meta: { title: '项目与集合', permission: 'api:asset:view', showSpaceRail: true, flushLayout: true, moduleCode: 'api_testing' },
    },
    {
      path: 'debug',
      name: 'ApiDebug',
      component: () => import('@/modules/api-testing/views/ApiDebugger.vue'),
      meta: { title: '接口调试', permission: 'api:debug:view', showSpaceRail: true, moduleCode: 'api_testing' },
    },
    {
      path: 'scenarios',
      name: 'ApiScenarios',
      component: () => import('@/modules/api-testing/views/ScenarioList.vue'),
      meta: { title: '测试场景', permission: 'api:scenario:view', showSpaceRail: true, moduleCode: 'api_testing' },
    },
    {
      path: 'scenarios/:id/edit',
      name: 'ScenarioEditor',
      component: () => import('@/modules/api-testing/views/ScenarioEditor.vue'),
      meta: { title: '场景编辑', permission: 'api:scenario:view', moduleCode: 'api_testing' },
    },
    {
      path: 'plans',
      name: 'ApiPlans',
      component: () => import('@/modules/api-testing/views/TestPlanList.vue'),
      meta: { title: '测试计划', permission: 'api:plan:view', showSpaceRail: true, moduleCode: 'api_testing' },
    },
    {
      path: 'plans/:id',
      name: 'PlanDetail',
      component: () => import('@/modules/api-testing/views/PlanDetail.vue'),
      meta: { title: '测试计划详情', permission: 'api:plan:view', moduleCode: 'api_testing' },
    },
    {
      path: 'executions',
      name: 'ApiExecutions',
      component: () => import('@/modules/api-testing/views/ApiExecutions.vue'),
      meta: { title: '执行记录', permission: 'api:execution:view', moduleCode: 'api_testing' },
    },
    {
      path: 'environments',
      name: 'ApiEnvironments',
      component: () => import('@/modules/api-testing/views/EnvironmentManager.vue'),
      meta: { title: '环境变量', permission: 'api:env:view', showSpaceRail: true, moduleCode: 'api_testing' },
    },
    {
      path: 'schedules',
      name: 'ApiSchedules',
      component: () => import('@/modules/api-testing/views/ApiSchedules.vue'),
      meta: { title: '定时任务', permission: 'api:schedule:view', moduleCode: 'api_testing' },
    },
    {
      path: 'documents',
      name: 'ApiDocuments',
      component: () => import('@/modules/api-testing/views/ApiDocumentManager.vue'),
      meta: { title: '接口文档管理', permission: 'api:asset:view', moduleCode: 'api_testing' },
    },
    {
      path: 'generate',
      name: 'ApiCaseGenerator',
      component: () => import('@/modules/api-testing/views/ApiCaseGenerator.vue'),
      meta: { title: 'AI用例生成', permission: 'api:asset:view', moduleCode: 'api_testing' },
    },
    {
      path: 'generation-records',
      name: 'ApiGenerationRecords',
      component: () => import('@/modules/api-testing/views/ApiGenerationRecords.vue'),
      meta: { title: 'AI生成记录', permission: 'api:asset:view', moduleCode: 'api_testing' },
    },
    {
      path: 'settings',
      name: 'ApiTestSettings',
      component: () => import('@/modules/api-testing/views/ApiTestSettings.vue'),
      meta: { title: '接口测试配置', permission: 'api:asset:view', moduleCode: 'api_testing' },
    },
  ],
}

registerFrontendModule(apiTestingModuleManifest)
