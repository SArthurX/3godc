/**
 * 共用 JSON Response 建立器
 */
export function jsonResponse(data, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      'Content-Type': 'application/json; charset=utf-8',
      'Access-Control-Allow-Origin': '*',
      ...extraHeaders,
    },
  })
}

/**
 * 統一組裝切片試算回傳格式（供 D1 快取、R2 快取與 Cloud Run 即時結果共用）
 */
export function buildSliceEstimatePayload({
  weightG,
  timeSec,
  timeHuman,
  nozzleTarget = 205,
  bedTarget = 60,
  materialCost,
  shippingCost = 60,
  totalPrice,
  jobId,
  remoteJobId = null,
  filename,
  orientation,
  strength = 'standard',
  printerId = null,
  profileId = null,
  filamentSlot = null,
  sourceModels = [],
}) {
  return {
    model_weight_g: weightG,
    estimated_print_time_sec: timeSec,
    estimated_print_time_human: timeHuman,
    nozzle_target: nozzleTarget,
    bed_target: bedTarget,
    material_cost: materialCost,
    shipping_cost: shippingCost,
    total_price: totalPrice,
    is_mock: false,
    warnings: [],
    job_id: jobId,
    remote_job_id: remoteJobId,
    stl_filename: filename,
    gcode_filename: `${jobId}.gcode`,
    orientation,
    strength,
    printer_id: printerId || null,
    profile_id: profileId || null,
    filament_slot: filamentSlot !== null && filamentSlot !== undefined ? filamentSlot : null,
    source_models: Array.isArray(sourceModels) ? sourceModels : [],
  }
}

/**
 * 背景非同步任務派發（支援 Cloudflare ctx.waitUntil）
 */
export function runBackground(ctx, taskFn) {
  if (ctx && typeof ctx.waitUntil === 'function') {
    ctx.waitUntil(taskFn())
  } else {
    taskFn()
  }
}

/**
 * 將 ArrayBuffer 轉為十六進位 SHA-256 字串
 */
export async function sha256Hex(buffer) {
  const hashBuf = await crypto.subtle.digest('SHA-256', buffer)
  return Array.from(new Uint8Array(hashBuf))
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('')
}

