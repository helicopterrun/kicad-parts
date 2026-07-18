import { defineStore } from 'pinia'
import { getJSON, sendJSON, boardUrl } from '../api'

// Datasheet review (kb review): `load` PEEKS at the persisted .cockpit/review.json
// (never spawns the LLM); `run` starts the minutes-long background review and polls.
export const useReview = defineStore('review', {
  state: () => ({ bid: null, data: null, error: '', poll: null, slugToDs: {} }),
  getters: {
    running: (s) => s.data?.status === 'running',
    stale: (s) => s.data?.status === 'stale',
    notRun: (s) => !s.data || s.data.status === 'none' || s.data.status === 'error',
    errCount: (s) =>
      (s.data?.ics || []).reduce(
        (n, ic) => n + ic.findings.filter((f) => f.severity === 'error').length, 0),
  },
  actions: {
    async load(bid) {                          // peek — never triggers a run
      if (!bid) return
      if (bid !== this.bid) { this.data = null; this.slugToDs = {} }
      this.bid = bid; this.error = ''
      try {
        this.data = await getJSON(boardUrl(bid, 'review'))
        clearTimeout(this.poll)
        if (this.data.status === 'running') {
          this.poll = setTimeout(() => { if (this.bid === bid) this.load(bid) }, 4000)
        } else if (['ready', 'stale'].includes(this.data.status)) {
          this.loadSlugMap(bid)                // for page-cite → Datasheets deep-links
        }
      } catch (e) { this.error = String(e) }
    },
    async run(bid) {                           // explicit: start the background review
      if (!bid) return
      this.bid = bid; this.error = ''
      try {
        this.data = await sendJSON(boardUrl(bid, 'review/run'), 'POST', {})
        clearTimeout(this.poll)
        this.poll = setTimeout(() => { if (this.bid === bid) this.load(bid) }, 4000)
      } catch (e) { this.error = String(e) }
    },
    async loadSlugMap(bid) {
      try {
        const d = await getJSON(boardUrl(bid, 'datasheets'))
        const map = {}
        for (const it of d.items || []) if (it.slug) map[it.slug] = it.i
        this.slugToDs = map
      } catch { /* deep-links just degrade */ }
    },
  },
})
