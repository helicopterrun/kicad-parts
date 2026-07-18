import { defineStore } from 'pinia'
import { sendJSON, setToken, hasToken } from '../api'

// Mutation-token gate: the prompt opens on the first 403 (api.js fires
// 'cockpit:auth-required') or can be opened manually. save() validates the candidate
// against POST /api/auth/check before persisting it.
export const useAuth = defineStore('auth', {
  state: () => ({ show: false, error: '', checking: false }),
  getters: { configured: () => hasToken() },
  actions: {
    listen() {
      window.addEventListener('cockpit:auth-required', () => { this.show = true })
    },
    open() { this.show = true; this.error = '' },
    async save(candidate) {
      const tok = (candidate || '').trim()
      if (!tok) { this.error = 'enter a token'; return false }
      this.checking = true; this.error = ''
      const prev = hasToken() ? localStorage.getItem('cockpitToken') : ''
      setToken(tok)
      try {
        await sendJSON('/api/auth/check', 'POST', {})
        this.show = false
        return true
      } catch (e) {
        setToken(prev)
        this.error = 'token rejected'
        return false
      } finally { this.checking = false }
    },
  },
})
