import { useState } from "react";
import { Link } from "react-router-dom";
import { api, download, type Row } from "../../api/client";
import { ChartFrame, ColumnChart, SimpleTable } from "../../charts/charts";
import { DataTable } from "../../components/DataTable";
import { Button, Card, DefList, Empty, ErrorNote, Grid, Loading, Notice, StatusPill } from "../../components/ui";
import { useAuth } from "../../lib/auth";
import { fmtDate, fmtDateTime, fmtNum, fmtPct, humanise } from "../../lib/format";
import { useAction, useLoad } from "../../lib/hooks";
import { AchievementDialog, AssessmentDialog, ConsentDialog, DocumentUploadDialog, EndRelationshipDialog, LinkGuardianDialog, ReportDialog, SupportDialog } from "./actions";
import type { ProfileCtx } from "./Profile";

function YearFilterNote({ ctx }: { ctx: ProfileCtx }) {
  if (!ctx.year) return null;
  return (
    <Notice>
      Showing {ctx.year} only.{" "}
      <button type="button" className="underline" onClick={() => ctx.setYear(null)}>
        Show all years
      </button>
    </Notice>
  );
}

/* ------------------------------------------------------------------ Overview */

export function OverviewTab({ ctx }: { ctx: ProfileCtx }) {
  const s = ctx.student;
  const reg = s.registration;
  const att = s.attendance_current_year;
  const adm = s.administrative;
  return (
    <Grid cols={2}>
      <Card title="Current registration">
        <DefList
          items={[
            ["School", reg.current_school ?? "—"],
            ["Academic year", reg.current_academic_year ?? "—"],
            ["Year group", reg.current_year_group ?? "—"],
            ["Class", reg.current_class ?? "—"],
            ["Admission number", <span className="child-id">{reg.admission_number ?? "—"}</span>],
            ["Registration status", <StatusPill value={reg.status} />],
            ["Original registration", fmtDate(reg.original_registration_date)],
            ["Enrolments on record", reg.enrolment_count],
            ["Previous schools", (reg.previous_schools ?? []).join(", ") || "None"],
            ["Leaving date", reg.leaving_date ? `${fmtDate(reg.leaving_date)} (${humanise(reg.leaving_reason)})` : "—"],
          ]}
        />
      </Card>
      <div className="space-y-4">
        <Card title="Attendance this academic year">
          {att?.possible_sessions ? (
            <div className="flex items-end gap-6">
              <div className="text-[28px] font-semibold">{fmtPct(att.attendance_pct)}</div>
              <ul className="text-sm text-graphite-700">
                <li>{fmtNum(att.present_sessions)} of {fmtNum(att.possible_sessions)} sessions</li>
                <li>{att.authorised_absences} authorised · {att.unauthorised_absences} unauthorised · {att.late} late</li>
              </ul>
            </div>
          ) : (
            <p className="text-sm text-graphite-500">No sessions recorded this year.</p>
          )}
          {att?.attendance_pct !== undefined && att.attendance_pct < 90 && att.possible_sessions > 0 && (
            <p className="mt-2 text-xs text-amber-700">▲ Below the 90% review threshold — for staff review; no automated judgement is made.</p>
          )}
        </Card>
        <Card title="Administrative summary">
          <DefList
            items={[
              ["Active guardian links", adm.active_guardian_links],
              ["Active support arrangements", adm.active_support_arrangements],
              [
                "Consents on record",
                Object.keys(adm.consents ?? {}).length
                  ? Object.entries(adm.consents as Record<string, boolean>).map(([k, v]) => `${humanise(k)}: ${v ? "granted" : "refused"}`).join("; ")
                  : "None recorded",
              ],
              ["Years recorded", ctx.journey?.years_recorded ?? "—"],
            ]}
          />
        </Card>
      </div>
    </Grid>
  );
}

/* ------------------------------------------------------------------ Identity */

export function IdentityTab({ ctx }: { ctx: ProfileCtx }) {
  const h = useLoad<Row>(() => api.get(`/students/${ctx.sid}/identity-history`), [ctx.sid, ctx.student]);
  const id = ctx.student.identity;
  return (
    <div className="space-y-4">
      <Grid cols={2}>
        <Card title="Identity">
          <DefList
            items={[
              ["Legal first name", id.legal_first_name],
              ["Middle names", id.middle_names ?? "—"],
              ["Legal surname", id.legal_surname],
              ["Preferred name", id.preferred_name ?? "—"],
              ["Date of birth", `${fmtDate(id.date_of_birth)} (age ${id.age})`],
              ["Preferred language", id.preferred_language ?? "—"],
              ["Previous names", (id.previous_names ?? []).map((p: Row | string) => (typeof p === "string" ? p : `${p.name ?? `${p.first_name ?? ""} ${p.surname ?? ""}`}`)).join(", ") || "None"],
              ["Address", [id.address_line1, id.address_line2, id.town, id.postcode, id.country].filter(Boolean).join(", ") || "—"],
            ]}
          />
        </Card>
        <Card title="Identifiers">
          <p className="mb-2 text-xs text-graphite-500">The Child ID is permanent. It is never reassigned, never changed and never derived from the child's name or date of birth. Merged duplicates keep their IDs as retired identifiers.</p>
          {h.data && (
            <DataTable
              dense
              rows={h.data.identifiers}
              rowKey={(r, i) => r.value + i}
              columns={[
                { key: "type", header: "Type", render: (r) => humanise(r.type) },
                { key: "value", header: "Value", render: (r) => <span className="child-id">{r.value}</span> },
                { key: "active", header: "State", render: (r) => <StatusPill value={r.active ? "ACTIVE" : r.type === "LEGACY" ? "RETIRED" : "INACTIVE"} /> },
                { key: "issued_at", header: "Issued", render: (r) => fmtDate(r.issued_at) },
              ]}
            />
          )}
        </Card>
      </Grid>
      <Card title="Identity change history" padded={false}>
        <ErrorNote error={h.error} />
        <DataTable
          rows={h.data?.history}
          loading={h.loading}
          rowKey={(r) => r.id}
          empty="No identity changes recorded. History is never overwritten."
          columns={[
            { key: "changed_at", header: "When", render: (r) => fmtDateTime(r.changed_at) },
            { key: "field", header: "Field", render: (r) => humanise(r.field) },
            { key: "old_value", header: "Previous value", render: (r) => r.old_value ?? "—" },
            { key: "new_value", header: "New value", render: (r) => r.new_value ?? "—" },
            { key: "change_type", header: "Type", render: (r) => humanise(r.change_type) },
            { key: "reason", header: "Reason" },
            { key: "changed_by", header: "By" },
          ]}
        />
      </Card>
    </div>
  );
}

/* ------------------------------------------------------------------ Enrolment */

export function EnrolmentTab({ ctx }: { ctx: ProfileCtx }) {
  const e = useLoad<Row[]>(() => api.get<Row[]>(`/students/${ctx.sid}/enrolments`), [ctx.sid, ctx.student]);
  const l = useLoad<Row[]>(() => api.get<Row[]>(`/students/${ctx.sid}/leaving-records`), [ctx.sid, ctx.student]);
  return (
    <div className="space-y-4">
      <Card title="Enrolments" padded={false}>
        <ErrorNote error={e.error} />
        <DataTable
          rows={e.data}
          loading={e.loading}
          rowKey={(r) => r.id}
          columns={[
            { key: "school", header: "School" },
            { key: "admission_number", header: "Admission no.", render: (r) => <span className="child-id">{r.admission_number ?? "—"}</span> },
            { key: "type", header: "Type", render: (r) => humanise(r.type) },
            { key: "entry_route", header: "Entry route", render: (r) => humanise(r.entry_route) },
            { key: "start_date", header: "Start", render: (r) => fmtDate(r.start_date) },
            { key: "end_date", header: "End", render: (r) => fmtDate(r.end_date) },
            { key: "status", header: "Status", render: (r) => <StatusPill value={r.status} /> },
          ]}
        />
      </Card>
      <Card title="Class and year-group placements" padded={false}>
        <DataTable
          rows={(ctx.journey?.timeline as Row[] | undefined)?.slice().reverse()}
          rowKey={(r) => r.membership_id}
          columns={[
            { key: "academic_year", header: "Academic year" },
            { key: "school", header: "School" },
            { key: "year_group", header: "Year group" },
            { key: "class_name", header: "Class", render: (r) => r.class_name ?? "—" },
            { key: "start_date", header: "From", render: (r) => fmtDate(r.start_date) },
            { key: "end_date", header: "To", render: (r) => fmtDate(r.end_date) },
            { key: "placement_reason", header: "Reason", render: (r) => humanise(r.placement_reason) },
          ]}
        />
      </Card>
      {l.data && l.data.length > 0 && (
        <Card title="Leaving records" padded={false}>
          <DataTable
            rows={l.data}
            rowKey={(r) => r.id}
            columns={[
              { key: "school", header: "School" },
              { key: "leaving_date", header: "Leaving date", render: (r) => fmtDate(r.leaving_date) },
              { key: "leaving_reason", header: "Reason", render: (r) => humanise(r.leaving_reason) },
              { key: "final_year_group", header: "Final year group" },
              { key: "destination", header: "Destination", render: (r) => [r.destination, r.destination_country].filter(Boolean).join(", ") || "—" },
              { key: "final_attendance", header: "Final attendance", align: "right", render: (r) => fmtPct(r.final_attendance?.attendance_pct) },
            ]}
          />
        </Card>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ Journey */

export function JourneyTab({ ctx }: { ctx: ProfileCtx }) {
  const j = ctx.journey;
  if (!j) return <Loading />;
  const events = (j.events as Row[]).slice().sort((a, b) => (a.date < b.date ? 1 : -1));
  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
      <div className="xl:col-span-2">
        <Card title="Year by year" padded={false}>
          <DataTable
            rows={(j.timeline as Row[]).filter((t) => !ctx.year || t.academic_year === ctx.year)}
            rowKey={(r) => r.membership_id}
            onRowClick={(r) => ctx.setYear(r.academic_year)}
            columns={[
              { key: "academic_year", header: "Year" },
              { key: "school", header: "School" },
              { key: "year_group", header: "Year group" },
              { key: "class_name", header: "Class", render: (r) => r.class_name ?? "—" },
              { key: "class_teacher", header: "Teacher", render: (r) => r.class_teacher ?? "—" },
              { key: "attendance_pct", header: "Attendance", align: "right", render: (r) => fmtPct(r.attendance_pct) },
              { key: "assessment_count", header: "Assessments", align: "right" },
              { key: "reports", header: "Reports", align: "right", sortValue: (r) => (r.reports ?? []).length, render: (r) => (r.reports ?? []).length },
              { key: "status", header: "Status", render: (r) => <StatusPill value={r.status} /> },
            ]}
          />
        </Card>
        <p className="mt-2 text-xs text-graphite-500">Built automatically from enrolment, placement, attendance and academic records. Earlier years are never overwritten.</p>
      </div>
      <Card title="Milestones">
        <ol className="relative ml-2 border-l border-rule">
          {events.map((e, i) => (
            <li key={i} className="mb-3 ml-4">
              <span className="absolute -left-[5px] mt-1.5 h-2.5 w-2.5 rounded-full border-2 border-white bg-steel-700" />
              <div className="text-xs text-graphite-500">{fmtDate(e.date)} · {humanise(e.type)}</div>
              <div className="text-sm">{e.description}</div>
              {e.reference && <div className="child-id text-xs text-graphite-500">{e.reference}</div>}
            </li>
          ))}
        </ol>
      </Card>
    </div>
  );
}

/* ------------------------------------------------------------------ Attendance */

export function AttendanceTab({ ctx }: { ctx: ProfileCtx }) {
  const a = useLoad<Row>(() => api.get(`/students/${ctx.sid}/attendance`), [ctx.sid]);
  if (a.error) return <ErrorNote error={a.error} />;
  if (!a.data) return <Loading />;
  const byYear = (a.data.by_year as Row[]).filter((r) => !ctx.year || r.label === ctx.year);
  const o = a.data.overall;
  return (
    <div className="space-y-4">
      <YearFilterNote ctx={ctx} />
      <Grid cols={4}>
        <Card title="Whole record"><div className="text-[28px] font-semibold">{fmtPct(o.attendance_pct)}</div><div className="text-xs text-graphite-500">{fmtNum(o.possible_sessions)} possible sessions</div></Card>
        <Card title="Authorised absence"><div className="text-[28px] font-semibold">{fmtNum(o.authorised_absences)}</div><div className="text-xs text-graphite-500">sessions</div></Card>
        <Card title="Unauthorised absence"><div className="text-[28px] font-semibold">{fmtNum(o.unauthorised_absences)}</div><div className="text-xs text-graphite-500">sessions</div></Card>
        <Card title="Late"><div className="text-[28px] font-semibold">{fmtNum(o.late)}</div><div className="text-xs text-graphite-500">sessions</div></Card>
      </Grid>
      <ChartFrame
        title="Attendance by academic year"
        subtitle="% of possible sessions attended"
        table={<SimpleTable head={["Year", "School", "Attendance %", "Possible", "Authorised", "Unauthorised", "Late"]} rows={byYear.map((r) => [r.label, r.institution, r.attendance_pct, r.possible_sessions, r.authorised_absences, r.unauthorised_absences, r.late])} />}
      >
        <ColumnChart data={byYear.map((r) => ({ label: r.label, value: r.attendance_pct, detail: `${r.institution} · ${fmtNum(r.possible_sessions)} sessions` }))} format={(v) => `${v.toFixed(0)}%`} />
      </ChartFrame>
      <Card title="Recent sessions" padded={false}>
        <DataTable
          dense
          rows={a.data.recent}
          rowKey={(r) => r.date + r.session}
          columns={[
            { key: "date", header: "Date", render: (r) => fmtDate(r.date) },
            { key: "session", header: "Session" },
            { key: "code", header: "Code", render: (r) => <span className="child-id">{r.code}</span> },
            { key: "label", header: "Meaning" },
            { key: "category", header: "Category", render: (r) => humanise(r.category) },
          ]}
        />
      </Card>
    </div>
  );
}

/* ------------------------------------------------------------------ Academic */

export function AcademicTab({ ctx }: { ctx: ProfileCtx }) {
  const { can } = useAuth();
  const a = useLoad<Row>(() => api.get(`/students/${ctx.sid}/academic`), [ctx.sid]);
  const [dlg, setDlg] = useState<"assessment" | "achievement" | null>(null);
  if (a.error) return <ErrorNote error={a.error} />;
  if (!a.data) return <Loading />;
  const f = (rows: Row[]) => rows.filter((r) => !ctx.year || !r.academic_year || r.academic_year === ctx.year);
  const canRecord = can("academic.record") && ctx.student.registration.status === "ACTIVE";
  return (
    <div className="space-y-4">
      <YearFilterNote ctx={ctx} />
      <Card
        title="Assessments"
        padded={false}
        actions={canRecord && <Button onClick={() => setDlg("assessment")}>Add assessment…</Button>}
      >
        <DataTable
          rows={f(a.data.assessments)}
          rowKey={(r) => r.id}
          empty="No assessments recorded."
          columns={[
            { key: "assessed_on", header: "Date", render: (r) => fmtDate(r.assessed_on) },
            { key: "academic_year", header: "Year" },
            { key: "subject", header: "Subject" },
            { key: "title", header: "Assessment" },
            { key: "assessment_type", header: "Type", render: (r) => humanise(r.assessment_type) },
            { key: "score", header: "Score", align: "right", render: (r) => (r.score !== null && r.score !== undefined ? `${r.score} / ${r.max_score ?? "—"}` : "—") },
            { key: "grade", header: "Grade / attainment", render: (r) => r.grade ?? r.attainment ?? "—" },
            { key: "school", header: "School" },
          ]}
        />
      </Card>
      <Card title="Examination results" padded={false}>
        <p className="px-4 pt-3 text-xs text-graphite-500">Results imported from the PCL Examination system appear here automatically against the permanent Child ID.</p>
        <DataTable
          rows={a.data.examinations}
          rowKey={(r) => r.id}
          empty="No examination results."
          columns={[
            { key: "series", header: "Series" },
            { key: "qualification", header: "Qualification" },
            { key: "subject", header: "Subject" },
            { key: "grade", header: "Grade" },
            { key: "awarding_body", header: "Awarding body", render: (r) => r.awarding_body ?? "—" },
            { key: "source", header: "Source", render: (r) => humanise(r.source) },
          ]}
        />
      </Card>
      <Card title="Achievements, awards and certificates" padded={false} actions={canRecord && <Button onClick={() => setDlg("achievement")}>Add achievement…</Button>}>
        <DataTable
          rows={a.data.achievements}
          rowKey={(r) => r.id}
          empty="No achievements recorded."
          columns={[
            { key: "awarded_on", header: "Date", render: (r) => fmtDate(r.awarded_on) },
            { key: "category", header: "Category", render: (r) => humanise(r.category) },
            { key: "title", header: "Title" },
            { key: "issuer", header: "Issuer", render: (r) => r.issuer ?? "—" },
            { key: "school", header: "School" },
          ]}
        />
      </Card>
      <AssessmentDialog open={dlg === "assessment"} onClose={() => setDlg(null)} ctx={ctx} onDone={a.reload} />
      <AchievementDialog open={dlg === "achievement"} onClose={() => setDlg(null)} ctx={ctx} onDone={a.reload} />
    </div>
  );
}

/* ------------------------------------------------------------------ Reports */

export function ReportsTab({ ctx }: { ctx: ProfileCtx }) {
  const { can } = useAuth();
  const a = useLoad<Row>(() => api.get(`/students/${ctx.sid}/academic`), [ctx.sid]);
  const [open, setOpen] = useState<string | null>(null);
  const [create, setCreate] = useState(false);
  const act = useAction();
  if (a.error) return <ErrorNote error={a.error} />;
  if (!a.data) return <Loading />;
  const reports = (a.data.reports as Row[]).filter((r) => !ctx.year || r.academic_year === ctx.year);
  return (
    <div className="space-y-3">
      <YearFilterNote ctx={ctx} />
      <div className="flex justify-end gap-2">
        {can("academic.record") && ctx.student.registration.status === "ACTIVE" && <Button onClick={() => setCreate(true)}>Draft a report…</Button>}
      </div>
      <ErrorNote error={act.error} />
      {reports.length === 0 && <Empty>No reports for this period.</Empty>}
      {reports.map((r) => (
        <Card
          key={r.id}
          title={
            <span>
              {r.title} <span className="font-normal text-graphite-500">· {r.academic_year} · {r.school}</span>
            </span>
          }
          actions={
            <>
              <StatusPill value={r.status} />
              {r.status === "DRAFT" && can("reports.publish") && (
                <Button
                  variant="primary"
                  disabled={act.busy}
                  onClick={() => act.run(async () => { await api.post(`/reports/${r.id}/publish`); a.reload(); })}
                >
                  Publish
                </Button>
              )}
              <Button variant="ghost" onClick={() => setOpen(open === r.id ? null : r.id)}>{open === r.id ? "Hide" : "Read"}</Button>
            </>
          }
        >
          {open === r.id ? (
            <div className="space-y-3 text-sm">
              {r.class_teacher_comment && <div><div className="text-xs font-semibold text-graphite-500">Class teacher</div><p>{r.class_teacher_comment}</p></div>}
              {(r.subject_comments ?? []).length > 0 && (
                <div>
                  <div className="text-xs font-semibold text-graphite-500">Subjects</div>
                  <ul className="mt-1 space-y-1">{(r.subject_comments as Row[]).map((c, i) => <li key={i}><b>{c.subject}:</b> {c.comment}</li>)}</ul>
                </div>
              )}
              {r.headteacher_comment && <div><div className="text-xs font-semibold text-graphite-500">Headteacher</div><p>{r.headteacher_comment}</p></div>}
              {r.attendance_summary && <p className="text-xs text-graphite-500">Attendance at time of report: {fmtPct(r.attendance_summary.attendance_pct)}</p>}
            </div>
          ) : (
            <p className="text-xs text-graphite-500">{humanise(r.report_type)} report{r.published_at ? ` · published ${fmtDate(r.published_at)}` : " · not yet published"}</p>
          )}
        </Card>
      ))}
      <ReportDialog open={create} onClose={() => setCreate(false)} ctx={ctx} onDone={a.reload} />
    </div>
  );
}

/* ------------------------------------------------------------------ Support */

export function SupportTab({ ctx }: { ctx: ProfileCtx }) {
  const { can } = useAuth();
  const s = useLoad<Row>(() => api.get(`/students/${ctx.sid}/support`), [ctx.sid]);
  const [add, setAdd] = useState(false);
  const act = useAction();
  if (s.error) return <ErrorNote error={s.error} />;
  if (!s.data) return <Loading />;
  return (
    <div className="space-y-4">
      <Notice>
        Support records hold professional decisions made by authorised staff. The system does not diagnose, infer or label children.
        {!s.data.can_view_safeguarding && " Safeguarding administration records are held separately and are not visible to your role."}
      </Notice>
      <ErrorNote error={act.error} />
      <Card title="Support records" padded={false} actions={can("support.manage") && <Button onClick={() => setAdd(true)}>Add record…</Button>}>
        <DataTable
          rows={s.data.records}
          rowKey={(r) => r.id}
          empty="No support records visible to you."
          columns={[
            { key: "start_date", header: "From", render: (r) => fmtDate(r.start_date) },
            { key: "category", header: "Category", render: (r) => <span>{humanise(r.category)}{r.sensitivity === "SAFEGUARDING" && <span className="ml-1 rounded bg-alert-50 px-1 text-[10px] font-semibold text-alert-700">SAFEGUARDING</span>}</span> },
            { key: "title", header: "Title", render: (r) => <span>{r.title}{r.details && <span className="block text-xs text-graphite-500">{r.details}</span>}</span> },
            { key: "professional_decision", header: "Professional decision", render: (r) => r.professional_decision ?? "—" },
            { key: "review_date", header: "Review", render: (r) => fmtDate(r.review_date) },
            { key: "status", header: "Status", render: (r) => <StatusPill value={r.status} /> },
            { key: "recorded_by", header: "Recorded by" },
            {
              key: "actions",
              header: "",
              sortable: false,
              render: (r) =>
                can("support.manage") && r.status === "ACTIVE" ? (
                  <Button variant="ghost" disabled={act.busy} onClick={() => act.run(async () => { await api.patch(`/support-records/${r.id}`, { status: "CLOSED" }); s.reload(); })}>
                    Close
                  </Button>
                ) : null,
            },
          ]}
        />
      </Card>
      <Card title="Support plans" padded={false}>
        <DataTable
          rows={s.data.plans}
          rowKey={(r) => r.id}
          empty="No support plans."
          columns={[
            { key: "plan_type", header: "Plan", render: (r) => humanise(r.plan_type) },
            { key: "title", header: "Title" },
            { key: "objectives", header: "Objectives", render: (r) => r.objectives ?? "—" },
            { key: "provisions", header: "Provisions", render: (r) => r.provisions ?? "—" },
            { key: "next_review_date", header: "Next review", render: (r) => fmtDate(r.next_review_date) },
            { key: "owner", header: "Owner" },
            { key: "status", header: "Status", render: (r) => <StatusPill value={r.status} /> },
          ]}
        />
      </Card>
      <SupportDialog open={add} onClose={() => setAdd(false)} ctx={ctx} canSafeguarding={can("safeguarding.manage")} onDone={s.reload} />
    </div>
  );
}

/* ------------------------------------------------------------------ Guardians */

export function GuardiansTab({ ctx }: { ctx: ProfileCtx }) {
  const { can } = useAuth();
  const g = useLoad<Row>(() => api.get(`/students/${ctx.sid}/guardians`), [ctx.sid]);
  const c = useLoad<Row[]>(() => api.get<Row[]>(`/students/${ctx.sid}/consents`), [ctx.sid]);
  const [link, setLink] = useState(false);
  const [consent, setConsent] = useState(false);
  const [ending, setEnding] = useState<Row | null>(null);
  const [showEnded, setShowEnded] = useState(false);
  if (g.error) return <ErrorNote error={g.error} />;
  if (!g.data) return <Loading />;
  const rels = (g.data.relationships as Row[]).filter((r) => showEnded || r.active);
  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <label className="flex items-center gap-2 text-sm text-graphite-700">
          <input type="checkbox" className="h-4 w-4 accent-steel-700" checked={showEnded} onChange={(e) => setShowEnded(e.target.checked)} />
          Show relationship history (ended links)
        </label>
        {can("guardian.manage") && <Button onClick={() => setLink(true)}>Link a parent or guardian…</Button>}
      </div>
      {rels.length === 0 && <Empty>No contacts recorded.</Empty>}
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
        {rels.map((r) => (
          <Card
            key={r.id}
            title={
              <span>
                {[r.title, r.first_name, r.surname].filter(Boolean).join(" ")} <span className="font-normal text-graphite-500">· {r.relationship_type}</span>
              </span>
            }
            actions={
              <>
                {!r.active && <StatusPill value="ENDED" />}
                {r.has_restrictions && <span className="rounded border border-alert-600/40 bg-alert-50 px-1.5 py-0.5 text-xs font-semibold text-alert-700">▲ Restriction</span>}
                {r.active && can("guardian.manage") && <Button variant="ghost" onClick={() => setEnding(r)}>End link…</Button>}
              </>
            }
          >
            <DefList
              items={[
                ["Phone", r.phone_primary ?? "—"],
                ["Email", r.email ?? "—"],
                ["Address", [r.address_line1, r.town, r.postcode].filter(Boolean).join(", ") || "—"],
                ["Preferred contact", humanise(r.preferred_contact_method)],
                ["Parental responsibility", r.has_parental_responsibility ? "Yes" : "No"],
                ["Emergency contact", r.is_emergency_contact ? `Yes (priority ${r.contact_priority})` : "No"],
                ["May collect", r.can_collect ? "Yes" : "No"],
                ["Lives with child", r.lives_with_child ? "Yes" : "No"],
                ["Linked", `${fmtDate(r.valid_from)}${r.valid_to ? ` – ${fmtDate(r.valid_to)} (${r.end_reason})` : ""}`],
              ]}
            />
            {r.has_restrictions && (
              <div className="mt-3 rounded border border-alert-600/30 bg-alert-50 p-2 text-sm text-alert-700">
                {g.data!.can_view_sensitive ? (
                  <>
                    {r.contact_restrictions && <p><b>Contact restriction:</b> {r.contact_restrictions}</p>}
                    {r.legal_order_note && <p><b>Legal order:</b> {r.legal_order_note}</p>}
                  </>
                ) : (
                  <p>A contact restriction applies. Details are visible only to authorised staff — check with the designated lead before any contact.</p>
                )}
              </div>
            )}
          </Card>
        ))}
      </div>
      <Card title="Consents" padded={false} actions={can("guardian.manage") && <Button onClick={() => setConsent(true)}>Record consent…</Button>}>
        <DataTable
          rows={c.data}
          loading={c.loading}
          rowKey={(r) => r.id}
          empty="No consent decisions recorded."
          columns={[
            { key: "consent_type", header: "Consent", render: (r) => humanise(r.consent_type) },
            { key: "granted", header: "Decision", render: (r) => <StatusPill value={r.granted ? "GRANTED" : "REFUSED"} /> },
            { key: "effective_from", header: "From", render: (r) => fmtDate(r.effective_from) },
            { key: "expires_on", header: "Expires", render: (r) => fmtDate(r.expires_on) },
            { key: "note", header: "Note", render: (r) => r.note ?? "—" },
            { key: "withdrawn_at", header: "Current", render: (r) => (r.withdrawn_at ? `Superseded ${fmtDate(r.withdrawn_at)}` : "Yes") },
          ]}
        />
      </Card>
      <LinkGuardianDialog open={link} onClose={() => setLink(false)} ctx={ctx} onDone={g.reload} />
      <ConsentDialog open={consent} onClose={() => setConsent(false)} ctx={ctx} guardians={(g.data.relationships as Row[]).filter((r) => r.active)} onDone={() => { c.reload(); ctx.reload(); }} />
      <EndRelationshipDialog rel={ending} onClose={() => setEnding(null)} onDone={g.reload} />
    </div>
  );
}

/* ------------------------------------------------------------------ Transfers */

export function TransfersTab({ ctx }: { ctx: ProfileCtx }) {
  const t = useLoad<Row[]>(() => api.get<Row[]>(`/students/${ctx.sid}/transfers`), [ctx.sid]);
  return (
    <Card title="Transfers" padded={false}>
      <ErrorNote error={t.error} />
      <DataTable
        rows={t.data}
        loading={t.loading}
        rowKey={(r) => r.id}
        empty="No transfers on record."
        columns={[
          { key: "transfer_number", header: "Reference", render: (r) => <Link to={`/transfers?open=${r.id}`} className="child-id text-steel-700 hover:underline">{r.transfer_number}</Link> },
          { key: "transfer_type", header: "Type", render: (r) => humanise(r.transfer_type) },
          { key: "from_institution", header: "From" },
          { key: "to_institution", header: "To", render: (r) => r.to_institution ?? r.external_institution_name ?? r.external_institution_country ?? "External" },
          { key: "effective_date", header: "Effective", render: (r) => fmtDate(r.effective_date) },
          { key: "status", header: "Status", render: (r) => <StatusPill value={r.status} /> },
        ]}
      />
      <p className="px-4 py-2 text-xs text-graphite-500">The Child ID moves with the child. It never changes on transfer.</p>
    </Card>
  );
}

/* ------------------------------------------------------------------ Documents */

export function DocumentsTab({ ctx }: { ctx: ProfileCtx }) {
  const { can } = useAuth();
  const d = useLoad<Row[]>(() => api.get<Row[]>("/documents", { student_id: ctx.sid }), [ctx.sid]);
  const [up, setUp] = useState(false);
  const act = useAction();
  return (
    <Card title="Documents" padded={false} actions={can("documents.upload") && <Button onClick={() => setUp(true)}>Upload…</Button>}>
      <ErrorNote error={d.error || act.error} />
      <DataTable
        rows={d.data}
        loading={d.loading}
        rowKey={(r) => r.id}
        empty="No documents stored for this child."
        columns={[
          { key: "title", header: "Title", render: (r) => <span>{r.title}{r.is_sensitive && <span className="ml-1 rounded bg-alert-50 px-1 text-[10px] font-semibold text-alert-700">SENSITIVE</span>}</span> },
          { key: "category", header: "Category", render: (r) => humanise(r.category) },
          { key: "filename", header: "File" },
          { key: "size_bytes", header: "Size", align: "right", render: (r) => (r.size_bytes ? `${Math.ceil(r.size_bytes / 1024)} KB` : "—") },
          { key: "uploaded_at", header: "Uploaded", render: (r) => fmtDateTime(r.uploaded_at) },
          { key: "retain_until", header: "Retain until", render: (r) => fmtDate(r.retain_until) },
          { key: "dl", header: "", sortable: false, render: (r) => <Button variant="ghost" disabled={act.busy} onClick={() => act.run(() => download(`/documents/${r.id}/download`, undefined, r.filename))}>Download</Button> },
        ]}
      />
      <DocumentUploadDialog open={up} onClose={() => setUp(false)} sid={ctx.sid} onDone={d.reload} />
    </Card>
  );
}

/* ------------------------------------------------------------------ Audit */

export function AuditTab({ ctx }: { ctx: ProfileCtx }) {
  const a = useLoad<Row[]>(() => api.get<Row[]>(`/students/${ctx.sid}/audit`), [ctx.sid]);
  return (
    <Card title="Audit history" padded={false}>
      <p className="px-4 pt-3 text-xs text-graphite-500">Every view, change, export and disclosure of this record. The audit trail is append-only and hash-chained.</p>
      <ErrorNote error={a.error} />
      <DataTable
        dense
        rows={a.data}
        loading={a.loading}
        rowKey={(r) => String(r.id)}
        columns={[
          { key: "occurred_at", header: "When", render: (r) => fmtDateTime(r.occurred_at) },
          { key: "user", header: "Who", render: (r) => r.user ?? humanise(r.actor_type) },
          { key: "action", header: "Action", render: (r) => <code className="text-xs">{r.action}</code> },
          { key: "purpose", header: "Purpose", render: (r) => r.purpose ?? "—" },
          { key: "details", header: "Details", sortable: false, render: (r) => <span className="text-xs text-graphite-500">{Object.keys(r.details ?? {}).length ? JSON.stringify(r.details).slice(0, 140) : ""}</span> },
        ]}
      />
    </Card>
  );
}
