import { reactive } from 'vue'

// ── 價目表與運費設定（由後端 /api/v1/site-config 動態同步） ──
export const pricingInfo = reactive({
  pricePerGram: 3, // 每克單價 (NT$/g)
  pricePerHour: 30, // 機台工時費 (NT$/小時，30 = NT$ 0.5/分鐘；0 = 不計時)
  minPrintFee: 80, // 最低起印費 (NT$)
  shippingFee: 60, // 店到店標準運費 (NT$)
  cvsShippingFee: 60,
  freeShippingThreshold: 0, // 滿額免運門檻 (0 = 不啟用)
  material: '',
})

// ── 聯絡資訊（由後端 /api/v1/site-config 動態同步） ──
export const contactInfo = reactive({
  email: import.meta.env.VITE_CONTACT_EMAIL || '',
  phone: import.meta.env.VITE_CONTACT_PHONE || '',
  hours: '',
  location: '',
})

// ── 當前啟用 3MF 切片機台與材質規格 ──
export const slicerConfig = reactive({
  configured: false,
  activeProfileId: '',
  configHash: '',
  machineName: '',
  processName: '',
  filamentName: '',
  filamentType: '',
  filamentColor: '',
  filamentVendor: '',
  layerHeight: null,
  infillDensity: '',
  nozzleDiameter: null,
  nozzleTarget: null,
  bedTarget: null,
  buildVolume: null,
})

// ── 攝影機方向與 WebSocket 端點 ──
export const cameraConfig = reactive({
  flipVertical: true,
  mirrorHorizontal: false,
  wsBaseUrl: '',
})

// ── 金流／物流公開旗標 ──
export const commerceConfig = reactive({
  paymentProvider: 'none',
  logisticsProvider: 'mock',
  ecpayTestMode: true,
  ecpayPaymentMethods: 'Credit',
})

// ── 商店公告與操作限制 ──
export const siteMeta = reactive({
  announcement: '',
  maxUploadSizeMb: 50,
  sliceTimeoutSec: 120,
})

export function formatPricePerMinute(pricePerHour) {
  const n = Number(pricePerHour || 0)
  if (!Number.isFinite(n) || n <= 0) return '0'
  return String(Number((n / 60).toFixed(2)))
}

export function calculateOrderShipping(materialCost) {
  const baseShip = pricingInfo.cvsShippingFee
  const threshold = Number(pricingInfo.freeShippingThreshold || 0)
  const freeShippingApplied = threshold > 0 && Number(materialCost || 0) >= threshold
  return {
    shippingFee: freeShippingApplied ? 0 : baseShip,
    baseShippingFee: baseShip,
    craftHandlingFee: 0,
    freeShippingApplied,
  }
}

export function applySiteConfigPayload(data) {
  if (!data || typeof data !== 'object') return

  if (data.email) contactInfo.email = data.email
  if (data.phone) contactInfo.phone = data.phone
  if (typeof data.hours === 'string' && data.hours) contactInfo.hours = data.hours
  if (typeof data.location === 'string' && data.location) contactInfo.location = data.location
  if (typeof data.announcement === 'string') siteMeta.announcement = data.announcement

  if (typeof data.ws_base_url === 'string') {
    cameraConfig.wsBaseUrl = data.ws_base_url.trim().replace(/\/+$/, '')
  }

  if (data.camera && typeof data.camera === 'object') {
    if (typeof data.camera.flip_vertical === 'boolean') {
      cameraConfig.flipVertical = data.camera.flip_vertical
    }
    if (typeof data.camera.mirror_horizontal === 'boolean') {
      cameraConfig.mirrorHorizontal = data.camera.mirror_horizontal
    }
  }

  if (data.pricing && typeof data.pricing === 'object') {
    const p = data.pricing
    if (Number.isFinite(Number(p.price_per_gram))) pricingInfo.pricePerGram = Number(p.price_per_gram)
    if (p.price_per_hour !== undefined && p.price_per_hour !== null && Number.isFinite(Number(p.price_per_hour))) {
      pricingInfo.pricePerHour = Math.max(0, Number(p.price_per_hour))
    }
    if (Number.isFinite(Number(p.min_print_fee))) pricingInfo.minPrintFee = Number(p.min_print_fee)
    const cvs = p.cvs_shipping_fee ?? p.shipping_fee
    if (Number.isFinite(Number(cvs))) {
      pricingInfo.cvsShippingFee = Number(cvs)
      pricingInfo.shippingFee = Number(cvs)
    }
    if (Number.isFinite(Number(p.free_shipping_threshold))) {
      pricingInfo.freeShippingThreshold = Number(p.free_shipping_threshold)
    }
  }

  if (data.commerce && typeof data.commerce === 'object') {
    if (data.commerce.payment_provider) commerceConfig.paymentProvider = data.commerce.payment_provider
    if (data.commerce.logistics_provider) commerceConfig.logisticsProvider = data.commerce.logistics_provider
    if (typeof data.commerce.ecpay_test_mode === 'boolean') {
      commerceConfig.ecpayTestMode = data.commerce.ecpay_test_mode
    }
    if (data.commerce.ecpay_payment_methods) {
      commerceConfig.ecpayPaymentMethods = data.commerce.ecpay_payment_methods
    }
  }

  if (data.slicer && typeof data.slicer === 'object') {
    const s = data.slicer
    slicerConfig.configured = Boolean(s.configured)
    slicerConfig.activeProfileId = s.active_profile_id || ''
    slicerConfig.configHash = s.config_hash || ''
    slicerConfig.machineName = s.machine_name || ''
    slicerConfig.processName = s.process_name || ''
    slicerConfig.filamentName = s.filament_name || ''
    slicerConfig.filamentType = s.filament_type || ''
    slicerConfig.filamentColor = s.filament_color || ''
    slicerConfig.filamentVendor = s.filament_vendor || ''

    if (s.filament_name) {
      pricingInfo.material = s.filament_type && !s.filament_name.includes(s.filament_type)
        ? `${s.filament_type} · ${s.filament_name}`
        : s.filament_name
    } else if (s.filament_type) {
      pricingInfo.material = s.filament_type
    } else {
      pricingInfo.material = ''
    }

    slicerConfig.layerHeight = Number.isFinite(Number(s.layer_height)) && s.layer_height !== null
      ? Number(s.layer_height)
      : null
    slicerConfig.infillDensity = s.infill_density ? String(s.infill_density) : ''
    slicerConfig.nozzleDiameter = Number.isFinite(Number(s.nozzle_diameter)) && s.nozzle_diameter !== null
      ? Number(s.nozzle_diameter)
      : null
    slicerConfig.nozzleTarget = Number.isFinite(Number(s.nozzle_target)) && s.nozzle_target !== null
      ? Number(s.nozzle_target)
      : null
    slicerConfig.bedTarget = Number.isFinite(Number(s.bed_target)) && s.bed_target !== null
      ? Number(s.bed_target)
      : null

    if (
      s.build_volume &&
      Number.isFinite(Number(s.build_volume.x)) &&
      Number.isFinite(Number(s.build_volume.y)) &&
      Number.isFinite(Number(s.build_volume.z)) &&
      Number(s.build_volume.x) > 0 &&
      Number(s.build_volume.y) > 0 &&
      Number(s.build_volume.z) > 0
    ) {
      slicerConfig.buildVolume = {
        x: Number(s.build_volume.x),
        y: Number(s.build_volume.y),
        z: Number(s.build_volume.z),
      }
    } else {
      slicerConfig.buildVolume = null
    }
  }

  if (data.operations && typeof data.operations === 'object') {
    if (Number.isFinite(Number(data.operations.max_upload_size_mb))) {
      siteMeta.maxUploadSizeMb = Number(data.operations.max_upload_size_mb)
    }
    if (Number.isFinite(Number(data.operations.slice_timeout_sec))) {
      siteMeta.sliceTimeoutSec = Number(data.operations.slice_timeout_sec)
    }
  }
}

let inFlightPromise = null
let fetched = false

export async function loadSiteConfig(force = false) {
  if (fetched && !force) return
  if (inFlightPromise && !force) return inFlightPromise

  inFlightPromise = (async () => {
    try {
      const url = force ? `/api/v1/site-config?_t=${Date.now()}` : '/api/v1/site-config'
      const resp = await fetch(url, force ? { cache: 'no-store' } : undefined)
      if (!resp.ok) return
      const data = await resp.json()
      applySiteConfigPayload(data)
      fetched = true
    } catch (_) {
    } finally {
      inFlightPromise = null
    }
  })()

  return inFlightPromise
}
