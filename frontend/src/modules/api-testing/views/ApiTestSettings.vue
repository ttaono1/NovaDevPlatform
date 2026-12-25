<!--
接口测试配置页

Tab形式,承载区域管理/DB探查器/Apifox与导入源/项目生成配置四类"接口测试模块专属"配置
(不进统一配置中心,因为只有接口测试关心)。阶段一只交付Tab4(项目生成配置),
其余三个Tab阶段五补齐,不提前搭半成品UI骨架避免困惑。
-->

<script setup lang="ts">
import { ref, watch, onMounted, onUnmounted } from 'vue'
import { message } from 'ant-design-vue'
import { SettingOutlined, RobotOutlined, LoadingOutlined } from '@ant-design/icons-vue'
import { projectGenerationConfigApi, apiDocumentApi, settingsApi } from '@/api'
import { useProjectStore } from '@/stores/project'
import GenerationConfigRuleList from './GenerationConfigRuleList.vue'

const projectStore = useProjectStore()
const selectedProjectId = ref<string | undefined>(projectStore.currentProjectId)
const loading = ref(false)
const saving = ref(false)
const ruleListRef = ref<InstanceType<typeof GenerationConfigRuleList>>()

const form = ref({
  success_code: '',
  error_code_rules: [] as Array<{ code: string; message: string }>,
  response_envelope: { code_path: '', data_path: '', message_path: '' },
  common_headers: [] as Array<{ name: string; required: boolean; value: string }>,
  signature_rule: { algorithm: '', summary: '' },
})

const confirmedAt = ref<string | null>(null)

// 切换/清空项目选择时,先清空表单再决定要不要填新数据,不然残留上一个项目(或未分配草稿)的内容
function resetForm() {
  form.value = {
    success_code: '',
    error_code_rules: [],
    response_envelope: { code_path: '', data_path: '', message_path: '' },
    common_headers: [],
    signature_rule: { algorithm: '', summary: '' },
  }
  confirmedAt.value = null
}

async function loadConfig() {
  if (!selectedProjectId.value) {
    resetForm()
    return
  }
  loading.value = true
  try {
    const res: any = await projectGenerationConfigApi.get(selectedProjectId.value)
    if (res) {
      form.value.success_code = res.success_code || ''
      form.value.error_code_rules = res.error_code_rules || []
      form.value.response_envelope = res.response_envelope || { code_path: '', data_path: '', message_path: '' }
      form.value.common_headers = res.common_headers || []
      form.value.signature_rule = res.signature_rule || { algorithm: '', summary: '' }
      confirmedAt.value = res.confirmed_at
    } else {
      resetForm()
    }
  } catch (e) {
    // 尚未配置过,404 或 null 都视为空
    resetForm()
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  // "选择项目"下拉框之前完全依赖 projectStore 被别的页面提前填充过,直接进这个页面
  // 下拉框是空的,要先去项目管理页再切回来才有数据
  if (!projectStore.projects.length) projectStore.fetchProjects()
  loadConfig()
})
watch(selectedProjectId, loadConfig)

// ============== AI解析项目公共规范(移植自api-test的extract_common_rules能力) ==============
// 结果只用于预填表单,不直接落库,用户仍需确认/编辑后点"保存并确认"
const extractModalVisible = ref(false)
const extractSourceMode = ref<'document' | 'text'>('document')
const extractDocumentId = ref<string | undefined>(undefined)
const extractRawText = ref('')
const extracting = ref(false)
const availableDocuments = ref<any[]>([])
const availableModels = ref<any[]>([])
const extractModelId = ref<string | undefined>(undefined)
// 本次解析实际使用的系统提示词(type=api_extract_common_rules),只读预览,不在这里改
const extractPrompt = ref<any>(null)
const promptPreviewVisible = ref(false)

async function openExtractModal() {
  extractModalVisible.value = true
  if (!availableDocuments.value.length) {
    try {
      const res: any = await apiDocumentApi.list({ limit: 200 })
      availableDocuments.value = res.items || []
    } catch { /* ignore */ }
  }
  if (!availableModels.value.length) {
    try {
      availableModels.value = await settingsApi.listAiModels()
      if (!extractModelId.value) {
        const defaultModel = availableModels.value.find((m: any) => m.is_default_generate) || availableModels.value[0]
        extractModelId.value = defaultModel?.id
      }
    } catch { /* ignore */ }
  }
  if (!extractPrompt.value) {
    try {
      const prompts: any[] = await settingsApi.listPrompts()
      extractPrompt.value = prompts.find((p: any) => p.type === 'api_extract_common_rules') || null
    } catch { /* ignore */ }
  }
}

// AI调用耗时不可控,之前是前端同步等接口返回,弹窗关不掉、容易撞超时。改成异步:
// 提交后立即关弹窗,旁边显示"解析中"标记,轮询后台任务直到完成再预填表单
const extractPolling = ref(false)
let extractPollTimer: ReturnType<typeof setTimeout> | null = null

function stopExtractPolling() {
  if (extractPollTimer) { clearTimeout(extractPollTimer); extractPollTimer = null }
}

async function pollExtractAttempt(attemptId: string) {
  try {
    const res: any = await projectGenerationConfigApi.getExtractAttempt(attemptId)
    if (res.status === 'pending') {
      extractPollTimer = setTimeout(() => pollExtractAttempt(attemptId), 2000)
      return
    }
    extractPolling.value = false
    if (res.status === 'failed') {
      message.error('AI解析失败: ' + (res.error_message || '未知错误'))
      return
    }
    // 预填表单,不自动保存,用户需要复核后手动点"保存并确认"
    const result = res.result_json || {}
    if (result.success_code) form.value.success_code = result.success_code
    if (result.error_code_rules?.length) form.value.error_code_rules = result.error_code_rules
    if (result.response_envelope) form.value.response_envelope = { ...form.value.response_envelope, ...result.response_envelope }
    if (result.common_headers?.length) form.value.common_headers = result.common_headers
    if (result.signature_rule) form.value.signature_rule = result.signature_rule
    message.success('AI解析完成,已预填到表单,请复核后点"保存并确认"')
  } catch (e: any) {
    extractPolling.value = false
    message.error('查询解析结果失败: ' + (e.response?.data?.detail || e.message))
  }
}

async function runExtract() {
  if (!extractModelId.value) {
    message.warning('请选择AI大模型')
    return
  }
  if (extractSourceMode.value === 'document' && !extractDocumentId.value) {
    message.warning('请选择一份文档')
    return
  }
  if (extractSourceMode.value === 'text' && !extractRawText.value.trim()) {
    message.warning('请粘贴文档内容')
    return
  }
  extracting.value = true
  try {
    const res: any = await projectGenerationConfigApi.extract({
      ...(extractSourceMode.value === 'document'
        ? { document_id: extractDocumentId.value }
        : { raw_text: extractRawText.value }),
      model_id: extractModelId.value,
    })
    message.info('已开始AI解析,完成后会自动预填表单')
    extractModalVisible.value = false
    extractPolling.value = true
    pollExtractAttempt(res.id)
  } catch (e: any) {
    message.error('提交解析失败: ' + (e.response?.data?.detail || e.message || '未知错误'))
  } finally {
    extracting.value = false
  }
}

onUnmounted(stopExtractPolling)

function addErrorCode() {
  form.value.error_code_rules.push({ code: '', message: '' })
}
function removeErrorCode(idx: number) {
  form.value.error_code_rules.splice(idx, 1)
}
function addHeader() {
  form.value.common_headers.push({ name: '', required: true, value: '' })
}
function removeHeader(idx: number) {
  form.value.common_headers.splice(idx, 1)
}

async function saveConfig() {
  saving.value = true
  try {
    const res: any = await projectGenerationConfigApi.upsert(selectedProjectId.value, form.value)
    confirmedAt.value = res?.confirmed_at || null
    message.success(
      selectedProjectId.value ? '已保存并确认' : '未选择项目,已存入解析规则库(未分配),可在下方列表里认领到具体项目'
    )
    ruleListRef.value?.reload()
  } catch (e: any) {
    message.error('保存失败: ' + (e.message || '未知错误'))
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div class="api-test-settings">
    <div class="page-header">
      <SettingOutlined class="header-icon" />
      <div>
        <h2>接口测试配置</h2>
        <p class="header-desc">接口测试模块专属配置,不进统一配置中心(仅本模块关心)</p>
      </div>
    </div>

    <a-card class="settings-card">
      <a-tabs>
        <a-tab-pane key="generation-config" tab="项目生成配置">
          <a-alert
            type="info"
            message="用于AI生成接口用例时避免瞎猜业务成功码/错误码/响应结构,一次性配置+确认,生成流程强依赖此配置"
            show-icon
            style="margin-bottom: 16px"
          />
          <a-row :gutter="24" class="settings-row">
            <a-col :span="11" class="settings-col left-col">
              <a-form layout="vertical">
                <a-form-item label="选择项目" help="不选则保存后进入解析规则库的“未分配”分组,后续可再认领到具体项目">
                  <a-space>
                    <a-select v-model:value="selectedProjectId" style="width: 300px" placeholder="选择要配置的项目(可不选)" allow-clear>
                      <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id">
                        {{ p.name }}
                      </a-select-option>
                    </a-select>
                    <a-button @click="openExtractModal">
                      <RobotOutlined />
                      AI解析项目规范文档
                    </a-button>
                    <a-tag v-if="extractPolling" color="processing">
                      <LoadingOutlined spin /> 解析中,完成后自动预填
                    </a-tag>
                  </a-space>
                </a-form-item>

                <a-spin :spinning="loading">
                  <a-form-item label="业务成功码" help="如项目用0还是200表示业务成功">
                    <a-input v-model:value="form.success_code" placeholder="如 0 或 200" style="width: 200px" />
                  </a-form-item>

                  <a-form-item label="错误码表">
                    <div v-for="(rule, idx) in form.error_code_rules" :key="idx" class="rule-row">
                      <a-input v-model:value="rule.code" placeholder="错误码" style="width: 140px" />
                      <a-input v-model:value="rule.message" placeholder="含义说明" style="width: 300px" />
                      <a-button danger size="small" @click="removeErrorCode(idx)">删除</a-button>
                    </div>
                    <a-button type="dashed" @click="addErrorCode" style="width: 200px">+ 添加错误码</a-button>
                  </a-form-item>

                  <a-form-item label="响应壳结构" help="统一响应体的字段路径,不填就是没有这个约定,不会硬塞示例值">
                    <a-space>
                      <a-input v-model:value="form.response_envelope.code_path" placeholder="业务码路径,如 $.code" style="width: 180px" />
                      <a-input v-model:value="form.response_envelope.data_path" placeholder="数据路径,如 $.data" style="width: 180px" />
                      <a-input v-model:value="form.response_envelope.message_path" placeholder="消息路径,如 $.message" style="width: 180px" />
                    </a-space>
                  </a-form-item>

                  <a-form-item label="公共请求头">
                    <div v-for="(h, idx) in form.common_headers" :key="idx" class="rule-row">
                      <a-input v-model:value="h.name" placeholder="Header名,如 X-App-Key" style="width: 200px" />
                      <a-checkbox v-model:checked="h.required">必填</a-checkbox>
                      <a-input v-model:value="h.value" placeholder="固定值/说明(可选)" style="width: 240px" />
                      <a-button danger size="small" @click="removeHeader(idx)">删除</a-button>
                    </div>
                    <a-button type="dashed" @click="addHeader" style="width: 200px">+ 添加请求头</a-button>
                  </a-form-item>

                  <a-form-item label="签名规则(可选)">
                    <a-space>
                      <a-input v-model:value="form.signature_rule.algorithm" placeholder="算法,如 HMAC-SHA256" style="width: 220px" />
                      <a-input v-model:value="form.signature_rule.summary" placeholder="规则说明" style="width: 320px" />
                    </a-space>
                  </a-form-item>
                </a-spin>

                <a-form-item>
                  <a-button type="primary" :loading="saving" @click="saveConfig">保存并确认</a-button>
                  <span v-if="confirmedAt" style="margin-left: 12px; color: #8c8c8c">
                    上次确认时间: {{ new Date(confirmedAt).toLocaleString() }}
                  </span>
                </a-form-item>
              </a-form>
            </a-col>
            <a-col :span="13" class="settings-col right-col">
              <a-divider style="margin-top: 0">解析规则列表(全局去重)</a-divider>
              <GenerationConfigRuleList ref="ruleListRef" />
            </a-col>
          </a-row>
        </a-tab-pane>

        <a-tab-pane key="regions" tab="区域管理" disabled>
          <a-empty description="阶段五交付" />
        </a-tab-pane>
        <a-tab-pane key="db-inspector" tab="DB探查器" disabled>
          <a-empty description="阶段五交付" />
        </a-tab-pane>
        <a-tab-pane key="apifox" tab="Apifox与导入源" disabled>
          <a-empty description="阶段五交付" />
        </a-tab-pane>
      </a-tabs>
    </a-card>

    <!-- AI解析项目公共规范弹窗:结果仅预填表单,不直接落库 -->
    <a-modal
      v-model:open="extractModalVisible"
      title="AI解析项目公共规范文档"
      width="720px"
      @ok="runExtract"
      :confirm-loading="extracting"
      ok-text="开始解析"
    >
      <a-alert
        type="warning"
        message="解析结果仅用于预填表单,不会自动保存,请复核无误后再点「保存并确认」"
        show-icon
        style="margin-bottom: 16px"
      />
      <a-form-item label="选择AI大模型" required style="margin-bottom: 8px">
        <a-select v-model:value="extractModelId" placeholder="选择用于解析的AI大模型" style="width: 100%">
          <a-select-option v-for="m in availableModels" :key="m.id" :value="m.id">
            {{ m.name }}({{ m.provider }}/{{ m.model }})
          </a-select-option>
        </a-select>
      </a-form-item>
      <div style="margin-bottom: 16px">
        <a-button type="link" size="small" style="padding: 0" @click="promptPreviewVisible = !promptPreviewVisible">
          {{ promptPreviewVisible ? '收起' : '预览' }}本次使用的系统提示词{{ extractPrompt ? `《${extractPrompt.name}》` : '' }}
        </a-button>
        <a-alert v-if="promptPreviewVisible && !extractPrompt" type="warning" message="未找到 type=api_extract_common_rules 的系统提示词,将使用代码里的硬编码兜底内容" show-icon style="margin-top: 8px" />
        <pre v-if="promptPreviewVisible && extractPrompt" class="prompt-preview">{{ extractPrompt.content }}</pre>
      </div>
      <a-radio-group v-model:value="extractSourceMode" style="margin-bottom: 16px">
        <a-radio value="document">从接口文档管理库选择</a-radio>
        <a-radio value="text">直接粘贴文档内容</a-radio>
      </a-radio-group>

      <a-select
        v-if="extractSourceMode === 'document'"
        v-model:value="extractDocumentId"
        placeholder="选择一份README/公共规范文档"
        style="width: 100%"
      >
        <a-select-option v-for="d in availableDocuments" :key="d.id" :value="d.id">
          {{ d.name }}
        </a-select-option>
      </a-select>
      <a-textarea
        v-else
        v-model:value="extractRawText"
        :rows="10"
        placeholder="粘贴README/公共规范文档内容,如统一响应格式、公共请求头、签名算法、错误码等"
      />
    </a-modal>
  </div>
</template>

<style lang="less" scoped>
// 外层 .content 是 overflow:hidden 的 flex 容器(MainLayout.vue),这个页面之前根节点没设
// 自己的高度边界,导致 .settings-col 原来那个 max-height: calc(100vh - 350px) 的猜测值
// 不可靠——"350px"是拍脑袋估的头部高度,解析出很多错误码/请求头把左栏撑高之后,实际可用
// 高度早就不是这个数,外层又是硬裁切没有滚动条,内容就直接超出页面够不着。
// 改成跟 ApiProjectManager.vue(.api-asset-page)一样的思路:根容器绑定真实高度,
// 一路 flex 传递下去到 a-card/a-tabs/tab-pane,左右两栏各自在真正到底的容器里
// overflow-y:auto,不再依赖任何猜测值,页头内容再怎么变化都不会失效。
.api-test-settings {
  height: calc(100vh - 100px);
  margin: -16px;
  display: flex;
  flex-direction: column;

  .page-header {
    flex-shrink: 0;
    display: flex;
    align-items: center;
    gap: 12px;
    margin-bottom: 24px;

    .header-icon {
      font-size: 28px;
      color: #1890ff;
      background: rgba(24, 144, 255, 0.1);
      padding: 10px;
      border-radius: 10px;
    }

    h2 { margin: 0; font-size: 20px; font-weight: 600; }
    .header-desc { margin: 2px 0 0; color: #8c8c8c; font-size: 13px; }
  }

  .settings-card {
    flex: 1;
    min-height: 0;
    display: flex;
    flex-direction: column;

    :deep(.ant-card-body) {
      flex: 1;
      min-height: 0;
      display: flex;
      flex-direction: column;
    }

    :deep(.ant-tabs) {
      flex: 1;
      min-height: 0;
      display: flex;
      flex-direction: column;
    }

    :deep(.ant-tabs-nav) {
      flex-shrink: 0;
    }

    :deep(.ant-tabs-content-holder) {
      flex: 1;
      min-height: 0;
    }

    :deep(.ant-tabs-content) {
      height: 100%;
    }

    // 每个tab-pane(含还没交付的"区域管理"等占位空tab)都撑满,不止是生成配置这一个,
    // 反正空的a-empty占位内容居中显示也不受影响
    :deep(.ant-tabs-tabpane) {
      height: 100%;
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }
  }

  .rule-row {
    display: flex;
    gap: 8px;
    align-items: center;
    margin-bottom: 8px;
  }

  .settings-row {
    flex: 1;
    min-height: 0;
    margin-top: 8px;

    .settings-col {
      height: 100%;
      overflow-y: auto;
      overflow-x: hidden;
      padding-right: 14px; /* 留出滚动条空间,避免内容贴着滚动条 */
      scrollbar-gutter: stable;

      &::-webkit-scrollbar {
        width: 7px;
      }
      &::-webkit-scrollbar-track {
        background: transparent;
      }
      &::-webkit-scrollbar-thumb {
        background: rgba(255, 255, 255, 0.14);
        border-radius: 4px;
        transition: background 0.2s;
      }
      &::-webkit-scrollbar-thumb:hover {
        background: rgba(255, 255, 255, 0.3);
      }
    }

    .right-col {
      border-left: 1px solid rgba(255, 255, 255, 0.08);
      padding-left: 22px;
    }
  }
}

// AI解析弹窗里的提示词预览,在 a-modal(teleport到body)里,不嵌套在 .api-test-settings 下——
// 之前是浅灰底色(#f5f5f5)且没设文字颜色,在全站深色主题下文字继承成浅色,浅色字+浅灰底
// 基本看不清,呈现"白屏"。改成跟 ApiGenerationRecords.vue 的 .case-json 一致的深色底配色。
.prompt-preview {
  margin: 8px 0 0;
  padding: 12px;
  max-height: 260px;
  overflow-y: auto;
  background: #141414;
  color: rgba(255, 255, 255, 0.85);
  border-radius: 6px;
  font-size: 12px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-all;
}
</style>
