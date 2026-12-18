import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api, download, type Row } from "../api/client";
import { DataTable, Pager, type Column } from "../components/DataTable";
import { Button, ChildId, DemoTag, ErrorNote, Field, FilterBar, Input, Modal, Notice, PageHeader, Select, StatusPill, Textarea } from "../components/ui";
import { useAuth } from "../lib/auth";
import { fmtDate, humanise } from "../lib/format";
import { useAction, useDebounced, useLoad } from "../lib/hooks";
import { opt, useClasses, useTeachers, useYearGroups, useYears } from "../lib/refdata";

export const VIEWS: { id: string; label: string; needs?: "year_group" | "class" | "teacher" | "academic_year" | "dates" | "status" }[] = [
  { id: "complete", label: "Complete register" },
  { id: "year_group", label: "By year group", needs: "year_group" },
  { id: "class", label: "By class", needs: "class" },
  { id: "teacher", label: "By teacher", needs: "teacher" },
  { id: "academic_year", label: "By academic year", needs: "academic_year" },
  { id: "admission_date", label: "By admission date", needs: "dates" },
  { id: "status", label: "By registration status", needs: "status" },
  { id: "historical", label: "Historical register" },
  { id: "recently_transferred", label: "Recently transferred" },
  { id: "recently_admitted", label: "Recently admitted" },
  { id: "leaving", label: "Leaving" },
  { id: "alumni", label: "Alumni register" },
];

const STATUSES = ["ACTIVE", "COMPLETED", "TRANSFERRED_OUT", "WITHDRAWN", "LEFT", "ALUMNI"];

function AttendanceCell({ a }: { a: Row | null | undefined }) {
  if (!a) return <span className="text-graphite-400">—</span>;
  const cell = (s: "AM" | "PM") => {
    const v = a[s];
    return (
      <span title={`${s}: ${v ? v.label ?? v.code ?? v : "not yet marked"}`} className="inline-flex items-center gap-0.5">
        <span className="text-[10px] text-graphite-500">{s}</span>
        <span className={`child-id text-xs ${v ? "text-graphite-900" : "text-graphite-400"}`}>{v ? v.code ?? v : "·"}</span>
      </span>
    );
  };
  return (
    <span className="inline-flex gap-2">
      {cell("AM")}
      {cell("PM")}
    </span>
  );
}

export function Register() {
  const { institutionId, can, me } = useAuth();
  const [params, setParams] = useSearchParams();
  const nav = useNavigate();
  const view = params.get("view") ?? "complete";
  const [inst, setInst] = useState(institutionId);
  const [q, setQ] = useState("");
  const [yearId, setYearId] = useState("");
  const [ygId, setYgId] = useState("");
  const [classId, setClassId] = useState("");
  const [teacherId, setTeacherId] = useState("");
  const [status, setStatus] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [page, setPage] = useState(1);
  const [sort, setSort] = useState<{ key: string; direction: "asc" | "desc" }>({ key: "surname", direction: "asc" });
  const [exportOpen, setExportOpen] = useState(false);
  const dq = useDebounced(q);

  useEffect(() => setInst(institutionId), [institutionId]);
  const years = useYears(inst);
  const ygs = useYearGroups(inst);
  const activeYear = yearId || years.data?.find((y) => y.status === "CURRENT")?.id || "";
  const classes = useClasses(activeYear);
  const teachers = useTeachers(inst);
  const meta = VIEWS.find((v) => v.id === view) ?? VIEWS[0];

  useEffect(() => setPage(1), [view, inst, dq, yearId, ygId, classId, teacherId, status, from, to, sort]);

  const query = useMemo(
    () => ({
      view,
      q: dq || undefined,
      institution_id: inst || undefined,
      academic_year_id: view === "academic_year" ? yearId || activeYear || undefined : undefined,
      year_group_id: ygId || undefined,
      class_id: classId || undefined,
      teacher_id: teacherId || undefined,
      status: status || undefined,
      admitted_from: from || undefined,
      admitted_to: to || undefined,
      sort: sort.key,
      direction: sort.direction,
    }),
    [view, dq, inst, yearId, activeYear, ygId, classId, teacherId, status, from, to, sort],
  );

  const blocked = (meta.needs === "teacher" && !teacherId) || (["year_group", "class", "teacher", "academic_year"].includes(meta.needs ?? "") && !inst);
  const reg = useLoad<Row>(blocked ? null : () => api.get("/register", { ...query, page, page_size: 50 }), [JSON.stringify(query), page, blocked]);
  const items = (reg.data?.items ?? []) as Row[];
  const alumni = view === "alumni";

  const columns: Column[] = alumni
    ? [
        { key: "child_id", header: "Child ID", render: (r) => <ChildId id={r.child_id} studentId={r.student_id} /> },
        { key: "surname", header: "Name", render: (r) => <span>{r.name} {r.is_demo && <DemoTag />}</span> },
        { key: "date_of_birth", header: "Date of birth", render: (r) => fmtDate(r.date_of_birth) },
        { key: "school", header: "Last school", render: (r) => r.school },
        { key: "cohort", header: "Cohort", sortable: false },
        { key: "final_year_group", header: "Final year group", sortable: false },
        { key: "leaving_date", header: "Leaving date", sortable: false, render: (r) => fmtDate(r.leaving_date) },
        { key: "leaving_reason", header: "Reason", sortable: false, render: (r) => humanise(r.leaving_reason) },
        { key: "destination", header: "Destination", sortable: false, render: (r) => r.destination ?? "—" },
      ]
    : [
        { key: "child_id", header: "Child ID", render: (r) => <ChildId id={r.child_id} studentId={r.student_id} /> },
        { key: "surname", header: "Name", className: "whitespace-nowrap", render: (r) => <span>{r.name} {r.is_demo && <DemoTag />}</span> },
        { key: "date_of_birth", header: "Date of birth", className: "whitespace-nowrap", render: (r) => fmtDate(r.date_of_birth) },
        { key: "year_group", header: "Year group", render: (r) => r.year_group ?? "—" },
        { key: "class", header: "Class", render: (r) => r.class_name ?? "—" },
        { key: "registration_date", header: "Registered", className: "whitespace-nowrap", render: (r) => fmtDate(r.registration_date) },
        { key: "status", header: "Enrolment status", render: (r) => <StatusPill value={r.enrolment_status} /> },
        { key: "attendance", header: "Today", sortable: false, render: (r) => (r.enrolment_status === "ACTIVE" ? <AttendanceCell a={r.attendance_today} /> : <span className="text-graphite-400">—</span>) },
        { key: "school", header: "Assigned school", render: (r) => <span title={r.admission_number ? `Admission no. ${r.admission_number}` : undefined}>{r.school}</span> },
        { key: "profile", header: "Profile", sortable: false, render: (r) => <Link to={`/students/${r.student_id}`} className="text-steel-700 hover:underline">Open</Link> },
      ];

  const showInstPicker = me && (me.global_scope || me.institutions.length > 1);

  return (
    <div>
      <PageHeader
        title="School Register"
        subtitle="The universal register of every child on roll, past and present. Each child appears under one permanent Child ID."
        actions={
          <>
            {can("admissions.manage") && (
              <Button onClick={() => nav("/admissions?import=1")}>Bulk import…</Button>
            )}
            {can("export.identifiable") && (
              <Button variant="primary" onClick={() => setExportOpen(true)} disabled={blocked}>
                Export…
              </Button>
            )}
          </>
        }
      />

      <nav aria-label="Register views" className="mb-3">
        <ul className="flex flex-wrap gap-1">
          {VIEWS.map((v) => (
            <li key={v.id}>
              <button
                type="button"
                onClick={() => setParams({ view: v.id })}
                aria-current={view === v.id ? "page" : undefined}
                className={`rounded border px-2.5 py-1 text-[13px] ${view === v.id ? "border-navy-900 bg-navy-900 font-semibold text-white" : "border-rule bg-white text-graphite-700 hover:border-steel-600"}`}
              >
                {v.label}
              </button>
            </li>
          ))}
        </ul>
      </nav>

      <div>
          <FilterBar>
            <Field label="Search">
              {(id) => <Input id={id} value={q} onChange={(e) => setQ(e.target.value)} placeholder="Child ID, name or admission no." className="w-64" />}
            </Field>
            {showInstPicker && (
              <Field label="Institution">
                {(id) => (
                  <Select id={id} value={inst} onChange={(e) => { setInst(e.target.value); setYearId(""); setYgId(""); setClassId(""); setTeacherId(""); }} placeholder="All in scope" options={opt(me!.institutions)} className="w-56" />
                )}
              </Field>
            )}
            {inst && (meta.needs === "academic_year" || meta.needs === "class") && (
              <Field label="Academic year">
                {(id) => <Select id={id} value={activeYear} onChange={(e) => { setYearId(e.target.value); setClassId(""); }} options={opt(years.data, (y) => `${y.label}${y.status === "CURRENT" ? " (current)" : ""}`)} />}
              </Field>
            )}
            {inst && (meta.needs === "year_group" || meta.needs === "class" || view === "complete") && (
              <Field label="Year group">
                {(id) => <Select id={id} value={ygId} onChange={(e) => { setYgId(e.target.value); setClassId(""); }} placeholder="All" options={opt(ygs.data)} />}
              </Field>
            )}
            {inst && (meta.needs === "class" || view === "complete") && (
              <Field label="Class">
                {(id) => (
                  <Select id={id} value={classId} onChange={(e) => setClassId(e.target.value)} placeholder="All" options={opt((classes.data ?? []).filter((c) => !ygId || c.year_group_id === ygId), (c) => `${c.year_group} · ${c.name}`)} />
                )}
              </Field>
            )}
            {inst && meta.needs === "teacher" && (
              <Field label="Teacher">
                {(id) => <Select id={id} value={teacherId} onChange={(e) => setTeacherId(e.target.value)} placeholder="Choose a teacher" options={opt(teachers.data)} />}
              </Field>
            )}
            {meta.needs === "status" && (
              <Field label="Status">
                {(id) => <Select id={id} value={status} onChange={(e) => setStatus(e.target.value)} placeholder="Any" options={STATUSES.map((s) => ({ value: s, label: humanise(s) }))} />}
              </Field>
            )}
            {(meta.needs === "dates" || view === "recently_admitted") && (
              <>
                <Field label="Admitted from">{(id) => <Input id={id} type="date" value={from} onChange={(e) => setFrom(e.target.value)} />}</Field>
                <Field label="Admitted to">{(id) => <Input id={id} type="date" value={to} onChange={(e) => setTo(e.target.value)} />}</Field>
              </>
            )}
          </FilterBar>

          {blocked && <Notice>{!inst ? "Choose an institution to use this view." : "Choose a teacher to see their pupils."}</Notice>}
          <ErrorNote error={reg.error} />
          {!blocked && (
            <>
              <DataTable
                caption={meta.label}
                columns={columns}
                rows={blocked ? [] : items}
                loading={reg.loading}
                rowKey={(r) => r.enrolment_id ?? r.alumni_id ?? r.student_id}
                sort={sort}
                onSort={(key, direction) => setSort({ key, direction })}
                empty="No children match these filters."
              />
              {reg.data && <Pager page={page} pageSize={50} total={reg.data.total} onPage={setPage} />}
            </>
          )}
      </div>

      <ExportDialog open={exportOpen} onClose={() => setExportOpen(false)} query={query} viewLabel={meta.label} />
    </div>
  );
}

function ExportDialog({ open, onClose, query, viewLabel }: { open: boolean; onClose: () => void; query: Row; viewLabel: string }) {
  const [purpose, setPurpose] = useState("");
  const [fmt, setFmt] = useState("csv");
  const act = useAction();
  const go = () =>
    act.run(async () => {
      await download("/register/export", { ...query, purpose, fmt }, `register.${fmt}`);
      onClose();
    });
  return (
    <Modal
      open={open}
      onClose={onClose}
      title={`Export: ${viewLabel}`}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" onClick={go} disabled={act.busy || purpose.trim().length < 5}>
            {act.busy ? "Preparing…" : "Export"}
          </Button>
        </>
      }
    >
      <Notice tone="warning">This export contains identifiable pupil data. State the purpose; the export, its filters and your purpose are recorded in the audit log.</Notice>
      <div className="space-y-3">
        <Field label="Purpose of export *" hint="At least 5 characters, e.g. 'Termly census return to the local authority'.">
          {(id) => <Textarea id={id} value={purpose} onChange={(e) => setPurpose(e.target.value)} />}
        </Field>
        <Field label="Format">
          {(id) => <Select id={id} value={fmt} onChange={(e) => setFmt(e.target.value)} options={[{ value: "csv", label: "CSV" }, { value: "xlsx", label: "Excel (XLSX)" }, { value: "pdf", label: "PDF" }]} />}
        </Field>
      </div>
      <ErrorNote error={act.error} />
    </Modal>
  );
}
