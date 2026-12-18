import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, download, type Row } from "../api/client";
import { DataTable } from "../components/DataTable";
import { Button, Card, Checkbox, ChildId, DefList, ErrorNote, Field, FilterBar, Input, Loading, Modal, Notice, PageHeader, Select, SelectField, StatusPill, TextField, Textarea } from "../components/ui";
import { useAuth } from "../lib/auth";
import { fmtDate, fmtDateTime, humanise, today } from "../lib/format";
import { useAction, useDebounced, useLoad } from "../lib/hooks";
import { TRANSFER_CATEGORIES, TRANSFER_TYPES, currentYear, enumOpts, opt, useClasses, useYearGroups, useYears } from "../lib/refdata";

/* The ten-step transfer workflow. */
const STEPS = [
  "Transfer initiated by sending school",
  "Purpose and record categories stated",
  "Request submitted",
  "Receiving school notified",
  "Receiving school reviews limited preview",
  "Approved (or rejected) by authorised staff",
  "Year group and class allocated",
  "Sending enrolment closed; history preserved",
  "Receiving enrolment opened under the same Child ID",
  "Transfer logged; secure package for out-of-network moves",
];

function stepFor(t: Row): number {
  return { DRAFT: 2, REQUESTED: 4, UNDER_REVIEW: 5, APPROVED: 7, COMPLETED: 10, REJECTED: 6, CANCELLED: 3 }[t.status as string] ?? 1;
}

export function Transfers() {
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const [status, setStatus] = useState("");
  const [direction, setDirection] = useState("");
  const list = useLoad<Row[]>(() => api.get<Row[]>("/transfers", { status: status || undefined, direction: direction || undefined }), [status, direction]);
  const openId = params.get("open");
  const newFor = params.get("new");

  return (
    <div>
      <PageHeader
        title="Transfers"
        subtitle="Moves between schools. The Child ID never changes; the sending school's history is closed, not deleted; data shared is limited to the stated purpose and logged."
        actions={can("transfer.initiate") && <Button variant="primary" onClick={() => setParams({ new: "" })}>Initiate transfer…</Button>}
      />
      <FilterBar>
        <Field label="Direction">{(id) => <Select id={id} value={direction} onChange={(e) => setDirection(e.target.value)} placeholder="All" options={[{ value: "incoming", label: "Incoming" }, { value: "outgoing", label: "Outgoing" }]} />}</Field>
        <Field label="Status">{(id) => <Select id={id} value={status} onChange={(e) => setStatus(e.target.value)} placeholder="All" options={enumOpts(["DRAFT", "REQUESTED", "UNDER_REVIEW", "APPROVED", "COMPLETED", "REJECTED", "CANCELLED"])} />}</Field>
      </FilterBar>
      <ErrorNote error={list.error} />
      <DataTable
        rows={list.data}
        loading={list.loading}
        rowKey={(r) => r.id}
        onRowClick={(r) => setParams({ open: r.id })}
        empty="No transfers."
        columns={[
          { key: "transfer_number", header: "Reference", render: (r) => <span className="child-id text-xs">{r.transfer_number}</span> },
          { key: "child_id", header: "Child ID", render: (r) => <ChildId id={r.child_id} /> },
          { key: "student_name", header: "Child" },
          { key: "transfer_type", header: "Type", render: (r) => humanise(r.transfer_type) },
          { key: "from_institution", header: "From", render: (r) => r.from_institution ?? "Outside network" },
          { key: "to_institution", header: "To", render: (r) => r.to_institution ?? r.external_institution_name ?? r.external_institution_country ?? "Outside network" },
          { key: "effective_date", header: "Effective", render: (r) => fmtDate(r.effective_date) },
          { key: "status", header: "Status", render: (r) => <StatusPill value={r.status} /> },
        ]}
      />
      {openId && <TransferDialog id={openId} onClose={() => setParams({})} onChanged={list.reload} />}
      {newFor !== null && <NewTransfer studentId={newFor} onClose={() => setParams({})} onCreated={(id) => { list.reload(); setParams({ open: id }); }} />}
    </div>
  );
}

function TransferDialog({ id, onClose, onChanged }: { id: string; onClose: () => void; onChanged: () => void }) {
  const { can } = useAuth();
  const t = useLoad<Row>(() => api.get(`/transfers/${id}`), [id]);
  const x = t.data;
  const toInst = x?.to_institution_id ?? "";
  const ygs = useYearGroups(x && ["REQUESTED", "UNDER_REVIEW"].includes(x.status) ? toInst : "");
  const years = useYears(x && ["REQUESTED", "UNDER_REVIEW"].includes(x.status) ? toInst : "");
  const classes = useClasses(currentYear(years.data)?.id ?? "");
  const [yg, setYg] = useState("");
  const [cl, setCl] = useState("");
  const [note, setNote] = useState("");
  const [purpose, setPurpose] = useState("");
  const [endDate, setEndDate] = useState(today());
  const act = useAction();
  useEffect(() => {
    if (x) {
      setYg(x.proposed_year_group_id ?? "");
      setCl(x.proposed_class_id ?? "");
    }
  }, [x]);
  const run = (fn: () => Promise<unknown>) => act.run(async () => { await fn(); t.reload(); onChanged(); });

  return (
    <Modal open onClose={onClose} wide title={x ? `${x.transfer_number} · ${x.student_name}` : "Transfer"}>
      {!x ? (
        t.error ? <ErrorNote error={t.error} /> : <Loading />
      ) : (
        <div className="space-y-4">
          <ol className="grid grid-cols-1 gap-x-4 gap-y-0.5 text-xs md:grid-cols-2" aria-label="Transfer workflow">
            {STEPS.map((s, i) => {
              const n = stepFor(x);
              const done = i + 1 < n || x.status === "COMPLETED";
              const cur = i + 1 === n && x.status !== "COMPLETED";
              return (
                <li key={s} className={done ? "text-good-700" : cur ? "font-semibold text-steel-800" : "text-graphite-400"}>
                  {done ? "✓" : cur ? "▸" : "○"} {i + 1}. {s}
                </li>
              );
            })}
          </ol>
          <ErrorNote error={act.error} />
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <Card title="Transfer">
              <DefList
                items={[
                  ["Status", <StatusPill value={x.status} />],
                  ["Child", <span><ChildId id={x.child_id} studentId={x.student_id} /> {x.student_name}</span>],
                  ["Type", humanise(x.transfer_type)],
                  ["From", x.from_institution ?? "Outside network"],
                  ["To", x.to_institution ?? x.external_institution_name ?? x.external_institution_country ?? "Outside network"],
                  ["Effective date", fmtDate(x.effective_date)],
                  ["Proposed year group", x.proposed_year_group ?? "—"],
                  ["Requested", fmtDateTime(x.requested_at)],
                  ["Completed", fmtDateTime(x.completed_at)],
                ]}
              />
            </Card>
            <Card title="Purpose and data shared">
              <p className="text-sm">{x.purpose}</p>
              {x.reason && <p className="mt-1 text-sm text-graphite-500">Reason: {x.reason}</p>}
              <div className="mt-2 flex flex-wrap gap-1">
                {(x.record_categories as string[]).map((c) => (
                  <span key={c} className="rounded border border-rule bg-table-50 px-1.5 py-0.5 text-xs">{humanise(c)}</span>
                ))}
              </div>
              {x.decision_note && <p className="mt-2 text-sm">Decision note: {x.decision_note}</p>}
              {x.package_sha256 && <p className="mt-2 text-xs text-graphite-500">Package SHA-256: <span className="child-id">{x.package_sha256.slice(0, 24)}…</span></p>}
            </Card>
          </div>

          {x.preview && (
            <Card title="Receiving-school preview (limited to the categories above)">
              <DefList
                items={[
                  ["Name", `${x.preview.identity.legal_first_name} ${x.preview.identity.legal_surname}`],
                  ["Date of birth", fmtDate(x.preview.identity.date_of_birth)],
                  ["Child ID", <span className="child-id">{x.preview.identity.child_id}</span>],
                  ["Enrolment history", (x.preview.enrolment_history ?? []).map((e: Row) => `${e.academic_year} ${e.year_group}`).join(", ") || "Not shared"],
                  ["Attendance", (x.preview.attendance ?? []).map((a: Row) => `${a.label}: ${a.attendance_pct}%`).join(", ") || "Not shared"],
                  ["Contacts", (x.preview.contacts ?? []).map((c: Row) => `${c.name} (${c.relationship})`).join(", ") || "Not shared"],
                ]}
              />
              <p className="mt-2 text-xs text-graphite-500">{x.preview.package?.notice}</p>
            </Card>
          )}

          <div className="space-y-3 border-t border-rule pt-3">
            {x.status === "DRAFT" && can("transfer.initiate") && (
              <Button variant="primary" disabled={act.busy} onClick={() => run(() => api.post(`/transfers/${id}/submit`))}>Submit request</Button>
            )}
            {["REQUESTED", "UNDER_REVIEW"].includes(x.status) && can("transfer.approve") && (
              <div className="space-y-2">
                <div className="grid grid-cols-3 items-end gap-2">
                  <SelectField label="Year group at receiving school" value={yg} onChange={(v) => { setYg(v); setCl(""); }} placeholder="—" options={opt(ygs.data)} />
                  <SelectField label="Class" value={cl} onChange={setCl} placeholder="Allocate later" options={opt((classes.data ?? []).filter((c) => c.year_group_id === yg), (c) => `${c.name} (${c.occupancy}/${c.capacity})`)} />
                  <TextField label="Decision note" value={note} onChange={setNote} />
                </div>
                <div className="flex gap-2">
                  {x.status === "REQUESTED" && <Button disabled={act.busy} onClick={() => run(() => api.post(`/transfers/${id}/review`, { decision: "START_REVIEW", note: note || null }))}>Start review</Button>}
                  <Button variant="primary" disabled={act.busy} onClick={() => run(() => api.post(`/transfers/${id}/review`, { decision: "APPROVE", note: note || null, year_group_id: yg || null, class_id: cl || null }))}>Approve</Button>
                  <Button variant="danger" disabled={act.busy} onClick={() => run(() => api.post(`/transfers/${id}/review`, { decision: "REJECT", note: note || null }))}>Reject</Button>
                </div>
              </div>
            )}
            {x.status === "APPROVED" && (can("transfer.approve") || can("transfer.initiate")) && (
              <Button variant="primary" disabled={act.busy} onClick={() => run(() => api.post(`/transfers/${id}/complete`))}>Complete transfer</Button>
            )}
            {x.status === "COMPLETED" && x.transfer_type === "TEMPORARY_PLACEMENT" && (
              <div className="flex items-end gap-2">
                <TextField label="End temporary placement on" type="date" value={endDate} onChange={setEndDate} />
                <Button disabled={act.busy} onClick={() => run(() => api.post(`/transfers/${id}/end-placement`, { end_date: endDate }))}>End placement</Button>
              </div>
            )}
            {x.package_document_id && can("transfer.initiate") && (
              <div className="flex items-end gap-2">
                <div className="w-96">
                  <Field label="Purpose of download *">{(fid) => <Input id={fid} value={purpose} onChange={(e) => setPurpose(e.target.value)} placeholder="e.g. Send to receiving school by secure email" />}</Field>
                </div>
                <Button disabled={act.busy || purpose.trim().length < 5} onClick={() => act.run(() => download(`/transfers/${id}/package`, { purpose }, `${x.transfer_number}.json`))}>Download secure package</Button>
              </div>
            )}
            {["DRAFT", "REQUESTED", "UNDER_REVIEW", "APPROVED"].includes(x.status) && can("transfer.initiate") && (
              <div className="flex items-end gap-2">
                <div className="w-96"><TextField label="Cancellation note" value={note} onChange={setNote} /></div>
                <Button variant="danger" disabled={act.busy || note.trim().length < 3} onClick={() => run(() => api.post(`/transfers/${id}/cancel`, { note }))}>Cancel transfer</Button>
              </div>
            )}
            <Link to={`/students/${x.student_id}?tab=transfers`} className="block text-sm text-steel-700 hover:underline">Open student profile →</Link>
          </div>
        </div>
      )}
    </Modal>
  );
}

function NewTransfer({ studentId, onClose, onCreated }: { studentId: string; onClose: () => void; onCreated: (id: string) => void }) {
  const [sid, setSid] = useState(studentId);
  const [q, setQ] = useState("");
  const dq = useDebounced(q);
  const found = useLoad<Row[]>(!sid && dq.length >= 2 ? () => api.get<Row[]>("/students/search", { q: dq, include_former: false, limit: 10 }) : null, [sid, dq]);
  const student = useLoad<Row>(sid ? () => api.get(`/students/${sid}`) : null, [sid]);
  const network = useLoad<Row[]>(() => api.get<Row[]>("/institutions", { all_network: true }), []);
  const [f, setF] = useState({ transfer_type: "WITHIN_NETWORK", to_institution_id: "", external_institution_name: "", external_institution_country: "", external_contact: "", proposed_year_group_id: "", effective_date: today(), reason: "", purpose: "" });
  const [cats, setCats] = useState<string[]>(["IDENTITY", "ENROLMENT_HISTORY", "ATTENDANCE", "ACADEMIC"]);
  const external = ["OUT_OF_NETWORK", "INTERNATIONAL"].includes(f.transfer_type);
  const ygs = useYearGroups(!external ? f.to_institution_id : "");
  const act = useAction();
  const from = student.data?.registration.current_institution_id;
  const save = () =>
    act.run(async () => {
      const t = await api.post<Row>("/transfers", {
        student_id: sid,
        transfer_type: f.transfer_type,
        to_institution_id: external ? null : f.to_institution_id || null,
        external_institution_name: external ? f.external_institution_name || null : null,
        external_institution_country: external ? f.external_institution_country || null : null,
        external_contact: external ? f.external_contact || null : null,
        proposed_year_group_id: f.proposed_year_group_id || null,
        effective_date: f.effective_date,
        reason: f.reason || null,
        purpose: f.purpose,
        record_categories: cats,
      });
      await api.post(`/transfers/${t.id}/submit`);
      onClose();
      onCreated(t.id);
    });
  return (
    <Modal
      open
      onClose={onClose}
      wide
      title="Initiate transfer"
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={act.busy || !sid || f.purpose.trim().length < 5 || (!external && !f.to_institution_id)} onClick={save}>Submit transfer request</Button></>}
    >
      {!sid ? (
        <div className="space-y-2">
          <TextField label="Find the child" value={q} onChange={setQ} placeholder="Child ID or name" />
          <ul className="space-y-1">
            {(found.data ?? []).map((r) => (
              <li key={r.student_id}>
                <button type="button" onClick={() => setSid(r.student_id)} className="w-full rounded border border-rule px-2 py-1 text-left text-sm hover:border-steel-600">
                  <span className="child-id">{r.child_id}</span> {r.name} · {r.school} {r.year_group}
                </button>
              </li>
            ))}
          </ul>
        </div>
      ) : (
        <div className="space-y-3">
          {student.data && (
            <Notice>
              <span className="child-id">{student.data.child_id}</span> {student.data.identity.legal_first_name} {student.data.identity.legal_surname} · currently {student.data.registration.current_school ?? "not on roll"} {student.data.registration.current_year_group ?? ""}. The Child ID will not change.
            </Notice>
          )}
          <div className="grid grid-cols-3 gap-3">
            <SelectField label="Type" value={f.transfer_type} onChange={(v) => setF({ ...f, transfer_type: v })} options={enumOpts(TRANSFER_TYPES.filter((t) => t !== "INTO_NETWORK"))} />
            {!external ? (
              <SelectField label="Receiving school" value={f.to_institution_id} onChange={(v) => setF({ ...f, to_institution_id: v, proposed_year_group_id: "" })} placeholder="Choose…" options={opt((network.data ?? []).filter((i) => i.id !== from))} required />
            ) : (
              <TextField label="Receiving school (outside network)" value={f.external_institution_name} onChange={(v) => setF({ ...f, external_institution_name: v })} />
            )}
            {!external ? (
              <SelectField label="Proposed year group" value={f.proposed_year_group_id} onChange={(v) => setF({ ...f, proposed_year_group_id: v })} placeholder="—" options={opt(ygs.data)} />
            ) : (
              <TextField label="Country" value={f.external_institution_country} onChange={(v) => setF({ ...f, external_institution_country: v })} />
            )}
            <TextField label="Effective date" type="date" value={f.effective_date} onChange={(v) => setF({ ...f, effective_date: v })} />
            <TextField label="Reason" value={f.reason} onChange={(v) => setF({ ...f, reason: v })} placeholder="e.g. Family relocation" />
            {external && <TextField label="Receiving contact" value={f.external_contact} onChange={(v) => setF({ ...f, external_contact: v })} />}
          </div>
          <Field label="Purpose of data sharing * (purpose limitation)">{(id) => <Textarea id={id} value={f.purpose} onChange={(e) => setF({ ...f, purpose: e.target.value })} placeholder="e.g. Continuity of education at the receiving school" />}</Field>
          <div>
            <div className="mb-1 text-xs font-medium text-graphite-700">Record categories to share (minimum necessary)</div>
            <div className="flex flex-wrap gap-4">
              {TRANSFER_CATEGORIES.map((c) => (
                <Checkbox key={c} label={humanise(c)} checked={cats.includes(c)} onChange={(v) => setCats((s) => (v ? [...s, c] : s.filter((x) => x !== c)))} />
              ))}
            </div>
            {cats.includes("SUPPORT") && <p className="mt-1 text-xs text-amber-700">▲ Support records are sensitive. Share only where needed for the child's education.</p>}
          </div>
        </div>
      )}
      <ErrorNote error={act.error} />
    </Modal>
  );
}
