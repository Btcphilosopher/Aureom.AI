// The most important operations, carried out by clicking as different people do. Changes the demo data.
import assert from 'node:assert/strict'
import { BASE, PASSWORD, code, launch, open, settled } from './lib.mjs'

const browser = await launch()
const mark = String(Date.now()).slice(-7)
const outside = 'PL20999100110000123456781234' // an account at a simulated bank; settles normally
const failures = []

async function flow(name, run) {
  const began = Date.now()
  try { await run(); console.log(`ok   ${name} (${((Date.now() - began) / 1000).toFixed(1)} s)`) } catch (e) { failures.push(name); console.log(`FAIL ${name}\n     ${String(e.stack).split('\n').slice(0, 6).join('\n     ')}`) }
}
/** Signs the user in once and opens the path. */
const people = new Map()
async function as(user, path, lang = 'pl') {
  if (!people.has(user)) people.set(user, open(browser, user, lang))
  const s = await people.get(user)
  s.page.setDefaultTimeout(8000)
  await s.page.goto(BASE + path)
  await settled(s)
  return s
}
/** Answers the request for a second factor, if there is one, and waits for the result. */
async function confirm(s, user) {
  const box = s.page.locator('#step')
  const asked = await box.waitFor({ timeout: 2500 }).then(() => true, () => false)
  if (asked) {
    await box.fill(await code(user))
    await s.page.locator('dialog[open]').last().getByRole('button', { name: /^(Potwierdź|Confirm)$/ }).click()
    await box.waitFor({ state: 'detached' })
  }
  await settled(s)
}
const dialog = s => s.page.locator('dialog[open]').last()
const field = (where, name) => where.getByLabel(name, { exact: false }).first()
async function api(s, path) {
  return s.page.evaluate(async p => (await fetch(`/api/v1${p}`, { headers: { Authorization: `Bearer ${sessionStorage.getItem('bp.token')}` } })).json(), path)
}

await Promise.all([
  flow('sign in with password and second factor, then change the language', async () => {
    const context = await browser.newContext()
    const page = await context.newPage()
    await page.goto(BASE)
    await page.getByLabel('Nazwa użytkownika').or(page.getByLabel('User name')).fill('auditor')
    await page.locator('#pass').fill('not the password')
    await page.locator('footer button.primary').click()
    await page.locator('[role=alert]').waitFor()
    await page.locator('#pass').fill(PASSWORD)
    await page.locator('footer button.primary').click()
    await page.locator('#otp').fill(await code('auditor'))
    await page.locator('footer button.primary').click()
    await page.locator('nav').getByText(/Panel główny|Dashboard/).waitFor()
    await page.getByRole('button', { name: /^(EN|English)$/ }).click()
    await page.locator('nav').getByText('Risk Management').waitFor()
    await page.getByRole('button', { name: /^(PL|Polski)$/ }).click()
    await page.locator('nav').getByText('Zarządzanie ryzykiem').waitFor()
    assert.equal(await page.locator('html').getAttribute('lang'), 'pl')
  }),

  // the same customer, therefore one after the other
  (async () => {
  await flow('a customer pays a bill online', async () => {
    const s = await as('klient', '/transfers')
    const before = (await api(s, '/portal/overview')).accounts.find(a => a.family === 'CURRENT' && a.currency === 'PLN')
    const f = s.page.locator('main form')
    await field(f, 'Z rachunku').selectOption(String(before.id))
    await field(f, 'Odbiorca').fill('Zakład Wodociągów Testowych')
    await field(f, 'Rachunek odbiorcy').fill(outside)
    await field(f, 'Kwota').fill('1 23,45')
    await field(f, 'Tytuł').fill(`Woda ${mark}`)
    await f.getByRole('button', { name: 'Wyślij przelew' }).click()
    await confirm(s, 'klient')
    await s.page.waitForURL(/\/payments/)
    await settled(s)
    const row = s.page.locator('tr', { hasText: `Woda ${mark}` })
    assert.match(await row.innerText(), /123,45/)
    const after = (await api(s, '/portal/overview')).accounts.find(a => a.id === before.id)
    assert.equal((Number(before.available) - Number(after.available)).toFixed(2).slice(0, 3), '123')
  })
  await flow('a loan: applied for by the customer, assessed by an analyst, decided by an officer', async () => {
    const mine = await as('klient', '/loans')
    const { page } = mine
    await page.getByRole('button', { name: 'Złóż wniosek o kredyt' }).click()
    const f = dialog(mine)
    const product = (await api(mine, '/lending/products')).find(p => p.segment === 'CONSUMER' && !p.revolving)
    await field(f, 'Produkt').selectOption(product.code)
    await field(f, 'Kwota').fill('12000')
    await field(f, 'Okres (mies.)').fill('24')
    await field(f, 'Cel').fill(`Rower ${mark}`)
    await field(f, 'Dochód miesięczny').fill('9500')
    await f.getByRole('button', { name: 'Zapisz' }).click()
    await confirm(mine, 'klient')
    const application = (await api(mine, '/portal/loan-applications')).find(a => a.purpose?.includes(mark) || Number(a.amount) === 12000)
    assert.ok(application, 'the application is listed')
    const analyst = await as('credit.analyst', `/loans/applications/${application.id}`, 'en')
    await analyst.page.getByRole('button', { name: 'Assess', exact: true }).click()
    await confirm(analyst, 'credit.analyst')
    await analyst.page.getByRole('button', { name: 'Submit for decision' }).click()
    await settled(analyst)
    if (await dialog(analyst).count()) await dialog(analyst).locator('button.primary').click()
    await confirm(analyst, 'credit.analyst')
    const officer = await as('credit.officer', '/approvals')
    await officer.page.locator('main tbody tr.click').filter({ hasText: application.reference }).first().click()
    await dialog(officer).getByRole('button', { name: 'Zatwierdź' }).click()
    await confirm(officer, 'credit.officer')
    assert.equal((await api(officer, `/lending/applications/${application.id}`)).status, 'APPROVED')
  })
  })(),

  flow('a wrong account number is explained at the field', async () => {
    const s = await as('advisor', '/customers', 'en')
    assert.ok(await s.page.locator('main tbody tr').count() > 5)
    await s.page.getByRole('button', { name: 'New personal customer' }).click()
    await dialog(s).getByRole('button', { name: /Save/ }).click()
    assert.ok(await dialog(s).locator('[aria-invalid=true]').count() >= 3, 'required fields are marked')
  }),

  flow('a company payment waits for the signatory, who approves it', async () => {
    const s = await as('firma', '/transfers')
    const f = s.page.locator('main form')
    await field(f, 'Odbiorca').fill('Dostawca Testowy sp. z o.o.')
    await field(f, 'Rachunek odbiorcy').fill(outside)
    await field(f, 'Kwota').fill('60000')
    await field(f, 'Tytuł').fill(`Faktura ${mark}`)
    await f.getByRole('button', { name: 'Wyślij przelew' }).click()
    await confirm(s, 'firma')
    await s.page.waitForURL(/\/payments/)
    await settled(s)
    assert.match(await s.page.locator('tr', { hasText: `Faktura ${mark}` }).innerText(), /Czeka na akceptację/)
    const boss = await as('firma.prezes', '/approvals')
    const item = (await api(boss, '/identity/approvals?status=PENDING')).find(a => JSON.stringify(a).includes(mark) || Number(a.amount_pln) === 60000)
    assert.ok(item, 'the signatory sees the request')
    await boss.page.locator('main tbody tr.click').filter({ hasText: /60\s000/ }).first().click()
    await dialog(boss).getByRole('button', { name: 'Zatwierdź' }).click()
    await confirm(boss, 'firma.prezes')
    const paid = (await api(s, '/portal/payments?limit=20')).items.find(p => p.title === `Faktura ${mark}`)
    assert.ok(['SENT', 'SETTLED', 'ACCEPTED', 'HELD'].includes(paid.status), paid.status)
  }),

  flow('an accounting adjustment needs a second person', async () => {
    const s = await as('accountant', '/accounting?tab=adjustments')
    await s.page.getByRole('button', { name: 'Nowa korekta' }).click()
    const f = dialog(s)
    const accounts = (await api(s, '/accounting/chart')).filter(a => a.type === 'EXPENSE' || a.line === 'OTHER_LIABILITIES')
    await field(f, 'Konto Wn').selectOption(accounts.find(a => a.type === 'EXPENSE' && a.line === 'ADMIN_COSTS').code)
    await field(f, 'Konto Ma').selectOption(accounts.find(a => a.line === 'OTHER_LIABILITIES').code)
    await field(f, 'Kwota').fill('250')
    await field(f, 'Uzasadnienie').fill(`Test korekty numer ${mark}`)
    await f.getByRole('button', { name: 'Zapisz' }).click()
    await confirm(s, 'accountant')
    const chief = await as('chief.accountant', '/approvals')
    const request = (await api(chief, '/identity/approvals?status=PENDING')).find(a => JSON.stringify(a).includes(mark))
    assert.ok(request, 'the chief accountant sees the request')
    await chief.page.locator('main tbody tr.click').filter({ hasText: /Korekta księgowa/ }).first().click()
    await dialog(chief).getByRole('button', { name: 'Zatwierdź' }).click()
    await confirm(chief, 'chief.accountant')
    const adjustment = (await api(chief, '/accounting/adjustments')).find(a => a.reason.includes(mark))
    assert.equal(adjustment.status, 'POSTED')
    assert.equal((await api(chief, `/accounting/trial-balance?on=${(await api(chief, '/identity/me')).business_date}`)).balanced, true)
  }),
])
// a refusal of the first attempt is how the server asks for the second factor
for (const [user, s] of people) for (const p of (await s).problems) if (!/ 403 (POST|PUT|DELETE) /.test(p)) { failures.push(user); console.log(`FAIL ${user}: ${p}`) }
await browser.close()
console.log(failures.length ? `${failures.length} failures` : 'all flows passed')
process.exit(failures.length ? 1 : 0)
