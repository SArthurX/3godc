<script setup>
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import { useI18n } from '../composables/useI18n.js'

const { t, isEnglish } = useI18n()

const props = defineProps({
  modelValue: {
    type: Object,
    default: null,
  },
  selectedStore: {
    type: Object,
    default: null,
  },
})

const emit = defineEmits(['store-selected', 'update:modelValue'])

// 7-ELEVEN MVP Mock 門市清單
const MOCK_STORES = [
  {
    storeId: '991182',
    storeName: '統一超商 信義門市',
    address: '台北市信義區市府路 45 號 1 樓',
    tag: '信義商圈',
  },
  {
    storeId: '170607',
    storeName: '統一超商 忠孝門市',
    address: '台北市大安區忠孝東路四段 181 號',
    tag: '東區商圈',
  },
  {
    storeId: '131386',
    storeName: '統一超商 南京門市',
    address: '台北市中山區南京東路三段 219 號',
    tag: '南京商圈',
  },
]

const isOpen = ref(false)
const currentStore = ref(null)
const tempSelectedId = ref('')

// 同步外部傳入的 store 資料
watch(
  () => props.modelValue || props.selectedStore,
  (val) => {
    if (val && val.storeId) {
      currentStore.value = val
      tempSelectedId.value = val.storeId
    } else {
      currentStore.value = null
      tempSelectedId.value = ''
    }
  },
  { immediate: true, deep: true }
)

function getStoreAddress(id) {
  if (currentStore.value && (currentStore.value.storeAddress || currentStore.value.address)) {
    return currentStore.value.storeAddress || currentStore.value.address
  }
  const store = MOCK_STORES.find((s) => s.storeId === id)
  return store ? store.address : t('store.defaultAddressNote')
}

const isMapLoading = ref(false)
let expectedCallbackOrigin = ''

function isMobileDevice() {
  if (typeof window === 'undefined') return false
  const ua = navigator.userAgent || ''
  return /Android|iPhone|iPad|iPod|Mobile|Line\//i.test(ua) || window.matchMedia('(max-width: 768px)').matches
}

async function openModal() {
  // 詢問後端是否已啟用真實超商電子地圖 (如 LOGISTICS_PROVIDER=ecpay)
  isMapLoading.value = true
  const mobile = isMobileDevice()
  try {
    const resp = await fetch('/api/v1/commerce/logistics/map', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CloudPrint-Client': '1',
      },
      body: JSON.stringify({
        sub_type: 'UNIMARTC2C',
        is_collection: 'N',
        device: mobile ? '1' : '0',
        return_path: window.location.pathname || '/checkout',
      }),
    })
    if (resp.ok) {
      const data = await resp.json()
      if (data && data.action === 'form_post' && data.map_url && data.fields) {
        if (data.callback_origin && data.callback_origin !== '*') {
          expectedCallbackOrigin = data.callback_origin
        }

        const popupName = 'CloudPrintCVSMap'
        let targetName = '_self'
        if (!mobile) {
          const w = 960
          const h = 680
          const left = Math.max(0, (window.screen.width - w) / 2)
          const top = Math.max(0, (window.screen.height - h) / 2)
          const popup = window.open(
            '',
            popupName,
            `width=${w},height=${h},left=${left},top=${top},scrollbars=yes,resizable=yes`
          )
          if (popup) targetName = popupName
        }

        const form = document.createElement('form')
        form.method = 'POST'
        form.action = data.map_url
        form.target = targetName
        form.style.display = 'none'
        for (const [k, v] of Object.entries(data.fields)) {
          const input = document.createElement('input')
          input.type = 'hidden'
          input.name = k
          input.value = String(v ?? '')
          form.appendChild(input)
        }
        document.body.appendChild(form)
        form.submit()
        document.body.removeChild(form)
        isMapLoading.value = false
        return
      }
    }
  } catch (e) {
    console.warn('呼叫電子地圖 API 失敗，降級使用內建門市選擇器:', e)
  }
  isMapLoading.value = false
  tempSelectedId.value = currentStore.value ? currentStore.value.storeId : MOCK_STORES[0].storeId
  isOpen.value = true
}

function applySelectedStore(rawStore) {
  if (!rawStore || !rawStore.storeId) return
  const payload = {
    storeId: String(rawStore.storeId),
    storeName: String(rawStore.storeName || ''),
    storeAddress: String(rawStore.storeAddress || rawStore.address || ''),
  }
  currentStore.value = payload
  emit('store-selected', payload)
  emit('update:modelValue', payload)
}

function handleMapPostMessage(event) {
  if (
    expectedCallbackOrigin &&
    event.origin !== expectedCallbackOrigin &&
    event.origin !== window.location.origin
  ) {
    return
  }
  const data = event?.data
  if (data && data.type === 'CLOUDPRINT_CVS_STORE_SELECTED' && data.store?.storeId) {
    applySelectedStore(data.store)
  }
}

function closeModal() {
  isOpen.value = false
}

function handleSelectStore(storeId) {
  tempSelectedId.value = storeId
}

function handleConfirm() {
  const store = MOCK_STORES.find((s) => s.storeId === tempSelectedId.value)
  if (!store) return

  const payload = {
    storeId: store.storeId,
    storeName: store.storeName,
    storeAddress: store.address,
  }

  currentStore.value = payload
  emit('store-selected', payload)
  emit('update:modelValue', payload)
  closeModal()
}

// 支援 ESC 鍵關閉 Modal
function handleKeydown(e) {
  if (e.key === 'Escape' && isOpen.value) {
    closeModal()
  }
}

onMounted(() => {
  window.addEventListener('keydown', handleKeydown)
  window.addEventListener('message', handleMapPostMessage)

  // 1. 優先讀取行動版同頁跳轉回來的 URL fragment (#cvs_store=...)
  try {
    const rawHash = (window.location.hash || '').replace(/^#/, '')
    if (rawHash.startsWith('cvs_store=')) {
      const parsed = JSON.parse(decodeURIComponent(rawHash.slice('cvs_store='.length)))
      if (parsed && parsed.storeId) {
        applySelectedStore(parsed)
      }
      window.history.replaceState(null, '', window.location.pathname + window.location.search)
    }
  } catch (_) {}

  // 2. 同源備援讀取 localStorage
  try {
    const saved = localStorage.getItem('cloudprint_selected_cvs_store')
    if (saved && !currentStore.value) {
      const parsed = JSON.parse(saved)
      if (parsed && parsed.storeId) {
        applySelectedStore(parsed)
      }
      localStorage.removeItem('cloudprint_selected_cvs_store')
    }
  } catch (_) {}
})

onUnmounted(() => {
  window.removeEventListener('keydown', handleKeydown)
  window.removeEventListener('message', handleMapPostMessage)
})
</script>

<template>
  <div class="store-selector font-body">
    <!-- 未選擇門市：顯示選擇取貨門市按鈕 -->
    <button
      v-if="!currentStore"
      type="button"
      @click="openModal"
      class="w-full inline-flex items-center justify-between border border-clay text-charcoal hover:bg-oatmeal rounded px-4 py-3 text-sm tracking-[0.1em] transition-all duration-300 group cursor-pointer"
    >
      <span class="inline-flex items-center gap-2.5">
        <!-- 門市/地標圖示 -->
        <svg
          class="w-4 h-4 text-warm-gray group-hover:text-terracotta transition-colors duration-300 shrink-0"
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          stroke-width="1.5"
        >
          <path
            stroke-linecap="round"
            stroke-linejoin="round"
            d="M13.5 21v-7.5a.75.75 0 0 1 .75-.75h3a.75.75 0 0 1 .75.75V21m-4.5 0H2.25A2.25 2.25 0 0 1 0 18.75V10.5M18 21h3.75A2.25 2.25 0 0 0 24 18.75V10.5M3 10.5 12 3l9 7.5M3 10.5v8.25m18-8.25v8.25"
          />
        </svg>
        <span class="font-normal text-charcoal">{{ t('store.selectStore') }}</span>
      </span>
      <span class="text-xs text-warm-gray group-hover:text-terracotta tracking-wider flex items-center gap-1 transition-colors duration-300">
        <span>{{ t('store.choose711') }}</span>
        <span class="transition-transform duration-300 group-hover:translate-x-0.5">→</span>
      </span>
    </button>

    <!-- 已選擇門市：顯示選定門市卡片與綠色勾選圖示 -->
    <div
      v-else
      class="border border-clay bg-cream rounded p-3.5 sm:p-4 flex flex-wrap sm:flex-nowrap items-center justify-between gap-3 sm:gap-4 transition-all duration-300"
    >
      <div class="flex items-start gap-3 min-w-0">
        <!-- 綠色勾選圖示 (Sage) -->
        <div class="w-6 h-6 rounded-full bg-sage/15 text-sage flex items-center justify-center shrink-0 mt-0.5">
          <svg class="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2.5">
            <path stroke-linecap="round" stroke-linejoin="round" d="M4.5 12.75l6 6 9-13.5" />
          </svg>
        </div>

        <div class="min-w-0">
          <div class="flex flex-wrap items-center gap-2">
            <span class="font-medium text-charcoal text-sm font-body">
              {{ currentStore.storeName }}
            </span>
            <span class="text-[11px] tracking-wider uppercase text-warm-gray bg-oatmeal px-2 py-0.5 rounded border border-clay/60">
              {{ t('store.storeIdBadge', { id: currentStore.storeId }) }}
            </span>
          </div>
          <p class="text-xs text-warm-gray mt-1 truncate">
            {{ getStoreAddress(currentStore.storeId) }}
          </p>
        </div>
      </div>

      <!-- 變更門市按鈕 -->
      <button
        type="button"
        @click="openModal"
        class="text-xs text-warm-gray hover:text-terracotta underline underline-offset-4 tracking-wider shrink-0 transition-colors py-1 px-1 cursor-pointer font-light"
      >
        {{ t('store.changeStore') }}
      </button>
    </div>

    <p v-if="isEnglish" class="mt-1.5 text-[11px] text-warm-gray/85 font-light">
      {{ t('store.mapLanguageNote') }}
    </p>

    <!-- ── 7-11 門市選擇彈窗 (Modal Overlay) ────────────────── -->
    <Teleport to="body">
      <div
        v-if="isOpen"
        class="fixed inset-0 z-50 flex items-center justify-center p-3 sm:p-4"
      >
        <!-- 背景遮罩 (Backdrop) -->
        <div
          class="fixed inset-0 bg-charcoal/20 backdrop-blur-sm transition-opacity duration-300"
          @click="closeModal"
        ></div>

        <!-- 彈窗本體 (Modal Card) -->
        <div
          class="relative w-full max-w-lg max-h-[90dvh] overflow-y-auto bg-cream border border-clay rounded-lg shadow-lg p-4 sm:p-8 z-10 animate-fade-in font-body"
          role="dialog"
          aria-modal="true"
          aria-labelledby="modal-title"
        >
          <!-- 頂部標題與關閉按鈕 -->
          <div class="flex items-start justify-between gap-3 pb-3 sm:pb-4 border-b border-clay/60 mb-4 sm:mb-6">
            <div class="min-w-0">
              <div class="flex items-center gap-2">
                <span class="w-2 h-2 rounded-full bg-terracotta shrink-0"></span>
                <h3 id="modal-title" class="font-heading text-lg sm:text-2xl text-charcoal font-medium">
                  {{ t('store.modalTitle') }}
                </h3>
              </div>
              <p class="text-xs text-warm-gray tracking-wider mt-1.5 font-light">
                {{ t('store.modalDemoSubtitle') }}
              </p>
            </div>

            <button
              type="button"
              @click="closeModal"
              class="w-8 h-8 rounded-full border border-clay/60 text-warm-gray hover:text-charcoal hover:border-charcoal flex items-center justify-center transition-colors duration-200 cursor-pointer shrink-0"
              :aria-label="t('common.close')"
            >
              <svg class="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
                <path stroke-linecap="round" stroke-linejoin="round" d="M6 18L18 6M6 6l12 12" />
              </svg>
            </button>
          </div>

          <!-- 門市清單（單選列） -->
          <div class="space-y-2.5 sm:space-y-3 mb-5 sm:mb-8">
            <div
              v-for="store in MOCK_STORES"
              :key="store.storeId"
              @click="handleSelectStore(store.storeId)"
              class="border rounded-lg p-3 sm:p-4 transition-all duration-200 cursor-pointer flex items-center justify-between gap-3 sm:gap-4"
              :class="tempSelectedId === store.storeId
                ? 'border-terracotta bg-linen/70 shadow-xs'
                : 'border-clay/80 hover:bg-oatmeal/60 hover:border-clay'"
            >
              <!-- 門市資訊 -->
              <div class="flex items-start gap-3.5 min-w-0">
                <!-- Radio 圓圈 -->
                <div class="mt-0.5 shrink-0">
                  <div
                    class="w-4 h-4 rounded-full border flex items-center justify-center transition-colors"
                    :class="tempSelectedId === store.storeId ? 'border-terracotta bg-cream' : 'border-stone'"
                  >
                    <div
                      v-if="tempSelectedId === store.storeId"
                      class="w-2 h-2 rounded-full bg-terracotta"
                    ></div>
                  </div>
                </div>

                <div class="min-w-0">
                  <div class="flex items-center gap-2 flex-wrap">
                    <span class="text-sm font-medium text-charcoal">
                      {{ store.storeName }}
                    </span>
                    <span class="text-[10px] tracking-wider text-warm-gray bg-cream/80 px-1.5 py-0.5 rounded border border-clay/60">
                      {{ store.tag }}
                    </span>
                  </div>
                  <p class="text-xs text-warm-gray mt-1 break-words">
                    {{ store.address }}
                  </p>
                  <p class="text-[11px] text-light-gray mt-0.5 tracking-wide">
                    {{ t('store.storeCodeLabel', { id: store.storeId }) }}
                  </p>
                </div>
              </div>

              <!-- 標記已選中 -->
              <div v-if="tempSelectedId === store.storeId" class="shrink-0 text-terracotta">
                <span class="text-xs tracking-wider font-light">{{ t('store.selectedTag') }}</span>
              </div>
            </div>
          </div>

          <!-- 底部操作按鈕 -->
          <div class="flex flex-col-reverse sm:flex-row sm:items-center sm:justify-end gap-2.5 sm:gap-3 pt-4 border-t border-clay/60">
            <button
              type="button"
              @click="closeModal"
              class="w-full sm:w-auto border border-clay text-warm-gray hover:text-charcoal hover:bg-oatmeal rounded px-5 py-2.5 text-xs tracking-[0.1em] transition-colors duration-200 cursor-pointer"
            >
              {{ t('common.cancel') }}
            </button>
            <button
              type="button"
              @click="handleConfirm"
              :disabled="!tempSelectedId"
              class="w-full sm:w-auto bg-terracotta text-cream hover:bg-copper rounded px-6 py-2.5 text-xs tracking-[0.1em] uppercase font-body font-normal transition-colors duration-200 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed shadow-xs"
            >
              {{ t('store.confirmSelection') }}
            </button>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>
