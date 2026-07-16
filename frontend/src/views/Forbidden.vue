<template>
  <div class="forbidden-container">
    <a-result
      status="403"
      title="403"
      sub-title="对不起，您没有权限访问此页面。"
    >
      <template #extra>
        <a-button type="primary" @click="$router.push('/')">回到首页</a-button>
      </template>
    </a-result>
  </div>
</template>

<style scoped>
.forbidden-container {
  height: 80vh;
  display: flex;
  align-items: center;
  justify-content: center;
}
</style>
