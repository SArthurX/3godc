<script setup>
import { ref, reactive, computed, onMounted, onUnmounted, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import OrderTimeline from '../components/OrderTimeline.vue'
import PrinterStatus from '../components/PrinterStatus.vue'
import LiveStream from '../components/LiveStream.vue'
import OrderModelThumb from '../components/OrderModelThumb.vue'
import OrderGcodeModal from '../components/OrderGcodeModal.vue'
import StoreSelector from '../components/StoreSelector.vue'
import { usePrinterTelemetry } from '../composables/usePrinterTelemetry.js'
import { availablePrinters, loadSiteConfig, slicerConfig } from '../composables/useSiteConfig.js'
import { rememberOrderToken, submitGatewayPostForm } from '../utils/paymentForm.js'
import { extractJobIdFromOrder } from '../utils/gcodeThumbnail.js'
import { useI18n } from '../composables/useI18n.js'

const { t, locale, isEnglish, formatDuration, formatApiError } = useI18n()

const route = useRoute()
const router = useRouter()

// ── 訂單與 UI 狀態 ────────────────────────────────────
const searchQuery = ref('')
const searchPhone = ref('')
const searchError = ref('')
const hasOrderData = ref(false)
const orderData = ref(null)
const orderQueuePos = ref(0)
const copied = ref(false)
const copiedPayCode = ref(false)
const copiedTrackingNo = ref(false)
const refreshingStatus = ref(false)
const repaying = ref(false)
const repayError = ref('')
const verifiedPhone = ref('')
const gcodeModalOpen = ref(false)
let copyTimeout = null
let orderStreamController = null
let pendingPollTimer = null

const activeOrderId = computed(() => orderData.value?.id || orderData.value?.orderId || route.params.id || '')

// ── 收件資訊更正表單 ──────────────────────────────────
const shippingEditOpen = ref(false)
const shippingSaving = ref(false)
const shippingEditError = ref('')
const shippingEditSuccess = ref('')
const shippingForm = reactive({
  customer_name: '',
  customer_phone: '',
  shipping_store_name: '',
  shipping_store_id: '',
  shipping_store_address: '',
  combine_notes: '',
})

const canEditShipping = computed(() => {
  return (
    hasOrderData.value &&
    orderStatus.value !== 'shipped' &&
    orderStatus.value !== 'cancelled' &&
    Boolean(orderToken.value || verifiedPhone.value)
  )
})

const shippingSelectorValue = computed(() => {
  if (!shippingForm.shipping_store_id) return null
  return {
    storeId: shippingForm.shipping_store_id,
    storeName: shippingForm.shipping_store_name,
    storeAddress: shippingForm.shipping_store_address,
  }
})

function populateShippingFormFromOrder() {
  const o = orderData.value || {}
  const s = o.shipping || {}
  const rawStoreId = String(s.storeId || s.store_id || o.store?.storeId || '').trim()
  let rawStoreName = String(o.store?.storeName || s.storeName || s.store_name || '').trim()
  if (rawStoreId && rawStoreName.endsWith(`(店號 ${rawStoreId})`)) {
    rawStoreName = rawStoreName.replace(`(店號 ${rawStoreId})`, '').trim()
  }
  const rawPhone = String(o.customer?.phone || o.customer_phone || '').trim()
  shippingForm.customer_name = String(o.customer?.name || o.customer_name || '').trim()
  shippingForm.customer_phone = rawPhone.includes('*') && verifiedPhone.value ? verifiedPhone.value : rawPhone
  shippingForm.shipping_store_name = rawStoreName
  shippingForm.shipping_store_id = rawStoreId
  shippingForm.shipping_store_address = String(
    s.storeAddress || s.store_address || o.store?.storeAddress || ''
  ).trim()
  shippingForm.combine_notes = String(
    s.combineNotes || s.combine_notes || o.combine_notes || ''
  ).trim()
}

function toggleShippingEdit() {
  shippingEditError.value = ''
  shippingEditSuccess.value = ''
  if (!shippingEditOpen.value) {
    populateShippingFormFromOrder()
    shippingEditOpen.value = true
  } else {
    shippingEditOpen.value = false
  }
}

function onShippingStoreSelected(store) {
  if (!store) return
  shippingForm.shipping_store_id = String(store.storeId || '').trim()
  shippingForm.shipping_store_name = String(store.storeName || '').trim()
  shippingForm.shipping_store_address = String(store.storeAddress || store.address || '').trim()
}

async function submitShippingUpdate() {
  shippingEditError.value = ''
  shippingEditSuccess.value = ''
  const oid = activeOrderId.value
  if (!oid || oid === 'search') return

  const trimmedName = shippingForm.customer_name.trim()
  const trimmedPhone = shippingForm.customer_phone.trim()
  const isMaskedPhone = trimmedPhone.includes('*')

  if (!trimmedName) {
    shippingEditError.value = t('order.shippingErrName')
    return
  }
  if (!trimmedPhone) {
    shippingEditError.value = t('order.shippingErrPhone')
    return
  }
  if (!shippingForm.shipping_store_id.trim() || !shippingForm.shipping_store_name.trim()) {
    shippingEditError.value = t('order.shippingErrStore')
    return
  }

  shippingSaving.value = true
  try {
    const resp = await fetch(`/api/v1/orders/${encodeURIComponent(oid)}/shipping`, {
      method: 'PUT',
      headers: {
        'Content-Type': 'application/json',
        'X-CloudPrint-Client': '1',
        ...(orderToken.value ? { 'X-Order-Token': orderToken.value } : {}),
      },
      body: JSON.stringify({
        token: orderToken.value || undefined,
        phone: verifiedPhone.value || undefined,
        customer_name: trimmedName,
        customer_phone: isMaskedPhone ? undefined : trimmedPhone,
        shipping_store_name: shippingForm.shipping_store_name.trim(),
        shipping_store_id: shippingForm.shipping_store_id.trim(),
        shipping_store_address: shippingForm.shipping_store_address.trim(),
        combine_notes: shippingForm.combine_notes.trim(),
      }),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      const detailText = Array.isArray(data.detail)
        ? data.detail[0]?.msg || ''
        : data.detail
      shippingEditError.value = data.code
        ? formatApiError(data.code, detailText)
        : (detailText || t('order.shippingErrUpdate'))
      return
    }

    if (data?.order && typeof data.order === 'object') {
      const existingItem = orderData.value?.item
      orderData.value = existingItem && !data.order.item ? { ...data.order, item: existingItem } : data.order
    } else if (orderData.value) {
      const prev = orderData.value
      orderData.value = {
        ...prev,
        shipping_updated_at: new Date().toISOString(),
        customer: {
          ...(prev.customer || {}),
          name: trimmedName,
          ...(isMaskedPhone ? {} : { phone: trimmedPhone }),
        },
        shipping: {
          ...(prev.shipping || {}),
          storeName: shippingForm.shipping_store_name.trim(),
          storeId: shippingForm.shipping_store_id.trim(),
          storeAddress: shippingForm.shipping_store_address.trim(),
          combineNotes: shippingForm.combine_notes.trim() || null,
        },
      }
    }

    sessionStorage.setItem(`order_${oid}`, JSON.stringify(orderData.value))
    shippingEditOpen.value = false
    shippingEditSuccess.value = t('order.shippingUpdated')
  } catch (_) {
    shippingEditError.value = t('errors.NETWORK_ERROR')
  } finally {
    shippingSaving.value = false
  }
}

// ── 完工回饋 ──────────────────────────────────────────
const FEEDBACK_TAGS = [
  { value: '列印精緻', labelKey: 'order.feedbackTagQuality' },
  { value: '包裝用心', labelKey: 'order.feedbackTagPackaging' },
  { value: '尺寸準確', labelKey: 'order.feedbackTagAccuracy' },
  { value: '支撐好拆', labelKey: 'order.feedbackTagSupports' },
  { value: '成品有瑕疵需協助', labelKey: 'order.feedbackTagDefect' },
]

function getFeedbackTagLabel(tagValue) {
  const matched = FEEDBACK_TAGS.find((item) => item.value === tagValue)
  return matched ? t(matched.labelKey) : tagValue
}
const feedbackTags = ref([])
const feedbackComment = ref('')
const feedbackEditing = ref(false)
const feedbackSubmitting = ref(false)
const feedbackError = ref('')
const feedbackSuccess = ref(false)

const existingFeedback = computed(() => {
  const fb = orderData.value?.feedback
  if (!fb || typeof fb !== 'object') return null
  const hasContent =
    Boolean(fb.submitted_at) ||
    Boolean(fb.updated_at) ||
    Boolean(String(fb.comment || '').trim()) ||
    (Array.isArray(fb.tags) && fb.tags.length > 0)
  return hasContent ? fb : null
})

function syncFeedbackFromOrder(fb) {
  if (!fb || typeof fb !== 'object') return
  feedbackTags.value = Array.isArray(fb.tags) ? [...fb.tags] : []
  feedbackComment.value = String(fb.comment || '')
}

watch(
  () => orderData.value?.feedback,
  (fb) => {
    if (fb && !feedbackEditing.value) {
      syncFeedbackFromOrder(fb)
    }
  },
  { immediate: true, deep: true }
)

function toggleFeedbackTag(tag) {
  const idx = feedbackTags.value.indexOf(tag)
  if (idx >= 0) {
    feedbackTags.value.splice(idx, 1)
  } else {
    feedbackTags.value.push(tag)
  }
}

function startEditFeedback() {
  feedbackError.value = ''
  feedbackSuccess.value = false
  if (existingFeedback.value) {
    syncFeedbackFromOrder(existingFeedback.value)
  }
  feedbackEditing.value = true
}

function cancelEditFeedback() {
  feedbackError.value = ''
  if (existingFeedback.value) {
    syncFeedbackFromOrder(existingFeedback.value)
  }
  feedbackEditing.value = false
}

async function submitFeedback() {
  feedbackError.value = ''
  feedbackSuccess.value = false
  const oid = activeOrderId.value
  if (!oid || oid === 'search') return

  const trimmedComment = feedbackComment.value.trim()
  if (!trimmedComment && feedbackTags.value.length === 0) {
    feedbackError.value = t('order.feedbackErrEmpty')
    return
  }

  feedbackSubmitting.value = true
  try {
    const resp = await fetch(`/api/v1/orders/${encodeURIComponent(oid)}/feedback`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CloudPrint-Client': '1',
        ...(orderToken.value ? { 'X-Order-Token': orderToken.value } : {}),
      },
      body: JSON.stringify({
        token: orderToken.value || undefined,
        phone: verifiedPhone.value || undefined,
        tags: feedbackTags.value,
        comment: trimmedComment,
      }),
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      feedbackError.value = data.code
        ? formatApiError(data.code, data.detail)
        : (data.detail || t('order.feedbackErrSubmit'))
      return
    }

    const savedFeedback = data?.feedback || {
      tags: [...feedbackTags.value],
      comment: trimmedComment,
      updated_at: new Date().toISOString(),
    }
    if (data?.order && typeof data.order === 'object') {
      const existingItem = orderData.value?.item
      orderData.value = existingItem && !data.order.item ? { ...data.order, item: existingItem } : data.order
    } else if (orderData.value) {
      orderData.value = { ...orderData.value, feedback: savedFeedback }
    }
    sessionStorage.setItem(`order_${oid}`, JSON.stringify(orderData.value))
    feedbackEditing.value = false
    feedbackSuccess.value = true
  } catch (_) {
    feedbackError.value = t('errors.NETWORK_ERROR')
  } finally {
    feedbackSubmitting.value = false
  }
}

// ── 真實遙測（SSE）──────────────────────────────────
const { telemetry, connected, start: startTelemetry, stop: stopTelemetry } = usePrinterTelemetry()

// 從遙測與訂單資料動態衍生 UI 需要的值
const orderStatus = computed(() => {
  // 若訂單處於待付款、付款失敗、排隊中、取消或完工階段，嚴格以訂單狀態為主
  if (
    ['pending_payment', 'payment_failed', 'failed', 'cancelled', 'queued', 'completed', 'shipped'].includes(
      orderData.value?.status
    )
  ) {
    return orderData.value.status
  }
  // 若連線上且機台已有明確狀態，以機台實體狀態為主
  if (connected.value && telemetry.value.state && telemetry.value.state !== 'unknown') {
    return telemetry.value.timeline_status || 'printing'
  }
  return orderData.value?.timeline_status || orderData.value?.status || 'queued'
})

const paymentError = computed(() => orderData.value?.payment_error || '')
const paymentInfo = computed(() => {
  const info = orderData.value?.payment_info
  if (!info || (!info.v_account && !info.payment_no)) return null
  return info
})

async function copyPaymentCode(text) {
  if (!text) return
  try {
    await navigator.clipboard.writeText(String(text))
    copiedPayCode.value = true
    setTimeout(() => {
      copiedPayCode.value = false
    }, 2000)
  } catch (_) {}
}
const isPreConfirmed = computed(() =>
  ['pending_payment', 'payment_failed', 'cancelled'].includes(orderStatus.value)
)
const isAwaitingPayment = computed(() => orderStatus.value === 'pending_payment')

const orderProgress = computed(() => {
  if (orderStatus.value === 'queued') return 0
  if (orderStatus.value === 'completed' || orderStatus.value === 'shipped') return 100
  if (connected.value && telemetry.value.state === 'printing') {
    return telemetry.value.progress || 0
  }
  return orderData.value?.progress ?? 0
})

const nozzleTemp = computed(() => telemetry.value.nozzle_temp || orderData.value?.nozzle_temp || orderData.value?.nozzleTemp || 0)
const nozzleTarget = computed(() => telemetry.value.nozzle_target || orderData.value?.nozzle_target || orderData.value?.nozzleTarget || 205)
const bedTemp = computed(() => telemetry.value.bed_temp || orderData.value?.bed_temp || orderData.value?.bedTemp || 0)
const bedTarget = computed(() => telemetry.value.bed_target || orderData.value?.bed_target || orderData.value?.bedTarget || 60)
const streamUrl = computed(() => telemetry.value.stream_url || '')

// ── 訂單顯示欄位正規化（相容後端 snake_case 與結帳暫存 camelCase，不誤顯示範假資料） ──
const displayFilename = computed(() => orderData.value?.item?.filename || orderData.value?.filename || '—')
const orderJobId = computed(() => extractJobIdFromOrder(orderData.value))

const orderMatchedPrinter = computed(() => {
  const o = orderData.value
  if (!o) return null
  const pid = String(o.printer_id || '').trim()
  if (pid) {
    const byId = availablePrinters.find((p) => p.id === pid)
    if (byId) return byId
  }
  const profId = String(o.profile_id || '').trim()
  if (profId) {
    const byProf = availablePrinters.find((p) => p.profileId === profId)
    if (byProf) return byProf
  }
  return null
})

const orderMatchedSlot = computed(() => {
  const o = orderData.value
  if (!o) return null
  const rawSlot = o.ams_slot ?? o.filament_slot
  if (rawSlot === null || rawSlot === undefined || rawSlot === '') return null
  const slotNum = Number(rawSlot)
  if (!Number.isInteger(slotNum)) return null
  const slots = orderMatchedPrinter.value?.filamentSlots
  return Array.isArray(slots) ? slots.find((s) => Number(s.slot) === slotNum) || null : null
})

const orderFilamentColor = computed(() =>
  String(
    orderData.value?.filament_color ||
      orderData.value?.item?.filamentColor ||
      orderMatchedSlot.value?.filamentColor ||
      orderMatchedPrinter.value?.filamentColor ||
      slicerConfig.filamentColor ||
      ''
  ).trim()
)

const orderBuildVolume = computed(
  () =>
    orderData.value?.build_volume ||
    orderMatchedPrinter.value?.buildVolume ||
    slicerConfig.buildVolume ||
    null
)

const displayMaterial = computed(() => {
  const o = orderData.value
  if (o?.item?.material) return o.item.material
  if (o?.filament_display_name) return o.filament_display_name
  if (o?.filament_type) return o.filament_type
  if (orderMatchedSlot.value) {
    const s = orderMatchedSlot.value
    const label = s.displayName || s.filamentName || s.filamentType || ''
    if (label) return label
  }
  if (orderMatchedPrinter.value?.materialLabel) return orderMatchedPrinter.value.materialLabel
  return slicerConfig.filamentType && slicerConfig.filamentName
    ? `${slicerConfig.filamentType} · ${slicerConfig.filamentName}`
    : slicerConfig.filamentName || '—'
})

const displayCreatedAt = computed(() => {
  const raw = orderData.value?.created_at
  if (raw) {
    const dt = new Date(raw)
    if (!Number.isNaN(dt.getTime())) {
      return dt.toLocaleDateString(locale.value === 'en' ? 'en-US' : 'zh-TW', {
        year: 'numeric',
        month: 'long',
        day: 'numeric',
        hour: '2-digit',
        minute: '2-digit',
      })
    }
    return String(raw)
  }
  if (orderData.value?.createdAt) return orderData.value.createdAt
  return '—'
})

const displayCustomerName = computed(() => orderData.value?.customer?.name || orderData.value?.customer_name || '—')
const displayCustomerPhone = computed(() => orderData.value?.customer?.phone || orderData.value?.customer_phone || '—')
const displayCustomerEmail = computed(() => orderData.value?.customer?.email || orderData.value?.customer_email || '—')

const displayStoreName = computed(() => {
  const s = orderData.value?.shipping || {}
  const storeId = String(s.storeId || s.store_id || orderData.value?.store?.storeId || '').trim()
  let name = String(s.storeName || s.store_name || orderData.value?.store?.storeName || '').trim()
  if (!name && !storeId) return '—'
  if (storeId && name.endsWith(`(店號 ${storeId})`)) {
    name = name.replace(`(店號 ${storeId})`, '').trim()
  }
  if (name && storeId && !name.includes(storeId)) return t('order.storeWithId', { name, id: storeId })
  return name || t('order.storeIdOnly', { id: storeId })
})

const displayStoreAddress = computed(() => {
  const s = orderData.value?.shipping || {}
  return s.storeAddress || s.store_address || ''
})
const displayCombineNotes = computed(() =>
  String(
    orderData.value?.shipping?.combineNotes ||
      orderData.value?.shipping?.combine_notes ||
      orderData.value?.combine_notes ||
      ''
  ).trim()
)
const displayTrackingNumber = computed(() => String(orderData.value?.tracking_number || '').trim())

const timelapseDownloadMeta = computed(() => {
  const rawUrl = String(orderData.value?.timelapse_url || '').trim()
  if (!rawUrl) return { href: '', sameOrigin: false, filename: 'timelapse.mp4' }
  try {
    const parsed = new URL(rawUrl, typeof window !== 'undefined' ? window.location.origin : 'https://localhost')
    const baseName = parsed.pathname.split('/').pop() || ''
    if (/^[A-Za-z0-9_-]+_[0-9a-f]{24}\.mp4$/.test(baseName)) {
      const orderPrefix = baseName.replace(/_[0-9a-f]{24}\.mp4$/, '')
      return {
        href: `/api/v1/timelapses/${encodeURIComponent(baseName)}?download=1`,
        sameOrigin: true,
        filename: orderPrefix ? `${orderPrefix}_timelapse.mp4` : baseName,
      }
    }
  } catch (_) {}
  return { href: rawUrl, sameOrigin: false, filename: 'timelapse.mp4' }
})

async function copyTrackingNumber() {
  if (!displayTrackingNumber.value) return
  try {
    await navigator.clipboard.writeText(displayTrackingNumber.value)
    copiedTrackingNo.value = true
    setTimeout(() => {
      copiedTrackingNo.value = false
    }, 2000)
  } catch (_) {}
}

const displayWeight = computed(() => {
  if (orderData.value?.item?.weight) return orderData.value.item.weight
  const raw = orderData.value?.pricing?.weight_g ?? orderData.value?.pricing?.model_weight_g ?? orderData.value?.model_weight_g
  if (raw == null || raw === '') return '—'
  const num = Number(raw)
  return Number.isFinite(num) ? `${num.toFixed(1).replace(/\.0$/, '')} g` : `${raw} g`
})

const displayEstimatedTime = computed(() => {
  const sec = orderData.value?.pricing?.print_time_sec ?? orderData.value?.print_time_sec
  const fallbackHuman =
    orderData.value?.item?.estimatedTime ||
    orderData.value?.pricing?.estimated_print_time_human ||
    orderData.value?.estimated_print_time_human ||
    ''
  return formatDuration(sec, fallbackHuman) || (fallbackHuman && !isEnglish.value ? fallbackHuman : '—')
})

const displayLayerHeight = computed(() => {
  if (orderData.value?.item?.layerHeight && !isEnglish.value) return orderData.value.item.layerHeight
  const val = orderData.value?.layer_height ?? orderMatchedPrinter.value?.layerHeight ?? slicerConfig.layerHeight
  return val ? t('order.layerHeightValue', { val }) : '—'
})

const displayInfill = computed(() => {
  if (orderData.value?.item?.infill && !isEnglish.value) return orderData.value.item.infill
  const val = orderData.value?.infill_density || orderMatchedPrinter.value?.infillDensity || slicerConfig.infillDensity
  return val ? t('order.infillValue', { val }) : '—'
})

const displayMaterialCost = computed(() => {
  const val = orderData.value?.pricing?.materialCost ?? orderData.value?.pricing?.material_cost ?? orderData.value?.material_cost
  return val != null ? val : null
})

const displayShippingCost = computed(() => {
  const val = orderData.value?.pricing?.shippingCost ?? orderData.value?.pricing?.shipping_cost ?? orderData.value?.shipping_cost
  return val != null ? val : null
})

const displayDiscount = computed(() => {
  const val = Number(orderData.value?.pricing?.discount ?? 0)
  return Number.isFinite(val) && val > 0 ? val : 0
})

const displayCouponCode = computed(() => orderData.value?.pricing?.coupon_code || '')

const displayTotal = computed(() => {
  const val = orderData.value?.pricing?.total ?? orderData.value?.pricing?.total_price ?? orderData.value?.total_price
  return val != null ? val : null
})

const displayPaymentMethod = computed(() => {
  const provider = String(orderData.value?.payment_provider || '').toLowerCase()
  if (provider === 'ecpay') return t('order.paymentMethodEcpay')
  if (provider === 'direct') return t('order.paymentMethodDirect')
  if (orderData.value?.pricing?.paymentMethod && !isEnglish.value) return orderData.value.pricing.paymentMethod
  return t('order.paymentMethodDirect')
})

const displayPaymentStatus = computed(() => {
  const st = orderStatus.value
  if (st === 'pending_payment') return t('order.paymentStatusPending')
  if (st === 'payment_failed') return t('order.paymentStatusFailed')
  if (st === 'cancelled') return t('order.paymentStatusCancelled')
  const provider = String(orderData.value?.payment_provider || '').toLowerCase()
  return provider === 'ecpay' ? t('order.paymentStatusPaid') : t('order.paymentStatusQueued')
})
function extractFragmentToken() {
  const hash = (route.hash || (typeof window !== 'undefined' ? window.location.hash : '') || '').replace(/^#/, '')
  if (!hash) return ''
  const params = new URLSearchParams(hash)
  return params.get('token') || ''
}

const orderToken = computed(() => {
  const id = route.params.id
  return (
    orderData.value?.access_token ||
    extractFragmentToken() ||
    (id && typeof sessionStorage !== 'undefined' ? sessionStorage.getItem(`order_token_${id}`) : '') ||
    ''
  )
})

// Helper to construct realistic artisan mock order
function generateMockOrder(id) {
  const cleanId = id && id !== 'search' ? id : 'CP-20261017-0842'
  return {
    id: cleanId,
    created_at: '2026-10-17T10:24:00+08:00',
    createdAt: '2026年10月17日 10:24',
    status: 'printing',
    payment_provider: 'ecpay',
    layer_height: 0.2,
    infill_density: '20%',
    print_time_sec: 9900,
    progress: 45,
    queuePosition: 0,
    nozzleTemp: 205,
    nozzleTarget: 205,
    bedTemp: 60,
    bedTarget: 60,
    customer: {
      name: '米開朗基羅 (Michelangelo)',
      phone: '0912-***-456',
      email: 'michelangelo@atelier.tw',
    },
    shipping: {
      method: '7-ELEVEN 門市取貨 (店到店)',
      storeId: '981245',
      storeName: '7-ELEVEN 藝文門市',
      storeAddress: '台北市大安區青田街 12 巷 4 號',
      estimatedDelivery: '2026年10月19日 - 10月20日',
    },
    item: {
      filename: 'wabi_sabi_vase_v3.stl',
      material: '工藝啞光 PLA · 陶土白 (Terracotta White)',
      layerHeight: '0.2mm 精緻層高',
      infill: '20% 陀螺儀幾何填充 (Gyroid)',
      printerModel: 'Ender 3 V3 KE (220×220×240mm)',
      dimensions: '84 × 84 × 142 mm',
      weight: '68 g',
      estimatedTime: '2 小時 45 分鐘',
    },
    pricing: {
      materialCost: 180,
      shippingCost: 60,
      total: 240,
      print_time_sec: 9900,
      paymentMethod: '信用卡付款 (•••• 8821)',
      paymentStatus: '已付款完成',
    },
  }
}

async function fetchLatestOrderFromApi(currentId, token, showBusy = false) {
  if (!currentId || currentId === 'search' || (!token && !verifiedPhone.value)) {
    return { ok: false, status: 0 }
  }
  if (showBusy) refreshingStatus.value = true
  try {
    const resp = token
      ? await fetch(`/api/v1/orders/${encodeURIComponent(currentId)}`, {
          headers: {
            'X-Order-Token': token,
          },
        })
      : await fetch('/api/v1/orders/lookup', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CloudPrint-Client': '1',
          },
          body: JSON.stringify({
            order_id: currentId,
            phone: verifiedPhone.value,
          }),
        })
    if (resp.ok) {
      const data = await resp.json()
      const existingSameOrder =
        orderData.value && (orderData.value.id === currentId || orderData.value.orderId === currentId)
          ? orderData.value
          : null
      const merged = existingSameOrder?.item && !data.item ? { ...data, item: existingSameOrder.item } : data
      orderData.value = merged
      hasOrderData.value = true
      orderQueuePos.value = merged.queue_position || (merged.status === 'queued' ? 1 : 0)
      sessionStorage.setItem(`order_${currentId}`, JSON.stringify(merged))
      return { ok: true, status: resp.status }
    }
    const err = await resp.json().catch(() => ({}))
    return { ok: false, status: resp.status, detail: err.detail }
  } catch (e) {
    console.warn('從後端載入訂單失敗:', e)
    return { ok: false, status: 0 }
  } finally {
    if (showBusy) refreshingStatus.value = false
  }
}

async function refreshPendingOrder(showBusy = false) {
  const currentId = route.params.id
  const token = orderToken.value
  await fetchLatestOrderFromApi(currentId, token, showBusy)
}

async function retryPayment() {
  const currentId = orderData.value?.id || orderData.value?.orderId || route.params.id
  const token = orderToken.value
  repayError.value = ''

  if (!currentId || currentId === 'search') return
  if (!token) {
    repayError.value = t('order.repayErrNoToken')
    return
  }

  repaying.value = true
  try {
    const resp = await fetch(`/api/v1/commerce/orders/${encodeURIComponent(currentId)}/repay`, {
      method: 'POST',
      headers: {
        'X-Order-Token': token,
        'X-CloudPrint-Client': '1',
      },
    })
    const data = await resp.json().catch(() => ({}))
    if (!resp.ok) {
      repayError.value = data.code
        ? formatApiError(data.code, data.detail)
        : (data.detail || t('order.repayErrCreate'))
      if (resp.status === 409) {
        await refreshPendingOrder(false)
      }
      return
    }

    if (data.action === 'form_post' && data.checkout_url && data.form_fields) {
      rememberOrderToken(currentId, token)
      submitGatewayPostForm(data.checkout_url, data.form_fields, '_self')
      return
    }
    repayError.value = t('order.repayErrNoGateway')
  } catch (e) {
    console.warn('重新發起付款失敗:', e)
    repayError.value = t('errors.NETWORK_ERROR')
  } finally {
    repaying.value = false
  }
}

// 檢查訂單資料：優先 sessionStorage，若無則非同步請求後端 API
async function checkOrderSource() {
  const currentId = route.params.id
  const token = extractFragmentToken() || (currentId ? sessionStorage.getItem(`order_token_${currentId}`) : '') || ''
  if (currentId && currentId !== 'search') {
    if (token) {
      sessionStorage.setItem(`order_token_${currentId}`, token)
    }
    const savedPhone = sessionStorage.getItem(`order_phone_${currentId}`) || ''
    if (savedPhone && !verifiedPhone.value) {
      verifiedPhone.value = savedPhone
    }
  }

  // If route is explicitly 'search', force search form view
  if (currentId === 'search') {
    hasOrderData.value = false
    orderData.value = null
    searchQuery.value = ''
    searchPhone.value = ''
    searchError.value = ''
    return
  }

  // 1. 優先從 sessionStorage 讀取（嚴格比對訂單編號，避免跨訂單殘留覆寫）
  const candidates = [
    currentId ? sessionStorage.getItem(`order_${currentId}`) : null,
    token ? sessionStorage.getItem(`order_${token}`) : null,
    sessionStorage.getItem('cloudprint_order'),
  ].filter(Boolean)

  let matchedLocal = null
  for (const raw of candidates) {
    try {
      const parsed = JSON.parse(raw)
      const parsedId = parsed?.id || parsed?.orderId
      if (!currentId || parsedId === currentId) {
        matchedLocal = parsed
        break
      }
    } catch (e) {
      console.warn('Failed to parse order from sessionStorage', e)
    }
  }

  if (matchedLocal) {
    orderData.value = matchedLocal
    hasOrderData.value = true
    orderQueuePos.value = matchedLocal.queuePosition ?? matchedLocal.queue_position ?? 0
  } else {
    orderData.value = null
    hasOrderData.value = false
  }

  // 2. 向後端 API 同步最新訂單狀態（透過 X-Order-Token 標頭傳送）
  if (currentId && currentId !== 'search' && token) {
    const res = await fetchLatestOrderFromApi(currentId, token)
    if (res.ok) return
    if (res.status === 403 || res.status === 404) {
      orderData.value = null
      hasOrderData.value = false
      searchQuery.value = currentId
      searchError.value = isEnglish.value ? t('order.lookupErrAuth') : (res.detail || t('order.lookupErrAuth'))
      return
    }
  }

  if (hasOrderData.value) return

  // 3. 都沒有時，顯示搜尋表單
  hasOrderData.value = false
  orderData.value = null
  if (currentId && currentId !== 'search') {
    searchQuery.value = currentId
  }
}

// Search / Load Order handler
async function handleSearch(customId) {
  searchError.value = ''
  const targetId = (customId || searchQuery.value || '').trim()
  if (!targetId) return

  const token = extractFragmentToken() || sessionStorage.getItem(`order_token_${targetId}`) || ''
  const phone = searchPhone.value.trim()

  // 嘗試從後端 API 查詢（使用 POST body 避免電話與 token 出現在網址）
  try {
    const headers = {
      'Content-Type': 'application/json',
      'X-CloudPrint-Client': '1',
    }
    if (token) headers['X-Order-Token'] = token
    const resp = await fetch('/api/v1/orders/lookup', {
      method: 'POST',
      headers,
      body: JSON.stringify({
        order_id: targetId,
        phone: phone || null,
        token: token || null,
      }),
    })
    if (resp.ok) {
      const data = await resp.json()
      const resolvedId = data.id || data.orderId || targetId
      if (phone) {
        verifiedPhone.value = phone
        sessionStorage.setItem(`order_phone_${resolvedId}`, phone)
      }
      orderData.value = data
      hasOrderData.value = true
      orderQueuePos.value = data.queue_position || (data.status === 'queued' ? 1 : 0)
      sessionStorage.setItem(`order_${resolvedId}`, JSON.stringify(data))
      router.push(`/order/${resolvedId}`)
      return
    } else if (resp.status === 403) {
      const err = await resp.json().catch(() => ({}))
      searchError.value = isEnglish.value ? t('order.lookupErrAuth') : (err.detail || t('order.lookupErrAuth'))
      return
    }
  } catch (e) {
    // 忽略後端未找到
  }

  // 若為示範訂單
  if (targetId === 'CP-20261017-0842') {
    const newOrder = generateMockOrder(targetId)
    sessionStorage.setItem('cloudprint_order', JSON.stringify(newOrder))
    sessionStorage.setItem(`order_${targetId}`, JSON.stringify(newOrder))
    orderData.value = newOrder
    hasOrderData.value = true
    orderQueuePos.value = newOrder.queuePosition ?? 0
    router.push(`/order/${targetId}`)
    return
  }

  searchError.value = t('order.lookupErrNotFound')
}

// Reset to search form
function openSearchForm() {
  hasOrderData.value = false
  router.push('/order/search')
}

// Copy order ID helper
function copyOrderId() {
  const text = orderData.value?.id || orderData.value?.orderId || route.params.id || 'CP-20261017-0842'
  navigator.clipboard.writeText(text).then(() => {
    copied.value = true
    if (copyTimeout) clearTimeout(copyTimeout)
    copyTimeout = setTimeout(() => {
      copied.value = false
    }, 2000)
  })
}

function stopOrderStream() {
  if (orderStreamController) {
    orderStreamController.abort()
    orderStreamController = null
  }
}

async function startOrderStream() {
  stopOrderStream()
  const currentId = route.params.id
  const token = orderToken.value
  if (!currentId || currentId === 'search' || !token) return

  const controller = new AbortController()
  orderStreamController = controller

  try {
    const resp = await fetch(`/api/v1/orders/${encodeURIComponent(currentId)}/stream`, {
      headers: {
        'X-Order-Token': token,
      },
      signal: controller.signal,
    })
    if (!resp.ok || !resp.body) return

    const reader = resp.body.getReader()
    const decoder = new TextDecoder('utf-8')
    let buffer = ''

    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const chunks = buffer.split('\n\n')
      buffer = chunks.pop() || ''

      for (const chunk of chunks) {
        const dataLines = chunk
          .split('\n')
          .filter((l) => l.startsWith('data:'))
          .map((l) => l.slice(5).trim())
        if (!dataLines.length) continue
        try {
          const updated = JSON.parse(dataLines.join('\n'))
          orderData.value = { ...(orderData.value || {}), ...updated }
          hasOrderData.value = true
          orderQueuePos.value = updated.queue_position || (updated.status === 'queued' ? 1 : 0)
          sessionStorage.setItem(`order_${currentId}`, JSON.stringify(orderData.value))
        } catch (_) {}
      }
    }
  } catch (err) {
    if (err?.name !== 'AbortError') {
      console.warn('[OrderStream] SSE 連線中斷:', err)
    }
  }
}

function stopPendingPolling() {
  if (pendingPollTimer) {
    clearInterval(pendingPollTimer)
    pendingPollTimer = null
  }
}

function syncPendingPolling() {
  if (hasOrderData.value && isAwaitingPayment.value) {
    if (!pendingPollTimer) {
      pendingPollTimer = setInterval(() => {
        refreshPendingOrder(false)
      }, 4000)
    }
  } else {
    stopPendingPolling()
  }
}

function syncTelemetryConnection() {
  if (hasOrderData.value && !isPreConfirmed.value) {
    startTelemetry(orderData.value?.printer_id || '')
  } else {
    stopTelemetry()
  }
}

function handleVisibilityChange() {
  if (document.visibilityState === 'visible' && hasOrderData.value && isAwaitingPayment.value) {
    refreshPendingOrder(false)
  }
}

// Lifecycle
onMounted(async () => {
  loadSiteConfig()
  const hasReturnedCvsStore =
    typeof window !== 'undefined' && (window.location.hash || '').startsWith('#cvs_store=')
  await checkOrderSource()
  if (hasReturnedCvsStore && canEditShipping.value) {
    populateShippingFormFromOrder()
    shippingEditOpen.value = true
  }
  syncTelemetryConnection()
  syncPendingPolling()
  startOrderStream() // 開始訂單狀態變更 SSE 推播
  document.addEventListener('visibilitychange', handleVisibilityChange)
})

watch([hasOrderData, isPreConfirmed, isAwaitingPayment, () => orderData.value?.printer_id], () => {
  syncTelemetryConnection()
  syncPendingPolling()
})

watch(
  () => route.params.id,
  async () => {
    await checkOrderSource()
    syncTelemetryConnection()
    syncPendingPolling()
    startOrderStream()
  }
)

onUnmounted(() => {
  stopTelemetry() // 斷開機台遙測 SSE
  stopPendingPolling()
  stopOrderStream() // 斷開訂單狀態 SSE
  document.removeEventListener('visibilitychange', handleVisibilityChange)
  if (copyTimeout) {
    clearTimeout(copyTimeout)
  }
})

</script>

<template>
  <div class="max-w-6xl mx-auto px-4 sm:px-6 py-6 sm:py-10 md:py-16">
    <!-- ═══════════════════════════════════════════════ -->
    <!-- Case 1: Search Form (When no order in sessionStorage) -->
    <!-- ═══════════════════════════════════════════════ -->
    <div
      v-if="!hasOrderData"
      class="min-h-[65vh] flex flex-col items-center justify-center animate-fade-in"
    >
      <div class="w-full max-w-lg bg-linen border border-clay rounded-lg p-6 sm:p-12 text-center shadow-xs">
        <!-- Artisan seal/search icon -->
        <div class="w-12 h-12 mx-auto mb-5 rounded-full border border-clay flex items-center justify-center bg-cream text-terracotta">
          <svg class="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
            <path stroke-linecap="round" stroke-linejoin="round" d="m21 21-5.197-5.197m0 0A7.5 7.5 0 1 0 5.196 5.196a7.5 7.5 0 0 0 10.607 10.607Z" />
          </svg>
        </div>

        <p class="text-xs tracking-[0.2em] uppercase text-warm-gray mb-2">{{ t('order.trackingEyebrow') }}</p>
        <h1 class="font-heading text-3xl text-charcoal font-medium mb-3">
          {{ t('order.searchTitle') }}
        </h1>
        <p class="text-xs sm:text-sm text-warm-gray leading-relaxed mb-8 max-w-sm mx-auto font-light">
          {{ t('order.searchSubtitle') }}
        </p>

        <!-- Search Form -->
        <form @submit.prevent="handleSearch()" class="space-y-4">
          <div class="relative text-left">
            <label for="order-search-id" class="block text-xs tracking-[0.15em] uppercase text-warm-gray mb-2 font-body">
              {{ t('order.searchOrderIdLabel') }}
            </label>
            <input
              id="order-search-id"
              name="order_id"
              v-model="searchQuery"
              type="text"
              autocomplete="off"
              :placeholder="t('order.searchOrderIdPlaceholder')"
              class="w-full border border-clay rounded px-4 py-3 bg-cream text-charcoal placeholder-light-gray focus:outline-none focus:border-terracotta transition-colors text-sm font-body tracking-wider"
              required
            />
          </div>

          <div class="relative text-left">
            <label for="order-search-phone" class="block text-xs tracking-[0.15em] uppercase text-warm-gray mb-2 font-body">
              {{ t('order.searchPhoneLabel') }}
            </label>
            <input
              id="order-search-phone"
              name="phone"
              v-model="searchPhone"
              type="tel"
              autocomplete="tel"
              :placeholder="t('order.searchPhonePlaceholder')"
              class="w-full border border-clay rounded px-4 py-3 bg-cream text-charcoal placeholder-light-gray focus:outline-none focus:border-terracotta transition-colors text-sm font-body tracking-wider"
            />
          </div>

          <div v-if="searchError" class="p-3 bg-rose/10 border border-rose/30 rounded text-xs text-rose text-left">
            {{ searchError }}
          </div>

          <button
            type="submit"
            class="w-full bg-terracotta text-cream hover:bg-copper rounded px-6 py-3.5 text-sm tracking-[0.1em] uppercase font-body font-light transition-colors duration-300 shadow-xs cursor-pointer"
          >
            {{ t('order.searchSubmitBtn') }}
          </button>
        </form>
      </div>
    </div>

    <!-- ═══════════════════════════════════════════════ -->
    <!-- Case 2: Order Tracking View -->
    <!-- ═══════════════════════════════════════════════ -->
    <div v-else class="animate-fade-in">
      <!-- Top Navigation & Controls -->
      <div class="flex flex-wrap items-center justify-between gap-4 mb-6 text-xs">
        <router-link
          to="/"
          class="inline-flex items-center gap-2 text-warm-gray hover:text-charcoal transition-colors duration-300"
        >
          <svg class="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
            <path stroke-linecap="round" stroke-linejoin="round" d="M10.5 19.5 3 12m0 0 7.5-7.5M3 12h18" />
          </svg>
          <span class="tracking-wide">{{ t('common.backHome') }}</span>
        </router-link>

        <button
          @click="openSearchForm"
          class="inline-flex items-center gap-1.5 text-warm-gray hover:text-charcoal transition-colors tracking-wide cursor-pointer"
        >
          <svg class="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
            <path stroke-linecap="round" stroke-linejoin="round" d="m21 21-5.197-5.197m0 0A7.5 7.5 0 1 0 5.196 5.196a7.5 7.5 0 0 0 10.607 10.607Z" />
          </svg>
          <span>{{ t('order.searchAnotherBtn') }}</span>
        </button>
      </div>

      <!-- Top: Order Header -->
      <div class="flex flex-col sm:flex-row sm:items-end justify-between gap-4 pb-2">
        <div class="min-w-0">
          <div class="flex flex-wrap items-center gap-2 sm:gap-3 mb-2">
            <span class="text-xs tracking-[0.2em] uppercase text-warm-gray">{{ t('order.trackingEyebrow') }}</span>
            <template v-if="!isPreConfirmed">
              <span class="text-clay">·</span>
              <span class="text-xs text-light-gray tracking-wider break-all">{{ displayFilename }}</span>
            </template>
          </div>
          <!-- Order Number with font-heading -->
          <div class="flex flex-wrap items-baseline gap-2.5 sm:gap-3">
            <h1 class="font-heading text-2xl sm:text-3xl md:text-4xl text-charcoal font-medium tracking-tight break-all">
              {{ orderData?.id || route.params.id }}
            </h1>
            <!-- Copy ID button -->
            <button
              @click="copyOrderId"
              class="inline-flex items-center gap-1 text-xs text-warm-gray hover:text-terracotta transition-colors px-2 py-1 rounded border border-clay/60 hover:border-terracotta/40 bg-cream cursor-pointer"
              :title="t('order.copyOrderIdTitle')"
            >
              <svg class="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.5">
                <path stroke-linecap="round" stroke-linejoin="round" d="M15.666 3.888A2.25 2.25 0 0 0 13.5 2.25h-3c-1.03 0-1.9.693-2.166 1.638m7.332 0c.055.194.084.4.084.612v0a.75.75 0 0 1-.75.75H9a.75.75 0 0 1-.75-.75v0c0-.212.03-.418.084-.612m7.332 0c.646.049 1.288.11 1.927.184 1.1.128 1.907 1.077 1.907 2.185V19.5a2.25 2.25 0 0 1-2.25 2.25H6.75A2.25 2.25 0 0 1 4.5 19.5V6.257c0-1.108.806-2.057 1.907-2.185a48.208 48.208 0 0 1 1.927-.184" />
              </svg>
              <span>{{ copied ? t('common.copied') : t('order.copyOrderId') }}</span>
            </button>
          </div>
        </div>

        <!-- Creation Date -->
        <div class="text-xs sm:text-right text-warm-gray">
          <p class="tracking-wide">{{ isPreConfirmed ? t('order.createdAtPre') : t('order.createdAtConfirmed') }}</p>
          <p class="font-body text-charcoal mt-0.5 tracking-wider font-light">
            {{ displayCreatedAt }}
          </p>
        </div>
      </div>

      <!-- ═══════════════════════════════════════════════ -->
      <!-- 尚未成立／等待付款確認：精簡狀態卡（隱藏機台與預估資訊） -->
      <!-- ═══════════════════════════════════════════════ -->
      <div
        v-if="isPreConfirmed"
        class="mt-8 sm:mt-10 mb-8 max-w-xl mx-auto bg-linen border border-clay rounded-lg p-5 sm:p-12 text-center shadow-xs animate-fade-in"
      >
        <template v-if="isAwaitingPayment">
          <div class="w-11 h-11 mx-auto mb-6 border-2 border-clay border-t-terracotta rounded-full animate-spin"></div>
          <p class="text-[11px] tracking-[0.22em] uppercase text-warm-gray mb-2">{{ t('order.confirmEyebrow') }}</p>
          <h2 class="font-heading text-2xl sm:text-3xl text-charcoal font-medium mb-3">
            {{ paymentInfo ? t('order.awaitingPayCodeTitle') : t('order.awaitingPayTitle') }}
          </h2>
          <p class="text-xs sm:text-sm text-warm-gray leading-relaxed max-w-md mx-auto font-light mb-6">
            <template v-if="paymentInfo?.v_account">
              {{ t('order.awaitingAtmDesc') }}
            </template>
            <template v-else-if="paymentInfo?.payment_no">
              {{ t('order.awaitingCvsDesc') }}
            </template>
            <template v-else>
              {{ t('order.awaitingEcpayDesc') }}
            </template>
          </p>

          <!-- ATM 虛擬帳號 / 超商代碼專屬繳費資訊卡 -->
          <div
            v-if="paymentInfo"
            class="mb-6 rounded-lg border border-terracotta/40 bg-cream p-4 sm:p-5 text-left space-y-2.5 text-xs shadow-2xs"
          >
            <div class="flex flex-wrap items-center justify-between gap-2 border-b border-clay/60 pb-2">
              <span class="text-[11px] tracking-[0.14em] uppercase text-terracotta font-medium">
                {{ paymentInfo.v_account ? t('order.atmInfoTitle') : t('order.cvsInfoTitle') }}
              </span>
              <span v-if="paymentInfo.amount" class="font-mono font-semibold text-charcoal">
                NT$ {{ Number(paymentInfo.amount).toLocaleString(locale === 'en' ? 'en-US' : 'zh-TW') }}
              </span>
            </div>

            <div v-if="paymentInfo.bank_code" class="flex flex-wrap items-center justify-between gap-2">
              <span class="text-warm-gray">{{ t('order.bankCodeLabel') }}</span>
              <span class="font-mono text-sm font-semibold text-charcoal">{{ paymentInfo.bank_code }}</span>
            </div>

            <div class="flex flex-wrap items-center justify-between gap-2">
              <span class="text-warm-gray">{{ paymentInfo.v_account ? t('order.virtualAccountLabel') : t('order.cvsCodeLabel') }}</span>
              <div class="flex flex-wrap items-center gap-2 min-w-0">
                <span class="font-mono text-sm sm:text-base font-semibold text-charcoal tracking-wider select-all break-all">
                  {{ paymentInfo.v_account || paymentInfo.payment_no }}
                </span>
                <button
                  type="button"
                  @click="copyPaymentCode(paymentInfo.v_account || paymentInfo.payment_no)"
                  class="px-2 py-0.5 rounded border border-clay bg-linen hover:border-terracotta text-[11px] text-charcoal cursor-pointer shrink-0"
                >
                  {{ copiedPayCode ? t('order.copiedCheck') : t('common.copy') }}
                </button>
              </div>
            </div>

            <div v-if="paymentInfo.expire_date" class="flex items-center justify-between gap-2 pt-1 border-t border-clay/40">
              <span class="text-warm-gray">{{ t('order.expireDateLabel') }}</span>
              <span class="font-mono text-charcoal">{{ paymentInfo.expire_date }}</span>
            </div>
          </div>

          <div class="inline-flex items-center gap-2 px-3.5 py-1.5 rounded-full bg-cream border border-clay text-xs text-charcoal mb-6">
            <span class="w-2 h-2 rounded-full bg-terracotta animate-pulse"></span>
            <span>{{ paymentInfo ? t('order.statusCodeIssued') : t('order.statusPendingPayment') }}</span>
          </div>
          <p v-if="repayError" class="text-xs text-rose mb-4">{{ repayError }}</p>
          <div class="flex flex-wrap items-center justify-center gap-3">
            <button
              v-if="orderToken"
              type="button"
              @click="retryPayment"
              :disabled="repaying"
              class="px-5 py-2.5 rounded bg-terracotta text-cream hover:bg-copper transition-colors text-xs tracking-wider cursor-pointer disabled:opacity-60"
            >
              {{ repaying ? t('order.repayingBtn') : (paymentInfo ? t('order.changePaymentBtn') : t('order.goToEcpayBtn')) }}
            </button>
            <button
              type="button"
              @click="refreshPendingOrder(true)"
              :disabled="refreshingStatus"
              class="px-5 py-2.5 rounded border border-clay bg-cream text-charcoal hover:border-stone transition-colors text-xs tracking-wider cursor-pointer disabled:opacity-60"
            >
              {{ refreshingStatus ? t('order.refreshingBtn') : t('order.refreshStatusBtn') }}
            </button>
            <router-link
              to="/"
              class="px-5 py-2.5 rounded border border-clay bg-cream text-warm-gray hover:text-charcoal hover:border-stone transition-colors text-xs tracking-wider"
            >
              {{ t('common.backHome') }}
            </router-link>
          </div>
        </template>

        <template v-else>
          <div class="w-11 h-11 mx-auto mb-6 rounded-full border border-rose/30 bg-rose/10 flex items-center justify-center text-rose">
            <svg class="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8">
              <path stroke-linecap="round" stroke-linejoin="round" d="M6 18 18 6M6 6l12 12" />
            </svg>
          </div>
          <p class="text-[11px] tracking-[0.22em] uppercase text-warm-gray mb-2">{{ t('order.statusEyebrow') }}</p>
          <h2 class="font-heading text-2xl sm:text-3xl text-charcoal font-medium mb-3">
            {{ orderStatus === 'payment_failed' ? t('order.paymentFailedTitle') : t('order.cancelledTitle') }}
          </h2>
          <p class="text-xs sm:text-sm text-warm-gray leading-relaxed max-w-md mx-auto font-light mb-6">
            {{ paymentError || t('order.failedOrCancelledDesc') }}
          </p>
          <p v-if="repayError" class="text-xs text-rose mb-4">{{ repayError }}</p>
          <div class="flex flex-wrap items-center justify-center gap-3">
            <button
              v-if="orderStatus === 'payment_failed' && orderToken"
              type="button"
              @click="retryPayment"
              :disabled="repaying"
              class="px-6 py-2.5 rounded bg-terracotta text-cream hover:bg-copper transition-colors text-xs tracking-wider cursor-pointer disabled:opacity-60"
            >
              {{ repaying ? t('order.repayingBtn') : t('order.retryEcpayBtn') }}
            </button>
            <router-link
              to="/"
              class="inline-block px-6 py-2.5 rounded border border-clay bg-cream text-warm-gray hover:text-charcoal hover:border-stone transition-colors text-xs tracking-wider"
            >
              {{ t('order.reorderHomeBtn') }}
            </router-link>
          </div>
        </template>
      </div>

      <!-- ═══════════════════════════════════════════════ -->
      <!-- 訂單已成立：完整機台監控、進度與詳細資訊 -->
      <!-- ═══════════════════════════════════════════════ -->
      <template v-else>
      <!-- Decorative Divider (Japanese Atelier aesthetic) -->
      <div class="relative my-8">
        <div class="absolute inset-0 flex items-center">
          <div class="w-full border-t border-clay"></div>
        </div>
        <div class="relative flex justify-center">
          <span class="bg-cream px-4 text-xs tracking-[0.2em] uppercase text-warm-gray font-light">
            {{ t('order.telemetryDivider') }}
          </span>
        </div>
      </div>

      <!-- Two-Column Layout on Desktop -->
      <div class="grid grid-cols-1 lg:grid-cols-5 gap-8 lg:gap-10">
        <!-- Left (col-span-3, wider): Timelapse Video (when completed) / LiveStream + PrinterStatus -->
        <div class="lg:col-span-3 space-y-6">
          <div v-if="orderData?.timelapse_url">
            <div class="flex items-center justify-between mb-3 px-1">
              <span class="text-xs tracking-[0.15em] uppercase text-warm-gray">{{ t('order.monitorTimelapseLabel') }}</span>
            </div>
            <div class="bg-linen border border-clay rounded-lg overflow-hidden shadow-xs">
              <div class="px-4 sm:px-5 py-3.5 border-b border-clay/60 flex flex-wrap items-center justify-between gap-3">
                <div>
                  <span class="text-[10px] tracking-[0.2em] uppercase text-terracotta block">{{ t('order.timelapseEyebrow') }}</span>
                  <h3 class="font-heading text-base text-charcoal font-medium">{{ t('order.timelapseTitle') }}</h3>
                </div>
                <a
                  :href="timelapseDownloadMeta.href"
                  :download="timelapseDownloadMeta.filename"
                  :target="timelapseDownloadMeta.sameOrigin ? undefined : '_blank'"
                  :rel="timelapseDownloadMeta.sameOrigin ? undefined : 'noopener noreferrer'"
                  class="px-3 py-1.5 rounded bg-terracotta text-cream hover:bg-copper text-xs tracking-wide transition-colors"
                >
                  {{ t('order.downloadMp4') }}
                </a>
              </div>
              <div class="bg-charcoal">
                <video
                  :src="orderData.timelapse_url"
                  controls
                  playsinline
                  preload="metadata"
                  class="w-full max-h-[420px] object-contain mx-auto"
                />
              </div>
            </div>
          </div>

          <div v-else>
            <div class="flex items-center justify-between mb-3 px-1">
              <span class="text-xs tracking-[0.15em] uppercase text-warm-gray">{{ t('order.monitorLiveLabel') }}</span>
            </div>
            <LiveStream :status="orderStatus" :stream-url="streamUrl" :token="orderToken" />
          </div>

          <!-- Printer Status Component -->
          <div>
            <PrinterStatus
              :nozzle-temp="nozzleTemp"
              :nozzle-target="nozzleTarget"
              :bed-temp="bedTemp"
              :bed-target="bedTarget"
              :status="orderStatus"
            />
          </div>
        </div>

        <!-- Right (col-span-2): OrderTimeline -->
        <div class="lg:col-span-2">
          <OrderTimeline
            :status="orderStatus"
            :progress="orderProgress"
            :queue-position="orderQueuePos"
            :nozzle-target="nozzleTarget"
            :bed-target="bedTarget"
            :payment-error="paymentError"
          />

          <!-- Shipped Tracking Card -->
          <div
            v-if="orderStatus === 'shipped'"
            class="mt-4 p-4 rounded-lg border border-sage/45 bg-cream space-y-2.5 text-xs shadow-2xs"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <span class="text-[11px] tracking-[0.14em] uppercase text-sage font-medium">
                {{ t('order.shippedBadge') }}
              </span>
              <a
                href="https://eservice.7-11.com.tw/e-tracking/search.aspx"
                target="_blank"
                rel="noopener noreferrer"
                class="text-[11px] text-terracotta hover:text-copper underline underline-offset-2"
              >
                {{ t('order.track711Link') }}
              </a>
            </div>
            <div v-if="displayTrackingNumber" class="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-clay/50">
              <span class="text-warm-gray">{{ t('order.trackingNoLabel') }}</span>
              <div class="flex items-center gap-2 min-w-0">
                <span class="font-mono text-sm font-semibold text-charcoal tracking-wider break-all">{{ displayTrackingNumber }}</span>
                <button
                  type="button"
                  @click="copyTrackingNumber"
                  class="px-2 py-0.5 rounded border border-clay bg-linen hover:border-terracotta text-[11px] text-charcoal cursor-pointer transition-colors"
                >
                  {{ copiedTrackingNo ? t('order.copiedCheck') : t('common.copy') }}
                </button>
              </div>
            </div>
            <p class="text-[11px] text-warm-gray leading-relaxed">
              {{ t('order.shippedDeliveryNote') }}
            </p>
          </div>

          <!-- Atelier Assurance Note -->
          <div class="mt-4 p-4 rounded-lg border border-clay/60 bg-oatmeal/60 flex items-start gap-3">
            <div class="w-5 h-5 rounded-full bg-cream border border-clay flex items-center justify-center shrink-0 mt-0.5 text-terracotta">
              <svg class="w-3 h-3" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.8">
                <path stroke-linecap="round" stroke-linejoin="round" d="M9.813 15.904 9 18.75l-.813-2.846a4.5 4.5 0 0 0-3.09-3.09L2.25 12l2.846-.813a4.5 4.5 0 0 0 3.09-3.09L9 5.25l.813 2.846a4.5 4.5 0 0 0 3.09 3.09L15.75 12l-2.846.813a4.5 4.5 0 0 0-3.09 3.09ZM18.259 8.715 18 9.75l-.259-1.035a3.375 3.375 0 0 0-2.455-2.456L14.25 6l1.036-.259a3.375 3.375 0 0 0 2.455-2.456L18 2.25l.259 1.035a3.375 3.375 0 0 0 2.456 2.456L21.75 6l-1.035.259a3.375 3.375 0 0 0-2.456 2.456ZM16.894 20.567 16.5 21.75l-.394-1.183a2.25 2.25 0 0 0-1.423-1.423L13.5 18.75l1.183-.394a2.25 2.25 0 0 0 1.423-1.423l.394-1.183.394 1.183a2.25 2.25 0 0 0 1.423 1.423l1.183.394-1.183.394a2.25 2.25 0 0 0-1.423 1.423Z" />
              </svg>
            </div>
            <p class="text-xs text-warm-gray leading-relaxed font-light">
              {{ t('order.supportNote') }}
            </p>
          </div>
        </div>
      </div>

      <!-- Post-Print Feedback Card (when completed or shipped) -->
      <div
        v-if="orderStatus === 'completed' || orderStatus === 'shipped'"
        class="mt-8 bg-linen border border-clay rounded-lg p-5 sm:p-8 shadow-xs animate-fade-in"
      >
        <div class="flex flex-wrap items-center justify-between gap-3 pb-4 border-b border-clay/60 mb-5">
          <div>
            <p class="text-[10px] tracking-[0.2em] uppercase text-warm-gray mb-0.5">{{ t('order.feedbackEyebrow') }}</p>
            <h2 class="font-heading text-xl text-charcoal font-medium">{{ t('order.feedbackTitle') }}</h2>
          </div>
          <span
            v-if="existingFeedback && !feedbackEditing"
            class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-sage/15 border border-sage/35 text-xs text-sage font-medium"
          >
            {{ t('order.feedbackThankBadge') }}
          </span>
        </div>

        <div
          v-if="feedbackSuccess && !feedbackEditing"
          class="mb-4 rounded-lg border border-sage/40 bg-sage/15 px-4 py-3 text-xs text-charcoal"
          role="status"
        >
          {{ t('order.feedbackSuccessBanner') }}
        </div>

        <!-- 已送出回饋摘要檢視 -->
        <div v-if="existingFeedback && !feedbackEditing" class="space-y-4">
          <div class="flex flex-wrap items-center justify-between gap-3">
            <div v-if="existingFeedback.tags && existingFeedback.tags.length > 0" class="flex flex-wrap gap-2">
              <span
                v-for="tag in existingFeedback.tags"
                :key="'summary-tag-' + tag"
                class="px-2.5 py-1 rounded-full bg-terracotta/10 border border-terracotta/30 text-xs text-charcoal"
              >
                {{ getFeedbackTagLabel(tag) }}
              </span>
            </div>
            <span v-else class="text-xs text-warm-gray">{{ t('order.feedbackCommentOnlyNote') }}</span>

            <button
              type="button"
              @click="startEditFeedback"
              class="px-3.5 py-1.5 rounded border border-clay bg-cream hover:border-terracotta text-xs text-charcoal transition-colors cursor-pointer"
            >
              {{ t('order.feedbackEditBtn') }}
            </button>
          </div>

          <p
            v-if="existingFeedback.comment"
            class="rounded border border-clay/60 bg-cream/70 px-4 py-3 text-xs sm:text-sm text-charcoal leading-relaxed break-words"
          >
            {{ existingFeedback.comment }}
          </p>
        </div>

        <!-- 填寫／編輯回饋表單 -->
        <form v-else @submit.prevent="submitFeedback" class="space-y-5">
          <div>
            <p class="text-xs tracking-[0.12em] uppercase text-warm-gray mb-2">{{ t('order.feedbackQuickTagsLabel') }}</p>
            <div class="flex flex-wrap gap-2">
              <button
                v-for="tag in FEEDBACK_TAGS"
                :key="'tag-btn-' + tag.value"
                type="button"
                @click="toggleFeedbackTag(tag.value)"
                class="px-3 py-1.5 rounded-full border text-xs transition-colors cursor-pointer"
                :class="
                  feedbackTags.includes(tag.value)
                    ? 'border-terracotta bg-terracotta/12 text-charcoal font-medium'
                    : 'border-clay/80 bg-cream/70 text-warm-gray hover:border-stone hover:text-charcoal'
                "
              >
                {{ t(tag.labelKey) }}
              </button>
            </div>
          </div>

          <div>
            <label for="order-feedback-comment" class="block text-xs tracking-[0.12em] uppercase text-warm-gray mb-2">
              {{ t('order.feedbackCommentLabel') }}
            </label>
            <textarea
              id="order-feedback-comment"
              v-model="feedbackComment"
              rows="3"
              maxlength="1000"
              :placeholder="t('order.feedbackCommentPlaceholder')"
              class="w-full border border-clay rounded px-3.5 py-2.5 bg-cream text-charcoal placeholder-light-gray text-xs sm:text-sm focus:outline-none focus:border-terracotta transition-colors"
            ></textarea>
          </div>

          <div
            v-if="feedbackError"
            class="rounded border border-rose/30 bg-rose/10 px-3.5 py-2.5 text-xs text-rose"
            role="alert"
          >
            {{ feedbackError }}
          </div>

          <div class="flex flex-wrap items-center justify-end gap-2.5">
            <button
              v-if="existingFeedback"
              type="button"
              @click="cancelEditFeedback"
              class="px-4 py-2 rounded border border-clay bg-cream text-warm-gray hover:text-charcoal text-xs cursor-pointer transition-colors"
            >
              {{ t('order.feedbackCancelEdit') }}
            </button>
            <button
              type="submit"
              :disabled="feedbackSubmitting"
              class="px-5 py-2.5 rounded bg-terracotta text-cream hover:bg-copper disabled:opacity-60 disabled:cursor-not-allowed text-xs tracking-[0.1em] uppercase transition-colors cursor-pointer shadow-xs"
            >
              {{ feedbackSubmitting ? t('order.feedbackSubmitting') : (existingFeedback ? t('order.feedbackUpdateBtn') : t('order.feedbackSubmitBtn')) }}
            </button>
          </div>
        </form>
      </div>

      <!-- Below: Order Details Card -->
      <div class="mt-8 sm:mt-12 bg-linen border border-clay rounded-lg p-4 sm:p-10 shadow-xs">
        <div class="flex flex-wrap items-center justify-between gap-3 pb-6 border-b border-clay/60 mb-8">
          <div>
            <p class="text-xs tracking-[0.15em] uppercase text-warm-gray mb-1">{{ t('order.detailsEyebrow') }}</p>
            <h2 class="font-heading text-2xl text-charcoal font-medium">{{ t('order.detailsTitle') }}</h2>
          </div>
          <div class="text-xs text-light-gray tracking-wider">
            {{ t('order.detailsShippingBadge') }}
          </div>
        </div>

        <div class="grid grid-cols-1 md:grid-cols-3 gap-8 md:gap-12">
          <!-- 1. Customer & Delivery Info -->
          <div class="flex flex-col gap-4 min-w-0">
            <div class="min-h-5 flex flex-wrap items-center justify-between gap-2">
              <h3 class="text-xs tracking-[0.15em] uppercase text-warm-gray font-medium flex items-center gap-2">
                <span class="w-1.5 h-1.5 rounded-full bg-clay"></span>
                {{ t('order.colShippingTitle') }}
              </h3>
              <span
                v-if="orderData?.shipping_updated_at"
                class="text-[10px] px-2 py-0.5 rounded-full bg-oatmeal border border-clay/70 text-warm-gray"
              >
                {{ t('order.shippingEditedBadge') }}
              </span>
            </div>

            <div class="flex-1 flex flex-col bg-cream/60 rounded border border-clay/60 p-4 space-y-2.5 text-xs text-charcoal">
              <div>
                <span class="text-light-gray tracking-wide">{{ t('order.labelRecipient') }}</span>
                <span class="font-medium ml-1 break-words">{{ displayCustomerName }}</span>
              </div>
              <div>
                <span class="text-light-gray tracking-wide">{{ t('order.labelPhone') }}</span>
                <span class="font-mono ml-1 break-all">{{ displayCustomerPhone }}</span>
              </div>
              <div>
                <span class="text-light-gray tracking-wide">{{ t('order.labelEmail') }}</span>
                <span class="font-mono ml-1 break-all">{{ displayCustomerEmail }}</span>
              </div>
              <div class="pt-2 border-t border-clay/40">
                <span class="text-light-gray tracking-wide">{{ t('order.labelPickupStore') }}</span>
                <p class="font-medium mt-0.5 text-charcoal break-words">{{ displayStoreName }}</p>
                <p v-if="displayStoreAddress" class="text-warm-gray text-[11px] mt-0.5 leading-normal break-all">
                  {{ displayStoreAddress }}
                </p>
              </div>
              <div v-if="displayCombineNotes" class="pt-2 border-t border-clay/40">
                <span class="text-light-gray tracking-wide">{{ t('order.labelOrderNotes') }}</span>
                <p class="mt-0.5 text-charcoal leading-relaxed break-words">{{ displayCombineNotes }}</p>
              </div>
              <div v-if="displayTrackingNumber" class="pt-2 border-t border-clay/40">
                <span class="text-light-gray tracking-wide">{{ t('order.labelTrackingNo') }}</span>
                <span class="font-mono font-medium ml-1 text-sage break-all">{{ displayTrackingNumber }}</span>
              </div>

              <!-- 已出貨鎖定提示 -->
              <div v-if="orderStatus === 'shipped'" class="mt-auto pt-2 border-t border-clay/40 text-[11px] text-warm-gray">
                {{ t('order.shippingLockedNote') }}
              </div>

              <!-- 更正取件門市／收件資訊按鈕 -->
              <div v-else-if="canEditShipping" class="mt-auto pt-2 border-t border-clay/40">
                <button
                  type="button"
                  @click="toggleShippingEdit"
                  class="text-xs text-terracotta hover:text-copper underline underline-offset-4 cursor-pointer transition-colors"
                >
                  {{ shippingEditOpen ? t('order.closeShippingEdit') : t('order.openShippingEdit') }}
                </button>
              </div>
            </div>

            <!-- 成功更新提示橫幅 -->
            <div
              v-if="shippingEditSuccess"
              class="rounded border border-sage/40 bg-sage/15 px-3.5 py-2.5 text-xs text-charcoal"
              role="status"
            >
              {{ shippingEditSuccess }}
            </div>

            <!-- 行內收件資訊更正表單 -->
            <form
              v-if="canEditShipping && shippingEditOpen"
              @submit.prevent="submitShippingUpdate"
              class="rounded border border-clay bg-cream p-4 space-y-3 text-xs animate-fade-in"
            >
              <div>
                <p class="text-[11px] tracking-[0.12em] uppercase text-warm-gray mb-1.5">{{ t('order.editReselectStore') }}</p>
                <StoreSelector :model-value="shippingSelectorValue" @store-selected="onShippingStoreSelected" />
              </div>

              <div class="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                <div>
                  <label class="block text-[11px] text-warm-gray mb-1">{{ t('order.editNameLabel') }}</label>
                  <input
                    v-model="shippingForm.customer_name"
                    type="text"
                    required
                    maxlength="64"
                    class="w-full border border-clay rounded px-2.5 py-1.5 bg-linen/40 text-charcoal text-xs focus:outline-none focus:border-terracotta"
                  />
                </div>
                <div>
                  <label class="block text-[11px] text-warm-gray mb-1">{{ t('order.editPhoneLabel') }}</label>
                  <input
                    v-model="shippingForm.customer_phone"
                    type="tel"
                    required
                    maxlength="32"
                    class="w-full border border-clay rounded px-2.5 py-1.5 bg-linen/40 text-charcoal text-xs font-mono focus:outline-none focus:border-terracotta"
                  />
                  <p v-if="shippingForm.customer_phone.includes('*')" class="mt-1 text-[10px] text-light-gray">
                    {{ t('order.editPhoneMaskedHint') }}
                  </p>
                </div>
              </div>

              <div class="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                <div>
                  <label class="block text-[11px] text-warm-gray mb-1">{{ t('order.editStoreNameLabel') }}</label>
                  <input
                    v-model="shippingForm.shipping_store_name"
                    type="text"
                    required
                    maxlength="128"
                    class="w-full border border-clay rounded px-2.5 py-1.5 bg-linen/40 text-charcoal text-xs focus:outline-none focus:border-terracotta"
                  />
                </div>
                <div>
                  <label class="block text-[11px] text-warm-gray mb-1">{{ t('order.editStoreIdLabel') }}</label>
                  <input
                    v-model="shippingForm.shipping_store_id"
                    type="text"
                    required
                    maxlength="32"
                    class="w-full border border-clay rounded px-2.5 py-1.5 bg-linen/40 text-charcoal text-xs font-mono focus:outline-none focus:border-terracotta"
                  />
                </div>
              </div>

              <div>
                <label class="block text-[11px] text-warm-gray mb-1">{{ t('order.editStoreAddrLabel') }}</label>
                <input
                  v-model="shippingForm.shipping_store_address"
                  type="text"
                  maxlength="256"
                  class="w-full border border-clay rounded px-2.5 py-1.5 bg-linen/40 text-charcoal text-xs focus:outline-none focus:border-terracotta"
                />
              </div>

              <div>
                <label class="block text-[11px] text-warm-gray mb-1">{{ t('order.editNotesLabel') }}</label>
                <textarea
                  v-model="shippingForm.combine_notes"
                  rows="2"
                  maxlength="256"
                  :placeholder="t('order.editNotesPlaceholder')"
                  class="w-full border border-clay rounded px-2.5 py-1.5 bg-linen/40 text-charcoal text-xs focus:outline-none focus:border-terracotta"
                ></textarea>
              </div>

              <div
                v-if="shippingEditError"
                class="rounded border border-rose/30 bg-rose/10 px-3 py-2 text-[11px] text-rose"
                role="alert"
              >
                {{ shippingEditError }}
              </div>

              <div class="flex flex-wrap items-center justify-end gap-2 pt-1">
                <button
                  type="button"
                  @click="shippingEditOpen = false"
                  class="px-3 py-1.5 rounded border border-clay text-warm-gray hover:text-charcoal cursor-pointer transition-colors"
                >
                  {{ t('common.cancel') }}
                </button>
                <button
                  type="submit"
                  :disabled="shippingSaving"
                  class="px-4 py-1.5 rounded bg-terracotta text-cream hover:bg-copper disabled:opacity-60 cursor-pointer transition-colors"
                >
                  {{ shippingSaving ? t('common.saving') : t('order.editSaveBtn') }}
                </button>
              </div>
            </form>
          </div>

          <!-- 2. Craft & Material Specs -->
          <div class="flex flex-col gap-4 min-w-0">
            <div class="min-h-5 flex items-center justify-between gap-2">
              <h3 class="text-xs tracking-[0.15em] uppercase text-warm-gray font-medium flex items-center gap-2">
                <span class="w-1.5 h-1.5 rounded-full bg-clay"></span>
                {{ t('order.colSpecsTitle') }}
              </h3>
            </div>
            <div class="flex-1 flex flex-col bg-cream/60 rounded border border-clay/60 p-4 space-y-2.5 text-xs text-charcoal">
              <div v-if="orderJobId" class="flex items-center gap-3 pb-2.5 border-b border-clay/40">
                <OrderModelThumb
                  :job-id="orderJobId"
                  :title="displayFilename"
                  :subtitle="`${displayWeight} · ${displayEstimatedTime}`"
                  size="sm"
                  :build-volume="orderBuildVolume"
                  :filament-color="orderFilamentColor"
                  @open="gcodeModalOpen = true"
                />
                <div class="min-w-0 flex-1 space-y-1">
                  <div class="text-[11px] text-light-gray tracking-wide">{{ t('order.labelFilename') }}</div>
                  <div class="font-mono font-medium truncate">{{ displayFilename }}</div>
                  <button
                    type="button"
                    @click="gcodeModalOpen = true"
                    class="inline-flex items-center gap-1 text-[11px] text-terracotta hover:text-copper underline underline-offset-2 cursor-pointer"
                  >
                    {{ t('order.view3dPreviewBtn') }}
                  </button>
                </div>
              </div>
              <div v-else class="min-w-0">
                <span class="text-light-gray tracking-wide">{{ t('order.labelFilenameColon') }}</span>
                <span class="font-mono ml-1 font-medium break-all">{{ displayFilename }}</span>
              </div>
              <div>
                <span class="text-light-gray tracking-wide">{{ t('order.labelMaterial') }}</span>
                <span class="ml-1 inline-flex items-center gap-1.5 text-charcoal font-medium">
                  <span
                    v-if="orderFilamentColor"
                    class="w-2.5 h-2.5 rounded-full border border-charcoal/20 shrink-0"
                    :style="{ backgroundColor: orderFilamentColor }"
                  ></span>
                  <span>{{ displayMaterial }}</span>
                </span>
              </div>
              <div>
                <span class="text-light-gray tracking-wide">{{ t('order.labelLayerHeight') }}</span>
                <span class="ml-1">{{ displayLayerHeight }}</span>
              </div>
              <div>
                <span class="text-light-gray tracking-wide">{{ t('order.labelInfill') }}</span>
                <span class="ml-1">{{ displayInfill }}</span>
              </div>
              <div class="mt-auto pt-2 border-t border-clay/40 flex flex-wrap justify-between gap-2 text-[11px] text-warm-gray">
                <span>{{ t('order.labelNetWeight') }} {{ displayWeight }}</span>
                <span>{{ t('order.labelPrintTime') }} {{ displayEstimatedTime }}</span>
              </div>
            </div>
          </div>

          <!-- 3. Pricing & Payment Breakdown -->
          <div class="flex flex-col gap-4 min-w-0">
            <div class="min-h-5 flex items-center justify-between gap-2">
              <h3 class="text-xs tracking-[0.15em] uppercase text-warm-gray font-medium flex items-center gap-2">
                <span class="w-1.5 h-1.5 rounded-full bg-clay"></span>
                {{ t('order.colPricingTitle') }}
              </h3>
            </div>
            <div class="flex-1 flex flex-col bg-cream/60 rounded border border-clay/60 p-4 text-xs space-y-2.5">
              <div class="flex items-center justify-between text-warm-gray">
                <span>{{ t('order.labelMaterialCost') }}</span>
                <span class="text-charcoal font-medium">{{ displayMaterialCost != null ? `NT$ ${displayMaterialCost}` : '—' }}</span>
              </div>
              <div class="flex items-center justify-between text-warm-gray">
                <span>{{ t('order.labelShippingCost') }}</span>
                <span class="text-charcoal font-medium">{{ displayShippingCost != null ? `NT$ ${displayShippingCost}` : '—' }}</span>
              </div>
              <div v-if="displayDiscount > 0" class="flex items-center justify-between text-sage">
                <span>{{ t('order.labelPromoDiscount') }}{{ displayCouponCode ? ` (${displayCouponCode})` : '' }}</span>
                <span class="font-medium">- NT$ {{ displayDiscount }}</span>
              </div>

              <div class="mt-auto pt-3 border-t border-clay/60 flex items-baseline justify-between">
                <span class="font-body text-charcoal font-medium tracking-wide">{{ t('order.labelOrderTotal') }}</span>
                <div class="text-right">
                  <span class="font-heading text-2xl text-terracotta font-medium tracking-tight">
                    {{ displayTotal != null ? `NT$ ${displayTotal}` : '—' }}
                  </span>
                </div>
              </div>

              <div class="pt-2 flex items-center justify-between text-[11px] text-light-gray">
                <span>{{ displayPaymentMethod }}</span>
                <span class="inline-flex items-center gap-1 text-sage font-medium">
                  <svg class="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <polyline points="20 6 9 17 4 12" />
                  </svg>
                  {{ displayPaymentStatus }}
                </span>
              </div>
            </div>
          </div>
        </div>

        <!-- Shipping & Support Note -->
        <div class="mt-8 pt-6 border-t border-clay/60 flex flex-col sm:flex-row items-center justify-between gap-4 text-xs text-warm-gray font-light">
          <div class="flex items-center gap-2">
            <span class="w-2 h-2 rounded-full bg-clay"></span>
            <span>{{ t('order.packingFooterNote') }}</span>
          </div>
          <p class="text-light-gray text-[11px]">
            {{ t('order.supportFooterPrefix') }}
            <router-link to="/contact" class="underline underline-offset-2 hover:text-terracotta transition-colors">{{ t('order.supportFooterLink') }}</router-link>
            {{ t('order.supportFooterSuffix') }}
          </p>
        </div>
      </div>
      </template>
    </div>

    <!-- 訂單 3D 切片過程互動預覽彈窗 -->
    <OrderGcodeModal
      :open="gcodeModalOpen"
      :job-id="orderJobId"
      :title="orderData?.id || route.params.id || displayFilename"
      :subtitle="`${displayFilename} · ${displayWeight} · ${displayEstimatedTime}`"
      :build-volume="orderBuildVolume"
      :filament-color="orderFilamentColor"
      @close="gcodeModalOpen = false"
    />
  </div>
</template>
