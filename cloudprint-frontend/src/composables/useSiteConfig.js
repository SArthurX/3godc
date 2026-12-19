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
  lineUrl: import.meta.env.VITE_CONTACT_LINE_URL || '',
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
  materialDisplayName: '',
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

// ── 已啟用之公開列印機台清單（向下相容保留） ──
export const availablePrinters = reactive([])

// ── 對外公開之材質／顏色目錄（不揭露機台型號，由後端自動派工） ──
export const availableMaterials = reactive([])

// ── 全站機台即時閒置／排隊摘要 ──
export const fleetStatus = reactive({
  totalEnabled: 0,
  idleCount: 0,
  busyCount: 0,
  queuedOrders: 0,
})

function normalizeBuildVolume(bv) {
  if (
    bv &&
    Number.isFinite(Number(bv.x)) &&
    Number.isFinite(Number(bv.y)) &&
    Number.isFinite(Number(bv.z)) &&
    Number(bv.x) > 0 &&
    Number(bv.y) > 0 &&
    Number(bv.z) > 0
  ) {
    return {
      x: Number(bv.x),
      y: Number(bv.y),
      z: Number(bv.z),
    }
  }
  return null
}

function normalizeNullableNumber(val) {
  return val !== undefined && val !== null && val !== '' && Number.isFinite(Number(val))
    ? Number(val)
    : null
}

function normalizeFilamentSlot(raw, fallbackIdx = 0) {
  if (!raw || typeof raw !== 'object') return null
  const slot = Number.isInteger(Number(raw.slot)) ? Number(raw.slot) : fallbackIdx
  const label = String(raw.label || `A${slot + 1}`).trim()
  const displayName = String(raw.displayName ?? raw.display_name ?? '').trim()
  const filamentType = String(raw.filamentType ?? raw.filament_type ?? '').trim()
  const filamentName = String(raw.filamentName ?? raw.filament_name ?? '').trim()
  const filamentColor = String(raw.filamentColor ?? raw.filament_color ?? '').trim()
  const nozzleTarget = normalizeNullableNumber(raw.nozzleTarget ?? raw.nozzle_target)
  const bedTarget = normalizeNullableNumber(raw.bedTarget ?? raw.bed_target)
  return {
    slot,
    label,
    displayName,
    filamentType,
    filamentName,
    filamentColor,
    nozzleTarget,
    bedTarget,
    display_name: displayName,
    filament_type: filamentType,
    filament_name: filamentName,
    filament_color: filamentColor,
    nozzle_target: nozzleTarget,
    bed_target: bedTarget,
  }
}

export function formatSlotDisplayLabel(slotObj) {
  if (!slotObj) return ''
  const custom = String(slotObj.displayName ?? slotObj.display_name ?? '').trim()
  if (custom) return custom
  const fType = String(slotObj.filamentType ?? slotObj.filament_type ?? '').trim()
  const fName = String(slotObj.filamentName ?? slotObj.filament_name ?? '').trim()
  // 去掉 @機型 後綴，讓前台簡潔乾淨
  const cleanedName = fName.replace(/\s*@.*$/, '').trim()
  if (cleanedName) return cleanedName
  return fType || slotObj.label || ''
}

function normalizeMaterialCandidate(raw) {
  if (!raw || typeof raw !== 'object') return null
  const rawSlot = raw.filamentSlot ?? raw.filament_slot
  const filamentSlot =
    rawSlot !== undefined && rawSlot !== null && rawSlot !== '' && Number.isInteger(Number(rawSlot))
      ? Number(rawSlot)
      : null
  return {
    printerId: String(raw.printerId ?? raw.printer_id ?? '').trim(),
    profileId: String(raw.profileId ?? raw.profile_id ?? '').trim(),
    configHash: String(raw.configHash ?? raw.config_hash ?? '').trim(),
    filamentSlot,
    buildVolume: normalizeBuildVolume(raw.buildVolume ?? raw.build_volume),
    layerHeight: normalizeNullableNumber(raw.layerHeight ?? raw.layer_height),
    infillDensity: String(raw.infillDensity ?? raw.infill_density ?? '').trim(),
    isIdle: Boolean(raw.isIdle ?? raw.is_idle),
    queueCount: Math.max(0, Number(raw.queueCount ?? raw.queue_count ?? 0) || 0),
    isDefault: Boolean(raw.isDefault ?? raw.is_default),
  }
}

function normalizePublicMaterial(raw) {
  if (!raw || typeof raw !== 'object') return null
  const key = String(raw.key || '').trim()
  if (!key) return null
  const candidates = Array.isArray(raw.candidates)
    ? raw.candidates.map(normalizeMaterialCandidate).filter(Boolean)
    : []
  return {
    key,
    label: String(raw.label || '標準線材').trim(),
    filamentType: String(raw.filamentType ?? raw.filament_type ?? '').trim(),
    color: String(raw.color || '').trim(),
    maxBuildVolume: normalizeBuildVolume(raw.maxBuildVolume ?? raw.max_build_volume),
    idleCount: Math.max(0, Number(raw.idleCount ?? raw.idle_count ?? 0) || 0),
    printerCount: Math.max(0, Number(raw.printerCount ?? raw.printer_count ?? candidates.length) || 0),
    candidates,
  }
}

function normalizePublicPrinter(raw) {
  if (!raw || typeof raw !== 'object') return null
  const id = String(raw.id || '').trim()
  if (!id) return null
  const enabled = raw.enabled !== false
  const isDefault = Boolean(raw.isDefault ?? raw.is_default)
  const profileId = String(raw.profileId ?? raw.profile_id ?? '').trim()
  const configHash = String(raw.configHash ?? raw.config_hash ?? '').trim()
  const materialLabel = String(raw.materialLabel ?? raw.material_label ?? '').trim()
  const filamentType = String(raw.filamentType ?? raw.filament_type ?? '').trim()
  const filamentName = String(raw.filamentName ?? raw.filament_name ?? '').trim()
  const filamentColor = String(raw.filamentColor ?? raw.filament_color ?? '').trim()
  const rawSlots = Array.isArray(raw.filamentSlots ?? raw.filament_slots)
    ? raw.filamentSlots ?? raw.filament_slots
    : []
  const filamentSlots = rawSlots.map((s, idx) => normalizeFilamentSlot(s, idx)).filter(Boolean)
  const layerHeight = normalizeNullableNumber(raw.layerHeight ?? raw.layer_height)
  const infillDensity = String(raw.infillDensity ?? raw.infill_density ?? '').trim()
  const nozzleDiameter = normalizeNullableNumber(raw.nozzleDiameter ?? raw.nozzle_diameter)
  const nozzleTarget = normalizeNullableNumber(raw.nozzleTarget ?? raw.nozzle_target)
  const bedTarget = normalizeNullableNumber(raw.bedTarget ?? raw.bed_target)
  const buildVolume = normalizeBuildVolume(raw.buildVolume ?? raw.build_volume)

  return {
    id,
    name: String(raw.name || id).trim(),
    driver: String(raw.driver || '').trim(),
    enabled,
    isDefault,
    profileId,
    configHash,
    materialLabel,
    filamentType,
    filamentName,
    filamentColor,
    filamentSlots,
    layerHeight,
    infillDensity,
    nozzleDiameter,
    nozzleTarget,
    bedTarget,
    buildVolume,
    // snake_case safety aliases
    is_default: isDefault,
    profile_id: profileId,
    config_hash: configHash,
    material_label: materialLabel,
    filament_type: filamentType,
    filament_name: filamentName,
    filament_color: filamentColor,
    filament_slots: filamentSlots,
    layer_height: layerHeight,
    infill_density: infillDensity,
    nozzle_diameter: nozzleDiameter,
    nozzle_target: nozzleTarget,
    bed_target: bedTarget,
    build_volume: buildVolume,
  }
}

/**
 * 格式化對外顯示之線材名稱（避免暴露線材廠牌或機型）
 * 優先順序：機台專屬 materialLabel -> 全站自訂 materialDisplayName -> filamentType（filamentName）
 */
export function formatPublicMaterialLabel({
  materialLabel,
  materialDisplayName,
  filamentType,
  filamentName,
  material_label,
  material_display_name,
  filament_type,
  filament_name,
} = {}) {
  const customPrinterLabel = String(materialLabel ?? material_label ?? '').trim()
  if (customPrinterLabel) return customPrinterLabel

  const customSiteLabel = String(materialDisplayName ?? material_display_name ?? '').trim()
  if (customSiteLabel) return customSiteLabel

  const typeText = String(filamentType ?? filament_type ?? '').trim()
  const nameText = String(filamentName ?? filament_name ?? '').trim()

  if (typeText && nameText) {
    if (nameText.toLowerCase().startsWith(typeText.toLowerCase())) {
      return nameText
    }
    return `${typeText}（${nameText}）`
  }
  return nameText || typeText || ''
}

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
  if (data.line_url !== undefined) contactInfo.lineUrl = String(data.line_url || '').trim()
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
    slicerConfig.materialDisplayName = String(s.material_display_name || '').trim()
    slicerConfig.filamentName = s.filament_name || ''
    slicerConfig.filamentType = s.filament_type || ''
    slicerConfig.filamentColor = s.filament_color || ''
    slicerConfig.filamentVendor = s.filament_vendor || ''

    pricingInfo.material = formatPublicMaterialLabel({
      materialDisplayName: slicerConfig.materialDisplayName,
      filamentType: s.filament_type,
      filamentName: s.filament_name,
    })

    slicerConfig.layerHeight = normalizeNullableNumber(s.layer_height)
    slicerConfig.infillDensity = s.infill_density ? String(s.infill_density) : ''
    slicerConfig.nozzleDiameter = normalizeNullableNumber(s.nozzle_diameter)
    slicerConfig.nozzleTarget = normalizeNullableNumber(s.nozzle_target)
    slicerConfig.bedTarget = normalizeNullableNumber(s.bed_target)
    slicerConfig.buildVolume = normalizeBuildVolume(s.build_volume)
  }

  if (Array.isArray(data.printers)) {
    const normalized = data.printers.map(normalizePublicPrinter).filter(Boolean)
    availablePrinters.splice(0, availablePrinters.length, ...normalized)
  }

  if (Array.isArray(data.materials)) {
    const normalizedMats = data.materials.map(normalizePublicMaterial).filter(Boolean)
    availableMaterials.splice(0, availableMaterials.length, ...normalizedMats)
  } else if (availablePrinters.length > 0 || slicerConfig.configured) {
    // 向下相容舊版後端尚未回傳 materials 欄位時的平滑降級
    const enabled = availablePrinters.filter((p) => p.enabled !== false)
    const fallbackMats = []
    for (const p of enabled) {
      if (p.filamentSlots && p.filamentSlots.length > 1) {
        for (const s of p.filamentSlots) {
          fallbackMats.push({
            key: `fallback_${p.id}_s${s.slot}`,
            label: formatSlotDisplayLabel(s) || '標準線材',
            filamentType: s.filamentType || p.filamentType || '',
            color: s.filamentColor || p.filamentColor || '',
            maxBuildVolume: p.buildVolume,
            idleCount: 1,
            printerCount: 1,
            candidates: [{
              printerId: p.id,
              profileId: p.profileId,
              configHash: p.configHash,
              filamentSlot: s.slot,
              buildVolume: p.buildVolume,
              layerHeight: p.layerHeight,
              infillDensity: p.infillDensity,
              isIdle: true,
              queueCount: 0,
              isDefault: p.isDefault,
            }],
          })
        }
      } else {
        fallbackMats.push({
          key: `fallback_${p.id}`,
          label:
            formatPublicMaterialLabel({
              materialLabel: p.materialLabel,
              materialDisplayName: enabled.length <= 1 ? slicerConfig.materialDisplayName : '',
              filamentType: p.filamentType,
              filamentName: p.filamentName,
            }) || '標準線材',
          filamentType: p.filamentType || '',
          color: p.filamentColor || '',
          maxBuildVolume: p.buildVolume,
          idleCount: 1,
          printerCount: 1,
          candidates: [{
            printerId: p.id,
            profileId: p.profileId,
            configHash: p.configHash,
            filamentSlot: null,
            buildVolume: p.buildVolume,
            layerHeight: p.layerHeight,
            infillDensity: p.infillDensity,
            isIdle: true,
            queueCount: 0,
            isDefault: p.isDefault,
          }],
        })
      }
    }
    availableMaterials.splice(0, availableMaterials.length, ...fallbackMats)
  }

  if (data.fleet_status && typeof data.fleet_status === 'object') {
    fleetStatus.totalEnabled = Math.max(0, Number(data.fleet_status.total_enabled ?? 0) || 0)
    fleetStatus.idleCount = Math.max(0, Number(data.fleet_status.idle_count ?? 0) || 0)
    fleetStatus.busyCount = Math.max(0, Number(data.fleet_status.busy_count ?? 0) || 0)
    fleetStatus.queuedOrders = Math.max(0, Number(data.fleet_status.queued_orders ?? 0) || 0)
  } else {
    const enabledCount = availablePrinters.filter((p) => p.enabled !== false).length
    fleetStatus.totalEnabled = enabledCount
    fleetStatus.idleCount = enabledCount
    fleetStatus.busyCount = 0
    fleetStatus.queuedOrders = 0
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
