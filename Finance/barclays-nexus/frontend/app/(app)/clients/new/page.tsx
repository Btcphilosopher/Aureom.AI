"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { useSession } from "@/components/session";
import { Button, ButtonLink, Empty, ErrorBox, Field, Input, PageHeader, Panel, Select, Textarea } from "@/components/ui";
import { api } from "@/lib/api";
import { CLIENT_TYPES, label, RISK_CLASSES } from "@/lib/format";
import type { ClientDetail, UserOut } from "@/lib/types";
import { useApi, useMutation } from "@/lib/useApi";

export default function NewClientPage() {
  const router = useRouter();
  const { me, can } = useSession();
  const users = useApi<UserOut[]>(can("admin.users.read") ? "/api/v1/admin/users" : null);
  const m = useMutation();
  const [f, setF] = useState({
    legal_name: "",
    short_name: "",
    lei: "",
    registration_number: "",
    country_of_incorporation: "",
    registered_address: "",
    industry_sector: "",
    client_type: "",
    risk_classification: "MEDIUM",
    internal_credit_rating: "",
    relationship_manager_id: "",
    is_restricted: false,
    notes: "",
  });
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) =>
    setF((s) => ({ ...s, [k]: e.target.value }));

  if (!can("client.create")) return <Empty>Your roles do not include permission to create clients (client.create).</Empty>;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const body: Record<string, unknown> = {
      legal_name: f.legal_name.trim(),
      country_of_incorporation: f.country_of_incorporation.trim().toUpperCase(),
      industry_sector: f.industry_sector.trim(),
      client_type: f.client_type,
      risk_classification: f.risk_classification,
      is_restricted: f.is_restricted,
    };
    for (const k of ["short_name", "lei", "registration_number", "registered_address", "internal_credit_rating", "relationship_manager_id", "notes"] as const) {
      const v = f[k].trim();
      if (v) body[k] = k === "lei" ? v.toUpperCase() : v;
    }
    const created = await m.run(() => api<ClientDetail>("/api/v1/clients", { method: "POST", body }));
    if (created) router.push(`/clients/${created.reference}`);
  };

  const rms = (users.data ?? []).filter((u) => u.is_active && u.roles.some((r) => r === "RELATIONSHIP_MANAGER" || r === "SALES"));

  return (
    <form onSubmit={submit} className="max-w-[900px]">
      <PageHeader
        eyebrow="Client Intelligence"
        title="New client"
        subtitle="Creates a legal entity as PROSPECT with KYC not started. Compliance moves it through onboarding."
        actions={
          <>
            <ButtonLink href="/clients">Cancel</ButtonLink>
            <Button type="submit" variant="primary" disabled={m.pending || !f.legal_name || !f.country_of_incorporation || !f.industry_sector || !f.client_type}>
              {m.pending ? "Creating…" : "Create client"}
            </Button>
          </>
        }
      />
      <div className="space-y-3.5">
        <Panel title="Legal entity">
          <div className="grid grid-cols-2 gap-3.5">
            <Field label="Legal name" className="col-span-2">
              <Input value={f.legal_name} onChange={set("legal_name")} maxLength={200} required />
            </Field>
            <Field label="Short name">
              <Input value={f.short_name} onChange={set("short_name")} maxLength={80} />
            </Field>
            <Field label="LEI" hint="ISO 17442, 20 characters; check digits are validated.">
              <Input value={f.lei} onChange={set("lei")} maxLength={20} className="font-mono" />
            </Field>
            <Field label="Registration number">
              <Input value={f.registration_number} onChange={set("registration_number")} maxLength={40} />
            </Field>
            <Field label="Country of incorporation" hint="ISO 3166-1 alpha-2, e.g. GB">
              <Input value={f.country_of_incorporation} onChange={set("country_of_incorporation")} maxLength={2} className="uppercase" required />
            </Field>
            <Field label="Registered address" className="col-span-2">
              <Input value={f.registered_address} onChange={set("registered_address")} />
            </Field>
          </div>
        </Panel>
        <Panel title="Classification & coverage">
          <div className="grid grid-cols-3 gap-3.5">
            <Field label="Client type">
              <Select value={f.client_type} onChange={set("client_type")} required>
                <option value="">Select…</option>
                {CLIENT_TYPES.map((t) => (
                  <option key={t} value={t}>
                    {label(t)}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Industry sector">
              <Input value={f.industry_sector} onChange={set("industry_sector")} maxLength={64} required />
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
            <Field label="Internal credit rating">
              <Input value={f.internal_credit_rating} onChange={set("internal_credit_rating")} maxLength={8} />
            </Field>
            <Field label="Relationship manager" hint={users.data ? undefined : "Defaults to you; an administrator can reassign coverage."}>
              {users.data ? (
                <Select value={f.relationship_manager_id} onChange={set("relationship_manager_id")}>
                  <option value="">Me ({me.full_name})</option>
                  {rms
                    .filter((u) => u.id !== me.id)
                    .map((u) => (
                      <option key={u.id} value={u.id}>
                        {u.full_name}
                      </option>
                    ))}
                </Select>
              ) : (
                <Input value={me.full_name} disabled />
              )}
            </Field>
            <Field label="Information barrier">
              <label className="flex h-8 cursor-pointer items-center gap-2 text-fog">
                <input type="checkbox" checked={f.is_restricted} onChange={(e) => setF((s) => ({ ...s, is_restricted: e.target.checked }))} className="accent-brand" />
                Restricted client
              </label>
            </Field>
            <Field label="Notes" className="col-span-3">
              <Textarea value={f.notes} onChange={set("notes")} />
            </Field>
          </div>
        </Panel>
        <ErrorBox error={m.error} />
      </div>
    </form>
  );
}
