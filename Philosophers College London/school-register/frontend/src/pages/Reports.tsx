import { useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, download, type Row } from "../api/client";
import { ChartFrame, ColumnChart, HBarChart, LineChart, SimpleTable, StatTile } from "../charts/charts";
import { DataTable } from "../components/DataTable";
import { InstitutionSelect } from "../components/InstitutionSelect";
import { Button, Card, Checkbox, ChildId, ErrorNote, Field, FilterBar, Grid, Loading, Notice, PageHeader, Select, Tabs, visibleTab } from "../components/ui";
import { useAuth } from "../lib/auth";
import { fmtNum, fmtPct, humanise } from "../lib/format";
import { useAction, useLoad } from "../lib/hooks";
import { opt, useYears } from "../lib/refdata";

/** Sum a numeric field per key, sorted by key (suppressed "<3" cells count as 0). */
function totalsBy(rows: Row[], key: string, value: (r: Row) => unknown): [number, number][] {
  const m = new Map<number, number>();
  for (const r of rows) {
    const v = value(r);
    m.set(r[key], (m.get(r[key]) ?? 0) + (typeof v === "number" ? v : 0));
  }
  return Array.from(m.entries()).sort((a, b) => a[0] - b[0]);
}

type Tab = "population" | "structure" | "movement" | "outcomes" | "quality";

const EXPORTS: { id: string; label: string }[] = [
  { id: "population", label: "Population by year" },
  { id: "year_groups", label: "Pupils by year group & class" },
  { id: "attendance_by_class", label: "Attendance by class" },
  { id: "examinations", label: "Examination outcomes" },
  { id: "transfers", label: "Transfers" },
  { id: "alumni", label: "Alumni numbers" },
];

export function Reports() {
  const { institutionId, can } = useAuth();
  const [params, setParams] = useSearchParams();
  const tabs: { id: Tab; label: string; hidden?: boolean }[] = [
    { id: "population", label: "Population" },
    { id: "structure", label: "Year groups & classes" },
    { id: "movement", label: "Admissions, transfers & progression" },
    { id: "outcomes", label: "Attendance, exams & alumni" },
    { id: "quality", label: "Data quality", hidden: !can("register.read") },
  ];
  const tab = visibleTab(params.get("tab"), tabs);
  const [inst, setInst] = useState(institutionId);
  const years = useYears(inst);
  const [yearId, setYearId] = useState("");
  const [anon, setAnon] = useState(false);
  const s = useLoad<Row>(() => api.get("/reports/summary", { institution_id: inst || undefined, academic_year_id: yearId || undefined, anonymise: anon }), [inst, yearId, anon]);

  return (
    <div>
      <PageHeader title="Reports & Analytics" subtitle="Aggregate statistics only. No identifiable pupil data appears in general statistics; small numbers can be suppressed." />
      <FilterBar>
        <InstitutionSelect value={inst} onChange={(v) => { setInst(v); setYearId(""); }} allowAll />
        {inst && <Field label="Academic year">{(id) => <Select id={id} value={yearId} onChange={(e) => setYearId(e.target.value)} placeholder="Current" options={opt(years.data, (y) => y.label)} />}</Field>}
        <div className="pb-1.5"><Checkbox label="Suppress small numbers (< 3)" checked={anon} onChange={setAnon} /></div>
      </FilterBar>
      <Tabs
        value={tab}
        onChange={(t) => setParams({ tab: t })}
        tabs={tabs}
      />
      <ErrorNote error={s.error} />
      {tab === "quality" ? (
        <Quality inst={inst} />
      ) : !s.data ? (
        <Loading />
      ) : (
        <>
          {tab === "population" && <Population s={s.data} />}
          {tab === "structure" && <Structure s={s.data} />}
          {tab === "movement" && <Movement s={s.data} />}
          {tab === "outcomes" && <Outcomes s={s.data} />}
        </>
      )}
      {can("export.aggregate") && <ExportPanel inst={inst} yearId={yearId} />}
    </div>
  );
}

function Population({ s }: { s: Row }) {
  const rows = s.population.rows as Row[];
  const last = rows[rows.length - 1];
  const prev = rows[rows.length - 2];
  const change = last && prev ? last.pupils_on_roll - prev.pupils_on_roll : null;
  return (
    <div className="space-y-4">
      <Grid cols={4}>
        <StatTile label="Pupils on roll" value={fmtNum(last?.pupils_on_roll)} sub={last ? `${last.academic_year}${change !== null ? ` · ${change >= 0 ? "+" : ""}${change} on ${prev.academic_year}` : ""}` : ""} />
        <StatTile label="Admissions" value={fmtNum(last?.admissions)} sub={last?.academic_year} />
        <StatTile label="Departures" value={fmtNum(last?.departures)} sub={last?.academic_year} />
        <StatTile label="Attendance" value={fmtPct(last?.attendance_pct)} sub={last?.academic_year} />
      </Grid>
      <ChartFrame
        title="Pupils on roll by academic year"
        subtitle="All pupils with a placement during the year"
        table={<SimpleTable head={["Year", "On roll", "Admissions", "Transfers in", "Departures", "Transfers out", "Attendance %"]} rows={rows.map((r) => [r.academic_year, r.pupils_on_roll, r.admissions, r.transfers_in, r.departures, r.transfers_out, r.attendance_pct])} />}
      >
        <ColumnChart data={rows.map((r) => ({ label: r.academic_year, value: r.pupils_on_roll }))} unit="pupils" />
      </ChartFrame>
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        <ChartFrame title="Admissions by year" subtitle="New admissions (excludes transfers)" table={<SimpleTable head={["Year", "Admissions"]} rows={rows.map((r) => [r.academic_year, r.admissions])} />}>
          <ColumnChart data={rows.map((r) => ({ label: r.academic_year, value: r.admissions }))} height={180} />
        </ChartFrame>
        <ChartFrame title="Departures by year" subtitle="Leavers, including completion of final year" table={<SimpleTable head={["Year", "Departures"]} rows={rows.map((r) => [r.academic_year, r.departures])} />}>
          <ColumnChart data={rows.map((r) => ({ label: r.academic_year, value: r.departures }))} height={180} />
        </ChartFrame>
      </div>
      {s.population.anonymised && <Notice>Values below {s.population.small_cell_threshold} are suppressed.</Notice>}
    </div>
  );
}

function Structure({ s }: { s: Row }) {
  const rows = s.year_groups as Row[];
  const byYg = useMemo(() => {
    const m = new Map<string, number>();
    rows.forEach((r) => m.set(r.year_group, (m.get(r.year_group) ?? 0) + (typeof r.pupils === "number" ? r.pupils : 0)));
    return Array.from(m.entries()).map(([label, value]) => ({ label, value }));
  }, [rows]);
  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
      <ChartFrame title="Pupils by year group" subtitle="Current placements" table={<SimpleTable head={["Year group", "Pupils"]} rows={byYg.map((r) => [r.label, r.value])} />}>
        <HBarChart data={byYg} unit="pupils" />
      </ChartFrame>
      <Card title="Pupils by class" padded={false}>
        <DataTable
          dense
          maxHeight="480px"
          rows={rows}
          rowKey={(r, i) => `${r.school}-${r.class_name}-${i}`}
          columns={[
            { key: "school", header: "School" },
            { key: "year_group", header: "Year group" },
            { key: "class_name", header: "Class" },
            { key: "pupils", header: "Pupils", align: "right" },
          ]}
        />
      </Card>
    </div>
  );
}

function Movement({ s }: { s: Row }) {
  const prog = s.progression as Row[];
  const routes = Array.from(new Set(prog.flatMap((r) => Object.keys(r).filter((k) => k !== "academic_year"))));
  const tr = s.transfers as Row[];
  const byYear = totalsBy(tr, "year", (r) => (r.status === "COMPLETED" ? r.count : 0));
  return (
    <div className="space-y-4">
      <ChartFrame title="Completed transfers by year" subtitle="All transfer types" table={<SimpleTable head={["Year", "Type", "Status", "Count"]} rows={tr.map((r) => [r.year, humanise(r.transfer_type), humanise(r.status), r.count])} />}>
        <ColumnChart data={byYear.map(([y, n]) => ({ label: String(y), value: n }))} height={180} unit="transfers" />
      </ChartFrame>
      <Card title="Entry routes by academic year (progression)" padded={false}>
        <SimpleTable head={["Academic year", ...routes.map(humanise)]} rows={prog.map((r) => [r.academic_year, ...routes.map((k) => r[k] ?? 0)])} />
      </Card>
    </div>
  );
}

function Outcomes({ s }: { s: Row }) {
  const att = s.attendance as Row | null;
  const ex = s.examinations as Row[];
  const series = Array.from(new Set(ex.map((e) => `${e.series} · ${e.qualification}`)));
  const [sel, setSel] = useState("");
  const chosen = sel || series[0] || "";
  const al = s.alumni as Row[];
  const alByYear = totalsBy(al, "leaving_year", (r) => r.alumni);
  return (
    <div className="space-y-4">
      {att && (
        <ChartFrame title="Weekly attendance" subtitle="% of possible sessions attended" table={<SimpleTable head={["Week", "Attendance %"]} rows={(att.weekly_trend as Row[]).map((w) => [w.week, w.attendance_pct])} />}>
          <LineChart data={(att.weekly_trend as Row[]).map((w) => ({ label: w.week.slice(5), value: w.attendance_pct }))} format={(v) => `${v.toFixed(0)}%`} reference={{ value: 90, label: "Review threshold" }} yMax={100} />
        </ChartFrame>
      )}
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        <ChartFrame
          title="Examination outcomes"
          subtitle={chosen}
          actions={series.length > 1 && <Select aria-label="Exam series" value={chosen} onChange={(e) => setSel(e.target.value)} options={series.map((x) => ({ value: x, label: x }))} className="w-56" />}
          table={<SimpleTable head={["Series", "Qualification", "Grade", "Entries"]} rows={ex.map((r) => [r.series, r.qualification, r.grade, r.entries])} />}
        >
          <ColumnChart data={ex.filter((e) => `${e.series} · ${e.qualification}` === chosen).map((r) => ({ label: String(r.grade), value: typeof r.entries === "number" ? r.entries : null }))} height={200} unit="entries" />
        </ChartFrame>
        <ChartFrame title="Alumni by leaving year" subtitle="Former pupils on the alumni register" table={<SimpleTable head={["School", "Leaving year", "Alumni"]} rows={al.map((r) => [r.school, r.leaving_year, r.alumni])} />}>
          <ColumnChart data={alByYear.map(([y, n]) => ({ label: String(y), value: n }))} height={200} unit="alumni" />
        </ChartFrame>
      </div>
    </div>
  );
}

function Quality({ inst }: { inst: string }) {
  const r = useLoad<Row[]>(() => api.get<Row[]>("/reports/incomplete-records", { institution_id: inst || undefined }), [inst]);
  return (
    <div>
      <p className="mb-2 text-sm text-graphite-500">Active pupils with missing administrative fields. Visible only to staff who can read the register.</p>
      <ErrorNote error={r.error} />
      <DataTable
        rows={r.data}
        loading={r.loading}
        rowKey={(x) => x.student_id}
        columns={[
          { key: "child_id", header: "Child ID", render: (x) => <ChildId id={x.child_id} studentId={x.student_id} /> },
          { key: "name", header: "Name" },
          { key: "missing", header: "Missing", sortable: false, render: (x) => (x.missing as string[]).join("; ") },
        ]}
      />
    </div>
  );
}

function ExportPanel({ inst, yearId }: { inst: string; yearId: string }) {
  const [report, setReport] = useState("population");
  const [fmt, setFmt] = useState("csv");
  const act = useAction();
  return (
    <div className="mt-6">
      <Card title="Export statistics">
        <div className="flex flex-wrap items-end gap-3">
          <Field label="Report">{(id) => <Select id={id} value={report} onChange={(e) => setReport(e.target.value)} options={EXPORTS.map((e) => ({ value: e.id, label: e.label }))} />}</Field>
          <Field label="Format">{(id) => <Select id={id} value={fmt} onChange={(e) => setFmt(e.target.value)} options={[{ value: "csv", label: "CSV" }, { value: "xlsx", label: "Excel" }, { value: "pdf", label: "PDF" }]} />}</Field>
          <Button variant="primary" disabled={act.busy} onClick={() => act.run(() => download("/reports/export", { report, fmt, institution_id: inst || undefined, academic_year_id: yearId || undefined }, `${report}.${fmt}`))}>
            {act.busy ? "Preparing…" : "Download"}
          </Button>
          <span className="text-xs text-graphite-500">Aggregate only, with small-cell suppression. Exports are logged.</span>
        </div>
        <ErrorNote error={act.error} />
      </Card>
    </div>
  );
}
