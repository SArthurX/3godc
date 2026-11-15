/**
 * 1. G-code 切片檔直出 (/api/v1/gcode/:jobId)
 * 優先從 Cloudflare R2 邊緣儲存直接串流回傳（零佔用樹莓派頻寬）；
 * 若 R2 背景寫入尚未完成，支援以 remote_job_id 或 D1 紀錄向遠端切片器即時拉取。
 */
export async function handleGcodeStream(url, env) {
  const jobId = url.pathname.split('/').pop()
  if (!jobId) return null

  if (env.R2_STORAGE) {
    const object = await env.R2_STORAGE.get(`gcodes/${jobId}.gcode`)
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

  // R2 尚未寫入完成時，嘗試以 query 參數或 D1 查詢 remote_job_id 直接從遠端切片器串流
  if (env.REMOTE_SLICER_URL) {
    let remoteJobId = url.searchParams.get('remote_job_id') || ''
    if (!remoteJobId && env.DB) {
      try {
        const row = await env.DB.prepare('SELECT remote_job_id FROM slice_cache WHERE job_id = ?').bind(jobId).first()
        if (row?.remote_job_id) remoteJobId = String(row.remote_job_id)
      } catch (_) {}
    }

    if (remoteJobId && /^[a-zA-Z0-9_-]{6,64}$/.test(remoteJobId)) {
      try {
        const baseSlicer = env.REMOTE_SLICER_URL.replace(/\/slice\/?$/, '')
        const downloadHeaders = env.ORCA_API_KEY ? { Authorization: `Bearer ${env.ORCA_API_KEY}` } : {}
        const gcodeResp = await fetch(`${baseSlicer}/download/${encodeURIComponent(remoteJobId)}`, {
          headers: downloadHeaders,
        })
        if (gcodeResp.ok) {
          const headers = new Headers()
          headers.set('Content-Type', 'text/plain; charset=utf-8')
          headers.set('Cache-Control', 'public, max-age=604800, immutable')
          headers.set('Access-Control-Allow-Origin', '*')
          return new Response(gcodeResp.body, { headers })
        }
      } catch (_) {}
    }
  }

  return null
}

/**
 * 2. 原始模型 STL/3MF 檔案下載 (/api/v1/models/:hash)
 */
export async function handleModelDownload(url, env) {
  const hash = url.pathname.split('/').pop()
  if (hash && env.R2_STORAGE) {
    const object = await env.R2_STORAGE.get(`models/${hash}`)
    if (object) {
      const headers = new Headers()
      object.writeHttpMetadata(headers)
      headers.set('Content-Type', 'application/octet-stream')
      headers.set('Cache-Control', 'public, max-age=31536000, immutable')
      headers.set('Access-Control-Allow-Origin', '*')
      return new Response(object.body, { headers })
    }
  }
  return null
}

