<script setup lang="ts">
/**
 * AI 用例工坊（/testing/ai-studio）
 *
 * v2.6 收口设计：将原左侧 5 个菜单收拢为清爽 4-Tab 工作区：
 * - generate: AI 用例生成
 * - review:   AI 用例评审
 * - docs:     需求文档管理
 * - history:  任务历史（内切 生成记录 / 评审记录）
 * 原 /ai/documents、/ai/generate、/ai/review、/ai/records、/ai/review-records 路由 100% 保持直达兼容。
 */
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  ThunderboltOutlined,
  AuditOutlined,
  FolderOpenOutlined,
  HistoryOutlined,
  RobotOutlined,
} from '@ant-design/icons-vue'
import AIGenerate from '@/modules/test-management/views/ai-gen/AIGenerate.vue'
import AIReview from '@/modules/test-management/views/ai-gen/AIReview.vue'
import DocumentManager from '@/modules/test-management/views/ai-gen/DocumentManager.vue'
import GenerationRecords from '@/modules/test-management/views/ai-gen/GenerationRecords.vue'
import ReviewRecords from '@/modules/test-management/views/ai-gen/ReviewRecords.vue'
import { useUserStore } from '@/stores/user'

const route = useRoute()
const router = useRouter()
const userStore = useUserStore()

const VALID_TABS = ['generate', 'review', 'docs', 'history'] as const
type StudioTab = (typeof VALID_TABS)[number]

const activeTab = ref<StudioTab>('generate')
const historySubTab = ref<'gen' | 'review'>('gen')

function syncFromQuery() {
  const qTab = String(route.query.tab || '').toLowerCase() as StudioTab
  if (VALID_TABS.includes(qTab)) {
    activeTab.value = qTab
  }
  const qSub = String(route.query.sub || '').toLowerCase()
  if (qSub === 'review' || qSub === 'gen') {
    historySubTab.value = qSub
  }
}

syncFromQuery()
watch(() => route.query, syncFromQuery, { deep: true })

function onTabChange(key: string) {
  activeTab.value = key as StudioTab
  router.replace({ query: { ...route.query, tab: key } })
}

const canGenerate = computed(() => userStore.hasPermission('ai:generate:view'))
const canReview = computed(() => userStore.hasPermission('ai:review:view'))
const canDocs = computed(() => userStore.hasPermission('ai:docs:view'))
const canRecords = computed(
  () => userStore.hasPermission('ai:records:view') || userStore.hasPermission('ai:review_records:view')
)
</script>

<template>
  <div class="ai-studio-page">
    <div class="studio-header">
      <div class="studio-title">
        <RobotOutlined class="studio-icon" />
        <div>
          <h2>AI 用例工坊</h2>
          <p class="studio-desc">需求文档解析 → AI 生成结构化用例 → AI 评审 → 一键采纳入库</p>
        </div>
      </div>
      <div class="studio-actions">
        <a-button @click="router.push('/cases/list')">前往用例库</a-button>
      </div>
    </div>

    <a-tabs :active-key="activeTab" type="card" class="studio-tabs" @change="(k: any) => onTabChange(String(k))">
      <a-tab-pane v-if="canGenerate" key="generate">
        <template #tab><ThunderboltOutlined /> AI 用例生成</template>
        <AIGenerate v-if="activeTab === 'generate'" />
      </a-tab-pane>

      <a-tab-pane v-if="canReview" key="review">
        <template #tab><AuditOutlined /> AI 用例评审</template>
        <AIReview v-if="activeTab === 'review'" />
      </a-tab-pane>

      <a-tab-pane v-if="canDocs" key="docs">
        <template #tab><FolderOpenOutlined /> 需求文档</template>
        <DocumentManager v-if="activeTab === 'docs'" />
      </a-tab-pane>

      <a-tab-pane v-if="canRecords" key="history">
        <template #tab><HistoryOutlined /> 任务历史</template>
        <div class="history-switcher">
          <a-segmented
            v-model:value="historySubTab"
            :options="[
              { label: '生成记录', value: 'gen' },
              { label: '评审记录', value: 'review' },
            ]"
          />
        </div>
        <GenerationRecords v-if="activeTab === 'history' && historySubTab === 'gen'" />
        <ReviewRecords v-if="activeTab === 'history' && historySubTab === 'review'" />
      </a-tab-pane>
    </a-tabs>
  </div>
</template>

<style scoped>
.ai-studio-page {
  padding: 16px 20px;
}
.studio-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 14px;
  gap: 12px;
  flex-wrap: wrap;
}
.studio-title {
  display: flex;
  align-items: center;
  gap: 12px;
}
.studio-icon {
  font-size: 24px;
  color: #1677ff;
}
.studio-title h2 {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
}
.studio-desc {
  margin: 2px 0 0;
  font-size: 12px;
  opacity: 0.7;
}
.history-switcher {
  margin-bottom: 12px;
}
</style>
