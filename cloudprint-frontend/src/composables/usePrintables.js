import { ref } from 'vue'

/**
 * Printables 匯入：解析網址 → 選擇 STL → 下載成 File，
 * 之後交給既有的預覽與切片報價流程。
 */
export function usePrintables() {
  const status = ref('idle') // idle | resolving | choosing | downloading
  const error = ref('')
  const errorCode = ref('')
  const model = ref(null) // { model_id, name, author, license, url, files }

  const reset = () => {
    status.value = 'idle'
    error.value = ''
    errorCode.value = ''
    model.value = null
  }

  async function readError(resp, fallback) {
    const fallbackCode = `HTTP_${resp.status}`
    try {
      const body = await resp.json()
      const d = body?.detail
      if (d && typeof d === 'object' && d.detail) {
        return { code: d.error || fallbackCode, message: d.detail }
      }
      if (typeof d === 'string') {
        return { code: fallbackCode, message: d }
      }
    } catch {
      // 非 JSON 回應（例如 Cloudflare 502 HTML 頁）
    }
    return { code: fallbackCode, message: fallback }
  }

  /** 解析網址，成功後 model 有值；回傳 model 或 null */
  async function resolve(url) {
    error.value = ''
    errorCode.value = ''
    model.value = null
    const trimmed = (url || '').trim()
    if (!trimmed) {
      error.value = '請貼上 Printables 模型網址'
      errorCode.value = 'INVALID_URL'
      return null
    }
    status.value = 'resolving'
    try {
      const resp = await fetch('/api/v1/printables/resolve', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CloudPrint-Client': '1',
        },
        body: JSON.stringify({ url: trimmed }),
      })
      if (!resp.ok) {
        const err = await readError(resp, '無法解析此網址，請稍後再試')
        error.value = err.message
        errorCode.value = err.code
        status.value = 'idle'
        return null
      }
      model.value = await resp.json()
      status.value = 'choosing'
      return model.value
    } catch {
      error.value = '伺服器連線錯誤，請稍後再試'
      errorCode.value = 'NETWORK_ERROR'
      status.value = 'idle'
      return null
    }
  }

  /** 下載指定檔案，回傳 File；失敗回傳 null */
  async function download(file) {
    if (!model.value) return null
    error.value = ''
    errorCode.value = ''
    status.value = 'downloading'
    try {
      const resp = await fetch('/api/v1/printables/stl', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CloudPrint-Client': '1',
        },
        body: JSON.stringify({ model_id: model.value.model_id, file_id: file.id }),
      })
      if (!resp.ok) {
        const err = await readError(resp, 'STL 下載失敗，請稍後再試')
        error.value = err.message
        errorCode.value = err.code
        status.value = 'choosing'
        return null
      }
      const blob = await resp.blob()
      // 若原檔名是 .3mf，後端已轉換為 STL，檔名應轉為 .stl 避免切片端誤判
      const stlName = file.name.replace(/\.3mf$/i, '.stl')
      return new File([blob], stlName, { type: 'model/stl' })
    } catch {
      error.value = '伺服器連線錯誤，請稍後再試'
      errorCode.value = 'NETWORK_ERROR'
      status.value = 'choosing'
      return null
    }
  }

  return { status, error, errorCode, model, resolve, download, reset }
}
