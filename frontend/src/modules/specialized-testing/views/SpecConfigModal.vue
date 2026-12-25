<template>
  <a-modal
    v-model:open="visible"
    title="专项测试 - 接口数据配置 (JSON)"
    width="960px"
    :confirm-loading="saving"
    @ok="handleSave"
    @cancel="handleClose"
  >
    <div style="margin-bottom: 16px; display: flex; align-items: center; justify-content: space-between; gap: 16px;">
      <div style="display: flex; align-items: center; gap: 12px; flex: 1;">
        <span style="font-weight: 500; white-space: nowrap;">选择接口文件:</span>
        <a-select
          v-model:value="selectedFilename"
          style="width: 420px;"
          :options="specOptions"
          :loading="loadingList"
          @change="loadSpecContent"
        />
      </div>
      <div style="display: flex; align-items: center; gap: 8px;">
        <a-button @click="handleFormatJson" size="small">
          <template #icon><CodeOutlined /></template>
          格式化 JSON
        </a-button>
        <a-button @click="loadSpecContent" size="small">
          <template #icon><ReloadOutlined /></template>
          重置/刷新
        </a-button>
      </div>
    </div>

    <a-spin :spinning="loadingContent">
      <div style="border: 1px solid #303030; border-radius: 6px; overflow: hidden;">
        <MonacoEditor
          v-model="jsonContent"
          language="json"
          theme="vs-dark"
          :height="520"
        />
      </div>
    </a-spin>

    <template #footer>
      <div style="display: flex; align-items: center; justify-content: space-between;">
        <span style="color: #8c8c8c; font-size: 12px;">
          最后更新时间: {{ currentUpdatedAt ? formatDate(currentUpdatedAt) : '-' }}
        </span>
        <div>
          <a-button @click="handleClose">取消</a-button>
          <a-button type="primary" :loading="saving" @click="handleSave">保存修改</a-button>
        </div>
      </div>
    </template>
  </a-modal>
</template>

<script setup lang="ts">
import { ref, watch, computed } from 'vue'
import { message } from 'ant-design-vue'
import { CodeOutlined, ReloadOutlined } from '@ant-design/icons-vue'
import MonacoEditor from '@/components/common/MonacoEditor.vue'
import { specializedTestApi } from '@/modules/specialized-testing/api/specializedTestApi'

const props = defineProps<{
  open: boolean
}>()

const emit = defineEmits<{
  'update:open': [value: boolean]
}>()

const visible = computed({
  get: () => props.open,
  set: (val) => emit('update:open', val)
})

const specList = ref<Array<{ filename: string; name: string; stem: string; updated_at: string }>>([])
const selectedFilename = ref<string>('')
const jsonContent = ref<string>('')
const loadingList = ref(false)
const loadingContent = ref(false)
const saving = ref(false)

const specOptions = computed(() =>
  specList.value.map(s => ({
    value: s.filename,
    label: `${s.name} (${s.filename})`
  }))
)

const currentUpdatedAt = computed(() => {
  const item = specList.value.find(s => s.filename === selectedFilename.value)
  return item ? item.updated_at : ''
})

function formatDate(isoStr: string) {
  if (!isoStr) return '-'
  try {
    const d = new Date(isoStr)
    return d.toLocaleString('zh-CN', { hour12: false })
  } catch {
    return isoStr
  }
}

watch(visible, (val) => {
  if (val) {
    loadSpecs()
  }
})

async function loadSpecs() {
  loadingList.value = true
  try {
    const list = await specializedTestApi.listSpecs()
    specList.value = list
    if (list.length > 0 && !selectedFilename.value) {
      selectedFilename.value = list[0].filename
    }
    if (selectedFilename.value) {
      await loadSpecContent()
    }
  } catch (err: any) {
    message.error(err?.message || '加载接口配置列表失败')
  } finally {
    loadingList.value = false
  }
}

async function loadSpecContent() {
  if (!selectedFilename.value) return
  loadingContent.value = true
  try {
    const res = await specializedTestApi.getSpecContent(selectedFilename.value)
    try {
      const parsed = JSON.parse(res.content)
      jsonContent.value = JSON.stringify(parsed, null, 2)
    } catch {
      jsonContent.value = res.content
    }
  } catch (err: any) {
    message.error(err?.message || '读取接口配置文件内容失败')
  } finally {
    loadingContent.value = false
  }
}

function handleFormatJson() {
  try {
    const parsed = JSON.parse(jsonContent.value)
    jsonContent.value = JSON.stringify(parsed, null, 2)
    message.success('JSON 格式化成功')
  } catch (err: any) {
    message.error(`JSON 语法错误: ${err.message}`)
  }
}

async function handleSave() {
  if (!selectedFilename.value) return
  try {
    JSON.parse(jsonContent.value)
  } catch (err: any) {
    message.error(`JSON 语法解析失败: ${err.message}`)
    return
  }

  saving.value = true
  try {
    await specializedTestApi.updateSpecContent(selectedFilename.value, jsonContent.value)
    message.success('接口 JSON 配置文件保存成功！')
    await loadSpecs()
  } catch (err: any) {
    message.error(err?.message || '保存接口配置文件失败')
  } finally {
    saving.value = false
  }
}

function handleClose() {
  visible.value = false
}
</script>
