import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, download, type Row } from "../api/client";
import { DataTable } from "../components/DataTable";
import { InstitutionSelect, useWorkingInstitution } from "../components/InstitutionSelect";
import { Button, Card, ChildId, DefList, DemoTag, ErrorNote, Field, FilterBar, Input, Loading, Modal, Notice, PageHeader, Select, SelectField, StatusPill, TextField, Textarea } from "../components/ui";
import { useAuth } from "../lib/auth";
import { fmtDate, fmtDateTime, humanise, today } from "../lib/format";
import { useAction, useDebounced, useLoad } from "../lib/hooks";
import { currentYear, opt, useClasses, useYearGroups, useYears } from "../lib/refdata";

const STATUSES = ["DRAFT", "SUBMITTED", "DUPLICATE_REVIEW", "VALIDATED", "WAITING_LIST", "APPROVED", "REJECTED", "WITHDRAWN"];

/* The twelve stages of the admissions process, shown as guidance. */
const STEPS = [
  "Application received",
  "Child details captured",
  "Guardian details captured",
  "Supporting documents",
  "Validation of required fields",
  "Duplicate check against existing children",
  "Reconcile with existing Child ID, if found",
  "Waiting list (if oversubscribed)",
  "Decision by authorised staff",
  "Child ID issued or linked",
  "Enrolment and class placement",
  "Welcome and record complete",
];

function stepFor(status: string): number {
  return { DRAFT: 3, SUBMITTED: 5, DUPLICATE_REVIEW: 6, VALIDATED: 8, WAITING_LIST: 8, APPROVED: 12, REJECTED: 9, WITHDRAWN: 9 }[status] ?? 1;
}

export function Admissions() {
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const [inst, setInst] = useWorkingInstitution();
  const [status, setStatus] = useState("");
  const [q, setQ] = useState("");
  const dq = useDebounced(q);
  const [openId, setOpenId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const importing = params.get("import") === "1";
  const list = useLoad<Row[]>(() => api.get<Row[]>("/admissions", { institution_id: inst || undefined, status: status || undefined, q: dq || undefined }), [inst, status, dq]);
  const counts = (list.data ?? []).reduce<Record<string, number>>((acc, a) => ((acc[a.status] = (acc[a.status] ?? 0) + 1), acc), {});

  return (
    <div>
      <PageHeader
        title="Admissions"
        subtitle="Applications are checked against existing children before any Child ID is issued. A second Child ID is never created automatically."
        actions={
          can("admissions.manage") && (
            <>
              <Button onClick={() => setParams({ import: "1" })}>Bulk import…</Button>
              <Button variant="primary" onClick={() => setCreating(true)}>New application…</Button>
            </>
          )
        }
      />
      <FilterBar>
        <InstitutionSelect value={inst} onChange={setInst} allowAll />
        <Field label="Status">{(id) => <Select id={id} value={status} onChange={(e) => setStatus(e.target.value)} placeholder="All" options={STATUSES.map((s) => ({ value: s, label: `${humanise(s)}${counts[s] && !status ? ` (${counts[s]})` : ""}` }))} />}</Field>
        <Field label="Search">{(id) => <Input id={id} value={q} onChange={(e) => setQ(e.target.value)} placeholder="Name or application no." />}</Field>
      </FilterBar>
      <ErrorNote error={list.error} />
      <DataTable
        rows={list.data}
        loading={list.loading}
        rowKey={(r) => r.id}
        onRowClick={(r) => setOpenId(r.id)}
        empty="No applications."
        columns={[
          { key: "application_number", header: "Application", render: (r) => <span className="child-id text-xs">{r.application_number}</span> },
          { key: "legal_surname", header: "Child", render: (r) => <span>{r.legal_first_name} {r.legal_surname} {r.is_demo && <DemoTag />}</span> },
          { key: "date_of_birth", header: "Date of birth", render: (r) => fmtDate(r.date_of_birth) },
          { key: "institution", header: "School" },
          { key: "proposed_year_group", header: "Year group", render: (r) => r.proposed_year_group ?? "—" },
          { key: "proposed_admission_date", header: "Proposed start", render: (r) => fmtDate(r.proposed_admission_date) },
          { key: "status", header: "Status", render: (r) => <StatusPill value={r.status} /> },
          { key: "flags", header: "Checks", sortable: false, render: (r) => (
            <span className="text-xs">
              {(r.validation_errors ?? []).length > 0 && <span className="text-amber-700">▲ {(r.validation_errors as string[]).length} missing</span>}
              {(r.duplicate_candidates ?? []).length > 0 && r.status === "DUPLICATE_REVIEW" && <span className="ml-1 text-amber-700">▲ possible existing child</span>}
              {r.waiting_list_position && <span className="text-graphite-500">Waiting list #{r.waiting_list_position}</span>}
            </span>
          ) },
          { key: "child_id", header: "Child ID", render: (r) => (r.child_id ? <ChildId id={r.child_id} studentId={r.student_id} /> : <span className="text-graphite-400">Not yet issued</span>) },
        ]}
      />
      {openId && <AdmissionDetail id={openId} onClose={() => setOpenId(null)} onChanged={list.reload} />}
      <NewApplication open={creating} onClose={() => setCreating(false)} defaultInst={inst} onCreated={(id) => { list.reload(); setOpenId(id); }} />
      <BulkImport open={importing} onClose={() => setParams({})} defaultInst={inst} onDone={list.reload} />
    </div>
  );
}

function AdmissionDetail({ id, onClose, onChanged }: { id: string; onClose: () => void; onChanged: () => void }) {
  const { can } = useAuth();
  const a = useLoad<Row>(() => api.get(`/admissions/${id}`), [id]);
  const act = useAction();
  const [note, setNote] = useState("");
  const [reason, setReason] = useState("");
  const run = (fn: () => Promise<unknown>) =>
    act.run(async () => {
      await fn();
      a.reload();
      onChanged();
    });
  const x = a.data;
  return (
    <Modal open onClose={onClose} wide title={x ? `${x.application_number} · ${x.legal_first_name} ${x.legal_surname}` : "Application"}>
      {!x ? (
        <Loading />
      ) : (
        <div className="space-y-4">
          <ol className="grid grid-cols-2 gap-x-4 gap-y-0.5 text-xs md:grid-cols-3" aria-label="Admissions workflow">
            {STEPS.map((s, i) => {
              const done = i + 1 < stepFor(x.status) || x.status === "APPROVED";
              const current = i + 1 === stepFor(x.status) && x.status !== "APPROVED";
              return (
                <li key={s} className={done ? "text-good-700" : current ? "font-semibold text-steel-800" : "text-graphite-400"}>
                  {done ? "✓" : current ? "▸" : "○"} {i + 1}. {s}
                </li>
              );
            })}
          </ol>
          <div className="flex items-center gap-2">
            <StatusPill value={x.status} />
            {x.child_id && (
              <span className="text-sm">
                Child ID <ChildId id={x.child_id} studentId={x.student_id} /> {x.decision_reason && <span className="text-graphite-500">· {x.decision_reason}</span>}
              </span>
            )}
          </div>
          <ErrorNote error={act.error} />
          {(x.validation_errors ?? []).length > 0 && (
            <Notice tone="warning">
              Missing or invalid: {(x.validation_errors as string[]).join("; ")}
            </Notice>
          )}

          {x.status === "DUPLICATE_REVIEW" && (
            <Card title="Possible existing child — review required">
              <p className="mb-2 text-sm text-graphite-700">
                The child may already hold a Child ID. Link the application to the existing record (the child keeps their Child ID) or confirm this is a different child. This requires the identity reconciliation permission.
              </p>
              <DataTable
                dense
                rows={x.duplicate_candidates}
                rowKey={(r) => r.student_id}
                columns={[
                  { key: "child_id", header: "Child ID", render: (r) => <ChildId id={r.child_id} studentId={r.student_id} /> },
                  { key: "name", header: "Name" },
                  { key: "date_of_birth", header: "Date of birth", render: (r) => fmtDate(r.date_of_birth) },
                  { key: "status", header: "Status", render: (r) => <StatusPill value={r.status} /> },
                  { key: "score", header: "Match", align: "right", render: (r) => `${Math.round(r.score * 100)}%` },
                  { key: "reasons", header: "Why", sortable: false, render: (r) => <span className="text-xs">{(r.reasons ?? []).join("; ")}</span> },
                  {
                    key: "link",
                    header: "",
                    sortable: false,
                    render: (r) =>
                      can("identity.reconcile") ? (
                        <Button variant="primary" disabled={act.busy || note.trim().length < 3} onClick={() => run(() => api.post(`/admissions/${id}/resolve-duplicate`, { decision: "LINK_EXISTING", student_id: r.student_id, note }))}>
                          Link to this child
                        </Button>
                      ) : null,
                  },
                ]}
              />
              {can("identity.reconcile") ? (
                <div className="mt-3 flex items-end gap-2">
                  <div className="flex-1">
                    <Field label="Reconciliation note * (evidence checked)">{(fid) => <Input id={fid} value={note} onChange={(e) => setNote(e.target.value)} />}</Field>
                  </div>
                  <Button disabled={act.busy || note.trim().length < 3} onClick={() => run(() => api.post(`/admissions/${id}/resolve-duplicate`, { decision: "CONFIRM_NEW", note }))}>
                    Confirm different child
                  </Button>
                </div>
              ) : (
                <Notice>Ask a user with identity reconciliation permission (e.g. headteacher) to resolve this.</Notice>
              )}
            </Card>
          )}

          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <Card title="Child">
              <DefList
                items={[
                  ["Legal name", [x.legal_first_name, x.middle_names, x.legal_surname].filter(Boolean).join(" ")],
                  ["Preferred name", x.preferred_name ?? "—"],
                  ["Date of birth", fmtDate(x.date_of_birth)],
                  ["Language", x.preferred_language ?? "—"],
                  ["Address", [x.address_line1, x.town, x.postcode].filter(Boolean).join(", ") || "—"],
                  ["Previous school", x.previous_school ?? "—"],
                ]}
              />
            </Card>
            <Card title="Placement">
              <DefList
                items={[
                  ["School", x.institution],
                  ["Year group", x.proposed_year_group ?? "—"],
                  ["Class", x.proposed_class ?? "—"],
                  ["Proposed start", fmtDate(x.proposed_admission_date)],
                  ["Entry route", humanise(x.entry_route)],
                  ["Received", fmtDateTime(x.created_at)],
                ]}
              />
            </Card>
          </div>
          <Card title="Parents and guardians">
            {(x.guardians ?? []).length === 0 ? (
              <p className="text-sm text-graphite-500">None given.</p>
            ) : (
              <ul className="text-sm">
                {(x.guardians as Row[]).map((g, i) => (
                  <li key={i}>
                    {g.first_name} {g.surname} ({g.relationship_type}) · {g.phone_primary ?? "—"} · {g.email ?? "—"}
                  </li>
                ))}
              </ul>
            )}
          </Card>
          {x.notes && <p className="text-sm text-graphite-700">Notes: {x.notes}</p>}

          <div className="flex flex-wrap items-end gap-2 border-t border-rule pt-3">
            {can("admissions.manage") && ["DRAFT", "SUBMITTED"].includes(x.status) && (
              <Button variant="primary" disabled={act.busy} onClick={() => run(() => api.post(`/admissions/${id}/submit`))}>
                Validate &amp; check duplicates
              </Button>
            )}
            {can("admissions.approve") && ["VALIDATED", "WAITING_LIST"].includes(x.status) && (
              <Button variant="primary" disabled={act.busy} onClick={() => run(() => api.post(`/admissions/${id}/approve`))}>
                Approve &amp; enrol
              </Button>
            )}
            {["DRAFT", "SUBMITTED", "VALIDATED", "DUPLICATE_REVIEW", "WAITING_LIST"].includes(x.status) && can("admissions.manage") && (
              <>
                <div className="w-64">
                  <Field label="Reason (for decisions)">{(fid) => <Input id={fid} value={reason} onChange={(e) => setReason(e.target.value)} />}</Field>
                </div>
                {x.status !== "WAITING_LIST" && (
                  <Button disabled={act.busy} onClick={() => run(() => api.post(`/admissions/${id}/decision`, { status: "WAITING_LIST", reason: reason || null }))}>Waiting list</Button>
                )}
                <Button disabled={act.busy} onClick={() => run(() => api.post(`/admissions/${id}/decision`, { status: "WITHDRAWN", reason: reason || null }))}>Withdrawn</Button>
                {can("admissions.approve") && (
                  <Button variant="danger" disabled={act.busy} onClick={() => run(() => api.post(`/admissions/${id}/decision`, { status: "REJECTED", reason: reason || null }))}>Reject</Button>
                )}
              </>
            )}
            {["REJECTED", "WITHDRAWN"].includes(x.status) && can("admissions.manage") && (
              <Button disabled={act.busy} onClick={() => run(() => api.post(`/admissions/${id}/reopen`))}>Reopen</Button>
            )}
            {x.student_id && (
              <Link to={`/students/${x.student_id}`} className="ml-auto text-sm text-steel-700 hover:underline">
                Open student profile →
              </Link>
            )}
          </div>
        </div>
      )}
    </Modal>
  );
}

const blankChild = { legal_first_name: "", middle_names: "", legal_surname: "", preferred_name: "", date_of_birth: "", preferred_language: "English", address_line1: "", town: "", postcode: "", previous_school: "", notes: "" };
const blankGuardian = { first_name: "", surname: "", relationship_type: "Mother", phone_primary: "", email: "" };

function NewApplication({ open, onClose, defaultInst, onCreated }: { open: boolean; onClose: () => void; defaultInst: string; onCreated: (id: string) => void }) {
  const [inst, setInst] = useState(defaultInst);
  useEffect(() => setInst(defaultInst), [defaultInst, open]);
  const years = useYears(open ? inst : "");
  const [yearId, setYearId] = useState("");
  const year = yearId || currentYear(years.data)?.id || "";
  const ygs = useYearGroups(open ? inst : "");
  const classes = useClasses(open ? year : "");
  const [yg, setYg] = useState("");
  const [cl, setCl] = useState("");
  const [start, setStart] = useState(today());
  const [route, setRoute] = useState("NEW");
  const [c, setC] = useState(blankChild);
  const [g, setG] = useState(blankGuardian);
  const act = useAction();
  const save = (submit: boolean) =>
    act.run(async () => {
      const body = {
        institution_id: inst,
        academic_year_id: year || null,
        proposed_year_group_id: yg || null,
        proposed_class_id: cl || null,
        proposed_admission_date: start || null,
        entry_route: route,
        ...Object.fromEntries(Object.entries(c).map(([k, v]) => [k, v === "" ? null : v])),
        guardians: g.first_name && g.surname ? [{ ...g, email: g.email || null, phone_primary: g.phone_primary || null }] : [],
      };
      const created = await api.post<Row>("/admissions", body);
      if (submit) await api.post(`/admissions/${created.id}/submit`);
      setC(blankChild);
      setG(blankGuardian);
      onClose();
      onCreated(created.id);
    });
  return (
    <Modal
      open={open}
      onClose={onClose}
      wide
      title="New admission application"
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button disabled={act.busy || !inst || !c.legal_first_name || !c.legal_surname || !c.date_of_birth} onClick={() => save(false)}>Save draft</Button>
          <Button variant="primary" disabled={act.busy || !inst || !c.legal_first_name || !c.legal_surname || !c.date_of_birth} onClick={() => save(true)}>Save &amp; validate</Button>
        </>
      }
    >
      <div className="grid grid-cols-3 gap-3">
        <InstitutionSelect value={inst} onChange={(v) => { setInst(v); setYg(""); setCl(""); setYearId(""); }} label="School *" />
        <SelectField label="Academic year" value={year} onChange={setYearId} options={opt(years.data, (y) => y.label)} />
        <SelectField label="Entry route" value={route} onChange={setRoute} options={[{ value: "NEW", label: "New to the network" }, { value: "READMISSION", label: "Readmission" }, { value: "TRANSFER_IN", label: "Transfer in" }]} />
        <SelectField label="Year group" value={yg} onChange={(v) => { setYg(v); setCl(""); }} placeholder="—" options={opt(ygs.data)} />
        <SelectField label="Class" value={cl} onChange={setCl} placeholder="Allocate later" options={opt((classes.data ?? []).filter((x) => x.year_group_id === yg), (x) => `${x.name} (${x.occupancy}/${x.capacity})`)} />
        <TextField label="Proposed start date" type="date" value={start} onChange={setStart} />
      </div>
      <h3 className="mt-4 mb-2 text-sm font-semibold">Child</h3>
      <div className="grid grid-cols-3 gap-3">
        <TextField label="Legal first name" required value={c.legal_first_name} onChange={(v) => setC({ ...c, legal_first_name: v })} />
        <TextField label="Middle names" value={c.middle_names} onChange={(v) => setC({ ...c, middle_names: v })} />
        <TextField label="Legal surname" required value={c.legal_surname} onChange={(v) => setC({ ...c, legal_surname: v })} />
        <TextField label="Preferred name" value={c.preferred_name} onChange={(v) => setC({ ...c, preferred_name: v })} />
        <TextField label="Date of birth" required type="date" value={c.date_of_birth} onChange={(v) => setC({ ...c, date_of_birth: v })} />
        <TextField label="Preferred language" value={c.preferred_language} onChange={(v) => setC({ ...c, preferred_language: v })} />
        <TextField label="Address" value={c.address_line1} onChange={(v) => setC({ ...c, address_line1: v })} />
        <TextField label="Town" value={c.town} onChange={(v) => setC({ ...c, town: v })} />
        <TextField label="Postcode" value={c.postcode} onChange={(v) => setC({ ...c, postcode: v })} />
        <TextField label="Previous school" value={c.previous_school} onChange={(v) => setC({ ...c, previous_school: v })} />
      </div>
      <h3 className="mt-4 mb-2 text-sm font-semibold">Parent or guardian</h3>
      <div className="grid grid-cols-3 gap-3">
        <TextField label="First name" value={g.first_name} onChange={(v) => setG({ ...g, first_name: v })} />
        <TextField label="Surname" value={g.surname} onChange={(v) => setG({ ...g, surname: v })} />
        <TextField label="Relationship" value={g.relationship_type} onChange={(v) => setG({ ...g, relationship_type: v })} />
        <TextField label="Phone" value={g.phone_primary} onChange={(v) => setG({ ...g, phone_primary: v })} />
        <TextField label="Email" type="email" value={g.email} onChange={(v) => setG({ ...g, email: v })} />
      </div>
      <div className="mt-3">
        <Field label="Notes">{(id) => <Textarea id={id} value={c.notes} onChange={(e) => setC({ ...c, notes: e.target.value })} />}</Field>
      </div>
      <ErrorNote error={act.error} />
    </Modal>
  );
}

function BulkImport({ open, onClose, defaultInst, onDone }: { open: boolean; onClose: () => void; defaultInst: string; onDone: () => void }) {
  const [inst, setInst] = useState(defaultInst);
  useEffect(() => setInst(defaultInst), [defaultInst, open]);
  const years = useYears(open ? inst : "");
  const [yearId, setYearId] = useState("");
  const year = yearId || currentYear(years.data)?.id || "";
  const [file, setFile] = useState<File | null>(null);
  const [result, setResult] = useState<Row | null>(null);
  const act = useAction();
  const go = () =>
    act.run(async () => {
      const form = new FormData();
      form.append("institution_id", inst);
      form.append("academic_year_id", year);
      form.append("file", file!);
      setResult(await api.upload<Row>("/admissions/import", form));
      onDone();
    });
  return (
    <Modal
      open={open}
      onClose={() => { setResult(null); onClose(); }}
      wide
      title="Bulk import admissions (CSV or XLSX)"
      footer={
        <>
          <Button onClick={() => act.run(() => download("/admissions/import-template.csv", undefined, "admissions-import-template.csv"))}>Download template</Button>
          <Button variant="primary" disabled={act.busy || !file || !inst || !year} onClick={go}>{act.busy ? "Importing…" : "Import"}</Button>
        </>
      }
    >
      <Notice>Each row becomes an application that is validated and checked for existing children. Nothing is approved automatically and no Child ID is issued until a person approves it.</Notice>
      <div className="grid grid-cols-3 gap-3">
        <InstitutionSelect value={inst} onChange={setInst} label="School *" />
        <SelectField label="Academic year" value={year} onChange={setYearId} options={opt(years.data, (y) => y.label)} />
        <Field label="File *">{(id) => <Input id={id} type="file" accept=".csv,.xlsx" onChange={(e) => setFile(e.target.files?.[0] ?? null)} className="h-auto py-1" />}</Field>
      </div>
      <ErrorNote error={act.error} />
      {result && (
        <div className="mt-4">
          <p className="mb-2 text-sm">
            {result.rows} rows · <b>{result.validated}</b> validated · <b>{result.duplicate_review}</b> need duplicate review · <b>{result.with_errors}</b> with errors
          </p>
          <DataTable
            dense
            rows={result.results}
            rowKey={(r) => String(r.row)}
            columns={[
              { key: "row", header: "Row", align: "right" },
              { key: "application_number", header: "Application", render: (r) => r.application_number ?? "—" },
              { key: "status", header: "Status", render: (r) => <StatusPill value={r.status} /> },
              { key: "errors", header: "Issues", sortable: false, render: (r) => <span className="text-xs">{(r.errors ?? []).join("; ") || (r.duplicate_candidates ? `${r.duplicate_candidates} possible existing child(ren)` : "")}</span> },
            ]}
          />
        </div>
      )}
    </Modal>
  );
}
