<script setup>
import { ref, computed, watch, nextTick, onMounted, onUnmounted } from 'vue'

const props = defineProps({
  adminToken: { type: String, default: '' },
})

const MAX_CLIENT_ENTRIES = 4000
const LEVEL_WEIGHT = {
  ALL: 0,
  DEBUG: 10,
  INFO: 20,
  WARNING: 30,
  ERROR: 40,
  CRITICAL: 50,
}

const SERVICE_META = [
  { key: 'all', label: '全部服務' },
  { key: 'backend', label: 'Backend' },
  { key: 'orca', label: 'Orca 切片' },
  { key: 'mailer', label: 'Mailer 郵件' },
]

const entries = ref([])
const pendingEntries = ref([])
const serviceFilter = ref('all')
const levelFilter = ref('ALL')
const searchQuery = ref('')
const paused = ref(false)
const autoScroll = ref(true)
const streamState = ref('connecting') // 'connecting' | 'live' | 'reconnecting' | 'error'
const streamError = ref('')
const servicesStatus = ref({
  backend: { state: 'connecting', detail: '' },
  orca: { state: 'unconfigured', detail: '' },
  mailer: { state: 'unconfigured', detail: '' },
})
const bufferStats = ref({ buffered: 0, capacity: 4000, subscribers: 0 })
const clearingServer = ref(false)
const copied = ref(false)

const viewportRef = ref(null)
let streamController = null
let reconnectTimer = null
let reconnectAttempts = 0
let unmounted = false

function buildHeaders(extra = {}) {
  const headers = {
    'X-CloudPrint-Client': '1',
    ...extra,
  }
  if (props.adminToken && props.adminToken.trim()) {
    headers.Authorization = `Bearer ${props.adminToken.trim()}`
  }
  return headers
}

const serviceCounts = computed(() => {
  const map = { all: entries.value.length, backend: 0, orca: 0, mailer: 0 }
  for (const e of entries.value) {
    const svc = e.service || 'backend'
    if (svc in map) map[svc] += 1
  }
  return map
})

const warningCount = computed(
  () => filteredByService.value.filter((e) => (e.levelno || 0) >= 30 && (e.levelno || 0) < 40).length
)
const errorCount = computed(() => filteredByService.value.filter((e) => (e.levelno || 0) >= 40).length)

const filteredByService = computed(() => {
  if (serviceFilter.value === 'all') return entries.value
  return entries.value.filter((e) => (e.service || 'backend') === serviceFilter.value)
})

const filteredEntries = computed(() => {
  const minWeight = LEVEL_WEIGHT[levelFilter.value] ?? 0
  const q = searchQuery.value.trim().toLowerCase()
  return filteredByService.value.filter((e) => {
    if (minWeight > 0 && (e.levelno ?? LEVEL_WEIGHT[e.level] ?? 0) < minWeight) {
      return false
    }
    if (q) {
      const text = `${e.service || ''} ${e.level || ''} ${e.logger || ''} ${e.message || ''}`.toLowerCase()
      if (!text.includes(q)) return false
    }
    return true
  })
})

function formatLogTime(ts) {
  if (!ts) return '--:--:--'
  const dt = new Date(ts)
  if (Number.isNaN(dt.getTime())) return String(ts)
  const hh = String(dt.getHours()).padStart(2, '0')
  const mm = String(dt.getMinutes()).padStart(2, '0')
  const ss = String(dt.getSeconds()).padStart(2, '0')
  const ms = String(dt.getMilliseconds()).padStart(3, '0')
  return `${hh}:${mm}:${ss}.${ms}`
}

function serviceBadgeClass(service) {
  switch (String(service || 'backend').toLowerCase()) {
    case 'orca':
      return 'bg-sky-500/20 text-sky-300 border-sky-500/40'
    case 'mailer':
      return 'bg-violet-500/20 text-violet-300 border-violet-500/40'
    default:
      return 'bg-stone-500/25 text-stone-200 border-stone-400/35'
  }
}

function serviceStatusDotClass(key) {
  const st = servicesStatus.value?.[key]?.state
  if (st === 'connected') return 'bg-sage'
  if (st === 'error') return 'bg-rose'
  if (st === 'connecting') return 'bg-terracotta animate-pulse'
  return 'bg-stone/50'
}

function serviceStatusTitle(key) {
  const info = servicesStatus.value?.[key]
  if (!info) return ''
  if (info.state === 'connected') return '已連線（即時同步中）'
  if (info.state === 'unconfigured') return info.detail || '尚未設定遠端位址'
  if (info.state === 'error') return `連線異常：${info.detail || '無法連線'}`
  return '連線中…'
}

function levelBadgeClass(level) {
  switch (String(level || '').toUpperCase()) {
    case 'ERROR':
    case 'CRITICAL':
      return 'bg-rose-500/20 text-rose-300 border-rose-500/40'
    case 'WARNING':
      return 'bg-amber-500/20 text-amber-300 border-amber-500/40'
    case 'DEBUG':
      return 'bg-stone-500/20 text-stone-300 border-stone-500/40'
    default:
      return 'bg-emerald-500/15 text-emerald-300 border-emerald-500/35'
  }
}

function rowHighlightClass(level) {
  switch (String(level || '').toUpperCase()) {
    case 'ERROR':
    case 'CRITICAL':
      return 'bg-rose-950/30 hover:bg-rose-950/45'
    case 'WARNING':
      return 'bg-amber-950/20 hover:bg-amber-950/35'
    default:
      return 'hover:bg-white/[0.04]'
  }
}

function scrollToBottom(force = false) {
  if (!force && !autoScroll.value) return
  nextTick(() => {
    const el = viewportRef.value
    if (el) {
      el.scrollTop = el.scrollHeight
    }
  })
}

function onViewportScroll() {
  const el = viewportRef.value
  if (!el) return
  const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 36
  autoScroll.value = nearBottom
}

function normalizeEntry(entry) {
  const service = entry.service || 'backend'
  return {
    ...entry,
    service,
    uid: entry.uid || `${service}:${entry.id}`,
  }
}

function appendEntry(rawEntry) {
  if (!rawEntry || typeof rawEntry !== 'object') return
  const entry = normalizeEntry(rawEntry)
  if (paused.value) {
    pendingEntries.value.push(entry)
    if (pendingEntries.value.length > MAX_CLIENT_ENTRIES) {
      pendingEntries.value.splice(0, pendingEntries.value.length - MAX_CLIENT_ENTRIES)
    }
    return
  }
  entries.value.push(entry)
  if (entries.value.length > MAX_CLIENT_ENTRIES) {
    entries.value.splice(0, entries.value.length - MAX_CLIENT_ENTRIES)
  }
  scrollToBottom()
}

function togglePause() {
  paused.value = !paused.value
  if (!paused.value && pendingEntries.value.length > 0) {
    entries.value.push(...pendingEntries.value)
    pendingEntries.value = []
    if (entries.value.length > MAX_CLIENT_ENTRIES) {
      entries.value.splice(0, entries.value.length - MAX_CLIENT_ENTRIES)
    }
    scrollToBottom(true)
  }
}

function stopStream() {
  if (reconnectTimer) {
    clearTimeout(reconnectTimer)
    reconnectTimer = null
  }
  if (streamController) {
    streamController.abort()
    streamController = null
  }
}

function scheduleReconnect() {
  if (unmounted) return
  if (reconnectTimer) clearTimeout(reconnectTimer)
  reconnectAttempts += 1
  const delayMs = Math.min(2000 * reconnectAttempts, 8000)
  streamState.value = 'reconnecting'
  reconnectTimer = setTimeout(() => {
    startStream()
  }, delayMs)
}

async function startStream() {
  stopStream()
  if (unmounted) return

  streamState.value = reconnectAttempts > 0 ? 'reconnecting' : 'connecting'
  streamError.value = ''

  const controller = new AbortController()
  streamController = controller

  try {
    const resp = await fetch('/api/v1/admin/logs/stream?service=all&tail=1000', {
      method: 'GET',
      headers: buildHeaders({ Accept: 'text/event-stream' }),
      signal: controller.signal,
    })

    if (resp.status === 401 || resp.status === 403) {
      streamState.value = 'error'
      streamError.value = '管理員驗證已失效或權限不足，請重新登入後台。'
      return
    }
    if (!resp.ok || !resp.body) {
      const errData = await resp.json().catch(() => ({}))
      streamState.value = 'error'
      streamError.value = errData.detail || `無法建立日誌串流 (HTTP ${resp.status})`
      if (resp.status >= 500 || resp.status === 429) {
        scheduleReconnect()
      }
      return
    }

    streamState.value = 'live'
    reconnectAttempts = 0

    const reader = resp.body.getReader()
    const decoder = new TextDecoder('utf-8')
    let buffer = ''

    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const blocks = buffer.split('\n\n')
      buffer = blocks.pop() || ''

      for (const block of blocks) {
        const lines = block.split('\n')
        let eventType = 'message'
        const dataLines = []
        for (const line of lines) {
          if (line.startsWith('event:')) {
            eventType = line.slice(6).trim()
          } else if (line.startsWith('data:')) {
            dataLines.push(line.slice(5).trim())
          }
        }
        if (!dataLines.length) continue
        try {
          const payload = JSON.parse(dataLines.join('\n'))
          if (eventType === 'init') {
            entries.value = Array.isArray(payload.entries)
              ? payload.entries.map(normalizeEntry).slice(-MAX_CLIENT_ENTRIES)
              : []
            pendingEntries.value = []
            if (payload.services && typeof payload.services === 'object') {
              servicesStatus.value = { ...servicesStatus.value, ...payload.services }
            }
            bufferStats.value = {
              buffered: payload.buffered ?? entries.value.length,
              capacity: payload.capacity ?? 1000,
              subscribers: payload.subscribers ?? 1,
            }
            scrollToBottom(true)
          } else if (eventType === 'status') {
            if (payload.services && typeof payload.services === 'object') {
              servicesStatus.value = { ...servicesStatus.value, ...payload.services }
            }
          } else if (eventType === 'log') {
            appendEntry(payload)
          }
        } catch (_) {}
      }
    }

    if (!controller.signal.aborted && !unmounted) {
      scheduleReconnect()
    }
  } catch (err) {
    if (err?.name === 'AbortError' || unmounted) return
    streamError.value = `日誌串流中斷：${err?.message || '連線異常'}`
    scheduleReconnect()
  }
}

function clearLocalView() {
  if (serviceFilter.value === 'all') {
    entries.value = []
    pendingEntries.value = []
  } else {
    entries.value = entries.value.filter((e) => (e.service || 'backend') !== serviceFilter.value)
    pendingEntries.value = pendingEntries.value.filter((e) => (e.service || 'backend') !== serviceFilter.value)
  }
}

async function clearServerBuffer() {
  const targetLabel = SERVICE_META.find((s) => s.key === serviceFilter.value)?.label || '全部服務'
  if (!window.confirm(`確定要清空「${targetLabel}」的記憶體日誌緩衝區嗎？（不影響容器 stdout）`)) return
  clearingServer.value = true
  try {
    const resp = await fetch(`/api/v1/admin/logs/clear?service=${encodeURIComponent(serviceFilter.value)}`, {
      method: 'POST',
      headers: buildHeaders(),
    })
    if (resp.ok) {
      clearLocalView()
    }
  } finally {
    clearingServer.value = false
  }
}

function formatEntriesAsText(list) {
  return list
    .map(
      (e) =>
        `${e.ts || ''} | ${String(e.service || 'backend').toUpperCase().padEnd(7)} | ${String(e.level || 'INFO').padEnd(7)} | ${e.logger || ''} | ${e.message || ''}`
    )
    .join('\n')
}

async function copyVisibleLogs() {
  const text = formatEntriesAsText(filteredEntries.value)
  if (!text) return
  try {
    await navigator.clipboard.writeText(text)
    copied.value = true
    setTimeout(() => {
      copied.value = false
    }, 1800)
  } catch (_) {}
}

function downloadLogs() {
  const text = formatEntriesAsText(filteredEntries.value)
  if (!text) return
  const blob = new Blob([text + '\n'], { type: 'text/plain;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19)
  a.href = url
  a.download = `cloudprint-${serviceFilter.value}-logs-${stamp}.log`
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

watch(
  () => props.adminToken,
  () => {
    reconnectAttempts = 0
    startStream()
  }
)

onMounted(() => {
  unmounted = false
  startStream()
})

onUnmounted(() => {
  unmounted = true
  stopStream()
})
</script>

<template>
  <div class="space-y-4">
    <!-- 頂部控制列 -->
    <div class="bg-linen border border-clay rounded-xl p-4 space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <!-- 連線狀態與統計 -->
        <div class="flex flex-wrap items-center gap-2.5">
          <span
            class="inline-flex items-center gap-2 px-2.5 py-1 rounded-full text-xs border"
            :class="
              streamState === 'live' && !paused
                ? 'bg-sage/15 text-sage border-sage/40'
                : paused
                  ? 'bg-amber-500/15 text-amber-800 border-amber-500/40'
                  : streamState === 'error'
                    ? 'bg-rose/10 text-rose border-rose/40'
                    : 'bg-cream text-warm-gray border-clay'
            "
          >
            <span
              class="w-2 h-2 rounded-full"
              :class="
                streamState === 'live' && !paused
                  ? 'bg-sage animate-pulse'
                  : paused
                    ? 'bg-amber-500'
                    : streamState === 'error'
                      ? 'bg-rose'
                      : 'bg-terracotta animate-pulse'
              "
            ></span>
            <span>
              {{
                paused
                  ? `已暫停（待顯示 +${pendingEntries.length}）`
                  : streamState === 'live'
                    ? '多服務即時串流中 (SSE)'
                    : streamState === 'reconnecting'
                      ? '重新連線中…'
                      : streamState === 'error'
                        ? '連線異常'
                        : '連線中…'
              }}
            </span>
          </span>

          <span class="text-xs text-warm-gray">
            顯示 <strong class="text-charcoal font-mono">{{ filteredEntries.length }}</strong> / {{ filteredByService.length }} 筆
          </span>
          <span
            v-if="warningCount > 0"
            class="px-2 py-0.5 rounded-full text-[11px] font-mono bg-amber-500/15 text-amber-800 border border-amber-500/30"
          >
            WARN {{ warningCount }}
          </span>
          <span
            v-if="errorCount > 0"
            class="px-2 py-0.5 rounded-full text-[11px] font-mono bg-rose/15 text-rose border border-rose/30"
          >
            ERR {{ errorCount }}
          </span>
        </div>

        <!-- 操作按鈕群 -->
        <div class="flex flex-wrap items-center gap-2">
          <button
            type="button"
            @click="togglePause"
            class="px-3 py-1.5 rounded-lg text-xs border transition-colors cursor-pointer"
            :class="
              paused
                ? 'bg-terracotta text-cream border-terracotta hover:bg-copper'
                : 'bg-cream text-charcoal border-clay hover:border-terracotta'
            "
          >
            {{ paused ? `▶ 繼續 (${pendingEntries.length})` : '⏸ 暫停捲動' }}
          </button>

          <button
            type="button"
            @click="reconnectAttempts = 0; startStream()"
            class="px-3 py-1.5 rounded-lg text-xs border border-clay bg-cream text-warm-gray hover:text-charcoal hover:border-terracotta transition-colors cursor-pointer"
          >
            ↻ 重連同步
          </button>

          <button
            type="button"
            @click="copyVisibleLogs"
            :disabled="filteredEntries.length === 0"
            class="px-3 py-1.5 rounded-lg text-xs border border-clay bg-cream text-warm-gray hover:text-charcoal hover:border-terracotta transition-colors cursor-pointer disabled:opacity-40"
          >
            {{ copied ? '✓ 已複製' : '複製' }}
          </button>

          <button
            type="button"
            @click="downloadLogs"
            :disabled="filteredEntries.length === 0"
            class="px-3 py-1.5 rounded-lg text-xs border border-clay bg-cream text-warm-gray hover:text-charcoal hover:border-terracotta transition-colors cursor-pointer disabled:opacity-40"
          >
            ⬇ 匯出 .log
          </button>

          <button
            type="button"
            @click="clearLocalView"
            class="px-3 py-1.5 rounded-lg text-xs border border-clay bg-cream text-warm-gray hover:text-charcoal transition-colors cursor-pointer"
          >
            清除畫面
          </button>

          <button
            type="button"
            @click="clearServerBuffer"
            :disabled="clearingServer"
            class="px-3 py-1.5 rounded-lg text-xs border border-rose/40 text-rose hover:bg-rose/10 transition-colors cursor-pointer disabled:opacity-50"
          >
            清空緩衝區
          </button>
        </div>
      </div>

      <!-- 來源服務切換（支援同機 Compose 與跨機 HTTP/HTTPS 彙總） -->
      <div class="flex flex-wrap items-center gap-2 pt-2 border-t border-clay/60">
        <span class="text-[11px] text-warm-gray tracking-wide mr-1">來源服務：</span>
        <button
          v-for="svc in SERVICE_META"
          :key="svc.key"
          type="button"
          @click="serviceFilter = svc.key; scrollToBottom()"
          :title="svc.key === 'all' ? '合併顯示所有已連線微服務日誌' : serviceStatusTitle(svc.key)"
          class="inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs border transition-colors cursor-pointer"
          :class="
            serviceFilter === svc.key
              ? 'bg-charcoal text-cream border-charcoal'
              : 'bg-cream text-warm-gray border-clay hover:border-terracotta'
          "
        >
          <span
            v-if="svc.key !== 'all'"
            class="w-2 h-2 rounded-full shrink-0"
            :class="serviceStatusDotClass(svc.key)"
          ></span>
          <span>{{ svc.label }}</span>
          <span class="font-mono text-[10px] opacity-75">({{ serviceCounts[svc.key] ?? 0 }})</span>
        </button>
      </div>

      <!-- 等級篩選與關鍵字搜尋 -->
      <div class="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-clay/60">
        <div class="flex flex-wrap items-center gap-1.5">
          <button
            v-for="lv in ['ALL', 'INFO', 'WARNING', 'ERROR']"
            :key="lv"
            type="button"
            @click="levelFilter = lv"
            class="px-3 py-1 rounded-full text-xs font-mono border transition-colors cursor-pointer"
            :class="
              levelFilter === lv
                ? 'bg-charcoal text-cream border-charcoal'
                : 'bg-cream text-warm-gray border-clay hover:border-terracotta'
            "
          >
            {{ lv === 'ALL' ? '全部等級' : lv === 'INFO' ? 'INFO+' : lv === 'WARNING' ? 'WARN+' : 'ERROR+' }}
          </button>
        </div>

        <div class="flex flex-wrap items-center gap-3 w-full sm:w-auto">
          <label class="inline-flex items-center gap-1.5 text-xs text-warm-gray cursor-pointer select-none">
            <input v-model="autoScroll" type="checkbox" class="accent-terracotta" />
            <span>自動捲動到底</span>
          </label>
          <input
            v-model="searchQuery"
            type="search"
            placeholder="過濾關鍵字、訂單編號、logger..."
            class="w-full sm:w-72 border border-clay rounded-lg px-3 py-1.5 bg-cream text-xs text-charcoal focus:outline-none focus:border-terracotta"
          />
        </div>
      </div>

      <p v-if="streamError" class="text-xs text-rose bg-rose/10 border border-rose/30 rounded-lg px-3 py-2">
        {{ streamError }}
      </p>
    </div>

    <!-- 終端機日誌檢視區 -->
    <div class="relative rounded-xl border border-charcoal/80 bg-[#1B1A18] shadow-sm overflow-hidden">
      <div
        ref="viewportRef"
        @scroll="onViewportScroll"
        class="h-[540px] overflow-y-auto px-3 py-3 font-mono text-[12px] leading-relaxed text-[#E9E4DC] space-y-0.5"
      >
        <div v-if="filteredEntries.length === 0" class="h-full flex items-center justify-center text-xs text-stone-400">
          {{ entries.length === 0 ? '尚無日誌紀錄，各微服務有新事件時將自動即時顯示。' : '目前篩選條件下沒有符合的日誌。' }}
        </div>

        <div
          v-for="entry in filteredEntries"
          :key="entry.uid"
          class="flex items-start gap-2 px-2 py-1 rounded transition-colors"
          :class="rowHighlightClass(entry.level)"
        >
          <span class="text-stone-500 shrink-0 select-none tabular-nums">
            {{ formatLogTime(entry.ts) }}
          </span>
          <span
            class="px-1.5 py-0.2 rounded border text-[10px] font-semibold tracking-wider shrink-0 uppercase min-w-[58px] text-center"
            :class="serviceBadgeClass(entry.service)"
          >
            {{ entry.service }}
          </span>
          <span
            class="px-1.5 py-0.2 rounded border text-[10px] font-semibold tracking-wider shrink-0 uppercase min-w-[60px] text-center"
            :class="levelBadgeClass(entry.level)"
          >
            {{ entry.level }}
          </span>
          <span class="text-amber-200/75 shrink-0 max-w-[170px] truncate" :title="entry.logger">
            {{ entry.logger }}
          </span>
          <span class="text-[#F2EDE4] whitespace-pre-wrap break-all flex-1 min-w-0">
            {{ entry.message }}
          </span>
        </div>
      </div>

      <!-- 向上翻閱時顯示回到底部懸浮鈕 -->
      <button
        v-if="!autoScroll && filteredEntries.length > 0"
        type="button"
        @click="autoScroll = true; scrollToBottom(true)"
        class="absolute right-4 bottom-11 px-3 py-1.5 rounded-full bg-terracotta text-cream text-xs shadow-lg hover:bg-copper transition-colors cursor-pointer"
      >
        ↓ 跳至最新日誌
      </button>

      <!-- 底部狀態列 -->
      <div class="flex flex-wrap items-center justify-between gap-2 px-4 py-2 bg-[#141311] border-t border-white/10 text-[11px] font-mono text-stone-400">
        <span>透過 HTTP/SSE 跨機彙總 Backend / Orca / Mailer（自動遮罩敏感 Token／密碼）</span>
        <span>
          Orca: {{ servicesStatus.orca?.state || 'unconfigured' }} ·
          Mailer: {{ servicesStatus.mailer?.state || 'unconfigured' }}
        </span>
      </div>
    </div>
  </div>
</template>
