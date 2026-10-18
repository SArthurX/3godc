<script setup>
import { ref, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import CheckoutForm from '../components/CheckoutForm.vue'
import StoreSelector from '../components/StoreSelector.vue'

const router = useRouter()

const pricingData = ref(null)
const selectedStore = ref(null)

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
      } catch (e) {
        // 略過解析失敗的鍵值
      }
    }
  }

  // 若預設 key 未命中，掃描所有 sessionStorage 鍵值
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

// 格式化金錢數值
function formatCurrency(val) {
  if (val === undefined || val === null || isNaN(val)) return '0'
  return Number(val).toLocaleString('zh-TW')
}

// 產生訂單編號: CP + YYYYMMDD + 隨機3位數
function generateOrderId() {
  const d = new Date()
  const year = d.getFullYear()
  const month = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  const random3 = String(Math.floor(Math.random() * 900) + 100)
  return `CP${year}${month}${day}${random3}`
}

function handleStoreSelected(store) {
  selectedStore.value = store
}

// ── 送出狀態 ──────────────────────────────────────────
const isSubmitting = ref(false)
const submitError = ref('')
const lastFormData = ref(null)

async function handleFormSubmit(formData, force = false) {
  isSubmitting.value = true
  submitError.value = ''
  lastFormData.value = formData

  const orderId = generateOrderId()

  const materialCost = Number(pricingData.value?.material_cost || 0)
  const shippingCost = Number(pricingData.value?.shipping_cost || 60)
  const total = Number(pricingData.value?.total_price || (materialCost + shippingCost))
  const weight = pricingData.value?.model_weight_g ? `${pricingData.value.model_weight_g} g` : '50 g'
  const time = pricingData.value?.estimated_print_time_human || '約 2 小時'
  const filename = pricingData.value?.gcode_filename || pricingData.value?.stl_filename || pricingData.value?.filename || 'custom_model.stl'

  // 1. 呼叫後端本地直印 API
  try {
    const resp = await fetch('/api/v1/printer/print-local', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        gcode_filename: pricingData.value?.gcode_filename,
        order_id: orderId,
        customer_name: formData.name,
        customer_phone: formData.phone,
        customer_email: formData.email,
        shipping_store_name: formData.storeName,
        shipping_store_id: formData.storeId,
        total_price: total,
        force: force,
      }),
    })

    if (!resp.ok) {
      const errData = await resp.json().catch(() => ({}))
      submitError.value = errData.detail || '發送至列印機時發生問題，請確認機台連線。'
      isSubmitting.value = false
      return
    }
  } catch (err) {
    console.warn('呼叫本地開印 API 失敗:', err)
    submitError.value = '無法連線到本地後端伺服器 (http://localhost:8000)，請確認後端運行中。'
    isSubmitting.value = false
    return
  }

  // 2. 構建訂單資料
  const orderData = {
    orderId,
    id: orderId,
    createdAt: new Date().toLocaleDateString('zh-TW', {
      year: 'numeric',
      month: 'long',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    }),
    status: 'printing',
    progress: 0,
    queuePosition: 0,
    customer: {
      name: formData.name,
      phone: formData.phone,
      email: formData.email,
    },
    shipping: {
      method: '7-ELEVEN 門市取貨 (本地跑通模式)',
      storeName: `${formData.storeName} (店號 ${formData.storeId})`,
      storeAddress: formData.storeAddress || '指定 7-ELEVEN 門市',
      estimatedDelivery: '3 - 5 個工作天配送到店',
    },
    item: {
      filename,
      material: '工藝啞光 PLA · 陶土白 (Terracotta White)',
      layerHeight: '0.20mm 標準層高',
      infill: '15% 幾何填充',
      printerModel: 'Ender 3 V3 KE (220×220×240mm)',
      dimensions: '標準成型尺寸',
      weight,
      estimatedTime: time,
    },
    pricing: {
      materialCost,
      craftServiceCost: 0,
      shippingCost,
      total,
      paymentMethod: '本地免付費實機測試',
      paymentStatus: '已確認派工',
      model_weight_g: pricingData.value?.model_weight_g,
      estimated_print_time_human: time,
      material_cost: materialCost,
      shipping_cost: shippingCost,
      total_price: total,
    },
    model_weight_g: pricingData.value?.model_weight_g,
    estimated_print_time_human: time,
    material_cost: materialCost,
    shipping_cost: shippingCost,
    total_price: total,
    store: {
      storeId: formData.storeId,
      storeName: formData.storeName,
      storeAddress: formData.storeAddress,
    },
    formData,
  }

  // 儲存訂單至 sessionStorage
  sessionStorage.setItem('cloudprint_order', JSON.stringify(orderData))
  sessionStorage.setItem(`order_${orderId}`, JSON.stringify(orderData))
  sessionStorage.setItem('latest_order_id', orderId)

  // 導向訂單確認頁面 /order/:id
  router.push(`/order/${orderId}`)
}

// 略過機台錯誤、僅建立展示訂單（容錯備用）
function proceedOffline() {
  if (!lastFormData.value) return
  const orderId = generateOrderId()
  const orderData = {
    orderId,
    id: orderId,
    createdAt: new Date().toLocaleDateString('zh-TW', {
      year: 'numeric',
      month: 'long',
      day: 'numeric',
    }),
    status: 'queued',
    progress: 0,
    queuePosition: 1,
    customer: lastFormData.value,
    pricing: pricingData.value || {},
  }
  sessionStorage.setItem('cloudprint_order', JSON.stringify(orderData))
  sessionStorage.setItem(`order_${orderId}`, JSON.stringify(orderData))
  router.push(`/order/${orderId}`)
}


onMounted(() => {
  const stored = loadStoredPricing()
  if (!stored) {
    // 若無報價資料，重導向至首頁
    router.replace('/')
    return
  }
  pricingData.value = stored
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
      <div class="mb-8">
        <router-link
          to="/"
          class="inline-flex items-center gap-2 text-sm text-warm-gray hover:text-charcoal transition-colors duration-300 group"
        >
          <span class="transition-transform duration-300 group-hover:-translate-x-1 font-body">←</span>
          <span class="tracking-wide">返回修改</span>
        </router-link>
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

        <!-- 微裝飾元素 (Atelier Craft Accent) -->
        <div class="hidden sm:flex items-center gap-3 text-stone/80">
          <span class="w-8 h-px bg-clay"></span>
          <span class="text-[11px] tracking-[0.25em] uppercase text-warm-gray/70 font-light">
            CloudPrint 工藝代印
          </span>
          <div class="w-1.5 h-1.5 rounded-full bg-terracotta/70"></div>
        </div>
      </div>

      <!-- 兩欄式佈局 (桌面：左 2 欄 訂單摘要，右 3 欄 收件資訊) -->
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

            <!-- 上方模型克重與印製時間資訊 -->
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
            <div class="space-y-3.5 text-sm font-body">
              <div class="flex items-center justify-between text-warm-gray font-light">
                <span class="tracking-wide">材料與工藝製作費</span>
                <span class="text-charcoal font-normal">
                  NT$ {{ formatCurrency(pricingData.material_cost) }}
                </span>
              </div>

              <div class="flex items-center justify-between text-warm-gray font-light">
                <span class="tracking-wide">7-ELEVEN 取貨運費</span>
                <span class="text-charcoal font-normal">
                  NT$ {{ formatCurrency(pricingData.shipping_cost) }}
                </span>
              </div>
            </div>

            <!-- 分隔線 -->
            <div class="border-t border-clay my-6"></div>

            <!-- 總計 (較大字體) -->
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
                <span class="font-heading text-3xl sm:text-4xl text-terracotta font-medium tracking-tight">
                  NT$ {{ formatCurrency(pricingData.total_price) }}
                </span>
              </div>
            </div>

            <!-- 選物店質感小承諾 -->
            <div class="mt-8 pt-5 border-t border-clay/60 text-[11px] text-warm-gray leading-relaxed font-light">
              <p>✦ 每一件作品印製完成後，均由職人手作拆除支撐結構、細心修整邊緣，確認無誤後寄出。</p>
            </div>
          </div>
        </div>

        <!-- ── 右欄 (col-span-3)：收件資訊 + 門市選擇 ──────────── -->
        <div class="lg:col-span-3">
          <div class="bg-linen border border-clay rounded-lg p-6 sm:p-8 shadow-sm">
            <!-- 區塊標題 -->
            <div class="flex items-baseline justify-between mb-8 pb-3 border-b border-clay/60">
              <div>
                <h2 class="font-heading text-2xl text-charcoal font-medium">
                  收件資訊
                </h2>
                <p class="text-xs text-warm-gray font-light mt-1">
                  請填寫取件人真實姓名與電話，商品到達指定超商將發送簡訊取件通知
                </p>
              </div>
              <span class="text-[10px] tracking-[0.2em] uppercase text-warm-gray font-light">
                Recipient
              </span>
            </div>

            <!-- 本地實機模式提示 -->
            <div class="mb-6 p-3.5 bg-cream/80 border border-clay rounded flex items-center justify-between text-xs text-warm-gray">
              <span class="flex items-center gap-2">
                <span class="w-2 h-2 rounded-full bg-sage animate-pulse"></span>
                <span>本地實機直印模式（Ender-3 V3 KE · 免金流直接開印）</span>
              </span>
              <span class="text-[10px] uppercase tracking-wider text-light-gray font-mono">Phase 1</span>
            </div>

            <!-- 處理中 Loading 遮罩提示 -->
            <div
              v-if="isSubmitting"
              class="mb-6 p-4 rounded bg-terracotta/10 border border-terracotta/30 flex items-center gap-3 animate-pulse"
            >
              <div class="w-4 h-4 border-2 border-terracotta border-t-transparent rounded-full animate-spin"></div>
              <p class="text-xs text-charcoal font-medium">
                正在將 G-code 檔案發送至 Ender-3 V3 KE 並啟動加熱與列印…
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
                  <p class="font-medium text-rose mb-0.5">無法啟動列印機：</p>
                  <p>{{ submitError }}</p>
                </div>
              </div>

              <!-- 操作按鈕組 -->
              <div class="flex flex-wrap items-center gap-2.5 pt-2 border-t border-rose/20 text-xs">
                <button
                  type="button"
                  @click="handleFormSubmit(lastFormData, false)"
                  class="px-3 py-1.5 rounded bg-cream border border-clay text-charcoal hover:bg-linen transition-colors cursor-pointer"
                >
                  重試連線
                </button>
                <button
                  type="button"
                  @click="handleFormSubmit(lastFormData, true)"
                  class="px-3 py-1.5 rounded bg-terracotta text-cream hover:bg-copper transition-colors cursor-pointer"
                >
                  強制執行開印
                </button>
                <button
                  type="button"
                  @click="proceedOffline"
                  class="px-3 py-1.5 rounded text-warm-gray hover:text-charcoal underline underline-offset-2 transition-colors cursor-pointer ml-auto"
                >
                  略過並進入訂單追蹤
                </button>
              </div>
            </div>

            <!-- CheckoutForm 表單，包含 StoreSelector 插槽 -->
            <CheckoutForm
              :selected-store="selectedStore"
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
