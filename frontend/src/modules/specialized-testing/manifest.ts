/**
 * specialized_testing 前端模块声明（专项测试：SSE / ASR 压测）
 *
 * 挂于 /api-test/specialized-test 子路径，URL 路径与路由 name 100% 保持原状。
 */

import { registerFrontendModule, type FrontendModuleManifest } from '@/core/moduleRegistry'

export const specializedTestingModuleManifest: FrontendModuleManifest = {
  code: 'specialized_testing',
  name: '专项测试',
  menuParent: 'test_management',
  routes: [
    {
      path: 'specialized-test',
      name: 'SpecializedTest',
      component: () => import('@/modules/specialized-testing/views/SpecializedTest.vue'),
      meta: {
        title: '专项测试',
        permission: 'specialized:test:view',
        moduleCode: 'specialized_testing',
      },
    },
  ],
}

registerFrontendModule(specializedTestingModuleManifest)
