<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'
import AdminCameraModal from '../components/admin/AdminCameraModal.vue'
import AdminProfilesTab from '../components/admin/AdminProfilesTab.vue'
import AdminSettingsTab from '../components/admin/AdminSettingsTab.vue'
import { loadSiteConfig } from '../composables/useSiteConfig.js'

const STORAGE_KEY = 'cloudprint_admin_token'

const adminToken = ref(typeof sessionStorage !== 'undefined' ? sessionStorage.getItem(STORAGE_KEY) || '' : '')
const tokenInput = ref(adminToken.value)
const isAuthenticated = ref(false)
const authChecking = ref(true)
const authError = ref('')
const identity = ref('')

const loading = ref(false)
const actionBusyId = ref('')
const bannerMessage = ref('')
const bannerIsError = ref(false)

const activeTab = ref('orders') // 'orders' | 'profiles' | 'settings'
const cameraModalOpen = ref(false)

const statusFilter = ref('all')
const searchText = ref('')
const orders = ref([])
const counts = ref({})
const printer = ref(null)
const systemConfig = ref(null)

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
  { key: 'payment_failed', label: '付款失敗' },
  { key: 'cancelled', label: '已取消' },
]

const displayMachineName = computed(
  () =>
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
    printer.value = data.printer || null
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

async function dispatchPrint(orderId = null) {
  const label = orderId ? `指定訂單 ${orderId}` : '佇列下一筆訂單'
  if (!window.confirm(`確定要立即將 ${label} 下發給印表機開印嗎？`)) return
  actionBusyId.value = orderId || '__dispatch__'
  try {
    const resp = await fetch('/api/v1/admin/printer/dispatch', {
      method: 'POST',
      headers: buildHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify(orderId ? { order_id: orderId } : {}),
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
  return postPrinterAction('/api/v1/admin/printer/pause', '__pause__', null, '', '已暫停列印')
}

function resumePrint() {
  return postPrinterAction('/api/v1/admin/printer/resume', '__resume__', null, '', '已繼續列印')
}

function cancelActivePrint() {
  return postPrinterAction(
    '/api/v1/admin/printer/cancel',
    '__cancel_print__',
    { confirm: true, reason: '管理員手動溫和終止列印' },
    '確定要發送 CANCEL_PRINT 終止目前列印嗎？此操作只取消任務並停止加熱，不會重啟 Klipper 韌體。',
    '已終止目前列印任務'
  )
}

function firmwareRestart() {
  return postPrinterAction(
    '/api/v1/admin/printer/firmware-restart',
    '__fw_restart__',
    { confirm: true },
    '確定要執行 FIRMWARE_RESTART 重啟 Klipper 韌體嗎？',
    '已發送韌體重啟指令'
  )
}

function triggerEmergencyStop() {
  return postPrinterAction(
    '/api/v1/admin/printer/emergency-stop',
    '__estop__',
    { confirm: true },
    '⚠️ 確定要觸發 M112 緊急停止嗎？這會立即切斷馬達與加熱並使 MCU 進入 shutdown 狀態（需執行韌體重啟才能恢復；若只需停止任務請改按「溫和終止」）。',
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

async function uploadProfile({ file, profileId, setActive }) {
  if (!file) return
  uploadingProfile.value = true
  profileUploadError.value = ''
  try {
    const formData = new FormData()
    formData.append('file', file)
    if (profileId) {
      formData.append('profile_id', profileId)
    }
    formData.append('set_active', setActive ? 'true' : 'false')

    const resp = await fetch('/api/v1/admin/slicer/profiles', {
      method: 'POST',
      headers: buildHeaders(),
      body: formData,
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      const msg = typeof data.detail === 'string' ? data.detail : data.detail?.detail || '上傳 3MF 設定檔失敗'
      profileUploadError.value = msg
      showBanner(msg, true)
      return
    }
    profiles.value = data.profiles || profiles.value
    if (data.active_profile_id !== undefined) {
      activeProfileId.value = data.active_profile_id || ''
    }
    const baseMsg = data.message || `已上傳 ${data.profile?.profile_id || ''}.3mf`
    const finalMsg = data.orca_sync_warning ? `${baseMsg}（注意：${data.orca_sync_warning}）` : baseMsg
    showBanner(finalMsg, Boolean(data.orca_sync_warning))
    await Promise.all([fetchConfig(), loadSiteConfig(true)])
  } catch (err) {
    const msg = `上傳時發生連線錯誤：${err?.message || '請稍後重試'}`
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

const filteredOrders = computed(() => {
  const q = searchText.value.trim().toLowerCase()
  return orders.value.filter((o) => {
    if (statusFilter.value !== 'all' && o.status !== statusFilter.value) return false
    if (!q) return true
    const oid = String(o.id || o.orderId || '').toLowerCase()
    const name = String(o.customer?.name || '').toLowerCase()
    const phone = String(o.customer?.phone || '').toLowerCase()
    const email = String(o.customer?.email || '').toLowerCase()
    const trade = String(o.trade_no || '').toLowerCase()
    return oid.includes(q) || name.includes(q) || phone.includes(q) || email.includes(q) || trade.includes(q)
  })
})

function isProfileMismatch(order) {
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
  <div class="max-w-6xl mx-auto px-6 py-10">
    <!-- 載入驗證狀態 -->
    <div v-if="authChecking" class="py-24 text-center text-sm text-warm-gray">
      正在驗證管理員權限...
    </div>

    <!-- 未驗證：登入卡片 -->
    <div v-else-if="!isAuthenticated" class="max-w-md mx-auto my-12 bg-linen border border-clay rounded-xl p-8 shadow-xs">
      <p class="text-[11px] tracking-[0.2em] uppercase text-warm-gray mb-1">Admin Console</p>
      <h1 class="font-heading text-2xl text-charcoal font-medium mb-2">工坊管理後台登入</h1>
      <p class="text-xs text-warm-gray leading-relaxed mb-6">
        支援 <code class="px-1 py-0.5 bg-cream rounded">ADMIN_TOKEN</code> 驗證；若已設定 Cloudflare Zero Trust Access JWT，重新整理即可免密碼進入。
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
      <div class="flex flex-wrap items-center justify-between gap-4 pb-4 border-b border-clay/60">
        <div>
          <p class="text-[11px] tracking-[0.2em] uppercase text-warm-gray">Atelier Admin Console</p>
          <h1 class="font-heading text-3xl text-charcoal font-medium">工坊訂單與機台控制台</h1>
        </div>
        <div class="flex items-center gap-3 text-xs">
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

      <!-- 機台即時狀態與控制列 -->
      <div class="bg-linen border border-clay rounded-xl p-5 sm:p-6 space-y-4">
        <div class="flex flex-wrap items-start justify-between gap-4">
          <div class="space-y-2">
            <div class="flex flex-wrap items-center gap-2.5">
              <span
                class="w-2.5 h-2.5 rounded-full"
                :class="printer?.is_connected ? 'bg-sage' : 'bg-rose'"
              ></span>
              <h2 class="font-heading text-lg text-charcoal font-medium">
                {{ displayMachineName }}：{{ printer?.is_connected ? (printer.state || '已連線') : '離線 / 未連線' }}
              </h2>
              <span
                v-if="activeProfile"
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

            <div class="flex flex-wrap items-center gap-4 text-xs text-warm-gray">
              <span>噴嘴：{{ printer?.nozzle_temp ?? 0 }}°C / {{ printer?.nozzle_target ?? 0 }}°C</span>
              <span>熱床：{{ printer?.bed_temp ?? 0 }}°C / {{ printer?.bed_target ?? 0 }}°C</span>
              <span v-if="printer?.state === 'printing' || printer?.state === 'paused'">
                進度：{{ printer?.progress ?? 0 }}%（{{ printer?.raw_filename || printer?.filename || '列印中' }}）
              </span>
              <span v-if="printer?.state === 'error'" class="text-rose font-medium">
                機台目前處於 Error／MCU Shutdown 狀態，請檢查平台後按「韌體重啟」復歸
              </span>
            </div>
          </div>

          <!-- 控制按鈕群：鏡頭、開印、暫停/繼續、溫和終止、韌體重啟 vs M112 急停 -->
          <div class="flex flex-wrap items-center gap-2">
            <button
              type="button"
              @click="cameraModalOpen = true"
              class="px-3.5 py-2 rounded border border-clay bg-cream hover:border-terracotta text-xs text-charcoal cursor-pointer transition-colors"
            >
              📷 即時鏡頭
            </button>

            <button
              type="button"
              @click="dispatchPrint(null)"
              :disabled="actionBusyId === '__dispatch__'"
              class="px-4 py-2 rounded bg-terracotta text-cream hover:bg-copper text-xs tracking-wide cursor-pointer transition-colors disabled:opacity-50"
            >
              ▶ 開印下一筆 (FIFO)
            </button>

            <button
              v-if="printer?.state === 'printing'"
              type="button"
              @click="pausePrint"
              :disabled="!!actionBusyId"
              class="px-3.5 py-2 rounded border border-amber-600/40 bg-amber-500/10 text-amber-900 hover:bg-amber-500/20 text-xs cursor-pointer transition-colors disabled:opacity-50"
            >
              ⏸ 暫停列印
            </button>

            <button
              v-if="printer?.state === 'paused'"
              type="button"
              @click="resumePrint"
              :disabled="!!actionBusyId"
              class="px-3.5 py-2 rounded bg-sage text-cream hover:opacity-90 text-xs cursor-pointer transition-opacity disabled:opacity-50"
            >
              ▶ 繼續列印
            </button>

            <button
              v-if="printer?.state === 'printing' || printer?.state === 'paused'"
              type="button"
              @click="cancelActivePrint"
              :disabled="!!actionBusyId"
              class="px-3.5 py-2 rounded border border-rose/50 bg-cream text-rose hover:bg-rose/10 text-xs cursor-pointer transition-colors disabled:opacity-50"
              title="發送 Klipper CANCEL_PRINT，安全中止任務與加熱而不重啟韌體"
            >
              ⏹ 溫和終止列印
            </button>

            <button
              v-if="printer?.state === 'error' || !printer?.is_connected"
              type="button"
              @click="firmwareRestart"
              :disabled="!!actionBusyId"
              class="px-3.5 py-2 rounded border border-charcoal/40 bg-charcoal text-cream hover:bg-black text-xs cursor-pointer transition-colors disabled:opacity-50"
              title="執行 FIRMWARE_RESTART，通常用於 M112 急停後恢復 Klipper MCU"
            >
              🔄 韌體重啟
            </button>

            <button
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

      <!-- 主分頁切換列 -->
      <div class="flex flex-wrap items-center gap-2 border-b border-clay/70 pb-3">
        <button
          type="button"
          @click="activeTab = 'orders'"
          class="px-4 py-2 rounded-lg text-xs font-medium transition-colors cursor-pointer"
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
          @click="activeTab = 'profiles'; fetchProfiles()"
          class="px-4 py-2 rounded-lg text-xs font-medium transition-colors cursor-pointer"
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
          @click="activeTab = 'settings'; fetchConfig()"
          class="px-4 py-2 rounded-lg text-xs font-medium transition-colors cursor-pointer"
          :class="
            activeTab === 'settings'
              ? 'bg-charcoal text-cream'
              : 'bg-linen border border-clay text-warm-gray hover:text-charcoal'
          "
        >
          ⚙️ 計價・金流・系統設定
        </button>
      </div>

      <!-- 分頁一：訂單與佇列調度 -->
      <div v-if="activeTab === 'orders'" class="space-y-4">
        <!-- 狀態篩選與搜尋 -->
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

          <input
            v-model="searchText"
            type="search"
            placeholder="搜尋單號、姓名、電話、交易號..."
            class="w-full sm:w-64 border border-clay rounded-lg px-3.5 py-1.5 bg-cream text-xs text-charcoal focus:outline-none focus:border-terracotta"
          />
        </div>

        <!-- 訂單清單 -->
        <div v-if="filteredOrders.length === 0" class="bg-linen border border-clay rounded-xl p-10 text-center text-xs text-warm-gray">
          目前篩選條件下沒有訂單紀錄。
        </div>

        <div v-else class="space-y-3">
          <div
            v-for="o in filteredOrders"
            :key="o.id || o.orderId"
            class="bg-linen border border-clay rounded-xl p-5 flex flex-col lg:flex-row lg:items-center justify-between gap-4"
          >
            <div class="space-y-2 min-w-0">
              <div class="flex flex-wrap items-center gap-2.5">
                <span class="font-mono text-sm font-semibold text-charcoal">{{ o.id || o.orderId }}</span>
                <span
                  class="px-2.5 py-0.5 rounded-full text-[11px] border"
                  :class="getStatusMeta(o.status).cls"
                >
                  {{ getStatusMeta(o.status).label }} ({{ o.status }})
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
                  :title="isProfileMismatch(o) ? '此訂單的切片設定檔或雜湊與目前啟用中的 3MF 不一致' : ''"
                >
                  {{ o.profile_id }}.3mf{{ isProfileMismatch(o) ? ' (與目前設定不符)' : '' }}
                </span>
              </div>

              <div class="flex flex-wrap items-center gap-x-5 gap-y-1 text-xs text-warm-gray">
                <span>顧客：<strong class="text-charcoal font-medium">{{ o.customer?.name || '訪客' }}</strong>（{{ o.customer?.phone || '無電話' }}）</span>
                <span>金額：<strong class="text-charcoal font-medium">NT$ {{ o.pricing?.total_price ?? o.pricing?.total ?? 0 }}</strong>（{{ o.pricing?.weight_g ?? '?' }}g）</span>
                <span v-if="o.shipping?.storeName || o.shipping?.myshipOrderId">
                  取件：{{ o.shipping?.myshipOrderId ? `賣貨便 #${o.shipping.myshipOrderId}` : `${o.shipping.storeName} (${o.shipping.storeId || ''})` }}
                </span>
                <span class="font-mono text-[11px]">{{ o.gcode_filename || o.filename }}</span>
              </div>

              <div v-if="o.merchant_trade_no || o.trade_no || o.payment_error" class="text-[11px] flex flex-wrap gap-4">
                <span v-if="o.merchant_trade_no" class="text-warm-gray font-mono">商店單號：{{ o.merchant_trade_no }}</span>
                <span v-if="o.trade_no" class="text-warm-gray font-mono">綠界交易號：{{ o.trade_no }}</span>
                <span v-if="o.payment_error" class="text-rose">備註 / 錯誤：{{ o.payment_error }}</span>
              </div>
            </div>

            <!-- 訂單操作按鈕 -->
            <div class="flex flex-wrap items-center gap-2 shrink-0">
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
                v-if="o.status === 'queued'"
                @click="dispatchPrint(o.id || o.orderId)"
                :disabled="actionBusyId === (o.id || o.orderId)"
                class="px-3 py-1.5 rounded bg-terracotta text-cream hover:bg-copper text-xs cursor-pointer disabled:opacity-50"
              >
                ▶ 開印此筆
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
                :href="`/order/${o.id || o.orderId}${o.access_token ? '#token=' + o.access_token : ''}`"
                target="_blank"
                class="px-2.5 py-1.5 rounded border border-clay bg-cream text-warm-gray hover:text-charcoal text-xs"
              >
                追蹤頁 ↗
              </a>
            </div>
          </div>
        </div>
      </div>

      <!-- 分頁二：3MF 設定檔與材質切換 -->
      <AdminProfilesTab
        v-else-if="activeTab === 'profiles'"
        :profiles="profiles"
        :active-profile-id="activeProfileId"
        :loading="profilesLoading"
        :switching-id="switchingProfileId"
        :uploading="uploadingProfile"
        :deleting-id="deletingProfileId"
        :upload-error="profileUploadError"
        :orders="orders"
        @activate="activateProfile"
        @upload="uploadProfile"
        @delete="deleteProfile"
        @refresh="fetchProfiles"
      />

      <!-- 分頁三：計價、金流、優惠碼與系統設定 -->
      <AdminSettingsTab
        v-else-if="activeTab === 'settings'"
        :config="systemConfig"
        :saving="savingConfig"
        @save="saveRuntimeConfig"
      />
    </div>

    <!-- 全時可開即時攝影機小彈窗 -->
    <AdminCameraModal
      :open="cameraModalOpen"
      :printer="printer"
      :admin-token="adminToken"
      :action-busy-id="actionBusyId"
      :camera-flip-vertical="systemConfig?.site?.camera_flip_vertical ?? true"
      :camera-mirror-horizontal="systemConfig?.site?.camera_mirror_horizontal ?? false"
      :machine-label="displayMachineName"
      @close="cameraModalOpen = false"
      @pause="pausePrint"
      @resume="resumePrint"
      @cancel="cancelActivePrint"
      @estop="triggerEmergencyStop"
    />
  </div>
</template>
