import { jsonResponse, buildSliceEstimatePayload, runBackground, sha256Hex } from './utils.js'
import { checkAndRecordSliceQuota } from './rateLimit.js'
import { handleBackendProxy } from './proxy.js'

const MAX_EDGE_SLICE_BYTES = 25 * 1024 * 1024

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

let cachedConfigHash = null
let lastConfigHashFetch = 0

async function getConfigHash(env) {
  const now = Date.now()
  if (cachedConfigHash && now - lastConfigHashFetch < 60000) {
    return cachedConfigHash
  }
  if (env.REMOTE_SLICER_URL) {
    try {
      const base = env.REMOTE_SLICER_URL.replace(/\/slice\/?$/, '')
      const resp = await fetch(`${base}/health`, { signal: AbortSignal.timeout(2000) })
      if (resp.ok) {
        const data = await resp.json()
        if (data && data.config_hash) {
          cachedConfigHash = data.config_hash
          lastConfigHashFetch = now
          return cachedConfigHash
        }
      }
    } catch (_) {}
  }
  return cachedConfigHash || null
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
    const file = formData.get('file')
    if (!file || typeof file.arrayBuffer !== 'function') {
      return jsonResponse({ error: 'INVALID_REQUEST', detail: '請上傳模型檔案 (file)' }, 400)
    }
    if (typeof file.size === 'number' && file.size > MAX_EDGE_SLICE_BYTES) {
      return jsonResponse({ error: 'PAYLOAD_TOO_LARGE', detail: '上傳模型大小超過 25MB 邊緣切片上限' }, 413)
    }

    const VALID_ORIENTATIONS = ['original', 'ground_largest', 'algorithm_best']
    let orientation = String(formData.get('orientation') || 'original')
    if (!VALID_ORIENTATIONS.includes(orientation)) {
      orientation = 'original'
    }

    const rawScale = formData.get('scale')
    const parsedScale = rawScale === null || rawScale === '' ? 100.0 : Number(rawScale)
    if (!Number.isFinite(parsedScale) || parsedScale < 1.0 || parsedScale > 1000.0) {
      return jsonResponse({ error: 'INVALID_SCALE', detail: '縮放比例必須介於 1% 到 1000% 之間。' }, 422)
    }
    const scale = Math.round(parsedScale * 100) / 100

    const fileBuffer = await file.arrayBuffer()
    if (fileBuffer.byteLength > MAX_EDGE_SLICE_BYTES) {
      return jsonResponse({ error: 'PAYLOAD_TOO_LARGE', detail: '上傳模型大小超過 25MB 邊緣切片上限' }, 413)
    }
    const filename = file.name || 'model.stl'

    // 3.1 計算幾何特徵雜湊 (contentHash) 與命定性任務 ID (jobId)
    const contentHash = (await sha256Hex(fileBuffer)).slice(0, 16)
    let configHash = await getConfigHash(env)
    let jobId = null
    if (configHash) {
      const jobKeyBuf = new TextEncoder().encode(`${contentHash}_${scale}_${orientation}_${configHash}`)
      jobId = (await sha256Hex(jobKeyBuf)).slice(0, 12)
    }

    // 3.2 優先查 Cloudflare D1 快取（僅在已取得有效 configHash 時查詢）
    if (jobId && env.DB) {
      try {
        const row = await env.DB.prepare('SELECT * FROM slice_cache WHERE job_id = ?').bind(jobId).first()
        if (row) {
          console.log(`⚡ [D1 Cache Hit] ${jobId} (重: ${row.model_weight_g}g, 時: ${row.estimated_print_time_sec}s)`)
          return jsonResponse(
            buildSliceEstimatePayload({
              weightG: row.model_weight_g,
              timeSec: row.estimated_print_time_sec,
              timeHuman: row.estimated_print_time_human,
              nozzleTarget: row.nozzle_target || 205.0,
              bedTarget: row.bed_target || 60.0,
              materialCost: row.material_cost,
              shippingCost: row.shipping_cost,
              totalPrice: row.total_price,
              jobId: row.job_id,
              remoteJobId: row.remote_job_id,
              filename: row.stl_filename || filename,
              orientation: row.orientation,
            })
          )
        }
      } catch (d1Err) {
        console.warn('[D1 Query Warning]:', d1Err)
      }
    }

    // 3.2b 次查 R2 Metadata 快取
    if (jobId && env.R2_STORAGE) {
      const existing = await env.R2_STORAGE.head(`gcodes/${jobId}.gcode`)
      if (existing && existing.customMetadata?.weightG) {
        const meta = existing.customMetadata
        const weightG = parseFloat(meta.weightG)
        const timeSec = parseInt(meta.timeSec, 10)
        const timeHuman = meta.timeHuman || `${Math.round(timeSec / 60)} 分鐘`
        const materialCost = parseInt(meta.materialCost, 10)
        const shippingCost = parseInt(meta.shippingCost || '60', 10)
        const totalPrice = parseInt(meta.totalPrice, 10)
        const nozzleTarget = parseFloat(meta.nozzleTarget || '205')
        const bedTarget = parseFloat(meta.bedTarget || '60')

        console.log(`⚡ [R2 Edge Cache Hit] ${jobId} (重: ${weightG}g, 時: ${timeSec}s)`)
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
            remoteJobId: meta.remoteJobId || null,
            filename,
            orientation,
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
    sliceFormData.append('file', file, filename)
    sliceFormData.append('scale', String(scale))
    sliceFormData.append('orientation', orientation)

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
        return jsonResponse(errBody, sliceResp.status)
      }
      return handleBackendProxy(buildFallbackRequest(request, formData), new URL(request.url), env, ctx)
    }

    const sliceData = await sliceResp.json()
    if (!configHash && sliceData.config_hash) {
      configHash = sliceData.config_hash
      cachedConfigHash = configHash
      lastConfigHashFetch = Date.now()
    }
    if (!jobId) {
      const effectiveHash = configHash || sliceData.job_id || 'dynamic'
      const jobKeyBuf = new TextEncoder().encode(`${contentHash}_${scale}_${orientation}_${effectiveHash}`)
      jobId = (await sha256Hex(jobKeyBuf)).slice(0, 12)
    }

    // 3.4 僅在通過配額檢查且切片成功後，背景儲存原始 STL/3MF 模型至 R2（去重存儲）
    if (env.R2_STORAGE) {
      runBackground(ctx, async () => {
        try {
          const ext = filename.toLowerCase().endsWith('.3mf') ? '3mf' : 'stl'
          const stlKey = `models/${contentHash}.${ext}`
          const exists = await env.R2_STORAGE.head(stlKey)
          if (!exists) {
            await env.R2_STORAGE.put(stlKey, fileBuffer, {
              httpMetadata: { contentType: 'application/octet-stream' },
              customMetadata: { originalFilename: encodeURIComponent(filename) },
            })
            console.log(`[R2] 原始模型 ${stlKey} 已成功保存至 R2`)
          }
        } catch (err) {
          console.warn('[R2 STL Save Error]:', err)
        }
      })
    }
    const weightG = Math.round(Number(sliceData.model_weight_g || 0) * 100) / 100
    const timeSec = Number(sliceData.estimated_print_time_sec || 0)
    const timeHuman = sliceData.estimated_print_time_human || `${Math.round(timeSec / 60)} 分鐘`
    const remoteJobId = sliceData.job_id
    const nozzleTarget = Number(sliceData.nozzle_target || 205)
    const bedTarget = Number(sliceData.bed_target || 60)

    // 計費公式（可由環境變數覆蓋，預設與後端完全一致）
    const costPerGram = Number(env.PRICE_PER_GRAM) || 3
    const minOrderPrice = Number(env.MIN_PRINT_FEE) || 80
    const shippingCost = Number(env.SHIPPING_FEE) || 60
    const materialCost = Math.max(minOrderPrice, Math.ceil(weightG * costPerGram))
    const totalPrice = materialCost + shippingCost

    // 背景非同步抓取 G-code 存入 R2
    if (env.R2_STORAGE && remoteJobId) {
      runBackground(ctx, async () => {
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
                remoteJobId,
              },
            })
            console.log(`[R2] G-code ${jobId}.gcode 成功存入 R2`)
          }
        } catch (err) {
          console.warn('[R2 Gcode Save Error]:', err)
        }
      })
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

