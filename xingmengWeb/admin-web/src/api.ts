import { reactive } from 'vue'

export interface AdminUser {
  username: string
  nickname?: string
  role: string
}

export const authState = reactive({
  base: localStorage.getItem('xm_admin_base') || 'http://127.0.0.1:8000',
  token: localStorage.getItem('xm_admin_token') || '',
  refreshToken: localStorage.getItem('xm_admin_refresh') || '',
  user: JSON.parse(localStorage.getItem('xm_admin_user') || 'null') as AdminUser | null,
  theme: (localStorage.getItem('xm_admin_theme') || 'dark') as 'dark' | 'light',
})

export function setAuth(base: string, data: any) {
  authState.base = base.trim().replace(/\/$/, '')
  authState.token = data.access_token || ''
  authState.refreshToken = data.refresh_token || ''
  authState.user = { username: data.username, nickname: data.nickname, role: data.role }
  localStorage.setItem('xm_admin_base', authState.base)
  localStorage.setItem('xm_admin_token', authState.token)
  localStorage.setItem('xm_admin_refresh', authState.refreshToken)
  localStorage.setItem('xm_admin_user', JSON.stringify(authState.user))
}

export function clearAuth() {
  authState.token = ''
  authState.refreshToken = ''
  authState.user = null
  localStorage.removeItem('xm_admin_token')
  localStorage.removeItem('xm_admin_refresh')
  localStorage.removeItem('xm_admin_user')
}

export function toggleTheme() {
  authState.theme = authState.theme === 'dark' ? 'light' : 'dark'
  localStorage.setItem('xm_admin_theme', authState.theme)
}

export async function api<T = any>(path: string, opts: RequestInit & { _retried?: boolean } = {}): Promise<T> {
  const res = await fetch(`${authState.base}${path}`, {
    ...opts,
    headers: {
      ...(opts.headers || {}),
      ...(authState.token ? { Authorization: `Bearer ${authState.token}` } : {}),
    },
  })
  if (res.status === 401 && authState.refreshToken && !opts._retried) {
    try {
      const ref = await fetch(`${authState.base}/api/v1/auth/refresh`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ refresh_token: authState.refreshToken }),
      })
      if (ref.ok) {
        const d = await ref.json()
        setAuth(authState.base, d)
        return api<T>(path, { ...opts, _retried: true })
      }
    } catch {
      // fall through
    }
  }
  if (res.status === 401 || res.status === 403) {
    clearAuth()
    throw new Error('登录态已过期或无管理员权限')
  }
  if (!res.ok) {
    let msg = `HTTP ${res.status}`
    try {
      const j = await res.json()
      msg = j?.error?.message || j?.detail || msg
    } catch {
      // ignore
    }
    throw new Error(msg)
  }
  return res.json()
}

export async function jsonApi<T = any>(path: string, method: 'POST' | 'PUT' | 'PATCH' | 'DELETE', body?: unknown): Promise<T> {
  return api<T>(path, {
    method,
    headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })
}
