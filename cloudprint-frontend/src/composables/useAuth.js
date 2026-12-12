import { reactive } from 'vue'

export const authState = reactive({
  initialized: false,
  loading: false,
  authenticated: false,
  user: null,
  tenant: null,
  role: '',
  entitlements: null,
  availablePlans: [],
})

function applySessionPayload(data) {
  if (!data || !data.user || !data.tenant) return
  authState.authenticated = true
  authState.user = data.user
  authState.tenant = data.tenant
  authState.role = data.role || 'owner'
  authState.entitlements = data.entitlements || null
  if (Array.isArray(data.available_plans)) {
    authState.availablePlans = data.available_plans
  }
}

export function clearSessionState() {
  authState.authenticated = false
  authState.user = null
  authState.tenant = null
  authState.role = ''
  authState.entitlements = null
}

export async function fetchAuthConfig() {
  try {
    const resp = await fetch('/api/v1/auth/config')
    if (resp.ok) {
      const data = await resp.json()
      const clientId = String(data?.google_client_id || import.meta.env.VITE_GOOGLE_CLIENT_ID || '').trim()
      return {
        google_enabled: Boolean(clientId),
        google_client_id: clientId,
      }
    }
  } catch (_) {}
  const fallback = String(import.meta.env.VITE_GOOGLE_CLIENT_ID || '').trim()
  return {
    google_enabled: Boolean(fallback),
    google_client_id: fallback,
  }
}

export async function fetchMe(force = false) {
  if (authState.initialized && !force) return authState.authenticated
  authState.loading = true
  try {
    const resp = await fetch('/api/v1/auth/me', { credentials: 'include' })
    if (resp.ok) {
      const data = await resp.json()
      applySessionPayload(data)
      return true
    }
    clearSessionState()
    return false
  } catch (_) {
    clearSessionState()
    return false
  } finally {
    authState.loading = false
    authState.initialized = true
  }
}

export async function signInWithGoogle(credential) {
  const resp = await fetch('/api/v1/auth/google', {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', 'X-CloudPrint-Client': '1' },
    body: JSON.stringify({ credential }),
  })
  const data = await resp.json().catch(() => ({}))
  if (!resp.ok) {
    throw new Error(data.detail || 'Google 登入驗證失敗，請重試。')
  }
  if (!data.needs_onboarding) {
    applySessionPayload(data)
    authState.initialized = true
  }
  return data
}

export async function completeOnboarding(payload) {
  const resp = await fetch('/api/v1/auth/onboarding', {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', 'X-CloudPrint-Client': '1' },
    body: JSON.stringify(payload),
  })
  const data = await resp.json().catch(() => ({}))
  if (!resp.ok) {
    throw new Error(data.detail || '建立商店失敗，請檢查輸入資料。')
  }
  applySessionPayload(data)
  authState.initialized = true
  return data
}

export async function logoutAccount() {
  try {
    await fetch('/api/v1/auth/logout', {
      method: 'POST',
      credentials: 'include',
      headers: { 'X-CloudPrint-Client': '1' },
    })
  } catch (_) {}
  clearSessionState()
}
