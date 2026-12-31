<script setup lang="ts">
/**
 * 知识空间目录树组件（支持极速 0 弹窗新建、拖拽移动排序、即时过滤、节点菜单）
 */
import { computed, ref } from 'vue'
import {
  CaretDownOutlined,
  CaretRightOutlined,
  CopyOutlined,
  DeleteOutlined,
  EditOutlined,
  EllipsisOutlined,
  FileTextOutlined,
  FolderAddOutlined,
  FolderOpenOutlined,
  FolderOutlined,
  LinkOutlined,
  PlusOutlined,
  PushpinOutlined,
  SwapOutlined,
} from '@ant-design/icons-vue'
import type { KbTreeNode } from '../api/knowledgeApi'

interface FlatRow {
  node: KbTreeNode
  depth: number
  hasChildren: boolean
  expanded: boolean
}

const props = defineProps<{
  nodes: KbTreeNode[]
  activeId?: string | null
  canEdit?: boolean
  canAdmin?: boolean
  filterText?: string
  batchMode?: boolean
  selectedIds?: string[]
}>()

const emit = defineEmits<{
  select: [node: KbTreeNode]
  create: [parentId: string | null, docType: 'doc' | 'folder']
  rename: [node: KbTreeNode]
  duplicate: [node: KbTreeNode]
  'toggle-pin': [node: KbTreeNode]
  delete: [node: KbTreeNode]
  move: [docId: string, newParentId: string | null, beforeId: string | null]
  'open-move-modal': [node: KbTreeNode]
  'create-shortcut': [node: KbTreeNode]
  'toggle-select': [docId: string]
}>()

const collapsedIds = ref<Set<string>>(new Set())
const draggingId = ref<string | null>(null)
const dragOverId = ref<string | null>(null)
const dragPosition = ref<'before' | 'inside'>('inside')
const scrollTop = ref(0)
const ROW_H = 34
const VIRTUAL_THRESHOLD = 160

function toggleCollapse(id: string) {
  const next = new Set(collapsedIds.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  collapsedIds.value = next
}

const treeRows = computed<FlatRow[]>(() => {
  const q = (props.filterText || '').trim().toLowerCase()
  const byParent = new Map<string, KbTreeNode[]>()
  for (const n of props.nodes) {
    const key = n.parent_id || '__root__'
    const arr = byParent.get(key) || []
    arr.push(n)
    byParent.set(key, arr)
  }

  // 如果存在搜索过滤词，保留命中节点及其全部祖先路径
  let visibleSet: Set<string> | null = null
  if (q) {
    visibleSet = new Set<string>()
    const byId = new Map(props.nodes.map((n) => [n.id, n]))
    for (const n of props.nodes) {
      if ((n.title || '').toLowerCase().includes(q)) {
        let cur: KbTreeNode | undefined = n
        while (cur) {
          visibleSet.add(cur.id)
          cur = cur.parent_id ? byId.get(cur.parent_id) : undefined
        }
      }
    }
  }

  const out: FlatRow[] = []
  function walk(parentKey: string, depth: number) {
    const list = byParent.get(parentKey) || []
    for (const n of list) {
      if (visibleSet && !visibleSet.has(n.id)) continue
      const children = (byParent.get(n.id) || []).filter((c) => !visibleSet || visibleSet.has(c.id))
      const hasChildren = children.length > 0
      const expanded = q ? true : !collapsedIds.value.has(n.id)
      out.push({ node: n, depth, hasChildren, expanded })
      if (hasChildren && expanded) {
        walk(n.id, depth + 1)
      }
    }
  }
  walk('__root__', 0)
  return out
})

const useVirtual = computed(() => treeRows.value.length > VIRTUAL_THRESHOLD)
const visibleSlice = computed(() => {
  if (!useVirtual.value) return { rows: treeRows.value, padTop: 0, padBottom: 0 }
  const start = Math.max(0, Math.floor(scrollTop.value / ROW_H) - 10)
  const end = Math.min(treeRows.value.length, start + 50)
  return {
    rows: treeRows.value.slice(start, end),
    padTop: start * ROW_H,
    padBottom: Math.max(0, (treeRows.value.length - end) * ROW_H),
  }
})

function onTreeScroll(e: Event) {
  scrollTop.value = (e.target as HTMLElement).scrollTop
}

function isDescendant(possibleAncestorId: string, targetId: string): boolean {
  const byId = new Map(props.nodes.map((n) => [n.id, n]))
  let cur = byId.get(targetId)
  let guard = 0
  while (cur && guard++ < 64) {
    if (cur.id === possibleAncestorId) return true
    cur = cur.parent_id ? byId.get(cur.parent_id) : undefined
  }
  return false
}

function onDragStart(e: DragEvent, id: string) {
  if (!props.canEdit) return
  draggingId.value = id
  e.dataTransfer?.setData('text/plain', id)
  if (e.dataTransfer) e.dataTransfer.effectAllowed = 'move'
}

function onDragOver(e: DragEvent, target: KbTreeNode) {
  if (!props.canEdit || !draggingId.value || draggingId.value === target.id) return
  if (isDescendant(draggingId.value, target.id)) return
  e.preventDefault()
  dragOverId.value = target.id
  const rect = (e.currentTarget as HTMLElement).getBoundingClientRect()
  const relY = e.clientY - rect.top
  dragPosition.value = target.doc_type === 'folder' && relY > rect.height * 0.28 ? 'inside' : 'before'
}

function onDropOnNode(e: DragEvent, target: KbTreeNode) {
  e.preventDefault()
  const srcId = draggingId.value || e.dataTransfer?.getData('text/plain')
  const pos = dragPosition.value
  draggingId.value = null
  dragOverId.value = null
  if (!props.canEdit || !srcId || srcId === target.id || isDescendant(srcId, target.id)) return
  if (target.doc_type === 'folder' && pos === 'inside') {
    emit('move', srcId, target.id, null)
  } else {
    emit('move', srcId, target.parent_id, target.id)
  }
}

function onDropToRoot(e: DragEvent) {
  e.preventDefault()
  const srcId = draggingId.value || e.dataTransfer?.getData('text/plain')
  draggingId.value = null
  dragOverId.value = null
  if (!props.canEdit || !srcId) return
  emit('move', srcId, null, null)
}
</script>

<template>
  <div class="kb-tree" :class="{ virtual: useVirtual }" @scroll="onTreeScroll" @dragover.prevent @drop.self="onDropToRoot">
    <div v-if="!treeRows.length" class="kb-tree-empty">
      <span>{{ filterText ? '未找到匹配文档' : '暂无文档' }}</span>
      <a-button v-if="canEdit && !filterText" type="link" size="small" @click="emit('create', null, 'doc')">
        + 新建第一篇文档
      </a-button>
    </div>

    <div v-if="visibleSlice.padTop" :style="{ height: `${visibleSlice.padTop}px`, flexShrink: 0 }" />
    <div
      v-for="row in visibleSlice.rows"
      :key="row.node.id"
      class="kb-tree-row"
      :class="{
        active: activeId === row.node.id,
        'drag-over': dragOverId === row.node.id && dragPosition === 'inside',
        'drag-before': dragOverId === row.node.id && dragPosition === 'before',
      }"
      :style="{ paddingLeft: `${8 + row.depth * 16}px` }"
      :draggable="!!canEdit && !batchMode"
      @click="batchMode ? emit('toggle-select', row.node.id) : emit('select', row.node)"
      @dragstart="onDragStart($event, row.node.id)"
      @dragover="onDragOver($event, row.node)"
      @dragleave="dragOverId === row.node.id && (dragOverId = null)"
      @drop.stop="onDropOnNode($event, row.node)"
      @dragend="draggingId = null; dragOverId = null"
    >
      <a-checkbox
        v-if="batchMode"
        :checked="(selectedIds || []).includes(row.node.id)"
        style="margin-right: 2px"
        @click.stop
        @change="emit('toggle-select', row.node.id)"
      />
      <span
        class="kb-caret"
        @click.stop="row.hasChildren && toggleCollapse(row.node.id)"
      >
        <CaretDownOutlined v-if="row.hasChildren && row.expanded" />
        <CaretRightOutlined v-else-if="row.hasChildren" />
      </span>

      <span class="kb-node-icon">
        <span v-if="row.node.icon">{{ row.node.icon }}</span>
        <LinkOutlined v-else-if="row.node.doc_type === 'shortcut'" style="color: #69b1ff" />
        <FolderOpenOutlined v-else-if="row.node.doc_type === 'folder' && row.expanded" />
        <FolderOutlined v-else-if="row.node.doc_type === 'folder'" />
        <FileTextOutlined v-else />
      </span>

      <span class="kb-node-title" :title="row.node.title">
        {{ row.node.title }}
      </span>

      <span v-if="row.node.acl_mode === 'view_and_edit_restricted'" class="kb-badge" title="私密子树/文档">🛡️</span>
      <span v-else-if="row.node.acl_mode === 'edit_restricted'" class="kb-badge" title="已开启编辑保护锁">🔒</span>
      <span v-if="row.node.is_pinned" class="kb-badge pin" title="已置顶">📌</span>
      <span v-else-if="row.node.status === 'draft'" class="kb-badge draft">草稿</span>
      <span v-else-if="row.node.has_unpublished_changes" class="kb-badge dirty" title="有未发布修改">●</span>

      <span v-if="canEdit && !batchMode" class="kb-node-actions" @click.stop>
        <a-tooltip title="新建子文档">
          <button type="button" class="kb-act-btn" @click="emit('create', row.node.id, 'doc')">
            <PlusOutlined />
          </button>
        </a-tooltip>
        <a-dropdown :trigger="['click']" placement="bottomRight">
          <button type="button" class="kb-act-btn">
            <EllipsisOutlined />
          </button>
          <template #overlay>
            <a-menu>
              <a-menu-item key="new-doc" @click="emit('create', row.node.id, 'doc')">
                <PlusOutlined /> 新建子文档
              </a-menu-item>
              <a-menu-item key="new-folder" @click="emit('create', row.node.id, 'folder')">
                <FolderAddOutlined /> 新建子目录
              </a-menu-item>
              <a-menu-divider />
              <a-menu-item key="rename" @click="emit('rename', row.node)">
                <EditOutlined /> 重命名
              </a-menu-item>
              <a-menu-item v-if="row.node.doc_type !== 'shortcut'" key="dup" @click="emit('duplicate', row.node)">
                <CopyOutlined /> {{ row.node.doc_type === 'folder' ? '克隆整目录树' : '复制副本' }}
              </a-menu-item>
              <a-menu-item key="move-modal" @click="emit('open-move-modal', row.node)">
                <SwapOutlined /> 移动到目录/空间…
              </a-menu-item>
              <a-menu-item v-if="row.node.doc_type === 'doc'" key="shortcut" @click="emit('create-shortcut', row.node)">
                <LinkOutlined /> 跨空间挂载快捷引用…
              </a-menu-item>
              <a-menu-item v-if="row.node.parent_id" key="move-root" @click="emit('move', row.node.id, null, null)">
                移至根目录
              </a-menu-item>
              <a-menu-item v-if="canAdmin" key="pin" @click="emit('toggle-pin', row.node)">
                <PushpinOutlined /> {{ row.node.is_pinned ? '取消置顶' : '置顶文档' }}
              </a-menu-item>
              <a-menu-divider />
              <a-menu-item key="delete" danger @click="emit('delete', row.node)">
                <DeleteOutlined /> 移入回收站
              </a-menu-item>
            </a-menu>
          </template>
        </a-dropdown>
      </span>
    </div>
    <div v-if="visibleSlice.padBottom" :style="{ height: `${visibleSlice.padBottom}px`, flexShrink: 0 }" />
  </div>
</template>

<style scoped>
.kb-tree {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-height: 120px;
}
.kb-tree.virtual {
  max-height: 100%;
  overflow-y: auto;
}
.kb-tree-empty {
  padding: 24px 12px;
  text-align: center;
  color: rgba(255, 255, 255, 0.45);
  font-size: 13px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
}
.kb-tree-row {
  display: flex;
  align-items: center;
  gap: 5px;
  height: 32px;
  padding-right: 6px;
  border-radius: 6px;
  cursor: pointer;
  color: rgba(255, 255, 255, 0.8);
  font-size: 13.5px;
  user-select: none;
  transition: background-color 0.15s ease;
}
.kb-tree-row:hover {
  background: #2a2a2a;
}
.kb-tree-row.active {
  background: rgba(24, 144, 255, 0.22);
  color: #69b1ff;
  font-weight: 500;
}
.kb-tree-row.drag-over {
  outline: 2px dashed #1890ff;
  background: rgba(24, 144, 255, 0.14);
}
.kb-tree-row.drag-before {
  border-top: 2px solid #1890ff;
}
.kb-caret {
  width: 14px;
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: rgba(255, 255, 255, 0.45);
  font-size: 10px;
}
.kb-node-icon {
  flex-shrink: 0;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.55);
  display: inline-flex;
  align-items: center;
}
.kb-node-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.kb-badge {
  flex-shrink: 0;
  font-size: 11px;
}
.kb-badge.draft {
  padding: 0 5px;
  border-radius: 4px;
  background: #303030;
  color: rgba(255, 255, 255, 0.65);
}
.kb-badge.dirty {
  color: #faad14;
  font-size: 10px;
}
.kb-node-actions {
  display: none;
  align-items: center;
  gap: 2px;
  flex-shrink: 0;
}
.kb-tree-row:hover .kb-node-actions,
.kb-tree-row.active .kb-node-actions {
  display: inline-flex;
}
.kb-act-btn {
  width: 22px;
  height: 22px;
  border: none;
  background: transparent;
  border-radius: 4px;
  color: rgba(255, 255, 255, 0.55);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
}
.kb-act-btn:hover {
  background: #383838;
  color: #fff;
}
</style>
