/**
 * test_management 前端模块声明（v2.6 统一「测试管理」8 入口收口）
 *
 * 1. 新增统一 /testing/* 路由：overview / plans / devices / self-tests / reports / ai-studio；
 * 2. 100% 保留原有 /cases/* 与 /ai/{documents,generate,review,records,review-records} 路由直达兼容。
 */

import { h } from 'vue'
import { RouterView, type RouteRecordRaw } from 'vue-router'
import { registerFrontendModule, type FrontendModuleManifest } from '@/core/moduleRegistry'

export const testManagementStandaloneRoutes: RouteRecordRaw[] = [
  {
    path: '/share/report/:token',
    name: 'PublicReportShare',
    component: () => import('@/modules/test-management/views/reports/PublicReportShare.vue'),
    meta: { title: '发布质量报告分享' },
  },
]

export const testManagementModuleManifest: FrontendModuleManifest = {
  code: 'test_management',
  name: '测试管理',
  menuParent: null,
  routes: [
    // ==================== 0. 统一测试管理新路由（/testing/*） ====================
    {
      path: 'testing/overview',
      name: 'TestingOverview',
      component: () => import('@/modules/test-management/views/TestingOverview.vue'),
      meta: { title: '测试概览', moduleCode: 'test_management' },
    },
    {
      path: 'testing/plans',
      name: 'TestingPlans',
      component: () => import('@/modules/test-management/views/plans/TestPlanList.vue'),
      meta: { title: '测试计划', permissions: ['case:plan:view', 'case:suite:view'], moduleCode: 'test_management' },
    },
    {
      path: 'testing/plans/:id',
      name: 'TestingPlanDetail',
      component: () => import('@/modules/test-management/views/plans/TestPlanDetail.vue'),
      meta: { title: '测试计划详情', permissions: ['case:plan:view', 'case:suite:view'], moduleCode: 'test_management' },
    },
    {
      path: 'testing/suites/:id',
      name: 'TestingSuiteWorkbench',
      component: () => import('@/modules/test-management/views/cases/SuiteExecution.vue'),
      meta: { title: '专注执行工作台', permissions: ['case:suite:view', 'case:suite:run', 'case:plan:view'], moduleCode: 'test_management' },
    },
    {
      path: 'testing/devices',
      name: 'TestingDevices',
      component: () => import('@/modules/test-management/views/devices/TestDevices.vue'),
      meta: { title: '测试设备', permissions: ['case:device:view', 'case:suite:view'], moduleCode: 'test_management' },
    },
    {
      path: 'testing/self-tests',
      name: 'TestingSelfTests',
      component: () => import('@/modules/test-management/views/self-tests/SelfTestList.vue'),
      meta: { title: '开发自测', moduleCode: 'test_management' },
    },
    {
      path: 'testing/self-tests/:id',
      name: 'TestingSelfTestDetail',
      component: () => import('@/modules/test-management/views/self-tests/SelfTestDetail.vue'),
      meta: { title: '开发自测详情', moduleCode: 'test_management' },
    },
    {
      path: 'testing/reports',
      name: 'TestingReports',
      component: () => import('@/modules/test-management/views/reports/TestReportList.vue'),
      meta: { title: '质量报告', permissions: ['case:report:view', 'case:suite:view'], moduleCode: 'test_management' },
    },
    {
      path: 'testing/reports/:id',
      name: 'TestingReportDetail',
      component: () => import('@/modules/test-management/views/reports/TestReportDetail.vue'),
      meta: { title: '质量报告详情', permissions: ['case:report:view', 'case:suite:view'], moduleCode: 'test_management' },
    },
    {
      path: 'testing/ai-studio',
      name: 'TestingAIStudio',
      component: () => import('@/modules/test-management/views/AiCaseStudio.vue'),
      meta: { title: 'AI 用例工坊', moduleCode: 'test_management' },
    },

    // ==================== 1. 既有 AI 测试用例生成与评审路由（100% 兼容保留） ====================
    {
      path: 'ai/documents',
      name: 'AIDocuments',
      component: () => import('@/modules/test-management/views/ai-gen/DocumentManager.vue'),
      meta: { title: '文档管理', permission: 'ai:docs:view', moduleCode: 'test_management' },
    },
    {
      path: 'ai/generate',
      name: 'AIGenerate',
      component: () => import('@/modules/test-management/views/ai-gen/AIGenerate.vue'),
      meta: { title: 'AI 用例生成', permission: 'ai:generate:view', moduleCode: 'test_management' },
    },
    {
      path: 'ai/review',
      name: 'AIReview',
      component: () => import('@/modules/test-management/views/ai-gen/AIReview.vue'),
      meta: { title: 'AI 用例评审', permission: 'ai:review:view', moduleCode: 'test_management' },
    },
    {
      path: 'ai/records',
      name: 'AIRecords',
      component: () => import('@/modules/test-management/views/ai-gen/GenerationRecords.vue'),
      meta: { title: '生成记录', permission: 'ai:records:view', moduleCode: 'test_management' },
    },
    {
      path: 'ai/generation-tasks',
      name: 'AIGenerationTasksAlias',
      redirect: '/ai/records',
      meta: { title: '生成记录', moduleCode: 'test_management' },
    },
    {
      path: 'ai/records/:id',
      name: 'AIRecordDetails',
      component: () => import('@/modules/test-management/views/ai-gen/RecordDetails.vue'),
      meta: { title: '生成记录详情', permission: 'ai:records:view', moduleCode: 'test_management' },
    },
    {
      path: 'ai/review-records',
      name: 'AIReviewRecords',
      component: () => import('@/modules/test-management/views/ai-gen/ReviewRecords.vue'),
      meta: { title: '评审记录', permission: 'ai:review_records:view', moduleCode: 'test_management' },
    },
    {
      path: 'ai/review-tasks',
      name: 'AIReviewTasksAlias',
      redirect: '/ai/review-records',
      meta: { title: '评审记录', moduleCode: 'test_management' },
    },

    // ==================== 2. 既有测试用例库路由（100% 兼容保留） ====================
    {
      path: 'cases',
      name: 'CaseManagement',
      component: { render: () => h(RouterView) },
      meta: { title: '测试用例库', moduleCode: 'test_management' },
      redirect: (to: any) => ({ path: '/cases/list', query: to.query }),
      children: [
        {
          path: 'list',
          name: 'CaseList',
          component: () => import('@/modules/test-management/views/cases/CaseList.vue'),
          meta: { title: '用例库', permission: 'case:list:view', moduleCode: 'test_management' },
        },
        {
          path: 'suites',
          name: 'TestSuites',
          component: () => import('@/modules/test-management/views/cases/TestSuites.vue'),
          meta: { title: '测试套件', permission: 'case:suite:view', moduleCode: 'test_management' },
        },
        {
          path: 'suites/:id/execute',
          name: 'SuiteExecution',
          component: () => import('@/modules/test-management/views/cases/SuiteExecution.vue'),
          meta: { title: '执行测试套件', permission: 'case:suite:run', moduleCode: 'test_management' },
        },
        {
          path: 'executions',
          name: 'CaseExecutions',
          component: () => import('@/modules/test-management/views/cases/CaseExecutions.vue'),
          meta: { title: '执行结果', permission: 'case:execution:view', moduleCode: 'test_management' },
        },
      ],
    },
  ],
}

registerFrontendModule(testManagementModuleManifest)
