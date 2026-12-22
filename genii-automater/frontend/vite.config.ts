import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The page's security policy allows no inline fonts or images, so nothing is inlined.
export default defineConfig({
  plugins: [react()],
  build: { assetsInlineLimit: 0, chunkSizeWarningLimit: 700 },
  server: { proxy: { '/api': { target: 'http://127.0.0.1:8420', ws: true } } },
})
