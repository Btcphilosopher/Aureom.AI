import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The server's security policy allows only files of its own, so nothing is inlined and no address outside is used.
export default defineConfig({
  plugins: [react()],
  build: { outDir: '../src/genii_energy/web', emptyOutDir: true, assetsInlineLimit: 0, chunkSizeWarningLimit: 1200 },
  server: { proxy: { '/api': { target: 'http://127.0.0.1:8440', ws: true } } },
})
