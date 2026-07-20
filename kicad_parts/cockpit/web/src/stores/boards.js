import { defineStore } from 'pinia'
import { getJSON, sendJSON } from '../api'

export const useBoards = defineStore('boards', {
  state: () => ({ boards: [], activeId: null, error: '' }),
  getters: {
    active: (s) => s.boards.find((b) => b.id === s.activeId) || null,
  },
  actions: {
    async load() {
      const d = await getJSON('/api/boards')
      this.boards = d.boards
      this.activeId = d.active
    },
    async setActive(id) {
      const d = await sendJSON('/api/boards/active', 'PUT', { id })
      this.activeId = d.active
    },
    async addBoard(repo) {
      const d = await sendJSON('/api/boards', 'POST', { repo })
      await this.load()
      this.activeId = d.active
      return d
    },
    async addProductFromGithub({ url, name }) {
      const d = await sendJSON('/api/boards/github', 'POST', { url, name })
      await this.load()
      if (d.active) this.activeId = d.active
      return d
    },
    async addBoardToProduct({ productId, board, template }) {
      const d = await sendJSON(`/api/boards/${encodeURIComponent(productId)}/boards`, 'POST', { board, template })
      await this.load()
      if (d.active) this.activeId = d.active
      return d
    },
    async templates() {
      return getJSON('/api/boards/templates')   // { templates: [...], default }
    },
    async scaffoldProduct({ product, boards, template }) {
      const d = await sendJSON('/api/boards/scaffold', 'POST', { product, boards, template })
      await this.load()
      if (d.active) this.activeId = d.active
      return d
    },
  },
})
