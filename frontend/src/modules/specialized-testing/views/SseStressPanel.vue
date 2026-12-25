<template>
  <div class="sse-panel">
    <a-row :gutter="16">
      <a-col :span="10">
        <a-card title="压测配置" size="small">
          <a-form layout="vertical">
            <EnvCredentialConfig
              v-model:environment-id="form.environment_id"
              v-model:base-url-var="form.base_url_var"
              v-model:app-key-var="form.app_key_var"
              v-model:secret-key-var="form.secret_key_var"
              v-model:cert-variable-key="form.cert_variable_key"
              v-model:cert-id="form.cert_id"
              :e2ee="form.e2ee"
              @variables="handleEnvVariables"
            />

            <TokenInput v-model:value="form.token" :environment-id="form.environment_id" :variables="envVariables" />

            <a-form-item label="会议原文">
              <a-textarea
                v-model:value="form.content"
                :rows="4"
                placeholder="留空则用内置短文案冒烟（仅供联通性验证，非真实压测负载）"
              />
              <a-upload
                :file-list="[]"
                :before-upload="handleContentFile"
                accept=".txt"
                style="margin-top: 8px"
              >
                <a-button size="small">或上传长文本文件（.txt，覆盖上方输入）</a-button>
              </a-upload>
            </a-form-item>

            <a-form-item label="思考模式">
              <a-select v-model:value="form.thinking" allow-clear placeholder="服务端默认">
                <a-select-option value="auto">auto</a-select-option>
                <a-select-option value="enabled">enabled</a-select-option>
                <a-select-option value="disabled">disabled</a-select-option>
              </a-select>
            </a-form-item>

            <a-collapse ghost style="margin-bottom: 12px">
              <a-collapse-panel key="model-params" header="模型/语言选择参数（可选，默认 auto）">
                <a-row :gutter="8">
                  <a-col :span="12">
                    <a-form-item label="inputLanguage">
                      <a-select v-model:value="form.input_language" allow-clear placeholder="auto" show-search>
                        <a-select-option value="auto">auto</a-select-option>
                        <a-select-option v-for="l in LOCALES" :key="l" :value="l">{{ l }}</a-select-option>
                      </a-select>
                    </a-form-item>
                  </a-col>
                  <a-col :span="12">
                    <a-form-item label="outputLanguage">
                      <a-select v-model:value="form.output_language" allow-clear placeholder="auto" show-search>
                        <a-select-option value="auto">auto</a-select-option>
                        <a-select-option v-for="l in LOCALES" :key="l" :value="l">{{ l }}</a-select-option>
                      </a-select>
                    </a-form-item>
                  </a-col>
                  <a-col :span="12">
                    <a-form-item label="provider">
                      <a-select v-model:value="form.provider" allow-clear placeholder="auto">
                        <a-select-option value="auto">auto</a-select-option>
                        <a-select-option value="doubao">doubao</a-select-option>
                        <a-select-option value="gemini">gemini</a-select-option>
                        <a-select-option value="azure_openai">azure_openai</a-select-option>
                      </a-select>
                    </a-form-item>
                  </a-col>
                  <a-col :span="12">
                    <a-form-item label="model">
                      <a-input v-model:value="form.model" allow-clear placeholder="auto（留空）" />
                    </a-form-item>
                  </a-col>
                  <a-col :span="12">
                    <a-form-item label="meeting_date">
                      <a-input v-model:value="form.meeting_date" allow-clear placeholder="YYYY-MM-DD（可选）" />
                    </a-form-item>
                  </a-col>
                </a-row>
              </a-collapse-panel>
            </a-collapse>

            <a-form-item label="被测接口的 customPrompt（可选，控制 AI 怎么生成会议摘要，不是压测报告分析）">
              <a-select
                :value="selectedPromptId"
                allow-clear
                placeholder="从提示词管理选一个模板带入下方文本框"
                style="width: 100%; margin-bottom: 8px"
                @update:value="applyPromptTemplate"
              >
                <a-select-option v-for="p in ssePrompts" :key="p.id" :value="p.id">
                  {{ p.name }}{{ p.is_default ? '（默认）' : '' }}
                </a-select-option>
              </a-select>
              <a-textarea
                v-model:value="form.custom_prompt"
                :rows="3"
                placeholder="留空走 AI 服务端内置模板（真实内容不可见，见上方说明）"
              />
            </a-form-item>

            <a-form-item>
              <template #label>
                E2EE 加密
                <a-tooltip :title="e2eeTip">
                  <InfoCircleOutlined style="margin-left: 4px; color: #1677ff" />
                </a-tooltip>
              </template>
              <a-switch v-model:checked="form.e2ee" />
            </a-form-item>

            <a-collapse ghost style="margin-bottom: 12px">
              <a-collapse-panel key="capacity-recommend" header="🧮 根据服务端限流配置推荐参数">
                <a-row :gutter="8">
                  <a-col :span="8">
                    <a-form-item label="单台最大并发">
                      <a-input-number v-model:value="recommendInput.maxConcurrency" :min="1" style="width: 100%" />
                    </a-form-item>
                  </a-col>
                  <a-col :span="8">
                    <a-form-item label="实例数">
                      <a-input-number v-model:value="recommendInput.instances" :min="1" style="width: 100%" />
                    </a-form-item>
                  </a-col>
                  <a-col :span="8">
                    <a-form-item label="单台最大队列">
                      <a-input-number v-model:value="recommendInput.maxQueue" :min="0" style="width: 100%" />
                    </a-form-item>
                  </a-col>
                  <a-col :span="8">
                    <a-form-item label="排队超时(秒)">
                      <a-input-number v-model:value="recommendInput.queueWaitTimeoutS" :min="1" style="width: 100%" />
                    </a-form-item>
                  </a-col>
                  <a-col :span="8">
                    <a-form-item label="预估单流处理时长(秒)">
                      <a-input-number v-model:value="recommendInput.streamTimeS" :min="1" style="width: 100%" />
                    </a-form-item>
                  </a-col>
                  <a-col :span="8" style="display: flex; align-items: flex-end">
                    <a-button type="primary" ghost style="margin-bottom: 24px" @click="applyRecommendation">应用</a-button>
                  </a-col>
                </a-row>
                <a-alert type="info" show-icon style="margin-bottom: 8px">
                  <template #message>
                    有效容量：{{ recommendPreview.proc }} 处理槽 / {{ recommendPreview.queue }} 队列 →
                    超过 {{ recommendPreview.rejectAt }} 并发开始 429(queue_full)
                    <br />
                    推荐：并发档位 {{ recommendPreview.ladder.join(',') }}｜波数 {{ recommendPreview.waves }}｜
                    idle-timeout {{ recommendPreview.idleTimeout }}s｜单流总时长上限 {{ recommendPreview.totalCap }}s
                  </template>
                </a-alert>
                <a-typography-text type="secondary" style="font-size: 12px">
                  客户端超时必须盖过服务端排队超时，否则会在服务端返回 429(wait_timeout) 前把排队中的请求误判为失败。
                  上面的推荐值会随左侧输入实时重算；点击"应用"会切到阶梯模式并回填到下方参数。
                </a-typography-text>
              </a-collapse-panel>
            </a-collapse>

            <a-form-item label="并发模式">
              <a-radio-group v-model:value="form.concurrency_mode">
                <a-radio-button value="single">单档</a-radio-button>
                <a-radio-button value="stepped">阶梯（扫容量曲线）</a-radio-button>
              </a-radio-group>
            </a-form-item>

            <a-row v-if="form.concurrency_mode === 'single'" :gutter="8">
              <a-col :span="8">
                <a-form-item label="并发数">
                  <a-input-number v-model:value="form.concurrency" :min="1" :max="200" style="width: 100%" />
                </a-form-item>
              </a-col>
              <a-col :span="8">
                <a-form-item label="总请求数">
                  <a-input-number v-model:value="form.count" :min="1" :max="2000" style="width: 100%" />
                </a-form-item>
              </a-col>
              <a-col :span="8">
                <a-form-item label="idle-timeout(秒)">
                  <a-input-number v-model:value="form.idle_timeout" :min="1" style="width: 100%" />
                </a-form-item>
              </a-col>
              <a-col :span="8">
                <a-form-item label="单流总时长上限(秒)">
                  <a-input-number v-model:value="form.max_stream_s" :min="1" style="width: 100%" />
                </a-form-item>
              </a-col>
            </a-row>
            <a-row v-else :gutter="8">
              <a-col :span="12">
                <a-form-item label="并发档位（逗号分隔）">
                  <a-input v-model:value="form.concurrency_steps" placeholder="25,50,100,200,400" />
                </a-form-item>
              </a-col>
              <a-col :span="6">
                <a-form-item label="每档波数">
                  <a-input-number v-model:value="form.waves" :min="1" :max="20" style="width: 100%" />
                </a-form-item>
              </a-col>
              <a-col :span="6">
                <a-form-item label="idle-timeout(秒)">
                  <a-input-number v-model:value="form.idle_timeout" :min="1" style="width: 100%" />
                </a-form-item>
              </a-col>
              <a-col :span="6">
                <a-form-item label="单流总时长上限(秒)">
                  <a-input-number v-model:value="form.max_stream_s" :min="1" style="width: 100%" />
                </a-form-item>
              </a-col>
              <a-col :span="24">
                <a-typography-text type="secondary" style="font-size: 12px">
                  逐档执行，每档流数 = 并发 × 波数：{{ stepsPreview }}
                </a-typography-text>
              </a-col>
              <a-col v-if="form.idle_timeout < 330" :span="24">
                <a-alert type="warning" show-icon banner
                  message="阶梯/过载测试：idle-timeout < 320s 会把排队中的流误判超时，建议 ≥350" />
              </a-col>
            </a-row>

            <a-form-item label="AI 性能建议（压测跑完后，分析统计数据给优化建议，跟上面 customPrompt 无关）">
              <a-space direction="vertical" style="width: 100%">
                <a-switch v-model:checked="form.ai_advice" />
                <a-row v-if="form.ai_advice" :gutter="8">
                  <a-col :span="12">
                    <a-select v-model:value="form.ai_model_id" placeholder="分析用的模型（默认）" style="width: 100%">
                      <a-select-option v-for="m in aiModels" :key="m.id" :value="m.id">
                        {{ m.name }}（{{ m.provider }}）{{ m.is_default_generate ? '· 默认' : '' }}
                      </a-select-option>
                    </a-select>
                  </a-col>
                  <a-col :span="12">
                    <a-select v-model:value="form.ai_prompt_id" placeholder="分析提示词（默认）" style="width: 100%">
                      <a-select-option v-for="p in advicePrompts" :key="p.id" :value="p.id">
                        {{ p.name }}{{ p.is_default ? '（默认）' : '' }}
                      </a-select-option>
                    </a-select>
                  </a-col>
                </a-row>
              </a-space>
            </a-form-item>

            <a-space>
              <a-button type="primary" :loading="isRunning" :disabled="isRunning" @click="startRun">
                {{ isRunning ? '压测进行中…' : '▶ 开始压测' }}
              </a-button>
              <a-button danger :disabled="!isRunning || stopRequested" @click="stopRun">
                {{ stopRequested ? '停止中…' : '■ 停止' }}
              </a-button>
            </a-space>
          </a-form>
        </a-card>
      </a-col>

      <a-col :span="14">
        <a-card title="结果" size="small">
          <template v-if="isRunning">
            <a-progress :percent="progressPercent" status="active" />
            <a-typography-text v-if="progress.level_total" type="secondary">
              阶梯档位 {{ progress.level_idx }}/{{ progress.level_total }}（当前并发={{ progress.current_level }}）
            </a-typography-text>
            <a-descriptions :column="2" size="small" style="margin-top: 12px">
              <a-descriptions-item label="已完成/总数">
                {{ progress.completed ?? 0 }} / {{ progress.total ?? form.count }}
              </a-descriptions-item>
              <a-descriptions-item label="耗时(s)">{{ progress.elapsed ?? 0 }}</a-descriptions-item>
              <a-descriptions-item label="成功率">{{ progress.success_rate ?? 0 }}%</a-descriptions-item>
              <a-descriptions-item label="平均 TTFB">{{ progress.avg_ttfb_ms ?? 0 }} ms</a-descriptions-item>
            </a-descriptions>
            <template v-if="progress.recent_errors && progress.recent_errors.length">
              <h4 style="margin-top: 12px">最近失败（运行中，实时）</h4>
              <a-list size="small" bordered :data-source="progress.recent_errors">
                <template #renderItem="{ item }">
                  <a-list-item>
                    <span style="white-space: pre-wrap; font-size: 12px">{{ item }}</span>
                  </a-list-item>
                </template>
              </a-list>
            </template>
          </template>

          <template v-else-if="result?.stepped">
            <a-alert
              :type="result.status === 'success' ? 'success' : 'warning'"
              :message="`阶梯压测完成：${result.status}`"
              show-icon
              style="margin-bottom: 12px"
            />
            <a-table
              size="small"
              :data-source="steppedRows"
              :columns="steppedColumns"
              :pagination="false"
              row-key="concurrency"
            />
            <h4 style="margin-top: 16px">AI 阶梯容量分析（基于完整曲线）</h4>
            <a-typography-paragraph style="white-space: pre-wrap">{{ result.ai_advice }}</a-typography-paragraph>
            <a-space>
              <a-button size="small" @click="downloadReport">下载MD报告</a-button>
              <a-button size="small" @click="downloadHtmlReport">下载HTML报告</a-button>
              <a-button size="small" @click="copyShareLink">复制分享链接</a-button>
            </a-space>
          </template>

          <template v-else-if="result">
            <a-alert
              :type="result.status === 'success' ? 'success' : 'warning'"
              :message="`压测完成：${result.status}`"
              show-icon
              style="margin-bottom: 12px"
            />
            <a-descriptions :column="2" size="small" bordered>
              <a-descriptions-item label="总请求数">{{ result.stats?.total }}</a-descriptions-item>
              <a-descriptions-item label="接纳完成率">{{ result.stats?.accepted_success_rate }}%</a-descriptions-item>
              <a-descriptions-item label="被限流(429)">{{ result.stats?.rate_limited }}</a-descriptions-item>
              <a-descriptions-item label="真实失败">{{ result.stats?.failed }}</a-descriptions-item>
              <a-descriptions-item label="TTFB P50（仅接纳流）">{{ result.stats?.ttfb_ms?.p50 }} ms</a-descriptions-item>
              <a-descriptions-item label="TTFB P95（仅接纳流）">{{ result.stats?.ttfb_ms?.p95 }} ms</a-descriptions-item>
              <a-descriptions-item label="TTFB P99（仅接纳流）">{{ result.stats?.ttfb_ms?.p99 }} ms</a-descriptions-item>
              <a-descriptions-item label="半完成率">{{ result.stats?.final_only_rate }}%</a-descriptions-item>
            </a-descriptions>

            <template v-if="result.stats?.error_msgs && Object.keys(result.stats.error_msgs).length">
              <h4 style="margin-top: 16px">失败样本</h4>
              <a-list size="small" bordered :data-source="Object.entries(result.stats.error_msgs)">
                <template #renderItem="{ item }">
                  <a-list-item>
                    <span style="white-space: pre-wrap">{{ item[0] }} × {{ item[1] }}</span>
                  </a-list-item>
                </template>
              </a-list>
            </template>

            <h4 style="margin-top: 16px">AI 性能建议</h4>
            <a-typography-paragraph style="white-space: pre-wrap">{{ result.ai_advice }}</a-typography-paragraph>

            <template v-if="result.full_response">
              <h4 style="margin-top: 16px">完整响应（单请求调试）</h4>
              <a-descriptions :column="1" size="small" bordered style="margin-bottom: 12px">
                <a-descriptions-item label="HTTP 状态码">{{ result.full_response.status }}</a-descriptions-item>
                <a-descriptions-item label="响应头">
                  <pre style="margin: 0; font-size: 12px">{{ fullHeadersText }}</pre>
                </a-descriptions-item>
              </a-descriptions>
              <a-collapse size="small" :default-active-key="fullResponseDefaultKey">
                <a-collapse-panel v-if="result.full_response.request_plaintext" key="request_plaintext" header="请求（明文 body）">
                  <pre style="margin: 0; font-size: 12px; background: #1f1f1f; color: #d9d9d9; border: 1px solid #303030; padding: 8px; overflow: auto; max-height: 400px; white-space: pre-wrap; word-break: break-all">{{ fullRequestPlaintext }}</pre>
                </a-collapse-panel>
                <a-collapse-panel v-if="result.full_response.request" key="request" header="请求（密文，可给开发复现）">
                  <pre style="margin: 0; font-size: 12px; background: #1f1f1f; color: #d9d9d9; border: 1px solid #303030; padding: 8px; overflow: auto; max-height: 400px; white-space: pre-wrap; word-break: break-all">{{ result.full_response.request }}</pre>
                </a-collapse-panel>
                <a-collapse-panel v-if="result.full_response.decrypted" key="decrypted" header="解密后错误（非 SSE 响应）">
                  <pre style="margin: 0; font-size: 12px; background: #1f1f1f; color: #d9d9d9; border: 1px solid #303030; padding: 8px; overflow: auto; max-height: 400px; white-space: pre-wrap; word-break: break-all">{{ fullDecryptedText }}</pre>
                </a-collapse-panel>
                <a-collapse-panel key="events" header="解析后事件（event → data）">
                  <div
                    v-for="(ev, i) in (result.full_response.events || [])"
                    :key="i"
                    style="margin-bottom: 8px"
                  >
                    <a-tag color="blue">{{ ev.event }}</a-tag>
                    <pre style="margin: 4px 0 0; font-size: 12px; background: #1f1f1f; color: #d9d9d9; border: 1px solid #303030; padding: 8px; white-space: pre-wrap; word-break: break-all">{{ fmtEventData(ev.data) }}</pre>
                  </div>
                  <a-empty v-if="!(result.full_response.events && result.full_response.events.length)" description="无事件" />
                </a-collapse-panel>
                <a-collapse-panel key="raw" header="原始 SSE 流">
                  <pre style="margin: 0; font-size: 12px; background: #1f1f1f; color: #d9d9d9; border: 1px solid #303030; padding: 8px; overflow: auto; max-height: 400px; white-space: pre-wrap; word-break: break-all">{{ result.full_response.raw_sse }}</pre>
                </a-collapse-panel>
              </a-collapse>
            </template>

            <a-space>
              <a-button size="small" @click="downloadReport">下载MD报告</a-button>
              <a-button size="small" @click="downloadHtmlReport">下载HTML报告</a-button>
              <a-button size="small" @click="copyShareLink">复制分享链接</a-button>
            </a-space>
          </template>

          <a-empty v-else description="尚未开始压测" />
        </a-card>
      </a-col>
    </a-row>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { storeToRefs } from 'pinia'
import { message } from 'ant-design-vue'
import { InfoCircleOutlined } from '@ant-design/icons-vue'
import { specializedTestApi } from '@/modules/specialized-testing/api/specializedTestApi'
import { settingsApi } from '@/api'
import { useSpecializedTestStore } from '@/stores/specializedTest'
import { buildReportFilename, copyText, reportHtmlUrl } from '@/utils/specializedReport'
import { recommendCapacityTest } from '@/utils/capacityRecommend'
import EnvCredentialConfig from './EnvCredentialConfig.vue'
import TokenInput from './TokenInput.vue'

const store = useSpecializedTestStore('sse')
const { progress, result, isRunning, stopRequested } = storeToRefs(store)

const e2eeTip = '正式网关（cn.ugeecloud.com）强制 E2EE：不带 X-E2EE: v1 会返回 400 E2EE_REQUIRED。'
  + '排队期间无事件，idle-timeout 须 > 服务端排队超时 320s，否则排队中的流会被误判超时——'
  + '过载/阶梯测试建议把 idle-timeout 调到 350 以上。'

const envVariables = ref<Record<string, string>>({})

// 新版契约的 14 个 canonical localeCode（inputLanguage/outputLanguage 显式值；2026-08-27 新增 ar-SA）
const LOCALES = ['zh-CN', 'zh-HK', 'zh-TW', 'en-US', 'de-DE', 'ar-SA', 'es-ES', 'fr-FR', 'it-IT', 'ja-JP', 'ko-KR', 'pl-PL', 'pt-BR', 'ru-RU']

const form = reactive({
  environment_id: undefined as string | undefined,
  base_url_var: undefined as string | undefined,
  app_key_var: undefined as string | undefined,
  secret_key_var: undefined as string | undefined,
  cert_variable_key: undefined as string | undefined,
  cert_id: undefined as string | undefined,
  token: '',
  content: '',
  thinking: undefined as string | undefined,
  custom_prompt: undefined as string | undefined,
  stream: true,
  input_language: undefined as string | undefined,
  output_language: undefined as string | undefined,
  provider: undefined as string | undefined,
  model: undefined as string | undefined,
  meeting_date: undefined as string | undefined,
  concurrency: 10,
  count: 30,
  concurrency_mode: 'single' as 'single' | 'stepped',
  concurrency_steps: '25,50,100,200,400',
  waves: 1,
  idle_timeout: 90,
  max_stream_s: 300,
  e2ee: true,
  ai_advice: true,
  ai_model_id: undefined as string | undefined,
  ai_prompt_id: undefined as string | undefined,
})

function handleEnvVariables(vars: Record<string, string>) {
  envVariables.value = vars
}

const progressPercent = computed(() => {
  const total = progress.value.total || form.count
  const completed = progress.value.completed || 0
  return total ? Math.round((completed / total) * 100) : 0
})

const stepsPreview = computed(() => {
  const steps = form.concurrency_steps.split(',').map(s => s.trim()).filter(s => /^\d+$/.test(s))
  if (!steps.length) return '（档位无效）'
  return steps.map(c => `${c}→${Number(c) * form.waves}`).join('  ')
})

// ============== 根据服务端限流配置推荐压测参数 ==============
const recommendInput = reactive({
  maxConcurrency: 50,
  instances: 2,
  maxQueue: 200,
  queueWaitTimeoutS: 320,
  streamTimeS: 50,
})

const recommendPreview = computed(() => recommendCapacityTest({ ...recommendInput, protocol: 'sse' }))

function applyRecommendation() {
  const rec = recommendPreview.value
  form.concurrency_mode = 'stepped'
  form.concurrency_steps = rec.ladder.join(',')
  form.waves = rec.waves
  form.idle_timeout = rec.idleTimeout
  form.max_stream_s = rec.totalCap
  message.success(`已回填：并发档位 ${rec.ladder.join(',')}，idle-timeout ${rec.idleTimeout}s，单流总时长上限 ${rec.totalCap}s`)
}

// ============== 提示词模板（业务 customPrompt，发给被测接口） ==============
const ssePrompts = ref<any[]>([])
const selectedPromptId = ref<string | undefined>(undefined)

// ============== AI 性能建议用的模型 + 分析提示词（跟上面是两回事，压测完后我们自己分析统计数据用） ==============
const aiModels = ref<any[]>([])
const advicePrompts = ref<any[]>([])

async function loadPrompts() {
  try {
    const all = await settingsApi.listPrompts()
    ssePrompts.value = all.filter((p: any) => p.type === 'specialized_sse_prompt')

    advicePrompts.value = all.filter((p: any) => p.type === 'specialized_sse_advice')
    const defaultAdvicePrompt = advicePrompts.value.find((p: any) => p.is_default)
    if (defaultAdvicePrompt) form.ai_prompt_id = defaultAdvicePrompt.id
  } catch (e) {
    // 提示词模板加载失败不阻塞压测本身，静默即可
  }
}

async function loadAiModels() {
  try {
    aiModels.value = await settingsApi.listAiModels()
    const defaultModel = aiModels.value.find((m: any) => m.is_default_generate)
    if (defaultModel) form.ai_model_id = defaultModel.id
  } catch (e) {
    // AI 模型列表加载失败不阻塞压测本身，静默即可
  }
}

function applyPromptTemplate(id: string | undefined) {
  selectedPromptId.value = id
  const tpl = ssePrompts.value.find(p => p.id === id)
  form.custom_prompt = tpl ? tpl.content : ''
}

// ============== 会议原文文件上传 ==============
function handleContentFile(file: File) {
  const reader = new FileReader()
  reader.onload = () => {
    form.content = String(reader.result || '')
  }
  reader.readAsText(file, 'utf-8')
  return false
}

// ============== 阶梯结果展示 ==============
const steppedColumns = [
  { title: '并发', dataIndex: 'concurrency' },
  { title: '流数', dataIndex: 'total' },
  { title: '接纳完成率', dataIndex: 'accepted_success_rate' },
  { title: '429率', dataIndex: 'rate_limited_rate' },
  { title: '真实失败', dataIndex: 'failed' },
  { title: 'TTFB P50', dataIndex: 'p50' },
  { title: 'TTFB P95', dataIndex: 'p95' },
]
const steppedRows = computed(() => {
  const per = result.value?.per_level || []
  return per.map((lvl: any) => ({
    concurrency: lvl.concurrency,
    total: lvl.stats.total,
    accepted_success_rate: `${lvl.stats.accepted_success_rate}%`,
    rate_limited_rate: `${lvl.stats.rate_limited_rate}%`,
    failed: lvl.stats.failed,
    p50: `${lvl.stats.ttfb_ms.p50} ms`,
    p95: `${lvl.stats.ttfb_ms.p95} ms`,
  }))
})

// ============== 完整响应（单请求调试）展示 ==============
const fullHeadersText = computed(() => {
  const h = result.value?.full_response?.headers
  if (!h) return ''
  return Object.entries(h).map(([k, v]) => `${k}: ${v}`).join('\n')
})

function fmtEventData(data: any) {
  if (typeof data === 'string') return data
  try {
    return JSON.stringify(data, null, 2)
  } catch {
    return String(data)
  }
}

const fullDecryptedText = computed(() => {
  const d = result.value?.full_response?.decrypted
  if (d == null) return ''
  try {
    return JSON.stringify(d, null, 2)
  } catch {
    return String(d)
  }
})

const fullRequestPlaintext = computed(() => {
  const p = result.value?.full_response?.request_plaintext
  if (p == null) return ''
  try {
    return JSON.stringify(p, null, 2)
  } catch {
    return String(p)
  }
})

const fullResponseDefaultKey = computed(() => {
  return result.value?.full_response?.decrypted ? ['decrypted'] : ['events']
})

async function startRun() {
  if (!form.environment_id) {
    message.warning('请先选择环境')
    return
  }
  if (!form.base_url_var || !form.app_key_var || !form.secret_key_var) {
    message.warning('请把 base_url / app_key / secret_key 分别映射到环境里的一个变量')
    return
  }
  if (!form.token) {
    message.warning('请填写 Token')
    return
  }
  if (form.e2ee && !form.cert_variable_key) {
    message.warning('请选择证书变量（或先去「接口测试 → 环境变量」为该环境配置证书变量）')
    return
  }
  if (form.concurrency_mode === 'stepped' && !stepsPreview.value.includes('→')) {
    message.warning('请填写有效的并发档位')
    return
  }
  try {
    const res = await specializedTestApi.runSse({ ...form })
    store.connect(res.run_id)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '启动压测失败')
  }
}

async function stopRun() {
  const res = await store.requestStop()
  if (res.ok) {
    message.info('已发送停止信号，可能还有请求正在飞行中，需要等它们完成或超时才会真正停下')
  } else {
    message.error(res.message || '停止失败')
  }
}

function downloadReport() {
  const md = result.value?.report_md
  if (!md || !store.runId) return
  const blob = new Blob([md], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = buildReportFilename({ test_type: 'sse', started_at: new Date().toISOString(), id: store.runId }, 'md')
  a.click()
  URL.revokeObjectURL(url)
}

function downloadHtmlReport() {
  if (!result.value?.report_md || !store.runId) return
  const a = document.createElement('a')
  a.href = reportHtmlUrl(store.runId)
  a.download = buildReportFilename({ test_type: 'sse', started_at: new Date().toISOString(), id: store.runId }, 'html')
  a.click()
}

async function copyShareLink() {
  if (!result.value?.report_md || !store.runId) return
  const ok = await copyText(reportHtmlUrl(store.runId))
  if (ok) {
    message.success('分享链接已复制，不需要登录 NovaDev 即可直接打开')
  } else {
    message.error('复制失败，请手动复制：' + reportHtmlUrl(store.runId))
  }
}

onMounted(() => {
  loadPrompts()
  loadAiModels()
})
onUnmounted(() => {
  store.disconnect()
})
</script>

<style scoped>
.sse-panel {
  margin-top: 8px;
}
</style>
