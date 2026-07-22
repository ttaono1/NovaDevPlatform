<!--
  其他工具 - 扩展工具集
  包含：JSON 格式化、时间戳转换、16进制 ↔ 字符串、Base64 编解码
-->

<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { message } from 'ant-design-vue'
import {
  ToolOutlined,
  CodeOutlined,
  ClockCircleOutlined,
  ThunderboltOutlined,
  SwapOutlined,
  CopyOutlined,
  ClearOutlined,
  CheckCircleOutlined,
  WarningOutlined,
  PlayCircleOutlined,
  FullscreenOutlined,
  FullscreenExitOutlined,
} from '@ant-design/icons-vue'

// ============================================================
//  Tab State
// ============================================================
const activeTab = ref('json')

// ============================================================
//  1. JSON 格式化
// ============================================================
const jsonInput = ref('')
const jsonOutput = ref('')
const jsonError = ref('')
const jsonIndent = ref(2)
const isRightPaneMaximized = ref(false)

function toggleRightPaneMaximize() {
  isRightPaneMaximized.value = !isRightPaneMaximized.value
}

// 切换 Tab 时重置放大状态
watch(activeTab, () => {
  isRightPaneMaximized.value = false
})

function formatJson() {
  jsonError.value = ''
  jsonOutput.value = ''
  if (!jsonInput.value.trim()) { message.warning('请输入 JSON 内容'); return }
  try {
    const parsed = JSON.parse(jsonInput.value)
    jsonOutput.value = JSON.stringify(parsed, null, jsonIndent.value)
    message.success('格式化成功')
  } catch (e: any) {
    jsonError.value = `JSON 解析错误：${e.message}`
  }
}

function minifyJson() {
  jsonError.value = ''
  jsonOutput.value = ''
  if (!jsonInput.value.trim()) { message.warning('请输入 JSON 内容'); return }
  try {
    const parsed = JSON.parse(jsonInput.value)
    jsonOutput.value = JSON.stringify(parsed)
    message.success('压缩成功')
  } catch (e: any) {
    jsonError.value = `JSON 解析错误：${e.message}`
  }
}

function validateJson() {
  jsonError.value = ''
  if (!jsonInput.value.trim()) { message.warning('请输入 JSON 内容'); return }
  try {
    JSON.parse(jsonInput.value)
    message.success('JSON 格式合法 ✓')
  } catch (e: any) {
    jsonError.value = `JSON 解析错误：${e.message}`
    message.error('JSON 格式非法')
  }
}

function clearJson() { jsonInput.value = ''; jsonOutput.value = ''; jsonError.value = '' }

function copyJson() {
  if (!jsonOutput.value) { message.warning('没有可复制的内容'); return }
  navigator.clipboard.writeText(jsonOutput.value)
  message.success('已复制到剪贴板')
}

/**
 * 转义：将输入字符串中的特殊字符转义为 JSON 合法的转义序列
 * 策略：JSON.stringify(str) 会在字符串两侧添加引号并正确转义所有特殊字符，
 *       再用 slice(1, -1) 去掉首尾引号，保证与 JSON 规范完全一致。
 */
function escapeJson() {
  jsonError.value = ''
  jsonOutput.value = ''
  const src = jsonInput.value
  if (!src) { message.warning('请输入需要转义的内容'); return }
  try {
    // JSON.stringify 对字符串会转义: " \ \n \r \t \b \f 及控制字符
    jsonOutput.value = JSON.stringify(src).slice(1, -1)
    message.success('转义成功')
  } catch (e: any) {
    jsonError.value = `转义失败：${e.message}`
  }
}

/**
 * 去转义：将 JSON 转义序列还原为普通字符串
 * 策略：用引号包裹输入再 JSON.parse，等价于解析一个 JSON 字符串字面量，
 *       可精确还原 \n \t \" \\ \uXXXX 等所有合法转义序列。
 */
function unescapeJson() {
  jsonError.value = ''
  jsonOutput.value = ''
  const src = jsonInput.value
  if (!src) { message.warning('请输入需要去转义的内容'); return }
  try {
    // 包裹为完整 JSON 字符串字面量后解析
    jsonOutput.value = JSON.parse(`"${src.replace(/\\"/g, '\\"')}"`) as string
    message.success('去转义成功')
  } catch (e: any) {
    jsonError.value = `去转义失败：输入包含非法转义序列 — ${e.message}`
  }
}

// ============================================================
//  2. 时间戳转换
// ============================================================
const tsInput = ref('')
const tsResult = ref('')
const dateInput = ref('')
const dateResult = ref('')

function ts2date() {
  if (!tsInput.value.trim()) { message.warning('请输入时间戳'); return }
  let ts = Number(tsInput.value.trim())
  if (isNaN(ts)) { message.error('请输入有效的数字时间戳'); return }
  // 自动识别秒级 / 毫秒级
  if (ts < 1e12) ts *= 1000
  const d = new Date(ts)
  tsResult.value = [
    `本地时间：${d.toLocaleString('zh-CN', { hour12: false })}`,
    `UTC 时间：${d.toUTCString()}`,
    `ISO 8601：${d.toISOString()}`,
    `YYYY-MM-DD HH:mm:ss：${d.getFullYear()}-${pad(d.getMonth()+1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`,
  ].join('\n')
}

function date2ts() {
  if (!dateInput.value.trim()) { message.warning('请输入日期时间'); return }
  const d = new Date(dateInput.value.trim())
  if (isNaN(d.getTime())) { message.error('无法解析该日期格式，请使用 YYYY-MM-DD HH:mm:ss'); return }
  dateResult.value = [
    `毫秒时间戳：${d.getTime()}`,
    `秒级时间戳：${Math.floor(d.getTime() / 1000)}`,
  ].join('\n')
}

function setNow() {
  tsInput.value = String(Date.now())
}

function pad(n: number) { return String(n).padStart(2, '0') }

// ============================================================
//  3. Hex ↔ 字符串（互转）
// ============================================================
const hexInput = ref('')
const hexOutput = ref('')
const hexError = ref('')
const hexDirection = ref<'str2hex' | 'hex2str'>('str2hex')

function convertHex() {
  hexError.value = ''
  hexOutput.value = ''
  if (!hexInput.value.trim()) { message.warning('请输入内容'); return }
  try {
    if (hexDirection.value === 'str2hex') {
      hexOutput.value = Array.from(new TextEncoder().encode(hexInput.value))
        .map(b => b.toString(16).padStart(2, '0').toUpperCase())
        .join(' ')
    } else {
      const cleaned = hexInput.value.replace(/\s+/g, '')
      if (!/^[0-9a-fA-F]+$/.test(cleaned) || cleaned.length % 2 !== 0) {
        throw new Error('不是有效的十六进制字符串（需偶数位，仅含 0-9 A-F）')
      }
      const bytes = new Uint8Array(cleaned.match(/.{1,2}/g)!.map(b => parseInt(b, 16)))
      hexOutput.value = new TextDecoder().decode(bytes)
    }
    message.success('转换成功')
  } catch (e: any) {
    hexError.value = e.message
  }
}

function swapHexDirection() {
  hexDirection.value = hexDirection.value === 'str2hex' ? 'hex2str' : 'str2hex'
  hexInput.value = ''
  hexOutput.value = ''
  hexError.value = ''
}

function copyHex() {
  if (!hexOutput.value) { message.warning('没有可复制的内容'); return }
  navigator.clipboard.writeText(hexOutput.value)
  message.success('已复制到剪贴板')
}

function clearHex() { hexInput.value = ''; hexOutput.value = ''; hexError.value = '' }

const hexFromLabel = computed(() => hexDirection.value === 'str2hex' ? '字符串输入' : '16进制输入')
const hexToLabel = computed(() => hexDirection.value === 'str2hex' ? '16进制输出' : '字符串输出')
const hexBtnLabel = computed(() => hexDirection.value === 'str2hex' ? '字符串 → 16进制' : '16进制 → 字符串')

// ============================================================
//  4. Base64 编解码
// ============================================================
const b64Input = ref('')
const b64Output = ref('')
const b64Error = ref('')
const b64Direction = ref<'encode' | 'decode'>('encode')

function convertBase64() {
  b64Error.value = ''
  b64Output.value = ''
  if (!b64Input.value.trim()) { message.warning('请输入内容'); return }
  try {
    if (b64Direction.value === 'encode') {
      b64Output.value = btoa(unescape(encodeURIComponent(b64Input.value)))
    } else {
      b64Output.value = decodeURIComponent(escape(atob(b64Input.value.trim())))
    }
    message.success('转换成功')
  } catch (e: any) {
    b64Error.value = `转换失败：${e.message}（请检查输入是否为合法的 Base64）`
  }
}

function swapB64Direction() {
  b64Direction.value = b64Direction.value === 'encode' ? 'decode' : 'encode'
  b64Input.value = ''
  b64Output.value = ''
  b64Error.value = ''
}

function copyB64() {
  if (!b64Output.value) { message.warning('没有可复制的内容'); return }
  navigator.clipboard.writeText(b64Output.value)
  message.success('已复制到剪贴板')
}

function clearB64() { b64Input.value = ''; b64Output.value = ''; b64Error.value = '' }

const b64BtnLabel = computed(() => b64Direction.value === 'encode' ? 'Base64 编码' : 'Base64 解码')
const b64InputLabel = computed(() => b64Direction.value === 'encode' ? '原始内容' : 'Base64 字符串')
const b64OutputLabel = computed(() => b64Direction.value === 'encode' ? 'Base64 编码结果' : '解码后的内容')

// ============================================================
//  快捷工具跳转 tab
// ============================================================
const quickTools = [
  { key: 'json',   name: 'JSON 格式化',       icon: CodeOutlined,         description: '格式化/压缩/校验 JSON',      color: '#1890ff' },
  { key: 'ts',     name: '时间戳转换',         icon: ClockCircleOutlined,  description: 'Unix 时间戳与日期时间互转', color: '#52c41a' },
  { key: 'hex',    name: 'Hex ↔ 字符串',      icon: SwapOutlined,         description: '16进制与字符串互转',         color: '#722ed1' },
  { key: 'base64', name: 'Base64 编解码',      icon: ThunderboltOutlined,  description: 'Base64 编码 / 解码',         color: '#fa8c16' },
]
</script>

<template>
  <div class="tools-scripts">
    <div class="page-header" v-show="!isRightPaneMaximized">
      <div class="header-title">
        <ToolOutlined class="header-icon" />
        <div>
          <h2>扩展工具</h2>
          <p class="header-desc">测试常用辅助工具集合</p>
        </div>
      </div>
    </div>

    <!-- 快捷入口 -->
    <div class="quick-bar" v-show="!isRightPaneMaximized">
      <div
        v-for="tool in quickTools"
        :key="tool.key"
        class="quick-item"
        :class="{ active: activeTab === tool.key }"
        :style="activeTab === tool.key ? { borderColor: tool.color, boxShadow: `0 0 0 2px ${tool.color}22` } : {}"
        @click="activeTab = tool.key"
      >
        <component :is="tool.icon" class="qi-icon" :style="{ color: tool.color }" />
        <div class="qi-name">{{ tool.name }}</div>
        <div class="qi-desc">{{ tool.description }}</div>
      </div>
    </div>

    <!-- ================================================ -->
    <!-- JSON 格式化 -->
    <!-- ================================================ -->
    <div v-show="activeTab === 'json'" class="tool-panel">
      <div class="tool-panel-header">
        <CodeOutlined style="color: #1890ff" />
        <span>JSON 格式化 / 压缩 / 校验</span>
        <div class="header-actions">
          <span class="indent-label">缩进：</span>
          <a-radio-group v-model:value="jsonIndent" size="small" button-style="solid">
            <a-radio-button :value="2">2</a-radio-button>
            <a-radio-button :value="4">4</a-radio-button>
          </a-radio-group>
        </div>
      </div>

      <div class="dual-pane">
        <div class="pane" v-show="!isRightPaneMaximized">
          <div class="pane-label">输入 JSON</div>
          <a-textarea
            v-model:value="jsonInput"
            placeholder='{"name":"test","value":123}'
            :rows="18"
            class="code-area"
            allow-clear
          />
          <div class="pane-actions">
            <a-button type="primary" @click="formatJson"><PlayCircleOutlined /> 格式化</a-button>
            <a-button @click="minifyJson">压缩</a-button>
            <a-button @click="validateJson"><CheckCircleOutlined /> 校验</a-button>
            <a-button danger @click="clearJson"><ClearOutlined /> 清空</a-button>
          </div>
          <div class="pane-actions pane-actions-escape">
            <a-tooltip title="将特殊字符（换行、引号、反斜杠等）转换为 JSON 转义序列，如 \n \t &quot; \\">
              <a-button @click="escapeJson"><SwapOutlined /> 转义</a-button>
            </a-tooltip>
            <a-tooltip title="将 JSON 转义序列（\n \t &quot; \\ \uXXXX 等）还原为原始字符">
              <a-button @click="unescapeJson"><SwapOutlined /> 去转义</a-button>
            </a-tooltip>
            <span class="escape-hint">支持 \n \t &quot; \\ \uXXXX 等所有 JSON 标准转义</span>
          </div>
        </div>

        <div class="pane-divider" v-show="!isRightPaneMaximized">
          <SwapOutlined />
        </div>

        <div class="pane">
          <div class="pane-label">
            输出结果
            <span style="float: right;">
              <a-button type="link" size="small" @click="toggleRightPaneMaximize" style="margin-right: 12px; padding: 0;">
                <FullscreenExitOutlined v-if="isRightPaneMaximized" />
                <FullscreenOutlined v-else />
                {{ isRightPaneMaximized ? '还原' : '放大' }}
              </a-button>
              <a-button type="link" size="small" @click="copyJson" style="padding: 0;">
                <CopyOutlined /> 复制
              </a-button>
            </span>
          </div>
          <div v-if="jsonError" class="error-box">
            <WarningOutlined /> {{ jsonError }}
          </div>
          <a-textarea
            v-model:value="jsonOutput"
            :rows="isRightPaneMaximized ? 28 : 18"
            class="code-area"
            readonly
            placeholder="格式化结果将在此显示…"
          />
        </div>
      </div>
    </div>

    <!-- ================================================ -->
    <!-- 时间戳转换 -->
    <!-- ================================================ -->
    <div v-show="activeTab === 'ts'" class="tool-panel">
      <div class="tool-panel-header">
        <ClockCircleOutlined style="color: #52c41a" />
        <span>时间戳转换</span>
      </div>

      <div class="ts-grid">
        <!-- 时间戳 → 日期 -->
        <a-card class="ts-card" size="small">
          <template #title>
            <span class="ts-card-title">⏱ 时间戳 → 日期时间</span>
          </template>
          <div class="ts-input-row">
            <a-input
              v-model:value="tsInput"
              placeholder="请输入时间戳（秒或毫秒均可）"
              class="ts-input"
              allow-clear
            />
            <a-button @click="setNow" title="当前时间">Now</a-button>
            <a-button type="primary" @click="ts2date"><PlayCircleOutlined /> 转换</a-button>
          </div>
          <a-textarea
            v-model:value="tsResult"
            :rows="6"
            readonly
            class="code-area ts-result"
            placeholder="转换结果将在此显示…"
          />
        </a-card>

        <!-- 日期 → 时间戳 -->
        <a-card class="ts-card" size="small">
          <template #title>
            <span class="ts-card-title">📅 日期时间 → 时间戳</span>
          </template>
          <div class="ts-input-row">
            <a-input
              v-model:value="dateInput"
              placeholder="如：2024-01-15 10:30:00"
              class="ts-input"
              allow-clear
            />
            <a-button type="primary" @click="date2ts"><PlayCircleOutlined /> 转换</a-button>
          </div>
          <a-textarea
            v-model:value="dateResult"
            :rows="6"
            readonly
            class="code-area ts-result"
            placeholder="转换结果将在此显示…"
          />
          <div class="ts-hint">支持格式：YYYY-MM-DD、YYYY-MM-DD HH:mm:ss、ISO 8601 等</div>
        </a-card>
      </div>
    </div>

    <!-- ================================================ -->
    <!-- Hex ↔ 字符串 -->
    <!-- ================================================ -->
    <div v-show="activeTab === 'hex'" class="tool-panel">
      <div class="tool-panel-header">
        <SwapOutlined style="color: #722ed1" />
        <span>16进制 ↔ 字符串</span>
        <div class="header-actions">
          <a-button @click="swapHexDirection" size="small">
            <SwapOutlined /> 切换方向：当前 {{ hexDirection === 'str2hex' ? '字符串 → 16进制' : '16进制 → 字符串' }}
          </a-button>
        </div>
      </div>

      <div class="dual-pane">
        <div class="pane">
          <div class="pane-label">{{ hexFromLabel }}</div>
          <a-textarea
            v-model:value="hexInput"
            :placeholder="hexDirection === 'str2hex' ? '输入任意字符串，如：Hello World' : '输入16进制，如：48 65 6C 6C 6F（空格可选）'"
            :rows="14"
            class="code-area"
            allow-clear
          />
          <div class="pane-actions">
            <a-button type="primary" @click="convertHex"><SwapOutlined /> {{ hexBtnLabel }}</a-button>
            <a-button danger @click="clearHex"><ClearOutlined /> 清空</a-button>
          </div>
        </div>

        <div class="pane-divider">
          <SwapOutlined style="color: #722ed1" />
        </div>

        <div class="pane">
          <div class="pane-label">
            {{ hexToLabel }}
            <a-button type="link" size="small" @click="copyHex" style="padding: 0; float: right;">
              <CopyOutlined /> 复制
            </a-button>
          </div>
          <div v-if="hexError" class="error-box">
            <WarningOutlined /> {{ hexError }}
          </div>
          <a-textarea
            v-model:value="hexOutput"
            :rows="14"
            class="code-area"
            readonly
            placeholder="转换结果将在此显示…"
          />
        </div>
      </div>
    </div>

    <!-- ================================================ -->
    <!-- Base64 编解码 -->
    <!-- ================================================ -->
    <div v-show="activeTab === 'base64'" class="tool-panel">
      <div class="tool-panel-header">
        <ThunderboltOutlined style="color: #fa8c16" />
        <span>Base64 编解码</span>
        <div class="header-actions">
          <a-button @click="swapB64Direction" size="small">
            <SwapOutlined /> 切换：当前 {{ b64Direction === 'encode' ? '编码' : '解码' }}
          </a-button>
        </div>
      </div>

      <div class="dual-pane">
        <div class="pane">
          <div class="pane-label">{{ b64InputLabel }}</div>
          <a-textarea
            v-model:value="b64Input"
            :placeholder="b64Direction === 'encode' ? '输入要编码的字符串' : '输入 Base64 字符串'"
            :rows="14"
            class="code-area"
            allow-clear
          />
          <div class="pane-actions">
            <a-button type="primary" @click="convertBase64"><ThunderboltOutlined /> {{ b64BtnLabel }}</a-button>
            <a-button danger @click="clearB64"><ClearOutlined /> 清空</a-button>
          </div>
        </div>

        <div class="pane-divider">
          <SwapOutlined style="color: #fa8c16" />
        </div>

        <div class="pane">
          <div class="pane-label">
            {{ b64OutputLabel }}
            <a-button type="link" size="small" @click="copyB64" style="padding: 0; float: right;">
              <CopyOutlined /> 复制
            </a-button>
          </div>
          <div v-if="b64Error" class="error-box">
            <WarningOutlined /> {{ b64Error }}
          </div>
          <a-textarea
            v-model:value="b64Output"
            :rows="14"
            class="code-area"
            readonly
            placeholder="转换结果将在此显示…"
          />
        </div>
      </div>
    </div>
  </div>
</template>

<style lang="less" scoped>
.tools-scripts {
  height: 100%;
  display: flex;
  flex-direction: column;
  padding: 0;
  overflow: hidden;

  .page-header {
    padding: 16px 20px 0;
    .header-title {
      display: flex; align-items: center; gap: 12px;
      .header-icon { font-size: 26px; color: #13c2c2; background: rgba(19,194,194,0.1); padding: 10px; border-radius: 10px; }
      h2 { margin: 0; font-size: 20px; font-weight: 600; }
      .header-desc { margin: 2px 0 0; color: #8c8c8c; font-size: 13px; }
    }
  }

  // ── 快捷导航栏 ──
  .quick-bar {
    display: flex;
    gap: 12px;
    padding: 14px 20px 12px;
    border-bottom: 1px solid rgba(255,255,255,0.06);
    flex-shrink: 0;

    .quick-item {
      flex: 1;
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 4px;
      padding: 12px 8px;
      border: 1px solid rgba(255,255,255,0.08);
      border-radius: 10px;
      cursor: pointer;
      transition: all 0.25s;
      background: rgba(255,255,255,0.02);
      &:hover { border-color: rgba(255,255,255,0.2); transform: translateY(-1px); }
      &.active { background: rgba(255,255,255,0.05); }
      .qi-icon { font-size: 22px; }
      .qi-name { font-size: 13px; font-weight: 600; }
      .qi-desc { font-size: 11px; color: #595959; text-align: center; }
    }
  }

  // ── 工具面板主体 ──
  .tool-panel {
    flex: 1;
    display: flex;
    flex-direction: column;
    overflow: hidden;
    padding: 16px 20px 14px;

    .tool-panel-header {
      display: flex;
      align-items: center;
      gap: 8px;
      font-size: 15px;
      font-weight: 600;
      margin-bottom: 14px;
      flex-shrink: 0;

      .header-actions {
        margin-left: auto;
        display: flex;
        align-items: center;
        gap: 8px;
        font-size: 13px;
        font-weight: 400;
        .indent-label { color: #8c8c8c; }
      }
    }
  }

  // ── 左右双列布局 ──
  .dual-pane {
    flex: 1;
    display: flex;
    gap: 0;
    overflow: hidden;
    min-height: 0;

    .pane {
      flex: 1;
      display: flex;
      flex-direction: column;
      min-width: 0;
      gap: 8px;

      .pane-label {
        font-size: 12px;
        color: #8c8c8c;
        font-weight: 500;
        flex-shrink: 0;
      }

      .pane-actions {
        display: flex;
        gap: 8px;
        flex-shrink: 0;
        align-items: center;
      }

      .pane-actions-escape {
        padding-top: 2px;
        border-top: 1px dashed rgba(255,255,255,0.07);
        margin-top: 2px;

        .escape-hint {
          font-size: 11px;
          color: #595959;
          margin-left: 4px;
          white-space: nowrap;
        }
      }
    }

    .pane-divider {
      width: 40px;
      display: flex;
      align-items: center;
      justify-content: center;
      color: #434343;
      font-size: 20px;
      flex-shrink: 0;
    }
  }

  // ── 时间戳双卡片布局 ──
  .ts-grid {
    flex: 1;
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 16px;
    overflow: hidden;
    min-height: 0;

    .ts-card {
      display: flex;
      flex-direction: column;
      overflow: hidden;
      :deep(.ant-card-body) {
        flex: 1;
        display: flex;
        flex-direction: column;
        gap: 10px;
        overflow: hidden;
        padding: 14px;
      }
    }

    .ts-card-title { font-weight: 600; font-size: 13px; }

    .ts-input-row {
      display: flex;
      gap: 8px;
      .ts-input { flex: 1; }
    }

    .ts-result { flex: 1; min-height: 0 !important; resize: none; }

    .ts-hint { font-size: 11px; color: #595959; flex-shrink: 0; }
  }

  // ── 代码文本域 ──
  .code-area {
    flex: 1;
    font-family: 'JetBrains Mono', 'Fira Code', 'Cascadia Code', Consolas, monospace !important;
    font-size: 13px !important;
    line-height: 1.6 !important;
    resize: none !important;
    min-height: 0 !important;

    :deep(textarea) {
      font-family: inherit !important;
      font-size: 13px !important;
      height: 100% !important;
      resize: none !important;
    }
  }

  // ── 错误提示 ──
  .error-box {
    padding: 8px 12px;
    border-radius: 6px;
    font-size: 12px;
    color: #ff7875;
    background: rgba(255,77,79,0.1);
    border: 1px solid rgba(255,77,79,0.25);
    flex-shrink: 0;
    word-break: break-all;
  }
}
</style>
