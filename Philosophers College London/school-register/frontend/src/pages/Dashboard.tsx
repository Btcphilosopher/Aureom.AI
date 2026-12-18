import { Link } from "react-router-dom";
import { api, type Row } from "../api/client";
import { ChartFrame, HBarChart, LineChart, SimpleTable, StatTile } from "../charts/charts";
import { DataTable } from "../components/DataTable";
import { Card, ErrorNote, Grid, Loading, PageHeader } from "../components/ui";
import { useAuth } from "../lib/auth";
import { fmtDate, fmtDateTime, fmtNum, fmtPct, humanise } from "../lib/format";
import { useLoad } from "../lib/hooks";

export function Dashboard() {
  const { institutionId, me } = useAuth();
  const d = useLoad<Row>(() => api.get("/dashboard", { institution_id: institutionId || undefined }), [institutionId]);
  const scopeName = institutionId ? me?.institutions.find((i) => i.id === institutionId)?.name : me?.global_scope ? "All institutions" : "My institutions";

  if (d.error) return <ErrorNote error={d.error} />;
  if (!d.data) return <Loading />;
  const x = d.data;
  const today = x.attendance_today?.possible_sessions ? x.attendance_today : x.attendance_last_recorded_day;
  const trend = (x.attendance_trend as Row[]).map((w) => ({ label: fmtDate(w.week).replace(/ \d{4}$/, ""), value: w.attendance_pct, detail: `Week of ${fmtDate(w.week)} · ${fmtNum(w.possible_sessions)} sessions` }));
  const byYg = (x.pupils_by_year_group as Row[]).map((r) => ({ label: r.year_group, value: r.count }));

  return (
    <div>
      <PageHeader title="Dashboard" subtitle={`${scopeName} · current academic year`} />
      <Grid cols={4}>
        <StatTile label="Total active pupils" value={fmtNum(x.total_active_pupils)} sub="On roll today" to="/register" />
        <StatTile label="New admissions" value={fmtNum(x.new_admissions_30d)} sub={`Last 30 days · ${x.pending_admissions} applications pending`} to="/admissions" />
        <StatTile
          label={x.attendance_today?.possible_sessions ? "Attendance today" : "Attendance, last recorded day"}
          value={fmtPct(today?.attendance_pct)}
          sub={`Year to date ${fmtPct(x.attendance_year_to_date?.attendance_pct)}`}
          tone={today?.attendance_pct !== undefined && today.attendance_pct < 90 ? "warning" : undefined}
          to="/attendance"
        />
        <StatTile label="Pending transfers" value={fmtNum(x.pending_transfers)} sub={`${x.open_identity_reconciliations} identity reviews open`} tone={x.open_identity_reconciliations ? "warning" : undefined} to="/transfers" />
      </Grid>

      <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-5">
        <div className="xl:col-span-3">
          <ChartFrame
            title="Attendance overview"
            subtitle="Weekly attendance this academic year, % of possible sessions"
            table={<SimpleTable head={["Week", "Attendance %", "Sessions"]} rows={(x.attendance_trend as Row[]).map((w) => [fmtDate(w.week), w.attendance_pct, w.possible_sessions])} />}
          >
            <LineChart data={trend} format={(v) => `${v.toFixed(0)}%`} reference={{ value: 90, label: "Review threshold" }} yMax={100} />
          </ChartFrame>
        </div>
        <div className="xl:col-span-2">
          <ChartFrame title="Pupils by year group" subtitle="Active pupils" table={<SimpleTable head={["Year group", "Pupils"]} rows={byYg.map((r) => [r.label, r.value])} />}>
            <HBarChart data={byYg} unit="pupils" />
          </ChartFrame>
        </div>
      </div>

      <div className="mt-4 grid grid-cols-1 gap-4 xl:grid-cols-3">
        <Card title="Upcoming progression" actions={<Link to="/academic-years" className="text-xs text-steel-700 hover:underline">Academic years →</Link>}>
          {(x.upcoming_progression as Row[]).length === 0 ? (
            <p className="text-sm text-graphite-500">No academic years ending soon.</p>
          ) : (
            <ul className="divide-y divide-table-100 text-sm">
              {(x.upcoming_progression as Row[]).map((p) => (
                <li key={p.school + p.academic_year} className="flex justify-between py-1.5">
                  <span>
                    {p.school} <span className="text-graphite-500">· {p.academic_year}</span>
                  </span>
                  <span className="num text-graphite-500">{p.days_remaining} days</span>
                </li>
              ))}
            </ul>
          )}
          {(x.progression_runs_open as Row[]).length > 0 && <p className="mt-2 text-xs text-amber-700">▲ {(x.progression_runs_open as Row[]).length} progression run(s) awaiting approval</p>}
        </Card>
        <Card title="Incomplete student records" actions={<Link to="/reports?tab=quality" className="text-xs text-steel-700 hover:underline">Review →</Link>}>
          <div className="text-[28px] font-semibold">{fmtNum(x.incomplete_records)}</div>
          <p className="text-sm text-graphite-500">active pupils with missing administrative fields (e.g. guardian contact, consent decisions).</p>
        </Card>
        <Card title="Attendance today">
          <ul className="space-y-1 text-sm">
            <li className="flex justify-between"><span>Possible sessions</span><span className="num">{fmtNum(today?.possible_sessions)}</span></li>
            <li className="flex justify-between"><span>Authorised absences</span><span className="num">{fmtNum(today?.authorised_absences)}</span></li>
            <li className="flex justify-between"><span>Unauthorised absences</span><span className="num">{fmtNum(today?.unauthorised_absences)}</span></li>
            <li className="flex justify-between"><span>Late</span><span className="num">{fmtNum(today?.late)}</span></li>
          </ul>
        </Card>
      </div>

      <div className="mt-4">
        <Card title="Recent administrative activity" padded={false}>
          <DataTable
            dense
            rows={x.recent_activity as Row[]}
            rowKey={(_, i) => String(i)}
            columns={[
              { key: "occurred_at", header: "When", render: (r) => fmtDateTime(r.occurred_at) },
              { key: "user", header: "By", render: (r) => r.user ?? humanise(r.actor_type) },
              { key: "action", header: "Action", render: (r) => <code className="text-xs">{r.action}</code> },
              { key: "entity_type", header: "Record", render: (r) => humanise(r.entity_type) },
            ]}
          />
        </Card>
      </div>
    </div>
  );
}
