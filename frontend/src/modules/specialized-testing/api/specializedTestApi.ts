/**
 * 专项测试模块 API（SSE 流式压测 / 离线 ASR 压测）
 */

import http from '@/api/index'

export const specializedTestApi = {
    // SSE 流式压测
    runSse: (data: any): Promise<{ run_id: string; status: string }> =>
        http.post('/specialized-testing/sse/run', data),

    // 离线 ASR 压测（multipart，mode=file 时 audio_file 必传，mode=url 时 audio_url 必传）
    runAsr: (formData: FormData): Promise<{ run_id: string; status: string }> =>
        http.post('/specialized-testing/asr/run', formData, {
            headers: { 'Content-Type': 'multipart/form-data' },
        }),

    // 断网 FunASR 场景：先把本地文件传 OSS 拿签名 URL，回填进 audioUrl 输入框（两步交互，独立于开始压测）
    uploadAsrOss: (formData: FormData): Promise<{ url: string }> =>
        http.post('/specialized-testing/asr/upload-oss', formData, {
            headers: { 'Content-Type': 'multipart/form-data' },
        }),

    stop: (runId: string): Promise<any> =>
        http.post(`/specialized-testing/${runId}/stop`),

    listRuns: (testType?: 'sse' | 'asr', limit = 20, offset = 0): Promise<any[]> =>
        http.get('/specialized-testing/runs', { params: { test_type: testType, limit, offset } }),

    getRun: (runId: string): Promise<any> =>
        http.get(`/specialized-testing/runs/${runId}`),

    // 获取接口 JSON 规范列表或单个内容
    listSpecs: (): Promise<Array<{ filename: string; name: string; stem: string; updated_at: string }>> =>
        http.get('/specialized-testing/specs'),

    getSpecContent: (filename: string): Promise<{ filename: string; content: string }> =>
        http.get('/specialized-testing/specs', { params: { filename } }),

    updateSpecContent: (filename: string, content: string): Promise<{ message: string; filename: string }> =>
        http.put('/specialized-testing/specs', { filename, content }),
}
