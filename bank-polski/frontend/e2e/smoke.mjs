// Opens every page, every tab and one record of each list, for each role. The roles that see the most, and the customers,
// are tested in Polish and in English; the others alternate, because a translation does not depend on the role.
// Usage: node e2e/smoke.mjs [user…]
import { CUSTOMERS, STAFF, BASE, launch, open, settled } from './lib.mjs'

const users = process.argv.length > 2 ? process.argv.slice(2) : [...STAFF, ...CUSTOMERS]
const browser = await launch()
const report = new Map()
let views = 0
const last = new Map()

async function tabs(s, seen) {
  const count = await s.page.locator('[role=tab]').count()
  for (let n = 0; n < count; n++) {
    const tab = s.page.locator('[role=tab]').nth(n)
    last.set(s.user, s.at())
    await tab.click()
    await settled(s)
    views++
    await record(s, seen)
  }
}

/** Opens the first record of a table: a page of its own or a dialog. Kinds of record that were seen before are skipped. */
async function record(s, seen) {
  const here = s.page.url()
  const row = s.page.locator('main tbody tr.click').first()
  if (!(await row.count()) || seen.has(here)) return
  seen.add(here)
  await row.click()
  await settled(s)
  views++
  if (s.page.url() !== here) {
    const kind = new URL(s.page.url()).pathname.replace(/\d+/g, '#')
    if (!seen.has(kind)) {
      seen.add(kind)
      await tabs(s, seen)
    }
    await s.page.goto(here)
    await settled(s)
  } else if (await s.page.locator('dialog[open]').count()) await s.page.keyboard.press('Escape')
}

async function visit(user) {
  const s = await open(browser, user)
  s.page.setDefaultTimeout(5000)
  await s.page.goto(BASE)
  await settled(s)
  const both = ['ceo', 'auditor', ...CUSTOMERS].includes(user)
  for (const lang of both ? ['pl', 'en'] : [STAFF.indexOf(user) % 2 ? 'en' : 'pl']) {
    await s.page.evaluate(l => localStorage.setItem('bp.lang', l), lang)
    await s.page.goto(BASE)
    await settled(s)
    const paths = await s.page.locator('nav a[href^="/"]').evaluateAll(all => [...new Set(all.map(a => a.getAttribute('href')))])
    if (paths.length < 2) s.problems.add('no navigation')
    const seen = new Set()
    for (const path of paths) {
      await s.page.goto(BASE + path)
      await settled(s)
      views++
      await tabs(s, seen)
      await record(s, seen)
    }
  }
  report.set(user, s.problems)
  console.log(`${user}: ${s.problems.size ? `${s.problems.size} problems` : 'ok'}`)
  await s.context.close()
}

const queue = [...users]
await Promise.all(Array.from({ length: 6 }, async () => {
  for (let u; (u = queue.shift()); ) await visit(u).catch(e => { report.set(u, new Set([`${last.get(u)} ${String(e).split('\n')[0]}`])); console.log(`${u}: ${e}`) })
}))
await browser.close()

const all = new Map()
// a missing translation is one problem, wherever it shows
for (const [u, problems] of report) for (const p of new Set([...problems].map(x => x.replace(/^\S+ (no translation)/, '$1')))) all.set(p, [...(all.get(p) ?? []), u])
for (const [p, who] of all) console.log(`- ${p}  [${who.join(', ')}]`)
console.log(`${views} views, ${all.size} different problems`)
process.exit(all.size ? 1 : 0)
