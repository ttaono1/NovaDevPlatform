/**
 * 接口测试模块统一 API
 *
 * 集中管理场景、步骤、计划、定时任务、执行记录相关 API
 */

import http from '@/api/index'

// ============== 场景 (Scenario) ==============

export const scenarioApi = {
    list: (params?: any) => http.get('/test-scenarios', { params }),
    get: (id: string) => http.get(`/test-scenarios/${id}`),
    create: (data: any) => http.post('/test-scenarios', data),
    update: (id: string, data: any) => http.put(`/test-scenarios/${id}`, data),
    delete: (id: string) => http.delete(`/test-scenarios/${id}`),
    copy: (id: string, data?: { target_space?: string; name?: string }) =>
        http.post(`/test-scenarios/${id}/copy`, data || {}),
    mergeToBaseline: (id: string) => http.post(`/test-scenarios/${id}/merge-to-baseline`),
    execute: (id: string, environment_id?: string, variables?: any, refresh_token?: boolean) =>
        http.post(`/executions/execute`, { scenario_id: id, environment_id, variables: variables || {}, refresh_token: !!refresh_token }),
}

// ============== AI 快速新建场景 ==============
// 自然语言意图 -> 接口编排方案,可能需要多轮追问(见 backend ai_scenario_generate.py)
export const aiScenarioGenerateApi = {
    // 全局默认 axios 超时是 30s,LLM 生成一条编排方案(尤其项目接口目录较大时)经常超过这个时间,
    // 跟现有 aiGenerationApi.generate 一样单独放宽到 120s,不然请求还在跑就被前端提前判失败。
    generate: (payload: {
        project_id?: string
        space?: string
        description: string
        conversation: { role: string; content: string }[]
        model_id?: string
        prompt_id?: string
    }) => http.post('/ai/generate-scenario', payload, { timeout: 120000 }),
}

// ============== 步骤 (Step) ==============

export const stepApi = {
    list: (scenarioId: string) => http.get('/test-steps/', { params: { scenario_id: scenarioId } }),
    get: (id: string) => http.get(`/test-steps/${id}`),
    create: (data: any) => http.post('/test-steps/', data),
    update: (id: string, data: any) => http.put(`/test-steps/${id}`, data),
    delete: (id: string) => http.delete(`/test-steps/${id}`),
    reorder: (scenarioId: string, stepIds: string[]) =>
        http.post(`/test-steps/reorder`, { scenario_id: scenarioId, step_ids: stepIds }),
}

// ============== 计划 (Plan) ==============

export const planApi = {
    list: (params?: any) => http.get('/test-plans', { params }),
    get: (id: string) => http.get(`/test-plans/${id}`),
    create: (data: any) => http.post('/test-plans', data),
    update: (id: string, data: any) => http.put(`/test-plans/${id}`, data),
    delete: (id: string) => http.delete(`/test-plans/${id}`),
    copy: (id: string, data?: { target_space?: string; name?: string }) =>
        http.post(`/test-plans/${id}/copy`, data || {}),
    mergeToBaseline: (id: string) => http.post(`/test-plans/${id}/merge-to-baseline`),
    execute: (planId: string, environment_id?: string, variables?: any, refresh_token?: boolean) =>
        http.post(`/executions/plan/${planId}/execute`, { environment_id, variables: variables || {}, refresh_token: !!refresh_token }),
}

// ============== 计划项 (PlanItem) ==============

export const planItemApi = {
    list: (planId: string) => http.get(`/test-plans/${planId}/items`),
    create: (planId: string, data: any) => http.post(`/test-plans/${planId}/items`, data),
    delete: (planId: string, itemId: string) => http.delete(`/test-plans/${planId}/items/${itemId}`),
    reorder: (planId: string, itemIds: string[]) =>
        http.post(`/test-plans/${planId}/items/reorder`, { item_ids: itemIds }),
}

// ============== 定时任务 (ScheduledTask) ==============

export const scheduleApi = {
    list: (params?: any) => http.get('/scheduled-tasks', { params }),
    get: (id: string) => http.get(`/scheduled-tasks/${id}`),
    create: (data: any) => http.post('/scheduled-tasks', data),
    update: (id: string, data: any) => http.put(`/scheduled-tasks/${id}`, data),
    delete: (id: string) => http.delete(`/scheduled-tasks/${id}`),
    toggle: (id: string) => http.post(`/scheduled-tasks/${id}/toggle`),
    trigger: (id: string) => http.post(`/scheduled-tasks/${id}/trigger`),
}

// ============== 执行记录 4 级下钻 ==============

export const executionDrillApi = {
    /** 执行记录列表 */
    list: (params?: any) => http.get('/executions/list', { params }),
    /** 单条执行记录详情(含 report_data,测试报告用) */
    get: (executionId: string) => http.get(`/executions/${executionId}`),
    /** 测试报告:域名/时间/总体统计/百分位数/DDT数据表/压测TPS-RT-并发数趋势 */
    getReport: (executionId: string) => http.get(`/executions/${executionId}/report`),
    /** 场景执行列表 */
    getScenarios: (executionId: string) =>
        http.get(`/executions/${executionId}/scenarios`),
    /** 迭代执行列表 */
    getIterations: (executionId: string, scenarioExecId: string) =>
        http.get(`/executions/${executionId}/scenarios/${scenarioExecId}/iterations`),
    /** 步骤执行列表 */
    getSteps: (executionId: string, iterationExecId: string) =>
        http.get(`/executions/${executionId}/iterations/${iterationExecId}/steps`),
    /** 结果详情"调试"入口:失败步骤当前配置 + 执行时真实变量快照,供内嵌调试抽屉预填 */
    getStepDebugContext: (executionId: string, stepId: string, stepExecutionId?: string) =>
        http.get(`/executions/${executionId}/steps/${stepId}/debug-context`, {
            params: stepExecutionId ? { step_execution_id: stepExecutionId } : undefined,
        }),
    /** P2: 人工调试通过后修正步骤执行结果并级联重算报告 */
    manualFixStep: (executionId: string, stepId: string, data: {
        step_execution_id?: string
        status?: string
        duration_ms?: number
        request_data?: Record<string, any> | null
        response_data?: Record<string, any> | null
        extracted_vars?: Record<string, any> | null
        assertions_result?: any[] | null
        error_message?: string | null
    }) => http.post(`/executions/${executionId}/steps/${stepId}/manual-fix`, data),
    /** P2: 还原人工修改过的步骤为原始失败快照并重算报告 */
    revertStepFix: (executionId: string, stepId: string, stepExecutionId?: string) =>
        http.post(`/executions/${executionId}/steps/${stepId}/revert-fix`, {
            step_execution_id: stepExecutionId,
        }),
    /** P3: 将调试后的配置同步到场景步骤(scenario)和/或接口资产(asset) */
    syncStepConfig: (executionId: string, stepId: string, data: {
        targets: ('scenario' | 'asset')[]
        step_execution_id?: string
        asset_id?: string
        step_config?: Record<string, any>
        config?: Record<string, any>
        headers?: Record<string, any>
        params?: Record<string, any>
        body?: any
        body_type?: string
        assertions?: any[]
        extractors?: any[]
        pre_script?: string
        post_script?: string
    }) => http.post(`/executions/${executionId}/steps/${stepId}/sync`, data),
    /** 从执行失败记录一键创建关联缺陷（走后端 work_items.facade） */
    createDefect: (executionId: string, data: {
        project_id: string
        title?: string
        description?: string
        severity?: string
    }) => http.post(`/executions/${executionId}/create-defect`, data),
}

// ============== AI 分析报告(异步生成HTML报告 + 免登录脱敏分享) ==============

export const aiReportApi = {
    /** 触发生成(异步后台任务,立即返回pending,前端轮询getStatus) */
    generate: (executionId: string, data: { model_id: string; prompt_content: string }) =>
        http.post(`/executions/${executionId}/ai-report`, data),
    /** 轮询生成状态 */
    getStatus: (executionId: string) => http.get(`/executions/${executionId}/ai-report`),
    /** 下载报告文件(要走认证,不能直接 window.open——那样不带 JWT 会 401) */
    download: (executionId: string): Promise<Blob> =>
        http.get(`/executions/${executionId}/ai-report/download`, { responseType: 'blob' }),
    /** 生成/获取分享链接 */
    share: (executionId: string) => http.post(`/executions/${executionId}/ai-report/share`),
    /** 撤销分享 */
    unshare: (executionId: string) => http.post(`/executions/${executionId}/ai-report/unshare`),
    /** 读取报告 HTML 原稿(含是否已分享、是否可还原为 AI 原稿) */
    getContent: (executionId: string) => http.get(`/executions/${executionId}/ai-report/content`),
    /** 保存人工编辑后的报告 HTML */
    saveContent: (executionId: string, data: { html: string }) =>
        http.put(`/executions/${executionId}/ai-report/content`, data),
    /** 还原为 AI 最初生成的原稿(覆盖当前编辑内容) */
    restore: (executionId: string) => http.post(`/executions/${executionId}/ai-report/restore`),
}

// ============== 执行自愈 (Self-Healing) ==============

export const selfHealingApi = {
    /** 查看本次执行的自愈尝试记录,含被拒绝/回滚的 */
    listAttempts: (executionId: string) => http.get(`/executions/${executionId}/self-healing/attempts`),
    /** 批量/单独诊断入口:不传step_ids则对本次执行所有失败步骤联合诊断 */
    diagnose: (executionId: string, data: { model_id: string; scenario_id?: string; step_ids?: string[]; prompt_content?: string }) =>
        http.post(`/executions/${executionId}/self-healing/diagnose`, data),
    /** 诊断详情:当前(旧)配置 + AI建议,渲染成可编辑表单 */
    getDiff: (attemptId: string) => http.get(`/executions/self-healing/attempts/${attemptId}/diff`),
    /** 内嵌调试试跑/沙盒验证:草稿(可含step_config/assertions/extractors)随时可验证,不写库 */
    verify: (attemptId: string, data: { step_overrides: Record<string, any> }) =>
        http.post(`/executions/self-healing/attempts/${attemptId}/verify`, data),
    /** 人工确认合并 */
    approve: (attemptId: string, data: { step_overrides?: Record<string, any>; new_steps?: any[]; deleted_step_ids?: string[]; change_summary?: string }) =>
        http.post(`/executions/self-healing/attempts/${attemptId}/approve`, data),
    /** 人工拒绝 */
    reject: (attemptId: string) => http.post(`/executions/self-healing/attempts/${attemptId}/reject`),
    /** 显式同步到资产库,独立确认动作 */
    syncToAsset: (attemptId: string, data: { asset_updates: Record<string, any> }) =>
        http.post(`/executions/self-healing/attempts/${attemptId}/sync-to-asset`, data),
    /** 局部重跑验证,不影响原始执行记录 */
    revalidate: (attemptId: string) => http.post(`/executions/self-healing/attempts/${attemptId}/revalidate`),
}

// ============== 接口测试文件(multipart/form-data 文件上传型接口调试用) ==============

export const testFileApi = {
    /** 上传后拿到的 id 供 body_type='multipart' 的步骤配置(body_files)引用 */
    upload: (file: File, projectId?: string) => {
        const fd = new FormData()
        fd.append('file', file)
        if (projectId) fd.append('project_id', projectId)
        return http.post('/test-files', fd, { headers: { 'Content-Type': 'multipart/form-data' } })
    },
    list: (projectId?: string) => http.get('/test-files', { params: { project_id: projectId } }),
    delete: (id: string) => http.delete(`/test-files/${id}`),
}

// ============== 接口资产 (ApiAsset) — 统一迁移到 http ==============

export const apiAssetApi = {
    getModuleTree: (projectId?: string) =>
        http.get('/api-assets/modules/tree', { params: { project_id: projectId } }),
    /** 按项目/按模块分别统计接口资产数量,侧边栏每一行展示用 */
    getCounts: (space?: string) => http.get<{ total: number; by_project: Record<string, number>; by_module: Record<string, number>; by_service: Record<string, number> }>('/api-assets/assets/counts', { params: { space } }),
    /** 聚合现有接口资产已用过的标签(去重+按使用频率降序),用于标签下拉的预设候选 */
    getTags: (space?: string) => http.get<{ name: string; count: number }[]>('/api-assets/assets/tags', { params: { space } }),
    /** 聚合当前空间下接口资产关联的需求清单(支持全空间及按服务/按项目视图按需求筛选) */
    getRequirements: (space?: string, includeArchived = false) =>
        http.get<{ id: string; title: string; count: number; changed_count: number; archived: boolean; source: string }[]>(
            '/api-assets/assets/requirements',
            { params: { space, include_archived: includeArchived } }
        ),
    createModule: (data: any) => http.post('/api-assets/modules', data),
    updateModule: (id: string, data: any) => http.put(`/api-assets/modules/${id}`, data),
    deleteModule: (id: string) => http.delete(`/api-assets/modules/${id}`),
    getServiceTree: () => http.get('/api-assets/services/tree'),
    createService: (data: any) => http.post('/api-assets/services', data),
    updateService: (id: string, data: any) => http.put(`/api-assets/services/${id}`, data),
    deleteService: (id: string) => http.delete(`/api-assets/services/${id}`),
    // === 个人文件夹(开发空间) ===
    getPersonalFolderTree: (scope: 'my' | 'others') =>
        http.get('/api-assets/personal-folders/tree', { params: { scope } }),
    createPersonalFolder: (data: any) => http.post('/api-assets/personal-folders', data),
    updatePersonalFolder: (id: string, data: any) => http.put(`/api-assets/personal-folders/${id}`, data),
    movePersonalFolder: (id: string, data: any) => http.post(`/api-assets/personal-folders/${id}/move`, data),
    moveAssetInFolder: (id: string, data: any) => http.post(`/api-assets/assets/${id}/move-in-folder`, data),
    deletePersonalFolder: (id: string) => http.delete(`/api-assets/personal-folders/${id}`),
    copyAssetsAcrossSpace: (data: any) => http.post('/api-assets/assets/copy-space', data),
    mergeToBaseline: (data: any, dryRun?: boolean) =>
        http.post('/api-assets/assets/merge-to-baseline', data, { params: { dry_run: dryRun ?? false } }),

    listAssets: (params?: any) => http.get('/api-assets/assets', { params }),
    getAsset: (id: string) => http.get(`/api-assets/assets/${id}`),
    getAssetUsage: (id: string) => http.get<any[]>(`/api-assets/assets/${id}/usage`),
    syncAssetSteps: (id: string, stepIds: string[], options: any) => http.post<any>(`/api-assets/assets/${id}/sync`, { step_ids: stepIds, options }),
    createAsset: (data: any) => http.post('/api-assets/assets', data),
    copy: (id: string, projectId?: string | null) =>
        http.post(`/api-assets/assets/${id}/copy`, null, { params: projectId ? { project_id: projectId } : undefined }),
    move: (id: string, data: any) => http.post(`/api-assets/assets/${id}/move`, data),
    updateAsset: (id: string, data: any) => http.put(`/api-assets/assets/${id}`, data),
    deleteAsset: (id: string) => http.delete(`/api-assets/assets/${id}`),
    batchDelete: (assetIds: string[]) => http.post('/api-assets/assets/batch-delete', { asset_ids: assetIds }),
    batchInjectScript: (data: any) => http.post('/api-assets/assets/batch-inject-script', data),
    /** 导出勾选的接口资产为 JSON 文件(后端返回附件流 blob) */
    exportAssets: (assetIds: string[]) =>
        http.post('/api-assets/assets/export', { asset_ids: assetIds }, { responseType: 'blob' }),
    /** 导入接口资产 JSON 文件,按所选维度(project_id/module_id/service_id 三选一)归类,space 决定落入哪个空间 */
    importAssets: (file: File, target: { project_id?: string; module_id?: string; service_id?: string; space?: string }) => {
        const fd = new FormData()
        fd.append('file', file)
        if (target.project_id) fd.append('project_id', target.project_id)
        if (target.module_id) fd.append('module_id', target.module_id)
        if (target.service_id) fd.append('service_id', target.service_id)
        if (target.space) fd.append('space', target.space)
        // 全局 http 默认 Content-Type: application/json,FormData 必须显式覆盖(见 environmentApi.uploadCert)
        return http.post('/api-assets/assets/import', fd, {
            headers: { 'Content-Type': 'multipart/form-data' },
        })
    },
    /** 导入 apifox 导出文件到开发空间我的文件夹(生成文件夹结构 + 接口数据) */
    importApifox: (file: File, folderId?: string, baseUrl?: string) => {
        const fd = new FormData()
        fd.append('file', file)
        if (folderId) fd.append('folder_id', folderId)
        if (baseUrl) fd.append('base_url', baseUrl)
        return http.post('/api-assets/assets/import-apifox', fd, {
            headers: { 'Content-Type': 'multipart/form-data' },
        })
    },
    /** 回写接口资产最近一次调试结果(debug_status / error + 完整结果快照 result),时间由后端填充 */
    saveDebugResult: (id: string, data: { status: string; error?: string | null; result?: Record<string, any> | null }) =>
        http.post(`/api-assets/assets/${id}/debug-result`, data),
    /** 调试结果历史列表(时间倒序,仅摘要,不含大 body) */
    getDebugResults: (id: string) => http.get(`/api-assets/assets/${id}/debug-results`),
    /** 单条调试结果详情(含完整 result 快照) */
    getDebugResult: (id: string, resultId: string) => http.get(`/api-assets/assets/${id}/debug-results/${resultId}`),
}

// ============== 环境 (Environment) ==============

export const environmentApi = {
    list: (params?: any) => http.get('/environments/', { params }),
    get: (id: string) => http.get(`/environments/${id}`),
    create: (data: any) => http.post('/environments/', data),
    update: (id: string, data: any) => http.put(`/environments/${id}`, data),
    delete: (id: string) => http.delete(`/environments/${id}`),
    copyEnvironment: (id: string, data?: { target_space?: string; name?: string; merge_into_env_id?: string }) =>
        http.post(`/environments/${id}/copy`, data || {}),
    copyVariables: (id: string, data: { keys: string[]; target_env_id: string; with_value?: boolean }) =>
        http.post(`/environments/${id}/variables/copy`, data),
    // authConfigOverride: 保存前先用当前表单值测试生成,不传则用该环境已保存的认证配置
    generateToken: (id: string, authConfigOverride?: any) =>
        http.post(`/environments/${id}/generate-token`, authConfigOverride ? { auth_config: authConfigOverride } : {}),
    // 证书变量:一个环境下可以配多个命名证书变量(variable_key),每个下面可以挂多个证书文件、设默认。
    // 给「专项测试」E2EE 用,证书内容是服务端公钥证书(X.509),非敏感信息。
    listCertVariables: (envId: string) => http.get(`/environments/${envId}/cert-variables`),
    uploadCert: (envId: string, key: string, file: File) => {
        const fd = new FormData()
        fd.append('file', file)
        // 全局 http 实例默认 Content-Type: application/json，FormData 请求必须显式覆盖，
        // 否则不会按 multipart 编码发出去，后端会报 "file: Field required"。
        return http.post(`/environments/${envId}/cert-variables/${key}/certs`, fd, {
            headers: { 'Content-Type': 'multipart/form-data' },
        })
    },
    setCertDefault: (envId: string, key: string, certId: string) =>
        http.post(`/environments/${envId}/cert-variables/${key}/certs/${certId}/default`),
    deleteCert: (envId: string, key: string, certId: string) =>
        http.delete(`/environments/${envId}/cert-variables/${key}/certs/${certId}`),
}

// ============== 预设脚本 (Preset Scripts) ==============

export interface ApiPresetScript {
    id: string
    name: string
    script_type: 'pre' | 'post'
    language: string
    description?: string | null
    content: string
    space: 'dev' | 'test'
    owner_id?: string | null
    owner_name?: string | null
    can_edit: boolean
    is_mine: boolean
    created_at: string
    updated_at: string
}

export const presetScriptApi = {
    list: (params: { space: 'dev' | 'test'; script_type?: 'pre' | 'post'; language?: string; for_inject?: boolean }): Promise<ApiPresetScript[]> =>
        http.get('/api-preset-scripts/', { params }),
    create: (data: { name: string; script_type: 'pre' | 'post'; language?: string; description?: string; content: string; space: 'dev' | 'test' }): Promise<ApiPresetScript> =>
        http.post('/api-preset-scripts/', data),
    update: (id: string, data: { name?: string; script_type?: 'pre' | 'post'; language?: string; description?: string; content?: string }): Promise<ApiPresetScript> =>
        http.put(`/api-preset-scripts/${id}`, data),
    delete: (id: string): Promise<void> =>
        http.delete(`/api-preset-scripts/${id}`),
    copy: (id: string, data: { target_space: 'dev' | 'test'; name?: string }): Promise<ApiPresetScript> =>
        http.post(`/api-preset-scripts/${id}/copy`, data),
}

// ============== 调试执行 ==============

export const debugApi = {
    execute: (data: any) => http.post('/executions/debugger/execute', data, { skipErrorMessage: true } as any),
    batchDebug: (data: { asset_ids: string[]; env_id?: string; space?: string; variables?: any }) =>
        http.post('/executions/debugger/batch', data, { skipErrorMessage: true } as any),
}
