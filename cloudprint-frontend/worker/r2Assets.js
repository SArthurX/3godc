/**
 * 1. G-code 切片檔直出 (/api/v1/gcode/:jobId)
 * 優先從 Cloudflare R2 邊緣儲存直接串流回傳（零佔用樹莓派頻寬）
 */
export async function handleGcodeStream(url, env) {
  const jobId = url.pathname.split('/').pop()
  if (jobId && env.R2_STORAGE) {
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

