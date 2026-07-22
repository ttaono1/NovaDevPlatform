/**
 * 根据服务端限流配置，推荐客户端压测参数（超时/并发档位/波数）。
 *
 * 核心原则：客户端超时必须 > 服务端排队超时（queueWaitTimeoutS），否则会在
 * 服务端返回 429(wait_timeout) 之前就把排队中的请求误切成失败，看不到真实限流行为。
 *
 * 纯客户端计算，照搬 api-test 工程 scripts/stress_ui/common.py 里
 * recommend_capacity_test() 的算法，不需要后端接口。
 */

export interface CapacityRecommendInput {
  maxConcurrency: number
  instances: number
  maxQueue: number
  queueWaitTimeoutS: number
  /** 预估单条请求的处理/流时长（不含排队），单位秒 */
  streamTimeS: number
  protocol: 'sse' | 'asr'
}

export interface CapacityRecommendResult {
  /** 有效处理槽（并发） */
  proc: number
  /** 有效队列 */
  queue: number
  /** 超过此并发开始 429(queue_full) */
  rejectAt: number
  /** SSE idle-timeout 推荐值（秒） */
  idleTimeout: number
  /** 单流/单请求总时长上限推荐值（秒）：SSE 对应 max_stream_s，ASR 对应 timeout */
  totalCap: number
  /** 跨越 无排队(<=proc) / 排队(proc~rejectAt) / 拒绝(>rejectAt) 三区间的并发档位 */
  ladder: number[]
  waves: number
  protocol: 'sse' | 'asr'
}

function ceilTo(x: number, step: number): number {
  return Math.ceil(x / step) * step
}

export function recommendCapacityTest(input: CapacityRecommendInput): CapacityRecommendResult {
  const inst = Math.max(1, Math.trunc(input.instances))
  const proc = Math.max(1, Math.trunc(input.maxConcurrency) * inst)
  const queue = Math.max(0, Math.trunc(input.maxQueue) * inst)
  const rejectAt = proc + queue
  const qwt = Math.max(1, Math.trunc(input.queueWaitTimeoutS))
  const stEst = Math.max(1, Math.trunc(input.streamTimeS))

  // 客户端超时：盖过服务端排队超时 + 处理时长，留余量；对齐滑块步长
  const idleTimeout = Math.min(ceilTo(qwt + 30, 10), 3600)
  const totalCap = ceilTo(qwt + stEst + 30, 30)

  // 并发档位：跨越 无排队(<=proc) / 排队(proc~rejectAt) / 拒绝(>rejectAt) 三区间
  const raw = [
    Math.max(1, Math.floor(proc / 4)),
    Math.max(1, Math.floor(proc / 2)),
    proc,
    Math.min(proc * 2, rejectAt),
    Math.floor((proc + rejectAt) / 2),
    rejectAt,
    ceilTo(rejectAt * 1.1, 5),
  ]
  const ladder = Array.from(new Set(raw.filter(x => x >= 1))).sort((a, b) => a - b)

  return {
    proc, queue, rejectAt, idleTimeout, totalCap, ladder,
    waves: 2, protocol: input.protocol,
  }
}
