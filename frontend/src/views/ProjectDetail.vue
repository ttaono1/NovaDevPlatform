<script setup lang="ts">
/**
 * 遗留 /projects/:id 兼容跳转页：统一收口至现代项目工作台 /management/projects/:id
 */
import { onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'

const route = useRoute()
const router = useRouter()

onMounted(() => {
  const id = String(route.params.id || '')
  if (id) {
    router.replace({ path: `/management/projects/${id}`, query: route.query })
  } else {
    router.replace('/management/projects')
  }
})
</script>

<template>
  <div style="padding: 40px; text-align: center; color: #8c8c8c">正在前往现代项目工作台...</div>
</template>
