<script setup lang="ts">
/**
 * 两轮次精准 Diff 对比抽屉：
 * - 自动选择同计划同端上一轮（或手动切换基线轮次）
 * - 顶部四类关键指标卡，回归失败（regression）标红置顶
 * - 支持直接在回归失败行点击一键提缺陷
 */
import { computed, ref, watch } from 'vue'
import { message } from 'ant-design-vue'
import { tmSuiteApi } from '@/api/testManagementApi'

const props = defineProps<{
  open: boolean
  suiteId: string
  candidateSuites?: Array<{ id: string; name: string; round_no?: number; platform_type?: string }>
}>()

const emit = defineEmits<{
  (e: 'update:open', val: boolean): void
  (e: 'create-defect', item: any): void
}>()

const loading = ref(false)
const baseSuiteId = ref<string | undefined>(undefined)
const diffData = ref<any>(null)
const typeFilter = ref<string>('all')

async function loadCompare() {
  if (!props.suiteId) return
  loading.value = true
  try {
    diffData.value = await tmSuiteApi.compareRounds(props.suiteId, baseSuiteId.value)
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '获取两轮次对比失败')
  } finally {
    loading.value = false
  }
}

watch(
  () => props.suiteId,
  () => {
    baseSuiteId.value = undefined
  }
)

watch(
  () => props.open,
  (val) => {
    if (val) {
      typeFilter.value = 'all'
      loadCompare()
    }
  }
)

const filteredItems = computed(() => {
  const list = diffData.value?.items || []
  if (typeFilter.value === 'all') return list
  return list.filter((x: any) => x.diff_type === typeFilter.value)
})

const diffTagMap: Record<string, { color: string; label: string }> = {
  regression: { color: 'red', label: '🔥 回归失败' },
  fixed: { color: 'green', label: '✅ 已修复' },
  snapshot_changed: { color: 'purple', label: '📝 用例改版' },
  changed: { color: 'orange', label: '🔄 结果变化' },
  new: { color: 'blue', label: '➕ 新增用例' },
  removed: { color: 'default', label: '➖ 已移除' },
  incomparable: { color: 'gold', label: '⚠ 不可比' },
  unchanged: { color: 'default', label: '无变化' },
}

const statusLabelMap: Record<string, string> = {
  pass: '通过',
  fail: '失败',
  blocked: '阻塞',
  na: '不适用',
  deprecated: '已废弃',
  not_executed: '未执行',
}
</script>

<template>
  <a-drawer
    :open="open"
    title="两轮次精准 Diff 对比"
    width="860px"
    @close="emit('update:open', false)"
  >
    <div class="compare-toolbar">
      <div class="pair-info">
        <span>当前轮次：<b>{{ diffData?.current_suite?.name || '-' }}</b></span>
        <span class="vs">VS</span>
        <a-select
          v-model:value="baseSuiteId"
          placeholder="自动匹配上一轮"
          style="width: 260px"
          allow-clear
          @change="loadCompare"
        >
          <a-select-option
            v-for="s in (candidateSuites || []).filter((x) => x.id !== suiteId)"
            :key="s.id"
            :value="s.id"
          >
            R{{ s.round_no || 1 }} · {{ s.name }}
          </a-select-option>
        </a-select>
      </div>
      <a-button size="small" :loading="loading" @click="loadCompare">刷新对比</a-button>
    </div>

    <a-spin :spinning="loading">
      <a-empty
        v-if="!loading && !diffData?.base_suite"
        description="当前轮次没有找到可对比的上一轮基线（可在上方手动选择一个对比轮次）"
      />
      <template v-else-if="diffData?.base_suite">
        <div class="summary-bar">
          <div class="sum-chip danger" :class="{ active: typeFilter === 'regression' }" @click="typeFilter = typeFilter === 'regression' ? 'all' : 'regression'">
            <span>回归失败</span>
            <strong>{{ diffData.summary?.regression || 0 }}</strong>
          </div>
          <div class="sum-chip success" :class="{ active: typeFilter === 'fixed' }" @click="typeFilter = typeFilter === 'fixed' ? 'all' : 'fixed'">
            <span>已修复</span>
            <strong>{{ diffData.summary?.fixed || 0 }}</strong>
          </div>
          <div class="sum-chip purple" :class="{ active: typeFilter === 'snapshot_changed' }" @click="typeFilter = typeFilter === 'snapshot_changed' ? 'all' : 'snapshot_changed'">
            <span>用例改版</span>
            <strong>{{ diffData.summary?.snapshot_changed || 0 }}</strong>
          </div>
          <div class="sum-chip blue" :class="{ active: typeFilter === 'new' }" @click="typeFilter = typeFilter === 'new' ? 'all' : 'new'">
            <span>新增</span>
            <strong>{{ diffData.summary?.new || 0 }}</strong>
          </div>
          <div class="sum-chip" :class="{ active: typeFilter === 'removed' }" @click="typeFilter = typeFilter === 'removed' ? 'all' : 'removed'">
            <span>移除</span>
            <strong>{{ diffData.summary?.removed || 0 }}</strong>
          </div>
          <div class="sum-chip warn" :class="{ active: typeFilter === 'incomparable' }" @click="typeFilter = typeFilter === 'incomparable' ? 'all' : 'incomparable'">
            <span>不可比</span>
            <strong>{{ diffData.summary?.incomparable || 0 }}</strong>
          </div>
          <a-button v-if="typeFilter !== 'all'" type="link" size="small" @click="typeFilter = 'all'">查看全部</a-button>
        </div>

        <a-table
          :data-source="filteredItems"
          :row-key="(r: any) => String(r.suite_case_id || r.case_id || `${r.diff_type}-${r.case_number}-${r.title}`)"
          size="small"
          :pagination="{ pageSize: 15 }"
        >
          <a-table-column title="变化类型" data-index="diff_type" :width="115">
            <template #default="{ text }">
              <a-tag :color="diffTagMap[text]?.color || 'default'">
                {{ diffTagMap[text]?.label || text }}
              </a-tag>
            </template>
          </a-table-column>
          <a-table-column title="编号" data-index="case_number" :width="115" />
          <a-table-column title="用例标题" data-index="title" :ellipsis="true" />
          <a-table-column title="基线结果" data-index="base_status" :width="90">
            <template #default="{ text }">{{ statusLabelMap[text] || text || '-' }}</template>
          </a-table-column>
          <a-table-column title="本轮结果" data-index="current_status" :width="90">
            <template #default="{ text }">{{ statusLabelMap[text] || text || '-' }}</template>
          </a-table-column>
          <a-table-column title="操作" :width="90">
            <template #default="{ record }">
              <a-button
                v-if="record.diff_type === 'regression'"
                type="link"
                danger
                size="small"
                @click="emit('create-defect', record)"
              >
                提缺陷
              </a-button>
            </template>
          </a-table-column>
        </a-table>
      </template>
    </a-spin>
  </a-drawer>
</template>

<style scoped>
.compare-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 14px;
  gap: 10px;
}
.pair-info {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.vs {
  font-weight: 700;
  opacity: 0.6;
}
.summary-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 14px;
  align-items: center;
}
.sum-chip {
  padding: 6px 12px;
  border-radius: 8px;
  border: 1px solid rgba(140, 149, 159, 0.28);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
}
.sum-chip.active {
  box-shadow: 0 0 0 2px #1677ff;
}
.sum-chip.danger {
  border-color: rgba(255, 77, 79, 0.45);
  background: rgba(255, 77, 79, 0.08);
  color: #ff4d4f;
}
.sum-chip.success {
  border-color: rgba(82, 196, 26, 0.45);
  background: rgba(82, 196, 26, 0.08);
  color: #52c41a;
}
.sum-chip.purple {
  border-color: rgba(114, 46, 209, 0.45);
  background: rgba(114, 46, 209, 0.08);
  color: #b37feb;
}
.sum-chip.blue {
  border-color: rgba(22, 119, 255, 0.45);
  background: rgba(22, 119, 255, 0.08);
  color: #4096ff;
}
.sum-chip.warn {
  border-color: rgba(250, 173, 20, 0.45);
  background: rgba(250, 173, 20, 0.08);
  color: #faad14;
}
</style>
