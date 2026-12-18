import { useState } from "react";
import { api, type Row } from "../api/client";
import { DataTable } from "../components/DataTable";
import { InstitutionSelect, useWorkingInstitution } from "../components/InstitutionSelect";
import { Button, Card, Checkbox, ChildId, ErrorNote, FilterBar, Loading, Modal, Notice, PageHeader, Select, SelectField, StatusPill, TextField } from "../components/ui";
import { useAuth } from "../lib/auth";
import { fmtDate, fmtDateTime, humanise } from "../lib/format";
import { useAction, useLoad } from "../lib/hooks";
import { opt, useClasses, useYears } from "../lib/refdata";

export function AcademicYears() {
  const { can } = useAuth();
  const [inst, setInst] = useWorkingInstitution();
  const years = useYears(inst);
  const runs = useLoad<Row[]>(inst ? () => api.get<Row[]>("/progression-runs", { institution_id: inst }) : null, [inst]);
  const [selected, setSelected] = useState<string | null>(null);
  const [newYear, setNewYear] = useState(false);
  const [newRun, setNewRun] = useState(false);
  const [runId, setRunId] = useState<string | null>(null);
  const act = useAction();
  const year = years.data?.find((y) => y.id === selected) ?? years.data?.find((y) => y.status === "CURRENT");
  const manage = can("academic_year.manage");

  return (
    <div>
      <PageHeader
        title="Academic Years"
        subtitle="Terms, holidays and the year-end progression of pupils. Progression is reviewed and approved by staff before it is applied; history is never overwritten."
        actions={
          <>
            {manage && <Button onClick={() => setNewYear(true)}>New academic year…</Button>}
            {can("progression.approve") && <Button variant="primary" onClick={() => setNewRun(true)}>Start progression run…</Button>}
          </>
        }
      />
      <FilterBar>
        <InstitutionSelect value={inst} onChange={setInst} />
      </FilterBar>
      <ErrorNote error={years.error || act.error} />
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-5">
        <div className="xl:col-span-2">
          <Card title="Academic years" padded={false}>
            <DataTable
              rows={years.data}
              loading={years.loading}
              rowKey={(r) => r.id}
              onRowClick={(r) => setSelected(r.id)}
              columns={[
                { key: "label", header: "Year", render: (r) => <span className={r.id === year?.id ? "font-semibold text-steel-800" : ""}>{r.label}</span> },
                { key: "start_date", header: "Starts", render: (r) => fmtDate(r.start_date) },
                { key: "end_date", header: "Ends", render: (r) => fmtDate(r.end_date) },
                { key: "pupils", header: "Pupils", align: "right" },
                { key: "status", header: "Status", render: (r) => <StatusPill value={r.status} /> },
              ]}
            />
          </Card>
        </div>
        <div className="xl:col-span-3">
          {year ? (
            <Card
              title={`${year.label} · terms and holidays`}
              actions={manage && year.status !== "CURRENT" && <Button disabled={act.busy} onClick={() => act.run(async () => { await api.post(`/academic-years/${year.id}/set-current`); years.reload(); })}>Make current</Button>}
            >
              <TermsEditor year={year} manage={manage} onChanged={years.reload} />
            </Card>
          ) : (
            <Loading />
          )}
        </div>
      </div>

      <div className="mt-4">
        <Card title="Progression runs" padded={false}>
          <DataTable
            rows={runs.data}
            loading={runs.loading}
            rowKey={(r) => r.id}
            onRowClick={(r) => setRunId(r.id)}
            empty="No progression runs yet."
            columns={[
              { key: "from_year", header: "From" },
              { key: "to_year", header: "To" },
              { key: "status", header: "Status", render: (r) => <StatusPill value={r.status} /> },
              { key: "created_at", header: "Created", render: (r) => fmtDateTime(r.created_at) },
              { key: "applied_at", header: "Applied", render: (r) => fmtDateTime(r.applied_at) },
            ]}
          />
        </Card>
      </div>

      <NewYearDialog open={newYear} onClose={() => setNewYear(false)} inst={inst} years={years.data ?? []} onDone={years.reload} />
      <NewRunDialog open={newRun} onClose={() => setNewRun(false)} years={years.data ?? []} onDone={(id) => { runs.reload(); setRunId(id); }} />
      {runId && <RunDialog id={runId} onClose={() => setRunId(null)} onChanged={() => { runs.reload(); years.reload(); }} />}
    </div>
  );
}

function TermsEditor({ year, manage, onChanged }: { year: Row; manage: boolean; onChanged: () => void }) {
  const [t, setT] = useState({ name: "", term_type: "HALF_TERM", start_date: "", end_date: "" });
  const act = useAction();
  return (
    <div>
      <DataTable
        dense
        rows={year.terms}
        rowKey={(r) => r.id}
        empty="No terms defined."
        columns={[
          { key: "name", header: "Name" },
          { key: "term_type", header: "Type", render: (r) => humanise(r.term_type) },
          { key: "start_date", header: "From", render: (r) => fmtDate(r.start_date) },
          { key: "end_date", header: "To", render: (r) => fmtDate(r.end_date) },
          {
            key: "x",
            header: "",
            sortable: false,
            render: (r) =>
              manage ? (
                <Button variant="ghost" disabled={act.busy} onClick={() => act.run(async () => { await api.del(`/terms/${r.id}`); onChanged(); })}>
                  Remove
                </Button>
              ) : null,
          },
        ]}
      />
      {manage && (
        <div className="mt-3 grid grid-cols-5 items-end gap-2">
          <TextField label="Name" value={t.name} onChange={(v) => setT({ ...t, name: v })} placeholder="e.g. February half term" />
          <SelectField label="Type" value={t.term_type} onChange={(v) => setT({ ...t, term_type: v })} options={["TERM", "HALF_TERM", "HOLIDAY", "INSET"].map((x) => ({ value: x, label: humanise(x) }))} />
          <TextField label="From" type="date" value={t.start_date} onChange={(v) => setT({ ...t, start_date: v })} />
          <TextField label="To" type="date" value={t.end_date} onChange={(v) => setT({ ...t, end_date: v })} />
          <Button
            disabled={act.busy || !t.name || !t.start_date || !t.end_date}
            onClick={() =>
              act.run(async () => {
                await api.post(`/academic-years/${year.id}/terms`, t);
                setT({ name: "", term_type: "HALF_TERM", start_date: "", end_date: "" });
                onChanged();
              })
            }
          >
            Add
          </Button>
        </div>
      )}
      <ErrorNote error={act.error} />
    </div>
  );
}

function NewYearDialog({ open, onClose, inst, years, onDone }: { open: boolean; onClose: () => void; inst: string; years: Row[]; onDone: () => void }) {
  const latest = years[0];
  const nextStart = latest ? Number(latest.label.slice(0, 4)) + 1 : new Date().getFullYear();
  const [f, setF] = useState({ label: "", start_date: "", end_date: "", copy_classes_from: "" });
  const [current, setCurrent] = useState(false);
  const act = useAction();
  const label = f.label || `${nextStart}/${String(nextStart + 1).slice(2)}`;
  const save = () =>
    act.run(async () => {
      await api.post("/academic-years", {
        institution_id: inst,
        label,
        start_date: f.start_date || `${nextStart}-09-01`,
        end_date: f.end_date || `${nextStart + 1}-07-31`,
        copy_classes_from: f.copy_classes_from || latest?.id || null,
        make_current: current,
      });
      onDone();
      onClose();
    });
  return (
    <Modal open={open} onClose={onClose} title="New academic year" footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={act.busy} onClick={save}>Create</Button></>}>
      <div className="grid grid-cols-2 gap-3">
        <TextField label="Label" value={label} onChange={(v) => setF({ ...f, label: v })} hint="Format YYYY/YY" />
        <SelectField label="Copy class structure from" value={f.copy_classes_from || latest?.id || ""} onChange={(v) => setF({ ...f, copy_classes_from: v })} placeholder="Do not copy" options={opt(years, (y) => y.label)} />
        <TextField label="Start date" type="date" value={f.start_date || `${nextStart}-09-01`} onChange={(v) => setF({ ...f, start_date: v })} />
        <TextField label="End date" type="date" value={f.end_date || `${nextStart + 1}-07-31`} onChange={(v) => setF({ ...f, end_date: v })} />
      </div>
      <div className="mt-3">
        <Checkbox label="Make this the current year now" checked={current} onChange={setCurrent} />
      </div>
      <p className="mt-2 text-xs text-graphite-500">Standard terms and holidays are generated and can be edited afterwards.</p>
      <ErrorNote error={act.error} />
    </Modal>
  );
}

function NewRunDialog({ open, onClose, years, onDone }: { open: boolean; onClose: () => void; years: Row[]; onDone: (id: string) => void }) {
  const cur = years.find((y) => y.status === "CURRENT");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const act = useAction();
  const fromId = from || cur?.id || "";
  const save = () =>
    act.run(async () => {
      const r = await api.post<Row>("/progression-runs", { from_academic_year_id: fromId, to_academic_year_id: to });
      onClose();
      onDone(r.id);
    });
  return (
    <Modal open={open} onClose={onClose} title="Start a progression run" footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={act.busy || !fromId || !to} onClick={save}>Prepare decisions</Button></>}>
      <p className="mb-3 text-sm text-graphite-700">Each pupil gets a proposed outcome (promote; pupils in the final year group leave). Staff review every decision, an approver signs off, and only then is the run applied.</p>
      <div className="grid grid-cols-2 gap-3">
        <SelectField label="From year" value={fromId} onChange={setFrom} options={opt(years, (y) => y.label)} />
        <SelectField label="To year" value={to} onChange={setTo} placeholder="Choose…" options={opt(years.filter((y) => y.id !== fromId), (y) => y.label)} />
      </div>
      {years.length < 2 && <Notice tone="warning">Create the next academic year first.</Notice>}
      <ErrorNote error={act.error} />
    </Modal>
  );
}

function RunDialog({ id, onClose, onChanged }: { id: string; onClose: () => void; onChanged: () => void }) {
  const r = useLoad<Row>(() => api.get(`/progression-runs/${id}`), [id]);
  const classes = useClasses(r.data?.to_academic_year_id ?? "");
  const act = useAction();
  const [filter, setFilter] = useState("");
  const run = (fn: () => Promise<unknown>) => act.run(async () => { await fn(); r.reload(); onChanged(); });
  const x = r.data;
  const editable = x?.status === "DRAFT";
  const rows = ((x?.decisions ?? []) as Row[]).filter((d) => !filter || d.outcome === filter);
  return (
    <Modal open onClose={onClose} wide title="Progression run">
      {!x ? (
        <Loading />
      ) : (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-3">
            <StatusPill value={x.status} />
            {Object.entries(x.counts as Record<string, number>).map(([k, v]) => (
              <button key={k} type="button" onClick={() => setFilter(filter === k ? "" : k)} className={`rounded border px-2 py-0.5 text-xs ${filter === k ? "border-steel-700 bg-steel-50" : "border-rule"}`}>
                {humanise(k)} <b className="num">{v}</b>
              </button>
            ))}
            <div className="ml-auto flex gap-2">
              {x.status === "DRAFT" && <Button variant="primary" disabled={act.busy} onClick={() => run(() => api.post(`/progression-runs/${id}/approve`))}>Approve decisions</Button>}
              {x.status === "APPROVED" && <Button variant="primary" disabled={act.busy} onClick={() => run(() => api.post(`/progression-runs/${id}/apply`, { make_target_current: true }))}>Apply run</Button>}
              {["DRAFT", "APPROVED"].includes(x.status) && <Button variant="danger" disabled={act.busy} onClick={() => run(() => api.post(`/progression-runs/${id}/cancel`))}>Cancel run</Button>}
            </div>
          </div>
          <ErrorNote error={act.error} />
          <DataTable
            dense
            maxHeight="55vh"
            rows={rows}
            rowKey={(d) => d.decision_id}
            columns={[
              { key: "child_id", header: "Child ID", render: (d) => <ChildId id={d.child_id} studentId={d.student_id} /> },
              { key: "name", header: "Name" },
              { key: "from_year_group", header: "Now", render: (d) => `${d.from_year_group}${d.from_class ? ` · ${d.from_class}` : ""}` },
              {
                key: "outcome",
                header: "Outcome",
                render: (d) =>
                  editable ? (
                    <Select
                      aria-label={`Outcome for ${d.name}`}
                      value={d.outcome}
                      onChange={(e) => run(() => api.patch(`/progression-decisions/${d.decision_id}`, { outcome: e.target.value }))}
                      options={["PROMOTE", "REPEAT", "ACCELERATE", "LEAVE", "HOLD"].map((o) => ({ value: o, label: humanise(o) }))}
                      className="h-7 w-32"
                    />
                  ) : (
                    <StatusPill value={d.outcome} />
                  ),
              },
              { key: "target_year_group", header: "Next year group", render: (d) => d.target_year_group ?? "—" },
              {
                key: "target_class",
                header: "Next class",
                render: (d) =>
                  editable && d.outcome !== "LEAVE" ? (
                    <Select
                      aria-label={`Next class for ${d.name}`}
                      value={d.target_class_id ?? ""}
                      placeholder="—"
                      onChange={(e) => run(() => api.patch(`/progression-decisions/${d.decision_id}`, { outcome: d.outcome, target_class_id: e.target.value || null }))}
                      options={opt((classes.data ?? []).filter((c) => c.year_group === d.target_year_group))}
                      className="h-7 w-28"
                    />
                  ) : (
                    d.target_class ?? "—"
                  ),
              },
              { key: "reviewed", header: "Reviewed", render: (d) => (d.reviewed ? "✓" : "") },
            ]}
          />
        </div>
      )}
    </Modal>
  );
}
