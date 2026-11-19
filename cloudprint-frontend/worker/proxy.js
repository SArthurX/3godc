import { jsonResponse, runBackground } from './utils.js'

/**
 * 5. 其他 /api/* 請求代理轉發到樹莓派後端，並同步訂單狀態至 Cloudflare D1
 */
export async function handleBackendProxy(request, url, env, ctx) {
  const backendBase = env.TUNNEL_BACKEND_URL
  if (!backendBase) {
    return jsonResponse({ error: 'Backend tunnel URL not configured in TUNNEL_BACKEND_URL' }, 502)
  }

  // 緊急停止端點必須帶有管理員授權或訂單 Token，邊緣層先行防禦
  if (url.pathname === '/api/v1/printer/emergency-stop') {
    const auth = request.headers.get('authorization')
    const orderTok = request.headers.get('x-order-token') || url.searchParams.get('token')
    if (!auth && !orderTok) {
      return jsonResponse(
        { error: 'FORBIDDEN', detail: '緊急停止端點需要有效管理員憑證或進行中訂單 Token。' },
        403
      )
    }
  }

  const targetUrl = new URL(url.pathname + url.search, backendBase)
  const newHeaders = new Headers(request.headers)
  newHeaders.set('host', targetUrl.host)

  if (env.CF_ACCESS_CLIENT_ID && env.CF_ACCESS_CLIENT_SECRET) {
    newHeaders.set('CF-Access-Client-Id', env.CF_ACCESS_CLIENT_ID)
    newHeaders.set('CF-Access-Client-Secret', env.CF_ACCESS_CLIENT_SECRET)
  }

  let orderPayload = null
  const isCheckoutEndpoint =
    (url.pathname === '/api/v1/printer/print-local' || url.pathname === '/api/v1/commerce/checkout') &&
    request.method === 'POST'
  if (isCheckoutEndpoint) {
    try {
      orderPayload = await request.clone().json()
    } catch (_) {}
  }

  const response = await fetch(
    new Request(targetUrl.toString(), {
      method: request.method,
      headers: newHeaders,
      body: request.body,
      redirect: 'follow',
    })
  )

  // 5.1 若下單成功，非同步寫入 Cloudflare D1 orders 資料庫
  if (isCheckoutEndpoint && response.ok && env.DB && orderPayload) {
    const clonedResp = response.clone()
    runBackground(ctx, async () => {
      try {
        let backendData = null
        try {
          backendData = await clonedResp.json()
        } catch (_) {}
        const orderId = backendData?.order_id || orderPayload.order_id || `CP${Date.now()}`
        const jobId =
          orderPayload.job_id ||
          String(orderPayload.gcode_filename || backendData?.filename || '').replace(/\.gcode$/i, '')
        const printerId = backendData?.printer_id || orderPayload.printer_id || ''
        const matCost = backendData?.pricing?.material_cost ?? 80
        const shipCost = backendData?.pricing?.shipping_cost ?? 60
        const totalPrice = backendData?.pricing?.total_price ?? matCost + shipCost
        const orderStatus = backendData?.status || 'queued'
        await env.DB.prepare(`
          INSERT INTO orders (
            order_id, job_id, printer_id, status, customer_name, customer_phone,
            customer_email, shipping_method, shipping_store_name, shipping_store_id,
            material_cost, shipping_cost, total_price, raw_order_json
          ) VALUES (?, ?, ?, ?, ?, ?, ?, '7-ELEVEN', ?, ?, ?, ?, ?, ?)
          ON CONFLICT(order_id) DO NOTHING
        `)
          .bind(
            orderId,
            jobId,
            printerId,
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
          )
          .run()
        console.log(`[D1] 訂單 ${orderId} 成功同步至 D1 資料庫 (狀態: ${orderStatus}, 機台: ${printerId || 'default'})`)
      } catch (err) {
        console.warn('[D1 Order Insert Error]:', err)
      }
    })
  }

  // 5.2 若管理員觸發開印下一批任務 (/api/v1/printer/dispatch-next 或 /api/v1/admin/printer/dispatch)，同步更新 D1 為 printing
  if (
    (url.pathname === '/api/v1/printer/dispatch-next' || url.pathname === '/api/v1/admin/printer/dispatch') &&
    response.ok &&
    env.DB
  ) {
    const clonedResp = response.clone()
    runBackground(ctx, async () => {
      try {
        const data = await clonedResp.json()
        if (data?.dispatched && data?.order_id) {
          await env.DB.prepare(
            "UPDATE orders SET status = 'printing', printer_id = COALESCE(NULLIF(?, ''), printer_id), updated_at = CURRENT_TIMESTAMP WHERE order_id = ?"
          )
            .bind(data.printer_id || '', data.order_id)
            .run()
          console.log(`[D1] 已同步更新訂單 ${data.order_id} 狀態為 printing (機台: ${data.printer_id || 'default'})`)
        }
      } catch (err) {
        console.warn('[D1 Dispatch Sync Error]:', err)
      }
    })
  }

  // 5.3 若管理員後台核准/取消/改派機台/標記狀態/刪除訂單，同步更新 Cloudflare D1
  if (url.pathname.startsWith('/api/v1/admin/orders/') && response.ok && env.DB) {
    const clonedResp = response.clone()
    const parts = url.pathname.split('/')
    const targetOrderId = parts[5] || ''
    if (request.method === 'DELETE' && targetOrderId) {
      runBackground(ctx, async () => {
        try {
          await env.DB.prepare('DELETE FROM orders WHERE order_id = ?').bind(targetOrderId).run()
        } catch (err) {
          console.warn('[D1 Admin Delete Sync Error]:', err)
        }
      })
    } else if (request.method === 'POST' && targetOrderId) {
      runBackground(ctx, async () => {
        try {
          const data = await clonedResp.json()
          const nextStatus = data?.order?.status || ''
          const nextPrinterId = data?.order?.printer_id || data?.printer_id || ''
          if (nextStatus || nextPrinterId) {
            await env.DB.prepare(
              "UPDATE orders SET status = COALESCE(NULLIF(?, ''), status), printer_id = COALESCE(NULLIF(?, ''), printer_id), updated_at = CURRENT_TIMESTAMP WHERE order_id = ?"
            )
              .bind(nextStatus, nextPrinterId, targetOrderId)
              .run()
          }
        } catch (err) {
          console.warn('[D1 Admin Order Sync Error]:', err)
        }
      })
    }
  }

  return response
}

