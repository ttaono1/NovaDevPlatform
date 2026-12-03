<script setup lang="ts">
import { ref, computed } from 'vue'
import { message } from 'ant-design-vue'
import { ThunderboltOutlined, CheckCircleOutlined, CloseCircleOutlined } from '@ant-design/icons-vue'
import { apiSyncApi } from '@/api/apiSyncApi'

const props = defineProps<{
  open: boolean
  assetIds: string[]
  environmentId?: string | null
}>()

const emit = defineEmits<{
  (e: 'update:open', val: boolean): void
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

const CASE_OPTIONS = [
  { label: '正向 200', value: '200' },
  { label: '401 登录已过期', value: '401' },
  { label: '403 无权限', value: '403' },
  { label: '601 缺少必填项', value: '601' },
  { label: '602 格式不正确', value: '602' },
  { label: '500 系统繁忙', value: '500' },
  { label: 'slow 慢接口(3s)', value: 'slow' },
]

async function handleRun() {
  if (!props.assetIds.length) {
    message.warning('请先勾选至少一个接口')
    return
  }
  running.value = true
  report.value = null
  try {
    report.value = await apiSyncApi.runMockMatrix({
      asset_ids: props.assetIds,
      environment_id: props.environmentId || undefined,
      base_url: baseUrl.value.trim() || undefined,
      global_cases: selectedCases.value,
      include_biz_cases: includeBizCases.value,
    })
    message.success(
      `Mock 矩阵验证完成：通过 ${report.value.passed_cases}/${report.value.total_cases} (${report.value.pass_rate}%)`
    )
  } catch (e: any) {
    message.error('Mock 矩阵执行失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    running.value = false
  }
}
</script>

<template>
  <a-modal
    v-model:open="visible"
    :title="`一键 Mock 契约异常矩阵验证（已选 ${assetIds.length} 个接口）`"
    width="920"
    :footer="null"
  >
    <div style="display: flex; flex-direction: column; gap: 10px; margin-bottom: 14px; padding: 10px 12px; background: #f8fafc; border-radius: 6px">
      <div style="display: flex; align-items: center; gap: 10px">
        <span style="font-size: 12.5px; white-space: nowrap">Mock Server 地址：</span>
        <a-input v-model:value="baseUrl" size="small" style="flex: 1" placeholder="http://172.16.14.201:3000" />
        <a-button type="primary" size="small" :loading="running" @click="handleRun">
          <ThunderboltOutlined /> 开始矩阵验证
        </a-button>
      </div>
      <div>
        <a-checkbox-group v-model:value="selectedCases" :options="CASE_OPTIONS" />
        <a-checkbox v-model:checked="includeBizCases" style="margin-left: 12px">包含接口专属业务异常 (x-mock-cases)</a-checkbox>
      </div>
    </div>

    <div v-if="report">
      <div style="display: flex; gap: 12px; margin-bottom: 10px; align-items: center">
        <a-tag color="blue">接口数：{{ report.endpoint_count }}</a-tag>
        <a-tag color="green">通过：{{ report.passed_cases }}</a-tag>
        <a-tag :color="report.failed_cases ? 'red' : 'default'">失败：{{ report.failed_cases }}</a-tag>
        <a-tag color="geekblue">通过率：{{ report.pass_rate }}%</a-tag>
      </div>

      <div style="max-height: 440px; overflow-y: auto; display: flex; flex-direction: column; gap: 8px">
        <div
          v-for="ep in report.results"
          :key="ep.asset_id"
          style="border: 1px solid #e2e8f0; border-radius: 6px; padding: 8px 10px"
        >
          <div style="display: flex; justify-content: space-between; margin-bottom: 6px">
            <div>
              <a-tag color="blue">{{ ep.method }}</a-tag>
              <strong>{{ ep.name }}</strong>
              <code style="margin-left: 8px; font-size: 12px; color: #64748b">{{ ep.url }}</code>
            </div>
            <a-tag :color="ep.failed === 0 ? 'green' : 'red'">{{ ep.passed }}/{{ ep.total }} 通过</a-tag>
          </div>
          <div style="display: flex; flex-wrap: wrap; gap: 6px">
            <a-tooltip
              v-for="c in ep.cases"
              :key="c.case_key"
              :title="c.error || `HTTP ${c.http_status}, $.code=${c.actual_code}, ${c.elapsed_ms}ms, ${c.message || ''}`"
            >
              <a-tag :color="c.passed ? 'success' : 'error'" style="cursor: pointer">
                <CheckCircleOutlined v-if="c.passed" />
                <CloseCircleOutlined v-else />
                {{ c.case_key }} ({{ c.actual_code ?? 'ERR' }} · {{ c.elapsed_ms }}ms)
              </a-tag>
            </a-tooltip>
          </div>
        </div>
      </div>
    </div>
  </a-modal>
</template>
