<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'

// Props
const props = defineProps({
  streamUrl: {
    type: String,
    default: '',
  },
  status: {
    type: String,
    default: 'printing',
  },
})

// 串流模式：'tunnel' (Cloudflare Tunnel 雲端直連) | 'lan' (內網直連) | 'snapshot' (省流快照)
const streamMode = ref('tunnel')
const streamStatus = ref('connecting') // 'connecting' | 'live' | 'error'
const imgEl = ref(null)
const isFullscreen = ref(false)
let reconnectTimer = null
let reconnectCount = 0
const MAX_RECONNECTS = 10

// 串流端點網域偵測
const go2rtcHost = computed(() => {
  if (typeof window !== 'undefined' && window.location.hostname.includes('quantumiceball.com')) {
    return 'https://cam.quantumiceball.com'
  }
  return 'http://192.168.0.156:1984'
})

// 雲端直連 URL (透過 go2rtc 純轉發，走 Cloudflare Tunnel HTTPS，0% CPU)
const tunnelStreamUrl = computed(() => {
  return `${go2rtcHost.value}/api/stream.mjpeg?src=printer_cam`
})

// 內網直連 URL (直接連線 Ender-3 V3 KE)
const lanStreamUrl = computed(() => {
  if (props.streamUrl && !props.streamUrl.includes('1984')) {
    return props.streamUrl
  }
  return 'http://192.168.0.156/webcam/?action=stream'
})

// 快照 URL
const snapshotUrl = ref('/api/v1/printer/snapshot')
let snapshotTimer = null

// 當前生效的影像 URL
const activeUrl = computed(() => {
  if (streamMode.value === 'tunnel') return tunnelStreamUrl.value
  if (streamMode.value === 'lan') return lanStreamUrl.value
  return snapshotUrl.value
})

function switchMode(mode) {
  streamMode.value = mode
  streamStatus.value = 'connecting'
  reconnectCount = 0
  clearTimeout(reconnectTimer)

  if (mode === 'snapshot') {
    startSnapshotPolling()
  } else {
    stopSnapshotPolling()
  }
}

function startSnapshotPolling() {
  stopSnapshotPolling()
  snapshotUrl.value = `${go2rtcHost.value}/api/frame.jpeg?src=printer_cam&_t=${Date.now()}`
  snapshotTimer = setInterval(() => {
    snapshotUrl.value = `${go2rtcHost.value}/api/frame.jpeg?src=printer_cam&_t=${Date.now()}`
  }, 1500)
}

function stopSnapshotPolling() {
  if (snapshotTimer) {
    clearInterval(snapshotTimer)
    snapshotTimer = null
  }
}

function onImgLoad() {
  streamStatus.value = 'live'
  reconnectCount = 0
  clearTimeout(reconnectTimer)
}

function onImgError() {
  // 如果在外網訪問，而模式誤切為 LAN，自動平滑切回 tunnel
  if (streamMode.value === 'lan' && typeof window !== 'undefined' && !window.location.hostname.startsWith('192.168.')) {
    console.warn('[LiveStream] 偵測到外網環境無法連線 LAN，自動切換至雲端 Tunnel 模式')
    streamMode.value = 'tunnel'
    return
  }

  streamStatus.value = 'error'
  scheduleReconnect()
}

function scheduleReconnect() {
  clearTimeout(reconnectTimer)
  if (reconnectCount >= MAX_RECONNECTS) return

  reconnectCount++
  const delay = Math.min(3000 * reconnectCount, 10000)
  reconnectTimer = setTimeout(() => {
    streamStatus.value = 'connecting'
    if (imgEl.value) {
      // 加上時間戳破壞瀏覽器斷線快取
      imgEl.value.src = activeUrl.value + (activeUrl.value.includes('?') ? '&' : '?') + `_t=${Date.now()}`
    }
  }, delay)
}

function toggleFullscreen() {
  const container = document.getElementById('camera-stream-container')
  if (!container) return

  if (!document.fullscreenElement) {
    container.requestFullscreen().then(() => {
      isFullscreen.value = true
    }).catch(err => {
      console.warn('全螢幕請求被拒絕:', err)
    })
  } else {
    document.exitFullscreen().then(() => {
      isFullscreen.value = false
    })
  }
}

onMounted(() => {
  document.addEventListener('fullscreenchange', () => {
    isFullscreen.value = !!document.fullscreenElement
  })
})

onUnmounted(() => {
  clearTimeout(reconnectTimer)
  stopSnapshotPolling()
  if (imgEl.value) {
    imgEl.value.src = ''
  }
})
</script>

<template>
  <div
    id="camera-stream-container"
    class="relative w-full aspect-video bg-charcoal border border-clay rounded-lg overflow-hidden group shadow-xs select-none"
  >
    <!-- ── 日式工房角標裝飾 ──────────────────────── -->
    <div class="absolute top-3 left-3 w-3 h-3 border-t border-l border-stone/40 pointer-events-none z-20"></div>
    <div class="absolute top-3 right-3 w-3 h-3 border-t border-r border-stone/40 pointer-events-none z-20"></div>
    <div class="absolute bottom-3 left-3 w-3 h-3 border-b border-l border-stone/40 pointer-events-none z-20"></div>
    <div class="absolute bottom-3 right-3 w-3 h-3 border-b border-r border-stone/40 pointer-events-none z-20"></div>

    <!-- ── 即時串流影像 (原生 <img>，零 CPU 轉碼，硬體直解) ── -->
    <img
      ref="imgEl"
      :src="activeUrl"
      class="absolute inset-0 w-full h-full object-cover transition-opacity duration-300"
      :class="streamStatus === 'live' ? 'opacity-100' : 'opacity-0'"
      @load="onImgLoad"
      @error="onImgError"
      alt="列印機即時視訊影像"
      draggable="false"
    />

    <!-- ── 頂部狀態與模式徽章 ──────────────────────────── -->
    <div class="absolute top-4 left-4 z-30 flex items-center gap-2">
      <div class="flex items-center gap-2 px-3 py-1 rounded bg-charcoal/70 backdrop-blur-md text-[11px] tracking-[0.15em] text-cream font-body border border-white/10">
        <template v-if="streamStatus === 'live'">
          <span class="w-1.5 h-1.5 rounded-full bg-terracotta animate-pulse"></span>
          <span class="uppercase">Live · Cam 01</span>
        </template>
        <template v-else-if="streamStatus === 'connecting'">
          <span class="w-1.5 h-1.5 rounded-full bg-stone animate-pulse"></span>
          <span class="uppercase">訊號連接中...</span>
        </template>
        <template v-else>
          <span class="w-1.5 h-1.5 rounded-full bg-rose"></span>
          <span class="uppercase">離線重試中</span>
        </template>
      </div>

      <!-- 輕量標籤 -->
      <span class="hidden sm:inline-block px-2 py-0.5 rounded bg-charcoal/50 backdrop-blur-md text-[10px] text-cream/70 font-mono tracking-wider border border-white/5 uppercase">
        {{ streamMode === 'tunnel' ? 'HTTPS · Tunnel' : (streamMode === 'lan' ? 'LAN · Direct' : 'Snapshot') }}
      </span>
    </div>

    <!-- ── 右上：串流模式切換鈕與全螢幕 ─────────────────── -->
    <div class="absolute top-4 right-4 z-30 flex items-center gap-1.5">
      <div class="flex items-center bg-charcoal/70 backdrop-blur-md rounded border border-white/10 p-0.5 text-[10px] text-cream/80">
        <button
          type="button"
          @click="switchMode('tunnel')"
          :class="streamMode === 'tunnel' ? 'bg-terracotta text-cream font-medium shadow-xs' : 'hover:text-cream text-cream/60'"
          class="px-2 py-1 rounded transition-colors cursor-pointer"
          title="透過 Cloudflare Tunnel 雲端直連 (推薦，外網秒開)"
        >
          雲端直連
        </button>
        <button
          type="button"
          @click="switchMode('lan')"
          :class="streamMode === 'lan' ? 'bg-terracotta text-cream font-medium shadow-xs' : 'hover:text-cream text-cream/60'"
          class="px-2 py-1 rounded transition-colors cursor-pointer"
          title="區域網路直連 Ender 3 KE (限同 Wi-Fi)"
        >
          區網直連
        </button>
        <button
          type="button"
          @click="switchMode('snapshot')"
          :class="streamMode === 'snapshot' ? 'bg-terracotta text-cream font-medium shadow-xs' : 'hover:text-cream text-cream/60'"
          class="px-2 py-1 rounded transition-colors cursor-pointer"
          title="每 1.5 秒更新一張快照 (極省流量)"
        >
          省流快照
        </button>
      </div>

      <!-- 全螢幕切換 -->
      <button
        type="button"
        @click="toggleFullscreen"
        class="w-7 h-7 rounded bg-charcoal/70 backdrop-blur-md border border-white/10 flex items-center justify-center text-cream/80 hover:text-cream transition-colors cursor-pointer"
        :title="isFullscreen ? '退出全螢幕' : '全螢幕觀看'"
      >
        <svg v-if="!isFullscreen" class="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2">
          <path stroke-linecap="round" stroke-linejoin="round" d="M3.75 3.75v4.5m0-4.5h4.5m-4.5 0L9 9M3.75 20.25v-4.5m0 4.5h4.5m-4.5 0L9 15M20.25 3.75h-4.5m4.5 0v4.5m0-4.5L15 9m5.25 11.25h-4.5m4.5 0v-4.5m0 4.5L15 15" />
        </svg>
        <svg v-else class="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2">
          <path stroke-linecap="round" stroke-linejoin="round" d="M9 9V4.5M9 9H4.5M9 9 3.75 3.75M9 15v4.5M9 15H4.5M9 15l-5.25 5.25M15 9h4.5M15 9V4.5M15 9l5.25-5.25M15 15h4.5M15 15v4.5m0-4.5 5.25 5.25" />
        </svg>
      </button>
    </div>

    <!-- ── 載入中 / 錯誤覆蓋層 ──────────────────────────── -->
    <div
      v-if="streamStatus !== 'live'"
      class="absolute inset-0 flex flex-col items-center justify-center text-center px-6 pointer-events-none"
    >
      <div class="relative z-10 flex flex-col items-center">
        <div class="relative mb-3 flex items-center justify-center">
          <div v-if="streamStatus === 'connecting'" class="w-10 h-10 rounded-full border-2 border-terracotta border-t-transparent animate-spin"></div>
          <div v-else class="w-10 h-10 rounded-full bg-cream/10 flex items-center justify-center text-rose">
            <svg class="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
              <path stroke-linecap="round" stroke-linejoin="round" d="m15.75 10.5 4.72-4.72a.75.75 0 0 1 1.28.53v11.38a.75.75 0 0 1-1.28.53l-4.72-4.72M4.5 18.75h9a2.25 2.25 0 0 0 2.25-2.25v-9a2.25 2.25 0 0 0-2.25-2.25h-9A2.25 2.25 0 0 0 2.25 7.5v9a2.25 2.25 0 0 0 2.25 2.25Z" />
            </svg>
          </div>
        </div>
        <p class="text-xs text-cream/70 font-light tracking-wide">
          {{ streamStatus === 'error' ? '視訊訊號暫時中斷，正在自動重連…' : '正在連線機台即時影像…' }}
        </p>
      </div>
    </div>

    <!-- ── 底部機台資訊與浮水印 ────────────────────────── -->
    <div class="absolute bottom-3 left-4 z-30 flex items-center gap-3 pointer-events-none">
      <span class="text-[10px] tracking-wider text-cream/60 uppercase font-mono hidden sm:inline">
        Ender-3 V3 KE · Passthrough
      </span>
      <span class="text-cream/30 text-[10px]">·</span>
      <span class="text-[10px] tracking-widest text-cream/40 uppercase">
        CloudPrint Atelier Studio
      </span>
    </div>
  </div>
</template>
