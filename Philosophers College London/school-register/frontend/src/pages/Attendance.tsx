import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, type Row } from "../api/client";
import { ChartFrame, HBarChart, LineChart, SimpleTable, StatTile } from "../charts/charts";
import { DataTable } from "../components/DataTable";
import { InstitutionSelect, useWorkingInstitution } from "../components/InstitutionSelect";
import { Button, ChildId, ErrorNote, Field, FilterBar, Grid, Input, Loading, Notice, PageHeader, Segmented, Select, StatusPill, Tabs } from "../components/ui";
import { fmtDate, fmtNum, fmtPct, today } from "../lib/format";
import { useAction, useLoad } from "../lib/hooks";
import { currentYear, opt, useClasses, useYears } from "../lib/refdata";

type Tab = "register" | "overview" | "report" | "patterns";

export function Attendance() {
  const [params, setParams] = useSearchParams();
  const tab = (params.get("tab") as Tab) || "register";
  const [inst, setInst] = useWorkingInstitution();
  return (
    <div>
      <PageHeader title="Attendance" subtitle="Morning and afternoon registers, attendance codes, percentages and patterns for staff review." />
      <FilterBar>
        <InstitutionSelect value={inst} onChange={setInst} />
      </FilterBar>
      <Tabs
        value={tab}
        onChange={(t) => setParams({ tab: t })}
        tabs={[
          { id: "register", label: "Take register" },
          { id: "overview", label: "Today's overview" },
          { id: "report", label: "Attendance report" },
          { id: "patterns", label: "Patterns for review" },
        ]}
      />
      {inst ? (
        <>
          {tab === "register" && <TakeRegister inst={inst} />}
          {tab === "overview" && <Overview inst={inst} />}
          {tab === "report" && <Report inst={inst} />}
          {tab === "patterns" && <Patterns inst={inst} />}
        </>
      ) : (
        <Notice>Choose an institution.</Notice>
      )}
    </div>
  );
}

function TakeRegister({ inst }: { inst: string }) {
  const years = useYears(inst);
  const year = currentYear(years.data);
  const classes = useClasses(year?.id ?? "");
  const codes = useLoad<Row[]>(() => api.get<Row[]>("/attendance/codes", { institution_id: inst }), [inst]);
  const [classId, setClassId] = useState("");
  const [date, setDate] = useState(today());
  const [session, setSession] = useState<"AM" | "PM">(new Date().getHours() < 12 ? "AM" : "PM");
  const reg = useLoad<Row>(classId ? () => api.get(`/attendance/classes/${classId}/register`, { on: date, session }) : null, [classId, date, session]);
  const [marks, setMarks] = useState<Record<string, { code: string; minutes_late: string; note: string }>>({});
  const [saved, setSaved] = useState<string | null>(null);
  const act = useAction();

  useEffect(() => {
    if (!classId && classes.data?.length) setClassId(classes.data[0].id);
  }, [classes.data, classId]);
  useEffect(() => {
    setSaved(null);
    if (reg.data) setMarks(Object.fromEntries((reg.data.rows as Row[]).map((r) => [r.enrolment_id, { code: r.code ?? "", minutes_late: r.minutes_late ? String(r.minutes_late) : "", note: r.note ?? "" }])));
  }, [reg.data]);

  const codeOpts = useMemo(() => (codes.data ?? []).map((c) => ({ value: c.code, label: `${c.code}  ${c.label}` })), [codes.data]);
  const lateCodes = new Set((codes.data ?? []).filter((c) => c.category === "LATE").map((c) => c.code));
  const canRecord = !!reg.data?.can_record;
  const unmarked = Object.values(marks).filter((m) => !m.code).length;

  const save = () =>
    act.run(async () => {
      const payload = Object.entries(marks)
        .filter(([, m]) => m.code)
        .map(([enrolment_id, m]) => ({ enrolment_id, code: m.code, minutes_late: m.minutes_late ? Number(m.minutes_late) : null, note: m.note || null }));
      await api.post(`/attendance/classes/${classId}/register`, { date, session, marks: payload });
      setSaved(`Register saved: ${payload.length} marks for ${session} on ${fmtDate(date)}.`);
      reg.reload();
    });

  return (
    <div>
      <FilterBar>
        <Field label="Class">{(id) => <Select id={id} value={classId} onChange={(e) => setClassId(e.target.value)} options={opt(classes.data, (c) => `${c.year_group} · ${c.name}`)} />}</Field>
        <Field label="Date">{(id) => <Input id={id} type="date" value={date} max={today()} onChange={(e) => setDate(e.target.value)} />}</Field>
        <Field label="Session">{() => <Segmented label="Session" value={session} onChange={setSession} options={[{ id: "AM", label: "Morning" }, { id: "PM", label: "Afternoon" }]} />}</Field>
        {reg.data && <div className="pb-1.5 text-sm">{reg.data.complete ? <StatusPill value="COMPLETED" label="Register complete" /> : <StatusPill value="PENDING" label={`${unmarked} unmarked`} />}</div>}
      </FilterBar>
      <ErrorNote error={reg.error || act.error} />
      {saved && <Notice tone="success">{saved}</Notice>}
      {reg.data && !canRecord && <Notice tone="info">You can view this register but not record it. Teachers record their own classes; office staff with attendance permission can record any class.</Notice>}
      {reg.loading && !reg.data ? (
        <Loading />
      ) : reg.data ? (
        <>
          {canRecord && (
            <div className="mb-2 flex gap-2">
              <Button onClick={() => setMarks((m) => Object.fromEntries(Object.entries(m).map(([k, v]) => [k, { ...v, code: v.code || "/" }])))}>Mark unmarked as present</Button>
            </div>
          )}
          <DataTable
            rows={reg.data.rows}
            rowKey={(r) => r.enrolment_id}
            columns={[
              { key: "child_id", header: "Child ID", render: (r) => <ChildId id={r.child_id} studentId={r.student_id} /> },
              { key: "name", header: "Pupil" },
              {
                key: "code",
                header: "Mark",
                sortable: false,
                render: (r) => (
                  <Select
                    aria-label={`Attendance mark for ${r.name}`}
                    disabled={!canRecord}
                    value={marks[r.enrolment_id]?.code ?? ""}
                    onChange={(e) => setMarks((m) => ({ ...m, [r.enrolment_id]: { ...m[r.enrolment_id], code: e.target.value } }))}
                    placeholder="— not marked —"
                    options={codeOpts}
                    className="w-60"
                  />
                ),
              },
              {
                key: "minutes_late",
                header: "Minutes late",
                sortable: false,
                render: (r) =>
                  lateCodes.has(marks[r.enrolment_id]?.code) ? (
                    <Input aria-label={`Minutes late for ${r.name}`} type="number" min={0} disabled={!canRecord} value={marks[r.enrolment_id]?.minutes_late ?? ""} onChange={(e) => setMarks((m) => ({ ...m, [r.enrolment_id]: { ...m[r.enrolment_id], minutes_late: e.target.value } }))} className="w-20" />
                  ) : null,
              },
              {
                key: "note",
                header: "Note",
                sortable: false,
                render: (r) => <Input aria-label={`Note for ${r.name}`} disabled={!canRecord} value={marks[r.enrolment_id]?.note ?? ""} onChange={(e) => setMarks((m) => ({ ...m, [r.enrolment_id]: { ...m[r.enrolment_id], note: e.target.value } }))} className="w-56" />,
              },
            ]}
          />
          {canRecord && (
            <div className="mt-3 flex justify-end">
              <Button variant="primary" disabled={act.busy} onClick={save}>{act.busy ? "Saving…" : "Save register"}</Button>
            </div>
          )}
        </>
      ) : null}
    </div>
  );
}

function Overview({ inst }: { inst: string }) {
  const [on, setOn] = useState(today());
  const o = useLoad<Row>(() => api.get("/attendance/overview", { institution_id: inst, on }), [inst, on]);
  return (
    <div>
      <FilterBar>
        <Field label="Date">{(id) => <Input id={id} type="date" value={on} onChange={(e) => setOn(e.target.value)} />}</Field>
      </FilterBar>
      <ErrorNote error={o.error} />
      {o.data && (
        <>
          <Grid cols={4}>
            <StatTile label="Attendance" value={fmtPct(o.data.school_day?.attendance_pct)} sub={`${fmtDate(o.data.date)} · ${o.data.academic_year}`} />
            <StatTile label="Possible sessions" value={fmtNum(o.data.school_day?.possible_sessions)} />
            <StatTile label="Unauthorised absences" value={fmtNum(o.data.school_day?.unauthorised_absences)} />
            <StatTile label="Registers incomplete" value={fmtNum((o.data.classes as Row[]).reduce((n, c) => n + (c.AM.complete ? 0 : 1) + (c.PM.complete ? 0 : 1), 0))} sub="class sessions" />
          </Grid>
          <div className="mt-4">
            <DataTable
              rows={o.data.classes}
              rowKey={(r) => r.class_id}
              columns={[
                { key: "year_group", header: "Year group" },
                { key: "class_name", header: "Class" },
                { key: "am", header: "Morning", sortable: false, render: (r) => <SessionCell s={r.AM} /> },
                { key: "pm", header: "Afternoon", sortable: false, render: (r) => <SessionCell s={r.PM} /> },
              ]}
            />
          </div>
        </>
      )}
    </div>
  );
}

function SessionCell({ s }: { s: Row }) {
  return (
    <span className="inline-flex items-center gap-2 text-sm">
      {s.complete ? <StatusPill value="COMPLETED" label="Complete" /> : <StatusPill value="PENDING" label={`${s.marked}/${s.pupils} marked`} />}
      <span className="num text-graphite-700">{fmtPct(s.attendance_pct)}</span>
      {s.late > 0 && <span className="text-xs text-graphite-500">{s.late} late</span>}
    </span>
  );
}

function Report({ inst }: { inst: string }) {
  const years = useYears(inst);
  const [yearId, setYearId] = useState("");
  const [termId, setTermId] = useState("");
  const year = years.data?.find((y) => y.id === yearId) ?? currentYear(years.data);
  const r = useLoad<Row>(year ? () => api.get("/attendance/report", { institution_id: inst, academic_year_id: year.id, term_id: termId || undefined }) : null, [inst, year?.id, termId]);
  return (
    <div>
      <FilterBar>
        <Field label="Academic year">{(id) => <Select id={id} value={year?.id ?? ""} onChange={(e) => { setYearId(e.target.value); setTermId(""); }} options={opt(years.data, (y) => y.label)} />}</Field>
        <Field label="Term">{(id) => <Select id={id} value={termId} onChange={(e) => setTermId(e.target.value)} placeholder="Whole year" options={opt((year?.terms ?? []).filter((t: Row) => t.term_type === "TERM"))} />}</Field>
      </FilterBar>
      <ErrorNote error={r.error} />
      {r.data && (
        <div className="space-y-4">
          <Grid cols={4}>
            <StatTile label="Overall attendance" value={fmtPct(r.data.overall.attendance_pct)} sub={`${fmtNum(r.data.overall.possible_sessions)} possible sessions`} />
            <StatTile label="Authorised absence" value={fmtNum(r.data.overall.authorised_absences)} sub="sessions" />
            <StatTile label="Unauthorised absence" value={fmtNum(r.data.overall.unauthorised_absences)} sub="sessions" />
            <StatTile label="Pupils below 90%" value={fmtNum(r.data.pupils_below_90pct)} sub={`of ${fmtNum(r.data.pupils_with_data)} with data`} tone={r.data.pupils_below_90pct > 0 ? "warning" : undefined} />
          </Grid>
          <ChartFrame
            title="Weekly attendance"
            subtitle="% of possible sessions attended, by week"
            table={<SimpleTable head={["Week", "Attendance %", "Possible", "Authorised", "Unauthorised"]} rows={(r.data.weekly_trend as Row[]).map((w) => [fmtDate(w.week), w.attendance_pct, w.possible_sessions, w.authorised_absences, w.unauthorised_absences])} />}
          >
            <LineChart data={(r.data.weekly_trend as Row[]).map((w) => ({ label: fmtDate(w.week).replace(/ \d{4}$/, ""), value: w.attendance_pct, detail: `${fmtNum(w.possible_sessions)} sessions` }))} format={(v) => `${v.toFixed(0)}%`} reference={{ value: 90, label: "Review threshold" }} yMax={100} />
          </ChartFrame>
          <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
            <ChartFrame title="Attendance by class" subtitle="% of possible sessions" table={<SimpleTable head={["Class", "Attendance %", "Possible", "Late"]} rows={(r.data.by_class as Row[]).map((c) => [`${c.year_group} · ${c.class_name}`, c.attendance_pct, c.possible_sessions, c.late])} />}>
              <HBarChart data={(r.data.by_class as Row[]).map((c) => ({ label: `${c.year_group} ${c.class_name}`, value: c.attendance_pct, detail: `${fmtNum(c.possible_sessions)} sessions` }))} format={(v) => `${v.toFixed(1)}%`} />
            </ChartFrame>
            <ChartFrame title="Absence and lateness by code" subtitle="Sessions recorded with each non-present code" table={<SimpleTable head={["Code", "Meaning", "Sessions"]} rows={(r.data.by_code as Row[]).map((c) => [c.code, c.label, c.sessions])} />}>
              <HBarChart data={(r.data.by_code as Row[]).filter((c) => c.code !== "/" && c.code !== "\\").map((c) => ({ label: `${c.code} ${c.label}`, value: c.sessions }))} unit="sessions" />
            </ChartFrame>
          </div>
        </div>
      )}
    </div>
  );
}

function Patterns({ inst }: { inst: string }) {
  const p = useLoad<Row[]>(() => api.get<Row[]>("/attendance/patterns", { institution_id: inst }), [inst]);
  return (
    <div>
      <Notice>
        Patterns are flagged for a member of staff to review. They are observations, not judgements: the system does not draw safeguarding or welfare conclusions.
      </Notice>
      <ErrorNote error={p.error} />
      <DataTable
        rows={p.data}
        loading={p.loading}
        rowKey={(r) => r.student_id}
        empty="No attendance patterns flagged."
        columns={[
          { key: "child_id", header: "Child ID", render: (r) => <ChildId id={r.child_id} studentId={r.student_id} /> },
          { key: "name", header: "Name" },
          { key: "attendance_pct", header: "Attendance", align: "right", render: (r) => fmtPct(r.attendance_pct) },
          { key: "observations", header: "Observations", sortable: false, render: (r) => <ul className="list-disc pl-4 text-xs">{(r.observations as string[]).map((o) => <li key={o}>{o}</li>)}</ul> },
        ]}
      />
    </div>
  );
}

