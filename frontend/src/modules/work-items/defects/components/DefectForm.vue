<template>
  <a-form :model="form" layout="vertical" ref="formRef" @paste="handlePaste">
    <a-row :gutter="16">
      <a-col :span="12" v-if="initialData?.id && initialData?.defect_num">
        <a-form-item label="缺陷编号">
          <a-input :value="initialData.defect_num" readonly style="background: rgba(255,255,255,0.05); color: #1890ff; font-weight: bold;" />
        </a-form-item>
      </a-col>

      <a-col :span="12">
        <a-form-item label="所属项目" name="project_id" :rules="[{ required: true, message: '请选择项目' }]">
          <a-select v-model:value="form.project_id" placeholder="选择项目" @change="onProjectChange"
            show-search option-filter-prop="label">
            <a-select-option v-for="p in projects" :key="p.id" :value="p.id" :label="p.name">
              {{ p.name }}
            </a-select-option>
          </a-select>
        </a-form-item>
      </a-col>

      <a-col :span="24">
        <a-form-item label="缺陷标题" name="title" :rules="[{ required: true, message: '请输入标题' }]">
          <a-input v-model:value="form.title" placeholder="请简洁描述缺陷" />
        </a-form-item>
      </a-col>

      <a-col :span="12">
        <a-form-item label="严重级别" name="severity">
          <a-select v-model:value="form.severity" placeholder="选择严重程度">
            <a-select-option v-for="s in severities" :key="s.name" :value="s.name">
              <a-tag :color="s.color">{{ s.name }}</a-tag>
            </a-select-option>
          </a-select>
        </a-form-item>
      </a-col>

      <a-col :span="12">
        <a-form-item label="缺陷模块" name="module_id">
          <a-tree-select
            :key="treeModules.length"
            v-model:value="form.module_id"
            :tree-data="treeModules"
            placeholder="选择功能模块"
            allow-clear
            show-search
            tree-node-filter-prop="title"
            tree-node-label-prop="displayName"
            tree-default-expand-all
            style="width: 100%"
          />
        </a-form-item>
      </a-col>

      <a-col :span="12">
        <a-form-item label="测试人员" name="tester_ids">
          <a-select v-model:value="form.tester_ids" placeholder="关联测试人员" allow-clear show-search
            mode="multiple"
            :filter-option="filterUser">
            <a-select-option v-for="u in qaUsers" :key="u.id" :value="u.id" :label="u.full_name || u.username">
              {{ u.full_name || u.username }}
            </a-select-option>
          </a-select>
        </a-form-item>
      </a-col>

      <a-col :span="12">
        <a-form-item label="开发人员" name="developer_ids">
          <a-select v-model:value="form.developer_ids" placeholder="关联开发人员" allow-clear show-search
            mode="multiple"
            :filter-option="filterUser">
            <a-select-option v-for="u in devUsers" :key="u.id" :value="u.id" :label="u.full_name || u.username">
              {{ u.full_name || u.username }}
            </a-select-option>
          </a-select>
        </a-form-item>
      </a-col>

      <a-col :span="24">
        <a-form-item label="当前责任人" name="assignee_ids">
          <a-select v-model:value="form.assignee_ids" placeholder="手动指派责任人" allow-clear show-search
            mode="multiple"
            :filter-option="filterUser">
            <a-select-option v-for="u in assigneeUsers" :key="u.id" :value="u.id" :label="u.full_name || u.username">
              {{ u.full_name || u.username }}
            </a-select-option>
          </a-select>
          <div style="font-size: 12px; color: #999; margin-top: 4px;">注：手动指派后，若修改状态，责任人可能会被该状态对应的角色覆盖。</div>
        </a-form-item>
      </a-col>

      <a-col :span="12">
        <a-form-item label="项目经理" name="project_manager_ids">
          <a-select v-model:value="form.project_manager_ids" placeholder="项目经理" allow-clear show-search
            mode="multiple"
            :filter-option="filterUser">
            <a-select-option v-for="u in pmUsers" :key="u.id" :value="u.id" :label="u.full_name || u.username">
              {{ u.full_name || u.username }}
            </a-select-option>
          </a-select>
        </a-form-item>
      </a-col>

      <a-col :span="12">
        <a-form-item label="产品经理" name="product_manager_ids">
          <a-select v-model:value="form.product_manager_ids" placeholder="产品经理" allow-clear show-search
            mode="multiple"
            :filter-option="filterUser">
            <a-select-option v-for="u in baUsers" :key="u.id" :value="u.id" :label="u.full_name || u.username">
              {{ u.full_name || u.username }}
            </a-select-option>
          </a-select>
        </a-form-item>
      </a-col>

      <a-col :span="12">
        <a-form-item label="影响版本" name="affected_version_id">
          <a-select v-model:value="form.affected_version_id" placeholder="选择影响版本" allow-clear show-search :filter-option="filterSimple">
            <a-select-option v-for="v in affectedVersionOptions" :key="v.id" :value="v.id" :label="v.version_number">
              {{ v.version_number }}
            </a-select-option>
          </a-select>
        </a-form-item>
      </a-col>

      <a-col :span="12">
        <a-form-item label="修复版本" name="fix_version_id">
          <a-select v-model:value="form.fix_version_id" placeholder="计划修复版本" allow-clear show-search :filter-option="filterSimple">
            <a-select-option v-for="v in fixVersionOptions" :key="v.id" :value="v.id" :label="v.version_number">
              {{ v.version_number }}
            </a-select-option>
          </a-select>
        </a-form-item>
      </a-col>

      <a-col :span="24">
        <a-form-item label="缺陷描述" name="description" class="rich-text-item">
          <div class="editor-container" @click="handleEditorClick">
            <QuillEditor theme="snow" v-model:content="form.description" contentType="html" :toolbar="editorOptions.modules.toolbar" />
          </div>
        </a-form-item>
      </a-col>

      <!-- 动态展示自定义字段 -->
      <a-col :span="12" v-for="field in customFields" :key="field.field_key">
        <a-form-item :label="field.field_name" :required="field.is_required">
          <template v-if="field.field_type === 'input'">
            <a-input v-model:value="form.custom_data[field.field_key]" />
          </template>
          <template v-else-if="field.field_type === 'textarea'">
            <a-textarea v-model:value="form.custom_data[field.field_key]" />
          </template>
          <template v-else-if="field.field_type === 'select'">
            <a-select v-model:value="form.custom_data[field.field_key]" allow-clear placeholder="请选择">
              <a-select-option v-for="opt in field.options" :key="opt" :value="opt">{{ opt }}</a-select-option>
            </a-select>
          </template>
          <template v-else-if="field.field_type === 'multi_select'">
            <a-select v-model:value="form.custom_data[field.field_key]" mode="multiple" allow-clear placeholder="请多选">
              <a-select-option v-for="opt in field.options" :key="opt" :value="opt">{{ opt }}</a-select-option>
            </a-select>
          </template>
          <template v-else-if="field.field_type === 'date'">
            <a-date-picker v-model:value="form.custom_data[field.field_key]" value-format="YYYY-MM-DD" style="width: 100%" />
          </template>
        </a-form-item>
      </a-col>


      <a-col :span="24">
        <a-form-item label="问题原因" name="root_cause">
          <a-textarea v-model:value="form.root_cause" :rows="3" placeholder="根因分析" />
        </a-form-item>
      </a-col>

      <a-col :span="24">
        <a-form-item label="修复方法及测试建议" name="fix_suggestion">
          <a-textarea v-model:value="form.fix_suggestion" :rows="3" placeholder="修复方案与验证方法" />
        </a-form-item>
      </a-col>

      <a-col :span="24">
        <a-form-item label="代码提交记录" name="commit_records">
          <a-input v-model:value="form.commit_records" placeholder="如 commit-sha 或 PR 链接" />
        </a-form-item>
      </a-col>

      <a-col :span="24">
        <a-form-item label="附件 (🌟 缺陷专用目录)" name="attachments">
          <div 
            class="upload-drop-zone"
            :class="{ 'is-dragging': isDragging }"
            @dragover.prevent="handleDragOver"
            @dragenter.prevent="handleDragEnter"
            @dragleave.prevent="handleDragLeave"
            @drop.prevent="handleDrop"
          >
            <a-upload
              v-model:file-list="fileList"
              list-type="picture-card"
              :custom-request="handleUpload"
              @remove="handleRemove"
              :show-upload-list="true"
            >
              <template #itemRender="{ file }">
                <div class="custom-upload-item" :class="{ 'is-error': file.status === 'error' }">
                  <!-- 略缩图区域 -->
                  <div class="custom-thumbnail">
                    <!-- 上传进度条覆盖层 -->
                    <div v-if="file.status === 'uploading'" class="uploading-progress-overlay">
                      <div class="linear-progress-wrapper">
                        <div class="progress-percent-text">{{ file.percent || 0 }}%</div>
                        <a-progress 
                          :percent="file.percent || 0" 
                          :show-info="false"
                          size="small" 
                          status="active" 
                          :stroke-color="'#1890ff'"
                        />
                        <div class="progress-text">上传中...</div>
                      </div>
                    </div>

                    <template v-if="isValidImage(file) && file.status !== 'uploading'">
                      <img :src="getThumbUrl(file)" class="thumbnail-img" />
                    </template>
                    <template v-else-if="isValidVideo(file) && file.status !== 'uploading'">
                      <div class="file-icon-wrapper">
                        <PlaySquareOutlined style="font-size: 36px; color: #1890ff" />
                      </div>
                    </template>
                    <template v-else-if="file.status !== 'uploading'">
                      <div class="file-icon-wrapper">
                        <FileFilled style="font-size: 36px; color: #8c8c8c" />
                      </div>
                    </template>

                    <!-- 悬浮操作层 (上传中不展示) -->
                    <div v-if="file.status !== 'uploading'" class="custom-item-actions">
                      <a 
                        v-if="(isValidVideo(file) || isValidImage(file)) && file.status !== 'error'" 
                        @click="handlePreview(file)" 
                        title="预览"
                      >
                        <EyeOutlined />
                      </a>

                      <a @click="() => handleRemove(file)" title="删除">
                        <DeleteOutlined />
                      </a>
                    </div>
                  </div>
                  
                  <!-- 文件名展示区域 (始终在大卡片下方显示) -->
                  <div class="custom-filename" :title="file.name">
                    {{ file.name }}
                  </div>
                  
                  <!-- 错误标识 -->
                  <div v-if="file.status === 'error'" class="error-tag">文件丢失</div>
                </div>
              </template>
              <div v-if="fileList.length < 10" class="custom-upload-selector">
                <PlusOutlined style="font-size: 24px" />
                <div style="margin-top: 8px">上传</div>
              </div>
            </a-upload>
          </div>

          <!-- 视频预览弹窗 -->
          <a-modal
            v-model:open="videoPreviewVisible"
            title="视频预览"
            :footer="null"
            width="1200px"
            centered
            destroyOnClose
            @cancel="handleVideoCancel"
          >
            <div class="video-preview-container" style="background: #000; border-radius: 4px; overflow: hidden; display: flex; align-items: center; justify-content: center;">
               <video 
                v-if="videoUrl" 
                :src="videoUrl" 
                controls 
                autoplay 
                style="max-width: 100%; max-height: 65vh; display: block;"
              ></video>
            </div>
          </a-modal>

          <!-- 自定义图片预览弹窗：支持鼠标滚轮自由放大/缩小，且对任何分辨率图片完全解耦 -->
          <a-modal
            v-model:open="imagePreviewVisible"
            :title="null"
            :footer="null"
            :width="isFullScreen ? '100%' : '1200px'"
            :style="isFullScreen ? { top: 0, margin: 0, padding: 0, maxWidth: '100%' } : {}"
            :body-style="isFullScreen ? { padding: 0 } : {}"
            destroyOnClose
            @cancel="handleImagePreviewClose"
          >
            <div 
              class="custom-zoom-container"
              :class="{ 'is-fullscreen': isFullScreen }"
              @wheel.prevent="handleWheel"
            >
              <img 
                :src="previewImage" 
                class="zoomable-image"
                :style="{ 
                  transform: `translate(${translateX}px, ${translateY}px) scale(${zoomScale}) rotate(${rotation}deg)`,
                  cursor: isDraggingImage ? 'grabbing' : 'grab'
                }"
                @mousedown.prevent="handleMouseDown"
              />
              <!-- 悬浮控制条 -->
              <div class="zoom-controls">
                <a-space>
                  <a-button type="text" @click="zoomIn" title="放大">
                    <ZoomInOutlined />
                  </a-button>
                  <a-button type="text" @click="zoomOut" title="缩小">
                    <ZoomOutOutlined />
                  </a-button>
                  <a-button type="text" @click="rotateLeft" title="逆时针旋转">
                    <RotateLeftOutlined />
                  </a-button>
                  <a-button type="text" @click="rotateRight" title="顺时针旋转">
                    <RotateRightOutlined />
                  </a-button>
                  <span class="zoom-percent">{{ Math.round(zoomScale * 100) }}%</span>
                  <a-button type="text" @click="resetZoom" title="重置">
                    <UndoOutlined />
                  </a-button>
                  <a-button type="text" @click="toggleFullScreen" :title="isFullScreen ? '退出全屏' : '全屏'">
                    <FullscreenExitOutlined v-if="isFullScreen" style="color: rgba(255,255,255,0.85);" />
                    <FullscreenOutlined v-else style="color: rgba(255,255,255,0.85);" />
                  </a-button>
                </a-space>
              </div>
            </div>
          </a-modal>
          <div class="upload-tip" style="margin-top: 8px;">支持图片、视频、文档，单个不超过 500MB，最多 10 个文件</div>
        </a-form-item>
      </a-col>
    </a-row>

    <div style="text-align: right; margin-top: 16px">
      <a-space>
        <a-button @click="$emit('cancel')">取消</a-button>
        <a-button type="primary" :loading="submitting" @click="handleSubmit">提交</a-button>
      </a-space>
    </div>
  </a-form>
</template>

<script setup lang="ts">
import { ref, onMounted, computed, watch } from 'vue'
import { PlusOutlined, EyeOutlined, DeleteOutlined, FileFilled, PlaySquareOutlined, ZoomInOutlined, ZoomOutOutlined, RotateLeftOutlined, RotateRightOutlined, UndoOutlined, FullscreenOutlined, FullscreenExitOutlined } from '@ant-design/icons-vue'
import { QuillEditor } from '@vueup/vue-quill'
import '@vueup/vue-quill/dist/vue-quill.snow.css'
import { defectApi, defectConfigApi } from '../api/defectApi'
import { userApi, versionApi } from '@/api'
import type { Defect, DefectModule, DefectSeverity, DefectFieldConfig, DefectTemplate } from '../api/defectApi'
import type { Version } from '@/types'
import { message } from 'ant-design-vue'

const props = defineProps<{
  projects: any[]
  projectId?: string
  initialData?: Defect | null
}>()

const emit = defineEmits<{
  (e: 'submit', data: any): void
  (e: 'cancel'): void
}>()

const CACHE_KEY = 'defect_create_draft_v1'

const formRef = ref()
const submitting = ref(false)
const modules = ref<DefectModule[]>([])
const users = ref<any[]>([])
const versions = ref<Version[]>([])
const customFields = ref<DefectFieldConfig[]>([])
const templates = ref<DefectTemplate[]>([])
const severities = ref<DefectSeverity[]>([])

// 过滤影响版本和修复版本：仅显示进行中（in_progress）和已发布（published）的版本，同时在编辑模式下保留当前选中的版本以防选项空白
const affectedVersionOptions = computed(() => {
  return versions.value.filter(v => {
    return v.id === form.value.affected_version_id || v.status === 'in_progress' || v.status === 'published'
  })
})

const fixVersionOptions = computed(() => {
  return versions.value.filter(v => {
    return v.id === form.value.fix_version_id || v.status === 'in_progress' || v.status === 'published'
  })
})

// 根据职能组过滤用户并排除 admin 账号
const pmUsers = computed(() => users.value.filter(u => u.username !== 'admin' && u.groups?.some((g: any) => g.group_code === 'PM')))
const devUsers = computed(() => users.value.filter(u => u.username !== 'admin' && u.groups?.some((g: any) => g.group_code === 'DEV')))
const qaUsers = computed(() => users.value.filter(u => u.username !== 'admin' && u.groups?.some((g: any) => g.group_code === 'QA')))
const baUsers = computed(() => users.value.filter(u => u.username !== 'admin' && u.groups?.some((g: any) => g.group_code === 'BA')))

// 责任人：排除 admin 账号，且必须属于任一职能组（PM、DEV、QA、BA）
const assigneeUsers = computed(() => {
  return users.value.filter(u => {
    if (u.username === 'admin') return false
    return u.groups?.some((g: any) => ['PM', 'DEV', 'QA', 'BA'].includes(g.group_code))
  })
})

// 模块树形展示处理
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
  return modules.value.map(n => mapNode(n))
})

// Editor Configuration
const editorOptions = {
  modules: {
    toolbar: [
      ['bold', 'italic', 'underline', 'strike'],
      [{ 'list': 'ordered' }, { 'list': 'bullet' }],
      [{ 'color': [] }, { 'background': [] }],
      ['link', 'image'],
      ['clean']
    ]
  },
  placeholder: '请输入内容...',
  theme: 'snow'
}

const form = ref({
  project_id: undefined as string | undefined, // 新增关联
  title: '',
  severity: 'P1',
  description: '',
  module_id: undefined as string | undefined,
  assignee_ids: [] as string[],
  tester_ids: [] as string[],
  developer_ids: [] as string[],
  affected_version_id: undefined as string | undefined,
  fix_version_id: undefined as string | undefined,
  project_manager_ids: [] as string[],
  product_manager_ids: [] as string[],
  status: '新建',
  root_cause: '',
  commit_records: '',
  fix_suggestion: '',
  attachments: [] as string[],
  custom_data: {} as Record<string, any>,
})

const fileList = ref<any[]>([])
const videoPreviewVisible = ref(false)
const videoUrl = ref('')
const imagePreviewVisible = ref(false)
const previewImage = ref('')

function getThumbUrl(file: any) {
  const rawUrl = typeof file === 'string' ? file : (file?.url || file?.response?.url || file?.thumbUrl || '')
  if (!rawUrl) return ''
  if (rawUrl.startsWith('data:')) return rawUrl
  if (rawUrl.startsWith('http')) return rawUrl
  const cleanUrl = rawUrl.startsWith('/') ? rawUrl : `/${rawUrl}`
  // 生产环境中，/media 路径由 Nginx 反向代理到后端，使用相对路径即可
  // 开发环境中，Vite dev server 已配置代理，相对路径同样有效
  // 不再拼接 VITE_API_TARGET（可能是本地内网IP，云端无法访问）
  return cleanUrl
}


function isValidImage(file: any) {
  const name = file.name || file.url || ''
  if (name && isImage(name)) return true
  const url = getThumbUrl(file)
  if (url && isImage(url)) return true
  return file.type?.startsWith('image/')
}

function isValidVideo(file: any) {
  const name = file.name || file.url || ''
  if (name && isVideo(name)) return true
  const url = getThumbUrl(file)
  if (url && isVideo(url)) return true
  return file.type?.startsWith('video/')
}

function isImage(url: string) {
  return /\.(jpg|jpeg|png|gif|webp)$/i.test(url)
}

function isVideo(url: string) {
  return /\.(mp4|webm|ogg|mov|dt|qt)$/i.test(url)
}

function handlePreview(file: any) {
  const url = getThumbUrl(file)
  if (isValidVideo(file)) {
    videoUrl.value = url
    videoPreviewVisible.value = true
  } else if (isValidImage(file)) {
    previewImage.value = url
    imagePreviewVisible.value = true
  }
}

function handleEditorClick(e: MouseEvent) {
  const target = e.target as HTMLElement
  if (target && target.tagName === 'IMG') {
    const src = target.getAttribute('src')
    if (src) {
      previewImage.value = src
      imagePreviewVisible.value = true
    }
  }
}

const isDragging = ref(false)
let dragCounter = 0

function handleDragOver(e: DragEvent) {
  e.preventDefault()
}

function handleDragEnter(e: DragEvent) {
  e.preventDefault()
  dragCounter++
  isDragging.value = true
}

function handleDragLeave(e: DragEvent) {
  e.preventDefault()
  dragCounter--
  if (dragCounter <= 0) {
    isDragging.value = false
    dragCounter = 0
  }
}

function handleDrop(e: DragEvent) {
  e.preventDefault()
  isDragging.value = false
  dragCounter = 0

  const files = e.dataTransfer?.files
  if (!files || files.length === 0) return
  
  const currentCount = fileList.value.length
  const incomingCount = files.length
  const allowedCount = 10 - currentCount
  
  if (allowedCount <= 0) {
    message.warning('最多只能上传 10 个文件')
    return
  }
  
  if (incomingCount > allowedCount) {
    message.warning(`最多只能上传 10 个文件，已为您自动截取前 ${allowedCount} 个`)
  }
  
  const uploadCount = Math.min(incomingCount, allowedCount)
  for (let i = 0; i < uploadCount; i++) {
    uploadSingleFile(files[i])
  }
}

function handlePaste(e: ClipboardEvent) {
  // 如果粘贴发生在富文本编辑器内部，则直接放行，由富文本编辑器自身来接收并显示该图片
  const target = e.target as HTMLElement
  if (target && target.closest('.ql-editor')) {
    return
  }

  // 规避正常输入框文字输入被拦截的问题
  const activeEl = document.activeElement as HTMLElement
  if (activeEl && (activeEl.tagName === 'INPUT' || activeEl.tagName === 'TEXTAREA' || activeEl.isContentEditable)) {
    // 只有在剪贴板确实带有文件数据时，才进行拦截，防止破坏普通文字粘贴
    const items = e.clipboardData?.items
    let hasFiles = false
    if (items) {
      for (let i = 0; i < items.length; i++) {
        if (items[i].kind === 'file') {
          hasFiles = true
          break
        }
      }
    }
    if (!hasFiles) return
  }

  const items = e.clipboardData?.items
  if (!items) return
  
  const pasteFiles: File[] = []
  for (let i = 0; i < items.length; i++) {
    const item = items[i]
    if (item.kind === 'file') {
      const file = item.getAsFile()
      if (file) {
        pasteFiles.push(file)
      }
    }
  }
  
  if (pasteFiles.length === 0) return
  
  e.preventDefault()
  
  const currentCount = fileList.value.length
  const incomingCount = pasteFiles.length
  const allowedCount = 10 - currentCount
  
  if (allowedCount <= 0) {
    message.warning('最多只能上传 10 个文件')
    return
  }
  
  if (incomingCount > allowedCount) {
    message.warning(`最多只能上传 10 个文件，已为您自动截取前 ${allowedCount} 个`)
  }
  
  const uploadCount = Math.min(incomingCount, allowedCount)
  for (let i = 0; i < uploadCount; i++) {
    uploadSingleFile(pasteFiles[i])
  }
}

async function uploadSingleFile(file: File) {
  // 1. 严格限制最大数量为 10 个附件，包含正在上传中的临时占位项
  if (fileList.value.length >= 10) {
    message.warning('最多只能上传 10 个文件')
    return
  }

  const tempUid = `upload-temp-${Date.now()}-${Math.random().toString(36).substring(2, 9)}`
  fileList.value.push({
    uid: tempUid,
    name: file.name || 'Pasted Image',
    status: 'uploading',
    percent: 0,
    url: '',
    type: file.type
  })

  try {
    // 2. 支持真实 Axios 进度回调，为大文件上传提供友好提示
    const res = await defectApi.uploadAttachment(file, {
      onUploadProgress: (progressEvent: any) => {
        const percent = Math.round((progressEvent.loaded * 100) / progressEvent.total)
        const targetIndex = fileList.value.findIndex(item => item.uid === tempUid)
        if (targetIndex !== -1) {
          fileList.value[targetIndex].percent = percent
        }
      }
    }) as any
    const url = res?.url || res?.data?.url
    if (url) {
      form.value.attachments.push(url)
      const targetIndex = fileList.value.findIndex(item => item.uid === tempUid)
      if (targetIndex !== -1) {
        fileList.value[targetIndex].status = 'done'
        fileList.value[targetIndex].url = getThumbUrl(url)
      }
      message.success(`${file.name || '图片'} 上传成功`)
    } else {
      throw new Error('Upload failed: no url returned')
    }
  } catch (err: any) {
    console.error('Upload Error:', err)
    const targetIndex = fileList.value.findIndex(item => item.uid === tempUid)
    if (targetIndex !== -1) {
      fileList.value[targetIndex].status = 'error'
    }
    message.error(`${file.name || '图片'} 上传失败: ${err?.response?.data?.detail || err.message}`)
  }
}

const zoomScale = ref(1.0)
const rotation = ref(0)
const translateX = ref(0)
const translateY = ref(0)
const isDraggingImage = ref(false)
let dragStartX = 0
let dragStartY = 0

function handleWheel(e: WheelEvent) {
  const zoomStep = 0.1
  if (e.deltaY < 0) {
    zoomScale.value = Math.min(zoomScale.value + zoomStep, 5)
  } else {
    zoomScale.value = Math.max(zoomScale.value - zoomStep, 0.1)
  }
}

function zoomIn() {
  zoomScale.value = Math.min(zoomScale.value + 0.2, 5)
}

function zoomOut() {
  zoomScale.value = Math.max(zoomScale.value - 0.2, 0.1)
}

function rotateLeft() {
  rotation.value = (rotation.value - 90) % 360
}

function rotateRight() {
  rotation.value = (rotation.value + 90) % 360
}

const isFullScreen = ref(false)
function toggleFullScreen() {
  isFullScreen.value = !isFullScreen.value
}

function resetZoom() {
  zoomScale.value = 1.0
  rotation.value = 0
  translateX.value = 0
  translateY.value = 0
  isFullScreen.value = false
}

function handleImagePreviewClose() {
  imagePreviewVisible.value = false
  resetZoom()
}

function handleMouseDown(e: MouseEvent) {
  if (e.button !== 0) return
  isDraggingImage.value = true
  dragStartX = e.clientX - translateX.value
  dragStartY = e.clientY - translateY.value
  window.addEventListener('mousemove', handleMouseMove)
  window.addEventListener('mouseup', handleMouseUp)
}

function handleMouseMove(e: MouseEvent) {
  if (!isDraggingImage.value) return
  translateX.value = e.clientX - dragStartX
  translateY.value = e.clientY - dragStartY
}

function handleMouseUp() {
  isDraggingImage.value = false
  window.removeEventListener('mousemove', handleMouseMove)
  window.removeEventListener('mouseup', handleMouseUp)
}

function handleVideoCancel() {
  videoUrl.value = ''
  videoPreviewVisible.value = false
}

// Populate when editing
onMounted(async () => {
  // 1. Fetch Users
  try {
    const curUsers = await userApi.list()
    users.value = curUsers as any[]
  } catch (e) {
    console.error('Failed to load users', e)
  } 

  // 2. Fetch Global Defect Config (Modules, Fields, Templates)
  await fetchGlobalConfig()
  
  // 3. Handle Initial Data or Props
  if (props.initialData) {
    const d = props.initialData
    form.value = {
      project_id: d.project_id,
      title: d.title,
      severity: d.severity,
      description: d.description || '',
      status: d.status || '新建',
      module_id: d.module_id,
      assignee_ids: d.assignee_ids || d.assignees?.map((u: any) => u.id) || [],
      tester_ids: d.tester_ids || d.testers?.map((u: any) => u.id) || [],
      developer_ids: d.developer_ids || d.developers?.map((u: any) => u.id) || [],
      affected_version_id: d.affected_version_id,
      fix_version_id: d.fix_version_id,
      project_manager_ids: d.project_manager_ids || d.project_managers?.map((u: any) => u.id) || [],
      product_manager_ids: d.product_manager_ids || d.product_managers?.map((u: any) => u.id) || [],
      root_cause: d.root_cause || '',
      commit_records: d.commit_records || '',
      fix_suggestion: d.fix_suggestion || '',
      attachments: [...(d.attachments || [])],
      custom_data: { ...(d.custom_data || {}) },
    }
    const attachmentPool = d.attachment_details && d.attachment_details.length > 0 
      ? d.attachment_details 
      : d.attachments.map(url => ({ url, name: url.split('/').pop() || '附件', exists: true }))
      
    fileList.value = attachmentPool.map((att, i) => ({
      uid: `-def-${i}`,
      name: att.name,
      status: att.exists ? 'done' : 'error',
      url: getThumbUrl(att.url),
    }))
    
    if (d.project_id) {
      fetchVersions(d.project_id)
    }
  } else {
    const effectiveProjectId = props.projectId || props.projects[0]?.id
    form.value.project_id = effectiveProjectId
    if (effectiveProjectId) {
      applyProjectDefaults(effectiveProjectId)
    }
    
    // 仅在新建模式下加载缓存
    // 使用 nextTick + setTimeout 确保在所有异步配置（如模版）加载完成后再执行恢复
    setTimeout(() => {
      loadDraft()
    }, 800)
  }
})

const isDraftLoaded = ref(false)

function loadDraft() {
  const cached = localStorage.getItem(CACHE_KEY)
  if (cached) {
    try {
      const draft = JSON.parse(cached)
      console.log('Restoring defect draft...', draft)
      // 合并缓存数据到表单中
      Object.keys(draft).forEach(key => {
        if (key in form.value && draft[key] !== undefined && draft[key] !== null) {
          if (key === 'attachments') {
            form.value.attachments = [...draft.attachments]
            syncFileListFromAttachments()
          } else if (key === 'custom_data') {
            form.value.custom_data = { ...form.value.custom_data, ...draft.custom_data }
          } else {
            // 使用更健壮的赋值方式
            (form.value as any)[key] = draft[key]
          }
        }
      })
      console.log('Restoration complete.')
      
      if (form.value.project_id) {
        fetchVersions(form.value.project_id)
      }
    } catch (e) {
      console.warn('Failed to load defect draft:', e)
    }
  }
  // 无论是否读到缓存，标记加载完成，允许后续的 watch 保存
  isDraftLoaded.value = true
}

function syncFileListFromAttachments() {
  fileList.value = form.value.attachments.map((url, i) => {
    const filename = url.split('/').pop() || '附件'
    return {
      uid: `-draft-${i}`,
      name: filename,
      status: 'done',
      url: getThumbUrl(url),
    }
  })
}

// 监听变动并保存草稿 (仅新建模式)
watch(form, (newVal) => {
  if (!props.initialData && isDraftLoaded.value) {
    console.log('Saving defect draft to localStorage...', newVal.title)
    localStorage.setItem(CACHE_KEY, JSON.stringify(newVal))
  }
}, { deep: true })

function applyProjectDefaults(pid: string) {
  fetchVersions(pid)
  
  // 仅在新建模式下自动带入经理信息，或者由外部逻辑决定
  if (!props.initialData) {
    const project = props.projects.find(p => p.id === pid)
    if (project) {
      if (project.project_managers?.length > 0) {
        form.value.project_manager_ids = project.project_managers.map((u: any) => u.id)
      } else {
        form.value.project_manager_ids = []
      }
      
      if (project.product_owners?.length > 0) {
        form.value.product_manager_ids = project.product_owners.map((u: any) => u.id)
      } else {
        form.value.product_manager_ids = []
      }
    }
  }
}

async function fetchGlobalConfig() {
  try {
    const [modRes, fieldRes, tmplRes, sevRes] = await Promise.all([
      defectConfigApi.getModules(),
      defectConfigApi.getFields(),
      defectConfigApi.getTemplates(),
      defectConfigApi.getSeverities(),
    ])
    modules.value = modRes as any as DefectModule[]
    customFields.value = fieldRes as any as DefectFieldConfig[]
    templates.value = tmplRes as any as DefectTemplate[]
    severities.value = sevRes as any as DefectSeverity[]

    // Init custom_data boilerplate from fields
    customFields.value.forEach((f: any) => {
      if (form.value.custom_data[f.field_key] === undefined) {
        if (f.field_type === 'multi_select') {
          form.value.custom_data[f.field_key] = []
        } else {
          form.value.custom_data[f.field_key] = undefined
        }
      }
    })

    // Apply default template if creating new
    if (!props.initialData && !form.value.description && templates.value.length) {
      const defTpl = templates.value.find(t => t.is_default) || templates.value[0]
      form.value.description = defTpl.content
    }
  } catch (e) {
    console.error('Failed to load global configuration', e)
  }
}

async function fetchVersions(pid: string) {
  try {
    const res = await versionApi.list({ project_id: pid } as any)
    versions.value = res as any as Version[]
  } catch (e) {
    console.error('Failed to load project versions', e)
    versions.value = []
  }
}

function onProjectChange(val: string) {
  // Clear project-specific version fields
  form.value.affected_version_id = undefined
  form.value.fix_version_id = undefined
  
  if (val) {
    applyProjectDefaults(val)
  } else {
    versions.value = []
    form.value.project_manager_ids = []
    form.value.product_manager_ids = []
  }
}

// --- Implementation of missing handlers ---

async function handleUpload(options: any) {
  const { file, onSuccess, onError, onProgress } = options
  try {
    const res = await defectApi.uploadAttachment(file, {
      onUploadProgress: (progressEvent: any) => {
        const percent = Math.round((progressEvent.loaded * 100) / progressEvent.total)
        onProgress({ percent }, file)
        const target = fileList.value.find(item => item.uid === file.uid || item.name === file.name)
        if (target) {
          target.percent = percent
        }
      }
    }) as any
    // axios 拦截器已展开 response.data，直接读取 url 字段
    const url = res?.url || res?.data?.url
    if (url) {
      form.value.attachments.push(url)
      onSuccess({ url }, file)
      message.success(`${file.name} 上传成功`)
    } else {
      throw new Error('Upload failed: no url returned')
    }
  } catch (err: any) {
    console.error('Upload Error:', err)
    onError(err)
    message.error(`${file.name} 上传失败: ${err?.response?.data?.detail || err.message}`)
  }
}

function handleRemove(file: any) {
  const url = file.url || file.response?.url
  if (url) {
    // 核心修复：数据库存储及表单保存时通常是相对路径，而前端 UI 上为了展示，file.url 渲染的是包含 Host 的绝对路径。
    // 我们在此去除可能存在的 Host 前缀，使得两端进行纯 Path 级比对，确保无论是相对路径还是绝对路径均能完美匹配并删除！
    form.value.attachments = form.value.attachments.filter(item => {
      const cleanItem = item.replace(/^https?:\/\/[^\/]+/, '')
      const cleanUrl = url.replace(/^https?:\/\/[^\/]+/, '')
      return cleanItem !== cleanUrl
    })
  }
  // 如果是自定义渲染，需要手动更新 fileList 以确保 UI 同步
  fileList.value = fileList.value.filter(item => item.uid !== file.uid)
}

async function handleSubmit() {
  // 防止重复提交：已在提交中则直接忽略
  if (submitting.value) return

  try {
    await formRef.value.validate()
  } catch (err: any) {
    // 表单校验失败，ant-design 会自动标红，不需要额外处理
    return
  }

  // 校验通过后立即锁定，阻止后续任何点击
  submitting.value = true

  try {
    emit('submit', { ...form.value })
    // 仅在新建模式下，提交成功后清除缓存
    if (!props.initialData) {
      localStorage.removeItem(CACHE_KEY)
    }
  } catch (err) {
    console.error('Submit emit error:', err)
    // 出错时才重置，允许用户重试
    submitting.value = false
  }
  // 注意：submitting 不在成功路径重置，由父组件关闭抽屉销毁组件来重置
  // 这样能确保请求进行期间按钮始终禁用，彻底防止重复提交
}

function filterUser(input: string, option: any) {
  const text = String(option.label || option.children?.[0] || option.children || '').toLowerCase()
  return text.includes(input.toLowerCase())
}

function filterSimple(input: string, option: any) {
  const text = String(option.label || option.children?.[0] || option.children || '').toLowerCase()
  return text.includes(input.toLowerCase())
}
</script>

<style scoped>
/* Rich Text Editor Styling */
.rich-text-item :deep(.ant-form-item-control-input-content) {
  line-height: normal;
}
.editor-container {
  border: 1px solid #434343;
  border-radius: 4px;
  overflow: hidden;
  background-color: #141414;
}
/* 自定义附件样式 */
.custom-upload-item {
  width: 104px;
  height: 160px; /* 增加到 160px 彻底防止重叠 */
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: flex-start;
  overflow: visible; /* 修复：设为 visible 以配合右上角文件丢失红标防剪裁 */
}

:deep(.ant-upload-list-picture-card-container) {
  width: 104px !important;
  height: 160px !important; /* 核心：锁定容器高度 */
  margin-inline-end: 12px !important;
  margin-bottom: 24px !important; /* 增加行距，防止重叠 */
}

/* 核心修复：重写 Ant Design Vue picture-card 上传项高度及防裁剪，防止下一排卡片强行重叠并显露出文件名 */
:deep(.ant-upload-list-item) {
  height: 160px !important;
  overflow: visible !important;
}

:deep(.ant-upload-list-item-container) {
  height: 160px !important;
  overflow: visible !important;
}

/* 上传进度横条覆盖层 */
.uploading-progress-overlay {
  position: absolute;
  top: 0;
  left: 0;
  width: 100%;
  height: 100%;
  background: rgba(0, 0, 0, 0.8);
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 4px;
  z-index: 10;
  padding: 0 8px; /* 留出横向边距 */
}

.linear-progress-wrapper {
  width: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
}

.progress-percent-text {
  color: #fff;
  font-size: 13px;
  font-weight: bold;
  margin-bottom: 6px;
}

.linear-progress-wrapper :deep(.ant-progress) {
  width: 90% !important;
  margin: 0 auto !important;
}

.progress-text {
  color: rgba(255, 255, 255, 0.65);
  font-size: 10px;
  margin-top: 8px;
}

.custom-thumbnail {
  width: 104px;
  height: 104px;
  padding: 8px;
  border: 1px solid #434343;
  border-radius: 8px;
  position: relative;
  background: #1f1f1f;
  overflow: hidden;
  display: flex;
  align-items: center;
  justify-content: center;
}

.custom-upload-item.is-error .custom-thumbnail {
  border-color: #ff4d4f;
  background: rgba(255, 77, 79, 0.05);
}

.thumbnail-img, .thumbnail-video {
  width: 100%;
  height: 100%;
  object-fit: cover;
  border-radius: 4px;
}

.file-icon-wrapper {
  display: flex;
  flex-direction: column;
  align-items: center;
}

.custom-item-actions {
  position: absolute;
  top: 0;
  left: 0;
  width: 100%;
  height: 100%;
  background: rgba(0, 0, 0, 0.6);
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  opacity: 0;
  transition: opacity 0.3s;
  z-index: 10;
}

.custom-thumbnail:hover .custom-item-actions {
  opacity: 1;
}

.custom-item-actions a {
  color: #fff;
  font-size: 18px;
}

.custom-item-actions a:hover {
  color: #1890ff;
}

.custom-filename {
  margin-top: 4px;
  font-size: 12px;
  color: #8c8c8c;
  width: 100%;
  text-align: center;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.error-tag {
  position: absolute;
  top: -8px;
  right: -8px;
  background: #ff4d4f;
  color: #fff;
  font-size: 10px;
  padding: 0 4px;
  border-radius: 4px;
  z-index: 11;
}

:deep(.ant-upload-select-picture-card) {
  width: 104px !important;
  height: 160px !important; /* 使上传按钮与内容对齐 */
  margin-bottom: 24px !important; 
  background-color: #1f1f1f !important;
  border-color: #434343 !important;
}

.custom-upload-selector {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  height: 100%;
}

:deep(.ql-toolbar) {
  background-color: #262626;
  border-color: #434343 !important;
}
:deep(.ql-container) {
  border-color: #434343 !important;
  background-color: #141414;
  color: #d9d9d9;
}
:deep(.ql-stroke) {
  stroke: #d9d9d9 !important;
}
:deep(.ql-fill) {
  fill: #d9d9d9 !important;
}
:deep(.ql-picker) {
  color: #d9d9d9 !important;
}
:deep(.ql-editor) {
  min-height: 200px;
}
/* 富文本编辑器内部图片等比例限高限宽缩略图优雅展示与高端悬浮样式 */
:deep(.ql-editor img) {
  max-width: 300px !important;
  max-height: 200px !important;
  width: auto !important;
  height: auto !important;
  object-fit: contain !important;
  display: inline-block !important;
  margin: 8px 4px !important;
  cursor: zoom-in !important;
  border-radius: 6px !important;
  border: 1px solid #434343 !important;
  transition: transform 0.2s ease, box-shadow 0.2s ease, border-color 0.2s ease !important;
}
:deep(.ql-editor img:hover) {
  transform: scale(1.02) !important;
  border-color: #1890ff !important;
  box-shadow: 0 4px 12px rgba(24, 144, 255, 0.25) !important;
}
.upload-drop-zone {
  border: 1px dashed transparent;
  border-radius: 8px;
  padding: 8px;
  transition: all 0.3s;
}

.upload-drop-zone.is-dragging {
  border-color: #1890ff;
  background: rgba(24, 144, 255, 0.05);
}

.custom-zoom-container {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 40px;
  background: #000;
  border-radius: 8px;
  min-height: 400px;
  max-height: 80vh;
  overflow: hidden;
  transition: all 0.2s ease-out;
}

.custom-zoom-container.is-fullscreen {
  min-height: 100vh !important;
  max-height: 100vh !important;
  border-radius: 0 !important;
  padding: 20px !important;
}

.zoomable-image {
  max-width: 100%;
  max-height: 60vh;
  object-fit: contain;
  transition: transform 0.1s ease;
  user-select: none;
}

.custom-zoom-container.is-fullscreen .zoomable-image {
  max-height: 92vh !important;
  max-width: 100vw !important;
}

.zoom-controls {
  position: absolute;
  bottom: 16px;
  background: rgba(0, 0, 0, 0.75);
  border-radius: 20px;
  padding: 4px 16px;
  backdrop-filter: blur(4px);
  border: 1px solid rgba(255, 255, 255, 0.15);
  z-index: 100;
}

.zoom-controls :deep(.ant-btn) {
  color: rgba(255, 255, 255, 0.85);
}

.zoom-controls :deep(.ant-btn:hover) {
  color: #1890ff;
}

.zoom-percent {
  color: rgba(255, 255, 255, 0.85);
  font-size: 13px;
  margin: 0 4px;
}
</style>
