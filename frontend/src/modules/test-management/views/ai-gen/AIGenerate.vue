<!--
AI 用例生成页面 - 增强版

功能：
- 选择多份需求文档
- 选择 AI 模型 + 配置存档时间
- 排队生成模式（支持定时/任务记录追踪）
- 批量处理与排队
-->

<script setup lang="ts">
import { ref, onMounted, watch } from 'vue'
import { message } from 'ant-design-vue'
import { useRoute, useRouter } from 'vue-router'
import {
  RobotOutlined,
  ThunderboltOutlined,
  HistoryOutlined,
} from '@ant-design/icons-vue'
import { aiApi, documentApi, settingsApi } from '@/api'
import { isModuleEnabled } from '@/core/moduleRegistry'
import { requirementApi } from '@/modules/work-items/api/reqTaskApi'
import { knowledgeApi } from '@/modules/knowledge/api/knowledgeApi'
import { useProjectStore } from '@/stores/project'

const projectStore = useProjectStore()
const route = useRoute()
const router = useRouter()

// ============ 状态 ============

const loading = ref(false)
const inputMode = ref('document') // 'document' or 'manual'
const requirementText = ref('')
const streamingContent = ref('')
const selectedDocuments = ref<string[]>([])
const selectedModel = ref('gpt-4')
const archiveMonth = ref(6) // 默认存档6个月
const isScheduled = ref(false)
const scheduleTime = ref<any>(null)
const generationProgress = ref({ current: 0, total: 0, currentDocName: '' })
const isStreaming = ref(false) // 是否正在维护流式连接
const lastRecordId = ref<string | null>(null)

// AI 模型列表
const models = ref<any[]>([])
const prompts = ref<any[]>([])
const selectedPrompt = ref('sys-gen')
const manualDocName = ref('')
const outputMode = ref('streaming') // 'streaming' or 'complete'
const outputXmind = ref(true)
const linkedRequirement = ref<{
  id: string
  req_code: string
  title: string
  project_id?: string | null
} | null>(null)

// 文档列表
const documents = ref<any[]>([])
const docLoading = ref(false)

async function fetchDocuments() {
  docLoading.value = true
  try {
    const res = await documentApi.list({}) as any
    documents.value = res.items || []
  } catch (e) {
    console.error('Failed to fetch documents:', e)
  } finally {
    docLoading.value = false
  }
}

async function fetchSettings() {
  try {
    const [modelsData, promptsData] = await Promise.all([
      settingsApi.listAiModels(),
      settingsApi.listPrompts()
    ])
    // Auto-select default model (generate)
    models.value = modelsData as any
    const promptsList = promptsData as any
    prompts.value = promptsList.filter((p: any) => p.type === 'generate')
    
    // Auto-select default model (generate)
    const defaultModel = models.value.find((m: any) => m.is_default_generate)
    if (defaultModel) {
      selectedModel.value = defaultModel.id
    } else if (models.value.length > 0) {
      selectedModel.value = models.value[0].id
    }
    
    // Auto-select default prompt (generate type)
    const defaultPrompt = prompts.value.find((p: any) => p.is_default)
    if (defaultPrompt) {
      selectedPrompt.value = defaultPrompt.id
    } else if (prompts.value.length > 0) {
      selectedPrompt.value = prompts.value[0].id
    }
  } catch (e) {
    console.error('Failed to fetch settings:', e)
  }
}

function stripHtmlToMarkdown(html?: string | null): string {
  if (!html) return ''
  return html
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<\/(p|div|li|h[1-6])>/gi, '\n')
    .replace(/<li[^>]*>/gi, '- ')
    .replace(/<[^>]+>/g, '')
    .replace(/&nbsp;/gi, ' ')
    .replace(/&lt;/gi, '<')
    .replace(/&gt;/gi, '>')
    .replace(/&quot;/gi, '"')
    .replace(/&amp;/gi, '&')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}

async function prefillFromRequirementQuery() {
  const reqId = typeof route.query.requirementId === 'string' ? route.query.requirementId.trim() : ''
  if (!reqId || !isModuleEnabled('work_items')) {
    linkedRequirement.value = null
    return
  }
  try {
    const req = await requirementApi.get(reqId)
    linkedRequirement.value = {
      id: req.id,
      req_code: req.req_code,
      title: req.title,
      project_id: req.project_id || null,
    }
    if (req.project_id) {
      const hitProj = projectStore.projects.find((p) => p.id === req.project_id)
      if (hitProj) {
        projectStore.setCurrentProject(hitProj)
      } else {
        await projectStore.fetchProject(req.project_id)
      }
    }
    inputMode.value = 'manual'
    manualDocName.value = `${req.req_code}_${req.title}`.replace(/[\\/:*?"<>|]/g, '_').slice(0, 80)
    const lines: string[] = [
      `# ${req.req_code} ${req.title}`,
      `- 优先级：${req.priority} | 类型：${req.req_type}${req.platform_tags?.length ? ` | 涉及端侧：${req.platform_tags.join(', ')}` : ''}`,
      '',
      '## 需求说明与业务规则',
      stripHtmlToMarkdown(req.description) || '（请围绕上述需求目标与下方验收标准，覆盖正常流程、边界值与异常容错场景生成测试用例）',
    ]
    if (req.acceptance_criteria?.length) {
      lines.push('', '## 验收标准（DoD）')
      req.acceptance_criteria.forEach((ac, idx) => {
        lines.push(`${idx + 1}. ${ac.title}`)
      })
    }
    requirementText.value = lines.join('\n')
    message.success(`已自动带入需求 ${req.req_code}，生成采纳后将自动关联至该需求`)
  } catch (e: any) {
    message.warning(e?.response?.data?.detail || '未能自动读取关联需求内容，请手动输入')
  }
}

watch(
  () => route.query.requirementId,
  (val) => {
    if (val) {
      prefillFromRequirementQuery()
    } else {
      linkedRequirement.value = null
    }
  }
)

async function prefillFromKbDocQuery() {
  const kbDocId = typeof route.query.kbDocId === 'string' ? route.query.kbDocId.trim() : ''
  if (!kbDocId || !isModuleEnabled('knowledge')) return
  try {
    const doc = await knowledgeApi.getDoc(kbDocId)
    if (doc.space?.project_id) {
      const hitProj = projectStore.projects.find((p) => p.id === doc.space.project_id)
      if (hitProj) projectStore.setCurrentProject(hitProj)
      else await projectStore.fetchProject(doc.space.project_id)
    }
    inputMode.value = 'manual'
    manualDocName.value = `Wiki_${doc.title}`.replace(/[\\/:*?"<>|]/g, '_').slice(0, 80)
    requirementText.value = `# ${doc.title}\n\n${doc.content_md || ''}`.trim()
    message.success(`已从知识库带入《${doc.title}》，可直接开始生成测试用例`)
  } catch (e: any) {
    message.warning(e?.response?.data?.detail || '未能自动读取知识库文档内容，请手动输入')
  }
}

watch(
  () => route.query.kbDocId,
  (val) => {
    if (val) void prefillFromKbDocQuery()
  }
)

onMounted(() => {
  fetchDocuments()
  fetchSettings()
  prefillFromRequirementQuery()
  void prefillFromKbDocQuery()
})

// ============ 方法 ============

async function handleStartGeneration() {
  if (isStreaming.value) {
    message.info('当前已有生成任务正在进行，请稍候')
    return
  }
  if (inputMode.value === 'document' && selectedDocuments.value.length === 0) {
    message.warning('请至少选择一份需求文档')
    return
  }
  if (inputMode.value === 'manual' && (!requirementText.value.trim() || !manualDocName.value.trim())) {
    message.warning('请输入需求描述和文档名称')
    return
  }
  
  const projectId = linkedRequirement.value
    ? (linkedRequirement.value.project_id || '')
    : (projectStore.currentProjectId || '')

  loading.value = true
  streamingContent.value = ''
  lastRecordId.value = null

  try {
    let docIds: string[] = []
    
    if (inputMode.value === 'manual') {
      // 手动输入模式：统一先创建文档（允许同名覆盖，避免基于同一需求二次生成报 409 冲突）
      try {
        const file = new File([requirementText.value], manualDocName.value + '.md', { type: 'text/markdown' })
        const doc = await documentApi.upload(file, projectId, true, 'ai', true) as any
        message.success('需求文档已自动创建: ' + doc.name)
        docIds = [doc.id]
      } catch (e: any) {
        throw new Error('自动创建文档失败: ' + e.message)
      }
    } else {
      // 文档模式
      docIds = [...selectedDocuments.value]
    }

    // 统一处理生成逻辑
    if (outputMode.value === 'streaming' && !isScheduled.value) {
      // 流式模式
      generationProgress.value = { current: 1, total: docIds.length, currentDocName: '批量处理中' }
      await streamDocumentGeneration(docIds, projectId || '')
      message.success('文档生成任务已启动/完成')
      generationProgress.value = { current: 0, total: 0, currentDocName: '' }
    } else {
      // 后台任务模式
      generationProgress.value = { current: 0, total: docIds.length, currentDocName: '' }
      for (let i = 0; i < docIds.length; i++) {
        const docId = docIds[i]
        const doc = inputMode.value === 'manual' ? { name: manualDocName.value } : documents.value.find((d: any) => d.id === docId)
        generationProgress.value = { current: i + 1, total: docIds.length, currentDocName: doc?.name || '' }
        
        await aiApi.generate({
          project_id: projectId || null,
          document_ids: [docId],
          archive_month: archiveMonth.value,
          extra_config: {
            model_id: selectedModel.value,
            prompt_id: selectedPrompt.value,
            output_mode: outputMode.value,
            output_xmind: outputXmind.value,
            is_scheduled: isScheduled.value,
            schedule_time: scheduleTime.value ? scheduleTime.value.format('YYYY-MM-DD HH:mm:ss') : null,
            requirement_id: linkedRequirement.value?.id || null,
            requirement_code: linkedRequirement.value?.req_code || null,
            mode: 'document' // 统一改为 document 模式，因为已经创建了文档
          }
        })
      }
      message.success(`已提交 ${docIds.length} 个任务，请到生成记录中查看`)
      router.push('/ai/records')
    }
  } catch (e: any) {
    message.error('提交失败: ' + e.message)
  } finally {
    loading.value = false
  }
}

async function streamDocumentGeneration(docIds: string[], projectId: string) {
  const token = localStorage.getItem('token')
  const url = `/api/v1/ai/generate/document/stream`
  
  try {
    const response = await fetch(url, {
      method: 'POST',
      headers: {
        'Authorization': `Bearer ${token}`,
        'Content-Type': 'application/json'
      },
      body: JSON.stringify({
        project_id: projectId || null,
        document_ids: docIds,
        archive_month: archiveMonth.value,
        extra_config: {
          model_id: selectedModel.value,
          prompt_id: selectedPrompt.value,
          output_mode: outputMode.value,
          output_xmind: outputXmind.value,
          is_scheduled: isScheduled.value,
          schedule_time: scheduleTime.value ? scheduleTime.value.format('YYYY-MM-DD HH:mm:ss') : null,
          requirement_id: linkedRequirement.value?.id || null,
          requirement_code: linkedRequirement.value?.req_code || null,
          mode: inputMode.value
        }
      })
    })

    if (!response.ok) {
      const errorData = await response.json().catch(() => ({}))
      throw new Error(errorData.detail || '网络响应错误')
    }
    
    const reader = response.body?.getReader()
    const decoder = new TextDecoder()

    if (!reader) return
    
    isStreaming.value = true
    streamingContent.value += `\n\n--- Document: ${generationProgress.value.currentDocName} ---\n\n`

    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      
      const chunk = decoder.decode(value)
      const lines = chunk.split('\n')
      
      for (const line of lines) {
        if (line.startsWith('data: ')) {
          const dataStr = line.slice(6)
          if (dataStr === '[DONE]') break
          try {
            const data = JSON.parse(dataStr)
            if (data.record_id) {
               lastRecordId.value = String(data.record_id)
               streamingContent.value += `\n[任务 ID: ${data.record_id}]\n`
            }
            if (data.info) {
               streamingContent.value += `\n[状态: ${data.info}]\n`
               // 如果是“等待/队列”之类的提示，释放按钮的 loading 状态
               if (data.info.includes('队列') || data.info.includes('等待')) {
                 loading.value = false
               }
            }
            if (data.content) {
               // 一旦开始有内容输出，重新让按钮进入 loading 状态（表示正在处理）
               loading.value = true
               streamingContent.value += data.content
            }
            if (data.error) {
               message.error('生成出错: ' + data.error)
               streamingContent.value += `\n[ERROR: ${data.error}]\n`
            }
          } catch (e) {
            console.error('Error parsing streaming data:', e)
          }
        }
      }
    }
  } catch (e: any) {
    message.error('流式生成中断: ' + e.message)
    streamingContent.value += `\n[Connection Error: ${e.message}]\n`
  } finally {
    isStreaming.value = false
    loading.value = false
  }
}

// startStreamingGeneration function removed as it is now integrated into handleStartGeneration

// Old text streaming function removed


function goHistory() {
  router.push('/ai/records')
}
</script>

<template>
  <div class="ai-generate">
    <!-- 页面标题 -->
    <div class="page-header">
      <div class="header-title">
        <RobotOutlined class="header-icon" />
        <div>
          <h2>AI 用例生成</h2>
          <p class="header-desc">基于需求文档或手动输入，使用 AI 模型自动生成测试用例。支持实时流式输出。</p>
        </div>
      </div>
      <a-button @click="goHistory">
        <template #icon><HistoryOutlined /></template>
        生成记录
      </a-button>
    </div>

    <a-alert
      v-if="linkedRequirement"
      type="info"
      show-icon
      closable
      style="margin-bottom: 14px"
      :message="`🔗 已关联需求 ${linkedRequirement.req_code} · ${linkedRequirement.title}（生成并在记录中采纳后，用例将自动关联回此需求）`"
      @close="linkedRequirement = null"
    />

    <div class="content-container">
      <a-row :gutter="24">
        <!-- ====== 左侧：配置区 ====== -->
        <a-col :span="10">
          <a-card size="small" class="config-card">
            <template #title>
              <a-radio-group v-model:value="inputMode" button-style="solid" size="small">
                <a-radio-button value="document">📄 选择文档</a-radio-button>
                <a-radio-button value="manual">✍️ 手动输入</a-radio-button>
              </a-radio-group>
            </template>

            <div v-if="inputMode === 'document'">
              <a-select
                v-model:value="selectedDocuments"
                mode="multiple"
                placeholder="可选择一个或多个需求文档"
                style="width: 100%"
                allow-clear
                :loading="docLoading"
              >
                <a-select-option v-for="doc in documents" :key="doc.id" :value="doc.id">
                  {{ doc.name }}
                </a-select-option>
              </a-select>
              <div class="tip-text">识别到的需求点将按照文档顺序依次处理</div>
            </div>

            <div v-else>
              <a-input
                v-model:value="manualDocName"
                placeholder="请输入文档名称（将保存为 MD 文件）"
                style="margin-bottom: 8px"
                allow-clear
              />
              <a-textarea
                v-model:value="requirementText"
                placeholder="请输入详细的需求描述，例如：‘测试用户通过 APP 控制智能灯泡的开关功能，需要包含 MQTT 异常流...’"
                :rows="6"
                allow-clear
              />
              <div class="tip-text">手动输入将自动保存为文档并基于该文档生成用例</div>
            </div>
          </a-card>

          <a-card title="⚙️ 任务配置" size="small" class="config-card" style="margin-top: 16px">
            <a-form layout="vertical" size="small">
              <a-form-item label="AI 模型">
                <a-select v-model:value="selectedModel" placeholder="选择模型">
                  <a-select-option v-for="m in models" :key="m.id" :value="m.id">
                    {{ m.name }} ({{ m.provider }})
                  </a-select-option>
                </a-select>
              </a-form-item>

              <a-form-item label="提示词模板">
                <a-select v-model:value="selectedPrompt" placeholder="选择提示词模板">
                  <a-select-option v-for="p in prompts" :key="p.id" :value="p.id">
                    {{ p.name }}
                  </a-select-option>
                </a-select>
              </a-form-item>

              <a-row :gutter="16">
                <a-col :span="14">
                  <a-form-item label="输出模式">
                    <a-tooltip title="流式输出可实时预览生成过程；任务后台将在完成后一次性展示结果并支持历史追踪。">
                      <a-radio-group v-model:value="outputMode" button-style="solid">
                        <a-radio-button value="streaming">实时流式</a-radio-button>
                        <a-radio-button value="complete">任务后台</a-radio-button>
                      </a-radio-group>
                    </a-tooltip>
                  </a-form-item>
                </a-col>
                <a-col :span="10">
                  <a-form-item label="附加输出">
                    <a-checkbox v-model:checked="outputXmind">结构化数据</a-checkbox>
                  </a-form-item>
                </a-col>
              </a-row>

              <a-form-item label="存档期限 (生成的记录)">
                <a-radio-group v-model:value="archiveMonth" button-style="solid">
                  <a-radio-button :value="3">3个月</a-radio-button>
                  <a-radio-button :value="6">6个月</a-radio-button>
                  <a-radio-button :value="0">永久</a-radio-button>
                </a-radio-group>
              </a-form-item>

              <a-form-item label="执行计划">
                <a-switch v-model:checked="isScheduled" />
                <span style="margin-left: 8px">{{ isScheduled ? '定时计划执行' : '立即开始' }}</span>
                
                <div v-if="isScheduled" style="margin-top: 8px">
                  <a-date-picker 
                    v-model:value="scheduleTime" 
                    show-time 
                    placeholder="选择计划执行时间" 
                    style="width: 100%"
                  />
                </div>
              </a-form-item>
            </a-form>

            <a-button
              type="primary"
              block
              size="large"
              :loading="loading"
              @click="handleStartGeneration"
              class="generate-btn"
            >
              <ThunderboltOutlined v-if="!loading" />
              <template v-if="loading && generationProgress.total > 0">
                正在提交 ({{ generationProgress.current }}/{{ generationProgress.total }}) {{ generationProgress.currentDocName }}
              </template>
              <template v-else-if="loading">正在生成...</template>
              <template v-else>{{ isScheduled ? '创建定时计划' : '立即开始生成' }}</template>
            </a-button>
          </a-card>
        </a-col>

        <!-- ====== 右侧：预览区 ====== -->
        <a-col :span="14">
          <a-card title="✨ 生成预览" size="small" class="guide-card">
            <template #extra>
              <a-space :size="8">
                <a-tag v-if="loading" color="processing">正在实时输出...</a-tag>
                <a-button
                  v-if="lastRecordId && !isStreaming"
                  type="primary"
                  size="small"
                  @click="router.push(`/ai/records/${lastRecordId}`)"
                >
                  查看并采纳生成记录 →
                </a-button>
              </a-space>
            </template>
            
            <div v-if="streamingContent || loading" class="streaming-preview">
              <pre>{{ streamingContent }}</pre>
            </div>
            
            <div v-else class="guide-content">
              <h4>1. 排队逻辑</h4>
              <p>为了保证生成质量及接口连通性，任务将进入全局队列排队。您可以在“生成记录”中查看实时状态。</p>
              
              <h4>2. 测试用例采纳</h4>
              <p>AI 生成的用例初始状态为“待审”，存放在独立的任务记录中。只有经过您人工确认并点击“一键采纳”后，才会正真进入项目的【测试用例库】中。</p>
              
              <h4>3. 定时任务</h4>
              <p>支持配置在特定时间自动触发生成逻辑，适合回归测试前的用例补全。</p>
              
              <div class="status-summary" style="margin-top: 24px">
                <a-row :gutter="16">
                  <a-col :span="8">
                    <div class="stat-item">
                      <div class="stat-val">100%</div>
                      <div class="stat-label">LLM 覆盖</div>
                    </div>
                  </a-col>
                  <a-col :span="8">
                    <div class="stat-item">
                      <div class="stat-val">RAG</div>
                      <div class="stat-label">上下文增强</div>
                    </div>
                  </a-col>
                  <a-col :span="8">
                    <div class="stat-item">
                      <div class="stat-val">Stable</div>
                      <div class="stat-label">架构设计</div>
                    </div>
                  </a-col>
                </a-row>
              </div>
            </div>
          </a-card>
        </a-col>
      </a-row>
    </div>
  </div>
</template>

<style lang="less" scoped>
.ai-generate {
  height: 100%;
  overflow-y: auto;
  padding-bottom: 24px;

  .page-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 24px;

    .header-title {
      display: flex;
      align-items: center;
      gap: 12px;

      .header-icon {
        font-size: 28px;
        color: #722ed1;
        background: rgba(114, 46, 209, 0.1);
        padding: 10px;
        border-radius: 10px;
      }

      h2 { margin: 0; font-size: 20px; font-weight: 600; }
      .header-desc { margin: 2px 0 0; color: #8c8c8c; font-size: 13px; }
    }
  }

  .config-card {
    border-radius: 12px;
    box-shadow: 0 2px 8px rgba(0,0,0,0.02);
  }

  .tip-text {
    margin-top: 8px;
    font-size: 12px;
    color: #faad14;
    display: flex;
    align-items: center;
    gap: 4px;
    &::before { content: 'i'; display: inline-block; width: 14px; height: 14px; background: #faad14; color: #fff; border-radius: 50%; text-align: center; line-height: 14px; font-weight: bold; }
  }

  .generate-btn {
    margin-top: 16px;
    height: 48px;
    font-size: 16px;
    font-weight: 600;
    border-radius: 8px;
    background: linear-gradient(135deg, #722ed1, #1890ff);
    border: none;
    &:hover {
      background: linear-gradient(135deg, #9254de, #40a9ff);
      transform: translateY(-1px);
    }
  }

  .guide-card {
    height: 100%;
    border-radius: 12px;
    display: flex;
    flex-direction: column;

    :deep(.ant-card-body) {
      flex: 1;
      overflow: hidden;
      display: flex;
      flex-direction: column;
    }

    .streaming-preview {
      flex: 1;
      background: #1d1d1d;
      border-radius: 8px;
      padding: 16px;
      overflow-y: auto;
      border: 1px solid #303030;
      box-shadow: inset 0 2px 4px rgba(0,0,0,0.2);

      pre {
        color: #dcdcdc;
        white-space: pre-wrap;
        word-break: break-all;
        font-family: 'Monaco', 'Menlo', 'Ubuntu Mono', monospace;
        font-size: 13px;
        line-height: 1.6;
        margin: 0;
      }
    }

    .guide-content {
      padding: 12px;
      h4 { margin-bottom: 8px; color: rgba(255, 255, 255, 0.88); font-weight: 600; }
      p { color: rgba(255, 255, 255, 0.65); line-height: 1.6; margin-bottom: 20px; }
    }
  }

  .stat-item {
    text-align: center;
    background: rgba(255, 255, 255, 0.04);
    border: 1px solid rgba(255, 255, 255, 0.08);
    padding: 16px;
    border-radius: 8px;
    .stat-val { font-size: 20px; font-weight: bold; color: #a78bfa; }
    .stat-label { font-size: 12px; color: rgba(255, 255, 255, 0.55); margin-top: 4px; }
  }
}
</style>
