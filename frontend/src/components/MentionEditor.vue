<template>
  <div class="mention-editor-wrapper" ref="wrapperRef">
    <QuillEditor
      ref="quillRef"
      :key="editorKey"
      theme="snow"
      v-model:content="internalContent"
      contentType="html"
      :toolbar="toolbarOptions"
      @ready="handleReady"
    />

    <!-- @提及浮窗 -->
    <Teleport to="body">
      <div
        v-if="mentionVisible && filteredUsers.length > 0"
        class="mention-dropdown"
        :style="mentionStyle"
        ref="dropdownRef"
      >
        <div class="mention-dropdown-header">选择成员</div>
        <div class="mention-dropdown-list">
          <div
            v-for="(user, idx) in filteredUsers"
            :key="user.id"
            class="mention-dropdown-item"
            :class="{ active: idx === activeIndex }"
            @mousedown.prevent="selectMention(user)"
            @mouseenter="activeIndex = idx"
          >
            <a-avatar :size="24" :style="{ backgroundColor: getAvatarColor(user.value), fontSize: '11px', flexShrink: 0 }">
              {{ user.value[0]?.toUpperCase() }}
            </a-avatar>
            <span class="mention-user-name">{{ user.value }}</span>
            <span v-if="user.username" class="mention-user-account">{{ user.username }}</span>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { QuillEditor } from '@vueup/vue-quill'
import '@vueup/vue-quill/dist/vue-quill.snow.css'

export interface MentionUser {
  id: string
  value: string      // 显示名 (full_name)
  username?: string   // 账号名
}

const props = withDefaults(defineProps<{
  content: string
  users: MentionUser[]
  editorKey?: number
  placeholder?: string
}>(), {
  content: '',
  editorKey: 0,
  placeholder: '发表您的见解或记录排查思路... 输入 @ 可提及成员',
})

const emit = defineEmits<{
  (e: 'update:content', value: string): void
}>()

// ---- Quill 编辑器 ----
const quillRef = ref<any>(null)
const wrapperRef = ref<HTMLElement>()
const internalContent = ref(props.content)
let quillInstance: any = null

const toolbarOptions = [
  ['bold', 'italic', 'underline', 'strike'],
  [{ 'list': 'ordered' }, { 'list': 'bullet' }],
  [{ 'color': [] }, { 'background': [] }],
  ['link', 'image'],
  ['clean']
]

watch(() => props.content, (val) => {
  if (val !== internalContent.value) {
    internalContent.value = val
  }
})

watch(internalContent, (val) => {
  emit('update:content', val)
})

// @vueup/vue-quill v1.x 的 ready 事件直接传入 quill 实例（非解构对象）
function handleReady(quill: any) {
  quillInstance = quill
  quill.root.setAttribute('data-placeholder', props.placeholder)

  // 监听编辑器的 text-change 事件
  quill.on('text-change', () => {
    nextTick(() => checkMention())
  })

  // 监听编辑器根元素的 keydown 拦截特殊键（使用捕获模式，抢占 Quill 内部的回车换行事件）
  quill.root.addEventListener('keydown', handleEditorKeydown, true)
}

// ---- @ 提及逻辑 ----
const mentionVisible = ref(false)
const mentionStyle = ref<Record<string, string>>({})
const searchTerm = ref('')
const activeIndex = ref(0)
const dropdownRef = ref<HTMLElement>()
const dropdownDirection = ref<'up' | 'down' | null>(null) // 锁定弹窗弹出方向，防止过滤打字时因高度抖动上下跳跃
let mentionStartIndex = -1  // 记录 @ 字符在编辑器中的位置

const filteredUsers = computed(() => {
  const term = searchTerm.value.toLowerCase()
  if (!term) return props.users.slice(0, 200) // 最多显示 200 条，配合滚动条展示
  return props.users.filter(u =>
    u.value.toLowerCase().includes(term) ||
    (u.username?.toLowerCase().includes(term) ?? false)
  ).slice(0, 200)
})

function checkMention() {
  if (!quillInstance) return

  const selection = quillInstance.getSelection()
  if (!selection) {
    // 编辑器没有焦点时不处理
    return
  }

  const cursorPos = selection.index
  // 获取从行首到光标的文本
  const text = quillInstance.getText(0, cursorPos)

  // 从光标位置向前找最近的 @
  const lastAt = text.lastIndexOf('@')

  if (lastAt === -1) {
    closeMention()
    return
  }

  // @ 之前必须是行首或空白字符
  if (lastAt > 0) {
    const charBefore = text[lastAt - 1]
    if (charBefore && charBefore !== ' ' && charBefore !== '\n' && charBefore !== '\t') {
      closeMention()
      return
    }
  }

  // @ 到光标之间的文字作为搜索词
  const afterAt = text.substring(lastAt + 1)

  // 搜索词不能包含换行（说明已经离开了 @ 上下文）
  if (afterAt.includes('\n')) {
    closeMention()
    return
  }

  mentionStartIndex = lastAt
  searchTerm.value = afterAt
  activeIndex.value = 0
  showMentionDropdown(cursorPos)
}

function showMentionDropdown(cursorPos: number) {
  if (!quillInstance) return

  try {
    const bounds = quillInstance.getBounds(cursorPos)
    const editorRect = quillInstance.root.getBoundingClientRect()

    // 动态估算浮窗的实际高度（最高 280px，配合 CSS max-height）
    // 头部高度约 30px，列表上下 padding 共 8px，每个 item 约 38px
    const itemCount = filteredUsers.value.length
    const estimatedHeight = Math.min(280, 30 + 8 + itemCount * 38)

    // 计算浮窗位置（光标正下方）
    let top = editorRect.top + bounds.top + bounds.height + 4
    let left = editorRect.left + bounds.left

    const viewportHeight = window.innerHeight

    // 如果方向未锁定，则根据当前空间决定方向（以最大高度 280px 为最坏情况计算，避免打字过滤时高度变化抖动）
    if (dropdownDirection.value === null) {
      if (top + 280 > viewportHeight) {
        dropdownDirection.value = 'up'
      } else {
        dropdownDirection.value = 'down'
      }
    }

    // 根据锁定的方向进行定位
    if (dropdownDirection.value === 'up') {
      top = editorRect.top + bounds.top - estimatedHeight - 4
    } else {
      top = editorRect.top + bounds.top + bounds.height + 4
    }

    // 防止超出视窗右侧
    const viewportWidth = window.innerWidth
    if (left + 280 > viewportWidth) {
      left = viewportWidth - 290
    }

    mentionStyle.value = {
      position: 'fixed',
      left: `${left}px`,
      top: `${top}px`,
      zIndex: '99999',
    }
    mentionVisible.value = true
  } catch (e) {
    // getBounds 失败时静默关闭
    closeMention()
  }
}

function closeMention() {
  mentionVisible.value = false
  searchTerm.value = ''
  mentionStartIndex = -1
  activeIndex.value = 0
  dropdownDirection.value = null // 重置弹出方向锁定
}

function selectMention(user: MentionUser) {
  if (!quillInstance || mentionStartIndex === -1) return

  const selection = quillInstance.getSelection()
  const cursorPos = selection ? selection.index : quillInstance.getLength() - 1
  const deleteLength = cursorPos - mentionStartIndex

  // 删除 @ 和搜索词
  quillInstance.deleteText(mentionStartIndex, deleteLength)
  const lenAfterDelete = quillInstance.getLength()

  // 插入带 data-user-id 的 mention span
  const mentionHtml = `<span class="mention-tag" data-user-id="${user.id}" contenteditable="false">@${user.value}</span>`
  quillInstance.clipboard.dangerouslyPasteHTML(mentionStartIndex, mentionHtml)

  const lenAfterPaste = quillInstance.getLength()
  const insertedLen = lenAfterPaste - lenAfterDelete
  const spacePos = mentionStartIndex + insertedLen

  // 显式插入一个标准空格
  quillInstance.insertText(spacePos, '  ')

  // 将光标定位在空格之后，避免跳到文章末尾
  nextTick(() => {
    if (quillInstance) {
      quillInstance.setSelection(spacePos + 1, 0)
      quillInstance.focus()
    }
  })

  closeMention()
}

// ---- 编辑器内键盘事件 ----
function handleEditorKeydown(e: KeyboardEvent) {
  if (!mentionVisible.value || filteredUsers.value.length === 0) return

  const list = filteredUsers.value

  if (e.key === 'ArrowDown') {
    e.preventDefault()
    e.stopPropagation()
    activeIndex.value = (activeIndex.value + 1) % list.length
  } else if (e.key === 'ArrowUp') {
    e.preventDefault()
    e.stopPropagation()
    activeIndex.value = (activeIndex.value - 1 + list.length) % list.length
  } else if (e.key === 'Enter' || e.key === 'Tab') {
    e.preventDefault()
    e.stopPropagation()
    selectMention(list[activeIndex.value])
  } else if (e.key === 'Escape') {
    e.preventDefault()
    closeMention()
  }
}

// 点击外部关闭
function handleClickOutside(e: MouseEvent) {
  if (mentionVisible.value && dropdownRef.value && !dropdownRef.value.contains(e.target as Node)) {
    closeMention()
  }
}

onMounted(() => {
  document.addEventListener('mousedown', handleClickOutside)
})

onBeforeUnmount(() => {
  document.removeEventListener('mousedown', handleClickOutside)
  // 清理 quill 事件
  if (quillInstance) {
    quillInstance.root.removeEventListener('keydown', handleEditorKeydown, true)
  }
})

// ---- 头像色 ----
const avatarColors = [
  '#1890ff', '#52c41a', '#fa8c16', '#722ed1', '#eb2f96',
  '#13c2c2', '#fa541c', '#2f54eb', '#a0d911', '#f5222d'
]
function getAvatarColor(name: string) {
  let hash = 0
  for (let i = 0; i < (name || '').length; i++) {
    hash = name.charCodeAt(i) + ((hash << 5) - hash)
  }
  return avatarColors[Math.abs(hash) % avatarColors.length]
}

// 暴露方法给父组件
defineExpose({
  getQuill: () => quillInstance,
  focus: () => {
    if (quillInstance) {
      quillInstance.focus()
    }
  },
  clear: () => {
    internalContent.value = ''
    if (quillInstance) quillInstance.setText('')
  }
})
</script>

<style scoped>
.mention-editor-wrapper {
  position: relative;
}
</style>

<style>
/* ======= mention dropdown 全局样式 ======= */
.mention-dropdown {
  background: #1e2333;
  border: 1px solid rgba(255,255,255,0.15);
  border-radius: 10px;
  box-shadow: 0 8px 32px rgba(0,0,0,0.55), 0 0 0 1px rgba(24,144,255,0.1);
  min-width: 240px;
  max-width: 320px;
  max-height: 280px;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  animation: mentionFadeIn 0.12s ease-out;
}

@keyframes mentionFadeIn {
  from { opacity: 0; transform: translateY(-6px); }
  to { opacity: 1; transform: translateY(0); }
}

.mention-dropdown-header {
  padding: 8px 14px 6px;
  font-size: 11px;
  color: rgba(255,255,255,0.35);
  border-bottom: 1px solid rgba(255,255,255,0.06);
  font-weight: 500;
  letter-spacing: 0.5px;
}

.mention-dropdown-list {
  overflow-y: auto;
  padding: 4px 0;
}

.mention-dropdown-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 14px;
  cursor: pointer;
  transition: background 0.1s;
}

.mention-dropdown-item:hover,
.mention-dropdown-item.active {
  background: rgba(24, 144, 255, 0.15);
}

.mention-user-name {
  font-size: 13px;
  color: rgba(255,255,255,0.88);
  flex: 1;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.mention-user-account {
  font-size: 11px;
  color: rgba(255,255,255,0.3);
  flex-shrink: 0;
}

/* mention tag 样式（渲染在 Quill 内部，必须全局） */
.mention-tag {
  display: inline;
  background: rgba(24, 144, 255, 0.15);
  color: #1890ff !important;
  border-radius: 3px;
  padding: 1px 4px;
  font-size: inherit;
  font-weight: 500;
  cursor: default;
  user-select: all;
  white-space: nowrap;
}

/* ======= Quill Snow 全局暗色主题适配 ======= */
.mention-editor-wrapper .ql-toolbar.ql-snow {
  background: #262626;
  border: 1px solid #303030;
  border-bottom-color: #303030;
  border-radius: 6px 6px 0 0;
}

.mention-editor-wrapper .ql-container.ql-snow {
  background: #1a1a1a;
  border: 1px solid #303030;
  border-top: none;
  border-radius: 0 0 6px 6px;
  color: rgba(255, 255, 255, 0.88);
  font-size: 13.5px;
}

.mention-editor-wrapper .ql-editor {
  min-height: 96px;
  color: rgba(255, 255, 255, 0.88);
  line-height: 1.65;
}

.mention-editor-wrapper .ql-editor.ql-blank::before {
  color: rgba(255, 255, 255, 0.35);
  font-style: normal;
}

.mention-editor-wrapper .ql-snow .ql-stroke {
  stroke: rgba(255, 255, 255, 0.72);
}

.mention-editor-wrapper .ql-snow .ql-fill,
.mention-editor-wrapper .ql-snow .ql-stroke.ql-fill {
  fill: rgba(255, 255, 255, 0.72);
}

.mention-editor-wrapper .ql-snow .ql-picker {
  color: rgba(255, 255, 255, 0.78);
}

.mention-editor-wrapper .ql-snow .ql-picker-label:hover,
.mention-editor-wrapper .ql-snow .ql-picker-label.ql-active,
.mention-editor-wrapper .ql-snow button:hover,
.mention-editor-wrapper .ql-snow button.ql-active {
  color: #60a5fa;
}

.mention-editor-wrapper .ql-snow button:hover .ql-stroke,
.mention-editor-wrapper .ql-snow button.ql-active .ql-stroke,
.mention-editor-wrapper .ql-snow .ql-picker-label:hover .ql-stroke,
.mention-editor-wrapper .ql-snow .ql-picker-label.ql-active .ql-stroke {
  stroke: #60a5fa;
}

.mention-editor-wrapper .ql-snow button:hover .ql-fill,
.mention-editor-wrapper .ql-snow button.ql-active .ql-fill {
  fill: #60a5fa;
}

.mention-editor-wrapper .ql-snow .ql-picker-options {
  background: #1f1f1f;
  border: 1px solid #303030;
  color: rgba(255, 255, 255, 0.88);
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.55);
}

.mention-editor-wrapper .ql-snow .ql-tooltip {
  background: #1f1f1f;
  border: 1px solid #303030;
  color: rgba(255, 255, 255, 0.88);
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.55);
}

.mention-editor-wrapper .ql-snow .ql-tooltip input[type='text'] {
  background: #141414;
  border: 1px solid #434343;
  color: rgba(255, 255, 255, 0.88);
}

.mention-editor-wrapper .ql-snow a {
  color: #60a5fa;
}
</style>
