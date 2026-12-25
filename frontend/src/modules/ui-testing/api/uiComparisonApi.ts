/**
 * Figma 设计稿采集 + UI 比对测试 API
 *
 * 挂在「UI 自动化测试」模块下的子功能。风格照抄 apiTestApi.ts。
 */
import http from '@/api/index'

// <img> 标签发不出 Authorization 请求头,图片类接口统一在 URL 上带 ?token= 兜底(后端 get_user_for_image 支持)
function withAuthToken(url: string): string {
    const token = localStorage.getItem('token')
    return token ? `${url}?token=${encodeURIComponent(token)}` : url
}

// ============== Figma 全局配置 ==============
export const figmaConfigApi = {
    get: () => http.get('/ui-comparison/figma-config'),
    set: (token: string) => http.put('/ui-comparison/figma-config', { token }),
    test: () => http.post('/ui-comparison/figma-config/test'),
}

// ============== Figma 设计稿来源 ==============
export const designSourceApi = {
    list: (project_id?: string) => http.get('/ui-comparison/ui-design-sources', { params: { project_id } }),
    get: (id: string) => http.get(`/ui-comparison/ui-design-sources/${id}`),
    create: (data: { name: string; figma_file_url: string; project_id?: string }) =>
        http.post('/ui-comparison/ui-design-sources', data),
    previewFrames: (id: string) => http.get(`/ui-comparison/ui-design-sources/${id}/frames`),
    sync: (id: string, figma_node_ids: string[]) =>
        http.post(`/ui-comparison/ui-design-sources/${id}/sync`, { figma_node_ids }),
    delete: (id: string) => http.delete(`/ui-comparison/ui-design-sources/${id}`),
}

// ============== 设计画板(Frame) ==============
export const designFrameApi = {
    list: (params?: { source_id?: string; only_latest?: boolean }) =>
        http.get('/ui-comparison/ui-design-frames', { params }),
    get: (id: string) => http.get(`/ui-comparison/ui-design-frames/${id}`),
    versions: (id: string) => http.get(`/ui-comparison/ui-design-frames/${id}/versions`),
    themeSiblings: (id: string) => http.get(`/ui-comparison/ui-design-frames/${id}/theme-siblings`),
    setTheme: (id: string, theme_group_key?: string, theme_label?: string) =>
        http.put(`/ui-comparison/ui-design-frames/${id}/theme`, { theme_group_key, theme_label }),
    referenceImageUrl: (id: string) => withAuthToken(`/api/v1/ui-comparison/ui-design-frames/${id}/reference-image`),
}

// ============== 容差规则模板 ==============
export const comparisonProfileApi = {
    list: (project_id?: string) => http.get('/ui-comparison/ui-comparison-profiles', { params: { project_id } }),
    create: (data: any) => http.post('/ui-comparison/ui-comparison-profiles', data),
    update: (id: string, data: any) => http.put(`/ui-comparison/ui-comparison-profiles/${id}`, data),
    delete: (id: string) => http.delete(`/ui-comparison/ui-comparison-profiles/${id}`),
}

// ============== 比对测试(保存复用) ==============
export const comparisonTestApi = {
    list: () => http.get('/ui-comparison/ui-comparison-tests'),
    get: (id: string) => http.get(`/ui-comparison/ui-comparison-tests/${id}`),
    create: (data: any) => http.post('/ui-comparison/ui-comparison-tests', data),
    update: (id: string, data: any) => http.put(`/ui-comparison/ui-comparison-tests/${id}`, data),
    delete: (id: string) => http.delete(`/ui-comparison/ui-comparison-tests/${id}`),
    run: (id: string) => http.post(`/ui-comparison/ui-comparison-tests/${id}/run`),
}

// ============== 一次性比对(工作台核心) ==============
export interface QuickRunParams {
    design_frame_id: string
    profile_id: string
    scale_mode?: 'auto' | 'manual'
    scale_value?: number
    design_region?: { x: number; y: number; width: number; height: number } | null
    actual_region?: { x: number; y: number; width: number; height: number } | null
    ui_scenario_id?: string
    name?: string
    file?: File
    compare_engine?: 'algorithm' | 'ai_direct'
    model_id?: string
    prompt_id?: string
}

export const comparisonApi = {
    quickRun: (params: QuickRunParams) => {
        const fd = new FormData()
        fd.append('design_frame_id', params.design_frame_id)
        fd.append('profile_id', params.profile_id)
        fd.append('scale_mode', params.scale_mode || 'auto')
        if (params.scale_value) fd.append('scale_value', String(params.scale_value))
        if (params.design_region) fd.append('design_region', JSON.stringify(params.design_region))
        if (params.actual_region) fd.append('actual_region', JSON.stringify(params.actual_region))
        if (params.ui_scenario_id) fd.append('ui_scenario_id', params.ui_scenario_id)
        if (params.name) fd.append('name', params.name)
        if (params.file) fd.append('file', params.file)
        if (params.compare_engine) fd.append('compare_engine', params.compare_engine)
        if (params.model_id) fd.append('model_id', params.model_id)
        if (params.prompt_id) fd.append('prompt_id', params.prompt_id)
        return http.post('/ui-comparison/ui-comparison/quick-run', fd, {
            headers: { 'Content-Type': 'multipart/form-data' },
        })
    },
    saveAsTest: (executionId: string, name: string, profile_id: string, description?: string) => {
        const fd = new FormData()
        fd.append('name', name)
        fd.append('profile_id', profile_id)
        if (description) fd.append('description', description)
        return http.post(`/ui-comparison/ui-comparison-executions/${executionId}/save-as-test`, fd, {
            headers: { 'Content-Type': 'multipart/form-data' },
        })
    },
}

// ============== 执行记录 ==============
export const comparisonExecutionApi = {
    list: (params?: { status?: string; test_id?: string }) =>
        http.get('/ui-comparison/ui-comparison-executions', { params }),
    get: (id: string) => http.get(`/ui-comparison/ui-comparison-executions/${id}`),
    points: (id: string, params?: { verdict?: string; is_estimated?: boolean }) =>
        http.get(`/ui-comparison/ui-comparison-executions/${id}/points`, { params }),
    overlayImageUrl: (id: string) => withAuthToken(`/api/v1/ui-comparison/ui-comparison-executions/${id}/overlay-image`),
    screenshotUrl: (id: string) => withAuthToken(`/api/v1/ui-comparison/ui-comparison-executions/${id}/screenshot`),
    // roi_crop: true 时只裁剪每个可疑元素周边的小图发给大模型（勾选自动复核用，省 token）；
    // 不传/false 时维持整图发送（手动按钮走这条，行为不变）。
    aiAnalyze: (id: string, model_id?: string, prompt_id?: string, roiCrop?: boolean) =>
        http.post(`/ui-comparison/ui-comparison-executions/${id}/ai-analyze`, { model_id, prompt_id, roi_crop: roiCrop }),
    applyAiCorrection: (id: string) =>
        http.post(`/ui-comparison/ui-comparison-executions/${id}/apply-ai-correction`),
}
