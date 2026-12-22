import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The browser never sees the API key: this dev server adds it when proxying /v1 to the Goonj API.
// Start with GOONJ_UI_API_KEY set (see start_ui.sh).
const API = process.env.GOONJ_API_URL || 'http://127.0.0.1:8809'
const KEY = process.env.GOONJ_UI_API_KEY || ''

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': path.resolve(__dirname, './src') } },
  server: {
    host: true,
    port: 5173,
    allowedHosts: true,
    proxy: {
      '/v1': { target: API, headers: { 'xi-api-key': KEY } },
      // admin + health pass through untouched: the Usage page asks for the admin key in the browser.
      '/admin': { target: API },
      // self-service keys: the user's own key is sent from the browser, so nothing is injected here
      '/account': { target: API, xfwd: true },
      '/health': { target: API },
    },
  },
})
