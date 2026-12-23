// Shared by the browser tests. They need a running application with the demo data (see README).
import { createRequire } from 'node:module'
const { chromium } = createRequire(import.meta.url)('playwright')

export const BASE = process.env.BP_WEB ?? 'http://localhost:4173'
export const PASSWORD = 'BankPolski2026'
export const STAFF = ['ceo', 'cfo', 'cro', 'head.treasury', 'head.retail', 'head.corporate', 'head.compliance', 'advisor', 'corporate.advisor', 'credit.analyst', 'credit.officer', 'payments.operator', 'payments.supervisor', 'dealer', 'invest.analyst', 'risk.analyst', 'aml.analyst', 'accountant', 'chief.accountant', 'it.admin', 'security.officer', 'auditor']
export const CUSTOMERS = ['klient', 'firma', 'firma.prezes']

export const launch = () => chromium.launch()

/** The next unused authenticator code. Codes work once, so a second one may need up to 30 s of waiting. */
export async function code(username) {
  const r = await (await fetch(`${BASE}/api/v1/identity/development/code/${username}`)).json()
  if (r.wait) await new Promise(done => setTimeout(done, r.wait * 1000))
  return r.code
}

export async function token(username) {
  const r = await fetch(`${BASE}/api/v1/identity/login`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ username, password: PASSWORD, code: await code(username) }) })
  const b = await r.json()
  if (!b.token) throw new Error(`${username} cannot sign in: ${JSON.stringify(b)}`)
  return b.token
}

/** A page that is signed in as the user and records everything that goes wrong. */
export async function open(browser, username, lang = 'pl', options = {}) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, ...options })
  const t = await token(username)
  await context.addInitScript(([t, l]) => { sessionStorage.setItem('bp.token', t); if (!localStorage.getItem('bp.lang')) localStorage.setItem('bp.lang', l) }, [t, lang])
  const page = await context.newPage()
  const problems = new Set()
  let running = 0
  let quietSince = Date.now()
  const api = r => r.url().includes('/api/')
  const ended = r => { if (api(r)) { running = Math.max(0, running - 1); quietSince = Date.now() } }
  // requests of a page that is left are cancelled without a notice
  page.on('request', r => { if (r.isNavigationRequest() && r.frame() === page.mainFrame()) running = 0; else if (api(r)) running++ })
  page.on('requestfinished', ended)
  page.on('requestfailed', ended)
  const quiet = async () => { for (const end = Date.now() + 20_000; Date.now() < end; await new Promise(r => setTimeout(r, 20))) if (running <= 0 && Date.now() - quietSince > 60) return }
  const at = () => new URL(page.url()).pathname + new URL(page.url()).search
  page.on('pageerror', e => problems.add(`${at()} script error: ${e.message}`))
  page.on('console', m => m.type() === 'error' && !m.text().startsWith('Failed to load resource') && problems.add(`${at()} console: ${m.text().slice(0, 300)}`))
  page.on('response', r => r.status() >= 400 && problems.add(`${at()} ${r.status()} ${r.request().method()} ${new URL(r.url()).pathname}${new URL(r.url()).search}`))
  return { page, context, problems, at, quiet, user: username }
}

/** Waits until the page has loaded its data, then checks that it shows no error and no code without a translation. */
export async function settled({ page, problems, at, quiet, user: username }) {
  await page.waitForTimeout(40)
  await quiet()
  await page.waitForFunction(() => document.querySelector('main, .page') && !document.querySelector('.loading'), null, { timeout: 20_000 }).catch(() => problems.add(`${at()} still loading`))
  for (const text of await page.locator('[role=alert].error').allInnerTexts()) problems.add(`${at()} shows an error: ${text.replace(/\s+/g, ' ')}`)
  for (const key of await page.evaluate(() => { const s = window.__missingTranslations; const all = [...s]; s.clear(); return all })) problems.add(`${at()} no translation: ${key}`)
}
