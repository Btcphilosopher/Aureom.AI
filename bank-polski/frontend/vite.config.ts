import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { '/api': process.env.BP_API ?? 'http://localhost:8000' } },
  preview: { port: 4173, proxy: { '/api': process.env.BP_API ?? 'http://localhost:8000' } },
  build: { target: 'es2022', sourcemap: false, assetsInlineLimit: 0 /* the content policy allows no data: fonts */ },
  test: { include: ['tests/**/*.test.ts'] },
})
