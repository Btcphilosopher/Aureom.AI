import { describe, expect, test } from 'vitest'
import { formats, parseDate, parseDecimal, percentToRatio } from '../src/lib/format'

const pl = formats('pl')
const en = formats('en')
const plain = (s: string) => s.replace(/\s/g, ' ') // no-break spaces

describe('numbers and dates', () => {
  test('Polish conventions', () => {
    expect(plain(pl.money('1234567.89'))).toBe('1 234 567,89 zł')
    expect(plain(pl.money('1234.5', 'EUR'))).toBe('1 234,50 EUR')
    expect(plain(pl.money('-1000'))).toBe('−1 000,00 zł')
    expect(plain(pl.pct('0.0525'))).toBe('5,25%')
    expect(pl.date('2026-06-12')).toBe('12.06.2026')
    expect(plain(pl.compact('1267900000', 'PLN'))).toBe('1,27 mld zł')
  })
  test('English conventions', () => {
    expect(en.money('1234567.89')).toBe('PLN 1,234,567.89')
    expect(en.date('2026-06-12')).toBe('12 Jun 2026')
    expect(en.compact('1267900000', 'PLN')).toBe('PLN 1.27bn')
  })
  test('large amounts keep every digit', () => expect(en.amount('9007199254740993.01')).toBe('9,007,199,254,740,993.01'))
  test('no decimals in yen, no minus in front of zero, a dash for nothing', () => {
    expect(en.money('1500', 'JPY')).toBe('JPY 1,500')
    expect(en.amount('-0.001')).toBe('0.00')
    expect(en.amount(null)).toBe('–')
  })
  test('time is shown in Warsaw time', () => expect(pl.time('2026-06-12T22:30:00Z')).toBe('13.06.2026 00:30'))
  test('account numbers in groups of four', () => expect(pl.iban('PL61109010140000071219812874')).toBe('PL61 1090 1014 0000 0712 1981 2874'))
})

describe('input', () => {
  test.each([['1 234,50', '1234.50'], ['1,234.50', '1234.50'], ['1.234,50', '1234.50'], ['0,5', '0.5'], ['12', '12'], ['-3,2', '-3.2'], ['1,234,567', '1234567']])('%s', (text, value) => expect(parseDecimal(text)).toBe(value))
  test.each(['', 'abc', '1,2,3.4.5', '12zł', '1e5', '--1'])('%s is not a number', text => expect(parseDecimal(text)).toBeNull())
  test('a thousands separator in an amount is never read as a decimal point', () => {
    expect(parseDecimal('1,234', true)).toBe('1234')
    expect(parseDecimal('1.234', true)).toBe('1234')
    expect(parseDecimal('4,251')).toBe('4.251') // a rate, not an amount
    expect(parseDecimal('1,23', true)).toBe('1.23')
  })
  test('dates in Polish and English notation', () => {
    for (const t of ['12.06.2026', '12/6/2026', '2026-06-12', ' 12.6.2026 ']) expect(parseDate(t)).toBe('2026-06-12')
    for (const t of ['31.02.2026', '12.13.2026', 'jutro', '12.06.26']) expect(parseDate(t)).toBeNull()
    expect(parseDate('')).toBe('')
  })
  test('percentages become ratios without rounding errors', () => {
    expect(percentToRatio('5.25')).toBe('0.0525')
    expect(percentToRatio('100')).toBe('1.00')
    expect(percentToRatio('0.1')).toBe('0.001')
    expect(percentToRatio('-2')).toBe('-0.02')
  })
})
