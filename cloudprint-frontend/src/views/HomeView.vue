<script setup>
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import StlDropzone from '../components/StlDropzone.vue'
import PrintablesImport from '../components/PrintablesImport.vue'
import StlPreview from '../components/StlPreview.vue'
import GcodePreview from '../components/GcodePreview.vue'
import PriceCard from '../components/PriceCard.vue'
import { useSliceEstimate } from '../composables/useSliceEstimate.js'
import {
  availablePrinters,
  formatPublicMaterialLabel,
  formatSlotDisplayLabel,
  loadSiteConfig,
  siteMeta,
  slicerConfig,
} from '../composables/useSiteConfig.js'
import { useOnceHint } from '../composables/useOnceHint.js'
import { useOnboardingGuide } from '../composables/useOnboardingGuide.js'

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
  { key: 'gcode', label: '切片預覽', disabled: !gcodeReady.value, hint: gcodeState.value === 'pending' ? '切片中…' : '' },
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
    name: '演算法最佳',
    shortLabel: '演算法最佳',
    hint: 'OrcaSlicer 計算最少支撐與懸垂角度',
  },
]
const orientationIndex = ref(0)
const orientation = computed(() => ORIENTATION_OPTIONS[orientationIndex.value]?.value || 'original')
const currentOrientationOption = computed(() => ORIENTATION_OPTIONS[orientationIndex.value] || ORIENTATION_OPTIONS[0])

// 強度預設檔（綁定安全驗證過的外牆層數與填充密度）
const STRENGTH_OPTIONS = [
  {
    value: 'standard',
    label: '日常擺飾',
    sublabel: '預設輕量',
    walls: 2,
    infill: null, // 沿用啟用 3MF 設定檔預設
    hint: '適合花瓶、公仔、桌面小物，輕量最省耗材',
  },
  {
    value: 'durable',
    label: '加強耐用',
    sublabel: '支架／掛鉤',
    walls: 3,
    infill: '25%',
    hint: '結構更紮實，適合手機架、收納盒與日常實用件',
  },
  {
    value: 'strong',
    label: '高強度',
    sublabel: '機構／承壓',
    walls: 4,
    infill: '40%',
    hint: '加厚外牆與高密度填充，抗折抗壓更耐用',
  },
]
const strength = ref('standard')
const currentStrengthOption = computed(
  () => STRENGTH_OPTIONS.find((opt) => opt.value === strength.value) || STRENGTH_OPTIONS[0]
)
// ── 多機台與線材選擇（同步後端 /api/v1/site-config） ──
const selectedPrinterId = ref('')
const selectedFilamentSlot = ref(null)

watch(
  () =>
    availablePrinters
      .map((p) => `${p.id}:${p.isDefault ? '1' : '0'}:${p.enabled !== false ? '1' : '0'}`)
      .join('|'),
  () => {
    if (availablePrinters.length === 0) {
      selectedPrinterId.value = ''
      return
    }
    const current = availablePrinters.find((p) => p.id === selectedPrinterId.value)
    if (!current || current.enabled === false) {
      const def =
        availablePrinters.find((p) => p.enabled !== false && p.isDefault) ||
        availablePrinters.find((p) => p.enabled !== false) ||
        null
      selectedPrinterId.value = def?.id || ''
    }
  },
  { immediate: true }
)

const hasMultiplePrinters = computed(() => availablePrinters.length > 1)
const hasAnyEnabledPrinter = computed(() =>
  availablePrinters.length === 0
    ? slicerConfig.configured
    : availablePrinters.some((p) => p.enabled !== false)
)
const isPrinterConfigured = computed(() => availablePrinters.length > 0 || slicerConfig.configured)

const activePrinterSpec = computed(() => {
  if (availablePrinters.length > 0) {
    const enabledMatch =
      availablePrinters.find((p) => p.id === selectedPrinterId.value && p.enabled !== false) ||
      availablePrinters.find((p) => p.enabled !== false && p.isDefault) ||
      availablePrinters.find((p) => p.enabled !== false)
    if (enabledMatch) return enabledMatch
    return {
      id: '',
      name: '',
      driver: '',
      enabled: false,
      isDefault: false,
      profileId: '',
      configHash: '',
      materialLabel: '',
      filamentType: '',
      filamentName: '',
      filamentColor: '',
      filamentSlots: [],
      layerHeight: slicerConfig.layerHeight,
      infillDensity: slicerConfig.infillDensity || '',
      nozzleDiameter: slicerConfig.nozzleDiameter,
      nozzleTarget: slicerConfig.nozzleTarget,
      bedTarget: slicerConfig.bedTarget,
      buildVolume: slicerConfig.buildVolume || null,
    }
  }
  return {
    id: '',
    name: slicerConfig.machineName || '',
    driver: '',
    isDefault: true,
    profileId: slicerConfig.activeProfileId || '',
    configHash: slicerConfig.configHash || '',
    materialLabel: '',
    filamentType: slicerConfig.filamentType || '',
    filamentName: slicerConfig.filamentName || '',
    filamentColor: slicerConfig.filamentColor || '',
    filamentSlots: [],
    layerHeight: slicerConfig.layerHeight,
    infillDensity: slicerConfig.infillDensity || '',
    nozzleDiameter: slicerConfig.nozzleDiameter,
    nozzleTarget: slicerConfig.nozzleTarget,
    bedTarget: slicerConfig.bedTarget,
    buildVolume: slicerConfig.buildVolume || null,
  }
})

const activePrinterSlots = computed(() => {
  const slots = activePrinterSpec.value?.filamentSlots
  return Array.isArray(slots) ? slots : []
})

const hasMultipleFilamentSlots = computed(() => activePrinterSlots.value.length > 1)

watch(
  () => `${activePrinterSpec.value?.id || ''}|${activePrinterSlots.value.map((s) => s.slot).join(',')}`,
  () => {
    const slots = activePrinterSlots.value
    if (slots.length <= 1) {
      selectedFilamentSlot.value = null
      return
    }
    if (
      selectedFilamentSlot.value === null ||
      !slots.some((s) => s.slot === selectedFilamentSlot.value)
    ) {
      selectedFilamentSlot.value = slots[0].slot
    }
  },
  { immediate: true }
)

const activeSlotSpec = computed(() => {
  if (!hasMultipleFilamentSlots.value) return null
  return (
    activePrinterSlots.value.find((s) => s.slot === selectedFilamentSlot.value) ||
    activePrinterSlots.value[0] ||
    null
  )
})

function getPrinterMaterialLabel(printer) {
  if (!printer) {
    return formatPublicMaterialLabel({
      materialDisplayName: slicerConfig.materialDisplayName,
      filamentType: slicerConfig.filamentType,
      filamentName: slicerConfig.filamentName,
    })
  }
  if (Array.isArray(printer.filamentSlots) && printer.filamentSlots.length > 1) {
    return printer.materialLabel || `${printer.filamentSlots.length} 種材質／顏色可選`
  }
  const useGlobalFallback =
    availablePrinters.length <= 1 ||
    printer.isDefault ||
    (printer.profileId && printer.profileId === slicerConfig.activeProfileId)
  return formatPublicMaterialLabel({
    materialLabel: printer.materialLabel,
    materialDisplayName: useGlobalFallback ? slicerConfig.materialDisplayName : '',
    filamentType: printer.filamentType,
    filamentName: printer.filamentName,
  })
}

const activeMaterialLabel = computed(() => {
  if (activeSlotSpec.value) {
    return formatSlotDisplayLabel(activeSlotSpec.value)
  }
  return getPrinterMaterialLabel(availablePrinters.length > 0 ? activePrinterSpec.value : null)
})
const activeFilamentColor = computed(
  () =>
    activeSlotSpec.value?.filamentColor ||
    activePrinterSpec.value?.filamentColor ||
    slicerConfig.filamentColor ||
    ''
)
const activeLayerHeight = computed(
  () => activePrinterSpec.value?.layerHeight ?? slicerConfig.layerHeight
)
const activeInfillDensity = computed(
  () => activePrinterSpec.value?.infillDensity || slicerConfig.infillDensity || ''
)
const activeSliceOptions = computed(() => ({
  printerId: activePrinterSpec.value?.id || '',
  profileId: activePrinterSpec.value?.profileId || '',
  filamentSlot: activeSlotSpec.value ? activeSlotSpec.value.slot : null,
}))

// 成型範圍 (mm)，優先採用當前選定機台之成型尺寸，未設定時降級全域 3MF 設定檔
const buildVolume = computed(() => activePrinterSpec.value?.buildVolume || slicerConfig.buildVolume || null)

const activePrinterMeta = computed(() => ({
  printerId: activePrinterSpec.value?.id || '',
  profileId: activePrinterSpec.value?.profileId || '',
  filamentSlot: activeSlotSpec.value ? activeSlotSpec.value.slot : null,
  filamentSlotLabel: activeSlotSpec.value ? activeSlotSpec.value.label : '',
  printerName: activePrinterSpec.value?.name || '',
  materialLabel: activeMaterialLabel.value,
  filamentColor: activeFilamentColor.value,
  buildVolume: buildVolume.value,
  layerHeight: activeLayerHeight.value,
  infillDensity: activeInfillDensity.value,
}))

const activeStrengthSpecText = computed(() => {
  const opt = currentStrengthOption.value
  const infillText = opt.infill || activeInfillDensity.value || '10%'
  const layerText = activeLayerHeight.value ? `${activeLayerHeight.value}mm 層高 · ` : ''
  return `${layerText}${opt.walls} 層外牆 · ${infillText} 填充 · 自動樹狀支撐`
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

function selectPrinter(printerId) {
  if (!printerId || selectedPrinterId.value === printerId) return
  const target = availablePrinters.find((p) => p.id === printerId)
  if (!target || target.enabled === false) return
  selectedPrinterId.value = printerId
  const nextSlots = Array.isArray(target?.filamentSlots) ? target.filamentSlots : []
  selectedFilamentSlot.value = nextSlots.length > 1 ? nextSlots[0].slot : null
  if (expandedFiles.value.length === 0) return
  if (scaledOversize.value) {
    clearTimeout(sliceTimer)
    resetPreview()
    reset()
    return
  }
  triggerSliceEstimate()
}

function selectFilamentSlot(slot) {
  if (selectedFilamentSlot.value === slot) return
  selectedFilamentSlot.value = slot
  if (expandedFiles.value.length === 0 || scaledOversize.value) return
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
  addError.value = ''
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
          <p class="text-xs tracking-[0.2em] uppercase text-warm-gray mb-4">3D Printing Service</p>
          <h1 class="font-heading text-3xl sm:text-4xl md:text-5xl text-charcoal font-medium leading-tight mb-4">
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
          <!-- 多機台與材質選擇列（多台啟用機台時顯示） -->
          <div v-if="hasMultiplePrinters" class="mt-5 max-w-md mx-auto lg:mx-0 text-left">
            <div class="flex items-center justify-between mb-2">
              <span class="text-[11px] tracking-[0.14em] uppercase text-warm-gray font-medium">
                機台與材質選擇
              </span>
              <span v-if="activeMaterialLabel" class="text-[11px] text-terracotta font-medium">
                {{ activeMaterialLabel }}
              </span>
            </div>
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-2" role="radiogroup" aria-label="機台與材質選擇">
              <button
                v-for="printer in availablePrinters"
                :key="printer.id"
                type="button"
                role="radio"
                :disabled="printer.enabled === false"
                :aria-checked="printer.enabled !== false && activePrinterSpec?.id === printer.id"
                @click="selectPrinter(printer.id)"
                class="rounded-lg border px-3 py-2.5 text-left transition-all duration-200"
                :class="
                  printer.enabled === false
                    ? 'opacity-50 grayscale cursor-not-allowed bg-clay/20 border-clay/60 text-warm-gray'
                    : activePrinterSpec?.id === printer.id
                      ? 'border-terracotta bg-terracotta/10 text-charcoal shadow-2xs cursor-pointer'
                      : 'border-clay/80 bg-linen/75 text-warm-gray hover:border-stone hover:text-charcoal cursor-pointer'
                "
              >
                <div class="flex items-center justify-between gap-2">
                  <span class="text-xs font-medium text-charcoal truncate">{{ printer.name }}</span>
                  <span
                    v-if="printer.enabled === false"
                    class="inline-flex items-center px-1.5 py-0.5 rounded-full text-[10px] font-medium bg-amber-500/15 border border-amber-600/30 text-amber-900 shrink-0"
                  >
                    維護中 · 暫停接單
                  </span>
                  <span
                    v-else-if="activePrinterSpec?.id === printer.id"
                    class="w-1.5 h-1.5 rounded-full bg-terracotta shrink-0"
                  ></span>
                </div>
                <div class="mt-1 flex items-center gap-1.5 text-[11px] text-charcoal/90">
                  <template v-if="printer.filamentSlots && printer.filamentSlots.length > 1">
                    <span class="inline-flex items-center -space-x-1 shrink-0">
                      <span
                        v-for="s in printer.filamentSlots.slice(0, 4)"
                        :key="printer.id + '-dot-' + s.slot"
                        class="w-2.5 h-2.5 rounded-full border border-cream ring-1 ring-charcoal/15"
                        :style="{ backgroundColor: s.filamentColor || '#d4ccc2' }"
                      ></span>
                    </span>
                  </template>
                  <span
                    v-else-if="printer.filamentColor"
                    class="w-2.5 h-2.5 rounded-full border border-charcoal/20 shrink-0"
                    :style="{ backgroundColor: printer.filamentColor }"
                  ></span>
                  <span class="truncate">{{ getPrinterMaterialLabel(printer) || '標準線材' }}</span>
                </div>
                <div
                  v-if="printer.buildVolume"
                  class="mt-1 text-[10px] font-mono text-warm-gray"
                >
                  {{ printer.buildVolume.x }}×{{ printer.buildVolume.y }}×{{ printer.buildVolume.z }}mm
                </div>
              </button>
            </div>

            <!-- 多槽線材／顏色快速挑選（當選定機台綁定多槽 .3mf 時顯示） -->
            <div v-if="hasMultipleFilamentSlots" class="mt-3">
              <p class="text-[10px] tracking-[0.14em] uppercase text-warm-gray mb-1.5">線材與顏色</p>
              <div class="flex flex-wrap gap-1.5" role="radiogroup" aria-label="線材與顏色選擇">
                <button
                  v-for="slotItem in activePrinterSlots"
                  :key="'hero-slot-' + slotItem.slot"
                  type="button"
                  role="radio"
                  :aria-checked="selectedFilamentSlot === slotItem.slot"
                  @click="selectFilamentSlot(slotItem.slot)"
                  class="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-full border text-[11px] transition-all cursor-pointer"
                  :class="
                    selectedFilamentSlot === slotItem.slot
                      ? 'border-terracotta bg-terracotta/12 text-charcoal font-medium shadow-2xs'
                      : 'border-clay/80 bg-linen/75 text-warm-gray hover:border-stone hover:text-charcoal'
                  "
                >
                  <span
                    class="w-2.5 h-2.5 rounded-full border border-charcoal/20 shrink-0"
                    :style="{ backgroundColor: slotItem.filamentColor || '#d4ccc2' }"
                  ></span>
                  <span>{{ formatSlotDisplayLabel(slotItem) }}</span>
                </button>
              </div>
            </div>
          </div>

          <!-- 單機台線材與尺寸標籤（若為多槽 3MF 亦提供顏色／材質挑選） -->
          <div
            v-else
            class="mt-4 space-y-2.5"
          >
            <div class="inline-flex flex-wrap items-center justify-center lg:justify-start gap-2 text-[11px] text-warm-gray">
              <span
                v-if="isPrinterConfigured && activeMaterialLabel"
                class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-linen border border-clay/70"
              >
                <span
                  v-if="activeFilamentColor"
                  class="w-2.5 h-2.5 rounded-full border border-charcoal/20"
                  :style="{ backgroundColor: activeFilamentColor }"
                ></span>
                目前線材：{{ activeMaterialLabel }}
              </span>
              <span
                v-if="isPrinterConfigured && buildVolume"
                class="px-2.5 py-1 rounded-full bg-linen border border-clay/70 font-mono"
              >
                {{ buildVolume.x }}×{{ buildVolume.y }}×{{ buildVolume.z }}mm
              </span>
              <span
                v-if="!isPrinterConfigured"
                class="px-2.5 py-1 rounded-full bg-amber-500/10 border border-amber-500/30 text-amber-900"
              >
                尚未啟用 3MF 設定檔（請由管理後台上傳並啟用）
              </span>
            </div>
            <div
              v-if="hasMultipleFilamentSlots"
              class="flex flex-wrap items-center justify-center lg:justify-start gap-1.5"
              role="radiogroup"
              aria-label="線材與顏色選擇"
            >
              <button
                v-for="slotItem in activePrinterSlots"
                :key="'single-hero-slot-' + slotItem.slot"
                type="button"
                role="radio"
                :aria-checked="selectedFilamentSlot === slotItem.slot"
                @click="selectFilamentSlot(slotItem.slot)"
                class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border text-[11px] transition-all cursor-pointer"
                :class="
                  selectedFilamentSlot === slotItem.slot
                    ? 'border-terracotta bg-terracotta/12 text-charcoal font-medium'
                    : 'border-clay/80 bg-linen/75 text-warm-gray hover:border-stone hover:text-charcoal'
                "
              >
                <span
                  class="w-2.5 h-2.5 rounded-full border border-charcoal/20 shrink-0"
                  :style="{ backgroundColor: slotItem.filamentColor || '#d4ccc2' }"
                ></span>
                <span>{{ formatSlotDisplayLabel(slotItem) }}</span>
              </button>
            </div>
          </div>

          <!-- 全機台維護中提示橫幅 -->
          <div
            v-if="!hasAnyEnabledPrinter && availablePrinters.length > 0"
            class="mt-4 max-w-md mx-auto lg:mx-0 rounded-lg border border-amber-600/30 bg-amber-500/10 px-3.5 py-2.5 text-xs text-amber-900 flex items-center gap-2 text-left"
            role="status"
          >
            <span class="w-2 h-2 rounded-full bg-amber-600 shrink-0"></span>
            <span>所有機台目前暫停接單維護中，請稍後再試</span>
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
        <div class="lg:col-span-5 lg:self-start lg:pt-8 lg:border-t lg:border-clay/60 grid grid-cols-3 gap-3 sm:gap-8 max-w-md mx-auto lg:mx-0 w-full stagger-children">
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
    <section v-else class="max-w-6xl mx-auto px-4 sm:px-6 py-6 sm:py-10">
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
              :build-volume="buildVolume"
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
                <span class="tracking-wider">左鍵 360° 旋轉檢視</span>
              </div>

              <div class="relative flex items-center bg-cream/92 backdrop-blur-xs border border-clay rounded-md p-0.5 shadow-xs">
                <button
                  type="button"
                  @click="toggleOrientationMenu"
                  :aria-expanded="orientationMenuOpen"
                  class="inline-flex items-center gap-1.5 text-[11px] text-charcoal hover:text-terracotta hover:bg-linen/70 px-2.5 py-1 rounded transition-colors cursor-pointer"
                  title="切換模型擺放方向策略"
                >
                  <svg class="w-3.5 h-3.5 text-terracotta shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8">
                    <path stroke-linecap="round" stroke-linejoin="round" d="m21 7.5-9-5.25L3 7.5m18 0-9 5.25m9-5.25v9l-9 5.25M3 7.5l9 5.25M3 7.5v9l9 5.25m0-9v9" />
                  </svg>
                  <span class="font-medium">擺放：{{ currentOrientationOption.shortLabel }}</span>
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
                  title="重置視角"
                  aria-label="重置視角"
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
                    模型擺放 ORIENTATION
                  </div>
                  <button
                    v-for="(opt, idx) in ORIENTATION_OPTIONS"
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
                      擺放不佳嗎？嘗試其他擺放方式
                    </p>
                    <button
                      type="button"
                      @click="dismissOrientationTip"
                      class="text-cream/60 hover:text-cream text-xs leading-none cursor-pointer px-1"
                      aria-label="關閉提示"
                    >
                      &times;
                    </button>
                  </div>
                  <p class="relative mt-1 text-[11px] text-cream/80 leading-relaxed">
                    點選上方「擺放」選單，可切換面積最大貼床或演算法最佳方向以減少支撐。
                  </p>
                  <div class="relative mt-2.5 flex items-center justify-end gap-2">
                    <button
                      type="button"
                      @click="dismissOrientationTip"
                      class="text-[11px] text-cream/70 hover:text-cream px-2 py-0.5 cursor-pointer"
                    >
                      知道了
                    </button>
                    <button
                      type="button"
                      @click="openOrientationFromTip"
                      class="text-[11px] bg-terracotta hover:bg-copper text-cream font-medium px-2.5 py-1 rounded transition-colors cursor-pointer"
                    >
                      切換擺放 ▾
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
                  模型縮放 SCALE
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
                aria-label="模型縮放比例"
              />
              <div class="mt-1 flex items-center justify-between text-[11px]">
                <span :class="scaledOversize ? 'text-rose font-medium' : 'text-light-gray'">
                  {{ scaledOversize ? '超出範圍請縮小' : `最大 ${fitScale}%` }}
                </span>
                <div class="flex gap-2 text-warm-gray">
                  <button
                    type="button"
                    class="underline underline-offset-2 hover:text-charcoal cursor-pointer"
                    @click="scalePercent = 100; onScaleInput()"
                  >
                    原始
                  </button>
                  <button
                    type="button"
                    class="underline underline-offset-2 hover:text-charcoal cursor-pointer"
                    @click="applyFitScale"
                  >
                    最大可印
                  </button>
                </div>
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

          <!-- 全機台維護中提示橫幅 -->
          <div
            v-if="!hasAnyEnabledPrinter && availablePrinters.length > 0"
            class="mb-4 rounded-lg border border-amber-600/30 bg-amber-500/10 px-3.5 py-2.5 text-xs text-amber-900 flex items-center gap-2"
            role="status"
          >
            <span class="w-2 h-2 rounded-full bg-amber-600 shrink-0"></span>
            <span>所有機台目前暫停接單維護中，請稍後再試</span>
          </div>

          <!-- 機台與材質選擇（多機台時可即時切換重切；單機台顯示目前線材） -->
          <div v-if="hasMultiplePrinters" class="mb-4 rounded-lg border border-clay bg-cream/80 p-3.5">
            <div class="flex items-center justify-between gap-2 mb-2">
              <span class="text-[11px] tracking-[0.14em] uppercase text-warm-gray font-medium">
                機台與材質
              </span>
              <span v-if="activeMaterialLabel" class="inline-flex items-center gap-1.5 text-[11px] text-terracotta font-medium truncate">
                <span
                  v-if="activeFilamentColor"
                  class="w-2 h-2 rounded-full border border-charcoal/20 shrink-0"
                  :style="{ backgroundColor: activeFilamentColor }"
                ></span>
                <span class="truncate">{{ activeMaterialLabel }}</span>
              </span>
            </div>
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-1.5" role="radiogroup" aria-label="列印機台選擇">
              <button
                v-for="printer in availablePrinters"
                :key="printer.id"
                type="button"
                role="radio"
                :disabled="printer.enabled === false"
                :aria-checked="printer.enabled !== false && activePrinterSpec?.id === printer.id"
                @click="selectPrinter(printer.id)"
                class="rounded-md border px-2.5 py-2 text-left transition-all duration-200"
                :class="
                  printer.enabled === false
                    ? 'opacity-50 grayscale cursor-not-allowed bg-clay/20 border-clay/60 text-warm-gray'
                    : activePrinterSpec?.id === printer.id
                      ? 'border-terracotta bg-terracotta/10 text-charcoal shadow-2xs cursor-pointer'
                      : 'border-clay/80 bg-linen/50 text-warm-gray hover:border-stone hover:text-charcoal cursor-pointer'
                "
              >
                <span class="flex items-center justify-between gap-1.5">
                  <span class="text-xs font-medium leading-tight text-charcoal truncate">{{ printer.name }}</span>
                  <span
                    v-if="printer.enabled === false"
                    class="inline-flex items-center px-1.5 py-0.5 rounded-full text-[9px] font-medium bg-amber-500/15 border border-amber-600/30 text-amber-900 shrink-0"
                  >
                    維護中 · 暫停接單
                  </span>
                </span>
                <span class="mt-1 flex items-center gap-1.5 text-[11px] leading-tight text-charcoal/85">
                  <template v-if="printer.filamentSlots && printer.filamentSlots.length > 1">
                    <span class="inline-flex items-center -space-x-1 shrink-0">
                      <span
                        v-for="s in printer.filamentSlots.slice(0, 4)"
                        :key="printer.id + '-wsdot-' + s.slot"
                        class="w-2 h-2 rounded-full border border-cream ring-1 ring-charcoal/15"
                        :style="{ backgroundColor: s.filamentColor || '#d4ccc2' }"
                      ></span>
                    </span>
                  </template>
                  <span
                    v-else-if="printer.filamentColor"
                    class="w-2 h-2 rounded-full border border-charcoal/20 shrink-0"
                    :style="{ backgroundColor: printer.filamentColor }"
                  ></span>
                  <span class="truncate">{{ getPrinterMaterialLabel(printer) || '標準線材' }}</span>
                </span>
                <span v-if="printer.buildVolume" class="mt-0.5 block text-[10px] font-mono opacity-75">
                  {{ printer.buildVolume.x }}×{{ printer.buildVolume.y }}×{{ printer.buildVolume.z }}mm
                </span>
              </button>
            </div>

            <!-- 多槽線材與顏色切換（切換即重切對應溫度與密度） -->
            <div v-if="hasMultipleFilamentSlots" class="mt-3 pt-2.5 border-t border-clay/60">
              <p class="text-[10px] tracking-[0.14em] uppercase text-warm-gray mb-1.5">選擇線材與顏色</p>
              <div class="grid grid-cols-2 gap-1.5" role="radiogroup" aria-label="線材與顏色選擇">
                <button
                  v-for="slotItem in activePrinterSlots"
                  :key="'ws-slot-' + slotItem.slot"
                  type="button"
                  role="radio"
                  :aria-checked="selectedFilamentSlot === slotItem.slot"
                  @click="selectFilamentSlot(slotItem.slot)"
                  class="flex items-center gap-1.5 px-2.5 py-1.5 rounded-md border text-left text-[11px] transition-all cursor-pointer"
                  :class="
                    selectedFilamentSlot === slotItem.slot
                      ? 'border-terracotta bg-terracotta/12 text-charcoal font-medium shadow-2xs'
                      : 'border-clay/80 bg-linen/50 text-warm-gray hover:border-stone hover:text-charcoal'
                  "
                >
                  <span
                    class="w-2.5 h-2.5 rounded-full border border-charcoal/20 shrink-0"
                    :style="{ backgroundColor: slotItem.filamentColor || '#d4ccc2' }"
                  ></span>
                  <span class="truncate flex-1">{{ formatSlotDisplayLabel(slotItem) }}</span>
                  <span v-if="slotItem.filamentType" class="text-[9px] font-mono opacity-70 shrink-0">{{ slotItem.filamentType }}</span>
                </button>
              </div>
            </div>
          </div>

          <div
            v-else-if="isPrinterConfigured && (activeMaterialLabel || hasMultipleFilamentSlots)"
            class="mb-4 rounded-lg border border-clay/80 bg-linen/70 px-3.5 py-2.5 space-y-2 text-xs"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <span class="inline-flex items-center gap-1.5 text-charcoal font-medium">
                <span
                  v-if="activeFilamentColor"
                  class="w-2.5 h-2.5 rounded-full border border-charcoal/20 shrink-0"
                  :style="{ backgroundColor: activeFilamentColor }"
                ></span>
                目前線材：{{ activeMaterialLabel }}
              </span>
              <span v-if="buildVolume" class="text-[11px] font-mono text-warm-gray">
                {{ buildVolume.x }}×{{ buildVolume.y }}×{{ buildVolume.z }}mm
              </span>
            </div>
            <div
              v-if="hasMultipleFilamentSlots"
              class="grid grid-cols-2 gap-1.5 pt-1.5 border-t border-clay/50"
              role="radiogroup"
              aria-label="線材與顏色選擇"
            >
              <button
                v-for="slotItem in activePrinterSlots"
                :key="'ws-single-slot-' + slotItem.slot"
                type="button"
                role="radio"
                :aria-checked="selectedFilamentSlot === slotItem.slot"
                @click="selectFilamentSlot(slotItem.slot)"
                class="flex items-center gap-1.5 px-2 py-1.5 rounded-md border text-left text-[11px] transition-all cursor-pointer"
                :class="
                  selectedFilamentSlot === slotItem.slot
                    ? 'border-terracotta bg-terracotta/12 text-charcoal font-medium'
                    : 'border-clay/80 bg-cream/70 text-warm-gray hover:border-stone hover:text-charcoal'
                "
              >
                <span
                  class="w-2.5 h-2.5 rounded-full border border-charcoal/20 shrink-0"
                  :style="{ backgroundColor: slotItem.filamentColor || '#d4ccc2' }"
                ></span>
                <span class="truncate flex-1">{{ formatSlotDisplayLabel(slotItem) }}</span>
              </button>
            </div>
          </div>

          <!-- 列印強度 3 檔選擇（日常擺飾 / 加強耐用 / 高強度） -->
          <div class="mb-4 rounded-lg border border-clay bg-cream/80 p-3.5">
            <div class="flex items-center justify-between mb-2">
              <span class="text-[11px] tracking-[0.14em] uppercase text-warm-gray font-medium">列印強度</span>
              <span class="text-[11px] text-terracotta font-medium">{{ currentStrengthOption.label }}</span>
            </div>
            <div class="grid grid-cols-3 gap-1.5" role="radiogroup" aria-label="列印強度選擇">
              <button
                v-for="opt in STRENGTH_OPTIONS"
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

          <!-- Error -->
          <div v-if="error" class="bg-rose/5 border border-rose/20 rounded-lg p-5 mb-4">
            <p class="text-rose text-sm">{{ error }}</p>
            <button
              v-if="!scaledOversize"
              type="button"
              @click="estimate(expandedFiles, scalePercent, orientation, strength, activeSliceOptions)"
              class="mt-3 text-xs text-warm-gray hover:text-charcoal underline underline-offset-4 transition-colors cursor-pointer"
            >
              重新嘗試
            </button>
          </div>
          <div v-else-if="scaledOversize" class="bg-rose/5 border border-rose/20 rounded-lg p-5 mb-4">
            <p class="text-rose text-sm">目前縮放比例會超出成型範圍，請拉動左側拉桿縮小後再報價。</p>
          </div>

          <PriceCard :result="result" :loading="loading" :printer-meta="activePrinterMeta" />
        </div>
      </div>
    </section>
  </div>
</template>
