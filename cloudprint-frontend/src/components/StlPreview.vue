<script setup>
import { ref, computed, onMounted, onUnmounted, watch } from 'vue'
import { useStlViewer } from '../composables/useStlViewer.js'

const props = defineProps({
  file: {
    type: Object,
    default: null,
  },
  files: {
    type: Array,
    default: () => [],
  },
  // 縮放百分比，預覽即時跟著改變
  scale: {
    type: Number,
    default: 100,
  },
  // 當前是否處於可見分頁
  active: {
    type: Boolean,
    default: true,
  },
  // 是否正在執行後端切片計算
  slicing: {
    type: Boolean,
    default: false,
  },
})
const emit = defineEmits(['dimensions'])

const canvasContainer = ref(null)
const isLoading = ref(false)
const sliceProgress = ref(0)
let progressTimer = null

const effectiveFiles = computed(() => {
  if (Array.isArray(props.files) && props.files.length > 0) {
    return props.files.filter(Boolean)
  }
  return props.file ? [props.file] : []
})

const sliceStageLabel = computed(() => {
  const p = sliceProgress.value
  const multi = effectiveFiles.value.length > 1
  if (p < 25) return multi ? `解析 ${effectiveFiles.value.length} 件模型網格與自動排盤…` : '解析 3D 網格與切片分層…'
  if (p < 55) return '計算外牆輪廓與內部填充…'
  if (p < 82) return '生成支撐與最佳化噴頭路徑…'
  return '匯出 G-code 並估算耗材工時…'
})

const {
  initViewer,
  loadStls,
  setScale,
  setSlicing,
  handleResize,
  dimensions,
  baseDimensions,
  isOversize,
  viewBottom,
  resetCamera,
  cleanup,
} = useStlViewer()

function startProgressSimulation() {
  clearInterval(progressTimer)
  sliceProgress.value = 6
  const startTime = performance.now()
  // 依模型總檔案大小與件數動態估算基準切片時間（約 3.5s ~ 12s）
  const totalBytes = effectiveFiles.value.reduce((acc, f) => acc + (f?.size || 0), 0) || 1024 * 1024
  const fileSizeMb = totalBytes / (1024 * 1024)
  const countBonus = Math.max(0, effectiveFiles.value.length - 1) * 400
  const tauMs = Math.min(11000, Math.max(2800, 2600 + fileSizeMb * 450 + countBonus))

  progressTimer = setInterval(() => {
    const elapsed = performance.now() - startTime
    // 漸近線公式：平滑趨近 95%，待後端回傳瞬間跳至 100%
    const target = 95 * (1 - Math.exp(-elapsed / tauMs))
    sliceProgress.value = Math.max(sliceProgress.value, Math.min(95, target))
  }, 120)
}

function stopProgressSimulation() {
  clearInterval(progressTimer)
  progressTimer = null
  sliceProgress.value = 100
}

async function loadFilesContent(fileList) {
  const list = Array.isArray(fileList) ? fileList.filter(Boolean) : []
  if (list.length === 0) return

  isLoading.value = true
  try {
    const buffers = await Promise.all(list.map((f) => f.arrayBuffer()))
    loadStls(buffers)
    emit('dimensions', { ...baseDimensions.value })
  } catch (error) {
    console.error('Failed to load STL files into viewer:', error)
  } finally {
    isLoading.value = false
  }
}

onMounted(() => {
  if (canvasContainer.value) {
    initViewer(canvasContainer.value)
    if (effectiveFiles.value.length > 0) {
      loadFilesContent(effectiveFiles.value)
    }
  }
})

watch(
  () => props.active,
  (isActive) => {
    if (isActive) {
      // 切換回可見分頁時，重新校正畫布視口與相機矩陣，防止黑屏或模型消失
      requestAnimationFrame(() => {
        handleResize()
      })
    }
  }
)

watch(
  () => props.scale,
  (value) => setScale(value),
  { immediate: true }
)

watch(
  () => props.slicing,
  (isSlicing) => {
    setSlicing(isSlicing)
    if (isSlicing) {
      startProgressSimulation()
    } else {
      stopProgressSimulation()
    }
  },
  { immediate: true }
)

watch(
  effectiveFiles,
  (newFiles) => {
    if (newFiles && newFiles.length > 0) {
      loadFilesContent(newFiles)
    }
  },
  { deep: true }
)

onUnmounted(() => {
  clearInterval(progressTimer)
  cleanup()
})
</script>

<template>
  <div
    class="relative w-full rounded-lg border border-clay bg-linen/30 overflow-hidden min-h-[300px] md:min-h-[400px] flex items-center justify-center select-none shadow-xs"
  >
    <!-- Three.js Canvas Container -->
    <div ref="canvasContainer" class="w-full h-full min-h-[300px] md:min-h-[400px]"></div>

    <!-- 切片中：模擬進度條 HUD -->
    <div
      v-if="slicing"
      class="absolute bottom-4 right-4 z-10 w-56 sm:w-64 bg-cream/92 backdrop-blur-xs border border-clay rounded px-3.5 py-2.5 text-xs shadow-xs animate-fade-in"
    >
      <div class="flex items-center justify-between mb-1.5">
        <div class="flex items-center gap-1.5">
          <span class="w-2 h-2 rounded-full bg-terracotta animate-ping"></span>
          <span class="text-[10px] tracking-[0.15em] uppercase text-charcoal font-medium">
            切片掃描中 SLICING
          </span>
        </div>
        <span class="text-[11px] font-medium text-terracotta tabular-nums">
          {{ Math.round(sliceProgress) }}%
        </span>
      </div>

      <progress
        class="slice-progress w-full h-1.5 block"
        :value="Math.round(sliceProgress)"
        max="100"
        aria-label="切片運算進度"
      ></progress>

      <p role="status" aria-live="polite" class="mt-1.5 text-[11px] text-warm-gray truncate">
        {{ sliceStageLabel }}
      </p>
    </div>

    <!-- Dimensions Badge & Oversize Warning (Bottom-Left) -->
    <div
      v-if="dimensions.x > 0"
      class="absolute bottom-4 left-4 z-10 flex flex-col gap-2 max-w-[calc(100%-2rem)]"
    >
      <!-- Dimensions Badge -->
      <div
        class="bg-cream/90 backdrop-blur-xs border border-clay rounded px-3.5 py-2 text-xs shadow-xs"
      >
        <div class="text-[10px] tracking-[0.15em] uppercase text-warm-gray font-body mb-0.5">
          模型尺寸 DIMENSIONS
        </div>
        <div class="font-body text-charcoal font-medium">
          {{ dimensions.x }} × {{ dimensions.y }} × {{ dimensions.z }} mm
        </div>
      </div>

      <!-- Oversize Warning -->
      <div
        v-if="isOversize"
        class="bg-rose/15 backdrop-blur-xs border border-rose/30 text-rose rounded px-3 py-2 text-xs flex items-center gap-2 shadow-xs animate-fade-in"
      >
        <svg class="w-4 h-4 shrink-0" viewBox="0 0 20 20" fill="currentColor">
          <path
            fill-rule="evenodd"
            d="M8.485 2.495c.673-1.167 2.357-1.167 3.03 0l6.28 10.875c.673 1.167-.17 2.625-1.516 2.625H3.72c-1.347 0-2.189-1.458-1.515-2.625L8.485 2.495ZM10 6a.75.75 0 0 1 .75.75v3.5a.75.75 0 0 1-1.5 0v-3.5A.75.75 0 0 1 10 6Zm0 9a1 1 0 1 0 0-2 1 1 0 0 0 0 2Z"
            clip-rule="evenodd"
          />
        </svg>
        <span class="font-medium">尺寸超出成型範圍 (最大 220 × 220 × 240 mm)</span>
      </div>
    </div>

    <!-- 視角快速切換與提示 (Top-Right) -->
    <div class="absolute top-4 right-4 z-10 flex items-center gap-2">
      <!-- 互動提示 (桌面端顯示) -->
      <div
        class="hidden sm:flex items-center gap-1.5 text-[11px] text-warm-gray bg-cream/80 backdrop-blur-xs border border-clay/60 px-2.5 py-1 rounded shadow-xs pointer-events-none"
      >
        <span class="w-1.5 h-1.5 rounded-full bg-sage"></span>
        <span class="tracking-wider">左鍵360°旋轉（可仰視底面）</span>
      </div>

      <!-- 快速視角切換按鈕組 -->
      <div class="flex items-center bg-cream/90 backdrop-blur-xs border border-clay rounded p-0.5 shadow-xs">
        <button
          type="button"
          @click="viewBottom"
          class="inline-flex items-center gap-1 text-[11px] text-warm-gray hover:text-terracotta hover:bg-linen/60 px-2.5 py-1 rounded transition-colors"
          title="從下方仰視底面與孔洞"
        >
          <svg class="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8">
            <path stroke-linecap="round" stroke-linejoin="round" d="m4.5 15.75 7.5-7.5 7.5 7.5" />
          </svg>
          <span class="font-medium">看底面</span>
        </button>

        <button
          type="button"
          @click="resetCamera"
          class="inline-flex items-center gap-1 text-[11px] text-warm-gray hover:text-charcoal hover:bg-linen/60 px-2 py-1 rounded transition-colors"
          title="重置視角"
        >
          <svg class="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8">
            <path stroke-linecap="round" stroke-linejoin="round" d="M16.023 9.348h4.992v-.001M2.985 19.644v-4.992m0 0h4.992m-4.993 0 3.181 3.183a8.25 8.25 0 0 0 13.803-3.7M4.031 9.865a8.25 8.25 0 0 1 13.803-3.7l3.181 3.182m0-4.991v4.99" />
          </svg>
        </button>
      </div>
    </div>

    <!-- Loading Spinner Overlay -->
    <div
      v-if="isLoading"
      class="absolute inset-0 z-20 bg-cream/80 backdrop-blur-xs flex flex-col items-center justify-center gap-3 transition-opacity duration-300"
    >
      <div class="w-8 h-8 rounded-full border-2 border-clay border-t-terracotta animate-spin"></div>
      <p class="font-heading text-sm text-charcoal tracking-wide">3D 模型解析中...</p>
    </div>
  </div>
</template>

<style scoped>
/* 原生 <progress> 客製化工藝風格樣式 */
.slice-progress {
  appearance: none;
  border: 0 solid;
  overflow: clip;
  --progress-bar-radius: 9999px;
  border-radius: var(--progress-bar-radius);
  background: var(--color-linen);
}

.slice-progress::-webkit-progress-bar {
  background: transparent;
}

.slice-progress::-webkit-progress-value {
  background: var(--color-terracotta);
  border-radius: var(--progress-bar-radius);
  transition: inline-size 0.25s ease-out;
}

.slice-progress::-moz-progress-bar {
  background: var(--color-terracotta);
  border-radius: var(--progress-bar-radius);
  transition: inline-size 0.25s ease-out;
}
</style>
