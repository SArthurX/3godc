import { ref } from 'vue'
import { pricingInfo, siteMeta, slicerConfig } from './useSiteConfig.js'

/**
 * 快取鍵產生器：結合檔案指紋、縮放、擺放策略與目前啟用設定檔／費率雜湊
 */
export function getSliceCacheKey(file, scale = 100, orientation = 'original') {
  if (!file) return ''
  const fileId = `${file.name}_${file.size}_${file.lastModified || ''}`
  const cfgTag = `${slicerConfig.activeProfileId || 'def'}_${slicerConfig.configHash || 'h'}_${pricingInfo.pricePerGram}_${pricingInfo.minPrintFee}_${pricingInfo.cvsShippingFee}_${pricingInfo.freeShippingThreshold}`
  return `${fileId}_${Math.round(scale)}_${orientation}_${cfgTag}`
}

// 模組級記憶體快取：同一 Session 內切換擺放或縮放時秒開 (0ms)
const estimateCache = new Map()

/**
 * Slice Estimate API Composable
 * CloudPrint — 3D Printing Service Platform
 */
export function useSliceEstimate() {
  const loading = ref(false)
  const result = ref(null)
  const error = ref(null)
  const errorInfo = ref(null) // 後端結構化錯誤（code、尺寸、建議縮放比例等）
  let requestSeq = 0
  let controller = null

  /**
   * 檢查當前組合是否已有本機快取
   */
  const hasCache = (file, scale = 100, orientation = 'original') => {
    const key = getSliceCacheKey(file, scale, orientation)
    return Boolean(key && estimateCache.has(key))
  }

  /**
   * 取得指定組合的快取結果
   */
  const getCached = (file, scale = 100, orientation = 'original') => {
    const key = getSliceCacheKey(file, scale, orientation)
    return key ? estimateCache.get(key) || null : null
  }

  /**
   * 清除前端切片快取（必要時）
   */
  const clearCache = () => {
    estimateCache.clear()
  }

  /**
   * Resets estimate result and error state.
   */
  const reset = () => {
    requestSeq++
    controller?.abort()
    result.value = null
    error.value = null
    errorInfo.value = null
    loading.value = false
  }

  /**
   * Sends the STL file to the slice estimate API endpoint.
   * @param {File} file - STL file to estimate
   * @param {number} [scale=100] - 等比例縮放百分比
   * @param {string} [orientation='original'] - 擺放策略: original | ground_largest | algorithm_best
   * @returns {Promise<Object|null>} Slice estimate result or null on failure
   */
  const estimate = async (file, scale = 100, orientation = 'original') => {
    if (!file) {
      error.value = '請選擇有效的 STL 檔案'
      return null
    }

    const key = getSliceCacheKey(file, scale, orientation)

    // 1. 命中快取：直接秒回，中止先前可能正在發送的請求
    if (key && estimateCache.has(key)) {
      controller?.abort()
      loading.value = false
      error.value = null
      errorInfo.value = null
      const cached = estimateCache.get(key)
      result.value = cached
      return cached
    }

    // 2. 未命中快取：新請求取代舊請求
    controller?.abort()
    controller = new AbortController()
    const seq = ++requestSeq
    const signal = controller.signal

    loading.value = true
    error.value = null
    errorInfo.value = null
    result.value = null

    try {
      const formData = new FormData()
      formData.append('file', file)
      formData.append('scale', String(scale))
      formData.append('orientation', orientation)

      const response = await fetch('/api/v1/slice-estimate', {
        method: 'POST',
        headers: {
          'X-CloudPrint-Client': '1',
        },
        body: formData,
        signal,
      })

      if (!response.ok) {
        let body = null
        try {
          body = await response.json()
        } catch {
          // 非 JSON 回應，使用預設訊息
        }
        if (seq !== requestSeq) return null
        const detail = body?.detail
        // 後端結構化錯誤：{ error, detail, ... }
        if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
          errorInfo.value = { code: detail.error, ...detail }
          error.value = detail.detail || '切片失敗，請稍後再試'
        } else if (typeof detail === 'string') {
          error.value = detail
        } else if (Array.isArray(detail)) {
          error.value = detail
            .map((item) => item?.msg || item?.message || JSON.stringify(item))
            .join('；')
        } else if (response.status === 400) {
          error.value = '檔案格式不正確'
        } else if (response.status === 413) {
          error.value = `檔案大小超過 ${siteMeta.maxUploadSizeMb}MB 限制`
        } else if (response.status === 504) {
          error.value = '切片超時，模型可能過於複雜'
        } else if (response.status === 422) {
          error.value = '請求參數驗證失敗，請檢查檔案格式'
        } else {
          error.value = '伺服器連線錯誤，請稍後再試'
        }
        return null
      }

      const data = await response.json()
      if (seq !== requestSeq) return null

      // 儲存至記憶體快取
      if (key) {
        estimateCache.set(key, data)
      }

      result.value = data
      return data
    } catch (err) {
      if (err?.name === 'AbortError' || seq !== requestSeq) return null
      error.value = '伺服器連線錯誤，請稍後再試'
      return null
    } finally {
      if (seq === requestSeq) loading.value = false
    }
  }

  return {
    estimate,
    loading,
    result,
    error,
    errorInfo,
    reset,
    hasCache,
    getCached,
    clearCache,
  }
}
