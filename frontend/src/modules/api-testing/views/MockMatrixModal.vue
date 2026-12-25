<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { message } from 'ant-design-vue'
import { ThunderboltOutlined, CheckCircleOutlined, CloseCircleOutlined, CopyOutlined } from '@ant-design/icons-vue'
import { apiSyncApi } from '@/modules/api-testing/api/apiSyncApi'
import { extractAssertionsFromResponse, type DraftAssertionItem } from '@/utils/mockAssertionHelper'

const props = defineProps<{
  open: boolean
  assetIds: string[]
  environmentId?: string | null
  defaultBaseUrl?: string | null
  canApplyAssertions?: boolean
}>()

const emit = defineEmits<{
  (e: 'update:open', val: boolean): void
  (e: 'applyAssertions', items: DraftAssertionItem[]): void
}>()

const visible = computed({
  get: () => props.open,
  set: (v) => emit('update:open', v),
})

const baseUrl = ref('http://172.16.14.201:3000')
const selectedCases = ref<string[]>(['200', '401', '403', '601', '602', '500', 'slow'])
const includeBizCases = ref(true)
const running = ref(false)
const report = ref<any>(null)
const statusFilter = ref<'all' | 'passed' | 'failed'>('all')
const activeCaseByAsset = ref<Record<string, string>>({})

watch(
  () => [props.open, props.defaultBaseUrl] as const,
  ([isOpen, nextUrl]) => {
    if (isOpen && nextUrl && nextUrl.trim()) {
      baseUrl.value = nextUrl.trim()
    }
  },
  { immediate: true }
)

const CASE_OPTIONS = [
  { label: '正向 200', value: '200' },
  { label: '401 登录过期', value: '401' },
  { label: '403 无权限', value: '403' },
  { label: '601 缺少必填', value: '601' },
  { label: '602 格式错误', value: '602' },
  { label: '500 系统繁忙', value: '500' },
  { label: 'slow 慢接口(3s)', value: 'slow' },
]

const filteredResults = computed(() => {
  const list = report.value?.results || []
  if (statusFilter.value === 'passed') return list.filter((ep: any) => ep.failed === 0)
  if (statusFilter.value === 'failed') return list.filter((ep: any) => ep.failed > 0)
  return list
})

async function handleRun() {
  if (!props.assetIds.length) {
    message.warning('请先勾选至少一个接口')
    return
  }
  running.value = true
  report.value = null
  statusFilter.value = 'all'
  activeCaseByAsset.value = {}
  try {
    report.value = await apiSyncApi.runMockMatrix({
      asset_ids: props.assetIds,
      environment_id: props.environmentId || undefined,
      base_url: baseUrl.value.trim() || undefined,
      global_cases: selectedCases.value,
      include_biz_cases: includeBizCases.value,
    })
    // 单接口默认自动展开第一个场景（优先失败场景或 200），无需额外点选即可看到 Mock 返回 JSON
    const eps = report.value?.results || []
    if (eps.length === 1 && eps[0]?.cases?.length) {
      const targetCase = eps[0].cases.find((c: any) => !c.passed) || eps[0].cases[0]
      activeCaseByAsset.value = { [eps[0].asset_id]: targetCase.case_key }
    }
    message.success(
      `Mock 矩阵验证完成：通过 ${report.value.passed_cases}/${report.value.total_cases} (${report.value.pass_rate}%)`
    )
  } catch (e: any) {
    message.error('Mock 矩阵执行失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    running.value = false
  }
}

function toggleActiveCase(assetId: string, caseKey: string) {
  if (activeCaseByAsset.value[assetId] === caseKey) {
    const next = { ...activeCaseByAsset.value }
    delete next[assetId]
    activeCaseByAsset.value = next
  } else {
    activeCaseByAsset.value = { ...activeCaseByAsset.value, [assetId]: caseKey }
  }
}

function getActiveCase(ep: any) {
  const key = activeCaseByAsset.value[ep.asset_id]
  if (!key) return null
  return (ep.cases || []).find((c: any) => c.case_key === key) || null
}

function copyCaseBody(c: any) {
  if (!c?.response_body) return
  navigator.clipboard?.writeText(String(c.response_body))
  message.success('Mock 响应已复制')
}

function handleApplyCaseAssertions(c: any) {
  const items = extractAssertionsFromResponse(c?.http_status, c?.response_body)
  if (!items.length) {
    message.warning('当前响应暂无可提取的断言')
    return
  }
  emit('applyAssertions', items)
}
</script>

<template>
  <a-drawer
    v-model:open="visible"
    :title="`Mock 契约异常矩阵验证（已选 ${assetIds.length} 个接口）`"
    width="780"
    :destroy-on-close="false"
  >
    <div style="display: flex; flex-direction: column; gap: 12px; margin-bottom: 16px; padding: 12px 14px; background: rgba(148, 163, 184, 0.08); border-radius: 8px; border: 1px solid rgba(148, 163, 184, 0.2)">
      <div style="display: flex; align-items: center; gap: 10px">
        <span style="font-size: 12.5px; color: #94a3b8; white-space: nowrap">Mock 地址</span>
        <a-input v-model:value="baseUrl" size="small" style="flex: 1" placeholder="http://172.16.14.201:3000" />
        <a-button type="primary" size="small" :loading="running" @click="handleRun">
          <ThunderboltOutlined /> {{ running ? '验证中...' : '开始验证' }}
        </a-button>
      </div>
      <div style="display: flex; flex-direction: column; gap: 6px">
        <a-checkbox-group v-model:value="selectedCases" :options="CASE_OPTIONS" />
        <a-checkbox v-model:checked="includeBizCases">包含接口专属业务异常 (x-mock-cases)</a-checkbox>
      </div>
    </div>

    <div v-if="report">
      <div style="display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin-bottom: 12px">
        <div style="padding: 8px 10px; border-radius: 6px; background: rgba(59, 130, 246, 0.1); border: 1px solid rgba(59, 130, 246, 0.25)">
          <div style="font-size: 11px; color: #94a3b8">接口总数</div>
          <div style="font-size: 18px; font-weight: 600">{{ report.endpoint_count }}</div>
        </div>
        <div style="padding: 8px 10px; border-radius: 6px; background: rgba(34, 197, 94, 0.1); border: 1px solid rgba(34, 197, 94, 0.25)">
          <div style="font-size: 11px; color: #94a3b8">通过用例</div>
          <div style="font-size: 18px; font-weight: 600; color: #4ade80">{{ report.passed_cases }}</div>
        </div>
        <div style="padding: 8px 10px; border-radius: 6px; background: rgba(239, 68, 68, 0.1); border: 1px solid rgba(239, 68, 68, 0.25)">
          <div style="font-size: 11px; color: #94a3b8">失败用例</div>
          <div style="font-size: 18px; font-weight: 600; color: #f87171">{{ report.failed_cases }}</div>
        </div>
        <div style="padding: 8px 10px; border-radius: 6px; background: rgba(99, 102, 241, 0.1); border: 1px solid rgba(99, 102, 241, 0.25)">
          <div style="font-size: 11px; color: #94a3b8">总通过率</div>
          <div style="font-size: 18px; font-weight: 600; color: #818cf8">{{ report.pass_rate }}%</div>
        </div>
      </div>

      <div style="margin-bottom: 10px">
        <a-radio-group v-model:value="statusFilter" size="small" button-style="solid">
          <a-radio-button value="all">全部 ({{ report.results?.length || 0 }})</a-radio-button>
          <a-radio-button value="passed">全通过</a-radio-button>
          <a-radio-button value="failed">有失败</a-radio-button>
        </a-radio-group>
      </div>

      <div style="display: flex; flex-direction: column; gap: 8px">
        <div
          v-for="ep in filteredResults"
          :key="ep.asset_id"
          style="border: 1px solid rgba(148, 163, 184, 0.25); border-radius: 8px; padding: 10px 12px; background: rgba(148, 163, 184, 0.04)"
        >
          <div style="display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 8px">
            <div style="min-width: 0; flex: 1">
              <div style="display: flex; align-items: center; gap: 6px">
                <a-tag color="blue" style="margin: 0">{{ ep.method }}</a-tag>
                <strong style="font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap">{{ ep.name }}</strong>
              </div>
              <div style="font-size: 11.5px; color: #94a3b8; margin-top: 2px; word-break: break-all">{{ ep.url }}</div>
            </div>
            <a-tag :color="ep.failed === 0 ? 'green' : 'red'" style="margin: 0">{{ ep.passed }}/{{ ep.total }} 通过</a-tag>
          </div>
          <div style="display: flex; flex-wrap: wrap; gap: 6px">
            <a-tooltip
              v-for="c in ep.cases"
              :key="c.case_key"
              :title="`点击查看完整返回 · ${c.error || `HTTP ${c.http_status}, $.code=${c.actual_code}, ${c.elapsed_ms}ms`}`"
            >
              <a-tag
                :color="c.passed ? 'success' : 'error'"
                :style="{
                  cursor: 'pointer',
                  margin: 0,
                  outline: activeCaseByAsset[ep.asset_id] === c.case_key ? '2px solid #38bdf8' : 'none',
                }"
                @click="toggleActiveCase(ep.asset_id, c.case_key)"
              >
                <CheckCircleOutlined v-if="c.passed" />
                <CloseCircleOutlined v-else />
                {{ c.case_key }} ({{ c.actual_code ?? 'ERR' }} · {{ c.elapsed_ms }}ms)
              </a-tag>
            </a-tooltip>
          </div>

          <div
            v-if="getActiveCase(ep)"
            style="margin-top: 8px; padding: 8px 10px; border-radius: 6px; background: rgba(15, 23, 42, 0.55); border: 1px solid rgba(56, 189, 248, 0.35)"
          >
            <div style="display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 6px; flex-wrap: wrap">
              <span style="font-size: 11.5px; color: #38bdf8">
                <strong>{{ getActiveCase(ep).case_key }}</strong>
                <span style="color: #94a3b8; margin-left: 6px">
                  {{ getActiveCase(ep).label }} · HTTP {{ getActiveCase(ep).http_status ?? 'ERR' }} · {{ getActiveCase(ep).elapsed_ms }}ms
                </span>
              </span>
              <div style="display: flex; gap: 4px; align-items: center">
                <a-button
                  v-if="canApplyAssertions && getActiveCase(ep).response_body"
                  type="link"
                  size="small"
                  style="padding: 0 6px; height: auto"
                  @click="handleApplyCaseAssertions(getActiveCase(ep))"
                >
                  <ThunderboltOutlined /> 提取断言到当前用例
                </a-button>
                <a-button
                  v-if="getActiveCase(ep).response_body"
                  type="link"
                  size="small"
                  style="padding: 0 6px; height: auto"
                  @click="copyCaseBody(getActiveCase(ep))"
                >
                  <CopyOutlined /> 复制
                </a-button>
              </div>
            </div>
            <div v-if="getActiveCase(ep).error" style="font-size: 11.5px; color: #f87171; margin-bottom: 4px">
              {{ getActiveCase(ep).error }}
            </div>
            <pre
              style="margin: 0; max-height: 220px; overflow: auto; font-size: 11.5px; line-height: 1.5; color: #e2e8f0; white-space: pre-wrap; word-break: break-all"
            >{{ getActiveCase(ep).response_body || '(空响应)' }}</pre>
          </div>
        </div>
      </div>
    </div>
  </a-drawer>
</template>
