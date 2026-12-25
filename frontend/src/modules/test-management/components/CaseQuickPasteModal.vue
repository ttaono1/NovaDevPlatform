<script setup lang="ts">
/**
 * Excel / 飞书表格 Ctrl+V 多行粘贴快录弹窗（RFC-4180 TSV 状态机解析器）
 *
 * 严格处理带双引号单元格内的换行符，避免把 1 条多步飞书用例错误拆成多行！
 * 默认列顺序（支持自动识别首行表头）：标题 | 优先级 | 前置条件 | 操作步骤 | 预期结果 | 适用端
 */
import { computed, ref } from 'vue'
import { message } from 'ant-design-vue'
import { tmCaseApi, type CaseStepItem } from '@/api/testManagementApi'

const props = defineProps<{
  open: boolean
  projectId?: string | null
  moduleId?: string | null
  documentId?: string | null
}>()

const emit = defineEmits<{
  (e: 'update:open', val: boolean): void
  (e: 'created', count: number): void
}>()

const rawText = ref('')
const defaultPlatforms = ref<string[]>(['web'])
const submitting = ref(false)

/** RFC-4180 TSV 解析器（完整处理 "..." 内换行与转义 ""） */
function parseTsvRfc4180(text: string): string[][] {
  const rows: string[][] = []
  let row: string[] = []
  let cell = ''
  let inQuotes = false
  const s = text.replace(/\r\n/g, '\n').replace(/\r/g, '\n')

  for (let i = 0; i < s.length; i++) {
    const ch = s[i]
    if (inQuotes) {
      if (ch === '"') {
        if (s[i + 1] === '"') {
          cell += '"'
          i++
        } else {
          inQuotes = false
        }
      } else {
        cell += ch
      }
    } else {
      if (ch === '"' && cell.length === 0) {
        inQuotes = true
      } else if (ch === '\t') {
        row.push(cell.trim())
        cell = ''
      } else if (ch === '\n') {
        row.push(cell.trim())
        if (row.some((c) => c.length > 0)) rows.push(row)
        row = []
        cell = ''
      } else {
        cell += ch
      }
    }
  }
  if (cell.length > 0 || row.length > 0) {
    row.push(cell.trim())
    if (row.some((c) => c.length > 0)) rows.push(row)
  }
  return rows
}

function splitStepsToJson(stepsText: string, expectedText: string): CaseStepItem[] {
  const sLines = stepsText.split('\n').map((l) => l.replace(/^\s*\d+[\.、)）]\s*/, '').trim()).filter(Boolean)
  const eLines = expectedText.split('\n').map((l) => l.replace(/^\s*\d+[\.、)）]\s*/, '').trim()).filter(Boolean)
  if (!sLines.length && !eLines.length) return []
  if (!sLines.length) return [{ step_no: 1, action: '', expected: eLines.join('\n') }]
  return sLines.map((act, idx) => ({
    step_no: idx + 1,
    action: act,
    expected: eLines[idx] ?? (eLines.length === 1 && idx === sLines.length - 1 ? eLines[0] : ''),
  }))
}

const parsedRows = computed(() => {
  const raw = rawText.value.trim()
  if (!raw) return []
  const matrix = parseTsvRfc4180(raw)
  if (!matrix.length) return []

  // 检测首行是否为中文/英文表头
  const firstRow = matrix[0].map((c) => c.toLowerCase())
  const hasHeader = firstRow.some((h) =>
    ['标题', '用例名称', '用例标题', 'title', '测试步骤', 'steps'].includes(h)
  )
  const dataRows = hasHeader ? matrix.slice(1) : matrix

  return dataRows
    .map((cols, idx) => {
      const title = (cols[0] || '').trim()
      const priRaw = (cols[1] || 'P2').trim().toUpperCase()
      const priority = ['P0', 'P1', 'P2', 'P3'].includes(priRaw) ? priRaw : 'P2'
      const precondition = (cols[2] || '').trim()
      const steps = (cols[3] || '').trim()
      const expected_result = (cols[4] || '').trim()
      const platRaw = (cols[5] || '').trim()
      const platforms = platRaw
        ? platRaw
            .replace(/，/g, ',')
            .split(',')
            .map((p) => p.trim().toLowerCase())
            .filter((p) => ['web', 'android', 'ios', 'api'].includes(p))
        : undefined
      const steps_json = splitStepsToJson(steps, expected_result)
      return {
        key: idx,
        title,
        priority,
        precondition,
        steps,
        expected_result,
        steps_json,
        platforms: platforms && platforms.length ? platforms : undefined,
      }
    })
    .filter((r) => r.title.length > 0)
})

async function handleSubmit() {
  if (!parsedRows.value.length) {
    message.warning('请先从飞书表格或 Excel 复制并粘贴至少一条用例')
    return
  }
  submitting.value = true
  try {
    const res = await tmCaseApi.batchPaste({
      project_id: props.projectId ?? null,
      module_id: props.moduleId ?? null,
      document_id: props.documentId ?? null,
      platforms: defaultPlatforms.value,
      items: parsedRows.value.map(({ key: _k, ...rest }) => rest),
    })
    message.success(`成功批量创建 ${res.count} 条测试用例`)
    rawText.value = ''
    emit('update:open', false)
    emit('created', res.count)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '批量粘贴创建失败')
  } finally {
    submitting.value = false
  }
}

const previewCols = [
  { title: '用例标题', dataIndex: 'title', key: 'title', ellipsis: true },
  { title: '优先级', dataIndex: 'priority', key: 'priority', width: 76 },
  { title: '前置条件', dataIndex: 'precondition', key: 'precondition', width: 130, ellipsis: true },
  { title: '分步数', key: 'stepCount', width: 80 },
  { title: '预期结果', dataIndex: 'expected_result', key: 'expected_result', ellipsis: true },
]
</script>

<template>
  <a-modal
    :open="open"
    title="飞书表格 / Excel 多行粘贴快录（RFC-4180 兼容单元格内换行）"
    width="860px"
    :confirm-loading="submitting"
    ok-text="确认批量入库"
    cancel-text="取消"
    @cancel="emit('update:open', false)"
    @ok="handleSubmit"
  >
    <div style="display: flex; flex-direction: column; gap: 12px">
      <div style="display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px">
        <span style="font-size: 12px; opacity: 0.75">
          列顺序（Tab 分隔，可带表头）：<b>标题 → 优先级 → 前置条件 → 操作步骤 → 预期结果 → 适用端</b>
        </span>
        <div style="display: flex; align-items: center; gap: 8px">
          <span style="font-size: 12px">默认适用端：</span>
          <a-checkbox-group
            v-model:value="defaultPlatforms"
            :options="[
              { label: 'Web', value: 'web' },
              { label: 'Android', value: 'android' },
              { label: 'iOS', value: 'ios' },
              { label: 'API', value: 'api' },
            ]"
          />
        </div>
      </div>

      <a-textarea
        v-model:value="rawText"
        :rows="6"
        placeholder="直接在此处按 Ctrl+V / Cmd+V 粘贴从飞书多维表格或 Excel 复制的多行区域..."
      />

      <div>
        <div style="font-size: 12px; margin-bottom: 6px; font-weight: 600">
          解析预览（共识别 <span style="color: #1677ff">{{ parsedRows.length }}</span> 条有效用例）
        </div>
        <a-table
          :columns="previewCols"
          :data-source="parsedRows"
          :pagination="{ pageSize: 5, size: 'small' }"
          size="small"
          bordered
        >
          <template #bodyCell="{ column, record }">
            <template v-if="column.key === 'priority'">
              <a-tag :color="record.priority === 'P0' ? 'error' : record.priority === 'P1' ? 'warning' : 'blue'">
                {{ record.priority }}
              </a-tag>
            </template>
            <template v-else-if="column.key === 'stepCount'">
              <a-tag color="cyan">{{ record.steps_json.length }} 步</a-tag>
            </template>
          </template>
        </a-table>
      </div>
    </div>
  </a-modal>
</template>
