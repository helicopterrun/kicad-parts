import { defineStore } from 'pinia'
import { getJSON, boardUrl } from '../api'

// Board revision diff (kb board-diff): what changed on the PCB between two commits.
// Everything here is a plain GET — the diff is computed on demand from `git show`,
// so there is no background job to poll and nothing is ever written to the design.
export const useBoardDiff = defineStore('boarddiff', {
  state: () => ({
    bid: null,
    revisions: [],
    old: '',
    new: '',            // '' means "the working tree", uncommitted edits included
    data: null,
    loading: false,
    error: '',
    showOverlay: false,
  }),
  getters: {
    delta: (s) => s.data?.delta || null,
    // The overlay is heavy (~2 MB of SVG) so it is only fetched when asked for.
    overlayUrl: (s) => {
      if (!s.bid || !s.old) return ''
      const q = new URLSearchParams({ old: s.old })
      if (s.new) q.set('new', s.new)
      return boardUrl(s.bid, 'diff.svg') + '?' + q.toString()
    },
    changeCount: (s) => {
      const d = s.data?.delta
      if (!d) return 0
      return d.added_refs.length + d.removed_refs.length + d.moved.length +
        d.changed_footprints.length + d.added_nets.length + d.removed_nets.length +
        d.changed_nets.length
    },
  },
  actions: {
    async loadRevisions(bid) {
      if (!bid) return
      if (bid !== this.bid) {
        this.data = null; this.old = ''; this.new = ''; this.showOverlay = false
      }
      this.bid = bid; this.error = ''
      try {
        const r = await getJSON(boardUrl(bid, 'revisions'))
        this.revisions = r.revisions || []
        // Default to "the last commit that touched the board -> working tree", which
        // answers the question a designer actually has open.
        if (!this.old && this.revisions.length) this.old = this.revisions[0].sha
      } catch (e) { this.error = String(e) }
    },
    async run() {
      if (!this.bid || !this.old) return
      this.loading = true; this.error = ''; this.showOverlay = false
      try {
        const q = new URLSearchParams({ old: this.old })
        if (this.new) q.set('new', this.new)
        this.data = await getJSON(boardUrl(this.bid, 'diff') + '?' + q.toString())
        if (this.data.error) this.error = this.data.error
      } catch (e) { this.error = String(e) } finally { this.loading = false }
    },
  },
})
