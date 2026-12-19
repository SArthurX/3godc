<script setup>
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import StlDropzone from '../components/StlDropzone.vue'
import PrintablesImport from '../components/PrintablesImport.vue'
import StlPreview from '../components/StlPreview.vue'
import GcodePreview from '../components/GcodePreview.vue'
import PriceCard from '../components/PriceCard.vue'
import MaterialSelector from '../components/MaterialSelector.vue'
import { useSliceEstimate } from '../composables/useSliceEstimate.js'
import {
  availableMaterials,
  availablePrinters,
  fleetStatus,
  formatPublicMaterialLabel,
  loadSiteConfig,
  siteMeta,
  slicerConfig,
} from '../composables/useSiteConfig.js'
import { useOnceHint } from '../composables/useOnceHint.js'
import { useOnboardingGuide } from '../composables/useOnboardingGuide.js'
import { t, isEnglish, formatApiError } from '../composables/useI18n.js'

const { openIfFirstVisit, setWorkspaceActive } = useOnboardingGuide()
let onboardingTimer = null

onMounted(() => {
  loadSiteConfig()
  onboardingTimer = setTimeout(() => {
    openIfFirstVisit()
  }, 350)
})

const plateItems = ref([]) // [{ id, file, qty }]
let nextItemId = 1
const addMoreInput = ref(null)
const addErrorState = ref(null)
const addError = computed(() =>
  addErrorState.value ? t(addErrorState.value.key, addErrorState.value.params) : ''
)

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
watch(
  hasFile,
  (active) => {
    setWorkspaceActive(active)
    if (active) clearTimeout(onboardingTimer)
  },
  { immediate: true }
)
const previewTab = ref('model') // 'model' | 'gcode'
const userPickedTab = ref(false)
const gcodeReady = ref(false)
const gcodeError = ref('')
const stlPreviewRef = ref(null)
const gcodePreviewRef = ref(null)
const orientationDropdownRef = ref(null)
const orientationMenuOpen = ref(false)
const {
  visible: showOrientationTip,
  showIfFirst: showOrientationTipOnce,
  dismiss: dismissOrientationTip,
} = useOnceHint('slice_orientation')
const jobId = computed(() => result.value?.job_id || '')
const gcodeState = computed(() => {
  if (gcodeReady.value) return 'ready'
  if (error.value || gcodeError.value) return 'failed'
  return 'pending' // 切片中或 G-code 載入中
})
const tabs = computed(() => [
  { key: 'gcode', label: t('home.tabGcode'), disabled: !gcodeReady.value, hint: gcodeState.value === 'pending' ? t('home.tabSlicingHint') : '' },
  { key: 'model', label: t('home.tabModel'), disabled: false, hint: '' },
])
const { estimate, loading, result, error, errorInfo, reset, hasCache } = useSliceEstimate()
const scalePercent = ref(100)

const displaySliceError = computed(() => {
  if (!error.value) return ''
  const info = errorInfo.value
  const code = info?.code
  if (code === 'MODEL_OVERSIZE') {
    if (isEnglish.value && info?.max_scale_percent) {
      const dims = info.dimensions
      const lims = info.limits
      const overAxes = []
      if (dims && lims) {
        for (const axis of ['x', 'y', 'z']) {
          if (Number(dims[axis]) > Number(lims[axis])) {
            overAxes.push(`${axis.toUpperCase()} ${Number(dims[axis]).toFixed(1)}mm (max ${Math.round(Number(lims[axis]))}mm)`)
          }
        }
      }
      if (overAxes.length > 0) {
        return t('home.oversizeErrorWithAxes', {
          axes: overAxes.join(', '),
          maxScale: info.max_scale_percent,
        })
      }
      return t('home.oversizeErrorWithScale', { maxScale: info.max_scale_percent })
    }
    if (!isEnglish.value && error.value) return error.value
    return formatApiError('MODEL_OVERSIZE', error.value)
  }
  if (code === 'PRINTER_NOT_FOUND' || code === 'PRINTER_DISABLED' || code === 'PROFILE_NOT_ALLOWED') {
    return isEnglish.value ? t('home.errorPrinterUnavailable') : (error.value || t('home.errorPrinterUnavailable'))
  }
  if (code === 'FILE_READ_ERROR') {
    return isEnglish.value ? t('home.errorFileRead') : (error.value || t('home.errorFileRead'))
  }
  if (code === 'SLICE_FAILED') {
    return isEnglish.value ? t('home.errorSliceFailed') : (error.value || t('home.errorSliceFailed'))
  }
  if (code) {
    return formatApiError(code, error.value)
  }
  if (isEnglish.value) {
    const raw = String(error.value)
    if (raw.includes('超過') && raw.includes('MB')) return formatApiError('FILE_TOO_LARGE', raw)
    if (raw.includes('超時')) return formatApiError('SLICER_TIMEOUT', raw)
    if (raw.includes('連線錯誤')) return formatApiError('NETWORK_ERROR', raw)
    if (raw.includes('格式不正確') || raw.includes('驗證失敗')) return formatApiError('INVALID_FILE_TYPE', raw)
    if (raw.includes('請選擇有效')) return formatApiError('EMPTY_FILE', raw)
    if (raw.includes('切片失敗')) return t('home.errorSliceFailed')
  }
  return formatApiError('', error.value)
})

// 擺放方向策略 (三選項拉桿)
// 0: original (原始), 1: ground_largest (面積最大擺放), 2: algorithm_best (演算法最佳 --orient)
const orientationOptions = computed(() => [
  {
    value: 'original',
    name: t('home.orientationOriginalName'),
    shortLabel: t('home.orientationOriginalShort'),
    hint: t('home.orientationOriginalHint'),
  },
  {
    value: 'ground_largest',
    name: t('home.orientationLargestName'),
    shortLabel: t('home.orientationLargestShort'),
    hint: t('home.orientationLargestHint'),
  },
  {
    value: 'algorithm_best',
    name: t('home.orientationAutoName'),
    shortLabel: t('home.orientationAutoShort'),
    hint: t('home.orientationAutoHint'),
  },
])
const orientationIndex = ref(0)
const orientation = computed(() => orientationOptions.value[orientationIndex.value]?.value || 'original')
const currentOrientationOption = computed(() => orientationOptions.value[orientationIndex.value] || orientationOptions.value[0])

// 強度預設檔（綁定安全驗證過的外牆層數與填充密度）
const strengthOptions = computed(() => [
  {
    value: 'standard',
    label: t('home.strengthStandardLabel'),
    sublabel: t('home.strengthStandardSublabel'),
    walls: 2,
    infill: null, // 沿用啟用 3MF 設定檔預設
    hint: t('home.strengthStandardHint'),
  },
  {
    value: 'durable',
    label: t('home.strengthDurableLabel'),
    sublabel: t('home.strengthDurableSublabel'),
    walls: 3,
    infill: '25%',
    hint: t('home.strengthDurableHint'),
  },
  {
    value: 'strong',
    label: t('home.strengthStrongLabel'),
    sublabel: t('home.strengthStrongSublabel'),
    walls: 4,
    infill: '40%',
    hint: t('home.strengthStrongHint'),
  },
])
const strength = ref('standard')
const currentStrengthOption = computed(
  () => strengthOptions.value.find((opt) => opt.value === strength.value) || strengthOptions.value[0]
)
// ── 材質／顏色選擇與自動派工規格（隱藏機台廠牌型號，由後端依尺寸與閒置負載自動分配） ──
const selectedMaterialKey = ref('')

watch(
  () => availableMaterials.map((m) => m.key).join('|'),
  () => {
    if (availableMaterials.length === 0) {
      selectedMaterialKey.value = ''
      return
    }
    if (!availableMaterials.some((m) => m.key === selectedMaterialKey.value)) {
      const preferred = availableMaterials.find((m) => m.idleCount > 0) || availableMaterials[0]
      selectedMaterialKey.value = preferred?.key || ''
    }
  },
  { immediate: true }
)

const hasAnyEnabledPrinter = computed(() =>
  availablePrinters.length === 0
    ? slicerConfig.configured
    : fleetStatus.totalEnabled > 0 || availablePrinters.some((p) => p.enabled !== false)
)
const isPrinterConfigured = computed(
  () => availableMaterials.length > 0 || availablePrinters.length > 0 || slicerConfig.configured
)

const activeMaterialSpec = computed(() => {
  if (availableMaterials.length > 0) {
    return (
      availableMaterials.find((m) => m.key === selectedMaterialKey.value) ||
      availableMaterials[0] ||
      null
    )
  }
  if (!slicerConfig.configured) return null
  return {
    key: '',
    label: formatPublicMaterialLabel({
      materialDisplayName: slicerConfig.materialDisplayName,
      filamentType: slicerConfig.filamentType,
      filamentName: slicerConfig.filamentName,
    }),
    filamentType: slicerConfig.filamentType || '',
    color: slicerConfig.filamentColor || '',
    maxBuildVolume: slicerConfig.buildVolume || null,
    idleCount: 1,
    printerCount: 1,
    candidates: [],
  }
})

const activePrimaryCandidate = computed(() => activeMaterialSpec.value?.candidates?.[0] || null)

const activeMaterialLabel = computed(() => activeMaterialSpec.value?.label || '')
const activeFilamentColor = computed(
  () => activeMaterialSpec.value?.color || result.value?.filament_color || slicerConfig.filamentColor || ''
)
const activeLayerHeight = computed(
  () => activePrimaryCandidate.value?.layerHeight ?? slicerConfig.layerHeight
)
const activeInfillDensity = computed(
  () => activePrimaryCandidate.value?.infillDensity || slicerConfig.infillDensity || ''
)

const activeSliceOptions = computed(() => {
  const matKey = activeMaterialSpec.value?.key || ''
  if (matKey) {
    return { materialKey: matKey }
  }
  return { profileId: slicerConfig.activeProfileId || '' }
})

// STL 縮放檢核採用此材質支援之最大成型範圍；G-code 3D 預覽則對齊實際派工機台熱床尺寸
const buildVolume = computed(
  () => activeMaterialSpec.value?.maxBuildVolume || slicerConfig.buildVolume || null
)
const gcodeBuildVolume = computed(() => {
  const dispatchedPid = result.value?.printer_id
  if (dispatchedPid) {
    const cand = activeMaterialSpec.value?.candidates?.find((c) => c.printerId === dispatchedPid)
    if (cand?.buildVolume) return cand.buildVolume
    const pr = availablePrinters.find((p) => p.id === dispatchedPid)
    if (pr?.buildVolume) return pr.buildVolume
  }
  return activePrimaryCandidate.value?.buildVolume || buildVolume.value
})

const activePrinterMeta = computed(() => ({
  printerId: result.value?.printer_id || activePrimaryCandidate.value?.printerId || '',
  profileId: result.value?.profile_id || activePrimaryCandidate.value?.profileId || '',
  filamentSlot:
    result.value?.filament_slot !== undefined && result.value?.filament_slot !== null
      ? result.value.filament_slot
      : (activePrimaryCandidate.value?.filamentSlot ?? null),
  materialLabel: activeMaterialLabel.value,
  filamentColor: activeFilamentColor.value,
  buildVolume: gcodeBuildVolume.value,
  layerHeight: activeLayerHeight.value,
  infillDensity: activeInfillDensity.value,
}))

const activeStrengthSpecText = computed(() => {
  const opt = currentStrengthOption.value
  const infillText = opt.infill || activeInfillDensity.value || '10%'
  if (activeLayerHeight.value) {
    return t('home.strengthSpecWithLayer', {
      layer: activeLayerHeight.value,
      walls: opt.walls,
      infill: infillText,
    })
  }
  return t('home.strengthSpecNoLayer', {
    walls: opt.walls,
    infill: infillText,
  })
})

const SLICE_DEBOUNCE_MS = 600
const baseDims = ref(null)
const SCALE_MIN = 10
const SCALE_MAX = 200

// 以原始尺寸推算「剛好放得進成型範圍」的最大縮放比例（留 1% 餘裕給切片器的擺放邊界）
const fitScale = computed(() => {
  const d = baseDims.value
  const v = buildVolume.value
  if (!d || !v || !(v.x > 0) || !(v.y > 0) || !(v.z > 0)) return 100
  const ratios = [v.x / d.x, v.y / d.y, v.z / d.z].filter(Number.isFinite)
  return Math.max(SCALE_MIN, Math.min(SCALE_MAX, Math.floor(Math.min(...ratios) * 99)))
})
const scaledOversize = computed(() => !!baseDims.value && !!buildVolume.value && scalePercent.value > fitScale.value)

let sliceTimer = null
function onBaseDimensions(dims) {
  baseDims.value = dims
}

// 排程切片試算：若已有快取則秒切 (0ms)，未快取則防抖送出
function triggerSliceEstimate() {
  clearTimeout(sliceTimer)
  if (scaledOversize.value || expandedFiles.value.length === 0) return
  const opts = activeSliceOptions.value

  // 1. 若前端已有此 (files, scale, orientation, strength, printer) 組合的快取，立即套用，不等待防抖
  if (hasCache(expandedFiles.value, scalePercent.value, orientation.value, strength.value, opts)) {
    estimate(expandedFiles.value, scalePercent.value, orientation.value, strength.value, opts)
    if (gcodeReady.value && !userPickedTab.value) {
      previewTab.value = 'gcode'
    }
    return
  }

  // 2. 未命中快取：重置預覽與報價，啟動防抖計時
  resetPreview()
  reset()
  sliceTimer = setTimeout(() => {
    estimate(expandedFiles.value, scalePercent.value, orientation.value, strength.value, activeSliceOptions.value)
  }, SLICE_DEBOUNCE_MS)
}

watch(jobId, (newId, oldId) => {
  if (newId && newId !== oldId) {
    gcodeReady.value = false
    gcodeError.value = ''
  }
})

// 拉動縮放拉桿時：3D 模型預覽即時縮放，若命中本機快取則即時更新報價，未命中則等放開滑鼠 (@change) 才送出切片
function onScaleDrag() {
  clearTimeout(sliceTimer)
  if (scaledOversize.value || expandedFiles.value.length === 0) return
  const opts = activeSliceOptions.value
  if (hasCache(expandedFiles.value, scalePercent.value, orientation.value, strength.value, opts)) {
    estimate(expandedFiles.value, scalePercent.value, orientation.value, strength.value, opts)
    return
  }
  if (previewTab.value === 'gcode') {
    previewTab.value = 'model'
  }
}

function onScaleInput() {
  triggerSliceEstimate()
}

function selectMaterial(matKey) {
  if (!matKey || selectedMaterialKey.value === matKey) return
  if (!availableMaterials.some((m) => m.key === matKey)) return
  selectedMaterialKey.value = matKey
  if (expandedFiles.value.length === 0) return
  if (scaledOversize.value) {
    clearTimeout(sliceTimer)
    resetPreview()
    reset()
    return
  }
  triggerSliceEstimate()
}

function selectOrientation(idx) {
  orientationMenuOpen.value = false
  dismissOrientationTip()
  if (orientationIndex.value === idx) return
  orientationIndex.value = idx
  triggerSliceEstimate()
}

function selectStrength(nextStrength) {
  if (strength.value === nextStrength) return
  strength.value = nextStrength
  triggerSliceEstimate()
}

function toggleOrientationMenu() {
  dismissOrientationTip()
  orientationMenuOpen.value = !orientationMenuOpen.value
}

function openOrientationFromTip() {
  dismissOrientationTip()
  orientationMenuOpen.value = true
}

function onResetActiveCamera() {
  if (previewTab.value === 'gcode') {
    gcodePreviewRef.value?.resetCamera()
  } else {
    stlPreviewRef.value?.resetCamera()
  }
}

function handleDocumentPointerDown(event) {
  if (!orientationMenuOpen.value) return
  if (orientationDropdownRef.value && !orientationDropdownRef.value.contains(event.target)) {
    orientationMenuOpen.value = false
  }
}

function applyFitScale() {
  scalePercent.value = fitScale.value
  onScaleInput()
}

onMounted(() => {
  document.addEventListener('pointerdown', handleDocumentPointerDown)
})

onUnmounted(() => {
  clearTimeout(sliceTimer)
  clearTimeout(onboardingTimer)
  setWorkspaceActive(false)
  document.removeEventListener('pointerdown', handleDocumentPointerDown)
})

function selectTab(tab) {
  if (tab.disabled) return
  userPickedTab.value = true
  previewTab.value = tab.key
}

function onGcodeLoaded() {
  gcodeReady.value = true
  gcodeError.value = ''
  showOrientationTipOnce()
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
  addErrorState.value = null
  plateItems.value = list.slice(0, 20).map((f) => ({
    id: nextItemId++,
    file: f,
    qty: 1,
  }))
  baseDims.value = null
  scalePercent.value = 100
  orientationIndex.value = 0 // 預設使用原始設計朝向
  strength.value = 'standard'
  orientationMenuOpen.value = false
  showOrientationTip.value = false
  resetPreview()
  reset()
  estimate(expandedFiles.value, 100, 'original', 'standard', activeSliceOptions.value)
}

function triggerAddMoreFiles() {
  addErrorState.value = null
  if (addMoreInput.value) {
    addMoreInput.value.value = ''
    addMoreInput.value.click()
  }
}

function onAddMoreFilesChange(event) {
  const rawList = Array.from(event.target.files || []).filter(Boolean)
  if (rawList.length === 0) return
  addErrorState.value = null

  const maxMb = Number(siteMeta.maxUploadSizeMb || 50)
  const maxBytes = maxMb * 1024 * 1024

  if (totalModelCount.value + rawList.length > 20) {
    addErrorState.value = { key: 'home.addErrorMaxCount', params: { max: 20 } }
    return
  }

  let currentBytes = expandedFiles.value.reduce((acc, f) => acc + (f?.size || 0), 0)
  for (const f of rawList) {
    const lower = (f.name || '').toLowerCase()
    if (!lower.endsWith('.stl') && !lower.endsWith('.3mf')) {
      addErrorState.value = { key: 'home.addErrorInvalidFormat', params: { name: f.name } }
      return
    }
    currentBytes += f.size || 0
  }

  if (currentBytes > maxBytes) {
    addErrorState.value = { key: 'home.addErrorMaxSize', params: { max: maxMb } }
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
  addErrorState.value = null
  const nextQty = (Number(item.qty) || 1) + delta
  if (nextQty < 1) return
  if (delta > 0 && totalModelCount.value >= 20) {
    addErrorState.value = { key: 'home.addErrorMaxCount', params: { max: 20 } }
    return
  }
  const maxMb = Number(siteMeta.maxUploadSizeMb || 50)
  const maxBytes = maxMb * 1024 * 1024
  const currentBytes = expandedFiles.value.reduce((acc, f) => acc + (f?.size || 0), 0)
  if (delta > 0 && currentBytes + (item.file?.size || 0) > maxBytes) {
    addErrorState.value = { key: 'home.addErrorMaxSize', params: { max: maxMb } }
    return
  }
  item.qty = nextQty
  triggerSliceEstimate()
}

function removePlateItem(itemId) {
  addErrorState.value = null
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
  addErrorState.value = null
  baseDims.value = null
  scalePercent.value = 100
  orientationIndex.value = 0
  strength.value = 'standard'
  orientationMenuOpen.value = false
  showOrientationTip.value = false
  resetPreview()
  reset()
}
</script>

<template>
  <div class="animate-fade-in">
    <!-- ── Hero Section (before upload) ──────────── -->
    <section v-if="!hasFile" class="min-h-[80dvh] flex items-center max-w-6xl mx-auto px-4 sm:px-6 py-8 lg:py-20">
      <div class="w-full grid grid-cols-1 lg:grid-cols-12 gap-y-10 lg:gap-x-16 lg:gap-y-8 items-center">
        <!-- Left Top: Hero Copy -->
        <div class="lg:col-span-5 text-center lg:text-left lg:self-end">
          <p class="text-xs tracking-[0.2em] uppercase text-warm-gray mb-4">{{ t('home.heroEyebrow') }}</p>
          <h1 class="font-heading text-3xl sm:text-4xl md:text-5xl text-charcoal font-medium leading-tight mb-4">
            {{ t('home.heroTitleLine1') }}<br />{{ t('home.heroTitleLine2') }}
          </h1>
          <p class="text-warm-gray text-sm leading-relaxed max-w-md mx-auto lg:mx-0">
            {{ t('home.heroDescLine1') }}<br />
            {{ t('home.heroDescLine2') }}
          </p>
          <div
            v-if="siteMeta.announcement"
            class="mt-4 inline-flex items-start gap-2 rounded-lg border border-terracotta/30 bg-terracotta/10 px-3.5 py-2 text-xs text-charcoal text-left max-w-md mx-auto lg:mx-0"
          >
            <span class="w-1.5 h-1.5 rounded-full bg-terracotta mt-1.5 shrink-0"></span>
            <span>{{ siteMeta.announcement }}</span>
          </div>
          <!-- 材質與顏色選擇（顯示即時機台閒置狀態，系統自動分配機台） -->
          <MaterialSelector
            variant="hero"
            class="mt-5"
            :materials="availableMaterials"
            :active-material="activeMaterialSpec"
            :fleet-status="fleetStatus"
            :has-any-enabled-printer="hasAnyEnabledPrinter"
            :is-configured="isPrinterConfigured"
            @select-material="selectMaterial"
          />
        </div>

        <!-- Right: Dropzone & Printables Input (middle on mobile, right column on desktop) -->
        <div class="lg:col-span-7 lg:col-start-6 lg:row-start-1 lg:row-span-2 w-full max-w-xl mx-auto lg:max-w-none">
          <StlDropzone @files-selected="onDropzoneFilesSelected" />
          <div class="mt-8">
            <PrintablesImport @imported="onPrintablesImported" />
          </div>
        </div>

        <!-- Left Bottom: Features (bottom on mobile, under Hero Copy on desktop) -->
        <div class="lg:col-span-5 lg:self-start lg:pt-8 lg:border-t lg:border-clay/60 grid grid-cols-3 gap-3 sm:gap-8 max-w-md mx-auto lg:mx-0 w-full stagger-children">
          <div class="flex flex-col lg:flex-row items-center gap-2.5 text-center lg:text-left animate-slide-up">
            <div class="w-10 h-10 shrink-0 rounded-full border border-clay flex items-center justify-center">
              <svg class="w-4 h-4 text-terracotta" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
                <path stroke-linecap="round" stroke-linejoin="round" d="M12 16.5V9.75m0 0 3 3m-3-3-3 3M6.75 19.5a4.5 4.5 0 0 1-1.41-8.775 5.25 5.25 0 0 1 10.233-2.33 3 3 0 0 1 3.758 3.848A3.752 3.752 0 0 1 18 19.5H6.75Z" />
              </svg>
            </div>
            <p class="text-xs tracking-[0.1em] uppercase text-warm-gray">{{ t('home.featureUpload') }}</p>
          </div>
          <div class="flex flex-col lg:flex-row items-center gap-2.5 text-center lg:text-left animate-slide-up">
            <div class="w-10 h-10 shrink-0 rounded-full border border-clay flex items-center justify-center">
              <svg class="w-4 h-4 text-terracotta" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
                <path stroke-linecap="round" stroke-linejoin="round" d="M9.568 3H5.25A2.25 2.25 0 0 0 3 5.25v4.318c0 .597.237 1.17.659 1.591l9.581 9.581c.699.699 1.78.872 2.607.33a18.095 18.095 0 0 0 5.223-5.223c.542-.827.369-1.908-.33-2.607L11.16 3.66A2.25 2.25 0 0 0 9.568 3Z" />
                <path stroke-linecap="round" stroke-linejoin="round" d="M6 6h.008v.008H6V6Z" />
              </svg>
            </div>
            <p class="text-xs tracking-[0.1em] uppercase text-warm-gray">{{ t('home.featureQuote') }}</p>
          </div>
          <div class="flex flex-col lg:flex-row items-center gap-2.5 text-center lg:text-left animate-slide-up">
            <div class="w-10 h-10 shrink-0 rounded-full border border-clay flex items-center justify-center">
              <svg class="w-4 h-4 text-terracotta" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
                <path stroke-linecap="round" stroke-linejoin="round" d="m21 7.5-9-5.25L3 7.5m18 0-9 5.25m9-5.25v9l-9 5.25M3 7.5l9 5.25M3 7.5v9l9 5.25m0-9v9" />
              </svg>
            </div>
            <p class="text-xs tracking-[0.1em] uppercase text-warm-gray">{{ t('home.featureCraft') }}</p>
          </div>
        </div>
      </div>
    </section>

    <!-- ── Workspace (after upload) ─────────────── -->
    <section v-else class="max-w-6xl mx-auto px-4 sm:px-6 py-6 sm:py-10">
      <!-- Back / Reset -->
      <button
        @click="onReset"
        class="inline-flex items-center gap-2 text-sm text-warm-gray hover:text-charcoal transition-colors duration-300 mb-8"
      >
        <svg class="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
          <path stroke-linecap="round" stroke-linejoin="round" d="M10.5 19.5 3 12m0 0 7.5-7.5M3 12h18" />
        </svg>
        <span class="tracking-wide">{{ t('home.reselectFiles') }}</span>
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
          <!-- 3D 預覽舞台：共用右上角「模型擺放」下拉選單與右下角「模型縮放」浮動控制 -->
          <div class="relative">
            <!-- v-show 保留兩個檢視器狀態；G-code 來自後端切片產物（job_id），切片完成自動切換 -->
            <StlPreview
              ref="stlPreviewRef"
              v-show="previewTab === 'model'"
              :active="previewTab === 'model'"
              :file="selectedFile"
              :files="expandedFiles"
              :scale="scalePercent"
              :slicing="loading"
              :build-volume="buildVolume"
              @dimensions="onBaseDimensions"
            />
            <GcodePreview
              ref="gcodePreviewRef"
              v-show="previewTab === 'gcode'"
              :active="previewTab === 'gcode'"
              :job-id="jobId"
              :build-volume="gcodeBuildVolume"
              :filament-color="activeFilamentColor"
              @loaded="onGcodeLoaded"
              @error="onGcodeError"
            />

            <!-- 右上角：旋轉提示 + 模型擺放下拉選單（取代原看底面按鈕）+ 重置視角 -->
            <div ref="orientationDropdownRef" class="absolute top-2.5 right-2.5 sm:top-3.5 sm:right-3.5 z-20 flex items-center gap-1.5 sm:gap-2">
              <div
                class="hidden sm:flex items-center gap-1.5 text-[11px] text-warm-gray bg-cream/85 backdrop-blur-xs border border-clay/60 px-2.5 py-1 rounded-md shadow-xs pointer-events-none"
              >
                <span class="w-1.5 h-1.5 rounded-full bg-sage"></span>
                <span class="tracking-wider">{{ t('home.rotateHint') }}</span>
              </div>

              <div class="relative flex items-center bg-cream/92 backdrop-blur-xs border border-clay rounded-md p-0.5 shadow-xs">
                <button
                  type="button"
                  @click="toggleOrientationMenu"
                  :aria-expanded="orientationMenuOpen"
                  class="inline-flex items-center gap-1.5 text-[11px] text-charcoal hover:text-terracotta hover:bg-linen/70 px-2.5 py-1 rounded transition-colors cursor-pointer"
                  :title="t('home.orientationButtonTitle')"
                >
                  <svg class="w-3.5 h-3.5 text-terracotta shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8">
                    <path stroke-linecap="round" stroke-linejoin="round" d="m21 7.5-9-5.25L3 7.5m18 0-9 5.25m9-5.25v9l-9 5.25M3 7.5l9 5.25M3 7.5v9l9 5.25m0-9v9" />
                  </svg>
                  <span class="font-medium">{{ t('home.orientationBadge', { label: currentOrientationOption.shortLabel }) }}</span>
                  <svg
                    class="w-3 h-3 text-warm-gray transition-transform duration-200"
                    :class="orientationMenuOpen ? 'rotate-180 text-terracotta' : ''"
                    fill="none"
                    viewBox="0 0 24 24"
                    stroke="currentColor"
                    stroke-width="2"
                  >
                    <path stroke-linecap="round" stroke-linejoin="round" d="m19.5 8.25-7.5 7.5-7.5-7.5" />
                  </svg>
                </button>

                <button
                  type="button"
                  @click="onResetActiveCamera"
                  class="inline-flex items-center gap-1 text-[11px] text-warm-gray hover:text-charcoal hover:bg-linen/70 px-2 py-1 rounded transition-colors cursor-pointer"
                  :title="t('home.resetCamera')"
                  :aria-label="t('home.resetCamera')"
                >
                  <svg class="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8">
                    <path stroke-linecap="round" stroke-linejoin="round" d="M16.023 9.348h4.992v-.001M2.985 19.644v-4.992m0 0h4.992m-4.993 0 3.181 3.183a8.25 8.25 0 0 0 13.803-3.7M4.031 9.865a8.25 8.25 0 0 1 13.803-3.7l3.181 3.182m0-4.991v4.99" />
                  </svg>
                </button>

                <!-- 模型擺放下拉選單 -->
                <div
                  v-if="orientationMenuOpen"
                  class="absolute top-full right-0 mt-1.5 w-64 max-w-[calc(100vw-2rem)] bg-cream/95 backdrop-blur-md border border-clay rounded-lg shadow-lg p-1.5 z-30 animate-fade-in"
                >
                  <div class="px-2.5 py-1 text-[10px] tracking-[0.15em] uppercase text-warm-gray border-b border-clay/50 mb-1">
                    {{ t('home.orientationMenuTitle') }}
                  </div>
                  <button
                    v-for="(opt, idx) in orientationOptions"
                    :key="opt.value"
                    type="button"
                    @click="selectOrientation(idx)"
                    class="w-full text-left px-2.5 py-2 rounded-md transition-colors flex items-start justify-between gap-2 cursor-pointer"
                    :class="orientationIndex === idx ? 'bg-terracotta/12 text-charcoal' : 'hover:bg-linen/80 text-charcoal'"
                  >
                    <div class="min-w-0">
                      <div class="text-xs font-medium flex items-center gap-1.5">
                        <span>{{ opt.name }}</span>
                      </div>
                      <p class="text-[11px] text-warm-gray mt-0.5 leading-snug">{{ opt.hint }}</p>
                    </div>
                    <span
                      v-if="orientationIndex === idx"
                      class="w-4 h-4 rounded-full bg-terracotta text-cream flex items-center justify-center shrink-0 mt-0.5 text-[10px]"
                    >
                      ✓
                    </span>
                  </button>
                </div>

                <!-- 首次切片完成提示氣泡：引導嘗試其他擺放方式 -->
                <div
                  v-if="showOrientationTip && !orientationMenuOpen"
                  class="absolute top-full right-0 mt-2.5 w-64 max-w-[calc(100vw-2rem)] bg-charcoal text-cream rounded-lg px-3.5 py-3 shadow-lg z-30 animate-fade-in"
                  role="status"
                >
                  <span class="absolute -top-1.5 right-14 w-3 h-3 bg-charcoal rotate-45"></span>
                  <div class="relative flex items-start justify-between gap-2">
                    <p class="text-xs font-medium tracking-wide text-cream">
                      {{ t('home.orientationTipTitle') }}
                    </p>
                    <button
                      type="button"
                      @click="dismissOrientationTip"
                      class="text-cream/60 hover:text-cream text-xs leading-none cursor-pointer px-1"
                      :aria-label="t('home.closeTipAria')"
                    >
                      &times;
                    </button>
                  </div>
                  <p class="relative mt-1 text-[11px] text-cream/80 leading-relaxed">
                    {{ t('home.orientationTipBody') }}
                  </p>
                  <div class="relative mt-2.5 flex items-center justify-end gap-2">
                    <button
                      type="button"
                      @click="dismissOrientationTip"
                      class="text-[11px] text-cream/70 hover:text-cream px-2 py-0.5 cursor-pointer"
                    >
                      {{ t('home.orientationTipAck') }}
                    </button>
                    <button
                      type="button"
                      @click="openOrientationFromTip"
                      class="text-[11px] bg-terracotta hover:bg-copper text-cream font-medium px-2.5 py-1 rounded transition-colors cursor-pointer"
                    >
                      {{ t('home.orientationTipAction') }}
                    </button>
                  </div>
                </div>
              </div>
            </div>

            <!-- 模型縮放控制卡片（手機置於預覽框下方，桌機浮動於右下角） -->
            <div
              class="mt-3 w-full sm:mt-0 sm:w-56 sm:absolute sm:bottom-3.5 sm:right-3.5 sm:z-20 bg-cream/92 backdrop-blur-xs border border-clay rounded-lg px-3.5 py-2.5 shadow-xs"
            >
              <div class="flex items-center justify-between mb-1">
                <label for="scale-slider" class="text-[10px] tracking-[0.15em] uppercase text-warm-gray font-medium">
                  {{ t('home.scaleTitle') }}
                </label>
                <span class="text-xs text-charcoal font-semibold tabular-nums">{{ scalePercent }}%</span>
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
                class="atelier-slider w-full h-4 my-0.5 block"
                :style="{
                  '--slider-pct': `${Math.max(0, Math.min(100, ((scalePercent - SCALE_MIN) / (SCALE_MAX - SCALE_MIN)) * 100))}%`,
                  '--slider-fill': scaledOversize ? 'var(--color-rose)' : 'var(--color-terracotta)',
                }"
                :aria-label="t('home.scaleSliderAria')"
              />
              <div class="mt-1 flex items-center justify-between text-[11px]">
                <span :class="scaledOversize ? 'text-rose font-medium' : 'text-light-gray'">
                  {{ scaledOversize ? t('home.scaleOversize') : t('home.scaleMax', { max: fitScale }) }}
                </span>
                <div class="flex gap-2 text-warm-gray">
                  <button
                    type="button"
                    class="underline underline-offset-2 hover:text-charcoal cursor-pointer"
                    @click="scalePercent = 100; onScaleInput()"
                  >
                    {{ t('home.scaleReset') }}
                  </button>
                  <button
                    type="button"
                    class="underline underline-offset-2 hover:text-charcoal cursor-pointer"
                    @click="applyFitScale"
                  >
                    {{ t('home.scaleMaxFit') }}
                  </button>
                </div>
              </div>
            </div>
          </div>

          <!-- 材質與顏色選擇（置於 3D 預覽下方，系統依模型尺寸與機台負載自動派工） -->
          <MaterialSelector
            variant="workspace"
            class="mt-4"
            :materials="availableMaterials"
            :active-material="activeMaterialSpec"
            :fleet-status="fleetStatus"
            :base-dims="baseDims"
            :scale-percent="scalePercent"
            :has-any-enabled-printer="hasAnyEnabledPrinter"
            :is-configured="isPrinterConfigured"
            @select-material="selectMaterial"
          />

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
                <span class="text-[11px] tracking-[0.15em] uppercase text-warm-gray font-medium">{{ t('home.plateListTitle') }}</span>
                <span class="text-[11px] px-2 py-0.5 rounded-full bg-linen border border-clay/80 text-charcoal font-medium">
                  {{
                    totalModelCount === 1
                      ? t('home.plateSummaryOne', { size: totalSizeMb })
                      : t('home.plateSummaryMany', { count: totalModelCount, size: totalSizeMb })
                  }}
                </span>
                <span
                  v-if="totalModelCount > 1"
                  class="text-[11px] px-2 py-0.5 rounded-full bg-terracotta/10 text-terracotta font-medium"
                >
                  {{ t('home.autoArrangeBadge') }}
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
                <span>{{ t('home.addMoreModels') }}</span>
              </button>
            </div>

            <div class="space-y-2 max-h-48 overflow-y-auto pr-1">
              <div
                v-for="item in plateItems"
                :key="item.id"
                class="flex flex-wrap items-center justify-between gap-2 sm:gap-3 rounded border border-clay/70 bg-linen/60 px-3 py-2 text-xs"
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
                    :aria-label="t('home.decreaseQty')"
                  >
                    −
                  </button>
                  <span class="w-8 text-center font-mono text-charcoal font-medium tabular-nums">×{{ item.qty }}</span>
                  <button
                    type="button"
                    @click="adjustItemQty(item, 1)"
                    :disabled="totalModelCount >= 20"
                    class="w-6 h-6 rounded border border-clay bg-cream text-charcoal hover:border-terracotta disabled:opacity-40 disabled:cursor-not-allowed flex items-center justify-center cursor-pointer"
                    :aria-label="t('home.increaseQty')"
                  >
                    +
                  </button>
                  <button
                    v-if="plateItems.length > 1"
                    type="button"
                    @click="removePlateItem(item.id)"
                    class="ml-1 text-light-gray hover:text-rose transition-colors cursor-pointer px-1"
                    :title="t('home.removeModel')"
                    :aria-label="t('home.removeModel')"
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
                {{ t('home.sourceLabel') }}
                <a :href="sourceInfo.url" target="_blank" rel="noopener noreferrer" class="underline underline-offset-4 hover:text-terracotta">{{ sourceInfo.name }}</a>
                <span class="text-warm-gray"> · {{ sourceInfo.author }}</span>
              </p>
              <p class="mt-1 text-warm-gray">{{ t('home.licenseLabel', { license: sourceInfo.license }) }}</p>
              <p class="mt-1 text-light-gray">{{ t('home.commercialLicenseNote') }}</p>
            </div>
          </div>
        </div>

        <!-- Right: Pricing (報價明細置頂不位移，列印強度移至下方) -->
        <div class="lg:col-span-2 animate-fade-in" style="animation-delay: 150ms">
          <p class="text-xs tracking-[0.15em] uppercase text-warm-gray mb-4">{{ t('home.estimateHeading') }}</p>

          <!-- Error -->
          <div v-if="displaySliceError" class="bg-rose/5 border border-rose/20 rounded-lg p-5 mb-4">
            <p class="text-rose text-sm">{{ displaySliceError }}</p>
            <button
              v-if="!scaledOversize"
              type="button"
              @click="estimate(expandedFiles, scalePercent, orientation, strength, activeSliceOptions)"
              class="mt-3 text-xs text-warm-gray hover:text-charcoal underline underline-offset-4 transition-colors cursor-pointer"
            >
              {{ t('home.retryEstimate') }}
            </button>
          </div>
          <div v-else-if="scaledOversize" class="bg-rose/5 border border-rose/20 rounded-lg p-5 mb-4">
            <p class="text-rose text-sm">{{ t('home.scaledOversizeNotice') }}</p>
          </div>

          <PriceCard :result="result" :loading="loading" :printer-meta="activePrinterMeta" />

          <!-- 列印強度 3 檔選擇（置於報價明細下方：日常擺飾 / 加強耐用 / 高強度） -->
          <div class="mt-4 rounded-lg border border-clay bg-cream/80 p-3.5">
            <div class="flex items-center justify-between mb-2">
              <span class="text-[11px] tracking-[0.14em] uppercase text-warm-gray font-medium">{{ t('home.strengthTitle') }}</span>
              <span class="text-[11px] text-terracotta font-medium">{{ currentStrengthOption.label }}</span>
            </div>
            <div class="grid grid-cols-3 gap-1.5" role="radiogroup" :aria-label="t('home.strengthGroupAria')">
              <button
                v-for="opt in strengthOptions"
                :key="opt.value"
                type="button"
                role="radio"
                :aria-checked="strength === opt.value"
                @click="selectStrength(opt.value)"
                class="rounded-md border px-2 py-2 text-center transition-all duration-200 cursor-pointer"
                :class="
                  strength === opt.value
                    ? 'border-terracotta bg-terracotta/10 text-charcoal shadow-2xs'
                    : 'border-clay/80 bg-linen/50 text-warm-gray hover:border-stone hover:text-charcoal'
                "
              >
                <span class="block text-xs font-medium leading-tight">{{ opt.label }}</span>
                <span class="mt-0.5 block text-[10px] opacity-75 leading-tight">{{ opt.sublabel }}</span>
              </button>
            </div>
            <p class="mt-2.5 text-[11px] text-light-gray leading-relaxed">
              {{ activeStrengthSpecText }}
            </p>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>
