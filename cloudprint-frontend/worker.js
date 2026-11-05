let cachedConfigHash = null
let lastConfigHashFetch = 0
let rateLimitTableReady = false
const ipSliceHistory = new Map()

// ── 邊緣切片防刷限流器（僅針對 Cache Miss 真實消耗 Cloud Run 的請求計次） ──
async function checkAndRecordSliceQuota(request, env, ctx) {
  const clientIp =
    request.headers.get('CF-Connecting-IP') ||
    request.headers.get('X-Forwarded-For')?.split(',')[0]?.trim() ||
    'unknown'

  const maxPerMin = parseInt(env.SLICE_RATE_LIMIT_PER_MIN || '5', 10)
  const maxPerHour = parseInt(env.SLICE_RATE_LIMIT_PER_HOUR || '15', 10)
  const maxPerDay = parseInt(env.SLICE_RATE_LIMIT_PER_DAY || '30', 10)
  const now = Date.now()

  // 1. Isolate 記憶體滑動視窗檢查（0ms 攔截瞬間連發）
  const history = (ipSliceHistory.get(clientIp) || []).filter((ts) => now - ts < 86400000)
  const minHits = history.filter((ts) => now - ts < 60000).length
  const hourHits = history.filter((ts) => now - ts < 3600000).length
  const dayHits = history.length

  if (minHits >= maxPerMin) {
    return { allowed: false, detail: `切片操作過於頻繁（每分鐘上限 ${maxPerMin} 次），請稍候一分鐘再試。` }
  }
  if (hourHits >= maxPerHour) {
    return { allowed: false, detail: `您本小時的免費即時切片次數已達上限（${maxPerHour} 次），請稍後再試或直接聯繫我們。` }
  }
  if (dayHits >= maxPerDay) {
    return { allowed: false, detail: `您今日的免費即時切片次數已達上限（${maxPerDay} 次），如有大量印製報價需求歡迎直接聯絡我們。` }
  }

  // 2. Cloudflare D1 跨節點持久化配額檢查（防止跨邊緣節點繞過）
  if (env.DB) {
    try {
      if (!rateLimitTableReady) {
        await env.DB.prepare(`
          CREATE TABLE IF NOT EXISTS slice_rate_limits (
            ip TEXT NOT NULL,
            window_key TEXT NOT NULL,
            hits INTEGER NOT NULL DEFAULT 1,
            updated_at INTEGER NOT NULL,
            PRIMARY KEY (ip, window_key)
          )
        `).run()
        rateLimitTableReady = true
      }

      const minKey = `m:${Math.floor(now / 60000)}`
      const hourKey = `h:${Math.floor(now / 3600000)}`
      const dayKey = `d:${Math.floor(now / 86400000)}`

      const { results } = await env.DB.prepare(
        'SELECT window_key, hits FROM slice_rate_limits WHERE ip = ? AND window_key IN (?, ?, ?)'
      )
        .bind(clientIp, minKey, hourKey, dayKey)
        .all()

      const counts = {}
      for (const r of results || []) {
        counts[r.window_key] = Number(r.hits || 0)
      }

      if ((counts[minKey] || 0) >= maxPerMin) {
        return { allowed: false, detail: `切片操作過於頻繁（每分鐘上限 ${maxPerMin} 次），請稍候一分鐘再試。` }
      }
      if ((counts[hourKey] || 0) >= maxPerHour) {
        return { allowed: false, detail: `您本小時的免費即時切片次數已達上限（${maxPerHour} 次），請稍後再試或直接聯繫我們。` }
      }
      if ((counts[dayKey] || 0) >= maxPerDay) {
        return { allowed: false, detail: `您今日的免費即時切片次數已達上限（${maxPerDay} 次），如有大量印製報價需求歡迎直接聯絡我們。` }
      }

      const upsertStmt = env.DB.prepare(`
        INSERT INTO slice_rate_limits (ip, window_key, hits, updated_at)
        VALUES (?, ?, 1, ?)
        ON CONFLICT(ip, window_key) DO UPDATE SET hits = hits + 1, updated_at = excluded.updated_at
      `)
      const recordTask = async () => {
        try {
          await env.DB.batch([
            upsertStmt.bind(clientIp, minKey, now),
            upsertStmt.bind(clientIp, hourKey, now),
            upsertStmt.bind(clientIp, dayKey, now),
            env.DB.prepare('DELETE FROM slice_rate_limits WHERE updated_at < ?').bind(now - 90000000),
          ])
        } catch (e) {
          console.warn('[D1 RateLimit Update Warning]:', e)
        }
      }
      if (ctx && typeof ctx.waitUntil === 'function') ctx.waitUntil(recordTask())
      else await recordTask()
    } catch (err) {
      console.warn('[D1 RateLimit Check Warning]:', err)
    }
  }

  // 記錄至記憶體滑動視窗（限制 Map 最大 1000 個 IP 防止記憶體膨脹）
  if (ipSliceHistory.size > 1000 && !ipSliceHistory.has(clientIp)) {
    const oldestKey = ipSliceHistory.keys().next().value
    if (oldestKey) ipSliceHistory.delete(oldestKey)
  }
  history.push(now)
  ipSliceHistory.set(clientIp, history)

  return { allowed: true }
}

async function getConfigHash(env) {
  if (env.SLICER_CONFIG_HASH) return env.SLICER_CONFIG_HASH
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
  return cachedConfigHash || 'd8596cf2'
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url)

    // ── 0. 邊緣安全防禦：Content-Length 與內部端點阻斷 ──────────────────────
    const clHeader = request.headers.get('content-length')
    if (clHeader) {
      const clBytes = parseInt(clHeader, 10)
      if (!isNaN(clBytes) && clBytes > 50 * 1024 * 1024) {
        return new Response(
          JSON.stringify({ error: 'PAYLOAD_TOO_LARGE', detail: '上傳檔案大小超過 50MB 上限' }),
          { status: 413, headers: { 'Content-Type': 'application/json' } }
        )
      }
    }

    if (
      url.pathname.startsWith('/docs') ||
      url.pathname.startsWith('/openapi.json') ||
      url.pathname.startsWith('/redoc') ||
      url.pathname.startsWith('/api/v1/admin/')
    ) {
      return new Response(JSON.stringify({ error: 'NOT_FOUND', detail: '找不到指定的端點' }), {
        status: 404,
        headers: { 'Content-Type': 'application/json' },
      })
    }

    // ── 0.5 網站公開聯絡資訊 (/api/v1/site-config，直接讀取 Cloudflare 後台變數，免寫入 wrangler.json) ──
    if (url.pathname === '/api/v1/site-config' && request.method === 'GET') {
      return new Response(
        JSON.stringify({
          email: env.CONTACT_EMAIL || '',
          phone: env.CONTACT_PHONE || '',
        }),
        {
          headers: {
            'Content-Type': 'application/json; charset=utf-8',
            'Cache-Control': 'public, max-age=60',
          },
        }
      )
    }

    // ── 1. G-code 切片檔直出 (/api/v1/gcode/:jobId) ──────────────────────────
    // 優先從 Cloudflare R2 邊緣儲存直接串流回傳 (零佔用樹莓派頻寬)
    if (url.pathname.startsWith('/api/v1/gcode/')) {
      const jobId = url.pathname.split('/').pop()
      if (jobId && env.R2_STORAGE) {
        const objectKey = `gcodes/${jobId}.gcode`
        const object = await env.R2_STORAGE.get(objectKey)
        if (object) {
          const headers = new Headers()
          object.writeHttpMetadata(headers)
          headers.set('etag', object.httpEtag)
          headers.set('Content-Type', 'text/plain; charset=utf-8')
          headers.set('Cache-Control', 'public, max-age=604800, immutable')
          headers.set('Access-Control-Allow-Origin', '*')
          return new Response(object.body, { headers })
        }
      }
    }

    // ── 2. 原始模型 STL/3MF 檔案下載 (/api/v1/models/:hash) ────────────────
    if (url.pathname.startsWith('/api/v1/models/')) {
      const hash = url.pathname.split('/').pop()
      if (hash && env.R2_STORAGE) {
        const objectKey = `models/${hash}`
        const object = await env.R2_STORAGE.get(objectKey)
        if (object) {
          const headers = new Headers()
          object.writeHttpMetadata(headers)
          headers.set('Content-Type', 'application/octet-stream')
          headers.set('Cache-Control', 'public, max-age=31536000, immutable')
          headers.set('Access-Control-Allow-Origin', '*')
          return new Response(object.body, { headers })
        }
      }
    }

    // ── 3. 雲原生切片估價直連 (/api/v1/slice-estimate) ──────────────────────
    // 前端上傳 STL ➔ Worker 存入 R2 ➔ Worker 直連 Google Cloud Run ➔ Worker 存 G-code 至 R2
    // 整個切片試算與預覽流程「完全不經過樹莓派」，樹莓派頻寬 = 0，SD 卡寫入 = 0！
    if (url.pathname === '/api/v1/slice-estimate' && request.method === 'POST') {
      try {
        const cloneReq = request.clone()
        const formData = await cloneReq.formData()
        const file = formData.get('file')
        const VALID_ORIENTATIONS = ['original', 'ground_largest', 'algorithm_best']
        let orientation = String(formData.get('orientation') || 'original')
        if (!VALID_ORIENTATIONS.includes(orientation)) {
          orientation = 'original'
        }
        let scale = parseFloat(formData.get('scale') || '100')
        if (isNaN(scale) || scale < 10.0 || scale > 1000.0) {
          scale = 100.0
        }

        if (file && typeof file.arrayBuffer === 'function') {
          const fileBuffer = await file.arrayBuffer()
          const filename = file.name || 'model.stl'

          // 3.1 計算幾何特徵雜湊 (contentHash) 與命定性任務 ID (jobId)
          const hashBuf = await crypto.subtle.digest('SHA-256', fileBuffer)
          const hashHex = Array.from(new Uint8Array(hashBuf))
            .map((b) => b.toString(16).padStart(2, '0'))
            .join('')
          const contentHash = hashHex.slice(0, 16)

          const configHash = await getConfigHash(env)
          const jobKey = `${contentHash}_${Math.round(scale)}_${orientation}_${configHash}`
          const jobKeyBuf = new TextEncoder().encode(jobKey)
          const jobHashBuf = await crypto.subtle.digest('SHA-256', jobKeyBuf)
          const jobId = Array.from(new Uint8Array(jobHashBuf))
            .map((b) => b.toString(16).padStart(2, '0'))
            .join('')
            .slice(0, 12)

          // 3.2 背景永久儲存原始 STL/3MF 模型至 R2 (去重存儲，同模型不重複寫入)
          if (env.R2_STORAGE) {
            const saveStlTask = async () => {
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
            }
            if (ctx && typeof ctx.waitUntil === 'function') ctx.waitUntil(saveStlTask())
            else saveStlTask()
          }

          // 3.3 檢查快取 (優先查 Cloudflare D1，次查 R2 Metadata)：若命中直接 0ms 回傳！
          if (env.DB) {
            try {
              const row = await env.DB.prepare('SELECT * FROM slice_cache WHERE job_id = ?').bind(jobId).first()
              if (row) {
                console.log(`⚡ [D1 Cache Hit] ${jobId} (重: ${row.model_weight_g}g, 時: ${row.estimated_print_time_sec}s)`)
                return new Response(
                  JSON.stringify({
                    model_weight_g: row.model_weight_g,
                    estimated_print_time_sec: row.estimated_print_time_sec,
                    estimated_print_time_human: row.estimated_print_time_human,
                    nozzle_target: row.nozzle_target || 205.0,
                    bed_target: row.bed_target || 60.0,
                    material_cost: row.material_cost,
                    shipping_cost: row.shipping_cost,
                    total_price: row.total_price,
                    is_mock: false,
                    warnings: [],
                    job_id: row.job_id,
                    remote_job_id: row.remote_job_id,
                    stl_filename: row.stl_filename || filename,
                    gcode_filename: `${row.job_id}.gcode`,
                    orientation: row.orientation,
                  }),
                  {
                    headers: {
                      'Content-Type': 'application/json',
                      'Access-Control-Allow-Origin': '*',
                    },
                  }
                )
              }
            } catch (d1Err) {
              console.warn('[D1 Query Warning]:', d1Err)
            }
          }

          if (env.R2_STORAGE) {
            const gcodeKey = `gcodes/${jobId}.gcode`
            const existing = await env.R2_STORAGE.head(gcodeKey)
            if (existing && existing.customMetadata?.weightG) {
              const meta = existing.customMetadata
              const weightG = parseFloat(meta.weightG)
              const timeSec = parseInt(meta.timeSec)
              const timeHuman = meta.timeHuman || `${Math.round(timeSec / 60)} 分鐘`
              const materialCost = parseInt(meta.materialCost)
              const shippingCost = parseInt(meta.shippingCost || '60')
              const totalPrice = parseInt(meta.totalPrice)
              const nozzleTarget = parseFloat(meta.nozzleTarget || '205')
              const bedTarget = parseFloat(meta.bedTarget || '60')

              console.log(`⚡ [R2 Edge Cache Hit] ${jobId} (重: ${weightG}g, 時: ${timeSec}s, 噴嘴: ${nozzleTarget}°C, 熱床: ${bedTarget}°C)`)
              return new Response(
                JSON.stringify({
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
                  remote_job_id: meta.remoteJobId || null,
                  stl_filename: filename,
                  gcode_filename: `${jobId}.gcode`,
                  orientation: orientation,
                }),
                {
                  headers: {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*',
                  },
                }
              )
            }
          }

          // 3.4 未命中快取：先執行 IP 切片配額防護，通過後才呼叫 Cloud Run 切片微服務
          if (env.REMOTE_SLICER_URL) {
            const quota = await checkAndRecordSliceQuota(request, env, ctx)
            if (!quota.allowed) {
              return new Response(
                JSON.stringify({
                  error: 'RATE_LIMITED',
                  detail: quota.detail,
                }),
                {
                  status: 429,
                  headers: {
                    'Content-Type': 'application/json; charset=utf-8',
                    'Access-Control-Allow-Origin': '*',
                  },
                }
              )
            }

            const sliceFormData = new FormData()
            sliceFormData.append('file', new Blob([fileBuffer]), filename)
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

            if (sliceResp.ok) {
              const sliceData = await sliceResp.json()
              const weightG = Math.round(Number(sliceData.model_weight_g || 0) * 100) / 100
              const timeSec = Number(sliceData.estimated_print_time_sec || 0)
              const timeHuman = sliceData.estimated_print_time_human || `${Math.round(timeSec / 60)} 分鐘`
              const remoteJobId = sliceData.job_id
              const nozzleTarget = Number(sliceData.nozzle_target || 205)
              const bedTarget = Number(sliceData.bed_target || 60)

              // 計費公式（與後端完全一致）
              const costPerGram = 3
              const minOrderPrice = 80
              const shippingCost = 60
              const rawMaterialCost = weightG * costPerGram
              const materialCost = Math.max(minOrderPrice, Math.ceil(rawMaterialCost))
              const totalPrice = materialCost + shippingCost

              // 背景非同步抓取 G-code 存入 R2，並寫入 customMetadata
              if (env.R2_STORAGE && remoteJobId) {
                const saveGcodeTask = async () => {
                  try {
                    const baseSlicer = env.REMOTE_SLICER_URL.replace(/\/slice\/?$/, '')
                    const downloadUrl = `${baseSlicer}/download/${remoteJobId}`
                    const downloadHeaders = {}
                    if (env.ORCA_API_KEY) {
                      downloadHeaders['Authorization'] = `Bearer ${env.ORCA_API_KEY}`
                    }
                    const gcodeResp = await fetch(downloadUrl, { headers: downloadHeaders })
                    if (gcodeResp.ok) {
                      await env.R2_STORAGE.put(`gcodes/${jobId}.gcode`, gcodeResp.body, {
                        httpMetadata: { contentType: 'text/plain; charset=utf-8' },
                        customMetadata: {
                          weightG: String(weightG),
                          timeSec: String(timeSec),
                          timeHuman: timeHuman,
                          materialCost: String(materialCost),
                          shippingCost: String(shippingCost),
                          totalPrice: String(totalPrice),
                          nozzleTarget: String(nozzleTarget),
                          bedTarget: String(bedTarget),
                          remoteJobId: remoteJobId,
                        },
                      })
                      console.log(`[R2] G-code ${jobId}.gcode 成功存入 R2 (噴嘴: ${nozzleTarget}°C, 熱床: ${bedTarget}°C)`)
                    }
                  } catch (err) {
                    console.warn('[R2 Gcode Save Error]:', err)
                  }
                }
                if (ctx && typeof ctx.waitUntil === 'function') ctx.waitUntil(saveGcodeTask())
                else saveGcodeTask()
              }

              // 背景非同步將切片數據存入 Cloudflare D1 (若有綁定 DB)
              if (env.DB) {
                const saveD1Task = async () => {
                  try {
                    await env.DB.prepare(`
                      INSERT OR REPLACE INTO slice_cache (
                        job_id, content_hash, scale, orientation, model_weight_g,
                        estimated_print_time_sec, estimated_print_time_human,
                        material_cost, shipping_cost, total_price, stl_filename, remote_job_id
                      ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    `).bind(
                      jobId, contentHash, Math.round(scale), orientation, weightG,
                      timeSec, timeHuman, materialCost, shippingCost, totalPrice,
                      filename, remoteJobId
                    ).run()
                    console.log(`[D1] 切片紀錄 ${jobId} 成功存入 D1 資料庫`)
                  } catch (err) {
                    console.warn('[D1 Cache Insert Error]:', err)
                  }
                }
                if (ctx && typeof ctx.waitUntil === 'function') ctx.waitUntil(saveD1Task())
                else saveD1Task()
              }

              return new Response(
                JSON.stringify({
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
                  orientation: orientation,
                }),
                {
                  headers: {
                    'Content-Type': 'application/json',
                    'Access-Control-Allow-Origin': '*',
                  },
                }
              )
            }
          }
        }
      } catch (err) {
        console.warn('[Worker Direct Slice Warning, falling back to RPi]:', err)
      }
      // 若 Cloud Run 切片失敗或發生例外，自動平滑降級，進入下方 Tunnel 轉發樹莓派
    }

    // ── 4. 訂單查詢與 D1 雲端高可用讀取 (/api/v1/orders/:orderId) ───────────
    if (url.pathname.startsWith('/api/v1/orders/') && request.method === 'GET' && env.DB) {
      const orderId = url.pathname.split('/').pop()
      if (orderId) {
        try {
          // 嘗試向樹莓派取得 Moonraker 即時進度與溫度 (若樹莓派離線則回傳 D1 基礎結構)
          let enriched = null
          if (env.TUNNEL_BACKEND_URL) {
            try {
              const targetUrl = new URL(url.pathname + url.search, env.TUNNEL_BACKEND_URL)
              const rpiHeaders = { host: targetUrl.host }
              if (env.CF_ACCESS_CLIENT_ID && env.CF_ACCESS_CLIENT_SECRET) {
                rpiHeaders['CF-Access-Client-Id'] = env.CF_ACCESS_CLIENT_ID
                rpiHeaders['CF-Access-Client-Secret'] = env.CF_ACCESS_CLIENT_SECRET
              }
              const auth = request.headers.get('authorization')
              if (auth) rpiHeaders['authorization'] = auth
              const orderTok = request.headers.get('x-order-token')
              if (orderTok) rpiHeaders['x-order-token'] = orderTok

              const rpiResp = await fetch(targetUrl.toString(), {
                headers: rpiHeaders,
                signal: AbortSignal.timeout(3000),
              })
              if (rpiResp.status === 403 || rpiResp.status === 404) {
                return rpiResp
              }
              if (rpiResp.ok) {
                enriched = await rpiResp.json()
              }
            } catch (_) {}
          }

          if (enriched) {
            return new Response(JSON.stringify(enriched), {
              headers: { 'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*' },
            })
          }

          const row = await env.DB.prepare('SELECT * FROM orders WHERE order_id = ?').bind(orderId).first()
          if (row) {
            // 驗證 access_token 或電話
            const reqToken = url.searchParams.get('token')
            const reqPhone = url.searchParams.get('phone')?.replace(/\D/g, '')
            let d1Raw = null
            try {
              d1Raw = JSON.parse(row.raw_order_json || '{}')
            } catch (_) {}
            const expectedToken = d1Raw?.access_token
            const storedPhone = (row.customer_phone || '').replace(/\D/g, '')

            function safeCompare(a, b) {
              if (typeof a !== 'string' || typeof b !== 'string' || a.length !== b.length) return false
              let diff = 0
              for (let i = 0; i < a.length; i++) {
                diff |= a.charCodeAt(i) ^ b.charCodeAt(i)
              }
              return diff === 0
            }

            const tokenMatch = reqToken && expectedToken && safeCompare(reqToken, expectedToken)
            const phoneMatch = reqPhone && storedPhone && (reqPhone === storedPhone || (reqPhone.length >= 3 && storedPhone.endsWith(reqPhone)))
            const isAuthed = tokenMatch || phoneMatch

            if (!isAuthed) {
              return new Response(
                JSON.stringify({ detail: '查詢此訂單詳情需提供專屬存取權杖 (access_token) 或訂單編號搭配登記電話末三碼驗證。' }),
                { status: 403, headers: { 'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*' } }
              )
            }

            const maskPhone = (p) => {
              const d = (p || '').replace(/\D/g, '')
              return d.length >= 10 ? `${d.slice(0, 4)}-***-${d.slice(-3)}` : '***'
            }
            const maskName = (n) => {
              if (!n) return ''
              return n.length <= 1 ? n : n.length === 2 ? n[0] + '*' : n[0] + '*'.repeat(n.length - 2) + n[n.length - 1]
            }
            const maskEmail = (e) => {
              if (!e || !e.includes('@')) return ''
              const [local, dom] = e.split('@')
              return (local.length <= 2 ? local[0] + '*' : local[0] + '***' + local.slice(-1)) + '@' + dom
            }

            // 樹莓派離線時，回傳 D1 儲存並去識別化後的訂單
            let rawData = {}
            try {
              rawData = JSON.parse(row.raw_order_json || '{}')
            } catch {}

            return new Response(
              JSON.stringify({
                id: row.order_id,
                orderId: row.order_id,
                status: row.status,
                progress: row.status === 'completed' ? 100 : row.status === 'printing' ? 15 : 0,
                filename: 'model_print.gcode',
                created_at: row.created_at,
                nozzle_target: rawData.nozzle_target || 205,
                bed_target: rawData.bed_target || 60,
                nozzle_temp: 0,
                bed_temp: 0,
                customer: {
                  name: maskName(row.customer_name || '顧客'),
                  phone: maskPhone(row.customer_phone || ''),
                  email: maskEmail(row.customer_email || ''),
                },
                shipping: {
                  method: row.shipping_method || '7-ELEVEN 門市取貨',
                  storeName: row.shipping_store_name || '',
                  storeId: row.shipping_store_id || '',
                },
                pricing: {
                  total: row.total_price,
                },
                is_printer_connected: false,
                note: '資料來自 Cloudflare D1 雲端儲存庫',
              }),
              {
                headers: { 'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*' },
              }
            )
          }
        } catch (d1OrderErr) {
          console.warn('[D1 Order Query Error]:', d1OrderErr)
        }
      }
    }

    // ── 5. 其他 /api/* 請求代理轉發到樹莓派後端 (api.quantumiceball.com) ──────
    // 包含實體列印 (/api/v1/printer/print-local)、遙測串流 (/api/v1/printer/telemetry/stream) 等
    if (url.pathname.startsWith('/api/')) {
      const backendBase = env.TUNNEL_BACKEND_URL

      if (!backendBase) {
        return new Response(
          JSON.stringify({ error: 'Backend tunnel URL not configured in TUNNEL_BACKEND_URL' }),
          {
            status: 502,
            headers: { 'Content-Type': 'application/json' },
          }
        )
      }

      const targetUrl = new URL(url.pathname + url.search, backendBase)
      const newHeaders = new Headers(request.headers)
      newHeaders.set('host', targetUrl.host)

      // 若有配置 Cloudflare Access 服務憑證，注入專用鑑別標頭保護 Tunnel 入口
      if (env.CF_ACCESS_CLIENT_ID && env.CF_ACCESS_CLIENT_SECRET) {
        newHeaders.set('CF-Access-Client-Id', env.CF_ACCESS_CLIENT_ID)
        newHeaders.set('CF-Access-Client-Secret', env.CF_ACCESS_CLIENT_SECRET)
      }

      // 緊急停止端點必須帶有管理員授權或訂單 Token，邊緣層先行防禦
      if (url.pathname === '/api/v1/printer/emergency-stop') {
        const auth = request.headers.get('authorization')
        const orderTok = request.headers.get('x-order-token') || url.searchParams.get('token')
        if (!auth && !orderTok) {
          return new Response(
            JSON.stringify({ error: 'FORBIDDEN', detail: '緊急停止端點需要有效管理員憑證或進行中訂單 Token。' }),
            { status: 403, headers: { 'Content-Type': 'application/json' } }
          )
        }
      }

      let orderPayload = null
      if (url.pathname === '/api/v1/printer/print-local' && request.method === 'POST') {
        try {
          const clonedReq = request.clone()
          orderPayload = await clonedReq.json()
        } catch (_) {}
      }

      const newRequest = new Request(targetUrl.toString(), {
        method: request.method,
        headers: newHeaders,
        body: request.body,
        redirect: 'follow',
      })

      const response = await fetch(newRequest)

      // 5.1 若下單實體列印成功，非同步寫入 Cloudflare D1 orders 資料庫（杜絕覆寫已有訂單）
      if (url.pathname === '/api/v1/printer/print-local' && response.ok && env.DB && orderPayload) {
        const clonedResp = response.clone()
        const saveOrderD1Task = async () => {
          try {
            let backendData = null
            try {
              backendData = await clonedResp.json()
            } catch (_) {}
            const orderId = backendData?.order_id || orderPayload.order_id || `CP${Date.now()}`
            const jobId = orderPayload.job_id || ''
            const matCost = backendData?.pricing?.material_cost ?? 80
            const shipCost = backendData?.pricing?.shipping_cost ?? 60
            const totalPrice = backendData?.pricing?.total_price ?? (matCost + shipCost)
            const orderStatus = backendData?.status || 'queued'
            await env.DB.prepare(`
              INSERT INTO orders (
                order_id, job_id, status, customer_name, customer_phone,
                customer_email, shipping_method, shipping_store_name, shipping_store_id,
                material_cost, shipping_cost, total_price, raw_order_json
              ) VALUES (?, ?, ?, ?, ?, ?, '7-ELEVEN', ?, ?, ?, ?, ?, ?)
              ON CONFLICT(order_id) DO NOTHING
            `).bind(
              orderId,
              jobId,
              orderStatus,
              orderPayload.customer_name || '',
              orderPayload.customer_phone || '',
              orderPayload.customer_email || '',
              orderPayload.shipping_store_name || '',
              orderPayload.shipping_store_id || '',
              matCost,
              shipCost,
              totalPrice,
              JSON.stringify(backendData || orderPayload)
            ).run()
            console.log(`[D1] 訂單 ${orderId} 成功同步至 D1 資料庫 (狀態: ${orderStatus})`)
          } catch (err) {
            console.warn('[D1 Order Insert Error]:', err)
          }
        }
        if (ctx && typeof ctx.waitUntil === 'function') ctx.waitUntil(saveOrderD1Task())
        else saveOrderD1Task()
      }

      // 5.2 若管理員觸發開印下一批任務 (/api/v1/printer/dispatch-next)，同步更新 D1 為 printing
      if (url.pathname === '/api/v1/printer/dispatch-next' && response.ok && env.DB) {
        const clonedResp = response.clone()
        const syncDispatchTask = async () => {
          try {
            const data = await clonedResp.json()
            if (data?.dispatched && data?.order_id) {
              await env.DB.prepare("UPDATE orders SET status = 'printing' WHERE order_id = ?").bind(data.order_id).run()
              console.log(`[D1] 已同步更新訂單 ${data.order_id} 狀態為 printing`)
            }
          } catch (err) {
            console.warn('[D1 Dispatch Sync Error]:', err)
          }
        }
        if (ctx && typeof ctx.waitUntil === 'function') ctx.waitUntil(syncDispatchTask())
        else syncDispatchTask()
      }

      return response
    }

    // ── 5. 前端靜態網站託管 (Cloudflare Workers Assets) ─────────────────────
    return env.ASSETS.fetch(request)
  },
}
