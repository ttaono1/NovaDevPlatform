<script setup lang="ts">
/**
 * 发布质量报告中心列表页（/testing/reports）
 */
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import { PlusOutlined, ReloadOutlined, DeleteOutlined, FileTextOutlined, LinkOutlined } from '@ant-design/icons-vue'
import { projectApi } from '@/api'
import { tmPlanApi, tmReportApi, type TestPlanItem, type TestReportRecord } from '@/api/testManagementApi'

const router = useRouter()

const loading = ref(false)
const items = ref<TestReportRecord[]>([])
const projects = ref<any[]>([])
const plans = ref<TestPlanItem[]>([])

const filters = reactive({
  project_id: undefined as string | undefined,
  status: undefined as string | undefined,
  search: '',
})

const createOpen = ref(false)
const creating = ref(false)
const createForm = reactive({
  title: '',
  project_id: undefined as string | undefined,
  plan_id: undefined as string | undefined,
})

const decisionMeta: Record<string, { color: string; label: string }> = {
  go: { color: 'green', label: '✅ 建议放行' },
  conditional_go: { color: 'orange', label: '⚠️ 有条件放行' },
  no_go: { color: 'red', label: '🛑 不建议放行' },
}

async function loadOptions() {
  const [pRes, plRes]: any[] = await Promise.all([
    projectApi.list({ limit: 200 }).catch(() => []),
    tmPlanApi.list({ limit: 100 }).catch(() => ({ items: [] })),
  ])
  projects.value = Array.isArray(pRes) ? pRes : (pRes?.items || [])
  plans.value = plRes?.items || []
}

async function fetchList() {
  loading.value = true
  try {
    const params: Record<string, any> = {}
    if (filters.project_id) params.project_id = filters.project_id
    if (filters.status) params.status = filters.status
    if (filters.search.trim()) params.search = filters.search.trim()
    const res = await tmReportApi.list(params)
    items.value = res.items || []
  } catch {
    message.error('加载质量报告列表失败')
  } finally {
    loading.value = false
  }
}

function openCreate() {
  createForm.title = ''
  createForm.project_id = filters.project_id
  createForm.plan_id = undefined
  createOpen.value = true
}

function onSelectPlan(planId: string | undefined) {
  const pl = plans.value.find((x) => x.id === planId)
  if (pl) {
    if (!createForm.title.trim()) createForm.title = `${pl.name} · 发布质量报告`
    if (pl.project_id) createForm.project_id = pl.project_id
  }
}

async function handleCreate() {
  if (!createForm.title.trim()) {
    message.warning('请输入报告标题')
    return
  }
  creating.value = true
  try {
    const res = await tmReportApi.create({
      title: createForm.title.trim(),
      project_id: createForm.project_id || null,
      plan_id: createForm.plan_id || null,
    })
    message.success(`已生成质量报告草稿 ${res.report_code}`)
    createOpen.value = false
    router.push(`/testing/reports/${res.id}`)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建质量报告失败')
  } finally {
    creating.value = false
  }
}

function handleDelete(rec: TestReportRecord) {
  Modal.confirm({
    title: `确认删除质量报告「${rec.title}」？`,
    content: '若已开启外部分享链接，删除后将同步失效。',
    okType: 'danger',
    onOk: async () => {
      await tmReportApi.delete(rec.id)
      message.success('已删除')
      fetchList()
    },
  })
}

onMounted(() => {
  loadOptions()
  fetchList()
})
</script>

<template>
  <div class="tm-reports-page">
    <div class="page-head">
      <div>
        <h2>发布质量报告中心</h2>
        <p class="sub-desc">四维质量快照自动聚合、单一门禁体检、AI 质量官分析、不可变发布与受控脱敏外链</p>
      </div>
      <div class="head-actions">
        <a-button @click="fetchList"><ReloadOutlined /> 刷新</a-button>
        <a-button type="primary" @click="openCreate"><PlusOutlined /> 生成质量报告</a-button>
      </div>
    </div>

    <div class="filter-bar">
      <a-select v-model:value="filters.project_id" placeholder="按项目筛选" style="width: 220px" allow-clear show-search option-filter-prop="label" @change="fetchList">
        <a-select-option v-for="p in projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
      </a-select>
      <a-select v-model:value="filters.status" placeholder="发布状态" style="width: 140px" allow-clear @change="fetchList">
        <a-select-option value="draft">草稿态</a-select-option>
        <a-select-option value="published">已发布冻结</a-select-option>
      </a-select>
      <a-input-search v-model:value="filters.search" placeholder="搜索报告标题..." style="width: 260px" allow-clear @search="fetchList" />
    </div>

    <a-table :data-source="items" :loading="loading" row-key="id" :pagination="{ pageSize: 20 }">
      <a-table-column title="编号" data-index="report_code" :width="105">
        <template #default="{ text }"><a-tag color="geekblue">{{ text }}</a-tag></template>
      </a-table-column>
      <a-table-column title="报告标题" :ellipsis="true">
        <template #default="{ record }">
          <a @click="router.push(`/testing/reports/${record.id}`)"><b>{{ record.title }}</b></a>
          <div class="row-sub">
            <span v-if="record.scope?.project_name">{{ record.scope.project_name }}</span>
            <span v-if="record.scope?.plan_name"> · {{ record.scope.plan_name }}</span>
          </div>
        </template>
      </a-table-column>
      <a-table-column title="放行建议" data-index="release_decision" :width="140">
        <template #default="{ text }">
          <a-tag :color="decisionMeta[text]?.color || 'default'">{{ decisionMeta[text]?.label || text }}</a-tag>
        </template>
      </a-table-column>
      <a-table-column title="核心指标" :width="210">
        <template #default="{ record }">
          <span class="kpi-mini">
            通过率 <b style="color: #52c41a">{{ record.overview?.pass_rate ?? 0 }}%</b>
            · P0/P1 <b style="color: #ff4d4f">{{ record.overview?.open_p0 ?? 0 }}/{{ record.overview?.open_p1 ?? 0 }}</b>
          </span>
        </template>
      </a-table-column>
      <a-table-column title="状态 / 外链" :width="160">
        <template #default="{ record }">
          <a-tag :color="record.status === 'published' ? 'blue' : 'default'">
            {{ record.status === 'published' ? '已发布' : '草稿' }}
          </a-tag>
          <a-tag v-if="record.share?.enabled" color="purple"><LinkOutlined /> 已开外链</a-tag>
        </template>
      </a-table-column>
      <a-table-column title="操作" :width="150" fixed="right">
        <template #default="{ record }">
          <a-space>
            <a-button type="link" size="small" @click="router.push(`/testing/reports/${record.id}`)">
              <FileTextOutlined /> 查看
            </a-button>
            <a-button type="text" danger size="small" @click="handleDelete(record)"><DeleteOutlined /></a-button>
          </a-space>
        </template>
      </a-table-column>
    </a-table>

    <a-modal
      v-model:open="createOpen"
      title="生成发布质量报告草稿"
      :confirm-loading="creating"
      ok-text="立即聚合生成"
      @ok="handleCreate"
    >
      <a-form layout="vertical">
        <a-form-item label="关联测试计划（推荐，自动聚合该计划全量轮次、自测与缺陷）">
          <a-select v-model:value="createForm.plan_id" allow-clear show-search option-filter-prop="label" placeholder="选择测试计划" @change="onSelectPlan">
            <a-select-option v-for="pl in plans" :key="pl.id" :value="pl.id" :label="`${pl.plan_code} ${pl.name}`">
              {{ pl.plan_code }} · {{ pl.name }}
            </a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="所属项目（可选）">
          <a-select v-model:value="createForm.project_id" allow-clear show-search option-filter-prop="label" placeholder="选择项目">
            <a-select-option v-for="p in projects" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
          </a-select>
        </a-form-item>
        <a-form-item label="报告标题" required>
          <a-input v-model:value="createForm.title" placeholder="例如：NovaDev v2.6 版本发布质量报告" />
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<style scoped>
.tm-reports-page {
  flex: 1;
  min-height: 0;
  height: 100%;
  overflow-y: auto;
  padding: 20px 24px;
}
.page-head { display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 14px; gap: 12px; }
.page-head h2 { margin: 0 0 4px; font-size: 20px; }
.sub-desc { margin: 0; opacity: 0.72; font-size: 13px; }
.head-actions { display: flex; gap: 8px; }
.filter-bar { display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 14px; }
.row-sub { font-size: 12px; opacity: 0.68; }
.kpi-mini { font-size: 12.5px; }
</style>
