<!--
项目生成配置 - 解析规则列表

展示 generation_config_rule_service 全局去重后的规则(错误码/请求头/响应壳/签名规则)。
"所属项目"支持双击行内快速编辑(公共/未分配/具体项目三选一),写法参考 DefectList.vue 的责任人单元格。
"内容"可以点"编辑"修正AI解析出错的规则(字段随规则类型变化)。
-->

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { message } from 'ant-design-vue'
import { generationConfigRuleApi } from '@/api'
import { useProjectStore } from '@/stores/project'

const projectStore = useProjectStore()
const loading = ref(false)
const rules = ref<any[]>([])

const RULE_TYPE_LABELS: Record<string, string> = {
  error_code: '错误码',
  header: '请求头',
  response_envelope: '响应壳',
  signature_rule: '签名规则',
}
const RULE_TYPE_COLORS: Record<string, string> = {
  error_code: 'orange',
  header: 'blue',
  response_envelope: 'purple',
  signature_rule: 'green',
}

const filterType = ref<string | undefined>(undefined)
const filterProject = ref<string | undefined>(undefined) // undefined=全部, '__unassigned__'=公共(未分配), 否则项目ID

// pagination 必须绑定一个稳定的 reactive 对象,不能在模板里直接写内联字面量——内联对象
// 每次父组件重渲染都会是"新的一个",导致 antd-vue 把它当成全新配置,用户切页大小选的
// pageSize 会被模板里写死的 pageSize:20 覆盖回去,切了跟没切一样(ApiCaseGenerator.vue
// 踩过同一个坑)
const pagination = ref({
  current: 1, pageSize: 20, showSizeChanger: true,
  pageSizeOptions: ['20', '50', '100', '200'],
  showTotal: (total: number) => `共 ${total} 条`,
})

const columns = [
  { title: '类型', key: 'rule_type', width: 90 },
  { title: '内容', key: 'content', ellipsis: true },
  { title: '所属项目', key: 'project', width: 150 },
  { title: '更新时间', key: 'updated_at', width: 150 },
  { title: '操作', key: 'action', width: 110, fixed: 'right' },
]

function summarizeContent(rule: any): string {
  const c = rule.content || {}
  switch (rule.rule_type) {
    case 'error_code':
      return `${c.code || ''} — ${c.message || ''}`
    case 'header':
      return `${c.name || ''}${c.required ? '(必填)' : ''}${c.value ? ' = ' + c.value : ''}`
    case 'response_envelope':
      return `code:${c.code_path || '-'} data:${c.data_path || '-'} msg:${c.message_path || '-'}`
    case 'signature_rule':
      return `${c.algorithm || ''} ${c.summary || ''}`
    default:
      return JSON.stringify(c)
  }
}

// "所属项目"选择器统一用这两个哨兵值表示"公共"/"未分配",真实项目就用项目ID本身
const PUBLIC_SENTINEL = '__public__'
const UNASSIGNED_SENTINEL = '__unassigned__'

function projectSelectValue(rule: any): string {
  if (rule.is_public) return PUBLIC_SENTINEL
  return rule.project_id || UNASSIGNED_SENTINEL
}

function projectName(rule: any): string {
  if (rule.is_public) return '公共'
  if (!rule.project_id) return '未分配'
  const p = projectStore.projects.find((p: any) => p.id === rule.project_id)
  return p ? p.name : rule.project_id
}

// a-table 的 pagination 不会自动跟界面操作双向绑定,得靠 @change 手动把用户选的
// current/pageSize 写回同一个 ref 对象(不是替换成新对象,替换成新对象又会触发上面
// 那个"内联字面量"同款问题)
function handleTableChange(p: { current?: number; pageSize?: number }) {
  pagination.value.current = p.current || 1
  pagination.value.pageSize = p.pageSize || 20
}

async function reload() {
  loading.value = true
  try {
    const params: any = { limit: 200 }
    if (filterType.value) params.rule_type = filterType.value
    if (filterProject.value === UNASSIGNED_SENTINEL) {
      params.unassigned = true
    } else if (filterProject.value === PUBLIC_SENTINEL) {
      params.public = true
    } else if (filterProject.value) {
      params.project_id = filterProject.value
    }
    const res: any = await generationConfigRuleApi.list(params)
    rules.value = res || []
  } catch (e: any) {
    message.error('规则列表加载失败: ' + (e.message || '未知错误'))
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  if (!projectStore.projects.length) projectStore.fetchProjects()
  reload()
})

// ============== 行内双击快速编辑"所属项目"(公共/未分配/具体项目三选一) ==============
const editingRuleId = ref<string | null>(null)
const editingProjectValue = ref<string | undefined>(undefined)

function startProjectEdit(rule: any) {
  editingRuleId.value = rule.id
  editingProjectValue.value = projectSelectValue(rule)
}

async function submitProjectEdit(rule: any) {
  if (editingRuleId.value !== rule.id) return
  editingRuleId.value = null
  const selected = editingProjectValue.value
  if (selected === projectSelectValue(rule)) return
  const isPublic = selected === PUBLIC_SENTINEL
  const newProjectId = (!isPublic && selected !== UNASSIGNED_SENTINEL) ? (selected || null) : null
  try {
    await generationConfigRuleApi.update(rule.id, { is_public: isPublic, project_id: newProjectId })
    rule.is_public = isPublic
    rule.project_id = newProjectId
    message.success('已更新所属项目')
  } catch (e: any) {
    message.error('更新失败: ' + (e.response?.data?.detail || e.message || '未知错误'))
  }
}

async function deleteRule(rule: any) {
  try {
    await generationConfigRuleApi.remove(rule.id)
    rules.value = rules.value.filter((r: any) => r.id !== rule.id)
    message.success('已删除')
  } catch (e: any) {
    message.error('删除失败: ' + (e.response?.data?.detail || e.message || '未知错误'))
  }
}

// ============== 编辑规则内容(修正AI解析出错的规则) ==============
const editContentVisible = ref(false)
const editContentRule = ref<any>(null)
const editContentForm = ref<Record<string, any>>({})
const editContentSaving = ref(false)

function openEditContent(rule: any) {
  editContentRule.value = rule
  editContentForm.value = { ...rule.content }
  editContentVisible.value = true
}

async function saveEditContent() {
  if (!editContentRule.value) return
  editContentSaving.value = true
  try {
    await generationConfigRuleApi.update(editContentRule.value.id, { content: editContentForm.value })
    editContentRule.value.content = { ...editContentForm.value }
    message.success('已保存')
    editContentVisible.value = false
  } catch (e: any) {
    message.error('保存失败: ' + (e.response?.data?.detail || e.message || '未知错误'))
  } finally {
    editContentSaving.value = false
  }
}

defineExpose({ reload })
</script>

<template>
  <div class="generation-config-rule-list">
    <div class="filter-bar">
      <a-select
        v-model:value="filterType"
        placeholder="全部类型"
        allow-clear
        style="width: 130px"
        @change="reload"
      >
        <a-select-option v-for="(label, key) in RULE_TYPE_LABELS" :key="key" :value="key">{{ label }}</a-select-option>
      </a-select>
      <a-select
        v-model:value="filterProject"
        placeholder="全部项目"
        allow-clear
        style="width: 160px"
        @change="reload"
      >
        <a-select-option value="__public__">公共</a-select-option>
        <a-select-option value="__unassigned__">未分配</a-select-option>
        <a-select-option v-for="p in projectStore.projects" :key="p.id" :value="p.id">{{ p.name }}</a-select-option>
      </a-select>
      <a-button size="small" @click="reload">刷新</a-button>
    </div>

    <a-table
      :columns="columns"
      :data-source="rules"
      :loading="loading"
      row-key="id"
      size="small"
      :scroll="{ x: 680 }"
      :pagination="pagination"
      @change="handleTableChange"
    >
      <template #bodyCell="{ column, record }">
        <template v-if="column.key === 'rule_type'">
          <a-tag :color="RULE_TYPE_COLORS[record.rule_type]">{{ RULE_TYPE_LABELS[record.rule_type] || record.rule_type }}</a-tag>
        </template>

        <template v-if="column.key === 'content'">
          <span class="content-text" :title="summarizeContent(record)">{{ summarizeContent(record) }}</span>
        </template>

        <template v-if="column.key === 'project'">
          <div class="project-cell" @click.stop>
            <a-select
              v-if="editingRuleId === record.id"
              v-model:value="editingProjectValue"
              :options="[
                { value: '__public__', label: '公共' },
                { value: '__unassigned__', label: '未分配' },
                ...projectStore.projects.map((p: any) => ({ value: p.id, label: p.name })),
              ]"
              size="small"
              style="width: 100%"
              autofocus
              :defaultOpen="true"
              show-search
              option-filter-prop="label"
              @blur="submitProjectEdit(record)"
              @dropdownVisibleChange="(open: any) => { if (!open) submitProjectEdit(record); }"
            />
            <span
              v-else
              class="project-text"
              title="双击快速修改所属项目"
              @dblclick.stop="startProjectEdit(record)"
            >
              {{ projectName(record) }}
            </span>
          </div>
        </template>

        <template v-if="column.key === 'updated_at'">
          {{ new Date(record.updated_at).toLocaleString() }}
        </template>

        <template v-if="column.key === 'action'">
          <a-space size="small" @click.stop>
            <a-button type="link" size="small" @click="openEditContent(record)">编辑</a-button>
            <a-popconfirm title="确定删除这条规则?" @confirm="deleteRule(record)">
              <a-button type="link" danger size="small">删除</a-button>
            </a-popconfirm>
          </a-space>
        </template>
      </template>
    </a-table>

    <!-- 编辑规则内容:字段随 rule_type 变化 -->
    <a-modal
      v-model:open="editContentVisible"
      title="编辑规则内容"
      ok-text="保存"
      :confirm-loading="editContentSaving"
      @ok="saveEditContent"
    >
      <a-form layout="vertical" v-if="editContentRule">
        <template v-if="editContentRule.rule_type === 'error_code'">
          <a-form-item label="错误码"><a-input v-model:value="editContentForm.code" /></a-form-item>
          <a-form-item label="含义"><a-input v-model:value="editContentForm.message" /></a-form-item>
        </template>
        <template v-else-if="editContentRule.rule_type === 'header'">
          <a-form-item label="Header 名"><a-input v-model:value="editContentForm.name" /></a-form-item>
          <a-form-item label="是否必填"><a-switch v-model:checked="editContentForm.required" /></a-form-item>
          <a-form-item label="固定值"><a-input v-model:value="editContentForm.value" /></a-form-item>
        </template>
        <template v-else-if="editContentRule.rule_type === 'response_envelope'">
          <a-form-item label="状态码路径"><a-input v-model:value="editContentForm.code_path" /></a-form-item>
          <a-form-item label="数据路径"><a-input v-model:value="editContentForm.data_path" /></a-form-item>
          <a-form-item label="消息路径"><a-input v-model:value="editContentForm.message_path" /></a-form-item>
        </template>
        <template v-else-if="editContentRule.rule_type === 'signature_rule'">
          <a-form-item label="签名算法"><a-input v-model:value="editContentForm.algorithm" /></a-form-item>
          <a-form-item label="说明"><a-textarea v-model:value="editContentForm.summary" :rows="3" /></a-form-item>
        </template>
      </a-form>
    </a-modal>
  </div>
</template>

<style lang="less" scoped>
.generation-config-rule-list {
  .filter-bar {
    display: flex;
    gap: 8px;
    margin-bottom: 12px;
  }

  .content-text {
    display: inline-block;
    max-width: 260px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    vertical-align: bottom;
  }

  .project-cell {
    .project-text {
      cursor: pointer;
      &:hover {
        text-decoration: underline dotted;
      }
    }
  }
}
</style>
