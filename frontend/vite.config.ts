import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

const securityHeaders = {
  'X-Content-Type-Options': 'nosniff',
  'X-Frame-Options': 'DENY',
  'Referrer-Policy': 'same-origin',
  'Content-Security-Policy': "frame-ancestors 'none'",
}

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        // Tell the backend the real client address. Without it every LAN user
        // looks like 127.0.0.1 and shares one sign-in lockout and rate limit.
        xfwd: true,
      },
      '/ws': {
        target: 'ws://127.0.0.1:8000',
        ws: true,
        xfwd: true,
      }
    },
    headers: securityHeaders,
  },
  // Files stay files: the production security policy blocks embedded data: fonts.
  build: { assetsInlineLimit: 0 },
  preview: { headers: securityHeaders },
  test: {
    environment: 'jsdom',
    include: ['src/**/*.test.{ts,tsx}'],
    setupFiles: './src/test/setup.ts',
  },
})
