<template>
  <div class="wi-full-page">
    <RequirementDetailContent
      :requirement-id="reqId"
      mode="page"
      @back="handleBack"
      @deleted="handleBack"
      @open-requirement="(id) => router.push(`/requirements/${id}`)"
      @open-task="(id) => router.push(`/tasks/${id}`)"
    />
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import RequirementDetailContent from '@/modules/work-items/requirements/components/RequirementDetailContent.vue'

const route = useRoute()
const router = useRouter()
const reqId = computed(() => String(route.params.id || ''))

function handleBack() {
  if (window.history.length > 1) router.back()
  else router.push('/requirements')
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
