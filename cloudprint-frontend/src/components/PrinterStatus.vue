<script setup>
import { computed } from 'vue'
import { slicerConfig } from '../composables/useSiteConfig.js'
import { useI18n } from '../composables/useI18n.js'

const { t } = useI18n()

const props = defineProps({
  nozzleTemp: {
    type: Number,
    default: 0,
  },
  nozzleTarget: {
    type: Number,
    default: 205,
  },
  bedTemp: {
    type: Number,
    default: 0,
  },
  bedTarget: {
    type: Number,
    default: 60,
  },
  status: {
    type: String,
    default: 'printing',
  },
})

const nozzleMax = computed(() => (props.status === 'heating' ? Math.max(props.nozzleTarget || 205, 1) : 300))
const bedMax = computed(() => (props.status === 'heating' ? Math.max(props.bedTarget || 60, 1) : 100))

const statusBadge = computed(() => {
  switch (props.status) {
    case 'heating':
      return { label: t('printerStatus.statusHeating'), dotClass: 'bg-terracotta animate-pulse', borderClass: 'border-terracotta/30 text-terracotta' }
    case 'printing':
      return { label: t('printerStatus.statusPrinting'), dotClass: 'bg-sage animate-pulse', borderClass: 'border-sage/40 text-charcoal' }
    case 'completed':
      return { label: t('printerStatus.statusCompleted'), dotClass: 'bg-sage', borderClass: 'border-sage/40 text-charcoal' }
    case 'shipped':
      return { label: t('printerStatus.statusShipped'), dotClass: 'bg-stone', borderClass: 'border-clay text-warm-gray' }
    case 'queued':
    default:
      return { label: t('printerStatus.statusQueued'), dotClass: 'bg-stone', borderClass: 'border-clay text-warm-gray' }
  }
})
</script>

<template>
  <div class="space-y-3">
    <!-- Machine Header & Status Badge -->
    <div class="flex items-center justify-between px-1">
      <div class="flex items-center gap-2">
        <span class="w-1.5 h-1.5 rounded-full bg-stone"></span>
        <span class="text-xs tracking-[0.15em] uppercase text-warm-gray font-body">
          {{ slicerConfig.machineName || t('printerStatus.defaultMachine') }}
        </span>
      </div>
      <!-- Status Badge -->
      <span
        class="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-body tracking-wider bg-cream border transition-colors duration-300"
        :class="statusBadge.borderClass"
      >
        <span class="w-1.5 h-1.5 rounded-full" :class="statusBadge.dotClass"></span>
        <span>{{ statusBadge.label }}</span>
      </span>
    </div>

    <!-- Temperature Gauges (Responsive side-by-side) -->
    <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
      <!-- 噴嘴溫度 (Nozzle) -->
      <div
        class="bg-linen border border-clay rounded-lg p-4 relative overflow-hidden transition-all duration-300 hover:border-stone/80 group"
      >
        <!-- Subtle warm color glow indicator when temp > 0 -->
        <div
          v-if="nozzleTemp > 0"
          class="absolute -top-6 -right-6 w-24 h-24 bg-terracotta/10 rounded-full blur-xl pointer-events-none transition-opacity duration-500"
        ></div>

        <div class="flex items-center justify-between mb-2">
          <span class="text-xs tracking-[0.15em] uppercase text-warm-gray">{{ t('printerStatus.nozzleTemp') }}</span>
          <!-- Small Icon with warm tint if temp > 0 -->
          <div
            class="w-6 h-6 rounded flex items-center justify-center transition-colors duration-300"
            :class="nozzleTemp > 0 ? 'bg-terracotta/10 text-terracotta' : 'bg-clay/30 text-stone'"
          >
            <!-- Nozzle hotend icon -->
            <svg class="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
              <path stroke-linecap="round" stroke-linejoin="round" d="M12 2v4m-5 4h10l-2 8h-6l-2-8zm3 8v6m4-6v6" />
            </svg>
          </div>
        </div>

        <!-- Temperature Value -->
        <div class="flex items-baseline gap-2">
          <span class="font-heading text-2xl sm:text-3xl font-medium text-charcoal tracking-tight">
            {{ nozzleTemp }}°C
          </span>
          <span
            v-if="status === 'heating' && nozzleTarget > 0"
            class="text-xs text-terracotta/90 font-light tracking-wide"
          >
            {{ t('printerStatus.targetTemp', { temp: nozzleTarget }) }}
          </span>
        </div>

        <!-- Mini subtle temperature meter -->
        <div class="mt-3 h-1 w-full bg-clay/50 rounded-full overflow-hidden">
          <div
            class="h-full bg-terracotta rounded-full transition-all duration-700 ease-out"
            :style="{ width: `${Math.min(100, Math.max(0, (nozzleTemp / nozzleMax) * 100))}%` }"
          ></div>
        </div>
      </div>

      <!-- 熱床溫度 (Bed) -->
      <div
        class="bg-linen border border-clay rounded-lg p-4 relative overflow-hidden transition-all duration-300 hover:border-stone/80 group"
      >
        <!-- Subtle warm color glow indicator when temp > 0 -->
        <div
          v-if="bedTemp > 0"
          class="absolute -top-6 -right-6 w-24 h-24 bg-terracotta/10 rounded-full blur-xl pointer-events-none transition-opacity duration-500"
        ></div>

        <div class="flex items-center justify-between mb-2">
          <span class="text-xs tracking-[0.15em] uppercase text-warm-gray">{{ t('printerStatus.bedTemp') }}</span>
          <!-- Small Icon with warm tint if temp > 0 -->
          <div
            class="w-6 h-6 rounded flex items-center justify-center transition-colors duration-300"
            :class="bedTemp > 0 ? 'bg-terracotta/10 text-terracotta' : 'bg-clay/30 text-stone'"
          >
            <!-- Heated Bed icon with heat wave -->
            <svg class="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
              <path stroke-linecap="round" stroke-linejoin="round" d="M3 17h18M5 21h14M8 12c0-2 2-2 2-4s-2-2-2-4m6 8c0-2 2-2 2-4s-2-2-2-4" />
            </svg>
          </div>
        </div>

        <!-- Temperature Value -->
        <div class="flex items-baseline gap-2">
          <span class="font-heading text-2xl sm:text-3xl font-medium text-charcoal tracking-tight">
            {{ bedTemp }}°C
          </span>
          <span
            v-if="status === 'heating' && bedTarget > 0"
            class="text-xs text-terracotta/90 font-light tracking-wide"
          >
            {{ t('printerStatus.targetTemp', { temp: bedTarget }) }}
          </span>
        </div>

        <!-- Mini subtle temperature meter -->
        <div class="mt-3 h-1 w-full bg-clay/50 rounded-full overflow-hidden">
          <div
            class="h-full bg-terracotta rounded-full transition-all duration-700 ease-out"
            :style="{ width: `${Math.min(100, Math.max(0, (bedTemp / bedMax) * 100))}%` }"
          ></div>
        </div>
      </div>
    </div>
  </div>
</template>
