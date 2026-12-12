<script setup>
import { ref, reactive, computed, onMounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import StlPreview from '../components/StlPreview.vue'
import GcodePreview from '../components/GcodePreview.vue'
import { formatPricePerMinute } from '../composables/useSiteConfig.js'
import { rememberOrderToken, submitGatewayPostForm } from '../utils/paymentForm.js'

const route = useRoute()
const router = useRouter()

const shopLoading = ref(true)
const shopError = ref('')
const shop = ref(null)

const selectedProfileId = ref('')
const selectedFiles = ref([])
const isDragging = ref(false)
const fileInputRef = ref(null)
const scale = ref(100)
const strength = ref('standard')
const orientation = ref('original')
const enableSupport = ref(true)

// 3D Preview state
const previewTab = ref('model') // 'model' | 'gcode'
const userPickedTab = ref(false)
const gcodeReady = ref(false)
const gcodeError = ref('')
const stlPreviewRef = ref(null)
const gcodePreviewRef = ref(null)

const quoting = ref(false)
const quoteError = ref('')
const quoteResult = ref(null)

// Checkout state
const showCheckout = ref(false)
const couponInput = ref('')
const couponApplied = ref(null)
const couponError = ref('')
const submittingOrder = ref(false)
const checkoutError = ref('')
const checkoutForm = reactive({
  shipping_method: 'cvs',
  customer_name: '',
  customer_phone: '',
  customer_email: '',
  shipping_store_name: '',
  shipping_store_id: '',
  shipping_store_address: '',
  shipping_address: '',
  notes: '',
})

const slug = computed(() => String(route.params.slug || '').trim().toLowerCase())

const selectedProfile = computed(() => {
  const list = shop.value?.profiles || []
  return list.find((p) => p.id === selectedProfileId.value) || list[0] || null
})

const activeBuildVolume = computed(
  () => quoteResult.value?.build_volume || selectedProfile.value?.build_volume || { x: 220, y: 220, z: 240 }
)

const activeFilamentColor = computed(() => selectedProfile.value?.filament_color || '#D4C5B3')

const isOrcaShop = computed(() => shop.value?.capabilities?.quote_engine === 'orca')
const supportsGcodePreview = computed(() => Boolean(shop.value?.capabilities?.gcode_preview))

const stlFiles = computed(() =>
  selectedFiles.value.filter((f) => String(f?.name || '').toLowerCase().endsWith('.stl'))
)

const hasOnly3mf = computed(() => selectedFiles.value.length > 0 && stlFiles.value.length === 0)

const activeGcodeUrl = computed(() =>
  quoteResult.value?.gcode_available && quoteResult.value?.gcode_url ? quoteResult.value.gcode_url : ''
)

const currencyPrefix = computed(() => {
  const c = shop.value?.currency || 'TWD'
  if (c === 'TWD') return 'NT$'
  if (c === 'USD') return '$'
  if (c === 'EUR') return '€'
  if (c === 'JPY') return '¥'
  return c
})

const finalCheckoutTotal = computed(() => {
  if (!quoteResult.value) return 0
  const discount = couponApplied.value?.discount || 0
  return Math.max(quoteResult.value.shipping_cost || 0, (quoteResult.value.total_price || 0) - discount)
})

async function loadShopConfig() {
  shopLoading.value = true
  shopError.value = ''
  quoteResult.value = null
  showCheckout.value = false
  gcodeReady.value = false
  gcodeError.value = ''
  previewTab.value = 'model'
  userPickedTab.value = false
  try {
    const resp = await fetch(`/api/v1/shops/${encodeURIComponent(slug.value)}/config`)
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      shopError.value = data.detail || '找不到此商店'
      shop.value = null
      return
    }
    shop.value = data.shop
    const profiles = data.shop?.profiles || []
    selectedProfileId.value = (profiles.find((p) => p.is_default) || profiles[0])?.id || ''
    const methods = data.shop?.shipping_methods || []
    checkoutForm.shipping_method = methods[0]?.code || (data.shop?.region === 'GLOBAL' ? 'flat_address' : 'cvs')
  } catch (err) {
    shopError.value = `無法連線到商店服務：${err?.message || '網路異常'}`
  } finally {
    shopLoading.value = false
  }
}

function acceptFiles(fileList) {
  const valid = Array.from(fileList || []).filter((f) => {
    const lower = String(f?.name || '').toLowerCase()
    return lower.endsWith('.stl') || lower.endsWith('.3mf')
  })
  if (!valid.length) {
    quoteError.value = '僅支援上傳 .stl 或 .3mf 3D 模型檔案。'
    return
  }
  selectedFiles.value = valid
  previewTab.value = 'model'
  userPickedTab.value = false
  gcodeReady.value = false
  gcodeError.value = ''
  runQuote()
}

function onFileChange(event) {
  acceptFiles(event.target?.files)
  if (event.target) event.target.value = ''
}

function onDropFiles(event) {
  isDragging.value = false
  acceptFiles(event.dataTransfer?.files)
}

function clearWorkspace() {
  selectedFiles.value = []
  quoteResult.value = null
  quoteError.value = ''
  gcodeReady.value = false
  gcodeError.value = ''
  previewTab.value = 'model'
  userPickedTab.value = false
  showCheckout.value = false
  scale.value = 100
}

function selectPreviewTab(tab) {
  if (tab === 'gcode' && !gcodeReady.value) return
  previewTab.value = tab
  userPickedTab.value = true
}

function onGcodeLoaded() {
  gcodeReady.value = true
  gcodeError.value = ''
  if (!userPickedTab.value) {
    previewTab.value = 'gcode'
  }
}

function onGcodeError(msg) {
  gcodeReady.value = false
  gcodeError.value = msg || '無法載入 G-code 路徑預覽'
  previewTab.value = 'model'
}

function resetActiveCamera() {
  if (previewTab.value === 'gcode') {
    gcodePreviewRef.value?.resetCamera?.()
  } else {
    stlPreviewRef.value?.resetCamera?.()
  }
}

async function runQuote() {
  if (!selectedFiles.value.length || !shop.value) return
  quoting.value = true
  quoteError.value = ''
  gcodeReady.value = false
  gcodeError.value = ''
  try {
    const fd = new FormData()
    for (const f of selectedFiles.value) {
      fd.append('files', f)
    }
    if (selectedProfileId.value) fd.append('profile_id', selectedProfileId.value)
    fd.append('scale', String(scale.value))
    fd.append('strength', strength.value)
    fd.append('orientation', orientation.value)
    fd.append('shipping_method', checkoutForm.shipping_method)
    fd.append('enable_support', String(enableSupport.value))

    const resp = await fetch(`/api/v1/shops/${encodeURIComponent(slug.value)}/quote`, {
      method: 'POST',
      headers: { 'X-CloudPrint-Client': '1' },
      body: fd,
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      quoteError.value = data.detail || '估價失敗，請確認檔案格式。'
      quoteResult.value = null
      return
    }
    quoteResult.value = data
    if (!data.gcode_available) {
      previewTab.value = 'model'
    }
  } catch (err) {
    quoteError.value = `連線估價失敗：${err?.message || '網路異常'}`
  } finally {
    quoting.value = false
  }
}

async function applyCoupon() {
  couponError.value = ''
  couponApplied.value = null
  const code = couponInput.value.trim()
  if (!code) return
  try {
    const resp = await fetch(`/api/v1/shops/${encodeURIComponent(slug.value)}/validate-coupon`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CloudPrint-Client': '1' },
      body: JSON.stringify({ code }),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      couponError.value = data.detail || '優惠碼無效'
      return
    }
    couponApplied.value = data
  } catch (_) {
    couponError.value = '驗證優惠碼失敗'
  }
}

async function submitOrder() {
  if (!quoteResult.value) return
  checkoutError.value = ''
  submittingOrder.value = true
  try {
    const resp = await fetch(`/api/v1/shops/${encodeURIComponent(slug.value)}/checkout`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CloudPrint-Client': '1' },
      body: JSON.stringify({
        job_id: quoteResult.value.job_id,
        shipping_method: checkoutForm.shipping_method,
        customer_name: checkoutForm.customer_name,
        customer_phone: checkoutForm.customer_phone,
        customer_email: checkoutForm.customer_email,
        shipping_store_name: checkoutForm.shipping_store_name,
        shipping_store_id: checkoutForm.shipping_store_id,
        shipping_store_address: checkoutForm.shipping_store_address,
        shipping_address: checkoutForm.shipping_address,
        notes: checkoutForm.notes,
        coupon_code: couponApplied.value?.code || null,
      }),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      checkoutError.value = data.detail || '建立訂單失敗'
      return
    }
    if (data.access_token && data.order_number) {
      rememberOrderToken(data.order_number, data.access_token)
    }
    if (data.action === 'form_post' && data.checkout_url && data.form_fields) {
      submitGatewayPostForm(data.checkout_url, data.form_fields, '_self')
      return
    }
    router.push(data.tracking_url || `/s/${slug.value}/order/${data.order_number}`)
  } catch (err) {
    checkoutError.value = `送出訂單失敗：${err?.message || '網路異常'}`
  } finally {
    submittingOrder.value = false
  }
}

watch(slug, () => loadShopConfig())
onMounted(() => loadShopConfig())
</script>

<template>
  <div class="max-w-6xl mx-auto px-6 py-10 space-y-8">
    <div v-if="shopLoading" class="py-20 text-center text-xs text-warm-gray">
      正在載入商店設定與材質目錄…
    </div>

    <div v-else-if="shopError" class="max-w-md mx-auto bg-linen border border-clay rounded-xl p-8 text-center space-y-4">
      <h1 class="font-heading text-xl text-charcoal">{{ shopError }}</h1>
      <router-link to="/saas" class="inline-block px-4 py-2 rounded bg-charcoal text-cream text-xs">
        返回 CloudPrint SaaS
      </router-link>
    </div>

    <template v-else-if="shop">
      <!-- Shop Header -->
      <div class="flex flex-wrap items-end justify-between gap-4 border-b border-clay/60 pb-6">
        <div class="space-y-1.5">
          <div class="flex items-center gap-2">
            <span class="text-[11px] tracking-[0.2em] uppercase text-warm-gray">3D Print Storefront</span>
            <span
              class="px-2 py-0.5 rounded-full text-[10px] border"
              :class="
                isOrcaShop
                  ? 'bg-sage/15 text-sage border-sage/40'
                  : 'bg-cream text-warm-gray border-clay'
              "
            >
              {{ isOrcaShop ? 'OrcaSlicer 精準切片 · 3D 路徑預覽' : '演算法極速估價' }}
            </span>
          </div>
          <h1 class="font-heading text-3xl text-charcoal font-medium">{{ shop.name }}</h1>
          <p v-if="shop.branding?.tagline" class="text-xs sm:text-sm text-warm-gray font-light">
            {{ shop.branding.tagline }}
          </p>
        </div>

        <div v-if="selectedProfile" class="text-xs text-warm-gray text-right space-y-0.5">
          <p>
            單價：<strong class="text-charcoal">{{ currencyPrefix }} {{ selectedProfile.effective_price_per_gram }}/g</strong>
            <span v-if="selectedProfile.effective_price_per_hour > 0">
              + <strong class="text-charcoal">{{ currencyPrefix }} {{ formatPricePerMinute(selectedProfile.effective_price_per_hour) }}/分</strong>
            </span>
          </p>
          <p>最低起印：{{ currencyPrefix }} {{ selectedProfile.effective_min_print_fee }}</p>
        </div>
      </div>

      <div
        v-if="shop.branding?.announcement"
        class="rounded-xl bg-terracotta/10 border border-terracotta/30 px-4 py-3 text-xs text-charcoal"
      >
        📢 {{ shop.branding.announcement }}
      </div>

      <div class="grid grid-cols-1 lg:grid-cols-12 gap-8 items-start">
        <!-- Left: 3D Preview + Upload + Material & Strength Controls -->
        <div class="lg:col-span-7 space-y-6">
          <!-- 1. 選擇材質（點擊即時改變 3D 模型線材顏色與熱床範圍） -->
          <div class="bg-linen border border-clay rounded-xl p-5 space-y-3">
            <div class="flex items-center justify-between">
              <h2 class="font-heading text-base text-charcoal font-medium">1. 選擇列印材質與規格</h2>
              <span class="text-[11px] text-light-gray">點擊可即時切換 3D 預覽色澤</span>
            </div>
            <div class="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <button
                v-for="p in shop.profiles"
                :key="p.id"
                type="button"
                @click="selectedProfileId = p.id; if (selectedFiles.length) runQuote()"
                class="text-left p-3 rounded-lg border transition-colors cursor-pointer"
                :class="
                  selectedProfileId === p.id
                    ? 'bg-cream border-terracotta shadow-xs'
                    : 'bg-cream/50 border-clay hover:border-stone'
                "
              >
                <div class="flex items-center justify-between gap-2">
                  <span class="inline-flex items-center gap-2 text-xs font-medium text-charcoal">
                    <span
                      class="w-3.5 h-3.5 rounded-full border border-charcoal/20 shrink-0 shadow-inner"
                      :style="{ backgroundColor: p.filament_color || '#D4C5B3' }"
                    ></span>
                    {{ p.display_name }}
                  </span>
                  <span class="text-[11px] font-mono text-terracotta">
                    {{ currencyPrefix }} {{ p.effective_price_per_gram }}/g
                  </span>
                </div>
                <p class="text-[11px] text-warm-gray mt-1">
                  {{ p.filament_type }} · 層高 {{ p.layer_height }}mm · 範圍 {{ p.build_volume?.x }}×{{ p.build_volume?.y }}×{{ p.build_volume?.z }}mm
                </p>
              </button>
            </div>
          </div>

          <!-- 2. 上傳與互動 3D 預覽舞台 -->
          <div class="bg-linen border border-clay rounded-xl p-5 space-y-4">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <h2 class="font-heading text-base text-charcoal font-medium">2. 模型 3D 預覽與參數設定</h2>
              <div v-if="selectedFiles.length" class="flex items-center gap-2 text-xs">
                <button
                  type="button"
                  @click="fileInputRef?.click()"
                  class="px-2.5 py-1 rounded border border-clay bg-cream hover:border-terracotta text-charcoal cursor-pointer"
                >
                  更換檔案
                </button>
                <button
                  type="button"
                  @click="clearWorkspace"
                  class="px-2.5 py-1 rounded border border-clay/70 text-warm-gray hover:text-rose cursor-pointer"
                >
                  清空
                </button>
              </div>
            </div>

            <input
              ref="fileInputRef"
              type="file"
              accept=".stl,.3mf"
              multiple
              class="hidden"
              @change="onFileChange"
            />

            <!-- Empty Dropzone -->
            <div
              v-if="!selectedFiles.length"
              @click="fileInputRef?.click()"
              @dragover.prevent="isDragging = true"
              @dragleave.prevent="isDragging = false"
              @drop.prevent="onDropFiles"
              class="border-2 border-dashed rounded-xl p-10 text-center cursor-pointer transition-colors space-y-2"
              :class="
                isDragging
                  ? 'border-terracotta bg-terracotta/5'
                  : 'border-clay hover:border-terracotta bg-cream/60'
              "
            >
              <div class="w-10 h-10 mx-auto rounded-full bg-linen border border-clay flex items-center justify-center text-terracotta">
                <svg class="w-5 h-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5">
                  <path d="M12 16V4m0 0l-4 4m4-4l4 4M4 17v1a2 2 0 002 2h12a2 2 0 002-2v-1" stroke-linecap="round" stroke-linejoin="round" />
                </svg>
              </div>
              <p class="text-sm text-charcoal font-medium">
                拖曳或點擊上傳 .stl / .3mf 模型檔案（上限 50MB）
              </p>
              <p class="text-[11px] text-warm-gray">
                立即開啟互動式 3D 預覽、即時調整縮放比例並自動估算重量與工時
              </p>
            </div>

            <!-- Active 3D Viewport Stage -->
            <div v-else class="space-y-3">
              <!-- Preview Tab Bar -->
              <div class="flex flex-wrap items-center justify-between gap-2">
                <div class="inline-flex rounded-lg bg-cream border border-clay p-0.5 text-xs">
                  <button
                    type="button"
                    @click="selectPreviewTab('model')"
                    class="px-3 py-1.5 rounded-md transition-colors cursor-pointer"
                    :class="previewTab === 'model' ? 'bg-charcoal text-cream font-medium' : 'text-warm-gray hover:text-charcoal'"
                  >
                    3D 模型預覽
                  </button>
                  <button
                    v-if="supportsGcodePreview"
                    type="button"
                    :disabled="!gcodeReady"
                    @click="selectPreviewTab('gcode')"
                    class="px-3 py-1.5 rounded-md transition-colors inline-flex items-center gap-1.5"
                    :class="
                      previewTab === 'gcode'
                        ? 'bg-charcoal text-cream font-medium'
                        : gcodeReady
                          ? 'text-warm-gray hover:text-charcoal cursor-pointer'
                          : 'text-light-gray cursor-not-allowed'
                    "
                  >
                    <span>3D 切片路徑</span>
                    <span v-if="quoting || (activeGcodeUrl && !gcodeReady && !gcodeError)" class="text-[10px] text-terracotta animate-pulse">
                      載入中…
                    </span>
                    <span v-else-if="gcodeReady" class="w-1.5 h-1.5 rounded-full bg-sage"></span>
                  </button>
                  <span
                    v-else
                    title="店家升級 Pro 方案後即開放真實 OrcaSlicer 切片與 3D 逐層路徑預覽"
                    class="px-3 py-1.5 rounded-md text-[11px] text-light-gray inline-flex items-center gap-1 select-none"
                  >
                    🔒 3D 切片路徑（Pro）
                  </span>
                </div>

                <div class="flex items-center gap-2 text-[11px] text-warm-gray">
                  <span class="truncate max-w-[180px]" :title="selectedFiles.map(f => f.name).join(', ')">
                    {{ selectedFiles.length === 1 ? selectedFiles[0].name : `${selectedFiles.length} 件模型` }}
                  </span>
                  <button
                    type="button"
                    @click="resetActiveCamera"
                    class="px-2 py-1 rounded border border-clay bg-cream hover:border-terracotta text-charcoal cursor-pointer"
                  >
                    重設視角
                  </button>
                </div>
              </div>

              <!-- 3D Viewers Container (v-show keeps WebGL contexts alive smoothly across tab switches) -->
              <div class="relative">
                <div v-show="previewTab === 'model'">
                  <StlPreview
                    v-if="stlFiles.length > 0"
                    ref="stlPreviewRef"
                    :files="stlFiles"
                    :scale="scale"
                    :active="previewTab === 'model'"
                    :slicing="quoting"
                    :build-volume="activeBuildVolume"
                    :filament-color="activeFilamentColor"
                  />
                  <div
                    v-else-if="hasOnly3mf"
                    class="min-h-[260px] rounded-lg border border-clay bg-cream/70 flex flex-col items-center justify-center p-6 text-center space-y-2"
                  >
                    <p class="text-sm font-medium text-charcoal">已載入 .3mf 模型專案檔</p>
                    <p class="text-xs text-warm-gray max-w-sm">
                      瀏覽器 3D 模型檢視目前支援 .stl 網格即時預覽；您的 .3mf 檔案已完整送交後端精準估價
                      <template v-if="supportsGcodePreview">，切片完成後可切換至「3D 切片路徑」檢視逐層預覽</template>。
                    </p>
                  </div>
                </div>

                <div v-if="supportsGcodePreview && activeGcodeUrl" v-show="previewTab === 'gcode'">
                  <GcodePreview
                    ref="gcodePreviewRef"
                    :gcode-url="activeGcodeUrl"
                    :build-volume="activeBuildVolume"
                    :active="previewTab === 'gcode'"
                    @loaded="onGcodeLoaded"
                    @error="onGcodeError"
                  />
                </div>
              </div>

              <p v-if="gcodeError && supportsGcodePreview" class="text-[11px] text-warm-gray">
                提示：{{ gcodeError }}（仍可正常檢視 3D 模型與報價下單）
              </p>

              <!-- Live Parameter Controls -->
              <div class="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs pt-1">
                <label class="space-y-1">
                  <div class="flex items-center justify-between text-warm-gray">
                    <span>縮放比例</span>
                    <span class="font-mono text-charcoal font-medium">{{ scale }}%</span>
                  </div>
                  <input
                    v-model.number="scale"
                    type="range"
                    min="10"
                    max="200"
                    step="5"
                    @change="runQuote"
                    class="w-full accent-terracotta cursor-pointer"
                  />
                </label>

                <label class="space-y-1">
                  <span class="text-warm-gray block">結構強度</span>
                  <select
                    v-model="strength"
                    @change="runQuote"
                    class="w-full border border-clay rounded px-2.5 py-1.5 bg-cream text-charcoal"
                  >
                    <option value="standard">日常擺飾 (標準)</option>
                    <option value="durable">加強耐用 (3層牆/25%)</option>
                    <option value="strong">高強度 (4層牆/40%)</option>
                  </select>
                </label>

                <label v-if="isOrcaShop" class="space-y-1">
                  <span class="text-warm-gray block">擺放方向</span>
                  <select
                    v-model="orientation"
                    @change="runQuote"
                    class="w-full border border-clay rounded px-2.5 py-1.5 bg-cream text-charcoal"
                  >
                    <option value="original">原始設計方向</option>
                    <option value="ground_largest">最大底面貼床</option>
                    <option value="algorithm_best">演算法最佳省支撐</option>
                  </select>
                </label>

                <label v-else class="space-y-1 flex flex-col justify-center pt-3">
                  <span class="inline-flex items-center gap-2 text-charcoal cursor-pointer">
                    <input v-model="enableSupport" type="checkbox" @change="runQuote" class="accent-terracotta" />
                    啟用懸空支撐估算
                  </span>
                </label>
              </div>
            </div>

            <p v-if="quoteError" class="text-xs text-rose bg-rose/10 border border-rose/30 rounded px-3 py-2">
              {{ quoteError }}
            </p>
          </div>

          <!-- 3. 結帳表單（估價後展開） -->
          <form v-if="showCheckout && quoteResult" @submit.prevent="submitOrder" class="bg-linen border border-terracotta/50 rounded-xl p-5 space-y-4 text-xs">
            <h2 class="font-heading text-lg text-charcoal font-medium">3. 填寫收件與結帳資訊</h2>

            <div class="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <input v-model="checkoutForm.customer_name" required placeholder="收件人姓名" class="border border-clay rounded px-3 py-2 bg-cream text-charcoal" />
              <input v-model="checkoutForm.customer_phone" required placeholder="聯絡電話" class="border border-clay rounded px-3 py-2 bg-cream text-charcoal" />
              <input v-model="checkoutForm.customer_email" type="email" required placeholder="電子信箱" class="border border-clay rounded px-3 py-2 bg-cream text-charcoal" />
            </div>

            <div class="space-y-2">
              <label class="text-warm-gray block">取貨 / 配送方式</label>
              <select
                v-model="checkoutForm.shipping_method"
                @change="runQuote"
                class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal"
              >
                <option value="cvs">7-ELEVEN 店到店取貨</option>
                <option value="flat_address">宅配 / 郵寄地址</option>
                <option value="pickup">工作室現場自取（免運）</option>
              </select>
            </div>

            <div v-if="checkoutForm.shipping_method === 'cvs'" class="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <input v-model="checkoutForm.shipping_store_name" required placeholder="7-11 門市名稱（例：台科門市）" class="border border-clay rounded px-3 py-2 bg-cream text-charcoal" />
              <input v-model="checkoutForm.shipping_store_id" placeholder="店號（選填，如 131386）" class="border border-clay rounded px-3 py-2 bg-cream text-charcoal" />
            </div>
            <div v-else-if="checkoutForm.shipping_method === 'flat_address'">
              <input v-model="checkoutForm.shipping_address" required placeholder="完整收件地址（含郵遞區號）" class="w-full border border-clay rounded px-3 py-2 bg-cream text-charcoal" />
            </div>

            <!-- 優惠碼 -->
            <div class="flex gap-2">
              <input v-model="couponInput" placeholder="輸入優惠碼（選填）" class="flex-1 border border-clay rounded px-3 py-2 bg-cream text-charcoal uppercase font-mono" />
              <button type="button" @click="applyCoupon" class="px-4 py-2 rounded border border-clay bg-cream hover:border-terracotta text-charcoal cursor-pointer">
                套用
              </button>
            </div>
            <p v-if="couponError" class="text-rose">{{ couponError }}</p>
            <p v-if="couponApplied" class="text-sage">✓ 已套用 {{ couponApplied.code }}（折抵 {{ currencyPrefix }} {{ couponApplied.discount }}）</p>

            <p v-if="checkoutError" class="text-rose bg-rose/10 border border-rose/30 rounded px-3 py-2">{{ checkoutError }}</p>

            <button
              type="submit"
              :disabled="submittingOrder"
              class="w-full py-3 rounded-lg bg-terracotta text-cream hover:bg-copper font-medium tracking-wide cursor-pointer disabled:opacity-50"
            >
              {{ submittingOrder ? '建立訂單中…' : `確認下單（實付 ${currencyPrefix} ${finalCheckoutTotal}）` }}
            </button>
          </form>
        </div>

        <!-- Right: Live Quote Slip -->
        <div class="lg:col-span-5 bg-linen border border-clay rounded-xl p-6 space-y-5 sticky top-6">
          <div class="flex items-center justify-between border-b border-clay/60 pb-3">
            <div>
              <p class="text-[10px] tracking-[0.2em] uppercase text-light-gray">Estimate Slip</p>
              <h3 class="font-heading text-xl text-charcoal font-medium">即時報價單</h3>
            </div>
            <span
              v-if="quoteResult"
              class="px-2 py-0.5 rounded text-[10px] border"
              :class="
                quoteResult.quote_mode === 'orca'
                  ? 'bg-sage/15 text-sage border-sage/40'
                  : 'bg-cream text-warm-gray border-clay'
              "
            >
              {{ quoteResult.quote_mode === 'orca' ? '🎯 精準切片' : '⚡ 幾何算法' }}
            </span>
          </div>

          <div v-if="quoting" class="py-12 text-center text-xs text-warm-gray animate-pulse">
            正在計算模型重量與印製工時…
          </div>

          <div v-else-if="!quoteResult" class="py-10 text-center text-xs text-warm-gray space-y-2">
            <p>上傳 STL 或 3MF 模型後</p>
            <p>這裡會立即顯示透明報價明細</p>
          </div>

          <div v-else class="space-y-4 text-xs">
            <div class="space-y-2.5">
              <div class="flex justify-between">
                <span class="text-warm-gray">材質規格</span>
                <span class="text-charcoal font-medium inline-flex items-center gap-1.5">
                  <span
                    class="w-2.5 h-2.5 rounded-full border border-charcoal/20"
                    :style="{ backgroundColor: activeFilamentColor }"
                  ></span>
                  {{ quoteResult.profile_name }}
                </span>
              </div>
              <div class="flex justify-between">
                <span class="text-warm-gray">預估重量</span>
                <span class="text-charcoal font-mono">{{ quoteResult.model_weight_g }} g</span>
              </div>
              <div class="flex justify-between">
                <span class="text-warm-gray">預估工時</span>
                <span class="text-charcoal">{{ quoteResult.estimated_print_time_human }}</span>
              </div>
              <div v-if="quoteResult.dimensions_mm?.x" class="flex justify-between">
                <span class="text-warm-gray">模型尺寸</span>
                <span class="text-charcoal font-mono">
                  {{ quoteResult.dimensions_mm.x }} × {{ quoteResult.dimensions_mm.y }} × {{ quoteResult.dimensions_mm.z }} mm
                </span>
              </div>
              <div class="pt-2 border-t border-clay/50 flex justify-between">
                <span class="text-warm-gray">印製費（材料＋工時）</span>
                <span class="text-charcoal font-medium">{{ currencyPrefix }} {{ quoteResult.material_cost }}</span>
              </div>
              <div class="flex justify-between">
                <span class="text-warm-gray">運費</span>
                <span class="text-charcoal font-medium">{{ currencyPrefix }} {{ quoteResult.shipping_cost }}</span>
              </div>
              <div v-if="couponApplied" class="flex justify-between text-sage">
                <span>優惠碼折抵 ({{ couponApplied.code }})</span>
                <span>- {{ currencyPrefix }} {{ couponApplied.discount }}</span>
              </div>
            </div>

            <div class="pt-3 border-t border-clay flex items-baseline justify-between">
              <span class="text-charcoal font-medium">預估總金額</span>
              <span class="font-heading text-3xl text-terracotta font-medium">
                {{ currencyPrefix }} {{ finalCheckoutTotal }}
              </span>
            </div>

            <div
              v-if="quoteResult.gcode_available && quoteResult.gcode_url"
              class="rounded-lg bg-sage/10 border border-sage/30 p-3 flex items-center justify-between gap-2"
            >
              <span class="text-sage font-medium">✓ 已生成真實 G-code 逐層路徑</span>
              <div class="flex items-center gap-2 shrink-0">
                <button
                  v-if="gcodeReady && previewTab !== 'gcode'"
                  type="button"
                  @click="selectPreviewTab('gcode')"
                  class="px-2 py-0.5 rounded bg-sage text-cream text-[11px] cursor-pointer"
                >
                  看 3D 路徑
                </button>
                <a :href="quoteResult.gcode_url" target="_blank" class="underline text-charcoal text-[11px]">
                  下載
                </a>
              </div>
            </div>
            <div v-else class="rounded-lg bg-cream border border-clay/70 p-2.5 text-[11px] text-warm-gray">
              此商店目前使用免費版幾何算法快速估價（無 G-code 路徑預覽）。
            </div>

            <div
              v-if="Array.isArray(quoteResult.warnings) && quoteResult.warnings.length"
              class="rounded-lg bg-terracotta/10 border border-terracotta/30 p-2.5 text-[11px] text-charcoal space-y-1"
            >
              <p v-for="(w, idx) in quoteResult.warnings" :key="idx">⚠️ {{ w }}</p>
            </div>

            <button
              v-if="!showCheckout"
              type="button"
              @click="showCheckout = true"
              class="w-full py-3 rounded-lg bg-terracotta text-cream hover:bg-copper font-medium tracking-wide cursor-pointer"
            >
              填寫收件資料並下單 →
            </button>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>
