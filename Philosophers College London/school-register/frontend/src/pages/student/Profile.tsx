import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, download, objectUrl, type Row } from "../../api/client";
import { Button, ChildId, DemoTag, ErrorNote, Loading, Notice, StatusPill, Tabs, visibleTab } from "../../components/ui";
import { useAuth } from "../../lib/auth";
import { cls, fmtDate, fmtPct, humanise } from "../../lib/format";
import { useAction, useLoad } from "../../lib/hooks";
import { IdentityEditDialog, LeavingDialog, PlacementDialog } from "./actions";
import {
  AcademicTab,
  AttendanceTab,
  AuditTab,
  DocumentsTab,
  EnrolmentTab,
  GuardiansTab,
  IdentityTab,
  JourneyTab,
  OverviewTab,
  ReportsTab,
  SupportTab,
  TransfersTab,
} from "./tabs";

export type TabId = "overview" | "identity" | "enrolment" | "journey" | "attendance" | "academic" | "reports" | "support" | "guardians" | "transfers" | "documents" | "audit";

export interface ProfileCtx {
  sid: string;
  student: Row;
  journey: Row | undefined;
  /** Academic year label selected on the timeline, or null for the whole record. */
  year: string | null;
  setYear: (y: string | null) => void;
  reload: () => void;
}

function QrBadge({ sid }: { sid: string }) {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    let u: string | null = null;
    objectUrl(`/students/${sid}/qr.svg`)
      .then((x) => {
        u = x;
        setUrl(x);
      })
      .catch(() => setUrl(null));
    return () => {
      if (u) URL.revokeObjectURL(u);
    };
  }, [sid]);
  if (!url) return null;
  return <img src={url} alt="QR code encoding the Child ID" className="h-20 w-20 rounded border border-rule bg-white p-1" />;
}

/** Interactive chronological strip: one segment per academic-year placement. */
function Timeline({ journey, year, setYear }: { journey: Row; year: string | null; setYear: (y: string | null) => void }) {
  const items = (journey.timeline as Row[]) ?? [];
  if (!items.length) return null;
  // Group placements by academic year label, keeping chronological order.
  const groups: { label: string; rows: Row[] }[] = [];
  for (const t of items) {
    const g = groups.find((x) => x.label === t.academic_year);
    if (g) g.rows.push(t);
    else groups.push({ label: t.academic_year, rows: [t] });
  }
  const schools = Array.from(new Set(items.map((t) => t.school)));
  const shade = ["bg-steel-700", "bg-navy-600", "bg-steel-600/70", "bg-navy-800"];
  return (
    <div className="mt-4">
      <div className="mb-1.5 flex items-center justify-between">
        <h2 className="text-xs font-semibold tracking-wide text-graphite-500 uppercase">Educational journey</h2>
        <div className="flex items-center gap-3 text-[11px] text-graphite-500">
          {schools.map((s, i) => (
            <span key={s} className="inline-flex items-center gap-1">
              <span className={cls("inline-block h-2 w-3 rounded-sm", shade[i % shade.length])} />
              {s}
            </span>
          ))}
          {year && (
            <button type="button" onClick={() => setYear(null)} className="text-steel-700 hover:underline">
              Show whole record
            </button>
          )}
        </div>
      </div>
      <ol className="flex gap-1 overflow-x-auto pb-1" aria-label="Academic years">
        {groups.map((g) => {
          const last = g.rows[g.rows.length - 1];
          const selected = year === g.label;
          const moved = g.rows.length > 1 && new Set(g.rows.map((r) => r.school)).size > 1;
          return (
            <li key={g.label} className="min-w-[104px] flex-1">
              <button
                type="button"
                onClick={() => setYear(selected ? null : g.label)}
                aria-pressed={selected}
                className={cls(
                  "w-full rounded border px-2 py-1.5 text-left transition-colors",
                  selected ? "border-steel-700 bg-steel-50 ring-1 ring-steel-700" : "border-rule bg-white hover:border-steel-600",
                  year && !selected && "opacity-70",
                )}
              >
                <div className="flex gap-0.5">
                  {g.rows.map((r) => (
                    <span key={r.membership_id} className={cls("h-1.5 flex-1 rounded-sm", shade[schools.indexOf(r.school) % shade.length])} />
                  ))}
                </div>
                <div className="mt-1 text-xs font-semibold text-graphite-900">{g.label}</div>
                <div className="truncate text-[11px] text-graphite-700">
                  {last.year_group}
                  {last.class_name ? ` · ${last.class_name}` : ""}
                </div>
                <div className="flex justify-between text-[11px] text-graphite-500">
                  <span>{moved ? "School move" : last.school_type === "SECONDARY" ? "Secondary" : humanise(last.school_type)}</span>
                  <span className="num">{last.attendance_pct !== null && last.attendance_pct !== undefined ? fmtPct(last.attendance_pct, 0) : ""}</span>
                </div>
              </button>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

function YearInView({ journey, year }: { journey: Row; year: string }) {
  const rows = ((journey.timeline as Row[]) ?? []).filter((t) => t.academic_year === year);
  if (!rows.length) return null;
  return (
    <div className="mt-3 rounded-md border border-steel-100 bg-steel-50/60 p-3">
      <div className="mb-2 text-xs font-semibold text-steel-800">Viewing {year} — tabs below are filtered to this year where applicable</div>
      <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
        {rows.map((r) => (
          <div key={r.membership_id} className="rounded border border-rule bg-white p-3 text-sm">
            <div className="font-semibold">{r.school}</div>
            <div className="text-graphite-700">
              {r.year_group}
              {r.class_name ? `, class ${r.class_name}` : ""}
              {r.class_teacher ? ` · ${r.class_teacher}` : ""}
            </div>
            <div className="mt-1 text-xs text-graphite-500">
              {fmtDate(r.start_date)} – {r.end_date ? fmtDate(r.end_date) : "present"} · {humanise(r.placement_reason)} · {humanise(r.status)}
            </div>
            {r.details_restricted ? (
              <p className="mt-2 text-xs text-graphite-500">Details held by another school are restricted to the journey summary.</p>
            ) : (
              <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs">
                <span>Attendance <b className="num">{fmtPct(r.attendance_pct)}</b></span>
                <span>Assessments <b className="num">{r.assessment_count ?? 0}</b></span>
                <span>Reports <b className="num">{(r.reports ?? []).length}</b></span>
                <span>Exam results <b className="num">{(r.examinations ?? []).length}</b></span>
                <span>Achievements <b className="num">{(r.achievements ?? []).length}</b></span>
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

export function StudentProfile() {
  const { sid = "" } = useParams();
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const [year, setYear] = useState<string | null>(null);
  const [dialog, setDialog] = useState<"identity" | "placement" | "leaving" | null>(null);
  const student = useLoad<Row>(() => api.get(`/students/${sid}`), [sid]);
  const journey = useLoad<Row>(() => api.get(`/students/${sid}/journey`), [sid]);
  const act = useAction();

  useEffect(() => setYear(null), [sid]);

  if (student.error) return <ErrorNote error={student.status === 404 ? "This record does not exist or is outside your access scope." : student.error} />;
  if (!student.data) return <Loading />;
  const s = student.data;
  const id = s.identity;
  const reg = s.registration;
  const reload = () => {
    student.reload();
    journey.reload();
  };
  const ctx: ProfileCtx = { sid, student: s, journey: journey.data, year, setYear, reload };
  const name = `${id.preferred_name || id.legal_first_name} ${id.legal_surname}`;
  const active = reg.status === "ACTIVE";

  const tabs: { id: TabId; label: string; hidden?: boolean }[] = [
    { id: "overview", label: "Overview" },
    { id: "identity", label: "Identity" },
    { id: "enrolment", label: "Enrolment" },
    { id: "journey", label: "Educational journey" },
    { id: "attendance", label: "Attendance", hidden: !can("attendance.read") },
    { id: "academic", label: "Academic records", hidden: !can("academic.read") },
    { id: "reports", label: "Reports", hidden: !can("academic.read") },
    { id: "support", label: "Support records", hidden: !can("support.read") },
    { id: "guardians", label: "Parent and guardian contacts", hidden: !can("guardian.read") },
    { id: "transfers", label: "Transfers", hidden: !can("transfer.read") },
    { id: "documents", label: "Documents", hidden: !can("documents.read") },
    { id: "audit", label: "Audit history", hidden: !can("audit.read") },
  ];
  const tab = visibleTab(params.get("tab"), tabs);

  return (
    <div>
      <div className="mb-1 text-xs text-graphite-500">
        <Link to="/register" className="hover:underline">School Register</Link> › Student profile
      </div>
      <div className="flex flex-wrap items-start justify-between gap-4 border-b border-rule pb-4">
        <div className="flex items-start gap-4">
          <QrBadge sid={sid} />
          <div>
            <div className="text-[11px] font-semibold tracking-wide text-graphite-500 uppercase">Permanent Child ID</div>
            <ChildId id={s.child_id} large />
            <h1 className="mt-1 text-xl font-semibold text-graphite-900">
              {name} {s.is_demo && <DemoTag />}
            </h1>
            <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-graphite-700">
              <span>{reg.current_school ?? reg.last_school ?? "No current school"}</span>
              {reg.current_year_group && (
                <span>
                  {reg.current_year_group}
                  {reg.current_class ? ` · ${reg.current_class}` : ""}
                </span>
              )}
              <StatusPill value={reg.status} />
              <span className="text-graphite-500">
                Born {fmtDate(id.date_of_birth)} (age {id.age}) · first registered {fmtDate(reg.original_registration_date)}
              </span>
            </div>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          {can("student.update_identity") && <Button onClick={() => setDialog("identity")}>Update identity…</Button>}
          {can("enrolment.manage") && active && <Button onClick={() => setDialog("placement")}>Change class / year…</Button>}
          {can("transfer.initiate") && active && (
            <Link to={`/transfers?new=${sid}`} className="inline-flex h-8 items-center rounded border border-graphite-300 px-3 text-sm font-medium hover:bg-table-50">
              Initiate transfer…
            </Link>
          )}
          {can("leaving.manage") && active && <Button onClick={() => setDialog("leaving")}>Record leaving…</Button>}
          {can("reports.publish") && (
            <Button variant="primary" disabled={act.busy} onClick={() => act.run(() => download(`/students/${sid}/transcript.pdf`, undefined, `transcript-${s.child_id}.pdf`))}>
              Transcript (PDF)
            </Button>
          )}
        </div>
      </div>
      <ErrorNote error={act.error} />
      {reg.status === "MERGED" && <Notice tone="warning">This record was merged into another. Its Child ID is retired and permanently reserved.</Notice>}

      {journey.data && <Timeline journey={journey.data} year={year} setYear={setYear} />}
      {journey.data && year && <YearInView journey={journey.data} year={year} />}

      <div className="mt-4">
        <Tabs tabs={tabs} value={tab} onChange={(t) => setParams({ tab: t }, { replace: true })} />
        {tab === "overview" && <OverviewTab ctx={ctx} />}
        {tab === "identity" && <IdentityTab ctx={ctx} />}
        {tab === "enrolment" && <EnrolmentTab ctx={ctx} />}
        {tab === "journey" && <JourneyTab ctx={ctx} />}
        {tab === "attendance" && <AttendanceTab ctx={ctx} />}
        {tab === "academic" && <AcademicTab ctx={ctx} />}
        {tab === "reports" && <ReportsTab ctx={ctx} />}
        {tab === "support" && <SupportTab ctx={ctx} />}
        {tab === "guardians" && <GuardiansTab ctx={ctx} />}
        {tab === "transfers" && <TransfersTab ctx={ctx} />}
        {tab === "documents" && <DocumentsTab ctx={ctx} />}
        {tab === "audit" && <AuditTab ctx={ctx} />}
      </div>

      <IdentityEditDialog open={dialog === "identity"} onClose={() => setDialog(null)} ctx={ctx} />
      <PlacementDialog open={dialog === "placement"} onClose={() => setDialog(null)} ctx={ctx} />
      <LeavingDialog open={dialog === "leaving"} onClose={() => setDialog(null)} ctx={ctx} />
    </div>
  );
}
