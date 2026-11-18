<template>
  <div class="space-switcher-wrap" :class="[`size-${size || 'middle'}`]">
    <a-segmented
      v-model:value="innerValue"
      :options="options"
      :size="size || 'middle'"
      @change="handleChange"
    >
      <template #label="{ value }">
        <div
          class="space-item"
          :class="[
            `space-${value}`,
            {
              'is-selected': innerValue === value,
              'is-readonly': !isWritable(value as string)
            }
          ]"
        >
          <div class="space-title-row">
            <span v-if="innerValue === value" class="active-dot"></span>
            <span class="space-title">{{ getTitle(value as string) }}</span>
            <span
              v-if="counts && counts[value as 'baseline' | 'dev' | 'test'] !== undefined"
              class="space-count"
            >
              ({{ counts[value as 'baseline' | 'dev' | 'test'] }})
            </span>
            <span v-if="!isWritable(value as string)" class="readonly-badge" title="当前空间只读，仅可查看">
              <LockOutlined class="lock-icon" /> 只读
            </span>
          </div>
          <div class="space-subtitle">
            {{ getSubtitle(value as string) }}
          </div>
        </div>
      </template>
    </a-segmented>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { LockOutlined } from '@ant-design/icons-vue'
import { useUserStore } from '@/stores/user'

export type SpaceType = 'baseline' | 'dev' | 'test'

const props = defineProps<{
  modelValue: SpaceType
  counts?: { baseline?: number; dev?: number; test?: number }
  subtitles?: { baseline?: string; dev?: string; test?: string }
  size?: 'small' | 'middle' | 'large'
}>()

const emit = defineEmits<{
  (e: 'update:modelValue', value: SpaceType): void
  (e: 'change', value: SpaceType): void
}>()

const userStore = useUserStore()
const innerValue = ref<SpaceType>(props.modelValue || 'baseline')

watch(
  () => props.modelValue,
  (val) => {
    if (val && val !== innerValue.value) {
      innerValue.value = val
    }
  }
)

const options = [
  { value: 'baseline' },
  { value: 'dev' },
  { value: 'test' },
]

const defaultSubtitles: Record<SpaceType, string> = {
  baseline: '团队正式',
  dev: '我的草稿',
  test: '测试验证',
}

const titles: Record<SpaceType, string> = {
  baseline: '基线空间',
  dev: '开发空间',
  test: '测试空间',
}

function getTitle(space: string): string {
  return titles[space as SpaceType] || space
}

function getSubtitle(space: string): string {
  if (props.subtitles && props.subtitles[space as SpaceType]) {
    return props.subtitles[space as SpaceType]!
  }
  return defaultSubtitles[space as SpaceType] || ''
}

const isAdmin = computed(() => userStore.role === 'admin' || !!userStore.userInfo?.is_superuser)
const isTest = computed(() => userStore.role === 'test')

function isWritable(space: string): boolean {
  if (isAdmin.value) return true
  if (space === 'dev') return true
  if (space === 'baseline') {
    return !!userStore.hasPermission('api:asset:baseline:edit')
  }
  if (space === 'test') {
    return isTest.value || !!userStore.hasPermission('api:asset:test:edit')
  }
  return false
}

function handleChange(value: any) {
  emit('update:modelValue', value as SpaceType)
  emit('change', value as SpaceType)
}
</script>

<style scoped>
.space-switcher-wrap {
  display: inline-flex;
}

:deep(.ant-segmented) {
  background: #141414;
  border: 1px solid rgba(255, 255, 255, 0.12);
  padding: 3px;
  border-radius: 8px;
  box-shadow: inset 0 1px 3px rgba(0, 0, 0, 0.3);
}

:deep(.ant-segmented-thumb) {
  display: none !important; /* 隐藏 antd 自带的浅灰滑块背景，完全由我们针对各空间的专属色高亮驱动 */
}

:deep(.ant-segmented-item) {
  background: transparent !important;
}

.space-item {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 3px 12px;
  line-height: 1.3;
  border-radius: 6px;
  transition: all 0.22s ease-in-out;
  position: relative;
  border: 1px solid transparent;
}

.size-small .space-item {
  padding: 2px 8px;
}

.space-title-row {
  display: flex;
  align-items: center;
  gap: 5px;
}

.space-title {
  font-weight: 600;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.65);
  transition: color 0.2s ease;
}

.size-small .space-title {
  font-size: 12px;
}

.space-subtitle {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.42);
  margin-top: 1px;
  transition: color 0.2s ease;
}

.size-small .space-subtitle {
  font-size: 10px;
}

.active-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
  box-shadow: 0 0 6px currentColor;
  display: inline-block;
  flex-shrink: 0;
}

.space-count {
  font-size: 11px;
  opacity: 0.75;
}

.readonly-badge {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  font-size: 10px;
  padding: 0 4px;
  border-radius: 3px;
  background: rgba(250, 173, 20, 0.16);
  color: #faad14;
  border: 1px solid rgba(250, 173, 20, 0.4);
  line-height: 14px;
  font-weight: normal;
}

.lock-icon {
  font-size: 10px;
}

/* 未选中 hover */
:deep(.ant-segmented-item:not(.ant-segmented-item-selected)):hover .space-title {
  color: rgba(255, 255, 255, 0.95);
}

/* 未选中 hover 边框 */
:deep(.ant-segmented-item:not(.ant-segmented-item-selected)):hover .space-item {
  background: rgba(255, 255, 255, 0.04);
}

/* ================= 空间选中高亮定义 (高反差显眼标记) ================= */

/* 1. 基线空间选中 (湛蓝科技风) */
.space-item.space-baseline.is-selected {
  background: linear-gradient(135deg, rgba(22, 119, 255, 0.32), rgba(22, 119, 255, 0.14)) !important;
  border: 1px solid #1677ff !important;
  box-shadow: 0 0 10px rgba(22, 119, 255, 0.4), inset 0 0 6px rgba(22, 119, 255, 0.2);

  .space-title {
    color: #ffffff !important;
    font-weight: 700;
    text-shadow: 0 0 8px rgba(64, 150, 255, 0.6);
  }
  .active-dot {
    color: #4096ff;
  }
  .space-subtitle {
    color: #91caff !important;
    font-weight: 500;
  }
}

/* 2. 开发空间选中 (暖阳琥珀橙) */
.space-item.space-dev.is-selected {
  background: linear-gradient(135deg, rgba(250, 140, 22, 0.32), rgba(250, 140, 22, 0.14)) !important;
  border: 1px solid #fa8c16 !important;
  box-shadow: 0 0 10px rgba(250, 140, 22, 0.4), inset 0 0 6px rgba(250, 140, 22, 0.2);

  .space-title {
    color: #ffffff !important;
    font-weight: 700;
    text-shadow: 0 0 8px rgba(255, 169, 64, 0.6);
  }
  .active-dot {
    color: #ffa940;
  }
  .space-subtitle {
    color: #ffd591 !important;
    font-weight: 500;
  }
}

/* 3. 测试空间选中 (青翠翡翠绿) */
.space-item.space-test.is-selected {
  background: linear-gradient(135deg, rgba(82, 196, 26, 0.32), rgba(82, 196, 26, 0.14)) !important;
  border: 1px solid #52c41a !important;
  box-shadow: 0 0 10px rgba(82, 196, 26, 0.4), inset 0 0 6px rgba(82, 196, 26, 0.2);

  .space-title {
    color: #ffffff !important;
    font-weight: 700;
    text-shadow: 0 0 8px rgba(115, 209, 61, 0.6);
  }
  .active-dot {
    color: #73d13d;
  }
  .space-subtitle {
    color: #b7eb8f !important;
    font-weight: 500;
  }
}

/* 只读空间：未选中时保持柔和，选中时必须保持鲜明的高亮底色与纯白标题，只读标签显式告知 */
.space-item.is-readonly:not(.is-selected) {
  opacity: 0.65;
}
.space-item.is-readonly.is-selected .readonly-badge {
  background: rgba(250, 173, 20, 0.25);
  border-color: #faad14;
  color: #fff1b8;
  font-weight: 600;
}
</style>
