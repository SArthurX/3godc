import { reactive } from 'vue'

// ── 價目表與運費設定（由後端 /api/v1/site-config 動態同步） ──
export const pricingInfo = reactive({
  pricePerGram: 3, // 每克單價 (NT$/g)
  minPrintFee: 80, // 最低起印費 (NT$)
  shippingFee: 60, // 店到店標準運費 (NT$)
  cvsShippingFee: 60,
  myshipShippingFee: 38,
  myshipCraftFee: 20,
  freeShippingThreshold: 0, // 滿額免運門檻 (0 = 不啟用)
  material: 'PLA 工藝線材',
})

// ── 聯絡資訊 ──
export const contactInfo = reactive({
  email: import.meta.env.VITE_CONTACT_EMAIL || '',
  phone: import.meta.env.VITE_CONTACT_PHONE || '',
  hours: '週一至週五 10:00 – 18:00',
  location: '台灣・台北市',
})

// ── 當前啟用 3MF 切片機台與材質規格 ──
export const slicerConfig = reactive({
  activeProfileId: '',
  configHash: '',
  machineName: 'Creality Ender-3 V3 KE',
  processName: '',
  filamentName: 'PLA 工藝線材',
  filamentType: 'PLA',
  filamentColor: '',
  filamentVendor: '',
  layerHeight: 0.2,
  infillDensity: '15%',
  nozzleDiameter: 0.4,
  nozzleTarget: 215,
  bedTarget: 60,
  buildVolume: { x: 220, y: 220, z: 240 },
})

// ── 攝影機方向 ──
export const cameraConfig = reactive({
  flipVertical: true,
  mirrorHorizontal: false,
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

export function calculateOrderShipping(materialCost, shippingMethod = 'cvs') {
  const isMyship = shippingMethod === 'myship'
  const baseShip = isMyship ? pricingInfo.myshipShippingFee : pricingInfo.cvsShippingFee
  const threshold = Number(pricingInfo.freeShippingThreshold || 0)
  const freeShippingApplied = threshold > 0 && Number(materialCost || 0) >= threshold
  return {
    shippingFee: freeShippingApplied ? 0 : baseShip,
    baseShippingFee: baseShip,
    craftHandlingFee: isMyship ? pricingInfo.myshipCraftFee : 0,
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
    if (Number.isFinite(Number(p.min_print_fee))) pricingInfo.minPrintFee = Number(p.min_print_fee)
    const cvs = p.cvs_shipping_fee ?? p.shipping_fee
    if (Number.isFinite(Number(cvs))) {
      pricingInfo.cvsShippingFee = Number(cvs)
      pricingInfo.shippingFee = Number(cvs)
    }
    if (Number.isFinite(Number(p.myship_shipping_fee))) pricingInfo.myshipShippingFee = Number(p.myship_shipping_fee)
    if (Number.isFinite(Number(p.myship_craft_fee))) pricingInfo.myshipCraftFee = Number(p.myship_craft_fee)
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
    if (s.active_profile_id !== undefined) slicerConfig.activeProfileId = s.active_profile_id || ''
    if (s.config_hash !== undefined) slicerConfig.configHash = s.config_hash || ''
    if (s.machine_name) slicerConfig.machineName = s.machine_name
    if (s.process_name !== undefined) slicerConfig.processName = s.process_name || ''
    if (s.filament_name) {
      slicerConfig.filamentName = s.filament_name
      pricingInfo.material = s.filament_type && !s.filament_name.includes(s.filament_type)
        ? `${s.filament_type} · ${s.filament_name}`
        : s.filament_name
    }
    if (s.filament_type) slicerConfig.filamentType = s.filament_type
    if (s.filament_color !== undefined) slicerConfig.filamentColor = s.filament_color || ''
    if (s.filament_vendor !== undefined) slicerConfig.filamentVendor = s.filament_vendor || ''
    if (Number.isFinite(Number(s.layer_height))) slicerConfig.layerHeight = Number(s.layer_height)
    if (s.infill_density) slicerConfig.infillDensity = String(s.infill_density)
    if (Number.isFinite(Number(s.nozzle_diameter))) slicerConfig.nozzleDiameter = Number(s.nozzle_diameter)
    if (Number.isFinite(Number(s.nozzle_target))) slicerConfig.nozzleTarget = Number(s.nozzle_target)
    if (Number.isFinite(Number(s.bed_target))) slicerConfig.bedTarget = Number(s.bed_target)
    if (s.build_volume && Number.isFinite(Number(s.build_volume.x))) {
      slicerConfig.buildVolume = {
        x: Number(s.build_volume.x) || 220,
        y: Number(s.build_volume.y) || 220,
        z: Number(s.build_volume.z) || 240,
      }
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
