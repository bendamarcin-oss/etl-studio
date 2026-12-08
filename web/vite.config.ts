import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Serwer API (etl-studio-server) działa na porcie 8765.
// Build trafia do paczki Pythona, żeby uruchomienie nie wymagało Node.js.
export default defineConfig({
  plugins: [react()],
  server: { proxy: { '/api': 'http://127.0.0.1:8765' } },
  build: { outDir: '../src/etl_studio/static', emptyOutDir: true, chunkSizeWarningLimit: 1500 },
})
