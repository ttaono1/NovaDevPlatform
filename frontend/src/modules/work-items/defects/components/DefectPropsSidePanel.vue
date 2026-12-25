<template>
  <div class="props-kv-panel">
    <!-- 核心属性区：Linear / 飞书项目级双列轻盈无边框 KV 布局 -->
    <div class="kv-section">
      <!-- 当前状态（与顶栏主按钮联动，无编辑权限时仅只读展示） -->
      <div class="kv-row">
        <span class="kv-label">当前状态</span>
        <div class="kv-val">
          <a-dropdown v-if="canEdit && availableTransitions.length > 0" :trigger="['click']" placement="bottomLeft">
            <button type="button" class="kv-status-trigger">
              <span class="status-dot" :style="{ backgroundColor: stateColor }" />
              <span>{{ defect.status }}</span>
              <DownOutlined class="status-arrow" />
            </button>
            <template #overlay>
              <a-menu>
                <a-menu-item
                  v-for="t in availableTransitions"
                  :key="t.to_state"
                  @click="emit('transition', t.to_state)"
                >
                  <span class="menu-status-opt">
                    <span class="status-dot" :style="{ backgroundColor: getStateColor(t.to_state) }" />
                    流转至「{{ t.to_state }}」
                  </span>
                </a-menu-item>
              </a-menu>
            </template>
          </a-dropdown>
          <span v-else class="kv-status-readonly">
            <span class="status-dot" :style="{ backgroundColor: stateColor }" />
            {{ defect.status }}
          </span>
        </div>
      </div>

      <!-- 责任人 + 一键「分配给我」 -->
      <div class="kv-row">
        <span class="kv-label">责任人</span>
        <div class="kv-val kv-assignee-wrap">
          <a-select
            v-model:value="inlineForm.assignee_ids"
            mode="multiple"
            size="small"
            :bordered="false"
            :disabled="!canEdit"
            show-search
            :filter-option="filterUserOption"
            placeholder="未指派"
            class="kv-select"
            :loading="savingField === 'assignee_ids'"
            @dropdown-visible-change="(open: boolean) => onMultiRoleDropdownChange('assignee_ids', open)"
            @deselect="() => onMultiRoleDeselect('assignee_ids')"
          >
            <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
              {{ u.full_name || u.username }}
            </a-select-option>
          </a-select>
          <a-button
            v-if="canEdit && showAssignToMe"
            type="link"
            size="small"
            class="assign-me-pill"
            :loading="savingField === 'assignee_ids'"
            @click="handleAssignToMe"
          >
            分配给我
          </a-button>
        </div>
      </div>

      <!-- 严重程度 -->
      <div class="kv-row">
        <span class="kv-label">严重程度</span>
        <div class="kv-val">
          <a-select
            v-model:value="inlineForm.severity"
            size="small"
            :bordered="false"
            :disabled="!canEdit"
            class="kv-select"
            :loading="savingField === 'severity'"
            @change="(val: string) => emitPatch({ severity: val }, 'severity')"
          >
            <a-select-option v-for="s in severities" :key="s.id" :value="s.name">
              <a-tag :color="s.color" class="opt-tag">{{ s.name }}</a-tag>
            </a-select-option>
          </a-select>
        </div>
      </div>

      <!-- 截止日期 -->
      <div class="kv-row">
        <span class="kv-label">截止日期</span>
        <div class="kv-val kv-due-wrap">
          <a-date-picker
            v-model:value="inlineForm.due_date"
            size="small"
            :bordered="false"
            :disabled="!canEdit"
            value-format="YYYY-MM-DD"
            placeholder="未设置"
            class="kv-select"
            allow-clear
            @change="commitDueDate"
          />
          <span v-if="overdueDays > 0" class="kv-overdue-chip">逾期{{ overdueDays }}天</span>
        </div>
      </div>

      <!-- 功能模块 -->
      <div class="kv-row">
        <span class="kv-label">功能模块</span>
        <div class="kv-val">
          <a-tree-select
            v-model:value="inlineForm.module_id"
            size="small"
            :bordered="false"
            :disabled="!canEdit"
            allow-clear
            show-search
            tree-node-filter-prop="name"
            :tree-data="modules"
            :field-names="{ label: 'name', value: 'id', children: 'children' }"
            placeholder="未分类"
            class="kv-select"
            @change="(val: string | undefined) => emitPatch({ module_id: val || null }, 'module_id')"
          />
        </div>
      </div>

      <!-- 影响版本 -->
      <div class="kv-row">
        <span class="kv-label">影响版本</span>
        <div class="kv-val">
          <a-select
            v-model:value="inlineForm.affected_version_id"
            size="small"
            :bordered="false"
            :disabled="!canEdit"
            allow-clear
            show-search
            option-filter-prop="label"
            placeholder="未设置"
            class="kv-select"
            @change="(val: string | undefined) => emitPatch({ affected_version_id: val || null }, 'affected_version_id')"
          >
            <a-select-option
              v-for="v in versions"
              :key="v.id"
              :value="v.id"
              :label="v.version_number || v.version_name"
            >
              {{ v.version_number }} {{ v.version_name && v.version_name !== v.version_number ? `(${v.version_name})` : '' }}
            </a-select-option>
          </a-select>
        </div>
      </div>

      <!-- 修复版本 -->
      <div class="kv-row">
        <span class="kv-label">修复版本</span>
        <div class="kv-val">
          <a-select
            v-model:value="inlineForm.fix_version_id"
            size="small"
            :bordered="false"
            :disabled="!canEdit"
            allow-clear
            show-search
            option-filter-prop="label"
            placeholder="未设置"
            class="kv-select"
            @change="(val: string | undefined) => emitPatch({ fix_version_id: val || null }, 'fix_version_id')"
          >
            <a-select-option
              v-for="v in versions"
              :key="v.id"
              :value="v.id"
              :label="v.version_number || v.version_name"
            >
              {{ v.version_number }} {{ v.version_name && v.version_name !== v.version_number ? `(${v.version_name})` : '' }}
            </a-select-option>
          </a-select>
        </div>
      </div>
    </div>

    <div class="kv-divider" />

    <!-- 协作角色区 -->
    <div class="kv-section">
      <div class="kv-section-title">协作角色</div>

      <div class="kv-row">
        <span class="kv-label">开发人员</span>
        <div class="kv-val">
          <a-select
            v-model:value="inlineForm.developer_ids"
            mode="multiple"
            size="small"
            :bordered="false"
            :disabled="!canEdit"
            show-search
            :filter-option="filterUserOption"
            placeholder="未指定"
            class="kv-select"
            @dropdown-visible-change="(open: boolean) => onMultiRoleDropdownChange('developer_ids', open)"
            @deselect="() => onMultiRoleDeselect('developer_ids')"
          >
            <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
              {{ u.full_name || u.username }}
            </a-select-option>
          </a-select>
        </div>
      </div>

      <div class="kv-row">
        <span class="kv-label">测试人员</span>
        <div class="kv-val">
          <a-select
            v-model:value="inlineForm.tester_ids"
            mode="multiple"
            size="small"
            :bordered="false"
            :disabled="!canEdit"
            show-search
            :filter-option="filterUserOption"
            placeholder="未指定"
            class="kv-select"
            @dropdown-visible-change="(open: boolean) => onMultiRoleDropdownChange('tester_ids', open)"
            @deselect="() => onMultiRoleDeselect('tester_ids')"
          >
            <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
              {{ u.full_name || u.username }}
            </a-select-option>
          </a-select>
        </div>
      </div>

      <div class="kv-row">
        <span class="kv-label">项目经理</span>
        <div class="kv-val">
          <a-select
            v-model:value="inlineForm.project_manager_ids"
            mode="multiple"
            size="small"
            :bordered="false"
            :disabled="!canEdit"
            show-search
            :filter-option="filterUserOption"
            placeholder="未指定"
            class="kv-select"
            @dropdown-visible-change="(open: boolean) => onMultiRoleDropdownChange('project_manager_ids', open)"
            @deselect="() => onMultiRoleDeselect('project_manager_ids')"
          >
            <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
              {{ u.full_name || u.username }}
            </a-select-option>
          </a-select>
        </div>
      </div>

      <div class="kv-row">
        <span class="kv-label">产品经理</span>
        <div class="kv-val">
          <a-select
            v-model:value="inlineForm.product_manager_ids"
            mode="multiple"
            size="small"
            :bordered="false"
            :disabled="!canEdit"
            show-search
            :filter-option="filterUserOption"
            placeholder="未指定"
            class="kv-select"
            @dropdown-visible-change="(open: boolean) => onMultiRoleDropdownChange('product_manager_ids', open)"
            @deselect="() => onMultiRoleDeselect('product_manager_ids')"
          >
            <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
              {{ u.full_name || u.username }}
            </a-select-option>
          </a-select>
        </div>
      </div>
    </div>

    <!-- 自定义字段 -->
    <template v-if="customFields.length > 0">
      <div class="kv-divider" />
      <div class="kv-section">
        <div class="kv-section-title">扩展属性</div>
        <div v-for="field in customFields" :key="field.id" class="kv-row">
          <span class="kv-label" :title="field.field_name">{{ field.field_name }}</span>
          <div class="kv-val">
            <a-select
              v-if="field.field_type === 'select'"
              v-model:value="inlineCustomData[field.field_key]"
              size="small"
              :bordered="false"
              :disabled="!canEdit"
              allow-clear
              placeholder="未设置"
              class="kv-select"
              @change="commitCustomDataField(field.field_key)"
            >
              <a-select-option v-for="opt in field.options" :key="opt" :value="opt">{{ opt }}</a-select-option>
            </a-select>
            <a-select
              v-else-if="field.field_type === 'multi_select'"
              v-model:value="inlineCustomData[field.field_key]"
              mode="multiple"
              size="small"
              :bordered="false"
              :disabled="!canEdit"
              allow-clear
              placeholder="未设置"
              class="kv-select"
              @dropdown-visible-change="(open: boolean) => onCustomMultiDropdownChange(field.field_key, open)"
              @deselect="() => onCustomMultiClosedChange(field.field_key)"
              @change="() => onCustomMultiClosedChange(field.field_key)"
            >
              <a-select-option v-for="opt in field.options" :key="opt" :value="opt">{{ opt }}</a-select-option>
            </a-select>
            <a-date-picker
              v-else-if="field.field_type === 'date'"
              v-model:value="inlineCustomData[field.field_key]"
              size="small"
              :bordered="false"
              :disabled="!canEdit"
              value-format="YYYY-MM-DD"
              placeholder="未设置"
              class="kv-select"
              allow-clear
              @change="commitCustomDataField(field.field_key)"
            />
            <a-input
              v-else
              v-model:value="inlineCustomData[field.field_key]"
              size="small"
              :bordered="false"
              :disabled="!canEdit"
              placeholder="未填写"
              class="kv-input"
              @blur="commitCustomDataField(field.field_key)"
              @pressEnter="commitCustomDataField(field.field_key)"
            />
          </div>
        </div>
      </div>
    </template>

    <div class="kv-divider" />

    <!-- 只读元信息 -->
    <div class="kv-meta-footer">
      <div class="kv-meta-line">
        <span>所属项目</span>
        <span>{{ projectName }}</span>
      </div>
      <div class="kv-meta-line">
        <span>报告人</span>
        <span>{{ defect.reporter?.full_name || defect.reporter?.username || '-' }}</span>
      </div>
      <div class="kv-meta-line">
        <span>创建时间</span>
        <span>{{ defect.created_at ? new Date(defect.created_at).toLocaleString('zh-CN') : '-' }}</span>
      </div>
      <div v-if="defect.resolved_at" class="kv-meta-line">
        <span>解决时间</span>
        <span>{{ new Date(defect.resolved_at).toLocaleString('zh-CN') }}</span>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, reactive, watch } from 'vue'
import { DownOutlined } from '@ant-design/icons-vue'
import type { Defect, DefectFieldConfig, DefectModule, DefectSeverity } from '../api/defectApi'

const props = withDefaults(
  defineProps<{
    defect: Partial<Defect>
    users: any[]
    severities: DefectSeverity[]
    modules: DefectModule[]
    versions: any[]
    customFields: DefectFieldConfig[]
    projectName: string
    overdueDays: number
    stateColor: string
    getStateColor: (name?: string) => string
    availableTransitions: { id: string; to_state: string }[]
    currentUserId?: string
    savingField?: string | null
    canEdit?: boolean
  }>(),
  {
    canEdit: true,
  }
)

const emit = defineEmits<{
  (e: 'patch', payload: { patch: Record<string, any>; fieldKey: string; successTip?: string }): void
  (e: 'transition', toState: string): void
}>()

const inlineForm = reactive({
  severity: '',
  due_date: undefined as string | undefined,
  module_id: undefined as string | undefined,
  affected_version_id: undefined as string | undefined,
  fix_version_id: undefined as string | undefined,
  assignee_ids: [] as string[],
  developer_ids: [] as string[],
  tester_ids: [] as string[],
  project_manager_ids: [] as string[],
  product_manager_ids: [] as string[],
})
const inlineCustomData = reactive<Record<string, any>>({})

const roleCommittedSnapshot = reactive<Record<string, string[]>>({
  assignee_ids: [],
  developer_ids: [],
  tester_ids: [],
  project_manager_ids: [],
  product_manager_ids: [],
})
const roleDropdownOpen = reactive<Record<string, boolean>>({
  assignee_ids: false,
  developer_ids: false,
  tester_ids: false,
  project_manager_ids: false,
  product_manager_ids: false,
})

function getEast8DateKey(d: Date): string {
  const shifted = new Date(d.getTime() + 8 * 3600 * 1000)
  return shifted.toISOString().slice(0, 10)
}

function syncFromDefect(d: Partial<Defect>) {
  inlineForm.severity = d.severity || 'P1'
  inlineForm.due_date = d.due_date ? getEast8DateKey(new Date(d.due_date)) : undefined
  inlineForm.module_id = d.module_id || d.module?.id || undefined
  inlineForm.affected_version_id = d.affected_version_id || d.affected_version?.id || undefined
  inlineForm.fix_version_id = d.fix_version_id || d.fix_version?.id || undefined

  const mapIds = (arr?: { id: string }[], fallback?: string[]) =>
    arr ? arr.map((u) => u.id) : fallback ? [...fallback] : []

  inlineForm.assignee_ids = mapIds(d.assignees, d.assignee_ids)
  inlineForm.developer_ids = mapIds(d.developers, d.developer_ids)
  inlineForm.tester_ids = mapIds(d.testers, d.tester_ids)
  inlineForm.project_manager_ids = mapIds(d.project_managers, d.project_manager_ids)
  inlineForm.product_manager_ids = mapIds(d.product_managers, d.product_manager_ids)

  roleCommittedSnapshot.assignee_ids = [...inlineForm.assignee_ids]
  roleCommittedSnapshot.developer_ids = [...inlineForm.developer_ids]
  roleCommittedSnapshot.tester_ids = [...inlineForm.tester_ids]
  roleCommittedSnapshot.project_manager_ids = [...inlineForm.project_manager_ids]
  roleCommittedSnapshot.product_manager_ids = [...inlineForm.product_manager_ids]

  Object.keys(inlineCustomData).forEach((k) => delete inlineCustomData[k])
  const cd = d.custom_data || {}
  Object.keys(cd).forEach((k) => {
    inlineCustomData[k] = Array.isArray(cd[k]) ? [...cd[k]] : cd[k]
  })
}

watch(
  () => props.defect,
  (d) => {
    if (d) syncFromDefect(d)
  },
  { immediate: true }
)

function sameIdSet(a: string[], b: string[]): boolean {
  if (a.length !== b.length) return false
  const sa = new Set(a)
  return b.every((x) => sa.has(x))
}

function filterUserOption(input: string, option: any) {
  return String(option?.label || '').toLowerCase().includes(input.toLowerCase())
}

function emitPatch(patch: Record<string, any>, fieldKey: string, successTip?: string) {
  emit('patch', { patch, fieldKey, successTip })
}

function commitDueDate(val: string | null) {
  const iso = val ? `${val}T00:00:00+08:00` : null
  emitPatch({ due_date: iso }, 'due_date')
}

function onMultiRoleDropdownChange(field: keyof typeof roleCommittedSnapshot, open: boolean) {
  roleDropdownOpen[field] = open
  if (!open) {
    const nextIds = (inlineForm as any)[field] as string[]
    if (!sameIdSet(nextIds, roleCommittedSnapshot[field])) {
      // 不提前改写 roleCommittedSnapshot：等待 PUT 成功回流 props.defect 后再更新，失败时可回滚并重试
      emitPatch({ [field]: [...nextIds] }, field)
    }
  }
}

function onMultiRoleDeselect(field: keyof typeof roleCommittedSnapshot) {
  if (roleDropdownOpen[field]) return
  nextTick(() => {
    const nextIds = (inlineForm as any)[field] as string[]
    if (!sameIdSet(nextIds, roleCommittedSnapshot[field])) {
      emitPatch({ [field]: [...nextIds] }, field)
    }
  })
}

const customMultiOpen = reactive<Record<string, boolean>>({})
function onCustomMultiDropdownChange(fieldKey: string, open: boolean) {
  customMultiOpen[fieldKey] = open
  if (!open) commitCustomDataField(fieldKey)
}
function onCustomMultiClosedChange(fieldKey: string) {
  if (customMultiOpen[fieldKey]) return
  nextTick(() => commitCustomDataField(fieldKey))
}

const showAssignToMe = computed(() => {
  if (!props.currentUserId) return false
  return !inlineForm.assignee_ids.includes(props.currentUserId)
})

function handleAssignToMe() {
  if (!props.currentUserId) return
  const next = Array.from(new Set([...inlineForm.assignee_ids, props.currentUserId]))
  inlineForm.assignee_ids = next
  emitPatch({ assignee_ids: next }, 'assignee_ids', '已分配给您')
}

function commitCustomDataField(fieldKey: string) {
  const prev = props.defect.custom_data?.[fieldKey]
  const curr = inlineCustomData[fieldKey]
  if (JSON.stringify(prev ?? null) === JSON.stringify(curr ?? null)) return
  const merged = { ...(props.defect.custom_data || {}), [fieldKey]: curr }
  emitPatch({ custom_data: merged }, `cf_${fieldKey}`)
}

defineExpose({
  revert: () => syncFromDefect(props.defect),
})
</script>

<style scoped>
.props-kv-panel {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 10px 12px 20px;
}

.kv-section {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.kv-section-title {
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.4px;
  color: rgba(255, 255, 255, 0.36);
  padding: 2px 4px 6px;
}

.kv-row {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 32px;
  padding: 2px 4px;
  border-radius: 6px;
  transition: background 0.14s ease;
}

.kv-row:hover {
  background: rgba(255, 255, 255, 0.045);
}

.kv-label {
  width: 66px;
  flex-shrink: 0;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.48);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.kv-val {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 4px;
}

.kv-select,
.kv-input {
  width: 100%;
}

.kv-val :deep(.ant-select-selector),
.kv-val :deep(.ant-picker),
.kv-val :deep(.ant-input-borderless) {
  padding-left: 4px !important;
  padding-right: 4px !important;
  background: transparent !important;
  font-size: 12.5px;
}

.kv-val :deep(.ant-select-selection-placeholder),
.kv-val :deep(.ant-picker-input > input::placeholder) {
  color: rgba(255, 255, 255, 0.25);
  font-size: 12px;
}

.assign-me-pill {
  flex-shrink: 0;
  padding: 0 6px;
  height: 22px;
  font-size: 11.5px;
  border-radius: 4px;
  background: rgba(24, 144, 255, 0.12);
  color: #69b1ff;
}

.assign-me-pill:hover {
  background: rgba(24, 144, 255, 0.24);
  color: #fff;
}

.kv-overdue-chip {
  flex-shrink: 0;
  font-size: 11px;
  font-weight: 600;
  color: #ff7875;
  background: rgba(255, 77, 79, 0.16);
  padding: 1px 6px;
  border-radius: 4px;
}

.opt-tag {
  margin: 0;
  font-size: 11.5px;
}

.kv-divider {
  height: 1px;
  background: rgba(255, 255, 255, 0.06);
  margin: 10px 4px;
}

.kv-meta-footer {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 2px 4px;
  font-size: 11.5px;
}

.kv-meta-line {
  display: flex;
  justify-content: space-between;
  gap: 8px;
}

.kv-meta-line span:first-child {
  color: rgba(255, 255, 255, 0.38);
  flex-shrink: 0;
}

.kv-meta-line span:last-child {
  color: rgba(255, 255, 255, 0.68);
  text-align: right;
  word-break: break-word;
}

.kv-status-trigger {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 26px;
  padding: 0 9px;
  border-radius: 5px;
  border: 1px solid rgba(255, 255, 255, 0.14);
  background: rgba(255, 255, 255, 0.05);
  color: rgba(255, 255, 255, 0.92);
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
  transition: all 0.15s;
}
.kv-status-trigger:hover {
  border-color: #1890ff;
  background: rgba(24, 144, 255, 0.14);
}
.kv-status-readonly {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 0 4px;
  font-size: 12.5px;
  color: rgba(255, 255, 255, 0.82);
}
.status-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
}
.status-arrow {
  font-size: 10px;
  opacity: 0.65;
  margin-left: 2px;
}
.menu-status-opt {
  display: inline-flex;
  align-items: center;
  gap: 7px;
}
</style>
