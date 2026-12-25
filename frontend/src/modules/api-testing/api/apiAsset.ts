import request from '@/api/index'

// ==========================================
// 接口模块 (ApiModule) 相关 API
// ==========================================

export function getModuleTree(projectId?: string) {
    return request({
        url: '/api-assets/modules/tree',
        method: 'get',
        params: { project_id: projectId }
    })
}

export function createModule(data: any) {
    return request({
        url: '/api-assets/modules',
        method: 'post',
        data
    })
}

export function updateModule(id: string, data: any) {
    return request({
        url: `/api-assets/modules/${id}`,
        method: 'put',
        data
    })
}

export function deleteModule(id: string) {
    return request({
        url: `/api-assets/modules/${id}`,
        method: 'delete'
    })
}

// ==========================================
// 接口服务 (ApiService) 相关 API
// ==========================================

export function getServiceTree() {
    return request({
        url: '/api-assets/services/tree',
        method: 'get'
    })
}

export function createService(data: any) {
    return request({
        url: '/api-assets/services',
        method: 'post',
        data
    })
}

export function updateService(id: string, data: any) {
    return request({
        url: `/api-assets/services/${id}`,
        method: 'put',
        data
    })
}

export function deleteService(id: string) {
    return request({
        url: `/api-assets/services/${id}`,
        method: 'delete'
    })
}

// ==========================================
// 接口资产 (ApiAsset) 相关 API
// ==========================================

export function getAssets(params: any) {
    return request({
        url: '/api-assets/assets',
        method: 'get',
        params
    })
}

export function getAssetDetail(id: string) {
    return request({
        url: `/api-assets/assets/${id}`,
        method: 'get'
    })
}

export function createAsset(data: any) {
    return request({
        url: '/api-assets/assets',
        method: 'post',
        data
    })
}

export function updateAsset(id: string, data: any) {
    return request({
        url: `/api-assets/assets/${id}`,
        method: 'put',
        data
    })
}

export function deleteAsset(id: string) {
    return request({
        url: `/api-assets/assets/${id}`,
        method: 'delete'
    })
}

// ==========================================
// 调试器相关 API
// ==========================================

export function debugExecute(data: any) {
    return request({
        url: '/executions/debugger/execute',
        method: 'post',
        data
    })
}
