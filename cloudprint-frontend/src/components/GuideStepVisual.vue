<script setup>
import { computed } from 'vue'
import { pricingInfo, formatPricePerMinute } from '../composables/useSiteConfig.js'
import { useI18n } from '../composables/useI18n.js'

const { t } = useI18n()

const props = defineProps({
  step: {
    type: String,
    required: true, // 'upload' | 'preview' | 'pricing' | 'track'
  },
  compact: {
    type: Boolean,
    default: false,
  },
})

// 動態試算範例（以 42.5g / 60 分鐘迷你花瓶示範，會隨後台即時計價公式自動更新）
const sampleWeight = 42.5
const sampleMinutes = 60
const hasTimeFee = computed(() => Number(pricingInfo.pricePerHour || 0) > 0)
const pricePerMinLabel = computed(() => formatPricePerMinute(pricingInfo.pricePerHour))
const sampleMaterialFee = computed(() => {
  const minFee = Number(pricingInfo.minPrintFee || 80)
  const perGram = Number(pricingInfo.pricePerGram || 3)
  const perHour = Math.max(0, Number(pricingInfo.pricePerHour || 0))
  const timeCost = perHour > 0 ? (sampleMinutes / 60) * perHour : 0
  return Math.max(minFee, Math.ceil(sampleWeight * perGram + timeCost))
})
const sampleShippingFee = computed(() => {
  const threshold = Number(pricingInfo.freeShippingThreshold || 0)
  if (threshold > 0 && sampleMaterialFee.value >= threshold) return 0
  return Number(pricingInfo.cvsShippingFee ?? 60)
})
const sampleTotal = computed(() => sampleMaterialFee.value + sampleShippingFee.value)
</script>

<template>
  <div
    class="relative w-full overflow-hidden rounded-xl border border-clay/90 bg-oatmeal/75 select-none"
    :class="compact ? 'p-4' : 'p-5 sm:p-6'"
    aria-hidden="true"
  >
    <!-- 細微角落裝飾點 -->
    <div class="flex items-center gap-1.5 mb-3">
      <span class="w-2 h-2 rounded-full bg-clay"></span>
      <span class="w-2 h-2 rounded-full bg-clay/70"></span>
      <span class="w-2 h-2 rounded-full bg-clay/50"></span>
      <span class="ml-auto text-[10px] tracking-[0.18em] uppercase text-light-gray font-mono">
        <template v-if="step === 'upload'">UPLOAD · STL / 3MF</template>
        <template v-else-if="step === 'preview'">PREVIEW · G-CODE</template>
        <template v-else-if="step === 'pricing'">QUOTE · INSTANT</template>
        <template v-else>MONITOR · LIVE</template>
      </span>
    </div>

    <!-- ── Step 1: 上傳模型 & Printables 匯入模擬 ── -->
    <div v-if="step === 'upload'" class="space-y-3">
      <div class="rounded-lg border border-dashed border-terracotta/60 bg-cream/90 px-4 py-4 text-center">
        <div class="mx-auto mb-2 flex h-9 w-9 items-center justify-center rounded-full border border-terracotta/30 bg-terracotta/10 text-terracotta">
          <svg class="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.6">
            <path stroke-linecap="round" stroke-linejoin="round" d="M12 16.5V9.75m0 0 3 3m-3-3-3 3M6.75 19.5a4.5 4.5 0 0 1-1.41-8.775 5.25 5.25 0 0 1 10.233-2.33 3 3 0 0 1 3.758 3.848A3.752 3.752 0 0 1 18 19.5H6.75Z" />
          </svg>
        </div>
        <p class="text-xs font-medium text-charcoal">{{ t('guide.visualDropHint') }}</p>
        <div class="mt-2.5 flex flex-wrap items-center justify-center gap-1.5">
          <span class="inline-flex items-center gap-1 rounded-full border border-clay bg-linen/80 px-2.5 py-0.5 text-[10px] text-charcoal font-mono">
            ribbed_vase.stl
          </span>
          <span class="inline-flex items-center gap-1 rounded-full border border-clay bg-linen/80 px-2.5 py-0.5 text-[10px] text-charcoal font-mono">
            ring_dish.3mf <span class="text-terracotta">×2</span>
          </span>
        </div>
      </div>

      <div class="flex items-center gap-2 rounded-lg border border-clay bg-cream px-2.5 py-2">
        <span class="rounded bg-linen px-1.5 py-0.5 text-[10px] font-medium tracking-wider text-warm-gray shrink-0">
          Printables
        </span>
        <span class="truncate text-[11px] text-light-gray font-mono flex-1">
          https://www.printables.com/model/ceramic-vase
        </span>
        <span class="rounded bg-terracotta px-2.5 py-1 text-[10px] font-medium text-cream shrink-0">
          {{ t('guide.visualImportBtn') }}
        </span>
      </div>
    </div>

    <!-- ── Step 2: 3D 預覽舞台 & 擺放 / 縮放浮動控制模擬 ── -->
    <div v-else-if="step === 'preview'" class="relative rounded-lg border border-clay bg-cream p-3.5 overflow-hidden">
      <!-- 頂部切換分頁與右上角擺放下拉 -->
      <div class="flex items-center justify-between gap-2 mb-2">
        <div class="flex items-center gap-3 text-[11px]">
          <span class="border-b border-terracotta pb-0.5 font-medium text-charcoal">{{ t('guide.visualTabSliced') }}</span>
          <span class="pb-0.5 text-light-gray">{{ t('guide.visualTabModel') }}</span>
        </div>
        <div class="inline-flex items-center gap-1 rounded border border-clay bg-linen/80 px-2 py-0.5 text-[10px] text-charcoal">
          <span class="text-warm-gray">{{ t('guide.visualOrientLabel') }}</span>
          <span class="font-medium text-terracotta">{{ t('guide.visualOrientMaxArea') }}</span>
        </div>
      </div>

      <!-- 模擬 3D 熱床與層紋花瓶 SVG -->
      <div class="relative flex items-center justify-center py-2">
        <svg class="w-48 h-28" viewBox="0 0 220 130" fill="none">
          <!-- 等角熱床格線 -->
          <polygon points="110,122 26,90 110,58 194,90" fill="#F5F0EB" stroke="#E0D5C8" stroke-width="1" />
          <line x1="68" y1="74" x2="152" y2="106" stroke="#E0D5C8" stroke-width="0.7" />
          <line x1="152" y1="74" x2="68" y2="106" stroke="#E0D5C8" stroke-width="0.7" />
          <line x1="47" y1="82" x2="131" y2="114" stroke="#E0D5C8" stroke-width="0.5" stroke-dasharray="2 2" />
          <line x1="89" y1="66" x2="173" y2="98" stroke="#E0D5C8" stroke-width="0.5" stroke-dasharray="2 2" />
          <!-- 陰影 -->
          <ellipse cx="110" cy="92" rx="24" ry="8" fill="#E0D5C8" opacity="0.65" />
          <!-- 3D 列印花瓶輪廓 + G-code 層紋線 -->
          <path
            d="M92 90 C84 78, 86 64, 93 52 C88 42, 90 28, 97 18 L123 18 C130 28, 132 42, 127 52 C134 64, 136 78, 128 90 Z"
            fill="#EDE8E1"
            stroke="#C4956A"
            stroke-width="1.3"
          />
          <ellipse cx="110" cy="18" rx="13" ry="4" fill="#FDFBF7" stroke="#C4956A" stroke-width="1.2" />
          <g stroke="#C4956A" stroke-width="0.8" opacity="0.65">
            <path d="M95 26 Q110 30 125 26" />
            <path d="M92 34 Q110 38 128 34" />
            <path d="M91 42 Q110 46 129 42" />
            <path d="M93 50 Q110 54 127 50" />
            <path d="M90 58 Q110 62 130 58" />
            <path d="M88 66 Q110 70 132 66" />
            <path d="M88 74 Q110 78 132 74" />
            <path d="M90 82 Q110 86 130 82" />
          </g>
        </svg>

        <!-- 右下角浮動縮放小卡 -->
        <div class="absolute bottom-0 right-0 w-36 rounded-md border border-clay bg-cream/95 px-2.5 py-1.5 shadow-xs">
          <div class="flex items-center justify-between text-[9px] text-warm-gray mb-1">
            <span class="tracking-wider uppercase">SCALE</span>
            <span class="font-mono font-semibold text-charcoal">100%</span>
          </div>
          <div class="relative h-1.5 w-full rounded-full bg-linen">
            <div class="h-1.5 w-1/2 rounded-full bg-terracotta"></div>
            <span class="absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 w-2.5 h-2.5 rounded-full border border-cream bg-terracotta"></span>
          </div>
          <div class="mt-1 flex justify-between text-[9px] text-light-gray">
            <span>{{ t('guide.visualScaleOrig') }}</span>
            <span class="underline text-warm-gray">{{ t('guide.visualScaleMaxFit') }}</span>
          </div>
        </div>
      </div>
    </div>

    <!-- ── Step 3: 即時透明報價卡模擬（綁定後台即時單價） ── -->
    <div v-else-if="step === 'pricing'" class="rounded-lg border border-clay bg-cream p-3.5">
      <div class="flex items-center justify-between border-b border-clay/60 pb-2 mb-2.5">
        <div>
          <p class="text-[10px] tracking-[0.16em] uppercase text-light-gray">SAMPLE ESTIMATE</p>
          <p class="text-xs font-medium text-charcoal">
            {{
              hasTimeFee
                ? t('guide.visualSampleTitleWithTime', { weight: sampleWeight, minutes: sampleMinutes })
                : t('guide.visualSampleTitle', { weight: sampleWeight })
            }}
          </p>
        </div>
        <span class="rounded-full bg-sage/15 border border-sage/30 px-2 py-0.5 text-[10px] font-medium text-sage">
          {{ t('guide.visualInstantBadge') }}
        </span>
      </div>

      <dl class="space-y-1.5 text-[11px] mb-3">
        <div class="flex items-center justify-between gap-2">
          <dt class="text-warm-gray">
            {{
              hasTimeFee
                ? t('guide.visualPrintRowWithTime', { perGram: pricingInfo.pricePerGram, perMin: pricePerMinLabel, minFee: pricingInfo.minPrintFee })
                : t('guide.visualMaterialRow', { perGram: pricingInfo.pricePerGram, minFee: pricingInfo.minPrintFee })
            }}
          </dt>
          <dd class="font-mono font-medium text-charcoal shrink-0">NT$ {{ sampleMaterialFee }}</dd>
        </div>
        <div class="flex items-center justify-between">
          <dt class="text-warm-gray">{{ t('guide.visualShippingRow') }}</dt>
          <dd class="font-mono font-medium" :class="sampleShippingFee === 0 ? 'text-sage' : 'text-charcoal'">
            {{ sampleShippingFee === 0 ? t('common.freeShipping') : `NT$ ${sampleShippingFee}` }}
          </dd>
        </div>
      </dl>

      <div class="flex items-center justify-between rounded-lg bg-linen/80 border border-clay/60 px-3 py-2">
        <div>
          <span class="text-[10px] text-warm-gray block">{{ t('guide.visualTotalLabel') }}</span>
          <span class="font-heading text-xl font-medium text-charcoal tabular-nums">NT$ {{ sampleTotal }}</span>
        </div>
        <span class="rounded-lg bg-charcoal px-3 py-1.5 text-[11px] font-medium text-cream">
          {{ t('guide.visualCheckoutBtn') }}
        </span>
      </div>
    </div>

    <!-- ── Step 4: 7-11 取貨與即時影像監控模擬 ── -->
    <div v-else class="rounded-lg border border-clay bg-cream p-3.5 space-y-2.5">
      <div class="flex items-center justify-between">
        <div class="inline-flex items-center gap-1.5 text-[11px] font-medium text-charcoal">
          <span class="relative flex h-2 w-2">
            <span class="absolute inline-flex h-full w-full animate-ping rounded-full bg-sage opacity-75"></span>
            <span class="relative inline-flex h-2 w-2 rounded-full bg-sage"></span>
          </span>
          <span>{{ t('guide.visualPrintingLive') }}</span>
        </div>
        <div class="flex items-center gap-1.5 text-[10px] font-mono text-warm-gray">
          <span class="rounded bg-linen px-1.5 py-0.5">{{ t('guide.visualNozzleTemp') }}</span>
          <span class="rounded bg-linen px-1.5 py-0.5">{{ t('guide.visualBedTemp') }}</span>
        </div>
      </div>

      <!-- 模擬攝影機視窗 -->
      <div class="relative flex items-center justify-center rounded-md border border-clay/80 bg-charcoal/92 py-3 overflow-hidden">
        <svg class="w-36 h-16" viewBox="0 0 180 80" fill="none">
          <!-- 橫軸與噴頭 -->
          <line x1="12" y1="22" x2="168" y2="22" stroke="#7A7267" stroke-width="2" />
          <rect x="81" y="14" width="18" height="16" rx="2" fill="#C4956A" />
          <polygon points="87,30 93,30 90,37" fill="#FDFBF7" />
          <!-- 正在成形的花瓶下半部 -->
          <path d="M74 68 C70 58, 72 48, 77 39 L103 39 C108 48, 110 58, 106 68 Z" fill="#EDE8E1" opacity="0.9" />
          <line x1="42" y1="68" x2="138" y2="68" stroke="#A39B90" stroke-width="2" />
        </svg>
        <span class="absolute top-1.5 left-2 rounded bg-charcoal/80 border border-cream/20 px-1.5 py-0.5 text-[9px] font-mono tracking-wider text-cream/90">
          CAM 01 · LIVE
        </span>
        <span class="absolute bottom-1.5 right-2 text-[10px] font-mono text-cream/85">68%</span>
      </div>

      <!-- 進度條與超商取貨標籤 -->
      <div>
        <div class="h-1.5 w-full rounded-full bg-linen overflow-hidden mb-2">
          <div class="h-full w-[68%] rounded-full bg-terracotta"></div>
        </div>
        <div class="flex items-center justify-between text-[10px] text-warm-gray">
          <span class="inline-flex items-center gap-1">
            <span class="w-1.5 h-1.5 rounded-full bg-sage"></span>
            {{ t('guide.visualCvsPickup') }}
          </span>
          <span class="text-terracotta font-medium">{{ t('guide.visualTimelapseIncluded') }}</span>
        </div>
      </div>
    </div>
  </div>
</template>
