<script setup lang="ts">
/**
 * 轮次成员负载条 + 智能一键均分（按数量均分 / 按模块聚合均分）
 */
import { ref } from 'vue'
import { message } from 'ant-design-vue'
import { TeamOutlined } from '@ant-design/icons-vue'
import { tmSuiteApi } from '@/api/testManagementApi'

const props = defineProps<{
  suiteId: string
  workload: Array<{
    user: { id: string; username: string; full_name?: string }
    total: number
    done: number
    not_executed: number
    failed: number
  }>
  unassigned?: { total: number; done: number; not_executed: number; failed: number } | null
  users: Array<{ id: string; username: string; full_name?: string }>
  activeAssigneeId?: string | null
  disabled?: boolean
}>()

const emit = defineEmits<{
  (e: 'assigned'): void
  (e: 'filter-assignee', assigneeId: string | null): void
}>()

const modalOpen = ref(false)
const submitting = ref(false)
const selectedAssignees = ref<string[]>([])
const strategy = ref<'even' | 'by_module'>('by_module')
const onlyUnassigned = ref(true)

async function handleSmartAssign() {
  if (selectedAssignees.value.length === 0) {
    message.warning('请至少选择 1 位测试执行成员')
    return
  }
  submitting.value = true
  try {
    const res = await tmSuiteApi.smartAssign(props.suiteId, {
      mode: strategy.value,
      user_ids: selectedAssignees.value,
      only_unassigned: onlyUnassigned.value,
    })
    message.success(`智能分配完成：已分配 ${res.updated_count || 0} 条用例`)
    modalOpen.value = false
    emit('assigned')
  } catch (e: any) {
    message.error(e?.response?.data?.detail || '智能分配失败')
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div class="workload-strip">
    <div class="workload-items">
      <span class="workload-label"><TeamOutlined /> 成员负载</span>
      <div
        v-for="item in workload"
        :key="item.user.id"
        class="workload-pill"
        :class="{ active: activeAssigneeId === item.user.id }"
        @click="emit('filter-assignee', item.user.id)"
      >
        <span class="pill-name">{{ item.user.full_name || item.user.username }}</span>
        <span class="pill-count">{{ item.done }}/{{ item.total }}</span>
        <span v-if="item.failed > 0" class="pill-fail">✗{{ item.failed }}</span>
      </div>
      <div
        v-if="unassigned && unassigned.total > 0"
        class="workload-pill"
        :class="{ active: activeAssigneeId === null }"
        @click="emit('filter-assignee', null)"
      >
        <span class="pill-name">未指派</span>
        <span class="pill-count">{{ unassigned.done }}/{{ unassigned.total }}</span>
      </div>
    </div>

    <a-button v-if="!disabled" size="small" @click="modalOpen = true">
      <TeamOutlined /> 智能均分
    </a-button>

    <a-modal
      v-model:open="modalOpen"
      title="智能分配测试执行任务"
      :confirm-loading="submitting"
      ok-text="立即分配"
      @ok="handleSmartAssign"
    >
      <a-form layout="vertical">
        <a-form-item label="参与执行的成员" required>
          <a-select
            v-model:value="selectedAssignees"
            mode="multiple"
            show-search
            option-filter-prop="label"
            placeholder="选择 1 位或多位测试执行人"
          >
            <a-select-option
              v-for="u in users"
              :key="u.id"
              :value="u.id"
              :label="u.full_name || u.username"
            >
              {{ u.full_name || u.username }} ({{ u.username }})
            </a-select-option>
          </a-select>
        </a-form-item>

        <a-form-item label="分配策略">
          <a-radio-group v-model:value="strategy">
            <a-radio value="by_module">按模块聚合均衡（同模块尽量分给同一人）</a-radio>
            <a-radio value="even">按总条数严格均分</a-radio>
          </a-radio-group>
        </a-form-item>

        <a-form-item>
          <a-checkbox v-model:checked="onlyUnassigned">
            仅分配当前“未指派”的用例（保留已手动指派的归属）
          </a-checkbox>
        </a-form-item>
      </a-form>
    </a-modal>
  </div>
</template>

<style scoped>
.workload-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 14px;
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.03);
  border: 1px solid rgba(140, 149, 159, 0.2);
}
.workload-items {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.workload-label {
  font-size: 12px;
  font-weight: 600;
  opacity: 0.78;
}
.workload-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 2px 10px;
  border-radius: 999px;
  font-size: 12px;
  cursor: pointer;
  background: rgba(56, 139, 253, 0.1);
  border: 1px solid rgba(56, 139, 253, 0.25);
  transition: background 0.15s;
}
.workload-pill:hover {
  background: rgba(56, 139, 253, 0.2);
}
.workload-pill.active {
  background: rgba(22, 119, 255, 0.28);
  border-color: #1677ff;
  box-shadow: 0 0 0 1px rgba(22, 119, 255, 0.5);
  font-weight: 600;
}
.pill-name {
  font-weight: 500;
}
.pill-count {
  opacity: 0.8;
}
.pill-fail {
  color: #ff4d4f;
  font-weight: 600;
}
</style>
