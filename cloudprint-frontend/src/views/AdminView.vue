<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'
import AdminCameraModal from '../components/admin/AdminCameraModal.vue'
import AdminLogsTab from '../components/admin/AdminLogsTab.vue'
import AdminPrintersTab from '../components/admin/AdminPrintersTab.vue'
import AdminProfilesTab from '../components/admin/AdminProfilesTab.vue'
import AdminSettingsTab from '../components/admin/AdminSettingsTab.vue'
import AdminStatsTab from '../components/admin/AdminStatsTab.vue'
import OrderGcodeModal from '../components/OrderGcodeModal.vue'
import OrderModelThumb from '../components/OrderModelThumb.vue'
import { loadSiteConfig, slicerConfig } from '../composables/useSiteConfig.js'
import { extractJobIdFromOrder } from '../utils/gcodeThumbnail.js'

const STORAGE_KEY = 'cloudprint_admin_token'

const adminToken = ref(typeof sessionStorage !== 'undefined' ? sessionStorage.getItem(STORAGE_KEY) || '' : '')
const tokenInput = ref(adminToken.value)
const isAuthenticated = ref(false)
const authChecking = ref(true)
const authError = ref('')
const identity = ref('')

const loading = ref(false)
const actionBusyId = ref('')
const downloadingModelId = ref('')
const bannerMessage = ref('')
const bannerIsError = ref(false)

const activeTab = ref('orders') // 'orders' | 'printers' | 'profiles' | 'stats' | 'settings' | 'logs'
const cameraModalOpen = ref(false)
const gcodePreviewOrder = ref(null)
const sliceStats = ref(null)
const sliceStatsLoading = ref(false)
const telegramBusy = ref(false)

const statusFilter = ref('all')
const printerFilter = ref('all')
const searchText = ref('')
const orders = ref([])
const counts = ref({})
const printers = ref([])
const defaultPrinterId = ref('')
const selectedPrinterId = ref('')
const systemConfig = ref(null)

const printersLoading = ref(false)
const savingPrinter = ref(false)
const testingPrinterId = ref('')
const draftPrinterTestResult = ref(null)

const profiles = ref([])
const activeProfileId = ref('')
const profilesLoading = ref(false)
const switchingProfileId = ref('')
const uploadingProfile = ref(false)
const deletingProfileId = ref('')
const profileUploadError = ref('')
const savingConfig = ref(false)

let refreshTimer = null

const STATUS_META = {
  pending_payment: { label: '待付款', cls: 'bg-amber-500/10 text-amber-800 border-amber-500/30' },
  queued: { label: '排隊中', cls: 'bg-terracotta/10 text-terracotta border-terracotta/30' },
  printing: { label: '列印中', cls: 'bg-sage/15 text-sage border-sage/40' },
  completed: { label: '已完成', cls: 'bg-sage/10 text-sage border-sage/30' },
  shipped: { label: '已出貨', cls: 'bg-sage/10 text-sage border-sage/30' },
  payment_failed: { label: '付款失敗', cls: 'bg-rose/10 text-rose border-rose/30' },
  cancelled: { label: '已取消', cls: 'bg-stone/10 text-warm-gray border-clay' },
  failed: { label: '製作失敗', cls: 'bg-rose/10 text-rose border-rose/30' },
  stopped: { label: '已急停', cls: 'bg-rose/10 text-rose border-rose/30' },
}

const FILTER_TABS = [
  { key: 'all', label: '全部' },
  { key: 'pending_payment', label: '待付款' },
  { key: 'queued', label: '排隊中' },
  { key: 'printing', label: '列印中' },
  { key: 'completed', label: '已完成' },
  { key: 'shipped', label: '已出貨' },
  { key: 'payment_failed', label: '付款失敗' },
  { key: 'cancelled', label: '已取消' },
]

const selectedPrinter = computed(() => {
  if (!printers.value.length) return null
  return (
    printers.value.find((p) => p.id === selectedPrinterId.value) ||
    printers.value.find((p) => p.id === defaultPrinterId.value) ||
    printers.value[0]
  )
})

const selectedTelemetry = computed(() => selectedPrinter.value?.telemetry || null)
const selectedCapabilities = computed(() => selectedPrinter.value?.capabilities || {})
const enabledPrinters = computed(() => printers.value.filter((p) => p.enabled !== false))

const displayMachineName = computed(
  () =>
    selectedPrinter.value?.name ||
    systemConfig.value?.site?.printer_display_name ||
    systemConfig.value?.active_profile?.machine_name ||
    '雲端 3D 列印機台'
)

const activeProfile = computed(
  () =>
    profiles.value.find((p) => p.profile_id === activeProfileId.value || p.is_active) ||
    systemConfig.value?.active_profile ||
    null
)

function buildHeaders(extra = {}) {
  const headers = {
    'X-CloudPrint-Client': '1',
    ...extra,
  }
  if (adminToken.value.trim()) {
    headers.Authorization = `Bearer ${adminToken.value.trim()}`
  }
  return headers
}

function showBanner(msg, isError = false) {
  bannerMessage.value = msg
  bannerIsError.value = isError
  if (!isError) {
    setTimeout(() => {
      if (bannerMessage.value === msg) bannerMessage.value = ''
    }, 5000)
  }
}

async function fetchDashboard(silent = false) {
  if (!silent) loading.value = true
  try {
    const resp = await fetch('/api/v1/admin/orders?limit=200', {
      headers: buildHeaders(),
    })
    if (resp.status === 401 || resp.status === 403) {
      isAuthenticated.value = false
      if (!authChecking.value && adminToken.value) {
        authError.value = 'ADMIN_TOKEN 無效或權限不足，請重新確認。'
      }
      return false
    }
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}))
      showBanner(err.detail || `載入失敗 (${resp.status})`, true)
      return false
    }
    const data = await resp.json()
    isAuthenticated.value = true
    authError.value = ''
    identity.value = data.identity || 'admin'
    orders.value = data.orders || []
    counts.value = data.counts || {}
    if (Array.isArray(data.printers)) {
      printers.value = data.printers
      defaultPrinterId.value = data.default_printer_id || ''
      if (!selectedPrinterId.value || !printers.value.some((p) => p.id === selectedPrinterId.value)) {
        selectedPrinterId.value = defaultPrinterId.value || printers.value[0]?.id || ''
      }
    }
    return true
  } catch (err) {
    showBanner(`無法連線到後端: ${err.message}`, true)
    return false
  } finally {
    loading.value = false
    authChecking.value = false
  }
}

async function fetchConfig() {
  try {
    const resp = await fetch('/api/v1/admin/config', { headers: buildHeaders() })
    if (resp.ok) {
      systemConfig.value = await resp.json()
    }
  } catch (_) {}
}

async function fetchProfiles() {
  profilesLoading.value = true
  try {
    const resp = await fetch('/api/v1/admin/slicer/profiles', { headers: buildHeaders() })
    if (resp.ok) {
      const data = await resp.json()
      profiles.value = data.profiles || []
      activeProfileId.value = data.active_profile_id || ''
    }
  } catch (_) {
  } finally {
    profilesLoading.value = false
  }
}

async function submitLogin() {
  authError.value = ''
  adminToken.value = tokenInput.value.trim()
  if (adminToken.value) {
    sessionStorage.setItem(STORAGE_KEY, adminToken.value)
  } else {
    sessionStorage.removeItem(STORAGE_KEY)
  }
  authChecking.value = true
  const ok = await fetchDashboard(false)
  if (ok) {
    await Promise.all([fetchConfig(), fetchProfiles()])
    startAutoRefresh()
  } else if (!authError.value) {
    authError.value = '驗證失敗，請輸入正確的 ADMIN_TOKEN 或透過 Zero Trust 登入。'
  }
}

function logoutAdmin() {
  stopAutoRefresh()
  adminToken.value = ''
  tokenInput.value = ''
  sessionStorage.removeItem(STORAGE_KEY)
  isAuthenticated.value = false
  orders.value = []
}

async function approveOrder(order) {
  const oid = order.id || order.orderId
  actionBusyId.value = oid
  try {
    const resp = await fetch(`/api/v1/admin/orders/${encodeURIComponent(oid)}/approve`, {
      method: 'POST',
      headers: buildHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ reason: '管理員手動放行排隊' }),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      showBanner(data.detail || '放行訂單失敗', true)
      return
    }
    showBanner(`已放行訂單 ${oid} 進入排隊佇列`)
    await fetchDashboard(true)
  } finally {
    actionBusyId.value = ''
  }
}

async function syncOrderPayment(order) {
  const oid = order.id || order.orderId
  actionBusyId.value = oid
  try {
    const resp = await fetch(`/api/v1/admin/orders/${encodeURIComponent(oid)}/sync-payment`, {
      method: 'POST',
      headers: buildHeaders(),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      showBanner(data.detail || '向綠界對帳查詢失敗', true)
      return
    }
    const statusText = data.status ? `（訂單狀態：${data.status}）` : ''
    showBanner(`${data.message || `訂單 ${oid} 對帳完成`}${statusText}`, data.payment_status === 'failed')
    await fetchDashboard(true)
  } finally {
    actionBusyId.value = ''
  }
}

async function cancelOrder(order) {
  const oid = order.id || order.orderId
  if (!window.confirm(`確定要取消訂單 ${oid} 嗎？`)) return
  actionBusyId.value = oid
  try {
    const resp = await fetch(`/api/v1/admin/orders/${encodeURIComponent(oid)}/cancel`, {
      method: 'POST',
      headers: buildHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ reason: '管理員手動取消訂單' }),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      showBanner(data.detail || '取消訂單失敗', true)
      return
    }
    showBanner(`已取消訂單 ${oid}`)
    await fetchDashboard(true)
  } finally {
    actionBusyId.value = ''
  }
}

async function deleteOrder(order) {
  const oid = order.id || order.orderId
  if (!window.confirm(`確定要永久刪除訂單紀錄 ${oid} 嗎？此動作無法復原。`)) return
  actionBusyId.value = oid
  try {
    const resp = await fetch(`/api/v1/admin/orders/${encodeURIComponent(oid)}`, {
      method: 'DELETE',
      headers: buildHeaders(),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      showBanner(data.detail || '刪除訂單失敗', true)
      return
    }
    showBanner(`已刪除訂單紀錄 ${oid}`)
    await fetchDashboard(true)
  } finally {
    actionBusyId.value = ''
  }
}

async function fetchPrinters() {
  printersLoading.value = true
  try {
    const resp = await fetch('/api/v1/admin/printers', { headers: buildHeaders() })
    if (resp.ok) {
      const data = await resp.json()
      printers.value = data.printers || []
      defaultPrinterId.value = data.default_printer_id || ''
      if (!selectedPrinterId.value || !printers.value.some((p) => p.id === selectedPrinterId.value)) {
        selectedPrinterId.value = defaultPrinterId.value || printers.value[0]?.id || ''
      }
    }
  } catch (_) {
  } finally {
    printersLoading.value = false
  }
}

async function createPrinter({ payload, onDone }) {
  savingPrinter.value = true
  try {
    const resp = await fetch('/api/v1/admin/printers', {
      method: 'POST',
      headers: buildHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(payload),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      showBanner(data.detail || '新增列印機失敗', true)
      return
    }
    printers.value = data.printers || printers.value
    defaultPrinterId.value = data.default_printer_id || defaultPrinterId.value
    if (data.printer?.id) selectedPrinterId.value = data.printer.id
    showBanner(data.message || `已新增列印機 ${payload.name}`)
    if (typeof onDone === 'function') onDone()
    await Promise.all([fetchDashboard(true), fetchConfig(), loadSiteConfig(true)])
  } finally {
    savingPrinter.value = false
  }
}

async function updatePrinter({ printerId, payload, onDone }) {
  savingPrinter.value = true
  try {
    const resp = await fetch(`/api/v1/admin/printers/${encodeURIComponent(printerId)}`, {
      method: 'PUT',
      headers: buildHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(payload),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      showBanner(data.detail || '儲存列印機設定失敗', true)
      return
    }
    printers.value = data.printers || printers.value
    defaultPrinterId.value = data.default_printer_id || defaultPrinterId.value
    showBanner(data.message || `已更新列印機 ${payload.name}`)
    if (typeof onDone === 'function') onDone()
    await Promise.all([fetchDashboard(true), fetchConfig(), loadSiteConfig(true)])
  } finally {
    savingPrinter.value = false
  }
}

async function deletePrinter(target) {
  if (!window.confirm(`確定要從群組移除列印機「${target.name}」(${target.id}) 嗎？`)) return
  savingPrinter.value = true
  try {
    const resp = await fetch(`/api/v1/admin/printers/${encodeURIComponent(target.id)}`, {
      method: 'DELETE',
      headers: buildHeaders(),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      showBanner(data.detail || '移除列印機失敗', true)
      return
    }
    printers.value = data.printers || []
    defaultPrinterId.value = data.default_printer_id || ''
    if (selectedPrinterId.value === target.id) {
      selectedPrinterId.value = defaultPrinterId.value || printers.value[0]?.id || ''
    }
    showBanner(data.message || `已移除列印機 ${target.id}`)
    await Promise.all([fetchDashboard(true), fetchConfig(), loadSiteConfig(true)])
  } finally {
    savingPrinter.value = false
  }
}

async function testSavedPrinter(target) {
  testingPrinterId.value = target.id
  try {
    const resp = await fetch(`/api/v1/admin/printers/${encodeURIComponent(target.id)}/test`, {
      method: 'POST',
      headers: buildHeaders(),
    })
    const data = await resp.json().catch(() => ({}))
    const ok = resp.ok && Boolean(data.success || data.connected)
    showBanner(`[${target.name}] ${data.message || data.detail || (ok ? '連線正常' : '連線失敗')}`, !ok)
    await fetchPrinters()
  } finally {
    testingPrinterId.value = ''
  }
}

async function testDraftPrinter(payload) {
  testingPrinterId.value = '__draft__'
  draftPrinterTestResult.value = null
  try {
    const resp = await fetch('/api/v1/admin/printers/test-connection', {
      method: 'POST',
      headers: buildHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(payload),
    })
    const data = await resp.json().catch(() => ({}))
    const ok = resp.ok && Boolean(data.success || data.connected)
    draftPrinterTestResult.value = {
      success: ok,
      message: data.message || data.detail || (ok ? '連線測試通過' : '無法連線至該位址'),
    }
  } catch (err) {
    draftPrinterTestResult.value = {
      success: false,
      message: `測試連線發生錯誤：${err?.message || '網路異常'}`,
    }
  } finally {
    testingPrinterId.value = ''
  }
}

async function assignOrderPrinter(order, newPrinterId) {
  const oid = order.id || order.orderId
  if (!newPrinterId || newPrinterId === order.resolved_printer_id) return
  actionBusyId.value = oid
  try {
    const resp = await fetch(`/api/v1/admin/orders/${encodeURIComponent(oid)}/assign-printer`, {
      method: 'POST',
      headers: buildHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ printer_id: newPrinterId }),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      showBanner(data.detail || '指派機台失敗', true)
      return
    }
    showBanner(data.message || `已改派訂單 ${oid} 至 ${newPrinterId}`)
    await fetchDashboard(true)
  } finally {
    actionBusyId.value = ''
  }
}

async function dispatchPrint(orderId = null, targetPrinterId = null) {
  const pid = targetPrinterId || (orderId ? null : selectedPrinter.value?.id || null)
  const targetName =
    (pid && printers.value.find((p) => p.id === pid)?.name) ||
    selectedPrinter.value?.name ||
    '預設列印機'
  const label = orderId ? `指定訂單 ${orderId}` : `「${targetName}」佇列下一筆訂單`
  if (!window.confirm(`確定要立即將 ${label} 下發給印表機開印嗎？`)) return
  actionBusyId.value = orderId || '__dispatch__'
  try {
    const body = {}
    if (orderId) body.order_id = orderId
    if (pid) body.printer_id = pid
    const resp = await fetch('/api/v1/admin/printer/dispatch', {
      method: 'POST',
      headers: buildHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(body),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok || !data.dispatched) {
      showBanner(data.detail || data.message || '調度開印失敗', true)
      return
    }
    showBanner(data.message || `已開始列印 ${data.order_id}`)
    await fetchDashboard(true)
  } finally {
    actionBusyId.value = ''
  }
}

async function toggleAutoDispatchNext(printer) {
  const target = printer || selectedPrinter.value
  if (!target?.id) return
  const currentlyArmed = Boolean(target.auto_dispatch_next)
  const nextEnabled = !currentlyArmed
  if (nextEnabled && Number(target.queue_count || 0) > 0) {
    const ok = window.confirm(
      `「${target.name}」目前已有 ${target.queue_count} 筆排隊訂單，開啟放行將立即自動開印佇列第一筆（開印後自動解除）。\n請確認熱床已清空，確定要繼續嗎？`
    )
    if (!ok) return
  }

  actionBusyId.value = `__arm_${target.id}`
  try {
    const resp = await fetch(
      `/api/v1/admin/printers/${encodeURIComponent(target.id)}/auto-dispatch-next`,
      {
        method: 'POST',
        headers: buildHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({
          enabled: nextEnabled,
          dispatch_if_queued: true,
        }),
      }
    )
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      showBanner(data.detail || data.message || '切換自動放行失敗', true)
      return
    }
    showBanner(data.message || (data.auto_dispatch_next ? '已開啟自動放行下一單' : '已取消自動放行下一單'))
    await fetchDashboard(true)
  } finally {
    actionBusyId.value = ''
  }
}

async function toggleCustomerCameraStream(printer) {
  const target = printer || selectedPrinter.value
  if (!target?.id) return
  const nextPaused = !Boolean(target.camera_stream_paused)
  actionBusyId.value = `__cam_pause_${target.id}`
  try {
    const resp = await fetch(`/api/v1/admin/printers/${encodeURIComponent(target.id)}/camera-pause`, {
      method: 'POST',
      headers: buildHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ paused: nextPaused }),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      showBanner(data.detail || '切換顧客端即時畫面狀態失敗', true)
      return
    }
    target.camera_stream_paused = Boolean(data.camera_stream_paused)
    showBanner(
      data.message ||
        (target.camera_stream_paused ? '已暫停顧客端即時畫面' : '已恢復顧客端即時畫面')
    )
  } finally {
    actionBusyId.value = ''
  }
}

function getOrderCaps(order) {
  if (order?.printer_capabilities) return order.printer_capabilities
  return {
    supports_remote_dispatch: false,
    supports_telemetry: false,
    supports_manual_status: true,
    artifact_format: order?.source_3mf_filename ? '3mf' : 'gcode',
  }
}

async function downloadOrderArtifact3mf(order) {
  const oid = order.id || order.orderId
  actionBusyId.value = oid
  try {
    const resp = await fetch(`/api/v1/admin/orders/${encodeURIComponent(oid)}/artifact-3mf`, {
      method: 'GET',
      headers: buildHeaders(),
    })
    if (!resp.ok) {
      const errData = await resp.json().catch(() => ({}))
      showBanner(errData.detail || '下載 .3mf 工程檔失敗', true)
      return
    }
    const blob = await resp.blob()
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${order.external_order_id || oid}.3mf`
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
    showBanner(`已開始下載 ${order.external_order_id || oid}.3mf`)
  } finally {
    actionBusyId.value = ''
  }
}

async function downloadSourceModel(order) {
  const oid = order.id || order.orderId
  if (!oid || downloadingModelId.value) return
  downloadingModelId.value = oid
  try {
    const resp = await fetch(`/api/v1/admin/orders/${encodeURIComponent(oid)}/source-model`, {
      method: 'GET',
      headers: buildHeaders(),
    })
    if (!resp.ok) {
      const errData = await resp.json().catch(() => ({}))
      showBanner(errData.detail || `下載原始圖檔失敗 (HTTP ${resp.status})`, true)
      return
    }
    const disp = resp.headers.get('Content-Disposition') || ''
    let filename = `${oid}_model.stl`
    const utf8Match = /filename\*\s*=\s*UTF-8''([^;]+)/i.exec(disp)
    const quotedMatch = /filename\s*=\s*"([^"]+)"/i.exec(disp)
    const plainMatch = /filename\s*=\s*([^;\s]+)/i.exec(disp)
    if (utf8Match?.[1]) {
      try {
        filename = decodeURIComponent(utf8Match[1].trim())
      } catch (_) {
        filename = utf8Match[1].trim()
      }
    } else if (quotedMatch?.[1]) {
      filename = quotedMatch[1].trim()
    } else if (plainMatch?.[1]) {
      filename = plainMatch[1].trim()
    }
    const blob = await resp.blob()
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    document.body.appendChild(a)
    a.click()
    a.remove()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
    showBanner(`已開始下載原始圖檔 ${filename}`)
  } catch (err) {
    showBanner(`下載原始圖檔失敗：${err?.message || '網路異常'}`, true)
  } finally {
    downloadingModelId.value = ''
  }
}

async function markManualOrderStatus(order, targetStatus) {
  const oid = order.id || order.orderId
  const label = targetStatus === 'completed' ? '已完工（將寄出完工通知信）' : '列印中（將寄出開印通知信）'
  if (!window.confirm(`確定要將工單 ${order.external_order_id || oid} 標記為「${label}」嗎？`)) return
  actionBusyId.value = oid
  try {
    const resp = await fetch(`/api/v1/admin/orders/${encodeURIComponent(oid)}/mark-status`, {
      method: 'POST',
      headers: buildHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ status: targetStatus, send_completion_email: true }),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      showBanner(data.detail || '更新工單狀態失敗', true)
      return
    }
    showBanner(`已將工單 ${order.external_order_id || oid} 標記為 ${targetStatus}`)
    await fetchDashboard(true)
  } finally {
    actionBusyId.value = ''
  }
}

async function markOrderShipped(order) {
  const oid = order.id || order.orderId
  const isUpdate = order.status === 'shipped'
  const input = window.prompt(
    isUpdate
      ? `更新訂單 ${order.external_order_id || oid} 的 7-ELEVEN 交貨便單號（留空保持不變）：`
      : `標記訂單 ${order.external_order_id || oid} 為「已出貨」並自動寄出出貨通知信。\n請輸入 7-ELEVEN 交貨便單號（選填，可直接按確定）：`,
    order.tracking_number || ''
  )
  if (input === null) return
  actionBusyId.value = oid
  try {
    const resp = await fetch(`/api/v1/admin/orders/${encodeURIComponent(oid)}/ship`, {
      method: 'POST',
      headers: buildHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({
        tracking_number: input.trim(),
        send_email: !isUpdate,
      }),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      showBanner(data.detail || '標記出貨失敗', true)
      return
    }
    showBanner(
      isUpdate
        ? `已更新訂單 ${oid} 物流單號`
        : `已標記訂單 ${oid} 為已出貨，並排程寄出出貨通知信`
    )
    await fetchDashboard(true)
  } finally {
    actionBusyId.value = ''
  }
}

async function reprintOrder(order) {
  const oid = order.id || order.orderId
  const reason = window.prompt(
    `確定要將訂單 ${order.external_order_id || oid} 加入「重新列印」佇列嗎？\n系統會從本機或 R2 還原切片檔並清除舊縮時，清完熱床後即可按「開印此筆」。\n（選填重印備註，例如：翹邊重印、炒麵重印）`,
    ''
  )
  if (reason === null) return
  actionBusyId.value = oid
  try {
    const resp = await fetch(`/api/v1/admin/orders/${encodeURIComponent(oid)}/reprint`, {
      method: 'POST',
      headers: buildHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({
        dispatch_immediately: false,
        reason: reason.trim(),
      }),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      showBanner(data.detail || '加入重印佇列失敗', true)
      return
    }
    showBanner(data.message || `訂單 ${oid} 已重新排入列印佇列`)
    await fetchDashboard(true)
  } finally {
    actionBusyId.value = ''
  }
}

async function postPrinterAction(endpoint, busyKey, body = null, confirmMsg = '', fallbackMsg = '操作已發送') {
  if (confirmMsg && !window.confirm(confirmMsg)) return
  actionBusyId.value = busyKey
  try {
    const opts = {
      method: 'POST',
      headers: buildHeaders(body ? { 'Content-Type': 'application/json' } : {}),
    }
    if (body) opts.body = JSON.stringify(body)
    const resp = await fetch(endpoint, opts)
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok || data.success === false) {
      showBanner(data.detail || data.message || '機台控制指令失敗', true)
      return
    }
    showBanner(data.message || fallbackMsg)
    await fetchDashboard(true)
  } finally {
    actionBusyId.value = ''
  }
}

function pausePrint() {
  const pid = selectedPrinter.value?.id || null
  return postPrinterAction('/api/v1/admin/printer/pause', '__pause__', { printer_id: pid }, '', '已暫停列印')
}

function resumePrint() {
  const pid = selectedPrinter.value?.id || null
  return postPrinterAction('/api/v1/admin/printer/resume', '__resume__', { printer_id: pid }, '', '已繼續列印')
}

function cancelActivePrint() {
  const pid = selectedPrinter.value?.id || null
  return postPrinterAction(
    '/api/v1/admin/printer/cancel',
    '__cancel_print__',
    { confirm: true, reason: '管理員手動溫和終止列印', printer_id: pid },
    `確定要對「${displayMachineName.value}」發送 CANCEL_PRINT 終止目前列印嗎？此操作只取消任務並停止加熱，不會重啟韌體。`,
    '已終止目前列印任務'
  )
}

function firmwareRestart() {
  const pid = selectedPrinter.value?.id || null
  return postPrinterAction(
    '/api/v1/admin/printer/firmware-restart',
    '__fw_restart__',
    { confirm: true, printer_id: pid },
    `確定要對「${displayMachineName.value}」執行 FIRMWARE_RESTART 重啟韌體嗎？`,
    '已發送韌體重啟指令'
  )
}

function triggerEmergencyStop() {
  const pid = selectedPrinter.value?.id || null
  return postPrinterAction(
    '/api/v1/admin/printer/emergency-stop',
    '__estop__',
    { confirm: true, printer_id: pid },
    `⚠️ 確定要對「${displayMachineName.value}」觸發 M112 緊急停止嗎？這會立即切斷馬達與加熱並使 MCU 進入 shutdown 狀態（需執行韌體重啟才能恢復；若只需停止任務請改按「溫和終止」）。`,
    '已觸發緊急停止 (M112)'
  )
}

async function activateProfile(profileId) {
  switchingProfileId.value = profileId
  try {
    const resp = await fetch(`/api/v1/admin/slicer/profiles/${encodeURIComponent(profileId)}/activate`, {
      method: 'POST',
      headers: buildHeaders(),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      showBanner(data.detail || '切換 3MF 設定檔失敗', true)
      return
    }
    profiles.value = data.profiles || profiles.value
    activeProfileId.value = data.active_profile_id || profileId
    showBanner(data.message || `已切換啟用 ${profileId}.3mf`)
    await Promise.all([fetchConfig(), loadSiteConfig(true)])
  } finally {
    switchingProfileId.value = ''
  }
}

async function bindProfileToPrinter({ profileId, printerId }) {
  if (!profileId || !printerId) return
  switchingProfileId.value = `${profileId}:${printerId}`
  try {
    const resp = await fetch(`/api/v1/admin/slicer/profiles/${encodeURIComponent(profileId)}/activate`, {
      method: 'POST',
      headers: buildHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ printer_id: printerId }),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      showBanner(data.detail || '綁定機台 3MF 設定檔失敗', true)
      return
    }
    profiles.value = data.profiles || profiles.value
    if (data.active_profile_id !== undefined) {
      activeProfileId.value = data.active_profile_id || activeProfileId.value
    }
    if (Array.isArray(data.printers)) {
      printers.value = data.printers
    }
    showBanner(data.message || `已將 ${profileId}.3mf 綁定至機台`)
    await Promise.all([fetchConfig(), loadSiteConfig(true)])
  } finally {
    switchingProfileId.value = ''
  }
}

async function uploadProfile({ file, profileId, setActive, printerId }) {
  if (!file) return
  uploadingProfile.value = true
  profileUploadError.value = ''
  try {
    // 預先將檔案讀入記憶體 Blob，避免 Safari 檔案句柄失效（如 iCloud 同步或匯出覆寫）導致 TypeError: Load failed
    let fileBlob
    try {
      const buf = await file.arrayBuffer()
      fileBlob = new Blob([buf], { type: 'application/octet-stream' })
    } catch (_) {
      const msg = `無法讀取本機檔案「${file.name}」（可能已被移動或重新覆寫），請重新選取檔案後再上傳。`
      profileUploadError.value = msg
      showBanner(msg, true)
      return
    }

    const formData = new FormData()
    formData.append('file', fileBlob, file.name || 'profile.3mf')
    if (profileId) {
      formData.append('profile_id', profileId)
    }
    formData.append('set_active', setActive ? 'true' : 'false')
    if (printerId) {
      formData.append('printer_id', printerId)
    }

    const resp = await fetch('/api/v1/admin/slicer/profiles', {
      method: 'POST',
      headers: buildHeaders(),
      body: formData,
      redirect: 'manual',
    })

    if (resp.type === 'opaqueredirect' || (resp.status >= 300 && resp.status < 400)) {
      const msg = '管理員登入工作階段（Cloudflare Access）已過期，請重新整理頁面（⌘R / F5）重新驗證後再上傳。'
      profileUploadError.value = msg
      showBanner(msg, true)
      return
    }

    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      const msg =
        typeof data.detail === 'string'
          ? data.detail
          : data.detail?.detail || `上傳 3MF 設定檔失敗 (HTTP ${resp.status})`
      profileUploadError.value = msg
      showBanner(msg, true)
      return
    }
    profiles.value = data.profiles || profiles.value
    if (data.active_profile_id !== undefined) {
      activeProfileId.value = data.active_profile_id || ''
    }
    if (Array.isArray(data.printers)) {
      printers.value = data.printers
    }
    const baseMsg = data.message || `已上傳 ${data.profile?.profile_id || ''}.3mf`
    const finalMsg = data.orca_sync_warning ? `${baseMsg}（注意：${data.orca_sync_warning}）` : baseMsg
    showBanner(finalMsg, Boolean(data.orca_sync_warning))
    await Promise.all([fetchConfig(), loadSiteConfig(true)])
  } catch (err) {
    const rawMsg = err?.message || '請稍後重試'
    const hint =
      /load failed|failed to fetch|networkerror/i.test(rawMsg)
        ? '（常見原因：Cloudflare Access 登入過期、Safari 檔案讀取中斷或網路連線重置，請重新整理頁面後重試）'
        : ''
    const msg = `上傳時發生連線錯誤：${rawMsg}${hint}`
    profileUploadError.value = msg
    showBanner(msg, true)
  } finally {
    uploadingProfile.value = false
  }
}

async function deleteProfile(profileId) {
  deletingProfileId.value = profileId
  try {
    const resp = await fetch(`/api/v1/admin/slicer/profiles/${encodeURIComponent(profileId)}`, {
      method: 'DELETE',
      headers: buildHeaders(),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      showBanner(data.detail || '刪除 3MF 設定檔失敗', true)
      return
    }
    profiles.value = data.profiles || profiles.value
    if (data.active_profile_id !== undefined) {
      activeProfileId.value = data.active_profile_id || ''
    }
    if (Array.isArray(data.printers)) {
      printers.value = data.printers
    }
    const baseMsg = data.message || `已刪除 ${profileId}.3mf`
    const finalMsg = data.orca_sync_warning ? `${baseMsg}（注意：${data.orca_sync_warning}）` : baseMsg
    showBanner(finalMsg, Boolean(data.orca_sync_warning))
    await Promise.all([fetchConfig(), loadSiteConfig(true)])
  } finally {
    deletingProfileId.value = ''
  }
}

async function saveRuntimeConfig(payload) {
  savingConfig.value = true
  try {
    const resp = await fetch('/api/v1/admin/config', {
      method: 'PUT',
      headers: buildHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(payload),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      showBanner(data.detail || '儲存設定失敗', true)
      return
    }
    systemConfig.value = data
    await loadSiteConfig(true)
    showBanner('✓ 已儲存系統設定並即時同步至前後端！')
  } finally {
    savingConfig.value = false
  }
}

async function fetchSliceStats() {
  sliceStatsLoading.value = true
  try {
    const resp = await fetch('/api/v1/admin/stats/slices?days=14', { headers: buildHeaders() })
    if (!resp.ok) return
    sliceStats.value = await resp.json()
  } catch (_) {
  } finally {
    sliceStatsLoading.value = false
  }
}

async function testTelegramNotification({ bot_token, chat_id }) {
  telegramBusy.value = true
  try {
    const resp = await fetch('/api/v1/admin/notifications/telegram/test', {
      method: 'POST',
      headers: buildHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ bot_token: bot_token || null, chat_id: chat_id || null }),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      showBanner(data.detail || 'Telegram 測試推播失敗', true)
      return
    }
    showBanner(data.message || '已發送 Telegram 測試推播！')
  } finally {
    telegramBusy.value = false
  }
}

async function detectTelegramChat({ bot_token, onDetected }) {
  telegramBusy.value = true
  try {
    const resp = await fetch('/api/v1/admin/notifications/telegram/detect-chat', {
      method: 'POST',
      headers: buildHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ bot_token: bot_token || null }),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      showBanner(data.detail || '無法偵測 Telegram Chat ID', true)
      return
    }
    if (typeof onDetected === 'function') {
      onDetected(data.chat_id)
    }
    showBanner(`已偵測到 Chat ID：${data.chat_id}（${data.label || data.chat_type || 'Telegram'}），請記得按儲存套用！`)
  } finally {
    telegramBusy.value = false
  }
}

function getOrderNote(order) {
  return String(
    order?.shipping?.combineNotes ||
      order?.shipping?.combine_notes ||
      order?.combine_notes ||
      ''
  ).trim()
}

function getOrderProfileMeta(order) {
  const matched =
    (order?.profile_id && profiles.value.find((p) => p.profile_id === order.profile_id)) ||
    activeProfile.value ||
    null
  const rawSlot = order?.ams_slot ?? order?.filament_slot
  const slotNum =
    rawSlot !== null && rawSlot !== undefined && rawSlot !== '' && Number.isInteger(Number(rawSlot))
      ? Number(rawSlot)
      : null
  const matchedSlot =
    slotNum !== null && Array.isArray(matched?.filament_slots)
      ? matched.filament_slots.find((s) => Number(s.slot) === slotNum) || null
      : null
  const bv = order?.build_volume || matched?.build_volume || slicerConfig.buildVolume || null
  const color = String(
    order?.filament_color ||
      matchedSlot?.filament_color ||
      matched?.filament_color ||
      slicerConfig.filamentColor ||
      ''
  ).trim()
  return { buildVolume: bv, filamentColor: color }
}

function getOrderPreviewSubtitle(order) {
  const parts = []
  if (order?.customer?.name) parts.push(order.customer.name)
  if (order?.pricing?.weight_g != null) parts.push(`${order.pricing.weight_g}g`)
  if (order?.pricing?.estimated_print_time_human) parts.push(order.pricing.estimated_print_time_human)
  return parts.join(' · ')
}

function openGcodeModal(order) {
  const jobId = extractJobIdFromOrder(order)
  if (!jobId) return
  const { buildVolume, filamentColor } = getOrderProfileMeta(order)
  gcodePreviewOrder.value = {
    jobId,
    title: `${order.id || order.orderId || jobId}`,
    subtitle: getOrderPreviewSubtitle(order),
    buildVolume,
    filamentColor,
  }
}

const filteredOrders = computed(() => {
  const q = searchText.value.trim().toLowerCase()
  return orders.value.filter((o) => {
    if (statusFilter.value !== 'all' && o.status !== statusFilter.value) return false
    if (printerFilter.value !== 'all' && (o.resolved_printer_id || '') !== printerFilter.value) return false
    if (!q) return true
    const oid = String(o.id || o.orderId || '').toLowerCase()
    const extId = String(o.external_order_id || '').toLowerCase()
    const mountain = String(o.product_metadata?.mountain_name || '').toLowerCase()
    const printerLabel = String(o.printer_name || o.resolved_printer_id || o.printer_tag || '').toLowerCase()
    const name = String(o.customer?.name || '').toLowerCase()
    const phone = String(o.customer?.phone || '').toLowerCase()
    const email = String(o.customer?.email || o.customer_email || '').toLowerCase()
    const trade = String(o.trade_no || '').toLowerCase()
    const note = getOrderNote(o).toLowerCase()
    return (
      oid.includes(q) ||
      extId.includes(q) ||
      mountain.includes(q) ||
      printerLabel.includes(q) ||
      name.includes(q) ||
      phone.includes(q) ||
      email.includes(q) ||
      trade.includes(q) ||
      note.includes(q)
    )
  })
})

function isProfileMismatch(order) {
  if (!getOrderCaps(order).supports_remote_dispatch) return false
  const targetPrinter = printers.value.find((p) => p.id === order.resolved_printer_id)
  if (targetPrinter && Array.isArray(targetPrinter.profile_ids) && targetPrinter.profile_ids.length > 0) {
    return Boolean(order.status === 'queued' && order.profile_id && !targetPrinter.profile_ids.includes(order.profile_id))
  }
  const activeHash = activeProfile.value?.config_hash
  const activeId = activeProfile.value?.profile_id
  if (!activeHash && !activeId) return false
  return Boolean(
    order.status === 'queued' &&
      ((order.profile_id && activeId && order.profile_id !== activeId) ||
        (order.config_hash && activeHash && order.config_hash !== activeHash))
  )
}

function formatTime(iso) {
  if (!iso) return '—'
  try {
    return new Date(iso).toLocaleString('zh-TW', {
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
    })
  } catch (_) {
    return iso
  }
}

function getStatusMeta(st) {
  return STATUS_META[st] || { label: st || '未知', cls: 'bg-cream text-warm-gray border-clay' }
}

function startAutoRefresh() {
  stopAutoRefresh()
  refreshTimer = setInterval(() => {
    if (isAuthenticated.value) fetchDashboard(true)
  }, 10000)
}

function stopAutoRefresh() {
  if (refreshTimer) {
    clearInterval(refreshTimer)
    refreshTimer = null
  }
}

onMounted(async () => {
  loadSiteConfig()
  const ok = await fetchDashboard(false)
  if (ok) {
    await Promise.all([fetchConfig(), fetchProfiles()])
    startAutoRefresh()
  }
})

onUnmounted(() => {
  stopAutoRefresh()
})
</script>

<template>
  <div class="max-w-6xl mx-auto px-3 sm:px-6 py-5 sm:py-8">
    <!-- 載入驗證狀態 -->
    <div v-if="authChecking" class="py-24 text-center text-sm text-warm-gray">
      正在驗證管理員權限...
    </div>

    <!-- 未驗證：登入卡片 -->
    <div v-else-if="!isAuthenticated" class="max-w-md mx-auto my-12 bg-linen border border-clay rounded-xl p-8 shadow-xs">
      <p class="text-[11px] tracking-[0.2em] uppercase text-warm-gray mb-1">Admin Console</p>
      <h1 class="font-heading text-2xl text-charcoal font-medium mb-2">工坊管理後台登入</h1>
      <p class="text-xs text-warm-gray leading-relaxed mb-6">
        支援 <code class="px-1 py-0.5 bg-cream rounded">ADMIN_TOKEN</code> 驗證: 請輸入管理員密碼。
      </p>

      <form @submit.prevent="submitLogin" class="space-y-4">
        <div>
          <label class="block text-xs text-warm-gray mb-1.5">管理員權杖 (ADMIN_TOKEN)</label>
          <input
            v-model="tokenInput"
            type="password"
            placeholder="輸入 .env 中的 ADMIN_TOKEN"
            class="w-full border border-clay rounded px-3.5 py-2.5 bg-cream text-sm text-charcoal focus:outline-none focus:border-terracotta"
            required
          />
        </div>
        <div v-if="authError" class="p-3 rounded bg-rose/10 border border-rose/30 text-xs text-rose">
          {{ authError }}
        </div>
        <button
          type="submit"
          class="w-full bg-terracotta text-cream hover:bg-copper rounded px-5 py-2.5 text-sm tracking-wide cursor-pointer transition-colors"
        >
          進入後台
        </button>
      </form>
    </div>

    <!-- 已驗證：管理主畫面 -->
    <div v-else class="space-y-6 animate-fade-in">
      <!-- 頂部標題列 -->
      <div class="flex flex-wrap items-center justify-between gap-3 sm:gap-4 pb-4 border-b border-clay/60">
        <div class="min-w-0">
          <p class="text-[11px] tracking-[0.2em] uppercase text-warm-gray">Atelier Admin Console</p>
          <h1 class="font-heading text-2xl sm:text-3xl text-charcoal font-medium">工坊訂單與機台控制台</h1>
        </div>
        <div class="flex flex-wrap items-center gap-2 sm:gap-3 text-xs">
          <span class="px-2.5 py-1 rounded-full bg-linen border border-clay text-warm-gray">
            身分：{{ identity }}
          </span>
          <button
            @click="fetchDashboard(false)"
            :disabled="loading"
            class="px-3 py-1.5 rounded border border-clay bg-cream hover:border-terracotta text-charcoal cursor-pointer transition-colors disabled:opacity-50"
          >
            {{ loading ? '同步中...' : '立即刷新' }}
          </button>
          <button
            v-if="adminToken"
            @click="logoutAdmin"
            class="px-3 py-1.5 rounded border border-clay bg-cream hover:border-rose text-warm-gray hover:text-rose cursor-pointer transition-colors"
          >
            清除 Token
          </button>
        </div>
      </div>

      <!-- 操作結果提示 -->
      <div
        v-if="bannerMessage"
        class="p-3.5 rounded-lg border text-xs flex items-center justify-between gap-4"
        :class="bannerIsError ? 'bg-rose/10 border-rose/30 text-rose' : 'bg-sage/15 border-sage/40 text-charcoal'"
      >
        <span>{{ bannerMessage }}</span>
        <button @click="bannerMessage = ''" class="underline cursor-pointer shrink-0">關閉</button>
      </div>

      <!-- 多機台即時狀態與控制列 -->
      <div class="bg-linen border border-clay rounded-xl p-4 sm:p-6 space-y-4">
        <!-- 機台切換列（多機台時可快速檢視與切換控制對象） -->
        <div v-if="printers.length > 0" class="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-clay/60">
          <div class="flex flex-wrap items-center gap-2">
            <button
              v-for="p in printers"
              :key="p.id"
              type="button"
              @click="selectedPrinterId = p.id"
              class="inline-flex items-center gap-2 px-3 py-1.5 rounded-lg border text-xs transition-colors cursor-pointer"
              :class="
                selectedPrinter?.id === p.id
                  ? 'bg-charcoal text-cream border-charcoal'
                  : 'bg-cream text-charcoal border-clay hover:border-terracotta'
              "
            >
              <span
                class="w-2 h-2 rounded-full shrink-0"
                :class="
                  !p.enabled
                    ? 'bg-stone'
                    : p.capabilities?.supports_telemetry
                      ? p.telemetry?.is_connected
                        ? 'bg-sage'
                        : 'bg-rose'
                      : 'bg-indigo-400'
                "
              ></span>
              <span class="font-medium">{{ p.name }}</span>
              <span
                v-if="p.auto_dispatch_next"
                class="px-1.5 py-0.2 rounded-full text-[10px] font-medium"
                :class="selectedPrinter?.id === p.id ? 'bg-sage text-cream' : 'bg-sage/20 text-sage'"
                title="已放行下一單自動開印（開印後自動解除）"
              >
                ⚡放行
              </span>
              <span
                v-if="p.queue_count > 0"
                class="px-1.5 py-0.2 rounded-full text-[10px] font-mono"
                :class="selectedPrinter?.id === p.id ? 'bg-cream/20 text-cream' : 'bg-terracotta/15 text-terracotta'"
              >
                待印 {{ p.queue_count }}
              </span>
            </button>
          </div>
          <button
            type="button"
            @click="activeTab = 'printers'; fetchPrinters()"
            class="text-[11px] text-warm-gray hover:text-terracotta underline cursor-pointer"
          >
            管理機台群組 ({{ printers.length }}) →
          </button>
        </div>

        <!-- 無任何已註冊機台時的引導提示 -->
        <div v-if="!selectedPrinter" class="flex flex-wrap items-center justify-between gap-4">
          <div class="space-y-1">
            <h2 class="font-heading text-lg text-charcoal font-medium">尚未註冊列印機</h2>
            <p class="text-xs text-warm-gray">
              點擊右側按鈕前往「印表機群組管理」新增 Klipper / Moonraker 或手動履約機台（如 Bambu A1 Mini AMS）。
            </p>
          </div>
          <button
            type="button"
            @click="activeTab = 'printers'; fetchPrinters()"
            class="px-4 py-2 rounded bg-terracotta text-cream hover:bg-copper text-xs font-medium cursor-pointer"
          >
            + 新增第一台列印機
          </button>
        </div>

        <!-- 當前選中機台之狀態與能力驅動控制群 -->
        <div v-else class="flex flex-wrap items-start justify-between gap-4">
          <div class="space-y-2">
            <div class="flex flex-wrap items-center gap-2.5">
              <span
                class="w-2.5 h-2.5 rounded-full"
                :class="
                  !selectedPrinter.enabled
                    ? 'bg-stone'
                    : selectedCapabilities.supports_telemetry
                      ? selectedTelemetry?.is_connected
                        ? 'bg-sage'
                        : 'bg-rose'
                      : 'bg-indigo-500'
                "
              ></span>
              <h2 class="font-heading text-lg text-charcoal font-medium">
                {{ displayMachineName }}：{{
                  !selectedPrinter.enabled
                    ? '已停用'
                    : selectedCapabilities.supports_telemetry
                      ? selectedTelemetry?.is_connected
                        ? selectedTelemetry.timeline_status === 'heating'
                          ? '預熱準備中'
                          : selectedTelemetry.state || '已連線'
                        : '離線 / 未連線'
                      : '手動／檔案匯出履約就緒'
                }}
              </h2>
              <span class="px-2 py-0.5 rounded text-[10px] font-mono bg-cream border border-clay text-warm-gray">
                {{ selectedPrinter.driver }} · .{{ selectedCapabilities.artifact_format || selectedPrinter.artifact_format }}
              </span>
              <span
                v-if="selectedPrinter.is_default && activeProfile"
                class="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] bg-cream border border-clay text-charcoal"
              >
                <span
                  v-if="activeProfile.filament_color"
                  class="w-2 h-2 rounded-full border border-charcoal/20"
                  :style="{ backgroundColor: activeProfile.filament_color }"
                ></span>
                {{ activeProfile.profile_id }}.3mf · {{ activeProfile.filament_type }} ({{ activeProfile.filament_name }})
              </span>
            </div>

            <div v-if="selectedCapabilities.supports_telemetry" class="flex flex-wrap items-center gap-4 text-xs text-warm-gray">
              <span>噴嘴：{{ selectedTelemetry?.nozzle_temp ?? 0 }}°C / {{ selectedTelemetry?.nozzle_target ?? 0 }}°C</span>
              <span>熱床：{{ selectedTelemetry?.bed_temp ?? 0 }}°C / {{ selectedTelemetry?.bed_target ?? 0 }}°C</span>
              <span v-if="selectedTelemetry?.state === 'printing' || selectedTelemetry?.state === 'paused'">
                進度：{{ selectedTelemetry?.progress ?? 0 }}%（{{ selectedTelemetry?.raw_filename || selectedTelemetry?.filename || '列印中' }}）
              </span>
              <span v-if="selectedTelemetry?.state === 'error'" class="text-rose font-medium">
                機台目前處於 Error／MCU Shutdown 狀態，請檢查平台後按「韌體重啟」復歸
              </span>
            </div>
            <div v-else class="flex flex-wrap items-center gap-3 text-xs text-warm-gray">
              <span>最多 {{ selectedCapabilities.max_colors || 1 }} 色</span>
              <span>· 待印佇列 <strong class="text-charcoal">{{ selectedPrinter.queue_count ?? 0 }}</strong> 筆</span>
              <span>· 請於下方訂單列下載 <code class="px-1 bg-cream rounded">.{{ selectedCapabilities.artifact_format || '3mf' }}</code> 並手動標記狀態</span>
            </div>
          </div>

          <!-- 控制按鈕群：完全依機台 Capabilities 動態呈現 -->
          <div class="flex flex-wrap items-center gap-2">
            <button
              v-if="selectedCapabilities.supports_camera"
              type="button"
              @click="cameraModalOpen = true"
              :disabled="!selectedPrinter.enabled || (selectedCapabilities.supports_telemetry && !selectedTelemetry?.is_connected)"
              :title="
                !selectedPrinter.enabled
                  ? '機台已停用'
                  : selectedCapabilities.supports_telemetry && !selectedTelemetry?.is_connected
                    ? '機台離線或關機中，暫無法開啟鏡頭'
                    : '開啟即時鏡頭'
              "
              class="px-3.5 py-2 rounded border border-clay bg-cream hover:border-terracotta text-xs text-charcoal cursor-pointer transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
            >
              📷 即時鏡頭
            </button>

            <button
              v-if="selectedCapabilities.supports_remote_dispatch"
              type="button"
              @click="dispatchPrint(null, selectedPrinter.id)"
              :disabled="actionBusyId === '__dispatch__' || !selectedPrinter.enabled"
              class="px-4 py-2 rounded bg-terracotta text-cream hover:bg-copper text-xs tracking-wide cursor-pointer transition-colors disabled:opacity-50"
            >
              ▶ 開印下一筆 (FIFO)
            </button>

            <button
              v-if="selectedCapabilities.supports_remote_dispatch"
              type="button"
              @click="toggleAutoDispatchNext(selectedPrinter)"
              :disabled="
                actionBusyId === `__arm_${selectedPrinter.id}` ||
                !selectedPrinter.enabled ||
                (!selectedPrinter.auto_dispatch_next &&
                  (selectedTelemetry?.state === 'printing' || selectedTelemetry?.state === 'paused'))
              "
              class="inline-flex items-center gap-1.5 px-3.5 py-2 rounded border text-xs tracking-wide cursor-pointer transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
              :class="
                selectedPrinter.auto_dispatch_next
                  ? 'bg-sage text-cream border-sage hover:opacity-90'
                  : 'bg-cream text-charcoal border-sage/50 hover:border-sage hover:bg-sage/10'
              "
              :title="
                selectedPrinter.auto_dispatch_next
                  ? '目前處於自動放行待命：下一筆新單入列將自動開印並自動解除。點此可取消。'
                  : '確認熱床已清空後開啟：下一筆入列訂單將自動開印，開印後自動解除防止撞機。'
              "
            >
              <span
                v-if="selectedPrinter.auto_dispatch_next"
                class="w-1.5 h-1.5 rounded-full bg-cream animate-pulse shrink-0"
              ></span>
              <span>
                {{
                  selectedPrinter.auto_dispatch_next
                    ? '已放行下一單（點此取消）'
                    : '⚡ 放行下一單自動開印'
                }}
              </span>
            </button>

            <button
              v-if="selectedCapabilities.supports_camera && selectedPrinter"
              type="button"
              @click="toggleCustomerCameraStream(selectedPrinter)"
              :disabled="!!actionBusyId"
              class="px-3.5 py-2 rounded border text-xs cursor-pointer transition-colors disabled:opacity-50"
              :class="
                selectedPrinter.camera_stream_paused
                  ? 'border-amber-600 bg-amber-600 text-cream hover:bg-amber-700'
                  : 'border-amber-600/40 bg-amber-500/10 text-amber-900 hover:bg-amber-500/20'
              "
              :title="
                selectedPrinter.camera_stream_paused
                  ? '顧客端畫面目前隱藏中（管理員仍可觀看），點此恢復對外串流'
                  : '暫停對顧客端推送即時畫面（管理員仍可監看），方便現場巡檢或排除異常'
              "
            >
              {{ selectedPrinter.camera_stream_paused ? '👁 恢復顧客畫面' : '🙈 暫停顧客畫面' }}
            </button>

            <button
              v-if="selectedCapabilities.supports_pause_resume && selectedTelemetry?.state === 'printing'"
              type="button"
              @click="pausePrint"
              :disabled="!!actionBusyId"
              class="px-3.5 py-2 rounded border border-amber-600/40 bg-amber-500/10 text-amber-900 hover:bg-amber-500/20 text-xs cursor-pointer transition-colors disabled:opacity-50"
            >
              ⏸ 暫停列印
            </button>

            <button
              v-if="selectedCapabilities.supports_pause_resume && selectedTelemetry?.state === 'paused'"
              type="button"
              @click="resumePrint"
              :disabled="!!actionBusyId"
              class="px-3.5 py-2 rounded bg-sage text-cream hover:opacity-90 text-xs cursor-pointer transition-opacity disabled:opacity-50"
            >
              ▶ 繼續列印
            </button>

            <button
              v-if="selectedCapabilities.supports_cancel && (selectedTelemetry?.state === 'printing' || selectedTelemetry?.state === 'paused')"
              type="button"
              @click="cancelActivePrint"
              :disabled="!!actionBusyId"
              class="px-3.5 py-2 rounded border border-rose/50 bg-cream text-rose hover:bg-rose/10 text-xs cursor-pointer transition-colors disabled:opacity-50"
              title="發送 CANCEL_PRINT，安全中止任務與加熱而不重啟韌體"
            >
              ⏹ 溫和終止列印
            </button>

            <button
              v-if="selectedCapabilities.supports_firmware_restart && (selectedTelemetry?.state === 'error' || !selectedTelemetry?.is_connected)"
              type="button"
              @click="firmwareRestart"
              :disabled="!!actionBusyId"
              class="px-3.5 py-2 rounded border border-charcoal/40 bg-charcoal text-cream hover:bg-black text-xs cursor-pointer transition-colors disabled:opacity-50"
              title="執行 FIRMWARE_RESTART，通常用於 M112 急停後恢復 Klipper MCU"
            >
              🔄 韌體重啟
            </button>

            <button
              v-if="selectedCapabilities.supports_emergency_stop"
              type="button"
              @click="triggerEmergencyStop"
              :disabled="!!actionBusyId"
              class="px-3.5 py-2 rounded bg-rose text-cream hover:opacity-90 text-xs tracking-wide cursor-pointer transition-opacity disabled:opacity-50"
              title="危險：M112 硬體急停會關閉 MCU，須重啟韌體才能恢復"
            >
              🛑 緊急停止 (M112)
            </button>
          </div>
        </div>
      </div>

      <!-- 主分頁切換列（5 大模組） -->
      <div class="flex items-center gap-2 overflow-x-auto pb-3 -mx-3 px-3 sm:mx-0 sm:px-0 sm:flex-wrap border-b border-clay/70">
        <button
          type="button"
          @click="activeTab = 'orders'"
          class="px-3.5 sm:px-4 py-2 rounded-lg text-xs font-medium transition-colors cursor-pointer shrink-0 whitespace-nowrap"
          :class="
            activeTab === 'orders'
              ? 'bg-charcoal text-cream'
              : 'bg-linen border border-clay text-warm-gray hover:text-charcoal'
          "
        >
          📋 訂單與佇列調度 ({{ counts.all ?? orders.length }})
        </button>

        <button
          type="button"
          @click="activeTab = 'printers'; fetchPrinters()"
          class="px-3.5 sm:px-4 py-2 rounded-lg text-xs font-medium transition-colors cursor-pointer shrink-0 whitespace-nowrap"
          :class="
            activeTab === 'printers'
              ? 'bg-charcoal text-cream'
              : 'bg-linen border border-clay text-warm-gray hover:text-charcoal'
          "
        >
          🖨️ 印表機群組管理 ({{ printers.length }})
        </button>

        <button
          type="button"
          @click="activeTab = 'profiles'; fetchProfiles()"
          class="px-3.5 sm:px-4 py-2 rounded-lg text-xs font-medium transition-colors cursor-pointer shrink-0 whitespace-nowrap"
          :class="
            activeTab === 'profiles'
              ? 'bg-charcoal text-cream'
              : 'bg-linen border border-clay text-warm-gray hover:text-charcoal'
          "
        >
          🧵 3MF 設定檔與材質 ({{ profiles.length }})
        </button>

        <button
          type="button"
          @click="activeTab = 'stats'; fetchSliceStats()"
          class="px-3.5 sm:px-4 py-2 rounded-lg text-xs font-medium transition-colors cursor-pointer shrink-0 whitespace-nowrap"
          :class="
            activeTab === 'stats'
              ? 'bg-charcoal text-cream'
              : 'bg-linen border border-clay text-warm-gray hover:text-charcoal'
          "
        >
          📊 切片統計
        </button>

        <button
          type="button"
          @click="activeTab = 'settings'; fetchConfig()"
          class="px-3.5 sm:px-4 py-2 rounded-lg text-xs font-medium transition-colors cursor-pointer shrink-0 whitespace-nowrap"
          :class="
            activeTab === 'settings'
              ? 'bg-charcoal text-cream'
              : 'bg-linen border border-clay text-warm-gray hover:text-charcoal'
          "
        >
          ⚙️ 計價・金流・系統設定
        </button>

        <button
          type="button"
          @click="activeTab = 'logs'"
          class="px-3.5 sm:px-4 py-2 rounded-lg text-xs font-medium transition-colors cursor-pointer shrink-0 whitespace-nowrap"
          :class="
            activeTab === 'logs'
              ? 'bg-charcoal text-cream'
              : 'bg-linen border border-clay text-warm-gray hover:text-charcoal'
          "
        >
          📟 即時日誌監測
        </button>
      </div>

      <!-- 分頁一：訂單與佇列調度 -->
      <div v-if="activeTab === 'orders'" class="space-y-4">
        <!-- 狀態篩選、機台篩選與搜尋 -->
        <div class="flex flex-wrap items-center justify-between gap-4">
          <div class="flex flex-wrap items-center gap-2">
            <button
              v-for="tab in FILTER_TABS"
              :key="tab.key"
              @click="statusFilter = tab.key"
              class="px-3 py-1.5 rounded-full text-xs border transition-colors cursor-pointer"
              :class="
                statusFilter === tab.key
                  ? 'bg-charcoal text-cream border-charcoal'
                  : 'bg-cream text-warm-gray border-clay hover:border-terracotta'
              "
            >
              {{ tab.label }} ({{ counts[tab.key] ?? 0 }})
            </button>
          </div>

          <div class="flex flex-wrap items-center gap-2 w-full sm:w-auto">
            <select
              v-if="printers.length > 1"
              v-model="printerFilter"
              class="border border-clay rounded-lg px-3 py-1.5 bg-cream text-xs text-charcoal focus:outline-none focus:border-terracotta"
            >
              <option value="all">全部機台 ({{ orders.length }})</option>
              <option v-for="p in printers" :key="p.id" :value="p.id">
                🖨️ {{ p.name }}
              </option>
            </select>

            <input
              v-model="searchText"
              type="search"
              placeholder="搜尋單號、機台、姓名、電話、Email、交易號..."
              class="w-full sm:w-64 border border-clay rounded-lg px-3.5 py-1.5 bg-cream text-xs text-charcoal focus:outline-none focus:border-terracotta"
            />
          </div>
        </div>

        <!-- 訂單清單 -->
        <div v-if="filteredOrders.length === 0" class="bg-linen border border-clay rounded-xl p-10 text-center text-xs text-warm-gray">
          目前篩選條件下沒有訂單紀錄。
        </div>

        <div v-else class="space-y-3">
          <div
            v-for="o in filteredOrders"
            :key="o.id || o.orderId"
            class="bg-linen border border-clay rounded-xl p-4 sm:p-5 flex flex-col lg:flex-row lg:items-center justify-between gap-4 min-w-0"
          >
            <div class="flex flex-col sm:flex-row items-start gap-3 sm:gap-4 min-w-0 flex-1 w-full">
              <OrderModelThumb
                v-if="extractJobIdFromOrder(o)"
                :job-id="extractJobIdFromOrder(o)"
                :title="o.id || o.orderId"
                :subtitle="getOrderPreviewSubtitle(o)"
                :build-volume="getOrderProfileMeta(o).buildVolume"
                :filament-color="getOrderProfileMeta(o).filamentColor"
                @open="openGcodeModal(o)"
              />
              <div class="space-y-2 min-w-0 flex-1 w-full">
              <div class="flex flex-wrap items-center gap-2 sm:gap-2.5 min-w-0">
                <span class="font-mono text-sm font-semibold text-charcoal break-all">{{ o.id || o.orderId }}</span>
                <span
                  v-if="o.source_app"
                  class="px-2 py-0.5 rounded text-[11px] font-medium bg-emerald-800/10 border border-emerald-800/30 text-emerald-900"
                >
                  {{ o.brand_name || o.source_app }}{{ o.external_order_id ? ` · ${o.external_order_id}` : '' }}
                </span>
                <span
                  v-if="o.printer_name || o.resolved_printer_id || o.printer_tag"
                  class="px-2 py-0.5 rounded text-[10px] font-mono border"
                  :class="
                    getOrderCaps(o).supports_remote_dispatch
                      ? 'bg-cream border-clay text-charcoal'
                      : 'bg-indigo-500/10 border-indigo-500/30 text-indigo-900'
                  "
                >
                  🖨️ {{ o.printer_name || o.resolved_printer_id || o.printer_tag }}
                </span>
                <span
                  v-if="o.ams_slot !== undefined && o.ams_slot !== null"
                  class="inline-flex items-center gap-1.5 px-2 py-0.5 rounded text-[10px] font-mono border border-terracotta/35 bg-terracotta/10 text-charcoal"
                >
                  <span
                    v-if="o.filament_color"
                    class="w-2 h-2 rounded-full border border-charcoal/20 shrink-0"
                    :style="{ backgroundColor: o.filament_color }"
                  ></span>
                  AMS {{ o.filament_slot_label || `A${Number(o.ams_slot) + 1}` }}{{ o.filament_display_name || o.filament_type ? ` · ${o.filament_display_name || o.filament_type}` : '' }}
                </span>
                <span
                  class="px-2.5 py-0.5 rounded-full text-[11px] border"
                  :class="getStatusMeta(o.status).cls"
                >
                  {{ getStatusMeta(o.status).label }} ({{ o.status }})
                </span>
                <span
                  v-if="o.combine_order_id || o.shipping?.combineOrderId"
                  class="px-2 py-0.5 rounded-full text-[10px] font-medium border border-sage/45 bg-sage/15 text-sage font-mono"
                  title="與此筆未出貨主訂單併箱免運寄送"
                >
                  📦 合併主單 #{{ o.combine_order_id || o.shipping?.combineOrderId }}
                </span>
                <span
                  v-if="o.reprint_count > 0"
                  class="px-2 py-0.5 rounded-full text-[10px] font-medium border border-amber-500/40 bg-amber-500/10 text-amber-900"
                >
                  🔄 重印 ×{{ o.reprint_count }}
                </span>
                <span
                  v-if="o.shipping_updated_at"
                  class="px-2 py-0.5 rounded-full text-[10px] font-medium border border-amber-600/35 bg-amber-500/10 text-amber-900"
                  :title="`更正時間：${formatTime(o.shipping_updated_at)}`"
                >
                  ✎ 顧客已更正寄件資訊
                </span>
                <span class="text-[11px] text-warm-gray">{{ formatTime(o.created_at) }}</span>
                <span
                  v-if="o.payment_provider && o.payment_provider !== 'none'"
                  class="text-[11px] px-2 py-0.5 rounded bg-cream border border-clay text-warm-gray"
                >
                  {{ o.payment_provider }} · {{ o.payment_status || 'unpaid' }}
                </span>
                <span
                  v-if="o.profile_id"
                  class="text-[10px] font-mono px-2 py-0.5 rounded border"
                  :class="
                    isProfileMismatch(o)
                      ? 'bg-amber-500/10 border-amber-500/40 text-amber-900'
                      : 'bg-cream border-clay text-warm-gray'
                  "
                  :title="isProfileMismatch(o) ? '此訂單的切片設定檔與目標機台設定不符' : ''"
                >
                  {{ o.profile_id }}.3mf{{ isProfileMismatch(o) ? ' (與目前設定不符)' : '' }}
                </span>
              </div>

              <div class="flex flex-wrap items-center gap-x-5 gap-y-1 text-xs text-warm-gray min-w-0">
                <span>顧客：<strong class="text-charcoal font-medium">{{ o.customer?.name || '訪客' }}</strong>（{{ o.customer?.phone || '無電話' }}）</span>
                <span class="min-w-0 break-all">
                  信箱：
                  <a
                    v-if="o.customer?.email || o.customer_email"
                    :href="`mailto:${o.customer?.email || o.customer_email}`"
                    class="font-mono text-charcoal hover:text-terracotta underline decoration-clay underline-offset-2 break-all"
                  >
                    {{ o.customer?.email || o.customer_email }}
                  </a>
                  <span v-else class="text-warm-gray/70">未填</span>
                </span>
                <span>金額：<strong class="text-charcoal font-medium">NT$ {{ o.pricing?.total_price ?? o.pricing?.total ?? 0 }}</strong>（{{ o.pricing?.weight_g ?? '?' }}g）</span>
                <span v-if="o.shipping?.storeName" class="min-w-0 break-words">
                  取件：{{ o.shipping.storeName }} ({{ o.shipping.storeId || '' }})
                </span>
                <span class="font-mono text-[11px] min-w-0 break-all">{{ o.gcode_filename || o.filename }}</span>
              </div>

              <div
                v-if="getOrderNote(o)"
                class="text-xs text-charcoal bg-amber-500/10 border border-amber-600/35 rounded-md px-3 py-1.5 flex items-start gap-2"
              >
                <span class="shrink-0 font-medium text-amber-900">📝 顧客備註：</span>
                <span class="break-words">{{ getOrderNote(o) }}</span>
              </div>

              <div
                v-if="o.product_metadata && (o.product_metadata.mountain_name || o.product_metadata.print_mode)"
                class="text-[11px] text-emerald-950/90 bg-emerald-50/70 border border-emerald-800/15 rounded px-2.5 py-1 inline-flex flex-wrap items-center gap-x-3 gap-y-0.5"
              >
                <span v-if="o.product_metadata.mountain_name">🏔️ {{ o.product_metadata.mountain_name }}</span>
                <span v-if="o.product_metadata.elevation_range">{{ o.product_metadata.elevation_range }}</span>
                <span v-if="o.product_metadata.target_size_mm">{{ o.product_metadata.target_size_mm }}mm</span>
                <span v-if="o.product_metadata.print_mode" class="font-mono">{{ o.product_metadata.print_mode }}</span>
              </div>

              <div v-if="o.merchant_trade_no || o.trade_no || o.tracking_number || o.payment_error" class="text-[11px] flex flex-wrap gap-x-4 gap-y-1 min-w-0">
                <span v-if="o.tracking_number" class="text-sage font-mono font-medium break-all">📦 物流單號：{{ o.tracking_number }}</span>
                <span v-if="o.merchant_trade_no" class="text-warm-gray font-mono break-all">商店單號：{{ o.merchant_trade_no }}</span>
                <span v-if="o.trade_no" class="text-warm-gray font-mono break-all">綠界交易號：{{ o.trade_no }}</span>
                <span v-if="o.payment_error" class="text-rose break-words">備註 / 錯誤：{{ o.payment_error }}</span>
              </div>

              <!-- 顧客取件回饋 -->
              <div
                v-if="o.feedback && (o.feedback.submitted_at || o.feedback.comment || (Array.isArray(o.feedback.tags) && o.feedback.tags.length))"
                class="rounded-lg border border-sage/35 bg-cream/90 px-3 py-2 text-xs space-y-1.5 min-w-0"
              >
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <span class="text-[11px] font-medium text-charcoal">💬 顧客取件回饋</span>
                  <span class="text-[10px] text-warm-gray font-mono">
                    {{ formatTime(o.feedback.updated_at || o.feedback.submitted_at) }}
                  </span>
                </div>
                <div v-if="Array.isArray(o.feedback.tags) && o.feedback.tags.length" class="flex flex-wrap gap-1.5">
                  <span
                    v-for="(tag, tIdx) in o.feedback.tags"
                    :key="`${o.id || o.orderId}-fb-tag-${tIdx}`"
                    class="px-2 py-0.5 rounded-full text-[10px] bg-sage/12 border border-sage/30 text-charcoal"
                  >
                    {{ tag }}
                  </span>
                </div>
                <p v-if="o.feedback.comment" class="text-xs text-charcoal leading-relaxed break-words">
                  {{ o.feedback.comment }}
                </p>
              </div>
              </div>
            </div>

            <!-- 訂單操作按鈕（全面依目標機台 Capabilities 渲染 + 支援手動改派機台） -->
            <div class="flex flex-wrap items-center gap-2 shrink-0 w-full lg:w-auto">
              <select
                v-if="enabledPrinters.length > 1 && ['pending_payment', 'queued', 'failed', 'stopped'].includes(o.status)"
                :value="o.resolved_printer_id || ''"
                @change="assignOrderPrinter(o, $event.target.value)"
                :disabled="actionBusyId === (o.id || o.orderId)"
                title="改派此訂單之目標列印機"
                class="border border-clay rounded px-2 py-1.5 bg-cream text-[11px] text-charcoal cursor-pointer disabled:opacity-50"
              >
                <option value="" disabled>指派機台…</option>
                <option v-for="ep in enabledPrinters" :key="ep.id" :value="ep.id">
                  → {{ ep.name }}
                </option>
              </select>

              <button
                v-if="o.payment_provider === 'ecpay' && ['pending_payment', 'payment_failed'].includes(o.status)"
                @click="syncOrderPayment(o)"
                :disabled="actionBusyId === (o.id || o.orderId)"
                class="px-3 py-1.5 rounded border border-terracotta/50 text-terracotta hover:bg-terracotta/10 text-xs cursor-pointer disabled:opacity-50"
                title="主動呼叫綠界 QueryTradeInfo/V5 對帳"
              >
                ↻ 查詢綠界狀態
              </button>

              <button
                v-if="['pending_payment', 'payment_failed', 'cancelled', 'failed', 'stopped'].includes(o.status)"
                @click="approveOrder(o)"
                :disabled="actionBusyId === (o.id || o.orderId)"
                class="px-3 py-1.5 rounded bg-sage text-cream hover:opacity-90 text-xs cursor-pointer disabled:opacity-50"
              >
                ✓ 放行排隊
              </button>

              <button
                v-if="o.status === 'queued' && getOrderCaps(o).supports_remote_dispatch"
                @click="dispatchPrint(o.id || o.orderId, o.resolved_printer_id || null)"
                :disabled="actionBusyId === (o.id || o.orderId)"
                class="px-3 py-1.5 rounded bg-terracotta text-cream hover:bg-copper text-xs cursor-pointer disabled:opacity-50"
              >
                ▶ 開印此筆
              </button>

              <button
                v-if="o.has_source_models || (o.source_models && o.source_models.length) || o.gcode_filename || o.source_3mf_filename"
                type="button"
                @click="downloadSourceModel(o)"
                :disabled="actionBusyId === (o.id || o.orderId) || downloadingModelId === (o.id || o.orderId)"
                class="px-3 py-1.5 rounded border border-clay bg-cream text-charcoal hover:border-terracotta text-xs cursor-pointer disabled:opacity-50"
                title="下載顧客上傳的原始模型圖檔"
              >
                {{ downloadingModelId === (o.id || o.orderId) ? '下載中…' : '📥 原始圖檔' }}
              </button>

              <button
                v-if="o.source_3mf_filename"
                @click="downloadOrderArtifact3mf(o)"
                :disabled="actionBusyId === (o.id || o.orderId)"
                class="px-3 py-1.5 rounded border border-indigo-600/40 bg-indigo-50/60 text-indigo-900 hover:bg-indigo-100/70 text-xs cursor-pointer disabled:opacity-50"
                title="下載 .3mf 工程檔"
              >
                ⬇ 下載 .3mf
              </button>

              <button
                v-if="getOrderCaps(o).supports_manual_status && o.status === 'queued'"
                @click="markManualOrderStatus(o, 'printing')"
                :disabled="actionBusyId === (o.id || o.orderId)"
                class="px-3 py-1.5 rounded bg-terracotta text-cream hover:bg-copper text-xs cursor-pointer disabled:opacity-50"
              >
                ▶ 標記列印中
              </button>

              <button
                v-if="getOrderCaps(o).supports_manual_status && o.status === 'printing'"
                @click="markManualOrderStatus(o, 'completed')"
                :disabled="actionBusyId === (o.id || o.orderId)"
                class="px-3 py-1.5 rounded bg-sage text-cream hover:opacity-90 text-xs cursor-pointer disabled:opacity-50"
              >
                ✓ 標記已完工
              </button>

              <button
                v-if="['completed', 'failed', 'stopped', 'cancelled'].includes(o.status) && (o.gcode_filename || o.filename || o.source_3mf_filename)"
                @click="reprintOrder(o)"
                :disabled="actionBusyId === (o.id || o.orderId)"
                class="px-3 py-1.5 rounded border border-amber-600/50 bg-amber-500/10 text-amber-900 hover:bg-amber-500/20 text-xs cursor-pointer disabled:opacity-50"
                title="從本機或 R2 還原切片檔、清除舊縮時並重新排入佇列"
              >
                🔄 重新列印
              </button>

              <button
                v-if="o.status === 'completed'"
                @click="markOrderShipped(o)"
                :disabled="actionBusyId === (o.id || o.orderId)"
                class="px-3 py-1.5 rounded bg-charcoal text-cream hover:bg-black text-xs cursor-pointer disabled:opacity-50"
                title="標記為已出貨、填入交貨便單號並寄出出貨通知信"
              >
                📦 標記已出貨
              </button>

              <button
                v-if="o.status === 'shipped'"
                @click="markOrderShipped(o)"
                :disabled="actionBusyId === (o.id || o.orderId)"
                class="px-3 py-1.5 rounded border border-sage/50 text-sage hover:bg-sage/10 text-xs cursor-pointer disabled:opacity-50"
                title="補填或修改 7-ELEVEN 交貨便單號"
              >
                📦 {{ o.tracking_number ? '修改單號' : '補填物流單號' }}
              </button>

              <button
                v-if="!['printing', 'completed', 'shipped', 'cancelled'].includes(o.status)"
                @click="cancelOrder(o)"
                :disabled="actionBusyId === (o.id || o.orderId)"
                class="px-3 py-1.5 rounded border border-rose/40 text-rose hover:bg-rose/10 text-xs cursor-pointer disabled:opacity-50"
              >
                取消訂單
              </button>

              <button
                v-if="o.status !== 'printing'"
                @click="deleteOrder(o)"
                :disabled="actionBusyId === (o.id || o.orderId)"
                class="px-2.5 py-1.5 rounded border border-clay text-warm-gray hover:text-rose hover:border-rose/40 text-xs cursor-pointer disabled:opacity-50"
                title="刪除訂單紀錄"
              >
                刪除
              </button>

              <a
                :href="o.tracking_url && o.tracking_url.startsWith('http') ? o.tracking_url : `/order/${o.id || o.orderId}${o.access_token ? '#token=' + o.access_token : ''}`"
                target="_blank"
                class="px-2.5 py-1.5 rounded border border-clay bg-cream text-warm-gray hover:text-charcoal text-xs"
              >
                追蹤頁 ↗
              </a>
            </div>
          </div>
        </div>
      </div>

      <!-- 分頁二：多印表機群組管理 -->
      <AdminPrintersTab
        v-else-if="activeTab === 'printers'"
        :printers="printers"
        :profiles="profiles"
        :loading="printersLoading"
        :saving="savingPrinter"
        :testing-id="testingPrinterId"
        :draft-test-result="draftPrinterTestResult"
        @refresh="fetchPrinters"
        @create="createPrinter"
        @update="updatePrinter"
        @delete="deletePrinter"
        @test-saved="testSavedPrinter"
        @test-draft="testDraftPrinter"
        @clear-test-result="draftPrinterTestResult = null"
      />

      <!-- 分頁三：3MF 設定檔與機台綁定 -->
      <AdminProfilesTab
        v-else-if="activeTab === 'profiles'"
        :profiles="profiles"
        :printers="printers"
        :active-profile-id="activeProfileId"
        :loading="profilesLoading"
        :switching-id="switchingProfileId"
        :uploading="uploadingProfile"
        :deleting-id="deletingProfileId"
        :upload-error="profileUploadError"
        :orders="orders"
        @activate="activateProfile"
        @bind-printer="bindProfileToPrinter"
        @upload="uploadProfile"
        @delete="deleteProfile"
        @refresh="fetchProfiles"
      />

      <!-- 分頁四：切片使用量與轉換統計 -->
      <AdminStatsTab
        v-else-if="activeTab === 'stats'"
        :stats="sliceStats"
        :loading="sliceStatsLoading"
        @refresh="fetchSliceStats"
      />

      <!-- 分頁五：計價、金流、優惠碼與系統設定 -->
      <AdminSettingsTab
        v-else-if="activeTab === 'settings'"
        :config="systemConfig"
        :saving="savingConfig"
        :telegram-busy="telegramBusy"
        @save="saveRuntimeConfig"
        @test-telegram="testTelegramNotification"
        @detect-telegram-chat="detectTelegramChat"
      />

      <!-- 分頁五：即時系統日誌監測 (SSE) -->
      <AdminLogsTab
        v-else-if="activeTab === 'logs'"
        :admin-token="adminToken"
      />
    </div>

    <!-- 訂單 3D 切片過程互動預覽彈窗 -->
    <OrderGcodeModal
      :open="Boolean(gcodePreviewOrder)"
      :job-id="gcodePreviewOrder?.jobId || ''"
      :title="gcodePreviewOrder?.title || ''"
      :subtitle="gcodePreviewOrder?.subtitle || ''"
      :build-volume="gcodePreviewOrder?.buildVolume || null"
      :filament-color="gcodePreviewOrder?.filamentColor || ''"
      @close="gcodePreviewOrder = null"
    />

    <!-- 全時可開即時攝影機小彈窗（綁定當前選中機台） -->
    <AdminCameraModal
      :open="cameraModalOpen"
      :printer="selectedTelemetry"
      :printer-id="selectedPrinter?.id || ''"
      :capabilities="selectedCapabilities"
      :admin-token="adminToken"
      :action-busy-id="actionBusyId"
      :camera-flip-vertical="selectedPrinter?.camera_flip_vertical ?? systemConfig?.site?.camera_flip_vertical ?? true"
      :camera-mirror-horizontal="selectedPrinter?.camera_mirror_horizontal ?? systemConfig?.site?.camera_mirror_horizontal ?? false"
      :customer-stream-paused="Boolean(selectedPrinter?.camera_stream_paused)"
      :machine-label="displayMachineName"
      @close="cameraModalOpen = false"
      @toggle-customer-stream="toggleCustomerCameraStream(selectedPrinter)"
      @pause="pausePrint"
      @resume="resumePrint"
      @cancel="cancelActivePrint"
      @estop="triggerEmergencyStop"
    />
  </div>
</template>
