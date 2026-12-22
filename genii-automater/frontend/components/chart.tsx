import { useLayoutEffect, useRef, useState } from 'react'

/** Runs per day, completed and failed stacked. Status colours, always named in the legend. */
export function DailyRuns({ days }: { days: { date: string; completed: number; failed: number }[] }) {
  const [over, setOver] = useState<number | null>(null)
  const box = useRef<HTMLDivElement>(null)
  const [W, setW] = useState(400) // drawn at its real width, so that the text keeps its size
  useLayoutEffect(() => {
    const watch = new ResizeObserver(([e]) => e && setW(Math.max(240, e.contentRect.width)))
    watch.observe(box.current!)
    return () => watch.disconnect()
  }, [])
  const H = 170, left = 26, bottom = 22
  const top = Math.max(...days.map((d) => d.completed + d.failed), 1)
  const step = top <= 4 ? 1 : Math.ceil(top / 4)
  const max = Math.ceil(top / step) * step
  const slot = (W - left) / days.length
  const bar = Math.min(slot * 0.68, 22)
  const y = (n: number) => (H - bottom) * (1 - n / max)
  const day = (iso: string) => new Date(`${iso}T12:00`).toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
  const every = Math.ceil(days.length / Math.max(2, Math.floor(W / 80)))
  const d = over === null ? null : days[over]
  // The outer end of a bar is rounded, the end on the axis or on another part is not.
  const cap = (x: number, y0: number, y1: number, round: boolean) => {
    const r = round ? Math.min(4, bar / 2, y0 - y1) : 0
    return `M${x},${y0}V${y1 + r}q0,${-r} ${r},${-r}h${bar - 2 * r}q${r},0 ${r},${r}V${y0}Z`
  }
  return (
    <div className="chart" ref={box} onMouseLeave={() => setOver(null)}>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Runs per day over ${days.length} days: ${days.reduce((n, x) => n + x.completed, 0)} completed, ${days.reduce((n, x) => n + x.failed, 0)} failed`}>
        {Array.from({ length: max / step + 1 }, (_, i) => i * step).map((n) => (
          <g key={n}><line x1={left} x2={W} y1={y(n)} y2={y(n)} stroke="var(--line)" /><text x={left - 7} y={y(n) + 4} textAnchor="end">{n}</text></g>
        ))}
        {days.map((x, i) => {
          const at = left + i * slot + (slot - bar) / 2
          const gap = x.completed && x.failed ? 2 : 0
          return (
            <g key={x.date} opacity={over === null || over === i ? 1 : 0.45}>
              {x.completed > 0 && <path d={cap(at, y(0), y(x.completed), !x.failed)} fill="var(--good)" />}
              {x.failed > 0 && <path d={cap(at, y(x.completed) - gap, y(x.completed + x.failed), true)} fill="var(--critical)" />}
              {(days.length - 1 - i) % every === 0 && i >= every / 3 && <text x={left + i * slot + slot / 2} y={H - 4} textAnchor={i === days.length - 1 ? 'end' : 'middle'}>{day(x.date)}</text>}
              <rect x={left + i * slot} y={0} width={slot} height={H - bottom} fill="transparent" onMouseEnter={() => setOver(i)} />
            </g>
          )
        })}
      </svg>
      {d && over !== null && (
        <div className="tip" style={{ left: `${((left + (over + 0.5) * slot) / W) * 100}%`, top: `${(y(d.completed + d.failed) / H) * 100}%`, marginTop: -6 }}>
          <strong>{day(d.date)}</strong><br />{d.completed} completed{d.failed ? `, ${d.failed} failed` : ''}
        </div>
      )}
      <div className="legend" style={{ marginTop: 8 }}><span><i style={{ background: 'var(--good)' }} />Completed</span><span><i style={{ background: 'var(--critical)' }} />Failed</span></div>
    </div>
  )
}

/** One measure compared across named things. The numbers are written out, so there is no axis. */
export function Bars({ rows }: { rows: { name: string; value: number; text: string; note?: string }[] }) {
  const max = Math.max(...rows.map((r) => r.value), 1e-9)
  return (
    <ul className="stack s">
      {rows.map((r) => (
        <li key={r.name + (r.note ?? '')} title={r.note}>
          <div className="row between" style={{ marginBottom: 3 }}><span className="wrap-any">{r.name}{r.note && <span className="muted small"> {r.note}</span>}</span><span className="num">{r.text}</span></div>
          <div className="meter"><i style={{ width: `${Math.max((r.value / max) * 100, 1)}%` }} /></div>
        </li>
      ))}
    </ul>
  )
}
