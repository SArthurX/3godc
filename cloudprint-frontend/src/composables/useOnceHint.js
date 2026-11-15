import { ref } from 'vue'

const STORAGE_PREFIX = 'cloudprint:hint:'
const memorySeenKeys = new Set()

function readSeen(storageKey) {
  if (memorySeenKeys.has(storageKey)) return true
  try {
    return typeof window !== 'undefined' && window.localStorage?.getItem(storageKey) === '1'
  } catch {
    return false
  }
}

function writeSeen(storageKey, seen) {
  if (seen) memorySeenKeys.add(storageKey)
  else memorySeenKeys.delete(storageKey)

  try {
    if (typeof window === 'undefined' || !window.localStorage) return
    if (seen) window.localStorage.setItem(storageKey, '1')
    else window.localStorage.removeItem(storageKey)
  } catch {
    // 隱私瀏覽模式或容量限制時退回模組記憶體紀錄
  }
}

/**
 * 一次性引導提示 Composable（跨重整持久紀錄於 localStorage）
 * @param {string} key - 提示的唯一識別名稱（例如 'slice_orientation'）
 */
export function useOnceHint(key) {
  const storageKey = `${STORAGE_PREFIX}${key}`
  const hasSeen = ref(readSeen(storageKey))
  const visible = ref(false)

  /** 若使用者尚未看過此提示，則顯示並立即寫入紀錄 */
  function showIfFirst() {
    if (hasSeen.value || readSeen(storageKey)) {
      hasSeen.value = true
      return false
    }
    hasSeen.value = true
    writeSeen(storageKey, true)
    visible.value = true
    return true
  }

  /** 關閉目前顯示中的提示（並確保寫入已讀紀錄） */
  function dismiss() {
    visible.value = false
    if (!hasSeen.value) {
      hasSeen.value = true
      writeSeen(storageKey, true)
    }
  }

  /** 重置提示紀錄（供開發除錯或重新導覽使用） */
  function reset() {
    visible.value = false
    hasSeen.value = false
    writeSeen(storageKey, false)
  }

  return {
    visible,
    hasSeen,
    showIfFirst,
    dismiss,
    reset,
  }
}
