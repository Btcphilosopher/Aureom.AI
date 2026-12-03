"use client";

import clsx from "clsx";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import { ApprovalStatus, ApprovalTypePill, DecisionModal } from "@/components/approvals";
import { useSession } from "@/components/session";
import { rowsToTerms, TermsEditor, termsToRows, TermsView, type TermRow } from "@/components/terms";
import {
  Button,
  Empty,
  ErrorBox,
  Field,
  Input,
  KeyValue,
  Loading,
  LockIcon,
  Modal,
  PageHeader,
  Panel,
  Pill,
  Select,
  StagePill,
  StatusPill,
  SyntheticBadge,
  Textarea,
} from "@/components/ui";
import { api } from "@/lib/api";
import { date, dateTime, daysSince, label, money, PRODUCT_FAMILIES, relative } from "@/lib/format";
import type { Approval, Currency, NexusEvent, Page, TransactionDetail, TransitionOption } from "@/lib/types";
import { useApi, useMutation } from "@/lib/useApi";

// --- Lifecycle -----------------------------------------------------------------------------------------------

function Stepper({ t }: { t: TransactionDetail }) {
  let steps = t.lifecycle;
  if (!t.lifecycle.includes(t.stage)) {
    // Off-path terminal stage (CANCELLED / TERMINATED): show the path up to the stage it left from, then the terminal stage.
    const exit = [...t.events].reverse().find((e) => e.to_stage === t.stage)?.from_stage;
    const cut = exit ? t.lifecycle.indexOf(exit) : -1;
    steps = [...t.lifecycle.slice(0, cut + 1), t.stage];
  }
  const current = steps.indexOf(t.stage);
  return (
    <ol className="flex items-stretch overflow-x-auto rounded-md border border-line bg-panel">
      {steps.map((s, i) => {
        const isCurrent = s === t.stage;
        const done = i < current;
        const terminalBad = isCurrent && (s === "CANCELLED" || s === "TERMINATED");
        return (
          <li
            key={s}
            className={clsx(
              "relative flex min-w-[96px] flex-1 items-center gap-1.5 border-r border-line px-2 py-2 last:border-r-0",
              isCurrent && (terminalBad ? "bg-down/10" : "bg-brand/10"),
            )}
            aria-current={isCurrent ? "step" : undefined}
          >
            <span
              className={clsx(
                "flex h-5 w-5 shrink-0 items-center justify-center rounded-full border text-[10px] font-semibold",
                isCurrent ? (terminalBad ? "border-down bg-down text-ink-950" : "border-brand bg-brand text-ink-950") : done ? "border-up/70 text-up" : "border-line-2 text-steel-2",
              )}
            >
              {done ? "✓" : i + 1}
            </span>
            <span className="min-w-0">
              <span className={clsx("block truncate text-[11.5px] font-medium", isCurrent ? "text-white" : done ? "text-fog" : "text-steel-2")}>{label(s)}</span>
              {isCurrent && <span className="block text-[10.5px] text-steel">{daysSince(t.stage_entered_at)}d in stage</span>}
            </span>
            {isCurrent && <span className={clsx("absolute inset-x-0 bottom-0 h-[2px]", terminalBad ? "bg-down" : "bg-brand")} />}
          </li>
        );
      })}
    </ol>
  );
}

function TransitionModal({ t, option, onClose, onDone }: { t: TransactionDetail; option: TransitionOption; onClose: () => void; onDone: (d: TransactionDetail) => void }) {
  const [reason, setReason] = useState("");
  const [tradeDate, setTradeDate] = useState(() => new Date().toLocaleDateString("en-CA", { timeZone: "Europe/London" }));
  const m = useMutation();
  const submit = async () => {
    const body: Record<string, unknown> = { target: option.target, expected_row_version: t.row_version };
    if (reason.trim()) body.reason = reason.trim();
    if (option.requires_trade_date) body.trade_date = tradeDate;
    const res = await m.run(() => api<TransactionDetail>(`/api/v1/transactions/${t.reference}/transitions`, { method: "POST", body }));
    if (res) onDone(res);
  };
  const invalid = (option.requires_reason && reason.trim().length < 3) || (option.requires_trade_date && !tradeDate);
  return (
    <Modal
      open
      onClose={onClose}
      title={option.label}
      footer={
        <>
          <Button onClick={onClose}>Back</Button>
          <Button variant={option.kind === "cancel" ? "danger" : "primary"} disabled={invalid || m.pending} onClick={() => void submit()}>
            {m.pending ? "Working…" : option.label}
          </Button>
        </>
      }
    >
      <p className="text-fog">
        Move <span className="font-mono text-brand">{t.reference}</span> from <StagePill stage={t.stage} /> to <StagePill stage={option.target} />.
      </p>
      {option.requires_trade_date && (
        <Field label="Trade date" hint="The date the trade was agreed with the client.">
          <Input type="date" value={tradeDate} onChange={(e) => setTradeDate(e.target.value)} />
        </Field>
      )}
      <Field label={option.requires_reason ? "Reason (required)" : "Comment (optional)"}>
        <Textarea value={reason} onChange={(e) => setReason(e.target.value)} maxLength={2000} />
      </Field>
      <ErrorBox error={m.error} />
    </Modal>
  );
}

function TransitionBar({ t, onChange }: { t: TransactionDetail; onChange: (d: TransactionDetail) => void }) {
  const [open, setOpen] = useState<TransitionOption | null>(null);
  if (t.transitions.length === 0) {
    return <div className="text-[12px] text-steel-2">No further lifecycle actions from {label(t.stage)}.</div>;
  }
  // Guard blockers are shown to everyone: they explain what the deal is waiting for, whoever may act on it.
  const blocked = t.transitions.filter((o) => !o.allowed && o.blockers.length > 0);
  return (
    <div>
      <div className="flex flex-wrap items-center gap-2">
        {t.transitions.map((o) => {
          const title = !o.permitted ? `Requires permission ${o.required_permission}` : !o.allowed ? o.blockers.join("\n") : undefined;
          return (
            <Button
              key={o.target}
              variant={o.kind === "cancel" ? "danger" : o.kind === "forward" || o.kind === "post_trade" ? "primary" : "secondary"}
              disabled={!o.allowed}
              title={title}
              onClick={() => setOpen(o)}
            >
              {!o.permitted && <LockIcon />}
              {o.label}
            </Button>
          );
        })}
      </div>
      {blocked.length > 0 && (
        <div className="mt-2.5 space-y-1.5">
          {blocked.map((o) => (
            <div key={o.target} className="rounded border border-warn/40 bg-warn/5 px-3 py-2 text-[12px]">
              <div className="font-medium text-[#f1cd85]">
                {o.label} is blocked{!o.permitted && <span className="font-normal text-steel"> · action belongs to {o.required_permission}</span>}
              </div>
              <ul className="mt-0.5 list-disc pl-5 text-fog">
                {o.blockers.map((b) => (
                  <li key={b}>{b}</li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}
      {t.transitions.some((o) => !o.permitted) && (
        <div className="mt-2 text-[11.5px] text-steel-2">
          <LockIcon className="mr-1" />
          Locked actions belong to other roles: {t.transitions.filter((o) => !o.permitted).map((o) => `${o.label} (${o.required_permission})`).join(", ")}.
        </div>
      )}
      {open && (
        <TransitionModal
          t={t}
          option={open}
          onClose={() => setOpen(null)}
          onDone={(d) => {
            setOpen(null);
            onChange(d);
          }}
        />
      )}
    </div>
  );
}

// --- Amend ---------------------------------------------------------------------------------------------------

type AmendFields = {
  title: string;
  description: string;
  product_family: string;
  product_type: string;
  notional: string;
  currency: string;
  effective_date: string;
  maturity_date: string;
  indicative_revenue: string;
  indicative_revenue_currency: string;
};

/** "100000000.000000" -> "100000000" for editing; the API receives the string unchanged otherwise. */
function trimDecimal(v: string | null): string {
  if (!v) return "";
  return v.includes(".") ? v.replace(/0+$/, "").replace(/\.$/, "") : v;
}

function fieldsOf(t: TransactionDetail): AmendFields {
  return {
    title: t.title,
    description: t.description ?? "",
    product_family: t.product_family,
    product_type: t.product_type,
    notional: trimDecimal(t.notional),
    currency: t.currency ?? "",
    effective_date: t.effective_date ?? "",
    maturity_date: t.maturity_date ?? "",
    indicative_revenue: trimDecimal(t.indicative_revenue),
    indicative_revenue_currency: t.indicative_revenue_currency ?? "",
  };
}

function AmendForm({ t, onCancel, onDone }: { t: TransactionDetail; onCancel: () => void; onDone: (d: TransactionDetail) => void }) {
  const original = fieldsOf(t);
  const [f, setF] = useState<AmendFields>(original);
  const [rows, setRows] = useState<TermRow[]>(() => termsToRows(t.terms));
  const [localError, setLocalError] = useState<string | null>(null);
  const currencies = useApi<Currency[]>("/api/v1/refdata/currencies");
  const m = useMutation();
  const set = (k: keyof AmendFields) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) =>
    setF((s) => ({ ...s, [k]: e.target.value }));

  const submit = async () => {
    setLocalError(null);
    const parsed = rowsToTerms(rows);
    if ("error" in parsed) return setLocalError(parsed.error);
    for (const k of ["notional", "indicative_revenue"] as const) {
      const v = f[k].trim().replaceAll(",", "");
      if (v && !/^\d+(\.\d{1,6})?$/.test(v)) return setLocalError("Amounts must be positive numbers with at most 6 decimal places.");
    }
    const body: Record<string, unknown> = { expected_row_version: t.row_version };
    for (const k of Object.keys(f) as (keyof AmendFields)[]) {
      if (f[k] === original[k]) continue;
      const v = f[k].trim();
      body[k] = v === "" ? null : k === "notional" || k === "indicative_revenue" ? v.replaceAll(",", "") : v;
    }
    if (JSON.stringify(parsed.terms) !== JSON.stringify(t.terms)) body.terms = parsed.terms;
    if (Object.keys(body).length === 1) return setLocalError("Nothing has changed.");
    const res = await m.run(() => api<TransactionDetail>(`/api/v1/transactions/${t.reference}`, { method: "PATCH", body }));
    if (res) onDone(res);
  };

  const ccyOptions = (currencies.data ?? []).map((c) => (
    <option key={c.code} value={c.code}>
      {c.code}
    </option>
  ));

  return (
    <div className="space-y-3">
      <div className="grid grid-cols-4 gap-3">
        <Field label="Title" className="col-span-4">
          <Input value={f.title} onChange={set("title")} maxLength={200} />
        </Field>
        <Field label="Product family">
          <Select value={f.product_family} onChange={set("product_family")}>
            {PRODUCT_FAMILIES.map((p) => (
              <option key={p} value={p}>
                {label(p)}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Product type" className="col-span-3">
          <Input value={f.product_type} onChange={set("product_type")} maxLength={120} />
        </Field>
        <Field label="Notional">
          <Input value={f.notional} onChange={set("notional")} inputMode="decimal" className="nx-num" />
        </Field>
        <Field label="Currency">
          <Select value={f.currency} onChange={set("currency")}>
            <option value="">—</option>
            {ccyOptions}
          </Select>
        </Field>
        <Field label="Effective date">
          <Input type="date" value={f.effective_date} onChange={set("effective_date")} />
        </Field>
        <Field label="Maturity date">
          <Input type="date" value={f.maturity_date} onChange={set("maturity_date")} />
        </Field>
        <Field label="Indicative revenue" hint="Estimate — not realised P&L">
          <Input value={f.indicative_revenue} onChange={set("indicative_revenue")} inputMode="decimal" className="nx-num" />
        </Field>
        <Field label="Revenue currency">
          <Select value={f.indicative_revenue_currency} onChange={set("indicative_revenue_currency")}>
            <option value="">—</option>
            {ccyOptions}
          </Select>
        </Field>
        <Field label="Description" className="col-span-4">
          <Textarea value={f.description} onChange={set("description")} maxLength={4000} />
        </Field>
      </div>
      <div>
        <div className="nx-label mb-1.5">Terms</div>
        <TermsEditor rows={rows} onChange={setRows} />
      </div>
      <p className="text-[11.5px] text-steel-2">
        Only changed fields are sent. Economic changes create version v{t.version + 1} and supersede approvals bound to v{t.version}.
      </p>
      {localError && <div className="rounded border border-down/50 bg-down/10 px-3 py-2 text-[#f3b9bb]">{localError}</div>}
      <ErrorBox error={m.error} />
      <div className="flex justify-end gap-2">
        <Button onClick={onCancel}>Discard</Button>
        <Button variant="primary" disabled={m.pending} onClick={() => void submit()}>
          {m.pending ? "Saving…" : "Save amendment"}
        </Button>
      </div>
    </div>
  );
}

// --- Approvals -----------------------------------------------------------------------------------------------

function ApprovalsPanel({ t }: { t: TransactionDetail }) {
  const { can } = useSession();
  const live = (e: NexusEvent) => e.payload?.subject_ref === t.reference || e.payload?.reference === t.reference;
  const res = useApi<Page<Approval>>(can("approval.read") ? `/api/v1/approvals?subject_ref=${t.reference}&page_size=200` : null, live);
  const { error, loading, refetch } = res;
  const data = res.data?.items;
  const [deciding, setDeciding] = useState<{ a: Approval; d: "APPROVE" | "REJECT" } | null>(null);

  if (!can("approval.read")) return null;
  return (
    <Panel title="Approvals" note={`Bound to the version they were requested for; current version v${t.version}`} bodyClassName="p-0">
      <ErrorBox error={error} className="m-3" />
      {loading && !data ? (
        <Loading />
      ) : !data || data.length === 0 ? (
        <Empty>No approvals requested yet. Moving to Risk Review requests them.</Empty>
      ) : (
        <ul className="divide-y divide-line/70">
          {data.map((a) => (
            <li key={a.id} className={clsx("px-3.5 py-2.5", a.status === "PENDING" && a.overdue && "bg-down/5")}>
              <div className="flex items-center gap-2">
                <ApprovalTypePill type={a.approval_type} />
                <Link href={`/approvals?ref=${a.reference}`} className="nx-link font-mono text-[12px]">
                  {a.reference}
                </Link>
                <span className={clsx("nx-num text-[11.5px]", a.subject_version === t.version ? "text-steel" : "text-steel-2 line-through")}>v{a.subject_version}</span>
                <span className="ml-auto">
                  <ApprovalStatus a={a} />
                </span>
              </div>
              <div className="mt-1 text-[11.5px] text-steel">
                Requested by {a.requested_by_name ?? "—"} {relative(a.requested_at)}
                {a.due_by && a.status === "PENDING" ? ` · due ${dateTime(a.due_by)}` : ""}
                {a.decided_by_name ? ` · ${label(a.status)} by ${a.decided_by_name} ${relative(a.decided_at)}` : ""}
                {a.closed_reason ? ` · ${a.closed_reason}` : ""}
              </div>
              {a.decision_comment && <div className="mt-1 border-l-2 border-line-2 pl-2 text-[12px] text-fog">“{a.decision_comment}”</div>}
              {a.status === "PENDING" &&
                (a.can_decide ? (
                  <div className="mt-2 flex gap-2">
                    <Button size="sm" variant="approve" onClick={() => setDeciding({ a, d: "APPROVE" })}>
                      Approve
                    </Button>
                    <Button size="sm" variant="danger" onClick={() => setDeciding({ a, d: "REJECT" })}>
                      Reject
                    </Button>
                  </div>
                ) : a.blockers.length > 0 ? (
                  <div className="mt-1.5 text-[11.5px] text-steel-2">
                    <LockIcon className="mr-1" />
                    {a.blockers.join(" · ")}
                  </div>
                ) : null)}
            </li>
          ))}
        </ul>
      )}
      {deciding && (
        <DecisionModal
          approval={deciding.a}
          decision={deciding.d}
          onClose={() => setDeciding(null)}
          onDone={() => {
            setDeciding(null);
            refetch();
          }}
        />
      )}
    </Panel>
  );
}

// --- Page ----------------------------------------------------------------------------------------------------

export default function TransactionPage() {
  const { ref } = useParams<{ ref: string }>();
  const reference = decodeURIComponent(ref).toUpperCase();
  const live = (e: NexusEvent) => e.payload?.reference === reference || e.payload?.subject_ref === reference;
  const { data: t, error, loading, setData } = useApi<TransactionDetail>(`/api/v1/transactions/${reference}`, live);
  const [editing, setEditing] = useState(false);
  const { can } = useSession();

  if (error && !t) return <ErrorBox error={error} />;
  if (loading && !t) return <Loading label={`Loading ${reference}`} />;
  if (!t) return null;

  const onChange = (d: TransactionDetail) => {
    setData(d);
    setEditing(false);
  };

  return (
    <div className="space-y-3.5">
      <PageHeader
        eyebrow={
          <span className="flex items-center gap-2">
            <Link href="/transactions" className="hover:text-fog">
              Transactions
            </Link>
            <span>/</span>
            <span className="font-mono normal-case tracking-normal text-brand">{t.reference}</span>
          </span>
        }
        title={t.title}
        subtitle={
          <span className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
            <StagePill stage={t.stage} />
            <span className="nx-num">Version v{t.version}</span>
            <span>·</span>
            <Link href={`/clients/${t.client.reference}`} className="nx-link">
              {t.client_name}
            </Link>
            <span>·</span>
            <span>
              {label(t.product_family)} — {t.product_type}
            </span>
            <span>·</span>
            <span>
              {t.desk_code}, owner {t.owner_name}
            </span>
            {t.is_synthetic && <SyntheticBadge />}
          </span>
        }
      />

      <Stepper t={t} />

      <Panel title="Lifecycle actions" note="Guards and segregation of duties are evaluated by the API for your roles">
        <TransitionBar t={t} onChange={onChange} />
        {t.closure_reason && (
          <div className="mt-2 text-[12px] text-steel">
            Closure reason: <span className="text-fog">{t.closure_reason}</span>
          </div>
        )}
      </Panel>

      <div className="grid grid-cols-12 gap-3.5">
        <div className="col-span-8 space-y-3.5">
          <Panel title="Economics">
            <KeyValue
              cols={3}
              items={[
                ["Notional", t.notional ? money(t.notional, t.currency) : "—"],
                ["Effective", date(t.effective_date)],
                ["Maturity", date(t.maturity_date)],
                ["Trade date", date(t.trade_date)],
                ["Indicative revenue", t.indicative_revenue ? `${money(t.indicative_revenue, t.indicative_revenue_currency)} (estimate)` : "—"],
                ["Desk", t.desk_code],
                ["Created", dateTime(t.created_at)],
                ["Stage entered", dateTime(t.stage_entered_at)],
                ["Row version", `r${t.row_version}`],
              ]}
            />
            {t.description && <p className="mt-3 whitespace-pre-line border-t border-line pt-3 text-fog">{t.description}</p>}
          </Panel>

          <Panel
            title="Terms"
            note={editing ? `Amending v${t.version}` : "Structured economic terms"}
            actions={
              !editing &&
              (t.can_amend ? (
                <Button size="sm" onClick={() => setEditing(true)}>
                  Amend
                </Button>
              ) : null)
            }
          >
            {editing ? (
              <AmendForm t={t} onCancel={() => setEditing(false)} onDone={onChange} />
            ) : (
              <>
                <TermsView terms={t.terms} />
                {!t.can_amend && t.terms_locked_reason && (
                  <div className="mt-3 flex items-center gap-1.5 border-t border-line pt-2.5 text-[12px] text-steel">
                    <LockIcon />
                    {t.terms_locked_reason}
                  </div>
                )}
              </>
            )}
          </Panel>

          <Panel title="Event history" note="Append-only Transaction Record events" bodyClassName="p-0">
            <ol className="divide-y divide-line/70">
              {[...t.events].reverse().map((e) => (
                <li key={e.sequence} className="grid grid-cols-[150px_1fr] gap-3 px-3.5 py-2">
                  <div className="text-[11.5px] text-steel">
                    <div className="nx-num">{dateTime(e.occurred_at)}</div>
                    <div className="text-steel-2">
                      #{e.sequence} · v{e.version}
                    </div>
                  </div>
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-[11px] font-semibold uppercase tracking-wide text-steel">{label(e.event_type)}</span>
                      {e.from_stage && e.to_stage && e.from_stage !== e.to_stage && (
                        <>
                          <StagePill stage={e.from_stage} />
                          <span className="text-steel-2">→</span>
                          <StagePill stage={e.to_stage} />
                        </>
                      )}
                    </div>
                    <div className="mt-0.5 text-fog">{e.summary}</div>
                    {e.actor_name && <div className="text-[11.5px] text-steel-2">{e.actor_name}</div>}
                  </div>
                </li>
              ))}
            </ol>
          </Panel>
        </div>

        <div className="col-span-4 space-y-3.5">
          <Panel
            title="Client"
            actions={
              can("client.read") && (
                <Link href={`/clients/${t.client.reference}`} className="nx-link text-[12px]">
                  Open
                </Link>
              )
            }
          >
            <div className="mb-2.5 font-medium text-white">{t.client.legal_name}</div>
            <KeyValue
              items={[
                ["Reference", t.client.reference],
                ["Country", t.client.country_of_incorporation],
                ["Status", <StatusPill key="s" value={t.client.status} />],
                ["KYC", <StatusPill key="k" value={t.client.kyc_status} />],
                ["Risk class", <StatusPill key="r" value={t.client.risk_classification} />],
                ["Credit rating", t.client.internal_credit_rating ?? "—"],
              ]}
            />
          </Panel>
          <ApprovalsPanel t={t} />
          <Panel title="Not yet available">
            <ul className="space-y-1.5 text-[12px] text-steel">
              {[
                ["Pricing & valuation", 3],
                ["Risk metrics & limits", 3],
                ["Contracts & confirmations", 4],
                ["Settlement & collateral", 5],
              ].map(([n, p]) => (
                <li key={n} className="flex justify-between">
                  <span>{n}</span>
                  <Pill>Phase {p}</Pill>
                </li>
              ))}
            </ul>
          </Panel>
        </div>
      </div>
    </div>
  );
}
