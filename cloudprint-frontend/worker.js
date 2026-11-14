import { jsonResponse } from './worker/utils.js'
import { handleGcodeStream, handleModelDownload } from './worker/r2Assets.js'
import { handleSliceEstimate } from './worker/slice.js'
import { handleOrderQuery } from './worker/orders.js'
import { handleBackendProxy } from './worker/proxy.js'

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url)

    // ── 0. 邊緣安全防禦：Content-Length 強制檢查 (25MB/50MB) 與內部端點阻斷 ──
    const clHeader = request.headers.get('content-length')
    if (url.pathname === '/api/v1/slice-estimate' && request.method === 'POST') {
      if (!clHeader) {
        return jsonResponse({ error: 'LENGTH_REQUIRED', detail: '上傳請求必須包含 Content-Length 標頭' }, 411)
      }
      const clBytes = parseInt(clHeader, 10)
      if (isNaN(clBytes) || clBytes < 0) {
        return jsonResponse({ error: 'LENGTH_REQUIRED', detail: '無效的 Content-Length 標頭' }, 411)
      }
      if (clBytes > 25 * 1024 * 1024) {
        return jsonResponse({ error: 'PAYLOAD_TOO_LARGE', detail: '上傳模型大小超過 25MB 邊緣切片上限' }, 413)
      }
    } else if (clHeader) {
      const clBytes = parseInt(clHeader, 10)
      if (!isNaN(clBytes) && clBytes > 50 * 1024 * 1024) {
        return jsonResponse({ error: 'PAYLOAD_TOO_LARGE', detail: '上傳檔案大小超過 50MB 上限' }, 413)
      }
    }

    if (
      url.pathname.startsWith('/docs') ||
      url.pathname.startsWith('/openapi.json') ||
      url.pathname.startsWith('/redoc') ||
      url.pathname.startsWith('/api/v1/admin/')
    ) {
      return jsonResponse({ error: 'NOT_FOUND', detail: '找不到指定的端點' }, 404)
    }

    // ── 0.5 網站公開聯絡資訊 (/api/v1/site-config) ──
    if (url.pathname === '/api/v1/site-config' && request.method === 'GET') {
      return jsonResponse(
        {
          email: env.CONTACT_EMAIL || env.VITE_CONTACT_EMAIL || '',
          phone: env.CONTACT_PHONE || env.VITE_CONTACT_PHONE || '',
        },
        200,
        { 'Cache-Control': 'public, max-age=60' }
      )
    }

    // ── 1. G-code 切片檔 R2 邊緣直出 (/api/v1/gcode/:jobId) ──
    if (url.pathname.startsWith('/api/v1/gcode/')) {
      const resp = await handleGcodeStream(url, env)
      if (resp) return resp
    }

    // ── 2. 原始模型 STL/3MF R2 邊緣下載 (/api/v1/models/:hash) ──
    if (url.pathname.startsWith('/api/v1/models/')) {
      const resp = await handleModelDownload(url, env)
      if (resp) return resp
    }

    // ── 3. 雲原生切片估價直連 (/api/v1/slice-estimate) ──
    if (url.pathname === '/api/v1/slice-estimate' && request.method === 'POST') {
      const resp = await handleSliceEstimate(request, env, ctx)
      if (resp) return resp
    }

    // ── 4. 訂單查詢與 D1 高可用讀取 (GET /api/v1/orders/:orderId 或 POST /api/v1/orders/lookup) ──
    // 注意：/api/v1/orders/:id/stream 為 SSE 長連線，必須放行給 handleBackendProxy 直通後端
    if (
      url.pathname.startsWith('/api/v1/orders/') &&
      !url.pathname.endsWith('/stream') &&
      (request.method === 'GET' || (request.method === 'POST' && url.pathname === '/api/v1/orders/lookup')) &&
      env.DB
    ) {
      const resp = await handleOrderQuery(request, url, env)
      if (resp) return resp
    }

    // ── 5. 其他 /api/* 請求代理轉發到樹莓派後端 ──
    if (url.pathname.startsWith('/api/')) {
      return handleBackendProxy(request, url, env, ctx)
    }

    // ── 6. 前端靜態網站託管 (Cloudflare Workers Assets) ──
    return env.ASSETS.fetch(request)
  },
}
