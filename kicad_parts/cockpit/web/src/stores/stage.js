import { defineStore } from 'pinia'
import { getJSON, sendJSON, boardUrl } from '../api'

// kb stage queue: `load` peeks (never runs anything); mutations re-fetch. While a drain is
// running on the server's background thread we poll until `running` clears.
export const useStage = defineStore('stage', {
  state: () => ({ bid: null, data: null, error: '', poll: null }),
  getters: {
    jobs: (s) => s.data?.jobs || [],
    hooks: (s) => s.data?.hooks || [],
    running: (s) => !!s.data?.running,
  },
  actions: {
    async load(bid) {
      if (!bid) return
      if (bid !== this.bid) this.data = null
      this.bid = bid; this.error = ''
      try {
        this.data = await getJSON(boardUrl(bid, 'stage'))
        clearTimeout(this.poll)
        if (this.data.running) {
          this.poll = setTimeout(() => { if (this.bid === bid) this.load(bid) }, 2500)
        }
      } catch (e) { this.error = String(e) }
    },
    async addJob(bid, label, command) {
      this.error = ''
      try { this.data = await sendJSON(boardUrl(bid, 'stage/jobs'), 'POST', { label, command }) }
      catch (e) { this.error = String(e); throw e }
    },
    async clear(bid) {
      this.error = ''
      try { this.data = await sendJSON(boardUrl(bid, 'stage/jobs'), 'DELETE') }
      catch (e) { this.error = String(e) }
    },
    async run(bid) {
      this.error = ''
      try {
        this.data = await sendJSON(boardUrl(bid, 'stage/run'), 'POST', {})
        clearTimeout(this.poll)
        this.poll = setTimeout(() => { if (this.bid === bid) this.load(bid) }, 2000)
      } catch (e) { this.error = String(e) }
    },
  },
})
