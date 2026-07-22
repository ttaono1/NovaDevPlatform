/**
 * 项目状态管理
 * 
 * 管理当前选中的项目信息和项目列表
 */

import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import type { Project } from '@/types'
import { ProjectStatus } from '@/types'
import { projectApi, userApi } from '@/api'

export const useProjectStore = defineStore('project', () => {
    // ============== State ==============
    const projects = ref<Project[]>([])
    const currentProject = ref<Project | null>(null)
    const loading = ref(false)
    const error = ref<string | null>(null)
    const users = ref<any[]>([])

    // ============== Getters ==============
    const currentProjectId = computed(() => currentProject.value?.id)
    const projectCount = computed(() => projects.value.length)

    const activeProjects = computed(() =>
        projects.value.filter(p => p.status !== ProjectStatus.ARCHIVED && p.status !== ProjectStatus.DELETED)
    )

    // ============== Actions ==============

    /**
     * 获取项目列表
     */
    async function fetchProjects() {
        loading.value = true
        error.value = null

        try {
            const response = await projectApi.list()
            projects.value = response
        } catch (e: any) {
            error.value = e.message || '获取项目列表失败'
            console.error('[ProjectStore] fetchProjects error:', e)
        } finally {
            loading.value = false
        }
    }

    async function fetchUsers() {
        try {
            const response = await userApi.list()
            users.value = response
        } catch (e: any) {
            console.error('[ProjectStore] fetchUsers error:', e)
        }
    }

    /**
     * 获取单个项目详情
     */
    async function fetchProject(id: string) {
        loading.value = true
        error.value = null

        try {
            const response = await projectApi.get(id)
            currentProject.value = response
            return response
        } catch (e: any) {
            error.value = e.message || '获取项目详情失败'
            console.error('[ProjectStore] fetchProject error:', e)
            return null
        } finally {
            loading.value = false
        }
    }

    /**
     * 设置当前项目
     */
    function setCurrentProject(project: Project | null) {
        currentProject.value = project

        // 持久化到 localStorage
        if (project) {
            localStorage.setItem('currentProjectId', project.id)
        } else {
            localStorage.removeItem('currentProjectId')
        }
    }

    /**
     * 创建项目
     */
    async function createProject(data: Partial<Project>) {
        loading.value = true
        error.value = null

        try {
            const response = await projectApi.create(data)
            projects.value.unshift(response)
            return response
        } catch (e: any) {
            error.value = e.message || '创建项目失败'
            throw e
        } finally {
            loading.value = false
        }
    }

    /**
     * 更新项目
     */
    async function updateProject(id: string, data: Partial<Project>) {
        loading.value = true
        error.value = null

        try {
            const response = await projectApi.update(id, data)
            const index = projects.value.findIndex(p => p.id === id)
            if (index !== -1) {
                projects.value[index] = response
            }
            if (currentProject.value?.id === id) {
                currentProject.value = response
            }
            return response
        } catch (e: any) {
            error.value = e.message || '更新项目失败'
            throw e
        } finally {
            loading.value = false
        }
    }

    /**
     * 删除项目
     */
    async function deleteProject(id: string) {
        loading.value = true
        error.value = null

        try {
            await projectApi.delete(id)
            projects.value = projects.value.filter(p => p.id !== id)
            if (currentProject.value?.id === id) {
                currentProject.value = null
            }
        } catch (e: any) {
            error.value = e.message || '删除项目失败'
            throw e
        } finally {
            loading.value = false
        }
    }

    /**
     * 初始化：恢复上次选中的项目
     */
    async function init() {
        await fetchProjects()

        const savedId = localStorage.getItem('currentProjectId')
        if (savedId) {
            const project = projects.value.find(p => p.id === savedId)
            if (project) {
                currentProject.value = project
            }
        }
    }

    return {
        // State
        projects,
        currentProject,
        loading,
        error,
        users,

        // Getters
        currentProjectId,
        projectCount,
        activeProjects,

        // Actions
        fetchProjects,
        fetchProject,
        fetchUsers,
        setCurrentProject,
        createProject,
        updateProject,
        deleteProject,
        init,
    }
})
