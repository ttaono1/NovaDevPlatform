<script setup lang="ts">
/**
 * 多项目组合路线图（Portfolio Roadmap）与成员工作负载热力图（Workload Heatmap）
 *
 * 复用设计（v2.4）：
 * - 在 ProjectList.vue 中承载「路线图」与「负载热力图」两个全局视角（严格排除 archived/terminated 项目）
 * - 在 ProjectMasterGantt.vue 中传入 projectId 承载单项目「人员负载视图」
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { message } from 'ant-design-vue'
import { FullscreenExitOutlined, FullscreenOutlined, LinkOutlined, ReloadOutlined, WarningOutlined } from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import { projectWorkspaceApi } from '@/modules/projects/api/projectApi'

const props = defineProps<{
  mode: 'roadmap' | 'workload'
  projectId?: string
}>()

const router = useRouter()
const loading = ref(false)
const roadmap = ref<any | null>(null)
const workload = ref<any | null>(null)
const isFullscreen = ref(false)

// 跨项目依赖弹窗
const depModalOpen = ref(false)
const depForm = ref({ source_project_id: undefined as string | undefined, target_project_id: undefined as string | undefined })

const DAY_W = 18

async function loadData() {
  loading.value = true
  try {
    if (props.mode === 'roadmap') {
      roadmap.value = await projectWorkspaceApi.getPortfolioRoadmap()
    } else {
      workload.value = await projectWorkspaceApi.getPortfolioWorkload(
        props.projectId ? { project_id: props.projectId } : undefined
      )
    }
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '加载组合视图失败')
  } finally {
    loading.value = false
  }
}

async function handleCreateDep() {
  if (!depForm.value.source_project_id || !depForm.value.target_project_id) {
    message.warning('请选择前置项目与受影响项目')
    return
  }
  try {
    await projectWorkspaceApi.createCrossProjectDep({
      source_project_id: depForm.value.source_project_id,
      target_project_id: depForm.value.target_project_id,
      relation_type: 'blocks',
    })
    message.success('已建立跨项目依赖')
    depModalOpen.value = false
    await loadData()
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '创建依赖失败')
  }
}

const timelineDays = computed(() => {
  if (!roadmap.value) return []
  const s = dayjs(roadmap.value.range_start)
  const e = dayjs(roadmap.value.range_end)
  const diff = Math.min(Math.max(e.diff(s, 'day') + 1, 30), 210)
  const out: Array<{ iso: string; label: string; isMonday: boolean; isToday: boolean }> = []
  for (let i = 0; i < diff; i++) {
    const d = s.add(i, 'day')
    const iso = d.format('YYYY-MM-DD')
    out.push({ iso, label: d.format('M/D'), isMonday: d.day() === 1, isToday: iso === roadmap.value.today })
  }
  return out
})

const totalWidth = computed(() => timelineDays.value.length * DAY_W)

function dateX(iso?: string | null) {
  if (!iso || !roadmap.value) return 0
  return Math.max(0, dayjs(iso).diff(dayjs(roadmap.value.range_start), 'day') * DAY_W)
}

function barStyle(p: any) {
  const left = dateX(p.planned_start)
  const right = dateX(p.planned_end)
  const width = Math.max(DAY_W * 2, right - left + DAY_W)
  const bg = p.health_status === 'red' ? '#ef4444' : p.health_status === 'yellow' ? '#f59e0b' : '#2563eb'
  return { left: `${left}px`, width: `${width}px`, background: bg }
}

const todayLeft = computed(() => (roadmap.value ? dateX(roadmap.value.today) : -1))

const projectNameById = computed(() => {
  const m: Record<string, string> = {}
  for (const p of roadmap.value?.projects || []) m[p.id] = p.name
  return m
})

function baselineStyle(p: any) {
  if (!p.baseline_end || !p.planned_start) return null
  const left = dateX(p.planned_start)
  const right = dateX(p.baseline_end)
  const width = Math.max(DAY_W, right - left + DAY_W)
  return { left: `${left}px`, width: `${width}px` }
}

function heatBg(cell: any) {
  if (!cell || !cell.total_items) return 'rgba(255, 255, 255, 0.02)'
  if (cell.open_p0_p1 > 0 || cell.total_items >= 5) return 'rgba(239, 68, 68, 0.24)'
  if (cell.total_items >= 3) return 'rgba(245, 158, 11, 0.2)'
  return 'rgba(37, 99, 235, 0.22)'
}

function onPortfolioKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape' && isFullscreen.value) {
    isFullscreen.value = false
  }
}

watch(() => [props.mode, props.projectId], loadData)
onMounted(() => {
  window.addEventListener('keydown', onPortfolioKeydown)
  loadData()
})
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onPortfolioKeydown)
})

defineExpose({ reload: loadData })
</script>

<template>
  <div class="portfolio-panel" :class="{ 'is-fullscreen': isFullscreen }">
    <!-- ==================== 1. 多项目组合路线图 ==================== -->
    <template v-if="mode === 'roadmap'">
      <div class="pp-toolbar">
        <div class="pp-title">
          多项目组合路线图（仅展示活跃与规划中项目，共 {{ roadmap?.projects?.length || 0 }} 个）
        </div>
        <a-space>
          <a-button size="small" @click="depModalOpen = true"><LinkOutlined /> 添加跨项目依赖</a-button>
          <a-button size="small" @click="isFullscreen = !isFullscreen">
            <template #icon>
              <FullscreenExitOutlined v-if="isFullscreen" />
              <FullscreenOutlined v-else />
            </template>
          </a-button>
          <a-button size="small" @click="loadData"><ReloadOutlined /></a-button>
        </a-space>
      </div>

      <div v-if="roadmap?.dependencies?.length" class="dep-strip">
        <span style="font-weight: 600; font-size: 12px; color: rgba(255,255,255,0.72)">跨项目依赖链：</span>
        <a-tag v-for="d in roadmap.dependencies" :key="d.id" color="purple">
          {{ projectNameById[d.source_project_id] || d.source_project_id.slice(0, 8) }} → 阻塞 →
          {{ projectNameById[d.target_project_id] || d.target_project_id.slice(0, 8) }}
        </a-tag>
      </div>

      <a-spin :spinning="loading">
        <a-empty v-if="!roadmap?.projects?.length" description="暂无活跃项目" />
        <div v-else class="rm-container">
          <div class="rm-inner" :style="{ width: `${230 + totalWidth}px` }">
            <div class="rm-header">
              <div class="rm-left-col head">项目 / 进度</div>
              <div class="rm-days" :style="{ width: `${totalWidth}px` }">
                <div
                  v-for="d in timelineDays"
                  :key="d.iso"
                  class="rm-day-cell"
                  :class="{ today: d.isToday }"
                  :style="{ width: `${DAY_W}px` }"
                >
                  <span v-if="d.isMonday || d.isToday">{{ d.label }}</span>
                </div>
              </div>
            </div>

            <div v-for="p in roadmap.projects" :key="p.id" class="rm-row">
              <div class="rm-left-col" @click="router.push(`/management/projects/${p.id}?tab=plan`)">
                <div class="rm-pname">
                  <span class="dot" :class="p.health_status" />
                  <strong>{{ p.name }}</strong>
                </div>
                <div class="rm-pmeta">{{ p.code }} · {{ p.progress_pct }}% · {{ p.owner_name || '-' }}</div>
              </div>
              <div class="rm-track" :style="{ width: `${totalWidth}px` }">
                <div v-if="todayLeft >= 0" class="today-line" :style="{ left: `${todayLeft}px` }" />
                <div class="rm-bar" :style="barStyle(p)" @click="router.push(`/management/projects/${p.id}?tab=plan`)">
                  <span class="rm-bar-txt">{{ p.name }} ({{ p.progress_pct }}%)</span>
                </div>
                <div v-if="baselineStyle(p)" class="rm-baseline" :style="baselineStyle(p)!" :title="`锁定基线：${p.baseline_end}`" />
                <a-tooltip
                  v-for="m in p.milestones || []"
                  :key="m.id"
                  :title="`${m.name} (${m.planned_end || '-'}) · ${m.status}`"
                >
                  <div
                    v-if="m.planned_end"
                    class="ms-diamond"
                    :class="m.status"
                    :style="{ left: `${dateX(m.planned_end)}px` }"
                  />
                </a-tooltip>
              </div>
            </div>
          </div>
        </div>
      </a-spin>

      <a-modal v-model:open="depModalOpen" title="添加跨项目阻塞依赖" @ok="handleCreateDep">
        <a-form layout="vertical">
          <a-form-item label="前置项目（上游）">
            <a-select v-model:value="depForm.source_project_id" show-search option-filter-prop="label">
              <a-select-option v-for="p in roadmap?.projects || []" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
            </a-select>
          </a-form-item>
          <a-form-item label="受影响项目（下游）">
            <a-select v-model:value="depForm.target_project_id" show-search option-filter-prop="label">
              <a-select-option v-for="p in roadmap?.projects || []" :key="p.id" :value="p.id" :label="p.name">{{ p.name }}</a-select-option>
            </a-select>
          </a-form-item>
        </a-form>
      </a-modal>
    </template>

    <!-- ==================== 2. 人员负载热力图 ==================== -->
    <template v-else>
      <div class="pp-toolbar">
        <div class="pp-title">
          成员工作负载热力图（实时聚合活跃项目里程碑 / 研发与测试任务 / 待测用例与预估工时 / P0-P1 缺陷）
          <a-tag v-if="workload?.overload_count > 0" color="red" style="margin-left: 8px">
            <WarningOutlined /> {{ workload.overload_count }} 人高负荷预警
          </a-tag>
        </div>
        <a-button size="small" @click="loadData"><ReloadOutlined /></a-button>
      </div>

      <a-spin :spinning="loading">
        <a-empty v-if="!workload?.members?.length" description="暂无活跃项目成员负载数据" />
        <div v-else class="wl-table-wrap">
          <table class="wl-table">
            <thead>
              <tr>
                <th style="width: 155px">成员</th>
                <th style="width: 86px">负荷等级</th>
                <th style="width: 68px">里程碑</th>
                <th style="width: 72px">开放任务</th>
                <th style="width: 96px">待测用例</th>
                <th style="width: 86px">预估总工时</th>
                <th style="width: 88px">缺陷(P0/P1)</th>
                <th v-for="p in workload.projects || []" :key="p.id" style="min-width: 128px">
                  <a @click="router.push(`/management/projects/${p.id}`)">{{ p.name }}</a>
                </th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="m in workload.members" :key="m.user.id">
                <td>
                  <strong>{{ m.user.full_name }}</strong>
                  <div style="font-size: 11px; color: #94a3b8">{{ m.user.username }}</div>
                </td>
                <td>
                  <a-tag :color="m.load_level === 'overload' ? 'red' : m.load_level === 'busy' ? 'orange' : 'green'">
                    {{ m.load_level === 'overload' ? '高负荷' : m.load_level === 'busy' ? '较饱和' : '正常' }}
                  </a-tag>
                </td>
                <td>{{ m.open_milestones }}</td>
                <td><strong>{{ m.open_tasks }}</strong></td>
                <td>
                  <span>{{ m.pending_cases || 0 }}</span>
                  <span v-if="m.pending_self_tests" style="font-size: 11px; color: #a78bfa"> (+{{ m.pending_self_tests }}待验)</span>
                </td>
                <td>
                  {{ m.estimate_hours }}h
                  <span v-if="m.testing_hours > 0" style="font-size: 11px; color: #94a3b8"> (测{{ m.testing_hours }}h)</span>
                </td>
                <td>
                  {{ m.open_defects }}
                  <span v-if="m.open_p0_p1 > 0" style="color: #dc2626; font-weight: 600">({{ m.open_p0_p1 }})</span>
                </td>
                <td
                  v-for="p in workload.projects || []"
                  :key="p.id"
                  class="heat-cell"
                  :style="{ background: heatBg(m.by_project?.[p.id]) }"
                >
                  <template v-if="m.by_project?.[p.id]?.total_items">
                    <span>{{ m.by_project[p.id].open_tasks }}任 / {{ m.by_project[p.id].open_defects }}缺</span>
                    <span v-if="m.by_project[p.id].pending_cases"> / {{ m.by_project[p.id].pending_cases }}测</span>
                    <span v-if="m.by_project[p.id].open_milestones"> / {{ m.by_project[p.id].open_milestones }}点</span>
                  </template>
                  <span v-else style="color: #cbd5e1">-</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </a-spin>
    </template>
  </div>
</template>

<style scoped>
.portfolio-panel {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 4px 0 12px;
  overflow-y: auto;
}
.portfolio-panel.is-fullscreen {
  position: fixed;
  inset: 0;
  z-index: 900;
  background: #141414;
  padding: 16px;
}
.pp-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  background: #1f1f1f;
  padding: 10px 14px;
  border-radius: 10px;
  border: 1px solid #303030;
}
.pp-title {
  font-weight: 600;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.92);
}
.dep-strip {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  background: rgba(147, 51, 234, 0.14);
  border: 1px solid rgba(168, 85, 247, 0.35);
  border-radius: 8px;
  padding: 6px 12px;
}
.rm-container {
  background: #1f1f1f;
  border: 1px solid #303030;
  border-radius: 10px;
  overflow: auto;
  max-height: 620px;
}
.rm-inner {
  min-width: 100%;
}
.rm-header,
.rm-row {
  display: flex;
  border-bottom: 1px solid #2b2b2b;
}
.rm-header {
  position: sticky;
  top: 0;
  z-index: 5;
  background: #262626;
}
.rm-left-col {
  position: sticky;
  left: 0;
  z-index: 4;
  width: 230px;
  flex-shrink: 0;
  padding: 8px 12px;
  border-right: 1px solid #303030;
  cursor: pointer;
  background: #1f1f1f;
  color: rgba(255, 255, 255, 0.9);
}
.rm-left-col:hover {
  background: #262626;
}
.rm-left-col.head {
  z-index: 6;
  font-weight: 600;
  font-size: 12px;
  background: #262626;
  color: rgba(255, 255, 255, 0.72);
}
.rm-pname {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
}
.rm-pmeta {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.5);
  margin-top: 2px;
}
.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #10b981;
  flex-shrink: 0;
}
.dot.yellow {
  background: #f59e0b;
}
.dot.red {
  background: #ef4444;
}
.rm-days {
  display: flex;
  background: #262626;
  height: 34px;
  align-items: center;
  flex-shrink: 0;
}
.rm-day-cell {
  font-size: 10px;
  color: rgba(255, 255, 255, 0.55);
  text-align: center;
  border-right: 1px dashed #303030;
  flex-shrink: 0;
}
.rm-day-cell.today {
  color: #f87171;
  font-weight: 700;
}
.rm-track {
  position: relative;
  height: 54px;
  flex-shrink: 0;
}
.today-line {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 2px;
  background: #ef4444;
  opacity: 0.75;
  z-index: 2;
}
.rm-bar {
  position: absolute;
  top: 10px;
  height: 24px;
  border-radius: 6px;
  color: #fff;
  font-size: 11px;
  padding: 0 8px;
  display: flex;
  align-items: center;
  cursor: pointer;
  overflow: hidden;
  white-space: nowrap;
  z-index: 1;
}
.rm-bar-txt {
  text-overflow: ellipsis;
  overflow: hidden;
}
.rm-baseline {
  position: absolute;
  top: 37px;
  height: 2px;
  border-bottom: 2px dashed rgba(255, 255, 255, 0.45);
  z-index: 1;
}
.ms-diamond {
  position: absolute;
  top: 39px;
  width: 9px;
  height: 9px;
  transform: rotate(45deg);
  background: #60a5fa;
  border: 1px solid #141414;
  z-index: 3;
}
.ms-diamond.completed {
  background: #10b981;
}
.ms-diamond.delayed {
  background: #ef4444;
}
.wl-table-wrap {
  background: #1f1f1f;
  border: 1px solid #303030;
  border-radius: 10px;
  overflow: auto;
}
.wl-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.88);
}
.wl-table th,
.wl-table td {
  padding: 8px 10px;
  border-bottom: 1px solid #2b2b2b;
  border-right: 1px solid #2b2b2b;
  text-align: left;
}
.wl-table th {
  background: #262626;
  font-weight: 600;
  font-size: 12px;
  color: rgba(255, 255, 255, 0.72);
}
.heat-cell {
  font-size: 12px;
  text-align: center !important;
  color: rgba(255, 255, 255, 0.9);
}
</style>
