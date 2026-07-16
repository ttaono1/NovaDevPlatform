/**
 * 执行状态管理
 * 
 * 管理 WebSocket 连接，接收后端推送的 Agent 状态和 Execution 实时日志
 */

import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import { ExecutionStatus } from '@/types'
import type { ExecutionLog, WsMessage } from '@/types'

export const useExecutionStore = defineStore('execution', () => {
    // ============== State ==============

    /** 当前执行 ID */
    const executionId = ref<string | null>(null)

    /** 执行状态 */
    const status = ref<ExecutionStatus>(ExecutionStatus.PENDING)

    /** 实时日志 */
    const logs = ref<ExecutionLog[]>([])

    /** WebSocket 连接状态 */
    const wsConnected = ref(false)

    /** 错误信息 */
    const error = ref<string | null>(null)

    /** 步骤执行结果 */
    const stepResults = ref<Record<string, any>>({})

    // WebSocket 实例
    let ws: WebSocket | null = null

    // 重连定时器
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null
    const MAX_RECONNECT_ATTEMPTS = 5
    let reconnectAttempts = 0

    // ============== Getters ==============

    /** 日志数量 */
    const logCount = computed(() => logs.value.length)

    /** 是否正在执行 */
    const isRunning = computed(() => status.value === ExecutionStatus.RUNNING)

    /** 是否已完成 */
    const isCompleted = computed(() =>
        [
            ExecutionStatus.PASSED,
            ExecutionStatus.FAILED,
            ExecutionStatus.CANCELLED,
            ExecutionStatus.ERROR,
        ].includes(status.value)
    )

    /** 格式化日志（用于显示） */
    const formattedLogs = computed(() =>
        logs.value.map(log => {
            const time = new Date(log.timestamp).toLocaleTimeString()
            const prefix = `[${time}] [${log.level.toUpperCase()}]`
            const step = log.step_name ? ` [${log.step_name}]` : ''
            return `${prefix}${step} ${log.message}`
        })
    )

    // ============== Actions ==============

    /**
     * 连接 WebSocket
     */
    function connect(execId: string) {
        // 断开之前的连接
        if (ws) {
            disconnect()
        }

        executionId.value = execId
        status.value = ExecutionStatus.PENDING
        logs.value = []
        stepResults.value = {}
        error.value = null
        reconnectAttempts = 0

        _createConnection()
    }

    /**
     * 创建 WebSocket 连接
     */
    function _createConnection() {
        if (!executionId.value) return

        const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
        const wsUrl = `${protocol}//${window.location.host}/ws/execution/${executionId.value}`

        console.log('[ExecutionStore] Connecting to:', wsUrl)

        try {
            ws = new WebSocket(wsUrl)

            ws.onopen = () => {
                console.log('[ExecutionStore] WebSocket connected')
                wsConnected.value = true
                error.value = null
                reconnectAttempts = 0

                // 添加连接成功日志
                _addLog('info', 'WebSocket 连接成功，开始接收执行日志...')
            }

            ws.onmessage = (event) => {
                try {
                    const message: WsMessage = JSON.parse(event.data)
                    _handleMessage(message)
                } catch (e) {
                    console.error('[ExecutionStore] Parse message error:', e)
                }
            }

            ws.onerror = (event) => {
                console.error('[ExecutionStore] WebSocket error:', event)
                error.value = 'WebSocket 连接错误'
            }

            ws.onclose = (event) => {
                console.log('[ExecutionStore] WebSocket closed:', event.code, event.reason)
                wsConnected.value = false

                // 非正常关闭且执行未完成，尝试重连
                if (!isCompleted.value && reconnectAttempts < MAX_RECONNECT_ATTEMPTS) {
                    reconnectAttempts++
                    _addLog('warn', `连接断开，${3}秒后尝试重连 (${reconnectAttempts}/${MAX_RECONNECT_ATTEMPTS})...`)

                    reconnectTimer = setTimeout(() => {
                        _createConnection()
                    }, 3000)
                }
            }
        } catch (e: any) {
            console.error('[ExecutionStore] Create WebSocket error:', e)
            error.value = e.message
        }
    }

    /**
     * 处理 WebSocket 消息
     */
    function _handleMessage(message: WsMessage) {
        switch (message.type) {
            case 'log':
                logs.value.push({
                    timestamp: message.timestamp,
                    level: message.data.level || 'info',
                    message: message.data.message,
                    step_id: message.data.step_id,
                    step_name: message.data.step_name,
                })
                break

            case 'status':
                status.value = message.data.status
                _addLog('info', `执行状态变更: ${message.data.status}`)
                break

            case 'step_result':
                const stepId = message.data.step_id
                stepResults.value[stepId] = message.data
                _addLog(
                    message.data.status === ExecutionStatus.PASSED ? 'info' : 'error',
                    `步骤 [${message.data.step_name}] 执行${message.data.status === ExecutionStatus.PASSED ? '成功' : '失败'} (${message.data.duration_ms}ms)`
                )
                break

            case 'complete':
                status.value = message.data.status
                _addLog('info', `执行完成: ${message.data.status}`)
                break

            default:
                console.log('[ExecutionStore] Unknown message type:', message.type)
        }
    }

    /**
     * 添加本地日志
     */
    function _addLog(level: 'info' | 'warn' | 'error' | 'debug', message: string) {
        logs.value.push({
            timestamp: new Date().toISOString(),
            level,
            message,
        })
    }

    /**
     * 断开 WebSocket 连接
     */
    function disconnect() {
        if (reconnectTimer) {
            clearTimeout(reconnectTimer)
            reconnectTimer = null
        }

        if (ws) {
            ws.close()
            ws = null
        }

        wsConnected.value = false
        console.log('[ExecutionStore] Disconnected')
    }

    /**
     * 清空日志
     */
    function clearLogs() {
        logs.value = []
        stepResults.value = {}
    }

    /**
     * 添加日志（供外部调用）
     */
    function addLog(level: 'info' | 'warn' | 'error' | 'debug', message: string) {
        _addLog(level, message)
    }

    return {
        // State
        executionId,
        status,
        logs,
        wsConnected,
        error,
        stepResults,

        // Getters
        logCount,
        isRunning,
        isCompleted,
        formattedLogs,

        // Actions
        connect,
        disconnect,
        clearLogs,
        addLog,
    }
})
