const locale = navigator.language

export function when(iso: string | null | undefined): string {
  if (!iso) return ''
  const d = new Date(iso)
  const time = d.toLocaleTimeString(locale, { hour: '2-digit', minute: '2-digit' })
  const day = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime()
  const away = Math.round((day(d) - day(new Date())) / 86_400_000)
  if (away === 0) return `Today ${time}`
  if (away === -1) return `Yesterday ${time}`
  if (away === 1) return `Tomorrow ${time}`
  const other = d.getFullYear() !== new Date().getFullYear()
  return `${d.toLocaleDateString(locale, { day: 'numeric', month: 'short', ...(other ? { year: 'numeric' } : {}) })} ${time}`
}

export function duration(seconds: number | null | undefined): string {
  if (seconds == null) return ''
  if (seconds < 1) return '< 1 s'
  if (seconds < 90) return `${Math.round(seconds)} s`
  if (seconds < 5400) return `${Math.round(seconds / 60)} min`
  return `${(seconds / 3600).toLocaleString(locale, { maximumFractionDigits: 1 })} h`
}

export const size = (bytes: number | null) =>
  bytes == null ? '' : bytes < 1024 ? `${bytes} B` : bytes < 1048576 ? `${Math.round(bytes / 1024)} KB` : `${(bytes / 1048576).toFixed(1)} MB`

export const number = (n: number) => n.toLocaleString(locale)
export const percent = (n: number) => `${Math.round(n * 100)}%`
export const sentence = (text: string) => { const t = text.replaceAll('_', ' ').trim(); return t.charAt(0).toUpperCase() + t.slice(1) }
export const count = (n: number, one: string, many = `${one}s`) => `${number(n)} ${n === 1 ? one : many}`

const DAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday']
/** The common schedules in words; anything else is shown as written. */
export function schedule(s: { cron: string; timezone: string }): string {
  const [m, h, dom, mon, dow] = s.cron.split(/\s+/)
  const zone = s.timezone.replaceAll('_', ' ')
  if (!/^\d+$/.test(m ?? '') || mon !== '*') return `${s.cron} (${zone})`
  if (h === '*' && dom === '*' && dow === '*') return `Every hour at ${m!.padStart(2, '0')} minutes past`
  if (!/^\d+$/.test(h ?? '')) return `${s.cron} (${zone})`
  const at = `at ${h!.padStart(2, '0')}:${m!.padStart(2, '0')} (${zone})`
  if (dom === '*' && dow === '*') return `Every day ${at}`
  if (dom === '*' && dow === '1-5') return `Every weekday ${at}`
  if (dom === '*' && /^[0-7]$/.test(dow ?? '')) return `Every ${DAYS[Number(dow) % 7]} ${at}`
  if (/^\d+$/.test(dom ?? '') && dow === '*') return `Day ${dom} of every month ${at}`
  return `${s.cron} (${zone})`
}
