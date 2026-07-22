/**
 * 专项测试报告的文件名 / 分享链接构造，SSE/ASR 面板和历史记录页共用，
 * 保证下载文件名和分享链接的格式在这几个地方保持一致。
 */

const TYPE_NAMES: Record<string, string> = {
    sse: 'SSE流式压测',
    asr: 'ASR压测',
}

/** 下载文件名：专项测试_{类型}_{日期}_{记录id}.{ext}，末尾带上 id 方便跟历史记录对上。 */
export function buildReportFilename(run: { test_type: string; started_at?: string; created_at?: string; id: string }, ext: 'md' | 'html'): string {
    const typeName = TYPE_NAMES[run.test_type] || run.test_type
    const date = (run.started_at || run.created_at || '').slice(0, 10)
    return `专项测试_${typeName}_${date}_${run.id}.${ext}`
}

/** HTML 报告的公开链接（不需要登录，可以直接分享给同事/外部人打开）。 */
export function reportHtmlUrl(runId: string): string {
    return `${window.location.origin}/api/v1/specialized-testing/runs/${runId}/report.html`
}

/**
 * 复制文本到剪贴板，兼容非 HTTPS 环境。
 *
 * navigator.clipboard.writeText 只在"安全上下文"（HTTPS 或 localhost）下可用，
 * AI-TestOps 目前是纯 HTTP 部署（如 http://172.16.14.121:9096），直接调用会抛异常。
 * 这里优先走标准 API，不可用/失败时回退到隐藏 textarea + document.execCommand('copy')
 * 这个老办法（虽然已标记 deprecated，但目前各主流浏览器仍然支持，且不要求安全上下文）。
 */
export async function copyText(text: string): Promise<boolean> {
    if (window.isSecureContext && navigator.clipboard) {
        try {
            await navigator.clipboard.writeText(text)
            return true
        } catch {
            // 继续走下面的兼容方案
        }
    }
    try {
        const textarea = document.createElement('textarea')
        textarea.value = text
        textarea.style.position = 'fixed'
        textarea.style.top = '-9999px'
        textarea.style.opacity = '0'
        document.body.appendChild(textarea)
        textarea.focus()
        textarea.select()
        const ok = document.execCommand('copy')
        document.body.removeChild(textarea)
        return ok
    } catch {
        return false
    }
}
