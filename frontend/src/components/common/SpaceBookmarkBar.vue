<template>
  <aside class="space-bookmark-rail" aria-label="空间切换栏">
    <div class="rail-header">
      <span class="rail-header-text">空间</span>
    </div>

    <div class="rail-items">
      <a-tooltip
        v-for="item in spaceItems"
        :key="item.value"
        placement="right"
        :mouseEnterDelay="0.15"
      >
        <template #title>
          <div class="space-tooltip">
            <div class="tooltip-title-row">
              <span class="tooltip-title">{{ item.fullTitle }}</span>
              <span v-if="!isWritable(item.value)" class="tooltip-badge readonly">
                <LockOutlined /> 只读
              </span>
              <span v-else class="tooltip-badge writable">可读写</span>
            </div>
            <div class="tooltip-desc">{{ item.desc }}</div>
          </div>
        </template>

        <div
          class="bookmark-item"
          :class="[
            `space-${item.value}`,
            {
              'is-active': currentSpace === item.value,
              'is-readonly': !isWritable(item.value),
            },
          ]"
          role="button"
          tabindex="0"
          @click="selectSpace(item.value)"
          @keydown.enter.prevent="selectSpace(item.value)"
        >
          <!-- 左侧发光激活指示条 -->
          <span class="active-indicator" />

          <!-- 右上角只读小锁角标 -->
          <span v-if="!isWritable(item.value)" class="readonly-corner" title="只读空间">
            <LockOutlined />
          </span>

          <!-- 空间图标 -->
          <div class="bookmark-icon">
            <SafetyCertificateOutlined v-if="item.value === 'baseline'" />
            <CodeOutlined v-else-if="item.value === 'dev'" />
            <ExperimentOutlined v-else />
          </div>

          <!-- 空间简称与副标 -->
          <div class="bookmark-label">{{ item.shortTitle }}</div>
          <div class="bookmark-sub">{{ item.subTitle }}</div>
        </div>
      </a-tooltip>
    </div>
  </aside>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import {
  SafetyCertificateOutlined,
  CodeOutlined,
  ExperimentOutlined,
  LockOutlined,
} from '@ant-design/icons-vue'
import { useSpaceStore, type SpaceType } from '@/stores/space'
import { useUserStore } from '@/stores/user'

const spaceStore = useSpaceStore()
const userStore = useUserStore()

const currentSpace = computed<SpaceType>(() => spaceStore.currentSpace)

interface SpaceItemMeta {
  value: SpaceType
  shortTitle: string
  subTitle: string
  fullTitle: string
  desc: string
}

const spaceItems: SpaceItemMeta[] = [
  {
    value: 'baseline',
    shortTitle: '基线',
    subTitle: '正式',
    fullTitle: '基线空间',
    desc: '团队正式基线资产与公共标准用例',
  },
  {
    value: 'dev',
    shortTitle: '开发',
    subTitle: '草稿',
    fullTitle: '开发空间',
    desc: '个人自测草稿与研发调试工作区',
  },
  {
    value: 'test',
    shortTitle: '测试',
    subTitle: '验证',
    fullTitle: '测试空间',
    desc: '测试团队提测验收与自动化编排区',
  },
]

const isAdmin = computed(() => userStore.role === 'admin' || !!userStore.userInfo?.is_superuser)
const isTest = computed(() => userStore.role === 'test')

function isWritable(space: SpaceType): boolean {
  if (isAdmin.value) return true
  if (space === 'dev') return true
  if (space === 'baseline') {
    return !!userStore.hasPermission('api:asset:baseline:edit')
  }
  if (space === 'test') {
    return isTest.value || !!userStore.hasPermission('api:asset:test:edit')
  }
  return false
}

function selectSpace(space: SpaceType) {
  if (currentSpace.value !== space) {
    spaceStore.setSpace(space)
  }
}
</script>

<style scoped lang="less">
.space-bookmark-rail {
  width: 64px;
  flex-shrink: 0;
  height: 100%;
  background: #141416;
  border-right: 1px solid rgba(255, 255, 255, 0.07);
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: 12px 6px;
  user-select: none;
  z-index: 20;
  box-shadow: inset -1px 0 0 rgba(0, 0, 0, 0.4);
}

.rail-header {
  width: 100%;
  text-align: center;
  padding-bottom: 10px;
  margin-bottom: 10px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.06);

  .rail-header-text {
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 1px;
    color: rgba(255, 255, 255, 0.38);
  }
}

.rail-items {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  width: 100%;
}

.bookmark-item {
  position: relative;
  width: 52px;
  padding: 9px 4px 8px;
  border-radius: 10px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  background: rgba(255, 255, 255, 0.025);
  border: 1.5px solid transparent;
  transition: all 0.2s cubic-bezier(0.4, 0, 0.2, 1);

  .active-indicator {
    position: absolute;
    left: -6px;
    top: 50%;
    transform: translateY(-50%) scaleY(0);
    width: 3.5px;
    height: 30px;
    border-radius: 0 4px 4px 0;
    opacity: 0;
    transition: all 0.22s cubic-bezier(0.4, 0, 0.2, 1);
  }

  .readonly-corner {
    position: absolute;
    top: 3px;
    right: 3px;
    width: 14px;
    height: 14px;
    border-radius: 4px;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 9px;
    color: #faad14;
    background: rgba(250, 173, 20, 0.16);
    border: 1px solid rgba(250, 173, 20, 0.35);
    line-height: 1;
  }

  .bookmark-icon {
    font-size: 18px;
    line-height: 1;
    margin-bottom: 5px;
    color: rgba(255, 255, 255, 0.55);
    transition: all 0.2s ease;
  }

  .bookmark-label {
    font-size: 12px;
    font-weight: 600;
    line-height: 1.2;
    color: rgba(255, 255, 255, 0.65);
    transition: color 0.2s ease;
  }

  .bookmark-sub {
    font-size: 10px;
    line-height: 1.15;
    margin-top: 2px;
    color: rgba(255, 255, 255, 0.35);
    transition: color 0.2s ease;
  }

  /* 未选中悬停效果 */
  &:not(.is-active):hover {
    background: rgba(255, 255, 255, 0.07);
    border-color: rgba(255, 255, 255, 0.12);

    .bookmark-icon {
      color: rgba(255, 255, 255, 0.9);
      transform: translateY(-1px);
    }
    .bookmark-label {
      color: rgba(255, 255, 255, 0.92);
    }
    .bookmark-sub {
      color: rgba(255, 255, 255, 0.55);
    }
  }

  /* ================= 三空间高对比度选中态（只读空间选中同样鲜明高亮） ================= */

  &.is-active {
    .active-indicator {
      opacity: 1;
      transform: translateY(-50%) scaleY(1);
    }
    .bookmark-icon {
      color: #ffffff;
    }
    .bookmark-label {
      color: #ffffff;
      font-weight: 700;
    }
    .readonly-corner {
      background: rgba(250, 173, 20, 0.28);
      border-color: #faad14;
      color: #fff1b8;
    }
  }

  /* 1. 基线空间 - 湛蓝科技风 */
  &.space-baseline.is-active {
    background: linear-gradient(180deg, rgba(22, 119, 255, 0.38) 0%, rgba(22, 119, 255, 0.16) 100%);
    border-color: #1677ff;
    box-shadow: 0 4px 12px rgba(22, 119, 255, 0.35), inset 0 1px 4px rgba(64, 150, 255, 0.25);

    .active-indicator {
      background: #4096ff;
      box-shadow: 0 0 8px #1677ff;
    }
    .bookmark-icon {
      color: #69b1ff;
      filter: drop-shadow(0 0 6px rgba(22, 119, 255, 0.6));
    }
    .bookmark-sub {
      color: #91caff;
      font-weight: 500;
    }
  }

  /* 2. 开发空间 - 暖阳琥珀橙 */
  &.space-dev.is-active {
    background: linear-gradient(180deg, rgba(250, 140, 22, 0.38) 0%, rgba(250, 140, 22, 0.16) 100%);
    border-color: #fa8c16;
    box-shadow: 0 4px 12px rgba(250, 140, 22, 0.35), inset 0 1px 4px rgba(255, 169, 64, 0.25);

    .active-indicator {
      background: #ffa940;
      box-shadow: 0 0 8px #fa8c16;
    }
    .bookmark-icon {
      color: #ffc069;
      filter: drop-shadow(0 0 6px rgba(250, 140, 22, 0.6));
    }
    .bookmark-sub {
      color: #ffd591;
      font-weight: 500;
    }
  }

  /* 3. 测试空间 - 青翠翡翠绿 */
  &.space-test.is-active {
    background: linear-gradient(180deg, rgba(82, 196, 26, 0.38) 0%, rgba(82, 196, 26, 0.16) 100%);
    border-color: #52c41a;
    box-shadow: 0 4px 12px rgba(82, 196, 26, 0.35), inset 0 1px 4px rgba(115, 209, 61, 0.25);

    .active-indicator {
      background: #73d13d;
      box-shadow: 0 0 8px #52c41a;
    }
    .bookmark-icon {
      color: #95de64;
      filter: drop-shadow(0 0 6px rgba(82, 196, 26, 0.6));
    }
    .bookmark-sub {
      color: #b7eb8f;
      font-weight: 500;
    }
  }
}

/* Tooltip 内部样式 */
.space-tooltip {
  padding: 2px 2px;

  .tooltip-title-row {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-bottom: 4px;
  }

  .tooltip-title {
    font-weight: 600;
    font-size: 13px;
    color: #fff;
  }

  .tooltip-badge {
    font-size: 11px;
    padding: 0 5px;
    border-radius: 4px;
    line-height: 16px;

    &.readonly {
      background: rgba(250, 173, 20, 0.2);
      color: #ffc53d;
      border: 1px solid rgba(250, 173, 20, 0.4);
    }

    &.writable {
      background: rgba(82, 196, 26, 0.2);
      color: #95de64;
      border: 1px solid rgba(82, 196, 26, 0.4);
    }
  }

  .tooltip-desc {
    font-size: 12px;
    color: rgba(255, 255, 255, 0.72);
  }
}
</style>

