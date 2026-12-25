<template>
  <!-- 看板卡片 -->
  <div
    class="kanban-card"
    :class="{ 'is-dragging': isDragging }"
    @click.stop="$emit('open-detail', defect)"
  >
    <!-- 顶部：编号 + 严重程度 -->
    <div class="card-top">
      <span class="card-num">{{ defect.defect_num }}</span>
      <a-tag :color="getSeverityColor(defect.severity)" size="small" class="card-severity">
        {{ defect.severity }}
      </a-tag>
    </div>

    <!-- 标题 -->
    <div class="card-title">{{ defect.title }}</div>

    <!-- 模块 -->
    <div v-if="defect.module" class="card-module">
      <span class="module-label">
        {{ defect.module?.parent?.name ? `${defect.module.parent.name}-${defect.module.name}` : defect.module.name }}
      </span>
    </div>

    <!-- 底部：责任人 + 项目 + 附件图标 -->
    <div class="card-bottom">
      <div class="card-assignees">
        <a-avatar-group :maxCount="3" size="small">
          <a-tooltip
            v-for="u in (defect.assignees || [])"
            :key="u.id"
            :title="u.full_name || u.username"
          >
            <a-avatar :size="22" class="assignee-avatar">
              {{ (u.full_name || u.username || '?')[0].toUpperCase() }}
            </a-avatar>
          </a-tooltip>
        </a-avatar-group>
        <span v-if="!defect.assignees?.length" class="no-assignee">未指派</span>
      </div>
      <div class="card-icons">
        <a-tooltip v-if="defect.attachments?.length > 0" title="包含附件">
          <PaperClipOutlined class="card-icon" />
        </a-tooltip>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { PaperClipOutlined } from '@ant-design/icons-vue'
import type { Defect, DefectSeverity } from '../api/defectApi'

const props = defineProps<{
  defect: Defect
  severities: DefectSeverity[]
  isDragging?: boolean
}>()

defineEmits<{
  'open-detail': [defect: Defect]
}>()

function getSeverityColor(sevName: string) {
  const sev = props.severities.find(s => s.name === sevName)
  return sev ? sev.color : 'default'
}
</script>

<style scoped>
.kanban-card {
  background: rgba(255, 255, 255, 0.06);
  border: 1px solid rgba(255, 255, 255, 0.08);
  border-radius: 8px;
  padding: 12px;
  cursor: pointer;
  transition: all 0.2s ease;
  display: flex;
  flex-direction: column;
  gap: 8px;
  user-select: none;
}

.kanban-card:hover {
  background: rgba(255, 255, 255, 0.1);
  border-color: rgba(24, 144, 255, 0.4);
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.3);
  transform: translateY(-1px);
}

.kanban-card.is-dragging {
  opacity: 0.5;
  transform: scale(0.98);
}

.card-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.card-num {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.4);
  font-family: 'Courier New', monospace;
  flex-shrink: 0;
}

.card-severity {
  flex-shrink: 0;
  font-size: 11px;
  line-height: 1.4;
}

.card-title {
  font-size: 13px;
  color: rgba(255, 255, 255, 0.85);
  line-height: 1.5;
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 3;
  overflow: hidden;
  word-break: break-all;
}

.card-module {
  display: flex;
  align-items: center;
}

.module-label {
  font-size: 11px;
  background: rgba(24, 144, 255, 0.1);
  color: rgba(64, 169, 255, 0.9);
  padding: 1px 6px;
  border-radius: 4px;
  border: 1px solid rgba(24, 144, 255, 0.2);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 100%;
}

.card-bottom {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 4px;
}

.card-assignees {
  display: flex;
  align-items: center;
  gap: 4px;
}

.assignee-avatar {
  background: linear-gradient(135deg, #1890ff, #096dd9);
  font-size: 10px;
  font-weight: 600;
}

.no-assignee {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.25);
}

.card-icons {
  display: flex;
  align-items: center;
  gap: 6px;
}

.card-icon {
  color: rgba(255, 255, 255, 0.35);
  font-size: 12px;
}

.card-icon-count {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.35);
  margin-left: 2px;
}
</style>
