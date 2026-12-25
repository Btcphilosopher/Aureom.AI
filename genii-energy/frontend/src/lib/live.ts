import { useEffect, useState } from 'react'
import { client } from './api'

const TOUCHES: Record<string, (id: string) => unknown[][]> = {
  model: (id) => [['models'], ['model', id], ['geojson', id], ['versions', id], ['simulation', id], ['reviews', id]],
  run: (id) => [['runs'], ['run', id], ['simulation'], ['system']],
  message: () => [['messages'], ['conversations']],
  report: () => [['reports']],
  demo: () => [['demonstrations'], ['models']],
  ingestion: () => [['ingestions'], ['connectors'], ['series'], ['measured']],
  connector: () => [['connectors'], ['measured']],
  series: () => [['series'], ['measured']],
  scenario: () => [['scenarios']],
}

/** Listens to the server's announcements and refreshes what they touch. */
export function useChannel(on: boolean): boolean {
  const [up, setUp] = useState(false)
  useEffect(() => {
    if (!on) return
    let ws: WebSocket | null = null
    let wait = 1000
    let timer = 0
    let over = false
    const open = () => {
      ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/api/ws`)
      ws.onopen = () => {
        setUp(true)
        wait = 1000
      }
      ws.onmessage = (e) => {
        const said = JSON.parse(String(e.data)) as { topic: string; id?: string }
        for (const key of TOUCHES[said.topic]?.(said.id ?? '') ?? []) void client.invalidateQueries({ queryKey: key })
      }
      ws.onclose = () => {
        setUp(false)
        if (over) return
        timer = window.setTimeout(open, wait)
        wait = Math.min(wait * 2, 20_000)
      }
    }
    open()
    return () => {
      over = true
      window.clearTimeout(timer)
      ws?.close()
    }
  }, [on])
  return up
}
