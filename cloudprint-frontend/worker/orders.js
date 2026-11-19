import { jsonResponse, runBackground } from './utils.js'

function safeCompare(a, b) {
  if (typeof a !== 'string' || typeof b !== 'string' || a.length !== b.length) return false
  let diff = 0
  for (let i = 0; i < a.length; i++) {
    diff |= a.charCodeAt(i) ^ b.charCodeAt(i)
  }
  return diff === 0
}

function maskPhone(p) {
  const d = (p || '').replace(/\D/g, '')
  return d.length >= 10 ? `${d.slice(0, 4)}-***-${d.slice(-3)}` : '***'
}

function maskName(n) {
  if (!n) return ''
  return n.length <= 1 ? n : n.length === 2 ? n[0] + '*' : n[0] + '*'.repeat(n.length - 2) + n[n.length - 1]
}

function maskEmail(e) {
  if (!e || !e.includes('@')) return ''
  const [local, dom] = e.split('@')
  return (local.length <= 2 ? local[0] + '*' : local[0] + '***' + local.slice(-1)) + '@' + dom
}

/**
 * 4. 訂單查詢與 D1 雲端高可用讀取 (GET /api/v1/orders/:orderId 或 POST /api/v1/orders/lookup)
 */
export async function handleOrderQuery(request, url, env, ctx) {
  if (!env.DB) return null

  let bodyObj = null
  let bodyText = null
  if (request.method === 'POST') {
    try {
      bodyText = await request.text()
      bodyObj = JSON.parse(bodyText || '{}')
    } catch (_) {
      return jsonResponse({ detail: '請求格式錯誤。' }, 400)
    }
  }

  const orderId = (request.method === 'POST' ? bodyObj?.order_id : url.pathname.split('/').pop())?.trim()
  if (!orderId) return jsonResponse({ detail: '缺少訂單編號。' }, 400)

  try {
    // 優先向樹莓派取得 Moonraker 即時進度與溫度（若樹莓派離線則回傳 D1 備援）
    if (env.TUNNEL_BACKEND_URL) {
      try {
        const targetUrl = new URL(url.pathname, env.TUNNEL_BACKEND_URL)
        const rpiHeaders = { host: targetUrl.host }
        if (env.CF_ACCESS_CLIENT_ID && env.CF_ACCESS_CLIENT_SECRET) {
          rpiHeaders['CF-Access-Client-Id'] = env.CF_ACCESS_CLIENT_ID
          rpiHeaders['CF-Access-Client-Secret'] = env.CF_ACCESS_CLIENT_SECRET
        }
        const auth = request.headers.get('authorization')
        if (auth) rpiHeaders['authorization'] = auth
        const orderTok = request.headers.get('x-order-token') || bodyObj?.token
        if (orderTok) rpiHeaders['x-order-token'] = orderTok
        if (request.method === 'POST') {
          rpiHeaders['content-type'] = 'application/json'
          rpiHeaders['x-cloudprint-client'] = request.headers.get('x-cloudprint-client') || '1'
        }

        const rpiResp = await fetch(targetUrl.toString(), {
          method: request.method,
          headers: rpiHeaders,
          body: request.method === 'POST' ? bodyText : undefined,
          signal: AbortSignal.timeout(3000),
        })
        if (rpiResp.status === 403 || rpiResp.status === 404) {
          return rpiResp
        }
        if (rpiResp.ok) {
          const enriched = await rpiResp.json()
          if (env.DB && enriched?.status) {
            const targetId = enriched.id || enriched.orderId || orderId
            const syncedPrinterId = enriched.printer_id || ''
            runBackground(ctx, async () => {
              try {
                await env.DB.prepare(
                  "UPDATE orders SET status = ?, printer_id = COALESCE(NULLIF(?, ''), printer_id), updated_at = CURRENT_TIMESTAMP WHERE order_id = ? AND (status != ? OR (printer_id != ? AND ? != ''))"
                )
                  .bind(enriched.status, syncedPrinterId, targetId, enriched.status, syncedPrinterId, syncedPrinterId)
                  .run()
              } catch (syncErr) {
                console.warn('[D1 Order Status Sync Warning]:', syncErr)
              }
            })
          }
          return jsonResponse(enriched)
        }
      } catch (_) {}
    }

    const row = await env.DB.prepare('SELECT * FROM orders WHERE order_id = ?').bind(orderId).first()
    if (!row) {
      return jsonResponse({ detail: '找不到指定的訂單紀錄，或驗證資訊不相符。' }, 404)
    }

    // 驗證 access_token 或電話（僅接受標頭與 POST body，不接受 URL query）
    const reqToken = request.headers.get('x-order-token') || bodyObj?.token
    const reqPhone = (bodyObj?.phone || '')?.replace(/\D/g, '')
    let rawData = {}
    try {
      rawData = JSON.parse(row.raw_order_json || '{}')
    } catch (_) {}

    const expectedToken = rawData?.access_token
    const storedPhone = (row.customer_phone || '').replace(/\D/g, '')

    const tokenMatch = reqToken && expectedToken && safeCompare(reqToken, expectedToken)
    const phoneMatch =
      reqPhone && storedPhone && reqPhone.length >= 8 && (reqPhone === storedPhone || storedPhone.endsWith(reqPhone))

    if (!tokenMatch && !phoneMatch) {
      return jsonResponse({ detail: '找不到指定的訂單紀錄，或驗證資訊不相符。' }, 404)
    }

    return jsonResponse({
      id: row.order_id,
      orderId: row.order_id,
      printer_id: row.printer_id || '',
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
    })
  } catch (d1OrderErr) {
    console.warn('[D1 Order Query Error]:', d1OrderErr)
    return null
  }
}

