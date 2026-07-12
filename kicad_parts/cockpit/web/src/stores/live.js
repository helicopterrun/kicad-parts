import { defineStore } from 'pinia'

// One EventSource per active board (kept module-local — not reactive state). Components
// `watch` the reactive mtimes/epochs and refetch the specific resource that changed.
let es = null

export const useLive = defineStore('live', {
  // `everConnected` distinguishes the first connecting moment from a real drop, so the
  // header can stay silent while healthy and only warn once a live stream is actually lost.
  state: () => ({ bid: null, connected: false, everConnected: false, pcbMtime: 0, schMtime: 0, partsEpoch: 0 }),
  actions: {
    open(bid) {
      this.close()
      this.bid = bid
      const s = new EventSource(`/api/board/${encodeURIComponent(bid)}/events`)
      s.addEventListener('pcb_changed', (e) => { this.pcbMtime = JSON.parse(e.data).mtime })
      s.addEventListener('sch_changed', (e) => { this.schMtime = JSON.parse(e.data).mtime })
      s.addEventListener('parts_changed', () => { this.partsEpoch++ })
      s.onopen = () => { this.connected = true; this.everConnected = true }
      s.onerror = () => { this.connected = false }
      es = s
    },
    close() {
      if (es) { es.close(); es = null }
      this.connected = false
    },
  },
})
