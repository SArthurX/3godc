<script setup>
import { ref, watch, onMounted, onUnmounted } from 'vue'
import GcodePreview from './GcodePreview.vue'
import { useI18n } from '../composables/useI18n.js'

const { t } = useI18n()

const props = defineProps({
  open: { type: Boolean, default: false },
  jobId: { type: String, default: '' },
  title: { type: String, default: '' },
  subtitle: { type: String, default: '' },
  buildVolume: { type: Object, default: null },
  filamentColor: { type: String, default: '' },
})

const emit = defineEmits(['close'])

const gcodePreviewRef = ref(null)

function closeModal() {
  emit('close')
}

function handleKeydown(event) {
  if (event.key === 'Escape' && props.open) {
    closeModal()
  }
}

watch(
  () => props.open,
  (isOpen) => {
    if (typeof document === 'undefined') return
    document.body.style.overflow = isOpen ? 'hidden' : ''
  }
)

onMounted(() => {
  if (typeof window !== 'undefined') {
    window.addEventListener('keydown', handleKeydown)
  }
})

onUnmounted(() => {
  if (typeof window !== 'undefined') {
    window.removeEventListener('keydown', handleKeydown)
  }
  if (typeof document !== 'undefined') {
    document.body.style.overflow = ''
  }
})
</script>

<template>
  <Teleport to="body">
    <Transition
      enter-active-class="transition duration-150 ease-out"
      enter-from-class="opacity-0"
      enter-to-class="opacity-100"
      leave-active-class="transition duration-100 ease-in"
      leave-from-class="opacity-100"
      leave-to-class="opacity-0"
    >
      <div
        v-if="open && jobId"
        class="fixed inset-0 z-[80] bg-charcoal/60 backdrop-blur-[2px] flex items-center justify-center p-3 sm:p-6"
        @click.self="closeModal"
      >
        <div class="w-full max-w-4xl bg-linen border border-clay rounded-xl shadow-2xl overflow-hidden flex flex-col">
          <!-- 彈窗頂部列 -->
          <div class="px-5 py-3.5 border-b border-clay/70 bg-cream/90 flex flex-wrap items-center justify-between gap-3">
            <div class="min-w-0">
              <span class="text-[10px] tracking-[0.2em] uppercase text-terracotta block">
                {{ t('order.gcodeModalEyebrow') }}
              </span>
              <div class="flex flex-wrap items-baseline gap-x-3 gap-y-0.5">
                <h3 class="font-heading text-base sm:text-lg text-charcoal font-medium truncate">
                  {{ title || t('order.gcodeModalDefaultTitle', { jobId }) }}
                </h3>
                <span v-if="subtitle" class="text-xs text-warm-gray truncate">
                  {{ subtitle }}
                </span>
              </div>
            </div>

            <div class="flex items-center gap-2 shrink-0">
              <button
                type="button"
                @click="gcodePreviewRef?.resetCamera()"
                class="px-3 py-1.5 rounded border border-clay bg-linen hover:border-terracotta text-xs text-charcoal cursor-pointer transition-colors"
              >
                {{ t('order.gcodeResetView') }}
              </button>
              <button
                type="button"
                @click="closeModal"
                class="px-3 py-1.5 rounded bg-charcoal text-cream hover:bg-black text-xs cursor-pointer transition-colors"
              >
                {{ t('order.gcodeClose') }}
              </button>
            </div>
          </div>

          <!-- 3D 切片過程互動視窗 -->
          <div class="p-3 sm:p-4 bg-linen">
            <div class="h-[66vh] min-h-[420px] max-h-[680px]">
              <GcodePreview
                ref="gcodePreviewRef"
                :job-id="jobId"
                :build-volume="buildVolume"
                :filament-color="filamentColor"
                :active="open"
                :standalone="true"
              />
            </div>
            <div class="mt-2.5 px-1 flex flex-wrap items-center justify-between gap-2 text-[11px] text-warm-gray">
              <span>{{ t('order.gcodeControlsHint') }}</span>
              <span class="font-mono text-[10px] text-light-gray">{{ jobId }}.gcode</span>
            </div>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>
