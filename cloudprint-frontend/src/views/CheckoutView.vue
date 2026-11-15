<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import CheckoutForm from '../components/CheckoutForm.vue'
import StoreSelector from '../components/StoreSelector.vue'
import { calculateOrderShipping, loadSiteConfig, slicerConfig } from '../composables/useSiteConfig.js'

const router = useRouter()
const route = useRoute()

const pricingData = ref(null)
const selectedStore = ref(null)

// 運送方式：'myship' (賣貨便) | 'cvs' (7-11 店到店)
const shippingMethod = ref('myship')

// ── 優惠碼 (Coupon) 折扣機制（統一向後端即時驗證）────────
const promoCodeInput = ref('')
const appliedCoupon = ref(null) // { code, discount, description }
const promoMessage = ref('')
const promoError = ref('')
const promoChecking = ref(false)

async function applyPromoCode(customCode = null) {
  const code = (customCode || promoCodeInput.value).trim().toUpperCase()
  promoError.value = ''

  if (!code) {
    promoError.value = '請輸入優惠折扣碼'
    return
  }

  promoChecking.value = true
  try {
    const resp = await fetch('/api/v1/commerce/validate-coupon', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CloudPrint-Client': '1',
      },
      body: JSON.stringify({ code }),
    })
    const data = await resp.json().catch(() => ({}))
    if (resp.ok && data.valid) {
      appliedCoupon.value = {
        code: data.code,
        discount: Number(data.discount || 0),
        description: data.description || `折抵 NT$ ${data.discount}`,
      }
      promoCodeInput.value = data.code
      promoMessage.value = `✦ 優惠碼 [${data.code}] 已成功套用：${appliedCoupon.value.description}`
    } else {
      appliedCoupon.value = null
      promoError.value = data.detail || '此優惠碼無效或已過期'
    }
  } catch (_) {
    appliedCoupon.value = null
    promoError.value = '驗證優惠碼失敗，請稍後再試'
  } finally {
    promoChecking.value = false
  }
}

function cancelPromoCode() {
  appliedCoupon.value = null
  promoCodeInput.value = ''
  promoMessage.value = ''
  promoError.value = ''
}

// ── 動態費用試算（與後端 runtime_config 完全同步）─────────
const materialCost = computed(() => Number(pricingData.value?.material_cost || 0))

const shippingCalc = computed(() => calculateOrderShipping(materialCost.value, shippingMethod.value))
const shippingFee = computed(() => shippingCalc.value.shippingFee)
const craftHandlingFee = computed(() => shippingCalc.value.craftHandlingFee)
const freeShippingApplied = computed(() => shippingCalc.value.freeShippingApplied)

const subtotal = computed(() => {
  return materialCost.value + shippingFee.value + craftHandlingFee.value
})

const discountAmount = computed(() => {
  return appliedCoupon.value ? appliedCoupon.value.discount : 0
})

const finalTotal = computed(() => {
  // 折扣後應付總額不低於基本物流費用
  return Math.max(shippingFee.value, subtotal.value - discountAmount.value)
})

// ── 從 sessionStorage 讀取報價資料 ──────────────────────
function loadStoredPricing() {
  const possibleKeys = [
    'cloudprint_estimate',
    'estimate',
    'slice_estimate',
    'pricing',
    'priceEstimate',
    'sliceEstimate',
    'cloudprint_quote',
  ]

  for (const k of possibleKeys) {
    const raw = sessionStorage.getItem(k)
    if (raw) {
      try {
        const parsed = JSON.parse(raw)
        if (parsed && (parsed.total_price !== undefined || parsed.material_cost !== undefined)) {
          return parsed
        }
      } catch (e) {}
    }
  }

  for (let i = 0; i < sessionStorage.length; i++) {
    const key = sessionStorage.key(i)
    try {
      const raw = sessionStorage.getItem(key)
      const parsed = JSON.parse(raw)
      if (
        parsed &&
        typeof parsed === 'object' &&
        (parsed.total_price !== undefined || parsed.material_cost !== undefined)
      ) {
        return parsed
      }
    } catch (e) {}
  }

  return null
}

function formatCurrency(val) {
  if (val === undefined || val === null || isNaN(val)) return '0'
  return Number(val).toLocaleString('zh-TW')
}

function handleStoreSelected(store) {
  selectedStore.value = store
}

// ── 送出狀態 ──────────────────────────────────────────
const isSubmitting = ref(false)
const submitError = ref('')
const lastFormData = ref(null)

async function handleFormSubmit(formData) {
  isSubmitting.value = true
  submitError.value = ''
  lastFormData.value = formData

  const weight = pricingData.value?.model_weight_g ? `${pricingData.value.model_weight_g} g` : '50 g'
  const time = pricingData.value?.estimated_print_time_human || '約 2 小時'
  const filename = pricingData.value?.gcode_filename || pricingData.value?.stl_filename || pricingData.value?.filename || 'custom_model.stl'

  const gcodeFile = pricingData.value?.gcode_filename || (pricingData.value?.job_id ? `${pricingData.value.job_id}.gcode` : null)
  if (!gcodeFile) {
    submitError.value = '找不到切片資訊，請先返回首頁重新上傳模型。'
    isSubmitting.value = false
    return
  }

  // 1. 呼叫後端統一結帳入口 (/api/v1/commerce/checkout，支援可插拔金流或免付款排隊)
  let printResult = null
  try {
    const resp = await fetch('/api/v1/commerce/checkout', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CloudPrint-Client': '1',
      },
      body: JSON.stringify({
        gcode_filename: gcodeFile,
        shipping_method: formData.shippingMethod || 'cvs',
        customer_name: formData.name,
        customer_phone: formData.phone,
        customer_email: formData.email,
        shipping_store_name: formData.storeName,
        shipping_store_id: formData.storeId,
        shipping_store_address: formData.storeAddress,
        myship_order_id: formData.myshipOrderId,
        combine_notes: formData.combineNotes,
        coupon_code: appliedCoupon.value ? appliedCoupon.value.code : null,
      }),
    })

    if (!resp.ok) {
      const errData = await resp.json().catch(() => ({}))
      submitError.value = errData.detail || '建立訂單時發生問題，請稍後再試。'
      isSubmitting.value = false
      return
    }

    printResult = await resp.json().catch(() => ({}))
  } catch (err) {
    console.warn('呼叫結帳 API 失敗:', err)
    submitError.value = '無法連線到伺服器，請檢查網路狀態或稍後再試。'
    isSubmitting.value = false
    return
  }

  // 2. 構建訂單資料（以伺服器端回傳之權威編號、計價與隨機身分代碼為準）
  const isMyship = formData.shippingMethod === 'myship'
  const finalOrderId = printResult?.order_id || `CP${Date.now()}`
  const accessToken = printResult?.access_token || null
  const trackingUrl = printResult?.tracking_url || `/order/${finalOrderId}${accessToken ? '#token=' + accessToken : ''}`
  const isExternalPayment = printResult?.action === 'form_post' && printResult?.checkout_url

  const orderData = {
    orderId: finalOrderId,
    id: finalOrderId,
    access_token: accessToken,
    tracking_url: trackingUrl,
    createdAt: new Date().toLocaleDateString('zh-TW', {
      year: 'numeric',
      month: 'long',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    }),
    status: printResult?.status || 'queued',
    progress: 0,
    queuePosition: printResult?.queue_position ?? 1,
    nozzle_target: printResult?.nozzle_target || pricingData.value?.nozzle_target || 205,
    bed_target: printResult?.bed_target || pricingData.value?.bed_target || 60,
    nozzleTarget: printResult?.nozzle_target || pricingData.value?.nozzle_target || 205,
    bedTarget: printResult?.bed_target || pricingData.value?.bed_target || 60,
    nozzleTemp: 0,
    bedTemp: 0,
    customer: {
      name: formData.name,
      phone: formData.phone,
      email: formData.email,
    },
    shipping: {
      method: isMyship ? '7-ELEVEN 賣貨便 (專屬賣場快速下單)' : '7-ELEVEN 店到店門市取貨',
      shippingMethod: formData.shippingMethod,
      myshipOrderId: formData.myshipOrderId || null,
      combineNotes: formData.combineNotes || null,
      storeName: isMyship ? '7-11 賣貨便指定門市' : `${formData.storeName} (店號 ${formData.storeId})`,
      storeAddress: formData.storeAddress || (isMyship ? '依賣貨便填寫之取件門市' : '指定 7-ELEVEN 門市'),
      estimatedDelivery: isMyship ? '賣貨便確認後 2 - 3 天出貨' : '3 - 5 個工作天配送到店',
    },
    item: {
      filename,
      material: `${slicerConfig.filamentType} · ${slicerConfig.filamentName}`,
      layerHeight: `${slicerConfig.layerHeight}mm 標準層高`,
      infill: `${slicerConfig.infillDensity} 幾何填充`,
      printerModel: `${slicerConfig.machineName} (${slicerConfig.buildVolume.x}×${slicerConfig.buildVolume.y}×${slicerConfig.buildVolume.z}mm)`,
      dimensions: '標準成型尺寸',
      weight,
      estimatedTime: time,
    },
    pricing: {
      materialCost: printResult?.pricing?.material_cost ?? materialCost.value,
      craftServiceCost: craftHandlingFee.value,
      shippingCost: printResult?.pricing?.shipping_cost ?? shippingFee.value,
      discount: printResult?.pricing?.discount ?? discountAmount.value,
      coupon_code: printResult?.pricing?.coupon_code ?? (appliedCoupon.value ? appliedCoupon.value.code : null),
      total: printResult?.pricing?.total_price ?? finalTotal.value,
      paymentMethod: isExternalPayment ? '線上金流安全付款' : '排隊確認下單',
      paymentStatus: isExternalPayment ? '待完成線上付款' : '已確認排入佇列',
      model_weight_g: pricingData.value?.model_weight_g,
      estimated_print_time_human: time,
      material_cost: materialCost.value,
      shipping_cost: shippingFee.value,
      total_price: finalTotal.value,
    },
    model_weight_g: pricingData.value?.model_weight_g,
    estimated_print_time_human: time,
    material_cost: materialCost.value,
    shipping_cost: shippingFee.value,
    total_price: finalTotal.value,
    store: {
      storeId: formData.storeId,
      storeName: formData.storeName,
      storeAddress: formData.storeAddress,
    },
    formData,
  }

  // 儲存訂單至 sessionStorage（同時以 orderId 與 accessToken 索引）
  sessionStorage.setItem('cloudprint_order', JSON.stringify(orderData))
  sessionStorage.setItem(`order_${finalOrderId}`, JSON.stringify(orderData))
  if (accessToken) {
    sessionStorage.setItem(`order_${accessToken}`, JSON.stringify(orderData))
  }
  sessionStorage.setItem('latest_order_id', finalOrderId)

  // 3. 若後端回傳需透過 Form POST 跳轉外部金流收銀台（例如綠界 AioCheckOut）
  // 改以新分頁開啟收銀台，保留原本頁面並導向訂單追蹤頁等待付款完成
  if (isExternalPayment && printResult.form_fields) {
    const form = document.createElement('form')
    form.method = 'POST'
    form.action = printResult.checkout_url
    form.target = '_blank'
    form.style.display = 'none'
    for (const [k, v] of Object.entries(printResult.form_fields)) {
      const input = document.createElement('input')
      input.type = 'hidden'
      input.name = k
      input.value = String(v ?? '')
      form.appendChild(input)
    }
    document.body.appendChild(form)
    form.submit()
    form.remove()
    isSubmitting.value = false
    router.push(trackingUrl)
    return
  }

  // 4. 免跳轉模式：直接導向訂單追蹤頁面
  router.push(trackingUrl)
}

onMounted(() => {
  loadSiteConfig()
  const stored = loadStoredPricing()
  if (!stored) {
    router.replace('/')
    return
  }
  pricingData.value = stored

  // 若 URL 帶有 promo 參數則自動嘗試套用優惠碼
  if (route.query.promo) {
    applyPromoCode(route.query.promo)
  }
})
</script>

<template>
  <div class="min-h-screen py-10 bg-cream">
    <!-- 載入中過渡 -->
    <div v-if="!pricingData" class="max-w-5xl mx-auto px-6 py-20 text-center font-body text-warm-gray animate-fade-in">
      <div class="w-8 h-8 mx-auto mb-4 border-2 border-clay border-t-terracotta rounded-full animate-spin"></div>
      <p class="text-xs tracking-[0.2em] uppercase font-light">正在載入訂單摘要...</p>
    </div>

    <!-- 結帳主要內容 -->
    <div v-else class="max-w-5xl mx-auto px-6 animate-fade-in font-body">
      <!-- 頂部返回連結 -->
      <div class="mb-8 flex items-center justify-between">
        <router-link
          to="/"
          class="inline-flex items-center gap-2 text-sm text-warm-gray hover:text-charcoal transition-colors duration-300 group"
        >
          <span class="transition-transform duration-300 group-hover:-translate-x-1 font-body">←</span>
          <span class="tracking-wide">返回修改</span>
        </router-link>

        <span class="text-xs text-warm-gray font-light">
          工藝級 3D 代印結帳
        </span>
      </div>

      <!-- 優惠碼套用提示橫幅 -->
      <div
        v-if="appliedCoupon"
        class="mb-6 p-4 rounded-lg bg-sage/15 border border-sage/40 flex items-center justify-between gap-4 animate-fade-in text-xs text-charcoal"
      >
        <div class="flex items-center gap-2.5">
          <span class="w-2 h-2 rounded-full bg-sage"></span>
          <span class="font-medium">{{ promoMessage }}</span>
        </div>
        <button
          type="button"
          @click="cancelPromoCode"
          class="text-stone hover:text-charcoal underline underline-offset-2 cursor-pointer text-[11px]"
        >
          取消套用
        </button>
      </div>

      <!-- 標題區域與日系工藝微裝飾 -->
      <div class="mb-10 pb-6 border-b border-clay/60 flex items-end justify-between gap-4">
        <div>
          <p class="text-xs tracking-[0.2em] uppercase text-warm-gray mb-1.5 font-light">
            Step 02 / Finalize Order
          </p>
          <h1 class="font-heading text-3xl sm:text-4xl text-charcoal font-medium">
            結帳確認
          </h1>
        </div>

        <div class="hidden sm:flex items-center gap-3 text-stone/80">
          <span class="w-8 h-px bg-clay"></span>
          <span class="text-[11px] tracking-[0.25em] uppercase text-warm-gray/70 font-light">
            CloudPrint 工藝代印
          </span>
          <div class="w-1.5 h-1.5 rounded-full bg-terracotta/70"></div>
        </div>
      </div>

      <!-- 兩欄式佈局 (左 2 欄 訂單摘要，右 3 欄 收件與模式) -->
      <div class="grid grid-cols-1 lg:grid-cols-5 gap-8 lg:gap-10 items-start">
        <!-- ── 左欄 (col-span-2)：訂單摘要 ──────────────────────── -->
        <div class="lg:col-span-2">
          <div class="bg-linen border border-clay rounded-lg p-6 sm:p-8 sticky top-8 shadow-sm">
            <!-- 區塊標題 -->
            <div class="flex items-baseline justify-between mb-6 pb-3 border-b border-clay/60">
              <h2 class="font-heading text-2xl text-charcoal font-medium">
                訂單摘要
              </h2>
              <span class="text-[10px] tracking-[0.2em] uppercase text-warm-gray font-light">
                Summary
              </span>
            </div>

            <!-- 模型克重與印製時間資訊 -->
            <div class="bg-cream/70 border border-clay/60 rounded p-4 mb-6 space-y-2.5">
              <div class="flex items-center justify-between text-xs text-warm-gray">
                <span class="flex items-center gap-2 font-light">
                  <svg class="w-3.5 h-3.5 text-stone shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
                    <path stroke-linecap="round" stroke-linejoin="round" d="M12 3v17.25m0 0c-1.472 0-2.882.265-4.185.75M12 20.25c1.472 0 2.882.265 4.185.75M18.75 4.97A48.416 48.416 0 0 0 12 4.5c-2.291 0-4.545.16-6.75.47m13.5 0c1.01.143 2.01.317 3 .52m-16.5-.52c-1.01.143-2.01.317-3 .52m16.5 0V8.25m-16.5 0V8.25" />
                  </svg>
                  模型預估重量
                </span>
                <span class="font-medium text-charcoal">
                  {{ pricingData.model_weight_g }} g
                </span>
              </div>

              <div class="flex items-center justify-between text-xs text-warm-gray">
                <span class="flex items-center gap-2 font-light">
                  <svg class="w-3.5 h-3.5 text-stone shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
                    <path stroke-linecap="round" stroke-linejoin="round" d="M12 6v6h4.5m4.5 0a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z" />
                  </svg>
                  預估列印工時
                </span>
                <span class="font-medium text-charcoal">
                  {{ pricingData.estimated_print_time_human || '約 2 小時' }}
                </span>
              </div>
            </div>

            <!-- 分隔線 -->
            <div class="border-t border-clay my-6"></div>

            <!-- 費用明細 -->
            <div class="space-y-3 text-sm font-body">
              <div class="flex items-center justify-between text-warm-gray font-light">
                <span class="tracking-wide">材料與工藝製作費</span>
                <span class="text-charcoal font-normal">
                  NT$ {{ formatCurrency(materialCost) }}
                </span>
              </div>

              <div class="flex items-center justify-between text-warm-gray font-light">
                <span class="tracking-wide">
                  {{ shippingMethod === 'myship' ? '7-11 賣貨便運費' : '7-11 店到店取貨運費' }}
                  <span v-if="freeShippingApplied" class="text-[11px] text-sage ml-1">(滿額免運)</span>
                </span>
                <span class="text-charcoal font-normal">
                  NT$ {{ formatCurrency(shippingFee) }}
                </span>
              </div>

              <div v-if="craftHandlingFee > 0" class="flex items-center justify-between text-warm-gray font-light">
                <span class="tracking-wide">賣貨便包裝處理費</span>
                <span class="text-charcoal font-normal">
                  NT$ {{ formatCurrency(craftHandlingFee) }}
                </span>
              </div>

              <!-- 優惠折扣行 -->
              <div v-if="discountAmount > 0" class="flex items-center justify-between text-sage font-light pt-1">
                <span class="tracking-wide flex items-center gap-1">
                  <span>✦ 優惠碼折抵{{ appliedCoupon?.code ? ` (${appliedCoupon.code})` : '' }}</span>
                </span>
                <span class="font-medium">
                  - NT$ {{ formatCurrency(discountAmount) }}
                </span>
              </div>
            </div>

            <!-- 優惠碼輸入區塊 -->
            <div class="mt-6 pt-5 border-t border-clay/60">
              <label class="block text-[11px] tracking-[0.15em] uppercase text-warm-gray mb-2">
                優惠折扣碼 (Promo Code)
              </label>
              <div class="flex gap-2">
                <input
                  v-model="promoCodeInput"
                  type="text"
                  placeholder="輸入優惠碼"
                  @keydown.enter.prevent="applyPromoCode()"
                  class="flex-1 border border-clay rounded px-3 py-2 bg-cream text-charcoal text-xs font-mono uppercase focus:outline-none focus:border-terracotta"
                />
                <button
                  type="button"
                  :disabled="promoChecking"
                  @click="applyPromoCode()"
                  class="px-3.5 py-2 rounded bg-stone/20 hover:bg-stone/30 disabled:opacity-50 text-charcoal text-xs font-medium cursor-pointer transition-colors"
                >
                  {{ promoChecking ? '驗證中…' : '套用' }}
                </button>
              </div>
              <p v-if="promoError" class="mt-1 text-[11px] text-rose">
                {{ promoError }}
              </p>
            </div>

            <!-- 分隔線 -->
            <div class="border-t border-clay my-6"></div>

            <!-- 總計 -->
            <div class="flex items-baseline justify-between pt-1">
              <div>
                <span class="block text-xs tracking-[0.15em] uppercase text-warm-gray">
                  應付總額
                </span>
                <span class="text-[11px] text-light-gray font-light">
                  含稅金與防震工藝紙盒包裝
                </span>
              </div>
              <div class="text-right">
                <span
                  class="font-heading text-3xl sm:text-4xl font-medium tracking-tight text-terracotta"
                >
                  NT$ {{ formatCurrency(finalTotal) }}
                </span>
              </div>
            </div>

            <div class="mt-8 pt-5 border-t border-clay/60 text-[11px] text-warm-gray leading-relaxed font-light">
              <p>✦ 每一件作品印製完成後，均由職人手作拆除支撐結構、細心修整邊緣，確認無誤後寄出。</p>
            </div>
          </div>
        </div>

        <!-- ── 右欄 (col-span-3)：收件資訊 + 雙軌下單表單 ──────────── -->
        <div class="lg:col-span-3">
          <div class="bg-linen border border-clay rounded-lg p-6 sm:p-8 shadow-sm">
            <!-- 區塊標題 -->
            <div class="flex items-baseline justify-between mb-8 pb-3 border-b border-clay/60">
              <div>
                <h2 class="font-heading text-2xl text-charcoal font-medium">
                  寄送方式與收件資料
                </h2>
                <p class="text-xs text-warm-gray font-light mt-1">
                  支援 7-11 賣貨便專屬賣場快速結帳，亦可直接填寫門市由工坊安排店到店
                </p>
              </div>
              <span class="text-[10px] tracking-[0.2em] uppercase text-warm-gray font-light">
                Shipping
              </span>
            </div>

            <!-- 處理中 Loading 遮罩提示 -->
            <div
              v-if="isSubmitting"
              class="mb-6 p-4 rounded bg-terracotta/10 border border-terracotta/30 flex items-center gap-3 animate-pulse"
            >
              <div class="w-4 h-4 border-2 border-terracotta border-t-transparent rounded-full animate-spin"></div>
              <p class="text-xs text-charcoal font-medium">
                正在建立訂單並加入列印佇列…
              </p>
            </div>

            <!-- 錯誤提示與應變操作 -->
            <div
              v-if="submitError"
              class="mb-6 p-4 rounded bg-rose/10 border border-rose/30 space-y-3 animate-fade-in"
            >
              <div class="flex items-start gap-2.5">
                <svg class="w-4 h-4 text-rose shrink-0 mt-0.5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
                </svg>
                <div class="text-xs text-charcoal leading-relaxed">
                  <p class="font-medium text-rose mb-0.5">無法建立訂單：</p>
                  <p>{{ submitError }}</p>
                </div>
              </div>

              <!-- 操作按鈕組 -->
              <div class="flex flex-wrap items-center gap-2.5 pt-2 border-t border-rose/20 text-xs">
                <button
                  type="button"
                  @click="handleFormSubmit(lastFormData)"
                  class="px-3 py-1.5 rounded bg-terracotta text-cream hover:bg-copper transition-colors cursor-pointer"
                >
                  重試送出訂單
                </button>
              </div>
            </div>

            <!-- CheckoutForm 表單 -->
            <CheckoutForm
              :selected-store="selectedStore"
              :current-shipping-method="shippingMethod"
              @update:shipping-method="shippingMethod = $event"
              @submit="handleFormSubmit"
            >
              <StoreSelector
                v-model="selectedStore"
                @store-selected="handleStoreSelected"
              />
            </CheckoutForm>
          </div>
        </div>

      </div>
    </div>
  </div>
</template>
