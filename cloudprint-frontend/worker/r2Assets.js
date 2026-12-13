/**
 * 1. G-code 切片檔直出 (/api/v1/gcode/:jobId)
 * 優先從 Cloudflare R2 邊緣儲存直接串流回傳（零佔用後端頻寬）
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

const TIMELAPSE_NAME_RE = /^[A-Za-z0-9_-]+_[0-9a-f]{24}\.mp4$/

/**
 * 3. 列印縮時影片 MP4 邊緣串流 (/api/v1/timelapses/:filename)
 * 支援 HTTP Range (206 Partial Content)，供手機與瀏覽器原生播放拖曳進度條
 */
export async function handleTimelapseStream(request, url, env) {
  const filename = url.pathname.split('/').pop() || ''
  if (!TIMELAPSE_NAME_RE.test(filename) || !env.R2_STORAGE) {
    return null
  }
  const forceDownload = url.searchParams.get('download') === '1'
  const rangeHeader = forceDownload ? null : request.headers.get('range')
  const object = await env.R2_STORAGE.get(
    `timelapses/${filename}`,
    rangeHeader ? { range: request.headers } : undefined
  )
  if (!object) {
    return new Response('Timelapse not found or expired', { status: 404 })
  }

  const headers = new Headers()
  object.writeHttpMetadata(headers)
  headers.set('etag', object.httpEtag)
  headers.set('Content-Type', 'video/mp4')
  headers.set('Accept-Ranges', 'bytes')
  headers.set('Cache-Control', 'public, max-age=2592000, immutable')

  if (forceDownload) {
    const orderPrefix = filename.replace(/_[0-9a-f]{24}\.mp4$/, '')
    const downloadName = orderPrefix ? `${orderPrefix}_timelapse.mp4` : filename
    headers.set('Content-Disposition', `attachment; filename="${downloadName}"`)
  }

  if (rangeHeader && object.range) {
    const offset = object.range.offset ?? 0
    const length = object.range.length ?? object.size - offset
    const end = Math.max(offset, offset + length - 1)
    headers.set('Content-Range', `bytes ${offset}-${end}/${object.size}`)
    headers.set('Content-Length', String(length))
    return new Response(object.body, { status: 206, headers })
  }

  headers.set('Content-Length', String(object.size))
  return new Response(object.body, { status: 200, headers })
}

