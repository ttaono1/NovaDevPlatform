<template>
  <div ref="containerRef" class="responsive-actions-container">
    <!-- 动态可见操作按钮 -->
    <template v-for="item in visibleActions" :key="item.key">
      <a-button
        :type="item.type || 'default'"
        :danger="item.danger"
        :disabled="item.disabled"
        :loading="item.loading"
        :class="['action-btn', item.className]"
        @click="item.onClick"
      >
        <component :is="item.icon" v-if="item.icon" />
        <span>{{ item.label }}</span>
      </a-button>
    </template>

    <!-- 溢出收纳至「更多」下拉菜单 -->
    <a-dropdown v-if="overflowActions.length > 0" :trigger="['click']">
      <a-button class="action-btn more-btn">
        <MoreOutlined />
        <span>更多</span>
        <DownOutlined class="dropdown-arrow" />
      </a-button>
      <template #overlay>
        <a-menu>
          <template v-for="item in overflowActions" :key="item.key">
            <a-menu-divider v-if="item.divider" />
            <a-menu-item
              v-else
              :disabled="item.disabled"
              :danger="item.danger"
              @click="item.onClick"
            >
              <div class="menu-item-content">
                <component :is="item.icon" v-if="item.icon" class="item-icon" />
                <span>{{ item.label }}</span>
              </div>
            </a-menu-item>
          </template>
        </a-menu>
      </template>
    </a-dropdown>

    <!-- 隐藏测量槽：用于精确测算全部按钮完全展开时的总宽度 -->
    <div ref="measureRef" class="measure-slot" aria-hidden="true">
      <div
        v-for="item in activeActions"
        :key="item.key"
        class="measure-item"
        :data-key="item.key"
      >
        <a-button :type="item.type || 'default'">
          <component :is="item.icon" v-if="item.icon" />
          <span>{{ item.label }}</span>
        </a-button>
      </div>
      <div class="measure-more">
        <a-button>
          <MoreOutlined />
          <span>更多</span>
          <DownOutlined class="dropdown-arrow" />
        </a-button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, onMounted, onBeforeUnmount, nextTick, watch } from 'vue'
import { MoreOutlined, DownOutlined } from '@ant-design/icons-vue'
import type { Component } from 'vue'

export interface ActionItem {
  key: string
  label: string
  icon?: Component
  type?: 'primary' | 'dashed' | 'link' | 'text' | 'default'
  danger?: boolean
  disabled?: boolean
  loading?: boolean
  show?: boolean
  divider?: boolean
  onClick?: () => void
  className?: string
}

const props = withDefaults(
  defineProps<{
    actions: ActionItem[]
    /** 最小可见数量（即便宽度受限也至少保持几个） */
    minVisible?: number
  }>(),
  {
    minVisible: 0,
  }
)

const containerRef = ref<HTMLElement | null>(null)
const measureRef = ref<HTMLElement | null>(null)

// 过滤掉 show === false 的动作
const activeActions = computed(() => {
  return props.actions.filter(a => a.show !== false)
})

// 当前允许展示在外部的动作数量
const visibleCount = ref<number>(props.actions.length)

// 拆分可见项和溢出项
const visibleActions = computed(() => {
  return activeActions.value.slice(0, visibleCount.value)
})

const overflowActions = computed(() => {
  return activeActions.value.slice(visibleCount.value)
})

let resizeObserver: ResizeObserver | null = null

function calculateLayout() {
  if (!containerRef.value || !measureRef.value) return

  const containerWidth = containerRef.value.clientWidth
  if (containerWidth <= 0) return

  const measureItems = measureRef.value.querySelectorAll('.measure-item')
  const measureMore = measureRef.value.querySelector('.measure-more')
  const moreBtnWidth = (measureMore as HTMLElement)?.offsetWidth || 76
  const gap = 8 // 按钮间距

  const widths: number[] = []
  measureItems.forEach((el) => {
    widths.push((el as HTMLElement).offsetWidth)
  })

  const total = activeActions.value.length
  if (total === 0) {
    visibleCount.value = 0
    return
  }

  // 1. 如果所有按钮都能直接放下（无需“更多”按钮）
  let totalAllWidth = 0
  for (let i = 0; i < total; i++) {
    totalAllWidth += widths[i] + (i > 0 ? gap : 0)
  }

  if (totalAllWidth <= containerWidth) {
    visibleCount.value = total
    return
  }

  // 2. 需要“更多”按钮，从多到少试探能放几个
  let currentWidth = moreBtnWidth
  let fitCount = 0

  for (let i = 0; i < total; i++) {
    const itemWidth = widths[i] + gap
    if (currentWidth + itemWidth <= containerWidth) {
      currentWidth += itemWidth
      fitCount++
    } else {
      break
    }
  }

  visibleCount.value = Math.max(fitCount, props.minVisible)
}

function handleResize() {
  calculateLayout()
}

watch(
  () => [props.actions, activeActions.value.map(a => a.label + a.disabled)],
  () => {
    nextTick(() => {
      calculateLayout()
    })
  },
  { deep: true }
)

onMounted(() => {
  nextTick(() => {
    calculateLayout()
    if (containerRef.value && typeof ResizeObserver !== 'undefined') {
      resizeObserver = new ResizeObserver(() => {
        handleResize()
      })
      resizeObserver.observe(containerRef.value)
    }
  })
})

onBeforeUnmount(() => {
  if (resizeObserver) {
    resizeObserver.disconnect()
    resizeObserver = null
  }
})
</script>

<style scoped lang="less">
.responsive-actions-container {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 1;
  min-width: 0;
  justify-content: flex-end;
  position: relative;
}

.action-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  white-space: nowrap;
  flex-shrink: 0;
}

.more-btn {
  .dropdown-arrow {
    font-size: 10px;
    margin-left: 2px;
  }
}

.menu-item-content {
  display: flex;
  align-items: center;
  gap: 8px;

  .item-icon {
    font-size: 14px;
  }
}

/* 隐藏测量槽：用于精确测量 DOM 尺寸，脱离文档流不可见 */
.measure-slot {
  position: absolute;
  top: -9999px;
  left: -9999px;
  visibility: hidden;
  pointer-events: none;
  display: flex;
  gap: 8px;
  white-space: nowrap;
}
</style>

