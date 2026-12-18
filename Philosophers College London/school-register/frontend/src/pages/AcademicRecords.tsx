import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, type Row } from "../api/client";
import { ChartFrame, ColumnChart, SimpleTable } from "../charts/charts";
import { DataTable } from "../components/DataTable";
import { InstitutionSelect, useWorkingInstitution } from "../components/InstitutionSelect";
import { Button, Card, ChildId, ErrorNote, Field, FilterBar, Modal, Notice, PageHeader, Select, SelectField, StatusPill, Tabs, TextField, Textarea } from "../components/ui";
import { useAuth } from "../lib/auth";
import { useAction, useLoad } from "../lib/hooks";
import { currentYear, opt, useClasses, useYears } from "../lib/refdata";

type Tab = "class" | "exams" | "subjects";

const SAMPLE = JSON.stringify(
  {
    results: [
      {
        child_id: "PCL-00000017",
        institution_code: "PCA",
        qualification: "Entry Level Certificate",
        awarding_body: "PCL Examinations",
        series: "Winter 2026",
        subject_title: "Mathematics",
        grade: "Pass",
        awarded_on: "2026-12-15",
        external_reference: "PCLX-DEMO-0001",
      },
    ],
  },
  null,
  2,
);

export function AcademicRecords() {
  const [params, setParams] = useSearchParams();
  const tab = (params.get("tab") as Tab) || "class";
  const [inst, setInst] = useWorkingInstitution();
  return (
    <div>
      <PageHeader title="Academic Records" subtitle="Assessments, examinations, reports, achievements and transcripts, linked to each child's permanent Child ID." />
      <FilterBar>
        <InstitutionSelect value={inst} onChange={setInst} />
      </FilterBar>
      <Tabs
        value={tab}
        onChange={(t) => setParams({ tab: t })}
        tabs={[
          { id: "class", label: "Class records" },
          { id: "exams", label: "Examination results" },
          { id: "subjects", label: "Subjects" },
        ]}
      />
      {tab === "class" && inst && <ClassRecords inst={inst} />}
      {tab === "exams" && <Exams inst={inst} />}
      {tab === "subjects" && inst && <Subjects inst={inst} />}
    </div>
  );
}

function ClassRecords({ inst }: { inst: string }) {
  const years = useYears(inst);
  const year = currentYear(years.data);
  const classes = useClasses(year?.id ?? "");
  const [classId, setClassId] = useState("");
  const cid = classId || classes.data?.[0]?.id || "";
  const members = useLoad<Row[]>(cid ? () => api.get<Row[]>(`/classes/${cid}/members`) : null, [cid]);
  return (
    <div>
      <FilterBar>
        <Field label="Class">{(id) => <Select id={id} value={cid} onChange={(e) => setClassId(e.target.value)} options={opt(classes.data, (c) => `${c.year_group} · ${c.name}`)} />}</Field>
      </FilterBar>
      <p className="mb-2 text-sm text-graphite-500">Open a pupil to add assessments, achievements or draft reports from their Academic records and Reports tabs.</p>
      <ErrorNote error={members.error} />
      <DataTable
        rows={(members.data ?? []).filter((m) => m.status === "ACTIVE")}
        loading={members.loading}
        rowKey={(r) => r.student_id}
        columns={[
          { key: "child_id", header: "Child ID", render: (r) => <ChildId id={r.child_id} studentId={r.student_id} /> },
          { key: "name", header: "Pupil" },
          { key: "open", header: "", sortable: false, render: (r) => (
            <span className="flex gap-3 text-sm">
              <Link className="text-steel-700 hover:underline" to={`/students/${r.student_id}?tab=academic`}>Academic records</Link>
              <Link className="text-steel-700 hover:underline" to={`/students/${r.student_id}?tab=reports`}>Reports</Link>
            </span>
          ) },
        ]}
      />
    </div>
  );
}

function Exams({ inst }: { inst: string }) {
  const { can } = useAuth();
  const s = useLoad<Row>(() => api.get("/reports/summary", { institution_id: inst || undefined }), [inst]);
  const [importOpen, setImportOpen] = useState(false);
  const exams = (s.data?.examinations ?? []) as Row[];
  const series = Array.from(new Set(exams.map((e) => `${e.series} · ${e.qualification}`)));
  const [sel, setSel] = useState("");
  const chosen = sel || series[0] || "";
  const rows = exams.filter((e) => `${e.series} · ${e.qualification}` === chosen);
  return (
    <div className="space-y-4">
      <div className="flex justify-between">
        <FilterBar>
          <Field label="Series">{(id) => <Select id={id} value={chosen} onChange={(e) => setSel(e.target.value)} options={series.map((x) => ({ value: x, label: x }))} />}</Field>
        </FilterBar>
        {can("academic.record") && <Button onClick={() => setImportOpen(true)}>Import from PCL Examination system…</Button>}
      </div>
      <ErrorNote error={s.error} />
      {s.data?.population?.anonymised && <Notice>Small numbers are suppressed to protect individuals.</Notice>}
      <ChartFrame title={`Grade distribution · ${chosen}`} subtitle="Entries per grade (aggregate; no individual pupils shown)" table={<SimpleTable head={["Grade", "Entries"]} rows={rows.map((r) => [r.grade, r.entries])} />}>
        <ColumnChart data={rows.map((r) => ({ label: String(r.grade), value: r.entries }))} unit="entries" />
      </ChartFrame>
      <ExamImport open={importOpen} onClose={() => setImportOpen(false)} onDone={s.reload} />
    </div>
  );
}

function ExamImport({ open, onClose, onDone }: { open: boolean; onClose: () => void; onDone: () => void }) {
  const [text, setText] = useState(SAMPLE);
  const [result, setResult] = useState<Row[] | null>(null);
  const act = useAction();
  const go = () =>
    act.run(async () => {
      let body: Row;
      try {
        body = JSON.parse(text);
      } catch {
        throw new Error("The payload is not valid JSON.");
      }
      const r = await api.post<Row>("/integrations/pcl-exam-system/results", body);
      setResult(r.results);
      onDone();
    });
  return (
    <Modal open={open} onClose={() => { setResult(null); onClose(); }} wide title="PCL Examination system — results import" footer={<Button variant="primary" disabled={act.busy} onClick={go}>Import results</Button>}>
      <Notice>
        This is the integration point used by the PCL Examination Setter &amp; Management System. Results are matched by permanent Child ID and school code, and are idempotent on the external reference. Retired (merged) Child IDs resolve to the surviving record.
      </Notice>
      <Field label="Results payload (JSON)">{(id) => <Textarea id={id} rows={14} value={text} onChange={(e) => setText(e.target.value)} className="font-mono text-xs" />}</Field>
      <ErrorNote error={act.error} />
      {result && (
        <DataTable
          dense
          rows={result}
          rowKey={(r) => r.external_reference}
          columns={[
            { key: "external_reference", header: "Reference" },
            { key: "status", header: "Status", render: (r) => <StatusPill value={r.status === "STORED" ? "COMPLETED" : "REJECTED"} label={r.status} /> },
            { key: "detail", header: "Detail", render: (r) => (typeof r.detail === "string" ? r.detail : r.detail ? JSON.stringify(r.detail) : "") },
          ]}
        />
      )}
    </Modal>
  );
}

function Subjects({ inst }: { inst: string }) {
  const { can } = useAuth();
  const s = useLoad<Row[]>(() => api.get<Row[]>("/subjects", { institution_id: inst }), [inst]);
  const [f, setF] = useState({ code: "", name: "", area: "GENERAL" });
  const act = useAction();
  return (
    <Card title="Subjects" padded={false}>
      <DataTable
        rows={s.data}
        loading={s.loading}
        rowKey={(r) => r.id}
        columns={[
          { key: "code", header: "Code" },
          { key: "name", header: "Subject" },
          { key: "area", header: "Area" },
        ]}
      />
      {can("academic.record") && (
        <div className="grid grid-cols-4 items-end gap-2 p-4">
          <TextField label="Code" value={f.code} onChange={(v) => setF({ ...f, code: v })} />
          <TextField label="Name" value={f.name} onChange={(v) => setF({ ...f, name: v })} />
          <SelectField label="Area" value={f.area} onChange={(v) => setF({ ...f, area: v })} options={["CORE", "FOUNDATION", "GENERAL", "OPTION", "ENRICHMENT"].map((x) => ({ value: x, label: x }))} />
          <Button disabled={act.busy || !f.code || !f.name} onClick={() => act.run(async () => { await api.post("/subjects", { institution_id: inst, ...f }); setF({ code: "", name: "", area: "GENERAL" }); s.reload(); })}>Add subject</Button>
        </div>
      )}
      <div className="px-4 pb-3"><ErrorNote error={act.error} /></div>
    </Card>
  );
}
