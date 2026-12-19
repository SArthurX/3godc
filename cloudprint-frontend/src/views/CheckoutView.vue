<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import CheckoutForm from '../components/CheckoutForm.vue'
import StoreSelector from '../components/StoreSelector.vue'
import {
  availablePrinters,
  calculateOrderShipping,
  commerceConfig,
  formatPublicMaterialLabel,
  loadSiteConfig,
  slicerConfig,
} from '../composables/useSiteConfig.js'
import { rememberOrderToken, submitGatewayPostForm } from '../utils/paymentForm.js'
import { useI18n } from '../composables/useI18n.js'

const { t, locale, formatDuration, formatApiError } = useI18n()

const router = useRouter()
const route = useRoute()

const pricingData = ref(null)
const selectedStore = ref(null)
const combinedOrder = ref(null) // { orderId, store }

// ── 優惠碼 (Coupon) 折扣機制（統一向後端即時驗證，並暫存於 sessionStorage 避免選 7-11 門市跳轉返回後消失）──
const COUPON_DRAFT_KEY = 'cloudprint_checkout_coupon'
const promoCodeInput = ref('')
const appliedCoupon = ref(null) // { code, discount, description }
const promoMessage = computed(() => {
  if (!appliedCoupon.value) return ''
  const desc =
    appliedCoupon.value.description ||
    t('checkout.promoDiscountFallback', { amount: appliedCoupon.value.discount })
  return t('checkout.promoAppliedBanner', { code: appliedCoupon.value.code, description: desc })
})
const promoError = ref('')
const promoChecking = ref(false)

function saveCouponDraft(coupon) {
  try {
    if (coupon && coupon.code) {
      sessionStorage.setItem(COUPON_DRAFT_KEY, JSON.stringify(coupon))
    } else {
      sessionStorage.removeItem(COUPON_DRAFT_KEY)
    }
  } catch (_) {}
}

function loadCouponDraft() {
  try {
    const raw = sessionStorage.getItem(COUPON_DRAFT_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw)
    if (parsed && typeof parsed.code === 'string' && parsed.code.trim()) {
      return parsed
    }
  } catch (_) {}
  return null
}

async function applyPromoCode(customCode = null) {
  const code = (customCode || promoCodeInput.value).trim().toUpperCase()
  promoError.value = ''

  if (!code) {
    promoError.value = t('checkout.promoEmptyError')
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
        description: data.description || '',
      }
      promoCodeInput.value = data.code
      saveCouponDraft(appliedCoupon.value)
    } else {
      appliedCoupon.value = null
      saveCouponDraft(null)
      promoError.value = data.code
        ? formatApiError(data.code, data.detail)
        : (data.detail || t('checkout.promoInvalid'))
    }
  } catch (_) {
    appliedCoupon.value = null
    promoError.value = t('checkout.promoVerifyFailed')
  } finally {
    promoChecking.value = false
  }
}

function cancelPromoCode() {
  appliedCoupon.value = null
  promoCodeInput.value = ''
  promoError.value = ''
  saveCouponDraft(null)
}

// ── 動態費用試算（與後端 runtime_config 完全同步）─────────
const materialCost = computed(() => Number(pricingData.value?.material_cost || 0))

const selectedPrinterMeta = computed(() => {
  const pid = String(pricingData.value?.printer_id || '').trim()
  const profId = String(pricingData.value?.profile_id || '').trim()
  if (pid) {
    const byId = availablePrinters.find((p) => p.id === pid)
    if (byId) return byId
  }
  if (profId) {
    const byProfile = availablePrinters.find((p) => p.profileId === profId)
    if (byProfile) return byProfile
  }
  return availablePrinters.find((p) => p.isDefault) || availablePrinters[0] || null
})

const displayMaterialLabel = computed(() => {
  const storedLabel = String(pricingData.value?.material_label || '').trim()
  if (storedLabel) return storedLabel
  const p = selectedPrinterMeta.value
  const useGlobalFallback =
    !p || availablePrinters.length <= 1 || p.isDefault || (p.profileId && p.profileId === slicerConfig.activeProfileId)
  return formatPublicMaterialLabel({
    materialLabel: p?.materialLabel || '',
    materialDisplayName: useGlobalFallback ? slicerConfig.materialDisplayName : '',
    filamentType: p?.filamentType || slicerConfig.filamentType,
    filamentName: p?.filamentName || slicerConfig.filamentName,
  })
})

const selectedSlotMeta = computed(() => {
  const rawSlot = pricingData.value?.ams_slot ?? pricingData.value?.filament_slot
  if (rawSlot === null || rawSlot === undefined || rawSlot === '') return null
  const slotNum = Number(rawSlot)
  if (!Number.isInteger(slotNum)) return null
  const slots = selectedPrinterMeta.value?.filamentSlots
  return Array.isArray(slots) ? slots.find((s) => Number(s.slot) === slotNum) || null : null
})

const displayFilamentColor = computed(
  () =>
    String(
      pricingData.value?.filament_color ||
        selectedSlotMeta.value?.filamentColor ||
        selectedPrinterMeta.value?.filamentColor ||
        slicerConfig.filamentColor ||
        ''
    ).trim()
)

const shippingCalc = computed(() => calculateOrderShipping(materialCost.value))
const combineShippingApplied = computed(() => Boolean(combinedOrder.value?.orderId))
const shippingFee = computed(() => (combineShippingApplied.value ? 0 : shippingCalc.value.shippingFee))
const freeShippingApplied = computed(() => !combineShippingApplied.value && shippingCalc.value.freeShippingApplied)

const subtotal = computed(() => {
  return materialCost.value + shippingFee.value
})

const discountAmount = computed(() => {
  const raw = appliedCoupon.value ? Number(appliedCoupon.value.discount || 0) : 0
  return Math.min(Math.max(0, raw), subtotal.value)
})

const rawDiscountedTotal = computed(() => {
  return Math.max(0, subtotal.value - discountAmount.value)
})

const minGatewayFloorApplied = computed(() => {
  return commerceConfig.paymentProvider === 'ecpay' && rawDiscountedTotal.value > 0 && rawDiscountedTotal.value < 6
})

const finalTotal = computed(() => {
  // 優惠碼可折抵整筆總額（含運費）；若折後剩 1~5 元且啟用綠界金流，依規範保底 NT$ 6
  return minGatewayFloorApplied.value ? 6 : rawDiscountedTotal.value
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
  return Number(val).toLocaleString(locale.value === 'en' ? 'en-US' : 'zh-TW')
}

function handleStoreSelected(store) {
  selectedStore.value = store
}

function handleCombineChanged(info) {
  combinedOrder.value = info && info.orderId ? info : null
  if (info?.store?.storeId) {
    selectedStore.value = {
      storeId: info.store.storeId,
      storeName: info.store.storeName || '7-ELEVEN 門市',
      storeAddress: info.store.storeAddress || '',
      address: info.store.storeAddress || '',
    }
  }
}

// ── 送出狀態 ──────────────────────────────────────────
const isSubmitting = ref(false)
const submitError = ref('')
const createdOrderUrl = ref('')
const lastFormData = ref(null)

async function handleFormSubmit(formData) {
  isSubmitting.value = true
  submitError.value = ''
  createdOrderUrl.value = ''
  lastFormData.value = formData

  const weight = pricingData.value?.model_weight_g ? `${pricingData.value.model_weight_g} g` : '50 g'
  const printTimeSec = pricingData.value?.estimated_print_time_sec ?? pricingData.value?.print_time_sec ?? null
  const time =
    formatDuration(printTimeSec, pricingData.value?.estimated_print_time_human) ||
    t('checkout.defaultEstimatedTime')
  const filename = pricingData.value?.gcode_filename || pricingData.value?.stl_filename || pricingData.value?.filename || 'custom_model.stl'

  const gcodeFile = pricingData.value?.gcode_filename || (pricingData.value?.job_id ? `${pricingData.value.job_id}.gcode` : null)
  if (!gcodeFile) {
    submitError.value = t('checkout.missingSliceError')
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
        printer_id: pricingData.value?.printer_id || null,
        profile_id: pricingData.value?.profile_id || null,
        filament_slot:
          pricingData.value?.filament_slot !== undefined ? pricingData.value.filament_slot : null,
        ams_slot:
          pricingData.value?.ams_slot !== undefined
            ? pricingData.value.ams_slot
            : pricingData.value?.filament_slot !== undefined
              ? pricingData.value.filament_slot
              : null,
        shipping_method: 'cvs',
        customer_name: formData.name,
        customer_phone: formData.phone,
        customer_email: formData.email,
        shipping_store_name: formData.storeName,
        shipping_store_id: formData.storeId,
        shipping_store_address: formData.storeAddress,
        combine_order_id: formData.combineOrderId || null,
        combine_notes: formData.combineNotes,
        coupon_code: appliedCoupon.value ? appliedCoupon.value.code : null,
        source_models: Array.isArray(pricingData.value?.source_models) ? pricingData.value.source_models : [],
      }),
    })

    if (!resp.ok) {
      const errData = await resp.json().catch(() => ({}))
      submitError.value = errData.code
        ? formatApiError(errData.code, errData.detail)
        : (errData.detail || t('checkout.createOrderFailed'))
      isSubmitting.value = false
      return
    }

    printResult = await resp.json().catch(() => ({}))
  } catch (err) {
    console.warn('呼叫結帳 API 失敗:', err)
    submitError.value = t('errors.NETWORK_ERROR')
    isSubmitting.value = false
    return
  }

  // 2. 構建訂單資料（以伺服器端回傳之權威編號、計價與隨機身分代碼為準）
  try {
    const finalOrderId = printResult?.order_id || `CP${Date.now()}`
    const accessToken = printResult?.access_token || null
    const trackingUrl = printResult?.tracking_url || `/order/${finalOrderId}${accessToken ? '#token=' + accessToken : ''}`
    createdOrderUrl.value = trackingUrl
    const isExternalPayment = printResult?.action === 'form_post' && printResult?.checkout_url

    const serverMatCost = printResult?.pricing?.material_cost ?? materialCost.value
    const serverShipCost = printResult?.pricing?.shipping_cost ?? shippingFee.value
    const serverDiscount = printResult?.pricing?.discount ?? discountAmount.value
    const serverTotal = printResult?.pricing?.total_price ?? finalTotal.value

    const materialLabel = displayMaterialLabel.value || '—'
    const layerHeightVal =
      pricingData.value?.layer_height ?? selectedPrinterMeta.value?.layerHeight ?? slicerConfig.layerHeight
    const infillVal =
      pricingData.value?.infill_density || selectedPrinterMeta.value?.infillDensity || slicerConfig.infillDensity
    const layerHeightLabel = layerHeightVal ? t('checkout.layerHeightValue', { val: layerHeightVal }) : '—'
    const infillLabel = infillVal ? t('checkout.infillValue', { val: infillVal }) : '—'
    const bv = pricingData.value?.build_volume || selectedPrinterMeta.value?.buildVolume || slicerConfig.buildVolume
    const buildVolumeLabel = bv && bv.x && bv.y && bv.z ? ` (${bv.x}×${bv.y}×${bv.z}mm)` : ''
    const printerModelLabel = `${t('checkout.defaultPrinterModel')}${buildVolumeLabel}`

    const resolvedSlot =
      pricingData.value?.ams_slot !== undefined && pricingData.value?.ams_slot !== null
        ? pricingData.value.ams_slot
        : pricingData.value?.filament_slot !== undefined && pricingData.value?.filament_slot !== null
          ? pricingData.value.filament_slot
          : null
    const resolvedColor = printResult?.filament_color || displayFilamentColor.value || ''
    const nowIso = new Date().toISOString()

    const orderData = {
      orderId: finalOrderId,
      id: finalOrderId,
      access_token: accessToken,
      tracking_url: trackingUrl,
      gcode_filename: gcodeFile,
      printer_id: printResult?.printer_id || pricingData.value?.printer_id || null,
      profile_id: pricingData.value?.profile_id || null,
      payment_provider: isExternalPayment ? 'ecpay' : 'direct',
      layer_height: layerHeightVal || null,
      infill_density: infillVal || null,
      ...(resolvedSlot !== null ? { filament_slot: resolvedSlot, ams_slot: resolvedSlot } : {}),
      ...(resolvedColor ? { filament_color: resolvedColor } : {}),
      ...(materialLabel && materialLabel !== '—' ? { filament_display_name: materialLabel } : {}),
      ...(bv ? { build_volume: bv } : {}),
      created_at: nowIso,
      createdAt: new Date(nowIso).toLocaleDateString(locale.value === 'en' ? 'en-US' : 'zh-TW', {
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
        method: t('checkout.defaultShippingMethod'),
        shippingMethod: 'cvs',
        combineNotes: formData.combineNotes || null,
        storeId: formData.storeId,
        storeName: formData.storeName,
        storeAddress: formData.storeAddress || t('checkout.defaultStoreAddress'),
        estimatedDelivery: t('checkout.defaultDeliveryEta'),
      },
      item: {
        filename,
        material: materialLabel,
        layerHeight: layerHeightLabel,
        infill: infillLabel,
        printerModel: printerModelLabel,
        dimensions: t('checkout.defaultDimensions'),
        weight,
        estimatedTime: time,
      },
      pricing: {
        materialCost: serverMatCost,
        shippingCost: serverShipCost,
        discount: serverDiscount,
        coupon_code: printResult?.pricing?.coupon_code ?? (appliedCoupon.value ? appliedCoupon.value.code : null),
        total: serverTotal,
        paymentMethod: isExternalPayment ? t('checkout.ecpayMethodCredit') : t('order.paymentMethodDirect'),
        paymentStatus: isExternalPayment ? t('order.paymentStatusPending') : t('order.paymentStatusQueued'),
        model_weight_g: pricingData.value?.model_weight_g,
        weight_g: printResult?.pricing?.weight_g ?? pricingData.value?.model_weight_g,
        print_time_sec: printTimeSec,
        estimated_print_time_human: time,
        material_cost: serverMatCost,
        shipping_cost: serverShipCost,
        total_price: serverTotal,
      },
      model_weight_g: pricingData.value?.model_weight_g,
      print_time_sec: printTimeSec,
      estimated_print_time_human: time,
      material_cost: serverMatCost,
      shipping_cost: serverShipCost,
      total_price: serverTotal,
      store: {
        storeId: formData.storeId,
        storeName: formData.storeName,
        storeAddress: formData.storeAddress,
      },
      formData,
    }

    // 儲存訂單至 sessionStorage（同時以 orderId 與 accessToken 索引）
    sessionStorage.removeItem('cloudprint_checkout_draft')
    saveCouponDraft(null)
    sessionStorage.setItem('cloudprint_order', JSON.stringify(orderData))
    sessionStorage.setItem(`order_${finalOrderId}`, JSON.stringify(orderData))
    if (accessToken) {
      sessionStorage.setItem(`order_${accessToken}`, JSON.stringify(orderData))
      rememberOrderToken(finalOrderId, accessToken)
    }
    sessionStorage.setItem('latest_order_id', finalOrderId)

    // 3. 若後端回傳需透過 Form POST 跳轉外部金流收銀台（例如綠界 AioCheckOut）
    // 採同頁跳轉 (_self) 避免瀏覽器阻擋彈跳視窗，付款後由 ClientBackURL 導回追蹤頁
    if (isExternalPayment && printResult.form_fields) {
      submitGatewayPostForm(printResult.checkout_url, printResult.form_fields, '_self')
      return
    }

    // 4. 免跳轉模式：直接導向訂單追蹤頁面
    await router.push(trackingUrl)
  } catch (err) {
    console.error('處理訂單資料或跳轉時發生錯誤:', err)
    submitError.value = t('checkout.redirectError')
    isSubmitting.value = false
  }
}

onMounted(() => {
  loadSiteConfig()
  const stored = loadStoredPricing()
  if (!stored) {
    router.replace('/')
    return
  }
  pricingData.value = stored

  // 若 URL 帶有 promo 參數則自動套用；否則還原選門市跳轉前暫存的優惠碼並向後端確認最新狀態
  if (route.query.promo) {
    applyPromoCode(route.query.promo)
  } else {
    const savedCoupon = loadCouponDraft()
    if (savedCoupon) {
      appliedCoupon.value = savedCoupon
      promoCodeInput.value = savedCoupon.code
      applyPromoCode(savedCoupon.code)
    }
  }
})
</script>

<template>
  <div class="min-h-screen bg-cream">
    <!-- 載入中過渡 -->
    <div v-if="!pricingData" class="max-w-5xl mx-auto px-4 sm:px-6 py-16 sm:py-20 text-center font-body text-warm-gray animate-fade-in">
      <div class="w-8 h-8 mx-auto mb-4 border-2 border-clay border-t-terracotta rounded-full animate-spin"></div>
      <p class="text-xs tracking-[0.2em] uppercase font-light">{{ t('checkout.loadingSummary') }}</p>
    </div>

    <!-- 結帳主要內容 -->
    <div v-else class="max-w-5xl mx-auto px-4 sm:px-6 py-8 sm:py-12 animate-fade-in font-body">
      <!-- 頂部返回連結 -->
      <div class="mb-6 sm:mb-8 flex flex-wrap items-center justify-between gap-2">
        <router-link
          to="/"
          class="inline-flex items-center gap-2 text-sm text-warm-gray hover:text-charcoal transition-colors duration-300 group"
        >
          <span class="transition-transform duration-300 group-hover:-translate-x-1 font-body">←</span>
          <span class="tracking-wide">{{ t('checkout.backToEdit') }}</span>
        </router-link>

        <span class="text-xs text-warm-gray font-light">
          {{ t('checkout.topTag') }}
        </span>
      </div>

      <!-- 測試金流提示橫幅（避免誤將測試環境當作正式收款） -->
      <div
        v-if="commerceConfig.paymentProvider === 'ecpay' && commerceConfig.ecpayTestMode"
        class="mb-6 p-3.5 rounded-lg bg-amber-500/10 border border-amber-600/30 text-xs text-amber-900 flex items-center gap-2.5"
      >
        <span class="w-2 h-2 rounded-full bg-amber-600 shrink-0"></span>
        <span>{{ t('checkout.ecpayTestPrefix') }}<strong>{{ t('checkout.ecpayTestBadge') }}</strong>{{ t('checkout.ecpayTestSuffix') }}</span>
      </div>

      <!-- 優惠碼套用提示橫幅 -->
      <div
        v-if="appliedCoupon"
        class="mb-6 p-4 rounded-lg bg-sage/15 border border-sage/40 flex flex-wrap items-center justify-between gap-3 animate-fade-in text-xs text-charcoal"
      >
        <div class="flex items-center gap-2.5 min-w-0">
          <span class="w-2 h-2 rounded-full bg-sage shrink-0"></span>
          <span class="font-medium break-words">{{ promoMessage }}</span>
        </div>
        <button
          type="button"
          @click="cancelPromoCode"
          class="text-stone hover:text-charcoal underline underline-offset-2 cursor-pointer text-[11px] shrink-0"
        >
          {{ t('checkout.removePromo') }}
        </button>
      </div>

      <!-- 標題區域與日系工藝微裝飾 -->
      <div class="mb-10 pb-6 border-b border-clay/60 flex items-end justify-between gap-4">
        <div>
          <p class="text-xs tracking-[0.2em] uppercase text-warm-gray mb-1.5 font-light">
            {{ t('checkout.stepEyebrow') }}
          </p>
          <h1 class="font-heading text-3xl sm:text-4xl text-charcoal font-medium">
            {{ t('checkout.title') }}
          </h1>
        </div>

        <div class="hidden sm:flex items-center gap-3 text-stone/80">
          <span class="w-8 h-px bg-clay"></span>
          <span class="text-[11px] tracking-[0.25em] uppercase text-warm-gray/70 font-light">
            {{ t('checkout.brandBadge') }}
          </span>
          <div class="w-1.5 h-1.5 rounded-full bg-terracotta/70"></div>
        </div>
      </div>

      <!-- 兩欄式佈局 (左 2 欄 訂單摘要，右 3 欄 收件與模式) -->
      <div class="grid grid-cols-1 lg:grid-cols-5 gap-8 lg:gap-10 items-start">
        <!-- ── 左欄 (col-span-2)：訂單摘要 ──────────────────────── -->
        <div class="lg:col-span-2 min-w-0">
          <div class="bg-linen border border-clay rounded-lg p-5 sm:p-8 lg:sticky lg:top-8 shadow-sm min-w-0">
            <!-- 區塊標題 -->
            <div class="flex items-baseline justify-between mb-6 pb-3 border-b border-clay/60">
              <h2 class="font-heading text-2xl text-charcoal font-medium">
                {{ t('checkout.summaryTitle') }}
              </h2>
              <span class="text-[10px] tracking-[0.2em] uppercase text-warm-gray font-light">
                {{ t('checkout.summaryEyebrow') }}
              </span>
            </div>

            <!-- 模型克重、線材與印製時間資訊 -->
            <div class="bg-cream/70 border border-clay/60 rounded p-4 mb-6 space-y-2.5">
              <div v-if="displayMaterialLabel" class="flex items-center justify-between text-xs text-warm-gray">
                <span class="flex items-center gap-2 font-light">
                  <span
                    class="w-3 h-3 rounded-full border border-charcoal/20 shrink-0"
                    :style="{ backgroundColor: displayFilamentColor || '#D9D2C7' }"
                  ></span>
                  {{ t('checkout.filamentLabel') }}
                </span>
                <span class="font-medium text-charcoal text-right">
                  {{ displayMaterialLabel }}
                </span>
              </div>

              <div class="flex items-center justify-between text-xs text-warm-gray">
                <span class="flex items-center gap-2 font-light">
                  <svg class="w-3.5 h-3.5 text-stone shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
                    <path stroke-linecap="round" stroke-linejoin="round" d="M12 3v17.25m0 0c-1.472 0-2.882.265-4.185.75M12 20.25c1.472 0 2.882.265 4.185.75M18.75 4.97A48.416 48.416 0 0 0 12 4.5c-2.291 0-4.545.16-6.75.47m13.5 0c1.01.143 2.01.317 3 .52m-16.5-.52c-1.01.143-2.01.317-3 .52m16.5 0V8.25m-16.5 0V8.25" />
                  </svg>
                  {{ t('checkout.estWeightLabel') }}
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
                  {{ t('checkout.estTimeLabel') }}
                </span>
                <span class="font-medium text-charcoal">
                  {{ formatDuration(pricingData.estimated_print_time_sec ?? pricingData.print_time_sec, pricingData.estimated_print_time_human) || '—' }}
                </span>
              </div>
            </div>

            <!-- 分隔線 -->
            <div class="border-t border-clay my-6"></div>

            <!-- 費用明細 -->
            <div class="space-y-3 text-sm font-body">
              <div class="flex items-center justify-between text-warm-gray font-light">
                <span class="tracking-wide">{{ t('checkout.materialCostLabel') }}</span>
                <span class="text-charcoal font-normal">
                  NT$ {{ formatCurrency(materialCost) }}
                </span>
              </div>

              <div class="flex items-center justify-between text-warm-gray font-light">
                <span class="tracking-wide">
                  {{ t('checkout.shippingFeeLabel') }}
                  <span v-if="combineShippingApplied" class="text-[11px] text-sage ml-1">{{ t('checkout.combineShippingTag') }}</span>
                  <span v-else-if="freeShippingApplied" class="text-[11px] text-sage ml-1">{{ t('checkout.freeShippingTag') }}</span>
                </span>
                <span :class="combineShippingApplied ? 'text-sage font-medium' : 'text-charcoal font-normal'">
                  NT$ {{ formatCurrency(shippingFee) }}
                </span>
              </div>

              <!-- 優惠折扣行 -->
              <div v-if="discountAmount > 0" class="flex items-center justify-between text-sage font-light pt-1">
                <span class="tracking-wide flex items-center gap-1">
                  <span>{{ t('checkout.promoDiscountLabel') }}{{ appliedCoupon?.code ? ` (${appliedCoupon.code})` : '' }}</span>
                </span>
                <span class="font-medium">
                  - NT$ {{ formatCurrency(discountAmount) }}
                </span>
              </div>
            </div>

            <!-- 優惠碼輸入區塊 -->
            <div class="mt-6 pt-5 border-t border-clay/60">
              <label class="block text-[11px] tracking-[0.15em] uppercase text-warm-gray mb-2">
                {{ t('checkout.promoCodeLabel') }}
              </label>
              <div class="flex flex-col sm:flex-row gap-2">
                <input
                  v-model="promoCodeInput"
                  type="text"
                  :placeholder="t('checkout.promoPlaceholder')"
                  @keydown.enter.prevent="applyPromoCode()"
                  class="min-w-0 flex-1 border border-clay rounded px-3 py-2 bg-cream text-charcoal text-xs font-mono uppercase focus:outline-none focus:border-terracotta"
                />
                <button
                  type="button"
                  :disabled="promoChecking"
                  @click="applyPromoCode()"
                  class="px-3.5 py-2 rounded bg-stone/20 hover:bg-stone/30 disabled:opacity-50 text-charcoal text-xs font-medium cursor-pointer transition-colors shrink-0"
                >
                  {{ promoChecking ? t('checkout.promoChecking') : t('checkout.promoApply') }}
                </button>
              </div>
              <p v-if="promoError" class="mt-1 text-[11px] text-rose">
                {{ promoError }}
              </p>
            </div>

            <!-- 分隔線 -->
            <div class="border-t border-clay my-6"></div>

            <!-- 總計 -->
            <div class="flex flex-wrap items-baseline justify-between gap-2 pt-1">
              <div>
                <span class="block text-xs tracking-[0.15em] uppercase text-warm-gray">
                  {{ t('checkout.totalDueLabel') }}
                </span>
                <span class="text-[11px] text-light-gray font-light">
                  {{ t('checkout.totalNote') }}
                </span>
              </div>
              <div class="text-right">
                <span
                  class="font-heading text-3xl sm:text-4xl font-medium tracking-tight text-terracotta"
                >
                  NT$ {{ formatCurrency(finalTotal) }}
                </span>
                <span
                  v-if="minGatewayFloorApplied"
                  class="block text-[11px] text-warm-gray mt-1"
                >
                  {{ t('checkout.ecpayMinFloorNote') }}
                </span>
                <span
                  v-else-if="finalTotal === 0 && discountAmount > 0"
                  class="block text-[11px] text-sage mt-1"
                >
                  {{ t('checkout.fullDiscountNote') }}
                </span>
              </div>
            </div>

            <div class="mt-8 pt-5 border-t border-clay/60 text-[11px] text-warm-gray leading-relaxed font-light">
              <p>{{ t('checkout.craftPromise') }}</p>
            </div>
          </div>
        </div>

        <!-- ── 右欄 (col-span-3)：收件資訊 + 雙軌下單表單 ──────────── -->
        <div class="lg:col-span-3 min-w-0">
          <div class="bg-linen border border-clay rounded-lg p-5 sm:p-8 shadow-sm min-w-0">
            <!-- 區塊標題 -->
            <div class="flex flex-wrap items-baseline justify-between gap-2 mb-6 sm:mb-8 pb-3 border-b border-clay/60">
              <div>
                <h2 class="font-heading text-2xl text-charcoal font-medium">
                  {{ t('checkout.shippingSectionTitle') }}
                </h2>
                <p class="text-xs text-warm-gray font-light mt-1">
                  {{ t('checkout.shippingSectionDesc') }}
                </p>
              </div>
              <span class="text-[10px] tracking-[0.2em] uppercase text-warm-gray font-light">
                {{ t('checkout.shippingEyebrow') }}
              </span>
            </div>

            <!-- 處理中 Loading 遮罩提示 -->
            <div
              v-if="isSubmitting"
              class="mb-6 p-4 rounded bg-terracotta/10 border border-terracotta/30 flex items-center gap-3 animate-pulse"
            >
              <div class="w-4 h-4 border-2 border-terracotta border-t-transparent rounded-full animate-spin"></div>
              <p class="text-xs text-charcoal font-medium">
                {{ commerceConfig.paymentProvider === 'ecpay' && finalTotal > 0
                  ? t('checkout.submittingEcpay')
                  : t('checkout.submittingDirect') }}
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
                  <p class="font-medium text-rose mb-0.5">
                    {{ createdOrderUrl ? t('checkout.errorRedirectTitle') : t('checkout.errorCreateTitle') }}
                  </p>
                  <p>{{ submitError }}</p>
                </div>
              </div>

              <!-- 操作按鈕組 -->
              <div class="flex flex-wrap items-center gap-2.5 pt-2 border-t border-rose/20 text-xs">
                <router-link
                  v-if="createdOrderUrl"
                  :to="createdOrderUrl"
                  class="px-3 py-1.5 rounded bg-terracotta text-cream hover:bg-copper transition-colors cursor-pointer"
                >
                  {{ t('checkout.goToOrderBtn') }}
                </router-link>
                <button
                  v-else
                  type="button"
                  @click="handleFormSubmit(lastFormData)"
                  class="px-3 py-1.5 rounded bg-terracotta text-cream hover:bg-copper transition-colors cursor-pointer"
                >
                  {{ t('checkout.retryOrderBtn') }}
                </button>
              </div>
            </div>

            <!-- CheckoutForm 表單 -->
            <CheckoutForm
              :selected-store="selectedStore"
              :submitting="isSubmitting"
              :final-total="finalTotal"
              @submit="handleFormSubmit"
              @combine-changed="handleCombineChanged"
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
