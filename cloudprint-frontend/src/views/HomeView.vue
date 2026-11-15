<script setup>
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import StlDropzone from '../components/StlDropzone.vue'
import PrintablesImport from '../components/PrintablesImport.vue'
import StlPreview from '../components/StlPreview.vue'
import GcodePreview from '../components/GcodePreview.vue'
import PriceCard from '../components/PriceCard.vue'
import { useSliceEstimate } from '../composables/useSliceEstimate.js'
import { loadSiteConfig, siteMeta, slicerConfig } from '../composables/useSiteConfig.js'

onMounted(() => {
  loadSiteConfig()
})

const plateItems = ref([]) // [{ id, file, qty }]
let nextItemId = 1
const addMoreInput = ref(null)
const addError = ref('')

const expandedFiles = computed(() => {
  const list = []
  for (const item of plateItems.value) {
    const count = Math.max(1, Math.min(20, Number(item.qty) || 1))
    for (let i = 0; i < count; i++) {
      list.push(item.file)
    }
  }
  return list
})

const selectedFile = computed(() => expandedFiles.value[0] || null)
const totalModelCount = computed(() => expandedFiles.value.length)
const totalSizeMb = computed(() => {
  const bytes = expandedFiles.value.reduce((acc, f) => acc + (f?.size || 0), 0)
  return (bytes / 1024 / 1024).toFixed(2)
})
const sourceInfo = ref(null) // Printables 匯入時的模型來源資訊
const hasFile = computed(() => plateItems.value.length > 0)
const previewTab = ref('model') // 'model' | 'gcode'
const userPickedTab = ref(false)
const gcodeReady = ref(false)
const gcodeError = ref('')
const gcodePreviewRef = ref(null)
const jobId = computed(() => result.value?.job_id || '')
const remoteJobId = computed(() => result.value?.remote_job_id || '')
const gcodeState = computed(() => {
  if (gcodeReady.value) return 'ready'
  if (error.value || gcodeError.value) return 'failed'
  return 'pending' // 切片中或 G-code 載入中
})
const tabs = computed(() => [
  {
    key: 'gcode',
    label: '切片預覽',
    disabled: !jobId.value && !gcodeReady.value,
    hint: loading.value ? '切片中…' : !gcodeReady.value && jobId.value ? '載入中…' : '',
  },
  { key: 'model', label: '模型預覽', disabled: false, hint: '' },
])
const { estimate, loading, result, error, errorInfo, reset, hasCache } = useSliceEstimate()
const scalePercent = ref(100)

// 擺放方向策略 (三選項拉桿)
// 0: original (原始), 1: ground_largest (面積最大擺放), 2: algorithm_best (演算法最佳 --orient)
const ORIENTATION_OPTIONS = [
  {
    value: 'original',
    name: '原始設計',
    shortLabel: '原始',
    hint: '保留原創構想方向，不進行自動旋轉',
  },
  {
    value: 'ground_largest',
    name: '面積最大擺放',
    shortLabel: '面積最大',
    hint: '最大底面貼床，提供最佳抓地力與穩定度',
  },
  {
    value: 'algorithm_best',
    name: '演算法最佳 (--orient)',
    shortLabel: '演算法最佳',
    hint: 'OrcaSlicer 計算最少支撐與懸垂角度',
  },
]
const orientationIndex = ref(0)
const orientation = computed(() => ORIENTATION_OPTIONS[orientationIndex.value]?.value || 'original')
const currentOrientationOption = computed(() => ORIENTATION_OPTIONS[orientationIndex.value] || ORIENTATION_OPTIONS[0])

// 成型範圍 (mm)，同步後端當前啟用 3MF 設定檔內嵌成型尺寸
const buildVolume = computed(() => slicerConfig.buildVolume || { x: 220, y: 220, z: 240 })
const SLICE_DEBOUNCE_MS = 600
const baseDims = ref(null)
const SCALE_MIN = 10
const SCALE_MAX = 200

// 以原始尺寸推算「剛好放得進成型範圍」的最大縮放比例（留 1% 餘裕給切片器的擺放邊界）
const fitScale = computed(() => {
  const d = baseDims.value
  const v = buildVolume.value
  if (!d) return 100
  const ratios = [v.x / d.x, v.y / d.y, v.z / d.z].filter(Number.isFinite)
  return Math.max(SCALE_MIN, Math.min(SCALE_MAX, Math.floor(Math.min(...ratios) * 99)))
})
const scaledOversize = computed(() => !!baseDims.value && scalePercent.value > fitScale.value)

let sliceTimer = null
function onBaseDimensions(dims) {
  baseDims.value = dims
}

// 排程切片試算：若已有快取則秒切 (0ms)，未快取則防抖送出
function triggerSliceEstimate() {
  clearTimeout(sliceTimer)
  if (scaledOversize.value || expandedFiles.value.length === 0) return

  // 1. 若前端已有此 (files, scale, orientation) 組合的快取，立即套用，不等待防抖
  if (hasCache(expandedFiles.value, scalePercent.value, orientation.value)) {
    userPickedTab.value = false
    estimate(expandedFiles.value, scalePercent.value, orientation.value)
    return
  }

  // 2. 未命中快取：重置預覽與報價，啟動防抖計時
  resetPreview()
  reset()
  sliceTimer = setTimeout(() => {
    estimate(expandedFiles.value, scalePercent.value, orientation.value)
  }, SLICE_DEBOUNCE_MS)
}

watch([jobId, remoteJobId], ([newId, newRemoteId], [oldId]) => {
  if (!newId) return
  if (gcodePreviewRef.value?.isJobLoaded(newId)) {
    gcodeReady.value = true
    gcodeError.value = ''
    if (!userPickedTab.value) previewTab.value = 'gcode'
    return
  }
  if (newId !== oldId) {
    gcodeReady.value = false
    gcodeError.value = ''
  }
  gcodePreviewRef.value?.ensureLoaded(newId, newRemoteId)
})

// 拉動縮放拉桿時：3D 模型預覽即時縮放，若命中本機快取則即時更新報價，未命中則等放開滑鼠 (@change) 才送出切片
function onScaleDrag() {
  clearTimeout(sliceTimer)
  if (scaledOversize.value || expandedFiles.value.length === 0) return
  if (hasCache(expandedFiles.value, scalePercent.value, orientation.value)) {
    estimate(expandedFiles.value, scalePercent.value, orientation.value)
    return
  }
  if (previewTab.value === 'gcode') {
    previewTab.value = 'model'
  }
}

function onScaleInput() {
  triggerSliceEstimate()
}

function onOrientationInput() {
  triggerSliceEstimate()
}

function selectOrientation(idx) {
  if (orientationIndex.value === idx) return
  orientationIndex.value = idx
  triggerSliceEstimate()
}

function applyFitScale() {
  scalePercent.value = fitScale.value
  onScaleInput()
}

onUnmounted(() => clearTimeout(sliceTimer))

function selectTab(tab) {
  if (tab.disabled) return
  userPickedTab.value = true
  previewTab.value = tab.key
  if (tab.key === 'gcode' && jobId.value && !gcodeReady.value) {
    gcodeError.value = ''
    gcodePreviewRef.value?.ensureLoaded(jobId.value, remoteJobId.value)
  }
}

function onGcodeLoaded() {
  gcodeReady.value = true
  gcodeError.value = ''
  // 使用者已手動切過分頁就不強制跳轉
  if (!userPickedTab.value) previewTab.value = 'gcode'
}

function onGcodeError(message) {
  gcodeError.value = message
  if (previewTab.value === 'gcode') previewTab.value = 'model'
}

function resetPreview() {
  previewTab.value = 'model'
  userPickedTab.value = false
  gcodeReady.value = false
  gcodeError.value = ''
}

function onDropzoneFilesSelected(files) {
  sourceInfo.value = null
  onFilesSelected(files)
}

function onPrintablesImported(file, info) {
  sourceInfo.value = info
  onFilesSelected([file])
}

function onFilesSelected(files) {
  const list = Array.isArray(files) ? files.filter(Boolean) : [files].filter(Boolean)
  if (list.length === 0) return
  clearTimeout(sliceTimer)
  addError.value = ''
  plateItems.value = list.slice(0, 20).map((f) => ({
    id: nextItemId++,
    file: f,
    qty: 1,
  }))
  baseDims.value = null
  scalePercent.value = 100
  orientationIndex.value = 0 // 預設使用原始設計朝向
  resetPreview()
  reset()
  estimate(expandedFiles.value, 100, 'original')
}

function triggerAddMoreFiles() {
  addError.value = ''
  if (addMoreInput.value) {
    addMoreInput.value.value = ''
    addMoreInput.value.click()
  }
}

function onAddMoreFilesChange(event) {
  const rawList = Array.from(event.target.files || []).filter(Boolean)
  if (rawList.length === 0) return
  addError.value = ''

  const maxMb = Number(siteMeta.maxUploadSizeMb || 50)
  const maxBytes = maxMb * 1024 * 1024

  if (totalModelCount.value + rawList.length > 20) {
    addError.value = '同盤模型總數最多支援 20 件'
    return
  }

  let currentBytes = expandedFiles.value.reduce((acc, f) => acc + (f?.size || 0), 0)
  for (const f of rawList) {
    const lower = (f.name || '').toLowerCase()
    if (!lower.endsWith('.stl') && !lower.endsWith('.3mf')) {
      addError.value = `不支援的格式: ${f.name}（僅支援 .stl / .3mf）`
      return
    }
    currentBytes += f.size || 0
  }

  if (currentBytes > maxBytes) {
    addError.value = `同盤模型總大小超過 ${maxMb}MB 上限`
    return
  }

  for (const f of rawList) {
    plateItems.value.push({
      id: nextItemId++,
      file: f,
      qty: 1,
    })
  }
  triggerSliceEstimate()
}

function adjustItemQty(item, delta) {
  addError.value = ''
  const nextQty = (Number(item.qty) || 1) + delta
  if (nextQty < 1) return
  if (delta > 0 && totalModelCount.value >= 20) {
    addError.value = '同盤模型總數最多支援 20 件'
    return
  }
  const maxMb = Number(siteMeta.maxUploadSizeMb || 50)
  const maxBytes = maxMb * 1024 * 1024
  const currentBytes = expandedFiles.value.reduce((acc, f) => acc + (f?.size || 0), 0)
  if (delta > 0 && currentBytes + (item.file?.size || 0) > maxBytes) {
    addError.value = `同盤模型總大小超過 ${maxMb}MB 上限`
    return
  }
  item.qty = nextQty
  triggerSliceEstimate()
}

function removePlateItem(itemId) {
  addError.value = ''
  plateItems.value = plateItems.value.filter((it) => it.id !== itemId)
  if (plateItems.value.length === 0) {
    onReset()
    return
  }
  triggerSliceEstimate()
}

function onReset() {
  clearTimeout(sliceTimer)
  sourceInfo.value = null
  plateItems.value = []
  addError.value = ''
  baseDims.value = null
  scalePercent.value = 100
  orientationIndex.value = 0
  resetPreview()
  reset()
}
</script>

<template>
  <div class="animate-fade-in">
    <!-- ── Hero Section (before upload) ──────────── -->
    <section v-if="!hasFile" class="min-h-[80dvh] flex items-center max-w-6xl mx-auto px-6 py-12 lg:py-20">
      <div class="w-full grid grid-cols-1 lg:grid-cols-12 gap-y-12 lg:gap-x-16 lg:gap-y-8 items-center">
        <!-- Left Top: Hero Copy -->
        <div class="lg:col-span-5 text-center lg:text-left lg:self-end">
          <p class="text-xs tracking-[0.2em] uppercase text-warm-gray mb-4">3D Printing Service</p>
          <h1 class="font-heading text-4xl md:text-5xl text-charcoal font-medium leading-tight mb-4">
            以工藝之心<br />印生活之美
          </h1>
          <p class="text-warm-gray text-sm leading-relaxed max-w-md mx-auto lg:mx-0">
            上傳您的 3D 模型，我們為您精心列印每一件作品。<br />
            從花瓶到飾品，讓數位設計化為觸手可及的日常美學。
          </p>
          <div
            v-if="siteMeta.announcement"
            class="mt-4 inline-flex items-start gap-2 rounded-lg border border-terracotta/30 bg-terracotta/10 px-3.5 py-2 text-xs text-charcoal text-left max-w-md mx-auto lg:mx-0"
          >
            <span class="w-1.5 h-1.5 rounded-full bg-terracotta mt-1.5 shrink-0"></span>
            <span>{{ siteMeta.announcement }}</span>
          </div>
          <div class="mt-4 inline-flex flex-wrap items-center justify-center lg:justify-start gap-2 text-[11px] text-warm-gray">
            <span class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-linen border border-clay/70">
              <span
                v-if="slicerConfig.filamentColor"
                class="w-2.5 h-2.5 rounded-full border border-charcoal/20"
                :style="{ backgroundColor: slicerConfig.filamentColor }"
              ></span>
              目前線材：{{ slicerConfig.filamentType }}（{{ slicerConfig.filamentName }}）
            </span>
            <span class="px-2.5 py-1 rounded-full bg-linen border border-clay/70 font-mono">
              {{ buildVolume.x }}×{{ buildVolume.y }}×{{ buildVolume.z }}mm
            </span>
          </div>
        </div>

        <!-- Right: Dropzone & Printables Input (middle on mobile, right column on desktop) -->
        <div class="lg:col-span-7 lg:col-start-6 lg:row-start-1 lg:row-span-2 w-full max-w-xl mx-auto lg:max-w-none">
          <StlDropzone @files-selected="onDropzoneFilesSelected" />
          <div class="mt-8">
            <PrintablesImport @imported="onPrintablesImported" />
          </div>
        </div>

        <!-- Left Bottom: Features (bottom on mobile, under Hero Copy on desktop) -->
        <div class="lg:col-span-5 lg:self-start lg:pt-8 lg:border-t lg:border-clay/60 grid grid-cols-3 gap-6 sm:gap-8 max-w-md mx-auto lg:mx-0 w-full stagger-children">
          <div class="flex flex-col lg:flex-row items-center gap-2.5 text-center lg:text-left animate-slide-up">
            <div class="w-10 h-10 shrink-0 rounded-full border border-clay flex items-center justify-center">
              <svg class="w-4 h-4 text-terracotta" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
                <path stroke-linecap="round" stroke-linejoin="round" d="M12 16.5V9.75m0 0 3 3m-3-3-3 3M6.75 19.5a4.5 4.5 0 0 1-1.41-8.775 5.25 5.25 0 0 1 10.233-2.33 3 3 0 0 1 3.758 3.848A3.752 3.752 0 0 1 18 19.5H6.75Z" />
              </svg>
            </div>
            <p class="text-xs tracking-[0.1em] uppercase text-warm-gray">上傳模型</p>
          </div>
          <div class="flex flex-col lg:flex-row items-center gap-2.5 text-center lg:text-left animate-slide-up">
            <div class="w-10 h-10 shrink-0 rounded-full border border-clay flex items-center justify-center">
              <svg class="w-4 h-4 text-terracotta" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
                <path stroke-linecap="round" stroke-linejoin="round" d="M9.568 3H5.25A2.25 2.25 0 0 0 3 5.25v4.318c0 .597.237 1.17.659 1.591l9.581 9.581c.699.699 1.78.872 2.607.33a18.095 18.095 0 0 0 5.223-5.223c.542-.827.369-1.908-.33-2.607L11.16 3.66A2.25 2.25 0 0 0 9.568 3Z" />
                <path stroke-linecap="round" stroke-linejoin="round" d="M6 6h.008v.008H6V6Z" />
              </svg>
            </div>
            <p class="text-xs tracking-[0.1em] uppercase text-warm-gray">即時報價</p>
          </div>
          <div class="flex flex-col lg:flex-row items-center gap-2.5 text-center lg:text-left animate-slide-up">
            <div class="w-10 h-10 shrink-0 rounded-full border border-clay flex items-center justify-center">
              <svg class="w-4 h-4 text-terracotta" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
                <path stroke-linecap="round" stroke-linejoin="round" d="m21 7.5-9-5.25L3 7.5m18 0-9 5.25m9-5.25v9l-9 5.25M3 7.5l9 5.25M3 7.5v9l9 5.25m0-9v9" />
              </svg>
            </div>
            <p class="text-xs tracking-[0.1em] uppercase text-warm-gray">精心印製</p>
          </div>
        </div>
      </div>
    </section>

    <!-- ── Workspace (after upload) ─────────────── -->
    <section v-else class="max-w-6xl mx-auto px-6 py-10">
      <!-- Back / Reset -->
      <button
        @click="onReset"
        class="inline-flex items-center gap-2 text-sm text-warm-gray hover:text-charcoal transition-colors duration-300 mb-8"
      >
        <svg class="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
          <path stroke-linecap="round" stroke-linejoin="round" d="M10.5 19.5 3 12m0 0 7.5-7.5M3 12h18" />
        </svg>
        <span class="tracking-wide">重新選擇檔案</span>
      </button>

      <div class="grid grid-cols-1 lg:grid-cols-5 gap-8 lg:gap-12">
        <!-- Left: 3D Preview -->
        <div class="lg:col-span-3 animate-fade-in">
          <div class="flex items-center gap-5 mb-4" role="tablist">
            <button
              v-for="tab in tabs"
              :key="tab.key"
              type="button"
              role="tab"
              :aria-selected="previewTab === tab.key"
              :disabled="tab.disabled"
              @click="selectTab(tab)"
              class="text-xs tracking-[0.15em] uppercase pb-1 border-b transition-colors duration-300 disabled:cursor-not-allowed disabled:opacity-50"
              :class="previewTab === tab.key ? 'text-charcoal border-terracotta' : 'text-warm-gray border-transparent hover:text-charcoal'"
            >
              {{ tab.label }}<span v-if="tab.hint" class="ml-1 normal-case tracking-normal text-light-gray">{{ tab.hint }}</span>
            </button>
          </div>
          <!-- v-show 保留兩個檢視器狀態；G-code 來自後端切片產物（job_id），切片完成自動切換 -->
          <StlPreview
            v-show="previewTab === 'model'"
            :active="previewTab === 'model'"
            :file="selectedFile"
            :files="expandedFiles"
            :scale="scalePercent"
            :slicing="loading"
            @dimensions="onBaseDimensions"
          />
          <GcodePreview
            ref="gcodePreviewRef"
            v-show="previewTab === 'gcode'"
            :active="previewTab === 'gcode'"
            :job-id="jobId"
            :remote-job-id="remoteJobId"
            @loaded="onGcodeLoaded"
            @error="onGcodeError"
          />

          <!-- 控制面板：模型縮放 + 三選項擺放拉桿 (並排於大螢幕) -->
          <div class="mt-4 grid grid-cols-1 sm:grid-cols-2 gap-3">
            <!-- 縮放拉桿：預覽即時變化，停手後重新切片報價 -->
            <div class="rounded-lg border border-clay bg-cream/60 px-4 py-3 flex flex-col justify-between">
              <div>
                <div class="flex items-center justify-between mb-2">
                  <label for="scale-slider" class="text-[11px] tracking-[0.15em] uppercase text-warm-gray">模型縮放 SCALE</label>
                  <span class="text-sm text-charcoal font-medium tabular-nums">{{ scalePercent }}%</span>
                </div>
                <input
                  id="scale-slider"
                  v-model.number="scalePercent"
                  type="range"
                  :min="SCALE_MIN"
                  :max="SCALE_MAX"
                  step="1"
                  @input="onScaleDrag"
                  @change="onScaleInput"
                  class="w-full accent-terracotta cursor-pointer"
                  aria-label="模型縮放比例"
                />
              </div>
              <div class="mt-2.5 flex items-center justify-between text-xs">
                <span :class="scaledOversize ? 'text-rose' : 'text-light-gray'">
                  {{ scaledOversize ? '超出範圍請縮小' : `最大 ${fitScale}%` }}
                </span>
                <div class="flex gap-2 text-warm-gray">
                  <button type="button" class="underline underline-offset-4 hover:text-charcoal cursor-pointer" @click="scalePercent = 100; onScaleInput()">原始</button>
                  <button type="button" class="underline underline-offset-4 hover:text-charcoal cursor-pointer" @click="applyFitScale">最大可印</button>
                </div>
              </div>
            </div>

            <!-- 擺放拉桿：三選項拉桿 (原始 / 面積最大擺放 / 演算法最佳) -->
            <div class="rounded-lg border border-clay bg-cream/60 px-4 py-3 flex flex-col justify-between">
              <div>
                <div class="flex items-center justify-between mb-2">
                  <label for="orientation-slider" class="text-[11px] tracking-[0.15em] uppercase text-warm-gray">模型擺放 ORIENTATION</label>
                  <span class="text-[11px] px-2 py-0.5 rounded bg-terracotta/10 text-terracotta font-medium tracking-wide">
                    {{ currentOrientationOption.shortLabel }}
                  </span>
                </div>
                <input
                  id="orientation-slider"
                  v-model.number="orientationIndex"
                  type="range"
                  min="0"
                  max="2"
                  step="1"
                  @input="onOrientationInput"
                  class="w-full accent-terracotta cursor-pointer"
                  aria-label="模型擺放方向策略"
                />
              </div>
              <div>
                <div class="mt-2 flex items-center justify-between text-xs text-warm-gray">
                  <button
                    v-for="(opt, idx) in ORIENTATION_OPTIONS"
                    :key="opt.value"
                    type="button"
                    class="transition-colors cursor-pointer text-xs"
                    :class="orientationIndex === idx ? 'font-medium text-charcoal' : 'text-light-gray hover:text-charcoal'"
                    @click="selectOrientation(idx)"
                  >
                    {{ opt.shortLabel }}
                  </button>
                </div>
                <p class="mt-1 text-[11px] text-light-gray truncate" :title="currentOrientationOption.hint">
                  {{ currentOrientationOption.hint }}
                </p>
              </div>
            </div>
          </div>

          <!-- 同盤列印模型清單（支援追加其他 STL/3MF 與調整單件列印份數） -->
          <div class="mt-4 rounded-lg border border-clay bg-cream/60 px-4 py-3.5">
            <input
              ref="addMoreInput"
              type="file"
              accept=".stl,.3mf"
              multiple
              class="hidden"
              @change="onAddMoreFilesChange"
            />
            <div class="flex flex-wrap items-center justify-between gap-2 mb-3">
              <div class="flex items-center gap-2">
                <span class="text-[11px] tracking-[0.15em] uppercase text-warm-gray font-medium">同盤模型清單</span>
                <span class="text-[11px] px-2 py-0.5 rounded-full bg-linen border border-clay/80 text-charcoal font-medium">
                  共 {{ totalModelCount }} 件 · {{ totalSizeMb }} MB
                </span>
                <span
                  v-if="totalModelCount > 1"
                  class="text-[11px] px-2 py-0.5 rounded-full bg-terracotta/10 text-terracotta font-medium"
                >
                  OrcaSlicer 自動排盤
                </span>
              </div>
              <button
                type="button"
                @click="triggerAddMoreFiles"
                class="inline-flex items-center gap-1 text-xs text-terracotta hover:text-copper font-medium cursor-pointer transition-colors"
              >
                <svg class="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2">
                  <path stroke-linecap="round" stroke-linejoin="round" d="M12 4.5v15m7.5-7.5h-15" />
                </svg>
                <span>加入其他模型同盤列印</span>
              </button>
            </div>

            <div class="space-y-2 max-h-48 overflow-y-auto pr-1">
              <div
                v-for="item in plateItems"
                :key="item.id"
                class="flex items-center justify-between gap-3 rounded border border-clay/70 bg-linen/60 px-3 py-2 text-xs"
              >
                <div class="min-w-0 flex-1 flex items-center gap-2">
                  <span class="truncate text-charcoal font-medium" :title="item.file.name">{{ item.file.name }}</span>
                  <span class="text-light-gray shrink-0">{{ (item.file.size / 1024 / 1024).toFixed(2) }} MB</span>
                </div>
                <div class="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    @click="adjustItemQty(item, -1)"
                    :disabled="item.qty <= 1"
                    class="w-6 h-6 rounded border border-clay bg-cream text-charcoal hover:border-terracotta disabled:opacity-40 disabled:cursor-not-allowed flex items-center justify-center cursor-pointer"
                    aria-label="減少數量"
                  >
                    −
                  </button>
                  <span class="w-8 text-center font-mono text-charcoal font-medium tabular-nums">×{{ item.qty }}</span>
                  <button
                    type="button"
                    @click="adjustItemQty(item, 1)"
                    :disabled="totalModelCount >= 20"
                    class="w-6 h-6 rounded border border-clay bg-cream text-charcoal hover:border-terracotta disabled:opacity-40 disabled:cursor-not-allowed flex items-center justify-center cursor-pointer"
                    aria-label="增加數量"
                  >
                    +
                  </button>
                  <button
                    v-if="plateItems.length > 1"
                    type="button"
                    @click="removePlateItem(item.id)"
                    class="ml-1 text-light-gray hover:text-rose transition-colors cursor-pointer px-1"
                    title="移除此模型"
                    aria-label="移除此模型"
                  >
                    &times;
                  </button>
                </div>
              </div>
            </div>

            <p v-if="addError" class="mt-2 text-xs text-rose">{{ addError }}</p>
          </div>

          <!-- Printables 來源與授權提醒 -->
          <div v-if="sourceInfo" class="mt-3 flex gap-3 rounded-lg border border-clay bg-cream/60 px-4 py-3 text-xs">
            <img
              v-if="sourceInfo.thumbnail"
              :src="sourceInfo.thumbnail"
              alt=""
              referrerpolicy="no-referrer"
              class="w-16 h-16 shrink-0 rounded object-cover border border-clay"
            />
            <div class="min-w-0">
              <p class="text-charcoal">
                來源：
                <a :href="sourceInfo.url" target="_blank" rel="noopener noreferrer" class="underline underline-offset-4 hover:text-terracotta">{{ sourceInfo.name }}</a>
                <span class="text-warm-gray"> · {{ sourceInfo.author }}</span>
              </p>
              <p class="mt-1 text-warm-gray">授權條款：{{ sourceInfo.license }}</p>
              <p class="mt-1 text-light-gray">代工列印屬商業行為，請確認授權允許商業使用，或已取得原作者同意。</p>
            </div>
          </div>
        </div>

        <!-- Right: Pricing -->
        <div class="lg:col-span-2 animate-fade-in" style="animation-delay: 150ms">
          <p class="text-xs tracking-[0.15em] uppercase text-warm-gray mb-4">報價試算</p>

          <!-- Error -->
          <div v-if="error" class="bg-rose/5 border border-rose/20 rounded-lg p-5 mb-4">
            <p class="text-rose text-sm">{{ error }}</p>
            <button
              v-if="!scaledOversize"
              type="button"
              @click="estimate(expandedFiles, scalePercent, orientation)"
              class="mt-3 text-xs text-warm-gray hover:text-charcoal underline underline-offset-4 transition-colors cursor-pointer"
            >
              重新嘗試
            </button>
          </div>
          <div v-else-if="scaledOversize" class="bg-rose/5 border border-rose/20 rounded-lg p-5 mb-4">
            <p class="text-rose text-sm">目前縮放比例會超出成型範圍，請拉動左側拉桿縮小後再報價。</p>
          </div>

          <PriceCard :result="result" :loading="loading" />
        </div>
      </div>
    </section>
  </div>
</template>
