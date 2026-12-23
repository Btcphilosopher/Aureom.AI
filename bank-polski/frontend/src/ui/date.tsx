import { useEffect, useRef, useState } from 'react'
import { useI18n } from '../i18n'
import { parseDate } from '../lib/format'

/**
 * A date in the conventions of the chosen language: 12.06.2026 or 12/06/2026. The date field of the browser follows the
 * language of the browser instead, so it only serves as the calendar behind the button. The value is always yyyy-mm-dd.
 */
export function DateInput({ value, onChange, ...rest }: { value: string; onChange: (v: string) => void; id?: string; required?: boolean; 'aria-invalid'?: boolean; 'aria-describedby'?: string }) {
  const i = useI18n()
  const show = (v: string) => (/^\d{4}-\d{2}-\d{2}$/.test(v) ? v.split('-').reverse().join(i.lang === 'pl' ? '.' : '/') : v)
  const [text, setText] = useState(() => show(value))
  const native = useRef<HTMLInputElement>(null)
  useEffect(() => setText(show(value)), [value, i.lang])
  const take = (t: string) => {
    const d = parseDate(t)
    if (d !== null) onChange(d)
    else onChange(t.trim()) // left as it is, so that the form can mark it
  }
  return (
    <div className="date">
      <input {...rest} inputMode="numeric" autoComplete="off" maxLength={10} placeholder={i.t('datePattern')} value={text} onChange={e => { setText(e.target.value); if (parseDate(e.target.value)) onChange(parseDate(e.target.value)!) }}
        onBlur={() => text !== show(value) && take(text)} onKeyDown={e => e.key === 'Enter' && text !== show(value) && take(text)} />
      <button type="button" aria-label={i.t('openCalendar')} onClick={() => native.current?.showPicker?.()}><svg viewBox="0 0 16 16" width="15" height="15" aria-hidden="true"><path d="M2 3.500h12v10.500H2zM2 6.500h12M5 1.500v3M11 1.500v3" fill="none" stroke="currentColor" strokeWidth="1.400" /></svg></button>
      <input ref={native} type="date" tabIndex={-1} aria-hidden="true" value={/^\d{4}-\d{2}-\d{2}$/.test(value) ? value : ''} onChange={e => onChange(e.target.value)} />
    </div>
  )
}
