<script setup>
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import { usePrintables } from '../composables/usePrintables.js'
import { t, isEnglish, formatApiError } from '../composables/useI18n.js'

const emit = defineEmits(['imported'])

const url = ref('')
const { status, error, errorCode, model, resolve, download, reset } = usePrintables()

function resolvePrintablesErrorText(code, rawMessage) {
  if (!rawMessage && !code) return ''
  if (code === 'INVALID_URL') return t('printables.errorInvalidUrl')
  if (code === 'RATE_LIMIT_EXCEEDED') return t('printables.errorRateLimited')
  if (code === 'SERVER_BUSY') return t('printables.errorServerBusy')
  if (isEnglish.value && String(code || '').startsWith('HTTP_')) {
    if (String(rawMessage || '').includes('下載失敗')) {
      return formatApiError('DOWNLOAD_FAILED', rawMessage)
    }
    return t('printables.errorResolveFailed')
  }
  return formatApiError(code, rawMessage)
}

const displayError = computed(() => resolvePrintablesErrorText(errorCode.value, error.value))

// 這些錯誤代表檔案超限或短暫限流，手動去 Printables 下載也沒幫助，維持原地提示即可
const NO_REDIRECT_CODES = new Set(['FILE_TOO_LARGE', 'RATE_LIMIT_EXCEEDED', 'SERVER_BUSY'])
const REDIRECT_SECONDS = 3

const redirectModal = ref(null) // { url, fileName, reason, countdown }
let redirectTimer = null

function clearRedirectTimer() {
  if (redirectTimer) {
    clearInterval(redirectTimer)
    redirectTimer = null
  }
}

function buildPrintablesFilesUrl(rawUrl) {
  if (!rawUrl) return ''
  try {
    const parsed = new URL(rawUrl.trim())
    const host = parsed.hostname.toLowerCase()
    if (parsed.protocol !== 'https:' || (host !== 'printables.com' && !host.endsWith('.printables.com'))) {
      return ''
    }
    const cleanPath = parsed.pathname.replace(/\/+$/, '')
    const modelMatch = cleanPath.match(/^(\/(?:[a-z]{2}\/)?model\/\d+(?:-[^/]*)?)/i)
    const basePath = modelMatch ? modelMatch[1] : cleanPath.replace(/\/files$/i, '')
    return `${parsed.origin}${basePath}/files`
  } catch {
    return ''
  }
}

function openRedirectPrompt(file) {
  const targetUrl = buildPrintablesFilesUrl(model.value?.url || url.value)
  if (!targetUrl) return
  clearRedirectTimer()
  redirectModal.value = {
    url: targetUrl,
    fileName: file?.name || '',
    reasonCode: errorCode.value || '',
    reasonDetail: error.value || '',
    countdown: REDIRECT_SECONDS,
  }
  redirectTimer = setInterval(() => {
    if (!redirectModal.value) {
      clearRedirectTimer()
      return
    }
    if (redirectModal.value.countdown <= 1) {
      const dest = redirectModal.value.url
      clearRedirectTimer()
      window.location.assign(dest)
      return
    }
    redirectModal.value.countdown -= 1
  }, 1000)
}

const redirectModalReason = computed(() => {
  if (!redirectModal.value) return ''
  const resolved = resolvePrintablesErrorText(redirectModal.value.reasonCode, redirectModal.value.reasonDetail)
  return resolved || t('printables.autoDownloadUnavailable')
})

function goNow() {
  if (!redirectModal.value) return
  const dest = redirectModal.value.url
  clearRedirectTimer()
  window.location.assign(dest)
}

function cancelRedirect() {
  clearRedirectTimer()
  redirectModal.value = null
}

function handleKeydown(event) {
  if (event.key === 'Escape' && redirectModal.value) {
    cancelRedirect()
  }
}

watch(
  () => Boolean(redirectModal.value),
  (open) => {
    if (typeof document === 'undefined') return
    document.body.style.overflow = open ? 'hidden' : ''
  }
)

onMounted(() => {
  window.addEventListener('keydown', handleKeydown)
})

onUnmounted(() => {
  clearRedirectTimer()
  window.removeEventListener('keydown', handleKeydown)
  if (typeof document !== 'undefined') {
    document.body.style.overflow = ''
  }
})

function formatSize(bytes) {
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

async function pick(file) {
  const stl = await download(file)
  if (!stl) {
    if (!NO_REDIRECT_CODES.has(errorCode.value)) {
      openRedirectPrompt(file)
    }
    return
  }
  emit('imported', stl, {
    source: 'printables',
    name: model.value.name,
    author: model.value.author,
    license: model.value.license,
    url: model.value.url,
    thumbnail: file.thumbnail_url || model.value.thumbnail_url,
  })
  reset()
  url.value = ''
}

async function submit() {
  const m = await resolve(url.value)
  if (!m) return
  // 網址指定了檔案（#preview.file.<id>）或只有一個 STL 時直接帶入，不需要再選
  const target = m.files.find((f) => f.id === m.preselected_file_id) || (m.files.length === 1 ? m.files[0] : null)
  if (target) await pick(target)
}

function cancel() {
  cancelRedirect()
  reset()
}
</script>

<template>
  <div class="w-full">
    <div class="flex items-center gap-4 mb-5">
      <span class="flex-1 h-px bg-clay"></span>
      <span class="text-xs tracking-[0.2em] uppercase text-warm-gray">
        {{ t('printables.dividerPrefix') }}<a
          href="https://www.printables.com"
          target="_blank"
          rel="noopener noreferrer"
          class="text-terracotta hover:text-copper underline underline-offset-4 transition-colors"
        >Printables</a>{{ t('printables.dividerSuffix') }}
      </span>
      <span class="flex-1 h-px bg-clay"></span>
    </div>

    <!-- URL 輸入 -->
    <div v-if="status === 'idle' || status === 'resolving'">
      <form class="flex gap-2" @submit.prevent="submit">
        <input
          id="printables-url"
          v-model="url"
          type="url"
          inputmode="url"
          placeholder="printables.com/model/..."
          :disabled="status === 'resolving'"
          :aria-label="t('printables.urlInputAria')"
          class="flex-1 min-w-0 px-4 py-3 rounded-lg border border-clay bg-cream text-sm text-charcoal placeholder:text-light-gray focus:outline-none focus:border-terracotta transition-colors disabled:opacity-60"
        />
        <a
          v-if="status === 'idle' && !url.trim()"
          id="printables-submit"
          href="https://www.printables.com"
          target="_blank"
          rel="noopener noreferrer"
          class="shrink-0 inline-flex items-center gap-1 px-5 py-3 rounded-lg border border-terracotta text-terracotta text-sm tracking-wide hover:bg-terracotta hover:text-cream transition-colors"
        >
          <span>{{ t('printables.visitSiteButton') }}</span>
          <span aria-hidden="true">↗</span>
        </a>
        <button
          v-else
          id="printables-submit"
          type="submit"
          :disabled="status === 'resolving'"
          class="shrink-0 px-5 py-3 rounded-lg border border-terracotta text-terracotta text-sm tracking-wide hover:bg-terracotta hover:text-cream transition-colors disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
        >
          {{ status === 'resolving' ? t('printables.resolving') : t('printables.importButton') }}
        </button>
      </form>
      <p class="mt-2 text-[11px] text-light-gray">
        {{ t('printables.policyNote') }}
      </p>
    </div>

    <!-- 多檔案：讓使用者選擇 -->
    <div v-else class="rounded-lg border border-clay bg-cream/70 p-4">
      <div class="flex items-start justify-between gap-3 mb-3">
        <!-- 縮圖區塊（含官網風格懸浮放大圖） -->
        <div class="relative group/main shrink-0">
          <div class="relative w-14 h-14 rounded-lg overflow-hidden border border-clay shadow-sm cursor-zoom-in bg-linen/50">
            <img
              v-if="model.thumbnail_url"
              :src="model.thumbnail_url"
              :alt="model.name"
              referrerpolicy="no-referrer"
              class="w-full h-full object-cover transition-transform duration-300 group-hover/main:scale-125"
            />
            <!-- 縮圖懸浮放大鏡提示 -->
            <div class="absolute inset-0 bg-charcoal/25 opacity-0 group-hover/main:opacity-100 transition-opacity duration-200 flex items-center justify-center pointer-events-none">
              <span class="w-5 h-5 rounded-full bg-cream/90 text-charcoal shadow-sm flex items-center justify-center">
                <svg class="w-3 h-3" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2.2">
                  <path stroke-linecap="round" stroke-linejoin="round" d="m21 21-5.197-5.197m0 0A7.5 7.5 0 1 0 5.196 5.196a7.5 7.5 0 0 0 10.607 10.607ZM10.5 7.5v6m3-3h-6" />
                </svg>
              </span>
            </div>
          </div>

          <!-- 懸浮放大圖式 (Floating Preview: 框維持原樣，內部圖片拉近放大) -->
          <div
            v-if="model.thumbnail_url"
            class="absolute left-0 top-full mt-2 sm:mt-0 sm:left-full sm:top-0 sm:ml-3 pointer-events-none opacity-0 scale-95 -translate-y-1 sm:translate-y-0 sm:-translate-x-1 group-hover/main:opacity-100 group-hover/main:scale-100 group-hover/main:translate-x-0 group-hover/main:translate-y-0 transition-all duration-200 ease-out z-50 origin-top sm:origin-top-left"
          >
            <div class="w-64 sm:w-72 p-2 rounded-xl border border-clay/80 bg-cream/95 backdrop-blur-md shadow-2xl">
              <div class="overflow-hidden rounded-lg border border-clay/40 bg-linen">
                <img
                  :src="model.thumbnail_url"
                  :alt="model.name"
                  referrerpolicy="no-referrer"
                  class="w-full h-56 sm:h-64 object-cover scale-125 transition-transform duration-300"
                />
              </div>
              <div class="mt-2 px-1 flex items-center justify-between text-xs text-warm-gray">
                <span class="truncate font-medium text-charcoal">{{ model.name }}</span>
                <span class="shrink-0 text-[10px] px-1.5 py-0.5 rounded bg-terracotta/10 text-terracotta uppercase tracking-wider font-mono">Printables</span>
              </div>
            </div>
          </div>
        </div>

        <div class="min-w-0 flex-1">
          <p class="font-heading text-charcoal truncate">{{ model.name }}</p>
          <p class="text-xs text-warm-gray mt-0.5">
            {{ model.author }} · {{ model.license }}
          </p>
        </div>
        <button
          type="button"
          class="shrink-0 text-xs text-warm-gray hover:text-charcoal underline underline-offset-4"
          :disabled="status === 'downloading'"
          @click="cancel"
        >
          {{ t('printables.resetUrl') }}
        </button>
      </div>
      <p class="text-xs text-light-gray mb-2">{{ t('printables.chooseFilePrompt', { count: model.files.length }) }}</p>
      <ul class="space-y-2" role="listbox" :aria-label="t('printables.fileListAria')">
        <li v-for="f in model.files" :key="f.id">
          <button
            type="button"
            role="option"
            :disabled="status === 'downloading'"
            class="w-full flex items-center justify-between gap-3 px-3 py-2.5 rounded border border-clay bg-cream text-left hover:border-terracotta transition-colors disabled:opacity-60 disabled:cursor-wait"
            @click="pick(f)"
          >
            <!-- 檔案縮圖 + 懸浮小放大圖 -->
            <div class="relative group/file shrink-0">
              <div class="relative w-10 h-10 rounded overflow-hidden border border-clay/60 bg-linen/60">
                <img
                  v-if="f.thumbnail_url"
                  :src="f.thumbnail_url"
                  :alt="f.name"
                  loading="lazy"
                  referrerpolicy="no-referrer"
                  class="w-full h-full object-contain transition-transform duration-200 group-hover/file:scale-130"
                />
                <div v-if="f.thumbnail_url" class="absolute inset-0 bg-charcoal/20 opacity-0 group-hover/file:opacity-100 transition-opacity duration-200 flex items-center justify-center pointer-events-none">
                  <svg class="w-3 h-3 text-cream drop-shadow" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2.5">
                    <path stroke-linecap="round" stroke-linejoin="round" d="m21 21-5.197-5.197m0 0A7.5 7.5 0 1 0 5.196 5.196a7.5 7.5 0 0 0 10.607 10.607ZM10.5 7.5v6m3-3h-6" />
                  </svg>
                </div>
              </div>

              <!-- 檔案小懸浮放大預覽圖 (框維持原樣，內部圖片拉近放大) -->
              <div
                v-if="f.thumbnail_url"
                class="absolute left-full top-1/2 -translate-y-1/2 ml-3 pointer-events-none opacity-0 scale-95 group-hover/file:opacity-100 group-hover/file:scale-100 transition-all duration-200 ease-out z-50 origin-left"
              >
                <div class="w-48 p-1.5 rounded-xl border border-clay/80 bg-cream/95 backdrop-blur-md shadow-2xl">
                  <div class="overflow-hidden rounded-lg bg-linen/80 border border-clay/30 flex items-center justify-center">
                    <img
                      :src="f.thumbnail_url"
                      :alt="f.name"
                      referrerpolicy="no-referrer"
                      class="w-full h-44 object-contain scale-135 transition-transform duration-300"
                    />
                  </div>
                  <p class="mt-1 px-1 text-[11px] text-charcoal font-medium truncate">{{ f.name }}</p>
                </div>
              </div>
            </div>

            <span class="flex-1 min-w-0 text-sm text-charcoal truncate">{{ f.name }}</span>
            <span class="shrink-0 text-xs text-warm-gray tabular-nums">{{ formatSize(f.size_bytes) }}</span>
          </button>
        </li>
      </ul>
      <p v-if="status === 'downloading'" class="mt-3 text-xs text-warm-gray flex items-center gap-2">
        <span class="w-3.5 h-3.5 rounded-full border-2 border-clay border-t-terracotta animate-spin"></span>
        {{ t('printables.downloading') }}
      </p>
    </div>

    <p v-if="status === 'downloading' && model?.files.length === 1" class="mt-3 text-xs text-warm-gray flex items-center gap-2">
      <span class="w-3.5 h-3.5 rounded-full border-2 border-clay border-t-terracotta animate-spin"></span>
      {{ t('printables.downloading') }}
    </p>
    <p v-if="displayError" class="mt-3 text-xs text-rose" role="alert">{{ displayError }}</p>

    <!-- 無法自動下載時的提示與自動跳轉彈窗 -->
    <Teleport to="body">
      <div
        v-if="redirectModal"
        class="fixed inset-0 z-50 flex items-center justify-center p-4 sm:p-6 bg-charcoal/45 backdrop-blur-xs"
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="printables-redirect-title"
        @click.self="cancelRedirect"
      >
        <div class="w-full max-w-md rounded-2xl border border-clay bg-cream p-6 shadow-2xl">
          <div class="flex items-start gap-3">
            <div class="w-10 h-10 shrink-0 rounded-full border border-terracotta/30 bg-terracotta/10 text-terracotta flex items-center justify-center">
              <svg class="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8">
                <path stroke-linecap="round" stroke-linejoin="round" d="M13.5 6H5.25A2.25 2.25 0 0 0 3 8.25v10.5A2.25 2.25 0 0 0 5.25 21h10.5A2.25 2.25 0 0 0 18 18.75V10.5m-10.5 6L21 3m0 0h-5.25M21 3v5.25" />
              </svg>
            </div>
            <div class="min-w-0 flex-1">
              <h3 id="printables-redirect-title" class="font-heading text-lg text-charcoal font-medium">
                {{ t('printables.redirectTitle') }}
              </h3>
              <p v-if="redirectModal.fileName" class="mt-1 text-xs text-warm-gray truncate" :title="redirectModal.fileName">
                {{ redirectModal.fileName }}
              </p>
            </div>
          </div>

          <p class="mt-4 text-sm text-charcoal/90 leading-relaxed">
            {{ redirectModalReason }}
          </p>
          <p class="mt-2 text-xs text-warm-gray leading-relaxed">
            {{ t('printables.redirectHint') }}
          </p>

          <div class="mt-4 rounded-lg border border-clay/80 bg-linen/70 px-3.5 py-2.5 flex items-center justify-between text-xs">
            <span class="text-warm-gray">{{ t('printables.redirectStatus') }}</span>
            <span class="font-mono font-semibold text-terracotta tabular-nums">{{ t('printables.redirectCountdown', { sec: redirectModal.countdown }) }}</span>
          </div>

          <div class="mt-5 flex items-center justify-end gap-2.5">
            <button
              type="button"
              class="px-4 py-2 rounded-lg border border-clay text-xs text-warm-gray hover:text-charcoal hover:border-stone transition-colors cursor-pointer"
              @click="cancelRedirect"
            >
              {{ t('printables.cancelRedirect') }}
            </button>
            <button
              type="button"
              class="px-4 py-2 rounded-lg bg-terracotta text-cream text-xs font-medium hover:bg-copper transition-colors cursor-pointer"
              @click="goNow"
            >
              {{ t('printables.goNow') }}
            </button>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>
