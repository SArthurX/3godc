<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { authState, fetchMe, logoutAccount } from '../composables/useAuth.js'
import { formatPricePerMinute } from '../composables/useSiteConfig.js'

const router = useRouter()

const activeTab = ref('orders') // orders | profiles | printers | coupons | settings
const banner = ref('')
const bannerErr = ref(false)
const copiedLink = ref(false)

const tenantDetail = ref(null)
const usage = ref({ orca_slices_this_month: 0, slice_quota_monthly: 0 })
const orders = ref([])
const orderCounts = ref({})
const profiles = ref([])
const maxProfiles = ref(3)
const printers = ref([])
const maxPrinters = ref(1)
const agentAllowed = ref(false)
const coupons = ref([])

// Forms
const newProfile = reactive({
  slug: '',
  display_name: '',
  filament_type: 'PLA',
  filament_color: '#D4C5B3',
  layer_height: 0.2,
  price_per_gram_override: null,
  price_per_hour_override: null,
})
const upload3mfSlug = ref('')
const upload3mfName = ref('')
const upload3mfFile = ref(null)

const newPrinter = reactive({
  code: '',
  name: '',
  driver_type: 'manual',
})

const newCoupon = reactive({
  code: '',
  discount_amount: 20,
  description: '',
  max_uses: null,
})

const settingsDraft = reactive({
  name: '',
  region: 'TW',
  currency: 'TWD',
  branding: { tagline: '', announcement: '', contact_email: '', contact_phone: '' },
  pricing_defaults: { price_per_gram: 3, price_per_hour: 30, min_print_fee: 80, cvs_shipping_fee: 60, flat_shipping_fee: 100, free_shipping_threshold: 0 },
  commerce_config: { payment_provider: 'none', ecpay_test_mode: true, ecpay_payment_methods: 'Credit' },
  commerce_secrets: { ecpay_merchant_id: '', ecpay_hash_key: '', ecpay_hash_iv: '' },
})

function notify(msg, isError = false) {
  banner.value = msg
  bannerErr.value = isError
  if (!isError) {
    setTimeout(() => {
      if (banner.value === msg) banner.value = ''
    }, 4000)
  }
}

const shopFullUrl = computed(() => {
  const slug = authState.tenant?.slug || tenantDetail.value?.slug || ''
  return slug ? `${window.location.origin}/s/${slug}` : ''
})

async function copyShopUrl() {
  if (!shopFullUrl.value) return
  try {
    await navigator.clipboard.writeText(shopFullUrl.value)
    copiedLink.value = true
    setTimeout(() => (copiedLink.value = false), 1800)
  } catch (_) {}
}

async function loadAll() {
  const ok = await fetchMe(true)
  if (!ok) {
    router.replace('/login')
    return
  }
  await Promise.all([loadTenant(), loadOrders(), loadProfiles(), loadPrinters(), loadCoupons()])
}

async function loadTenant() {
  const resp = await fetch('/api/v1/dashboard/tenant', { credentials: 'include' })
  if (!resp.ok) return
  const data = await resp.json()
  tenantDetail.value = data.tenant
  usage.value = data.usage || usage.value
  authState.entitlements = data.entitlements || authState.entitlements
  settingsDraft.name = data.tenant.name || ''
  settingsDraft.region = data.tenant.region || 'TW'
  settingsDraft.currency = data.tenant.currency || 'TWD'
  Object.assign(settingsDraft.branding, data.tenant.branding || {})
  Object.assign(settingsDraft.pricing_defaults, data.tenant.pricing_defaults || {})
  Object.assign(settingsDraft.commerce_config, data.tenant.commerce_config || {})
}

async function loadOrders() {
  const resp = await fetch('/api/v1/dashboard/orders', { credentials: 'include' })
  if (!resp.ok) return
  const data = await resp.json()
  orders.value = data.orders || []
  orderCounts.value = data.counts || {}
}

async function loadProfiles() {
  const resp = await fetch('/api/v1/dashboard/profiles', { credentials: 'include' })
  if (!resp.ok) return
  const data = await resp.json()
  profiles.value = data.profiles || []
  maxProfiles.value = data.max_profiles ?? 3
}

async function loadPrinters() {
  const resp = await fetch('/api/v1/dashboard/printers', { credentials: 'include' })
  if (!resp.ok) return
  const data = await resp.json()
  printers.value = data.printers || []
  maxPrinters.value = data.max_printers ?? 1
  agentAllowed.value = Boolean(data.agent_allowed)
}

async function loadCoupons() {
  const resp = await fetch('/api/v1/dashboard/coupons', { credentials: 'include' })
  if (!resp.ok) return
  const data = await resp.json()
  coupons.value = data.coupons || []
}

async function markOrderStatus(orderId, targetStatus) {
  const resp = await fetch(`/api/v1/dashboard/orders/${encodeURIComponent(orderId)}/status`, {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', 'X-CloudPrint-Client': '1' },
    body: JSON.stringify({ status: targetStatus }),
  })
  const data = await resp.json().catch(() => ({}))
  if (!resp.ok) return notify(data.detail || '更新狀態失敗', true)
  notify(`已更新訂單狀態為 ${targetStatus}`)
  await loadOrders()
}

async function createManualProfile() {
  const resp = await fetch('/api/v1/dashboard/profiles/manual', {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', 'X-CloudPrint-Client': '1' },
    body: JSON.stringify(newProfile),
  })
  const data = await resp.json().catch(() => ({}))
  if (!resp.ok) return notify(data.detail || '新增材質失敗', true)
  notify(`已新增材質「${data.profile.display_name}」`)
  newProfile.slug = ''
  newProfile.display_name = ''
  newProfile.price_per_gram_override = null
  newProfile.price_per_hour_override = null
  await loadProfiles()
}

async function submit3mfUpload() {
  if (!upload3mfFile.value || !upload3mfSlug.value.trim()) return
  const fd = new FormData()
  fd.append('file', upload3mfFile.value)
  fd.append('slug', upload3mfSlug.value.trim())
  fd.append('display_name', upload3mfName.value.trim())
  const resp = await fetch('/api/v1/dashboard/profiles/upload-3mf', {
    method: 'POST',
    credentials: 'include',
    headers: { 'X-CloudPrint-Client': '1' },
    body: fd,
  })
  const data = await resp.json().catch(() => ({}))
  if (!resp.ok) return notify(data.detail || '上傳 .3mf 失敗', true)
  notify(`已解析並儲存 .3mf 設定檔「${data.profile.display_name}」`)
  upload3mfSlug.value = ''
  upload3mfName.value = ''
  upload3mfFile.value = null
  await loadProfiles()
}

async function deleteProfile(id) {
  if (!window.confirm('確定刪除此材質設定檔？')) return
  const resp = await fetch(`/api/v1/dashboard/profiles/${encodeURIComponent(id)}`, {
    method: 'DELETE',
    credentials: 'include',
    headers: { 'X-CloudPrint-Client': '1' },
  })
  if (resp.ok) {
    notify('已刪除材質設定檔')
    await loadProfiles()
  }
}

async function createPrinter() {
  const resp = await fetch('/api/v1/dashboard/printers', {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', 'X-CloudPrint-Client': '1' },
    body: JSON.stringify(newPrinter),
  })
  const data = await resp.json().catch(() => ({}))
  if (!resp.ok) return notify(data.detail || '新增機台失敗', true)
  notify(`已新增印表機「${data.printer.name}」`)
  newPrinter.code = ''
  newPrinter.name = ''
  await loadPrinters()
}

async function deletePrinter(id) {
  if (!window.confirm('確定移除此機台？')) return
  const resp = await fetch(`/api/v1/dashboard/printers/${encodeURIComponent(id)}`, {
    method: 'DELETE',
    credentials: 'include',
    headers: { 'X-CloudPrint-Client': '1' },
  })
  if (resp.ok) {
    notify('已移除機台')
    await loadPrinters()
  }
}

async function createCoupon() {
  const resp = await fetch('/api/v1/dashboard/coupons', {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', 'X-CloudPrint-Client': '1' },
    body: JSON.stringify(newCoupon),
  })
  const data = await resp.json().catch(() => ({}))
  if (!resp.ok) return notify(data.detail || '建立優惠碼失敗', true)
  notify(`已建立優惠碼 ${data.coupon.code}`)
  newCoupon.code = ''
  newCoupon.description = ''
  await loadCoupons()
}

async function deleteCoupon(id) {
  const resp = await fetch(`/api/v1/dashboard/coupons/${encodeURIComponent(id)}`, {
    method: 'DELETE',
    credentials: 'include',
    headers: { 'X-CloudPrint-Client': '1' },
  })
  if (resp.ok) await loadCoupons()
}

async function saveTenantSettings() {
  const payload = {
    name: settingsDraft.name,
    region: settingsDraft.region,
    currency: settingsDraft.currency,
    branding: { ...settingsDraft.branding },
    pricing_defaults: { ...settingsDraft.pricing_defaults },
    commerce_config: { ...settingsDraft.commerce_config },
  }
  const hasSecretInput = Object.values(settingsDraft.commerce_secrets).some((v) => String(v || '').trim())
  if (hasSecretInput) {
    payload.commerce_secrets = { ...settingsDraft.commerce_secrets }
  }
  const resp = await fetch('/api/v1/dashboard/tenant', {
    method: 'PUT',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', 'X-CloudPrint-Client': '1' },
    body: JSON.stringify(payload),
  })
  const data = await resp.json().catch(() => ({}))
  if (!resp.ok) return notify(data.detail || '儲存設定失敗', true)
  settingsDraft.commerce_secrets.ecpay_merchant_id = ''
  settingsDraft.commerce_secrets.ecpay_hash_key = ''
  settingsDraft.commerce_secrets.ecpay_hash_iv = ''
  notify('商店設定已儲存並立即生效！')
  await loadTenant()
}

async function switchPlan(plan) {
  const resp = await fetch('/api/v1/dashboard/plan', {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', 'X-CloudPrint-Client': '1' },
    body: JSON.stringify({ plan }),
  })
  const data = await resp.json().catch(() => ({}))
  if (!resp.ok) return notify(data.detail || '切換方案失敗', true)
  notify(`已切換為 ${data.entitlements?.name || plan}`)
  await loadAll()
}

async function handleLogout() {
  await logoutAccount()
  router.push('/saas')
}

onMounted(() => loadAll())
</script>

<template>
  <div class="max-w-6xl mx-auto px-6 py-8 space-y-6">
    <!-- Top Header -->
    <div class="bg-linen border border-clay rounded-2xl p-5 flex flex-wrap items-center justify-between gap-4">
      <div class="space-y-1">
        <div class="flex flex-wrap items-center gap-2.5">
          <h1 class="font-heading text-2xl text-charcoal font-medium">
            {{ tenantDetail?.name || authState.tenant?.name || '商店後台' }}
          </h1>
          <span class="px-2.5 py-0.5 rounded-full text-[11px] bg-terracotta/15 text-terracotta border border-terracotta/30 font-medium">
            {{ authState.entitlements?.name || tenantDetail?.plan }}
          </span>
        </div>
        <p class="text-xs text-warm-gray font-mono">
          {{ shopFullUrl }}
        </p>
      </div>

      <div class="flex flex-wrap items-center gap-2 text-xs">
        <button type="button" @click="copyShopUrl" class="px-3 py-2 rounded-lg border border-clay bg-cream hover:border-terracotta cursor-pointer">
          {{ copiedLink ? '✓ 已複製賣場連結' : '複製賣場連結' }}
        </button>
        <router-link
          v-if="authState.tenant?.slug"
          :to="`/s/${authState.tenant.slug}`"
          target="_blank"
          class="px-3 py-2 rounded-lg bg-terracotta text-cream hover:bg-copper"
        >
          前往賣場 ↗
        </router-link>
        <button type="button" @click="handleLogout" class="px-3 py-2 rounded-lg border border-clay text-warm-gray hover:text-rose cursor-pointer">
          登出
        </button>
      </div>
    </div>

    <div
      v-if="banner"
      class="rounded-xl px-4 py-3 text-xs border"
      :class="bannerErr ? 'bg-rose/10 border-rose/40 text-rose' : 'bg-sage/15 border-sage/40 text-charcoal'"
    >
      {{ banner }}
    </div>

    <!-- Tabs -->
    <div class="flex flex-wrap gap-2 border-b border-clay/70 pb-3 text-xs">
      <button
        v-for="tab in [
          { key: 'orders', label: `📋 訂單 (${orderCounts.all ?? orders.length})` },
          { key: 'profiles', label: `🧵 材質與 .3mf (${profiles.length}/${maxProfiles})` },
          { key: 'printers', label: `🖨️ 印表機 (${printers.length}/${maxPrinters})` },
          { key: 'coupons', label: `🎟️ 優惠碼 (${coupons.length})` },
          { key: 'settings', label: '⚙️ 設定・金流・方案' },
        ]"
        :key="tab.key"
        type="button"
        @click="activeTab = tab.key"
        class="px-4 py-2 rounded-lg font-medium transition-colors cursor-pointer"
        :class="activeTab === tab.key ? 'bg-charcoal text-cream' : 'bg-linen border border-clay text-warm-gray hover:text-charcoal'"
      >
        {{ tab.label }}
      </button>
    </div>

    <!-- 1. Orders -->
    <div v-if="activeTab === 'orders'" class="space-y-3">
      <div v-if="orders.length === 0" class="bg-linen border border-clay rounded-xl p-10 text-center text-xs text-warm-gray">
        尚無訂單。複製上方賣場連結分享給客人即可開始接單！
      </div>
      <div
        v-for="o in orders"
        :key="o.id"
        class="bg-linen border border-clay rounded-xl p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-4 text-xs"
      >
        <div class="space-y-1">
          <div class="flex flex-wrap items-center gap-2">
            <span class="font-mono font-semibold text-charcoal">{{ o.order_number }}</span>
            <span class="px-2 py-0.5 rounded-full bg-cream border border-clay text-[11px]">{{ o.status }}</span>
            <span class="text-warm-gray">{{ o.currency }} {{ o.total_price }}（{{ o.pricing?.weight_g }}g）</span>
          </div>
          <p class="text-warm-gray">
            顧客：{{ o.customer?.name }}（{{ o.customer?.phone }}）· 材質：{{ o.pricing?.profile_name || '—' }}
          </p>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <a
            :href="`/api/v1/dashboard/orders/${o.id}/model`"
            class="px-3 py-1.5 rounded border border-clay bg-cream hover:border-terracotta text-charcoal"
          >
            ⬇ 下載原檔
          </a>
          <button
            v-if="o.status === 'queued'"
            type="button"
            @click="markOrderStatus(o.id, 'printing')"
            class="px-3 py-1.5 rounded bg-terracotta text-cream cursor-pointer"
          >
            ▶ 標記列印中
          </button>
          <button
            v-if="o.status === 'printing'"
            type="button"
            @click="markOrderStatus(o.id, 'completed')"
            class="px-3 py-1.5 rounded bg-sage text-cream cursor-pointer"
          >
            ✓ 標記完工
          </button>
        </div>
      </div>
    </div>

    <!-- 2. Profiles -->
    <div v-else-if="activeTab === 'profiles'" class="space-y-6 text-xs">
      <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
        <div v-for="p in profiles" :key="p.id" class="bg-linen border border-clay rounded-xl p-4 flex items-center justify-between gap-3">
          <div class="space-y-1">
            <div class="flex items-center gap-2">
              <span class="w-3 h-3 rounded-full border border-charcoal/20" :style="{ backgroundColor: p.filament_color }"></span>
              <strong class="text-charcoal">{{ p.display_name }}</strong>
              <span class="font-mono text-[10px] text-light-gray">{{ p.slug }}</span>
              <span v-if="p.has_3mf_file" class="px-1.5 py-0.5 rounded bg-sage/15 text-sage text-[10px]">.3mf</span>
            </div>
            <p class="text-warm-gray">
              {{ p.filament_type }} · 層高 {{ p.layer_height }}mm ·
              {{ p.price_per_gram_override ? `覆寫 ${p.price_per_gram_override}/g` : '沿用預設單價' }}
            </p>
          </div>
          <button type="button" @click="deleteProfile(p.id)" class="text-warm-gray hover:text-rose cursor-pointer">刪除</button>
        </div>
      </div>

      <div class="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <form @submit.prevent="createManualProfile" class="bg-linen border border-clay rounded-xl p-5 space-y-3">
          <h3 class="font-heading text-base text-charcoal font-medium">手動新增材質選項（免費版適用）</h3>
          <div class="grid grid-cols-2 gap-3">
            <input v-model="newProfile.slug" required placeholder="代號 (如 petg-clear)" class="border border-clay rounded px-3 py-2 bg-cream font-mono" />
            <input v-model="newProfile.display_name" required placeholder="名稱 (如 PETG 透明)" class="border border-clay rounded px-3 py-2 bg-cream" />
            <input v-model="newProfile.filament_type" placeholder="材質 (PLA / PETG / ABS)" class="border border-clay rounded px-3 py-2 bg-cream" />
            <input v-model="newProfile.filament_color" type="color" class="w-full h-9 border border-clay rounded bg-cream" />
            <input v-model.number="newProfile.price_per_gram_override" type="number" min="1" placeholder="每克覆寫 (選填)" class="border border-clay rounded px-3 py-2 bg-cream font-mono" />
            <input v-model.number="newProfile.price_per_hour_override" type="number" min="0" placeholder="每小時工時覆寫 (選填)" class="border border-clay rounded px-3 py-2 bg-cream font-mono" />
          </div>
          <button type="submit" class="px-4 py-2 rounded bg-terracotta text-cream hover:bg-copper cursor-pointer">
            + 新增材質
          </button>
        </form>

        <form @submit.prevent="submit3mfUpload" class="bg-linen border border-clay rounded-xl p-5 space-y-3">
          <h3 class="font-heading text-base text-charcoal font-medium">上傳 .3mf 自動解析切片設定（Pro/Studio 精準切片）</h3>
          <input v-model="upload3mfSlug" required placeholder="代號 (如 pla-fine-016)" class="w-full border border-clay rounded px-3 py-2 bg-cream font-mono" />
          <input v-model="upload3mfName" placeholder="顯示名稱 (選填，預設讀取 .3mf 線材名)" class="w-full border border-clay rounded px-3 py-2 bg-cream" />
          <input type="file" accept=".3mf" required @change="upload3mfFile = $event.target.files[0]" class="w-full text-xs" />
          <button type="submit" class="px-4 py-2 rounded bg-charcoal text-cream cursor-pointer">
            上傳並解析 .3mf
          </button>
        </form>
      </div>
    </div>

    <!-- 3. Printers -->
    <div v-else-if="activeTab === 'printers'" class="space-y-6 text-xs">
      <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
        <div v-for="pr in printers" :key="pr.id" class="bg-linen border border-clay rounded-xl p-4 flex items-center justify-between">
          <div>
            <p class="font-medium text-charcoal">{{ pr.name }} <span class="font-mono text-light-gray">({{ pr.code }})</span></p>
            <p class="text-warm-gray mt-0.5">驅動：{{ pr.driver_type }} · 狀態：{{ pr.driver_type === 'manual' ? '手動履約就緒' : pr.is_online ? '在線' : '離線' }}</p>
          </div>
          <button type="button" @click="deletePrinter(pr.id)" class="text-warm-gray hover:text-rose cursor-pointer">移除</button>
        </div>
      </div>

      <form @submit.prevent="createPrinter" class="bg-linen border border-clay rounded-xl p-5 space-y-3 max-w-xl">
        <h3 class="font-heading text-base text-charcoal font-medium">註冊印表機</h3>
        <div class="grid grid-cols-2 gap-3">
          <input v-model="newPrinter.code" required placeholder="機台代號 (如 bambu-a1)" class="border border-clay rounded px-3 py-2 bg-cream font-mono" />
          <input v-model="newPrinter.name" required placeholder="顯示名稱 (如 Bambu A1 Mini)" class="border border-clay rounded px-3 py-2 bg-cream" />
        </div>
        <select v-model="newPrinter.driver_type" class="w-full border border-clay rounded px-3 py-2 bg-cream">
          <option value="manual">手動履約（下載原檔／G-code 自行上機）</option>
          <option value="agent_ws" :disabled="!agentAllowed">
            雲端 Edge Agent 直連驅動 {{ agentAllowed ? '(Studio 已解鎖)' : '(需升級 Studio 方案)' }}
          </option>
        </select>
        <button type="submit" class="px-4 py-2 rounded bg-terracotta text-cream hover:bg-copper cursor-pointer">
          + 註冊印表機
        </button>
      </form>
    </div>

    <!-- 4. Coupons -->
    <div v-else-if="activeTab === 'coupons'" class="space-y-5 text-xs">
      <form @submit.prevent="createCoupon" class="bg-linen border border-clay rounded-xl p-5 flex flex-wrap items-end gap-3">
        <input v-model="newCoupon.code" required placeholder="優惠碼 (如 OPEN50)" class="border border-clay rounded px-3 py-2 bg-cream font-mono uppercase" />
        <input v-model.number="newCoupon.discount_amount" type="number" min="1" required placeholder="折抵金額" class="w-28 border border-clay rounded px-3 py-2 bg-cream font-mono" />
        <input v-model="newCoupon.description" placeholder="說明" class="flex-1 min-w-[160px] border border-clay rounded px-3 py-2 bg-cream" />
        <button type="submit" class="px-4 py-2 rounded bg-terracotta text-cream cursor-pointer">+ 建立優惠碼</button>
      </form>

      <div class="space-y-2">
        <div v-for="c in coupons" :key="c.id" class="bg-linen border border-clay rounded-lg px-4 py-3 flex items-center justify-between">
          <div>
            <strong class="font-mono text-charcoal">{{ c.code }}</strong>
            <span class="text-warm-gray ml-2">折抵 {{ c.discount_amount }} · 已使用 {{ c.used_count }} 次</span>
          </div>
          <button type="button" @click="deleteCoupon(c.id)" class="text-warm-gray hover:text-rose cursor-pointer">刪除</button>
        </div>
      </div>
    </div>

    <!-- 5. Settings, BYOG Commerce & Plan -->
    <div v-else-if="activeTab === 'settings'" class="space-y-6 text-xs">
      <!-- Plan switcher -->
      <div class="bg-linen border border-clay rounded-xl p-5 space-y-3">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <h3 class="font-heading text-base text-charcoal font-medium">方案與精準切片額度</h3>
          <span class="font-mono text-warm-gray">
            本月精準切片：{{ usage.orca_slices_this_month }} / {{ usage.slice_quota_monthly }}
          </span>
        </div>
        <div class="flex flex-wrap gap-2">
          <button
            v-for="pl in ['free', 'pro', 'studio']"
            :key="pl"
            type="button"
            @click="switchPlan(pl)"
            class="px-4 py-2 rounded-lg border cursor-pointer transition-colors"
            :class="tenantDetail?.plan === pl ? 'bg-charcoal text-cream border-charcoal' : 'bg-cream border-clay text-charcoal hover:border-terracotta'"
          >
            {{ pl === 'free' ? 'Free 免費幾何估價' : pl === 'pro' ? 'Pro 精準切片 + G-code' : 'Studio 機台直連' }}
          </button>
        </div>
      </div>

      <form @submit.prevent="saveTenantSettings" class="bg-linen border border-clay rounded-xl p-5 space-y-5">
        <h3 class="font-heading text-base text-charcoal font-medium">商店品牌、計價與 BYOG 金流</h3>
        <div class="grid grid-cols-1 sm:grid-cols-3 gap-4">
          <label class="space-y-1">
            <span class="text-warm-gray">商店名稱</span>
            <input v-model="settingsDraft.name" class="w-full border border-clay rounded px-3 py-2 bg-cream" />
          </label>
          <label class="space-y-1">
            <span class="text-warm-gray">每克單價</span>
            <input v-model.number="settingsDraft.pricing_defaults.price_per_gram" type="number" min="1" class="w-full border border-clay rounded px-3 py-2 bg-cream font-mono" />
          </label>
          <label class="space-y-1">
            <span class="text-warm-gray">
              機台工時費 (每小時) · 前台 {{ formatPricePerMinute(settingsDraft.pricing_defaults.price_per_hour) }}/分
            </span>
            <input v-model.number="settingsDraft.pricing_defaults.price_per_hour" type="number" min="0" class="w-full border border-clay rounded px-3 py-2 bg-cream font-mono" />
          </label>
          <label class="space-y-1">
            <span class="text-warm-gray">最低起印費</span>
            <input v-model.number="settingsDraft.pricing_defaults.min_print_fee" type="number" min="0" class="w-full border border-clay rounded px-3 py-2 bg-cream font-mono" />
          </label>
          <label class="space-y-1">
            <span class="text-warm-gray">7-11 運費</span>
            <input v-model.number="settingsDraft.pricing_defaults.cvs_shipping_fee" type="number" min="0" class="w-full border border-clay rounded px-3 py-2 bg-cream font-mono" />
          </label>
          <label class="space-y-1">
            <span class="text-warm-gray">滿額免運門檻 (0 = 停用)</span>
            <input v-model.number="settingsDraft.pricing_defaults.free_shipping_threshold" type="number" min="0" class="w-full border border-clay rounded px-3 py-2 bg-cream font-mono" />
          </label>
        </div>

        <div class="pt-4 border-t border-clay/60 space-y-3">
          <p class="font-medium text-charcoal">BYOG 店家自有金流（AES 加密儲存，留空不覆寫既有金鑰）</p>
          <div class="grid grid-cols-1 sm:grid-cols-4 gap-3">
            <select v-model="settingsDraft.commerce_config.payment_provider" class="border border-clay rounded px-3 py-2 bg-cream">
              <option value="none">免線上金流（先排單）</option>
              <option value="ecpay">綠界 ECPay</option>
              <option value="stripe">Stripe（Phase 4 國際版）</option>
            </select>
            <input v-model="settingsDraft.commerce_secrets.ecpay_merchant_id" :placeholder="tenantDetail?.secrets_status?.ecpay_merchant_id || 'ECPay MerchantID'" class="border border-clay rounded px-3 py-2 bg-cream font-mono" />
            <input v-model="settingsDraft.commerce_secrets.ecpay_hash_key" type="password" placeholder="ECPay HashKey（唯寫）" class="border border-clay rounded px-3 py-2 bg-cream font-mono" />
            <input v-model="settingsDraft.commerce_secrets.ecpay_hash_iv" type="password" placeholder="ECPay HashIV（唯寫）" class="border border-clay rounded px-3 py-2 bg-cream font-mono" />
          </div>
        </div>

        <button type="submit" class="px-5 py-2.5 rounded-lg bg-terracotta text-cream hover:bg-copper font-medium cursor-pointer">
          ✓ 儲存商店設定
        </button>
      </form>
    </div>
  </div>
</template>
