<template>
  <div class="image-region-selector">
    <div class="toolbar">
      <span class="hint">{{ modelValue ? '已框选局部区域' : '拖拽鼠标框选局部区域(不框选=整图对比)' }}</span>
      <a-button v-if="modelValue" size="small" @click="clearRegion">清除框选(对比整图)</a-button>
    </div>
    <div
      ref="containerRef"
      class="canvas-wrap"
      @mousedown="onMouseDown"
      @mousemove="onMouseMove"
      @mouseup="onMouseUp"
      @mouseleave="onMouseUp"
    >
      <img
        ref="imgRef"
        :src="imageUrl"
        class="base-image"
        @load="onImageLoad"
        draggable="false"
      />
      <canvas ref="canvasRef" class="overlay-canvas"></canvas>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, onUnmounted, watch, nextTick } from 'vue'

interface Region { x: number; y: number; width: number; height: number }

const props = defineProps<{
  imageUrl: string
  modelValue?: Region | null
}>()
const emit = defineEmits<{ (e: 'update:modelValue', value: Region | null): void }>()

const containerRef = ref<HTMLDivElement>()
const imgRef = ref<HTMLImageElement>()
const canvasRef = ref<HTMLCanvasElement>()

let naturalWidth = 0
let dragging = false
let startX = 0
let startY = 0
let currentRectDisplay: { x: number; y: number; width: number; height: number } | null = null

function displayScale(): number {
  if (!imgRef.value || !naturalWidth) return 1
  return imgRef.value.clientWidth / naturalWidth
}

function onImageLoad() {
  if (!imgRef.value || !canvasRef.value) return
  naturalWidth = imgRef.value.naturalWidth
  canvasRef.value.width = imgRef.value.clientWidth
  canvasRef.value.height = imgRef.value.clientHeight
  redraw()
}

function redraw() {
  const canvas = canvasRef.value
  if (!canvas) return
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  ctx.clearRect(0, 0, canvas.width, canvas.height)

  const rect = currentRectDisplay || (props.modelValue ? toDisplayRect(props.modelValue) : null)
  if (!rect) return
  ctx.strokeStyle = '#1677ff'
  ctx.lineWidth = 2
  ctx.setLineDash([6, 4])
  ctx.strokeRect(rect.x, rect.y, rect.width, rect.height)
  ctx.fillStyle = 'rgba(22, 119, 255, 0.12)'
  ctx.fillRect(rect.x, rect.y, rect.width, rect.height)
}

function toDisplayRect(region: Region) {
  const scale = displayScale()
  return { x: region.x * scale, y: region.y * scale, width: region.width * scale, height: region.height * scale }
}

function getMousePos(e: MouseEvent) {
  const rect = containerRef.value!.getBoundingClientRect()
  return { x: e.clientX - rect.left, y: e.clientY - rect.top }
}

function onMouseDown(e: MouseEvent) {
  if (!imgRef.value) return
  const pos = getMousePos(e)
  dragging = true
  startX = pos.x
  startY = pos.y
  currentRectDisplay = { x: startX, y: startY, width: 0, height: 0 }
}

function onMouseMove(e: MouseEvent) {
  if (!dragging) return
  const pos = getMousePos(e)
  const x = Math.min(startX, pos.x)
  const y = Math.min(startY, pos.y)
  const width = Math.abs(pos.x - startX)
  const height = Math.abs(pos.y - startY)
  currentRectDisplay = { x, y, width, height }
  redraw()
}

function onMouseUp() {
  if (!dragging) return
  dragging = false
  if (!currentRectDisplay || currentRectDisplay.width < 6 || currentRectDisplay.height < 6) {
    currentRectDisplay = null
    redraw()
    return
  }
  const scale = displayScale() || 1
  const region: Region = {
    x: Math.round(currentRectDisplay.x / scale),
    y: Math.round(currentRectDisplay.y / scale),
    width: Math.round(currentRectDisplay.width / scale),
    height: Math.round(currentRectDisplay.height / scale),
  }
  currentRectDisplay = null
  emit('update:modelValue', region)
}

function clearRegion() {
  currentRectDisplay = null
  emit('update:modelValue', null)
  redraw()
}

watch(() => props.modelValue, () => nextTick(redraw))
watch(() => props.imageUrl, () => {
  currentRectDisplay = null
})

function handleWindowResize() {
  // 窗口大小变化(含最大化/还原)后,图片的实际渲染尺寸会变,重新量一次并重画框选覆盖层,
  // 不然 canvas 尺寸跟图片实际显示尺寸对不上,框选框的位置会跟视觉上的图片错位。
  if (imgRef.value) onImageLoad()
}

onMounted(() => {
  window.addEventListener('resize', handleWindowResize)
})
onUnmounted(() => {
  window.removeEventListener('resize', handleWindowResize)
})

defineExpose({ clearRegion })
</script>

<style scoped>
.image-region-selector {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.hint {
  font-size: 12px;
  color: #888;
}
.canvas-wrap {
  position: relative;
  display: inline-block;
  max-width: 100%;
  cursor: crosshair;
  user-select: none;
}
.base-image {
  display: block;
  max-width: 100%;
  /* 限死一个视口相对高度,窗口变宽/放大时图片不会跟着无限拉高——高瘦的手机截图
     以前没有这个限制,放大窗口后图片等比变得很高,超出部分因为外层页面裁切看不到，
     视觉上就像"没有自适应缩放"。 */
  max-height: 45vh;
  width: auto;
  height: auto;
  object-fit: contain;
  border: 1px solid #e5e5e5;
  border-radius: 4px;
}
.overlay-canvas {
  position: absolute;
  top: 0;
  left: 0;
  pointer-events: none;
}
</style>
