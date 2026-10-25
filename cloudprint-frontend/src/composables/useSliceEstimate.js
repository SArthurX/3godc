import { ref } from 'vue'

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

    // 新請求取代舊請求：中止舊的，並忽略任何遲到的回應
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
          error.value = '檔案大小超過 50MB 限制'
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
  }
}
