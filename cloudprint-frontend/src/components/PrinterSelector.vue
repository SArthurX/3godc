<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'

const props = defineProps({
  variant: {
    type: String,
    default: 'workspace', // 'hero' | 'workspace'
  },
  printers: {
    type: Array,
    default: () => [],
  },
  activePrinter: {
    type: Object,
    default: () => ({}),
  },
  activeSlots: {
    type: Array,
    default: () => [],
  },
  selectedSlot: {
    type: Number,
    default: null,
  },
  activeMaterialLabel: {
    type: String,
    default: '',
  },
  activeFilamentColor: {
    type: String,
    default: '',
  },
  buildVolume: {
    type: Object,
    default: null,
  },
  hasAnyEnabledPrinter: {
    type: Boolean,
    default: true,
  },
  isConfigured: {
    type: Boolean,
    default: true,
  },
  getPrinterMaterialLabel: {
    type: Function,
    required: true,
  },
  formatSlotLabel: {
    type: Function,
    required: true,
  },
})

const emit = defineEmits(['select-printer', 'select-slot'])

const isOpen = ref(false)
const rootRef = ref(null)

const hasMultiplePrinters = computed(() => props.printers.length > 1)
const hasMultipleSlots = computed(() => props.activeSlots.length > 1)
const canTogglePopover = computed(() => hasMultiplePrinters.value || hasMultipleSlots.value)

const buildVolumeText = computed(() => {
  const v = props.buildVolume
  if (!v || !(v.x > 0) || !(v.y > 0) || !(v.z > 0)) return ''
  return `${v.x}×${v.y}×${v.z}mm`
})

function togglePopover() {
  if (!canTogglePopover.value) return
  isOpen.value = !isOpen.value
}

function closePopover() {
  isOpen.value = false
}

function handleSelectPrinter(printer) {
  if (!printer || printer.enabled === false) return
  emit('select-printer', printer.id)
  const slots = Array.isArray(printer.filamentSlots) ? printer.filamentSlots : []
  if (slots.length <= 1) {
    isOpen.value = false
  }
}

function handleSelectSlot(slot) {
  emit('select-slot', slot)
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
      v-if="!hasAnyEnabledPrinter && printers.length > 0"
      class="mb-2.5 rounded-lg border border-amber-600/30 bg-amber-500/10 px-3.5 py-2 text-xs text-amber-900 flex items-center gap-2"
      role="status"
    >
      <span class="w-2 h-2 rounded-full bg-amber-600 shrink-0"></span>
      <span>所有機台目前暫停接單維護中，請稍後再試</span>
    </div>

    <!-- 尚未啟用 3MF 設定檔提示 -->
    <div
      v-if="!isConfigured"
      class="inline-flex items-center px-3 py-1.5 rounded-lg bg-amber-500/10 border border-amber-500/30 text-[11px] text-amber-900"
    >
      尚未啟用 3MF 設定檔（請由管理後台上傳並啟用）
    </div>

    <!-- 緊湊單列觸發器：左側顯示目前機台／線材／尺寸，右側提供單點擊顏色圓點與「切換」彈出小方格 -->
    <div
      v-else
      class="rounded-lg border border-clay bg-cream/85 px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2.5 shadow-2xs transition-colors"
      :class="canTogglePopover ? 'hover:border-stone' : ''"
    >
      <div
        class="min-w-0 flex-1 flex items-center gap-2.5"
        :class="canTogglePopover ? 'cursor-pointer' : ''"
        @click="togglePopover"
      >
        <span
          class="w-3 h-3 rounded-full border border-charcoal/25 shrink-0"
          :style="{ backgroundColor: activeFilamentColor || '#d4ccc2' }"
        ></span>
        <div class="min-w-0 flex-1">
          <div class="flex items-center gap-1.5 min-w-0 text-xs">
            <span v-if="hasMultiplePrinters && activePrinter?.name" class="font-medium text-charcoal truncate">
              {{ activePrinter.name }}
            </span>
            <span v-if="hasMultiplePrinters && activePrinter?.name && activeMaterialLabel" class="text-clay shrink-0">·</span>
            <span class="text-charcoal/90 truncate">
              {{ activeMaterialLabel || (hasMultiplePrinters ? '選擇機台與線材' : '標準線材') }}
            </span>
          </div>
          <div v-if="buildVolumeText" class="mt-0.5 text-[10px] font-mono text-warm-gray leading-none">
            {{ buildVolumeText }}
          </div>
        </div>
      </div>

      <div class="flex items-center gap-2 shrink-0">
        <!-- 多槽線材快速單點擊切換色票圓點（不需展開彈窗即可換色） -->
        <div
          v-if="hasMultipleSlots"
          class="flex items-center gap-1.5"
          role="radiogroup"
          aria-label="快速切換線材顏色"
        >
          <button
            v-for="slotItem in activeSlots"
            :key="'quick-slot-' + slotItem.slot"
            type="button"
            role="radio"
            :aria-checked="selectedSlot === slotItem.slot"
            :title="formatSlotLabel(slotItem)"
            :aria-label="formatSlotLabel(slotItem)"
            @click.stop="handleSelectSlot(slotItem.slot)"
            class="w-5 h-5 rounded-full border border-charcoal/25 transition-transform hover:scale-110 cursor-pointer shrink-0"
            :class="
              selectedSlot === slotItem.slot
                ? 'ring-2 ring-terracotta ring-offset-1 ring-offset-cream scale-105'
                : 'opacity-80 hover:opacity-100'
            "
            :style="{ backgroundColor: slotItem.filamentColor || '#d4ccc2' }"
          ></button>
        </div>

        <!-- 展開彈出小方格切換按鈕 -->
        <button
          v-if="canTogglePopover"
          type="button"
          @click.stop="togglePopover"
          :aria-expanded="isOpen"
          aria-haspopup="true"
          class="inline-flex items-center gap-1 px-2.5 py-1 rounded-md border border-clay/90 bg-linen/80 hover:border-terracotta hover:text-terracotta text-[11px] font-medium text-charcoal transition-colors cursor-pointer whitespace-nowrap"
        >
          <span>切換</span>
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
    </div>

    <!-- 彈出小方格 Popover：可收合顯示多機台與各槽線材顏色 -->
    <div
      v-if="isOpen && canTogglePopover"
      class="absolute left-0 right-0 sm:right-auto sm:min-w-[340px] sm:max-w-[400px] max-w-[calc(100vw-2rem)] top-full mt-2 z-30 rounded-xl border border-clay bg-cream/98 backdrop-blur-md shadow-lg p-3 space-y-3 animate-fade-in"
    >
      <!-- 區塊一：列印機台清單（可捲動，多機台亦不撐高版面） -->
      <div v-if="hasMultiplePrinters">
        <div class="flex items-center justify-between px-1 pb-1.5 border-b border-clay/50 mb-1.5">
          <span class="text-[10px] tracking-[0.15em] uppercase text-warm-gray font-medium">選擇列印機台</span>
          <button
            type="button"
            @click="closePopover"
            class="text-xs text-warm-gray hover:text-charcoal px-1 leading-none cursor-pointer"
            aria-label="關閉選單"
          >
            &times;
          </button>
        </div>
        <div class="max-h-56 overflow-y-auto space-y-1 pr-0.5" role="radiogroup" aria-label="列印機台選擇">
          <button
            v-for="printer in printers"
            :key="printer.id"
            type="button"
            role="radio"
            :disabled="printer.enabled === false"
            :aria-checked="printer.enabled !== false && activePrinter?.id === printer.id"
            @click="handleSelectPrinter(printer)"
            class="w-full rounded-lg border px-2.5 py-2 text-left transition-colors flex items-center justify-between gap-2.5"
            :class="
              printer.enabled === false
                ? 'opacity-50 grayscale cursor-not-allowed bg-clay/20 border-clay/50 text-warm-gray'
                : activePrinter?.id === printer.id
                  ? 'border-terracotta bg-terracotta/10 text-charcoal cursor-pointer'
                  : 'border-transparent hover:border-clay hover:bg-linen/70 text-charcoal cursor-pointer'
            "
          >
            <div class="min-w-0 flex-1">
              <div class="flex items-center gap-2 min-w-0">
                <span class="text-xs font-medium truncate">{{ printer.name }}</span>
                <span v-if="printer.buildVolume" class="text-[10px] font-mono text-warm-gray shrink-0">
                  {{ printer.buildVolume.x }}×{{ printer.buildVolume.y }}×{{ printer.buildVolume.z }}mm
                </span>
              </div>
              <div class="mt-0.5 flex items-center gap-1.5 text-[11px] text-warm-gray min-w-0">
                <template v-if="printer.filamentSlots && printer.filamentSlots.length > 1">
                  <span class="inline-flex items-center -space-x-1 shrink-0">
                    <span
                      v-for="s in printer.filamentSlots.slice(0, 4)"
                      :key="printer.id + '-popdot-' + s.slot"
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
            </div>

            <span
              v-if="printer.enabled === false"
              class="inline-flex items-center px-1.5 py-0.5 rounded-full text-[10px] font-medium bg-amber-500/15 border border-amber-600/30 text-amber-900 shrink-0"
            >
              維護中 · 暫停接單
            </span>
            <span
              v-else-if="activePrinter?.id === printer.id"
              class="w-4 h-4 rounded-full bg-terracotta text-cream flex items-center justify-center shrink-0 text-[10px]"
            >
              ✓
            </span>
          </button>
        </div>
      </div>

      <!-- 區塊二：選擇線材與顏色（當選定機台支援多槽線材時顯示） -->
      <div v-if="hasMultipleSlots" :class="hasMultiplePrinters ? 'pt-2 border-t border-clay/50' : ''">
        <div class="flex items-center justify-between px-1 mb-1.5">
          <span class="text-[10px] tracking-[0.15em] uppercase text-warm-gray font-medium">選擇線材與顏色</span>
          <button
            v-if="!hasMultiplePrinters"
            type="button"
            @click="closePopover"
            class="text-xs text-warm-gray hover:text-charcoal px-1 leading-none cursor-pointer"
            aria-label="關閉選單"
          >
            &times;
          </button>
        </div>
        <div class="grid grid-cols-2 gap-1.5" role="radiogroup" aria-label="線材與顏色選擇">
          <button
            v-for="slotItem in activeSlots"
            :key="'pop-slot-' + slotItem.slot"
            type="button"
            role="radio"
            :aria-checked="selectedSlot === slotItem.slot"
            @click="handleSelectSlot(slotItem.slot)"
            class="flex items-center gap-1.5 px-2.5 py-1.5 rounded-md border text-left text-[11px] transition-all cursor-pointer min-w-0"
            :class="
              selectedSlot === slotItem.slot
                ? 'border-terracotta bg-terracotta/12 text-charcoal font-medium shadow-2xs'
                : 'border-clay/80 bg-linen/60 text-warm-gray hover:border-stone hover:text-charcoal'
            "
          >
            <span
              class="w-2.5 h-2.5 rounded-full border border-charcoal/20 shrink-0"
              :style="{ backgroundColor: slotItem.filamentColor || '#d4ccc2' }"
            ></span>
            <span class="truncate flex-1">{{ formatSlotLabel(slotItem) }}</span>
            <span v-if="slotItem.filamentType" class="text-[9px] font-mono opacity-70 shrink-0">{{ slotItem.filamentType }}</span>
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
