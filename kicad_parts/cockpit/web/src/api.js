// Tiny fetch helpers. FastAPI returns {detail} on error.
// Mutations carry X-Cockpit-Token (operator shared secret) — the backend refuses
// POST/PUT/PATCH/DELETE under /api/ without it, so the public dashboard is read-only
// until a token is entered (persisted in localStorage).
let mutationToken = localStorage.getItem('cockpitToken') || ''
export function setToken(t) {
  mutationToken = t || ''
  if (mutationToken) localStorage.setItem('cockpitToken', mutationToken)
  else localStorage.removeItem('cockpitToken')
}
export const hasToken = () => !!mutationToken

export class AuthError extends Error {}

export async function getJSON(url) {
  const r = await fetch(url)
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.status)
  return r.json()
}
export async function sendJSON(url, method, body) {
  const headers = { 'Content-Type': 'application/json' }
  if (mutationToken) headers['X-Cockpit-Token'] = mutationToken
  const r = await fetch(url, { method, headers, body: JSON.stringify(body) })
  const j = await r.json().catch(() => ({}))
  if (r.status === 403) {
    window.dispatchEvent(new CustomEvent('cockpit:auth-required'))
    throw new AuthError(j.detail || 'mutation token required')
  }
  if (!r.ok) throw new Error(j.detail || r.status)
  return j
}
export async function sendBody(url, method, body, contentType = '') {
  const headers = {}
  if (contentType) headers['Content-Type'] = contentType
  if (mutationToken) headers['X-Cockpit-Token'] = mutationToken
  const r = await fetch(url, { method, headers, body })
  const j = await r.json().catch(() => ({}))
  if (r.status === 403) {
    window.dispatchEvent(new CustomEvent('cockpit:auth-required'))
    throw new AuthError(j.detail || 'mutation token required')
  }
  if (!r.ok) throw new Error(j.detail || r.status)
  return j
}
export const boardUrl = (bid, path) => `/api/board/${encodeURIComponent(bid)}/${path}`
export const libUrl = (path) => `/api/lib/${path}`
