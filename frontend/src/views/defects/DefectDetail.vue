<template>
  <div class="defect-detail-page-shell">
    <DefectDetailContent
      v-if="defectId"
      :defect-id="defectId"
      mode="page"
      @back="handleBack"
      @deleted="handleDeleted"
    />
  </div>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import DefectDetailContent from '@/components/defects/DefectDetailContent.vue'

const route = useRoute()
const router = useRouter()

const defectId = computed(() => String(route.params.id || ''))

function handleBack() {
  if (window.history.state && window.history.state.back) {
    router.back()
  } else {
    void router.push('/defects')
  }
}

function handleDeleted() {
  void router.push({ name: 'defect-list' })
}
</script>

<style scoped>
.defect-detail-page-shell {
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  border-radius: 8px;
}
</style>
