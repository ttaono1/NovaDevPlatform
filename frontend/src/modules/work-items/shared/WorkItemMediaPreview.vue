<template>
  <!-- 图片缩放拖拽 + 画廊切图预览弹窗（z-index 2100 确保不被分屏抽屉遮挡） -->
  <a-modal
    :open="imageVisible"
    :title="null"
    :footer="null"
    :z-index="2100"
    :width="isFullScreen ? '100%' : '1160px'"
    :style="isFullScreen ? { top: 0, margin: 0, padding: 0, maxWidth: '100%' } : {}"
    :body-style="isFullScreen ? { padding: 0 } : {}"
    destroy-on-close
    @cancel="closeImage"
  >
    <div
      class="custom-zoom-container"
      :class="{ 'is-fullscreen': isFullScreen }"
      @wheel.prevent="handleWheel"
    >
      <!-- 多图画廊左右切换 -->
      <button
        v-if="galleryList.length > 1"
        type="button"
        class="gallery-nav-btn nav-prev"
        title="上一张"
        @click.stop="switchGallery(-1)"
      >
        <LeftOutlined />
      </button>

      <img
        v-if="imageUrl"
        :src="imageUrl"
        class="zoomable-image"
        :style="{
          transform: `translate(${translateX}px, ${translateY}px) scale(${zoomScale}) rotate(${rotation}deg)`,
          cursor: isDraggingImage ? 'grabbing' : 'grab',
        }"
        @mousedown.prevent="handleMouseDown"
      />

      <button
        v-if="galleryList.length > 1"
        type="button"
        class="gallery-nav-btn nav-next"
        title="下一张"
        @click.stop="switchGallery(1)"
      >
        <RightOutlined />
      </button>

      <div class="zoom-controls">
        <a-space>
          <span v-if="galleryList.length > 1" class="gallery-counter">
            {{ galleryIndex + 1 }} / {{ galleryList.length }}
          </span>
          <a-button type="text" title="放大" @click="zoomIn"><ZoomInOutlined /></a-button>
          <a-button type="text" title="缩小" @click="zoomOut"><ZoomOutOutlined /></a-button>
          <a-button type="text" title="逆时针旋转" @click="rotateLeft"><RotateLeftOutlined /></a-button>
          <a-button type="text" title="顺时针旋转" @click="rotateRight"><RotateRightOutlined /></a-button>
          <span class="zoom-percent">{{ Math.round(zoomScale * 100) }}%</span>
          <a-button type="text" title="重置" @click="resetZoom"><UndoOutlined /></a-button>
          <a-button type="text" :title="isFullScreen ? '退出全屏' : '全屏'" @click="isFullScreen = !isFullScreen">
            <FullscreenExitOutlined v-if="isFullScreen" />
            <FullscreenOutlined v-else />
          </a-button>
        </a-space>
      </div>
    </div>
  </a-modal>

  <!-- 视频预览弹窗（z-index 2100） -->
  <a-modal
    :open="videoVisible"
    :title="videoTitle"
    :footer="null"
    :z-index="2100"
    width="1100px"
    centered
    destroy-on-close
    @cancel="closeVideo"
  >
    <div class="video-preview-wrap">
      <video v-if="videoUrl" :src="videoUrl" controls autoplay style="max-width: 100%; max-height: 68vh; display: block;" />
    </div>
  </a-modal>
</template>

<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'
import {
  FullscreenExitOutlined,
  FullscreenOutlined,
  LeftOutlined,
  RightOutlined,
  RotateLeftOutlined,
  RotateRightOutlined,
  UndoOutlined,
  ZoomInOutlined,
  ZoomOutOutlined,
} from '@ant-design/icons-vue'

const imageVisible = ref(false)
const imageUrl = ref('')
const galleryList = ref<string[]>([])
const galleryIndex = ref(0)
const zoomScale = ref(1.0)
const rotation = ref(0)
const translateX = ref(0)
const translateY = ref(0)
const isDraggingImage = ref(false)
const isFullScreen = ref(false)
let dragStartX = 0
let dragStartY = 0

const videoVisible = ref(false)
const videoUrl = ref('')
const videoTitle = ref('')

function openImage(url: string, gallery?: string[]) {
  imageUrl.value = url
  if (gallery && gallery.length > 0) {
    galleryList.value = gallery
    const idx = gallery.indexOf(url)
    galleryIndex.value = idx >= 0 ? idx : 0
  } else {
    galleryList.value = [url]
    galleryIndex.value = 0
  }
  resetZoom()
  imageVisible.value = true
}

function switchGallery(delta: number) {
  if (galleryList.value.length <= 1) return
  const len = galleryList.value.length
  galleryIndex.value = (galleryIndex.value + delta + len) % len
  imageUrl.value = galleryList.value[galleryIndex.value]
  resetZoom()
}

function closeImage() {
  imageVisible.value = false
  imageUrl.value = ''
  galleryList.value = []
  resetZoom()
}

function openVideo(url: string, title = '视频预览') {
  videoUrl.value = url
  videoTitle.value = title
  videoVisible.value = true
}

function closeVideo() {
  videoVisible.value = false
  videoUrl.value = ''
}

function handleWheel(e: WheelEvent) {
  zoomScale.value = e.deltaY < 0 ? Math.min(zoomScale.value + 0.1, 5) : Math.max(zoomScale.value - 0.1, 0.1)
}
function zoomIn() { zoomScale.value = Math.min(zoomScale.value + 0.2, 5) }
function zoomOut() { zoomScale.value = Math.max(zoomScale.value - 0.2, 0.1) }
function rotateLeft() { rotation.value = (rotation.value - 90) % 360 }
function rotateRight() { rotation.value = (rotation.value + 90) % 360 }
function resetZoom() {
  zoomScale.value = 1.0
  rotation.value = 0
  translateX.value = 0
  translateY.value = 0
  isFullScreen.value = false
}

function handleMouseDown(e: MouseEvent) {
  if (e.button !== 0) return
  isDraggingImage.value = true
  dragStartX = e.clientX - translateX.value
  dragStartY = e.clientY - translateY.value
  window.addEventListener('mousemove', handleMouseMove)
  window.addEventListener('mouseup', handleMouseUp)
}
function handleMouseMove(e: MouseEvent) {
  if (!isDraggingImage.value) return
  translateX.value = e.clientX - dragStartX
  translateY.value = e.clientY - dragStartY
}
function handleMouseUp() {
  isDraggingImage.value = false
  window.removeEventListener('mousemove', handleMouseMove)
  window.removeEventListener('mouseup', handleMouseUp)
}

onBeforeUnmount(() => {
  window.removeEventListener('mousemove', handleMouseMove)
  window.removeEventListener('mouseup', handleMouseUp)
})

defineExpose({ openImage, openVideo })
</script>

<style scoped>
.custom-zoom-container {
  position: relative;
  height: 74vh;
  background: #0d0d0f;
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  border-radius: 6px;
}
.custom-zoom-container.is-fullscreen {
  height: 100vh;
  border-radius: 0;
}
.zoomable-image {
  max-width: 90%;
  max-height: 90%;
  user-select: none;
  transition: transform 0.06s linear;
}
.gallery-nav-btn {
  position: absolute;
  top: 50%;
  transform: translateY(-50%);
  z-index: 10;
  width: 40px;
  height: 40px;
  border-radius: 50%;
  border: 1px solid rgba(255, 255, 255, 0.18);
  background: rgba(20, 20, 24, 0.78);
  color: #fff;
  font-size: 16px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: all 0.15s;
}
.gallery-nav-btn:hover {
  background: rgba(24, 144, 255, 0.8);
  border-color: #40a9ff;
}
.nav-prev { left: 16px; }
.nav-next { right: 16px; }
.gallery-counter {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.72);
  padding-right: 8px;
  border-right: 1px solid rgba(255, 255, 255, 0.16);
}
.zoom-controls {
  position: absolute;
  bottom: 16px;
  left: 50%;
  transform: translateX(-50%);
  background: rgba(20, 20, 24, 0.9);
  border: 1px solid rgba(255, 255, 255, 0.14);
  border-radius: 20px;
  padding: 4px 14px;
  color: #fff;
}
.zoom-controls :deep(.ant-btn) {
  color: rgba(255, 255, 255, 0.85);
}
.zoom-percent {
  font-size: 12px;
  min-width: 44px;
  display: inline-block;
  text-align: center;
}
.video-preview-wrap {
  background: #000;
  border-radius: 4px;
  display: flex;
  align-items: center;
  justify-content: center;
}
</style>
