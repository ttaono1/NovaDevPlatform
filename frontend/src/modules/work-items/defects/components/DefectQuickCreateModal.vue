<template>
  <a-modal
    :open="open"
    title="⚡ 极速提单（快捷键 C）"
    width="620px"
    :mask-closable="false"
    :footer="null"
    destroy-on-close
    @cancel="handleClose"
  >
    <div class="quick-create-wrap" @paste="handlePasteImage">
      <a-form layout="vertical" class="quick-form">
        <!-- 第一行：自动记忆上次的项目 / 严重程度 / 模块 -->
        <div class="meta-row-3">
          <a-form-item label="所属项目" required class="compact-item">
            <a-select
              v-model:value="form.project_id"
              placeholder="选择项目"
              show-search
              option-filter-prop="label"
              size="middle"
              @change="onProjectChange"
            >
              <a-select-option v-for="p in projects" :key="p.id" :value="p.id" :label="p.name">
                {{ p.name }}
              </a-select-option>
            </a-select>
          </a-form-item>

          <a-form-item label="严重程度" class="compact-item">
            <a-select v-model:value="form.severity" size="middle">
              <a-select-option v-for="s in severities" :key="s.id" :value="s.name">
                <a-tag :color="s.color" style="margin: 0">{{ s.name }}</a-tag>
              </a-select-option>
            </a-select>
          </a-form-item>

          <a-form-item label="功能模块" class="compact-item">
            <a-tree-select
              v-model:value="form.module_id"
              allow-clear
              show-search
              tree-node-filter-prop="name"
              :tree-data="modules"
              :field-names="{ label: 'name', value: 'id', children: 'children' }"
              placeholder="可选模块"
              size="middle"
            />
          </a-form-item>
        </div>

        <!-- 标题 -->
        <a-form-item label="缺陷标题" required class="compact-item">
          <a-input
            ref="titleInputRef"
            v-model:value="form.title"
            placeholder="一句话描述问题现象（支持 Cmd/Ctrl+Enter 直接提交）"
            size="large"
            @keydown.ctrl.enter.prevent="handleSubmit"
            @keydown.meta.enter.prevent="handleSubmit"
          />
        </a-form-item>

        <!-- 描述 + Ctrl+V 贴图直传 -->
        <a-form-item class="compact-item">
          <template #label>
            <div class="desc-label-row">
              <span>描述 / 复现步骤</span>
              <span class="paste-tip">直接 Ctrl+V 粘贴截图自动上传为附件并插入</span>
            </div>
          </template>
          <a-textarea
            v-model:value="form.description"
            :auto-size="{ minRows: 4, maxRows: 10 }"
            placeholder="输入复现步骤、报错日志，或直接 Ctrl+V 粘贴截图..."
            @keydown.ctrl.enter.prevent="handleSubmit"
            @keydown.meta.enter.prevent="handleSubmit"
          />
        </a-form-item>

        <!-- 已粘贴/上传的缩略图预览条 -->
        <div v-if="form.attachments.length > 0 || uploadingCount > 0" class="quick-att-strip">
          <div v-for="(url, idx) in form.attachments" :key="url + idx" class="quick-att-chip">
            <img v-if="isImageUrl(url)" :src="url" class="quick-att-thumb" />
            <PaperClipOutlined v-else />
            <span class="quick-att-name">{{ url.split('/').pop() }}</span>
            <CloseOutlined class="quick-att-del" @click="removeAttachment(idx)" />
          </div>
          <span v-if="uploadingCount > 0" class="uploading-badge">
            <LoadingOutlined /> 正在上传 {{ uploadingCount }} 张截图...
          </span>
        </div>

        <!-- 折叠「更多属性」 -->
        <div class="more-toggle-bar" @click="showMore = !showMore">
          <span>{{ showMore ? '收起更多属性 ∧' : '展开更多属性（责任人 / 截止日期 / 影响版本）∨' }}</span>
        </div>

        <div v-show="showMore" class="more-fields-grid">
          <a-form-item label="责任人" class="compact-item">
            <a-select
              v-model:value="form.assignee_ids"
              mode="multiple"
              show-search
              option-filter-prop="label"
              placeholder="默认自动指派"
              allow-clear
            >
              <a-select-option v-for="u in users" :key="u.id" :value="u.id" :label="u.full_name || u.username">
                {{ u.full_name || u.username }}
              </a-select-option>
            </a-select>
          </a-form-item>

          <a-form-item label="截止日期" class="compact-item">
            <a-date-picker
              v-model:value="form.due_date"
              value-format="YYYY-MM-DD"
              placeholder="可选截止日期"
              style="width: 100%"
              allow-clear
            />
          </a-form-item>

          <a-form-item label="影响版本" class="compact-item">
            <a-select
              v-model:value="form.affected_version_id"
              allow-clear
              show-search
              option-filter-prop="label"
              placeholder="可选影响版本"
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
          </a-form-item>

          <a-form-item label="初始状态" class="compact-item">
            <a-select v-model:value="form.status">
              <a-select-option v-for="s in states" :key="s.id" :value="s.name">
                <a-badge :color="s.color" :text="s.name" />
              </a-select-option>
            </a-select>
          </a-form-item>
        </div>

        <!-- 底部操作栏（含 Jira 风格「☑ 创建后继续新建」） -->
        <div class="quick-footer">
          <a-checkbox v-model:checked="createAnother">
            创建后继续新建
          </a-checkbox>
          <a-space>
            <a-button @click="handleClose">取消</a-button>
            <a-button
              type="primary"
              :loading="submitting"
              :disabled="uploadingCount > 0"
              @click="handleSubmit"
            >
              提交缺陷 (Cmd/Ctrl+Enter)
            </a-button>
          </a-space>
        </div>
      </a-form>
    </div>
  </a-modal>
</template>

<script setup lang="ts">
import { nextTick, reactive, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import { CloseOutlined, LoadingOutlined, PaperClipOutlined } from '@ant-design/icons-vue'
import {
  defectApi,
  type Defect,
  type DefectModule,
  type DefectSeverity,
  type DefectState,
  type WorkItemLinkCreatePayload,
} from '../api/defectApi'

const LAST_MEMORY_KEY = 'novadev_quick_defect_last_v1'

export interface QuickDefectDefaultContext {
  projectId?: string
  moduleId?: string
  severity?: string
  status?: string
  title?: string
  description?: string
  attachments?: string[]
}

const props = defineProps<{
  open: boolean
  projects: any[]
  modules: DefectModule[]
  severities: DefectSeverity[]
  states: DefectState[]
  users: any[]
  defaultProjectId?: string
  defaultContext?: QuickDefectDefaultContext | null
  initialLinks?: WorkItemLinkCreatePayload[] | null
  getProjectVersions?: (projectId: string) => Promise<any[]>
}>()

const emit = defineEmits<{
  (e: 'update:open', val: boolean): void
  (e: 'created', defect: Defect): void
}>()

const titleInputRef = ref<any>(null)
const showMore = ref(false)
const createAnother = ref(false)
const submitting = ref(false)
const uploadingCount = ref(0)
const versions = ref<any[]>([])

const form = reactive({
  project_id: undefined as string | undefined,
  module_id: undefined as string | undefined,
  severity: 'P1',
  status: '新建',
  title: '',
  description: '',
  attachments: [] as string[],
  assignee_ids: [] as string[],
  affected_version_id: undefined as string | undefined,
  due_date: undefined as string | undefined,
})

function loadMemory() {
  const ctx = props.defaultContext
  try {
    const raw = localStorage.getItem(LAST_MEMORY_KEY)
    const parsed = raw ? JSON.parse(raw) : {}
    const preferredProject = ctx?.projectId || props.defaultProjectId || parsed.project_id || props.projects[0]?.id
    form.project_id = preferredProject
    form.module_id = ctx?.moduleId || parsed.module_id || undefined
    form.severity = ctx?.severity || parsed.severity || props.severities[1]?.name || props.severities[0]?.name || 'P1'
    const defaultState = props.states.find((s) => s.is_default)?.name || props.states[0]?.name || '新建'
    form.status = ctx?.status || parsed.status || defaultState
    if (ctx?.title) form.title = ctx.title
    if (ctx?.description) form.description = ctx.description
    if (ctx?.attachments?.length) form.attachments = [...ctx.attachments]
    if (form.project_id) {
      void loadVersions(form.project_id)
    }
  } catch {
    form.project_id = ctx?.projectId || props.defaultProjectId || props.projects[0]?.id
  }
}

function saveMemory() {
  try {
    localStorage.setItem(
      LAST_MEMORY_KEY,
      JSON.stringify({
        project_id: form.project_id,
        module_id: form.module_id,
        severity: form.severity,
        status: form.status,
      })
    )
  } catch {
    // ignore
  }
}

async function loadVersions(pid?: string) {
  if (!pid || !props.getProjectVersions) {
    versions.value = []
    return
  }
  try {
    versions.value = await props.getProjectVersions(pid)
  } catch {
    versions.value = []
  }
}

function onProjectChange(pid: string) {
  form.affected_version_id = undefined
  void loadVersions(pid)
}

function isImageUrl(url: string) {
  return /\.(jpg|jpeg|png|gif|webp)$/i.test(url)
}

function removeAttachment(idx: number) {
  form.attachments.splice(idx, 1)
}

async function handlePasteImage(e: ClipboardEvent) {
  const items = e.clipboardData?.items
  if (!items) return
  const files: File[] = []
  for (let i = 0; i < items.length; i++) {
    if (items[i].kind === 'file' && items[i].type.startsWith('image/')) {
      const f = items[i].getAsFile()
      if (f) files.push(f)
    }
  }
  if (!files.length) return
  e.preventDefault()
  for (const file of files) {
    uploadingCount.value += 1
    try {
      const res = await defectApi.uploadAttachment(file)
      form.attachments.push(res.url)
      form.description += `${form.description ? '\n' : ''}![image](${res.url})`
      message.success('截图已上传并插入描述')
    } catch {
      message.error('截图上传失败')
    } finally {
      uploadingCount.value = Math.max(0, uploadingCount.value - 1)
    }
  }
}

async function handleSubmit() {
  if (!form.project_id) {
    message.warning('请选择所属项目')
    return
  }
  if (!form.title.trim()) {
    message.warning('请输入缺陷标题')
    titleInputRef.value?.focus?.()
    return
  }
  submitting.value = true
  try {
    const payload: Record<string, any> = {
      project_id: form.project_id,
      module_id: form.module_id || null,
      severity: form.severity,
      status: form.status,
      title: form.title.trim(),
      description: form.description || '',
      attachments: [...form.attachments],
      assignee_ids: form.assignee_ids.length ? [...form.assignee_ids] : [],
      affected_version_id: form.affected_version_id || null,
      due_date: form.due_date ? `${form.due_date}T00:00:00+08:00` : null,
    }
    const created = await defectApi.create(payload)
    if (props.initialLinks && props.initialLinks.length > 0 && created?.id) {
      await Promise.allSettled(
        props.initialLinks.map((lnk) => defectApi.createLink(created.id, lnk))
      )
    }
    saveMemory()
    emit('created', created)
    message.success(`已创建缺陷 ${created.defect_num || ''}`)

    if (createAnother.value) {
      // 保留项目/模块/严重度/状态，清空标题与描述继续录下一条
      form.title = ''
      form.description = ''
      form.attachments = []
      nextTick(() => titleInputRef.value?.focus?.())
    } else {
      handleClose()
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || e?.message || '创建失败')
  } finally {
    submitting.value = false
  }
}

function handleClose() {
  emit('update:open', false)
}

watch(
  () => props.open,
  (val) => {
    if (val) {
      form.title = ''
      form.description = ''
      form.attachments = []
      form.assignee_ids = []
      form.affected_version_id = undefined
      form.due_date = undefined
      loadMemory()
      nextTick(() => titleInputRef.value?.focus?.())
    }
  }
)
</script>

<style scoped>
.quick-create-wrap {
  padding-top: 4px;
}
.meta-row-3 {
  display: grid;
  grid-template-columns: 1.2fr 0.8fr 1fr;
  gap: 10px;
}
.compact-item {
  margin-bottom: 12px;
}
.desc-label-row {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.paste-tip {
  font-size: 11.5px;
  color: rgba(255, 255, 255, 0.45);
  font-weight: 400;
}
.quick-att-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 12px;
}
.quick-att-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 8px;
  border-radius: 6px;
  background: rgba(255, 255, 255, 0.06);
  border: 1px solid rgba(255, 255, 255, 0.12);
  font-size: 12px;
}
.quick-att-thumb {
  width: 24px;
  height: 24px;
  border-radius: 3px;
  object-fit: cover;
}
.quick-att-name {
  max-width: 140px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.quick-att-del {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.5);
  cursor: pointer;
}
.quick-att-del:hover {
  color: #ff4d4f;
}
.uploading-badge {
  font-size: 12px;
  color: #40a9ff;
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.more-toggle-bar {
  font-size: 12.5px;
  color: #40a9ff;
  cursor: pointer;
  margin-bottom: 10px;
  user-select: none;
}
.more-fields-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
  padding: 10px 12px 2px;
  border-radius: 6px;
  background: rgba(255, 255, 255, 0.03);
  border: 1px solid rgba(255, 255, 255, 0.08);
  margin-bottom: 12px;
}
.quick-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-top: 10px;
  border-top: 1px solid rgba(255, 255, 255, 0.08);
}
</style>
