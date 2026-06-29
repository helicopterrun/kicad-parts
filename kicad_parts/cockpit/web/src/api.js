// Tiny fetch helpers. FastAPI returns {detail} on error.
export async function getJSON(url) {
  const r = await fetch(url)
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.status)
  return r.json()
}
export async function sendJSON(url, method, body) {
  const r = await fetch(url, {
    method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  })
  const j = await r.json().catch(() => ({}))
  if (!r.ok) throw new Error(j.detail || r.status)
  return j
}
export const boardUrl = (bid, path) => `/api/board/${encodeURIComponent(bid)}/${path}`
export const libUrl = (path) => `/api/lib/${path}`
