<script setup lang="ts">
/**
 * 复用型用例选取弹窗：
 * - Tab 1「用例库精准筛选」：按模块、优先级、端别、评审态、关键词筛选并勾选
 * - Tab 2「📌 回归用例集」：按动态/静态回归集实时预览命中数/跳过废弃或不适用端数，一键整集导入
 */
import { computed, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import { tmCaseApi, type CaseModuleNode, type CaseSetItem, type TestCaseItem } from '@/api/testManagementApi'

const props = withDefaults(
  defineProps<{
    open: boolean
    projectId?: string | null
    targetPlatform?: string
    title?: string
    allowCaseSetImport?: boolean
  }>(),
  {
    projectId: null,
    targetPlatform: 'web',
    title: '从用例库 / 回归集选取用例',
    allowCaseSetImport: true,
  }
)

const emit = defineEmits<{
  (e: 'update:open', val: boolean): void
  (e: 'confirm', payload: { mode: 'cases' | 'case_set'; caseIds: string[]; caseSetId?: string }): void
}>()

const activeTab = ref<'cases' | 'sets'>('cases')
const loadingCases = ref(false)
const loadingSets = ref(false)
const cases = ref<TestCaseItem[]>([])
const modules = ref<CaseModuleNode[]>([])
const caseSets = ref<CaseSetItem[]>([])
const selectedCaseIds = ref<string[]>([])
const selectedSetId = ref<string | undefined>(undefined)
const setPreview = ref<{ matched_count: number; skipped_count: number; case_ids: string[] } | null>(null)
const previewLoading = ref(false)

const filters = ref({
  search: '',
  module_id: undefined as string | undefined,
  priority: undefined as string | undefined,
  platform: undefined as string | undefined,
  review_status: undefined as string | undefined,
})

async function loadModules() {
  try {
    modules.value = await tmCaseApi.listModules(props.projectId ? { project_id: props.projectId } : undefined)
  } catch {
    modules.value = []
  }
}

async function loadCases() {
  loadingCases.value = true
  try {
    const params: Record<string, any> = { limit: 200, status: 'active' }
    if (props.projectId) params.project_id = props.projectId
    if (filters.value.search.trim()) params.search = filters.value.search.trim()
    if (filters.value.module_id) params.module_id = filters.value.module_id
    if (filters.value.priority) params.priority = filters.value.priority
    if (filters.value.platform) params.platform = filters.value.platform
    if (filters.value.review_status) params.review_status = filters.value.review_status
    const res = await tmCaseApi.list(params)
    cases.value = res.items || []
  } catch {
    cases.value = []
  } finally {
    loadingCases.value = false
  }
}

async function loadSets() {
  loadingSets.value = true
  try {
    caseSets.value = await tmCaseApi.listCaseSets(props.projectId || undefined)
  } catch {
    caseSets.value = []
  } finally {
    loadingSets.value = false
  }
}

async function handleSelectSet(setId: string) {
  selectedSetId.value = setId
  previewLoading.value = true
  setPreview.value = null
  try {
    setPreview.value = await tmCaseApi.previewCaseSet(setId, props.targetPlatform)
  } catch {
    message.error('预览回归用例集失败')
  } finally {
    previewLoading.value = false
  }
}

watch(
  () => props.open,
  (val) => {
    if (val) {
      selectedCaseIds.value = []
      selectedSetId.value = undefined
      setPreview.value = null
      activeTab.value = 'cases'
      filters.value.search = ''
      filters.value.module_id = undefined
      filters.value.priority = undefined
      filters.value.review_status = undefined
      if (props.targetPlatform && props.targetPlatform !== 'mixed') {
        filters.value.platform = props.targetPlatform
      } else {
        filters.value.platform = undefined
      }
      loadModules()
      loadCases()
      if (props.allowCaseSetImport) loadSets()
    }
  }
)

const columns = [
  { title: '编号', dataIndex: 'case_number', width: 120 },
  { title: '模块', dataIndex: 'module', width: 120, ellipsis: true },
  { title: '用例标题', dataIndex: 'title', ellipsis: true },
  { title: '优先级', dataIndex: 'priority', width: 80, align: 'center' as const },
  { title: '适用端', dataIndex: 'platforms', width: 130 },
  { title: '评审态', dataIndex: 'review_status', width: 90 },
]

const canSubmit = computed(() => {
  if (activeTab.value === 'sets') {
    return Boolean(selectedSetId.value && (setPreview.value?.matched_count || 0) > 0)
  }
  return selectedCaseIds.value.length > 0
})

function handleOk() {
  if (activeTab.value === 'sets') {
    if (!selectedSetId.value) return
    emit('confirm', {
      mode: 'case_set',
      caseIds: setPreview.value?.case_ids || [],
      caseSetId: selectedSetId.value,
    })
  } else {
    emit('confirm', {
      mode: 'cases',
      caseIds: [...selectedCaseIds.value],
    })
  }
  emit('update:open', false)
}
</script>

<template>
  <a-modal
    :open="open"
    :title="title"
    width="920px"
    :ok-button-props="{ disabled: !canSubmit }"
    :ok-text="activeTab === 'sets' ? `导入命中用例 (${setPreview?.matched_count ?? 0})` : `确认选入 (${selectedCaseIds.length})`"
    @ok="handleOk"
    @cancel="emit('update:open', false)"
  >
    <a-tabs v-model:activeKey="activeTab" size="small">
      <a-tab-pane key="cases" tab="用例库筛选">
        <div class="picker-filters">
          <a-input-search
            v-model:value="filters.search"
            placeholder="搜索编号 / 标题"
            style="width: 220px"
            allow-clear
            @search="loadCases"
          />
          <a-select
            v-model:value="filters.module_id"
            placeholder="所属模块"
            style="width: 160px"
            allow-clear
            @change="loadCases"
          >
            <a-select-option v-for="m in modules" :key="m.id" :value="m.id">
              {{ m.module_name }} ({{ m.case_count }})
            </a-select-option>
          </a-select>
          <a-select
            v-model:value="filters.priority"
            placeholder="优先级"
            style="width: 100px"
            allow-clear
            @change="loadCases"
          >
            <a-select-option value="P0">P0</a-select-option>
            <a-select-option value="P1">P1</a-select-option>
            <a-select-option value="P2">P2</a-select-option>
            <a-select-option value="P3">P3</a-select-option>
          </a-select>
          <a-select
            v-model:value="filters.platform"
            placeholder="端别"
            style="width: 110px"
            allow-clear
            @change="loadCases"
          >
            <a-select-option value="web">Web</a-select-option>
            <a-select-option value="android">Android</a-select-option>
            <a-select-option value="ios">iOS</a-select-option>
            <a-select-option value="api">API</a-select-option>
          </a-select>
          <a-select
            v-model:value="filters.review_status"
            placeholder="评审态"
            style="width: 110px"
            allow-clear
            @change="loadCases"
          >
            <a-select-option value="approved">已评审</a-select-option>
            <a-select-option value="pending">待评审</a-select-option>
          </a-select>
          <a-button @click="loadCases">查询</a-button>
        </div>

        <a-table
          :data-source="cases"
          :columns="columns"
          :loading="loadingCases"
          row-key="id"
          size="small"
          :pagination="{ pageSize: 10, showSizeChanger: false }"
          :row-selection="{
            selectedRowKeys: selectedCaseIds,
            onChange: (keys: any[]) => (selectedCaseIds = keys.map(String)),
          }"
          :scroll="{ y: 360 }"
        >
          <template #bodyCell="{ column, record }">
            <template v-if="column.dataIndex === 'priority'">
              <a-tag :color="record.priority === 'P0' ? 'red' : record.priority === 'P1' ? 'orange' : 'blue'">
                {{ record.priority }}
              </a-tag>
            </template>
            <template v-else-if="column.dataIndex === 'platforms'">
              <a-tag v-for="p in (record.platforms || ['web'])" :key="p" size="small">{{ p }}</a-tag>
            </template>
            <template v-else-if="column.dataIndex === 'review_status'">
              <a-tag :color="record.review_status === 'approved' ? 'green' : record.review_status === 'rejected' ? 'red' : 'default'">
                {{ record.review_status === 'approved' ? '已通过' : record.review_status === 'rejected' ? '已驳回' : '待评审' }}
              </a-tag>
            </template>
          </template>
        </a-table>
      </a-tab-pane>

      <a-tab-pane v-if="allowCaseSetImport" key="sets" tab="📌 回归用例集">
        <a-spin :spinning="loadingSets">
          <a-empty v-if="caseSets.length === 0" description="暂无已保存的动态/静态回归用例集，可在用例库将筛选条件保存为回归集" />
          <div v-else class="sets-grid">
            <div
              v-for="cs in caseSets"
              :key="cs.id"
              class="set-card"
              :class="{ active: selectedSetId === cs.id }"
              @click="handleSelectSet(cs.id)"
            >
              <div class="set-card-head">
                <span class="set-name">{{ cs.name }}</span>
                <a-tag :color="cs.kind === 'filter' ? 'geekblue' : 'purple'">
                  {{ cs.kind === 'filter' ? '动态条件集' : '静态快照集' }}
                </a-tag>
              </div>
              <div class="set-meta">
                <span>作用域：{{ cs.scope === 'shared' ? '团队共享' : '个人私有' }}</span>
                <span v-if="cs.kind === 'snapshot'">固定条目：{{ (cs.case_ids_json || []).length }}</span>
              </div>
            </div>
          </div>

          <div v-if="selectedSetId" class="set-preview-box">
            <a-spin :spinning="previewLoading">
              <div v-if="setPreview" class="preview-summary">
                <span>目标端别：<b>{{ targetPlatform || '全部' }}</b></span>
                <a-tag color="green">实时命中 {{ setPreview.matched_count }} 条有效用例</a-tag>
                <a-tag v-if="setPreview.skipped_count > 0" color="orange">
                  自动跳过 {{ setPreview.skipped_count }} 条（已废弃或不适用当前端别）
                </a-tag>
              </div>
            </a-spin>
          </div>
        </a-spin>
      </a-tab-pane>
    </a-tabs>
  </a-modal>
</template>

<style scoped>
.picker-filters {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
}
.sets-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 10px;
  max-height: 300px;
  overflow-y: auto;
}
.set-card {
  border: 1px solid var(--border-color, #30363d);
  border-radius: 8px;
  padding: 12px;
  cursor: pointer;
  transition: all 0.2s;
}
.set-card:hover {
  border-color: #1677ff;
}
.set-card.active {
  border-color: #1677ff;
  background: rgba(22, 119, 255, 0.08);
}
.set-card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}
.set-name {
  font-weight: 600;
}
.set-meta {
  font-size: 12px;
  opacity: 0.72;
  display: flex;
  gap: 12px;
}
.set-preview-box {
  margin-top: 14px;
  padding: 12px;
  border-radius: 8px;
  background: rgba(22, 119, 255, 0.06);
  border: 1px dashed rgba(22, 119, 255, 0.35);
}
.preview-summary {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
</style>
