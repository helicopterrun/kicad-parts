import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// Build into the package's static/ dir (served by FastAPI). base './' so hashed assets
// resolve regardless of mount path. Dev server proxies the API to a running cockpit (8766).
export default defineConfig({
  plugins: [vue()],
  base: './',
  build: {
    outDir: '../static',
    emptyOutDir: true,
  },
  server: {
    port: 5173,
    proxy: {
      '/api': { target: 'http://127.0.0.1:8766', changeOrigin: true },
    },
  },
})
