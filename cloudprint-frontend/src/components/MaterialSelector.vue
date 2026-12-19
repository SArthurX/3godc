<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { t } from '../composables/useI18n.js'

const props = defineProps({
  variant: {
    type: String,
    default: 'workspace', // 'hero' | 'workspace'
  },
  materials: {
    type: Array,
    default: () => [],
  },
  activeMaterial: {
    type: Object,
    default: null,
  },
  fleetStatus: {
    type: Object,
    default: () => ({ totalEnabled: 0, idleCount: 0, busyCount: 0, queuedOrders: 0 }),
  },
  baseDims: {
    type: Object,
    default: null, // { x, y, z } 上傳模型原始尺寸
  },
  scalePercent: {
    type: Number,
    default: 100,
  },
  hasAnyEnabledPrinter: {
    type: Boolean,
    default: true,
  },
  isConfigured: {
    type: Boolean,
    default: true,
  },
})

const emit = defineEmits(['select-material'])

const isOpen = ref(false)
const openUpward = ref(false)
const rootRef = ref(null)

const hasMultipleMaterials = computed(() => props.materials.length > 1)
const inlineSwatches = computed(() => props.materials.slice(0, 6))

function formatCleanMaterialLabel(mat) {
  const raw = String(mat?.label || '').trim()
  if (!raw) return t('common.standardMaterial')
  const fType = String(mat?.filamentType || '').trim()
  if (fType) {
    const escaped = fType.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
    const stripped = raw.replace(new RegExp(`^${escaped}\\s*[·\\-–—:/]\\s*`, 'i'), '').trim()
    if (stripped) return stripped
  }
  return raw
}

function formatVolume(bv) {
  if (!bv || !(bv.x > 0) || !(bv.y > 0) || !(bv.z > 0)) return ''
  return `${bv.x}×${bv.y}×${bv.z}mm`
}

function getMaterialFitInfo(mat) {
  const d = props.baseDims
  const bv = mat?.maxBuildVolume
  if (!d || !bv || !(bv.x > 0) || !(bv.y > 0) || !(bv.z > 0)) {
    return { fits: true, maxScale: null }
  }
  const factor = (Number(props.scalePercent) || 100) / 100
  const sx = d.x * factor
  const sy = d.y * factor
  const sz = d.z * factor
  const fits = sx <= bv.x + 1e-3 && sy <= bv.y + 1e-3 && sz <= bv.z + 1e-3
  if (fits) return { fits: true, maxScale: null }
  const ratios = [bv.x / d.x, bv.y / d.y, bv.z / d.z].filter(Number.isFinite)
  const maxScale = Math.max(10, Math.min(200, Math.floor(Math.min(...ratios) * 99)))
  return { fits: false, maxScale }
}

const fleetSummaryText = computed(() => {
  const total = Number(props.fleetStatus?.totalEnabled || 0)
  const idle = Number(props.fleetStatus?.idleCount || 0)
  const queued = Number(props.fleetStatus?.queuedOrders || 0)
  if (total <= 0) return ''
  if (idle > 0) return t('material.fleetIdle')
  if (queued === 1) return t('material.fleetBusyQueuedOne')
  if (queued > 1) return t('material.fleetBusyQueued', { count: queued })
  return t('material.fleetBusyNoQueue')
})

const activeVolumeText = computed(() => formatVolume(props.activeMaterial?.maxBuildVolume))

function togglePopover() {
  if (!hasMultipleMaterials.value) return
  if (!isOpen.value && rootRef.value && typeof window !== 'undefined') {
    const rect = rootRef.value.getBoundingClientRect()
    const spaceBelow = window.innerHeight - rect.bottom
    const spaceAbove = rect.top
    openUpward.value = spaceBelow < 320 && spaceAbove > spaceBelow
  }
  isOpen.value = !isOpen.value
}

function closePopover() {
  isOpen.value = false
}

function handleSelectMaterial(mat) {
  if (!mat?.key) return
  emit('select-material', mat.key)
  isOpen.value = false
}

function handleDocumentPointerDown(event) {
  if (!isOpen.value) return
  if (rootRef.value && !rootRef.value.contains(event.target)) {
    isOpen.value = false
  }
}

function handleDocumentKeyDown(event) {
  if (event.key === 'Escape' && isOpen.value) {
    isOpen.value = false
  }
}

onMounted(() => {
  document.addEventListener('pointerdown', handleDocumentPointerDown)
  document.addEventListener('keydown', handleDocumentKeyDown)
})

onUnmounted(() => {
  document.removeEventListener('pointerdown', handleDocumentPointerDown)
  document.removeEventListener('keydown', handleDocumentKeyDown)
})
</script>

<template>
  <div
    ref="rootRef"
    class="relative"
    :class="variant === 'hero' ? 'max-w-md mx-auto lg:mx-0 text-left' : 'w-full text-left'"
  >
    <!-- 全機台維護中提示橫幅 -->
    <div
      v-if="!hasAnyEnabledPrinter"
      class="mb-2.5 rounded-lg border border-amber-600/30 bg-amber-500/10 px-3.5 py-2 text-xs text-amber-900 flex items-center gap-2"
      role="status"
    >
      <span class="w-2 h-2 rounded-full bg-amber-600 shrink-0"></span>
      <span>{{ t('material.maintenanceNotice') }}</span>
    </div>

    <!-- 尚未啟用 3MF 設定檔提示 -->
    <div
      v-if="!isConfigured && materials.length === 0"
      class="inline-flex items-center px-3 py-1.5 rounded-lg bg-amber-500/10 border border-amber-500/30 text-[11px] text-amber-900"
    >
      {{ t('material.noProfileConfigured') }}
    </div>

    <!-- 緊湊兩列材質與顏色觸發列（隱藏機台廠牌型號，避免窄螢幕與英文模式截字） -->
    <div
      v-else-if="hasAnyEnabledPrinter"
      class="rounded-lg border border-clay bg-cream/85 px-3.5 py-2.5 space-y-2 shadow-2xs transition-colors"
      :class="hasMultipleMaterials ? 'hover:border-stone' : ''"
    >
      <!-- 第一列：目前材質名稱 + 類型徽章 + 展開鈕 -->
      <div class="flex items-center justify-between gap-2">
        <div
          class="min-w-0 flex-1 flex items-center gap-2"
          :class="hasMultipleMaterials ? 'cursor-pointer' : ''"
          @click="togglePopover"
        >
          <span
            class="w-3.5 h-3.5 rounded-full border border-charcoal/25 shrink-0"
            :style="{ backgroundColor: activeMaterial?.color || '#d4ccc2' }"
          ></span>
          <span class="text-xs font-medium text-charcoal truncate" :title="activeMaterial?.label || ''">
            {{ formatCleanMaterialLabel(activeMaterial) }}
          </span>
          <span
            v-if="activeMaterial?.filamentType"
            class="px-1.5 py-0.5 rounded bg-linen border border-clay/70 text-[10px] font-mono text-warm-gray shrink-0 leading-none"
          >
            {{ activeMaterial.filamentType }}
          </span>
        </div>

        <!-- 展開彈出小方格按鈕 -->
        <button
          v-if="hasMultipleMaterials"
          type="button"
          @click.stop="togglePopover"
          :aria-expanded="isOpen"
          aria-haspopup="true"
          class="inline-flex items-center gap-1 px-2.5 py-1 rounded-md border border-clay/90 bg-linen/80 hover:border-terracotta hover:text-terracotta text-[11px] font-medium text-charcoal transition-colors cursor-pointer whitespace-nowrap shrink-0"
        >
          <span>{{ t('material.triggerLabel') }}</span>
          <svg
            class="w-3 h-3 text-warm-gray transition-transform duration-200"
            :class="isOpen ? 'rotate-180 text-terracotta' : ''"
            fill="none"
            viewBox="0 0 24 24"
            stroke="currentColor"
            stroke-width="2"
          >
            <path stroke-linecap="round" stroke-linejoin="round" d="m19.5 8.25-7.5 7.5-7.5-7.5" />
          </svg>
        </button>
      </div>

      <!-- 第二列：閒置狀態與最大成型範圍 + 一鍵快速切換色票 -->
      <div class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5">
        <div class="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[10px] text-warm-gray leading-tight">
          <span v-if="fleetSummaryText" class="inline-flex items-center gap-1 whitespace-nowrap">
            <span
              class="w-1.5 h-1.5 rounded-full shrink-0"
              :class="fleetStatus.idleCount > 0 ? 'bg-sage' : 'bg-terracotta'"
            ></span>
            <span>{{ fleetSummaryText }}</span>
          </span>
          <span v-if="activeVolumeText" class="font-mono opacity-80 whitespace-nowrap">
            ≤ {{ activeVolumeText }}
          </span>
        </div>

        <!-- 一鍵快速切換色票圓點 -->
        <div
          v-if="hasMultipleMaterials"
          class="flex items-center gap-1.5 shrink-0"
          role="radiogroup"
          :aria-label="t('material.quickSwatchAria')"
        >
          <button
            v-for="mat in inlineSwatches"
            :key="'quick-mat-' + mat.key"
            type="button"
            role="radio"
            :aria-checked="activeMaterial?.key === mat.key"
            :title="
              getMaterialFitInfo(mat).fits
                ? `${formatCleanMaterialLabel(mat)}${mat.filamentType ? ` (${mat.filamentType})` : ''}`
                : t('material.swatchOversizeTitle', { label: formatCleanMaterialLabel(mat), maxScale: getMaterialFitInfo(mat).maxScale })
            "
            :aria-label="formatCleanMaterialLabel(mat)"
            @click.stop="handleSelectMaterial(mat)"
            class="w-5 h-5 rounded-full border border-charcoal/25 transition-transform hover:scale-110 cursor-pointer shrink-0"
            :class="[
              activeMaterial?.key === mat.key
                ? 'ring-2 ring-terracotta ring-offset-1 ring-offset-cream scale-105'
                : 'opacity-80 hover:opacity-100',
              !getMaterialFitInfo(mat).fits ? 'opacity-45' : '',
            ]"
            :style="{ backgroundColor: mat.color || '#d4ccc2' }"
          ></button>
        </div>
      </div>
    </div>

    <!-- 彈出小方格 Popover：空間不足時自動向上展開，避免遮住頁尾或被視窗裁切 -->
    <div
      v-if="isOpen && hasMultipleMaterials"
      class="absolute left-0 right-0 sm:right-auto sm:min-w-[330px] sm:max-w-[400px] max-w-[calc(100vw-2rem)] z-40 rounded-xl border border-clay bg-cream/98 backdrop-blur-md shadow-xl p-3 space-y-2.5 animate-fade-in"
      :class="openUpward ? 'bottom-full mb-2' : 'top-full mt-2'"
    >
      <div class="flex items-center justify-between gap-2 px-1 pb-1.5 border-b border-clay/50">
        <div class="min-w-0">
          <span class="text-[10px] tracking-[0.15em] uppercase text-warm-gray font-medium block">
            {{ t('material.popoverTitle') }}
          </span>
          <span v-if="fleetSummaryText" class="text-[10px] text-warm-gray/85">
            {{ fleetSummaryText }}
          </span>
        </div>
        <button
          type="button"
          @click="closePopover"
          class="text-xs text-warm-gray hover:text-charcoal px-1 leading-none cursor-pointer"
          :aria-label="t('material.closeMenuAria')"
        >
          &times;
        </button>
      </div>

      <div class="max-h-[min(17rem,calc(100dvh-10rem))] overflow-y-auto space-y-1 pr-0.5" role="radiogroup" :aria-label="t('material.listAria')">
        <button
          v-for="mat in materials"
          :key="'pop-mat-' + mat.key"
          type="button"
          role="radio"
          :aria-checked="activeMaterial?.key === mat.key"
          @click="handleSelectMaterial(mat)"
          class="w-full rounded-lg border px-2.5 py-2 text-left transition-colors flex items-center justify-between gap-2.5 cursor-pointer"
          :class="
            activeMaterial?.key === mat.key
              ? 'border-terracotta bg-terracotta/10 text-charcoal'
              : 'border-transparent hover:border-clay hover:bg-linen/70 text-charcoal'
          "
        >
          <div class="min-w-0 flex-1 flex items-center gap-2.5">
            <span
              class="w-4 h-4 rounded-full border border-charcoal/25 shrink-0"
              :style="{ backgroundColor: mat.color || '#d4ccc2' }"
            ></span>
            <div class="min-w-0 flex-1">
              <div class="flex items-center gap-1.5 min-w-0">
                <span class="text-xs font-medium truncate">{{ formatCleanMaterialLabel(mat) }}</span>
                <span
                  v-if="mat.filamentType"
                  class="text-[9px] font-mono px-1 rounded bg-linen border border-clay/60 text-warm-gray shrink-0"
                >
                  {{ mat.filamentType }}
                </span>
              </div>
              <div class="mt-0.5 flex flex-wrap items-center gap-x-2 text-[10px] text-warm-gray">
                <span v-if="formatVolume(mat.maxBuildVolume)" class="font-mono">
                  {{ t('material.maxVolume', { volume: formatVolume(mat.maxBuildVolume) }) }}
                </span>
                <span v-if="!getMaterialFitInfo(mat).fits" class="text-rose font-medium">
                  {{ t('material.needScale', { maxScale: getMaterialFitInfo(mat).maxScale }) }}
                </span>
                <span v-else-if="mat.idleCount > 0" class="text-sage">
                  {{ t('material.readyNow') }}
                </span>
              </div>
            </div>
          </div>

          <span
            v-if="activeMaterial?.key === mat.key"
            class="w-4 h-4 rounded-full bg-terracotta text-cream flex items-center justify-center shrink-0 text-[10px]"
          >
            ✓
          </span>
        </button>
      </div>
    </div>
  </div>
</template>
