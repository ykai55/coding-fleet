import type { Me } from './types'

let csrf = ''

export class ApiError extends Error {
  constructor(message: string, public status: number) { super(message) }
}

export function setCsrf(value: string) { csrf = value }

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers)
  if (options.body !== undefined) headers.set('Content-Type', 'application/json')
  if (options.method && options.method !== 'GET') headers.set('X-CSRF-Token', csrf)
  const response = await fetch(path, { ...options, headers, credentials: 'same-origin' })
  const data = await response.json().catch(() => ({})) as { detail?: string | Array<{ msg?: string }> }
  if (!response.ok) {
    if (response.status === 401 && path !== '/fleet/api/me' && path !== '/fleet/login') {
      location.assign('/fleet/login')
    }
    const detail = Array.isArray(data.detail) ? data.detail.map((item) => item.msg).filter(Boolean).join('；') : data.detail
    throw new ApiError(detail || `请求失败（${response.status}）`, response.status)
  }
  return data as T
}

export async function loadMe() {
  const me = await api<Me>('/fleet/api/me')
  setCsrf(me.csrf)
  return me
}

export function json(method: string, body: unknown): RequestInit {
  return { method, body: JSON.stringify(body) }
}
