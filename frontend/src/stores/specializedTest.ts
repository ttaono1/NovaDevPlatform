/**
 * 专项测试（SSE/ASR 压测）状态管理
 *
 * 用轮询 GET /specialized-testing/runs/{run_id} 获取进度/结果，不用 WebSocket。
 *
 * 最初这里是仿照 stores/execution.ts 做的 WebSocket 连接/自动重连，但后端是
 * gunicorn -w 4（4 个独立进程），POST /run 落在哪个 worker 就在哪个 worker 内存里
 * 跑压测，浏览器随后单独发起的 WebSocket 连接却可能被转发到另一个 worker——
 * 两边内存不共享，广播的进度/完成消息根本送不到，实测界面永远卡在 0/0。
 * 数据库是所有 worker 共享的，轮询天然没有这个问题，代码也更简单。
 *
 * SSE 面板和 ASR 面板各自独立运行、互不干扰，所以不用单例 store——
 * 用 scope 参数区分出两个独立的 store 实例（'sse' | 'asr'），
 * 每个面板组件调用 useSpecializedTestStore('sse'|'asr') 拿到自己专属的状态。
 */

import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { specializedTestApi } from '@/modules/specialized-testing/api/specializedTestApi'

export type SpecializedTestStatus = 'idle' | 'running' | 'success' | 'failed' | 'stopped'

const POLL_INTERVAL_MS = 1200

export const useSpecializedTestStore = (scope: 'sse' | 'asr') => defineStore(`specializedTest-${scope}`, () => {
    // ============== State ==============

    const runId = ref<string | null>(null)
    const status = ref<SpecializedTestStatus>('idle')
    const progress = ref<Record<string, any>>({})
    const result = ref<Record<string, any> | null>(null)
    const error = ref<string | null>(null)
    /** 已经调用过 /stop、正在等后端真正收敛（可能因为有请求还在飞，需要一段时间）。
     * 用来在按钮上给"已经点过了，别再点了"的反馈，避免用户看不到变化就反复点。 */
    const stopRequested = ref(false)

    let pollTimer: ReturnType<typeof setTimeout> | null = null

    // ============== Getters ==============

    const isRunning = computed(() => status.value === 'running')
    const isCompleted = computed(() =>
        ['success', 'failed', 'stopped'].includes(status.value)
    )

    // ============== Actions ==============

    function connect(id: string) {
        disconnect()

        runId.value = id
        status.value = 'running'
        progress.value = {}
        result.value = null
        error.value = null
        stopRequested.value = false

        _poll()
    }

    async function _poll() {
        if (!runId.value) return
        try {
            const run = await specializedTestApi.getRun(runId.value)
            if (run.status === 'running' || run.status === 'stop_requested') {
                if (run.status === 'stop_requested') stopRequested.value = true
                progress.value = run.report_summary?.progress || {}
                pollTimer = setTimeout(_poll, POLL_INTERVAL_MS)
                return
            }
            // 终态：success / failed / stopped
            status.value = run.status
            result.value = run.report_summary || {}
            stopRequested.value = false
        } catch (e: any) {
            error.value = e?.response?.data?.detail || e.message
            // 轮询失败（网络抖动等）不直接判死，重试几次
            pollTimer = setTimeout(_poll, POLL_INTERVAL_MS)
        }
    }

    /** 请求停止：标记本地 stopRequested（立即禁用按钮），再调后端 /stop。
     * 幂等——重复调用不会报错，也不会重复标记。 */
    async function requestStop(): Promise<{ ok: boolean; message?: string }> {
        if (!runId.value || stopRequested.value) return { ok: true }
        stopRequested.value = true
        try {
            await specializedTestApi.stop(runId.value)
            return { ok: true }
        } catch (e: any) {
            stopRequested.value = false
            return { ok: false, message: e?.response?.data?.detail || e.message }
        }
    }

    function disconnect() {
        if (pollTimer) {
            clearTimeout(pollTimer)
            pollTimer = null
        }
    }

    function reset() {
        disconnect()
        runId.value = null
        status.value = 'idle'
        progress.value = {}
        result.value = null
        error.value = null
        stopRequested.value = false
    }

    return {
        runId,
        status,
        progress,
        result,
        error,
        stopRequested,
        isRunning,
        isCompleted,
        connect,
        disconnect,
        reset,
        requestStop,
    }
})()
