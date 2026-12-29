<template>
  <div class="wi-full-page">
    <TaskDetailContent
      :task-id="taskId"
      mode="page"
      @back="handleBack"
      @deleted="handleBack"
      @open-task="(id) => router.push(`/tasks/${id}`)"
      @open-requirement="(id) => router.push(`/requirements/${id}`)"
    />
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import TaskDetailContent from '@/modules/work-items/tasks/components/TaskDetailContent.vue'

const route = useRoute()
const router = useRouter()
const taskId = computed(() => String(route.params.id || ''))

function handleBack() {
  if (window.history.length > 1) router.back()
  else router.push('/tasks')
}
</script>

<style scoped>
.wi-full-page {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}
</style>
