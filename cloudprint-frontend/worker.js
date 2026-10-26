export default {
  async fetch(request, env) {
    const url = new URL(request.url)

    // 攔截所有 /api/* 請求並代理轉發到本地 Tunnel 後端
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

      const newRequest = new Request(targetUrl.toString(), {
        method: request.method,
        headers: newHeaders,
        body: request.body,
        redirect: 'follow',
      })

      return fetch(newRequest)
    }

    // 非 /api/ 請求交由 Cloudflare Workers Assets 託管的靜態頁面處理
    return env.ASSETS.fetch(request)
  },
}
