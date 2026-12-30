import { defineConfig } from 'vitest/config'
import { loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

const securityHeaders = {
  'X-Content-Type-Options': 'nosniff',
  'X-Frame-Options': 'DENY',
  'Referrer-Policy': 'same-origin',
  'Content-Security-Policy': "frame-ancestors 'none'",
}

// Ports chosen to stay clear of the common 8000 and 5173 that other projects use.
// Keep them in step with DEFAULT_BACKEND_PORT and DEV_FRONTEND_PORT in
// backend/core/config.py.
const DEFAULT_BACKEND_PORT = 8470
const DEV_FRONTEND_PORT = 5470

// https://vite.dev/config/
export default defineConfig(({ mode }) => {
  // Follow the backend when NETWATCH_PORT moves it, set either in the shell or in
  // backend/.env. Only that one name is read: the prefix matches nothing else,
  // and none of it reaches the browser bundle.
  const backendEnv = loadEnv(mode, '../backend', 'NETWATCH_PORT')
  const backendPort = backendEnv.NETWATCH_PORT?.trim() || String(DEFAULT_BACKEND_PORT)

  return {
    plugins: [react()],
    server: {
      port: DEV_FRONTEND_PORT,
      // Fail instead of moving to the next free port: the backend only accepts
      // browser origins it was configured with.
      strictPort: true,
      proxy: {
        '/api': {
          target: `http://127.0.0.1:${backendPort}`,
          changeOrigin: true,
          // Tell the backend the real client address. Without it every LAN user
          // looks like 127.0.0.1 and shares one sign-in lockout and rate limit.
          xfwd: true,
        },
        '/ws': {
          target: `ws://127.0.0.1:${backendPort}`,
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
  }
})
