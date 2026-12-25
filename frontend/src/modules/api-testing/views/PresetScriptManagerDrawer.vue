<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { message, Modal } from 'ant-design-vue'
import {
  PlusOutlined,
  SaveOutlined,
  DeleteOutlined,
  CopyOutlined,
  SendOutlined,
  CodeOutlined,
  FolderOutlined,
  UserOutlined,
  TeamOutlined,
  LockOutlined,
} from '@ant-design/icons-vue'
import { presetScriptApi, type ApiPresetScript } from '@/modules/api-testing/api/apiTestApi'
import { useUserStore } from '@/stores/user'

const props = defineProps<{
  open: boolean
  space: 'baseline' | 'dev' | 'test'
}>()

const emit = defineEmits<{
  (e: 'update:open', val: boolean): void
  (e: 'changed'): void
}>()

const userStore = useUserStore()
const isAdmin = computed(() => userStore.role === 'admin' || !!userStore.userInfo?.is_superuser)
const isTest = computed(() => userStore.role === 'test')
const canWriteTest = computed(() => isAdmin.value || isTest.value || !!userStore.hasPermission('api:asset:test:edit'))
const currentSpace = computed<'dev' | 'test'>(() => (props.space === 'test' ? 'test' : 'dev'))
const canCreateInCurrentSpace = computed(() =>
  currentSpace.value === 'dev' ? true : canWriteTest.value
)

const loading = ref(false)
const saving = ref(false)
const scripts = ref<ApiPresetScript[]>([])
const filterType = ref<'all' | 'pre' | 'post'>('all')
const searchKeyword = ref('')
const selectedId = ref<string>('')
const isCreating = ref(false)
const showOthersGroup = ref(false)
const expandedOwners = ref<string[]>([])

const form = ref({
  name: '',
  script_type: 'pre' as 'pre' | 'post',
  language: 'python',
  description: '',
  content: '',
})

const LANGUAGE_OPTIONS = [
  { label: 'Python', value: 'python' },
  { label: 'JavaScript (预留)', value: 'javascript', disabled: true },
  { label: 'Java (预留)', value: 'java', disabled: true },
]

const filteredScripts = computed(() => {
  const kw = searchKeyword.value.trim().toLowerCase()
  return scripts.value.filter((s) => {
    if (filterType.value !== 'all' && s.script_type !== filterType.value) return false
    if (kw) {
      const hay = `${s.name} ${s.description || ''} ${s.owner_name || ''}`.toLowerCase()
      if (!hay.includes(kw)) return false
    }
    return true
  })
})

function isMineScript(s: ApiPresetScript): boolean {
  if (s.space !== 'dev') return false
  if (s.is_mine) return true
  const uid = userStore.userInfo?.id
  if (uid && s.owner_id) return s.owner_id === uid
  const uname = userStore.userInfo?.username
  if (uname && s.owner_name) return s.owner_name === uname
  return false
}

const myDevScripts = computed(() =>
  currentSpace.value === 'dev' ? filteredScripts.value.filter(isMineScript) : []
)

const testPublicScripts = computed(() =>
  filteredScripts.value.filter(s => s.space === 'test')
)

const othersDevScriptsByOwner = computed(() => {
  if (currentSpace.value !== 'dev') return []
  const others = filteredScripts.value.filter(s => s.space === 'dev' && !isMineScript(s))
  const map = new Map<string, { owner_id: string; owner_name: string; items: ApiPresetScript[] }>()
  for (const item of others) {
    const oId = item.owner_id || 'unknown'
    const oName = item.owner_name || '其他用户'
    if (!map.has(oId)) map.set(oId, { owner_id: oId, owner_name: oName, items: [] })
    map.get(oId)!.items.push(item)
  }
  return Array.from(map.values())
})

const selectedScript = computed(() => scripts.value.find(s => s.id === selectedId.value) || null)
// 在开发空间中，测试空间公共脚本和他人开发脚本均严格只读，仅允许编辑属于当前空间的自有/可写脚本
const canEditSelectedScript = computed(
  () => !!selectedScript.value?.can_edit && selectedScript.value?.space === currentSpace.value
)
const canEditForm = computed(() => isCreating.value || canEditSelectedScript.value)

const savedSnapshot = ref('')
function formSnapshot() {
  return JSON.stringify({
    name: form.value.name,
    script_type: form.value.script_type,
    language: form.value.language,
    description: form.value.description,
    content: form.value.content,
  })
}
const isDirty = computed(() => {
  if (!canEditForm.value) return false
  if (!isCreating.value && !selectedScript.value) return false
  return formSnapshot() !== savedSnapshot.value
})

function confirmDiscardIfDirty(onProceed: () => void) {
  if (!isDirty.value) {
    onProceed()
    return
  }
  Modal.confirm({
    title: '当前脚本有未保存的修改',
    content: '继续操作将丢失未保存的内容，确定放弃修改吗？',
    okText: '放弃修改',
    okType: 'danger',
    cancelText: '继续编辑',
    zIndex: 1300,
    onOk: onProceed,
  })
}

function applySelectScript(s: ApiPresetScript) {
  isCreating.value = false
  selectedId.value = s.id
  form.value = {
    name: s.name,
    script_type: s.script_type,
    language: s.language || 'python',
    description: s.description || '',
    content: s.content,
  }
  savedSnapshot.value = formSnapshot()
}

function selectScript(s: ApiPresetScript) {
  if (!isCreating.value && selectedId.value === s.id) return
  confirmDiscardIfDirty(() => applySelectScript(s))
}

function applyStartCreate() {
  isCreating.value = true
  selectedId.value = ''
  form.value = {
    name: '',
    script_type: filterType.value === 'post' ? 'post' : 'pre',
    language: 'python',
    description: '',
    content: '',
  }
  savedSnapshot.value = formSnapshot()
}

function startCreate() {
  confirmDiscardIfDirty(applyStartCreate)
}

async function fetchScripts() {
  if (props.space === 'baseline') return
  loading.value = true
  try {
    const res = await presetScriptApi.list({ space: currentSpace.value, for_inject: false })
    scripts.value = Array.isArray(res) ? res : []
    if (isCreating.value) return
    if (selectedId.value && scripts.value.some(s => s.id === selectedId.value)) {
      const hit = scripts.value.find(s => s.id === selectedId.value)!
      applySelectScript(hit)
    } else {
      const first =
        currentSpace.value === 'test'
          ? testPublicScripts.value[0]
          : myDevScripts.value[0] || testPublicScripts.value[0]
      if (first) applySelectScript(first)
      else {
        selectedId.value = ''
        if (canCreateInCurrentSpace.value) applyStartCreate()
      }
    }
  } catch (e: any) {
    message.error('加载预设脚本失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    loading.value = false
  }
}

async function handleSave() {
  if (!form.value.name.trim()) {
    message.warning('请输入脚本名称')
    return
  }
  if (!form.value.content.trim()) {
    message.warning('请输入 Python 脚本内容')
    return
  }
  saving.value = true
  try {
    if (isCreating.value) {
      const created = await presetScriptApi.create({
        name: form.value.name.trim(),
        script_type: form.value.script_type,
        language: form.value.language || 'python',
        description: form.value.description.trim() || undefined,
        content: form.value.content,
        space: currentSpace.value,
      })
      message.success(`已新增${currentSpace.value === 'test' ? '测试空间公共' : '个人开发'}预设脚本`)
      isCreating.value = false
      selectedId.value = created.id
      await fetchScripts()
      emit('changed')
    } else if (selectedScript.value) {
      await presetScriptApi.update(selectedScript.value.id, {
        name: form.value.name.trim(),
        script_type: form.value.script_type,
        language: form.value.language || 'python',
        description: form.value.description.trim(),
        content: form.value.content,
      })
      message.success('预设脚本已保存')
      await fetchScripts()
      emit('changed')
    }
  } catch (e: any) {
    message.error('保存失败: ' + (e.response?.data?.detail || e.message))
  } finally {
    saving.value = false
  }
}

function handleDelete(s: ApiPresetScript) {
  Modal.confirm({
    title: `确定删除预设脚本「${s.name}」吗？`,
    content: '已注入到接口资产中的脚本副本不会受影响。',
    okText: '删除',
    okType: 'danger',
    cancelText: '取消',
    onOk: async () => {
      try {
        await presetScriptApi.delete(s.id)
        message.success('已删除')
        if (selectedId.value === s.id) selectedId.value = ''
        await fetchScripts()
        emit('changed')
      } catch (e: any) {
        message.error('删除失败: ' + (e.response?.data?.detail || e.message))
      }
    },
  })
}

async function handleCopyTo(s: ApiPresetScript, targetSpace: 'dev' | 'test') {
  try {
    const label = targetSpace === 'test' ? '测试公共空间' : '我的开发空间'
    const copied = await presetScriptApi.copy(s.id, {
      target_space: targetSpace,
      name: targetSpace === s.space ? `${s.name} (副本)` : s.name,
    })
    message.success(`已复制到${label}`)
    if (targetSpace === currentSpace.value) {
      isCreating.value = false
      selectedId.value = copied.id
    }
    await fetchScripts()
    emit('changed')
  } catch (e: any) {
    message.error('复制失败: ' + (e.response?.data?.detail || e.message))
  }
}

watch(
  () => [props.open, props.space] as const,
  ([open]) => {
    if (open) {
      isCreating.value = false
      selectedId.value = ''
      fetchScripts()
    }
  },
)
</script>

<template>
  <a-drawer
    :open="open"
    :width="'min(920px, 95vw)'"
    :z-index="1200"
    :destroy-on-close="false"
    @close="emit('update:open', false)"
  >
    <template #title>
      <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap">
        <CodeOutlined style="color: #1677ff" />
        <span>预设脚本管理</span>
        <a-tag :color="currentSpace === 'test' ? 'purple' : 'orange'">
          {{ currentSpace === 'test' ? '测试空间 · 团队公共' : '开发空间 · 个人隔离' }}
        </a-tag>
      </div>
    </template>

    <a-spin :spinning="loading">
      <div class="preset-drawer-layout">
        <!-- 左侧脚本列表 -->
        <div class="preset-list-pane">
          <div class="preset-list-filters">
            <div style="display: flex; gap: 6px; align-items: center">
              <a-input-search
                v-model:value="searchKeyword"
                placeholder="搜索脚本名称/说明"
                size="small"
                allow-clear
                style="flex: 1"
              />
              <a-button
                v-if="canCreateInCurrentSpace"
                size="small"
                type="primary"
                @click="startCreate"
              >
                <PlusOutlined /> 新建
              </a-button>
            </div>
            <a-segmented
              v-model:value="filterType"
              size="small"
              block
              :options="[
                { label: '全部', value: 'all' },
                { label: '前置', value: 'pre' },
                { label: '后置', value: 'post' },
              ]"
            />
          </div>

          <div class="preset-list-scroll">
            <!-- 测试空间：仅展示测试公共脚本 -->
            <template v-if="currentSpace === 'test'">
              <div class="group-title">
                <TeamOutlined /> 测试空间公共脚本 ({{ testPublicScripts.length }})
              </div>
              <div v-if="testPublicScripts.length === 0" class="empty-hint">暂无预设脚本，点击左侧「新建」按钮创建</div>
              <div
                v-for="s in testPublicScripts"
                :key="s.id"
                class="script-item"
                :class="{ active: !isCreating && selectedId === s.id }"
                @click="selectScript(s)"
              >
                <div class="script-item-main">
                  <span class="script-name">{{ s.name }}</span>
                  <a-tag :color="s.script_type === 'pre' ? 'blue' : 'cyan'" size="small">
                    {{ s.script_type === 'pre' ? '前置' : '后置' }}
                  </a-tag>
                </div>
                <div v-if="s.description" class="script-desc">{{ s.description }}</div>
              </div>
            </template>

            <!-- 开发空间：我的脚本 + 测试空间公共脚本（只读）+ 默认折叠的他人脚本（只读） -->
            <template v-else>
              <div class="group-title">
                <UserOutlined /> 我的开发脚本 ({{ myDevScripts.length }})
              </div>
              <div v-if="myDevScripts.length === 0" class="empty-hint">暂无个人脚本，可新建或从下方测试公共脚本复制</div>
              <div
                v-for="s in myDevScripts"
                :key="s.id"
                class="script-item"
                :class="{ active: !isCreating && selectedId === s.id }"
                @click="selectScript(s)"
              >
                <div class="script-item-main">
                  <span class="script-name">{{ s.name }}</span>
                  <a-tag :color="s.script_type === 'pre' ? 'blue' : 'cyan'" size="small">
                    {{ s.script_type === 'pre' ? '前置' : '后置' }}
                  </a-tag>
                </div>
                <div v-if="s.description" class="script-desc">{{ s.description }}</div>
              </div>

              <div class="group-title" style="margin-top: 14px">
                <TeamOutlined /> 测试空间公共脚本 (只读 · {{ testPublicScripts.length }})
              </div>
              <div v-if="testPublicScripts.length === 0" class="empty-hint">测试空间暂无公共脚本</div>
              <div
                v-for="s in testPublicScripts"
                :key="s.id"
                class="script-item is-readonly"
                :class="{ active: !isCreating && selectedId === s.id }"
                @click="selectScript(s)"
              >
                <div class="script-item-main">
                  <span class="script-name">{{ s.name }}</span>
                  <a-tag :color="s.script_type === 'pre' ? 'blue' : 'cyan'" size="small">
                    {{ s.script_type === 'pre' ? '前置' : '后置' }}
                  </a-tag>
                </div>
                <div v-if="s.description" class="script-desc">{{ s.description }}</div>
              </div>

              <!-- 方案 B：他人脚本默认整体折叠（注入下拉框不可见，仅管理抽屉供协作参考/复制到测试） -->
              <div v-if="othersDevScriptsByOwner.length > 0" style="margin-top: 14px">
                <div
                  class="group-title clickable"
                  @click="showOthersGroup = !showOthersGroup"
                >
                  <span><FolderOutlined /> 他人开发脚本 (只读 · {{ othersDevScriptsByOwner.length }} 人)</span>
                  <span style="font-size: 11px">{{ showOthersGroup ? '收起 ▾' : '展开 ▸' }}</span>
                </div>
                <a-collapse v-show="showOthersGroup" v-model:activeKey="expandedOwners" ghost size="small">
                  <a-collapse-panel
                    v-for="grp in othersDevScriptsByOwner"
                    :key="grp.owner_id"
                    :header="`${grp.owner_name} (${grp.items.length})`"
                  >
                    <div
                      v-for="s in grp.items"
                      :key="s.id"
                      class="script-item is-readonly"
                      :class="{ active: !isCreating && selectedId === s.id }"
                      @click="selectScript(s)"
                    >
                      <div class="script-item-main">
                        <span class="script-name">{{ s.name }}</span>
                        <a-tag :color="s.script_type === 'pre' ? 'blue' : 'cyan'" size="small">
                          {{ s.script_type === 'pre' ? '前置' : '后置' }}
                        </a-tag>
                      </div>
                    </div>
                  </a-collapse-panel>
                </a-collapse>
              </div>
            </template>
          </div>
        </div>

        <!-- 右侧编辑/详情区 -->
        <div class="preset-editor-pane">
          <div v-if="!isCreating && !selectedScript" class="empty-editor">
            <CodeOutlined style="font-size: 32px; color: #bfbfbf" />
            <p>请选择左侧预设脚本，或点击左侧「新建」按钮</p>
          </div>

          <template v-else>
            <div class="editor-header">
              <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap">
                <strong>{{ isCreating ? '新建预设脚本' : selectedScript?.name }}</strong>
                <a-tag v-if="isDirty" color="orange">未保存</a-tag>
                <a-tag v-if="!isCreating && !canEditSelectedScript" color="default">
                  <LockOutlined /> 只读
                </a-tag>
                <a-tag v-if="!isCreating && selectedScript?.space === 'dev' && selectedScript?.owner_name" color="default">
                  归属: {{ selectedScript.owner_name }}
                </a-tag>
              </div>

              <a-space wrap size="small">
                <a-button
                  v-if="!isCreating && selectedScript && !(selectedScript.space === 'dev' && isMineScript(selectedScript))"
                  size="small"
                  @click="handleCopyTo(selectedScript, 'dev')"
                >
                  <CopyOutlined /> 复制到我的脚本
                </a-button>
                <a-button
                  v-if="!isCreating && selectedScript && selectedScript.space !== 'test' && canWriteTest"
                  size="small"
                  @click="handleCopyTo(selectedScript, 'test')"
                >
                  <SendOutlined /> 复制到测试空间
                </a-button>
                <a-button
                  v-if="!isCreating && canEditSelectedScript && selectedScript"
                  size="small"
                  danger
                  @click="handleDelete(selectedScript)"
                >
                  <DeleteOutlined /> 删除
                </a-button>
                <a-button
                  v-if="canEditForm"
                  type="primary"
                  size="small"
                  :loading="saving"
                  @click="handleSave"
                >
                  <SaveOutlined /> 保存
                </a-button>
              </a-space>
            </div>

            <a-form layout="vertical" size="small" style="margin-top: 12px">
              <a-row :gutter="12">
                <a-col :xs="24" :sm="10">
                  <a-form-item label="脚本名称" required>
                    <a-input
                      v-model:value="form.name"
                      :disabled="!canEditForm"
                      placeholder="例如：通用 HMAC-SHA256 请求签名"
                    />
                  </a-form-item>
                </a-col>
                <a-col :xs="12" :sm="7">
                  <a-form-item label="执行阶段" required>
                    <a-radio-group v-model:value="form.script_type" :disabled="!canEditForm">
                      <a-radio value="pre">前置</a-radio>
                      <a-radio value="post">后置</a-radio>
                    </a-radio-group>
                  </a-form-item>
                </a-col>
                <a-col :xs="12" :sm="7">
                  <a-form-item label="脚本语言" required>
                    <a-select
                      v-model:value="form.language"
                      :disabled="!canEditForm"
                      :options="LANGUAGE_OPTIONS"
                    />
                  </a-form-item>
                </a-col>
              </a-row>

              <a-form-item label="用途说明">
                <a-input
                  v-model:value="form.description"
                  :disabled="!canEditForm"
                  placeholder="简要说明适用场景及依赖的环境变量（如 app_secret）"
                />
              </a-form-item>

              <a-form-item label="脚本内容" required>
                <a-textarea
                  v-model:value="form.content"
                  :disabled="!canEditForm"
                  :rows="16"
                  placeholder="# 例如：生成时间戳与签名&#10;import time, hashlib&#10;ts = str(int(time.time()))&#10;variables['timestamp'] = ts"
                  style="font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; font-size: 12px"
                />
              </a-form-item>
            </a-form>
          </template>
        </div>
      </div>
    </a-spin>
  </a-drawer>
</template>

<style scoped>
.preset-drawer-layout {
  display: flex;
  gap: 16px;
  min-height: 540px;
}

.preset-list-pane {
  width: 280px;
  flex-shrink: 0;
  border-right: 1px solid #f0f0f0;
  padding-right: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.preset-list-filters {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.preset-list-scroll {
  flex: 1;
  overflow-y: auto;
  max-height: calc(100vh - 220px);
}

.group-title {
  font-size: 12px;
  font-weight: 600;
  color: #595959;
  margin-bottom: 6px;
  display: flex;
  align-items: center;
  gap: 6px;
}

.group-title.clickable {
  cursor: pointer;
  justify-content: space-between;
  user-select: none;
  color: #8c8c8c;
}

.empty-hint {
  font-size: 12px;
  color: #bfbfbf;
  padding: 6px 8px;
}

.script-item {
  padding: 8px 10px;
  border-radius: 6px;
  border: 1px solid transparent;
  cursor: pointer;
  margin-bottom: 6px;
  transition: all 0.15s;
}

.script-item:hover {
  background: rgba(22, 119, 255, 0.06);
}

.script-item.active {
  background: rgba(22, 119, 255, 0.12);
  border-color: #1677ff;
}

.script-item-main {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.script-name {
  font-size: 13px;
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.script-desc {
  font-size: 11px;
  color: #8c8c8c;
  margin-top: 2px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.preset-editor-pane {
  flex: 1;
  min-width: 0;
}

.editor-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  padding-bottom: 10px;
  border-bottom: 1px solid #f0f0f0;
}

.empty-editor {
  height: 100%;
  min-height: 360px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  color: #8c8c8c;
  gap: 8px;
}

@media (max-width: 768px) {
  .preset-drawer-layout {
    flex-direction: column;
  }
  .preset-list-pane {
    width: 100%;
    border-right: none;
    border-bottom: 1px solid #f0f0f0;
    padding-right: 0;
    padding-bottom: 12px;
  }
  .preset-list-scroll {
    max-height: 220px;
  }
}
</style>
