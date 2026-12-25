<template>
  <div class="metrics-page-wrapper">
    <div class="metrics-page">
    <div class="page-header">
      <h2 class="page-title"><BarChartOutlined /> 缺陷度量</h2>
      <a-space>
        <a-select v-model:value="projectId" placeholder="选择项目" style="width: 160px" @change="fetchAll">
          <a-select-option v-for="p in projects" :key="p.id" :value="p.id">{{ p.name }}</a-select-option>
        </a-select>
        <a-radio-group v-model:value="days" button-style="solid" @change="fetchTrend">
          <a-radio-button :value="7">7天</a-radio-button>
          <a-radio-button :value="30">30天</a-radio-button>
          <a-radio-button :value="90">90天</a-radio-button>
        </a-radio-group>
      </a-space>
    </div>

    <!-- 概览卡片 -->
    <a-row :gutter="12" class="stat-row">
      <a-col :span="4">
        <div class="stat-card">
          <div class="stat-value" style="color: #f5222d">{{ stats.total }}</div>
          <div class="stat-label">总缺陷数</div>
        </div>
      </a-col>
      <a-col :span="4">
        <div class="stat-card">
          <a-tooltip title="未关闭 = 当前状态不是「已关闭」语义的状态">
            <div class="stat-value" style="color: #fa8c16">
              {{ stats.unclosed }}
              <QuestionCircleOutlined class="info-icon" />
            </div>
          </a-tooltip>
          <div class="stat-label">未关闭</div>
        </div>
      </a-col>
      <a-col :span="4">
        <div class="stat-card">
          <a-tooltip title="已修复 = 当前处于已关闭/已完成状态且记录了解决时间的缺陷（若缺陷被重新打开，将不计入此项）">
            <div class="stat-value" style="color: #1890ff">
              {{ stats.resolved }}
              <QuestionCircleOutlined class="info-icon" />
            </div>
          </a-tooltip>
          <div class="stat-label">已修复</div>
        </div>
      </a-col>
      <a-col :span="4">
        <div class="stat-card">
          <div class="stat-value" style="color: #52c41a">{{ stats.closed }}</div>
          <div class="stat-label">已关闭</div>
        </div>
      </a-col>
      <a-col :span="4">
        <div class="stat-card">
          <a-tooltip title="严重缺陷 = 处于 P0 或 P1 级别的缺陷数量">
            <div class="stat-value" style="color: #eb2f96">
              {{ stats.serious }}
              <QuestionCircleOutlined class="info-icon" />
            </div>
          </a-tooltip>
          <div class="stat-label">严重缺陷</div>
        </div>
      </a-col>
      <a-col :span="4">
        <div class="stat-card">
          <a-tooltip title="DI (Defect Index) = Σ (缺陷严重程度权重 × 该等级下的缺陷数)。仅统计「状态字典」中勾选了「纳入 DI」的状态。可以在「严重程度」配置中修改各等级权重（如 P0=5, P1=2）。">
            <div class="stat-value" style="color: #722ed1">
              {{ stats.di_value }}
              <QuestionCircleOutlined class="info-icon" />
            </div>
          </a-tooltip>
          <div class="stat-label">DI值</div>
        </div>
      </a-col>
    </a-row>

    <!-- 图表区域 -->
    <a-row :gutter="16">
      <!-- 质量趋势折线图 -->
      <a-col :span="24">
        <div class="chart-card">
          <div class="chart-title">
            质量趋势墙（近 {{ days }} 天）
            <a-tooltip title="统计选定周期内，每天新创建的缺陷数与标记为已修复的缺陷数。">
              <QuestionCircleOutlined class="info-icon" />
            </a-tooltip>
          </div>
          <div ref="trendChartRef" class="chart-container" />
        </div>
      </a-col>

      <!-- 模块重灾区饼图 + 版本维度堆叠柱图 -->
      <a-col :span="10">
        <div class="chart-card">
          <div class="chart-title">
            模块重灾区
            <a-tooltip title="各功能模块下的历史累计缺陷总数分布（Top 10）。">
              <QuestionCircleOutlined class="info-icon" />
            </a-tooltip>
          </div>
          <div ref="moduleChartRef" class="chart-container" style="height: 300px" />
        </div>
      </a-col>
      <a-col :span="14">
        <div class="chart-card">
          <div class="chart-title">
            版本维度缺陷分布
            <a-tooltip title="按版本统计各状态下的缺陷分布。柱状图表示明细，折线表示该版本总缺陷数。">
              <QuestionCircleOutlined class="info-icon" />
            </a-tooltip>
          </div>
          <div ref="versionChartRef" class="chart-container" style="height: 300px" />
        </div>
      </a-col>

      <!-- 严重程度分布（未解决 vs 未关闭） -->
      <a-col :span="12">
        <div class="chart-card">
          <div class="chart-title">
            未解决问题等级分布
            <a-tooltip title="仅统计标记为「活跃/未解决」的状态在各严重等级下的分布情况。您可以在缺陷配置中自定义哪些状态属于此分类。">
              <QuestionCircleOutlined class="info-icon" />
            </a-tooltip>
          </div>
          <div ref="unclosedSeverityChartRef" class="chart-container" style="height: 300px" />
        </div>
      </a-col>
      <a-col :span="12">
        <div class="chart-card">
          <div class="chart-title">
            未关闭状态等级分布
            <a-tooltip title="统计所有尚未终态（is_closed=False）的缺陷等级分布，包含已推迟等非活跃状态。">
              <QuestionCircleOutlined class="info-icon" />
            </a-tooltip>
          </div>
          <div ref="allSeverityChartRef" class="chart-container" style="height: 300px" />
        </div>
      </a-col>
    </a-row>

    <!-- 新增：责任人分布 & 状态分布 -->
    <a-row :gutter="16" style="align-items: flex-start;">
      <a-col :span="12">
        <div class="chart-card">
          <div class="chart-title">
            未解决问题责任人分布
            <a-tooltip title="仅统计标记为「活跃/未解决」的状态在各责任人名下的分布情况。您可以在缺陷配置中自定义哪些状态属于此分类。">
              <QuestionCircleOutlined class="info-icon" />
            </a-tooltip>
          </div>
          <div ref="responsibleChartRef" class="chart-container" :style="{ height: responsibleChartHeight }" />
        </div>
      </a-col>
      <a-col :span="12">
        <div class="chart-card">
          <div class="chart-title" style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px;">
            <span>
              缺陷当前状态分布
              <a-tooltip title="统计项目下所有缺陷的实时状态分布，按配置中的排序展示。支持在右侧多选筛选需要展示的状态。">
                <QuestionCircleOutlined class="info-icon" />
              </a-tooltip>
            </span>
            <a-select
              v-model:value="selectedDisplayStatuses"
              mode="multiple"
              placeholder="筛选显示状态"
              size="small"
              style="width: 240px"
              :max-tag-count="1"
              @change="renderStatusChart"
              class="dark-select"
            >
              <a-select-option v-for="s in allStatusOptions" :key="s" :value="s">{{ s }}</a-select-option>
            </a-select>
          </div>
          <div ref="statusChartRef" class="chart-container" style="height: 300px;" />
        </div>
      </a-col>
    </a-row>
  </div>
</div>
</template>

<script setup lang="ts">
import { ref, onMounted, watch } from 'vue'
import { BarChartOutlined, QuestionCircleOutlined } from '@ant-design/icons-vue'
import * as echarts from 'echarts'
import { defectApi, defectConfigApi } from '../api/defectApi'
import { projectApi } from '@/api'
import type { Project } from '@/types'
import type { DefectState } from '../api/defectApi'

const projects = ref<Project[]>([])
const projectId = ref<string>()
const states = ref<DefectState[]>([])
const days = ref(30)

const trendChartRef = ref<HTMLElement>()
const moduleChartRef = ref<HTMLElement>()
const versionChartRef = ref<HTMLElement>()
const unclosedSeverityChartRef = ref<HTMLElement>()
const allSeverityChartRef = ref<HTMLElement>()
const responsibleChartRef = ref<HTMLElement>()
const statusChartRef = ref<HTMLElement>()

let trendChart: echarts.ECharts | null = null
let moduleChart: echarts.ECharts | null = null
let versionChart: echarts.ECharts | null = null
let unclosedSeverityChart: echarts.ECharts | null = null
let allSeverityChart: echarts.ECharts | null = null
let responsibleChart: echarts.ECharts | null = null
let statusChart: echarts.ECharts | null = null
const stats = ref({ total: 0, unclosed: 0, resolved: 0, closed: 0, serious: 0, di_value: 0 })

const selectedDisplayStatuses = ref<string[]>([])
const allStatusOptions = ref<string[]>([])
const statusDistributionRawData = ref<any[]>([])
const responsibleChartHeight = ref('300px')

async function fetchSummary() {
  if (!projectId.value) return
  const res = await defectApi.getSummary(projectId.value)
  stats.value = res as any
}

async function fetchTrend() {
  if (!projectId.value) return
  const res = await defectApi.getTrend(projectId.value, days.value) as any as any[]
  
  const dates = res.map((d: any) => d.date)
  const created = res.map((d: any) => d.created_count)
  const resolved = res.map((d: any) => d.resolved_count)

  if (!trendChart && trendChartRef.value) {
    trendChart = echarts.init(trendChartRef.value, 'dark')
  }
  trendChart?.setOption({
    backgroundColor: 'transparent',
    tooltip: { trigger: 'axis' },
    legend: { 
      data: ['新增缺陷', '已修复'], 
      top: 0,
      textStyle: { color: '#8c8c8c' }
    },
    grid: { left: '3%', right: '4%', bottom: '3%', containLabel: true },
    xAxis: { type: 'category', boundaryGap: false, data: dates },
    yAxis: { 
      type: 'value',
      minInterval: 1,
      splitLine: { lineStyle: { color: 'rgba(255,255,255,0.05)' } }
    },
    series: [
      { name: '新增缺陷', type: 'line', data: created, smooth: true, itemStyle: { color: '#f5222d' }, areaStyle: { opacity: 0.1 }, label: { show: true } },
      { name: '已修复', type: 'line', data: resolved, smooth: true, itemStyle: { color: '#52c41a' }, areaStyle: { opacity: 0.1 }, label: { show: true } },
    ],
  }, true)
}

async function fetchModuleDistribution() {
  if (!projectId.value) return
  const res = await defectApi.getModuleDistribution(projectId.value) as any as any[]

  if (!moduleChart && moduleChartRef.value) {
    moduleChart = echarts.init(moduleChartRef.value, 'dark')
  }
  moduleChart?.setOption({
    backgroundColor: 'transparent',
    tooltip: { trigger: 'item', formatter: '{b}: {c} ({d}%)' },
    legend: { orient: 'vertical', left: 'left', textStyle: { color: '#fff' } },
    series: [{
      type: 'pie',
      radius: ['40%', '70%'],
      avoidLabelOverlap: false,
      label: { show: true, formatter: '{b}: {c}' },
      emphasis: { label: { show: true, fontSize: 14, fontWeight: 'bold' } },
      data: res.map((d: any) => ({ name: d.module_name, value: d.count })),
    }],
  }, true)
}

async function fetchVersionDistribution() {
  if (!projectId.value) return
  const res = await defectApi.getVersionDistribution(projectId.value) as any as any[]

  const versions = res.map((d: any) => d.version_name)
  const allStatuses = [...new Set(res.flatMap((d: any) => Object.keys(d.status_data || {})))]

  const seriesData: any[] = allStatuses.map(status => {
    const stateObj = states.value.find(s => s.name === status)
    return {
      name: status,
      type: 'bar',
      stack: 'total',
      label: { 
        show: true, 
        position: 'inside',
        formatter: (params: any) => params.value > 0 ? params.value : ''
      },
      itemStyle: { color: stateObj?.color || '#1890ff' },
      data: res.map((d: any) => d.status_data?.[status] || 0),
    }
  })

  const totals = res.map((d: any) => Object.values(d.status_data || {}).reduce((a: any, b: any) => a + b, 0))
  seriesData.push({
    name: '总计',
    type: 'line',
    data: totals,
    label: { show: true, position: 'top', color: '#fff' },
    itemStyle: { color: '#ffec3d' }
  })

  if (!versionChart && versionChartRef.value) {
    versionChart = echarts.init(versionChartRef.value, 'dark')
  }
  versionChart?.setOption({
    backgroundColor: 'transparent',
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    legend: { 
      textStyle: { color: '#8c8c8c' }, 
      top: 0,
      right: 10
    },
    grid: { top: '18%', left: '3%', right: '4%', bottom: '5%', containLabel: true },
    xAxis: { type: 'category', data: versions },
    yAxis: { 
      type: 'value',
      minInterval: 1,
      splitLine: { lineStyle: { color: 'rgba(255,255,255,0.05)' } }
    },
    series: seriesData,
  }, true)
}

async function fetchSeverityDistributions() {
  if (!projectId.value) return
  const [unsolvedRes, unclosedRes] = await Promise.all([
    defectApi.getSeverityDistribution(projectId.value, 'unsolved'),
    defectApi.getSeverityDistribution(projectId.value, 'unclosed')
  ])

  // 未解决（活跃）严重程度
  if (!unclosedSeverityChart && unclosedSeverityChartRef.value) {
    unclosedSeverityChart = echarts.init(unclosedSeverityChartRef.value, 'dark')
  }
  unclosedSeverityChart?.setOption({
    backgroundColor: 'transparent',
    tooltip: { trigger: 'item', formatter: '{b}: {c} ({d}%)' },
    series: [{
      name: '未解决(活跃)',
      type: 'pie',
      radius: '60%',
      label: { show: true, formatter: '{b}: {c}' },
      data: unsolvedRes.map(d => ({ name: d.name, value: d.value })),
      emphasis: { itemStyle: { shadowBlur: 10, shadowOffsetX: 0, shadowColor: 'rgba(0, 0, 0, 0.5)' } }
    }]
  }, true)

  // 未关闭（非终态）严重程度
  if (!allSeverityChart && allSeverityChartRef.value) {
    allSeverityChart = echarts.init(allSeverityChartRef.value, 'dark')
  }
  allSeverityChart?.setOption({
    backgroundColor: 'transparent',
    tooltip: { trigger: 'item', formatter: '{b}: {c} ({d}%)' },
    series: [{
      name: '未关闭(非终态)',
      type: 'pie',
      radius: '60%',
      label: { show: true, formatter: '{b}: {c}' },
      data: unclosedRes.map(d => ({ name: d.name, value: d.value })),
      emphasis: { itemStyle: { shadowBlur: 10, shadowOffsetX: 0, shadowColor: 'rgba(0, 0, 0, 0.5)' } }
    }]
  }, true)
}

async function fetchResponsibleDistribution() {
  if (!projectId.value) return
  const res = await defectApi.getResponsibleDistribution(projectId.value) as any as any[]
  
  const userNames = res.map(u => u.name)
  // 动态调整图表容器高度：每个开发人员给予 36px 空间，最小 300px，确保多人时不拥挤
  const dynamicHeight = Math.max(300, userNames.length * 36)
  responsibleChartHeight.value = `${dynamicHeight}px`
  
  // 稍等 DOM 渲染完成后更新图表尺寸并渲染
  setTimeout(() => {
    if (!responsibleChart && responsibleChartRef.value) {
      responsibleChart = echarts.init(responsibleChartRef.value, 'dark')
    }
    responsibleChart?.resize()
    
    // 动态获取当前配置中标记为“活跃/未解决”的状态名
    const targetStatuses = states.value.filter(s => s.is_unsolved).map(s => s.name)
    
    const series = targetStatuses.map(status => ({
      name: status,
      type: 'bar',
      stack: 'total',
      label: { show: true },
      data: res.map(u => u.status_data[status] || 0)
    }))

    responsibleChart?.setOption({
      backgroundColor: 'transparent',
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: { textStyle: { color: '#8c8c8c' }, top: 0 },
      grid: { left: '3%', right: '4%', bottom: '3%', containLabel: true },
      xAxis: { type: 'value', minInterval: 1 },
      yAxis: { type: 'category', data: userNames },
      series: series
    }, true)
  }, 50)
}

function renderStatusChart() {
  if (!statusChart && statusChartRef.value) {
    statusChart = echarts.init(statusChartRef.value, 'dark')
  }
  
  // 根据配置中的 sort_order 排序
  const sortedRes = [...statusDistributionRawData.value].sort((a, b) => {
    const sA = states.value.find(s => s.name === a.name)
    const sB = states.value.find(s => s.name === b.name)
    return (sA?.sort_order || 0) - (sB?.sort_order || 0)
  })

  // 根据选中的状态进行过滤
  const displayData = sortedRes.filter(d => selectedDisplayStatuses.value.includes(d.name))

  statusChart?.setOption({
    backgroundColor: 'transparent',
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    grid: { left: '3%', right: '4%', bottom: '3%', containLabel: true },
    xAxis: { 
      type: 'category', 
      data: displayData.map(d => d.name),
      axisLabel: { interval: 0, rotate: 30 }
    },
    yAxis: { type: 'value', minInterval: 1 },
    series: [{
      name: '缺陷数量',
      type: 'bar',
      data: displayData.map(d => d.value),
      label: { show: true, position: 'top' },
      itemStyle: { color: '#00fa9a' }
    }]
  }, true)
}

async function fetchStatusDistribution() {
  if (!projectId.value) return
  const res = await defectApi.getStatusDistribution(projectId.value) as any as any[]
  statusDistributionRawData.value = res
  allStatusOptions.value = res.map(d => d.name)
  
  // 如果是第一次加载或者项目切换导致为空，则默认全选
  if (selectedDisplayStatuses.value.length === 0) {
    selectedDisplayStatuses.value = res.map(d => d.name)
  } else {
    // 保持目前选中的那些（过滤掉可能不存在的）
    selectedDisplayStatuses.value = selectedDisplayStatuses.value.filter(s => allStatusOptions.value.includes(s))
    // 如果过滤后全为空，重新默认全选
    if (selectedDisplayStatuses.value.length === 0) {
      selectedDisplayStatuses.value = res.map(d => d.name)
    }
  }

  renderStatusChart()
}

async function fetchAll() {
  await Promise.all([
    fetchSummary(),
    fetchTrend(), 
    fetchModuleDistribution(), 
    fetchVersionDistribution(),
    fetchSeverityDistributions(),
    fetchResponsibleDistribution(),
    fetchStatusDistribution()
  ])
}

onMounted(async () => {
  const [projRes, stateRes] = await Promise.all([
    projectApi.list(),
    defectConfigApi.getStates()
  ])
  projects.value = projRes as any as Project[]
  states.value = stateRes as any as DefectState[]

  if (projects.value.length) {
    // 优先从本地缓存获取上次选择的项目 ID
    const cachedId = localStorage.getItem('defect_metrics_project_id')
    if (cachedId && projects.value.some(p => p.id === cachedId)) {
      projectId.value = cachedId
    } else {
      projectId.value = projects.value[0].id
    }
    fetchAll()
  }

  // 监听项目切换并记录到缓存，同时重置筛选的状态以重新初始化
  watch(projectId, (newVal) => {
    if (newVal) {
      localStorage.setItem('defect_metrics_project_id', newVal)
      selectedDisplayStatuses.value = []
    }
  })

  // 响应式 resize
  window.addEventListener('resize', () => {
    trendChart?.resize()
    moduleChart?.resize()
    versionChart?.resize()
    unclosedSeverityChart?.resize()
    allSeverityChart?.resize()
    responsibleChart?.resize()
    statusChart?.resize()
  })
})
</script>

<style scoped>
.metrics-page-wrapper {
  height: calc(100vh - 120px);
  overflow-y: auto;
  padding-right: 8px; /* 为滚动条预留一点空间 */
}

.metrics-page { display: flex; flex-direction: column; gap: 16px; padding-bottom: 24px; }
.page-header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }
.page-title { margin: 0; color: #fff; font-size: 18px; font-weight: 600; display: flex; align-items: center; gap: 8px; }

.stat-row { margin-bottom: 16px; }
.stat-card {
  background: rgba(255,255,255,0.05);
  border-radius: 10px;
  padding: 20px;
  text-align: center;
  border: 1px solid rgba(255,255,255,0.08);
  transition: all 0.2s;
}
.stat-card:hover { border-color: rgba(255,255,255,0.2); transform: translateY(-2px); }
.stat-value { font-size: 28px; font-weight: 700; line-height: 1.2; display: flex; align-items: center; justify-content: center; gap: 4px; }
.info-icon { font-size: 14px; color: #8c8c8c; cursor: help; }
.stat-label { font-size: 13px; color: #8c8c8c; margin-top: 8px; }

.chart-card {
  background: rgba(255,255,255,0.04);
  border-radius: 10px;
  padding: 16px;
  border: 1px solid rgba(255,255,255,0.06);
  margin-bottom: 16px;
}
.chart-title { color: #fff; font-size: 14px; font-weight: 500; margin-bottom: 12px; }
.chart-container { height: 260px; width: 100%; }
</style>
