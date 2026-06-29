/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{vue,js}'],
  theme: {
    extend: {
      colors: {
        // the sidecar "Paimon-Dark" palette, kept consistent across the cockpit
        bg: '#1b1c1f', panel: '#232427', line: '#34363b', fg: '#d4d7dd', muted: '#8a8f98',
        err: '#ff7b7b', warn: '#ffcc66', ok: '#5fd38d', info: '#7fa8d8',
        head: '#16171a', board3d: '#001023',
      },
      fontFamily: {
        mono: ['ui-monospace', 'SFMono-Regular', 'Menlo', 'Consolas', 'monospace'],
      },
    },
  },
  plugins: [],
}
