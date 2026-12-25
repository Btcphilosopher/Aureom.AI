/** Numbers the way an engineer writes them: enough digits to use, no more. */
export function num(v: unknown, digits = 4): string {
  if (v === null || v === undefined || v === '') return '–'
  if (typeof v === 'boolean') return v ? 'Yes' : 'No'
  if (typeof v !== 'number') return String(v)
  if (!Number.isFinite(v)) return '–'
  const a = Math.abs(v)
  if (a === 0) return '0'
  if (a >= 1e9) return `${(v / 1e9).toLocaleString('en-GB', { maximumSignificantDigits: digits })} bn`
  if (a >= 10 ** (digits - 1)) return Math.round(v).toLocaleString('en-GB')
  if (a < 1e-4) return v.toExponential(2)
  return v.toLocaleString('en-GB', { maximumSignificantDigits: digits })
}

const UNITS: Record<string, string> = {
  GBP: '£', 'GBP/MWh': '£/MWh', 'GBP/kg': '£/kg', 'GBP/tCO2e': '£/tCO₂e', 'GBP/kW': '£/kW', 'GBP/kWh': '£/kWh', 'GBP/year': '£/year', tCO2e: 'tCO₂e', 'tCO2e/year': 'tCO₂e/year', gCO2e: 'gCO₂e',
  'gCO2e/kWh': 'gCO₂e/kWh', ohm: 'Ω', 'ohm/km': 'Ω/km', degC: '°C', deg: '°', 'm3/s': 'm³/s', m2: 'm²', m3: 'm³', 'kWh/m2': 'kWh/m²', 'GBP million': '£ million',
}
export const unit = (u: string) => UNITS[u] ?? u.replace(/^GBP/, '£').replace('CO2', 'CO₂')

export function quantity(v: unknown, u = ''): string {
  if (v === null || v === undefined || v === '') return '–'
  const n = num(v)
  if (u === 'GBP') return n.startsWith('-') ? `−£${n.slice(1)}` : `£${n}`
  return u ? `${n} ${unit(u)}` : n
}

export const words = (s: string) => {
  const t = s.replace(/_/g, ' ').trim()
  return t.charAt(0).toUpperCase() + t.slice(1)
}

const day = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', timeZone: 'UTC' })
const clock = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit', timeZone: 'UTC' })
const full = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: 'UTC' })
const here = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })

export const isTime = (x: unknown): x is string => typeof x === 'string' && /^\d{4}-\d{2}-\d{2}T\d{2}/.test(x)
export const isDay = (x: unknown): x is string => typeof x === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(x)
/** Time inside a model, in UTC. */
export const modelTime = (x: string) => `${full.format(new Date(x))} UTC`
export const shortDay = (x: string) => day.format(new Date(x))
export const shortClock = (x: string) => clock.format(new Date(x))
/** When something happened, in the reader's own time zone. */
export const localTime = (x: string | null | undefined) => (x ? here.format(new Date(x)) : '–')

export function ago(x: string | null | undefined): string {
  if (!x) return '–'
  const s = (Date.now() - new Date(x).getTime()) / 1000
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.floor(s / 60)} min ago`
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`
  return localTime(x)
}
export const minutes = (m: number | null) => (m === null ? '–' : m < 90 ? `${Math.round(m)} min` : m < 2880 ? `${Math.round(m / 60)} h` : `${Math.round(m / 1440)} days`)

/** A number with its noun: 1 run, 2 runs. */
export const count = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString('en-GB')} ${n === 1 ? one : many}`
