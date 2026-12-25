<template>
  <div class="asr-panel">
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

            <a-form-item label="提交方式">
              <a-select v-model:value="form.mode">
                <a-select-option value="file">统一 ASR（本地文件 multipart 直传）</a-select-option>
                <a-select-option value="url">统一 ASR（audioUrl，JSON 提交）</a-select-option>
              </a-select>
            </a-form-item>

            <a-form-item v-if="form.mode === 'file'" label="音频文件（本地直传 multipart）">
              <a-upload
                :file-list="fileList"
                :before-upload="handleBeforeUpload"
                :max-count="1"
                @remove="handleRemoveFile"
              >
                <a-button>选择音频文件</a-button>
              </a-upload>
            </a-form-item>

            <a-form-item v-else label="音频来源">
              <a-checkbox v-model:checked="useOss" style="margin-bottom: 8px">
                📤 上传本地文件到 OSS 获取 URL（复刻断网恢复后走 audioUrl 补传的真实链路）
              </a-checkbox>
              <div v-if="useOss" style="margin-bottom: 8px; font-size: 12px; color: rgba(0, 0, 0, 0.45)">
                OSS 补传链路将使用 workloadKind=GAP_Q（整段音频异步提交，chunkBoundary 自动为 FINAL，支持整段长音频）。
                GAP_Q 提交后服务端可能返回 202（仍在处理），压测器会自动轮询直到拿到最终结果。
              </div>
              <a-row v-if="useOss" :gutter="8" style="margin-bottom: 8px">
                <a-col :span="12">
                  <a-form-item label="轮询兜底间隔(秒)" style="margin-bottom: 0">
                    <a-input-number v-model:value="form.gap_poll_interval" :min="1" style="width: 100%" />
                    <div style="font-size: 12px; color: rgba(0, 0, 0, 0.45)">服务端 202 响应带 Retry-After 头时优先用那个值</div>
                  </a-form-item>
                </a-col>
                <a-col :span="12">
                  <a-form-item label="轮询总超时(秒)" style="margin-bottom: 0">
                    <a-input-number v-model:value="form.gap_max_wait" :min="1" style="width: 100%" />
                    <div style="font-size: 12px; color: rgba(0, 0, 0, 0.45)">从首次提交起算，超过仍未完成判定超时失败</div>
                  </a-form-item>
                </a-col>
              </a-row>
              <template v-if="useOss">
                <a-upload
                  :file-list="ossFileList"
                  :before-upload="handleOssFileSelect"
                  :max-count="1"
                  @remove="ossFileList = []; ossFile = null"
                >
                  <a-button>选择音频文件（将传 OSS 后用其签名 URL 请求）</a-button>
                </a-upload>
                <a-button
                  type="primary"
                  ghost
                  :disabled="!ossFile"
                  :loading="ossUploading"
                  style="margin-top: 8px"
                  @click="handleOssUpload"
                >
                  上传到 OSS 并填入 URL
                </a-button>
              </template>
              <a-input
                v-model:value="form.audio_url"
                style="margin-top: 8px"
                placeholder="audioUrl（公网可访问；可用上方按钮从本地文件上传获取）"
              />
            </a-form-item>

            <a-collapse ghost style="margin-bottom: 12px">
              <a-collapse-panel key="audio-params" header="音频/分片参数">
                <a-row :gutter="8">
                  <a-col :span="12">
                    <a-form-item label="audioFormat">
                      <a-select v-model:value="form.audio_format">
                        <a-select-option value="ogg">ogg</a-select-option>
                        <a-select-option value="wav">wav</a-select-option>
                        <a-select-option value="opus">opus</a-select-option>
                      </a-select>
                    </a-form-item>
                  </a-col>
                  <a-col :span="12">
                    <a-form-item label="chunkStartMs">
                      <a-input-number v-model:value="form.chunk_start_ms" :min="0" style="width: 100%" />
                    </a-form-item>
                  </a-col>
                  <a-col :span="12">
                    <a-form-item label="chunkEndMs">
                      <a-input-number v-model:value="form.chunk_end_ms" :min="1" style="width: 100%" />
                    </a-form-item>
                  </a-col>
                  <a-col :span="12">
                    <a-form-item label="isFinal（开=FINAL 结束当前录音，关=CONTINUE 继续）">
                      <a-switch v-model:checked="form.is_final" />
                    </a-form-item>
                  </a-col>
                </a-row>
              </a-collapse-panel>
              <a-collapse-panel key="model-override" header="选模覆盖（可选，留空=auto）">
                <a-row :gutter="8">
                  <a-col :span="24">
                    <a-form-item label="X-ASR-Language">
                      <a-input v-model:value="form.asr_language" placeholder="留空=auto，由 Catalog/默认语言路由决定" />
                    </a-form-item>
                  </a-col>
                  <a-col :span="24">
                    <a-form-item label="X-ASR-Provider">
                      <a-input v-model:value="form.asr_provider" placeholder="留空=auto，才有资格进入 A/B；显式值是客户端覆盖" />
                    </a-form-item>
                  </a-col>
                  <a-col :span="24">
                    <a-form-item label="X-ASR-Model">
                      <a-input v-model:value="form.asr_model" placeholder="留空=auto，使用语言路由；显式值必须属于 allowed" />
                    </a-form-item>
                  </a-col>
                </a-row>
              </a-collapse-panel>
            </a-collapse>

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
                  <a-col :span="12">
                    <a-form-item label="单台最大并发">
                      <a-input-number v-model:value="recommendInput.maxConcurrency" :min="1" style="width: 100%" />
                    </a-form-item>
                  </a-col>
                  <a-col :span="12">
                    <a-form-item label="实例数">
                      <a-input-number v-model:value="recommendInput.instances" :min="1" style="width: 100%" />
                    </a-form-item>
                  </a-col>
                  <a-col :span="12">
                    <a-form-item label="单台最大队列">
                      <a-input-number v-model:value="recommendInput.maxQueue" :min="0" style="width: 100%" />
                    </a-form-item>
                  </a-col>
                  <a-col :span="12">
                    <a-form-item label="排队超时(秒)">
                      <a-input-number v-model:value="recommendInput.queueWaitTimeoutS" :min="1" style="width: 100%" />
                    </a-form-item>
                  </a-col>
                  <a-col :span="12">
                    <a-form-item label="预估单请求处理时长(秒)">
                      <a-input-number v-model:value="recommendInput.streamTimeS" :min="1" style="width: 100%" />
                    </a-form-item>
                  </a-col>
                  <a-col :span="12" style="display: flex; align-items: flex-end">
                    <a-button type="primary" ghost style="margin-bottom: 24px" @click="applyRecommendation">应用</a-button>
                  </a-col>
                </a-row>
                <a-alert type="info" show-icon style="margin-bottom: 8px">
                  <template #message>
                    有效容量：{{ recommendPreview.proc }} 处理槽 / {{ recommendPreview.queue }} 队列 →
                    超过 {{ recommendPreview.rejectAt }} 并发开始 429(queue_full)
                    <br />
                    推荐：并发档位 {{ recommendPreview.ladder.join(',') }}｜波数 {{ recommendPreview.waves }}｜
                    超时 {{ recommendPreview.totalCap }}s
                  </template>
                </a-alert>
                <a-typography-text type="secondary" style="font-size: 12px">
                  客户端超时必须盖过服务端排队超时，否则会在服务端返回 429(wait_timeout) 前把排队中的请求误判为失败。
                  queue_full 需要较高并发才能触发，触发不了可以换更长的音频在较低并发下命中限流。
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
                  <a-input-number v-model:value="form.concurrency" :min="1" :max="50" style="width: 100%" />
                </a-form-item>
              </a-col>
              <a-col :span="8">
                <a-form-item label="总请求数">
                  <a-input-number v-model:value="form.count" :min="1" :max="500" style="width: 100%" />
                </a-form-item>
              </a-col>
              <a-col :span="8">
                <a-form-item label="超时(秒)">
                  <a-input-number v-model:value="form.timeout" :min="1" style="width: 100%" />
                </a-form-item>
              </a-col>
            </a-row>
            <a-row v-else :gutter="8">
              <a-col :span="12">
                <a-form-item label="并发档位（逗号分隔）">
                  <a-input v-model:value="form.concurrency_steps" placeholder="5,10,20,50,100" />
                </a-form-item>
              </a-col>
              <a-col :span="6">
                <a-form-item label="每档波数">
                  <a-input-number v-model:value="form.waves" :min="1" :max="20" style="width: 100%" />
                </a-form-item>
              </a-col>
              <a-col :span="6">
                <a-form-item label="超时(秒)">
                  <a-input-number v-model:value="form.timeout" :min="1" style="width: 100%" />
                </a-form-item>
              </a-col>
              <a-col :span="24">
                <a-typography-text type="secondary" style="font-size: 12px">
                  逐档执行，每档请求数 = 并发 × 波数：{{ stepsPreview }}
                </a-typography-text>
              </a-col>
            </a-row>

            <a-form-item label="AI 性能建议（压测跑完后，分析统计数据给优化建议）">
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
              <a-descriptions-item label="平均延迟">{{ progress.avg_latency_ms ?? 0 }} ms</a-descriptions-item>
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
              <a-descriptions-item label="接纳成功率">{{ result.stats?.accepted_success_rate }}%</a-descriptions-item>
              <a-descriptions-item label="被限流(429)">{{ result.stats?.rate_limited }}</a-descriptions-item>
              <a-descriptions-item label="真实失败">{{ result.stats?.failed }}</a-descriptions-item>
              <a-descriptions-item label="延迟 P50（仅接纳请求）">{{ fmtS(result.stats?.latency_ms?.p50) }} s</a-descriptions-item>
              <a-descriptions-item label="延迟 P95（仅接纳请求）">{{ fmtS(result.stats?.latency_ms?.p95) }} s</a-descriptions-item>
              <a-descriptions-item label="延迟 P99（仅接纳请求）">{{ fmtS(result.stats?.latency_ms?.p99) }} s</a-descriptions-item>
              <a-descriptions-item label="Provider 分布">{{ result.stats?.provider_dist }}</a-descriptions-item>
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
              <a-collapse size="small" :default-active-key="['payload']">
                <a-collapse-panel v-if="result.full_response.request_plaintext" key="request_plaintext" header="请求（明文 body）">
                  <pre style="margin: 0; font-size: 12px; background: #1f1f1f; color: #d9d9d9; border: 1px solid #303030; padding: 8px; overflow: auto; max-height: 400px; white-space: pre-wrap; word-break: break-all">{{ fullRequestPlaintext }}</pre>
                </a-collapse-panel>
                <a-collapse-panel v-if="result.full_response.request" key="request" header="请求（密文，可给开发复现）">
                  <pre style="margin: 0; font-size: 12px; background: #1f1f1f; color: #d9d9d9; border: 1px solid #303030; padding: 8px; overflow: auto; max-height: 400px; white-space: pre-wrap; word-break: break-all">{{ result.full_response.request }}</pre>
                </a-collapse-panel>
                <a-collapse-panel key="payload" header="响应体（解密后 JSON）">
                  <pre style="margin: 0; font-size: 12px; background: #1f1f1f; color: #d9d9d9; border: 1px solid #303030; padding: 8px; overflow: auto; max-height: 400px; white-space: pre-wrap; word-break: break-all">{{ fullPayloadText }}</pre>
                </a-collapse-panel>
                <a-collapse-panel key="raw" header="原始响应文本">
                  <pre style="margin: 0; font-size: 12px; background: #1f1f1f; color: #d9d9d9; border: 1px solid #303030; padding: 8px; overflow: auto; max-height: 400px; white-space: pre-wrap; word-break: break-all">{{ result.full_response.raw }}</pre>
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
import type { UploadFile } from 'ant-design-vue'
import { InfoCircleOutlined } from '@ant-design/icons-vue'
import { specializedTestApi } from '@/modules/specialized-testing/api/specializedTestApi'
import { settingsApi } from '@/api'
import { useSpecializedTestStore } from '@/stores/specializedTest'
import { buildReportFilename, copyText, reportHtmlUrl } from '@/utils/specializedReport'
import { recommendCapacityTest } from '@/utils/capacityRecommend'
import EnvCredentialConfig from './EnvCredentialConfig.vue'
import TokenInput from './TokenInput.vue'

const store = useSpecializedTestStore('asr')
const { progress, result, isRunning, stopRequested } = storeToRefs(store)

const e2eeTip = '正式网关（cn.ugeecloud.com）强制 E2EE：不带 X-E2EE: v1 会返回 400 E2EE_REQUIRED。'
  + 'ASR 转写较慢，服务端排队超时约 240s，超时(秒)参数须相应放宽，'
  + '否则排队中的请求会先被客户端超时误判为失败。'

const envVariables = ref<Record<string, string>>({})

const form = reactive({
  environment_id: undefined as string | undefined,
  base_url_var: undefined as string | undefined,
  app_key_var: undefined as string | undefined,
  secret_key_var: undefined as string | undefined,
  cert_variable_key: undefined as string | undefined,
  cert_id: undefined as string | undefined,
  token: '',
  mode: 'file' as 'file' | 'url',
  audio_url: '',
  audio_format: 'ogg',
  chunk_start_ms: 0,
  chunk_end_ms: 30000,
  is_final: false,
  asr_language: '',
  asr_provider: '',
  asr_model: '',
  gap_poll_interval: 5,
  gap_max_wait: 300,
  concurrency: 3,
  count: 6,
  concurrency_mode: 'single' as 'single' | 'stepped',
  concurrency_steps: '5,10,20,50,100',
  waves: 1,
  timeout: 600,
  e2ee: true,
  ai_advice: true,
  ai_model_id: undefined as string | undefined,
  ai_prompt_id: undefined as string | undefined,
})

function handleEnvVariables(vars: Record<string, string>) {
  envVariables.value = vars
}

const fileList = ref<UploadFile[]>([])
const rawFile = ref<File | null>(null)

// url 模式：先传 OSS 拿 URL 再回填 audioUrl（两步交互，跟原 api-test 页面一致）
const useOss = ref(false)
const ossFileList = ref<UploadFile[]>([])
const ossFile = ref<File | null>(null)
const ossUploading = ref(false)

function handleOssFileSelect(file: File) {
  ossFile.value = file
  ossFileList.value = [{ uid: '1', name: file.name, status: 'done' } as UploadFile]
  return false
}

async function handleOssUpload() {
  if (!ossFile.value) return
  if (!form.environment_id || !form.base_url_var || !form.app_key_var || !form.secret_key_var) {
    message.warning('请先选择环境并完成 base_url/app_key/secret_key 的变量映射')
    return
  }
  if (!form.token) {
    message.warning('上传需要 token：请先在上方填好 Token')
    return
  }
  ossUploading.value = true
  try {
    const fd = new FormData()
    fd.append('environment_id', form.environment_id)
    fd.append('base_url_var', form.base_url_var)
    fd.append('app_key_var', form.app_key_var)
    fd.append('secret_key_var', form.secret_key_var)
    fd.append('token', form.token)
    fd.append('audio_file', ossFile.value)
    const res = await specializedTestApi.uploadAsrOss(fd)
    form.audio_url = res.url
    message.success('已上传，URL 已填入')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || 'OSS 上传失败')
  } finally {
    ossUploading.value = false
  }
}

// AI 性能建议用的模型 + 分析提示词（压测跑完后我们自己分析统计数据用，跟 ASR 本身无关）
const aiModels = ref<any[]>([])
const advicePrompts = ref<any[]>([])

async function loadAiAdviceOptions() {
  try {
    aiModels.value = await settingsApi.listAiModels()
    const defaultModel = aiModels.value.find((m: any) => m.is_default_generate)
    if (defaultModel) form.ai_model_id = defaultModel.id
  } catch (e) {
    // 静默即可，不阻塞压测本身
  }
  try {
    const all = await settingsApi.listPrompts()
    advicePrompts.value = all.filter((p: any) => p.type === 'specialized_asr_advice')
    const defaultPrompt = advicePrompts.value.find((p: any) => p.is_default)
    if (defaultPrompt) form.ai_prompt_id = defaultPrompt.id
  } catch (e) {
    // 静默即可，不阻塞压测本身
  }
}

onMounted(loadAiAdviceOptions)

function handleBeforeUpload(file: File) {
  rawFile.value = file
  fileList.value = [{ uid: '1', name: file.name, status: 'done' } as UploadFile]
  return false
}

function handleRemoveFile() {
  rawFile.value = null
  fileList.value = []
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
  maxConcurrency: 5,
  instances: 2,
  maxQueue: 200,
  queueWaitTimeoutS: 240,
  streamTimeS: 80,
})

const recommendPreview = computed(() => recommendCapacityTest({ ...recommendInput, protocol: 'asr' }))

function applyRecommendation() {
  const rec = recommendPreview.value
  form.concurrency_mode = 'stepped'
  form.concurrency_steps = rec.ladder.join(',')
  form.waves = rec.waves
  form.timeout = rec.totalCap
  message.success(`已回填：并发档位 ${rec.ladder.join(',')}，超时 ${rec.totalCap}s`)
}

function fmtS(ms: number | undefined) {
  return ms == null ? '-' : (ms / 1000).toFixed(1)
}

const steppedColumns = [
  { title: '并发', dataIndex: 'concurrency' },
  { title: '请求数', dataIndex: 'total' },
  { title: '接纳成功率', dataIndex: 'accepted_success_rate' },
  { title: '429率', dataIndex: 'rate_limited_rate' },
  { title: '真实失败', dataIndex: 'failed' },
  { title: '延迟 P50', dataIndex: 'p50' },
  { title: '延迟 P95', dataIndex: 'p95' },
]
const steppedRows = computed(() => {
  const per = result.value?.per_level || []
  return per.map((lvl: any) => ({
    concurrency: lvl.concurrency,
    total: lvl.stats.total,
    accepted_success_rate: `${lvl.stats.accepted_success_rate}%`,
    rate_limited_rate: `${lvl.stats.rate_limited_rate}%`,
    failed: lvl.stats.failed,
    p50: `${fmtS(lvl.stats.latency_ms.p50)} s`,
    p95: `${fmtS(lvl.stats.latency_ms.p95)} s`,
  }))
})

// ============== 完整响应（单请求调试）展示 ==============
const fullHeadersText = computed(() => {
  const h = result.value?.full_response?.headers
  if (!h) return ''
  return Object.entries(h).map(([k, v]) => `${k}: ${v}`).join('\n')
})

const fullPayloadText = computed(() => {
  const p = result.value?.full_response?.payload
  if (p == null) return '（无 payload）'
  try {
    return JSON.stringify(p, null, 2)
  } catch {
    return String(p)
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
  if (form.mode === 'file' && !rawFile.value) {
    message.warning('请选择音频文件')
    return
  }
  if (form.mode === 'url' && !form.audio_url) {
    message.warning('请填写音频 URL')
    return
  }
  if (form.concurrency_mode === 'stepped' && !stepsPreview.value.includes('→')) {
    message.warning('请填写有效的并发档位')
    return
  }

  const fd = new FormData()
  fd.append('environment_id', form.environment_id)
  fd.append('base_url_var', form.base_url_var)
  fd.append('app_key_var', form.app_key_var)
  fd.append('secret_key_var', form.secret_key_var)
  fd.append('token', form.token)
  fd.append('mode', form.mode)
  if (form.mode === 'url') fd.append('audio_url', form.audio_url)
  fd.append('audio_format', form.audio_format)
  fd.append('chunk_start_ms', String(form.chunk_start_ms))
  fd.append('chunk_end_ms', String(form.chunk_end_ms))
  fd.append('is_final', String(form.is_final))
  if (form.asr_language) fd.append('asr_language', form.asr_language)
  if (form.asr_provider) fd.append('asr_provider', form.asr_provider)
  if (form.asr_model) fd.append('asr_model', form.asr_model)
  // OSS 补传链路（断网期间封口、恢复后整段补传）必须走 GAP_Q 才能支持长音频
  fd.append('workload_kind', form.mode === 'url' && useOss.value ? 'GAP_Q' : 'CHUNK_Q')
  fd.append('gap_poll_interval', String(form.gap_poll_interval))
  fd.append('gap_poll_timeout', String(form.gap_max_wait))
  fd.append('concurrency', String(form.concurrency))
  fd.append('count', String(form.count))
  fd.append('concurrency_mode', form.concurrency_mode)
  fd.append('concurrency_steps', form.concurrency_steps)
  fd.append('waves', String(form.waves))
  fd.append('timeout', String(form.timeout))
  fd.append('e2ee', String(form.e2ee))
  if (form.e2ee && form.cert_variable_key) fd.append('cert_variable_key', form.cert_variable_key)
  if (form.e2ee && form.cert_id) fd.append('cert_id', form.cert_id)
  fd.append('ai_advice', String(form.ai_advice))
  if (form.ai_model_id) fd.append('ai_model_id', form.ai_model_id)
  if (form.ai_prompt_id) fd.append('ai_prompt_id', form.ai_prompt_id)
  if (form.mode === 'file' && rawFile.value) fd.append('audio_file', rawFile.value)

  try {
    const res = await specializedTestApi.runAsr(fd)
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
  a.download = buildReportFilename({ test_type: 'asr', started_at: new Date().toISOString(), id: store.runId }, 'md')
  a.click()
  URL.revokeObjectURL(url)
}

function downloadHtmlReport() {
  if (!result.value?.report_md || !store.runId) return
  const a = document.createElement('a')
  a.href = reportHtmlUrl(store.runId)
  a.download = buildReportFilename({ test_type: 'asr', started_at: new Date().toISOString(), id: store.runId }, 'html')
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

onUnmounted(() => {
  store.disconnect()
})
</script>

<style scoped>
.asr-panel {
  margin-top: 8px;
}
</style>
