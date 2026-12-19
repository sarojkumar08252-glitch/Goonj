import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Dev: proxy Gradio backend (python app.py, port 8808) so the browser has no CORS issues.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': path.resolve(__dirname, './src') } },
  server: {
    host: true,
    port: 5173,
    allowedHosts: true,
    proxy: {
      '/gradio_api': { target: 'http://127.0.0.1:8808', xfwd: true },
      '/config': { target: 'http://127.0.0.1:8808', xfwd: true },
    },
  },
})
