<!--
执行自愈诊断/审批面板。

MVP 范围说明:AI 建议的补丁以可编辑的 JSON 文本框形式承载 {step_config, assertions, extractors}
三个并列字段(而不是完整复刻 ScenarioEditor.vue 那套多协议步骤表单),用户在此基础上直接编
辑、调试试跑、确认合并——仍然满足"可编辑，不是只读diff"的设计要求(含断言/提取器修改，不
只是请求配置)，后续如需要更友好的表单化编辑，可以把 JSON 文本框换成 ScenarioEditor 的
stepForm 组件，不影响本组件对外的 approve/verify 接口调用方式。

人工审批是唯一最后防线:所有写库动作只发生在用户点击"确认合并"时。
-->
<script setup lang="ts">
import { ref, watch } from 'vue'
import { message, Modal } from 'ant-design-vue'
import { selfHealingApi } from '@/modules/api-testing/api/apiTestApi'
import AiParseFallbackModal from '@/components/api-test/AiParseFallbackModal.vue'

const props = defineProps<{
  open: boolean
  executionId: string
  /** 传入则是"单独诊断"这一个/几个失败步骤;不传则是"批量诊断"本次执行所有失败 */
  stepIds?: string[]
  /** 计划执行时,单独诊断某个失败步骤所属的具体场景id(单场景执行不需要传) */
  scenarioId?: string
}>()
const emit = defineEmits<{ (e: 'update:open', v: boolean): void; (e: 'merged'): void }>()

// 选模型+选/预览提示词复用统一组件(AiParseFallbackModal),不单独维护一套模型下拉框——
// 用户能看到自愈诊断实际用的是哪个提示词模板(type=self_healing_diagnose),也能预览/临时编辑
const fallbackModalOpen = ref(false)
const diagnosing = ref(false)
const attempt = ref<any>(null)
const diagnoses = ref<any[]>([])
const currentSteps = ref<Record<string, any>>({})
// {step_id: 用户编辑中的 {step_config, assertions, extractors} JSON 文本}
const draftConfigText = ref<Record<string, string>>({})
const verifyLoading = ref<Record<string, boolean>>({})
const verifyResults = ref<Record<string, any>>({})
const approving = ref(false)
const approvingOne = ref<Record<string, boolean>>({})
const rejecting = ref(false)
const syncingAsset = ref<Record<string, boolean>>({})
const revalidating = ref(false)
const revalidateResult = ref<any>(null)

function resetState() {
  attempt.value = null
  diagnoses.value = []
  currentSteps.value = {}
  draftConfigText.value = {}
  verifyResults.value = {}
  revalidateResult.value = null
}

// 诊断结果已经落库(self_healing_attempts),不是每次打开面板都要重新调AI——按当前
// 诊断范围(stepIds)找最近一条已有记录直接展示,用户需要新意见时再点"重新诊断"手动触发
function findExistingAttempt(list: any[], stepIds?: string[]) {
  // is_batch 是后端创建记录时就明确写死的标记(不传step_ids请求=批量,传了=单独),不能靠
  // target_step_ids数组长度反推——单独诊断也可能一次选中多个步骤,批量诊断在只有1个
  // 失败时数组长度也可能是1,两种情况数量上区分不开,必须靠这个显式字段
  if (!stepIds || !stepIds.length) {
    return list.find((a) => a.is_batch) || null
  }
  return list.find((a) => !a.is_batch && (a.target_step_ids || []).some((id: string) => stepIds.includes(id))) || null
}

async function loadExistingResult(existing: any) {
  attempt.value = existing
  if (existing.status === 'diagnosing') {
    diagnosing.value = true
    pollDiagnosis(existing.id)
    return
  }
  if (existing.status === 'failed') return
  const data: any = await selfHealingApi.getDiff(existing.id)
  diagnoses.value = data.diagnoses || []
  currentSteps.value = data.current_steps || {}
  fillDraftConfigs()
}

async function checkExisting() {
  try {
    const list: any = await selfHealingApi.listAttempts(props.executionId)
    const existing = findExistingAttempt(list || [], props.stepIds)
    if (existing) await loadExistingResult(existing)
  } catch {
    // 查询已有诊断记录失败不阻塞面板打开,用户仍可以点"开始诊断"
  }
}

watch(() => props.open, (v) => {
  if (v) {
    resetState()
    checkExisting()
  } else {
    stopPolling()
  }
})

// AI诊断调用耗时不可控(尤其推理模型的思维链),后端已经把这个调用放到后台任务里做,
// /diagnose 立即返回一条 status='diagnosing' 的占位记录——这里轮询直到状态变化,
// 不能同步等待接口返回(会撞上前端axios默认30s超时,之前就是这样报错的)
let pollTimer: ReturnType<typeof setTimeout> | null = null

function stopPolling() {
  if (pollTimer) { clearTimeout(pollTimer); pollTimer = null }
}

async function pollDiagnosis(attemptId: string) {
  try {
    const data: any = await selfHealingApi.getDiff(attemptId)
    attempt.value = data.attempt
    if (data.attempt.status === 'diagnosing') {
      pollTimer = setTimeout(() => pollDiagnosis(attemptId), 2000)
      return
    }
    diagnosing.value = false
    if (data.attempt.status === 'failed') {
      message.error('诊断失败: ' + ((data.attempt.patch_json || {}).error || '未知错误'))
      return
    }
    diagnoses.value = data.diagnoses || []
    currentSteps.value = data.current_steps || {}
    fillDraftConfigs()
    message.success('诊断完成')
  } catch (e: any) {
    diagnosing.value = false
    message.error('诊断失败: ' + (e.response?.data?.detail || e.message))
  }
}

async function handleDiagnoseConfirm(payload: { modelId: string; promptContent: string }) {
  fallbackModalOpen.value = false
  diagnosing.value = true
  try {
    const result: any = await selfHealingApi.diagnose(props.executionId, {
      model_id: payload.modelId,
      prompt_content: payload.promptContent,
      scenario_id: props.scenarioId,
      step_ids: props.stepIds,
    })
    attempt.value = result
    pollDiagnosis(result.id)
  } catch (e: any) {
    diagnosing.value = false
    message.error('诊断失败: ' + (e.response?.data?.detail || e.message))
  }
}

function fillDraftConfigs() {
  for (const d of diagnoses.value) {
    const currentStep = currentSteps.value[d.step_id] || {}
    // 优先使用后端自愈引擎生成的完整结构化草稿(含 step_config/assertions/extractors/pre_script)，
    // 回退时再按单路径 update_request_field 应用 patch.json_path，兼容历史或仅单字段补丁。
    let draft: Record<string, any>
    if (d.suggested_draft && typeof d.suggested_draft === 'object') {
      draft = {
        step_config: d.suggested_draft.step_config
          ? JSON.parse(JSON.stringify(d.suggested_draft.step_config))
          : { ...(currentStep.step_config || {}) },
        assertions: d.suggested_draft.assertions ?? currentStep.assertions ?? [],
        extractors: d.suggested_draft.extractors ?? currentStep.extractors ?? [],
      }
      if (d.suggested_draft.pre_script !== undefined) {
        draft.pre_script = d.suggested_draft.pre_script
      }
    } else {
      draft = {
        step_config: { ...(currentStep.step_config || {}) },
        assertions: currentStep.assertions ?? [],
        extractors: currentStep.extractors ?? [],
      }
      const patch = d.patch
      if (patch && patch.field === 'update_request_field' && patch.json_path) {
        draft.step_config = applyJsonPathSet(draft.step_config, patch.json_path, patch.new_value)
      }
    }
    draftConfigText.value[d.step_id] = JSON.stringify(draft, null, 2)
    if (d.verify_preview && !verifyResults.value[d.step_id]) {
      verifyResults.value[d.step_id] = d.verify_preview
    }
  }
}

function applyJsonPathSet(obj: any, path: string, value: any) {
  // 极简 $.a.b.c 路径写入,够用即可,不追求完整JSONPath语法支持
  try {
    const keys = path.replace(/^\$\.?/, '').split('.').filter(Boolean)
    const clone = JSON.parse(JSON.stringify(obj))
    let cur = clone
    for (let i = 0; i < keys.length - 1; i++) {
      if (typeof cur[keys[i]] !== 'object' || cur[keys[i]] === null) cur[keys[i]] = {}
      cur = cur[keys[i]]
    }
    if (keys.length) cur[keys[keys.length - 1]] = value
    return clone
  } catch {
    return obj
  }
}

const failureTypeConfig: Record<string, { color: string; text: string }> = {
  server_bug: { color: 'red', text: '真实服务端Bug(不生成补丁)' },
  env_issue: { color: 'orange', text: '环境问题(不生成补丁)' },
  platform_case: { color: 'blue', text: '用例问题' },
  platform_data: { color: 'purple', text: '数据问题' },
  unknown: { color: 'default', text: '证据不足' },
}

// 手动改草稿JSON时容易漏掉必填字段——之前完全没校验,漏了的字段会一路无声地合并进TestStep、
// 同步进资产库。断言的合法形态不止一种:TestStep里实际落库的是{assertion_type, path, operator,
// expected}(ScenarioEditor.vue保存步骤时就是转成这个形状),手动录入的旧数据可能是{field, type,
// operator, expected}——两种后端执行引擎(runners.py)都认,所以这里也必须两种都接受,只要
// operator齐全、且assertion_type/type/field/path 至少有一个能定位到"断言的是哪个字段"就算合法。
// 之前误把 field 当唯一合法key,会把 path 类型的合法断言也拦下来,已经改成两种都认。
function validateDraft(draft: any): string | null {
  const assertions = draft?.assertions
  if (Array.isArray(assertions)) {
    for (let i = 0; i < assertions.length; i++) {
      const a = assertions[i]
      const hasTarget = a?.assertion_type || a?.type || a?.field || a?.path
      if (!hasTarget || !a?.operator) {
        return `第 ${i + 1} 条断言缺少定位字段(field/path/assertion_type三选一)或"运算符",请检查`
      }
    }
  }
  const extractors = draft?.extractors
  if (Array.isArray(extractors)) {
    for (let i = 0; i < extractors.length; i++) {
      const e = extractors[i]
      if (!e?.name || !e?.source || !e?.expression) {
        return `第 ${i + 1} 条变量提取缺少"变量名"/"来源"/"提取表达式",请检查`
      }
    }
  }
  return null
}

function parseDraft(stepId: string): any | null {
  let draft: any
  try {
    draft = JSON.parse(draftConfigText.value[stepId] || '{}')
  } catch {
    message.error('该步骤的配置不是合法JSON,请检查')
    return null
  }
  const validationError = validateDraft(draft)
  if (validationError) {
    message.error(validationError)
    return null
  }
  return draft
}

async function handleVerify(stepId: string) {
  const draft = parseDraft(stepId)
  if (draft === null) return
  verifyLoading.value[stepId] = true
  try {
    const result: any = await selfHealingApi.verify(attempt.value.id, { step_overrides: { [stepId]: draft } })
    verifyResults.value[stepId] = result
  } catch (e: any) {
    message.error('调试试跑失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    verifyLoading.value[stepId] = false
  }
}

function isMerged(stepId: string): boolean {
  return !!(attempt.value?.merged_step_ids || []).includes(stepId)
}

// 批量诊断出多条失败时,支持只合并其中一条(先合并已经调试试跑通过的,没修好的留到下一轮),
// 不强制要求"全部合并"——后端 /approve 会跳过已经合并过的step,幂等安全
async function handleApproveOne(stepId: string) {
  const draft = parseDraft(stepId)
  if (draft === null) return
  approvingOne.value[stepId] = true
  try {
    const result: any = await selfHealingApi.approve(attempt.value.id, { step_overrides: { [stepId]: draft } })
    attempt.value = result.attempt
    message.success('该条已合并,场景配置已更新并生成新版本')
    emit('merged')
  } catch (e: any) {
    message.error('合并失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    approvingOne.value[stepId] = false
  }
}

async function handleApprove() {
  const stepOverrides: Record<string, any> = {}
  for (const d of diagnoses.value) {
    if (!d.patch || isMerged(d.step_id)) continue // server_bug/env_issue/unknown没有补丁,已合并过的跳过
    const draft = parseDraft(d.step_id)
    if (draft === null) return
    stepOverrides[d.step_id] = draft
  }
  if (Object.keys(stepOverrides).length === 0) {
    message.warning('没有待合并的补丁了')
    return
  }
  approving.value = true
  try {
    const result: any = await selfHealingApi.approve(attempt.value.id, { step_overrides: stepOverrides })
    attempt.value = result.attempt
    message.success('已合并,场景配置已更新并生成新版本')
    emit('merged')
  } catch (e: any) {
    message.error('合并失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    approving.value = false
  }
}

async function handleReject() {
  rejecting.value = true
  try {
    await selfHealingApi.reject(attempt.value.id)
    message.success('已拒绝')
    attempt.value.status = 'rejected'
  } catch (e: any) {
    message.error('操作失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    rejecting.value = false
  }
}

async function handleSyncAsset(stepId: string) {
  const assetId = currentSteps.value[stepId]?.asset_id
  if (!assetId) return
  Modal.confirm({
    title: '同步到资产库?',
    content: '仅影响以后新引用该资产的步骤，不影响任何已存在的场景/计划(执行时只读步骤自身配置，不反查资产库)。',
    onOk: async () => {
      syncingAsset.value[stepId] = true
      try {
        const draft = parseDraft(stepId)
        if (draft === null) return
        // ApiAsset.config 是个扁平对象,method/url/headers/body 这些请求字段和 pre_script/
        // post_script/assertions/extractors 都是同级key(参考 api_asset.py sync_asset_to_steps
        // 读取 new_config["pre_script"]/new_config["assertions"] 的方式)——不是只存请求定义。
        // 之前这里只回写了 draft.step_config,导致 asset.config 整体被替换,pre_script/assertions
        // 全部丢失,这是真实bug(用户反馈"同步到资产库后断言/前置脚本被清空了"),不能再犯。
        // pre_script/post_script 不在自愈草稿的可编辑范围内,原样保留当前步骤的值,不跟着丢失。
        const currentStep = currentSteps.value[stepId] || {}
        const assetConfig = {
          ...(draft.step_config || {}),
          pre_script: draft.pre_script ?? currentStep.pre_script,
          post_script: draft.post_script ?? currentStep.post_script,
          assertions: draft.assertions ?? currentStep.assertions ?? [],
          extractors: draft.extractors ?? currentStep.extractors ?? [],
        }
        await selfHealingApi.syncToAsset(attempt.value.id, { asset_updates: { [assetId]: assetConfig } })
        message.success('已同步到资产库')
      } catch (e: any) {
        message.error('同步失败: ' + (e.response?.data?.detail || e.message))
      } finally {
        syncingAsset.value[stepId] = false
      }
    },
  })
}

async function handleRevalidate() {
  revalidating.value = true
  try {
    const result: any = await selfHealingApi.revalidate(attempt.value.id)
    revalidateResult.value = result
    message.success('局部重跑完成,原始执行记录未受影响')
  } catch (e: any) {
    message.error('重跑失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    revalidating.value = false
  }
}
</script>

<template>
  <a-drawer
    :open="open"
    title="AI 执行自愈"
    width="720"
    @update:open="(v: boolean) => emit('update:open', v)"
  >
    <template v-if="!attempt">
      <a-space direction="vertical" style="width: 100%">
        <span style="color: #8c8c8c">
          {{ stepIds?.length ? `对选中的 ${stepIds.length} 个失败步骤发起诊断` : '对本次执行所有失败步骤联合诊断(能识别多个失败同一根因的情况)' }}
        </span>
        <a-button type="primary" :loading="diagnosing" @click="fallbackModalOpen = true">选择模型/提示词并开始诊断</a-button>
      </a-space>
    </template>

    <AiParseFallbackModal
      v-model:open="fallbackModalOpen"
      title="执行自愈诊断"
      ok-text="开始诊断"
      category="api_self_healing"
      default-prompt-type="self_healing_diagnose"
      @confirm="handleDiagnoseConfirm"
    />

    <template v-if="attempt && attempt.status === 'diagnosing'">
      <div style="text-align: center; padding: 60px 0; color: #8c8c8c">
        <a-spin size="large" />
        <div style="margin-top: 16px">AI 诊断中，推理模型可能需要较长时间，请耐心等待…</div>
      </div>
    </template>

    <template v-else-if="attempt">
      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px">
        <span style="font-size: 12px; color: #8c8c8c">已有诊断记录，如需新的AI意见可点右侧按钮重新诊断</span>
        <a-button size="small" @click="resetState">重新诊断</a-button>
      </div>
      <a-alert
        v-if="attempt.status === 'applied'"
        type="success"
        message="本轮补丁已全部合并，场景配置已更新并生成新版本"
        show-icon
        style="margin-bottom: 16px"
      />
      <a-alert
        v-else-if="attempt.status === 'partially_applied'"
        type="info"
        :message="`已合并 ${attempt.merged_step_ids?.length || 0} 条，还有步骤未合并`"
        show-icon
        style="margin-bottom: 16px"
      />
      <a-alert
        v-else-if="attempt.status === 'rejected'"
        type="info"
        message="本轮补丁已被拒绝"
        show-icon
        style="margin-bottom: 16px"
      />
      <a-alert
        v-else-if="attempt.status === 'failed'"
        type="error"
        message="上一轮诊断失败"
        :description="(attempt.patch_json || {}).error || '未知错误'"
        show-icon
        style="margin-bottom: 16px"
      />

      <div v-for="d in diagnoses" :key="d.step_id" style="margin-bottom: 20px; border: 1px solid #f0f0f0; border-radius: 6px; padding: 12px">
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px">
          <b>{{ currentSteps[d.step_id]?.name || d.step_id }}</b>
          <a-space>
            <a-tag v-if="isMerged(d.step_id)" color="success">已合并</a-tag>
            <a-tag v-if="d.auto_verified" color="cyan">沙盒已自动验证{{ d.heal_rounds && d.heal_rounds > 1 ? `(${d.heal_rounds}轮)` : '' }}</a-tag>
            <a-tag :color="failureTypeConfig[d.failure_type]?.color">{{ failureTypeConfig[d.failure_type]?.text || d.failure_type }}</a-tag>
            <a-tag :color="d.confidence === 'high' ? 'green' : 'gold'">置信度: {{ d.confidence === 'high' ? '高' : '低' }}</a-tag>
          </a-space>
        </div>
        <div style="font-size: 12px; color: #8c8c8c; margin-bottom: 8px">证据: {{ d.evidence || '无' }}</div>

        <template v-if="d.patch">
          <div style="font-size: 12px; margin-bottom: 4px">
            补丁类型: <a-tag>{{ d.patch.field }}</a-tag>
            <a-tag v-if="d.suggested_draft?.bound_pre_script_name" color="geekblue">预设脚本: {{ d.suggested_draft.bound_pre_script_name }}</a-tag>
            <span v-if="d.patch.reason" style="color: #8c8c8c">{{ d.patch.reason }}</span>
          </div>
          <a-textarea
            v-model:value="draftConfigText[d.step_id]"
            :rows="12"
            :disabled="isMerged(d.step_id) || (attempt.status !== 'pending' && attempt.status !== 'verified' && attempt.status !== 'partially_applied')"
            style="font-family: monospace; font-size: 12px"
          />
          <a-space style="margin-top: 8px">
            <a-button size="small" :disabled="isMerged(d.step_id)" :loading="verifyLoading[d.step_id]" @click="handleVerify(d.step_id)">调试试跑</a-button>
            <a-button
              v-if="!isMerged(d.step_id)"
              type="primary"
              size="small"
              :loading="approvingOne[d.step_id]"
              @click="handleApproveOne(d.step_id)"
            >合并此条</a-button>
            <a-button
              v-if="isMerged(d.step_id) && currentSteps[d.step_id]?.asset_id"
              size="small"
              :loading="syncingAsset[d.step_id]"
              @click="handleSyncAsset(d.step_id)"
            >同步到资产库</a-button>
          </a-space>
          <div v-if="verifyResults[d.step_id]" style="margin-top: 8px; font-size: 12px">
            <a-alert
              :type="verifyResults[d.step_id].passed ? 'success' : 'error'"
              :message="verifyResults[d.step_id].passed ? '沙盒验证通过' : (verifyResults[d.step_id].setup_error || '沙盒验证未通过')"
              show-icon
            />
            <div v-if="verifyResults[d.step_id].regression_broken_step_ids?.length" style="color: #ff4d4f; margin-top: 4px">
              警告: 本次修改导致场景内其他 {{ verifyResults[d.step_id].regression_broken_step_ids.length }} 个步骤在沙盒里变失败,不建议合并
            </div>
          </div>
        </template>
        <a-empty v-else description="本条不生成补丁(真实bug/环境问题/证据不足),需要人工介入排查" :image="false" style="margin: 8px 0" />
      </div>

      <a-space v-if="attempt.status === 'pending' || attempt.status === 'verified' || attempt.status === 'partially_applied'">
        <a-button type="primary" :loading="approving" @click="handleApprove">{{ attempt.status === 'partially_applied' ? '合并剩余全部' : '确认合并' }}</a-button>
        <a-button v-if="!attempt.merged_step_ids?.length" danger :loading="rejecting" @click="handleReject">拒绝</a-button>
      </a-space>

      <template v-if="attempt.status === 'applied' || attempt.status === 'partially_applied'">
        <a-divider />
        <a-button :loading="revalidating" @click="handleRevalidate">局部重跑验证</a-button>
        <div v-if="revalidateResult" style="margin-top: 8px">
          <a-alert
            :type="revalidateResult.status === 'passed' ? 'success' : 'error'"
            :message="`局部重跑结果: ${revalidateResult.status}(新执行记录id: ${revalidateResult.revalidation_execution_id})`"
            show-icon
          />
        </div>
      </template>
    </template>
  </a-drawer>
</template>
