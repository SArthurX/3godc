<script setup>
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { pricingInfo } from '../composables/useSiteConfig.js'
import { t, formatDuration } from '../composables/useI18n.js'

const props = defineProps({
  result: {
    type: Object,
    default: null,
  },
  loading: {
    type: Boolean,
    default: false,
  },
  printerMeta: {
    type: Object,
    default: null,
  },
})

const router = useRouter()

const displayMaterialLabel = computed(() => {
  return String(props.printerMeta?.materialLabel || props.result?.material_label || '').trim()
})

const displayFilamentColor = computed(() => {
  return String(props.printerMeta?.filamentColor || props.result?.filament_color || '').trim()
})

const STRENGTH_LABEL_KEYS = {
  standard: 'priceCard.strengthStandard',
  durable: 'priceCard.strengthDurable',
  strong: 'priceCard.strengthStrong',
}

const formattedStrength = computed(() => {
  const key = props.result?.strength || 'standard'
  return t(STRENGTH_LABEL_KEYS[key] || STRENGTH_LABEL_KEYS.standard)
})

const formattedWeight = computed(() => {
  if (!props.result?.model_weight_g && props.result?.model_weight_g !== 0) return t('common.none')
  return `${Number(props.result.model_weight_g).toFixed(2)} g`
})

const formattedTime = computed(() => {
  const formatted = formatDuration(
    props.result?.estimated_print_time_sec,
    props.result?.estimated_print_time_human || ''
  )
  return formatted || t('common.none')
})

const formattedMaterialCost = computed(() => {
  if (!props.result?.material_cost && props.result?.material_cost !== 0) return '—'
  return `NT$ ${Number(props.result.material_cost).toLocaleString()}`
})

const formattedShippingCost = computed(() => {
  if (!props.result?.shipping_cost && props.result?.shipping_cost !== 0) return '—'
  return `NT$ ${Number(props.result.shipping_cost).toLocaleString()}`
})

const formattedTotalPrice = computed(() => {
  if (!props.result?.total_price && props.result?.total_price !== 0) return 'NT$ —'
  return `NT$ ${Number(props.result.total_price).toLocaleString()}`
})

function handleCheckout() {
  if (!props.result) return

  try {
    const resolvedSlot =
      props.printerMeta?.filamentSlot !== null && props.printerMeta?.filamentSlot !== undefined
        ? props.printerMeta.filamentSlot
        : props.result?.filament_slot ?? null
    const payload = {
      ...props.result,
      printer_id: props.printerMeta?.printerId || props.result?.printer_id || null,
      profile_id: props.printerMeta?.profileId || props.result?.profile_id || null,
      filament_slot: resolvedSlot,
      ams_slot: resolvedSlot,
      printer_name: props.printerMeta?.printerName || props.result?.printer_name || '',
      material_label: displayMaterialLabel.value || '',
      filament_color: displayFilamentColor.value || '',
      build_volume: props.printerMeta?.buildVolume || props.result?.build_volume || null,
      layer_height: props.printerMeta?.layerHeight ?? props.result?.layer_height ?? null,
      infill_density: props.printerMeta?.infillDensity || props.result?.infill_density || '',
      source_models: Array.isArray(props.result?.source_models) ? props.result.source_models : [],
    }
    const serialized = JSON.stringify(payload)
    sessionStorage.setItem('cloudprint_estimate', serialized)
    sessionStorage.setItem('slice_estimate', serialized)
  } catch (err) {
    console.error('Failed to save estimate data to sessionStorage:', err)
  }

  router.push('/checkout')
}
</script>

<template>
  <div>
    <!-- ── Loading Skeleton State ───────────────── -->
    <div
      v-if="loading"
      class="bg-linen border border-clay rounded-lg p-6 sm:p-8 animate-pulse space-y-6 shadow-xs"
    >
      <div class="flex items-start justify-between border-b border-clay/60 pb-5">
        <div class="space-y-2">
          <div class="h-2.5 w-24 bg-clay/70 rounded"></div>
          <div class="h-6 w-32 bg-stone/40 rounded"></div>
        </div>
        <div class="h-5 w-20 bg-clay/50 rounded-full"></div>
      </div>

      <div class="space-y-4 py-2">
        <div class="flex justify-between items-center">
          <div class="h-3 w-20 bg-clay/60 rounded"></div>
          <div class="h-3 w-16 bg-stone/40 rounded"></div>
        </div>
        <div class="flex justify-between items-center">
          <div class="h-3 w-20 bg-clay/60 rounded"></div>
          <div class="h-3 w-24 bg-stone/40 rounded"></div>
        </div>
        <div class="flex justify-between items-center">
          <div class="h-3 w-20 bg-clay/60 rounded"></div>
          <div class="h-3 w-20 bg-stone/40 rounded"></div>
        </div>
        <div class="flex justify-between items-center">
          <div class="h-3 w-20 bg-clay/60 rounded"></div>
          <div class="h-3 w-16 bg-stone/40 rounded"></div>
        </div>
      </div>

      <div class="border-t border-clay pt-6 flex justify-between items-end">
        <div class="space-y-1">
          <div class="h-3 w-12 bg-clay/60 rounded"></div>
          <div class="h-2 w-24 bg-clay/40 rounded"></div>
        </div>
        <div class="h-8 w-28 bg-stone/40 rounded"></div>
      </div>

      <div class="h-11 w-full bg-clay/40 rounded mt-4"></div>
    </div>

    <!-- ── Available Result (Invoice / Slip) ───── -->
    <div
      v-else-if="result"
      class="bg-linen border border-clay rounded-lg p-6 sm:p-8 shadow-xs flex flex-col justify-between transition-all duration-300 animate-fade-in"
    >
      <!-- Invoice Header -->
      <div>
        <div class="flex items-start justify-between border-b border-clay/60 pb-5 mb-6">
          <div>
            <span class="text-[10px] tracking-[0.2em] uppercase text-light-gray font-body block mb-1">
              {{ t('priceCard.eyebrow') }}
            </span>
            <h3 class="font-heading text-2xl text-charcoal font-medium">{{ t('priceCard.title') }}</h3>
          </div>

          <!-- Mock Data Badge -->
          <div v-if="result?.is_mock || result?.mock">
            <span
              class="inline-block text-[10px] tracking-[0.15em] uppercase text-warm-gray border border-clay bg-cream px-2.5 py-1 rounded shadow-xs"
            >
              {{ t('priceCard.mockBadge') }}
            </span>
          </div>
        </div>

        <!-- Line items with Japanese editorial dotted leaders -->
        <div class="space-y-3.5 mb-6">
          <!-- Material -->
          <div v-if="displayMaterialLabel" class="flex items-baseline justify-between text-sm">
            <span class="text-xs tracking-[0.1em] text-warm-gray shrink-0">{{ t('priceCard.material') }}</span>
            <span class="flex-1 mx-3 border-b border-dotted border-clay/80"></span>
            <span class="inline-flex items-center gap-1.5 text-charcoal font-medium font-body text-right">
              <span
                v-if="displayFilamentColor"
                class="w-2.5 h-2.5 rounded-full border border-charcoal/20 shrink-0"
                :style="{ backgroundColor: displayFilamentColor }"
              ></span>
              <span>{{ displayMaterialLabel }}</span>
            </span>
          </div>

          <!-- Print Strength -->
          <div class="flex items-baseline justify-between text-sm">
            <span class="text-xs tracking-[0.1em] text-warm-gray">{{ t('priceCard.strength') }}</span>
            <span class="flex-1 mx-3 border-b border-dotted border-clay/80"></span>
            <span class="text-charcoal font-medium font-body">{{ formattedStrength }}</span>
          </div>

          <!-- Weight -->
          <div class="flex items-baseline justify-between text-sm">
            <span class="text-xs tracking-[0.1em] text-warm-gray">{{ t('priceCard.weight') }}</span>
            <span class="flex-1 mx-3 border-b border-dotted border-clay/80"></span>
            <span class="text-charcoal font-medium font-body">{{ formattedWeight }}</span>
          </div>

          <!-- Print Time -->
          <div class="flex items-baseline justify-between text-sm">
            <span class="text-xs tracking-[0.1em] text-warm-gray">{{ t('priceCard.printTime') }}</span>
            <span class="flex-1 mx-3 border-b border-dotted border-clay/80"></span>
            <span class="text-charcoal font-medium font-body">{{ formattedTime }}</span>
          </div>

          <!-- Print / Material Cost -->
          <div class="flex items-baseline justify-between text-sm">
            <span class="text-xs tracking-[0.1em] text-warm-gray">{{ pricingInfo.pricePerHour > 0 ? t('priceCard.printFeeWithTime') : t('priceCard.materialFee') }}</span>
            <span class="flex-1 mx-3 border-b border-dotted border-clay/80"></span>
            <span class="text-charcoal font-medium font-body">{{ formattedMaterialCost }}</span>
          </div>

          <!-- Shipping Cost -->
          <div class="flex items-baseline justify-between text-sm">
            <span class="text-xs tracking-[0.1em] text-warm-gray">{{ t('priceCard.shipping') }}</span>
            <span class="flex-1 mx-3 border-b border-dotted border-clay/80"></span>
            <span class="text-charcoal font-medium font-body">{{ formattedShippingCost }}</span>
          </div>
        </div>

        <!-- Divider line -->
        <div class="border-t border-clay my-6"></div>

        <!-- Total -->
        <div class="flex items-baseline justify-between mb-8">
          <div>
            <span class="text-xs tracking-[0.15em] uppercase text-warm-gray block font-medium">{{ t('priceCard.total') }}</span>
            <span class="text-[10px] text-light-gray tracking-wider">{{ t('priceCard.taxAndPackaging') }}</span>
          </div>
          <div class="text-right">
            <span class="font-heading text-3xl md:text-4xl text-terracotta font-medium tracking-tight">
              {{ formattedTotalPrice }}
            </span>
          </div>
        </div>
      </div>

      <!-- CTA Button -->
      <div>
        <button
          type="button"
          @click="handleCheckout"
          class="w-full bg-terracotta text-cream hover:bg-copper active:scale-[0.99] rounded px-6 py-3.5 text-sm tracking-[0.1em] uppercase font-body font-light transition-all duration-300 flex items-center justify-center gap-2 cursor-pointer shadow-xs"
        >
          <span>{{ t('priceCard.checkoutCta') }}</span>
          <svg
            class="w-4 h-4"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            stroke-width="1.5"
          >
            <path
              stroke-linecap="round"
              stroke-linejoin="round"
              d="M13.5 4.5 21 12m0 0-7.5 7.5M21 12H3"
            />
          </svg>
        </button>
      </div>
    </div>

    <!-- ── Placeholder State (Waiting for upload) ─ -->
    <div
      v-else
      class="bg-linen/40 border border-clay/60 border-dashed rounded-lg p-8 text-center"
    >
      <div class="w-10 h-10 mx-auto mb-3 rounded-full border border-clay flex items-center justify-center text-warm-gray">
        <svg class="w-4 h-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5">
          <path stroke-linecap="round" stroke-linejoin="round" d="M12 6v12m6-6H6" />
        </svg>
      </div>
      <p class="font-heading text-lg text-charcoal mb-1">{{ t('priceCard.waitingTitle') }}</p>
      <p class="text-xs text-light-gray tracking-[0.1em]">{{ t('priceCard.waitingSubtitle') }}</p>
    </div>
  </div>
</template>
