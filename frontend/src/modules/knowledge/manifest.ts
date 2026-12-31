/**
 * 系统知识库（knowledge）前端模块声明
 *
 * - /knowledge                  知识库门户首页
 * - /knowledge/spaces/:spaceId  空间浏览与协同工作区
 * - /knowledge/docs/:docId      文档阅读与协同直达页
 * - /share/kb/:token            独立免登录受控脱敏分享页
 */
import type { RouteRecordRaw } from 'vue-router'
import { registerFrontendModule, type FrontendModuleManifest } from '@/core/moduleRegistry'

export const knowledgeStandaloneRoutes: RouteRecordRaw[] = [
  {
    path: '/share/kb/:token',
    name: 'KnowledgePublicShare',
    component: () => import('@/modules/knowledge/views/KnowledgePublicShareView.vue'),
    meta: { title: '知识文档分享', public: true, requiresAuth: false },
  },
]

export const knowledgeModuleManifest: FrontendModuleManifest = {
  code: 'knowledge',
  name: '知识库',
  menuParent: null,
  routes: [
    {
      path: 'knowledge',
      name: 'KnowledgeHome',
      component: () => import('@/modules/knowledge/views/KnowledgeHome.vue'),
      meta: { title: '知识库', moduleCode: 'knowledge' },
    },
    {
      path: 'knowledge/spaces/:spaceId',
      name: 'KnowledgeSpaceView',
      component: () => import('@/modules/knowledge/views/KnowledgeSpaceView.vue'),
      meta: { title: '知识空间', moduleCode: 'knowledge' },
    },
    {
      path: 'knowledge/docs/:docId',
      name: 'KnowledgeDocView',
      component: () => import('@/modules/knowledge/views/KnowledgeSpaceView.vue'),
      meta: { title: '知识文档', moduleCode: 'knowledge' },
    },
  ],
}

registerFrontendModule(knowledgeModuleManifest)
