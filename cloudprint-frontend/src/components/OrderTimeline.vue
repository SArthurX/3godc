<script setup>
import { computed } from 'vue'
import { useI18n } from '../composables/useI18n.js'

const { t } = useI18n()

const props = defineProps({
  status: {
    type: String,
    default: 'printing',
    validator: (val) =>
      ['pending_payment', 'payment_failed', 'failed', 'cancelled', 'queued', 'heating', 'printing', 'completed', 'shipped'].includes(val),
  },
  progress: {
    type: Number,
    default: 0,
  },
  queuePosition: {
    type: Number,
    default: 0,
  },
  nozzleTarget: {
    type: Number,
    default: 205,
  },
  bedTarget: {
    type: Number,
    default: 60,
  },
  paymentError: {
    type: String,
    default: '',
  },
})

const steps = computed(() => [
  {
    key: 'queued',
    label: t('timeline.stepQueuedLabel'),
    sublabel: t('timeline.stepQueuedSublabel'),
    icon: 'clock',
  },
  {
    key: 'heating',
    label: t('timeline.stepHeatingLabel'),
    sublabel: t('timeline.stepHeatingSublabel'),
    icon: 'flame',
  },
  {
    key: 'printing',
    label: t('timeline.stepPrintingLabel'),
    sublabel: t('timeline.stepPrintingSublabel'),
    icon: 'printer',
  },
  {
    key: 'completed',
    label: t('timeline.stepCompletedLabel'),
    sublabel: t('timeline.stepCompletedSublabel'),
    icon: 'check',
  },
  {
    key: 'shipped',
    label: t('timeline.stepShippedLabel'),
    sublabel: t('timeline.stepShippedSublabel'),
    icon: 'truck',
  },
])

const isBlockedStatus = computed(() =>
  ['pending_payment', 'payment_failed', 'failed', 'cancelled'].includes(props.status)
)

const blockedMeta = computed(() => {
  switch (props.status) {
    case 'pending_payment':
      return {
        label: t('timeline.blockedPendingLabel'),
        title: t('timeline.blockedPendingTitle'),
        message: t('timeline.blockedPendingMsg'),
        isError: false,
      }
    case 'payment_failed':
      return {
        label: t('timeline.blockedPayFailLabel'),
        title: t('timeline.blockedPayFailTitle'),
        message: props.paymentError
          ? t('timeline.blockedPayFailMsgWithError', { error: props.paymentError })
          : t('timeline.blockedPayFailMsg'),
        isError: true,
      }
    case 'failed':
      return {
        label: t('timeline.blockedFailedLabel'),
        title: t('timeline.blockedFailedTitle'),
        message: props.paymentError || t('timeline.blockedFailedMsg'),
        isError: true,
      }
    case 'cancelled':
      return {
        label: t('timeline.blockedCancelledLabel'),
        title: t('timeline.blockedCancelledTitle'),
        message: props.paymentError || t('timeline.blockedCancelledMsg'),
        isError: true,
      }
    default:
      return null
  }
})

const currentIndex = computed(() => {
  if (isBlockedStatus.value) return -1
  const idx = steps.value.findIndex((s) => s.key === props.status)
  return idx !== -1 ? idx : 0
})

function getNodeState(index) {
  if (currentIndex.value === -1) return 'pending'
  if (index < currentIndex.value) return 'completed'
  if (index === currentIndex.value) return 'active'
  return 'pending'
}

const currentStepObj = computed(() => steps.value[currentIndex.value] || steps.value[0])
const statusLabel = computed(() => blockedMeta.value?.label || currentStepObj.value.label)
</script>

<template>
  <div class="bg-linen border border-clay rounded-lg p-6 sm:p-8">
    <!-- Header -->
    <div class="flex items-center justify-between pb-6 border-b border-clay/60 mb-6">
      <div>
        <p class="text-xs tracking-[0.15em] uppercase text-warm-gray mb-1">{{ t('timeline.eyebrow') }}</p>
        <h3 class="font-heading text-xl text-charcoal font-medium">{{ t('timeline.title') }}</h3>
      </div>
      <div
        class="inline-flex items-center gap-2 px-3 py-1 rounded-full text-xs font-body tracking-wider border"
        :class="
          blockedMeta?.isError
            ? 'bg-rose/10 border-rose/30 text-rose'
            : 'bg-cream border-clay text-charcoal'
        "
      >
        <span
          class="w-1.5 h-1.5 rounded-full transition-colors duration-300"
          :class="
            blockedMeta?.isError
              ? 'bg-rose'
              : props.status === 'completed' || props.status === 'shipped'
                ? 'bg-sage'
                : 'bg-terracotta animate-pulse'
          "
        ></span>
        <span>{{ statusLabel }}</span>
      </div>
    </div>

    <!-- Pending / Failed / Cancelled Alert Banner -->
    <div
      v-if="blockedMeta"
      class="mb-6 p-4 rounded-lg border text-xs leading-relaxed"
      :class="
        blockedMeta.isError
          ? 'bg-rose/10 border-rose/30 text-rose'
          : 'bg-cream border-terracotta/40 text-charcoal'
      "
    >
      <p class="font-medium mb-1">{{ blockedMeta.title }}</p>
      <p class="opacity-90">{{ blockedMeta.message }}</p>
      <router-link
        v-if="blockedMeta.isError"
        to="/"
        class="inline-block mt-3 px-3 py-1.5 rounded bg-terracotta text-cream hover:bg-copper transition-colors text-[11px] tracking-wider"
      >
        {{ t('timeline.reorderBtn') }}
      </router-link>
    </div>

    <!-- Timeline List -->
    <div class="relative">
      <div
        v-for="(step, idx) in steps"
        :key="step.key"
        class="relative flex gap-4 group transition-all duration-300"
      >
        <!-- Left Axis: Node Circle + Connecting Line -->
        <div class="flex flex-col items-center shrink-0">
          <!-- Node Circle (24px = w-6 h-6) -->
          <div
            class="w-6 h-6 rounded-full flex items-center justify-center transition-all duration-500 z-10"
            :class="{
              'bg-terracotta text-cream ring-4 ring-terracotta/20 animate-pulse shadow-sm': getNodeState(idx) === 'active',
              'bg-sage text-cream shadow-xs': getNodeState(idx) === 'completed',
              'bg-oatmeal border border-clay text-stone': getNodeState(idx) === 'pending',
            }"
          >
            <!-- Checkmark for completed -->
            <svg
              v-if="getNodeState(idx) === 'completed'"
              class="w-3.5 h-3.5"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2.2"
              stroke-linecap="round"
              stroke-linejoin="round"
            >
              <polyline points="20 6 9 17 4 12" />
            </svg>

            <!-- Original Icon when active or pending -->
            <template v-else>
              <!-- 1. Clock (queued) -->
              <svg
                v-if="step.icon === 'clock'"
                class="w-3.5 h-3.5"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.6"
                stroke-linecap="round"
                stroke-linejoin="round"
              >
                <circle cx="12" cy="12" r="9" />
                <polyline points="12 7 12 12 15 14" />
              </svg>

              <!-- 2. Flame (heating) -->
              <svg
                v-else-if="step.icon === 'flame'"
                class="w-3.5 h-3.5"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.6"
                stroke-linecap="round"
                stroke-linejoin="round"
              >
                <path d="M8.5 14.5A3.5 3.5 0 0 0 12 18a3.5 3.5 0 0 0 3.5-3.5c0-2-1.5-3.5-2.5-4.5C12 9 10 7.5 10 5c0 0-4 4-4 8a6 6 0 0 0 12 0c0-5-3-8.5-5-10-1 2-2 3.5-3.5 4.5A5.5 5.5 0 0 0 8.5 14.5z" />
              </svg>

              <!-- 3. Printer (printing) -->
              <svg
                v-else-if="step.icon === 'printer'"
                class="w-3.5 h-3.5"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.6"
                stroke-linecap="round"
                stroke-linejoin="round"
              >
                <path d="M6 9V3h12v6" />
                <rect x="6" y="15" width="12" height="6" rx="1" />
                <path d="M4 11h16a2 2 0 0 1 2 2v4a2 2 0 0 1-2 2h-2" />
                <path d="M6 19H4a2 2 0 0 1-2-2v-4a2 2 0 0 1 2-2h2" />
                <circle cx="18" cy="14" r="0.8" fill="currentColor" />
              </svg>

              <!-- 4. Check (completed icon when not finished) -->
              <svg
                v-else-if="step.icon === 'check'"
                class="w-3.5 h-3.5"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.8"
                stroke-linecap="round"
                stroke-linejoin="round"
              >
                <polyline points="20 6 9 17 4 12" />
              </svg>

              <!-- 5. Truck / Package (shipped) -->
              <svg
                v-else-if="step.icon === 'truck'"
                class="w-3.5 h-3.5"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.6"
                stroke-linecap="round"
                stroke-linejoin="round"
              >
                <rect x="2" y="4" width="13" height="11" rx="1" />
                <path d="M15 8h4.5l3.5 4v3h-8V8z" />
                <circle cx="6.5" cy="18" r="2" />
                <circle cx="18.5" cy="18" r="2" />
              </svg>
            </template>
          </div>

          <!-- Connecting Line (hidden for last node) -->
          <div
            v-if="idx < steps.length - 1"
            class="w-0.5 flex-1 my-1 min-h-[44px] transition-all duration-500"
            :class="{
              'bg-sage': idx < currentIndex,
              'border-l border-dashed border-clay': idx >= currentIndex,
            }"
          ></div>
        </div>

        <!-- Right Content -->
        <div
          class="flex-1 pb-7"
          :class="{ 'pb-1': idx === steps.length - 1 }"
        >
          <!-- Title & Tag -->
          <div class="flex items-center gap-3">
            <h4
              class="text-sm tracking-wide transition-colors duration-300"
              :class="{
                'font-medium text-charcoal': getNodeState(idx) === 'active' || getNodeState(idx) === 'completed',
                'text-light-gray font-light': getNodeState(idx) === 'pending',
              }"
            >
              {{ step.label }}
            </h4>
            <span
              v-if="getNodeState(idx) === 'completed'"
              class="text-[10px] tracking-widest uppercase text-sage font-medium"
            >
              {{ t('timeline.stepDone') }}
            </span>
            <span
              v-else-if="getNodeState(idx) === 'active'"
              class="text-[10px] tracking-widest uppercase text-terracotta font-medium"
            >
              {{ t('timeline.stepActive') }}
            </span>
          </div>

          <!-- Sublabel / Detail text -->
          <p
            class="text-xs mt-1 transition-colors duration-300 leading-relaxed"
            :class="{
              'text-warm-gray': getNodeState(idx) === 'active',
              'text-light-gray': getNodeState(idx) === 'completed',
              'text-light-gray/60': getNodeState(idx) === 'pending',
            }"
          >
            {{ step.sublabel }}
          </p>

          <!-- Special State: Queued Detail -->
          <div
            v-if="step.key === 'queued' && props.status === 'queued'"
            class="mt-3 inline-flex items-center gap-2 px-3 py-1.5 rounded bg-cream border border-clay/70 text-xs text-charcoal shadow-2xs"
          >
            <span class="w-1.5 h-1.5 rounded-full bg-terracotta animate-ping"></span>
            <span>{{ t('timeline.queuePrefix') }}<strong class="text-terracotta font-medium">{{ queuePosition }}</strong>{{ t('timeline.queueSuffix') }}</span>
          </div>

          <!-- Special State: Heating Detail -->
          <div
            v-if="step.key === 'heating' && props.status === 'heating'"
            class="mt-3 inline-flex items-center gap-2 px-3 py-1.5 rounded bg-cream border border-terracotta/30 text-xs text-charcoal shadow-2xs"
          >
            <span class="w-1.5 h-1.5 rounded-full bg-terracotta animate-pulse"></span>
            <span>
              {{ t('timeline.heatingStatus') }}
              <template v-if="nozzleTarget > 0 || bedTarget > 0">
                {{ t('timeline.heatingTargets', { nozzle: nozzleTarget, bed: bedTarget }) }}
              </template>
            </span>
          </div>

          <!-- Special State: Printing Progress Bar -->
          <div
            v-if="step.key === 'printing' && props.status === 'printing'"
            class="mt-3.5 w-full max-w-sm"
          >
            <div class="flex items-center justify-between text-xs text-warm-gray mb-1.5">
              <span class="tracking-wider">{{ t('timeline.printingProgressLabel') }}</span>
              <span class="font-heading text-sm text-terracotta font-medium tracking-wide">
                {{ Math.round(progress) }}%
              </span>
            </div>
            <!-- Progress Bar: terracotta fill, clay bg, rounded-full -->
            <div class="h-2 w-full bg-clay/60 rounded-full overflow-hidden p-0.5">
              <div
                class="h-full bg-terracotta rounded-full transition-all duration-500 ease-out"
                :style="{ width: `${Math.min(100, Math.max(0, progress))}%` }"
              ></div>
            </div>
            <div class="flex items-center justify-between mt-1 text-[11px] text-light-gray">
              <span>{{ t('timeline.layerHeightTag') }}</span>
              <span>{{ t('timeline.precisionTag') }}</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
