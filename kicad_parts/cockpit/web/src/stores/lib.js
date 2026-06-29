import { defineStore } from 'pinia'
import { getJSON, sendJSON, libUrl } from '../api'

// One EventSource for the library (kept module-local).
let es = null

export const useLib = defineStore('lib', {
  state: () => ({ rows: [], mtime: 0, loaded: false, connected: false }),
  getters: {
    byStage: (s) => (stage) => s.rows.filter((r) => (r.stage || 'wishlist') === stage),
  },
  actions: {
    async loadCatalog() {
      const d = await getJSON(libUrl('catalog'))
      this.rows = d.rows; this.mtime = d.mtime; this.loaded = true
    },
    async search(q, limit = 30) {
      if (!q.trim()) return []
      return (await getJSON(libUrl(`search?q=${encodeURIComponent(q.trim())}&limit=${limit}`))).results
    },
    async standard() { return (await getJSON(libUrl('standard'))).items },
    async post(path, body) { const r = await sendJSON(libUrl(path), 'POST', body); await this.loadCatalog(); return r },
    setStage(id, stage) { return this.post('catalog/stage', { id, stage }) },
    promote(id) { return this.post('catalog/promote', { id }) },
    del(id) { return this.post('catalog/delete', { id }) },
    addWishlist(body) { return this.post('wishlist/add', body) },
    addStandard(id) { return this.post('standard/add', { id }) },
    sync(id, project) { return sendJSON(libUrl('sync'), 'POST', { id, project }) },
    scaffold(meta, pins) { return this.post('scaffold', { meta, pins }) },
    open() {
      this.close()
      const s = new EventSource(libUrl('events'))
      s.addEventListener('catalog_changed', () => this.loadCatalog())
      s.onopen = () => { this.connected = true }
      s.onerror = () => { this.connected = false }
      es = s
    },
    close() { if (es) { es.close(); es = null } this.connected = false },
  },
})
