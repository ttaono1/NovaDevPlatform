/**
 * IAM 前端模块声明（个人中心 /profile）
 */

import { registerFrontendModule, type FrontendModuleManifest } from '@/core/moduleRegistry'

export const iamModuleManifest: FrontendModuleManifest = {
  code: 'iam',
  name: '租户账号与权限中心',
  menuParent: null,
  routes: [
    {
      path: 'profile',
      name: 'UserProfileCenter',
      component: () => import('@/modules/iam/views/ProfileCenter.vue'),
      meta: { title: '个人中心' },
    },
  ],
}

registerFrontendModule(iamModuleManifest)
