<script setup lang="ts">
/**
 * 仪表盘页面（融合基础 4 格统计 + 插件化仪表盘卡片 projects.overview 实时态势）
 */
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  CalendarOutlined,
  CloudServerOutlined,
  FileTextOutlined,
  FireOutlined,
  PlayCircleOutlined,
  ProjectOutlined,
  WarningOutlined,
} from '@ant-design/icons-vue'
import dayjs from 'dayjs'
import http, { dashboardApi } from '@/api'

const router = useRouter()

const stats = ref([
  { title: '项目数', value: 0, icon: ProjectOutlined, color: '#1890ff', key: 'project_count' },
  { title: '测试用例', value: 0, icon: FileTextOutlined, color: '#52c41a', key: 'case_count' },
  { title: '今日执行', value: 0, icon: PlayCircleOutlined, color: '#faad14', key: 'execution_today' },
  { title: '通过率', value: '0%', icon: CloudServerOutlined, color: '#722ed1', key: 'pass_rate' },
])

const recentExecutions = ref<any[]>([])
const widgets = ref<any[]>([])
const loading = ref(false)

const projectOverview = computed(() => {
  const w = widgets.value.find((x) => x.code === 'projects.overview')
  return w?.data || null
})

onMounted(async () => {
  loading.value = true
  try {
    const [statsRes, recentRes, widgetsRes] = await Promise.all([
      dashboardApi.getStats().catch(() => ({})),
      dashboardApi.getRecentExecutions().catch(() => []),
      http.get('/dashboard/widgets').catch(() => ({ widgets: [] })),
    ])

    stats.value.forEach((s) => {
      if (s.key === 'pass_rate') {
        s.value = (statsRes[s.key] || 0) + '%'
      } else {
        s.value = statsRes[s.key] || 0
      }
    })
    recentExecutions.value = Array.isArray(recentRes) ? recentRes : []
    widgets.value = Array.isArray((widgetsRes as any)?.widgets) ? (widgetsRes as any).widgets : []
  } catch (error) {
    console.error('Failed to fetch dashboard data:', error)
  } finally {
    loading.value = false
  }
})
</script>

<template>
  <div class="dashboard">
    <h2>仪表盘</h2>

    <a-row :gutter="20" class="stats-row">
      <a-col v-for="stat in stats" :key="stat.title" :span="6">
        <a-card class="stat-card">
          <div class="stat-icon" :style="{ background: stat.color }">
            <component :is="stat.icon" />
          </div>
          <div class="stat-info">
            <div class="stat-value">{{ stat.value }}</div>
            <div class="stat-title">{{ stat.title }}</div>
          </div>
        </a-card>
      </a-col>
    </a-row>

    <!-- 现代项目管理实时态势卡片（消费 /dashboard/widgets -> projects.overview） -->
    <a-card v-if="projectOverview" class="proj-widget-card">
      <template #title>
        <a-space>
          <ProjectOutlined style="color: #38bdf8" />
          <span>项目健康态势总览</span>
          <a-tag color="blue">活跃 {{ projectOverview.active_projects_count ?? 0 }} / 总计 {{ projectOverview.project_count ?? 0 }}</a-tag>
          <a-tag color="green">🟢 正常 {{ projectOverview.health_distribution?.green ?? 0 }}</a-tag>
          <a-tag color="orange">🟡 关注 {{ projectOverview.health_distribution?.yellow ?? 0 }}</a-tag>
          <a-tag color="red">🔴 风险 {{ projectOverview.health_distribution?.red ?? 0 }}</a-tag>
          <a-tag v-if="(projectOverview.open_high_risks || 0) > 0" color="volcano">
            <WarningOutlined /> 高优风险 {{ projectOverview.open_high_risks }}
          </a-tag>
        </a-space>
      </template>
      <template #extra>
        <a-button type="link" size="small" @click="router.push('/management/projects')">进入项目管理 →</a-button>
      </template>

      <a-row :gutter="16">
        <a-col :span="12">
          <div class="pw-sub-head"><CalendarOutlined /> 近期即将到期里程碑</div>
          <a-empty v-if="!(projectOverview.upcoming_milestones || []).length" description="暂无待到期里程碑" />
          <div v-else class="pw-list">
            <div
              v-for="m in projectOverview.upcoming_milestones"
              :key="m.id"
              class="pw-item"
              @click="router.push(`/management/projects/${m.project_id}?tab=plan&milestone=${m.id}`)"
            >
              <div class="pwi-left">
                <a-tag color="blue">{{ m.project_name }}</a-tag>
                <span class="pwi-title">{{ m.name }}</span>
              </div>
              <a-tag :color="m.days_left < 0 ? 'red' : m.days_left <= 2 ? 'orange' : 'default'">
                {{ m.days_left < 0 ? `逾期 ${Math.abs(m.days_left)} 天` : `${m.planned_end}` }}
              </a-tag>
            </div>
          </div>
        </a-col>
        <a-col :span="12">
          <div class="pw-sub-head"><FireOutlined style="color: #fb923c" /> 最新项目健康脉冲</div>
          <a-empty v-if="!(projectOverview.recent_pulses || []).length" description="暂无项目脉冲记录" />
          <div v-else class="pw-list">
            <div
              v-for="u in projectOverview.recent_pulses"
              :key="u.id"
              class="pw-item"
              @click="router.push(`/management/projects/${u.project_id}?tab=overview`)"
            >
              <div class="pwi-left">
                <a-tag :color="u.health_status === 'red' ? 'red' : u.health_status === 'yellow' ? 'orange' : 'green'">
                  {{ u.project_name }}
                </a-tag>
                <span class="pwi-title">{{ u.title }}</span>
              </div>
              <span class="pwi-time">{{ u.created_at ? dayjs(u.created_at).format('MM-DD HH:mm') : '' }}</span>
            </div>
          </div>
        </a-col>
      </a-row>
    </a-card>

    <a-card title="最近执行" class="recent-card">
      <a-list :data-source="recentExecutions" :loading="loading">
        <template #renderItem="{ item }">
          <a-list-item>
            <a-list-item-meta :description="`执行时间: ${new Date(item.created_at).toLocaleString()}`">
              <template #title>
                <a-space>
                  <span>场景 ID: {{ item.scenario_name }}</span>
                  <a-tag :color="item.status === 'completed' ? 'green' : item.status === 'failed' ? 'red' : 'blue'">
                    {{ item.status }}
                  </a-tag>
                </a-space>
              </template>
            </a-list-item-meta>
            <div>{{ item.duration_ms }}ms</div>
          </a-list-item>
        </template>
        <template v-if="recentExecutions.length === 0" #loadMore>
          <a-empty description="暂无执行记录" />
        </template>
      </a-list>
    </a-card>
  </div>
</template>

<style lang="less" scoped>
.dashboard {
  h2 {
    margin-bottom: 20px;
    color: rgba(255, 255, 255, 0.9);
  }
}

.stats-row {
  margin-bottom: 20px;
}

.proj-widget-card {
  margin-bottom: 20px;
}

.pw-sub-head {
  font-weight: 600;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.78);
  margin-bottom: 10px;
}

.pw-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.pw-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  background: rgba(255, 255, 255, 0.04);
  border: 1px solid #303030;
  border-radius: 8px;
  cursor: pointer;
  transition: border-color 0.15s;
  &:hover {
    border-color: #1677ff;
  }
}

.pwi-left {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex: 1;
}

.pwi-title {
  color: rgba(255, 255, 255, 0.88);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pwi-time {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.45);
  flex-shrink: 0;
}

.stat-card {
  :deep(.ant-card-body) {
    display: flex;
    align-items: center;
    gap: 16px;
  }

  .stat-icon {
    width: 48px;
    height: 48px;
    border-radius: 8px;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 24px;
    color: #fff;
  }

  .stat-value {
    font-size: 24px;
    font-weight: 700;
    color: rgba(255, 255, 255, 0.92);
  }

  .stat-title {
    font-size: 13px;
    color: rgba(255, 255, 255, 0.55);
  }
}
</style>
