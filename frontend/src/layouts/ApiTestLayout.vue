<template>
  <div class="api-test-layout">
    <!-- 左侧常驻空间窄书签栏（在资产/调试/场景/计划/环境间切换时物理静止） -->
    <SpaceBookmarkBar v-if="showSpaceRail" />

    <!-- 右侧子模块内容区 -->
    <div
      class="api-test-main"
      :class="{
        'is-flush': isFlushLayout,
      }"
    >
      <router-view v-slot="{ Component }">
        <component :is="Component" :key="route.fullPath" />
      </router-view>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import SpaceBookmarkBar from '@/components/common/SpaceBookmarkBar.vue'

const route = useRoute()

const showSpaceRail = computed(() => !!route.meta?.showSpaceRail)
const isFlushLayout = computed(() => !!route.meta?.flushLayout)
</script>

<style scoped lang="less">
.api-test-layout {
  display: flex;
  flex-direction: row;
  flex: 1;
  min-height: 0;
  /* 抵消 MainLayout .content 的 24px 内边距，使左侧空间书签栏顶天立地贴合外框边缘 */
  margin: -24px;
  height: calc(100% + 48px);
  width: calc(100% + 48px);
  overflow: hidden;
}

.api-test-main {
  flex: 1;
  min-width: 0;
  height: 100%;
  padding: 24px;
  overflow: hidden;
  display: flex;
  flex-direction: column;

  /* 接口资产页自带左侧资产树侧边栏，无需外层内边距，使其紧挨空间书签栏 */
  &.is-flush {
    padding: 0;
  }
}
</style>

