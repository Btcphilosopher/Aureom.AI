import { Pause, Play, SkipBack, SkipForward } from 'lucide-react'
import { useEffect, useState } from 'react'
import { modelTime } from '../lib/format'
import { IconButton } from './ui'

export type Mode = 'simulation' | 'historical' | 'live'
export const MODES: { value: Mode; label: string; hint: string }[] = [
  { value: 'simulation', label: 'Simulation', hint: 'Values calculated by an engine, hour by hour' },
  { value: 'historical', label: 'Historical replay', hint: 'Stored measurements of a past period' },
  { value: 'live', label: 'Live', hint: 'Only measurements that are recent, each with its age' },
]
/** Says in words what kind of numbers are on the screen. Shown wherever they are. */
export function ModeLine({ mode, children }: { mode: Mode; children: React.ReactNode }) {
  return <p className={`mode-line ${mode}`}><b>{mode === 'simulation' ? 'Simulated values' : mode === 'historical' ? 'Replay of measurements' : 'Live measurements'}</b><span>{children}</span></p>
}

export function useFrame(n: number) {
  const [i, set] = useState(0)
  const [play, setPlay] = useState(false)
  const at = Math.min(i, Math.max(0, n - 1))
  useEffect(() => {
    if (!play || n < 2) return
    const t = window.setInterval(() => set((x) => (x + 1) % n), 700)
    return () => window.clearInterval(t)
  }, [play, n])
  return { i: at, set, play, setPlay }
}

/** Moves through the hours of a result. */
export function Clock({ index, frame }: { index: string[]; frame: ReturnType<typeof useFrame> }) {
  const { i, set, play, setPlay } = frame
  const n = index.length
  return (
    <div className="clock">
      <IconButton label="One step back" onClick={() => set(Math.max(0, i - 1))}><SkipBack size={15} /></IconButton>
      <IconButton label={play ? 'Pause' : 'Play'} className={play ? 'on' : ''} onClick={() => setPlay(!play)}>{play ? <Pause size={16} /> : <Play size={16} />}</IconButton>
      <IconButton label="One step on" onClick={() => set(Math.min(n - 1, i + 1))}><SkipForward size={15} /></IconButton>
      <input type="range" min={0} max={n - 1} value={i} aria-label="Moment shown" aria-valuetext={modelTime(index[i])} onChange={(e) => { setPlay(false); set(Number(e.target.value)) }} />
      <time dateTime={index[i]}>{modelTime(index[i])}</time>
    </div>
  )
}
