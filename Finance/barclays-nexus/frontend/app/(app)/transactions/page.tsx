"use client";

import clsx from "clsx";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { useSession } from "@/components/session";
import { ButtonLink, ErrorBox, Input, Loading, PageHeader, Pagination, Panel, Select, StagePill } from "@/components/ui";
import { qs } from "@/lib/api";
import { ALL_STAGES, compact, date, daysSince, label, PRODUCT_FAMILIES, relative } from "@/lib/format";
import type { Page, TransactionSummary } from "@/lib/types";
import { useApi } from "@/lib/useApi";

const PAGE_SIZE = 50;
const SORTS: [string, string][] = [
  ["-updated_at", "Last updated"],
  ["-created_at", "Newest"],
  ["-notional", "Notional (high → low)"],
  ["maturity_date", "Maturity (soonest)"],
  ["reference", "Reference"],
  ["stage", "Stage"],
];

function TransactionsGrid() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const { can } = useSession();

  const stages = params.getAll("stage").filter((s) => ALL_STAGES.includes(s));
  const family = params.get("product_family") ?? "";
  const mine = params.get("mine") === "true";
  // Set by the dashboard's STALE_PIPELINE alert: pre-trade records idle for 21+ days (rule lives in the API).
  const stale = params.get("stale") === "1" || params.get("stale") === "true";
  const sort = params.get("sort") ?? "-updated_at";
  const page = Math.max(1, Number(params.get("page") ?? 1) || 1);
  const q = params.get("q") ?? "";
  const [qInput, setQInput] = useState(q);

  const update = (patch: Record<string, string | string[] | boolean | number | null>) => {
    const next = {
      q,
      stage: stages,
      product_family: family,
      mine,
      stale: stale ? "1" : null,
      sort: sort === "-updated_at" ? null : sort,
      page: null as number | null,
      ...patch,
    };
    router.replace(`${pathname}${qs(next as Record<string, string | string[] | boolean | number | null>)}`, { scroll: false });
  };

  // Debounce the free-text filter into the URL.
  useEffect(() => {
    if (qInput === q) return;
    const t = setTimeout(() => update({ q: qInput }), 300);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [qInput]);

  const path = `/api/v1/transactions${qs({ q, stage: stages, product_family: family, mine, stale, sort, page, page_size: PAGE_SIZE })}`;
  const { data, error, loading } = useApi<Page<TransactionSummary>>(
    path,
    (e) => e.aggregate_type === "transaction",
  );

  const toggleStage = (s: string) => update({ stage: stages.includes(s) ? stages.filter((x) => x !== s) : [...stages, s] });

  return (
    <div>
      <PageHeader
        eyebrow="Records"
        title="Transactions"
        subtitle="Every Nexus Transaction Record you are entitled to see. Desk scoping and information barriers apply."
        actions={can("transaction.create") && <ButtonLink href="/transactions/new" variant="primary">New enquiry</ButtonLink>}
      />

      <Panel bodyClassName="p-0">
        <div className="space-y-2.5 border-b border-line px-3.5 py-3">
          <div className="flex flex-wrap items-center gap-2">
            <Input
              placeholder="Reference, title, client or product…"
              value={qInput}
              onChange={(e) => setQInput(e.target.value)}
              className="w-[320px]"
              aria-label="Filter transactions"
            />
            <Select value={family} onChange={(e) => update({ product_family: e.target.value })} className="w-[170px]" aria-label="Product family">
              <option value="">All product families</option>
              {PRODUCT_FAMILIES.map((f) => (
                <option key={f} value={f}>
                  {label(f)}
                </option>
              ))}
            </Select>
            <Select value={sort} onChange={(e) => update({ sort: e.target.value })} className="w-[190px]" aria-label="Sort">
              {SORTS.map(([v, l]) => (
                <option key={v} value={v}>
                  Sort: {l}
                </option>
              ))}
            </Select>
            <label className="flex cursor-pointer items-center gap-1.5 text-[12.5px] text-fog">
              <input type="checkbox" checked={mine} onChange={(e) => update({ mine: e.target.checked })} className="accent-brand" />
              Owned by me
            </label>
            {stale && (
              <span className="inline-flex items-center gap-1.5 rounded-sm border border-warn/50 bg-warn/10 px-2 py-[3px] text-[11.5px] text-warn">
                Stale pipeline: idle 21+ days
                <button onClick={() => update({ stale: null })} className="text-steel hover:text-white" aria-label="Remove stale filter">
                  ✕
                </button>
              </span>
            )}
            {(stages.length > 0 || family || mine || stale || q) && (
              <button
                className="nx-link ml-1 text-[12px]"
                onClick={() => {
                  setQInput("");
                  router.replace(pathname, { scroll: false });
                }}
              >
                Clear filters
              </button>
            )}
            <span className="nx-num ml-auto text-[12px] text-steel">{data ? `${data.total} transactions` : ""}</span>
          </div>
          <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Stage filter">
            <span className="nx-label mr-1">Stage</span>
            {ALL_STAGES.map((s) => {
              const on = stages.includes(s);
              return (
                <button
                  key={s}
                  aria-pressed={on}
                  onClick={() => toggleStage(s)}
                  className={clsx(
                    "rounded-sm border px-2 py-[2px] text-[11px] font-medium",
                    on ? "border-brand bg-brand/15 text-white" : "border-line-2 text-steel hover:border-steel-2 hover:text-fog",
                  )}
                >
                  {label(s)}
                </button>
              );
            })}
          </div>
        </div>

        <ErrorBox error={error} className="m-3" />
        {loading && !data ? (
          <Loading />
        ) : data && data.items.length === 0 ? (
          <div className="px-4 py-8 text-center text-steel-2">No transactions match these filters.</div>
        ) : data ? (
          <div className={clsx("overflow-x-auto", loading && "opacity-60")}>
            <table className="nx-table">
              <thead>
                <tr>
                  <th>Reference</th>
                  <th>Title / client</th>
                  <th>Product</th>
                  <th>Stage</th>
                  <th className="text-right">Notional</th>
                  <th>Maturity</th>
                  <th>Owner / desk</th>
                  <th className="text-right">Ver.</th>
                  <th>Updated</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((t) => (
                  <tr key={t.id} className="nx-click" onClick={() => router.push(`/transactions/${t.reference}`)}>
                    <td className="whitespace-nowrap font-mono text-[12px] text-brand">{t.reference}</td>
                    <td className="max-w-[250px]">
                      <div className="truncate text-white" title={t.title}>
                        {t.title}
                      </div>
                      <div className="truncate text-[11.5px] text-steel">{t.client_name}</div>
                    </td>
                    <td className="max-w-[180px]">
                      <div className="text-fog">{label(t.product_family)}</div>
                      <div className="truncate text-[11.5px] text-steel" title={t.product_type}>
                        {t.product_type}
                      </div>
                    </td>
                    <td className="whitespace-nowrap">
                      <StagePill stage={t.stage} />
                      <div className="mt-0.5 text-[10.5px] text-steel-2">{daysSince(t.stage_entered_at)}d in stage</div>
                    </td>
                    <td className="nx-num whitespace-nowrap text-right">
                      {t.notional ? (
                        <>
                          <span className="text-steel">{t.currency}</span> {compact(t.notional)}
                        </>
                      ) : (
                        <span className="text-steel-2">—</span>
                      )}
                    </td>
                    <td className="nx-num whitespace-nowrap">{date(t.maturity_date)}</td>
                    <td className="whitespace-nowrap">
                      <div>{t.owner_name}</div>
                      <div className="text-[11.5px] text-steel">{t.desk_code}</div>
                    </td>
                    <td className="nx-num text-right text-steel">v{t.version}</td>
                    <td className="whitespace-nowrap text-steel" title={t.updated_at}>
                      {relative(t.updated_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
        {data && data.total > 0 && <Pagination page={data.page} pageSize={data.page_size} total={data.total} onPage={(p) => update({ page: p })} />}
      </Panel>
    </div>
  );
}

export default function TransactionsPage() {
  return (
    <Suspense fallback={<Loading />}>
      <TransactionsGrid />
    </Suspense>
  );
}
