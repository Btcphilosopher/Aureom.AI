import { readdirSync, readFileSync } from 'node:fs'
import { describe, expect, test } from 'vitest'
import { audit } from '../src/i18n/audit'
import { fields } from '../src/i18n/fields'
import { figures } from '../src/i18n/figures'
import { ui } from '../src/i18n/ui'
import { values } from '../src/i18n/values'

const all = { ui, fields, figures, values, audit } as Record<string, Record<string, readonly [string, string]>>
const migrations = new URL('../../backend/bankpolski/migrations/', import.meta.url)

describe('dictionaries', () => {
  test.each(Object.keys(all))('%s has both languages, with the same placeholders', name => {
    for (const [key, pair] of Object.entries(all[name])) {
      expect(pair.every(x => x.trim() === x && x.length > 0), key).toBe(true)
      const holes = pair.map(x => [...x.matchAll(/\{(\w+)\}/g)].map(m => m[1]).sort().join())
      expect(holes[0], key).toBe(holes[1])
    }
  })
  test('the navigation uses the agreed names', () => {
    const names = { dashboard: 'Panel główny', accounts: 'Rachunki', payments: 'Płatności', transfers: 'Przelewy', loans: 'Kredyty', deposits: 'Depozyty', treasury: 'Skarbiec', investments: 'Inwestycje', risk: 'Zarządzanie ryzykiem', compliance: 'Zgodność regulacyjna', accounting: 'Księgowość', administration: 'Administracja' }
    for (const [key, polish] of Object.entries(names)) expect(all.ui[`nav_${key}`][1]).toBe(polish)
  })
  test('every status and kind that the database allows has a name', () => {
    const known = { ...values, ...figures, ...audit, ...fields } as Record<string, unknown>
    // shown with a prefix or not shown at all
    const other = new Set(['SELL_BUY', 'ALLOW', 'DENY', 'DEBIT', 'PLN', 'ASSET', 'LIABILITY', 'EXPENSE', 'ECL', 'VAR', 'STRESS', 'MIN', 'MAX', 'RATIO', 'INFO'])
    const missing = new Set<string>()
    for (const file of readdirSync(migrations)) {
      const sql = readFileSync(new URL(file, migrations), 'utf8')
      for (const [, column, list] of sql.matchAll(/CHECK \((\w+) IN \(([^)]*)\)\)/g))
        if (/status|kind|type|frequency|side|priority|severity|category|stage|direction|scope|channel|frequency|audience|family/.test(column)) for (const [, code] of list.matchAll(/'(\w+)'/g)) if (!(code in known) && !other.has(code)) missing.add(`${column}:${code}`)
    }
    const rules = readFileSync(new URL('../services/lending/assessment.py', migrations), 'utf8')
    for (const [, code] of rules.matchAll(/(?:require|factor)\("(\w+)"/g)) if (!(code in known)) missing.add(`assessment:${code}`)
    expect([...missing]).toEqual([])
  })
})
