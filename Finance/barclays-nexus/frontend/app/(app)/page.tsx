"use client";

import clsx from "clsx";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { MonthlyChart, StageBars } from "@/components/charts";
import { useSession } from "@/components/session";
import { Empty, ErrorBox, Kpi, Loading, PageHeader, Panel, Pill, StagePill } from "@/components/ui";
import { isDomainEvent } from "@/lib/events";
import { compactMoney, date, dateTime, label, money, PIPELINE_STAGES, relative } from "@/lib/format";
import type { DashboardAlert, ExecutiveDashboard } from "@/lib/types";
import { useApi } from "@/lib/useApi";

const GBP_NOTE = "GBP eq. · synthetic reference rates";

const ALERT_TONE: Record<DashboardAlert["severity"], { dot: string; text: string }> = {
  CRITICAL: { dot: "bg-down", text: "text-[#f0a4a7]" },
  WARNING: { dot: "bg-warn", text: "text-[#f1cd85]" },
  ACTION: { dot: "bg-brand", text: "text-brand" },
  INFO: { dot: "bg-steel", text: "text-fog" },
};

function Dashboard() {
  const { me } = useSession();
  const { data: d, error, loading } = useApi<ExecutiveDashboard>("/api/v1/dashboard/executive", isDomainEvent);

  if (error && !d) return <ErrorBox error={error} />;
  if (loading && !d) return <Loading label="Loading dashboard" />;
  if (!d) return null;
  const k = d.kpis;

  return (
    <div className="space-y-3.5">
      <PageHeader
        eyebrow="Overview"
        title="Executive Dashboard"
        subtitle={
          <>
            Aggregates over the transactions and clients visible to {me.full_name}. As of {dateTime(d.as_of)} London.
          </>
        }
        actions={<Pill tone="warn">{d.data_mode} data</Pill>}
      />

      <div className="grid grid-cols-6 gap-3">
        <Kpi
          label="Pipeline notional"
          value={compactMoney(k.pipeline_notional_gbp)}
          sub={<>{k.pipeline_count} pre-trade transactions<span className="block text-steel-2">{GBP_NOTE}</span></>}
          href={`/transactions?${PIPELINE_STAGES.map((s) => `stage=${s}`).join("&")}`}
        />
        <Kpi
          label="Live notional"
          value={compactMoney(k.live_notional_gbp)}
          sub={<>{k.live_count} live transactions<span className="block text-steel-2">{GBP_NOTE}</span></>}
          href="/transactions?stage=LIVE"
        />
        <Kpi label="Active clients" value={<>{k.clients_active}<span className="text-[14px] text-steel"> / {k.clients_total}</span></>} sub={<>{k.clients_onboarding} onboarding · {k.active_counterparties} with live trades</>} href="/clients" />
        <Kpi
          label="Pending approvals"
          value={k.pending_approvals}
          tone={k.overdue_approvals > 0 ? "warn" : undefined}
          sub={
            <>
              <span className={k.overdue_approvals > 0 ? "text-warn" : undefined}>{k.overdue_approvals} overdue</span> · {k.my_actionable_approvals} actionable by you
            </>
          }
          href="/approvals"
        />
        <Kpi label="Est. pipeline revenue" value={compactMoney(k.estimated_pipeline_revenue_gbp)} sub={<>Estimate — not realised P&amp;L<span className="block text-steel-2">{GBP_NOTE}</span></>} />
        <Kpi label="Est. live revenue" value={compactMoney(k.estimated_live_revenue_gbp)} sub={<>Estimate — not realised P&amp;L<span className="block text-steel-2">{GBP_NOTE}</span></>} />
      </div>

      <div className="grid grid-cols-12 gap-3.5">
        <Panel className="col-span-7" title="Pipeline by stage" note={`Pre-trade transactions; notional in ${GBP_NOTE}. Select a stage to open it.`}>
          <StageBars rows={d.pipeline_by_stage.filter((r) => PIPELINE_STAGES.includes(r.stage))} />
          <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 border-t border-line pt-2.5 text-[12px] text-steel">
            <span className="nx-label self-center">Post-trade</span>
            {d.pipeline_by_stage
              .filter((r) => !PIPELINE_STAGES.includes(r.stage))
              .map((r) => (
                <Link key={r.stage} href={`/transactions?stage=${r.stage}`} className="hover:text-white">
                  {label(r.stage)} <span className="nx-num text-fog">{r.count}</span>
                  <span className="nx-num text-steel-2"> · {compactMoney(r.notional_gbp)}</span>
                </Link>
              ))}
          </div>
        </Panel>
        <Panel className="col-span-5" title="Alerts" note="Derived from transaction, client and approval records" bodyClassName="p-0">
          {d.alerts.length === 0 ? (
            <Empty>No alerts.</Empty>
          ) : (
            <ul className="max-h-[262px] divide-y divide-line/70 overflow-y-auto">
              {d.alerts.map((a, i) => {
                const tone = ALERT_TONE[a.severity];
                const body = (
                  <div className="flex gap-2.5 px-3.5 py-2">
                    <span className={clsx("mt-[5px] h-2 w-2 shrink-0 rounded-full", tone.dot)} />
                    <div className="min-w-0">
                      <div className={clsx("truncate font-medium", tone.text)}>
                        <span className="sr-only">{a.severity}: </span>
                        {a.title}
                      </div>
                      <div className="truncate text-[11.5px] text-steel">{a.detail}</div>
                    </div>
                    <span className="ml-auto shrink-0 pt-0.5 text-[10px] uppercase tracking-wider text-steel-2">{a.severity}</span>
                  </div>
                );
                return <li key={`${a.code}-${i}`}>{a.link ? <Link href={a.link} className="block hover:bg-panel-2">{body}</Link> : body}</li>;
              })}
            </ul>
          )}
        </Panel>
      </div>

      <div className="grid grid-cols-12 gap-3.5">
        <Panel className="col-span-7" title="Originated vs executed, by month" note="Transaction counts over the last 12 months; executed GBP eq. in the tooltip">
          <MonthlyChart rows={d.monthly} />
        </Panel>
        <Panel
          className="col-span-5"
          title="Approval queue"
          note={Object.entries(d.approvals_by_type).map(([t, n]) => `${label(t)} ${n}`).join(" · ") || "No pending approvals"}
          actions={<Link href="/approvals" className="nx-link text-[12px]">Open queue</Link>}
          bodyClassName="p-0"
        >
          {d.approval_queue.length === 0 ? (
            <Empty>No pending approvals.</Empty>
          ) : (
            <table className="nx-table">
              <thead>
                <tr>
                  <th>Ref</th>
                  <th>Type</th>
                  <th>Subject</th>
                  <th className="text-right">Age</th>
                </tr>
              </thead>
              <tbody>
                {d.approval_queue.slice(0, 7).map((a) => (
                  <tr key={a.id} className={clsx(a.overdue && "bg-down/5")}>
                    <td>
                      <Link href={`/approvals?ref=${a.reference}`} className="nx-link whitespace-nowrap font-mono text-[12px]">
                        {a.reference}
                      </Link>
                    </td>
                    <td>
                      <Pill tone={a.actionable ? "brand" : "neutral"} title={a.actionable ? "You can decide this approval" : undefined}>
                        {a.approval_type}
                      </Pill>
                    </td>
                    <td className="max-w-[200px] truncate" title={a.summary}>
                      <Link href={`/transactions/${a.subject_ref}`} className="hover:text-white">
                        {a.summary}
                      </Link>
                    </td>
                    <td className={clsx("nx-num whitespace-nowrap text-right", a.overdue ? "font-semibold text-down" : "text-steel")}>
                      {a.age_hours}h{a.overdue ? " · late" : ""}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Panel>
      </div>

      <div className="grid grid-cols-12 gap-3.5">
        <Panel className="col-span-4" title="By product family" note={GBP_NOTE} bodyClassName="p-0">
          <table className="nx-table">
            <thead>
              <tr>
                <th>Family</th>
                <th className="text-right">Deals</th>
                <th className="text-right">Pipeline</th>
                <th className="text-right">Live</th>
              </tr>
            </thead>
            <tbody>
              {d.by_product_family.map((r) => (
                <tr key={r.product_family}>
                  <td>{label(r.product_family)}</td>
                  <td className="nx-num text-right">{r.count}</td>
                  <td className="nx-num text-right">{compactMoney(r.pipeline_gbp)}</td>
                  <td className="nx-num text-right">{compactMoney(r.live_gbp)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
        <Panel className="col-span-4" title="Upcoming maturities" note="Live transactions, next 12 months" bodyClassName="p-0">
          {d.upcoming_maturities.length === 0 ? (
            <Empty>No live transactions mature in the next 12 months.</Empty>
          ) : (
            <table className="nx-table">
              <thead>
                <tr>
                  <th>Transaction</th>
                  <th className="text-right">Notional</th>
                  <th className="text-right">Matures</th>
                </tr>
              </thead>
              <tbody>
                {d.upcoming_maturities.slice(0, 8).map((m) => (
                  <tr key={m.reference}>
                    <td className="max-w-[170px]">
                      <Link href={`/transactions/${m.reference}`} className="block hover:text-white" title={`${m.title} — ${m.client}`}>
                        <span className="block truncate">{m.title}</span>
                        <span className="block truncate text-[11px] text-steel">
                          <span className="font-mono text-brand">{m.reference}</span>
                        </span>
                      </Link>
                    </td>
                    <td className="nx-num whitespace-nowrap text-right">
                      {m.currency} {compactMoney(m.notional, "")}
                    </td>
                    <td className="nx-num whitespace-nowrap text-right">
                      {date(m.maturity_date)}
                      <span className={clsx("block text-[11px]", m.days <= 30 ? "text-warn" : "text-steel-2")}>in {m.days}d</span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Panel>
        <Panel className="col-span-4" title="Recent activity" bodyClassName="p-0">
          {d.recent_activity.length === 0 ? (
            <Empty>No activity yet.</Empty>
          ) : (
            <ul className="max-h-[300px] divide-y divide-line/70 overflow-y-auto">
              {d.recent_activity.map((e, i) => (
                <li key={`${e.reference}-${i}`}>
                  <Link href={`/transactions/${e.reference}`} className="block px-3.5 py-2 hover:bg-panel-2">
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-[11.5px] text-brand">{e.reference}</span>
                      {e.to_stage && <StagePill stage={e.to_stage} />}
                      <span className="ml-auto shrink-0 text-[11px] text-steel-2">{relative(e.occurred_at)}</span>
                    </div>
                    <div className="mt-0.5 truncate text-[12.5px] text-fog">{e.summary}</div>
                    <div className="truncate text-[11px] text-steel-2">
                      {e.title}
                      {e.actor ? ` · ${e.actor}` : ""}
                    </div>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </Panel>
      </div>

      <div className="grid grid-cols-12 gap-3.5">
        <Panel className="col-span-8" title="Not yet available" note="These panels need modules that are not built yet. No figures are shown until real data exists.">
          <div className="grid grid-cols-2 gap-2">
            {d.unavailable.map((u) => (
              <div key={u.panel} className="flex items-center justify-between rounded border border-dashed border-line-2 px-3 py-2.5">
                <div>
                  <div className="text-fog">{u.panel}</div>
                  <div className="text-[11px] text-steel-2">{u.module}</div>
                </div>
                <span className="rounded-sm border border-line-2 px-1.5 text-[10px] font-semibold tracking-wider text-steel-2">Phase {u.phase}</span>
              </div>
            ))}
          </div>
        </Panel>
        <Panel className="col-span-4" title="Reference data">
          <div className="space-y-2 text-[12px] text-steel">
            <p>{d.fx_reference.note}</p>
            <p>
              FX reference set: <span className="text-fog">{d.fx_reference.source ?? "—"}</span>, as of{" "}
              <span className="nx-num text-fog">{date(d.fx_reference.as_of)}</span>.
            </p>
            <p>{d.revenue_note}</p>
            <p className="text-steel-2">
              Totals are exact sums of record values: pipeline GBP eq. {money(k.pipeline_notional_gbp)}, live GBP eq. {money(k.live_notional_gbp)}.
            </p>
          </div>
        </Panel>
      </div>
    </div>
  );
}

export default function HomePage() {
  const { can, landing } = useSession();
  const router = useRouter();
  const allowed = can("dashboard.view");

  useEffect(() => {
    if (!allowed && landing !== "/") router.replace(landing);
  }, [allowed, landing, router]);

  if (!allowed) {
    return landing === "/" ? <Empty>No workspaces are assigned to your roles. Contact an administrator.</Empty> : <Loading label="Opening your workspace" />;
  }
  return <Dashboard />;
}
