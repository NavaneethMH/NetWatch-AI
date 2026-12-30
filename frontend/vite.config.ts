import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

const securityHeaders = {
  'X-Content-Type-Options': 'nosniff',
  'X-Frame-Options': 'DENY',
  'Referrer-Policy': 'same-origin',
  'Content-Security-Policy': "frame-ancestors 'none'",
}

// Ports chosen to stay clear of the common 8000 and 5173 that other projects use.
// The backend's own default is in backend/run.py (NETWATCH_PORT).
const BACKEND_PORT = 8470

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5470,
    // Fail instead of moving to the next free port: the backend only accepts
    // browser origins it was configured with.
    strictPort: true,
    proxy: {
      '/api': {
        target: `http://127.0.0.1:${BACKEND_PORT}`,
        changeOrigin: true,
        // Tell the backend the real client address. Without it every LAN user
        // looks like 127.0.0.1 and shares one sign-in lockout and rate limit.
        xfwd: true,
      },
      '/ws': {
        target: `ws://127.0.0.1:${BACKEND_PORT}`,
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
