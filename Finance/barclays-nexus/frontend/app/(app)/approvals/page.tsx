"use client";

import clsx from "clsx";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { ApprovalStatus, ApprovalTypePill, DecisionModal } from "@/components/approvals";
import { Button, Empty, ErrorBox, KeyValue, Loading, LockIcon, Modal, PageHeader, Pagination, Panel, Select } from "@/components/ui";
import { qs } from "@/lib/api";
import { dateTime, label, relative } from "@/lib/format";
import type { Approval, NexusEvent, Page } from "@/lib/types";
import { useApi } from "@/lib/useApi";

type Tab = "actionable" | "pending" | "all";
const PAGE_SIZE = 50;
const TABS: [Tab, string][] = [
  ["actionable", "Actionable by me"],
  ["pending", "All pending"],
  ["all", "All"],
];
const TYPES = ["RISK", "CREDIT", "LEGAL", "COMPLIANCE"] as const;
const isApprovalEvent = (e: NexusEvent) => e.aggregate_type === "approval";

function contextValue(v: unknown): React.ReactNode {
  if (v === null || v === undefined || v === "") return "—";
  return typeof v === "string" || typeof v === "number" || typeof v === "boolean" ? String(v) : JSON.stringify(v);
}

function ApprovalDetail({ reference, onClose, onDecide }: { reference: string; onClose: () => void; onDecide: (a: Approval, d: "APPROVE" | "REJECT") => void }) {
  const { data: a, error } = useApi<Approval>(`/api/v1/approvals/${reference}`, (e) => e.payload?.reference === reference);
  return (
    <Modal
      open
      onClose={onClose}
      width={680}
      title={a ? `${label(a.approval_type)} approval ${a.reference}` : reference}
      footer={
        a?.can_decide ? (
          <>
            <Button variant="danger" onClick={() => onDecide(a, "REJECT")}>
              Reject
            </Button>
            <Button variant="approve" onClick={() => onDecide(a, "APPROVE")}>
              Approve
            </Button>
          </>
        ) : (
          <Button onClick={onClose}>Close</Button>
        )
      }
    >
      <ErrorBox error={error} />
      {!a && !error && <Loading />}
      {a && (
        <>
          <div className="flex items-center gap-2">
            <ApprovalTypePill type={a.approval_type} />
            <ApprovalStatus a={a} />
            <Link href={`/transactions/${a.subject_ref}`} className="nx-link ml-auto font-mono text-[12px]">
              {a.subject_ref} · v{a.subject_version} →
            </Link>
          </div>
          <div className="text-[14px] text-white">{a.summary}</div>
          <KeyValue
            cols={3}
            items={[
              ["Requested by", a.requested_by_name ?? "—"],
              ["Requested", dateTime(a.requested_at)],
              ["Due", dateTime(a.due_by)],
              ["Decided by", a.decided_by_name ?? "—"],
              ["Decided", dateTime(a.decided_at)],
              ["Closed reason", a.closed_reason ?? "—"],
            ]}
          />
          {a.decision_comment && <div className="border-l-2 border-line-2 pl-2.5 text-fog">“{a.decision_comment}”</div>}
          {Object.keys(a.context).length > 0 && (
            <div className="rounded border border-line bg-panel-2 px-3 py-2.5">
              <div className="nx-label mb-2">Snapshot at request (v{a.subject_version})</div>
              <KeyValue cols={3} items={Object.entries(a.context).map(([k, v]) => [label(k), contextValue(v)])} />
            </div>
          )}
          {a.status === "PENDING" && !a.can_decide && a.blockers.length > 0 && (
            <div className="rounded border border-line-2 bg-panel-3 px-3 py-2 text-[12px] text-steel">
              <div className="mb-0.5 font-medium text-fog">
                <LockIcon className="mr-1" />
                You cannot decide this approval
              </div>
              <ul className="list-disc pl-5">
                {a.blockers.map((b) => (
                  <li key={b}>{b}</li>
                ))}
              </ul>
            </div>
          )}
        </>
      )}
    </Modal>
  );
}

function ApprovalsQueue() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const rawTab = params.get("tab");
  const tab: Tab = rawTab === "all" || rawTab === "pending" ? rawTab : params.get("status") === "PENDING" ? "pending" : "actionable";
  const type = params.get("type") ?? "";
  const openRef = params.get("ref");
  const page = Math.max(1, Number(params.get("page")) || 1);
  const [deciding, setDeciding] = useState<{ a: Approval; d: "APPROVE" | "REJECT" } | null>(null);
  const [flash, setFlash] = useState<string | null>(null);

  const go = (patch: Record<string, string | null>) =>
    router.replace(`${pathname}${qs({ tab: tab === "actionable" ? null : tab, type, ref: null, page: null, ...patch })}`, { scroll: false });

  const apiPath = `/api/v1/approvals${qs({
    actionable: tab === "actionable",
    status: tab === "pending" ? "PENDING" : null,
    approval_type: type || null,
    page,
    page_size: PAGE_SIZE,
  })}`;
  const list = useApi<Page<Approval>>(apiPath, isApprovalEvent);
  const { error, loading, refetch } = list;
  const data = list.data?.items;
  const counts = useApi<Page<Approval>>("/api/v1/approvals?actionable=true&page_size=1", isApprovalEvent);
  const actionableCount = counts.data?.total;

  return (
    <div>
      <PageHeader
        eyebrow="Records"
        title="Approvals"
        subtitle="Maker-checker approvals bound to a transaction version. Segregation of duties is enforced by the API; you cannot approve your own request."
      />
      {flash && (
        <div className="mb-3 flex items-center justify-between rounded border border-up/50 bg-up/10 px-3 py-2 text-[#9be3bd]" role="status">
          {flash}
          <button className="text-steel hover:text-white" onClick={() => setFlash(null)} aria-label="Dismiss">
            ✕
          </button>
        </div>
      )}
      <Panel bodyClassName="p-0">
        <div className="flex items-center gap-1 border-b border-line px-2.5 pt-2">
          {TABS.map(([key, text]) => (
            <button
              key={key}
              onClick={() => go({ tab: key === "actionable" ? null : key })}
              className={clsx(
                "-mb-px border-b-2 px-3 py-2 text-[12.5px] font-medium",
                tab === key ? "border-brand text-white" : "border-transparent text-steel hover:text-fog",
              )}
            >
              {text}
              {key === "actionable" && actionableCount !== undefined && (
                <span className={clsx("nx-num ml-1.5 rounded-sm px-1.5 text-[10.5px]", actionableCount > 0 ? "bg-brand text-ink-950" : "bg-panel-3 text-steel")}>
                  {actionableCount}
                </span>
              )}
            </button>
          ))}
          <div className="ml-auto flex items-center gap-2 pb-1.5">
            <Select value={type} onChange={(e) => go({ type: e.target.value || null })} className="w-[150px]" aria-label="Approval type">
              <option value="">All types</option>
              {TYPES.map((t) => (
                <option key={t} value={t}>
                  {label(t)}
                </option>
              ))}
            </Select>
          </div>
        </div>
        <ErrorBox error={error} className="m-3" />
        {loading && !data ? (
          <Loading />
        ) : !data || data.length === 0 ? (
          <Empty>{tab === "actionable" ? "Nothing is waiting for your decision." : "No approvals match."}</Empty>
        ) : (
          <div className={clsx("overflow-x-auto", loading && "opacity-60")}>
            <table className="nx-table">
              <thead>
                <tr>
                  <th>Reference</th>
                  <th>Type</th>
                  <th>Subject</th>
                  <th>Requested by</th>
                  <th>Requested</th>
                  <th>Due</th>
                  <th>Status</th>
                  <th className="text-right">Decision</th>
                </tr>
              </thead>
              <tbody>
                {data.map((a) => {
                  const late = a.status === "PENDING" && a.overdue;
                  return (
                    <tr key={a.id} className={clsx("nx-click", late && "bg-down/[0.06]")} onClick={() => go({ ref: a.reference })}>
                      <td className={clsx("whitespace-nowrap font-mono text-[12px] text-brand", late && "border-l-2 border-l-down")}>{a.reference}</td>
                      <td>
                        <ApprovalTypePill type={a.approval_type} />
                      </td>
                      <td className="max-w-[300px]">
                        <div className="truncate text-white" title={a.summary}>
                          {a.summary}
                        </div>
                        <div className="text-[11.5px] text-steel">
                          <Link href={`/transactions/${a.subject_ref}`} onClick={(e) => e.stopPropagation()} className="font-mono hover:text-brand">
                            {a.subject_ref}
                          </Link>{" "}
                          · v{a.subject_version}
                        </div>
                      </td>
                      <td className="whitespace-nowrap">{a.requested_by_name ?? "—"}</td>
                      <td className="whitespace-nowrap text-steel" title={dateTime(a.requested_at)}>
                        {relative(a.requested_at)}
                      </td>
                      <td className={clsx("nx-num whitespace-nowrap", late ? "font-semibold text-down" : "text-steel")}>{a.status === "PENDING" ? dateTime(a.due_by) : "—"}</td>
                      <td>
                        <ApprovalStatus a={a} />
                        {a.decided_by_name && <div className="mt-0.5 text-[11px] text-steel-2">{a.decided_by_name}</div>}
                      </td>
                      <td className="whitespace-nowrap text-right" onClick={(e) => e.stopPropagation()}>
                        {a.can_decide ? (
                          <span className="inline-flex gap-1.5">
                            <Button size="sm" variant="approve" onClick={() => setDeciding({ a, d: "APPROVE" })}>
                              Approve
                            </Button>
                            <Button size="sm" variant="danger" onClick={() => setDeciding({ a, d: "REJECT" })}>
                              Reject
                            </Button>
                          </span>
                        ) : a.status === "PENDING" ? (
                          <span className="text-[11.5px] text-steel-2" title={a.blockers.join("\n")}>
                            <LockIcon className="mr-1" />
                            {a.blockers[0]?.startsWith("Requires permission") ? "Other role" : a.blockers.length ? "Not permitted" : "—"}
                          </span>
                        ) : (
                          <span className="text-steel-2">—</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        {list.data && list.data.total > 0 && (
          <Pagination page={list.data.page} pageSize={list.data.page_size} total={list.data.total} onPage={(p) => go({ page: String(p) })} />
        )}
      </Panel>

      {openRef && !deciding && <ApprovalDetail reference={openRef} onClose={() => go({ ref: null })} onDecide={(a, d) => setDeciding({ a, d })} />}
      {deciding && (
        <DecisionModal
          approval={deciding.a}
          decision={deciding.d}
          onClose={() => setDeciding(null)}
          onDone={(u) => {
            setDeciding(null);
            setFlash(`${u.reference} ${u.status === "APPROVED" ? "approved" : "rejected"} — ${u.subject_ref} v${u.subject_version}.`);
            refetch();
            counts.refetch();
          }}
        />
      )}
    </div>
  );
}

export default function ApprovalsPage() {
  return (
    <Suspense fallback={<Loading />}>
      <ApprovalsQueue />
    </Suspense>
  );
}
