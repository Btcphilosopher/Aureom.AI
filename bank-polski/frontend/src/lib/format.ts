// Number, money and date formats. Polish: 1 234 567,89 zł and 12.06.2026. English: PLN 1,234,567.89 and 12 Jun 2026.
export type Lang = 'pl' | 'en'
type Num = string | number | null | undefined

const TAG = { pl: 'pl-PL', en: 'en-GB' } as const
const DASH = '–'
const blank = (v: Num) => v === null || v === undefined || v === '' || Number.isNaN(Number(v))
const day = (v: string) => (v.length === 10 ? new Date(+v.slice(0, 4), +v.slice(5, 7) - 1, +v.slice(8, 10)) : new Date(v))

export function formats(lang: Lang) {
  const tag = TAG[lang]
  const cache = new Map<string, Intl.NumberFormat>()
  const nf = (o: Intl.NumberFormatOptions) => {
    const key = JSON.stringify(o)
    if (!cache.has(key)) cache.set(key, new Intl.NumberFormat(tag, { useGrouping: 'always' as any, ...o }))
    return cache.get(key)!
  }
  // amounts arrive as decimal strings; Intl formats them without converting to a float
  const fmt = (v: Num, o: Intl.NumberFormatOptions) => (blank(v) ? DASH : nf(o).format(v as any).replace(/^-/, '−').replace(/^−0([.,]0*)?$/, '0$1'))
  const minor = (currency: string) => (currency === 'JPY' ? 0 : 2)
  const num = (v: Num, digits = 0) => fmt(v, { minimumFractionDigits: digits, maximumFractionDigits: digits })
  const amount = (v: Num, currency = 'PLN') => num(v, minor(currency))
  const unit = (text: string, currency: string) => (text === DASH ? text : lang === 'pl' ? `${text} ${currency === 'PLN' ? 'zł' : currency}` : `${currency} ${text}`)
  return {
    num,
    amount,
    money: (v: Num, currency = 'PLN') => unit(amount(v, currency), currency),
    compact: (v: Num, currency?: string) => {
      const a = Math.abs(Number(v))
      const [d, s] = a >= 1e9 ? [1e9, lang === 'pl' ? 'mld' : 'bn'] : a >= 1e6 ? [1e6, lang === 'pl' ? 'mln' : 'm'] : a >= 1e4 ? [1e3, lang === 'pl' ? 'tys.' : 'k'] : [1, '']
      const n = Number(v) / d
      const text = blank(v) ? DASH : `${fmt(n, { maximumFractionDigits: d === 1 ? 0 : Math.abs(n) >= 100 ? 0 : Math.abs(n) >= 10 ? 1 : 2 })}${s && (lang === 'pl' ? ` ${s}` : s)}`
      return currency ? unit(text, currency) : text
    },
    pct: (v: Num, digits = 2) => fmt(v, { style: 'percent', minimumFractionDigits: digits, maximumFractionDigits: digits }),
    rate: (v: Num, digits = 4) => num(v, digits),
    date: (v?: string | null) => (v ? day(v).toLocaleDateString(tag, lang === 'pl' ? { day: '2-digit', month: '2-digit', year: 'numeric' } : { day: 'numeric', month: 'short', year: 'numeric' }) : DASH),
    time: (v?: string | null) => (v ? new Date(v).toLocaleString(tag, { day: '2-digit', month: lang === 'pl' ? '2-digit' : 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: 'Europe/Warsaw' }).replace(',', '') : DASH),
    shortDate: (v: string) => (v.length === 7 ? day(`${v}-01`).toLocaleDateString(tag, { month: 'short', year: '2-digit' }) : day(v).toLocaleDateString(tag, lang === 'pl' ? { day: '2-digit', month: '2-digit' } : { day: 'numeric', month: 'short' })),
    iban: (v?: string | null) => (v ? (/^[A-Z]{2}\d{2}/.test(v) ? v.replace(/(.{4})(?=.)/g, '$1 ') : v) : DASH),
    duration: (seconds: Num) => (blank(seconds) ? DASH : Number(seconds) < 90 ? `${num(seconds)} s` : Number(seconds) < 5400 ? `${num(Number(seconds) / 60)} min` : `${num(Number(seconds) / 3600, 1)} ${lang === 'pl' ? 'godz.' : 'h'}`),
  }
}
export type Formats = ReturnType<typeof formats>

/**
 * "1 234,50" or "1,234.50" → "1234.50"; null when it is not a number. The last separator is the decimal one, except in
 * an amount of money with three digits after it: "1,234" is one thousand, never 1.234.
 */
export function parseDecimal(text: string, money = false): string | null {
  let s = text.replace(/[\s']/g, '')
  if (money && /^-?\d{1,3}([.,])\d{3}(\1\d{3})*$/.test(s)) return s.replace(/[.,]/g, '')
  const comma = s.lastIndexOf(',')
  const dot = s.lastIndexOf('.')
  if (comma >= 0 && dot >= 0) s = comma > dot ? s.replaceAll('.', '').replace(',', '.') : s.replaceAll(',', '')
  else if (comma >= 0) s = s.split(',').length > 2 ? s.replaceAll(',', '') : s.replace(',', '.')
  return /^-?\d+(\.\d+)?$/.test(s) ? s : null
}

/** "12.06.2026", "12/6/2026" or "2026-06-12" → "2026-06-12"; '' stays empty; null when it is not a date. */
export function parseDate(text: string): string | null {
  const t = text.trim()
  if (t === '') return ''
  const m = /^(\d{1,2})[./-](\d{1,2})[./-](\d{4})$/.exec(t)
  const [y, mo, d] = m ? [+m[3], +m[2], +m[1]] : /^\d{4}-\d{2}-\d{2}$/.test(t) ? t.split('-').map(Number) : [0, 0, 0]
  const date = new Date(Date.UTC(y, mo - 1, d))
  if (!y || date.getUTCMonth() !== mo - 1 || date.getUTCDate() !== d) return null
  return date.toISOString().slice(0, 10)
}

/** Moves the decimal point two places to the left without floating point: "5.25" → "0.0525". */
export function percentToRatio(decimal: string): string {
  const negative = decimal.startsWith('-')
  const [whole, frac = ''] = decimal.replace('-', '').split('.')
  const digits = whole.padStart(3, '0')
  return `${negative ? '-' : ''}${digits.slice(0, -2).replace(/^0+(?=\d)/, '')}.${digits.slice(-2)}${frac}`
}
