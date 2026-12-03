"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";

import { useSession } from "@/components/session";
import { rowsToTerms, TermsEditor, type TermRow } from "@/components/terms";
import { Button, ButtonLink, Empty, ErrorBox, Field, Input, Loading, PageHeader, Panel, Select, Textarea } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import { label, PRODUCT_FAMILIES } from "@/lib/format";
import type { ClientSummary, Currency, Desk, Page, TransactionDetail } from "@/lib/types";
import { useApi, useMutation } from "@/lib/useApi";

const DECIMAL = /^\d+(\.\d{1,6})?$/;

function NewTransactionForm() {
  const router = useRouter();
  const params = useSearchParams();
  const { me, can } = useSession();
  const clients = useApi<Page<ClientSummary>>("/api/v1/clients?page_size=200");
  const desks = useApi<Desk[]>("/api/v1/refdata/desks");
  const currencies = useApi<Currency[]>("/api/v1/refdata/currencies");
  const m = useMutation();

  const [f, setF] = useState({
    title: "",
    client_id: params.get("client_id") ?? "",
    desk_id: me.desk_id ?? "",
    product_family: "",
    product_type: "",
    description: "",
    notional: "",
    currency: "",
    effective_date: "",
    maturity_date: "",
    indicative_revenue: "",
    indicative_revenue_currency: "",
  });
  const [terms, setTerms] = useState<TermRow[]>([]);
  const [localError, setLocalError] = useState<string | null>(null);
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) =>
    setF((s) => ({ ...s, [k]: e.target.value }));

  if (!can("transaction.create")) return <Empty>Your roles do not include permission to register enquiries (transaction.create).</Empty>;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLocalError(null);
    const t = rowsToTerms(terms);
    if ("error" in t) return setLocalError(t.error);
    for (const [k, v] of [["Notional", f.notional], ["Indicative revenue", f.indicative_revenue]] as const) {
      if (v && !DECIMAL.test(v.replaceAll(",", ""))) return setLocalError(`${k} must be a positive number with at most 6 decimal places.`);
    }
    if (f.notional && !f.currency) return setLocalError("Choose the notional currency.");
    if (f.effective_date && f.maturity_date && f.maturity_date <= f.effective_date) return setLocalError("Maturity must be after the effective date.");
    const body: Record<string, unknown> = {
      title: f.title.trim(),
      client_id: f.client_id,
      desk_id: f.desk_id,
      product_family: f.product_family,
      product_type: f.product_type.trim(),
      terms: t.terms,
    };
    if (f.description.trim()) body.description = f.description.trim();
    if (f.notional) body.notional = f.notional.replaceAll(",", "");
    if (f.currency) body.currency = f.currency;
    if (f.effective_date) body.effective_date = f.effective_date;
    if (f.maturity_date) body.maturity_date = f.maturity_date;
    if (f.indicative_revenue) {
      body.indicative_revenue = f.indicative_revenue.replaceAll(",", "");
      body.indicative_revenue_currency = f.indicative_revenue_currency || f.currency || null;
    }
    const created = await m.run(() => api<TransactionDetail>("/api/v1/transactions", { method: "POST", body }));
    if (created) router.push(`/transactions/${created.reference}`);
  };

  const loading = clients.loading || desks.loading || currencies.loading;
  const loadError: ApiError | undefined = clients.error ?? desks.error ?? currencies.error;
  const selectable = (clients.data?.items ?? []).filter((c) => c.status !== "OFFBOARDED");

  return (
    <form onSubmit={submit} className="max-w-[980px]">
      <PageHeader
        eyebrow="Sales & Origination"
        title="New enquiry"
        subtitle="Registers a Transaction Record in ORIGINATION. Economic terms stay editable until risk review."
        actions={
          <>
            <ButtonLink href="/transactions">Cancel</ButtonLink>
            <Button type="submit" variant="primary" disabled={m.pending || !f.title || !f.client_id || !f.desk_id || !f.product_family || !f.product_type}>
              {m.pending ? "Registering…" : "Register enquiry"}
            </Button>
          </>
        }
      />
      <ErrorBox error={loadError} className="mb-3" />
      {loading ? (
        <Loading />
      ) : (
        <div className="space-y-3.5">
          <Panel title="Enquiry">
            <div className="grid grid-cols-2 gap-3.5">
              <Field label="Title" className="col-span-2">
                <Input value={f.title} onChange={set("title")} maxLength={200} placeholder="e.g. 5y GBP SONIA receiver swap — liability hedge" required />
              </Field>
              <Field label="Client" hint="Restricted clients and those outside your coverage are not listed.">
                <Select value={f.client_id} onChange={set("client_id")} required>
                  <option value="">Select client…</option>
                  {selectable.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.legal_name} ({c.reference}) — {label(c.status)}, KYC {label(c.kyc_status)}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Booking desk">
                <Select value={f.desk_id} onChange={set("desk_id")} required>
                  <option value="">Select desk…</option>
                  {(desks.data ?? []).map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.code} — {d.name}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Product family">
                <Select value={f.product_family} onChange={set("product_family")} required>
                  <option value="">Select…</option>
                  {PRODUCT_FAMILIES.map((p) => (
                    <option key={p} value={p}>
                      {label(p)}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Product type">
                <Input value={f.product_type} onChange={set("product_type")} maxLength={120} placeholder="e.g. Interest rate swap" required />
              </Field>
              <Field label="Description" className="col-span-2">
                <Textarea value={f.description} onChange={set("description")} maxLength={4000} placeholder="Client objective, hedge rationale, constraints…" />
              </Field>
            </div>
          </Panel>

          <Panel title="Economics" note="Indicative only. No pricing is performed in Phase 1.">
            <div className="grid grid-cols-4 gap-3.5">
              <Field label="Notional">
                <Input inputMode="decimal" value={f.notional} onChange={set("notional")} placeholder="100000000" className="nx-num" />
              </Field>
              <Field label="Currency">
                <Select value={f.currency} onChange={set("currency")}>
                  <option value="">—</option>
                  {(currencies.data ?? []).map((c) => (
                    <option key={c.code} value={c.code}>
                      {c.code} — {c.name}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Effective date">
                <Input type="date" value={f.effective_date} onChange={set("effective_date")} />
              </Field>
              <Field label="Maturity date">
                <Input type="date" value={f.maturity_date} onChange={set("maturity_date")} />
              </Field>
              <Field label="Indicative revenue" hint="Estimate entered by sales; not realised P&L.">
                <Input inputMode="decimal" value={f.indicative_revenue} onChange={set("indicative_revenue")} className="nx-num" />
              </Field>
              <Field label="Revenue currency">
                <Select value={f.indicative_revenue_currency} onChange={set("indicative_revenue_currency")}>
                  <option value="">Same as notional</option>
                  {(currencies.data ?? []).map((c) => (
                    <option key={c.code} value={c.code}>
                      {c.code}
                    </option>
                  ))}
                </Select>
              </Field>
            </div>
          </Panel>

          <Panel title="Terms" note="Free-form named terms until the Phase 3 package builder.">
            <TermsEditor rows={terms} onChange={setTerms} />
          </Panel>

          {localError && <div className="rounded border border-down/50 bg-down/10 px-3 py-2 text-[#f3b9bb]">{localError}</div>}
          <ErrorBox error={m.error} />
        </div>
      )}
    </form>
  );
}

export default function NewTransactionPage() {
  return (
    <Suspense fallback={<Loading />}>
      <NewTransactionForm />
    </Suspense>
  );
}
