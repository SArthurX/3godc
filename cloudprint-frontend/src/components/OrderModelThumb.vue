<script setup>
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import { getGcodeThumbnail } from '../utils/gcodeThumbnail.js'
import { useI18n } from '../composables/useI18n.js'

const { t } = useI18n()

const props = defineProps({
  jobId: { type: String, default: '' },
  title: { type: String, default: '' },
  subtitle: { type: String, default: '' },
  size: { type: String, default: 'md' }, // 'sm' | 'md'
  buildVolume: { type: Object, default: null },
  filamentColor: { type: String, default: '' },
})

const emit = defineEmits(['open'])

const rootEl = ref(null)
const thumbUrl = ref('')
const loading = ref(false)
const failed = ref(false)
const isVisible = ref(false)

// 懸浮放大卡片座標（Teleport 至 body 避免被父容器 overflow-hidden 裁切）
const hoverOpen = ref(false)
const popoverStyle = ref({})

let observer = null
let activeRequestToken = 0

const sizeClass = computed(() => (props.size === 'sm' ? 'w-14 h-14' : 'w-16 h-16'))

async function loadThumb() {
  const id = String(props.jobId || '').trim()
  if (!id) {
    thumbUrl.value = ''
    loading.value = false
    failed.value = false
    return
  }
  const token = ++activeRequestToken
  loading.value = true
  failed.value = false
  const url = await getGcodeThumbnail(id, {
    buildVolume: props.buildVolume,
    filamentColor: props.filamentColor,
  })
  if (token !== activeRequestToken) return
  loading.value = false
  if (url) {
    thumbUrl.value = url
  } else {
    thumbUrl.value = ''
    failed.value = true
  }
}

watch(
  [() => props.jobId, () => props.filamentColor, isVisible],
  ([id, _color, visible]) => {
    if (id && visible) {
      loadThumb()
    } else if (!id) {
      thumbUrl.value = ''
      loading.value = false
      failed.value = false
    }
  },
  { immediate: true }
)

function updatePopoverPosition() {
  if (!rootEl.value || typeof window === 'undefined') return
  const rect = rootEl.value.getBoundingClientRect()
  const cardW = window.innerWidth < 640 ? 256 : 288
  const cardH = window.innerWidth < 640 ? 296 : 332
  const gap = 12
  const pad = 12

  let left = rect.right + gap
  if (left + cardW > window.innerWidth - pad) {
    left = rect.left - gap - cardW
  }
  if (left < pad) {
    left = Math.max(pad, Math.min(rect.left, window.innerWidth - cardW - pad))
  }

  let top = rect.top - 12
  if (top + cardH > window.innerHeight - pad) {
    top = window.innerHeight - cardH - pad
  }
  if (top < pad) {
    top = pad
  }

  popoverStyle.value = {
    left: `${Math.round(left)}px`,
    top: `${Math.round(top)}px`,
  }
}

function onMouseEnter() {
  if (!thumbUrl.value) return
  // 觸控裝置不觸發懸浮放大（直接點擊開啟 3D 彈窗）
  if (typeof window !== 'undefined' && window.matchMedia && !window.matchMedia('(hover: hover)').matches) {
    return
  }
  updatePopoverPosition()
  hoverOpen.value = true
}

function onMouseLeave() {
  hoverOpen.value = false
}

function handleClick() {
  if (!props.jobId) return
  hoverOpen.value = false
  emit('open')
}

function handleScrollOrResize() {
  if (hoverOpen.value) hoverOpen.value = false
}

onMounted(() => {
  if (typeof window !== 'undefined') {
    window.addEventListener('scroll', handleScrollOrResize, true)
    window.addEventListener('resize', handleScrollOrResize)
  }
  if (typeof IntersectionObserver !== 'undefined' && rootEl.value) {
    observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          isVisible.value = true
          observer?.disconnect()
          observer = null
        }
      },
      { rootMargin: '160px' }
    )
    observer.observe(rootEl.value)
  } else {
    isVisible.value = true
  }
})

onUnmounted(() => {
  activeRequestToken++
  observer?.disconnect()
  observer = null
  if (typeof window !== 'undefined') {
    window.removeEventListener('scroll', handleScrollOrResize, true)
    window.removeEventListener('resize', handleScrollOrResize)
  }
})
</script>

<template>
  <div
    ref="rootEl"
    class="relative shrink-0 group/thumb"
    @mouseenter="onMouseEnter"
    @mouseleave="onMouseLeave"
  >
    <button
      type="button"
      :disabled="!jobId"
      @click="handleClick"
      :title="jobId ? t('order.thumbTitleOpen') : t('order.thumbTitleNone')"
      class="relative block rounded-lg overflow-hidden border border-clay bg-cream/90 shadow-2xs transition-all duration-200"
      :class="[
        sizeClass,
        jobId
          ? 'cursor-pointer hover:border-terracotta hover:shadow-sm focus:outline-none focus:ring-2 focus:ring-terracotta/30'
          : 'cursor-default opacity-65',
      ]"
    >
      <!-- 已產出 3D 縮圖 -->
      <img
        v-if="thumbUrl"
        :src="thumbUrl"
        :alt="title || t('order.thumbAlt')"
        class="w-full h-full object-cover transition-transform duration-300 group-hover/thumb:scale-115"
      />

      <!-- 載入中骨架 -->
      <div
        v-else-if="loading"
        class="w-full h-full flex flex-col items-center justify-center bg-linen/80 text-warm-gray gap-1 animate-pulse"
      >
        <svg class="w-4 h-4 text-terracotta/70" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.6">
          <path stroke-linecap="round" stroke-linejoin="round" d="m21 7.5-9-5.25L3 7.5m18 0-9 5.25m9-5.25v9l-9 5.25M3 7.5l9 5.25M3 7.5v9l9 5.25m0-9v9" />
        </svg>
        <span class="text-[9px] tracking-wider">3D</span>
      </div>

      <!-- 無縮圖／載入失敗備援 -->
      <div
        v-else
        class="w-full h-full flex flex-col items-center justify-center bg-linen/70 text-warm-gray/80 gap-0.5 px-1 text-center"
      >
        <svg class="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
          <path stroke-linecap="round" stroke-linejoin="round" d="m21 7.5-9-5.25L3 7.5m18 0-9 5.25m9-5.25v9l-9 5.25M3 7.5l9 5.25M3 7.5v9l9 5.25m0-9v9" />
        </svg>
        <span class="text-[9px] leading-tight">{{ failed ? t('order.thumbNoPreview') : '3D' }}</span>
      </div>

      <!-- 懸浮放大鏡＋3D 提示層 -->
      <div
        v-if="jobId"
        class="absolute inset-0 bg-charcoal/25 opacity-0 group-hover/thumb:opacity-100 transition-opacity duration-200 flex items-center justify-center pointer-events-none"
      >
        <span class="w-6 h-6 rounded-full bg-cream/92 text-charcoal shadow-sm flex items-center justify-center">
          <svg class="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2.2">
            <path stroke-linecap="round" stroke-linejoin="round" d="m21 21-5.197-5.197m0 0A7.5 7.5 0 1 0 5.196 5.196a7.5 7.5 0 0 0 10.607 10.607ZM10.5 7.5v6m3-3h-6" />
          </svg>
        </span>
      </div>

      <!-- 右下角極小 3D 標籤 -->
      <span
        v-if="thumbUrl"
        class="absolute bottom-0.5 right-0.5 px-1 py-[1px] rounded bg-charcoal/70 text-cream text-[8px] font-mono leading-none tracking-wider pointer-events-none"
      >
        3D
      </span>
    </button>

    <!-- Printables 風格懸浮放大預覽卡 (Teleport 至 body 防止裁切) -->
    <Teleport to="body">
      <Transition
        enter-active-class="transition duration-150 ease-out"
        enter-from-class="opacity-0 scale-95"
        enter-to-class="opacity-100 scale-100"
        leave-active-class="transition duration-100 ease-in"
        leave-from-class="opacity-100 scale-100"
        leave-to-class="opacity-0 scale-95"
      >
        <div
          v-if="hoverOpen && thumbUrl"
          :style="popoverStyle"
          class="fixed z-[70] pointer-events-none w-64 sm:w-72 p-2 rounded-xl border border-clay/85 bg-cream/96 backdrop-blur-md shadow-2xl"
        >
          <div class="overflow-hidden rounded-lg border border-clay/50 bg-[#F5EFE6] aspect-square">
            <img
              :src="thumbUrl"
              :alt="title || t('order.thumbHoverAlt')"
              class="w-full h-full object-cover scale-105"
            />
          </div>
          <div class="mt-2 px-1 space-y-0.5">
            <div class="flex items-center justify-between gap-2 text-xs">
              <span class="truncate font-medium text-charcoal">{{ title || jobId }}</span>
              <span class="shrink-0 text-[10px] px-1.5 py-0.5 rounded bg-terracotta/12 text-terracotta font-mono">
                {{ t('order.thumbBadge') }}
              </span>
            </div>
            <div class="flex items-center justify-between gap-2 text-[11px] text-warm-gray">
              <span v-if="subtitle" class="truncate">{{ subtitle }}</span>
              <span class="shrink-0 text-terracotta/90 ml-auto">{{ t('order.thumbHoverHint') }}</span>
            </div>
          </div>
        </div>
      </Transition>
    </Teleport>
  </div>
</template>
