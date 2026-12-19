<script setup>
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import { useGcodeViewer } from '../composables/useGcodeViewer.js'
import { t, isEnglish } from '../composables/useI18n.js'

const props = defineProps({
  // 後端切片產物的 job_id；有值時自動載入，不開放使用者自行上傳 G-code
  jobId: { type: String, default: '' },
  // 選填：熱床尺寸 { x, y, z }（同步啟用 .3mf 設定檔）
  buildVolume: { type: Object, default: null },
  // 選填：線材真實色票（用於「成品質感」3D 層紋預覽）
  filamentColor: { type: String, default: '' },
  // 當前是否處於可見分頁
  active: { type: Boolean, default: false },
  // 獨立彈窗模式：鋪滿容器且不避開首頁右側縮放卡片
  standalone: { type: Boolean, default: false },
})
const emit = defineEmits(['loaded', 'error'])

const SPEED_OPTIONS = [1, 4, 16]

const canvasContainer = ref(null)
const isParsing = ref(false)
const parseErrorState = ref(null)

function mapWorkerError(raw) {
  const msg = String(raw || '').trim()
  if (!msg) return { key: 'preview.gcodeParseFailed', raw: '' }
  if (msg.includes('找不到切片檔案')) return { key: 'preview.gcodeNotFound', raw: msg }
  if (msg.includes('切片檔案下載失敗')) return { key: 'preview.gcodeDownloadFailed', raw: msg }
  if (msg.includes('找不到任何擠出路徑')) return { key: 'preview.gcodeNoToolpath', raw: msg }
  return { key: null, raw: msg }
}

const parseError = computed(() => {
  if (!parseErrorState.value) return ''
  if (parseErrorState.value.key) return t(parseErrorState.value.key)
  return parseErrorState.value.raw || t('preview.gcodeParseFailed')
})

function getFeatureLabel(feature) {
  const key = `preview.features.${feature.name}`
  const translated = t(key)
  if (translated !== key) return translated
  return isEnglish.value ? feature.name : (feature.label || feature.name)
}

const {
  BED_SIZE,
  initViewer,
  loadToolpath,
  setViewMode,
  setFilamentColor,
  updateBuildPlateSize,
  resetCamera,
  setLayer,
  play,
  pause,
  toggleFeature,
  cleanup,
  handleResize,
  isLoaded,
  viewMode,
  layerCount,
  currentLayer,
  currentZ,
  progress,
  isPlaying,
  playSpeed,
  features,
} = useGcodeViewer()

let worker = null

const layerSlider = computed({
  get: () => currentLayer.value,
  set: (v) => setLayer(Number(v)),
})

const progressPercent = computed(() => Math.round(progress.value * 100))

function fail(errState) {
  parseErrorState.value = errState
  emit('error', parseError.value)
}

function startWorker(payload) {
  worker?.terminate()
  worker = new Worker(new URL('../workers/gcodeParser.worker.js', import.meta.url), { type: 'module' })
  isParsing.value = true

  worker.onmessage = (event) => {
    isParsing.value = false
    worker.terminate()
    worker = null

    if (!event.data.ok) {
      fail(mapWorkerError(event.data.error))
      return
    }
    loadToolpath(event.data)
    playSpeed.value = 16
    play()
    emit('loaded')
  }

  worker.onerror = (event) => {
    isParsing.value = false
    fail({ key: 'preview.gcodeCorrupted', raw: '' })
    console.error('G-code worker error:', event)
    worker?.terminate()
    worker = null
  }

  const bedX = Number(props.buildVolume?.x) || BED_SIZE
  const bedY = Number(props.buildVolume?.y) || BED_SIZE
  worker.postMessage({ ...payload, bedCenter: [bedX / 2, bedY / 2] })
}

function loadJob(id) {
  parseErrorState.value = null
  if (!id) return
  startWorker({ url: `/api/v1/gcode/${encodeURIComponent(id)}` })
}

defineExpose({
  resetCamera,
})

watch(() => props.jobId, (id) => { if (id) loadJob(id) })

watch(
  () => props.active,
  (isActive) => {
    if (isActive) {
      requestAnimationFrame(() => {
        handleResize()
        if (isLoaded.value && !isPlaying.value) {
          playSpeed.value = 16
          play()
        }
      })
    }
  }
)

function togglePlay() {
  if (isPlaying.value) pause()
  else play()
}

onMounted(() => {
  if (canvasContainer.value) {
    initViewer(canvasContainer.value, {
      bedSizeX: props.buildVolume?.x,
      bedSizeY: props.buildVolume?.y,
    })
  }
  if (props.filamentColor) setFilamentColor(props.filamentColor)
  if (props.jobId) loadJob(props.jobId)
})

watch(
  () => props.filamentColor,
  (hex) => setFilamentColor(hex || ''),
  { immediate: true }
)

watch(
  () => props.buildVolume,
  (vol) => {
    if (vol) updateBuildPlateSize(vol)
  },
  { deep: true }
)

onUnmounted(() => {
  worker?.terminate()
  cleanup()
})
</script>

<template>
  <div
    class="relative w-full rounded-lg border border-clay bg-linen/30 overflow-hidden select-none shadow-xs"
    :class="standalone ? 'h-full min-h-[420px]' : 'min-h-[340px] md:min-h-[420px]'"
  >
    <!-- Three.js Canvas Container -->
    <div
      ref="canvasContainer"
      class="w-full h-full"
      :class="standalone ? 'min-h-[420px]' : 'min-h-[340px] md:min-h-[420px]'"
    ></div>

    <!-- ── Loaded: Mode Switcher & Feature Legend (Top-Left) ────── -->
    <div
      v-if="isLoaded"
      class="absolute top-2.5 left-2.5 sm:top-3.5 sm:left-3.5 z-10 bg-cream/92 backdrop-blur-xs border border-clay rounded-lg px-2.5 sm:px-3 py-2 sm:py-2.5 shadow-xs max-w-[calc(100%-5.25rem)] sm:max-w-xs max-h-[calc(100%-7.5rem)] overflow-y-auto space-y-2 sm:space-y-2.5"
    >
      <!-- 0ms 即時切換：路徑類型 vs 成品質感 -->
      <div class="inline-flex rounded-md bg-linen/80 border border-clay/80 p-0.5 text-[11px] w-full">
        <button
          type="button"
          @click="setViewMode('feature')"
          class="flex-1 px-2 py-0.5 rounded transition-colors cursor-pointer whitespace-nowrap"
          :class="viewMode === 'feature' ? 'bg-cream text-charcoal font-medium shadow-2xs' : 'text-warm-gray hover:text-charcoal'"
        >
          {{ t('preview.modeFeature') }}
        </button>
        <button
          type="button"
          @click="setViewMode('realistic')"
          class="flex-1 px-2 py-0.5 rounded transition-colors cursor-pointer whitespace-nowrap"
          :class="viewMode === 'realistic' ? 'bg-cream text-charcoal font-medium shadow-2xs' : 'text-warm-gray hover:text-charcoal'"
        >
          {{ t('preview.modeRealistic') }}
        </button>
      </div>

      <div>
        <div class="text-[10px] tracking-[0.15em] uppercase text-warm-gray mb-1.5">
          {{ viewMode === 'realistic' ? t('preview.legendRealistic') : t('preview.legendFeature') }}
        </div>
        <ul class="space-y-0.5">
          <li v-for="f in features" :key="f.name">
            <button
              type="button"
              @click="toggleFeature(f.name)"
              class="w-full flex items-center gap-2 text-xs py-0.5 transition-opacity duration-200 cursor-pointer"
              :class="f.visible ? 'text-charcoal' : 'text-light-gray opacity-50'"
              :title="f.visible ? t('preview.clickToHide') : t('preview.clickToShow')"
            >
              <span
                class="w-2.5 h-2.5 rounded-sm shrink-0 border border-charcoal/10"
                :style="{ backgroundColor: f.visible ? f.color : 'transparent' }"
              ></span>
              <span class="tracking-wide">{{ getFeatureLabel(f) }}</span>
            </button>
          </li>
        </ul>
      </div>
    </div>

    <!-- ── Loaded: Layer Slider ── -->
    <div
      v-if="isLoaded"
      class="absolute right-2.5 sm:right-3.5 z-10 flex flex-col items-center gap-2 bg-cream/90 backdrop-blur-xs border border-clay rounded-lg px-1.5 sm:px-2 py-2 sm:py-2.5 shadow-xs"
      :class="standalone ? 'top-2.5 sm:top-3.5 bottom-16' : 'top-14 bottom-28'"
    >
      <div class="text-center leading-tight">
        <div class="text-[10px] tracking-[0.1em] text-warm-gray">{{ t('preview.layerLabel') }}</div>
        <div class="text-xs text-charcoal font-medium tabular-nums">{{ currentLayer + 1 }}<span class="text-light-gray">/{{ layerCount }}</span></div>
      </div>
      <input
        v-model="layerSlider"
        type="range"
        min="0"
        :max="layerCount - 1"
        step="1"
        :aria-label="t('preview.layerSliderAria')"
        class="atelier-slider-vertical flex-1 w-4 [writing-mode:vertical-lr] [direction:rtl]"
        :style="{
          '--slider-pct': `${layerCount > 1 ? Math.round((currentLayer / (layerCount - 1)) * 100) : 100}%`,
        }"
      />
      <div class="text-[10px] text-warm-gray tabular-nums">Z {{ currentZ.toFixed(2) }}</div>
    </div>

    <!-- ── Loaded: Playback Bar ── -->
    <div
      v-if="isLoaded"
      class="absolute left-2.5 sm:left-3.5 z-10 flex flex-wrap items-center gap-2 sm:gap-3 bg-cream/90 backdrop-blur-xs border border-clay rounded-lg px-2.5 sm:px-4 py-2 shadow-xs"
      :class="standalone ? 'bottom-2.5 sm:bottom-3.5 right-2.5 sm:right-3.5' : 'bottom-28 sm:bottom-3.5 right-2.5 sm:right-64'"
    >
      <button
        type="button"
        @click="togglePlay"
        class="w-7 h-7 sm:w-8 sm:h-8 shrink-0 rounded-full border border-clay bg-cream flex items-center justify-center text-terracotta hover:border-terracotta transition-colors"
        :aria-label="isPlaying ? t('preview.pauseAria') : t('preview.playAria')"
      >
        <svg v-if="!isPlaying" class="w-3.5 h-3.5 ml-0.5" viewBox="0 0 20 20" fill="currentColor">
          <path d="M6.3 2.84A1.5 1.5 0 0 0 4 4.11v11.78a1.5 1.5 0 0 0 2.3 1.27l9.34-5.89a1.5 1.5 0 0 0 0-2.54L6.3 2.84Z" />
        </svg>
        <svg v-else class="w-3.5 h-3.5" viewBox="0 0 20 20" fill="currentColor">
          <path d="M5.75 3a.75.75 0 0 0-.75.75v12.5c0 .414.336.75.75.75h1.5a.75.75 0 0 0 .75-.75V3.75A.75.75 0 0 0 7.25 3h-1.5ZM12.75 3a.75.75 0 0 0-.75.75v12.5c0 .414.336.75.75.75h1.5a.75.75 0 0 0 .75-.75V3.75a.75.75 0 0 0-.75-.75h-1.5Z" />
        </svg>
      </button>

      <div class="flex gap-1 shrink-0">
        <button
          v-for="s in SPEED_OPTIONS"
          :key="s"
          type="button"
          @click="playSpeed = s"
          class="px-1.5 py-0.5 rounded text-[11px] tabular-nums border transition-colors"
          :class="playSpeed === s ? 'border-terracotta text-terracotta bg-cream' : 'border-transparent text-warm-gray hover:text-charcoal'"
        >
          {{ s }}x
        </button>
      </div>

      <div class="flex-1 min-w-[64px] h-1 rounded-full bg-clay/60 overflow-hidden">
        <div class="h-full bg-terracotta" :style="{ width: `${progressPercent}%` }"></div>
      </div>
      <span class="text-[11px] text-warm-gray tabular-nums w-8 sm:w-9 text-right shrink-0">{{ progressPercent }}%</span>

    </div>

    <!-- Parse error after a file is already loaded -->
    <div
      v-if="parseError"
      class="absolute bottom-20 left-4 z-10 bg-rose/15 border border-rose/30 text-rose rounded px-3 py-2 text-xs"
    >
      {{ parseError }}
    </div>

    <!-- Parsing Spinner Overlay -->
    <div
      v-if="isParsing"
      class="absolute inset-0 z-20 bg-cream/80 backdrop-blur-xs flex flex-col items-center justify-center gap-3"
    >
      <div class="w-8 h-8 rounded-full border-2 border-clay border-t-terracotta animate-spin"></div>
      <p class="font-heading text-sm text-charcoal tracking-wide">{{ t('preview.parsingGcode') }}</p>
    </div>
  </div>
</template>
