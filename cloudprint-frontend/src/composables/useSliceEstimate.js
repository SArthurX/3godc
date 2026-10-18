import { ref } from 'vue'

/**
 * Slice Estimate API Composable
 * CloudPrint — 3D Printing Service Platform
 */
export function useSliceEstimate() {
  const loading = ref(false)
  const result = ref(null)
  const error = ref(null)

  /**
   * Resets estimate result and error state.
   */
  const reset = () => {
    result.value = null
    error.value = null
    loading.value = false
  }

  /**
   * Sends the STL file to the slice estimate API endpoint.
   * @param {File} file - STL file to estimate
   * @returns {Promise<Object|null>} Slice estimate result or null on failure
   */
  const estimate = async (file) => {
    if (!file) {
      error.value = '請選擇有效的 STL 檔案'
      return null
    }

    loading.value = true
    error.value = null
    result.value = null

    try {
      const formData = new FormData()
      formData.append('file', file)

      const response = await fetch('/api/v1/slice-estimate', {
        method: 'POST',
        body: formData,
      })

      if (!response.ok) {
        if (response.status === 400) {
          error.value = '檔案格式不正確'
        } else if (response.status === 413) {
          error.value = '檔案大小超過 50MB 限制'
        } else if (response.status === 422) {
          try {
            const errorData = await response.json()
            if (typeof errorData?.detail === 'string') {
              error.value = errorData.detail
            } else if (Array.isArray(errorData?.detail)) {
              error.value = errorData.detail
                .map((item) => item?.msg || item?.message || JSON.stringify(item))
                .join('；')
            } else if (errorData?.message) {
              error.value = errorData.message
            } else {
              error.value = '請求參數驗證失敗，請檢查檔案格式'
            }
          } catch {
            error.value = '請求參數驗證失敗，請檢查檔案格式'
          }
        } else if (response.status === 504) {
          error.value = '切片超時，模型可能過於複雜'
        } else {
          error.value = '伺服器連線錯誤，請稍後再試'
        }
        return null
      }

      const data = await response.json()
      result.value = data
      return data
    } catch (err) {
      error.value = '伺服器連線錯誤，請稍後再試'
      return null
    } finally {
      loading.value = false
    }
  }

  return {
    estimate,
    loading,
    result,
    error,
    reset,
  }
}
