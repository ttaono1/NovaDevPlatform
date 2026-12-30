<script setup lang="ts">
/**
 * 新建 / 完整编辑测试用例弹窗（v2.6）
 *
 * - 不再强绑需求文档与项目，支持公共用例、多端标签（Web/Android/iOS/API）、模块节点选择与结构化步骤
 * - 移除了旧版污染全局 AntD 弹窗样式的 :global(...) 规则
 */
import { ref, watch, computed } from 'vue'
import { message } from 'ant-design-vue'
import { PlusOutlined, DeleteOutlined } from '@ant-design/icons-vue'
import { projectApi, requirementDocApi } from '@/api'
import { tmCaseApi, type CaseModuleNode, type CaseStepItem } from '@/api/testManagementApi'
import { requirementApi, type WIRequirementItem } from '@/modules/work-items/api/reqTaskApi'
import { isModuleEnabled } from '@/core/moduleRegistry'

const props = defineProps<{
  open: boolean
  caseId?: string
  initialProjectId?: string | null
  initialRequirementId?: string | null
  initialModuleId?: string | null
  initialFilterModule?: string
  initialDocId?: string | null
  modules?: CaseModuleNode[]
  projects?: any[]
  documents?: any[]
}>()

const emit = defineEmits<{
  (e: 'update:open', val: boolean): void
  (e: 'success', createdOrUpdated?: any): void
}>()

const title = computed(() => (props.caseId ? '编辑测试用例' : '新建测试用例'))
const confirmLoading = ref(false)
const localDocs = ref<any[]>([])
const localProjects = ref<any[]>([])
const localModules = ref<CaseModuleNode[]>([])
const localRequirements = ref<WIRequirementItem[]>([])

const docsList = computed(() =>
  (props.documents?.length ? props.documents : localDocs.value).filter((d: any) => !d.is_folder)
)
const projectsList = computed(() => (props.projects?.length ? props.projects : localProjects.value))
const modulesList = computed(() => (props.modules?.length ? props.modules : localModules.value))

const formRef = ref()
const formState = ref({
  project_id: undefined as string | undefined,
  requirement_id: undefined as string | undefined,
  document_id: undefined as string | undefined,
  module_id: undefined as string | undefined,
  module: '',
  title: '',
  precondition: '',
  priority: 'P2',
  status: 'active',
  review_status: 'pending',
  case_type: '功能测试',
  platforms: ['web'] as string[],
  tags: [] as string[],
  steps_json: [{ step_no: 1, action: '', expected: '' }] as CaseStepItem[],
})

const rules = {
  title: [{ required: true, message: '请输入用例标题', trigger: 'blur' }],
  priority: [{ required: true, message: '请选择优先级', trigger: 'change' }],
}

const platformOptions = [
  { label: 'Web', value: 'web' },
  { label: 'Android', value: 'android' },
  { label: 'iOS', value: 'ios' },
  { label: 'API', value: 'api' },
]

async function ensureLookups() {
  const tasks: Promise<any>[] = []
  if (!props.documents?.length) {
    tasks.push(
      requirementDocApi
        .list()
        .then((res: any) => {
          localDocs.value = Array.isArray(res) ? res : res?.items || []
        })
        .catch(() => {})
    )
  }
  if (!props.projects?.length) {
    tasks.push(
      projectApi
        .list({ limit: 200 })
        .then((res: any) => {
          localProjects.value = Array.isArray(res) ? res : res?.items || []
        })
        .catch(() => {})
    )
  }
  if (!props.modules?.length) {
    tasks.push(
      tmCaseApi
        .listModules()
        .then((res) => {
          localModules.value = res || []
        })
        .catch(() => {})
    )
  }
  if (isModuleEnabled('work_items')) {
    tasks.push(
      requirementApi
        .list({ project_id: formState.value.project_id || props.initialProjectId || undefined, include_tasks: false, limit: 200 })
        .then((res) => {
          localRequirements.value = res.items || []
        })
        .catch(() => {})
    )
  }
  await Promise.all(tasks)
}

watch(
  () => formState.value.project_id,
  (pid, oldPid) => {
    if (!props.open || !isModuleEnabled('work_items')) return
    if (oldPid && pid !== oldPid) {
      formState.value.requirement_id = undefined
    }
    requirementApi
      .list({ project_id: pid || undefined, include_tasks: false, limit: 200 })
      .then((res) => {
        localRequirements.value = res.items || []
      })
      .catch(() => {})
  }
)

async function fetchCaseDetails(id: string) {
  try {
    const res = await tmCaseApi.get(id)
    const steps: CaseStepItem[] =
      Array.isArray(res.steps_json) && res.steps_json.length > 0
        ? res.steps_json.map((s, i) => ({
            step_no: s.step_no || i + 1,
            action: s.action || '',
            expected: s.expected || '',
          }))
        : [
            {
              step_no: 1,
              action: (res.steps || '').replace(/<[^>]+>/g, '').trim(),
              expected: (res.expected_result || '').replace(/<[^>]+>/g, '').trim(),
            },
          ]
    formState.value = {
      project_id: res.project_id || undefined,
      requirement_id: res.requirement_id || undefined,
      document_id: res.document_id || undefined,
      module_id: res.module_id || undefined,
      module: res.module || '',
      title: res.title || '',
      precondition: (res.precondition || '').replace(/<[^>]+>/g, '').trim(),
      priority: res.priority || 'P2',
      status: res.status || 'active',
      review_status: res.review_status || 'pending',
      case_type: res.case_type || '功能测试',
      platforms: res.platforms?.length ? [...res.platforms] : ['web'],
      tags: Array.isArray(res.tags) ? [...res.tags] : [],
      steps_json: steps,
    }
  } catch (e) {
    message.error('获取用例详情失败')
    emit('update:open', false)
  }
}

function addStep() {
  formState.value.steps_json.push({
    step_no: formState.value.steps_json.length + 1,
    action: '',
    expected: '',
  })
}

function removeStep(idx: number) {
  if (formState.value.steps_json.length <= 1) {
    formState.value.steps_json[0] = { step_no: 1, action: '', expected: '' }
    return
  }
  formState.value.steps_json.splice(idx, 1)
  formState.value.steps_json.forEach((s, i) => {
    s.step_no = i + 1
  })
}

watch(
  () => props.open,
  async (val) => {
    if (!val) return
    await ensureLookups()
    if (props.caseId) {
      await fetchCaseDetails(props.caseId)
    } else {
      formState.value = {
        project_id: props.initialProjectId || undefined,
        requirement_id: props.initialRequirementId || undefined,
        document_id: props.initialDocId || undefined,
        module_id: props.initialModuleId || undefined,
        module: props.initialFilterModule || '',
        title: '',
        precondition: '',
        priority: 'P2',
        status: 'active',
        review_status: 'pending',
        case_type: '功能测试',
        platforms: ['web'],
        tags: [],
        steps_json: [{ step_no: 1, action: '', expected: '' }],
      }
    }
  }
)

async function handleOk() {
  try {
    await formRef.value.validate()
    confirmLoading.value = true
    const cleanedSteps = formState.value.steps_json
      .map((s, idx) => ({
        step_no: idx + 1,
        action: (s.action || '').trim(),
        expected: (s.expected || '').trim(),
      }))
      .filter((s) => s.action || s.expected)

    const payload: Record<string, any> = {
      title: formState.value.title.trim(),
      project_id: formState.value.project_id || null,
      requirement_id: formState.value.requirement_id || null,
      document_id: formState.value.document_id || null,
      module_id: formState.value.module_id || null,
      module: formState.value.module?.trim() || undefined,
      precondition: formState.value.precondition || '',
      priority: formState.value.priority,
      status: formState.value.status,
      case_type: formState.value.case_type,
      platforms: formState.value.platforms?.length ? formState.value.platforms : ['web'],
      tags: formState.value.tags || [],
      steps_json: cleanedSteps,
    }
    if (!props.caseId) {
      payload.review_status = formState.value.review_status
    }

    const res = props.caseId
      ? await tmCaseApi.update(props.caseId, payload)
      : await tmCaseApi.create(payload)
    message.success(props.caseId ? '用例已更新' : '用例已创建')
    emit('success', res)
    emit('update:open', false)
  } catch (e: any) {
    if (e?.errorFields) return
    message.error(e?.response?.data?.detail || (props.caseId ? '更新失败' : '创建失败'))
  } finally {
    confirmLoading.value = false
  }
}

function handleCancel() {
  emit('update:open', false)
}
</script>

<template>
  <a-modal
    :open="open"
    :title="title"
    :confirm-loading="confirmLoading"
    width="820px"
    destroy-on-close
    @ok="handleOk"
    @cancel="handleCancel"
  >
    <a-form v-if="open" ref="formRef" :model="formState" :rules="rules" layout="vertical">
      <a-form-item label="用例标题" name="title">
        <a-input v-model:value="formState.title" placeholder="简洁描述验证场景与核心目标..." />
      </a-form-item>

      <a-row :gutter="14">
        <a-col :span="6">
          <a-form-item label="所属项目（可选）">
            <a-select
              v-model:value="formState.project_id"
              placeholder="公共用例（不绑项目）"
              allow-clear
              show-search
              option-filter-prop="label"
            >
              <a-select-option v-for="p in projectsList" :key="p.id" :value="p.id" :label="p.name">
                {{ p.name }}
              </a-select-option>
            </a-select>
          </a-form-item>
        </a-col>
        <a-col :span="6">
          <a-form-item label="关联业务需求 REQ（可选）">
            <a-select
              v-model:value="formState.requirement_id"
              placeholder="关联后自动计入轮次覆盖"
              allow-clear
              show-search
              option-filter-prop="label"
            >
              <a-select-option
                v-for="r in localRequirements"
                :key="r.id"
                :value="r.id"
                :label="`${r.req_code} ${r.title}`"
              >
                {{ r.req_code }} · {{ r.title }}
              </a-select-option>
            </a-select>
          </a-form-item>
        </a-col>
        <a-col :span="6">
          <a-form-item label="所属功能模块（可选）">
            <a-select
              v-model:value="formState.module_id"
              placeholder="选择功能模块"
              allow-clear
              show-search
              option-filter-prop="label"
            >
              <a-select-option v-for="m in modulesList" :key="m.id" :value="m.id" :label="m.module_name">
                {{ m.module_name }}
              </a-select-option>
            </a-select>
          </a-form-item>
        </a-col>
        <a-col :span="6">
          <a-form-item label="关联需求文档（可选）">
            <a-select
              v-model:value="formState.document_id"
              placeholder="可选关联需求文档"
              allow-clear
              show-search
              option-filter-prop="label"
            >
              <a-select-option v-for="d in docsList" :key="d.id" :value="d.id" :label="d.name">
                {{ d.name }}
              </a-select-option>
            </a-select>
          </a-form-item>
        </a-col>
      </a-row>

      <a-row :gutter="14">
        <a-col :span="6">
          <a-form-item label="优先级" name="priority">
            <a-select v-model:value="formState.priority">
              <a-select-option value="P0">P0 (最高)</a-select-option>
              <a-select-option value="P1">P1 (高)</a-select-option>
              <a-select-option value="P2">P2 (中)</a-select-option>
              <a-select-option value="P3">P3 (低)</a-select-option>
            </a-select>
          </a-form-item>
        </a-col>
        <a-col :span="10">
          <a-form-item label="适用端">
            <a-select
              v-model:value="formState.platforms"
              mode="multiple"
              :options="platformOptions"
              placeholder="选择适用端"
            />
          </a-form-item>
        </a-col>
        <a-col :span="8">
          <a-form-item label="用例类型">
            <a-select v-model:value="formState.case_type">
              <a-select-option value="功能测试">功能测试</a-select-option>
              <a-select-option value="冒烟测试">冒烟测试</a-select-option>
              <a-select-option value="边界异常">边界异常</a-select-option>
              <a-select-option value="兼容测试">兼容测试</a-select-option>
              <a-select-option value="性能安全">性能安全</a-select-option>
              <a-select-option value="回归测试">回归测试</a-select-option>
            </a-select>
          </a-form-item>
        </a-col>
      </a-row>

      <a-form-item label="前置条件">
        <a-textarea
          v-model:value="formState.precondition"
          :auto-size="{ minRows: 2, maxRows: 4 }"
          placeholder="例如：已登录普通会员账号，购物车有 1 件有效商品"
        />
      </a-form-item>

      <div class="steps-section-header">
        <span class="steps-title">结构化测试步骤与预期结果</span>
        <a-button size="small" type="dashed" @click="addStep">
          <PlusOutlined /> 增加一步
        </a-button>
      </div>

      <div class="steps-form-list">
        <div v-for="(row, idx) in formState.steps_json" :key="idx" class="step-form-row">
          <span class="step-num">{{ idx + 1 }}</span>
          <a-textarea
            v-model:value="row.action"
            :auto-size="{ minRows: 1, maxRows: 3 }"
            placeholder="操作步骤..."
          />
          <a-textarea
            v-model:value="row.expected"
            :auto-size="{ minRows: 1, maxRows: 3 }"
            placeholder="预期结果..."
          />
          <a-button type="text" danger size="small" @click="removeStep(idx)">
            <DeleteOutlined />
          </a-button>
        </div>
      </div>

      <a-form-item label="标签" style="margin-top: 12px; margin-bottom: 0">
        <a-select
          v-model:value="formState.tags"
          mode="tags"
          placeholder="输入后回车添加标签（如：登录、核心路径、弱网）"
        />
      </a-form-item>
    </a-form>
  </a-modal>
</template>

<style scoped>
.steps-section-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}
.steps-title {
  font-size: 13px;
  font-weight: 600;
}
.steps-form-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 240px;
  overflow-y: auto;
  padding-right: 4px;
}
.step-form-row {
  display: grid;
  grid-template-columns: 24px 1fr 1fr 28px;
  gap: 8px;
  align-items: start;
}
.step-num {
  text-align: center;
  font-size: 12px;
  font-weight: 600;
  opacity: 0.65;
  padding-top: 6px;
}
</style>
