/**
 * IAM 前端模块声明（个人中心 /profile + 团队成员 /sys/users + 职能团队 /sys/groups）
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
    {
      path: 'sys/users',
      name: 'UserManagement',
      component: () => import('@/modules/iam/views/UserList.vue'),
      meta: { title: '用户管理', permission: 'sys:user:view' },
    },
    {
      path: 'sys/groups',
      name: 'GroupManagement',
      component: () => import('@/modules/iam/views/GroupList.vue'),
      meta: { title: '权限组管理', permission: 'sys:group:view' },
    },
  ],
}

registerFrontendModule(iamModuleManifest)
