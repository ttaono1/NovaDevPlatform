<!--
历史记录

压测结果落库是永久的（specialized_test_runs 表），但压测面板本身用的是页面内存状态
（Pinia store），刷新页面就清空了，之前一直没有地方能找回/重新下载旧报告。
这个页面直接查数据库里的历史记录，不依赖页面内存状态。
-->
<template>
  <div class="history-panel">
    <a-space style="margin-bottom: 12px">
      <a-radio-group v-model:value="testType" @change="loadRuns">
        <a-radio-button value="">全部</a-radio-button>
        <a-radio-button value="sse">SSE</a-radio-button>
        <a-radio-button value="asr">ASR</a-radio-button>
      </a-radio-group>
      <a-button @click="loadRuns">刷新</a-button>
    </a-space>

    <a-table
      :data-source="runs"
      :columns="columns"
      :loading="loading"
      :pagination="{ pageSize: 20 }"
      row-key="id"
      size="small"
    >
      <template #bodyCell="{ column, record }">
        <template v-if="column.dataIndex === 'id'">
          <a-tooltip :title="record.id">
            <a-typography-text
              copyable
              :copy-text="record.id"
              style="font-family: monospace; font-size: 12px"
            >
              {{ record.id.slice(0, 8) }}
            </a-typography-text>
          </a-tooltip>
        </template>
        <template v-else-if="column.dataIndex === 'test_type'">
          <a-tag :color="record.test_type === 'sse' ? 'blue' : 'purple'">
            {{ record.test_type === 'sse' ? 'SSE' : 'ASR' }}
          </a-tag>
        </template>
        <template v-else-if="column.dataIndex === 'status'">
          <a-tag :color="statusColor(record.status)">{{ record.status }}</a-tag>
        </template>
        <template v-else-if="column.dataIndex === 'success_rate'">
          {{ record.success_rate != null ? record.success_rate + '%' : '-' }}
        </template>
        <template v-else-if="column.dataIndex === 'started_at'">
          {{ formatTime(record.started_at) }}
        </template>
        <template v-else-if="column.dataIndex === 'actions'">
          <a-space>
            <a @click="viewDetail(record.id)">查看</a>
            <a @click="downloadReport(record)">下载MD</a>
            <a @click="downloadHtmlReport(record)">下载HTML</a>
            <a @click="copyShareLink(record)">分享链接</a>
          </a-space>
        </template>
      </template>
    </a-table>

    <a-modal v-model:open="detailOpen" title="压测结果详情" width="700px" :footer="null">
      <a-spin :spinning="detailLoading">
        <template v-if="detail">
          <a-descriptions :column="2" size="small" bordered>
            <a-descriptions-item label="记录ID" :span="2">
              <a-typography-text copyable style="font-family: monospace; font-size: 12px">{{ detail.id }}</a-typography-text>
            </a-descriptions-item>
            <a-descriptions-item label="接口">{{ detail.api_name }}</a-descriptions-item>
            <a-descriptions-item label="状态">{{ detail.status }}</a-descriptions-item>
            <a-descriptions-item label="环境/区域">{{ detail.env }} / {{ detail.region }}</a-descriptions-item>
            <a-descriptions-item label="并发/请求数">{{ detail.concurrency }} / {{ detail.count }}</a-descriptions-item>
            <a-descriptions-item label="成功率">{{ detail.success_rate }}%</a-descriptions-item>
            <a-descriptions-item label="总请求数">{{ detail.total_requests }}</a-descriptions-item>
          </a-descriptions>
          <template v-if="detail.report_summary?.ai_advice">
            <h4 style="margin-top: 16px">AI 性能建议</h4>
            <a-typography-paragraph style="white-space: pre-wrap">
              {{ detail.report_summary.ai_advice }}
            </a-typography-paragraph>
          </template>
          <a-space style="margin-top: 8px">
            <a-button size="small" @click="downloadReport(detail)">下载MD报告</a-button>
            <a-button size="small" @click="downloadHtmlReport(detail)">下载HTML报告</a-button>
            <a-button size="small" @click="copyShareLink(detail)">复制分享链接</a-button>
          </a-space>
        </template>
      </a-spin>
    </a-modal>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { message } from 'ant-design-vue'
import { specializedTestApi } from '@/modules/specialized-testing/api/specializedTestApi'
import { buildReportFilename, copyText, reportHtmlUrl } from '@/utils/specializedReport'

const runs = ref<any[]>([])
const loading = ref(false)
const testType = ref<'' | 'sse' | 'asr'>('')

const columns = [
  { title: 'ID', dataIndex: 'id', width: 110 },
  { title: '类型', dataIndex: 'test_type', width: 70 },
  { title: '接口', dataIndex: 'api_name', ellipsis: true },
  { title: '环境', dataIndex: 'env', width: 70 },
  { title: '并发', dataIndex: 'concurrency', width: 70 },
  { title: '请求数', dataIndex: 'count', width: 80 },
  { title: '状态', dataIndex: 'status', width: 100 },
  { title: '成功率', dataIndex: 'success_rate', width: 90 },
  { title: '开始时间', dataIndex: 'started_at', width: 170 },
  { title: '操作', dataIndex: 'actions', width: 200 },
]

function statusColor(status: string) {
  if (status === 'success') return 'green'
  if (status === 'failed') return 'red'
  if (status === 'running' || status === 'stop_requested') return 'blue'
  return 'default'
}

function formatTime(iso: string) {
  if (!iso) return '-'
  return new Date(iso).toLocaleString('zh-CN', { hour12: false })
}

async function loadRuns() {
  loading.value = true
  try {
    runs.value = await specializedTestApi.listRuns(testType.value || undefined, 50, 0)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载历史记录失败')
  } finally {
    loading.value = false
  }
}

const detailOpen = ref(false)
const detailLoading = ref(false)
const detail = ref<any>(null)

async function viewDetail(runId: string) {
  detailOpen.value = true
  detailLoading.value = true
  try {
    detail.value = await specializedTestApi.getRun(runId)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载详情失败')
  } finally {
    detailLoading.value = false
  }
}

async function ensureReportMd(run: any): Promise<string | null> {
  // 列表接口本身就带了完整 report_summary，不用二次请求；只有从没带这份数据的地方
  // 调进来才补拉一次（目前所有调用点都已经有 report_summary，这里只是兜底）。
  let md = run.report_summary?.report_md
  if (!md) {
    const full = await specializedTestApi.getRun(run.id)
    md = full.report_summary?.report_md
  }
  return md || null
}

async function downloadReport(run: any) {
  try {
    const md = await ensureReportMd(run)
    if (!md) {
      message.warning('这条记录没有可下载的报告（可能还在跑，或已跑失败未生成报告）')
      return
    }
    const blob = new Blob([md], { type: 'text/markdown;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = buildReportFilename(run, 'md')
    a.click()
    URL.revokeObjectURL(url)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '下载失败')
  }
}

function downloadHtmlReport(run: any) {
  if (!run.report_summary?.report_md) {
    message.warning('这条记录没有可下载的报告（可能还在跑，或已跑失败未生成报告）')
    return
  }
  const a = document.createElement('a')
  a.href = reportHtmlUrl(run.id)
  a.download = buildReportFilename(run, 'html')
  a.click()
}

async function copyShareLink(run: any) {
  if (!run.report_summary?.report_md) {
    message.warning('这条记录没有可分享的报告（可能还在跑，或已跑失败未生成报告）')
    return
  }
  const ok = await copyText(reportHtmlUrl(run.id))
  if (ok) {
    message.success('分享链接已复制，不需要登录 NovaDev 即可直接打开')
  } else {
    message.error('复制失败，请手动复制：' + reportHtmlUrl(run.id))
  }
}

onMounted(loadRuns)
</script>

<style scoped>
.history-panel {
  margin-top: 8px;
}
</style>
