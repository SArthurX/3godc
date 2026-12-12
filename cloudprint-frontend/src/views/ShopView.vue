<script setup>
import { ref, reactive, computed, onMounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { formatPricePerMinute } from '../composables/useSiteConfig.js'
import { rememberOrderToken, submitGatewayPostForm } from '../utils/paymentForm.js'

const route = useRoute()
const router = useRouter()

const shopLoading = ref(true)
const shopError = ref('')
const shop = ref(null)

const selectedProfileId = ref('')
const selectedFiles = ref([])
const scale = ref(100)
const strength = ref('standard')
const orientation = ref('original')
const enableSupport = ref(true)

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

function onFileChange(event) {
  const files = Array.from(event.target?.files || [])
  if (!files.length) return
  selectedFiles.value = files
  runQuote()
}

async function runQuote() {
  if (!selectedFiles.value.length || !shop.value) return
  quoting.value = true
  quoteError.value = ''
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
  <div class="max-w-5xl mx-auto px-6 py-10 space-y-8">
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
                shop.capabilities?.quote_engine === 'orca'
                  ? 'bg-sage/15 text-sage border-sage/40'
                  : 'bg-cream text-warm-gray border-clay'
              "
            >
              {{ shop.capabilities?.quote_engine === 'orca' ? 'OrcaSlicer 精準切片' : '演算法極速估價' }}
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
        <!-- Left: Upload + Material & Strength Controls -->
        <div class="lg:col-span-7 space-y-6">
          <!-- 1. 選擇材質 -->
          <div class="bg-linen border border-clay rounded-xl p-5 space-y-3">
            <h2 class="font-heading text-base text-charcoal font-medium">1. 選擇列印材質與規格</h2>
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
                      class="w-3 h-3 rounded-full border border-charcoal/20 shrink-0"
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

          <!-- 2. 上傳 3D 模型 -->
          <div class="bg-linen border border-clay rounded-xl p-5 space-y-4">
            <h2 class="font-heading text-base text-charcoal font-medium">2. 上傳 STL / 3MF 模型並調整參數</h2>
            <label class="block border-2 border-dashed border-clay hover:border-terracotta rounded-xl p-6 text-center bg-cream/60 cursor-pointer transition-colors">
              <input type="file" accept=".stl,.3mf" multiple class="hidden" @change="onFileChange" />
              <p class="text-sm text-charcoal font-medium">
                {{ selectedFiles.length ? `已選擇 ${selectedFiles.length} 個檔案：${selectedFiles.map(f => f.name).join(', ')}` : '點擊選擇 .stl 或 .3mf 模型檔案（上限 50MB）' }}
              </p>
              <p class="text-[11px] text-warm-gray mt-1">上傳後立即自動估算重量、列印工時與報價</p>
            </label>

            <div class="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs">
              <label class="space-y-1">
                <span class="text-warm-gray">縮放比例 ({{ scale }}%)</span>
                <input
                  v-model.number="scale"
                  type="range"
                  min="10"
                  max="200"
                  step="5"
                  @change="runQuote"
                  class="w-full accent-terracotta"
                />
              </label>

              <label class="space-y-1">
                <span class="text-warm-gray">結構強度</span>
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

              <label class="space-y-1 flex flex-col justify-center pt-3">
                <span class="inline-flex items-center gap-2 text-charcoal cursor-pointer">
                  <input v-model="enableSupport" type="checkbox" @change="runQuote" class="accent-terracotta" />
                  啟用懸空支撐估算
                </span>
              </label>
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
                <span class="text-charcoal font-medium">{{ quoteResult.profile_name }}</span>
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
              class="rounded-lg bg-sage/10 border border-sage/30 p-3 flex items-center justify-between"
            >
              <span class="text-sage font-medium">✓ 已生成真實 G-code 切片路徑</span>
              <a :href="quoteResult.gcode_url" target="_blank" class="underline text-charcoal">
                檢視 G-code
              </a>
            </div>
            <div v-else class="rounded-lg bg-cream border border-clay/70 p-2.5 text-[11px] text-warm-gray">
              此商店目前使用免費版幾何算法快速估價（無 G-code 路徑預覽）。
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
