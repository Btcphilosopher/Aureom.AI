import { useEffect, useState } from "react";
import { api, type Row } from "../api/client";
import { DataTable } from "../components/DataTable";
import { Button, Card, ChildId, DemoTag, ErrorNote, Field, FilterBar, Input, Loading, Modal, PageHeader, SelectField, StatusPill, TextField } from "../components/ui";
import { useAuth } from "../lib/auth";
import { humanise } from "../lib/format";
import { useAction, useDebounced, useLoad } from "../lib/hooks";

export function Guardians() {
  const [q, setQ] = useState("");
  const dq = useDebounced(q);
  const list = useLoad<Row[]>(() => api.get<Row[]>("/guardians", { q: dq || undefined }), [dq]);
  const [openId, setOpenId] = useState<string | null>(null);
  return (
    <div>
      <PageHeader title="Parents & Guardians" subtitle="Contacts linked to children, with relationship history, parental responsibility and contact restrictions. Links are managed from each child's profile." />
      <FilterBar>
        <Field label="Search">{(id) => <Input id={id} value={q} onChange={(e) => setQ(e.target.value)} placeholder="Name, email or phone" className="w-72" />}</Field>
      </FilterBar>
      <ErrorNote error={list.error} />
      <DataTable
        rows={list.data}
        loading={list.loading}
        rowKey={(r) => r.id}
        onRowClick={(r) => setOpenId(r.id)}
        empty="No contacts found within your scope."
        columns={[
          { key: "name", header: "Name", render: (r) => <span>{r.name} {r.is_demo && <DemoTag />}</span> },
          { key: "email", header: "Email", render: (r) => r.email ?? "—" },
          { key: "phone_primary", header: "Phone", render: (r) => r.phone_primary ?? "—" },
          { key: "town", header: "Town", render: (r) => r.town ?? "—" },
          { key: "preferred_contact_method", header: "Preferred contact", render: (r) => humanise(r.preferred_contact_method) },
          { key: "children", header: "Children", align: "right" },
        ]}
      />
      {openId && <GuardianDialog id={openId} onClose={() => setOpenId(null)} onChanged={list.reload} />}
    </div>
  );
}

function GuardianDialog({ id, onClose, onChanged }: { id: string; onClose: () => void; onChanged: () => void }) {
  const { can } = useAuth();
  const g = useLoad<Row>(() => api.get(`/guardians/${id}`), [id]);
  const [f, setF] = useState<Row>({});
  const act = useAction();
  useEffect(() => {
    if (g.data) setF({ title: g.data.title ?? "", first_name: g.data.first_name, surname: g.data.surname, email: g.data.email ?? "", phone_primary: g.data.phone_primary ?? "", phone_secondary: g.data.phone_secondary ?? "", address_line1: g.data.address_line1 ?? "", town: g.data.town ?? "", postcode: g.data.postcode ?? "", preferred_contact_method: g.data.preferred_contact_method });
  }, [g.data]);
  const manage = can("guardian.manage");
  const save = () =>
    act.run(async () => {
      await api.patch(`/guardians/${id}`, Object.fromEntries(Object.entries(f).map(([k, v]) => [k, v === "" ? null : v])));
      g.reload();
      onChanged();
    });
  return (
    <Modal open onClose={onClose} wide title={g.data ? `${g.data.first_name} ${g.data.surname}` : "Contact"}>
      {!g.data ? (
        <Loading />
      ) : (
        <div className="space-y-4">
          <Card title="Contact details" actions={manage && <Button variant="primary" disabled={act.busy} onClick={save}>Save changes</Button>}>
            <div className="grid grid-cols-3 gap-3">
              {[
                ["title", "Title"],
                ["first_name", "First name"],
                ["surname", "Surname"],
                ["email", "Email"],
                ["phone_primary", "Phone"],
                ["phone_secondary", "Second phone"],
                ["address_line1", "Address"],
                ["town", "Town"],
                ["postcode", "Postcode"],
              ].map(([k, label]) =>
                manage ? (
                  <TextField key={k} label={label} value={f[k] ?? ""} onChange={(v) => setF({ ...f, [k]: v })} />
                ) : (
                  <div key={k}>
                    <div className="text-xs text-graphite-500">{label}</div>
                    <div className="text-sm">{f[k] || "—"}</div>
                  </div>
                ),
              )}
              {manage && (
                <SelectField label="Preferred contact" value={f.preferred_contact_method ?? "EMAIL"} onChange={(v) => setF({ ...f, preferred_contact_method: v })} options={["EMAIL", "PHONE", "SMS", "LETTER", "APP"].map((x) => ({ value: x, label: humanise(x) }))} />
              )}
            </div>
            <p className="mt-2 text-xs text-graphite-500">Changes are recorded in the audit log. Contact restrictions and legal orders are held on each child's relationship record.</p>
          </Card>
          <ErrorNote error={act.error} />
          <Card title="Linked children" padded={false}>
            <DataTable
              rows={g.data.children}
              rowKey={(r) => r.student_id + r.relationship_type}
              columns={[
                { key: "child_id", header: "Child ID", render: (r) => <ChildId id={r.child_id} studentId={r.student_id} /> },
                { key: "name", header: "Name" },
                { key: "relationship_type", header: "Relationship" },
                { key: "active", header: "Link", render: (r) => <StatusPill value={r.active ? "ACTIVE" : "ENDED"} /> },
              ]}
            />
          </Card>
        </div>
      )}
    </Modal>
  );
}
