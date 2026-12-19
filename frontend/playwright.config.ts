import { defineConfig } from '@playwright/test'
import { existsSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

// A throwaway key for the throwaway server that e2e/server.py starts.
const E2E_KEY = 'browser-test-key-not-a-secret'
const E2E_PORT = '8765'

const folder = path.dirname(fileURLToPath(import.meta.url))
const venv = path.join(folder, '..', 'venv', 'Scripts', 'python.exe')
const python = existsSync(venv) ? `"${venv}"` : 'python'

export default defineConfig({
  testDir: './e2e',
  // One server and one session store, so tests take turns.
  workers: 1,
  timeout: 60_000,
  forbidOnly: !!process.env.CI,
  reporter: 'list',
  metadata: { key: E2E_KEY },
  use: {
    baseURL: `http://127.0.0.1:${E2E_PORT}`,
    // Uses the browser that Windows already has instead of downloading one.
    channel: 'msedge',
    trace: 'retain-on-failure',
  },
  webServer: {
    command: `${python} e2e/server.py`,
    url: `http://127.0.0.1:${E2E_PORT}/api/health/ready`,
    env: { E2E_KEY, E2E_PORT },
    reuseExistingServer: false,
    timeout: 60_000,
  },
})
