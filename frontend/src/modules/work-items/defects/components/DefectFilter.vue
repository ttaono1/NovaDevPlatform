<template>
  <div class="defect-filter-card">
    <a-form layout="inline" :model="filters" class="filter-form">
      <div class="filter-row">
        <!-- 关键字搜索 -->
        <a-form-item label="关键字">
          <a-input
            v-model:value="filters.keyword"
            placeholder="搜索标题或描述"
            style="width: 200px"
            allow-clear
            @pressEnter="handleSearch"
            @change="onKeywordChange"
          />
        </a-form-item>
        <!-- 当前责任人 -->
        <a-form-item label="当前责任人">
          <a-select
            v-model:value="filters.assignee_id"
            placeholder="选择责任人"
            mode="multiple"
            style="width: 200px"
            allow-clear
            show-search
            :filter-option="filterUser"
            @change="handleSearch"
          >
            <a-select-option value="00000000-0000-0000-0000-000000000000" label="[空数据]">
              <span style="color: #ff4d4f; font-style: italic;">[空数据]</span>
            </a-select-option>
            <a-select-option v-for="u in assigneeUsers" :key="u.id" :value="u.id" :label="u.full_name || u.username">
              {{ u.full_name || u.username }}
            </a-select-option>
          </a-select>
        </a-form-item>

        <!-- 开发人员 -->
        <a-form-item label="开发人员">
          <a-select
            v-model:value="filters.developer_id"
            placeholder="选择开发"
            mode="multiple"
            style="width: 200px"
            allow-clear
            show-search
            :filter-option="filterUser"
            @change="handleSearch"
          >
            <a-select-option value="00000000-0000-0000-0000-000000000000" label="[空数据]">
              <span style="color: #ff4d4f; font-style: italic;">[空数据]</span>
            </a-select-option>
            <a-select-option v-for="u in devUsers" :key="u.id" :value="u.id" :label="u.full_name || u.username">
              {{ u.full_name || u.username }}
            </a-select-option>
          </a-select>
        </a-form-item>

        <!-- 测试人员 -->
        <a-form-item label="测试人员">
          <a-select
            v-model:value="filters.tester_id"
            placeholder="选择测试"
            mode="multiple"
            style="width: 200px"
            allow-clear
            show-search
            :filter-option="filterUser"
            @change="handleSearch"
          >
            <a-select-option value="00000000-0000-0000-0000-000000000000" label="[空数据]">
              <span style="color: #ff4d4f; font-style: italic;">[空数据]</span>
            </a-select-option>
            <a-select-option v-for="u in qaUsers" :key="u.id" :value="u.id" :label="u.full_name || u.username">
              {{ u.full_name || u.username }}
            </a-select-option>
          </a-select>
        </a-form-item>

        <!-- 影响版本 -->
        <a-form-item label="影响版本">
          <a-select
            v-model:value="filters.affected_version_id"
            placeholder="发现版本"
            mode="multiple"
            style="width: 200px"
            allow-clear
            show-search
            :filter-option="filterVersion"
            @change="handleSearch"
          >
            <a-select-option value="00000000-0000-0000-0000-000000000000" label="[空数据]">
              <span style="color: #ff4d4f; font-style: italic;">[空数据]</span>
            </a-select-option>
            <a-select-option v-for="v in filteredVersions" :key="v.id" :value="v.id" :label="v.version_number">
              {{ v.version_number }}
            </a-select-option>
          </a-select>
        </a-form-item>

        <!-- 修复版本 -->
        <a-form-item label="修复版本">
          <a-select
            v-model:value="filters.fix_version_id"
            placeholder="计划修复"
            mode="multiple"
            style="width: 200px"
            allow-clear
            show-search
            :filter-option="filterVersion"
            @change="handleSearch"
          >
            <a-select-option value="00000000-0000-0000-0000-000000000000" label="[空数据]">
              <span style="color: #ff4d4f; font-style: italic;">[空数据]</span>
            </a-select-option>
            <a-select-option v-for="v in filteredVersions" :key="v.id" :value="v.id" :label="v.version_number">
              {{ v.version_number }}
            </a-select-option>
          </a-select>
        </a-form-item>

          <!-- 缺陷模块 -> 树形选择 -->
          <a-form-item label="缺陷模块">
            <a-tree-select
              :key="treeModules.length"
              v-model:value="filters.module_id"
              :tree-data="treeModules"
              placeholder="选择模块"
              multiple
              style="width: 200px"
              allow-clear
              show-search
              tree-node-filter-prop="title"
              tree-node-label-prop="displayName"
              tree-default-expand-all
              @change="handleSearch"
            />
          </a-form-item>

          <!-- 动态渲染自定义字段筛选 -->
          <template v-for="cf in filterableCustomFields" :key="cf.id">
            <!-- 文本类型 (input/textarea) -> 模糊搜索 -->
            <a-form-item v-if="['input', 'textarea'].includes(cf.field_type)" :label="cf.field_name">
              <div style="display: flex; align-items: center; gap: 8px;">
                <a-input
                  v-model:value="filters[`cf_${cf.field_key}`]"
                  :placeholder="`搜${cf.field_name}`"
                  :disabled="filters[`cf_${cf.field_key}`] === '__empty__'"
                  style="width: 140px"
                  allow-clear
                  @change="handleSearch"
                />
                <a-checkbox
                  :checked="filters[`cf_${cf.field_key}`] === '__empty__'"
                  @change="(e: any) => onCFEmptyChange(cf.field_key, e.target.checked)"
                >
                  为空
                </a-checkbox>
              </div>
            </a-form-item>

            <!-- 单选/多选 -> 包含搜索 (均支持多选筛选) -->
            <a-form-item v-else-if="['select', 'multi_select'].includes(cf.field_type)" :label="cf.field_name">
              <a-select
                v-model:value="filters[`cf_${cf.field_key}`]"
                :placeholder="`选${cf.field_name}`"
                mode="multiple"
                style="width: 200px"
                allow-clear
                @change="handleSearch"
              >
                <a-select-option value="__empty__" label="[空数据]">
                  <span style="color: #ff4d4f; font-style: italic;">[空数据]</span>
                </a-select-option>
                <a-select-option v-for="opt in cf.options" :key="opt" :value="opt">{{ opt }}</a-select-option>
              </a-select>
            </a-form-item>

          <!-- 日期类型 -> 范围搜索 -->
          <a-form-item v-else-if="cf.field_type === 'date'" :label="cf.field_name">
            <div style="display: flex; align-items: center; gap: 8px;">
              <a-range-picker
                v-model:value="dateRangeMap[cf.field_key]"
                :disabled="filters[`cf_${cf.field_key}`] === '__empty__'"
                style="width: 240px"
                value-format="YYYY-MM-DD"
                @change="() => onDateRangeChange(cf.field_key)"
              />
              <a-checkbox
                :checked="filters[`cf_${cf.field_key}`] === '__empty__'"
                @change="(e: any) => onDateEmptyChange(cf.field_key, e.target.checked)"
              >
                为空
              </a-checkbox>
            </div>
          </a-form-item>
        </template>
        <!-- 操作按钮 -->
        <a-form-item class="filter-actions">
          <a-button type="primary" :loading="loading" @click="handleSearch">
            <template #icon><SearchOutlined /></template>
            查询
          </a-button>
        </a-form-item>
      </div>
    </a-form>
  </div>
</template>

<script setup lang="ts">
import { reactive, watch, computed, ref } from 'vue'
import { SearchOutlined } from '@ant-design/icons-vue'
import type { DefectFieldConfig } from '../api/defectApi'

const props = defineProps<{
  projects: any[]
  states: any[]
  users: any[]
  versions: any[]
  loading?: boolean
  initialValues?: any
  modules?: any[]
  customFieldConfigs?: DefectFieldConfig[]
}>()

const emit = defineEmits(['search', 'reset'])

// 响应式过滤器
const filters = reactive<any>({
  project_id: props.initialValues?.project_id || undefined,
  status: props.initialValues?.status || [],
  severity: props.initialValues?.severity || [],
  developer_id: Array.isArray(props.initialValues?.developer_id) ? props.initialValues.developer_id : (props.initialValues?.developer_id ? [props.initialValues.developer_id] : []),
  tester_id: Array.isArray(props.initialValues?.tester_id) ? props.initialValues.tester_id : (props.initialValues?.tester_id ? [props.initialValues.tester_id] : []),
  assignee_id: Array.isArray(props.initialValues?.assignee_id) ? props.initialValues.assignee_id : (props.initialValues?.assignee_id ? [props.initialValues.assignee_id] : []),
  affected_version_id: Array.isArray(props.initialValues?.affected_version_id) ? props.initialValues.affected_version_id : (props.initialValues?.affected_version_id ? [props.initialValues.affected_version_id] : []),
  fix_version_id: Array.isArray(props.initialValues?.fix_version_id) ? props.initialValues.fix_version_id : (props.initialValues?.fix_version_id ? [props.initialValues.fix_version_id] : []),
  keyword: props.initialValues?.keyword || undefined,
  defect_num: props.initialValues?.defect_num || undefined,
  module_id: Array.isArray(props.initialValues?.module_id) ? props.initialValues.module_id : (props.initialValues?.module_id ? [props.initialValues.module_id] : []),
})

// 可筛选的自定义字段
const filterableCustomFields = computed(() => {
  return props.customFieldConfigs?.filter(cf => cf.is_filterable) || []
})

// 根据职能组过滤用户并排除 admin 账号
const devUsers = computed(() => props.users?.filter(u => u.username !== 'admin' && u.groups?.some((g: any) => g.group_code === 'DEV')) || [])
const qaUsers = computed(() => props.users?.filter(u => u.username !== 'admin' && u.groups?.some((g: any) => g.group_code === 'QA')) || [])

// 责任人：排除 admin 账号，且必须属于任一职能组（PM、DEV、QA、BA）
const assigneeUsers = computed(() => {
  return props.users?.filter(u => {
    if (u.username === 'admin') return false
    return u.groups?.some((g: any) => ['PM', 'DEV', 'QA', 'BA'].includes(g.group_code))
  }) || []
})

// 过滤版本选项：仅展示 进行中(in_progress) 和 已发布(published) 的版本，同时保留当前已选中的版本
const filteredVersions = computed(() => {
  return props.versions?.filter(v => {
    const isSelected = filters.affected_version_id?.includes(v.id) || filters.fix_version_id?.includes(v.id)
    return isSelected || v.status === 'in_progress' || v.status === 'published'
  }) || []
})

// 模块树形数据转换
const treeModules = computed(() => {
  const mapNode = (node: any, parentName?: string): any => {
    const displayName = parentName ? `${parentName}-${node.name}` : node.name
    return {
      title: node.name,
      value: node.id,
      key: node.id,
      displayName: displayName,
      children: node.children?.map((c: any) => mapNode(c, node.name)) || []
    }
  }
  const nodes = props.modules?.map(n => mapNode(n)) || []
  nodes.unshift({
    title: '[空数据]',
    value: '00000000-0000-0000-0000-000000000000',
    key: '00000000-0000-0000-0000-000000000000',
    displayName: '[空数据]',
    children: []
  })
  return nodes
})

// 处理日期范围的本地状态
const dateRangeMap = ref<Record<string, [string, string] | null>>({})

// 初始化自定义字段的响应式 key
watch(() => props.customFieldConfigs, (configs) => {
  if (configs) {
    configs.forEach(cf => {
      if (cf.is_filterable) {
        const key = `cf_${cf.field_key}`
        if (!(key in filters)) {
          filters[key] = props.initialValues?.[key] || undefined
        }
        // 如果是日期，初始化范围
        if (cf.field_type === 'date') {
          const start = props.initialValues?.[`${key}_start`]
          const end = props.initialValues?.[`${key}_end`]
          if (start && end) {
            dateRangeMap.value[cf.field_key] = [start, end]
          } else {
            dateRangeMap.value[cf.field_key] = null
          }
        }
      }
    })
  }
}, { immediate: true })

// 同步初始值（用于重置或外部变更）
watch(() => props.initialValues, (val) => {
  if (val) {
    // 强制转换为数组，处理单选到多选的缓存迁移
    const arrayKeys = ['status', 'severity', 'developer_id', 'tester_id', 'assignee_id', 'affected_version_id', 'fix_version_id', 'module_id']
    Object.keys(val).forEach(key => {
      if (arrayKeys.includes(key)) {
        filters[key] = Array.isArray(val[key]) ? val[key] : (val[key] ? [val[key]] : [])
      } else if (!key.startsWith('cf_')) {
        filters[key] = val[key]
      }
    })
    
    // 重新同步/重置自定义字段
    filterableCustomFields.value.forEach(cf => {
      const key = `cf_${cf.field_key}`
      if (key in val) {
        filters[key] = val[key]
      } else {
        filters[key] = undefined
      }
      
      if (cf.field_type === 'date') {
        const startKey = `${key}_start`
        const endKey = `${key}_end`
        if (startKey in val && endKey in val) {
          const start = val[startKey]
          const end = val[endKey]
          if (start && end) {
            dateRangeMap.value[cf.field_key] = [start, end]
          } else {
            dateRangeMap.value[cf.field_key] = null
          }
        } else {
          dateRangeMap.value[cf.field_key] = null
        }
      }
    })
  }
}, { deep: true })

function onDateRangeChange(fieldKey: string) {
  const range = dateRangeMap.value[fieldKey]
  const keyBase = `cf_${fieldKey}`
  if (range && range.length === 2) {
    filters[`${keyBase}_start`] = range[0]
    filters[`${keyBase}_end`] = range[1]
    filters[keyBase] = undefined // 如果选了日期范围，清除“为空”标记
  } else {
    filters[`${keyBase}_start`] = undefined
    filters[`${keyBase}_end`] = undefined
  }
  handleSearch()
}

function onCFEmptyChange(fieldKey: string, checked: boolean) {
  const key = `cf_${fieldKey}`
  if (checked) {
    filters[key] = '__empty__'
  } else {
    filters[key] = undefined
  }
  handleSearch()
}

function onDateEmptyChange(fieldKey: string, checked: boolean) {
  const key = `cf_${fieldKey}`
  if (checked) {
    filters[key] = '__empty__'
    dateRangeMap.value[fieldKey] = null
    filters[`${key}_start`] = undefined
    filters[`${key}_end`] = undefined
  } else {
    filters[key] = undefined
  }
  handleSearch()
}

function handleSearch() {
  emit('search', { ...filters })
}


function onKeywordChange() {
  if (!filters.keyword) {
    handleSearch()
  }
}

function filterUser(input: string, option: any) {
  const text = String(option.label || option.children?.[0] || option.children || '').toLowerCase()
  return text.includes(input.toLowerCase())
}

function filterVersion(input: string, option: any) {
  const text = String(option.label || option.children?.[0] || option.children || '').toLowerCase()
  return text.includes(input.toLowerCase())
}
</script>

<style scoped>
.defect-filter-card {
  background: rgba(255, 255, 255, 0.015);
  padding: 12px 16px;
  border-radius: 4px;
  border: 1px dashed rgba(255, 255, 255, 0.1);
  margin-bottom: 12px;
}

.filter-form {
  display: flex;
  flex-direction: column;
}

.filter-row {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  align-items: center;
}

:deep(.ant-form-item) {
  margin-right: 0 !important;
  margin-bottom: 8px !important;
}

:deep(.ant-form-item-label > label) {
  color: rgba(255, 255, 255, 0.5) !important;
  font-size: 13px;
}

.filter-actions {
  margin-left: auto !important;
}

@media (max-width: 1200px) {
  .filter-actions {
    margin-left: 0 !important;
    width: 100%;
    justify-content: flex-end;
    display: flex;
    margin-top: 8px;
  }
}
</style>
