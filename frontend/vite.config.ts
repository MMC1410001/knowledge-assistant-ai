import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Dev: the React app on :5173 talks to the API on :8000.
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { '/api': { target: 'http://127.0.0.1:8000', changeOrigin: true } } },
})
