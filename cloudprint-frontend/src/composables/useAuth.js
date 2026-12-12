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

export async function registerAccount(payload) {
  const resp = await fetch('/api/v1/auth/register', {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', 'X-CloudPrint-Client': '1' },
    body: JSON.stringify(payload),
  })
  const data = await resp.json().catch(() => ({}))
  if (!resp.ok) {
    throw new Error(data.detail || '註冊失敗，請檢查輸入資料。')
  }
  applySessionPayload(data)
  authState.initialized = true
  return data
}

export async function loginAccount(email, password) {
  const resp = await fetch('/api/v1/auth/login', {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', 'X-CloudPrint-Client': '1' },
    body: JSON.stringify({ email, password }),
  })
  const data = await resp.json().catch(() => ({}))
  if (!resp.ok) {
    throw new Error(data.detail || '登入失敗，請確認信箱與密碼。')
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
