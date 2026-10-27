<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'

// Props
const props = defineProps({
  // 串流 URL 或 go2rtc 位址
  streamUrl: {
    type: String,
    default: '',
  },
  status: {
    type: String,
    default: 'printing',
  },
})

// 串流模式：'go2rtc' (WebRTC/MSE) | 'mjpeg' (LAN 直連) | 'snapshot' (快照輪詢)
const streamMode = ref('go2rtc')
const streamStatus = ref('live') // 'connecting' | 'live' | 'error'
const imgEl = ref(null)
const iframeEl = ref(null)
const isFullscreen = ref(false)

// 串流端點設定（可依網域或區域網路自動偵測）
const go2rtcHost = computed(() => {
  // 若為生產環境或透過 Cloudflare Tunnel 存取，優先使用 cam.quantumiceball.com
  if (typeof window !== 'undefined' && window.location.hostname.includes('quantumiceball.com')) {
    return 'https://cam.quantumiceball.com'
  }
  // 本地/區網開發環境預設
  return 'http://192.168.0.156:1984'
})

// go2rtc 串流 URL（stream.html 具備 WebRTC 自動降級 MSE/MJPEG 能力）
const go2rtcUrl = computed(() => {
  if (props.streamUrl && props.streamUrl.includes('1984')) {
    return props.streamUrl
  }
  return `${go2rtcHost.value}/stream.html?src=printer_cam&media=video`
})

// MJPEG LAN 備用 URL
const mjpegUrl = computed(() => {
  if (props.streamUrl && !props.streamUrl.includes('1984')) {
    return props.streamUrl
  }
  return 'http://192.168.0.156/webcam/?action=stream'
})

// 單張快照 URL
const snapshotUrl = ref('/api/v1/printer/snapshot')
let snapshotTimer = null

function switchMode(mode) {
  streamMode.value = mode
  streamStatus.value = 'connecting'
  if (mode === 'snapshot') {
    startSnapshotPolling()
  } else {
    stopSnapshotPolling()
  }
  setTimeout(() => {
    streamStatus.value = 'live'
  }, 800)
}

function startSnapshotPolling() {
  stopSnapshotPolling()
  snapshotTimer = setInterval(() => {
    snapshotUrl.value = `/api/v1/printer/snapshot?t=${Date.now()}`
  }, 2000)
}

function stopSnapshotPolling() {
  if (snapshotTimer) {
    clearInterval(snapshotTimer)
    snapshotTimer = null
  }
}

function onImgLoad() {
  streamStatus.value = 'live'
}

function onImgError() {
  streamStatus.value = 'error'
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
  stopSnapshotPolling()
})
</script>

<template>
  <div
    id="camera-stream-container"
    class="relative w-full aspect-video bg-linen border border-clay rounded-lg overflow-hidden group shadow-xs select-none"
  >
    <!-- ── 日式工房角標裝飾 ──────────────────────── -->
    <div class="absolute top-3 left-3 w-3 h-3 border-t border-l border-stone/40 pointer-events-none z-20"></div>
    <div class="absolute top-3 right-3 w-3 h-3 border-t border-r border-stone/40 pointer-events-none z-20"></div>
    <div class="absolute bottom-3 left-3 w-3 h-3 border-b border-l border-stone/40 pointer-events-none z-20"></div>
    <div class="absolute bottom-3 right-3 w-3 h-3 border-b border-r border-stone/40 pointer-events-none z-20"></div>

    <!-- ── 模式 1：go2rtc WebRTC / Stream ───────────────── -->
    <div v-if="streamMode === 'go2rtc'" class="absolute inset-0 w-full h-full bg-charcoal">
      <iframe
        ref="iframeEl"
        :src="go2rtcUrl"
        class="w-full h-full border-0 pointer-events-auto"
        allow="autoplay; fullscreen"
        loading="lazy"
        title="go2rtc 實時影像串流"
      ></iframe>
    </div>

    <!-- ── 模式 2：傳統 MJPEG 直連 ───────────────────────── -->
    <img
      v-else-if="streamMode === 'mjpeg'"
      ref="imgEl"
      :src="mjpegUrl"
      class="absolute inset-0 w-full h-full object-cover transition-opacity duration-300"
      :class="streamStatus === 'live' ? 'opacity-100' : 'opacity-0'"
      @load="onImgLoad"
      @error="onImgError"
      alt="列印機 MJPEG 即時影像"
      draggable="false"
    />

    <!-- ── 模式 3：快照代理輪詢 ─────────────────────────── -->
    <img
      v-else-if="streamMode === 'snapshot'"
      :src="snapshotUrl"
      class="absolute inset-0 w-full h-full object-cover"
      @load="onImgLoad"
      @error="onImgError"
      alt="列印機快照"
      draggable="false"
    />

    <!-- ── 頂部狀態與模式徽章 ──────────────────────────── -->
    <div class="absolute top-4 left-4 z-30 flex items-center gap-2">
      <div class="flex items-center gap-2 px-3 py-1 rounded bg-charcoal/60 backdrop-blur-md text-[11px] tracking-[0.15em] text-cream font-body border border-white/10">
        <!-- LIVE 狀態圓點 -->
        <template v-if="streamStatus === 'live'">
          <span class="w-1.5 h-1.5 rounded-full bg-terracotta animate-pulse"></span>
          <span class="uppercase">Live · Cam 01</span>
        </template>
        <template v-else-if="streamStatus === 'connecting'">
          <span class="w-1.5 h-1.5 rounded-full bg-stone animate-pulse"></span>
          <span class="uppercase">連線中...</span>
        </template>
        <template v-else>
          <span class="w-1.5 h-1.5 rounded-full bg-rose"></span>
          <span class="uppercase">訊號異常</span>
        </template>
      </div>

      <!-- 串流協定標籤 -->
      <span class="hidden sm:inline-block px-2 py-0.5 rounded bg-charcoal/40 backdrop-blur-md text-[10px] text-cream/70 font-mono tracking-wider border border-white/5 uppercase">
        {{ streamMode === 'go2rtc' ? 'go2rtc · WebRTC' : (streamMode === 'mjpeg' ? 'LAN · MJPEG' : 'Snapshot') }}
      </span>
    </div>

    <!-- ── 右上：串流模式切換鈕與全螢幕 ─────────────────── -->
    <div class="absolute top-4 right-4 z-30 flex items-center gap-1.5">
      <!-- 模式選單 -->
      <div class="flex items-center bg-charcoal/60 backdrop-blur-md rounded border border-white/10 p-0.5 text-[10px] text-cream/80">
        <button
          type="button"
          @click="switchMode('go2rtc')"
          :class="streamMode === 'go2rtc' ? 'bg-terracotta text-cream font-medium shadow-xs' : 'hover:text-cream text-cream/60'"
          class="px-2 py-1 rounded transition-colors cursor-pointer"
          title="使用 go2rtc 低延遲 WebRTC/MSE 串流 (<200ms)"
        >
          WebRTC
        </button>
        <button
          type="button"
          @click="switchMode('mjpeg')"
          :class="streamMode === 'mjpeg' ? 'bg-terracotta text-cream font-medium shadow-xs' : 'hover:text-cream text-cream/60'"
          class="px-2 py-1 rounded transition-colors cursor-pointer"
          title="使用區域網路 MJPEG 串流"
        >
          MJPEG
        </button>
        <button
          type="button"
          @click="switchMode('snapshot')"
          :class="streamMode === 'snapshot' ? 'bg-terracotta text-cream font-medium shadow-xs' : 'hover:text-cream text-cream/60'"
          class="px-2 py-1 rounded transition-colors cursor-pointer"
          title="每 2 秒抓取單張快照（極省頻寬）"
        >
          快照
        </button>
      </div>

      <!-- 全螢幕切換 -->
      <button
        type="button"
        @click="toggleFullscreen"
        class="w-7 h-7 rounded bg-charcoal/60 backdrop-blur-md border border-white/10 flex items-center justify-center text-cream/80 hover:text-cream transition-colors cursor-pointer"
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

    <!-- ── 底部機台資訊與浮水印 ────────────────────────── -->
    <div class="absolute bottom-3 left-4 z-30 flex items-center gap-3 pointer-events-none">
      <span class="text-[10px] tracking-wider text-cream/60 uppercase font-mono hidden sm:inline">
        Ender-3 V3 KE · Port 1984
      </span>
      <span class="text-cream/30 text-[10px]">·</span>
      <span class="text-[10px] tracking-widest text-cream/40 uppercase">
        CloudPrint Atelier Studio
      </span>
    </div>
  </div>
</template>
