<script setup>
import { ref, onMounted, onUnmounted } from 'vue'

// Props
const props = defineProps({
  // MJPEG 串流 URL（由 OrderView 從後端取得後傳入）
  streamUrl: {
    type: String,
    default: '',
  },
})

// 連線狀態
const streamStatus = ref('connecting') // 'connecting' | 'live' | 'error'
const imgEl = ref(null)
let reconnectTimer = null
let reconnectCount = 0
const MAX_RECONNECTS = 6

// 有效的串流 URL（props 或 fallback）
const effectiveUrl = ref('')

function buildStreamUrl() {
  if (props.streamUrl) return props.streamUrl
  // 如果沒有由父元件傳入，嘗試直接取攝影機（LAN 環境）
  return 'http://192.168.0.156/webcam/?action=stream'
}

function onImgLoad() {
  // MJPEG img 的 load 事件在首幀到達時觸發
  streamStatus.value = 'live'
  reconnectCount = 0
  clearTimeout(reconnectTimer)
}

function onImgError() {
  streamStatus.value = 'error'
  scheduleReconnect()
}

function scheduleReconnect() {
  clearTimeout(reconnectTimer)
  if (reconnectCount >= MAX_RECONNECTS) return

  const delay = 3000 * (reconnectCount + 1)
  reconnectCount++
  console.warn(`[LiveStream] 串流斷線，${delay / 1000}s 後重試 (${reconnectCount}/${MAX_RECONNECTS})`)

  reconnectTimer = setTimeout(() => {
    streamStatus.value = 'connecting'
    // 強制重新載入：加上時間戳 query 破壞快取
    effectiveUrl.value = buildStreamUrl() + '&_t=' + Date.now()
  }, delay)
}

onMounted(() => {
  effectiveUrl.value = buildStreamUrl()
})

onUnmounted(() => {
  clearTimeout(reconnectTimer)
  // 斷開 MJPEG 連線（清空 src）
  if (imgEl.value) imgEl.value.src = ''
})
</script>

<template>
  <div class="relative w-full aspect-video bg-linen border border-clay rounded-lg overflow-hidden group">

    <!-- ── 日式工房角標 ──────────────────────── -->
    <div class="absolute top-3 left-3 w-3 h-3 border-t border-l border-stone/40 pointer-events-none z-10"></div>
    <div class="absolute top-3 right-3 w-3 h-3 border-t border-r border-stone/40 pointer-events-none z-10"></div>
    <div class="absolute bottom-3 left-3 w-3 h-3 border-b border-l border-stone/40 pointer-events-none z-10"></div>
    <div class="absolute bottom-3 right-3 w-3 h-3 border-b border-r border-stone/40 pointer-events-none z-10"></div>

    <!-- ── LIVE 時：MJPEG 影像 ───────────────── -->
    <img
      v-if="effectiveUrl"
      ref="imgEl"
      :src="effectiveUrl"
      class="absolute inset-0 w-full h-full object-cover transition-opacity duration-500"
      :class="streamStatus === 'live' ? 'opacity-100' : 'opacity-0'"
      @load="onImgLoad"
      @error="onImgError"
      alt="列印機即時影像"
      draggable="false"
    />

    <!-- ── 頂部狀態 Badge ────────────────────── -->
    <div class="absolute top-4 left-4 z-20 flex items-center gap-2 px-3 py-1 rounded bg-charcoal/50 backdrop-blur-sm text-[11px] tracking-[0.15em] text-cream font-body">
      <!-- LIVE 狀態 -->
      <template v-if="streamStatus === 'live'">
        <span class="w-1.5 h-1.5 rounded-full bg-terracotta animate-pulse"></span>
        <span class="uppercase">Live · Cam 01</span>
      </template>
      <!-- 連線中 -->
      <template v-else-if="streamStatus === 'connecting'">
        <span class="w-1.5 h-1.5 rounded-full bg-stone animate-pulse"></span>
        <span class="uppercase">連線中...</span>
      </template>
      <!-- 錯誤 -->
      <template v-else>
        <span class="w-1.5 h-1.5 rounded-full bg-rose"></span>
        <span class="uppercase">訊號中斷</span>
      </template>
    </div>

    <!-- ── 右上：解析度標示（LIVE 才顯示）──── -->
    <div
      v-if="streamStatus === 'live'"
      class="absolute top-4 right-4 z-20 hidden sm:flex items-center gap-1.5 px-2.5 py-1 rounded bg-charcoal/40 backdrop-blur-sm text-[10px] tracking-widest uppercase text-cream/70 font-body"
    >
      <span>MJPEG</span>
      <span class="text-cream/30">·</span>
      <span>LAN</span>
    </div>

    <!-- ── 連線中 Overlay ────────────────────── -->
    <div
      v-if="streamStatus !== 'live'"
      class="absolute inset-0 flex flex-col items-center justify-center text-center px-6"
    >
      <!-- 背景點點紋 -->
      <div
        class="absolute inset-0 opacity-[0.05]"
        style="background-image: radial-gradient(#2C2825 1px, transparent 1px); background-size: 20px 20px;"
      ></div>

      <div class="relative z-10 flex flex-col items-center">
        <!-- 圖示 -->
        <div class="relative mb-5 flex items-center justify-center">
          <div v-if="streamStatus === 'connecting'" class="absolute w-16 h-16 rounded-full border border-terracotta/20 animate-ping opacity-30"></div>
          <div class="w-12 h-12 rounded-full bg-cream border border-clay flex items-center justify-center">
            <svg class="w-5 h-5" :class="streamStatus === 'error' ? 'text-rose' : 'text-stone'" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
              <path stroke-linecap="round" stroke-linejoin="round" d="M15 10l5-3v10l-5-3v-4z" />
              <rect x="2" y="6" width="13" height="12" rx="2" />
              <circle cx="8" cy="12" r="2" />
            </svg>
          </div>
        </div>

        <h4 class="font-heading text-xl text-charcoal font-medium mb-1">即時影像</h4>
        <p class="text-light-gray text-xs leading-relaxed">
          {{ streamStatus === 'error' ? '攝影機訊號中斷，嘗試重新連線中…' : '正在連接攝影機串流…' }}
        </p>
      </div>
    </div>

    <!-- ── 底部機台標示 ──────────────────────── -->
    <div class="absolute bottom-3.5 left-4 z-20 text-[10px] tracking-wider text-cream/50 uppercase hidden sm:block">
      Ender 3 V3 KE · PEI 磁吸熱床
    </div>

  </div>
</template>
