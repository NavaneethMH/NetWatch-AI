import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

const PAGES = ['overview', 'network', 'interfaces', 'connections', 'protocols', 'history', 'alerts', 'devices', 'security']

const key = () => test.info().config.metadata.key as string

async function signIn(page: Page, withKey = key()) {
  await page.getByRole('status').getByRole('button', { name: 'Sign in' }).click()
  const dialog = page.getByRole('dialog')
  await dialog.getByLabel('Operator key', { exact: true }).fill(withKey)
  await dialog.locator('button[type=submit]').click()
  return dialog
}

const liveValue = (page: Page) => page.getByRole('region', { name: 'Live host and network metrics' }).getByText(/^\d+(\.\d+)?%$/).first()

/** Collects script errors and anything the content security policy blocked. */
function watchForProblems(page: Page) {
  const problems: string[] = []
  page.on('pageerror', error => problems.push(error.message))
  page.on('console', message => {
    if (/Content Security Policy|Refused to/i.test(message.text())) problems.push(message.text())
  })
  return problems
}

test('sign in, stay signed in after a reload, sign out', async ({ page }) => {
  const problems = watchForProblems(page)
  await page.goto('/')
  await expect(page.getByText('Sign in to see live data.')).toBeVisible()

  const dialog = await signIn(page, 'not-the-key-of-this-server')
  await expect(dialog.getByText(/doesn't match/)).toBeVisible()
  await dialog.getByLabel('Operator key', { exact: true }).fill(key())
  await dialog.locator('button[type=submit]').click()

  await expect(liveValue(page)).toBeVisible()
  await expect(page.getByText('Sign in to see live data.')).toBeHidden()
  expect(await page.evaluate(() => document.cookie)).toBe('') // the session cookie is out of reach of scripts
  expect(await page.evaluate(() => JSON.stringify({ ...localStorage, ...sessionStorage }))).not.toContain(key())

  await page.reload()
  await expect(liveValue(page)).toBeVisible()

  await page.goto('/#/security')
  await page.getByRole('button', { name: 'Sign out', exact: true }).click()
  await expect(page.getByText('Sign in to see live data.')).toBeVisible()
  expect((await page.request.get('/api/alerts')).status()).toBe(401)
  expect(problems).toEqual([])
})

for (const [name, width, height] of [['phone', 375, 812], ['desktop', 1280, 800]] as const) {
  test(`every page loads and fits on a ${name}`, async ({ page }) => {
    const problems = watchForProblems(page)
    await page.setViewportSize({ width, height })
    await page.goto('/')
    await signIn(page)
    await expect(liveValue(page)).toBeVisible()
    for (const slug of PAGES) {
      await page.goto(`/#/${slug}`)
      await expect(page.locator('main h1, main h2').first()).toBeVisible()
      await expect(page.locator('main [aria-busy=true]')).toHaveCount(0)
      await expect(page.getByText(/Couldn't load|couldn't be shown|Can't reach/)).toHaveCount(0)
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
      expect(overflow, `${slug} must not scroll sideways`).toBeLessThanOrEqual(0)
    }
    expect(problems).toEqual([])
  })
}

test('acknowledge an alert', async ({ page }) => {
  await page.goto('/#/alerts')
  await signIn(page)
  const row = page.getByRole('row').filter({ hasText: '192.0.2.1' })
  await row.getByRole('button', { name: 'Acknowledge' }).click()
  await expect(row.getByRole('button', { name: 'Acknowledge' })).toBeHidden()
  await page.reload()
  await expect(row).toBeVisible()
  await expect(row.getByRole('button', { name: 'Acknowledge' })).toBeHidden()
})

test('history charts, report and stored samples load', async ({ page }) => {
  await page.goto('/#/history')
  await signIn(page)
  await expect(page.locator('.recharts-surface').first()).toBeVisible()
  await page.getByRole('button', { name: /report/i }).click()
  await expect(page.getByText('Download p95')).toBeVisible()
  await page.getByRole('button', { name: /audit/i }).click()
  await expect(page.getByRole('row').nth(1)).toBeVisible()
})

test('a stream that goes silent is noticed and replaced', async ({ page }) => {
  let silent = false
  let sockets = 0
  await page.routeWebSocket(/\/ws\/telemetry/, ws => {
    sockets += 1
    const server = ws.connectToServer()
    server.onMessage(message => { if (!silent) ws.send(message) })
  })
  await page.goto('/')
  await signIn(page)
  await expect(liveValue(page)).toBeVisible()
  const before = sockets

  silent = true
  await expect(page.getByText('Live data is delayed.')).toBeVisible({ timeout: 10_000 })
  await expect(page.getByText('The live stream stopped.')).toBeVisible({ timeout: 10_000 })
  // The banner must push the menu down, not cover it.
  const [banner, menu] = await Promise.all(['.noc-conn-banner', '#primary-navigation'].map(s => page.locator(s).boundingBox()))
  expect(menu!.y).toBeGreaterThanOrEqual(banner!.y + banner!.height - 1)
  expect(menu!.y + menu!.height).toBeLessThanOrEqual(page.viewportSize()!.height + 1)
  await expect.poll(() => sockets, { timeout: 30_000 }).toBeGreaterThan(before)
  silent = false
  await expect(page.getByText(/The live stream stopped|Live data is delayed/)).toBeHidden({ timeout: 30_000 })
})

test('the menu stays in view on a long page', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  await page.goto('/')
  await signIn(page)
  await expect(liveValue(page)).toBeVisible()
  const security = page.locator('#nav-security')
  await expect(security).toBeInViewport({ ratio: 1 })
  await page.mouse.move(700, 400)
  await page.mouse.wheel(0, 2000)
  await expect(page.getByRole('heading', { name: 'Overview' })).not.toBeInViewport()
  await expect(security).toBeInViewport({ ratio: 1 })
})

test('keyboard: skip link, page links and the phone menu', async ({ page }) => {
  await page.goto('/')
  await page.keyboard.press('Tab')
  await expect(page.getByRole('link', { name: 'Skip to content' })).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(page.locator('main')).toBeFocused()

  await page.setViewportSize({ width: 375, height: 812 })
  const menu = page.locator('button[aria-controls="primary-navigation"]')
  await menu.focus()
  await page.keyboard.press('Enter')
  await expect(menu).toHaveAttribute('aria-expanded', 'true')
  await page.keyboard.press('Escape')
  await expect(menu).toHaveAttribute('aria-expanded', 'false')
})
