import { useMutation, useQuery } from '@tanstack/react-query'
import { Pencil, Power, Trash2, Wrench, X } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { api, client } from '../lib/api'
import { glyphOf, KINDS } from '../lib/assets'
import { localTime, quantity, words } from '../lib/format'
import { plain, problems } from '../lib/schema'
import type { Component, Schema, Values } from '../lib/types'
import { useCatalogue, useChange, useDesk, useMay } from '../state'
import { useTalk } from '../talk'
import { Form } from './Form'
import { Glyph } from './SystemMap'
import { Badge, Button, Dialog, Failed, Field, Fold, IconButton, Loading, Panel, useComplain, type Tone } from './ui'

const HIDDEN = ['id', 'kind', 'name', 'status', 'location', 'provenance', 'assumed', 'protection', 'tags', 'notes']
const SOURCE: Record<string, [Tone, string]> = {
  user: ['neutral', 'Given by a person'], assumed: ['warning', 'Assumed by the platform'], synthetic: ['warning', 'Generated for demonstration'], imported: ['info', 'Imported from a file'], published: ['good', 'From a published source'], measured: ['good', 'Measured'],
}

/** Everything the model knows about one component, and what the last results say about it. */
export function Inspector({ readings }: { readings?: { label: string; value: unknown; unit?: string }[] }) {
  const { opened, chosen, choose } = useDesk()
  const catalogue = useCatalogue()
  const may = useMay('edit_model')
  const change = useChange()
  const [editing, setEditing] = useState(false)
  const [removing, setRemoving] = useState(false)
  const all = opened?.version.document.components
  const c = chosen ? all?.[chosen] : undefined
  if (!c || !all) return null
  const schema = catalogue.data?.components[c.kind]
  const facts = Object.entries(schema?.properties ?? {}).filter(([k]) => !HIDDEN.includes(k) && c[k] !== null && c[k] !== undefined && c[k] !== '' && typeof c[k] !== 'object')
  const [tone, about] = SOURCE[c.provenance.source] ?? ['neutral', c.provenance.source]
  const inside = Object.values(all).filter((x) => x.substation === c.id || x.bus === c.id || (c.kind === 'substation' && all[String(x.bus)]?.substation === c.id))
  const users = Object.values(all).filter((x) => x.id !== c.id && ['bus', 'bus_from', 'bus_to', 'bus_hv', 'bus_lv', 'substation', 'node', 'node_from', 'node_to', 'line'].some((k) => x[k] === c.id))
  const on = c.status === 'in_service'
  return (
    <Panel className="inspector" title={<><Glyph name={glyphOf(c, all)} />{c.name}</>} side={<IconButton label="Close the details" onClick={() => choose(null)}><X size={15} /></IconButton>}>
      <div className="badges"><Badge>{KINDS[c.kind] ?? words(c.kind)}</Badge>{!on && <Badge tone="warning">{words(c.status)}</Badge>}<Badge tone={tone} title={c.provenance.reference || undefined}>{about}</Badge></div>
      {readings && readings.length > 0 && <dl className="pairs live">{readings.map((r) => <div key={r.label}><dt>{r.label}</dt><dd>{quantity(r.value, r.unit)}</dd></div>)}</dl>}
      <dl className="pairs">
        {facts.map(([k, raw]) => { const s = plain(raw, schema!); const at = all[String(c[k])]; const title = s.title && s.title.toLowerCase() !== k.replace(/_/g, ' ') ? s.title : words(k.replace(/^bus_/, '')); return (
          <div key={k} className={k in c.assumed ? 'assumed' : ''} title={k in c.assumed ? `Assumed: ${c.assumed[k]}` : undefined}><dt>{title}{k in c.assumed && <i>assumed</i>}</dt><dd>{at && typeof c[k] === 'string' ? <button type="button" className="link" onClick={() => choose(at.id)}>{at.name}</button> : quantity(typeof c[k] === 'string' ? words(String(c[k])) : c[k], s.unit)}</dd></div>
        ) })}
        {c.location && <div><dt>Position</dt><dd>{c.location.lat.toFixed(3)}, {c.location.lon.toFixed(3)}</dd></div>}
      </dl>
      {c.provenance.reference && <p className="muted">Source: {c.provenance.reference}</p>}
      {c.notes && <p>{c.notes}</p>}
      {inside.length > 0 && <Fold title="Connected here" count={inside.length}><ul className="plain-list">{inside.map((x) => <li key={x.id}><button type="button" className="link" onClick={() => choose(x.id)}>{x.name}</button> <span className="muted">{KINDS[x.kind]}</span></li>)}</ul></Fold>}
      <Studies c={c} />
      <Service c={c} />
      {may && (
        <div className="actions">
          <Button icon={<Pencil size={14} />} onClick={() => setEditing(true)}>Edit</Button>
          <Button icon={<Power size={14} />} busy={change.isPending} onClick={() => change.mutate({ operations: [{ op: 'update', id: c.id, values: { status: on ? 'out_of_service' : 'in_service' } }], summary: `${c.name} ${on ? 'taken out of service' : 'put into service'}` })}>{on ? 'Take out of service' : 'Put into service'}</Button>
          <Button kind="danger" icon={<Trash2 size={14} />} onClick={() => setRemoving(true)}>Remove</Button>
        </div>
      )}
      {editing && <EditDialog c={c} onClose={() => setEditing(false)} />}
      {removing && (
        <Dialog title={`Remove ${c.name}?`} onClose={() => setRemoving(false)} foot={<><Button onClick={() => setRemoving(false)}>Keep it</Button><Button kind="danger" busy={change.isPending} onClick={() => change.mutate({ operations: [{ op: 'remove', id: c.id, cascade: true }], summary: `${c.name} removed` }, { onSuccess: () => { setRemoving(false); choose(null) } })}>Remove{users.length > 0 ? ` all ${users.length + 1}` : ''}</Button></>}>
          {users.length > 0 ? <><p>What is connected to it goes with it:</p><ul>{users.slice(0, 12).map((u) => <li key={u.id}>{u.name}</li>)}</ul></> : <p>Nothing else depends on it.</p>}
          <p className="muted">The earlier version of the model stays available, and Undo brings it back.</p>
        </Dialog>
      )}
    </Panel>
  )
}

const ASK: Record<string, (n: string) => string[]> = {
  bus: (n) => [`What are the short-circuit currents at ${n}?`, `How much generation can connect at ${n}?`], generator: (n) => [`What happens to frequency if we lose ${n}?`], wind_farm: (n) => [`What does ${n} yield?`], solar_farm: (n) => [`What does ${n} yield?`],
  storage: (n) => [`Optimise the dispatch of ${n} against electricity market prices`], electrolyser: () => ['How much hydrogen does the plant produce?'], line: (n) => [`What happens if ${n} is lost?`],
}
function Studies({ c }: { c: Component }) {
  const { send, busy } = useTalk()
  const list = ASK[c.kind]?.(c.name)
  const may = useMay('converse')
  if (!list || !may) return null
  return <div className="suggestions small">{list.map((t) => <button key={t} type="button" disabled={busy} onClick={() => send(t)}>{t}</button>)}</div>
}

interface Job { id: string; kind: string; description: string; state: string; planned_start: string | null; created_at: string }
function Service({ c }: { c: Component }) {
  const { modelId } = useDesk()
  const complain = useComplain()
  const may = useMay('write_records')
  const [open, setOpen] = useState(false)
  const [f, set] = useState({ kind: 'inspection', description: '', planned_start: '' })
  const key = ['maintenance', modelId, c.id]
  const list = useQuery({ queryKey: key, queryFn: () => api<Job[]>(`/models/${modelId}/maintenance?component_id=${c.id}`) })
  const done = { onError: complain, onSuccess: () => { setOpen(false); void client.invalidateQueries({ queryKey: key }) } }
  const add = useMutation({ mutationFn: () => api(`/models/${modelId}/maintenance`, { body: { component_id: c.id, kind: f.kind, description: f.description, planned_start: f.planned_start ? `${f.planned_start}T00:00:00Z` : null } }), ...done })
  const finish = useMutation({ mutationFn: (id: string) => api(`/models/${modelId}/maintenance/${id}`, { method: 'PATCH', body: { state: 'done' } }), ...done })
  return (
    <Fold title="Maintenance" count={list.data?.length ?? 0}>
      <ul className="plain-list">{list.data?.map((j) => <li key={j.id}><b>{words(j.kind)}</b> {j.description} <span className="muted">{words(j.state)}{j.planned_start && `, ${localTime(j.planned_start)}`}</span>{may && j.state !== 'done' && <button type="button" className="link" onClick={() => finish.mutate(j.id)}>Mark as done</button>}</li>)}</ul>
      {may && !open && <Button kind="quiet" icon={<Wrench size={14} />} onClick={() => setOpen(true)}>Record work</Button>}
      {open && <form className="form" onSubmit={(e) => { e.preventDefault(); add.mutate() }}>
        <Field label="Kind"><select value={f.kind} onChange={(e) => set({ ...f, kind: e.target.value })}>{['inspection', 'service', 'repair', 'replacement', 'outage'].map((k) => <option key={k} value={k}>{words(k)}</option>)}</select></Field>
        <Field label="Planned for"><input type="date" value={f.planned_start} onChange={(e) => set({ ...f, planned_start: e.target.value })} /></Field>
        <Field label="What"><textarea rows={2} required value={f.description} onChange={(e) => set({ ...f, description: e.target.value })} /></Field>
        <Button type="submit" busy={add.isPending}>Save</Button>
      </form>}
    </Fold>
  )
}

const SKIP = ['id', 'kind', 'provenance', 'assumed', 'protection', 'tags', 'location', 'outages', 'phase_split']
const COMMON: Schema = { type: 'object', properties: { lon: { type: 'number', title: 'Longitude', unit: 'deg', minimum: -180, maximum: 180, default: null }, lat: { type: 'number', title: 'Latitude', unit: 'deg', minimum: -90, maximum: 90, default: null } } }

function Position({ value, onChange }: { value: Component['location']; onChange: (v: Component['location'] | { lon: number | null; lat: number | null }) => void }) {
  return <Form schema={COMMON} values={{ lon: value?.lon ?? null, lat: value?.lat ?? null }} onChange={(v) => onChange(v.lon === null && v.lat === null ? null : { lon: v.lon as number, lat: v.lat as number })} />
}

function EditDialog(p: { c: Component; onClose: () => void }) {
  const schema = useCatalogue().data?.components[p.c.kind]
  return schema ? <EditForm {...p} schema={schema} /> : <Dialog title={`Edit ${p.c.name}`} onClose={p.onClose}><Loading /></Dialog>
}

function EditForm({ c, schema, onClose }: { c: Component; schema: Schema; onClose: () => void }) {
  const { opened } = useDesk()
  const change = useChange()
  const [values, setValues] = useState<Values>({ ...c })
  const errors = useMemo(() => problems(schema, values, SKIP), [schema, values])
  const changed = Object.fromEntries(Object.entries(values).filter(([k, v]) => JSON.stringify(v) !== JSON.stringify(c[k])))
  const place = values.location as Component['location']
  const half = place && (place.lon === null || place.lat === null)
  return (
    <Dialog wide title={`Edit ${c.name}`} onClose={onClose} foot={<><span className="muted">{Object.keys(changed).length ? `Changes ${Object.keys(changed).map((k) => (schema.properties?.[k]?.title ?? schema.properties?.[k]?.description ?? words(k)).toLowerCase()).join(', ')}` : 'Nothing changed yet'}</span><span className="grow" /><Button onClick={onClose}>Cancel</Button><Button kind="primary" busy={change.isPending} disabled={!Object.keys(changed).length || Object.keys(errors).length > 0 || Boolean(half)} onClick={() => change.mutate({ operations: [{ op: 'update', id: c.id, values: changed }], summary: `${c.name} changed` }, { onSuccess: onClose })}>Save as a new version</Button></>}>
      <Form schema={schema} values={values} onChange={setValues} components={opened!.version.document.components} skip={SKIP} errors={errors} assumed={c.assumed} />
      <h3>Position</h3>
      <Position value={place} onChange={(v) => setValues({ ...values, location: v })} />
    </Dialog>
  )
}

/** Adds a component. The server proposes every value that nobody has given and says why. */
export function AddDialog({ kind: first, start = {}, onClose }: { kind?: string; start?: Values; onClose: () => void }) {
  const { opened, modelId, choose } = useDesk()
  const catalogue = useCatalogue().data
  const change = useChange()
  const [kind, setKind] = useState(first ?? '')
  const [given, setGiven] = useState<Values>(start)
  const [asked, setAsked] = useState(given)
  useEffect(() => {
    const t = window.setTimeout(() => setAsked(given), 250)
    return () => window.clearTimeout(t)
  }, [given])
  const draft = useQuery({ queryKey: ['draft', modelId, opened?.version.number, kind, asked], queryFn: () => api<Component>(`/models/${modelId}/draft`, { body: { kind, values: asked } }), enabled: Boolean(kind), retry: false, placeholderData: (old) => (old?.kind === kind ? old : undefined) })
  const schema = kind ? catalogue?.components[kind] : undefined
  const values = { ...draft.data, ...given } as Values
  const edit = (next: Values) => {
    const touched: Values = { ...given }
    for (const [k, v] of Object.entries(next)) if (JSON.stringify(v) !== JSON.stringify(values[k])) touched[k] = v
    setGiven(touched)
  }
  const errors = schema && draft.data ? problems(schema, values, SKIP) : {}
  const place = (values.location ?? null) as Component['location']
  const assumptions = Object.keys(draft.data?.assumed ?? {}).filter((k) => !(k in given)).length
  const add = () => {
    const { id: _, kind: __, ...rest } = values
    const assumed = Object.fromEntries(Object.entries(draft.data!.assumed).filter(([k]) => !(k in given)))
    change.mutate({ operations: [{ op: 'add', kind, values: { ...rest, assumed } }], summary: `${String(values.name)} added` }, { onSuccess: (m) => { const added = Object.keys(m.version.document.components).find((i) => !(i in opened!.version.document.components)); if (added) choose(added); onClose() } })
  }
  return (
    <Dialog wide title={kind ? `Add: ${KINDS[kind] ?? words(kind)}` : 'Add a component'} onClose={onClose} foot={kind && <><span className="muted">{assumptions > 0 && `Assumed values: ${assumptions}. They will be marked`}</span><span className="grow" /><Button onClick={onClose}>Cancel</Button><Button kind="primary" busy={change.isPending} disabled={!draft.data || draft.isError || draft.isPlaceholderData || asked !== given || Object.keys(errors).length > 0} onClick={add}>Add to the model</Button></>}>
      {!kind ? <div className="kinds">{Object.entries(KINDS).map(([k, t]) => <button key={k} type="button" onClick={() => setKind(k)}><Glyph name={KIND_GLYPH[k] ?? 'substation'} size={22} />{t}</button>)}</div> : !schema ? <Loading /> : <>
        {draft.isError && <Failed error={draft.error} />}
        <Form schema={schema} values={values} onChange={edit} components={opened?.version.document.components} skip={SKIP} errors={errors} assumed={Object.fromEntries(Object.entries(draft.data?.assumed ?? {}).filter(([k]) => !(k in given)))} only={draft.data ? undefined : Object.keys(schema.properties ?? {}).filter((k) => /^(bus|node|line|substation)/.test(k) && k !== 'line_type')} />
        {['substation', 'generator', 'wind_farm', 'solar_farm', 'storage', 'load', 'electrolyser', 'external_grid', 'hydrogen_node', 'distribution_network', 'bus', 'hydrogen_store', 'hvdc_link'].includes(kind) && draft.data && <Fold title="Position" open={Boolean(place)}><Position value={place} onChange={(v) => setGiven({ ...given, location: v })} /></Fold>}
      </>}
    </Dialog>
  )
}
const KIND_GLYPH: Record<string, string> = { generator: 'power', wind_farm: 'wind', solar_farm: 'solar', storage: 'battery', load: 'demand', distribution_network: 'distribution', external_grid: 'interconnector', hvdc_link: 'interconnector', electrolyser: 'h2_production', hydrogen_node: 'h2_storage', hydrogen_store: 'h2_storage' }

