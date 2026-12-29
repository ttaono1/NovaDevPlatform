/**
 * work_items 前端模块声明（一期含缺陷管理，二期/三期在同一目录平级扩展需求/任务）
 *
 * URL 路径与路由 name 100% 保持原状（/defects、/defects/:id、/defects/config、/defects/metrics）。
 */

import { registerFrontendModule, type FrontendModuleManifest } from '@/core/moduleRegistry'

export const workItemsModuleManifest: FrontendModuleManifest = {
  code: 'work_items',
  name: '工作项域（缺陷管理）',
  menuParent: null,
  routes: [
    {
      path: 'defects',
      name: 'defect-list',
      component: () => import('@/modules/work-items/defects/views/DefectList.vue'),
      meta: { title: '缺陷管理', permission: 'defect:list:view', moduleCode: 'work_items' },
    },
    {
      path: 'defects/config',
      name: 'defect-config',
      component: () => import('@/modules/work-items/defects/views/DefectConfig.vue'),
      meta: { title: '缺陷配置', permission: 'defect:config:view', moduleCode: 'work_items' },
    },
    {
      path: 'defects/metrics',
      name: 'defect-metrics',
      component: () => import('@/modules/work-items/defects/views/DefectMetrics.vue'),
      meta: { title: '缺陷度量', permission: 'defect:metrics:view', moduleCode: 'work_items' },
    },
    {
      path: 'defects/:id',
      name: 'defect-detail',
      component: () => import('@/modules/work-items/defects/views/DefectDetail.vue'),
      meta: { title: '缺陷详情', permission: 'defect:list:view', moduleCode: 'work_items' },
    },
    {
      path: 'requirements',
      name: 'requirement-list',
      component: () => import('@/modules/work-items/requirements/views/RequirementList.vue'),
      meta: { title: '需求池', moduleCode: 'work_items' },
    },
    {
      path: 'requirements/:id',
      name: 'requirement-detail',
      component: () => import('@/modules/work-items/requirements/views/RequirementDetail.vue'),
      meta: { title: '需求详情', moduleCode: 'work_items' },
    },
    {
      path: 'tasks',
      name: 'task-list',
      component: () => import('@/modules/work-items/tasks/views/TaskList.vue'),
      meta: { title: '研发任务', moduleCode: 'work_items' },
    },
    {
      path: 'tasks/:id',
      name: 'task-detail',
      component: () => import('@/modules/work-items/tasks/views/TaskDetail.vue'),
      meta: { title: '任务详情', moduleCode: 'work_items' },
    },
  ],
}

registerFrontendModule(workItemsModuleManifest)
