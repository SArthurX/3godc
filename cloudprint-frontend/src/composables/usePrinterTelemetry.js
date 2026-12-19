/**
 * CloudPrint — 列印機遙測 SSE 串流 Composable
 *
 * 連接後端 SSE 端點，每 5 秒接收一次列印機狀態。
 *
 * 使用方式：
 *   const { telemetry, connected, error, start, stop } = usePrinterTelemetry()
 *   onMounted(start)
 *   onUnmounted(stop)
 */

import { ref, readonly } from 'vue'

const DEFAULT_TELEMETRY = {
  nozzle_temp: 0,
  nozzle_target: 0,
  bed_temp: 0,
  bed_target: 0,
  state: 'unknown',
  timeline_status: 'queued',
  filename: '',
  progress: 0,
  print_duration_sec: 0,
  is_connected: false,
  error_message: '',
  stream_url: '',
  snapshot_url: '',
  timestamp: null,
}

export function usePrinterTelemetry() {
  const telemetry = ref({ ...DEFAULT_TELEMETRY })
  const connected = ref(false)
  const error = ref('')

  let eventSource = null
  let currentPrinterId = ''
  let retryTimeout = null
  let retryCount = 0
  const MAX_RETRIES = 10
  const RETRY_BASE_MS = 3000

  function connect(printerId = '') {
    const nextPid = typeof printerId === 'string' ? printerId.trim() : ''
    if (eventSource && currentPrinterId === nextPid) return // 已連線同一機台
    if (eventSource && currentPrinterId !== nextPid) {
      disconnect()
    }
    currentPrinterId = nextPid

    const query = currentPrinterId ? `?printer_id=${encodeURIComponent(currentPrinterId)}` : ''
    const url = `/api/v1/printer/telemetry/stream${query}`
    if (import.meta.env.DEV) {
      console.log('[Telemetry] 連線 SSE:', url)
    }

    eventSource = new EventSource(url)

    eventSource.addEventListener('telemetry', (e) => {
      try {
        const data = JSON.parse(e.data)
        telemetry.value = data
        connected.value = data.is_connected
        error.value = data.error_message || ''
        retryCount = 0 // 成功收到數據，重置重試計數
      } catch (err) {
        console.warn('[Telemetry] 解析失敗:', err)
      }
    })

    eventSource.onerror = () => {
      connected.value = false
      eventSource?.close()
      eventSource = null

      if (retryCount < MAX_RETRIES) {
        const delay = RETRY_BASE_MS * Math.pow(1.5, retryCount)
        retryCount++
        console.warn(`[Telemetry] 連線中斷，${Math.round(delay / 1000)}s 後重試 (${retryCount}/${MAX_RETRIES})`)
        const retryPid = currentPrinterId
        retryTimeout = setTimeout(() => connect(retryPid), delay)
      } else {
        error.value = '無法連線到列印機，請確認伺服器與列印機狀態'
        console.error('[Telemetry] 達到最大重試次數，停止重連')
      }
    }
  }

  function disconnect() {
    const hadConnection = Boolean(eventSource || retryTimeout)
    if (retryTimeout) {
      clearTimeout(retryTimeout)
      retryTimeout = null
    }
    if (eventSource) {
      eventSource.close()
      eventSource = null
    }
    connected.value = false
    retryCount = 0
    if (hadConnection && import.meta.env.DEV) {
      console.log('[Telemetry] SSE 已斷線')
    }
  }

  return {
    telemetry: readonly(telemetry),
    connected: readonly(connected),
    error: readonly(error),
    start: connect,
    stop: disconnect,
  }
}
