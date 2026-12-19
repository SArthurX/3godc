import { jsonResponse } from './worker/utils.js'
import { handleGcodeStream, handleModelDownload, handleTimelapseStream } from './worker/r2Assets.js'
import { handleSliceEstimate } from './worker/slice.js'
import { handleOrderQuery } from './worker/orders.js'
import { handleBackendProxy } from './worker/proxy.js'
import {
  handleRobotsTxt,
  handleSitemapXml,
  handleLlmsTxt,
  enhanceHtmlResponse,
} from './worker/seo.js'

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

    // ── 0.2 SEO / AEO / GEO 邊緣端點 (/robots.txt, /sitemap.xml, /llms.txt, /llms-full.txt) ──
    if (request.method === 'GET' || request.method === 'HEAD') {
      if (url.pathname === '/robots.txt') {
        return handleRobotsTxt(url, env)
      }
      if (url.pathname === '/sitemap.xml') {
        return handleSitemapXml(url, env)
      }
      if (url.pathname === '/llms.txt') {
        return handleLlmsTxt(url, env, { full: false })
      }
      if (url.pathname === '/llms-full.txt') {
        return handleLlmsTxt(url, env, { full: true })
      }
    }

    // ── 0.5 網站公開設定同步 (/api/v1/site-config)：從後端拉取即時材質/計價/公告，並合併 Worker Secret 聯絡資訊 ──
    if (url.pathname === '/api/v1/site-config' && request.method === 'GET') {
      const fallbackEmail = env.CONTACT_EMAIL || env.VITE_CONTACT_EMAIL || ''
      const fallbackPhone = env.CONTACT_PHONE || env.VITE_CONTACT_PHONE || ''
      const fallbackLineUrl = env.CONTACT_LINE_URL || env.VITE_CONTACT_LINE_URL || ''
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
                line_url: backendCfg?.line_url || fallbackLineUrl,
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
          line_url: fallbackLineUrl,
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

    // ── 6. 前端靜態網站託管 (Cloudflare Workers Assets) + 邊緣 SEO / AEO / GEO 強化 ──
    const isHtmlNavigation =
      (request.method === 'GET' || request.method === 'HEAD') &&
      (!/\.[a-z0-9]{2,6}$/i.test(url.pathname) || url.pathname.endsWith('.html'))

    let assetRequest = request
    let cleanHeaders = null
    if (isHtmlNavigation) {
      // 移除條件式快取標頭，確保能取得完整 200 HTML 供 HTMLRewriter 注入最新動態 SEO/JSON-LD
      cleanHeaders = new Headers(request.headers)
      cleanHeaders.delete('if-none-match')
      cleanHeaders.delete('if-modified-since')
      assetRequest = new Request(request.url, {
        method: request.method,
        headers: cleanHeaders,
      })
    }

    let assetResp = await env.ASSETS.fetch(assetRequest)
    if (isHtmlNavigation) {
      // not_found_handling="none" 下，SPA 路由（如 /guide、/contact）需由 Worker 明確回落至根目錄 index.html，
      // 避免缺失的 /assets/*.js 誤回 200 text/html 造成動態載入 MIME 錯誤
      if (assetResp.status === 404 && url.pathname !== '/') {
        const spaRootUrl = new URL('/', url.origin)
        assetResp = await env.ASSETS.fetch(
          new Request(spaRootUrl.toString(), {
            method: request.method,
            headers: cleanHeaders || request.headers,
          })
        )
      }
      return enhanceHtmlResponse(assetResp, url, env)
    }

    // 靜態資源路徑（如舊版已移除的 /assets/*.js）若意外回傳 HTML，強制改回 404 讓前端自動復原
    const assetContentType = (assetResp.headers.get('content-type') || '').toLowerCase()
    if (assetResp.status === 200 && assetContentType.includes('text/html')) {
      return new Response('Not Found', {
        status: 404,
        headers: { 'Content-Type': 'text/plain; charset=utf-8', 'Cache-Control': 'no-store' },
      })
    }
    return assetResp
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
