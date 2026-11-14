<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'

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

const statusFilter = ref('all')
const searchText = ref('')
const orders = ref([])
const counts = ref({})
const printer = ref(null)
const systemConfig = ref(null)
const showConfig = ref(false)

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
    await fetchConfig()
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

async function triggerEmergencyStop() {
  if (!window.confirm('確定要立即觸發機台緊急停止 (M112) 嗎？目前加熱與列印將立即中斷。')) return
  actionBusyId.value = '__estop__'
  try {
    const resp = await fetch('/api/v1/admin/printer/emergency-stop', {
      method: 'POST',
      headers: buildHeaders({ 'Content-Type': 'application/json' }),
      body: JSON.stringify({ confirm: true }),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok || !data.success) {
      showBanner(data.detail || data.message || '緊急停止發送失敗', true)
      return
    }
    showBanner(data.message || '已觸發緊急停止')
    await fetchDashboard(true)
  } finally {
    actionBusyId.value = ''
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
  const ok = await fetchDashboard(false)
  if (ok) {
    await fetchConfig()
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

      <!-- 機台即時狀態與快速操作 -->
      <div class="bg-linen border border-clay rounded-xl p-5 sm:p-6">
        <div class="flex flex-wrap items-center justify-between gap-4">
          <div class="space-y-1.5">
            <div class="flex items-center gap-2.5">
              <span
                class="w-2.5 h-2.5 rounded-full"
                :class="printer?.is_connected ? 'bg-sage' : 'bg-rose'"
              ></span>
              <h2 class="font-heading text-lg text-charcoal font-medium">
                Ender 3 V3 KE 機台狀態：{{ printer?.is_connected ? (printer.state || '已連線') : '離線 / 未連線' }}
              </h2>
            </div>
            <div class="flex flex-wrap items-center gap-4 text-xs text-warm-gray">
              <span>噴嘴：{{ printer?.nozzle_temp ?? 0 }}°C / {{ printer?.nozzle_target ?? 0 }}°C</span>
              <span>熱床：{{ printer?.bed_temp ?? 0 }}°C / {{ printer?.bed_target ?? 0 }}°C</span>
              <span v-if="printer?.state === 'printing' || printer?.state === 'paused'">
                進度：{{ printer?.progress ?? 0 }}%（{{ printer?.raw_filename || printer?.filename || '列印中' }}）
              </span>
            </div>
          </div>

          <div class="flex flex-wrap items-center gap-2.5">
            <button
              @click="dispatchPrint(null)"
              :disabled="actionBusyId === '__dispatch__'"
              class="px-4 py-2 rounded bg-terracotta text-cream hover:bg-copper text-xs tracking-wide cursor-pointer transition-colors disabled:opacity-50"
            >
              ▶ 開印下一筆 (FIFO)
            </button>
            <button
              @click="triggerEmergencyStop"
              :disabled="actionBusyId === '__estop__'"
              class="px-4 py-2 rounded bg-rose text-cream hover:opacity-90 text-xs tracking-wide cursor-pointer transition-opacity disabled:opacity-50"
            >
              🛑 緊急停止 (M112)
            </button>
          </div>
        </div>
      </div>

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
            </div>

            <div class="flex flex-wrap items-center gap-x-5 gap-y-1 text-xs text-warm-gray">
              <span>顧客：<strong class="text-charcoal font-medium">{{ o.customer?.name || '訪客' }}</strong>（{{ o.customer?.phone || '無電話' }}）</span>
              <span>金額：<strong class="text-charcoal font-medium">NT$ {{ o.pricing?.total_price ?? o.pricing?.total ?? 0 }}</strong>（{{ o.pricing?.weight_g ?? '?' }}g）</span>
              <span v-if="o.shipping?.storeName || o.shipping?.myshipOrderId">
                取件：{{ o.shipping?.myshipOrderId ? `賣貨便 #${o.shipping.myshipOrderId}` : `${o.shipping.storeName} (${o.shipping.storeId || ''})` }}
              </span>
              <span class="font-mono text-[11px]">{{ o.gcode_filename || o.filename }}</span>
            </div>

            <div v-if="o.trade_no || o.payment_error" class="text-[11px] flex flex-wrap gap-4">
              <span v-if="o.trade_no" class="text-warm-gray">交易號：{{ o.trade_no }}</span>
              <span v-if="o.payment_error" class="text-rose">備註 / 錯誤：{{ o.payment_error }}</span>
            </div>
          </div>

          <!-- 訂單操作按鈕 -->
          <div class="flex flex-wrap items-center gap-2 shrink-0">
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

      <!-- 唯讀環境參數概覽 -->
      <div v-if="systemConfig" class="bg-linen border border-clay rounded-xl p-5">
        <button
          @click="showConfig = !showConfig"
          class="w-full flex items-center justify-between text-xs text-charcoal font-medium cursor-pointer"
        >
          <span>系統設定與金流／Zero Trust 狀態（唯讀）</span>
          <span class="text-warm-gray">{{ showConfig ? '收合 ▲' : '展開 ▼' }}</span>
        </button>
        <div v-if="showConfig" class="mt-4 pt-4 border-t border-clay/60 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4 text-xs text-warm-gray">
          <div>
            <p class="text-charcoal font-medium mb-1">計價公式</p>
            <p>每克：NT$ {{ systemConfig.pricing.price_per_gram }}</p>
            <p>最低起印：NT$ {{ systemConfig.pricing.min_print_fee }}</p>
            <p>運費：NT$ {{ systemConfig.pricing.shipping_fee }}</p>
          </div>
          <div>
            <p class="text-charcoal font-medium mb-1">金流與物流</p>
            <p>金流：{{ systemConfig.commerce.payment_provider }}</p>
            <p>物流：{{ systemConfig.commerce.logistics_provider }}</p>
            <p>綠界測試模式：{{ systemConfig.commerce.ecpay_test_mode ? '啟用 (Stage)' : '正式環境' }}</p>
          </div>
          <div>
            <p class="text-charcoal font-medium mb-1">切片設定</p>
            <p>模擬模式：{{ systemConfig.slicer.mock_slicer ? '是' : '否' }}</p>
            <p>設定檔：{{ systemConfig.slicer.orca_active_profile || 'active.json' }}</p>
            <p>遠端切片：{{ systemConfig.slicer.remote_slicer_configured ? '已設定' : '本機' }}</p>
          </div>
          <div>
            <p class="text-charcoal font-medium mb-1">安全防護</p>
            <p>ADMIN_TOKEN：{{ systemConfig.security.admin_token_configured ? '已設定' : '未設定' }}</p>
            <p>Zero Trust JWT：{{ systemConfig.security.zero_trust_jwt_configured ? '已啟用' : '未設定 (僅 Token)' }}</p>
            <p v-if="systemConfig.security.cf_access_team_domain">網域：{{ systemConfig.security.cf_access_team_domain }}</p>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

