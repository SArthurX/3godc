import { ref } from 'vue'

// 總開關：目前暫時關閉深色模式，日後改設為 true 即可恢復導覽列切換鈕（仍預設淺米白，不隨瀏覽器自動切換）
export const DARK_MODE_ENABLED = false

const STORAGE_KEY = 'cloudprint_theme'
const LIGHT_BG = '#FDFBF7'
const DARK_BG = '#2F2E2C'

function readStoredPreference() {
  if (!DARK_MODE_ENABLED) return 'light'
  try {
    const val = localStorage.getItem(STORAGE_KEY)
    return val === 'dark' ? 'dark' : 'light'
  } catch (_) {
    return 'light'
  }
}

export const isDarkTheme = ref(readStoredPreference() === 'dark')

let initialized = false

function syncDom(dark) {
  if (typeof document === 'undefined') return
  const root = document.documentElement
  if (DARK_MODE_ENABLED && dark) {
    root.dataset.theme = 'dark'
  } else {
    root.dataset.theme = 'light'
  }
  const meta = document.querySelector('meta[name="theme-color"]')
  if (meta) {
    meta.setAttribute('content', DARK_MODE_ENABLED && dark ? DARK_BG : LIGHT_BG)
  }
  window.dispatchEvent(new CustomEvent('cloudprint-theme-change', { detail: { dark: Boolean(DARK_MODE_ENABLED && dark) } }))
}

export function initTheme() {
  if (initialized || typeof window === 'undefined') return
  initialized = true
  isDarkTheme.value = readStoredPreference() === 'dark'
  syncDom(isDarkTheme.value)
}

export function toggleTheme() {
  if (!DARK_MODE_ENABLED) return
  const nextDark = !isDarkTheme.value
  isDarkTheme.value = nextDark
  try {
    localStorage.setItem(STORAGE_KEY, nextDark ? 'dark' : 'light')
  } catch (_) {}
  syncDom(nextDark)
}

export function getEffectiveIsDark() {
  if (!DARK_MODE_ENABLED) return false
  if (typeof document !== 'undefined') {
    return document.documentElement.dataset.theme === 'dark'
  }
  return false
}
