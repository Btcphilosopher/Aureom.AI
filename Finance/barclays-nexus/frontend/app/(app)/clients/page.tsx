"use client";

import clsx from "clsx";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { useSession } from "@/components/session";
import { ButtonLink, ErrorBox, Input, Loading, LockIcon, PageHeader, Pagination, Panel, Select, StatusPill } from "@/components/ui";
import { qs } from "@/lib/api";
import { CLIENT_STATUSES, CLIENT_TYPES, date, KYC_STATUSES, label } from "@/lib/format";
import type { ClientSummary, Page } from "@/lib/types";
import { useApi } from "@/lib/useApi";

const PAGE_SIZE = 50;

function reviewTone(due: string | null): string {
  if (!due) return "text-steel-2";
  const days = (new Date(`${due}T12:00:00Z`).getTime() - Date.now()) / 86_400_000;
  return days < 0 ? "text-down font-semibold" : days <= 30 ? "text-warn" : "text-steel";
}

function ClientsGrid() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const { can } = useSession();
  const q = params.get("q") ?? "";
  const status = params.get("status") ?? "";
  const kyc = params.get("kyc_status") ?? "";
  const type = params.get("client_type") ?? "";
  const page = Math.max(1, Number(params.get("page") ?? 1) || 1);
  const [qInput, setQInput] = useState(q);

  const update = (patch: Record<string, string | number | null>) =>
    router.replace(`${pathname}${qs({ q, status, kyc_status: kyc, client_type: type, page: null, ...patch })}`, { scroll: false });

  useEffect(() => {
    if (qInput === q) return;
    const t = setTimeout(() => update({ q: qInput }), 300);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [qInput]);

  const { data, error, loading } = useApi<Page<ClientSummary>>(
    `/api/v1/clients${qs({ q, status, kyc_status: kyc, client_type: type, page, page_size: PAGE_SIZE })}`,
    (e) => e.aggregate_type === "client",
  );

  return (
    <div>
      <PageHeader
        eyebrow="Commercial"
        title="Client Intelligence"
        subtitle="Legal entities, onboarding and KYC status. UBO, documents, limits and relationship analytics arrive in Phase 2."
        actions={can("client.create") && <ButtonLink href="/clients/new" variant="primary">New client</ButtonLink>}
      />
      <Panel bodyClassName="p-0">
        <div className="flex flex-wrap items-center gap-2 border-b border-line px-3.5 py-3">
          <Input placeholder="Name, reference, LEI or sector…" value={qInput} onChange={(e) => setQInput(e.target.value)} className="w-[300px]" aria-label="Filter clients" />
          <Select value={status} onChange={(e) => update({ status: e.target.value })} className="w-[150px]" aria-label="Status">
            <option value="">All statuses</option>
            {CLIENT_STATUSES.map((s) => (
              <option key={s} value={s}>
                {label(s)}
              </option>
            ))}
          </Select>
          <Select value={kyc} onChange={(e) => update({ kyc_status: e.target.value })} className="w-[160px]" aria-label="KYC status">
            <option value="">All KYC states</option>
            {KYC_STATUSES.map((s) => (
              <option key={s} value={s}>
                KYC {label(s)}
              </option>
            ))}
          </Select>
          <Select value={type} onChange={(e) => update({ client_type: e.target.value })} className="w-[190px]" aria-label="Client type">
            <option value="">All client types</option>
            {CLIENT_TYPES.map((s) => (
              <option key={s} value={s}>
                {label(s)}
              </option>
            ))}
          </Select>
          {(q || status || kyc || type) && (
            <button
              className="nx-link text-[12px]"
              onClick={() => {
                setQInput("");
                router.replace(pathname, { scroll: false });
              }}
            >
              Clear filters
            </button>
          )}
          <span className="nx-num ml-auto text-[12px] text-steel">{data ? `${data.total} clients` : ""}</span>
        </div>
        <ErrorBox error={error} className="m-3" />
        {loading && !data ? (
          <Loading />
        ) : data && data.items.length === 0 ? (
          <div className="px-4 py-8 text-center text-steel-2">No clients match these filters.</div>
        ) : data ? (
          <div className={clsx("overflow-x-auto", loading && "opacity-60")}>
            <table className="nx-table">
              <thead>
                <tr>
                  <th>Reference</th>
                  <th>Legal entity</th>
                  <th>Type / sector</th>
                  <th>Country</th>
                  <th>Status</th>
                  <th>KYC</th>
                  <th>KYC review</th>
                  <th>Risk</th>
                  <th>Rating</th>
                  <th>Relationship manager</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((c) => (
                  <tr key={c.id} className="nx-click" onClick={() => router.push(`/clients/${c.reference}`)}>
                    <td className="whitespace-nowrap font-mono text-[12px] text-brand">{c.reference}</td>
                    <td className="max-w-[260px]">
                      <div className="flex items-center gap-1.5 text-white">
                        <span className="truncate" title={c.legal_name}>
                          {c.legal_name}
                        </span>
                        {c.is_restricted && (
                          <span className="text-warn" title="Restricted: information barrier applies">
                            <LockIcon />
                          </span>
                        )}
                      </div>
                      <div className="truncate text-[11.5px] text-steel">{c.lei ? `LEI ${c.lei}` : "No LEI"}</div>
                    </td>
                    <td className="max-w-[170px]">
                      <div className="truncate">{label(c.client_type)}</div>
                      <div className="truncate text-[11.5px] text-steel" title={c.industry_sector}>
                        {c.industry_sector}
                      </div>
                    </td>
                    <td>{c.country_of_incorporation}</td>
                    <td>
                      <StatusPill value={c.status} />
                    </td>
                    <td>
                      <StatusPill value={c.kyc_status} />
                    </td>
                    <td className={clsx("nx-num whitespace-nowrap", reviewTone(c.kyc_review_due))}>{date(c.kyc_review_due)}</td>
                    <td>
                      <StatusPill value={c.risk_classification} />
                    </td>
                    <td className="nx-num">{c.internal_credit_rating ?? "—"}</td>
                    <td className="whitespace-nowrap">{c.relationship_manager_name ?? <span className="text-steel-2">Unassigned</span>}</td>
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

export default function ClientsPage() {
  return (
    <Suspense fallback={<Loading />}>
      <ClientsGrid />
    </Suspense>
  );
}
