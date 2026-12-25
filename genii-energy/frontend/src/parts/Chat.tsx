import { useQuery } from '@tanstack/react-query'
import { ArrowUp, Check, CircleDashed, LoaderCircle, Minus } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api } from '../lib/api'
import { num, words } from '../lib/format'
import type { Message, Operation } from '../lib/types'
import { useDesk, useMay } from '../state'
import { useTalk } from '../talk'
import { NextSteps, ResultOf } from './Result'
import { Fold, Loading, Note } from './ui'

/** The conversation: what was said, what was understood, what changed and what was calculated. */
export function Chat({ wide = false }: { wide?: boolean }) {
  const { messages, busy, loading } = useTalk()
  const end = useRef<HTMLDivElement>(null)
  const last = messages.at(-1)
  useEffect(() => {
    end.current?.scrollIntoView({ block: 'end' })
  }, [last?.id, last?.state])
  return (
    <div className={wide ? 'chat wide' : 'chat'}>
      <div className="chat-list" aria-live="polite">
        {loading && <Loading what="Opening the conversation" />}
        {!loading && messages.length === 0 && <Start wide={wide} />}
        {messages.map((m) => <Turn key={m.id} m={m} last={m === last} wide={wide} />)}
        <div ref={end} />
      </div>
      <Ask busy={busy} autoFocus={wide} />
    </div>
  )
}

export function Ask({ busy, autoFocus = false }: { busy: boolean; autoFocus?: boolean }) {
  const { send } = useTalk()
  const may = useMay('converse')
  const [text, setText] = useState('')
  const go = () => {
    if (!text.trim() || busy) return
    send(text)
    setText('')
  }
  if (!may) return <Note>Your role can read models and results. Ask an administrator for the engineer role to give instructions.</Note>
  return (
    <form className="ask" onSubmit={(e) => { e.preventDefault(); go() }}>
      <textarea rows={2} value={text} autoFocus={autoFocus} aria-label="Instruction" placeholder="What should be modelled, changed or calculated?" onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); go() } }} />
      <button type="submit" disabled={busy || !text.trim()} aria-label="Send">{busy ? <LoaderCircle size={17} className="spin" /> : <ArrowUp size={17} />}</button>
    </form>
  )
}

const FIRST = [
  'Model a 400 MW offshore wind farm connected to the British electricity grid', 'Build a 250 MW, 1 GWh battery facility', 'Design a 20 MW industrial microgrid with 15 MW solar, 5 MW battery storage and a grid connection',
  'Calculate the electrolyser capacity required to produce 100 tonnes of hydrogen per day', 'Compare the economics of nuclear, offshore wind and gas generation', 'Design an integrated electricity and hydrogen network for Scotland',
]
function Start({ wide }: { wide: boolean }) {
  const { send } = useTalk()
  const { opened } = useDesk()
  const examples = useQuery({ queryKey: ['examples'], queryFn: () => api<{ study: string; title: string; agent: string; needs_model: boolean; text: string }[]>('/conversations/examples'), enabled: wide, staleTime: Infinity })
  const about = opened && Object.keys(opened.version.document.components).length > 0 ? ['Show the voltage profile across this electricity network', 'Dispatch the system for the next 24 hours', 'Add a 40 MW battery', 'What happens to frequency if we lose the largest unit?'] : []
  const groups = Object.entries(Object.groupBy(examples.data ?? [], (e) => e.agent))
  return (
    <div className="start">
      <h2>{wide ? 'Say what to build, change or find out' : 'Start with an instruction'}</h2>
      <p>Your words become changes of an engineering model and runs of numerical engines. Every number in an answer comes from a recorded calculation or your own instruction.</p>
      {about.length > 0 && <><h3>About {opened!.model.name}</h3><div className="suggestions">{about.map((t) => <button key={t} type="button" onClick={() => send(t)}>{t}</button>)}</div></>}
      <h3>Something new</h3>
      <div className="suggestions">{FIRST.slice(0, wide ? 6 : 3).map((t) => <button key={t} type="button" onClick={() => send(t)}>{t}</button>)}</div>
      {wide && groups.length > 0 && <Fold title="Examples for every study" count={examples.data!.length}><div className="examples">{groups.map(([agent, list]) => <section key={agent}><h4>{words(agent)}</h4>{list!.map((e) => <button key={e.text} type="button" title={e.title} onClick={() => send(e.text)}>{e.text}</button>)}</section>)}</div></Fold>}
    </div>
  )
}

const said = (o: Operation) => {
  const v = Object.entries(o.values ?? {}).filter(([k, x]) => !['assumed', 'provenance', 'id', 'name', 'location'].includes(k) && x !== null && typeof x !== 'object').slice(0, 5).map(([k, x]) => `${k.replace(/_/g, ' ')} ${num(x)}`).join(', ')
  const name = (o.values?.name as string) ?? o.id ?? ''
  return { add: `Added ${words(o.kind ?? '').toLowerCase()} ${name}`, update: `Changed ${name}`, remove: `Removed ${o.id}` }[o.op] + (v && o.op !== 'remove' ? `: ${v}` : '')
}

function Turn({ m, last, wide }: { m: Message; last: boolean; wide: boolean }) {
  const { send, busy } = useTalk()
  const d = m.detail
  const working = m.state === 'queued' || m.state === 'running'
  return (
    <section className="turn">
      <p className="said">{m.text}</p>
      {working && <Progress stage={m.stage} />}
      {m.error && <Note tone="critical">{m.error}</Note>}
      {m.reply && <div className="reply">{m.reply.split('\n\n').map((p, i) => <Paragraph key={i} text={p} />)}</div>}
      {d && !d.ok && d.problems.length > 0 && !d.problems.some((p) => m.reply.includes(p)) && <Note tone="warning">{d.problems.join(' ')}</Note>}
      {d && d.unused.length > 0 && <Note tone="warning">Not used: {d.unused.join(', ')}</Note>}
      {m.run_ids.map((id) => <ResultOf key={id} id={id} compact={!wide} />)}
      {d && d.questions.length > 0 && <div className="questions">{d.questions.map((q) => <div key={q.text}>{!m.reply.includes(q.text) && <p>{q.text}</p>}{last && q.suggestions.map((s) => <button key={s} type="button" disabled={busy} onClick={() => send(s)}>{s}</button>)}</div>)}</div>}
      {d && (d.assumptions.length > 0 || d.operations.length > 0 || d.stages.length > 0) && (
        <div className="turn-detail">
          {d.assumptions.length > 0 && <Fold title="Assumed" count={d.assumptions.length} open={last && d.assumptions.length < 5}><ul>{d.assumptions.map((a, i) => <li key={i}>{a.text}</li>)}</ul></Fold>}
          {d.operations.length > 0 && <Fold title={`Changes of the model, version ${m.version}`} count={d.operations.length}><ul>{d.operations.slice(0, 60).map((o, i) => <li key={i}>{said(o)}</li>)}</ul></Fold>}
          {d.findings.length > 0 && <Fold title="Remarks of the agents" count={d.findings.length}><ul>{d.findings.map((f, i) => <li key={i}><b>{words(f.agent)}</b> {f.text}</li>)}</ul></Fold>}
          <Fold title={`How it was understood, ${d.interpreter === 'rules' ? 'by rules' : 'by the language model'}`}><ol className="stages">{d.stages.map((s) => <li key={s.number} className={s.status}>{s.status === 'done' ? <Check size={13} /> : <Minus size={13} />}<b>{s.name}</b><span>{s.summary}</span></li>)}</ol></Fold>
        </div>
      )}
      {last && d && d.next_steps.length > 0 && m.run_ids.length === 0 && <NextSteps list={d.next_steps} />}
    </section>
  )
}

function Paragraph({ text }: { text: string }) {
  const lines = text.split('\n')
  if (lines.length > 1 && lines.slice(1).every((l) => /^[-•]\s/.test(l))) return <><p>{lines[0].replace(/^[-•]\s/, '')}</p><ul>{lines.slice(1).map((l) => <li key={l}>{l.replace(/^[-•]\s/, '')}</li>)}</ul></>
  return <p>{lines.map((l, i) => <span key={i}>{i > 0 && <br />}{l}</span>)}</p>
}

const NAMES = ['Interpretation', 'Intent', 'Entities', 'Parameters and units', 'Engineering context', 'Structured specification', 'Constraints and dimensions', 'Solver selection', 'Execution', 'Numerical validation', 'Visualisation', 'Explanation']
function Progress({ stage }: { stage: string }) {
  const at = NAMES.indexOf(stage)
  return <div className="progress"><LoaderCircle size={15} className="spin" /><span>{stage ? `${stage}` : 'Waiting for a free worker'}</span><i>{NAMES.map((_, i) => (i < at ? <Check key={i} size={9} /> : <CircleDashed key={i} size={9} className={i === at ? 'on' : ''} />))}</i></div>
}
