<script setup>
import { computed, onMounted } from 'vue'
import GuideStepVisual from '../components/GuideStepVisual.vue'
import { buildGuideSteps, buildGuideCraftNotes } from '../data/guideSteps.js'
import {
  pricingInfo,
  slicerConfig,
  siteMeta,
  availableMaterials,
  loadSiteConfig,
  formatPricePerMinute,
} from '../composables/useSiteConfig.js'
import { useOnboardingGuide } from '../composables/useOnboardingGuide.js'
import { useI18n } from '../composables/useI18n.js'

const { t } = useI18n()
const { markSeen, openModal } = useOnboardingGuide()

const steps = computed(() =>
  buildGuideSteps({ pricingInfo, slicerConfig, siteMeta, availableMaterials, t })
)
const craftNotes = computed(() => buildGuideCraftNotes(t))
const pricePerMinuteLabel = computed(() => formatPricePerMinute(pricingInfo.pricePerHour))
const displayMaterialText = computed(() => {
  const mats = Array.isArray(availableMaterials) ? availableMaterials : []
  if (mats.length > 1) {
    const types = [...new Set(mats.map((m) => String(m.filamentType || '').trim()).filter(Boolean))]
    if (types.length > 0) {
      return t('pricingGuide.multiMaterialBadge', { types: types.join(' / '), count: mats.length })
    }
    return t('pricingGuide.multiColorCount', { count: mats.length })
  }
  const raw = String(pricingInfo.material || slicerConfig.filamentType || t('guide.defaultMaterial')).trim()
  return raw.replace(/\s*@[^）)]+/g, '').trim()
})
const buildVolumeText = computed(() => {
  const bv = slicerConfig.buildVolume
  return bv ? `${bv.x} × ${bv.y} × ${bv.z} mm` : t('guide.buildVolumeFallback')
})

onMounted(() => {
  loadSiteConfig()
  // 直接看過完整教學頁即記為已讀，返回首頁不再重複跳出首訪彈窗
  markSeen()
})
</script>

<template>
  <article class="max-w-5xl mx-auto px-6 py-12 lg:py-16 animate-fade-in">
    <!-- ── Hero Header ───────────────────────────── -->
    <header class="border-b border-clay/60 pb-10 mb-12">
      <p class="text-xs tracking-[0.22em] uppercase text-warm-gray mb-3">{{ t('guide.heroEyebrow') }}</p>
      <div class="flex flex-col lg:flex-row lg:items-end justify-between gap-6">
        <div class="max-w-2xl">
          <h1 class="font-heading text-3xl sm:text-4xl md:text-5xl text-charcoal font-medium tracking-wide leading-tight">
            {{ t('guide.heroTitle') }}
          </h1>
          <p class="mt-4 text-sm text-warm-gray leading-relaxed">
            {{ t('guide.heroSubtitle') }}
          </p>
        </div>

        <div class="flex flex-wrap items-center gap-2.5 shrink-0">
          <router-link
            to="/"
            class="inline-flex items-center gap-1.5 rounded-lg bg-terracotta hover:bg-copper px-4 py-2.5 text-xs font-medium tracking-wide text-cream transition-colors"
          >
            <span>{{ t('guide.ctaUploadNow') }}</span>
            <span aria-hidden="true">→</span>
          </router-link>

          <button
            type="button"
            @click="openModal(0)"
            class="text-xs text-warm-gray hover:text-charcoal underline underline-offset-4 px-1.5 py-2 transition-colors cursor-pointer"
          >
            {{ t('guide.ctaQuickTour') }}
          </button>
        </div>
      </div>

      <!-- 即時透明規格與價目速覽列 -->
      <dl class="mt-8 grid grid-cols-2 sm:grid-cols-4 gap-3">
        <div class="rounded-xl border border-clay/80 bg-cream/80 px-4 py-3">
          <dt class="text-[10px] tracking-[0.16em] uppercase text-light-gray mb-1">{{ t('guide.statRateLabel') }}</dt>
          <dd class="text-sm font-medium text-charcoal tabular-nums">
            <span>NT$ {{ pricingInfo.pricePerGram }}/g</span>
            <span v-if="pricingInfo.pricePerHour > 0" class="text-xs font-normal text-warm-gray">
              + {{ pricePerMinuteLabel }}/{{ t('guide.minuteUnit') }}
            </span>
            <span class="block text-[11px] font-normal text-warm-gray mt-0.5">
              {{ t('guide.statMinFee', { price: pricingInfo.minPrintFee }) }}
            </span>
          </dd>
        </div>

        <div class="rounded-xl border border-clay/80 bg-cream/80 px-4 py-3">
          <dt class="text-[10px] tracking-[0.16em] uppercase text-light-gray mb-1">{{ t('guide.statPickupLabel') }}</dt>
          <dd class="text-sm font-medium text-charcoal tabular-nums">
            {{ t('guide.statShipFee', { price: pricingInfo.cvsShippingFee }) }}
            <span v-if="pricingInfo.freeShippingThreshold > 0" class="block text-[11px] font-normal text-sage mt-0.5">
              {{ t('guide.statFreeOver', { price: pricingInfo.freeShippingThreshold }) }}
            </span>
            <span v-else class="block text-[11px] font-normal text-warm-gray mt-0.5">
              {{ t('guide.statEcpayCheckout') }}
            </span>
          </dd>
        </div>

        <div class="rounded-xl border border-clay/80 bg-cream/80 px-4 py-3">
          <dt class="text-[10px] tracking-[0.16em] uppercase text-light-gray mb-1">{{ t('guide.statMaterialLabel') }}</dt>
          <dd class="text-sm font-medium text-charcoal truncate" :title="displayMaterialText">
            {{ displayMaterialText }}
            <span class="block text-[11px] font-normal text-warm-gray mt-0.5">
              {{ t('guide.statFormats') }}
            </span>
          </dd>
        </div>

        <div class="rounded-xl border border-clay/80 bg-cream/80 px-4 py-3">
          <dt class="text-[10px] tracking-[0.16em] uppercase text-light-gray mb-1">{{ t('guide.statBuildVolLabel') }}</dt>
          <dd class="text-xs sm:text-sm font-medium text-charcoal font-mono">
            <span class="whitespace-nowrap">{{ buildVolumeText }}</span>
            <span class="block text-[11px] font-sans font-normal text-warm-gray mt-0.5">
              {{ t('guide.statMaxModels') }}
            </span>
          </dd>
        </div>
      </dl>
    </header>

    <!-- ── 4 Steps Visual Walkthrough ────────────── -->
    <section :aria-label="t('guide.stepsAriaLabel')" class="space-y-12 sm:space-y-16 mb-16">
      <div
        v-for="(step, idx) in steps"
        :key="step.key"
        class="grid grid-cols-1 lg:grid-cols-12 gap-6 lg:gap-10 items-center"
      >
        <!-- Visual Mockup -->
        <div
          class="lg:col-span-6"
          :class="idx % 2 === 1 ? 'lg:order-2' : ''"
        >
          <GuideStepVisual :step="step.key" />
        </div>

        <!-- Step Copy -->
        <div
          class="lg:col-span-6"
          :class="idx % 2 === 1 ? 'lg:order-1' : ''"
        >
          <div class="flex items-baseline gap-3 mb-2">
            <span class="font-heading text-3xl text-terracotta/85 font-light leading-none">{{ step.num }}</span>
            <span class="text-[10px] tracking-[0.22em] uppercase text-light-gray">{{ step.eyebrow }}</span>
          </div>

          <h2 class="font-heading text-2xl sm:text-3xl text-charcoal font-medium leading-snug">
            {{ step.title }}
          </h2>

          <p class="mt-3 text-sm text-warm-gray leading-relaxed">
            {{ step.summary }}
          </p>

          <ul class="mt-4 space-y-2">
            <li
              v-for="bullet in step.bullets"
              :key="bullet"
              class="flex items-start gap-2.5 text-xs sm:text-sm text-charcoal/90 leading-relaxed"
            >
              <span class="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-terracotta"></span>
              <span>{{ bullet }}</span>
            </li>
          </ul>

          <div class="mt-4 rounded-lg border border-clay/70 bg-linen/60 px-3.5 py-2.5 text-xs text-warm-gray leading-relaxed">
            <span class="font-medium text-charcoal">{{ t('guide.tipPrefix') }}</span>{{ step.tip }}
          </div>
        </div>
      </div>
    </section>

    <!-- ── Craft Notes / Quick FAQ ───────────────── -->
    <section class="border-t border-clay/60 pt-12 mb-14">
      <div class="mb-8 flex flex-col sm:flex-row sm:items-end justify-between gap-3">
        <div>
          <p class="text-[10px] tracking-[0.22em] uppercase text-light-gray mb-1.5">{{ t('guide.faqEyebrow') }}</p>
          <h2 class="font-heading text-2xl sm:text-3xl text-charcoal font-medium">{{ t('guide.faqTitle') }}</h2>
        </div>
        <router-link
          to="/contact"
          class="text-xs text-warm-gray hover:text-terracotta underline underline-offset-4 transition-colors"
        >
          {{ t('guide.faqContactLink') }}
        </router-link>
      </div>

      <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
        <div
          v-for="note in craftNotes"
          :key="note.title"
          class="rounded-xl border border-clay/80 bg-cream/75 p-5"
        >
          <h3 class="text-sm font-medium text-charcoal mb-2">{{ note.title }}</h3>
          <p class="text-xs sm:text-sm text-warm-gray leading-relaxed">{{ note.body }}</p>
        </div>
      </div>
    </section>

    <!-- ── Bottom CTA Banner ─────────────────────── -->
    <section class="rounded-2xl border border-clay bg-linen/70 px-6 py-10 sm:px-10 text-center">
      <p class="text-[10px] tracking-[0.22em] uppercase text-warm-gray mb-2">{{ t('guide.bottomEyebrow') }}</p>
      <h2 class="font-heading text-2xl sm:text-3xl text-charcoal font-medium">
        {{ t('guide.bottomTitle') }}
      </h2>
      <p class="mt-2 text-xs sm:text-sm text-warm-gray max-w-md mx-auto leading-relaxed">
        {{ t('guide.bottomSubtitle') }}
      </p>
      <div class="mt-6 flex flex-wrap items-center justify-center gap-3">
        <router-link
          to="/"
          class="inline-flex items-center gap-2 rounded-lg bg-charcoal hover:bg-charcoal/85 px-6 py-3 text-xs sm:text-sm font-medium tracking-wide text-cream transition-colors"
        >
          <span>{{ t('guide.bottomUploadBtn') }}</span>
          <span aria-hidden="true">→</span>
        </router-link>
        <router-link
          to="/contact"
          class="inline-flex items-center gap-1.5 rounded-lg border border-clay bg-cream hover:border-terracotta/60 px-5 py-3 text-xs sm:text-sm text-charcoal transition-colors"
        >
          <span>{{ t('guide.bottomAskBtn') }}</span>
        </router-link>
      </div>
    </section>
  </article>
</template>
