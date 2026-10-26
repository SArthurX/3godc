export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url)

    // 1. 若請求 G-code 切片檔 (/api/v1/gcode/:jobId)，優先從 R2 邊緣儲存直接串流回傳 (零佔用樹莓派頻寬)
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

    // 2. 攔截所有其他 /api/* 請求並代理轉發到樹莓派後端 (api.quantumiceball.com)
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

      const response = await fetch(newRequest)

      // 3. 切片試算完成時 (/api/v1/slice-estimate)，在背景將 G-code 自動同步備份至 R2
      if (url.pathname === '/api/v1/slice-estimate' && response.ok && env.R2_STORAGE) {
        try {
          const cloneResp = response.clone()
          const data = await cloneResp.json()
          const jobId = data?.job_id
          const remoteJobId = data?.remote_job_id
          if (jobId) {
            const syncTask = async () => {
              try {
                // 若 R2 已存在，直接跳過無需重複抓取
                const existing = await env.R2_STORAGE.head(`gcodes/${jobId}.gcode`)
                if (existing) {
                  return
                }

                let downloadUrl = null
                if (remoteJobId && env.REMOTE_SLICER_URL) {
                  const baseSlicer = env.REMOTE_SLICER_URL.replace(/\/slice\/?$/, '')
                  downloadUrl = `${baseSlicer}/download/${remoteJobId}`
                } else if (targetUrl?.origin) {
                  downloadUrl = `${targetUrl.origin}/api/v1/gcode/${jobId}`
                }

                if (downloadUrl) {
                  const gcodeResp = await fetch(downloadUrl)
                  if (gcodeResp.ok) {
                    await env.R2_STORAGE.put(`gcodes/${jobId}.gcode`, gcodeResp.body, {
                      httpMetadata: { contentType: 'text/plain; charset=utf-8' },
                    })
                    console.log(`[R2] G-code ${jobId}.gcode successfully saved to R2`)
                  }
                }
              } catch (err) {
                console.warn('[R2 Sync Error]:', err)
              }
            }

            if (ctx && typeof ctx.waitUntil === 'function') {
              ctx.waitUntil(syncTask())
            } else {
              syncTask()
            }
          }
        } catch (_) {}
      }

      return response
    }

    // 4. 非 /api/ 請求交由 Cloudflare Workers Assets 託管的靜態頁面處理
    return env.ASSETS.fetch(request)
  },
}

