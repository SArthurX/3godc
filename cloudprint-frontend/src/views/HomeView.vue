<script setup>
import { ref, computed, onUnmounted } from 'vue'
import StlDropzone from '../components/StlDropzone.vue'
import PrintablesImport from '../components/PrintablesImport.vue'
import StlPreview from '../components/StlPreview.vue'
import GcodePreview from '../components/GcodePreview.vue'
import PriceCard from '../components/PriceCard.vue'
import { useSliceEstimate } from '../composables/useSliceEstimate.js'

const selectedFile = ref(null)
const sourceInfo = ref(null) // Printables 匯入時的模型來源資訊
const hasFile = computed(() => !!selectedFile.value)
const previewTab = ref('model') // 'model' | 'gcode'
const userPickedTab = ref(false)
const gcodeReady = ref(false)
const gcodeError = ref('')
const jobId = computed(() => result.value?.job_id || '')
const gcodeState = computed(() => {
  if (gcodeReady.value) return 'ready'
  if (error.value || gcodeError.value) return 'failed'
  return 'pending' // 切片中或 G-code 載入中
})
const tabs = computed(() => [
  { key: 'gcode', label: '切片預覽', disabled: !gcodeReady.value, hint: gcodeState.value === 'pending' ? '切片中…' : '' },
  { key: 'model', label: '模型預覽', disabled: false, hint: '' },
])
const { estimate, loading, result, error, reset } = useSliceEstimate()
const scalePercent = ref(100)

// 成型範圍 (mm)，需與後端 BUILD_VOLUME 一致
const BUILD_VOLUME = { x: 220, y: 220, z: 240 }
const SLICE_DEBOUNCE_MS = 600
const baseDims = ref(null)
const SCALE_MIN = 10
const SCALE_MAX = 200

// 以原始尺寸推算「剛好放得進成型範圍」的最大縮放比例（留 1% 餘裕給切片器的擺放邊界）
const fitScale = computed(() => {
  const d = baseDims.value
  if (!d) return 100
  const ratios = [BUILD_VOLUME.x / d.x, BUILD_VOLUME.y / d.y, BUILD_VOLUME.z / d.z].filter(Number.isFinite)
  return Math.max(SCALE_MIN, Math.min(SCALE_MAX, Math.floor(Math.min(...ratios) * 99)))
})
const scaledOversize = computed(() => !!baseDims.value && scalePercent.value > fitScale.value)

let sliceTimer = null
function onBaseDimensions(dims) {
  baseDims.value = dims
}

// 拉桿調整：預覽即時縮放，停手後才重新切片報價
function onScaleInput() {
  clearTimeout(sliceTimer)
  resetPreview()
  reset() // 清掉舊報價與錯誤，並中止進行中的切片
  if (scaledOversize.value) return // 前端已知超限，不浪費一次切片
  sliceTimer = setTimeout(() => estimate(selectedFile.value, scalePercent.value), SLICE_DEBOUNCE_MS)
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

function onDropzoneSelected(file) {
  sourceInfo.value = null
  onFileSelected(file)
}

function onPrintablesImported(file, info) {
  sourceInfo.value = info
  onFileSelected(file)
}

function onFileSelected(file) {
  clearTimeout(sliceTimer)
  selectedFile.value = file
  baseDims.value = null
  scalePercent.value = 100
  resetPreview()
  reset()
  estimate(file)
}

function onReset() {
  clearTimeout(sliceTimer)
  sourceInfo.value = null
  selectedFile.value = null
  baseDims.value = null
  scalePercent.value = 100
  resetPreview()
  reset()
}
</script>

<template>
  <div class="animate-fade-in">
    <!-- ── Hero Section (before upload) ──────────── -->
    <section v-if="!hasFile" class="min-h-[80vh] flex flex-col items-center justify-center px-6 py-16">
      <div class="text-center mb-12 max-w-lg">
        <p class="text-xs tracking-[0.2em] uppercase text-warm-gray mb-4">3D Printing Service</p>
        <h1 class="font-heading text-4xl md:text-5xl text-charcoal font-medium leading-tight mb-4">
          以工藝之心<br />印生活之美
        </h1>
        <p class="text-warm-gray text-sm leading-relaxed max-w-md mx-auto">
          上傳您的 3D 模型，我們為您精心列印每一件作品。<br />
          從花瓶到飾品，讓數位設計化為觸手可及的日常美學。
        </p>
      </div>

      <div class="w-full max-w-xl">
        <StlDropzone @file-selected="onDropzoneSelected" />
        <div class="mt-8">
          <PrintablesImport @imported="onPrintablesImported" />
        </div>
      </div>

      <!-- Features -->
      <div class="mt-16 grid grid-cols-3 gap-8 max-w-lg stagger-children">
        <div class="text-center animate-slide-up">
          <div class="w-10 h-10 mx-auto mb-3 rounded-full border border-clay flex items-center justify-center">
            <svg class="w-4 h-4 text-terracotta" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
              <path stroke-linecap="round" stroke-linejoin="round" d="M12 16.5V9.75m0 0 3 3m-3-3-3 3M6.75 19.5a4.5 4.5 0 0 1-1.41-8.775 5.25 5.25 0 0 1 10.233-2.33 3 3 0 0 1 3.758 3.848A3.752 3.752 0 0 1 18 19.5H6.75Z" />
            </svg>
          </div>
          <p class="text-xs tracking-[0.1em] uppercase text-warm-gray">上傳模型</p>
        </div>
        <div class="text-center animate-slide-up">
          <div class="w-10 h-10 mx-auto mb-3 rounded-full border border-clay flex items-center justify-center">
            <svg class="w-4 h-4 text-terracotta" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
              <path stroke-linecap="round" stroke-linejoin="round" d="M9.568 3H5.25A2.25 2.25 0 0 0 3 5.25v4.318c0 .597.237 1.17.659 1.591l9.581 9.581c.699.699 1.78.872 2.607.33a18.095 18.095 0 0 0 5.223-5.223c.542-.827.369-1.908-.33-2.607L11.16 3.66A2.25 2.25 0 0 0 9.568 3Z" />
              <path stroke-linecap="round" stroke-linejoin="round" d="M6 6h.008v.008H6V6Z" />
            </svg>
          </div>
          <p class="text-xs tracking-[0.1em] uppercase text-warm-gray">即時報價</p>
        </div>
        <div class="text-center animate-slide-up">
          <div class="w-10 h-10 mx-auto mb-3 rounded-full border border-clay flex items-center justify-center">
            <svg class="w-4 h-4 text-terracotta" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
              <path stroke-linecap="round" stroke-linejoin="round" d="m21 7.5-9-5.25L3 7.5m18 0-9 5.25m9-5.25v9l-9 5.25M3 7.5l9 5.25M3 7.5v9l9 5.25m0-9v9" />
            </svg>
          </div>
          <p class="text-xs tracking-[0.1em] uppercase text-warm-gray">精心印製</p>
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
            :scale="scalePercent"
            @dimensions="onBaseDimensions"
          />
          <GcodePreview
            v-show="previewTab === 'gcode'"
            :active="previewTab === 'gcode'"
            :job-id="jobId"
            @loaded="onGcodeLoaded"
            @error="onGcodeError"
          />

          <!-- 縮放拉桿：預覽即時變化，停手後重新切片報價 -->
          <div class="mt-4 rounded-lg border border-clay bg-cream/60 px-4 py-3">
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
              @input="onScaleInput"
              class="w-full accent-terracotta cursor-pointer"
              aria-label="模型縮放比例"
            />
            <div class="mt-2 flex items-center justify-between text-xs">
              <span :class="scaledOversize ? 'text-rose' : 'text-light-gray'">
                {{ scaledOversize ? '超出成型範圍，請縮小' : `成型範圍內最大 ${fitScale}%` }}
              </span>
              <div class="flex gap-3 text-warm-gray">
                <button type="button" class="underline underline-offset-4 hover:text-charcoal" @click="scalePercent = 100; onScaleInput()">原始大小</button>
                <button type="button" class="underline underline-offset-4 hover:text-charcoal" @click="applyFitScale">縮到最大可印</button>
              </div>
            </div>
          </div>

          <!-- File info -->
          <div class="mt-4 flex items-center gap-3 text-xs text-light-gray">
            <span>{{ selectedFile?.name }}</span>
            <span class="text-clay">·</span>
            <span>{{ (selectedFile?.size / 1024 / 1024).toFixed(2) }} MB</span>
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
              @click="estimate(selectedFile, scalePercent)"
              class="mt-3 text-xs text-warm-gray hover:text-charcoal underline underline-offset-4 transition-colors"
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
