<script setup>
import { computed, watch, onMounted, onUnmounted } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import GuideStepVisual from './GuideStepVisual.vue'
import { buildGuideSteps } from '../data/guideSteps.js'
import { pricingInfo, slicerConfig, siteMeta, availableMaterials } from '../composables/useSiteConfig.js'
import { useOnboardingGuide } from '../composables/useOnboardingGuide.js'
import { useI18n } from '../composables/useI18n.js'

const { t } = useI18n()
const router = useRouter()
const route = useRoute()
const { isModalOpen, activeStep, closeModal } = useOnboardingGuide()

const steps = computed(() =>
  buildGuideSteps({ pricingInfo, slicerConfig, siteMeta, availableMaterials, t })
)
const currentStep = computed(() => steps.value[activeStep.value] || steps.value[0])
const isFirst = computed(() => activeStep.value === 0)
const isLast = computed(() => activeStep.value === steps.value.length - 1)

function prevStep() {
  if (activeStep.value > 0) activeStep.value -= 1
}

function nextStep() {
  if (activeStep.value < steps.value.length - 1) {
    activeStep.value += 1
  } else {
    finishGuide()
  }
}

function finishGuide() {
  closeModal()
  if (route.name !== 'home') {
    router.push('/')
  }
}

function openFullGuide() {
  closeModal()
  if (route.name !== 'guide') {
    router.push('/guide')
  }
}

function handleKeydown(event) {
  if (!isModalOpen.value) return
  if (event.key === 'Escape') {
    closeModal()
  } else if (event.key === 'ArrowRight') {
    if (!isLast.value) activeStep.value += 1
  } else if (event.key === 'ArrowLeft') {
    if (!isFirst.value) activeStep.value -= 1
  }
}

watch(isModalOpen, (open) => {
  if (typeof document === 'undefined') return
  document.body.style.overflow = open ? 'hidden' : ''
})

onMounted(() => {
  window.addEventListener('keydown', handleKeydown)
})

onUnmounted(() => {
  window.removeEventListener('keydown', handleKeydown)
  if (typeof document !== 'undefined') {
    document.body.style.overflow = ''
  }
})
</script>

<template>
  <Teleport to="body">
    <Transition name="guide-modal">
      <div
        v-if="isModalOpen"
        class="fixed inset-0 z-50 flex items-center justify-center p-4 sm:p-6 bg-charcoal/45 backdrop-blur-xs overflow-y-auto"
        role="dialog"
        aria-modal="true"
        :aria-labelledby="`guide-modal-title-${currentStep.key}`"
        @click.self="closeModal"
      >
        <div
          class="relative mx-auto my-auto w-full max-w-lg max-h-[calc(100dvh-2rem)] sm:max-h-[calc(100dvh-3rem)] flex flex-col rounded-2xl border border-clay bg-cream shadow-2xl overflow-hidden"
        >
          <!-- ── Top Header & Step Progress ── -->
          <div class="shrink-0 flex items-center justify-between px-6 pt-5 pb-3">
            <div>
              <p class="text-[10px] tracking-[0.22em] uppercase text-light-gray">
                QUICK GUIDE · {{ currentStep.num }} / 0{{ steps.length }}
              </p>
              <div class="mt-2 flex items-center gap-1.5" role="tablist" :aria-label="t('guide.modalTablistAria')">
                <button
                  v-for="(s, idx) in steps"
                  :key="s.key"
                  type="button"
                  role="tab"
                  :aria-selected="activeStep === idx"
                  :aria-label="t('guide.modalStepAria', { num: s.num, title: s.shortTitle })"
                  @click="activeStep = idx"
                  class="h-1.5 rounded-full transition-all duration-300 cursor-pointer"
                  :class="
                    activeStep === idx
                      ? 'w-7 bg-terracotta'
                      : idx < activeStep
                        ? 'w-3.5 bg-terracotta/45 hover:bg-terracotta/70'
                        : 'w-3.5 bg-clay hover:bg-stone'
                  "
                />
              </div>
            </div>

            <button
              type="button"
              @click="closeModal"
              class="flex h-8 w-8 items-center justify-center rounded-full border border-transparent text-warm-gray hover:border-clay hover:text-charcoal transition-colors cursor-pointer"
              :aria-label="t('guide.modalCloseAria')"
            >
              <svg class="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.6">
                <path stroke-linecap="round" stroke-linejoin="round" d="M6 18 18 6M6 6l12 12" />
              </svg>
            </button>
          </div>

          <!-- ── Step Content ── -->
          <div class="flex-1 min-h-0 overflow-y-auto px-6 pb-5">
            <GuideStepVisual :step="currentStep.key" compact />

            <div class="mt-5">
              <p class="text-[10px] tracking-[0.2em] uppercase text-terracotta font-medium mb-1">
                STEP {{ currentStep.num }} · {{ currentStep.eyebrow }}
              </p>
              <h2
                :id="`guide-modal-title-${currentStep.key}`"
                class="font-heading text-2xl text-charcoal font-medium leading-snug"
              >
                {{ currentStep.title }}
              </h2>
              <p class="mt-2 text-xs sm:text-sm text-warm-gray leading-relaxed">
                {{ currentStep.summary }}
              </p>

              <ul class="mt-3.5 space-y-1.5">
                <li
                  v-for="bullet in currentStep.bullets"
                  :key="bullet"
                  class="flex items-start gap-2 text-xs text-charcoal/90 leading-relaxed"
                >
                  <span class="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-terracotta/80"></span>
                  <span>{{ bullet }}</span>
                </li>
              </ul>
            </div>
          </div>

          <!-- ── Footer Actions ── -->
          <div class="shrink-0 flex flex-wrap items-center justify-between gap-3 border-t border-clay/60 bg-linen/50 px-6 py-4">
            <div class="flex items-center gap-3">
              <button
                v-if="!isFirst"
                type="button"
                @click="prevStep"
                class="text-xs text-warm-gray hover:text-charcoal transition-colors cursor-pointer"
              >
                {{ t('guide.modalPrev') }}
              </button>
              <button
                v-else
                type="button"
                @click="closeModal"
                class="text-xs text-warm-gray hover:text-charcoal transition-colors cursor-pointer"
              >
                {{ t('guide.modalSkip') }}
              </button>

              <span aria-hidden="true" class="text-clay">·</span>

              <button
                type="button"
                @click="openFullGuide"
                class="text-xs text-warm-gray hover:text-terracotta underline underline-offset-4 transition-colors cursor-pointer"
              >
                {{ t('guide.modalFullGuide') }}
              </button>
            </div>

            <button
              type="button"
              @click="nextStep"
              class="inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-xs font-medium tracking-wide transition-colors cursor-pointer"
              :class="
                isLast
                  ? 'bg-terracotta hover:bg-copper text-cream'
                  : 'bg-charcoal hover:bg-charcoal/85 text-cream'
              "
            >
              <span>{{ isLast ? t('guide.modalStartUpload') : t('guide.modalNext') }}</span>
              <span aria-hidden="true">→</span>
            </button>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.guide-modal-enter-active,
.guide-modal-leave-active {
  transition: opacity 0.22s ease;
}
.guide-modal-enter-from,
.guide-modal-leave-to {
  opacity: 0;
}
</style>
