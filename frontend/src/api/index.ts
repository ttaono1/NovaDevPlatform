/**
 * Axios 封装和 API 接口
 */

import axios, { type AxiosInstance, type AxiosError, type AxiosResponse } from 'axios'
import { message } from 'ant-design-vue'
import type {
    Project,
    TestCase,
    TestExecution,
    Version,
    TestSuite,
    SuiteCase,
    ExecutionRecord,
    CaseStatusConfig,
    CaseModuleConfig,
    User,
    Group,
    Permission
} from '@/types'

// ============== Axios 实例 ==============

const http: AxiosInstance = axios.create({
    baseURL: '/api/v1',
    timeout: 30000,
    headers: {
        'Content-Type': 'application/json',
    },
    paramsSerializer: (params) => {
        const searchParams = new URLSearchParams()
        Object.entries(params).forEach(([key, value]) => {
            if (value === undefined || value === null) return
            if (Array.isArray(value)) {
                value.forEach(v => searchParams.append(key, v))
            } else {
                searchParams.append(key, String(value))
            }
        })
        return searchParams.toString()
    }
})

// ============== 请求拦截器 ==============

http.interceptors.request.use(
    (config) => {
        // 若调用方已显式携带 Authorization（如登出吊销旧 Token），则保留之；否则读取 localStorage
        const hasAuth = Boolean(config.headers && (config.headers as any).Authorization)
        if (!hasAuth) {
            const token = localStorage.getItem('token')
            if (token) {
                config.headers.Authorization = `Bearer ${token}`
            }
        }
        return config
    },
    (error) => {
        return Promise.reject(error)
    }
)

// ============== 响应拦截器 ==============

// FastAPI 422 校验失败时，全局异常处理器把 detail 设成 Pydantic 的 exc.errors()——
// 一个 [{loc, msg, type}] 数组，不是字符串。直接 message.error(detail) 或字符串拼接
// 会把数组/对象隐式转成 "[object Object]"。这里统一格式化成可读文案，并且直接改写
// error.response.data.detail 本身（而不是只改本文件里用到的 errorMessage 局部变量），
// 这样全站所有 `e?.response?.data?.detail` 的调用点都能拿到可读字符串，不用每个组件
// 各自判断 detail 是不是数组。
function formatDetail(detail: unknown): string | undefined {
    if (detail == null) return undefined
    if (typeof detail === 'string') return detail
    if (Array.isArray(detail)) {
        return detail.map((d: any) => {
            if (typeof d === 'string') return d
            const loc = Array.isArray(d?.loc) ? d.loc.filter((x: any) => x !== 'body').join('.') : ''
            const msg = d?.msg || JSON.stringify(d)
            return loc ? `${loc}: ${msg}` : msg
        }).join('；')
    }
    if (typeof detail === 'object') {
        const obj = detail as Record<string, any>
        if (typeof obj.message === 'string' && obj.message.trim()) return obj.message
        if (typeof obj.msg === 'string' && obj.msg.trim()) return obj.msg
        return JSON.stringify(detail)
    }
    return String(detail)
}

// 单飞 Refresh Token 共享 Promise，防止并发 401 触发刷新风暴
let refreshingTokenPromise: Promise<string | null> | null = null

async function tryRefreshAccessToken(): Promise<string | null> {
    const refreshToken = localStorage.getItem('refresh_token')
    if (!refreshToken) return null
    if (!refreshingTokenPromise) {
        refreshingTokenPromise = axios
            .post('/api/v1/auth/refresh', { refresh_token: refreshToken }, { timeout: 10000 })
            .then((resp) => {
                const data = resp.data || {}
                if (data.access_token) {
                    const nextAccess = String(data.access_token)
                    const nextRefresh = data.refresh_token ? String(data.refresh_token) : null
                    localStorage.setItem('token', nextAccess)
                    if (nextRefresh) {
                        localStorage.setItem('refresh_token', nextRefresh)
                    }
                    // 同步回 Pinia userStore，避免内存 token/refreshToken 与 localStorage 漂移
                    void import('@/stores/user')
                        .then(({ useUserStore }) => {
                            const store = useUserStore()
                            store.setToken(nextAccess, nextRefresh)
                        })
                        .catch(() => {})
                    return nextAccess
                }
                return null
            })
            .catch(() => null)
            .finally(() => {
                refreshingTokenPromise = null
            })
    }
    return refreshingTokenPromise
}

http.interceptors.response.use(
    (response: AxiosResponse) => {
        return response.data
    },
    async (error: AxiosError<any>) => {
        const status = error.response?.status
        const responseData = error.response?.data
        if (responseData && typeof responseData === 'object') {
            responseData.detail = formatDetail(responseData.detail)
        }
        const errorMessage =
            (responseData && typeof responseData === 'object' ? responseData.detail || responseData.message : undefined)
            || (typeof responseData === 'string' && responseData.trim() ? responseData : undefined)
            || error.message
        const originalConfig = error.config as any
        // skipAuthRedirect: 登录/刷新/登出接口标记不走全局 401 跳转
        const skipRedirect = originalConfig?.skipAuthRedirect
        // skipErrorMessage: 由调用方自行捕获并弹窗提示，不走全局 message.error，避免双重提示
        const skipErrorMessage = originalConfig?.skipErrorMessage || originalConfig?.skipToast

        // 401 时优先尝试 Refresh Token 无感续期并重放原请求
        if (
            status === 401 &&
            !skipRedirect &&
            originalConfig &&
            !originalConfig._retriedWithRefresh &&
            !String(originalConfig.url || '').includes('/auth/refresh') &&
            !String(originalConfig.url || '').includes('/auth/login')
        ) {
            originalConfig._retriedWithRefresh = true
            const newToken = await tryRefreshAccessToken()
            if (newToken) {
                originalConfig.headers = originalConfig.headers || {}
                originalConfig.headers.Authorization = `Bearer ${newToken}`
                return http(originalConfig)
            }
        }

        console.error(`DEBUG INTERCEPTOR: Request failed [${error.config?.url}]`, {
            status,
            data: error.response?.data,
            message: errorMessage
        })

        switch (status) {
            case 401:
                if (!skipRedirect) {
                    message.error('登录已过期，请重新登录')
                    localStorage.removeItem('token')
                    localStorage.removeItem('refresh_token')
                    window.location.href = '/login'
                }
                break
            case 403:
                if (!skipErrorMessage && !skipRedirect) message.error(errorMessage || '没有权限访问该资源')
                break
            case 404:
                if (!skipErrorMessage && !skipRedirect) message.error(errorMessage || '请求的资源不存在')
                break
            case 500:
                if (!skipErrorMessage && !skipRedirect) message.error(errorMessage || '服务器内部错误')
                break
            default:
                if (!skipErrorMessage && !skipRedirect) message.error(errorMessage || '请求失败')
        }

        return Promise.reject(error)
    }
)

// ============== 通用 CRUD ==============

function createCrudApi<T>(basePath: string) {
    return {
        list: (params?: any): Promise<T[]> =>
            http.get(basePath, { params }),

        get: (id: string): Promise<T> =>
            http.get(`${basePath}/${id}`),

        create: (data: Partial<T>): Promise<T> =>
            http.post(basePath, data),

        update: (id: string, data: Partial<T>): Promise<T> =>
            http.put(`${basePath}/${id}`, data),

        delete: (id: string): Promise<void> =>
            http.delete(`${basePath}/${id}`),

        copy: (id: string, count: number): Promise<T[]> =>
            http.post(`${basePath}/${id}/copy`, null, { params: { count } }),
    }
}

// ============== API 接口 ==============

export const projectApi = createCrudApi<Project>('/projects')

export const versionApi = createCrudApi<Version>('/versions')

export const dashboardApi = {
    getStats: (): Promise<any> => http.get('/dashboard/stats'),
    getRecentExecutions: (): Promise<any[]> => http.get('/dashboard/recent-executions'),
}

export const caseApi = {
    ...createCrudApi<TestCase>('/test-cases'),

    // Batch delete
    batchDelete: (ids: string[]): Promise<void> =>
        http.post('/test-cases/batch/delete', { ids }),

    // Batch update status
    batchUpdateStatus: (ids: string[], status: string): Promise<void> =>
        http.put('/test-cases/batch/status', { ids, status }),

    // Get versions
    getRevisions: (caseId: string) =>
        http.get(`/test-cases/${caseId}/revisions`),

    // Create new version
    createRevision: (caseId: string, content: any, changeLog: string) =>
        http.post(`/test-cases/${caseId}/revisions`, { content, change_log: changeLog }),

    // Import & Export
    downloadTemplate: (): Promise<Blob> =>
        http.get('/test-cases/export/template', { responseType: 'blob' }),

    importCases: (documentId: string, file: File, projectId?: string): Promise<any> => {
        const formData = new FormData()
        formData.append('file', file)
        let url = `/test-cases/import?document_id=${documentId}`
        if (projectId) {
            url += `&project_id=${projectId}`
        }
        return http.post(url, formData, {
            headers: { 'Content-Type': undefined }
        })
    },

    exportAll: (projectId?: string, documentId?: string) => {
        const params = new URLSearchParams()
        if (projectId) params.append('project_id', projectId)
        if (documentId) {
            params.append('document_id', documentId)
        }
        return http.get(`/test-cases/export?${params.toString()}`, { responseType: 'blob' })
    }
}

export const requirementDocApi = {
    list: (projectId?: string) => http.get('/requirement-docs', { params: { project_id: projectId } }),
    create: (data: any) => http.post('/requirement-docs', data),
    update: (id: string, data: any) => http.put(`/requirement-docs/${id}`, data),
    delete: (id: string, force: boolean = false) => http.delete(`/requirement-docs/${id}`, { params: { force } }),
    uploadAnalysis: (id: string, file: File) => {
        const formData = new FormData()
        formData.append('file', file)
        return http.post(`/requirement-docs/${id}/analysis`, formData, {
            headers: { 'Content-Type': 'multipart/form-data' }
        })
    },
    downloadAnalysis: (id: string, filename?: string): Promise<Blob> => 
        http.get(`/requirement-docs/${id}/analysis/download`, { 
            params: { filename },
            responseType: 'blob' 
        }),
    deleteAnalysis: (id: string) => http.delete(`/requirement-docs/${id}/analysis`),
}

export const suiteApi = {
    ...createCrudApi<TestSuite>('/execution-suites'),

    // Add cases to suite
    addCases: (suiteId: string, caseIds: string[]): Promise<void> =>
        http.post(`/execution-suites/${suiteId}/cases/batch`, { case_ids: caseIds }),

    // Remove case from suite
    removeCase: (suiteId: string, caseId: string): Promise<void> =>
        http.delete(`/execution-suites/${suiteId}/cases/${caseId}`),

    // Get cases in suite
    getCases: (suiteId: string): Promise<SuiteCase[]> =>
        http.get(`/execution-suites/${suiteId}/cases`),

    // Execute suite (create execution plan)
    execute: (suiteId: string): Promise<any> =>
        http.post(`/execution-suites/${suiteId}/execute`),

    // Get suite statistics
    getStatistics: (suiteId: string): Promise<any> =>
        http.get(`/execution-suites/${suiteId}/statistics`),

    // Update suite case (e.g. status, assignee)
    updateSuiteCase: (suite_id: string, suiteCaseId: string, data: any): Promise<SuiteCase> =>
        http.put(`/execution-suites/${suite_id}/cases/${suiteCaseId}`, data),

    // Batch update suite cases
    batchUpdateCases: (suite_id: string, data: { suite_case_ids: string[]; execution_status?: string; assignee_id?: string }): Promise<void> =>
        http.put(`/execution-suites/${suite_id}/cases/batch`, data),
}

export const executionApi = {
    ...createCrudApi<TestExecution>('/executions'),

    // Get execution records for a suite execution (aligned to /execution-suites/{id}/records)
    getRecords: (suiteId: string): Promise<ExecutionRecord[]> =>
        http.get(`/execution-suites/${suiteId}/records`),

    // Start execution (custom)
    start: (scenarioId?: string, planId?: string, environmentId?: string, variables: any = {}, refreshToken = false) =>
        http.post(`/executions/execute`, { scenario_id: scenarioId, plan_id: planId, environment_id: environmentId, variables, refresh_token: !!refreshToken }),

    // Stop execution
    stop: (executionId: string) =>
        http.post(`/executions/${executionId}/stop`),

    // Get logs
    getLogs: (executionId: string) =>
        http.get(`/executions/${executionId}/logs`),
}

export const configApi = {
    getCaseStatusConfigs: (projectId: string): Promise<CaseStatusConfig[]> =>
        http.get(`/projects/${projectId}/case-status-configs`),

    getCaseModuleConfigs: (projectId: string): Promise<CaseModuleConfig[]> =>
        http.get(`/projects/${projectId}/case-module-configs`),
}

export const userApi = {
    list: (): Promise<any[]> => http.get('/users', { params: { limit: 1000 } }),
    me: (): Promise<any> => http.get('/users/me'),
    updatePassword: (data: any): Promise<any> => http.put('/users/me/password', data),
}

export const agentApi = {
    list: () => http.get('/agents'),
    get: (id: string) => http.get(`/agents/${id}`),
    register: (data: any) => http.post('/agents/register', data),
    heartbeat: (id: string) => http.post(`/agents/${id}/heartbeat`),
}

export const documentApi = {
    ...createCrudApi<any>('/documents'),
    upload: (
        file: File,
        projectId?: string,
        isAi: boolean = false,
        source: string = 'library',
        overwrite: boolean = false
    ) => {
        const formData = new FormData()
        formData.append('file', file)
        if (projectId) formData.append('project_id', projectId)
        formData.append('is_ai', String(isAi))
        formData.append('source', source)
        if (overwrite) formData.append('overwrite', 'true')
        return http.post('/documents/upload', formData, {
            headers: { 'Content-Type': undefined }
        })
    },
    ingest: (docId: string) => http.post(`/documents/${docId}/ingest`),
    download: (docId: string) => http.get(`/documents/${docId}/download`, { responseType: 'blob' }),
    preview: (docId: string) => http.get(`/documents/${docId}/preview`),
    batchDelete: (docIds: string[]) => http.post('/documents/batch-delete', docIds),
    // 修改/清空所属项目。projectId 传 undefined 表示清空归属
    updateProject: (docId: string, projectId: string | undefined) =>
        http.put(`/documents/${docId}`, { project_id: projectId ?? null }),
}

// 接口文档管理:与 documentApi(需求文档管理)完全独立,不共用后端表/路由
export const apiDocumentApi = {
    ...createCrudApi<any>('/api-documents'),
    list: (params?: any) => http.get('/api-documents', { params }),
    upload: (file: File, projectId?: string, docCategory?: string) => {
        const formData = new FormData()
        formData.append('file', file)
        if (projectId) formData.append('project_id', projectId)
        if (docCategory) formData.append('doc_category', docCategory)
        return http.post('/api-documents/upload', formData, {
            headers: { 'Content-Type': undefined }
        })
    },
    importOnline: (data: { source_type: string; source_url: string; name?: string; project_id?: string; doc_category?: string }) =>
        http.post('/api-documents/import-online', data),
    updateProject: (docId: string, projectId: string | undefined) =>
        http.put(`/api-documents/${docId}`, { project_id: projectId ?? null }),
    updateCategory: (docId: string, docCategory: string) =>
        http.put(`/api-documents/${docId}`, { doc_category: docCategory }),
    preview: (docId: string) => http.get(`/api-documents/${docId}/preview`),
    download: (docId: string) => http.get(`/api-documents/${docId}/download`, { responseType: 'blob' }),
    // 解析/AI兜底解析都是后台异步执行的(见后端注释),这两个接口只是"提交"、立即返回
    // status=parsing 的文档,不需要放宽超时了,真正的结果靠轮询 GET /api-documents 拿
    parse: (docId: string) => http.post(`/api-documents/${docId}/parse`),
    // 规则解析失败后的AI兜底解析,需用户在弹窗里选模型;promptContent是弹窗里(可能编辑过的)提示词文本,
    // 传了就走prompt_override(仅本次调用生效,不改模板本身),不传则用系统默认模板
    parseWithAi: (docId: string, modelId: string, promptContent?: string) =>
        http.post(`/api-documents/${docId}/parse-with-ai`, { model_id: modelId, prompt_override: promptContent }),
}

// 接口用例生成(与功能测试用例生成 aiApi 完全独立)
export const aiApiGenerateApi = {
    createTask: (data: any) => http.post('/ai-api-generate/tasks', data),
    listTasks: (params?: any) => http.get('/ai-api-generate/tasks', { params }),
    getTask: (taskId: string) => http.get(`/ai-api-generate/tasks/${taskId}`),
    interruptTask: (taskId: string) => http.post(`/ai-api-generate/tasks/${taskId}/interrupt`),
    deleteTask: (taskId: string) => http.delete(`/ai-api-generate/tasks/${taskId}`),
    updateCase: (caseId: string, data: any) => http.put(`/ai-api-generate/cases/${caseId}`, data),
    debugCase: (caseId: string, data: any) => http.post(`/ai-api-generate/cases/${caseId}/debug`, data),
    rejectCase: (caseId: string) => http.post(`/ai-api-generate/cases/${caseId}/reject`),
    // projectId 传具体项目ID就采纳到该项目;传 'none' 强制设为无项目;不传则沿用生成任务自身的项目
    // space='test' 时 projectId 生效;space='dev' 时 folderId 生效(项目强制为空)
    adoptCase: (caseId: string, urlPrefix?: string, projectId?: string, space?: string, folderId?: string) =>
        http.post(`/ai-api-generate/cases/${caseId}/adopt`, null, {
            params: {
                url_prefix: urlPrefix || undefined,
                project_id: projectId || undefined,
                space: space || undefined,
                folder_id: folderId || undefined,
            },
        }),
}

export const projectGenerationConfigApi = {
    get: (projectId: string) => http.get('/project-generation-config', { params: { project_id: projectId } }),
    // projectId 不传时,内容只拆进解析规则库(未分配),不落项目专属配置
    upsert: (projectId: string | undefined, data: any) =>
        http.put('/project-generation-config', data, { params: { project_id: projectId || undefined } }),
    // AI解析项目公共规范文档,预填表单(移植自api-test的extract_common_rules),结果不直接落库。
    // 异步:立即返回一条status='pending'的占位记录,真正的AI调用在后台做,不会再撞超时,
    // 前端拿到id后轮询 getExtractAttempt 直到状态变化
    extract: (data: { document_id?: string; raw_text?: string; model_id?: string }) =>
        http.post('/project-generation-config/extract', data),
    getExtractAttempt: (attemptId: string) =>
        http.get(`/project-generation-config/extract/${attemptId}`),
}

export const generationConfigRuleApi = {
    // 右侧规则列表:全局去重后的解析规则(错误码/请求头/响应壳/签名规则)
    list: (params: { rule_type?: string; project_id?: string; unassigned?: boolean; public?: boolean; limit?: number; offset?: number }) =>
        http.get('/generation-config-rules', { params }),
    // 列表页行内编辑:改规则归属(公共/未分配/具体项目),或修正AI解析错误的规则内容
    update: (ruleId: string, data: { content?: any; project_id?: string | null; is_public?: boolean }) =>
        http.patch(`/generation-config-rules/${ruleId}`, data),
    // 删除误判/脏数据规则
    remove: (ruleId: string) => http.delete(`/generation-config-rules/${ruleId}`),
}

export const aiApi = {
    // 建生成记录+丢后台任务,理论上很快返回,但文档多/DB慢时可能逼近全局30s超时,故单独放宽
    generate: (data: any): Promise<any> => http.post('/ai/generate', data, { timeout: 120000 }),
    listRecords: (projectId?: string): Promise<any[]> => http.get('/ai/generate/records', { params: { project_id: projectId } }),
    listRecordCases: (recordId: string): Promise<any[]> => http.get(`/ai/generate/records/${recordId}/cases`),
    updateGeneratedCase: (caseId: string, data: any): Promise<any> => http.put(`/ai/generate/cases/${caseId}`, data),
    controlTask: (recordId: string, action: string): Promise<any> => http.post(`/ai/generate/records/${recordId}/control`, null, { params: { action } }),
    acceptResults: (recordId: string, payload?: any): Promise<any> => http.post(`/ai/generate/records/${recordId}/accept`, payload),
    acceptAllResults: (recordId: string, payload?: any): Promise<any> => http.post(`/ai/generate/records/${recordId}/accept-all`, payload),
    review: (data: any): Promise<any> => http.post('/ai/review', data),
    downloadXMind: (recordId: string): Promise<Blob> => http.get(`/ai/generate/records/${recordId}/xmind`, { responseType: 'blob' }),

    // ======= 评审模块 =======
    submitReview: (formData: FormData): Promise<any> =>
        http.post('/ai/review/submit', formData, {
            headers: { 'Content-Type': 'multipart/form-data' },
        }),
    listReviewPrompts: (): Promise<any> => http.get('/ai/review/prompts'),
    listReviewRecords: (params?: any): Promise<any> => http.get('/ai/review/records', { params }),
    getReviewRecord: (id: string): Promise<any> => http.get(`/ai/review/records/${id}`),
    adoptRecord: (id: string): Promise<any> => http.put(`/ai/review/records/${id}/adopt`),
    rejectRecord: (id: string): Promise<any> => http.put(`/ai/review/records/${id}/reject`),
    reReview: (id: string): Promise<any> => http.post(`/ai/review/records/${id}/re-review`),
    listReviewModels: (): Promise<any[]> => http.get('/ai/review/models'),
    listAiCaseSets: (projectId?: string): Promise<any[]> =>
        http.get('/ai/review/ai-case-sets', { params: { project_id: projectId } }),
    listLibraryCaseSets: (projectId?: string): Promise<any[]> =>
        http.get('/ai/review/library-case-sets', { params: { project_id: projectId } }),
    cleanupStuckTasks: (): Promise<any> => http.post('/ai/generate/records/cleanup-stuck'),
}

export const uiTestApi = {
    listTasks: (params?: any): Promise<any[]> => http.get('/ai/ui-test/', { params }),
    getTask: (id: string): Promise<any> => http.get(`/ai/ui-test/${id}`),
    createTask: (data: any): Promise<any> => http.post('/ai/ui-test/', data),
}

export const moduleApi = {
    ...createCrudApi<any>('/api-assets/modules'),
    getTree: (params?: { project_id?: string; category?: string }): Promise<any[]> =>
        http.get('/api-assets/modules/tree', { params }),
}

export const uiElementApi = {
    // ========= 元素库 CRUD =========
    list: (params?: { module_id?: string }): Promise<any[]> =>
        http.get('/ui-elements/', { params }),
    get: (id: string): Promise<any> => http.get(`/ui-elements/${id}`),
    create: (data: any): Promise<any> => http.post('/ui-elements/', data),
    update: (id: string, data: any): Promise<any> => http.put(`/ui-elements/${id}`, data),
    delete: (id: string): Promise<void> => http.delete(`/ui-elements/${id}`),
    // ========= 定位器管理 =========
    addLocator: (elementId: string, data: any): Promise<any> => http.post(`/ui-elements/${elementId}/locators`, data),
    deleteLocator: (locatorId: string): Promise<void> => http.delete(`/ui-elements/locators/${locatorId}`),
}

export const uiScenarioApi = {
    // UI 场景复用接口测试的场景 API，实际路径 /test-scenarios
    list: (params?: any): Promise<any[]> =>
        http.get('/test-scenarios', { params }),
    get: (id: string): Promise<any> => http.get(`/test-scenarios/${id}`),
    create: (data: any): Promise<any> => http.post('/test-scenarios', data),
    update: (id: string, data: any): Promise<any> => http.put(`/test-scenarios/${id}`, data),
    delete: (id: string): Promise<void> => http.delete(`/test-scenarios/${id}`),
    copy: (id: string): Promise<any> => http.post(`/test-scenarios/${id}/copy`),
    // 步骤管理
    getSteps: (scenarioId: string): Promise<any[]> => http.get('/test-steps', { params: { scenario_id: scenarioId } }),
    createStep: (data: any): Promise<any> => http.post('/test-steps', data),
    updateStep: (id: string, data: any): Promise<any> => http.put(`/test-steps/${id}`, data),
    deleteStep: (id: string): Promise<void> => http.delete(`/test-steps/${id}`),
    // 执行
    execute: (scenarioId: string, params?: any): Promise<any> =>
        http.post('/executions/execute', { scenario_id: scenarioId, ...params }),
    generateSteps: (data: { description: string; target_url?: string; model_id?: string; prompt_id?: string }): Promise<any> =>
        http.post('/ui-automation/generate-steps', data, { timeout: 120000 }),
    // 手动打开一个调试页面（不是场景步骤，不落库）——路径不在 /test-scenarios 下，
    // 是 ui_automation 模块自己的路由，见 backend/app/modules/ui_automation/api.py
    openDebugPage: (scenarioId: string, targetUrl: string, agentId?: string): Promise<any> =>
        http.post(`/ui-automation/scenarios/${scenarioId}/debug-page`, { target_url: targetUrl, agent_id: agentId }, { timeout: 35000 }),
    executeSingleStep: (scenarioId: string, stepId: string): Promise<any> =>
        http.post(`/test-scenarios/${scenarioId}/steps/${stepId}/execute`),
    saveStorageState: (scenarioId: string): Promise<any> =>
        http.post(`/test-scenarios/${scenarioId}/save-storage-state`),
    stopExecution: (scenarioId: string): Promise<any> =>
        http.post(`/executions/stop-scenario/${scenarioId}`),
}

// UI 自动化 Agent（Worker）管理/监控——在线数据来自 Redis(实时)，历史数据来自 DB(含离线)，
// 见 backend/app/modules/ui_automation/api.py::list_agents / list_agent_history
export const uiAgentApi = {
    listOnline: (): Promise<any[]> => http.get('/ui-automation/agents'),
    listHistory: (params?: { page?: number; page_size?: number }): Promise<any[]> =>
        http.get('/ui-automation/agents/history', { params }),
    // instanceId 是 ui_agent_instances 表的主键 id（历史记录接口返回的 id 字段），
    // 不是 agent_id——name/host 这些字段都是心跳自动同步的，唯一能编辑的就是 alias
    updateAlias: (instanceId: string, alias: string | null): Promise<any> =>
        http.put(`/ui-automation/agents/${instanceId}`, { alias }),
    delete: (instanceId: string): Promise<void> => http.delete(`/ui-automation/agents/${instanceId}`),
}

// 移动端物理设备注册表（审计缺口补充：之前设备连接信息只能写死在 Worker .env 里，
// 没有统一管理入口），见 backend/app/modules/ui_automation/api.py 的设备 CRUD 路由
export const uiDeviceApi = {
    list: (): Promise<any[]> => http.get('/ui-automation/devices'),
    create: (data: any): Promise<any> => http.post('/ui-automation/devices', data),
    update: (id: string, data: any): Promise<any> => http.put(`/ui-automation/devices/${id}`, data),
    delete: (id: string): Promise<void> => http.delete(`/ui-automation/devices/${id}`),
}

// 模型名 -> Midscene MIDSCENE_MODEL_FAMILY 匹配规则，"自动化用例管理"页面自行维护，
// 新增/替换模型不需要改代码，见 backend/app/modules/ui_automation/models.py::UIModelFamilyRule
export const uiModelFamilyRuleApi = {
    list: (): Promise<any[]> => http.get('/ui-automation/model-family-rules'),
    create: (data: { keyword: string; model_family: string; order_index?: number }): Promise<any> =>
        http.post('/ui-automation/model-family-rules', data),
    update: (id: string, data: { keyword: string; model_family: string; order_index?: number }): Promise<any> =>
        http.put(`/ui-automation/model-family-rules/${id}`, data),
    delete: (id: string): Promise<void> => http.delete(`/ui-automation/model-family-rules/${id}`),
}

export const authApi = {
    login: (username: string, password: string) => {
        const params = new URLSearchParams()
        params.append('username', username)
        params.append('password', password)
        return http.post('/auth/login', params, {
            headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
            skipAuthRedirect: true,  // 登录失败由调用方自行处理，不走全局 401 跳转
        } as any)
    },

    register: (data: any) =>
        http.post('/auth/register', data),

    refresh: (refreshToken: string) =>
        http.post('/auth/refresh', { refresh_token: refreshToken }, { skipAuthRedirect: true } as any),

    logout: (refreshToken?: string | null, accessToken?: string | null) =>
        http.post(
            '/auth/logout',
            refreshToken ? { refresh_token: refreshToken } : {},
            {
                headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : undefined,
                skipAuthRedirect: true,
                skipErrorMessage: true,
            } as any
        ),

    me: (): Promise<User> =>
        http.get('/users/me'),
}

export const sysAdminApi = {
    // Users
    getUsers: (): Promise<User[]> => http.get('/sys/users'),
    createUser: (data: any): Promise<User> => http.post('/sys/users', data),
    updateUser: (id: string, data: any): Promise<User> => http.put(`/sys/users/${id}`, data),
    deleteUser: (id: string): Promise<void> => http.delete(`/sys/users/${id}`),

    // Groups
    getGroups: (): Promise<Group[]> => http.get('/sys/groups'),
    createGroup: (data: any): Promise<Group> => http.post('/sys/groups', data),
    updateGroup: (id: string, data: any): Promise<Group> => http.put(`/sys/groups/${id}`, data),
    deleteGroup: (id: string): Promise<void> => http.delete(`/sys/groups/${id}`),
    initGroups: (): Promise<Group[]> => http.post('/sys/groups/init'),

    // Permissions
    getPermissions: (): Promise<Permission[]> => http.get('/sys/permissions'),

    // Import
    downloadImportTemplate: (): Promise<Blob> =>
        http.get('/sys/users/import-template', { responseType: 'blob' }),

    importUsers: (file: File): Promise<any> => {
        const formData = new FormData()
        formData.append('file', file)
        return http.post('/sys/users/import', formData, {
            headers: { 'Content-Type': 'multipart/form-data' }
        })
    },
}

export const settingsApi = {
    listAiModels: (): Promise<any[]> => http.get('/settings_api/ai-models'),
    createAiModel: (data: any): Promise<any> => http.post('/settings_api/ai-models', data),
    updateAiModel: (id: string, data: any): Promise<any> => http.put(`/settings_api/ai-models/${id}`, data),
    deleteAiModel: (id: string): Promise<void> => http.delete(`/settings_api/ai-models/${id}`),
    testAiModel: (id: string): Promise<any> => http.post(`/settings_api/ai-models/${id}/test`),
    setDefaultGenerate: (id: string): Promise<any> => http.put(`/settings_api/ai-models/${id}/set-default-generate`),
    setDefaultReview: (id: string): Promise<any> => http.put(`/settings_api/ai-models/${id}/set-default-review`),
    setDefaultUIMode: (id: string): Promise<any> => http.put(`/settings_api/ai-models/${id}/set-default-ui`),
    setDefaultGlobal: (id: string): Promise<any> => http.put(`/settings_api/ai-models/${id}/set-default-global`),
    listPrompts: (): Promise<any[]> => http.get('/settings_api/prompts'),
    createPrompt: (data: any): Promise<any> => http.post('/settings_api/prompts', data),
    updatePrompt: (id: string, data: any): Promise<any> => http.put(`/settings_api/prompts/${id}`, data),
    deletePrompt: (id: string): Promise<void> => http.delete('/settings_api/prompts' + `/${id}`),
    setDefaultPrompt: (id: string): Promise<any> => http.post(`/settings_api/prompts/${id}/set-default`),
    listNotifications: (): Promise<any[]> => http.get('/settings_api/notifications'),
    createNotification: (data: any): Promise<any> => http.post('/settings_api/notifications', data),
    updateNotification: (id: string, data: any): Promise<any> => http.put(`/settings_api/notifications/${id}`, data),
    deleteNotification: (id: string): Promise<void> => http.delete(`/settings_api/notifications/${id}`),
    testNotification: (id: string): Promise<any> => http.post(`/settings_api/notifications/${id}/test`),
}

export default http
