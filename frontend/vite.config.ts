/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react()],
  server: {
    // Same-origin /api in development, so the browser needs no CORS round trip.
    proxy: { '/api': process.env.WAYFRONT_API_URL ?? 'http://127.0.0.1:8000' },
  },
  build: {
    // MapLibre alone is ~1.1 MB minified; it is lazy-loaded with the map, after the form.
    chunkSizeWarningLimit: 1200,
  },
  test: {
    environment: 'node',
    include: ['src/**/*.test.{ts,tsx}'],
  },
})
