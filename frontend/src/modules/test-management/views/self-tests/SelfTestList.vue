<script setup lang="ts">
/**
 * 开发自测 / 提测门禁列表页（/testing/self-tests）
 * - 支持「全部自测单 / 指派给我」快速切换、端别与状态筛选
 * - 建单支持：选测试计划、填三端交付物、选用例/回归集、AI 一键生成冒烟清单或手工补充
 */
import { onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { message, Modal } from 'ant-design-vue'
import {
  PlusOutlined,
  ReloadOutlined,
  ThunderboltOutlined,
  DeleteOutlined,
  CheckCircleOutlined,
} from '@ant-design/icons-vue'
import { projectApi, userApi } from '@/api'
import {
  tmPlanApi,
  tmSelfTestApi,
  type SelfTestRecord,
  type TestPlanItem,
} from '@/api/testManagementApi'
import CasePickerModal from '@/modules/test-management/components/CasePickerModal.vue'

const route = useRoute()
const router = useRouter()

const loading = ref(false)
const items = ref<SelfTestRecord[]>([])
const projects = ref<any[]>([])
const plans = ref<TestPlanItem[]>([])
const users = ref<any[]>([])

const filters = reactive({
  project_id: undefined as string | undefined,
  plan_id: (route.query.planId as string) || undefined,
  platform_type: undefined as string | undefined,
  status: undefined as string | undefined,
  mine_only: false,
  search: '',
})

// 新建自测单弹窗
const createOpen = ref(false)
const creating = ref(false)
const pickerOpen = ref(false)
const aiGenLoading = ref(false)
const aiRequirementText = ref('')
const form = reactive({
  name: '',
  project_id: undefined as string | undefined,
  plan_id: undefined as string | undefined,
  platform_type: 'web' as 'web' | 'android' | 'ios' | 'api' | 'mixed',
  assignee_ids: [] as string[],
  build_ref: '',
  artifact_url: '',
  artifact_package: '',
  case_ids: [] as string[],
  case_set_id: undefined as string | undefined,
  manual_items: [] as Array<{ title: string; steps: string; expected: string; priority: string }>,
})

const statusMeta: Record<string, { color: string; label: string }> = {
  pending: { color: 'default', label: '待自测' },
  in_progress: { color: 'processing', label: '自测中' },
  submitted: { color: 'gold', label: '已提测待验收' },
  accepted: { color: 'success', label: '已验收通过' },
  rejected: { color: 'error', label: '已打回整改' },
  abandoned: { color: 'default', label: '已废弃' },
}

const platformLabels: Record<string, string> = {
  web: '🌐 Web',
  android: '🤖 Android',
  ios: '🍎 iOS',
  api: '⚡ API',
  mixed: '🧩 多端',
}

async function loadOptions() {
  const [pRes, plRes, uRes]: any[] = await Promise.all([
    projectApi.list({ limit: 200 }).catch(() => []),
    tmPlanApi.list({ limit: 100 }).catch(() => ({ items: [] })),
    userApi.list().catch(() => []),
  ])
  projects.value = Array.isArray(pRes) ? pRes : (pRes?.items || [])
  plans.value = plRes?.items || []
  users.value = Array.isArray(uRes) ? uRes : (uRes?.items || [])
}

async function fetchList() {
  loading.value = true
  try {
    const params: Record<string, any> = {}
    if (filters.project_id) params.project_id = filters.project_id
    if (filters.plan_id) params.plan_id = filters.plan_id
    if (filters.platform_type) params.platform_type = filters.platform_type
    if (filters.status) params.status = filters.status
    if (filters.mine_only) params.mine_only = true
    if (filters.search.trim()) params.search = filters.search.trim()
    const res = await tmSelfTestApi.list(params)
    items.value = res.items || []
  } catch {
    message.error('加载开发自测单失败')
  } finally {
    loading.value = false
  }
}

function openCreate() {
  form.name = ''
  form.project_id = filters.project_id
  form.plan_id = filters.plan_id
  form.platform_type = 'web'
  form.assignee_ids = []
  form.build_ref = ''
  form.artifact_url = ''
  form.artifact_package = ''
  form.case_ids = []
  form.case_set_id = undefined
  form.manual_items = []
  aiRequirementText.value = ''
  createOpen.value = true
}

function onPickedCases(payload: { mode: 'cases' | 'case_set'; caseIds: string[]; caseSetId?: string }) {
  if (payload.mode === 'case_set') {
    form.case_set_id = payload.caseSetId
    form.case_ids = []
  } else {
    form.case_ids = payload.caseIds
    form.case_set_id = undefined
  }
}

async function handleAIGenerate() {
  if (!aiRequirementText.value.trim()) {
    message.warning('请先粘贴本次提测的需求要点或改动说明')
    return
  }
  aiGenLoading.value = true
  try {
    const res = await tmSelfTestApi.aiGenerateChecklist({
      requirement_text: aiRequirementText.value.trim(),
      platform_type: form.platform_type,
      count: 10,
    })
    form.manual_items = [...form.manual_items, ...(res.items || [])]
    message.success(`AI 已生成 ${res.items?.length || 0} 条冒烟自测项`)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || 'AI 生成清单失败')
  } finally {
    aiGenLoading.value = false
  }
}

async function handleCreate() {
  if (!form.name.trim()) {
    message.warning('请输入开发自测单名称')
    return
  }
  creating.value = true
  try {
    const delivery_artifact_json: Record<string, any> = {}
    if (form.artifact_url.trim()) delivery_artifact_json.url = form.artifact_url.trim()
    if (form.artifact_package.trim()) {
      delivery_artifact_json[form.platform_type === 'ios' ? 'bundle_id' : 'package_name'] = form.artifact_package.trim()
    }
    if (form.build_ref.trim()) delivery_artifact_json.build_ref = form.build_ref.trim()

    const res = await tmSelfTestApi.create({
      name: form.name.trim(),
      project_id: form.project_id || null,
      plan_id: form.plan_id || null,
      platform_type: form.platform_type,
      assignee_ids: form.assignee_ids,
      build_ref: form.build_ref.trim() || null,
      delivery_artifact_json,
      case_ids: form.case_ids,
      case_set_id: form.case_set_id || null,
      manual_items: form.manual_items,
    })
    message.success(`已创建自测单 ${res.self_test_code}`)
    createOpen.value = false
    router.push(`/testing/self-tests/${res.id}`)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建开发自测单失败')
  } finally {
    creating.value = false
  }
}

function handleDelete(rec: SelfTestRecord) {
  Modal.confirm({
    title: `确认删除自测单「${rec.name}」？`,
    okType: 'danger',
    onOk: async () => {
      await tmSelfTestApi.delete(rec.id)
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
  <div class="tm-selftest-page">
    <div class="page-head">
      <div>
        <h2>开发自测 / 提测门禁</h2>
        <p class="sub-desc">提测前冒烟自测打勾与三端交付物登记，测试验收通过后可一键继承生成测试轮次</p>
      </div>
      <div class="head-actions">
        <a-button @click="fetchList"><ReloadOutlined /> 刷新</a-button>
        <a-button type="primary" @click="openCreate"><PlusOutlined /> 发起开发自测</a-button>
      </div>
    </div>

    <div class="filter-bar">
      <a-radio-group v-model:value="filters.mine_only" button-style="solid" @change="fetchList">
        <a-radio-button :value="false">全部自测单</a-radio-button>
        <a-radio-button :value="true">指派给我的</a-radio-button>
      </a-radio-group>
      <a-select v-model:value="filters.plan_id" placeholder="按测试计划筛选" style="width: 220px" allow-clear show-search option-filter-prop="label" @change="fetchList">
        <a-select-option v-for="pl in plans" :key="pl.id" :value="pl.id" :label="`${pl.plan_code} ${pl.name}`">
          {{ pl.plan_code }} · {{ pl.name }}
        </a-select-option>
      </a-select>
      <a-select v-model:value="filters.platform_type" placeholder="端别" style="width: 120px" allow-clear @change="fetchList">
        <a-select-option value="web">Web</a-select-option>
        <a-select-option value="android">Android</a-select-option>
        <a-select-option value="ios">iOS</a-select-option>
        <a-select-option value="api">API</a-select-option>
      </a-select>
      <a-select v-model:value="filters.status" placeholder="状态" style="width: 140px" allow-clear @change="fetchList">
        <a-select-option value="pending">待自测</a-select-option>
        <a-select-option value="in_progress">自测中</a-select-option>
        <a-select-option value="submitted">已提测待验收</a-select-option>
        <a-select-option value="accepted">已验收通过</a-select-option>
        <a-select-option value="rejected">已打回整改</a-select-option>
      </a-select>
      <a-input-search v-model:value="filters.search" placeholder="搜索名称或分支号" style="width: 220px" allow-clear @search="fetchList" />
    </div>

    <a-table :data-source="items" :loading="loading" row-key="id" :pagination="{ pageSize: 20 }">
      <a-table-column title="编号" data-index="self_test_code" :width="105">
        <template #default="{ text }"><a-tag color="purple">{{ text }}</a-tag></template>
      </a-table-column>
      <a-table-column title="自测单名称" :ellipsis="true">
        <template #default="{ record }">
          <a @click="router.push(`/testing/self-tests/${record.id}`)"><b>{{ record.name }}</b></a>
          <div class="row-sub">
            <span v-if="record.plan">{{ record.plan.plan_code }} {{ record.plan.name }}</span>
            <span v-if="record.build_ref"> · 分支/构建：<code>{{ record.build_ref }}</code></span>
          </div>
        </template>
      </a-table-column>
      <a-table-column title="端别" data-index="platform_type" :width="105">
        <template #default="{ text }"><a-tag color="blue">{{ platformLabels[text] || text }}</a-tag></template>
      </a-table-column>
      <a-table-column title="自测进度" :width="180">
        <template #default="{ record }">
          <a-progress :percent="record.statistics?.completion_rate || 0" size="small" />
          <div class="stat-mini">
            通过 {{ record.statistics?.passed || 0 }} / 失败 {{ record.statistics?.failed || 0 }} / 共 {{ record.statistics?.total || 0 }}
          </div>
        </template>
      </a-table-column>
      <a-table-column title="状态" data-index="status" :width="140">
        <template #default="{ record }">
          <a-badge :status="(statusMeta[record.status]?.color || 'default') as any" :text="statusMeta[record.status]?.label || record.status" />
          <a-tag v-if="record.reject_count > 0" color="red" style="margin-left: 6px">打回{{ record.reject_count }}次</a-tag>
        </template>
      </a-table-column>
      <a-table-column title="自测责任开发" :width="160">
        <template #default="{ record }">
          <span v-if="(record.assignees || []).length">
            {{ record.assignees.map((u: any) => u.full_name || u.username).join('、') }}
          </span>
          <span v-else class="muted">未指定</span>
        </template>
      </a-table-column>
      <a-table-column title="操作" :width="150" fixed="right">
        <template #default="{ record }">
          <a-space>
            <a-button type="link" size="small" @click="router.push(`/testing/self-tests/${record.id}`)">
              <CheckCircleOutlined /> 进入处理
            </a-button>
            <a-button type="text" danger size="small" @click="handleDelete(record)">
              <DeleteOutlined />
            </a-button>
          </a-space>
        </template>
      </a-table-column>
    </a-table>

    <!-- 新建开发自测单弹窗 -->
    <a-modal
      v-model:open="createOpen"
      title="发起开发自测 / 提测门禁单"
      width="740px"
      :confirm-loading="creating"
      ok-text="创建并通知开发"
      @ok="handleCreate"
    >
      <a-form layout="vertical">
        <a-form-item label="自测单名称" required>
          <a-input v-model:value="form.name" placeholder="例如：v2.6 结算页重构提测冒烟自测" />
        </a-form-item>

        <div class="form-row-2">
          <a-form-item label="关联测试计划（可选）">
            <a-select v-model:value="form.plan_id" allow-clear show-search option-filter-prop="label" placeholder="选择所属测试计划">
              <a-select-option v-for="pl in plans" :key="pl.id" :value="pl.id" :label="`${pl.plan_code} ${pl.name}`">
                {{ pl.plan_code }} · {{ pl.name }}
              </a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="端别">
            <a-select v-model:value="form.platform_type">
              <a-select-option value="web">🌐 Web 前端</a-select-option>
              <a-select-option value="android">🤖 Android 客户端</a-select-option>
              <a-select-option value="ios">🍎 iOS 客户端</a-select-option>
              <a-select-option value="api">⚡ API 后端</a-select-option>
              <a-select-option value="mixed">🧩 多端联调</a-select-option>
            </a-select>
          </a-form-item>
        </div>

        <div class="form-row-2">
          <a-form-item label="自测责任开发（将收到站内+飞书通知）">
            <a-select v-model:value="form.assignee_ids" mode="multiple" show-search option-filter-prop="label" placeholder="选择开发责任人">
              <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
                {{ u.full_name || u.username }}
              </a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="提测分支 / 构建号">
            <a-input v-model:value="form.build_ref" placeholder="feat/checkout-v2 #108" />
          </a-form-item>
        </div>

        <div class="form-row-2">
          <a-form-item :label="form.platform_type === 'android' ? 'APK 下载链接 / 路径' : form.platform_type === 'ios' ? 'IPA / TestFlight 链接' : '联调/测试环境 URL'">
            <a-input v-model:value="form.artifact_url" placeholder="https://..." />
          </a-form-item>
          <a-form-item v-if="form.platform_type === 'android' || form.platform_type === 'ios'" :label="form.platform_type === 'ios' ? 'Bundle ID' : 'Android 包名'">
            <a-input v-model:value="form.artifact_package" placeholder="com.company.app" />
          </a-form-item>
        </div>

        <div class="checklist-builder">
          <div class="cb-head">
            <strong>自测检查项来源</strong>
            <a-button size="small" @click="pickerOpen = true">从用例库 / 回归集选入</a-button>
          </div>
          <div v-if="form.case_set_id || form.case_ids.length > 0" style="margin-bottom: 8px">
            <a-tag v-if="form.case_set_id" color="geekblue">已选回归用例集</a-tag>
            <a-tag v-else color="green">已选 {{ form.case_ids.length }} 条用例</a-tag>
          </div>

          <div class="ai-box">
            <a-textarea v-model:value="aiRequirementText" :rows="2" placeholder="输入需求描述或本次代码改动要点，让 AI 一键生成 10 条开发冒烟自测项..." />
            <a-button size="small" type="primary" ghost :loading="aiGenLoading" style="margin-top: 6px" @click="handleAIGenerate">
              <ThunderboltOutlined /> AI 一键生成冒烟清单
            </a-button>
          </div>

          <div v-if="form.manual_items.length > 0" class="preview-items">
            <div v-for="(mi, idx) in form.manual_items" :key="idx" class="pi-row">
              <a-tag>{{ mi.priority }}</a-tag>
              <span class="pi-title">{{ mi.title }}</span>
              <a-button type="text" danger size="small" @click="form.manual_items.splice(idx, 1)">移除</a-button>
            </div>
          </div>
        </div>
      </a-form>
    </a-modal>

    <CasePickerModal
      v-model:open="pickerOpen"
      :project-id="form.project_id"
      :target-platform="form.platform_type"
      title="为开发自测单挑选用例或回归集"
      @confirm="onPickedCases"
    />
  </div>
</template>

<style scoped>
.tm-selftest-page {
  flex: 1;
  min-height: 0;
  height: 100%;
  overflow-y: auto;
  padding: 20px 24px;
}
.page-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  margin-bottom: 14px;
  gap: 12px;
}
.page-head h2 { margin: 0 0 4px; font-size: 20px; }
.sub-desc { margin: 0; opacity: 0.72; font-size: 13px; }
.head-actions { display: flex; gap: 8px; }
.filter-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 14px;
  align-items: center;
}
.row-sub { font-size: 12px; opacity: 0.68; margin-top: 2px; }
.stat-mini { font-size: 11.5px; opacity: 0.72; }
.muted { opacity: 0.5; }
.form-row-2 { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.checklist-builder {
  padding: 12px;
  border-radius: 10px;
  background: rgba(140, 149, 159, 0.08);
  border: 1px dashed rgba(140, 149, 159, 0.3);
}
.cb-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
}
.ai-box { margin-bottom: 10px; }
.preview-items {
  max-height: 180px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.pi-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 8px;
  border-radius: 6px;
  background: rgba(255, 255, 255, 0.04);
}
.pi-title { flex: 1; font-size: 12.5px; }
</style>
