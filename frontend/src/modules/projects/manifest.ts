/**
 * projects 前端模块声明（项目管理、项目工作台与版本发布中心）
 *
 * /management/projects 与 /management/versions 路径、name 及权限码 100% 保持原状，
 * 新增 /management/projects/:id 现代项目指挥工作台。
 */

import { registerFrontendModule, type FrontendModuleManifest } from '@/core/moduleRegistry'

export const projectsModuleManifest: FrontendModuleManifest = {
  code: 'projects',
  name: '项目管理',
  menuParent: null,
  routes: [
    {
      path: 'management/projects',
      name: 'ProjectManagement',
      component: () => import('@/modules/projects/views/ProjectList.vue'),
      meta: { title: '项目管理', permission: 'mgmt:project:view', moduleCode: 'projects' },
    },
    {
      path: 'management/projects/:id',
      name: 'ProjectWorkspace',
      component: () => import('@/modules/projects/views/ProjectWorkspace.vue'),
      meta: { title: '项目工作台', permission: 'mgmt:project:view', moduleCode: 'projects' },
    },
    {
      path: 'projects/:id',
      name: 'ProjectDetailLegacy',
      component: () => import('@/views/ProjectDetail.vue'),
      meta: { title: '项目工作台', moduleCode: 'projects' },
    },
    {
      path: 'management/versions',
      name: 'VersionManagement',
      component: () => import('@/modules/projects/views/VersionList.vue'),
      meta: { title: '版本管理', permission: 'mgmt:version:view', moduleCode: 'projects' },
    },
  ],
}

registerFrontendModule(projectsModuleManifest)
