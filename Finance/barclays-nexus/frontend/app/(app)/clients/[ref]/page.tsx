"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";

import { useSession } from "@/components/session";
import {
  Button,
  ButtonLink,
  Empty,
  ErrorBox,
  Field,
  Input,
  KeyValue,
  Loading,
  LockIcon,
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
import { CLIENT_STATUSES, compact, date, dateTime, KYC_STATUSES, label, RISK_CLASSES } from "@/lib/format";
import type { ClientDetail, NexusEvent, Page, TransactionSummary, UserOut } from "@/lib/types";
import { useApi, useMutation } from "@/lib/useApi";

type Descriptive = {
  short_name: string;
  registered_address: string;
  industry_sector: string;
  risk_classification: string;
  internal_credit_rating: string;
  relationship_manager_id: string;
  is_restricted: boolean;
  notes: string;
};

function descriptiveOf(c: ClientDetail): Descriptive {
  return {
    short_name: c.short_name ?? "",
    registered_address: c.registered_address ?? "",
    industry_sector: c.industry_sector,
    risk_classification: c.risk_classification,
    internal_credit_rating: c.internal_credit_rating ?? "",
    relationship_manager_id: c.relationship_manager_id ?? "",
    is_restricted: c.is_restricted,
    notes: c.notes ?? "",
  };
}

function changedOnly<T extends Record<string, unknown>>(original: T, current: T): Partial<T> {
  const out: Partial<T> = {};
  for (const k of Object.keys(current) as (keyof T)[]) {
    const v = typeof current[k] === "string" ? (current[k] as string).trim() : current[k];
    if (v !== original[k]) out[k] = v as T[keyof T];
  }
  return out;
}

function DescriptiveForm({ c, onDone, onCancel }: { c: ClientDetail; onDone: (c: ClientDetail) => void; onCancel: () => void }) {
  const { can } = useSession();
  const original = descriptiveOf(c);
  const [f, setF] = useState(original);
  const users = useApi<UserOut[]>(can("admin.users.read") ? "/api/v1/admin/users" : null);
  const m = useMutation();
  const set = (k: keyof Descriptive) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) =>
    setF((s) => ({ ...s, [k]: e.target.value }));
  const changes = changedOnly(original, f);
  const submit = async () => {
    const res = await m.run(() =>
      api<ClientDetail>(`/api/v1/clients/${c.reference}`, { method: "PATCH", body: { expected_row_version: c.row_version, ...changes } }),
    );
    if (res) onDone(res);
  };
  const rms = (users.data ?? []).filter((u) => u.is_active && u.roles.some((r) => r === "RELATIONSHIP_MANAGER" || r === "SALES"));
  return (
    <div className="space-y-3">
      <div className="grid grid-cols-3 gap-3">
        <Field label="Short name">
          <Input value={f.short_name} onChange={set("short_name")} maxLength={80} />
        </Field>
        <Field label="Industry sector">
          <Input value={f.industry_sector} onChange={set("industry_sector")} maxLength={64} />
        </Field>
        <Field label="Internal credit rating">
          <Input value={f.internal_credit_rating} onChange={set("internal_credit_rating")} maxLength={8} />
        </Field>
        <Field label="Risk classification">
          <Select value={f.risk_classification} onChange={set("risk_classification")}>
            {RISK_CLASSES.map((r) => (
              <option key={r} value={r}>
                {label(r)}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Relationship manager" hint={users.data ? undefined : "Reassignment needs the user directory (administrators)."}>
          {users.data ? (
            <Select value={f.relationship_manager_id} onChange={set("relationship_manager_id")}>
              {!f.relationship_manager_id && <option value="">Unassigned</option>}
              {rms.map((u) => (
                <option key={u.id} value={u.id}>
                  {u.full_name}
                </option>
              ))}
            </Select>
          ) : (
            <Input value={c.relationship_manager_name ?? "Unassigned"} disabled />
          )}
        </Field>
        <Field label="Information barrier">
          <label className="flex h-8 cursor-pointer items-center gap-2 text-fog">
            <input type="checkbox" checked={f.is_restricted} onChange={(e) => setF((s) => ({ ...s, is_restricted: e.target.checked }))} className="accent-brand" />
            Restricted client
          </label>
        </Field>
        <Field label="Registered address" className="col-span-3">
          <Input value={f.registered_address} onChange={set("registered_address")} />
        </Field>
        <Field label="Notes" className="col-span-3">
          <Textarea value={f.notes} onChange={set("notes")} />
        </Field>
      </div>
      <ErrorBox error={m.error} />
      <div className="flex justify-end gap-2">
        <Button onClick={onCancel}>Discard</Button>
        <Button variant="primary" disabled={m.pending || Object.keys(changes).length === 0} onClick={() => void submit()}>
          {m.pending ? "Saving…" : "Save changes"}
        </Button>
      </div>
    </div>
  );
}

function CompliancePanel({ c, onDone }: { c: ClientDetail; onDone: (c: ClientDetail) => void }) {
  const original = { status: c.status, kyc_status: c.kyc_status, kyc_review_due: c.kyc_review_due ?? "" };
  const [f, setF] = useState(original);
  const m = useMutation();
  const changes = changedOnly(original, f);
  const clearsDate = original.kyc_review_due !== "" && f.kyc_review_due === "";
  const activatingWithoutKyc = f.status === "ACTIVE" && c.status !== "ACTIVE" && f.kyc_status !== "APPROVED";
  const submit = async () => {
    const res = await m.run(() =>
      api<ClientDetail>(`/api/v1/clients/${c.reference}`, { method: "PATCH", body: { expected_row_version: c.row_version, ...changes } }),
    );
    if (res) onDone(res);
  };
  return (
    <Panel title="Compliance status" note="Requires client.kyc_manage. Every change is audited.">
      <div className="space-y-3">
        <div className="grid grid-cols-3 gap-3">
          <Field label="Client status">
            <Select value={f.status} onChange={(e) => setF((s) => ({ ...s, status: e.target.value }))}>
              {CLIENT_STATUSES.map((s) => (
                <option key={s} value={s}>
                  {label(s)}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="KYC status">
            <Select value={f.kyc_status} onChange={(e) => setF((s) => ({ ...s, kyc_status: e.target.value }))}>
              {KYC_STATUSES.map((s) => (
                <option key={s} value={s}>
                  {label(s)}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="KYC review due">
            <Input type="date" value={f.kyc_review_due} onChange={(e) => setF((s) => ({ ...s, kyc_review_due: e.target.value }))} />
          </Field>
        </div>
        {activatingWithoutKyc && <div className="text-[12px] text-warn">A client can only be activated once KYC is Approved.</div>}
        {clearsDate && <div className="text-[12px] text-warn">The review date cannot be cleared, only moved.</div>}
        <ErrorBox error={m.error} />
        <div className="flex justify-end">
          <Button variant="primary" disabled={m.pending || Object.keys(changes).length === 0 || clearsDate} onClick={() => void submit()}>
            {m.pending ? "Saving…" : "Update compliance status"}
          </Button>
        </div>
      </div>
    </Panel>
  );
}

export default function ClientPage() {
  const { ref } = useParams<{ ref: string }>();
  const reference = decodeURIComponent(ref).toUpperCase();
  const router = useRouter();
  const { can } = useSession();
  const live = (e: NexusEvent) => e.aggregate_type === "client" && e.payload?.reference === reference;
  const { data: c, error, loading, setData } = useApi<ClientDetail>(`/api/v1/clients/${reference}`, live);
  const txns = useApi<Page<TransactionSummary>>(
    c && can("transaction.read") ? `/api/v1/transactions?client_id=${c.id}&page_size=200&sort=-updated_at` : null,
    (e) => e.aggregate_type === "transaction" && e.payload?.client_id === c?.id,
  );
  const [editing, setEditing] = useState(false);
  // Remount the compliance form after each save so it starts from the stored values.
  const [formKey, setFormKey] = useState(0);

  if (error && !c) return <ErrorBox error={error} />;
  if (loading && !c) return <Loading label={`Loading ${reference}`} />;
  if (!c) return null;

  const onDone = (d: ClientDetail) => {
    setData(d);
    setEditing(false);
    setFormKey((k) => k + 1);
  };

  return (
    <div className="space-y-3.5">
      <PageHeader
        eyebrow={
          <span className="flex items-center gap-2">
            <Link href="/clients" className="hover:text-fog">
              Clients
            </Link>
            <span>/</span>
            <span className="font-mono normal-case tracking-normal text-brand">{c.reference}</span>
          </span>
        }
        title={
          <span className="flex items-center gap-2">
            {c.legal_name}
            {c.is_restricted && (
              <span className="text-warn" title="Restricted: information barrier applies">
                <LockIcon className="h-4 w-4" />
              </span>
            )}
          </span>
        }
        subtitle={
          <span className="flex flex-wrap items-center gap-2">
            <StatusPill value={c.status} />
            <span>
              KYC <StatusPill value={c.kyc_status} />
            </span>
            <span>
              Risk <StatusPill value={c.risk_classification} />
            </span>
            {c.is_restricted && <Pill tone="warn">Restricted</Pill>}
            {c.is_synthetic && <SyntheticBadge />}
          </span>
        }
        actions={
          can("transaction.create") &&
          c.status !== "OFFBOARDED" && (
            <ButtonLink href={`/transactions/new?client_id=${c.id}`} variant="primary">
              New enquiry
            </ButtonLink>
          )
        }
      />

      <div className="grid grid-cols-12 gap-3.5">
        <div className="col-span-8 space-y-3.5">
          <Panel
            title="Legal entity"
            actions={
              !editing &&
              can("client.update") && (
                <Button size="sm" onClick={() => setEditing(true)}>
                  Edit
                </Button>
              )
            }
          >
            {editing ? (
              <DescriptiveForm c={c} onDone={onDone} onCancel={() => setEditing(false)} />
            ) : (
              <>
                <KeyValue
                  cols={3}
                  items={[
                    ["Short name", c.short_name ?? "—"],
                    ["LEI", c.lei ?? "—"],
                    ["Registration no.", c.registration_number ?? "—"],
                    ["Country", c.country_of_incorporation],
                    ["Client type", label(c.client_type)],
                    ["Industry sector", c.industry_sector],
                    ["Credit rating", c.internal_credit_rating ?? "—"],
                    ["Relationship manager", c.relationship_manager_name ?? "Unassigned"],
                    ["Parent", c.parent_name ?? "—"],
                    ["Registered address", c.registered_address ?? "—"],
                    ["Created", dateTime(c.created_at)],
                    ["Updated", dateTime(c.updated_at)],
                  ]}
                />
                {c.notes && <p className="mt-3 whitespace-pre-line border-t border-line pt-3 text-fog">{c.notes}</p>}
              </>
            )}
          </Panel>

          <Panel title="Transactions" note="Transaction Records with this client that you are entitled to see" bodyClassName="p-0">
            {!can("transaction.read") ? (
              <Empty>Your roles do not include transaction.read.</Empty>
            ) : txns.loading && !txns.data ? (
              <Loading />
            ) : !txns.data || txns.data.items.length === 0 ? (
              <Empty>No transactions with this client.</Empty>
            ) : (
              <table className="nx-table">
                <thead>
                  <tr>
                    <th>Reference</th>
                    <th>Title</th>
                    <th>Stage</th>
                    <th className="text-right">Notional</th>
                    <th>Maturity</th>
                    <th>Owner</th>
                  </tr>
                </thead>
                <tbody>
                  {txns.data.items.map((t) => (
                    <tr key={t.id} className="nx-click" onClick={() => router.push(`/transactions/${t.reference}`)}>
                      <td className="whitespace-nowrap font-mono text-[12px] text-brand">{t.reference}</td>
                      <td className="max-w-[260px] truncate text-white">{t.title}</td>
                      <td>
                        <StagePill stage={t.stage} />
                      </td>
                      <td className="nx-num whitespace-nowrap text-right">{t.notional ? `${t.currency} ${compact(t.notional)}` : "—"}</td>
                      <td className="nx-num whitespace-nowrap">{date(t.maturity_date)}</td>
                      <td className="whitespace-nowrap">{t.owner_name}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            <ErrorBox error={txns.error} className="m-3" />
          </Panel>
        </div>

        <div className="col-span-4 space-y-3.5">
          <Panel title="KYC">
            <KeyValue
              items={[
                ["Status", <StatusPill key="s" value={c.status} />],
                ["KYC", <StatusPill key="k" value={c.kyc_status} />],
                ["Review due", date(c.kyc_review_due)],
                ["Risk class", <StatusPill key="r" value={c.risk_classification} />],
              ]}
            />
          </Panel>
          {can("client.kyc_manage") && <CompliancePanel key={formKey} c={c} onDone={onDone} />}
          <Panel title="Not yet available">
            <ul className="space-y-1.5 text-[12px] text-steel">
              {["Ultimate beneficial owners", "KYC documents", "Credit limits & exposure", "Relationship profitability"].map((n) => (
                <li key={n} className="flex justify-between">
                  <span>{n}</span>
                  <Pill>Phase 2</Pill>
                </li>
              ))}
            </ul>
          </Panel>
        </div>
      </div>
    </div>
  );
}
