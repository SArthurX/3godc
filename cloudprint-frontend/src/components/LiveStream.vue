<script setup>
import { ref, computed, watch, onMounted, onUnmounted } from 'vue'
import { cameraConfig, slicerConfig, loadSiteConfig } from '../composables/useSiteConfig.js'
import { useI18n } from '../composables/useI18n.js'

const { t, isEnglish } = useI18n()

const props = defineProps({
  streamUrl: {
    type: String,
    default: '',
  },
  status: {
    type: String,
    default: 'printing',
  },
  token: {
    type: String,
    default: '',
  },
  adminMode: {
    type: Boolean,
    default: false,
  },
  adminToken: {
    type: String,
    default: '',
  },
  flipVertical: {
    type: Boolean,
    default: undefined,
  },
  mirrorHorizontal: {
    type: Boolean,
    default: undefined,
  },
  machineLabel: {
    type: String,
    default: '',
  },
  printerId: {
    type: String,
    default: '',
  },
})

// 狀態：'connecting' (連線中) | 'live' (即時串流正常) | 'offline' (鏡頭離線/無訊號)
const streamStatus = ref('connecting')
const streamEnded = ref(false)
const statusMessageKey = ref('liveStream.msgConnecting')
const statusMessageParams = ref(null)
const statusMessageOverride = ref('')
const statusMessage = computed(() =>
  (!isEnglish.value && statusMessageOverride.value) ||
  t(statusMessageKey.value, statusMessageParams.value || undefined)
)

function setStatusMsg(key, params = null, rawOverride = '') {
  statusMessageKey.value = key
  statusMessageParams.value = params
  statusMessageOverride.value = rawOverride
}
const containerEl = ref(null)
const imgEl = ref(null)
const isFullscreen = ref(false)
const isPseudoFullscreen = ref(false)
const isLandscapeRotated = ref(false)
const ticketFlipVertical = ref(null)
const ticketMirrorHorizontal = ref(null)

const effectiveFlipVertical = computed(() => {
  if (typeof props.flipVertical === 'boolean') return props.flipVertical
  if (typeof ticketFlipVertical.value === 'boolean') return ticketFlipVertical.value
  return cameraConfig.flipVertical
})
const effectiveMirrorHorizontal = computed(() => {
  if (typeof props.mirrorHorizontal === 'boolean') return props.mirrorHorizontal
  if (typeof ticketMirrorHorizontal.value === 'boolean') return ticketMirrorHorizontal.value
  return cameraConfig.mirrorHorizontal
})
const effectiveMachineLabel = computed(
  () => props.machineLabel || (props.adminMode ? slicerConfig.machineName : '') || t('liveStream.defaultMachine')
)
const videoTransformClass = computed(() => [
  streamStatus.value === 'live' ? 'opacity-100' : 'opacity-0',
  isFullscreen.value ? 'object-contain' : 'object-cover',
  !isLandscapeRotated.value && effectiveFlipVertical.value ? 'scale-y-[-1]' : '',
  !isLandscapeRotated.value && effectiveMirrorHorizontal.value ? 'scale-x-[-1]' : '',
])

const videoInlineStyle = computed(() => {
  if (!isPseudoFullscreen.value || !isLandscapeRotated.value) return undefined
  const sx = effectiveMirrorHorizontal.value ? -1 : 1
  const sy = effectiveFlipVertical.value ? -1 : 1
  return {
    width: '100dvh',
    height: '100vw',
    maxWidth: 'none',
    maxHeight: 'none',
    left: '50%',
    top: '50%',
    transform: `translate(-50%, -50%) rotate(90deg) scale(${sx}, ${sy})`,
  }
})

let ws = null
let reconnectTimer = null
let currentBlobUrl = null
let isDestroyed = false

// WebSocket 串流端點基底網址偵測
function buildWsUrl(ticket) {
  if (typeof window === 'undefined' || !ticket) return ''
  const queryStr = `?ticket=${encodeURIComponent(ticket)}`

  // 雲端環境：優先使用 Worker 由 TUNNEL_BACKEND_URL 注入之 WebSocket 基底網址（避免硬編碼網域且隔離正式/測試站）
  if (cameraConfig.wsBaseUrl) {
    return `${cameraConfig.wsBaseUrl}/api/v1/printer/camera/ws${queryStr}`
  }

  // 區域網或本機開發環境
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  // 若為本地前端 dev server (port 5173 / 3000 等)，後端通常在 8000
  const host =
    window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1'
      ? '127.0.0.1:8000'
      : window.location.port
        ? `${window.location.hostname}:8000`
        : window.location.host

  return `${protocol}//${host}/api/v1/printer/camera/ws${queryStr}`
}

watch(
  () => [props.token, props.adminMode, props.adminToken, props.printerId],
  ([newTok, isAdmin]) => {
    if (isAdmin || newTok) {
      connectWebSocket()
    }
  }
)

watch(
  () => props.status,
  (newStatus) => {
    if (newStatus === 'printing') {
      streamEnded.value = false
    }
    if (
      (props.adminMode || newStatus === 'printing' || (newStatus === 'completed' && !streamEnded.value)) &&
      streamStatus.value !== 'live'
    ) {
      connectWebSocket()
    }
  }
)

async function connectWebSocket() {
  if (isDestroyed) return
  cleanupWebSocket()
  if (props.adminMode) {
    streamEnded.value = false
  }

  if (!props.adminMode && !props.token) {
    streamStatus.value = 'offline'
    setStatusMsg('liveStream.msgOrderOwnerOnly')
    return
  }

  let ticket = ''
  try {
    const pidQuery = props.printerId ? `?printer_id=${encodeURIComponent(props.printerId)}` : ''
    const endpoint = props.adminMode
      ? `/api/v1/admin/printer/camera/ticket${pidQuery}`
      : `/api/v1/printer/camera/ticket${pidQuery}`
    const headers = { 'X-CloudPrint-Client': '1' }
    if (props.adminMode) {
      if (props.adminToken) {
        headers['Authorization'] = `Bearer ${props.adminToken}`
      }
    } else {
      headers['X-Order-Token'] = props.token
    }

    const ticketResp = await fetch(endpoint, { method: 'POST', headers })
    if (!ticketResp.ok) {
      streamStatus.value = 'offline'
      const errBody = await ticketResp.json().catch(() => ({}))
      if (props.adminMode) {
        if (ticketResp.status === 401 || ticketResp.status === 403) {
          setStatusMsg('liveStream.msgAdminAuthRequired')
        } else {
          setStatusMsg('liveStream.msgAdminAuthFailed', { status: ticketResp.status }, errBody.detail || '')
        }
      } else {
        if (ticketResp.status === 403 && (props.status === 'completed' || props.status === 'shipped')) {
          streamEnded.value = true
          setStatusMsg('liveStream.msgEnded')
        } else {
          setStatusMsg(ticketResp.status === 403 ? 'liveStream.msgOpensWhenPrinting' : 'liveStream.msgConnectFailed')
        }
      }
      return
    }
    const ticketData = await ticketResp.json()
    ticket = ticketData.ticket || ''
    ticketFlipVertical.value =
      typeof ticketData.camera_flip_vertical === 'boolean' ? ticketData.camera_flip_vertical : null
    ticketMirrorHorizontal.value =
      typeof ticketData.camera_mirror_horizontal === 'boolean' ? ticketData.camera_mirror_horizontal : null
  } catch (_) {
    streamStatus.value = 'offline'
    setStatusMsg('liveStream.msgReconnecting')
    scheduleReconnect()
    return
  }

  if (isDestroyed || !ticket) return
  if (!cameraConfig.wsBaseUrl) {
    await loadSiteConfig()
  }
  if (isDestroyed) return
  const targetUrl = buildWsUrl(ticket)
  if (!targetUrl) return

  try {
    ws = new WebSocket(targetUrl)
    ws.binaryType = 'arraybuffer'

    ws.onopen = () => {
      streamStatus.value = 'connecting'
      setStatusMsg('liveStream.msgWaitingFrames')
    }

    ws.onmessage = (event) => {
      // 處理二進位 JPEG 圖片資料
      if (event.data instanceof ArrayBuffer) {
        streamStatus.value = 'live'
        const blob = new Blob([event.data], { type: 'image/jpeg' })
        const newUrl = URL.createObjectURL(blob)

        if (imgEl.value) {
          imgEl.value.src = newUrl
        }

        // 立即釋放上一張圖片的記憶體，防止前端累積 Memory Leak
        if (currentBlobUrl) {
          URL.revokeObjectURL(currentBlobUrl)
        }
        currentBlobUrl = newUrl
      } 
      // 處理後端推送的狀態訊息 (如鏡頭未開機/未連線)
      else if (typeof event.data === 'string') {
        try {
          const payload = JSON.parse(event.data)
          if (payload.type === 'status') {
            if (payload.ended === true) {
              streamEnded.value = true
              streamStatus.value = 'offline'
              setStatusMsg('liveStream.msgEnded', null, payload.message || '')
              cleanupWebSocket()
            } else if (payload.paused === true) {
              streamStatus.value = 'offline'
              if (imgEl.value) {
                imgEl.value.removeAttribute('src')
              }
              if (currentBlobUrl) {
                URL.revokeObjectURL(currentBlobUrl)
                currentBlobUrl = null
              }
              setStatusMsg('liveStream.msgPausedByStudio', null, payload.message || '')
            } else if (payload.connected === false) {
              streamStatus.value = 'offline'
              setStatusMsg('liveStream.msgCameraOffline', null, payload.message || '')
            } else if (payload.connected === true) {
              streamEnded.value = false
              streamStatus.value = 'connecting'
              setStatusMsg('liveStream.msgReceiving')
            }
          }
        } catch (_) {}
      }
    }

    ws.onerror = () => {
      if (streamStatus.value !== 'live') {
        streamStatus.value = 'offline'
        setStatusMsg('liveStream.msgReconnecting')
      }
    }

    ws.onclose = () => {
      if (isDestroyed || streamEnded.value) return
      if (streamStatus.value !== 'offline') {
        streamStatus.value = 'offline'
        setStatusMsg('liveStream.msgDisconnected')
      }
      scheduleReconnect()
    }
  } catch (err) {
    streamStatus.value = 'offline'
    setStatusMsg('liveStream.msgConnectFailed')
    scheduleReconnect()
  }
}

function scheduleReconnect() {
  clearTimeout(reconnectTimer)
  if (isDestroyed) return

  reconnectTimer = setTimeout(() => {
    connectWebSocket()
  }, 2500)
}

function cleanupWebSocket() {
  clearTimeout(reconnectTimer)
  if (ws) {
    ws.onopen = null
    ws.onmessage = null
    ws.onerror = null
    ws.onclose = null
    try {
      ws.close()
    } catch (_) {}
    ws = null
  }
}

function getNativeFullscreenElement() {
  return document.fullscreenElement || document.webkitFullscreenElement || null
}

function enterPseudoFullscreen() {
  isPseudoFullscreen.value = true
  isFullscreen.value = true
  if (typeof document !== 'undefined') {
    document.body.style.overflow = 'hidden'
  }
}

function exitPseudoFullscreen() {
  isPseudoFullscreen.value = false
  isLandscapeRotated.value = false
  isFullscreen.value = Boolean(getNativeFullscreenElement() === containerEl.value)
  if (typeof document !== 'undefined') {
    document.body.style.overflow = ''
  }
}

async function toggleFullscreen() {
  const container = containerEl.value
  if (!container) return

  // 若目前為 CSS 滿版模式（iOS Safari 等），直接退出
  if (isPseudoFullscreen.value) {
    exitPseudoFullscreen()
    return
  }

  // 若目前為瀏覽器原生全螢幕，退出原生全螢幕
  const nativeEl = getNativeFullscreenElement()
  if (nativeEl) {
    const exitFn = document.exitFullscreen || document.webkitExitFullscreen
    try {
      if (exitFn) await exitFn.call(document)
    } catch (_) {}
    isFullscreen.value = false
    return
  }

  // 優先嘗試瀏覽器原生 Fullscreen API（桌面瀏覽器 / Android Chrome）
  const reqFn = container.requestFullscreen || container.webkitRequestFullscreen
  if (typeof reqFn === 'function') {
    try {
      await reqFn.call(container)
      // 部分行動瀏覽器 resolve 後實際未進入全螢幕，確認後決定是否降級
      if (getNativeFullscreenElement()) {
        isFullscreen.value = true
        return
      }
    } catch (err) {
      console.warn('原生全螢幕不可用，改用滿版覆蓋模式:', err)
    }
  }

  // iOS Safari 等不支援 div.requestFullscreen() 的行動瀏覽器：自動降級為 100dvh 滿版覆蓋模式
  enterPseudoFullscreen()
}

function handleFullscreenChange() {
  const nativeActive = getNativeFullscreenElement() === containerEl.value
  if (nativeActive) {
    isPseudoFullscreen.value = false
    isLandscapeRotated.value = false
    isFullscreen.value = true
  } else if (!isPseudoFullscreen.value) {
    isFullscreen.value = false
  }
}

function handleKeydown(event) {
  if (event.key === 'Escape' && isPseudoFullscreen.value) {
    exitPseudoFullscreen()
  }
}

defineExpose({
  reconnect: connectWebSocket,
})

onMounted(() => {
  loadSiteConfig()
  document.addEventListener('fullscreenchange', handleFullscreenChange)
  document.addEventListener('webkitfullscreenchange', handleFullscreenChange)
  window.addEventListener('keydown', handleKeydown)
  connectWebSocket()
})

onUnmounted(() => {
  document.removeEventListener('fullscreenchange', handleFullscreenChange)
  document.removeEventListener('webkitfullscreenchange', handleFullscreenChange)
  window.removeEventListener('keydown', handleKeydown)
  if (isPseudoFullscreen.value) {
    exitPseudoFullscreen()
  }
  isDestroyed = true
  cleanupWebSocket()
  if (currentBlobUrl) {
    URL.revokeObjectURL(currentBlobUrl)
    currentBlobUrl = null
  }
  if (imgEl.value) {
    imgEl.value.src = ''
  }
})
</script>

<template>
  <Teleport to="body" :disabled="!isPseudoFullscreen">
  <div
    ref="containerEl"
    class="overflow-hidden group select-none"
    :class="
      isPseudoFullscreen
        ? 'fixed inset-0 z-[90] w-screen h-[100dvh] bg-black'
        : isFullscreen
          ? 'relative w-full h-full bg-black'
          : 'relative w-full aspect-video bg-charcoal border border-clay rounded-lg shadow-xs'
    "
  >
    <!-- ── 日式工房角標裝飾 ──────────────────────── -->
    <div v-if="!isFullscreen" class="absolute top-3 left-3 w-3 h-3 border-t border-l border-stone/40 pointer-events-none z-20"></div>
    <div v-if="!isFullscreen" class="absolute top-3 right-3 w-3 h-3 border-t border-r border-stone/40 pointer-events-none z-20"></div>
    <div v-if="!isFullscreen" class="absolute bottom-3 left-3 w-3 h-3 border-b border-l border-stone/40 pointer-events-none z-20"></div>
    <div v-if="!isFullscreen" class="absolute bottom-3 right-3 w-3 h-3 border-b border-r border-stone/40 pointer-events-none z-20"></div>

    <!-- ── 即時串流影像（支援後台設定鏡頭上下/水平翻轉與手機滿版橫向旋轉）── -->
    <img
      ref="imgEl"
      class="absolute transition-opacity duration-300"
      :class="[isPseudoFullscreen && isLandscapeRotated ? '' : 'inset-0 w-full h-full', videoTransformClass]"
      :style="videoInlineStyle"
      :alt="t('liveStream.imgAlt')"
      draggable="false"
    />

    <!-- ── 頂部狀態徽章 ──────────────────────────── -->
    <div
      class="absolute z-30 flex flex-wrap items-center gap-1.5 sm:gap-2 max-w-[calc(100%-6.5rem)] sm:max-w-[calc(100%-9rem)]"
      :style="isPseudoFullscreen ? { top: 'max(0.75rem, env(safe-area-inset-top))', left: 'max(0.75rem, env(safe-area-inset-left))' } : undefined"
      :class="isPseudoFullscreen ? '' : 'top-2.5 left-2.5 sm:top-4 sm:left-4'"
    >
      <div class="flex items-center gap-1.5 sm:gap-2 px-2 sm:px-3 py-1 rounded bg-charcoal/70 backdrop-blur-md text-[10px] sm:text-[11px] tracking-[0.08em] sm:tracking-[0.15em] text-cream font-body border border-white/10 min-w-0 max-w-full">
        <template v-if="streamStatus === 'live'">
          <span class="w-1.5 h-1.5 rounded-full bg-terracotta animate-pulse shrink-0"></span>
          <span class="uppercase truncate">{{ t('liveStream.badgeLive') }}</span>
        </template>
        <template v-else-if="streamStatus === 'connecting'">
          <span class="w-1.5 h-1.5 rounded-full bg-stone animate-pulse shrink-0"></span>
          <span class="uppercase truncate">{{ t('liveStream.badgeConnecting') }}</span>
        </template>
        <template v-else-if="streamEnded">
          <span class="w-1.5 h-1.5 rounded-full bg-sage/80 shrink-0"></span>
          <span class="uppercase text-cream/80 truncate">{{ t('liveStream.badgeEnded') }}</span>
        </template>
        <template v-else>
          <span class="w-1.5 h-1.5 rounded-full bg-rose/80 shrink-0"></span>
          <span class="uppercase text-rose/90 truncate">{{ t('liveStream.badgeOffline') }}</span>
        </template>
      </div>
    </div>

    <!-- ── 右上：旋轉（手機滿版）與全螢幕切換 ──────── -->
    <div
      class="absolute z-30 flex flex-wrap items-center justify-end gap-1.5 sm:gap-2"
      :style="isPseudoFullscreen ? { top: 'max(0.75rem, env(safe-area-inset-top))', right: 'max(0.75rem, env(safe-area-inset-right))' } : undefined"
      :class="isPseudoFullscreen ? '' : 'top-2.5 right-2.5 sm:top-4 sm:right-4'"
    >
      <button
        v-if="isPseudoFullscreen"
        type="button"
        @click="isLandscapeRotated = !isLandscapeRotated"
        class="h-7 sm:h-8 px-2 sm:px-2.5 rounded bg-charcoal/75 backdrop-blur-md border border-white/15 flex items-center gap-1 text-[10px] sm:text-[11px] text-cream/90 hover:text-cream transition-colors cursor-pointer shrink-0"
        :title="isLandscapeRotated ? t('liveStream.portraitTitle') : t('liveStream.landscapeTitle')"
      >
        <span>↻</span>
        <span>{{ isLandscapeRotated ? t('liveStream.portrait') : t('liveStream.landscape') }}</span>
      </button>

      <button
        type="button"
        @click="toggleFullscreen"
        class="rounded bg-charcoal/75 backdrop-blur-md border border-white/15 flex items-center justify-center text-cream/90 hover:text-cream transition-colors cursor-pointer shrink-0"
        :class="isPseudoFullscreen ? 'w-7 h-7 sm:w-8 sm:h-8' : 'w-7 h-7'"
        :title="isFullscreen ? t('liveStream.exitFullscreen') : t('liveStream.enterFullscreen')"
      >
        <svg v-if="!isFullscreen" class="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2">
          <path stroke-linecap="round" stroke-linejoin="round" d="M3.75 3.75v4.5m0-4.5h4.5m-4.5 0L9 9M3.75 20.25v-4.5m0 4.5h4.5m-4.5 0L9 15M20.25 3.75h-4.5m4.5 0v4.5m0-4.5L15 9m5.25 11.25h-4.5m4.5 0v-4.5m0 4.5L15 15" />
        </svg>
        <svg v-else class="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2">
          <path stroke-linecap="round" stroke-linejoin="round" d="M9 9V4.5M9 9H4.5M9 9 3.75 3.75M9 15v4.5M9 15H4.5M9 15l-5.25 5.25M15 9h4.5M15 9V4.5M15 9l5.25-5.25M15 15h4.5M15 15v4.5m0-4.5 5.25 5.25" />
        </svg>
      </button>
    </div>

    <!-- ── 離線 / 斷線提示畫面 (提示無畫面) ──────────────── -->
    <div
      v-if="streamStatus !== 'live'"
      class="absolute inset-0 flex flex-col items-center justify-center text-center px-6 pointer-events-none bg-charcoal/85 backdrop-blur-xs transition-opacity duration-300"
    >
      <div class="relative z-10 flex flex-col items-center max-w-xs">
        <!-- 狀態圖標 -->
        <div class="relative mb-3.5 flex items-center justify-center">
          <div v-if="streamStatus === 'connecting'" class="w-12 h-12 rounded-full border-2 border-terracotta border-t-transparent animate-spin"></div>
          <div v-else class="w-12 h-12 rounded-full bg-cream/5 border border-white/10 flex items-center justify-center text-rose">
            <!-- 攝影機離線斜線 Icon -->
            <svg class="w-6 h-6" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
              <path stroke-linecap="round" stroke-linejoin="round" d="m15.75 10.5 4.72-4.72a.75.75 0 0 1 1.28.53v11.38a.75.75 0 0 1-1.28.53l-4.72-4.72M12 18.75H4.5a2.25 2.25 0 0 1-2.25-2.25V9m12.841 9.091L3 3.75m18 16.5-4.159-4.159m0 0A2.25 2.25 0 0 1 13.5 16.5H9.75m3.75-2.25V7.5a2.25 2.25 0 0 0-2.25-2.25H6.75" />
            </svg>
          </div>
        </div>

        <!-- 標題與說明文字 -->
        <h3 class="text-sm font-medium text-cream tracking-wide mb-1">
          {{ streamEnded ? t('liveStream.overlayEnded') : streamStatus === 'offline' ? t('liveStream.overlayOffline') : t('liveStream.overlayConnecting') }}
        </h3>
        <p class="text-xs text-cream/50 font-light tracking-wide leading-relaxed">
          {{ statusMessage }}
        </p>
      </div>
    </div>

    <!-- ── 底部機台資訊與浮水印 ────────────────────────── -->
    <div class="absolute bottom-2.5 left-2.5 right-2.5 sm:bottom-3 sm:left-4 sm:right-4 z-30 flex flex-wrap items-center gap-1.5 sm:gap-3 pointer-events-none">
      <span class="text-[10px] tracking-wider text-cream/60 uppercase font-mono hidden sm:inline">
        {{ effectiveMachineLabel }} · Live Feed
      </span>
      <span class="text-cream/30 text-[10px] hidden sm:inline">·</span>
      <span class="text-[10px] tracking-widest text-cream/40 uppercase truncate">
        CloudPrint Atelier Studio
      </span>
    </div>
  </div>
  </Teleport>
</template>
