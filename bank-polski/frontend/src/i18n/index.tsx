import { createContext, useContext, useMemo, useState, type ReactNode } from 'react'
import { setLocale } from '../lib/api'
import { formats, type Formats, type Lang } from '../lib/format'
import { audit } from './audit'
import { fields } from './fields'
import { figures } from './figures'
import { ui } from './ui'
import { values } from './values'

export type UiKey = keyof typeof ui
type Pair = readonly [en: string, pl: string]

const missing = new Set<string>()
if (typeof window !== 'undefined') (window as any).__missingTranslations = missing

function find(dictionaries: Record<string, Pair>[], key: string, lang: Lang): string {
  for (const d of dictionaries) if (Object.hasOwn(d, key)) return d[key][lang === 'pl' ? 1 : 0]
  // currency codes are the same in both languages
  if (/^(PLN|EUR|USD|GBP|CHF|JPY|SEK|NOK|DKK|CZK|HUF|CAD|AUD)$/.test(key)) return key
  if (/^[A-Za-z][A-Za-z0-9]*(_[A-Za-z0-9]+)*$/.test(key)) missing.add(key)
  return key.replaceAll('_', ' ')
}

export interface I18n extends Formats {
  lang: Lang
  setLang: (l: Lang) => void
  /** interface text, with {placeholders} */
  t: (key: UiKey, vars?: Record<string, string | number>) => string
  /** label of a form field or table column */
  f: (key: string) => string
  /** label of a coded value, statement line or figure */
  v: (code: string | number | null | undefined) => string
  /** the _en or _pl column of a record */
  loc: (row: any, stem?: string) => string
}

export function makeI18n(lang: Lang, setLang: (l: Lang) => void = () => {}): I18n {
  return {
    ...formats(lang),
    lang,
    setLang,
    t: (key, vars) => ui[key][lang === 'pl' ? 1 : 0].replace(/\{(\w+)\}/g, (_, k) => String(vars?.[k] ?? '')),
    f: key => find([fields, figures], key, lang),
    v: code => (code === null || code === undefined || code === '' ? '–' : find([values, figures, audit, fields], String(code), lang)),
    loc: (row, stem = 'name') => row?.[`${stem}_${lang}`] ?? row?.[stem] ?? '',
  }
}

const Context = createContext<I18n>(makeI18n('pl'))
export const useI18n = () => useContext(Context)

export function initialLang(): Lang {
  const saved = localStorage.getItem('bp.lang')
  return saved === 'en' || saved === 'pl' ? saved : navigator.language.startsWith('en') ? 'en' : 'pl'
}

export function I18nProvider({ children }: { children: ReactNode }) {
  const [lang, set] = useState<Lang>(initialLang)
  const value = useMemo(() => {
    setLocale(lang)
    document.documentElement.lang = lang
    return makeI18n(lang, l => {
      localStorage.setItem('bp.lang', l)
      set(l)
    })
  }, [lang])
  return <Context.Provider value={value}>{children}</Context.Provider>
}
