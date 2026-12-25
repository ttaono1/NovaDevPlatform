<!--
  UI 自动化用例步骤表格（内嵌组件，不是弹层）

  参照实施方案里"登录并查看个人资料"那个示例表格的编排方式：一个用例里
  http 步骤（快速造数据）和 ui_action 步骤（走真实 UI 流程）混着写，逐行填，
  不是一步一个弹窗——那样编排一个 5-7 步的用例要点开关掉弹窗 5-7 次，太慢。

  以前是独立的 a-drawer 组件（见 git 历史 UIStepEditor.vue），现在改成纯内容组件，
  嵌进 UICaseManagement.vue 的右侧面板，跟用例基本信息、执行/调试控制在同一屏，
  不需要再开关弹层。

  跟接口测试共用同一套 /test-steps 后端 API，只是这里只暴露 http/ui_action
  两种 step_type 需要的最小字段集（http 只给 method+url+body，没有 headers/
  extractors/断言这些接口测试编辑器里的完整能力——那些需求应该去 ScenarioEditor.vue
  编辑，这里定位是"UI 用例里快速插几个准备数据的接口调用"，不是重做一遍接口编辑器）。
-->
<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { message } from 'ant-design-vue'
import draggable from 'vuedraggable'
import {
  PlusOutlined, DeleteOutlined, ArrowUpOutlined, ArrowDownOutlined, SaveOutlined,
  RobotOutlined, EyeOutlined, PlayCircleOutlined, CheckCircleOutlined, CloseCircleOutlined,
  LoadingOutlined, HolderOutlined,
} from '@ant-design/icons-vue'
import { uiScenarioApi, settingsApi } from '@/api'
import { designFrameApi, comparisonProfileApi } from '@/modules/ui-testing/api/uiComparisonApi'

const props = defineProps<{
  scenarioId: string | null
}>()

const emit = defineEmits<{
  saved: []
}>()

const stepTypeOptions = [
  { label: 'http（接口）', value: 'http' },
  { label: 'ui_action（UI 操作）', value: 'ui_action' },
]

// action_hint 决定这一步具体是什么动作，跟自然语言 instruction 配合使用，
// 不是取代 instruction——见实施方案 7.2 节
const actionHintOptions = [
  { label: 'navigate 打开页面（保持登录态）', value: 'navigate' },
  { label: 'clear_storage 打开页面（重置/清空登录态）', value: 'clear_storage' },
  { label: 'tap 点击', value: 'tap' },
  { label: 'input 输入', value: 'input' },
  { label: 'scroll 滚动', value: 'scroll' },
  { label: 'swipe 滑动', value: 'swipe' },
  { label: 'wait 等待', value: 'wait' },
  { label: 'assert AI 视觉断言', value: 'assert' },
  { label: 'assert_visual_precision 设计稿精确比对', value: 'assert_visual_precision' },
  { label: 'upload 文件上传', value: 'upload' },
  { label: 'auto 复合动作（AI自动规划，可含滚动查找）', value: 'auto' },
]

const httpMethodOptions = ['GET', 'POST', 'PUT', 'DELETE', 'PATCH'].map(m => ({ label: m, value: m }))

const needsValue = (hint: string) => ['navigate', 'clear_storage', 'input', 'wait', 'upload'].includes(hint)
const valuePlaceholder = (hint: string) => hint === 'upload'
  ? 'Worker 机器上的本地文件绝对路径，如 /home/xxx/test.stl（不是你自己电脑上的路径）'
  : 'URL / 输入内容 / 秒数'

// 表格里一行的本地编辑态形状（跟后端 TestStep 字段解耦，保存时再拼装成
// 各 step_type 对应的 step_config），id 为空表示这是本地新增、还没落库的行
interface StepRow {
  _key: string
  id: string | null
  name: string
  step_type: 'http' | 'ui_action'
  // ui_action 字段
  instruction: string
  action_hint: string
  value: string
  design_frame_id: string | undefined
  comparison_profile_id: string | undefined
  // http 字段
  method: string
  url: string
  body: string
}

function emptyRow(step_type: StepRow['step_type'] = 'ui_action'): StepRow {
  return {
    _key: 'row_' + Math.random().toString(36).substring(2, 9),
    id: null,
    name: '',
    step_type,
    instruction: '',
    action_hint: 'tap',
    value: '',
    design_frame_id: undefined,
    comparison_profile_id: undefined,
    method: 'POST',
    url: '',
    body: '',
  }
}

function rowFromStep(step: any): StepRow {
  const cfg = step.step_config || {}
  return {
    _key: step.id || ('row_' + Math.random().toString(36).substring(2, 9)),
    id: step.id,
    name: step.name || '',
    step_type: step.step_type,
    instruction: cfg.instruction || '',
    action_hint: cfg.action_hint || 'tap',
    value: cfg.value || '',
    design_frame_id: cfg.design_frame_id || undefined,
    comparison_profile_id: cfg.comparison_profile_id || undefined,
    method: cfg.method || 'POST',
    url: cfg.url || '',
    body: cfg.body ? (typeof cfg.body === 'string' ? cfg.body : JSON.stringify(cfg.body, null, 2)) : '',
  }
}

// ============ 步骤列表 ============
const loading = ref(false)
const saving = ref(false)
const rows = ref<StepRow[]>([])

async function loadSteps() {
  if (!props.scenarioId) {
    rows.value = []
    return
  }
  loading.value = true
  try {
    const steps: any[] = (await uiScenarioApi.getSteps(props.scenarioId)) || []
    rows.value = steps
      .slice()
      .sort((a, b) => (a.order_index ?? 0) - (b.order_index ?? 0))
      .map(rowFromStep)
  } catch {
    message.error('加载步骤失败')
  } finally {
    loading.value = false
  }
}

// 选中的用例变了，表格跟着重新加载——这是内嵌组件跟以前抽屉版本的关键区别，
// 不需要外部手动调用，watch scenarioId 自动联动
watch(() => props.scenarioId, loadSteps, { immediate: true })

defineExpose({ loadSteps })

const designFrameOptions = ref<{ label: string; value: string }[]>([])
async function loadDesignFrames() {
  if (designFrameOptions.value.length) return
  try {
    const frames: any[] = await designFrameApi.list({ only_latest: true }) as any
    designFrameOptions.value = (frames || []).map((f: any) => ({ label: f.frame_name, value: f.id }))
  } catch {
    // 设计稿画板列表加载失败不影响其他 action_hint 的行编辑，静默即可
  }
}
loadDesignFrames()

// 容差规则模板——不选就是后端 _run_design_comparison 兜底用 DEFAULT_PROFILES["standard"]，
// 跟"UI 比对"独立模块用的是同一套模板（见 app/services/ui_comparison/scorer.py）
const comparisonProfileOptions = ref<{ label: string; value: string }[]>([])
async function loadComparisonProfiles() {
  if (comparisonProfileOptions.value.length) return
  try {
    const profiles: any[] = await comparisonProfileApi.list() as any
    comparisonProfileOptions.value = (profiles || []).map((p: any) => ({ label: p.name, value: p.id }))
  } catch {
    // 容差规则列表加载失败不影响其他 action_hint 的行编辑，静默即可
  }
}
loadComparisonProfiles()

// ============ 行操作（本地编辑，不逐行调接口——点"保存全部"才落库）============
function addRow(step_type: StepRow['step_type'] = 'ui_action') {
  rows.value.push(emptyRow(step_type))
}

// ============ AI 生成步骤——生成结果不落库，追加进本地 rows 当预览态，用户在原有
// 表格里编辑/调整/删除，跟手写行没有区别，确认后点"保存全部"才真正落库，不单独做
// 一套预览确认 UI ============
// 模型/提示词选择跟 AIScenarioGenerateModal.vue（"AI 快速新建场景"）同一套约定：
// 模型默认取 is_default_generate 标记的那个，没有就用列表第一个；提示词按
// type=ui_generate_steps 精确过滤（不是按 category——那个 category 是从旧的
// type=ui_automation 提示词沿用下来的，混着筛选会把不相关的提示词也列出来），
// 默认选 is_default 的一条。
const aiGenModalVisible = ref(false)
const aiGenLoading = ref(false)
const aiGenDescription = ref('')
const aiGenTargetUrl = ref('')
const aiGenPreviewVisible = ref(false)
const availableModels = ref<any[]>([])
const availablePrompts = ref<any[]>([])
const aiGenModelId = ref<string | undefined>(undefined)
const aiGenPromptId = ref<string | undefined>(undefined)
const GEN_STEPS_PROMPT_TYPE = 'ui_generate_steps'

const selectedPromptContent = computed(() =>
  availablePrompts.value.find(p => p.id === aiGenPromptId.value)?.content || ''
)

async function loadAiGenOptions() {
  if (availableModels.value.length && availablePrompts.value.length) return
  try {
    const [models, prompts]: [any[], any[]] = await Promise.all([
      settingsApi.listAiModels(),
      settingsApi.listPrompts(),
    ])
    availableModels.value = models
    aiGenModelId.value = (models.find((m: any) => m.is_default_generate) || models[0])?.id
    availablePrompts.value = prompts.filter((p: any) => p.type === GEN_STEPS_PROMPT_TYPE)
    aiGenPromptId.value = (
      availablePrompts.value.find((p: any) => p.is_default) || availablePrompts.value[0]
    )?.id
  } catch {
    // 选不到就不传，后端会走自己的默认降级逻辑（默认生成模型 / type=ui_generate_steps 系统模板）
  }
}

function openAiGenModal() {
  aiGenDescription.value = ''
  aiGenTargetUrl.value = ''
  aiGenModalVisible.value = true
  loadAiGenOptions()
}

async function handleAiGenerate() {
  if (!aiGenDescription.value.trim()) {
    message.warning('请先描述测试目标')
    return
  }
  aiGenLoading.value = true
  try {
    const res: any = await uiScenarioApi.generateSteps({
      description: aiGenDescription.value.trim(),
      target_url: aiGenTargetUrl.value.trim() || undefined,
      model_id: aiGenModelId.value,
      prompt_id: aiGenPromptId.value,
    })
    const generated: any[] = res.steps || []
    if (!generated.length) {
      message.warning('AI 没有生成出可用的步骤，换个描述再试一次')
      return
    }
    for (const s of generated) {
      const row = emptyRow('ui_action')
      row.name = s.name || ''
      row.action_hint = s.action_hint
      row.instruction = s.instruction
      row.value = s.value || ''
      rows.value.push(row)
    }
    message.success(`已生成 ${generated.length} 个步骤，追加到表格末尾，检查无误后点"保存全部"`)
    if (res.warnings?.length) {
      message.warning(`有 ${res.warnings.length} 项因格式不合法被跳过`)
    }
    aiGenModalVisible.value = false
  } catch (e: any) {
    message.error('AI 生成失败: ' + (e?.response?.data?.detail || e?.message || ''))
  } finally {
    aiGenLoading.value = false
  }
}

function removeRow(index: number) {
  rows.value.splice(index, 1)
}

function moveRow(index: number, direction: -1 | 1) {
  const target = index + direction
  if (target < 0 || target >= rows.value.length) return
  const tmp = rows.value[index]
  rows.value[index] = rows.value[target]
  rows.value[target] = tmp
}

function validateRows(): string | null {
  for (let i = 0; i < rows.value.length; i++) {
    const r = rows.value[i]
    const no = i + 1
    if (r.step_type === 'ui_action') {
      if (!r.instruction.trim()) return `第 ${no} 行：请填写自然语言操作指令`
      if (r.action_hint === 'assert_visual_precision' && !r.design_frame_id) {
        return `第 ${no} 行：设计稿精确比对需要绑定一个画板`
      }
    } else {
      if (!r.url.trim()) return `第 ${no} 行：请填写接口 URL`
    }
  }
  return null
}

function buildStepConfig(row: StepRow): Record<string, any> {
  if (row.step_type === 'http') {
    const cfg: Record<string, any> = { type: 'http', method: row.method, url: row.url }
    if (row.body.trim()) {
      try {
        cfg.body = JSON.parse(row.body)
      } catch {
        cfg.body = row.body // 不是合法 JSON 就当纯文本传，后端 body_type 用 json 时会原样存
      }
    }
    return cfg
  }
  const cfg: Record<string, any> = {
    type: 'ui_action',
    instruction: row.instruction,
    action_hint: row.action_hint,
  }
  if (needsValue(row.action_hint) && row.value) cfg.value = row.value
  if (row.action_hint === 'assert_visual_precision' && row.design_frame_id) cfg.design_frame_id = row.design_frame_id
  if (row.action_hint === 'assert_visual_precision' && row.comparison_profile_id) cfg.comparison_profile_id = row.comparison_profile_id
  return cfg
}

function buildStepName(row: StepRow): string {
  if (row.name) return row.name
  if (row.step_type === 'http') return `${row.method} ${row.url}`.slice(0, 50)
  return row.instruction.slice(0, 50)
}

// ============ 保存全部（新增/更新/删除一次性提交）============
const runningStepId = ref<string | null>(null)
const stepExecutionResults = ref<Record<string, any>>({})

async function handleRunSingleStep(row: StepRow, index: number) {
  if (!props.scenarioId) {
    message.warning('请先保存场景基本信息后再进行单步调试')
    return
  }
  // 单步调试前自动落库保存表格中编辑的最新步骤，确保调试执行的是输入框里最新填写的文本指令
  await handleSaveAll()
  if (!row.id) {
    message.warning('该步骤未保存成功，无法调试')
    return
  }
  runningStepId.value = row.id
  try {
    message.info(`正在执行第 ${index + 1} 步调试...`)
    const res: any = await uiScenarioApi.executeSingleStep(props.scenarioId, row.id)
    stepExecutionResults.value[row.id] = res
    if (res.success) {
      message.success(`步骤 ${index + 1}「${row.name || row.instruction || row.url}」调试通过！`)
    } else {
      message.error(`步骤 ${index + 1} 调试失败: ${res.error_message || '未知错误'}`)
    }
  } catch (err: any) {
    message.error('单步调试执行出错: ' + (err?.response?.data?.detail || err?.message || ''))
  } finally {
    runningStepId.value = null
  }
}

async function handleSaveAll() {
  if (!props.scenarioId) return
  const err = validateRows()
  if (err) {
    message.warning(err)
    return
  }

  saving.value = true
  try {
    // 先删掉本地已经移除的行（原来有 id、现在 rows 里找不到了）
    const originalSteps: any[] = (await uiScenarioApi.getSteps(props.scenarioId)) || []
    const keptIds = new Set(rows.value.map(r => r.id).filter(Boolean))
    const removed = originalSteps.filter((s: any) => !keptIds.has(s.id))
    for (const s of removed) {
      await uiScenarioApi.deleteStep(s.id)
    }

    // 再按当前行顺序逐一创建/更新（order_index 直接用数组下标，保证跟界面顺序一致）
    for (let i = 0; i < rows.value.length; i++) {
      const row = rows.value[i]
      const payload: Record<string, any> = {
        scenario_id: props.scenarioId,
        name: buildStepName(row),
        step_type: row.step_type,
        is_enabled: true,
        order_index: i,
        step_config: buildStepConfig(row),
        extractors: [],
        assertions: [],
      }
      // TestStep.timeout_seconds 默认 30 秒，是给普通接口请求设计的——Midscene
      // 视觉调用官方自己说"比传统脚本慢 3-10 倍"，随便一步就可能超过 30 秒，之前
      // 没在这里覆盖导致 ui_action 步骤经常被 engine.py 外层的 30 秒超时提前打断，
      // 页面上看起来像"卡住"（其实是被强制取消了）。跟 UIActionRunner 内部等待
      // Worker 回调的默认超时（120s，见 runner.py::DEFAULT_WAIT_TIMEOUT_SECONDS）
      // 保持一致，不然外层超时比内层还短，内层的超时永远没机会生效
      if (row.step_type === 'ui_action') payload.timeout_seconds = 120
      if (row.id) {
        await uiScenarioApi.updateStep(row.id, payload)
      } else {
        const created: any = await uiScenarioApi.createStep(payload)
        row.id = created.id
      }
    }

    message.success(`已保存 ${rows.value.length} 个步骤`)
    emit('saved')
    await loadSteps()
  } catch (e: any) {
    message.error('保存失败: ' + (e?.response?.data?.detail || e?.message || ''))
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div class="step-table-wrap">
    <div class="toolbar">
      <a-space>
        <a-button size="small" @click="addRow('http')"><PlusOutlined /> 加一行 http</a-button>
        <a-button size="small" @click="addRow('ui_action')"><PlusOutlined /> 加一行 ui_action</a-button>
        <a-button size="small" @click="openAiGenModal"><RobotOutlined /> AI 生成步骤</a-button>
      </a-space>
      <a-button type="primary" size="small" :loading="saving" @click="handleSaveAll"><SaveOutlined /> 保存全部</a-button>
    </div>

    <a-spin :spinning="loading">
      <a-empty v-if="!rows.length && !loading" description="暂无步骤，点上面「加一行」开始编排" />

      <table v-else class="step-table">
        <thead>
          <tr>
            <th style="width: 32px"></th>
            <th style="width: 32px">#</th>
            <th style="width: 130px">step_type</th>
            <th>instruction / URL</th>
            <th style="width: 150px">action_hint / method</th>
            <th style="width: 180px">value / body</th>
            <th style="width: 90px">操作</th>
          </tr>
        </thead>
        <draggable
          v-model="rows"
          item-key="_key"
          tag="tbody"
          handle=".drag-handle"
          ghost-class="drag-ghost"
        >
          <template #item="{ element: row, index }">
            <tr :key="row._key">
              <td class="drag-handle" title="按住拖拽快速调整步骤顺序">
                <HolderOutlined style="cursor: grab; color: #8c8c8c; font-size: 14px;" />
              </td>
              <td class="row-index">
                <span>{{ index + 1 }}</span>
                <span v-if="row.id && stepExecutionResults[row.id]">
                  <CheckCircleOutlined v-if="stepExecutionResults[row.id].success" style="color: #52c41a; margin-left: 4px;" title="单步调试成功" />
                  <CloseCircleOutlined v-else style="color: #ff4d4f; margin-left: 4px;" :title="`单步调试失败: ${stepExecutionResults[row.id].error_message || ''}`" />
                </span>
              </td>

              <td>
                <a-select v-model:value="row.step_type" :options="stepTypeOptions" size="small" style="width: 100%" />
              </td>

              <!-- ui_action: 自然语言指令 / http: URL -->
              <td>
                <a-input
                  v-if="row.step_type === 'ui_action'"
                  v-model:value="row.instruction"
                  size="small"
                  placeholder="例：点击登录按钮 / 在用户名输入框填入 {{test_username}}"
                />
                <a-input
                  v-else
                  v-model:value="row.url"
                  size="small"
                  placeholder="https://api.example.com/xxx（支持 {{变量}}）"
                />
              </td>

              <!-- ui_action: action_hint / http: method -->
              <td>
                <a-select
                  v-if="row.step_type === 'ui_action'"
                  v-model:value="row.action_hint"
                  :options="actionHintOptions"
                  size="small"
                  style="width: 100%"
                />
                <a-select
                  v-else
                  v-model:value="row.method"
                  :options="httpMethodOptions"
                  size="small"
                  style="width: 100%"
                />
              </td>

              <!-- ui_action: value（含设计稿绑定）/ http: body -->
              <td>
                <template v-if="row.step_type === 'ui_action'">
                  <div v-if="row.action_hint === 'assert_visual_precision'" class="visual-precision-fields">
                    <a-select
                      v-model:value="row.design_frame_id"
                      :options="designFrameOptions"
                      size="small"
                      style="width: 100%"
                      placeholder="绑定设计稿画板"
                      show-search
                      :filter-option="(input: string, option: any) => option.label.toLowerCase().includes(input.toLowerCase())"
                    />
                    <a-select
                      v-model:value="row.comparison_profile_id"
                      :options="comparisonProfileOptions"
                      size="small"
                      style="width: 100%"
                      placeholder="容差规则（不选用默认）"
                      allow-clear
                      show-search
                      :filter-option="(input: string, option: any) => option.label.toLowerCase().includes(input.toLowerCase())"
                    />
                  </div>
                  <a-input
                    v-else-if="needsValue(row.action_hint)"
                    v-model:value="row.value"
                    size="small"
                    :placeholder="valuePlaceholder(row.action_hint)"
                  />
                  <span v-else class="cell-placeholder">—</span>
                </template>
                <a-textarea
                  v-else
                  v-model:value="row.body"
                  size="small"
                  :auto-size="{ minRows: 1, maxRows: 3 }"
                  placeholder='可选，JSON，如 {"username":"{{test_username}}"}'
                />
              </td>

              <td class="row-actions">
                <a
                  class="run-step"
                  :title="runningStepId === row.id ? '调试执行中...' : '单步调试此步骤'"
                  :style="{ color: runningStepId === row.id ? '#1890ff' : '#52c41a' }"
                  @click="handleRunSingleStep(row, index)"
                >
                  <LoadingOutlined v-if="runningStepId === row.id" />
                  <PlayCircleOutlined v-else />
                </a>
                <a @click="moveRow(index, -1)" title="上移"><ArrowUpOutlined /></a>
                <a @click="moveRow(index, 1)" title="下移"><ArrowDownOutlined /></a>
                <a class="danger" @click="removeRow(index)" title="删除"><DeleteOutlined /></a>
              </td>
            </tr>
          </template>
        </draggable>
      </table>

      <p v-if="rows.length" class="hint">
        步骤名称自动取指令/URL 前 50 字，快速编排模式下不单独填名称。
      </p>
    </a-spin>

    <a-modal
      v-model:open="aiGenModalVisible"
      title="AI 生成步骤"
      :confirm-loading="aiGenLoading"
      @ok="handleAiGenerate"
    >
      <p class="ai-gen-hint">
        用自然语言描述测试目标，AI 会生成一组步骤追加到表格末尾（不会覆盖已有步骤），
        生成之后还能像手写步骤一样编辑/调整/删除，确认无误再点"保存全部"。生成的步骤不含
        「设计稿精确比对」类型，这类步骤需要绑定具体画板，请自己手动添加。
      </p>
      <a-form layout="vertical">
        <a-form-item label="测试目标" required>
          <a-textarea
            v-model:value="aiGenDescription"
            placeholder="如：打开首页，点击登录按钮，输入用户名密码后提交，断言页面显示登录成功"
            :auto-size="{ minRows: 3, maxRows: 6 }"
          />
        </a-form-item>
        <a-form-item label="目标页面 URL（可选）">
          <a-input v-model:value="aiGenTargetUrl" placeholder="https://example.com" style="font-family: monospace" />
        </a-form-item>
        <a-row :gutter="12">
          <a-col :span="12">
            <a-form-item label="AI 大模型">
              <a-select v-model:value="aiGenModelId" placeholder="默认生成模型" allow-clear style="width: 100%">
                <a-select-option v-for="m in availableModels" :key="m.id" :value="m.id">{{ m.name }}</a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
          <a-col :span="12">
            <a-form-item label="提示词模板">
              <a-select v-model:value="aiGenPromptId" placeholder="系统默认模板" allow-clear style="width: 100%">
                <a-select-option v-for="p in availablePrompts" :key="p.id" :value="p.id">{{ p.name }}</a-select-option>
              </a-select>
            </a-form-item>
          </a-col>
        </a-row>
        <a-button
          v-if="selectedPromptContent"
          type="link"
          size="small"
          style="padding: 0; margin-bottom: 8px"
          @click="aiGenPreviewVisible = !aiGenPreviewVisible"
        >
          <EyeOutlined /> {{ aiGenPreviewVisible ? '收起提示词预览' : '预览提示词内容' }}
        </a-button>
        <a-textarea
          v-if="aiGenPreviewVisible"
          :value="selectedPromptContent"
          readonly
          :auto-size="{ minRows: 4, maxRows: 10 }"
          class="prompt-preview"
        />
      </a-form>
    </a-modal>
  </div>
</template>

<style lang="less" scoped>
.step-table-wrap {
  height: 100%;
}

.visual-precision-fields {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 12px;
}

.step-table {
  width: 100%;
  border-collapse: collapse;
}

.step-table th {
  text-align: left;
  font-size: 12px;
  color: #8c8c8c;
  font-weight: 500;
  padding: 6px 8px;
  border-bottom: 1px solid #303030;
}

.step-table td {
  padding: 6px 8px;
  vertical-align: top;
  border-bottom: 1px solid #262626;
}

.row-index {
  color: #8c8c8c;
  text-align: center;
  padding-top: 10px !important;
}

.cell-placeholder {
  color: #595959;
  display: inline-block;
  padding-top: 4px;
}

.drag-handle {
  text-align: center;
  user-select: none;
  &:hover {
    color: #1890ff !important;
  }
}

.drag-ghost {
  opacity: 0.45;
  background: #2b2d33 !important;
}

.row-actions {
  white-space: nowrap;
  padding-top: 8px !important;

  a {
    margin-right: 8px;
    color: rgba(255, 255, 255, 0.65);

    &:hover { color: #1890ff; }
    &.danger:hover { color: #ff4d4f; }
  }
}

.hint {
  font-size: 12px;
  color: #8c8c8c;
  margin-top: 12px;
}

.ai-gen-hint {
  font-size: 12px;
  color: #8c8c8c;
  line-height: 1.6;
  margin-bottom: 12px;
}

.prompt-preview {
  font-family: monospace;
  font-size: 12px;
  color: #8c8c8c;
}
</style>
