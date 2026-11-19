import { jsonResponse } from './worker/utils.js'
import { handleGcodeStream, handleModelDownload, handleTimelapseStream } from './worker/r2Assets.js'
import { handleSliceEstimate } from './worker/slice.js'
import { handleOrderQuery } from './worker/orders.js'
import { handleBackendProxy } from './worker/proxy.js'

async function routeRequest(request, env, ctx) {
    const url = new URL(request.url)

    // ── 0. 邊緣安全防禦：Content-Length 強制檢查與內部端點阻斷 ──
    // 注意：/api/v1/slice-estimate 若 <= 25MB 可走 Cloudflare 邊緣切片快取；若大於 25MB（至 200MB）將直接串流轉發至後端依後台設定驗證上限
    const clHeader = request.headers.get('content-length')
    const clBytes = clHeader ? parseInt(clHeader, 10) : null
    if (url.pathname === '/api/v1/slice-estimate' && request.method === 'POST') {
      if (!clHeader) {
        return jsonResponse({ error: 'LENGTH_REQUIRED', detail: '上傳請求必須包含 Content-Length 標頭' }, 411)
      }
      if (isNaN(clBytes) || clBytes < 0) {
        return jsonResponse({ error: 'LENGTH_REQUIRED', detail: '無效的 Content-Length 標頭' }, 411)
      }
      if (clBytes > 200 * 1024 * 1024) {
        return jsonResponse({ error: 'PAYLOAD_TOO_LARGE', detail: '上傳模型大小超過 200MB 安全上限' }, 413)
      }
    } else if (clHeader && !isNaN(clBytes) && clBytes > 200 * 1024 * 1024) {
      return jsonResponse({ error: 'PAYLOAD_TOO_LARGE', detail: '上傳檔案大小超過 200MB 安全上限' }, 413)
    }

    if (
      url.pathname.startsWith('/docs') ||
      url.pathname.startsWith('/openapi.json') ||
      url.pathname.startsWith('/redoc') ||
      url.pathname.startsWith('/api/v1/internal/') ||
      url.pathname.startsWith('/api/v1/commerce/internal/')
    ) {
      return jsonResponse({ error: 'NOT_FOUND', detail: '找不到指定的端點' }, 404)
    }

    // ── 0.5 網站公開設定同步 (/api/v1/site-config)：從後端拉取即時材質/計價/公告，並合併 Worker Secret 聯絡資訊 ──
    if (url.pathname === '/api/v1/site-config' && request.method === 'GET') {
      const fallbackEmail = env.CONTACT_EMAIL || env.VITE_CONTACT_EMAIL || ''
      const fallbackPhone = env.CONTACT_PHONE || env.VITE_CONTACT_PHONE || ''
      const wsBaseUrl = env.TUNNEL_BACKEND_URL
        ? String(env.TUNNEL_BACKEND_URL).trim().replace(/^http/i, 'ws').replace(/\/+$/, '')
        : ''
      if (env.TUNNEL_BACKEND_URL) {
        try {
          const targetUrl = new URL('/api/v1/site-config', env.TUNNEL_BACKEND_URL)
          const headers = {}
          if (env.CF_ACCESS_CLIENT_ID && env.CF_ACCESS_CLIENT_SECRET) {
            headers['CF-Access-Client-Id'] = env.CF_ACCESS_CLIENT_ID
            headers['CF-Access-Client-Secret'] = env.CF_ACCESS_CLIENT_SECRET
          }
          const resp = await fetch(targetUrl.toString(), {
            headers,
            signal: AbortSignal.timeout(2500),
          })
          if (resp.ok) {
            const backendCfg = await resp.json()
            return jsonResponse(
              {
                ...backendCfg,
                email: backendCfg?.email || fallbackEmail,
                phone: backendCfg?.phone || fallbackPhone,
                ws_base_url: wsBaseUrl || backendCfg?.ws_base_url || '',
              },
              200,
              { 'Cache-Control': 'public, max-age=15' }
            )
          }
        } catch (_) {}
      }
      return jsonResponse(
        {
          email: fallbackEmail,
          phone: fallbackPhone,
          ws_base_url: wsBaseUrl,
        },
        200,
        { 'Cache-Control': 'public, max-age=15' }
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

    // ── 2.5 列印縮時影片 MP4 R2 邊緣串流 (/api/v1/timelapses/:filename) ──
    if (url.pathname.startsWith('/api/v1/timelapses/') && request.method === 'GET') {
      const resp = await handleTimelapseStream(request, url, env)
      if (resp) return resp
    }

    // ── 3. 雲原生切片估價直連 (/api/v1/slice-estimate) ──
    if (
      url.pathname === '/api/v1/slice-estimate' &&
      request.method === 'POST' &&
      (clBytes === null || clBytes <= 25 * 1024 * 1024)
    ) {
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
      const resp = await handleOrderQuery(request, url, env, ctx)
      if (resp) return resp
    }

    // ── 5. 其他 /api/* 請求代理轉發到樹莓派後端 ──
    if (url.pathname.startsWith('/api/')) {
      return handleBackendProxy(request, url, env, ctx)
    }

    // ── 6. 前端靜態網站託管 (Cloudflare Workers Assets) ──
    return env.ASSETS.fetch(request)
}

export default {
  async fetch(request, env, ctx) {
    const resp = await routeRequest(request, env, ctx)
    if (env.ENVIRONMENT === 'development' && resp instanceof Response) {
      const headers = new Headers(resp.headers)
      headers.set('X-Robots-Tag', 'noindex, nofollow, noarchive')
      return new Response(resp.body, {
        status: resp.status,
        statusText: resp.statusText,
        headers,
      })
    }
    return resp
  },
}
