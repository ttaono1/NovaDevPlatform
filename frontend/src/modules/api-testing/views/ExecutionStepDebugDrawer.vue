<template>
  <a-drawer
    :open="open"
    width="1080"
    placement="right"
    :closable="true"
    :destroy-on-close="false"
    class="exec-step-debug-drawer"
    @close="emit('update:open', false)"
  >
    <template #title>
      <div class="drawer-header-bar">
        <div class="drawer-title-left">
          <span class="drawer-badge">内嵌调试</span>
          <span class="drawer-step-title" :title="displayStepName">{{ displayStepName }}</span>
          <a-tag v-if="effectiveAssetName" color="blue" style="margin: 0">
            接口资产: {{ effectiveAssetName }}
          </a-tag>
          <a-typography-text
            v-if="effectiveAssetId"
            :copyable="{ text: (effectiveAssetId || '').slice(0, 8) }"
            style="font-family: monospace; font-size: 12px; color: #8c8c8c; margin-left: 6px;"
          >ID {{ (effectiveAssetId || '').slice(0, 8) }}</a-typography-text>
          <a-tag v-if="!effectiveAssetName" color="default" style="margin: 0">
            自定义步骤 (无关联资产)
          </a-tag>
          <a-tag v-if="appliedManualFix" color="warning" style="margin: 0">
            ✓ 已写回报告 (人工改过)
          </a-tag>
        </div>

        <div class="drawer-title-actions">
          <!-- 环境切换 -->
          <a-select
            v-model:value="selectedEnvId"
            placeholder="选择调试环境"
            allow-clear
            size="small"
            style="width: 190px"
            @change="handleEnvChange"
          >
            <a-select-option v-for="env in environments" :key="env.id" :value="env.id">
              {{ env.name }}
            </a-select-option>
          </a-select>

          <!-- P3: 同步配置回写入口 -->
          <a-dropdown v-if="hasScenarioStep || effectiveAssetId" placement="bottomRight">
            <a-button size="small" :loading="syncing">
              <SyncOutlined /> 同步配置 <DownOutlined />
            </a-button>
            <template #overlay>
              <a-menu @click="({ key }: any) => handleSyncConfig(key)">
                <a-menu-item v-if="hasScenarioStep" key="scenario">
                  同步到当前场景步骤 (直接覆盖)
                </a-menu-item>
                <a-menu-item v-if="effectiveAssetId" key="asset">
                  同步到接口资产库 ({{ effectiveAssetName || '关联资产' }})
                </a-menu-item>
                <a-menu-divider v-if="hasScenarioStep && effectiveAssetId" />
                <a-menu-item v-if="hasScenarioStep && effectiveAssetId" key="both">
                  同时同步到场景步骤与接口资产
                </a-menu-item>
              </a-menu>
            </template>
          </a-dropdown>
        </div>
      </div>
    </template>

    <div class="debug-drawer-body">
      <!-- 协议类型与发送栏 -->
      <template v-if="!isMqtt">
        <div class="request-url-bar">
          <a-select v-model:value="debugConfig.method" style="width: 110px">
            <a-select-option v-for="m in ['GET', 'POST', 'PUT', 'DELETE', 'PATCH']" :key="m" :value="m">
              <span :class="'method-text-' + m.toLowerCase()">{{ m }}</span>
            </a-select-option>
          </a-select>
          <a-input
            v-model:value="debugConfig.url"
            placeholder="输入请求 URL，支持 {{变量}} 占位符"
            style="flex: 1"
            @press-enter="handleSendDebug"
          />
          <a-tooltip title="关闭可跳过自签名或过期 HTTPS 证书校验">
            <a-checkbox v-model:checked="debugConfig.verify_ssl" style="white-space: nowrap; font-size: 12px">
              SSL校验
            </a-checkbox>
          </a-tooltip>
          <a-button type="primary" :loading="sending" @click="handleSendDebug">
            <SendOutlined /> 发送调试
          </a-button>
        </div>
      </template>
      <template v-else>
        <div class="request-url-bar">
          <a-select v-model:value="debugConfig.mqtt_step_type" style="width: 150px">
            <a-select-option value="mqtt_publish">MQTT 发布</a-select-option>
            <a-select-option value="mqtt_subscribe">MQTT 订阅等待</a-select-option>
            <a-select-option value="mqtt_pub_sub">发布并等待响应</a-select-option>
          </a-select>
          <a-input
            v-model:value="debugConfig.mqtt_broker"
            placeholder="Broker 地址，例如 mqtt://broker.emqx.io:1883"
            style="flex: 1"
          />
          <a-button type="primary" :loading="sending" @click="handleSendDebug">
            <SendOutlined /> 执行 MQTT
          </a-button>
        </div>
      </template>

      <!-- 请求配置 Tabs -->
      <div class="config-tabs-card">
        <a-tabs v-model:activeKey="activeConfigTab" size="small">
          <template v-if="!isMqtt">
            <a-tab-pane key="params" :tab="`Params (${validParamsCount})`">
              <div class="kv-editor-list">
                <div v-for="(p, idx) in debugConfig.params" :key="idx" class="kv-editor-row">
                  <a-checkbox v-model:checked="p.enabled" />
                  <a-input v-model:value="p.key" placeholder="参数名" size="small" style="width: 32%" />
                  <a-input v-model:value="p.value" placeholder="参数值 (支持 {{变量}})" size="small" style="flex: 1" />
                  <a-button type="text" danger size="small" @click="debugConfig.params.splice(idx, 1)">×</a-button>
                </div>
                <a-button type="dashed" size="small" block @click="debugConfig.params.push({ key: '', value: '', enabled: true })">
                  + 添加 Query 参数
                </a-button>
              </div>
            </a-tab-pane>

            <a-tab-pane key="headers" :tab="`Headers (${validHeadersCount})`">
              <div class="kv-editor-list">
                <div v-for="(h, idx) in debugConfig.headers" :key="idx" class="kv-editor-row">
                  <a-checkbox v-model:checked="h.enabled" />
                  <a-input v-model:value="h.key" placeholder="Header 名称" size="small" style="width: 32%" />
                  <a-input v-model:value="h.value" placeholder="Header 值 (支持 {{变量}})" size="small" style="flex: 1" />
                  <a-button type="text" danger size="small" @click="debugConfig.headers.splice(idx, 1)">×</a-button>
                </div>
                <a-button type="dashed" size="small" block @click="debugConfig.headers.push({ key: '', value: '', enabled: true })">
                  + 添加 Header
                </a-button>
              </div>
            </a-tab-pane>

            <a-tab-pane key="body" tab="Body">
              <div style="margin-bottom: 8px; display: flex; align-items: center; justify-content: space-between">
                <a-radio-group v-model:value="debugConfig.body_type" size="small">
                  <a-radio-button value="none">none</a-radio-button>
                  <a-radio-button value="form">form-data</a-radio-button>
                  <a-radio-button value="multipart">multipart(含文件)</a-radio-button>
                  <a-radio-button value="json">json</a-radio-button>
                  <a-radio-button value="raw">raw</a-radio-button>
                </a-radio-group>
                <a-button
                  v-if="debugConfig.body_type === 'json'"
                  size="small"
                  type="link"
                  @click="formatJsonBody"
                >
                  格式化 JSON
                </a-button>
              </div>

              <div v-if="debugConfig.body_type === 'none'" class="empty-hint-box">
                该请求不携带 Body
              </div>
              <div v-else-if="debugConfig.body_type === 'form' || debugConfig.body_type === 'multipart'" class="kv-editor-list">
                <div v-for="(f, idx) in debugConfig.body_form" :key="'form-' + idx" class="kv-editor-row">
                  <a-input v-model:value="f.key" placeholder="字段名" size="small" style="width: 35%" />
                  <a-input v-model:value="f.value" placeholder="字段值" size="small" style="flex: 1" />
                  <a-button type="text" danger size="small" @click="debugConfig.body_form.splice(idx, 1)">×</a-button>
                </div>
                <a-button type="dashed" size="small" block @click="debugConfig.body_form.push({ key: '', value: '' })">
                  + 添加表单字段
                </a-button>

                <template v-if="debugConfig.body_type === 'multipart'">
                  <div class="sub-section-label">文件字段</div>
                  <div v-for="(fileRow, fIdx) in debugConfig.body_files" :key="'file-' + fIdx" class="kv-editor-row">
                    <a-input v-model:value="fileRow.key" placeholder="文件字段名 (如 file)" size="small" style="width: 35%" />
                    <a-upload :show-upload-list="false" :before-upload="(file: File) => handleUploadMultipartFile(file, fileRow)">
                      <a-button size="small">{{ fileRow.filename || (fileRow.fileId ? '已绑文件(点击更换)' : '选择上传文件') }}</a-button>
                    </a-upload>
                    <span v-if="fileRow.fileId" class="file-id-chip">ID: {{ fileRow.fileId.slice(0, 8) }}</span>
                    <a-button type="text" danger size="small" @click="debugConfig.body_files.splice(fIdx, 1)">×</a-button>
                  </div>
                  <a-button type="dashed" size="small" block @click="debugConfig.body_files.push({ key: 'file' })">
                    + 添加文件字段
                  </a-button>
                </template>
              </div>
              <a-textarea
                v-else
                v-model:value="debugConfig.body"
                :rows="7"
                placeholder='{"key": "value"}'
                class="code-textarea"
              />
            </a-tab-pane>
          </template>

          <template v-else>
            <a-tab-pane key="mqtt" tab="MQTT 配置">
              <a-row :gutter="12">
                <a-col :span="8">
                  <div class="field-label">Client ID</div>
                  <a-input v-model:value="debugConfig.mqtt_client_id" size="small" placeholder="可选" />
                </a-col>
                <a-col :span="8">
                  <div class="field-label">用户名</div>
                  <a-input v-model:value="debugConfig.mqtt_username" size="small" placeholder="可选" />
                </a-col>
                <a-col :span="8">
                  <div class="field-label">密码</div>
                  <a-input-password v-model:value="debugConfig.mqtt_password" size="small" placeholder="可选" />
                </a-col>
              </a-row>
              <a-row v-if="debugConfig.mqtt_step_type !== 'mqtt_subscribe'" :gutter="12" style="margin-top: 8px">
                <a-col :span="14">
                  <div class="field-label">发布 Topic</div>
                  <a-input v-model:value="debugConfig.mqtt_pub_topic" size="small" placeholder="如 device/report" />
                </a-col>
                <a-col :span="5">
                  <div class="field-label">QoS</div>
                  <a-select v-model:value="debugConfig.mqtt_pub_qos" size="small" style="width: 100%">
                    <a-select-option :value="0">0</a-select-option>
                    <a-select-option :value="1">1</a-select-option>
                    <a-select-option :value="2">2</a-select-option>
                  </a-select>
                </a-col>
                <a-col :span="5" style="display: flex; align-items: flex-end; padding-bottom: 4px">
                  <a-checkbox v-model:checked="debugConfig.mqtt_pub_retain">Retain</a-checkbox>
                </a-col>
              </a-row>
              <div v-if="debugConfig.mqtt_step_type !== 'mqtt_subscribe'" style="margin-top: 8px">
                <div class="field-label">发布 Payload</div>
                <a-textarea v-model:value="debugConfig.mqtt_pub_payload" :rows="4" class="code-textarea" />
              </div>
              <a-row v-if="debugConfig.mqtt_step_type !== 'mqtt_publish'" :gutter="12" style="margin-top: 8px">
                <a-col :span="14">
                  <div class="field-label">订阅 Topic</div>
                  <a-input v-model:value="debugConfig.mqtt_sub_topic" size="small" placeholder="如 device/reply" />
                </a-col>
                <a-col :span="5">
                  <div class="field-label">订阅 QoS</div>
                  <a-select v-model:value="debugConfig.mqtt_sub_qos" size="small" style="width: 100%">
                    <a-select-option :value="0">0</a-select-option>
                    <a-select-option :value="1">1</a-select-option>
                    <a-select-option :value="2">2</a-select-option>
                  </a-select>
                </a-col>
                <a-col :span="5">
                  <div class="field-label">超时(秒)</div>
                  <a-input-number v-model:value="debugConfig.mqtt_timeout_seconds" :min="1" :max="120" size="small" style="width: 100%" />
                </a-col>
              </a-row>
            </a-tab-pane>
          </template>

          <a-tab-pane key="assertions" :tab="`断言 (${debugConfig.assertions.length})`">
            <div class="kv-editor-list">
              <div v-for="(a, idx) in debugConfig.assertions" :key="idx" class="kv-editor-row">
                <a-checkbox v-model:checked="a.enabled" />
                <a-auto-complete
                  v-model:value="a.field"
                  :options="assertionFieldOptions"
                  placeholder="status_code 或 $.data.code"
                  size="small"
                  style="width: 34%"
                />
                <a-select v-model:value="a.operator" size="small" style="width: 26%">
                  <a-select-option value="eq">等于 (==)</a-select-option>
                  <a-select-option value="ne">不等于 (!=)</a-select-option>
                  <a-select-option value="is_null">为 null (is_null)</a-select-option>
                  <a-select-option value="not_null">非 null (not_null)</a-select-option>
                  <a-select-option value="is_empty">为空 (is_empty)</a-select-option>
                  <a-select-option value="contains">包含 (contains)</a-select-option>
                  <a-select-option value="not_contains">不包含</a-select-option>
                  <a-select-option value="exists">存在 (exists)</a-select-option>
                  <a-select-option value="not_exists">不存在 (not_exists)</a-select-option>
                  <a-select-option value="gt">大于 (&gt;)</a-select-option>
                  <a-select-option value="lt">小于 (&lt;)</a-select-option>
                  <a-select-option value="gte">大于等于 (&gt;=)</a-select-option>
                  <a-select-option value="lte">小于等于 (&lt;=)</a-select-option>
                </a-select>
                <a-input
                  v-if="!['is_null', 'not_null', 'is_empty', 'exists', 'not_exists'].includes(a.operator)"
                  v-model:value="a.expected"
                  placeholder="期望值"
                  size="small"
                  style="flex: 1"
                />
                <span v-else style="flex: 1; font-size: 12px; color: #64748b">无需期望值</span>
                <a-button type="text" danger size="small" @click="debugConfig.assertions.splice(idx, 1)">×</a-button>
              </div>
              <a-button
                type="dashed"
                size="small"
                block
                @click="debugConfig.assertions.push({ field: 'status_code', operator: 'eq', expected: '200', enabled: true })"
              >
                + 添加断言
              </a-button>
            </div>
          </a-tab-pane>

          <a-tab-pane key="extractors" :tab="`提取器 (${debugConfig.extractors.length})`">
            <div class="kv-editor-list">
              <div v-for="(ex, idx) in debugConfig.extractors" :key="idx" class="kv-editor-row">
                <a-checkbox v-model:checked="ex.enabled" />
                <a-input v-model:value="ex.name" placeholder="变量名" size="small" style="width: 25%" />
                <a-select v-model:value="ex.source" size="small" style="width: 22%">
                  <a-select-option value="body">响应体 (JSONPath)</a-select-option>
                  <a-select-option value="header">响应头</a-select-option>
                  <a-select-option value="regex">正则表达式</a-select-option>
                </a-select>
                <a-input v-model:value="ex.expression" placeholder="表达式，如 $.data.token" size="small" style="flex: 1" />
                <a-button type="text" danger size="small" @click="debugConfig.extractors.splice(idx, 1)">×</a-button>
              </div>
              <a-button
                type="dashed"
                size="small"
                block
                @click="debugConfig.extractors.push({ name: '', source: 'body', expression: '$.data.', type: 'jsonpath', enabled: true })"
              >
                + 添加提取器
              </a-button>
            </div>
          </a-tab-pane>

          <a-tab-pane key="scripts" tab="前后置脚本">
            <a-row :gutter="12">
              <a-col :span="12">
                <div class="field-label">前置脚本 (Pre-script)</div>
                <a-textarea v-model:value="debugConfig.pre_script" :rows="5" placeholder="# Python 脚本" class="code-textarea" />
              </a-col>
              <a-col :span="12">
                <div class="field-label">后置脚本 (Post-script)</div>
                <a-textarea v-model:value="debugConfig.post_script" :rows="5" placeholder="# Python 脚本" class="code-textarea" />
              </a-col>
            </a-row>
          </a-tab-pane>

          <a-tab-pane key="variables" :tab="`运行时变量 (${runtimeVarsList.length})`">
            <div class="variables-hint">
              已自动带入本次执行快照变量、场景变量及前置步骤提取变量，可在此临时调整参与调试：
            </div>
            <div class="kv-editor-list">
              <div v-for="(v, idx) in runtimeVarsList" :key="idx" class="kv-editor-row">
                <a-input v-model:value="v.key" placeholder="变量名" size="small" style="width: 34%" />
                <a-input v-model:value="v.value" placeholder="变量值" size="small" style="flex: 1" />
                <a-button type="text" danger size="small" @click="runtimeVarsList.splice(idx, 1)">×</a-button>
              </div>
              <a-button type="dashed" size="small" block @click="runtimeVarsList.push({ key: '', value: '' })">
                + 添加/覆盖运行时变量
              </a-button>
            </div>
          </a-tab-pane>
        </a-tabs>
      </div>

      <!-- 调试结果区（支持 本次调试 / 历史结果 切换） -->
      <div class="response-section-card">
        <div class="response-header-bar">
          <div class="response-header-left">
            <a-segmented
              v-model:value="resultViewMode"
              size="small"
              :options="[
                { label: '本次调试', value: 'current' },
                { label: '历史结果', value: 'history' },
              ]"
              @change="onResultViewChange"
            />
            <template v-if="displayResponse.status">
              <a-tag :color="displayResponse.status >= 200 && displayResponse.status < 300 ? 'success' : 'error'">
                Status: {{ displayResponse.status }} {{ displayResponse.statusText }}
              </a-tag>
              <a-tag color="blue">耗时: {{ displayResponse.time || 0 }} ms</a-tag>
              <a-tag v-if="displayResponse.assertionResults?.length" :color="allAssertionsPassed ? 'success' : 'error'">
                断言: {{ passedAssertionCount }}/{{ displayResponse.assertionResults.length }}
              </a-tag>
            </template>
          </div>

          <div class="response-header-right">
            <a-button
              v-if="resultViewMode === 'current' && debugResponse.status > 0"
              size="small"
              type="primary"
              ghost
              :loading="fixingResult"
              @click="handleManualApplyResult"
            >
              <CheckCircleOutlined /> 将本次结果写回报告
            </a-button>
          </div>
        </div>

        <!-- 历史结果时间选择条 -->
        <div v-if="resultViewMode === 'history'" class="history-selector-bar">
          <template v-if="!effectiveAssetId">
            <span class="empty-hint-inline">当前步骤未关联接口资产，暂无资产级历史调试记录</span>
          </template>
          <template v-else-if="debugHistoryLoading">
            <a-spin size="small" /> <span style="margin-left: 8px; font-size: 12px">加载历史调试记录...</span>
          </template>
          <template v-else-if="debugHistoryList.length === 0">
            <span class="empty-hint-inline">该接口资产暂无历史调试记录</span>
          </template>
          <template v-else>
            <span style="font-size: 12px; color: #94a3b8">选择历史记录 (最近 {{ debugHistoryList.length }} 条):</span>
            <a-select
              v-model:value="selectedHistoryId"
              size="small"
              style="width: 300px"
              @change="selectHistoryResult"
            >
              <a-select-option v-for="item in debugHistoryList" :key="item.id" :value="item.id">
                <a-badge :status="item.status === 'success' ? 'success' : 'error'" />
                {{ formatHistoryTime(item.created_at) }} — {{ item.status === 'success' ? '成功' : '失败' }}
              </a-select-option>
            </a-select>
          </template>
        </div>

        <!-- 结果内容区 -->
        <div v-if="displayResponse.status" class="response-tabs-wrap">
          <a-tabs v-model:activeKey="activeResponseTab" size="small">
            <a-tab-pane key="body" tab="响应体 (Body)">
              <pre class="response-code-pre">{{ displayResponse.body || '(空响应体)' }}</pre>
            </a-tab-pane>

            <a-tab-pane key="assertions" :tab="`断言结果 (${displayResponse.assertionResults?.length || 0})`">
              <div v-if="!displayResponse.assertionResults?.length" class="empty-hint-box">
                无断言结果
              </div>
              <div v-else class="assertion-result-list">
                <div
                  v-for="(ar, i) in displayResponse.assertionResults"
                  :key="i"
                  class="assertion-result-item"
                  :class="ar.passed ? 'is-pass' : 'is-fail'"
                >
                  <a-tag :color="ar.passed ? 'success' : 'error'">{{ ar.passed ? 'PASS' : 'FAIL' }}</a-tag>
                  <span class="ar-expr">
                    <span style="color: #1890ff">{{ ar.field || ar.path || ar.type }}</span>
                    <span style="margin: 0 6px; color: #8c8c8c">{{ operatorLabel(ar.operator) }}</span>
                    <span v-if="!['is_null', 'not_null', 'is_empty', 'exists', 'not_exists'].includes(ar.operator)" style="color: #faad14">{{ ar.expected }}</span>
                  </span>
                  <span class="ar-actual">实际值: {{ JSON.stringify(ar.actual) }}</span>
                </div>
              </div>
            </a-tab-pane>

            <a-tab-pane key="extractors" :tab="`提取变量 (${Object.keys(displayResponse.extractedVariables || {}).length})`">
              <div v-if="!Object.keys(displayResponse.extractedVariables || {}).length" class="empty-hint-box">
                本次未提取任何变量
              </div>
              <pre v-else class="response-code-pre">{{ JSON.stringify(displayResponse.extractedVariables, null, 2) }}</pre>
            </a-tab-pane>

            <a-tab-pane key="headers" :tab="`响应头 (${displayResponse.headers?.length || 0})`">
              <div v-if="!displayResponse.headers?.length" class="empty-hint-box">无响应头</div>
              <div v-else class="headers-kv-grid">
                <div v-for="(h, idx) in displayResponse.headers" :key="idx" class="header-kv-item">
                  <span class="hk">{{ h.key }}:</span>
                  <span class="hv">{{ h.value }}</span>
                </div>
              </div>
            </a-tab-pane>

            <a-tab-pane key="logs" :tab="`执行日志 (${displayResponse.scriptLogs?.length || 0})`">
              <pre class="response-code-pre">{{ (displayResponse.scriptLogs || []).join('\n') || '(无日志)' }}</pre>
            </a-tab-pane>
          </a-tabs>
        </div>
        <div v-else class="empty-response-placeholder">
          点击上方「发送调试」运行当前步骤；调试且断言全部通过后将自动写回本次执行结果并重算报告。
        </div>
      </div>
    </div>
  </a-drawer>
</template>

<script setup lang="ts">
import { ref, reactive, computed, watch } from 'vue'
import { message } from 'ant-design-vue'
import { SendOutlined, SyncOutlined, DownOutlined, CheckCircleOutlined } from '@ant-design/icons-vue'
import { debugApi, apiAssetApi, environmentApi, executionDrillApi, testFileApi } from '@/modules/api-testing/api/apiTestApi'

const props = defineProps<{
  open: boolean
  executionId: string
  stepId: string
  stepExecutionId?: string
  stepName?: string
  assetId?: string | null
  assetName?: string | null
  space?: string
  debugContext?: any
}>()

const emit = defineEmits<{
  (e: 'update:open', val: boolean): void
  (e: 'fixed', payload: any): void
  (e: 'synced', payload: any): void
}>()

const sending = ref(false)
const syncing = ref(false)
const fixingResult = ref(false)
const appliedManualFix = ref(false)
const activeConfigTab = ref('params')
const activeResponseTab = ref('body')

const environments = ref<any[]>([])
const selectedEnvId = ref<string | undefined>(undefined)
const runtimeVarsList = ref<{ key: string; value: string }[]>([])

const lastRawExecuteData = ref<any>(null)
const lastSentRequestPayload = ref<any>(null)

const debugConfig = reactive({
  method: 'GET',
  url: '',
  params: [{ key: '', value: '', enabled: true }] as { key: string; value: string; enabled: boolean }[],
  headers: [{ key: '', value: '', enabled: true }] as { key: string; value: string; enabled: boolean }[],
  body: '',
  body_type: 'json',
  body_form: [] as { key: string; value: string }[],
  body_files: [{ key: 'file' }] as { key: string; fileId?: string; filename?: string }[],
  verify_ssl: false,
  // MQTT
  mqtt_broker: '',
  mqtt_client_id: '',
  mqtt_username: '',
  mqtt_password: '',
  mqtt_pub_topic: '',
  mqtt_pub_payload: '',
  mqtt_pub_qos: 1,
  mqtt_pub_retain: false,
  mqtt_sub_topic: '',
  mqtt_sub_qos: 1,
  mqtt_timeout_seconds: 10,
  mqtt_step_type: 'mqtt_publish',
  // shared
  pre_script: '',
  post_script: '',
  assertions: [] as any[],
  extractors: [] as any[],
})

const debugResponse = reactive({
  status: 0,
  statusText: '',
  time: 0,
  headers: [] as { key: string; value: string }[],
  body: '',
  assertionResults: [] as any[],
  extractedVariables: {} as Record<string, any>,
  scriptLogs: [] as string[],
})

// 历史调试结果视图状态
const resultViewMode = ref<'current' | 'history'>('current')
const debugHistoryList = ref<any[]>([])
const debugHistoryLoading = ref(false)
const selectedHistoryId = ref<string | null>(null)
const activeHistoryResult = ref<any | null>(null)

const displayStepName = computed(() => props.stepName || props.debugContext?.step?.name || '步骤调试')
const effectiveAssetId = computed(() => props.assetId || props.debugContext?.asset_id || props.debugContext?.step?.asset_id || null)
const effectiveAssetName = computed(() => props.assetName || props.debugContext?.asset_name || null)
const effectiveSpace = computed(() => props.space || props.debugContext?.space || 'baseline')
const hasScenarioStep = computed(() => Boolean(props.debugContext?.has_scenario_step))

const isMqtt = computed(() => {
  const st = String(props.debugContext?.step?.step_type || '').toLowerCase()
  return st.startsWith('mqtt')
})

const validParamsCount = computed(() => debugConfig.params.filter(p => p.enabled && p.key).length)
const validHeadersCount = computed(() => debugConfig.headers.filter(h => h.enabled && h.key).length)

const displayResponse = computed(() =>
  resultViewMode.value === 'history' && activeHistoryResult.value ? activeHistoryResult.value : debugResponse
)

const allAssertionsPassed = computed(() => {
  const arr = displayResponse.value.assertionResults || []
  return arr.every((r: any) => r.passed !== false)
})

const passedAssertionCount = computed(() => {
  const arr = displayResponse.value.assertionResults || []
  return arr.filter((r: any) => r.passed !== false).length
})

const assertionFieldOptions = [
  { value: 'status_code', label: 'status_code (HTTP状态码)' },
  { value: '$.code', label: '$.code (业务状态码)' },
  { value: '$.msg', label: '$.msg (响应消息)' },
  { value: '$.data', label: '$.data (数据节点)' },
]

const ASSERTION_OPERATOR_LABELS: Record<string, string> = {
  eq: '等于',
  ne: '不等于',
  is_null: '为 null',
  not_null: '非 null',
  is_empty: '为空',
  contains: '包含',
  not_contains: '不包含',
  exists: '存在',
  not_exists: '不存在',
  gt: '大于',
  lt: '小于',
  gte: '大于等于',
  lte: '小于等于',
  '==': '等于',
  '!=': '不等于',
  '>': '大于',
  '<': '小于',
  '>=': '大于等于',
  '<=': '小于等于',
}

function operatorLabel(op: string) {
  return ASSERTION_OPERATOR_LABELS[op] || op || ''
}

function normalizeAssertionToForm(a: any) {
  const t = a.assertion_type || a.type
  let field = a.field || ''
  if (!field) {
    if (t === 'status_code') field = 'status_code'
    else if (t === 'response_time') field = 'response_time'
    else field = a.path || a.expression || ''
  }
  const opMap: Record<string, string> = {
    '==': 'eq',
    '!=': 'ne',
    equals: 'eq',
    not_equals: 'ne',
    eq: 'eq',
    ne: 'ne',
    '>': 'gt',
    '<': 'lt',
    '>=': 'gte',
    '<=': 'lte',
    gt: 'gt',
    lt: 'lt',
    gte: 'gte',
    lte: 'lte',
    is_not_null: 'not_null',
    not_null: 'not_null',
    is_null: 'is_null',
    is_empty: 'is_empty',
    exists: 'exists',
    not_exists: 'not_exists',
    contains: 'contains',
    not_contains: 'not_contains',
  }
  return {
    field,
    operator: opMap[a.operator] || a.operator || 'eq',
    expected: a.expected !== undefined && a.expected !== null ? String(a.expected) : '',
    enabled: a.enabled !== false,
  }
}

function normalizeExtractorToForm(e: any) {
  return {
    name: e.name || e.var_name || '',
    source: e.source || 'body',
    expression: e.expression || e.path || '',
    type: e.type || 'jsonpath',
    enabled: e.enabled !== false,
  }
}

async function loadEnvironments() {
  try {
    const res: any = await environmentApi.list({ space: effectiveSpace.value })
    const list = res?.data ?? res ?? []
    environments.value = Array.isArray(list) ? list.filter((e: any) => !e.is_global) : []
  } catch {
    environments.value = []
  }
}

async function handleEnvChange(envId: string | undefined) {
  if (!envId) return
  try {
    const res: any = await environmentApi.get(envId)
    const env = res?.data ?? res
    if (env?.variables) {
      const existingMap = new Map(runtimeVarsList.value.map(item => [item.key, item.value]))
      if (Array.isArray(env.variables)) {
        env.variables.forEach((v: any) => {
          if (v && v.key) {
            existingMap.set(v.key, v.value !== null && v.value !== undefined ? String(v.value) : '')
          }
        })
      } else if (typeof env.variables === 'object') {
        Object.entries(env.variables).forEach(([k, v]) => {
          if (k) existingMap.set(k, v !== null && v !== undefined ? String(v) : '')
        })
      }
      runtimeVarsList.value = Array.from(existingMap.entries()).map(([key, value]) => ({ key, value }))
    }
  } catch {
    // ignore
  }
}

function hydrateFromContext(ctx: any) {
  appliedManualFix.value = false
  resultViewMode.value = 'current'
  selectedHistoryId.value = null
  activeHistoryResult.value = null
  lastRawExecuteData.value = null
  lastSentRequestPayload.value = null

  debugResponse.status = 0
  debugResponse.statusText = ''
  debugResponse.time = 0
  debugResponse.headers = []
  debugResponse.body = ''
  debugResponse.assertionResults = []
  debugResponse.extractedVariables = {}
  debugResponse.scriptLogs = []

  if (!ctx) return
  selectedEnvId.value = ctx.environment_id || undefined

  const vars = ctx.variables || {}
  runtimeVarsList.value = Object.entries(vars).map(([k, v]) => ({
    key: k,
    value: typeof v === 'object' && v !== null ? JSON.stringify(v) : String(v ?? ''),
  }))

  const step = ctx.step || {}
  const cfg = step.step_config || {}
  const stepType = String(step.step_type || 'http').toLowerCase()

  if (stepType.startsWith('mqtt')) {
    activeConfigTab.value = 'mqtt'
    debugConfig.mqtt_broker = cfg.broker || ''
    debugConfig.mqtt_client_id = cfg.client_id || ''
    debugConfig.mqtt_username = cfg.username || ''
    debugConfig.mqtt_password = cfg.password || ''
    debugConfig.mqtt_pub_topic = cfg.pub_topic || cfg.topic || ''
    debugConfig.mqtt_pub_payload =
      typeof (cfg.pub_payload ?? cfg.payload) === 'object'
        ? JSON.stringify(cfg.pub_payload ?? cfg.payload, null, 2)
        : String(cfg.pub_payload ?? cfg.payload ?? '')
    debugConfig.mqtt_pub_qos = cfg.pub_qos ?? cfg.qos ?? 1
    debugConfig.mqtt_pub_retain = Boolean(cfg.pub_retain ?? cfg.retain)
    debugConfig.mqtt_sub_topic = cfg.sub_topic || (stepType === 'mqtt_wait' || stepType === 'mqtt_subscribe' ? cfg.topic || '' : '')
    debugConfig.mqtt_sub_qos = cfg.sub_qos ?? cfg.qos ?? 1
    debugConfig.mqtt_timeout_seconds = cfg.timeout_seconds ?? step.timeout_seconds ?? 10
    debugConfig.mqtt_step_type =
      cfg.type || (stepType === 'mqtt_wait' ? 'mqtt_subscribe' : stepType === 'mqtt' ? 'mqtt_publish' : stepType)
  } else {
    activeConfigTab.value = 'params'
    debugConfig.method = (cfg.method || 'GET').toUpperCase()
    debugConfig.url = cfg.url || ''
    const p = cfg.params || {}
    debugConfig.params = Object.entries(p).map(([k, v]) => ({ key: k, value: String(v ?? ''), enabled: true }))
    if (!debugConfig.params.length) debugConfig.params.push({ key: '', value: '', enabled: true })

    const h = cfg.headers || {}
    debugConfig.headers = Object.entries(h).map(([k, v]) => ({ key: k, value: String(v ?? ''), enabled: true }))
    if (!debugConfig.headers.length) debugConfig.headers.push({ key: '', value: '', enabled: true })

    debugConfig.body_type = cfg.body_type || (cfg.body ? 'json' : 'none')
    if (debugConfig.body_type === 'form' || debugConfig.body_type === 'multipart') {
      const bObj = typeof cfg.body === 'object' && cfg.body !== null ? cfg.body : {}
      debugConfig.body_form = Object.entries(bObj).map(([k, v]) => ({ key: k, value: String(v ?? '') }))
      debugConfig.body = ''
    } else {
      debugConfig.body_form = []
      debugConfig.body =
        cfg.body === undefined || cfg.body === null
          ? ''
          : typeof cfg.body === 'string'
            ? cfg.body
            : JSON.stringify(cfg.body, null, 2)
    }
    debugConfig.body_files =
      Array.isArray(cfg.body_files) && cfg.body_files.length
        ? cfg.body_files.map((f: any) => ({ key: f.field_name || 'file', fileId: f.file_id, filename: '已关联文件' }))
        : [{ key: 'file' }]
    debugConfig.verify_ssl = cfg.verify_ssl === true
  }

  debugConfig.pre_script = step.pre_script ?? cfg.pre_script ?? ''
  debugConfig.post_script = step.post_script ?? cfg.post_script ?? ''
  const rawAssertions = Array.isArray(step.assertions) ? step.assertions : Array.isArray(cfg.assertions) ? cfg.assertions : []
  debugConfig.assertions = rawAssertions.map(normalizeAssertionToForm)
  const rawExtractors = Array.isArray(step.extractors) ? step.extractors : Array.isArray(cfg.extractors) ? cfg.extractors : []
  debugConfig.extractors = rawExtractors.map(normalizeExtractorToForm)
}

watch(
  () => [props.open, props.debugContext],
  async ([isOpen, ctx]) => {
    if (isOpen) {
      await loadEnvironments()
      hydrateFromContext(ctx)
      // 校验 selectedEnvId 是否有效，若已失效或未选，自动回退到激活环境或列表首个环境
      if (selectedEnvId.value) {
        const exists = environments.value.some((e: any) => e.id === selectedEnvId.value)
        if (!exists) {
          const activeEnv = environments.value.find((e: any) => e.is_active)
          selectedEnvId.value = activeEnv?.id || environments.value[0]?.id || undefined
          if (selectedEnvId.value) {
            await handleEnvChange(selectedEnvId.value)
          }
        }
      } else if (environments.value.length > 0) {
        const activeEnv = environments.value.find((e: any) => e.is_active)
        selectedEnvId.value = activeEnv?.id || environments.value[0]?.id || undefined
        if (selectedEnvId.value) {
          await handleEnvChange(selectedEnvId.value)
        }
      }
    }
  },
  { immediate: true }
)

function formatJsonBody() {
  try {
    const parsed = JSON.parse(debugConfig.body || '{}')
    debugConfig.body = JSON.stringify(parsed, null, 2)
  } catch {
    message.warning('当前 Body 不是合法的 JSON 格式')
  }
}

async function handleUploadMultipartFile(file: File, row: { key: string; fileId?: string; filename?: string }) {
  try {
    const res: any = await testFileApi.upload(file)
    const data = res?.data ?? res
    row.fileId = data.id
    row.filename = file.name
    message.success(`文件 ${file.name} 已上传`)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '文件上传失败')
  }
  return false
}

function collectRuntimeVariables(): Record<string, any> {
  const out: Record<string, any> = {}
  runtimeVarsList.value.forEach(item => {
    const k = item.key?.trim()
    if (k) out[k] = item.value
  })
  return out
}

function buildStepConfigForSave() {
  if (isMqtt.value) {
    const cfg: Record<string, any> = {
      type: debugConfig.mqtt_step_type,
      broker: debugConfig.mqtt_broker,
      client_id: debugConfig.mqtt_client_id,
      username: debugConfig.mqtt_username || undefined,
      password: debugConfig.mqtt_password || undefined,
      pub_topic: debugConfig.mqtt_pub_topic,
      pub_payload: debugConfig.mqtt_pub_payload,
      pub_qos: debugConfig.mqtt_pub_qos,
      pub_retain: debugConfig.mqtt_pub_retain,
      sub_topic: debugConfig.mqtt_sub_topic,
      sub_qos: debugConfig.mqtt_sub_qos,
      timeout_seconds: debugConfig.mqtt_timeout_seconds || 10,
    }
    if (debugConfig.mqtt_step_type === 'mqtt_publish') {
      cfg.topic = debugConfig.mqtt_pub_topic
      cfg.payload = debugConfig.mqtt_pub_payload
      cfg.qos = debugConfig.mqtt_pub_qos
      cfg.retain = debugConfig.mqtt_pub_retain
    } else if (debugConfig.mqtt_step_type === 'mqtt_subscribe') {
      cfg.topic = debugConfig.mqtt_sub_topic
      cfg.qos = debugConfig.mqtt_sub_qos
    }
    return cfg
  }

  const params: Record<string, any> = {}
  debugConfig.params.forEach(p => {
    if (p.enabled && p.key) params[p.key] = p.value
  })
  const headers: Record<string, any> = {}
  debugConfig.headers.forEach(h => {
    if (h.enabled && h.key) headers[h.key] = h.value
  })

  let bodyPayload: any = undefined
  let bodyFilesPayload: { field_name: string; file_id: string }[] | undefined
  if (debugConfig.body_type === 'json') {
    if (debugConfig.body?.trim()) {
      try {
        bodyPayload = JSON.parse(debugConfig.body)
      } catch {
        bodyPayload = debugConfig.body
      }
    }
  } else if (debugConfig.body_type === 'raw') {
    bodyPayload = debugConfig.body
  } else if (debugConfig.body_type === 'form' || debugConfig.body_type === 'multipart') {
    const b: Record<string, any> = {}
    debugConfig.body_form.forEach(v => {
      if (v.key) b[v.key] = v.value
    })
    bodyPayload = b
    if (debugConfig.body_type === 'multipart') {
      bodyFilesPayload = debugConfig.body_files
        .filter(f => f.fileId && f.key)
        .map(f => ({ field_name: f.key, file_id: f.fileId! }))
    }
  }

  return {
    method: debugConfig.method,
    url: debugConfig.url,
    params,
    headers,
    body: bodyPayload,
    body_type: debugConfig.body_type,
    body_files: bodyFilesPayload,
    verify_ssl: debugConfig.verify_ssl,
  }
}

function buildAssertionsForSave() {
  return debugConfig.assertions
    .filter((a: any) => a.enabled && a.field)
    .map((a: any) => {
      const isStatusCode = a.field === 'status_code'
      const isRespTime = a.field === 'response_time'
      return {
        field: a.field,
        assertion_type: isStatusCode ? 'status_code' : isRespTime ? 'response_time' : 'jsonpath',
        path: isStatusCode || isRespTime ? undefined : a.field,
        operator: a.operator,
        expected: a.expected,
        enabled: true,
      }
    })
}

function buildExtractorsForSave() {
  return debugConfig.extractors
    .filter((e: any) => e.enabled && e.name)
    .map((e: any) => ({
      name: e.name,
      source: e.source || 'body',
      expression: e.expression,
      type: e.type || 'jsonpath',
      enabled: true,
    }))
}

async function handleSendDebug() {
  resultViewMode.value = 'current'
  selectedHistoryId.value = null
  activeHistoryResult.value = null
  sending.value = true

  try {
    const stepConfig = buildStepConfigForSave()
    const variables = collectRuntimeVariables()
    const assertions = debugConfig.assertions
      .filter((a: any) => a.enabled && a.field)
      .map((a: any) => ({ field: a.field, operator: a.operator, expected: a.expected }))
    const extractors = buildExtractorsForSave()

    const execPayload = {
      protocol_type: isMqtt.value ? 'mqtt' : 'http',
      config: stepConfig,
      env_id: selectedEnvId.value,
      asset_id: effectiveAssetId.value || undefined,
      space: effectiveSpace.value,
      variables,
      pre_script: debugConfig.pre_script || undefined,
      post_script: debugConfig.post_script || undefined,
      assertions,
      extractors,
    }

    const res: any = await debugApi.execute(execPayload)
    const data = res?.data ?? res
    lastRawExecuteData.value = data
    lastSentRequestPayload.value = data?.request || stepConfig

    const success = data.status === 'success'
    const resp = data.response || {}

    if (success) {
      debugResponse.status = isMqtt.value ? 200 : resp.status_code || 200
      debugResponse.statusText = isMqtt.value ? 'SUCCESS' : 'OK'
    } else {
      debugResponse.status = isMqtt.value ? 500 : resp.status_code || 500
      debugResponse.statusText = isMqtt.value ? 'FAILED' : resp.status_code ? 'Error' : 'Execution Failed'
    }
    debugResponse.time = data.duration_ms || 0
    const respHeaders = resp.headers || {}
    debugResponse.headers = Object.keys(respHeaders).map(k => ({ key: k, value: String(respHeaders[k]) }))

    let bodyText = resp.text || ''
    if (resp.json !== undefined) {
      bodyText = typeof resp.json === 'object' ? JSON.stringify(resp.json, null, 2) : String(resp.json)
    } else if (resp.body !== undefined) {
      bodyText = typeof resp.body === 'object' ? JSON.stringify(resp.body, null, 2) : String(resp.body)
    } else if (resp.payload !== undefined) {
      bodyText = typeof resp.payload === 'object' ? JSON.stringify(resp.payload, null, 2) : String(resp.payload)
    }
    debugResponse.body = bodyText || data.error || ''
    debugResponse.assertionResults = data.assertion_results || []
    debugResponse.extractedVariables = data.extracted_variables || {}
    debugResponse.scriptLogs = Array.isArray(data.logs) && data.logs.length
      ? data.logs
      : [`[${new Date().toLocaleTimeString()}] ${stepConfig.method || 'MQTT'} ${stepConfig.url || stepConfig.broker || ''} -> status=${debugResponse.status} (${debugResponse.time}ms)`]

    // 将调试提取出的变量合并进当前抽屉的运行时变量表，方便连续调试
    if (data.extracted_variables && typeof data.extracted_variables === 'object') {
      const map = new Map(runtimeVarsList.value.map(i => [i.key, i.value]))
      Object.entries(data.extracted_variables).forEach(([k, v]) => {
        map.set(k, typeof v === 'object' && v !== null ? JSON.stringify(v) : String(v ?? ''))
      })
      runtimeVarsList.value = Array.from(map.entries()).map(([key, value]) => ({ key, value }))
    }

    const assertionsAllOk = debugResponse.assertionResults.every((r: any) => r.passed !== false)
    const overallPass = success && assertionsAllOk

    // 1. 若关联了接口资产，落盘到 ApiAssetDebugResult 历史（与资产页历史互通，保留最近20条）
    if (effectiveAssetId.value) {
      apiAssetApi
        .saveDebugResult(effectiveAssetId.value, {
          status: overallPass ? 'success' : 'failed',
          error: data.error || null,
          result: { ...debugResponse },
        })
        .catch(() => {})
    }

    // 2. 调试完成后提示状态，由用户确认是否写回报告（避免未准备好时 auto-commit 污染报告）
    if (overallPass) {
      message.success('调试通过，断言全部校验成功！如需更新到执行报告，请点击「将本次结果写回报告」')
    } else {
      if (data.error) {
        message.error('调试未通过: ' + data.error)
      } else {
        message.warning('请求已返回，但有断言未通过')
      }
    }
  } catch (e: any) {
    message.error('调试执行异常: ' + (e?.response?.data?.detail || e.message))
  } finally {
    sending.value = false
  }
}

async function applyManualFixToExecution(targetStatus: 'passed' | 'failed' = 'passed', isAuto = false) {
  if (!props.executionId || (!props.stepId && !props.stepExecutionId)) return
  fixingResult.value = true
  try {
    const raw = lastRawExecuteData.value || {}
    const resp = raw.response || {}
    let parsedBody: any = resp.json ?? resp.body ?? debugResponse.body
    if (typeof parsedBody === 'string' && parsedBody.trim().startsWith('{')) {
      try {
        parsedBody = JSON.parse(parsedBody)
      } catch {
        // keep string
      }
    }

    const requestData = raw.request || lastSentRequestPayload.value || buildStepConfigForSave()
    const responseData = {
      status_code: debugResponse.status,
      headers: Object.fromEntries((debugResponse.headers || []).map(h => [h.key, h.value])),
      body: parsedBody,
      text: debugResponse.body,
    }

    const targetStepKey = props.stepId || props.stepExecutionId!
    const res: any = await executionDrillApi.manualFixStep(props.executionId, targetStepKey, {
      step_execution_id: props.stepExecutionId,
      status: targetStatus,
      duration_ms: debugResponse.time || 0,
      request_data: requestData,
      response_data: responseData,
      extracted_vars: debugResponse.extractedVariables,
      assertions_result: debugResponse.assertionResults,
      error_message: targetStatus === 'passed' ? null : raw.error || '人工调试未通过',
    })
    const fixResp = res?.data ?? res
    appliedManualFix.value = true
    message.success(isAuto ? '调试通过！已自动修正该步骤结果并重算报告' : '已将本次调试结果写回报告')

    emit('fixed', {
      stepExecutionId: fixResp.step_execution_id || props.stepExecutionId,
      stepId: props.stepId,
      status: targetStatus,
      duration_ms: debugResponse.time || 0,
      request_data: requestData,
      response_data: responseData,
      extracted_vars: debugResponse.extractedVariables,
      assertions_result: debugResponse.assertionResults,
      error_message: targetStatus === 'passed' ? null : raw.error || null,
      debugged_by_name: fixResp.debugged_by_name,
      debugged_at: fixResp.debugged_at,
      execution_status: fixResp.execution_status,
      passed_steps: fixResp.passed_steps,
      failed_steps: fixResp.failed_steps,
      total_steps: fixResp.total_steps,
      passed_scenarios: fixResp.passed_scenarios,
      failed_scenarios: fixResp.failed_scenarios,
      total_scenarios: fixResp.total_scenarios,
      report: fixResp.report,
    })
  } catch (e: any) {
    message.error('写回执行结果失败: ' + (e?.response?.data?.detail || e.message))
  } finally {
    fixingResult.value = false
  }
}

async function handleManualApplyResult() {
  const assertionsAllOk = debugResponse.assertionResults.every((r: any) => r.passed !== false)
  const isOk = debugResponse.status >= 200 && debugResponse.status < 400 && assertionsAllOk
  await applyManualFixToExecution(isOk ? 'passed' : 'failed', false)
}

async function handleSyncConfig(mode: 'scenario' | 'asset' | 'both') {
  const targets: ('scenario' | 'asset')[] =
    mode === 'both' ? ['scenario', 'asset'] : mode === 'scenario' ? ['scenario'] : ['asset']
  syncing.value = true
  try {
    const stepConfig = buildStepConfigForSave()
    const assertions = buildAssertionsForSave()
    const extractors = buildExtractorsForSave()
    const targetStepKey = props.stepId || props.stepExecutionId!

    await executionDrillApi.syncStepConfig(props.executionId, targetStepKey, {
      targets,
      step_execution_id: props.stepExecutionId,
      asset_id: effectiveAssetId.value || undefined,
      step_config: stepConfig,
      config: {
        ...stepConfig,
        assertions,
        extractors,
        pre_script: debugConfig.pre_script || '',
        post_script: debugConfig.post_script || '',
      },
      assertions,
      extractors,
      pre_script: debugConfig.pre_script || '',
      post_script: debugConfig.post_script || '',
    })

    const label =
      mode === 'both' ? '场景步骤与接口资产' : mode === 'scenario' ? '当前场景步骤' : '接口资产库'
    message.success(`已同步最新调试配置到${label}`)
    emit('synced', { targets, stepId: props.stepId, assetId: effectiveAssetId.value })
  } catch (e: any) {
    message.error('同步失败: ' + (e?.response?.data?.detail || e.message))
  } finally {
    syncing.value = false
  }
}

function formatHistoryTime(iso: string): string {
  if (!iso) return ''
  const d = new Date(iso)
  return isNaN(d.getTime()) ? iso : d.toLocaleString('zh-CN', { hour12: false })
}

async function loadDebugHistory() {
  if (!effectiveAssetId.value) {
    debugHistoryList.value = []
    return
  }
  debugHistoryLoading.value = true
  try {
    const res: any = await apiAssetApi.getDebugResults(effectiveAssetId.value)
    debugHistoryList.value = res?.data ?? res ?? []
  } catch {
    debugHistoryList.value = []
  } finally {
    debugHistoryLoading.value = false
  }
}

async function selectHistoryResult(resultId: string) {
  if (!effectiveAssetId.value || !resultId) return
  selectedHistoryId.value = resultId
  try {
    const res: any = await apiAssetApi.getDebugResult(effectiveAssetId.value, resultId)
    const detail = res?.data ?? res
    activeHistoryResult.value = detail?.result ?? null
  } catch {
    activeHistoryResult.value = null
  }
}

async function onResultViewChange() {
  if (resultViewMode.value === 'history') {
    selectedHistoryId.value = null
    activeHistoryResult.value = null
    await loadDebugHistory()
    if (debugHistoryList.value.length > 0) {
      await selectHistoryResult(debugHistoryList.value[0].id)
    }
  } else {
    selectedHistoryId.value = null
    activeHistoryResult.value = null
  }
}
</script>

<style scoped>
.drawer-header-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding-right: 16px;
}

.drawer-title-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex-wrap: wrap;
}

.drawer-badge {
  background: rgba(56, 189, 248, 0.16);
  color: #38bdf8;
  border: 1px solid rgba(56, 189, 248, 0.35);
  border-radius: 4px;
  font-size: 12px;
  padding: 1px 7px;
  font-weight: 600;
}

.drawer-step-title {
  font-weight: 600;
  font-size: 15px;
  max-width: 320px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.drawer-title-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.debug-drawer-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.request-url-bar {
  display: flex;
  align-items: center;
  gap: 8px;
}

.config-tabs-card,
.response-section-card {
  border: 1px solid rgba(148, 163, 184, 0.2);
  border-radius: 8px;
  padding: 10px 14px;
  background: rgba(15, 23, 42, 0.25);
}

.kv-editor-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 240px;
  overflow-y: auto;
  padding-right: 4px;
}

.kv-editor-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.code-textarea {
  font-family: 'JetBrains Mono', 'Fira Code', monospace;
  font-size: 12px;
}

.field-label {
  font-size: 12px;
  color: #94a3b8;
  margin-bottom: 4px;
}

.sub-section-label {
  font-size: 12px;
  font-weight: 600;
  color: #94a3b8;
  margin-top: 8px;
}

.variables-hint {
  font-size: 12px;
  color: #94a3b8;
  margin-bottom: 8px;
}

.response-header-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
}

.response-header-left {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.history-selector-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 10px;
  border-radius: 6px;
  background: rgba(30, 41, 59, 0.5);
  margin-bottom: 10px;
}

.response-code-pre {
  margin: 0;
  padding: 10px 12px;
  border-radius: 6px;
  background: rgba(15, 23, 42, 0.65);
  border: 1px solid rgba(148, 163, 184, 0.15);
  font-family: 'JetBrains Mono', 'Fira Code', monospace;
  font-size: 12px;
  line-height: 1.5;
  max-height: 320px;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-all;
}

.assertion-result-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.assertion-result-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 6px 10px;
  border-radius: 6px;
  font-size: 12px;
  background: rgba(30, 41, 59, 0.45);
}

.assertion-result-item.is-pass {
  border-left: 3px solid #22c55e;
}

.assertion-result-item.is-fail {
  border-left: 3px solid #ef4444;
}

.ar-expr {
  font-family: monospace;
  font-weight: 600;
}

.ar-actual {
  color: #94a3b8;
  margin-left: auto;
}

.headers-kv-grid {
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-height: 260px;
  overflow-y: auto;
}

.header-kv-item {
  font-size: 12px;
  font-family: monospace;
}

.header-kv-item .hk {
  color: #38bdf8;
  margin-right: 6px;
}

.empty-hint-box,
.empty-response-placeholder {
  padding: 24px 12px;
  text-align: center;
  color: #64748b;
  font-size: 13px;
}

.empty-hint-inline {
  font-size: 12px;
  color: #64748b;
}

.file-id-chip {
  font-size: 11px;
  color: #38bdf8;
}

.method-text-get { color: #22c55e; font-weight: 600; }
.method-text-post { color: #3b82f6; font-weight: 600; }
.method-text-put { color: #f59e0b; font-weight: 600; }
.method-text-delete { color: #ef4444; font-weight: 600; }
.method-text-patch { color: #a855f7; font-weight: 600; }
</style>

