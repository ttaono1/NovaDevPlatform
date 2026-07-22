<script setup lang="ts">
/**
 * 仪表盘页面
 */
import { ref, onMounted } from 'vue'
import {
  ProjectOutlined,
  FileTextOutlined,
  PlayCircleOutlined,
  CloudServerOutlined,
} from '@ant-design/icons-vue'
import { dashboardApi } from '@/api'

const stats = ref([
  { title: '项目数', value: 0, icon: ProjectOutlined, color: '#1890ff', key: 'project_count' },
  { title: '测试用例', value: 0, icon: FileTextOutlined, color: '#52c41a', key: 'case_count' },
  { title: '今日执行', value: 0, icon: PlayCircleOutlined, color: '#faad14', key: 'execution_today' },
  { title: '通过率', value: '0%', icon: CloudServerOutlined, color: '#722ed1', key: 'pass_rate' },
])

const recentExecutions = ref<any[]>([])
const loading = ref(false)

onMounted(async () => {
  loading.value = true
  try {
    const [statsRes, recentRes] = await Promise.all([
      dashboardApi.getStats(),
      dashboardApi.getRecentExecutions()
    ])
    
    // 更新统计数据
    stats.value.forEach(s => {
      if (s.key === 'pass_rate') {
        s.value = (statsRes[s.key] || 0) + '%'
      } else {
        s.value = statsRes[s.key] || 0
      }
    })
    
    recentExecutions.value = recentRes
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
    
    <a-row :gutter="24" class="stats-row">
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
    
    <a-card title="最近执行" class="recent-card">
      <a-list :data-source="recentExecutions" :loading="loading">
        <template #renderItem="{ item }">
          <a-list-item>
            <a-list-item-meta
              :description="`执行时间: ${new Date(item.created_at).toLocaleString()}`"
            >
              <template #title>
                <a-space>
                  <span>场景 ID: {{ item.scenario_name }}</span>
                  <a-tag :color="item.status === 'completed' ? 'green' : (item.status === 'failed' ? 'red' : 'blue')">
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
    margin-bottom: 24px;
  }
}

.stats-row {
  margin-bottom: 24px;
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
  
  .stat-info {
    .stat-value {
      font-size: 24px;
      font-weight: 600;
    }
    
    .stat-title {
      color: #8c8c8c;
      font-size: 14px;
    }
  }
}

.recent-card {
  background: #1f1f1f;
}
</style>
