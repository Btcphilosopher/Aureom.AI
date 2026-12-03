"use client";

import clsx from "clsx";
import { Fragment, useEffect, useState } from "react";

import { useSession } from "@/components/session";
import { Button, Empty, ErrorBox, Input, Loading, PageHeader, Pagination, Panel, Select, StatusPill } from "@/components/ui";
import { api, qs } from "@/lib/api";
import { dateTime } from "@/lib/format";
import type { AuditEvent, AuditVerify, Page } from "@/lib/types";
import { useApi, useMutation } from "@/lib/useApi";

const PAGE_SIZE = 50;

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

export default function AuditPage() {
  const { can } = useSession();
  const [filters, setFilters] = useState({ action: "", actor: "", resource_ref: "", outcome: "" });
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<number | null>(null);
  const [verify, setVerify] = useState<AuditVerify | null>(null);
  const vm = useMutation();
  const f = useDebounced(filters, 300);

  const { data, error, loading } = useApi<Page<AuditEvent>>(
    can("audit.read") ? `/api/v1/audit/events${qs({ ...f, page, page_size: PAGE_SIZE })}` : null,
  );
  const set = (k: keyof typeof filters) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => {
    setFilters((s) => ({ ...s, [k]: e.target.value }));
    setPage(1);
  };

  if (!can("audit.read")) return <Empty>The audit log requires audit.read.</Empty>;

  const runVerify = () => vm.run(async () => setVerify(await api<AuditVerify>("/api/v1/audit/verify", { method: "POST" })));

  return (
    <div>
      <PageHeader
        eyebrow="Records"
        title="Audit Log"
        subtitle="Append-only, hash-chained record of every security-relevant action, including denied attempts."
        actions={
          can("audit.verify") && (
            <Button onClick={() => void runVerify()} disabled={vm.pending}>
              {vm.pending ? "Verifying…" : "Verify chain"}
            </Button>
          )
        }
      />
      <ErrorBox error={vm.error} className="mb-3" />
      {verify && (
        <div
          role="status"
          className={clsx(
            "mb-3 rounded border px-3.5 py-2.5",
            verify.valid ? "border-up/50 bg-up/10 text-[#9be3bd]" : "border-down/60 bg-down/10 text-[#f3b9bb]",
          )}
        >
          <div className="font-semibold">
            {verify.valid ? "Chain intact" : "Chain verification FAILED"} — {verify.events_checked.toLocaleString("en-GB")} events checked at {dateTime(verify.verified_at)}
          </div>
          <div className="mt-0.5 font-mono text-[11px] opacity-80">head {verify.head_hash}</div>
          {!verify.valid && (
            <div className="mt-1 text-[12px]">
              First invalid event #{verify.first_invalid_id}: {verify.problem}
            </div>
          )}
        </div>
      )}
      <Panel bodyClassName="p-0">
        <div className="flex flex-wrap items-center gap-2 border-b border-line px-3.5 py-3">
          <Input placeholder="Action, e.g. transaction.stage_changed" value={filters.action} onChange={set("action")} className="w-[260px]" aria-label="Action" />
          <Input placeholder="Actor username" value={filters.actor} onChange={set("actor")} className="w-[170px]" aria-label="Actor" />
          <Input placeholder="Resource ref, e.g. NTX-2026-000027" value={filters.resource_ref} onChange={set("resource_ref")} className="w-[240px]" aria-label="Resource reference" />
          <Select value={filters.outcome} onChange={set("outcome")} className="w-[140px]" aria-label="Outcome">
            <option value="">All outcomes</option>
            <option value="SUCCESS">Success</option>
            <option value="DENIED">Denied</option>
            <option value="FAILURE">Failure</option>
          </Select>
          <span className="nx-num ml-auto text-[12px] text-steel">{data ? `${data.total.toLocaleString("en-GB")} events` : ""}</span>
        </div>
        <ErrorBox error={error} className="m-3" />
        {loading && !data ? (
          <Loading />
        ) : !data || data.items.length === 0 ? (
          <Empty>No audit events match.</Empty>
        ) : (
          <div className={clsx("overflow-x-auto", loading && "opacity-60")}>
            <table className="nx-table">
              <thead>
                <tr>
                  <th className="text-right">#</th>
                  <th>Time (London)</th>
                  <th>Actor</th>
                  <th>Action</th>
                  <th>Resource</th>
                  <th>Outcome</th>
                  <th>IP</th>
                  <th>Hash</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((e) => (
                  <Fragment key={e.id}>
                    <tr
                      className={clsx("nx-click", e.outcome === "DENIED" && "bg-warn/[0.05]", e.outcome === "FAILURE" && "bg-down/[0.06]")}
                      onClick={() => setOpen(open === e.id ? null : e.id)}
                      aria-expanded={open === e.id}
                    >
                      <td className="nx-num text-right text-steel-2">{e.id}</td>
                      <td className="nx-num whitespace-nowrap">{dateTime(e.occurred_at)}</td>
                      <td className="whitespace-nowrap font-mono text-[12px]">{e.actor_username ?? <span className="text-steel-2">system</span>}</td>
                      <td className="whitespace-nowrap font-mono text-[12px] text-white">{e.action}</td>
                      <td className="whitespace-nowrap">
                        <span className="text-steel">{e.resource_type}</span> {e.resource_ref && <span className="font-mono text-[12px] text-brand">{e.resource_ref}</span>}
                      </td>
                      <td>
                        <StatusPill value={e.outcome} />
                      </td>
                      <td className="font-mono text-[11.5px] text-steel">{e.ip ?? "—"}</td>
                      <td className="font-mono text-[11px] text-steel-2" title={e.hash}>
                        {e.hash.slice(0, 12)}… <span className="text-steel">{open === e.id ? "▴" : "▾"}</span>
                      </td>
                    </tr>
                    {open === e.id && (
                      <tr className="bg-ink-900 hover:bg-ink-900">
                        <td />
                        <td colSpan={7} className="py-2.5">
                          <div className="grid grid-cols-[1fr_360px] gap-4">
                            <pre className="max-h-[260px] overflow-auto rounded border border-line bg-ink-950 p-2.5 font-mono text-[11.5px] leading-relaxed text-fog">
                              {JSON.stringify(e.details, null, 2)}
                            </pre>
                            <dl className="space-y-1.5 text-[11.5px]">
                              <dt className="nx-label">Request id</dt>
                              <dd className="font-mono text-fog">{e.request_id ?? "—"}</dd>
                              <dt className="nx-label">Resource id</dt>
                              <dd className="break-all font-mono text-fog">{e.resource_id ?? "—"}</dd>
                              <dt className="nx-label">Hash</dt>
                              <dd className="break-all font-mono text-fog">{e.hash}</dd>
                              <dt className="nx-label">Previous hash</dt>
                              <dd className="break-all font-mono text-steel">{e.prev_hash}</dd>
                            </dl>
                          </div>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {data && data.total > 0 && <Pagination page={data.page} pageSize={data.page_size} total={data.total} onPage={setPage} />}
      </Panel>
    </div>
  );
}
