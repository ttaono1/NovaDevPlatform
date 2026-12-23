<script setup lang="ts">
/**
 * Claude 会话顶部协作者头像栈（P1-1：展示 Owner 与已分享的只读/可协作协作者，点击快速打开分享管理）
 */
import { computed } from 'vue'

export interface ParticipantItem {
  id: string
  label: string
  role: 'owner' | 'operate' | 'view'
  isGroup?: boolean
}

const props = withDefaults(
  defineProps<{
    ownerLabel?: string
    shares?: any[]
    maxVisible?: number
  }>(),
  { ownerLabel: 'Owner', shares: () => [], maxVisible: 4 }
)

const emit = defineEmits<{
  (e: 'manage'): void
}>()

const participants = computed<ParticipantItem[]>(() => {
  const list: ParticipantItem[] = [
    {
      id: 'owner',
      label: props.ownerLabel || '所有者',
      role: 'owner',
    },
  ]
  for (const sh of props.shares || []) {
    const label =
      sh.target_name ||
      sh.username ||
      sh.group_name ||
      (sh.target_group_id ? `组 ${String(sh.target_group_id).slice(0, 6)}` : `用户 ${String(sh.target_user_id || sh.id).slice(0, 6)}`)
    list.push({
      id: String(sh.id || `${sh.target_user_id || sh.target_group_id}`),
      label,
      role: sh.role === 'operate' ? 'operate' : 'view',
      isGroup: Boolean(sh.target_group_id),
    })
  }
  return list
})

const visibleItems = computed(() => participants.value.slice(0, props.maxVisible))
const overflowCount = computed(() => Math.max(0, participants.value.length - props.maxVisible))

function avatarChar(item: ParticipantItem): string {
  const s = (item.label || '?').trim()
  return s ? s.slice(0, 1).toUpperCase() : '?'
}

function roleText(role: ParticipantItem['role']): string {
  if (role === 'owner') return '所有者'
  if (role === 'operate') return '可协作'
  return '只读'
}
</script>

<template>
  <a-tooltip v-if="participants.length > 1" placement="bottom">
    <template #title>
      <div class="ps-tip-list">
        <div v-for="p in participants" :key="p.id" class="ps-tip-row">
          <span>{{ p.isGroup ? '👥 ' : '' }}{{ p.label }}</span>
          <span class="ps-tip-role" :class="`r-${p.role}`">{{ roleText(p.role) }}</span>
        </div>
      </div>
    </template>
    <button type="button" class="participant-stack" @click="emit('manage')">
      <span
        v-for="(p, idx) in visibleItems"
        :key="p.id"
        class="ps-avatar"
        :class="`r-${p.role}`"
        :style="{ zIndex: 10 - idx }"
      >
        {{ avatarChar(p) }}
      </span>
      <span v-if="overflowCount > 0" class="ps-avatar ps-more">+{{ overflowCount }}</span>
    </button>
  </a-tooltip>
</template>

<style scoped>
.participant-stack {
  display: inline-flex;
  align-items: center;
  border: none;
  background: transparent;
  padding: 0 4px 0 0;
  cursor: pointer;
}
.ps-avatar {
  width: 24px;
  height: 24px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 11px;
  font-weight: 600;
  color: #fff;
  border: 2px solid #14171c;
  margin-left: -7px;
  transition: transform 0.15s;
}
.ps-avatar:first-child {
  margin-left: 0;
}
.participant-stack:hover .ps-avatar {
  transform: translateY(-1px);
}
.ps-avatar.r-owner {
  background: linear-gradient(135deg, #1677ff, #389e0d);
}
.ps-avatar.r-operate {
  background: #531dab;
}
.ps-avatar.r-view {
  background: #434343;
}
.ps-avatar.ps-more {
  background: #262626;
  color: rgba(255, 255, 255, 0.8);
  font-size: 10px;
}
.ps-tip-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 140px;
}
.ps-tip-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  font-size: 12px;
}
.ps-tip-role {
  font-size: 11px;
  padding: 0 5px;
  border-radius: 3px;
}
.ps-tip-role.r-owner {
  background: rgba(22, 119, 255, 0.25);
  color: #91caff;
}
.ps-tip-role.r-operate {
  background: rgba(114, 46, 209, 0.3);
  color: #d3adf7;
}
.ps-tip-role.r-view {
  background: rgba(255, 255, 255, 0.14);
  color: rgba(255, 255, 255, 0.78);
}
</style>
