import { jsonResponse, buildSliceEstimatePayload, runBackground, sha256Hex } from './utils.js'
import { checkAndRecordSliceQuota } from './rateLimit.js'
import { handleBackendProxy } from './proxy.js'

const MAX_EDGE_SLICE_BYTES = 25 * 1024 * 1024

function scheduleRecordSliceStat(request, env, ctx, payload) {
  if (!env.TUNNEL_BACKEND_URL || !env.ORCA_API_KEY) {
    return
  }
  const clientIp =
    request.headers.get('CF-Connecting-IP') ||
    request.headers.get('X-Forwarded-For')?.split(',')[0]?.trim() ||
    ''
  runBackground(ctx, async () => {
    try {
      const targetUrl = new URL('/api/v1/internal/slice-stats/record', env.TUNNEL_BACKEND_URL)
      const headers = {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${env.ORCA_API_KEY}`,
      }
      if (env.CF_ACCESS_CLIENT_ID && env.CF_ACCESS_CLIENT_SECRET) {
        headers['CF-Access-Client-Id'] = env.CF_ACCESS_CLIENT_ID
        headers['CF-Access-Client-Secret'] = env.CF_ACCESS_CLIENT_SECRET
      }
      await fetch(targetUrl.toString(), {
        method: 'POST',
        headers,
        body: JSON.stringify({
          ...payload,
          client_ip: clientIp || null,
        }),
        signal: AbortSignal.timeout(4000),
      })
    } catch (_) {}
  })
}

function scheduleSaveSourceModelsToR2(env, ctx, parsedItems) {
  if (!env.R2_STORAGE || !Array.isArray(parsedItems) || parsedItems.length === 0) {
    return
  }
  runBackground(ctx, async () => {
    try {
      for (const item of parsedItems) {
        const ext = item.name.toLowerCase().endsWith('.3mf') ? '3mf' : 'stl'
        const stlKey = `models/${item.partHash}.${ext}`
        const exists = await env.R2_STORAGE.head(stlKey)
        if (!exists) {
          await env.R2_STORAGE.put(stlKey, item.buffer, {
            httpMetadata: { contentType: 'application/octet-stream' },
            customMetadata: { originalFilename: encodeURIComponent(item.name) },
          })
          console.log(`[R2] 原始模型 ${stlKey} 已成功保存至 R2`)
        }
      }
    } catch (err) {
      console.warn('[R2 STL Save Error]:', err)
    }
  })
}

function buildFallbackRequest(request, formData) {
  const headers = new Headers(request.headers)
  headers.delete('content-type')
  headers.delete('content-length')
  return new Request(request.url, {
    method: request.method,
    headers,
    body: formData,
  })
}

let cachedRuntimeCfg = null
let lastRuntimeFetch = 0

function computeDynamicPricing(weightG, timeSec, pricingCfg, env) {
  const pricePerGram = Number(pricingCfg?.price_per_gram ?? env.PRICE_PER_GRAM) || 3
  const rawPerHour = pricingCfg?.price_per_hour ?? env.PRICE_PER_HOUR
  const pricePerHour =
    rawPerHour !== undefined && rawPerHour !== null && rawPerHour !== '' && Number.isFinite(Number(rawPerHour))
      ? Math.max(0, Number(rawPerHour))
      : 30
  const minPrintFee = Number(pricingCfg?.min_print_fee ?? env.MIN_PRINT_FEE) || 80
  const baseShipping = Number(pricingCfg?.cvs_shipping_fee ?? pricingCfg?.shipping_fee ?? env.SHIPPING_FEE) || 60
  const freeThreshold = Number(pricingCfg?.free_shipping_threshold ?? 0) || 0

  const rawMaterial = Math.max(0, Number(weightG || 0)) * pricePerGram
  const rawTime = (Math.max(0, Number(timeSec || 0)) / 3600) * pricePerHour
  const materialCost = Math.max(minPrintFee, Math.ceil(rawMaterial + rawTime))
  const shippingCost = freeThreshold > 0 && materialCost >= freeThreshold ? 0 : baseShipping
  return {
    materialCost,
    shippingCost,
    totalPrice: materialCost + shippingCost,
  }
}

async function fetchProfileConfigHash(env, profileId) {
  if (!profileId || !env.REMOTE_SLICER_URL) return null
  try {
    const base = env.REMOTE_SLICER_URL.replace(/\/slice\/?$/, '')
    const endpoint = `${base}/config-hash?profile_id=${encodeURIComponent(profileId)}`
    const headers = env.ORCA_API_KEY ? { Authorization: `Bearer ${env.ORCA_API_KEY}` } : {}
    const resp = await fetch(endpoint, { headers, signal: AbortSignal.timeout(2000) })
    if (resp.ok) {
      const data = await resp.json()
      if (data?.config_hash) return data.config_hash
    }
  } catch (_) {}
  return null
}

async function getRuntimeContext(env) {
  const now = Date.now()
  if (cachedRuntimeCfg && now - lastRuntimeFetch < 15000) {
    return cachedRuntimeCfg
  }

  let profileId = null
  let configHash = null
  let pricing = null
  let maxUploadMb = 50
  let printers = []
  let materials = []

  if (env.TUNNEL_BACKEND_URL) {
    try {
      const cfgUrl = new URL('/api/v1/site-config', env.TUNNEL_BACKEND_URL)
      const headers = {}
      if (env.CF_ACCESS_CLIENT_ID && env.CF_ACCESS_CLIENT_SECRET) {
        headers['CF-Access-Client-Id'] = env.CF_ACCESS_CLIENT_ID
        headers['CF-Access-Client-Secret'] = env.CF_ACCESS_CLIENT_SECRET
      }
      const resp = await fetch(cfgUrl.toString(), { headers, signal: AbortSignal.timeout(2000) })
      if (resp.ok) {
        const data = await resp.json()
        profileId = data?.slicer?.active_profile_id || null
        configHash = data?.slicer?.config_hash || null
        pricing = data?.pricing || null
        if (Array.isArray(data?.printers)) {
          printers = data.printers
        }
        if (Array.isArray(data?.materials)) {
          materials = data.materials
        }
        if (Number(data?.operations?.max_upload_size_mb) > 0) {
          maxUploadMb = Number(data.operations.max_upload_size_mb)
        }
      }
    } catch (_) {}
  }

  if (!configHash && env.REMOTE_SLICER_URL) {
    try {
      const base = env.REMOTE_SLICER_URL.replace(/\/slice\/?$/, '')
      const suffix = profileId ? `?profile_id=${encodeURIComponent(profileId)}` : ''
      const endpoint = profileId ? `${base}/config-hash${suffix}` : `${base}/health`
      const headers = profileId && env.ORCA_API_KEY ? { Authorization: `Bearer ${env.ORCA_API_KEY}` } : {}
      const resp = await fetch(endpoint, { headers, signal: AbortSignal.timeout(2000) })
      if (resp.ok) {
        const data = await resp.json()
        if (data?.config_hash) {
          configHash = data.config_hash
          profileId = profileId || data.profile_id || data.active_profile_id || null
        }
      }
    } catch (_) {}
  }

  const next = { profileId, configHash, pricing, maxUploadMb, printers, materials }
  if (configHash || pricing || printers.length > 0 || materials.length > 0) {
    cachedRuntimeCfg = next
    lastRuntimeFetch = now
  }
  return next
}

/**
 * 3. 雲原生切片估價直連 (/api/v1/slice-estimate)
 * 若成功處理（命中快取、被限流或 Cloud Run 切片完成）回傳 Response；
 * 若發生例外需降級交由樹莓派處理則回傳 null。
 */
export async function handleSliceEstimate(request, env, ctx) {
  let formData = null
  try {
    formData = await request.formData()
    const uploadFiles = [...formData.getAll('files'), ...formData.getAll('file')].filter(
      (f) => f && typeof f.arrayBuffer === 'function'
    )
    if (uploadFiles.length === 0) {
      return jsonResponse({ error: 'INVALID_REQUEST', detail: '請上傳模型檔案 (file / files)' }, 400)
    }
    if (uploadFiles.length > 20) {
      return jsonResponse({ error: 'TOO_MANY_FILES', detail: '單次同盤列印最多支援 20 件模型，請分批上傳。' }, 422)
    }
    const runtimeCtx = await getRuntimeContext(env)
    const runtimeLimitBytes = Math.min(MAX_EDGE_SLICE_BYTES, (runtimeCtx.maxUploadMb || 50) * 1024 * 1024)
    const totalDeclaredSize = uploadFiles.reduce((acc, f) => acc + (typeof f.size === 'number' ? f.size : 0), 0)
    if (totalDeclaredSize > runtimeLimitBytes) {
      return jsonResponse(
        { error: 'FILE_TOO_LARGE', detail: `上傳模型總大小超過目前限制 (${runtimeCtx.maxUploadMb || 25}MB)` },
        413
      )
    }

    const VALID_ORIENTATIONS = ['original', 'ground_largest', 'algorithm_best']
    let orientation = String(formData.get('orientation') || 'original')
    if (!VALID_ORIENTATIONS.includes(orientation)) {
      orientation = 'original'
    }

    const VALID_STRENGTHS = ['standard', 'durable', 'strong']
    let strength = String(formData.get('strength') || 'standard').trim().toLowerCase()
    if (!VALID_STRENGTHS.includes(strength)) {
      strength = 'standard'
    }
    const strengthSuffix = strength === 'standard' ? '' : `_${strength}`

    const rawScale = formData.get('scale')
    const parsedScale = rawScale === null || rawScale === '' ? 100.0 : Number(rawScale)
    if (!Number.isFinite(parsedScale) || parsedScale < 1.0 || parsedScale > 1000.0) {
      return jsonResponse({ error: 'INVALID_SCALE', detail: '縮放比例必須介於 1% 到 1000% 之間。' }, 422)
    }
    const scale = Math.round(parsedScale * 100) / 100

    let totalBytes = 0
    const parsedItems = []
    for (let i = 0; i < uploadFiles.length; i++) {
      const f = uploadFiles[i]
      const buf = await f.arrayBuffer()
      totalBytes += buf.byteLength
      if (totalBytes > MAX_EDGE_SLICE_BYTES) {
        return jsonResponse({ error: 'PAYLOAD_TOO_LARGE', detail: '上傳模型總大小超過 25MB 邊緣切片上限' }, 413)
      }
      const partHash = (await sha256Hex(buf)).slice(0, 16)
      parsedItems.push({
        file: f,
        buffer: buf,
        name: f.name || `model_${i}.stl`,
        partHash,
      })
    }

    const sourceModels = parsedItems.map((it) => {
      const ext = it.name.toLowerCase().endsWith('.3mf') ? '3mf' : 'stl'
      return {
        key: `${it.partHash}.${ext}`,
        r2_key: `models/${it.partHash}.${ext}`,
        filename: it.name,
      }
    })

    // 3.1 計算幾何特徵雜湊 (contentHash) 與命定性任務 ID (jobId)
    let contentHash = parsedItems[0].partHash
    if (parsedItems.length > 1) {
      parsedItems.sort((a, b) => a.partHash.localeCompare(b.partHash))
      const joinedHashes = new TextEncoder().encode(parsedItems.map((it) => it.partHash).join('_'))
      contentHash = (await sha256Hex(joinedHashes)).slice(0, 16)
    }

    const allNames = parsedItems.map((it) => it.name)
    const filename =
      allNames.length === 1
        ? allNames[0]
        : allNames.length === 2
          ? `${allNames[0]} + ${allNames[1]}`
          : `${allNames[0]} 等 ${allNames.length} 件模型`

    const requestedPrinterId = String(formData.get('printer_id') || '').trim()
    const requestedProfileId = String(formData.get('profile_id') || '').trim()
    const requestedMaterialKey = String(formData.get('material_key') || '').trim()
    const rawSlot = formData.get('filament_slot')
    let filamentSlot = null
    if (rawSlot !== null && rawSlot !== '') {
      const parsedSlot = Number.parseInt(String(rawSlot).trim(), 10)
      if (!Number.isInteger(parsedSlot) || parsedSlot < 0 || parsedSlot > 15) {
        return jsonResponse({ error: 'INVALID_FILAMENT_SLOT', detail: '無效的耗材槽位編號（須介於 0 ~ 15）。' }, 422)
      }
      filamentSlot = parsedSlot
    }
    const cachedPrinters = Array.isArray(runtimeCtx.printers) ? runtimeCtx.printers : []
    const cachedMaterials = Array.isArray(runtimeCtx.materials) ? runtimeCtx.materials : []

    let resolvedPrinterId = requestedPrinterId || ''
    let effectiveProfileId = requestedProfileId || runtimeCtx.profileId || ''
    let configHash = runtimeCtx.configHash || null
    let fallbackToBackend = false

    if (requestedMaterialKey && !requestedPrinterId) {
      const mat = cachedMaterials.find((m) => m && m.key === requestedMaterialKey)
      const cands = Array.isArray(mat?.candidates) ? mat.candidates : []
      if (cands.length === 1) {
        const only = cands[0]
        resolvedPrinterId = only.printer_id || ''
        effectiveProfileId = only.profile_id || effectiveProfileId
        configHash = only.config_hash || configHash
        if (filamentSlot === null && only.filament_slot !== null && only.filament_slot !== undefined) {
          filamentSlot = Number(only.filament_slot)
        }
      } else {
        // 多機台共用同材質或未知材質：交由主後端解析真實模型尺寸與即時閒置負載自動派工
        fallbackToBackend = true
      }
    } else if (requestedPrinterId) {
      const matched = cachedPrinters.find((p) => p && p.id === requestedPrinterId)
      if (!matched || matched.enabled === false) {
        fallbackToBackend = true
      } else {
        effectiveProfileId = requestedProfileId || matched.profile_id || runtimeCtx.profileId || ''
        if (requestedProfileId && matched.profile_id && requestedProfileId !== matched.profile_id) {
          const byProfile = cachedPrinters.find(
            (p) => p && p.enabled !== false && p.profile_id === requestedProfileId
          )
          configHash =
            byProfile?.config_hash ||
            (requestedProfileId === runtimeCtx.profileId ? runtimeCtx.configHash : null)
        } else {
          configHash =
            matched.config_hash ||
            (effectiveProfileId === runtimeCtx.profileId ? runtimeCtx.configHash : null)
        }
      }
    } else if (requestedProfileId) {
      const matched = cachedPrinters.find((p) => p && p.enabled !== false && p.profile_id === requestedProfileId)
      if (matched) {
        resolvedPrinterId = matched.id || ''
        configHash = matched.config_hash || null
      } else if (requestedProfileId === runtimeCtx.profileId) {
        configHash = runtimeCtx.configHash || null
      } else {
        configHash = null
      }
    } else {
      const defaultPrinter =
        cachedPrinters.find((p) => p && p.enabled !== false && p.is_default) ||
        cachedPrinters.find((p) => p && p.enabled !== false)
      if (defaultPrinter?.id) {
        resolvedPrinterId = defaultPrinter.id
      }
    }
    const slotSuffix = filamentSlot === null ? '' : `_s${filamentSlot}`

    if (fallbackToBackend) {
      const quota = await checkAndRecordSliceQuota(request, env, ctx)
      if (!quota.allowed) {
        return jsonResponse({ error: 'RATE_LIMITED', detail: quota.detail }, 429)
      }
      return handleBackendProxy(buildFallbackRequest(request, formData), new URL(request.url), env, ctx)
    }

    if (!configHash && effectiveProfileId) {
      configHash = await fetchProfileConfigHash(env, effectiveProfileId)
    }

    let jobId = null
    if (configHash) {
      const jobKeyBuf = new TextEncoder().encode(
        `${contentHash}_${scale}_${orientation}${strengthSuffix}${slotSuffix}_${configHash}`
      )
      jobId = (await sha256Hex(jobKeyBuf)).slice(0, 12)
    }

    // 3.2 優先查 Cloudflare D1 快取（僅在已取得有效 configHash 時查詢，並套用後台最新計價公式重算）
    if (jobId && env.DB) {
      try {
        const row = await env.DB.prepare('SELECT * FROM slice_cache WHERE job_id = ?').bind(jobId).first()
        if (row) {
          const livePrice = computeDynamicPricing(row.model_weight_g, row.estimated_print_time_sec, runtimeCtx.pricing, env)
          console.log(`⚡ [D1 Cache Hit] ${jobId} (重: ${row.model_weight_g}g, 時: ${row.estimated_print_time_sec}s)`)
          scheduleSaveSourceModelsToR2(env, ctx, parsedItems)
          scheduleRecordSliceStat(request, env, ctx, {
            source: 'edge_d1_cache',
            status: 'ok',
            filename: row.stl_filename || filename,
            weight_g: Number(row.model_weight_g || 0),
            print_time_sec: Number(row.estimated_print_time_sec || 0),
            total_price: livePrice.totalPrice,
            printer_id: resolvedPrinterId || '',
            job_id: row.job_id || jobId || '',
          })
          return jsonResponse(
            buildSliceEstimatePayload({
              weightG: row.model_weight_g,
              timeSec: row.estimated_print_time_sec,
              timeHuman: row.estimated_print_time_human,
              nozzleTarget: row.nozzle_target || 205.0,
              bedTarget: row.bed_target || 60.0,
              materialCost: livePrice.materialCost,
              shippingCost: livePrice.shippingCost,
              totalPrice: livePrice.totalPrice,
              jobId: row.job_id,
              remoteJobId: row.remote_job_id,
              filename: row.stl_filename || filename,
              orientation: row.orientation,
              strength,
              printerId: resolvedPrinterId || null,
              profileId: effectiveProfileId || null,
              filamentSlot,
              sourceModels,
            })
          )
        }
      } catch (d1Err) {
        console.warn('[D1 Query Warning]:', d1Err)
      }
    }

    // 3.2b 次查 R2 Metadata 快取（同樣以最新計價公式即時計算）
    if (jobId && env.R2_STORAGE) {
      const existing = await env.R2_STORAGE.head(`gcodes/${jobId}.gcode`)
      if (existing && existing.customMetadata?.weightG) {
        const meta = existing.customMetadata
        const weightG = parseFloat(meta.weightG)
        const timeSec = parseInt(meta.timeSec, 10)
        const timeHuman = meta.timeHuman || `${Math.round(timeSec / 60)} 分鐘`
        const livePrice = computeDynamicPricing(weightG, timeSec, runtimeCtx.pricing, env)
        const nozzleTarget = parseFloat(meta.nozzleTarget || '205')
        const bedTarget = parseFloat(meta.bedTarget || '60')

        console.log(`⚡ [R2 Edge Cache Hit] ${jobId} (重: ${weightG}g, 時: ${timeSec}s)`)
        scheduleSaveSourceModelsToR2(env, ctx, parsedItems)
        scheduleRecordSliceStat(request, env, ctx, {
          source: 'edge_r2_cache',
          status: 'ok',
          filename,
          weight_g: weightG,
          print_time_sec: timeSec,
          total_price: livePrice.totalPrice,
          printer_id: resolvedPrinterId || '',
          job_id: jobId || '',
        })
        return jsonResponse(
          buildSliceEstimatePayload({
            weightG,
            timeSec,
            timeHuman,
            nozzleTarget,
            bedTarget,
            materialCost: livePrice.materialCost,
            shippingCost: livePrice.shippingCost,
            totalPrice: livePrice.totalPrice,
            jobId,
            remoteJobId: meta.remoteJobId || null,
            filename,
            orientation,
            strength,
            printerId: resolvedPrinterId || null,
            profileId: effectiveProfileId || meta.profileId || null,
            filamentSlot,
            sourceModels,
          })
        )
      }
    }

    // 3.3 未命中快取：先執行 IP 切片配額防護（無論走 Cloud Run 或降級樹莓派皆須受配額限制）
    const quota = await checkAndRecordSliceQuota(request, env, ctx)
    if (!quota.allowed) {
      return jsonResponse({ error: 'RATE_LIMITED', detail: quota.detail }, 429)
    }

    if (!env.REMOTE_SLICER_URL) {
      return handleBackendProxy(buildFallbackRequest(request, formData), new URL(request.url), env, ctx)
    }

    const sliceFormData = new FormData()
    if (parsedItems.length === 1) {
      sliceFormData.append('file', parsedItems[0].file, parsedItems[0].name)
    } else {
      for (const item of parsedItems) {
        sliceFormData.append('files', item.file, item.name)
      }
    }
    sliceFormData.append('scale', String(scale))
    sliceFormData.append('orientation', orientation)
    sliceFormData.append('strength', strength)
    if (effectiveProfileId) {
      sliceFormData.append('profile_id', effectiveProfileId)
    }
    if (filamentSlot !== null) {
      sliceFormData.append('filament_slot', String(filamentSlot))
    }

    const sliceHeaders = {}
    if (env.ORCA_API_KEY) {
      sliceHeaders['Authorization'] = `Bearer ${env.ORCA_API_KEY}`
    }

    const sliceResp = await fetch(env.REMOTE_SLICER_URL, {
      method: 'POST',
      headers: sliceHeaders,
      body: sliceFormData,
    })

    if (!sliceResp.ok) {
      // 4xx 為模型格式錯誤、超尺寸或無效參數，直接回傳客戶端，絕不降級打到樹莓派
      if (sliceResp.status >= 400 && sliceResp.status < 500) {
        let errBody = { error: 'SLICE_REJECTED', detail: '模型格式或切片參數無效' }
        try {
          errBody = await sliceResp.json()
        } catch (_) {}
        scheduleRecordSliceStat(request, env, ctx, {
          source: 'edge_orca',
          status: 'error',
          filename,
          printer_id: resolvedPrinterId || '',
        })
        return jsonResponse(errBody, sliceResp.status)
      }
      return handleBackendProxy(buildFallbackRequest(request, formData), new URL(request.url), env, ctx)
    }

    const sliceData = await sliceResp.json()
    if (!configHash && sliceData.config_hash) {
      configHash = sliceData.config_hash
    }
    if (!effectiveProfileId && sliceData.profile_id) {
      effectiveProfileId = sliceData.profile_id
    }
    if (!jobId) {
      const effectiveHash = configHash || effectiveProfileId || sliceData.job_id || 'dynamic'
      const jobKeyBuf = new TextEncoder().encode(
        `${contentHash}_${scale}_${orientation}${strengthSuffix}${slotSuffix}_${effectiveHash}`
      )
      jobId = (await sha256Hex(jobKeyBuf)).slice(0, 12)
    }

    // 3.4 僅在通過配額檢查且切片成功後，背景儲存原始 STL/3MF 模型至 R2（去重存儲）
    scheduleSaveSourceModelsToR2(env, ctx, parsedItems)
    const weightG = Math.round(Number(sliceData.model_weight_g || 0) * 100) / 100
    const timeSec = Number(sliceData.estimated_print_time_sec || 0)
    const timeHuman = sliceData.estimated_print_time_human || `${Math.round(timeSec / 60)} 分鐘`
    const remoteJobId = sliceData.job_id
    const nozzleTarget = Number(sliceData.nozzle_target || 205)
    const bedTarget = Number(sliceData.bed_target || 60)

    // 計費公式（同步後台 runtime_config，支援機台工時費與免運門檻，備援環境變數）
    const livePrice = computeDynamicPricing(weightG, timeSec, runtimeCtx.pricing, env)
    const materialCost = livePrice.materialCost
    const shippingCost = livePrice.shippingCost
    const totalPrice = livePrice.totalPrice

    // 同步將切片產出的 G-code 存入 R2 後再回傳，確保前端收到 job_id 後立即請求 /api/v1/gcode/:jobId 時必定命中 R2
    if (env.R2_STORAGE && remoteJobId) {
      try {
        const baseSlicer = env.REMOTE_SLICER_URL.replace(/\/slice\/?$/, '')
        const downloadHeaders = env.ORCA_API_KEY ? { Authorization: `Bearer ${env.ORCA_API_KEY}` } : {}
        const gcodeResp = await fetch(`${baseSlicer}/download/${remoteJobId}`, { headers: downloadHeaders })
        if (gcodeResp.ok) {
          await env.R2_STORAGE.put(`gcodes/${jobId}.gcode`, gcodeResp.body, {
            httpMetadata: { contentType: 'text/plain; charset=utf-8' },
            customMetadata: {
              weightG: String(weightG),
              timeSec: String(timeSec),
              timeHuman,
              materialCost: String(materialCost),
              shippingCost: String(shippingCost),
              totalPrice: String(totalPrice),
              nozzleTarget: String(nozzleTarget),
              bedTarget: String(bedTarget),
              strength,
              remoteJobId,
              sourceModels: JSON.stringify(sourceModels),
              ...(resolvedPrinterId ? { printerId: resolvedPrinterId } : {}),
              ...(effectiveProfileId ? { profileId: effectiveProfileId } : {}),
              ...(filamentSlot !== null ? { filamentSlot: String(filamentSlot) } : {}),
            },
          })
          console.log(`[R2] G-code ${jobId}.gcode 成功存入 R2`)
        }
      } catch (err) {
        console.warn('[R2 Gcode Save Error]:', err)
      }
    }

    // 背景非同步將切片數據存入 Cloudflare D1
    if (env.DB) {
      runBackground(ctx, async () => {
        try {
          await env.DB.prepare(`
            INSERT OR REPLACE INTO slice_cache (
              job_id, content_hash, scale, orientation, model_weight_g,
              estimated_print_time_sec, estimated_print_time_human,
              material_cost, shipping_cost, total_price, stl_filename, remote_job_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
          `)
            .bind(
              jobId,
              contentHash,
              scale,
              orientation,
              weightG,
              timeSec,
              timeHuman,
              materialCost,
              shippingCost,
              totalPrice,
              filename,
              remoteJobId
            )
            .run()
          console.log(`[D1] 切片紀錄 ${jobId} 成功存入 D1 資料庫`)
        } catch (err) {
          console.warn('[D1 Cache Insert Error]:', err)
        }
      })
    }

    scheduleRecordSliceStat(request, env, ctx, {
      source: 'edge_orca',
      status: 'ok',
      filename,
      weight_g: weightG,
      print_time_sec: totalPrice >= 0 ? timeSec : 0,
      total_price: totalPrice,
      printer_id: resolvedPrinterId || '',
      job_id: jobId || '',
    })

    return jsonResponse(
      buildSliceEstimatePayload({
        weightG,
        timeSec,
        timeHuman,
        nozzleTarget,
        bedTarget,
        materialCost,
        shippingCost,
        totalPrice,
        jobId,
        remoteJobId,
        filename,
        orientation,
        strength,
        printerId: resolvedPrinterId || null,
        profileId: effectiveProfileId || null,
        filamentSlot,
        sourceModels,
      })
    )
  } catch (err) {
    console.warn('[Worker Direct Slice Warning, falling back to RPi]:', err)
    if (formData) {
      return handleBackendProxy(buildFallbackRequest(request, formData), new URL(request.url), env, ctx)
    }
    return null
  }
}

