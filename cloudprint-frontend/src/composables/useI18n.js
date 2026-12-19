import { ref, computed } from 'vue'
import zhTW from '../locales/zh-TW.js'
import en from '../locales/en.js'

const STORAGE_KEY = 'cloudprint_locale'
const MESSAGES = {
  'zh-TW': zhTW,
  en,
}

function normalizeLocale(raw) {
  const val = String(raw || '').trim().toLowerCase()
  if (val === 'en' || val.startsWith('en-')) return 'en'
  if (val === 'zh' || val.startsWith('zh-')) return 'zh-TW'
  return ''
}

function detectInitialLocale() {
  if (typeof window === 'undefined') return 'zh-TW'
  try {
    const queryLang = new URLSearchParams(window.location.search).get('lang')
    const fromQuery = normalizeLocale(queryLang)
    if (fromQuery) {
      localStorage.setItem(STORAGE_KEY, fromQuery)
      return fromQuery
    }
    const saved = normalizeLocale(localStorage.getItem(STORAGE_KEY))
    if (saved) return saved
  } catch (_) {}
  return 'zh-TW'
}

function applyHtmlLang(loc) {
  if (typeof document !== 'undefined') {
    document.documentElement.lang = loc
  }
}

export const locale = ref(detectInitialLocale())
applyHtmlLang(locale.value)

export const isEnglish = computed(() => locale.value === 'en')

export function setLocale(next) {
  const normalized = normalizeLocale(next) || 'zh-TW'
  locale.value = normalized
  applyHtmlLang(normalized)
  try {
    localStorage.setItem(STORAGE_KEY, normalized)
  } catch (_) {}
}

export function toggleLocale() {
  setLocale(locale.value === 'en' ? 'zh-TW' : 'en')
}

function lookupMessage(dict, key) {
  const parts = key.split('.')
  let cur = dict
  for (const part of parts) {
    if (cur && typeof cur === 'object' && part in cur) {
      cur = cur[part]
    } else {
      return undefined
    }
  }
  return cur
}

export function t(key, params) {
  let msg = lookupMessage(MESSAGES[locale.value], key)
  if (msg === undefined) {
    msg = lookupMessage(MESSAGES['zh-TW'], key)
  }
  if (typeof msg !== 'string') return key
  if (!params || typeof params !== 'object') return msg
  return msg.replace(/\{(\w+)\}/g, (_, k) => (params[k] !== undefined && params[k] !== null ? String(params[k]) : ''))
}

export function formatDuration(seconds, fallbackHuman = '') {
  const num = Number(seconds)
  if (seconds != null && Number.isFinite(num) && num > 0) {
    const totalMin = Math.max(1, Math.round(num / 60))
    const h = Math.floor(totalMin / 60)
    const m = totalMin % 60
    if (locale.value === 'en') {
      if (h > 0 && m > 0) return `~${h}h ${m}m`
      if (h > 0) return `~${h}h`
      return `~${m}m`
    }
    if (h > 0 && m > 0) return `約 ${h} 小時 ${m} 分鐘`
    if (h > 0) return `約 ${h} 小時`
    return `約 ${m} 分鐘`
  }
  if (fallbackHuman && locale.value !== 'en') return fallbackHuman
  return ''
}

export function formatApiError(code, fallbackDetail = '') {
  if (locale.value === 'en' && code) {
    const translated = lookupMessage(MESSAGES.en.errors, String(code))
    if (typeof translated === 'string') return translated
  }
  return fallbackDetail || t('errors.GENERIC')
}

export function localizeSiteText(raw) {
  const text = String(raw || '').trim()
  if (!text || locale.value !== 'en') return text
  const normalized = text.replace(/\s+/g, ' ')
  const exactMap = {
    '台灣・台北市': 'Taipei, Taiwan',
    '台灣·台北市': 'Taipei, Taiwan',
    '台灣 台北市': 'Taipei, Taiwan',
    '台北市': 'Taipei, Taiwan',
  }
  if (exactMap[normalized]) return exactMap[normalized]
  return normalized
    .replace(/^週一至週五\s*/, 'Mon–Fri ')
    .replace(/^週一至週六\s*/, 'Mon–Sat ')
    .replace(/^每日\s*/, 'Daily ')
}

export function useI18n() {
  return {
    locale,
    isEnglish,
    setLocale,
    toggleLocale,
    t,
    formatDuration,
    formatApiError,
    localizeSiteText,
  }
}
