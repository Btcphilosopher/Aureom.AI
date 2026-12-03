"use client";

import clsx from "clsx";
import Link from "next/link";
import { useState } from "react";

import { useSession } from "@/components/session";
import { ButtonLink, ErrorBox, Loading, PageHeader, StagePill } from "@/components/ui";
import { qs } from "@/lib/api";
import { compact, daysSince, label, PIPELINE_STAGES } from "@/lib/format";
import type { Page, TransactionSummary } from "@/lib/types";
import { useApi } from "@/lib/useApi";

const STALE_DAYS = 21;

function Card({ t }: { t: TransactionSummary }) {
  const days = daysSince(t.stage_entered_at);
  return (
    <Link
      href={`/transactions/${t.reference}`}
      className="block rounded border border-line bg-panel-2 px-2.5 py-2 transition-colors hover:border-brand/60"
    >
      <div className="flex items-center justify-between gap-2">
        <span className="font-mono text-[11px] text-brand">{t.reference}</span>
        <span className={clsx("nx-num text-[10.5px]", days >= STALE_DAYS ? "font-semibold text-warn" : "text-steel-2")} title="Days in current stage">
          {days}d
        </span>
      </div>
      <div className="mt-1 line-clamp-2 text-[12.5px] font-medium leading-snug text-white">{t.title}</div>
      <div className="mt-0.5 truncate text-[11.5px] text-steel">{t.client_name}</div>
      <div className="mt-1.5 flex items-center justify-between gap-2 text-[11px]">
        <span className="truncate text-steel-2">{label(t.product_family)}</span>
        <span className="nx-num shrink-0 text-fog">{t.notional ? `${t.currency} ${compact(t.notional)}` : "No notional"}</span>
      </div>
      <div className="mt-1 truncate text-[10.5px] text-steel-2">
        {t.owner_name} · {t.desk_code}
      </div>
    </Link>
  );
}

export default function OriginationPage() {
  const { can } = useSession();
  const [mine, setMine] = useState(false);
  const { data, error, loading } = useApi<Page<TransactionSummary>>(
    `/api/v1/transactions${qs({ stage: PIPELINE_STAGES, mine, sort: "-updated_at", page_size: 200 })}`,
    (e) => e.aggregate_type === "transaction",
  );

  const byStage = new Map<string, TransactionSummary[]>(PIPELINE_STAGES.map((s) => [s, []]));
  data?.items.forEach((t) => byStage.get(t.stage)?.push(t));

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        eyebrow="Commercial"
        title="Sales & Origination"
        subtitle="Pre-trade pipeline on the Transaction Record. CRM activity, forecasting and proposals arrive in Phase 2."
        actions={
          <>
            <label className="flex cursor-pointer items-center gap-1.5 text-[12.5px] text-fog">
              <input type="checkbox" checked={mine} onChange={(e) => setMine(e.target.checked)} className="accent-brand" />
              Owned by me
            </label>
            {can("transaction.create") && (
              <ButtonLink href="/transactions/new" variant="primary">
                New enquiry
              </ButtonLink>
            )}
          </>
        }
      />
      <ErrorBox error={error} className="mb-3" />
      {loading && !data ? (
        <Loading label="Loading pipeline" />
      ) : (
        <div className="grid min-h-0 flex-1 grid-cols-6 gap-2.5">
          {PIPELINE_STAGES.map((stage) => {
            const items = byStage.get(stage) ?? [];
            return (
              <section key={stage} className="flex min-h-[420px] min-w-0 flex-col rounded-md border border-line bg-panel">
                <header className="flex items-center justify-between border-b border-line px-2.5 py-2">
                  <StagePill stage={stage} />
                  <Link href={`/transactions?stage=${stage}`} className="nx-num text-[12px] text-steel hover:text-white" title="Open in grid">
                    {items.length}
                  </Link>
                </header>
                <div className="min-h-0 flex-1 space-y-2 overflow-y-auto p-2">
                  {items.length === 0 ? <div className="py-6 text-center text-[11.5px] text-steel-2">Empty</div> : items.map((t) => <Card key={t.id} t={t} />)}
                </div>
              </section>
            );
          })}
        </div>
      )}
      {data && data.total > data.items.length && (
        <div className="mt-2 text-[11.5px] text-warn">
          Showing the {data.items.length} most recently updated of {data.total}. Use the <Link href="/transactions" className="nx-link">transactions grid</Link> for the full list.
        </div>
      )}
      <div className="mt-2 text-[11.5px] text-steel-2">Cards show days in the current stage; amber marks {STALE_DAYS}+ days idle.</div>
    </div>
  );
}
