<script setup lang="ts">
/**
 * 测试管理 M2/M3 里程碑子页面过渡占位（/testing/devices、/testing/self-tests、/testing/reports）
 * 数据库表结构（tm_test_devices / tm_self_tests / tm_test_reports）与权限码已随 M1 迁入就绪，
 * 本组件确保 8 入口统一导航零 404，待 M2/M3 无缝替换为完整交互页面。
 */
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'

const route = useRoute()
const router = useRouter()

const metaInfo = computed(() => {
  const path = route.path
  if (path.startsWith('/testing/devices')) {
    return {
      title: '测试设备管理（M2 · Phase 2A 即将上线）',
      desc: '表 tm_test_devices 与 case:device:* 权限已就绪。M2 将上线宿主机一键扫描发现、远程 ADB connection_uri 测试连接、手工台账登记及跨模块物理设备排他锁。',
    }
  }
  if (path.startsWith('/testing/self-tests')) {
    return {
      title: '开发自测 / 提测门禁（M3 · Phase 3A 即将上线）',
      desc: '表 tm_self_tests / tm_self_test_items 与登录回跳机制已就绪。M3 将上线三端提测交付物（URL / APK / TestFlight）、AI 生成 Checklist 及飞书 1v1 提测验收闭环。',
    }
  }
  return {
    title: '发布质量报告中心（M3 · Phase 3A 即将上线）',
    desc: '表 tm_test_reports 与单一质量门禁契约已就绪。M3 将上线三视角不可变快照、按端独立 Go/No-Go 放行、两轮精准 Diff、AI 质量官及加密脱敏外链分享。',
  }
})
</script>

<template>
  <div style="padding: 36px 24px">
    <a-result status="info" :title="metaInfo.title" :sub-title="metaInfo.desc">
      <template #extra>
        <a-space>
          <a-button type="primary" @click="router.push('/testing/overview')">返回测试概览</a-button>
          <a-button @click="router.push('/cases/list')">前往用例库</a-button>
          <a-button @click="router.push('/testing/plans')">前往测试计划与套件</a-button>
        </a-space>
      </template>
    </a-result>
  </div>
</template>
