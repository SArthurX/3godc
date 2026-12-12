import { ref } from 'vue'

const STORAGE_KEY = 'cloudprint_theme'
const LIGHT_BG = '#FDFBF7'
const DARK_BG = '#2F2E2C'

function readSystemDark() {
  return (
    typeof window !== 'undefined' &&
    Boolean(window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches)
  )
}

function readStoredPreference() {
  try {
    const val = localStorage.getItem(STORAGE_KEY)
    return val === 'light' || val === 'dark' ? val : ''
  } catch (_) {
    return ''
  }
}

function resolveIsDark() {
  const stored = readStoredPreference()
  if (stored === 'dark') return true
  if (stored === 'light') return false
  return readSystemDark()
}

export const isDarkTheme = ref(resolveIsDark())

let initialized = false

function syncDom(dark, explicitPreference = '') {
  if (typeof document === 'undefined') return
  const root = document.documentElement
  if (explicitPreference === 'light' || explicitPreference === 'dark') {
    root.dataset.theme = explicitPreference
  } else {
    delete root.dataset.theme
  }
  const meta = document.querySelector('meta[name="theme-color"]:not([media])')
  if (meta) {
    meta.setAttribute('content', dark ? DARK_BG : LIGHT_BG)
  }
  window.dispatchEvent(new CustomEvent('cloudprint-theme-change', { detail: { dark } }))
}

export function initTheme() {
  if (initialized || typeof window === 'undefined') return
  initialized = true
  const stored = readStoredPreference()
  isDarkTheme.value = resolveIsDark()
  syncDom(isDarkTheme.value, stored)

  if (window.matchMedia) {
    const mq = window.matchMedia('(prefers-color-scheme: dark)')
    mq.addEventListener?.('change', (e) => {
      // 僅在未手動鎖定主題時自動跟隨瀏覽器變更
      if (!readStoredPreference()) {
        isDarkTheme.value = e.matches
        syncDom(e.matches, '')
      }
    })
  }
}

export function toggleTheme() {
  const nextDark = !isDarkTheme.value
  const nextPref = nextDark ? 'dark' : 'light'
  isDarkTheme.value = nextDark
  try {
    localStorage.setItem(STORAGE_KEY, nextPref)
  } catch (_) {}
  syncDom(nextDark, nextPref)
}

export function getEffectiveIsDark() {
  if (typeof document !== 'undefined') {
    const explicit = document.documentElement.dataset.theme
    if (explicit === 'dark') return true
    if (explicit === 'light') return false
  }
  return readSystemDark()
}
