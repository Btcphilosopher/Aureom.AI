import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, type Row } from "../api/client";
import { DataTable } from "../components/DataTable";
import { Button, Card, Checkbox, ChildId, DemoTag, ErrorNote, Field, FilterBar, Input, Modal, Notice, PageHeader, SelectField, StatusPill, Tabs, visibleTab, TextField, Textarea } from "../components/ui";
import { useAuth } from "../lib/auth";
import { fmtDate, fmtDateTime, humanise } from "../lib/format";
import { useAction, useDebounced, useLoad } from "../lib/hooks";
import { enumOpts, opt } from "../lib/refdata";

type Tab = "institutions" | "hierarchy" | "users" | "roles" | "ids" | "reconciliation";

export function Administration() {
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const tabs: { id: Tab; label: string; hidden?: boolean }[] = [
    { id: "institutions", label: "Institutions" },
    { id: "hierarchy", label: "Network hierarchy" },
    { id: "users", label: "Users", hidden: !can("admin.users") },
    { id: "roles", label: "Roles & permissions", hidden: !can("admin.users") },
    { id: "ids", label: "Child ID schemes", hidden: !can("admin.institutions") || !can("student.read") },
    { id: "reconciliation", label: "Identity reconciliation", hidden: !can("identity.reconcile") },
  ];
  const tab = visibleTab(params.get("tab"), tabs);
  return (
    <div>
      <PageHeader title="Administration" subtitle="Institutions, network hierarchy, users and roles, Child ID configuration and identity reconciliation." />
      <Tabs tabs={tabs} value={tab} onChange={(t) => setParams({ tab: t })} />
      {tab === "institutions" && <Institutions />}
      {tab === "hierarchy" && <Hierarchy />}
      {tab === "users" && <Users />}
      {tab === "roles" && <Roles />}
      {tab === "ids" && <IdSchemes />}
      {tab === "reconciliation" && <Reconciliation />}
    </div>
  );
}

/* ------------------------------------------------------------------ institutions */

const INST_TYPES = ["NURSERY", "PRIMARY", "SECONDARY", "SIXTH_FORM", "FURTHER_EDUCATION", "INDEPENDENT", "SPECIAL", "INTERNATIONAL", "ALL_THROUGH"];

function Institutions() {
  const { can } = useAuth();
  const list = useLoad<Row[]>(() => api.get<Row[]>("/institutions"), []);
  const groups = useLoad<Row[]>(() => api.get<Row[]>("/institution-groups"), []);
  const [creating, setCreating] = useState(false);
  const [campusFor, setCampusFor] = useState<Row | null>(null);
  return (
    <div>
      {can("admin.institutions") && (
        <div className="mb-3 flex justify-end">
          <Button variant="primary" onClick={() => setCreating(true)}>Add institution…</Button>
        </div>
      )}
      <ErrorNote error={list.error} />
      <DataTable
        rows={list.data}
        loading={list.loading}
        rowKey={(r) => r.id}
        columns={[
          { key: "code", header: "Code", render: (r) => <span className="child-id">{r.code}</span> },
          { key: "name", header: "Name", render: (r) => <span>{r.name} {r.is_demo && <DemoTag />}</span> },
          { key: "institution_type", header: "Type", render: (r) => humanise(r.institution_type) },
          { key: "group", header: "Group", render: (r) => r.group ?? "—" },
          { key: "headteacher", header: "Headteacher", render: (r) => r.headteacher ?? "—" },
          { key: "active_pupils", header: "Pupils", align: "right" },
          { key: "campuses", header: "Campuses", sortable: false, render: (r) => (r.campuses as Row[]).map((c) => c.name).join(", ") || "—" },
          { key: "participating", header: "Participating", render: (r) => (r.participating ? "Yes" : "No") },
          { key: "x", header: "", sortable: false, render: (r) => (can("admin.institutions") ? <Button variant="ghost" onClick={() => setCampusFor(r)}>Add campus</Button> : null) },
        ]}
      />
      <NewInstitution open={creating} onClose={() => setCreating(false)} groups={groups.data ?? []} onDone={list.reload} />
      <CampusDialog inst={campusFor} onClose={() => setCampusFor(null)} onDone={list.reload} />
    </div>
  );
}

function NewInstitution({ open, onClose, groups, onDone }: { open: boolean; onClose: () => void; groups: Row[]; onDone: () => void }) {
  const [f, setF] = useState({ name: "", code: "", institution_type: "PRIMARY", group_id: "", address: "", phone: "", email: "", headteacher: "", year_group_codes: "R,Y1,Y2,Y3,Y4,Y5,Y6" });
  const act = useAction();
  const save = () =>
    act.run(async () => {
      await api.post("/institutions", {
        ...Object.fromEntries(Object.entries(f).map(([k, v]) => [k, v === "" ? null : v])),
        year_group_codes: f.year_group_codes.split(",").map((s) => s.trim()).filter(Boolean),
        participating: true,
      });
      onDone();
      onClose();
    });
  return (
    <Modal open={open} onClose={onClose} wide title="Add institution" footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={act.busy || !f.name || !f.code} onClick={save}>Create</Button></>}>
      <div className="grid grid-cols-3 gap-3">
        <TextField label="Name" value={f.name} onChange={(v) => setF({ ...f, name: v })} required />
        <TextField label="Code" value={f.code} onChange={(v) => setF({ ...f, code: v.toUpperCase() })} required hint="Capitals, digits and hyphens" />
        <SelectField label="Type" value={f.institution_type} onChange={(v) => setF({ ...f, institution_type: v })} options={enumOpts(INST_TYPES)} />
        <SelectField label="Group / trust" value={f.group_id} onChange={(v) => setF({ ...f, group_id: v })} placeholder="—" options={opt(groups.filter((g) => g.level === "GROUP"))} />
        <TextField label="Headteacher" value={f.headteacher} onChange={(v) => setF({ ...f, headteacher: v })} />
        <TextField label="Email" type="email" value={f.email} onChange={(v) => setF({ ...f, email: v })} />
        <TextField label="Phone" value={f.phone} onChange={(v) => setF({ ...f, phone: v })} />
        <TextField label="Address" value={f.address} onChange={(v) => setF({ ...f, address: v })} />
        <TextField label="Year groups" value={f.year_group_codes} onChange={(v) => setF({ ...f, year_group_codes: v })} hint="Comma-separated codes: N, R, Y1…Y13" />
      </div>
      <ErrorNote error={act.error} />
    </Modal>
  );
}

function CampusDialog({ inst, onClose, onDone }: { inst: Row | null; onClose: () => void; onDone: () => void }) {
  const [name, setName] = useState("");
  const [address, setAddress] = useState("");
  const act = useAction();
  return (
    <Modal open={!!inst} onClose={onClose} title={`Add campus · ${inst?.name ?? ""}`} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={act.busy || !name} onClick={() => act.run(async () => { await api.post(`/institutions/${inst!.id}/campuses`, { name, address: address || null }); onDone(); onClose(); })}>Add</Button></>}>
      <div className="grid grid-cols-2 gap-3">
        <TextField label="Name" value={name} onChange={setName} required />
        <TextField label="Address" value={address} onChange={setAddress} />
      </div>
      <ErrorNote error={act.error} />
    </Modal>
  );
}

/* ------------------------------------------------------------------ hierarchy */

function Hierarchy() {
  const { can } = useAuth();
  const groups = useLoad<Row[]>(() => api.get<Row[]>("/institution-groups"), []);
  const insts = useLoad<Row[]>(() => api.get<Row[]>("/institutions"), []);
  const [f, setF] = useState({ name: "", code: "", level: "GROUP", parent_id: "" });
  const act = useAction();
  const children = (pid: string | null) => (groups.data ?? []).filter((g) => (g.parent_id ?? null) === pid);
  const render = (g: Row, depth: number): React.ReactNode => (
    <li key={g.id} style={{ marginLeft: depth * 20 }} className="py-1">
      <span className="rounded bg-table-100 px-1.5 py-0.5 text-[10px] font-semibold tracking-wide text-graphite-700">{g.level}</span> <b>{g.name}</b> <span className="child-id text-xs text-graphite-500">{g.code}</span>
      <ul>
        {(insts.data ?? []).filter((i) => i.group_id === g.id).map((i) => (
          <li key={i.id} style={{ marginLeft: 20 }} className="py-0.5 text-sm">
            <span className="rounded bg-steel-50 px-1.5 py-0.5 text-[10px] font-semibold text-steel-800">SCHOOL</span> {i.name}
            {(i.campuses as Row[]).length > 0 && <span className="text-graphite-500"> · campuses: {(i.campuses as Row[]).map((c) => c.name).join(", ")}</span>}
          </li>
        ))}
        {children(g.id).map((c) => render(c, 1))}
      </ul>
    </li>
  );
  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
      <div className="xl:col-span-2">
        <Card title="Network → authority → group → school → campus">
          <p className="mb-2 text-xs text-graphite-500">Departments, year groups and classes sit beneath each school (see Year Groups &amp; Classes).</p>
          <ul>{children(null).map((g) => render(g, 0))}</ul>
        </Card>
      </div>
      {can("admin.institutions") && (
        <Card title="Add network level">
          <div className="space-y-3">
            <TextField label="Name" value={f.name} onChange={(v) => setF({ ...f, name: v })} />
            <TextField label="Code" value={f.code} onChange={(v) => setF({ ...f, code: v.toUpperCase() })} />
            <SelectField label="Level" value={f.level} onChange={(v) => setF({ ...f, level: v })} options={enumOpts(["NETWORK", "AUTHORITY", "GROUP"])} />
            <SelectField label="Parent" value={f.parent_id} onChange={(v) => setF({ ...f, parent_id: v })} placeholder="—" options={opt(groups.data)} />
            <Button variant="primary" disabled={act.busy || !f.name || !f.code} onClick={() => act.run(async () => { await api.post("/institution-groups", { ...f, parent_id: f.parent_id || null }); setF({ name: "", code: "", level: "GROUP", parent_id: "" }); groups.reload(); })}>Add</Button>
            <ErrorNote error={act.error} />
          </div>
        </Card>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ users */

function Users() {
  const users = useLoad<Row[]>(() => api.get<Row[]>("/users"), []);
  const [q, setQ] = useState("");
  const dq = useDebounced(q);
  const [open, setOpen] = useState<Row | null>(null);
  const [creating, setCreating] = useState(false);
  const rows = (users.data ?? []).filter((u) => !dq || `${u.full_name} ${u.email} ${u.job_title}`.toLowerCase().includes(dq.toLowerCase()));
  return (
    <div>
      <FilterBar>
        <Field label="Search">{(id) => <Input id={id} value={q} onChange={(e) => setQ(e.target.value)} />}</Field>
        <div className="ml-auto"><Button variant="primary" onClick={() => setCreating(true)}>Add user…</Button></div>
      </FilterBar>
      <ErrorNote error={users.error} />
      <DataTable
        rows={rows}
        loading={users.loading}
        rowKey={(r) => r.id}
        onRowClick={setOpen}
        columns={[
          { key: "full_name", header: "Name", render: (r) => <span>{r.full_name} {r.is_demo && <DemoTag />}</span> },
          { key: "email", header: "Email" },
          { key: "job_title", header: "Job title", render: (r) => r.job_title ?? "—" },
          { key: "roles", header: "Roles", sortable: false, render: (r) => (r.roles as Row[]).map((x) => `${x.role_name}${x.institution ? ` @ ${x.institution}` : x.group ? ` @ ${x.group}` : ""}`).join("; ") },
          { key: "mfa_enabled", header: "MFA", render: (r) => (r.mfa_enabled ? "On" : "Off") },
          { key: "last_login_at", header: "Last sign-in", render: (r) => fmtDateTime(r.last_login_at) },
          { key: "state", header: "State", sortable: false, render: (r) => <StatusPill value={r.locked ? "LOCKED" : r.is_active ? "ACTIVE" : "INACTIVE"} /> },
        ]}
      />
      {open && <UserDialog user={open} onClose={() => setOpen(null)} onChanged={() => { users.reload(); setOpen(null); }} />}
      <NewUser open={creating} onClose={() => setCreating(false)} onDone={users.reload} />
    </div>
  );
}

function RoleAssigner({ userId, onDone }: { userId: string; onDone: () => void }) {
  const roles = useLoad<Row[]>(() => api.get<Row[]>("/roles"), []);
  const insts = useLoad<Row[]>(() => api.get<Row[]>("/institutions"), []);
  const groups = useLoad<Row[]>(() => api.get<Row[]>("/institution-groups"), []);
  const [f, setF] = useState({ role_code: "TEACHER", scope_type: "INSTITUTION", institution_id: "", group_id: "" });
  const act = useAction();
  return (
    <div>
      <div className="grid grid-cols-4 items-end gap-2">
        <SelectField label="Role" value={f.role_code} onChange={(v) => setF({ ...f, role_code: v })} options={opt(roles.data, (r) => r.name, (r) => r.code)} />
        <SelectField label="Scope" value={f.scope_type} onChange={(v) => setF({ ...f, scope_type: v })} options={enumOpts(["INSTITUTION", "GROUP", "GLOBAL"])} />
        {f.scope_type === "INSTITUTION" && <SelectField label="Institution" value={f.institution_id} onChange={(v) => setF({ ...f, institution_id: v })} placeholder="Choose…" options={opt(insts.data)} />}
        {f.scope_type === "GROUP" && <SelectField label="Group" value={f.group_id} onChange={(v) => setF({ ...f, group_id: v })} placeholder="Choose…" options={opt(groups.data)} />}
        {f.scope_type === "GLOBAL" && <div />}
        <Button disabled={act.busy} onClick={() => act.run(async () => { await api.post(`/users/${userId}/roles`, { role_code: f.role_code, scope_type: f.scope_type, institution_id: f.scope_type === "INSTITUTION" ? f.institution_id || null : null, group_id: f.scope_type === "GROUP" ? f.group_id || null : null }); onDone(); })}>Assign role</Button>
      </div>
      <ErrorNote error={act.error} />
    </div>
  );
}

function UserDialog({ user, onClose, onChanged }: { user: Row; onClose: () => void; onChanged: () => void }) {
  const [f, setF] = useState({ full_name: user.full_name, job_title: user.job_title ?? "" });
  const act = useAction();
  const run = (fn: () => Promise<unknown>) => act.run(async () => { await fn(); onChanged(); });
  return (
    <Modal open onClose={onClose} wide title={user.full_name}>
      <div className="space-y-4">
        <div className="grid grid-cols-3 items-end gap-2">
          <TextField label="Full name" value={f.full_name} onChange={(v) => setF({ ...f, full_name: v })} />
          <TextField label="Job title" value={f.job_title} onChange={(v) => setF({ ...f, job_title: v })} />
          <Button disabled={act.busy} onClick={() => run(() => api.patch(`/users/${user.id}`, { full_name: f.full_name, job_title: f.job_title || null }))}>Save</Button>
        </div>
        <div className="flex gap-2">
          {user.locked && <Button onClick={() => run(() => api.post(`/users/${user.id}/unlock`))}>Unlock account</Button>}
          <Button variant={user.is_active ? "danger" : "secondary"} onClick={() => run(() => api.patch(`/users/${user.id}`, { is_active: !user.is_active }))}>{user.is_active ? "Deactivate account" : "Reactivate account"}</Button>
        </div>
        <ErrorNote error={act.error} />
        <Card title="Role assignments" padded={false}>
          <DataTable
            dense
            rows={user.roles}
            rowKey={(r) => r.id}
            columns={[
              { key: "role_name", header: "Role" },
              { key: "scope_type", header: "Scope", render: (r) => humanise(r.scope_type) },
              { key: "target", header: "Applies to", sortable: false, render: (r) => r.institution ?? r.group ?? "Whole network" },
              { key: "x", header: "", sortable: false, render: (r) => <Button variant="ghost" disabled={act.busy} onClick={() => run(() => api.del(`/role-assignments/${r.id}`))}>Remove</Button> },
            ]}
          />
          <div className="p-4"><RoleAssigner userId={user.id} onDone={onChanged} /></div>
        </Card>
      </div>
    </Modal>
  );
}

function NewUser({ open, onClose, onDone }: { open: boolean; onClose: () => void; onDone: () => void }) {
  const [f, setF] = useState({ email: "", full_name: "", job_title: "", password: "" });
  const act = useAction();
  return (
    <Modal open={open} onClose={onClose} title="Add user" footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={act.busy || !f.email || !f.full_name || f.password.length < 12} onClick={() => act.run(async () => { await api.post("/users", { ...f, job_title: f.job_title || null }); onDone(); onClose(); })}>Create</Button></>}>
      <div className="grid grid-cols-2 gap-3">
        <TextField label="Email" type="email" value={f.email} onChange={(v) => setF({ ...f, email: v })} required />
        <TextField label="Full name" value={f.full_name} onChange={(v) => setF({ ...f, full_name: v })} required />
        <TextField label="Job title" value={f.job_title} onChange={(v) => setF({ ...f, job_title: v })} />
        <TextField label="Initial password" type="password" value={f.password} onChange={(v) => setF({ ...f, password: v })} required hint="At least 12 characters; the user should change it at first sign-in." />
      </div>
      <p className="mt-2 text-xs text-graphite-500">Assign roles after creating the account. Users have no access until a role is assigned (least privilege).</p>
      <ErrorNote error={act.error} />
    </Modal>
  );
}

/* ------------------------------------------------------------------ roles */

function Roles() {
  const roles = useLoad<Row[]>(() => api.get<Row[]>("/roles"), []);
  const perms = useLoad<Row[] | Row>(() => api.get<Row[]>("/permissions"), []);
  const list: Row[] = Array.isArray(perms.data) ? perms.data : [];
  return (
    <div className="space-y-4">
      <ErrorNote error={roles.error} />
      <DataTable
        rows={roles.data}
        loading={roles.loading}
        rowKey={(r) => r.code}
        columns={[
          { key: "name", header: "Role" },
          { key: "description", header: "Description" },
          { key: "permissions", header: "Permissions", sortable: false, render: (r) => <span className="text-xs text-graphite-700">{(r.permissions as string[]).join(", ")}</span> },
        ]}
      />
      {list.length > 0 && (
        <Card title="Permission catalogue" padded={false}>
          <DataTable dense rows={list} rowKey={(r) => r.code} columns={[{ key: "code", header: "Permission", render: (r) => <code className="text-xs">{r.code}</code> }, { key: "description", header: "Meaning" }, { key: "is_sensitive", header: "Sensitive", render: (r) => (r.is_sensitive ? "Yes" : "") }]} />
        </Card>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ id schemes */

function IdSchemes() {
  const list = useLoad<Row[]>(() => api.get<Row[]>("/id-schemes"), []);
  const [f, setF] = useState({ name: "", prefix: "", digits: "8", separator: "-", check_digit: false, allocation: "SEQUENTIAL" });
  const act = useAction();
  const example = `${f.prefix || "XXX"}${f.separator}${"0".repeat(Math.max(0, Number(f.digits) - 1))}1${f.check_digit ? "·c" : ""}`;
  return (
    <div className="space-y-4">
      <Notice>
        Child IDs are allocated by the database inside a locked transaction, so two registrations can never receive the same ID. Issued IDs are permanent: they cannot be edited, deleted or reused, even if a record is merged. IDs are never derived from a child's name or date of birth.
      </Notice>
      <ErrorNote error={list.error} />
      <DataTable
        rows={list.data}
        loading={list.loading}
        rowKey={(r) => r.id}
        columns={[
          { key: "name", header: "Scheme" },
          { key: "example", header: "Format", render: (r) => <span className="child-id">{r.example}</span> },
          { key: "allocation", header: "Allocation", render: (r) => humanise(r.allocation) },
          { key: "check_digit", header: "Check digit", render: (r) => (r.check_digit ? "Luhn" : "None") },
          { key: "issued_count", header: "Issued", align: "right" },
          { key: "is_default", header: "Default", render: (r) => (r.is_default ? "Yes" : "") },
        ]}
      />
      <Card title="New ID scheme">
        <div className="grid grid-cols-3 gap-3">
          <TextField label="Name" value={f.name} onChange={(v) => setF({ ...f, name: v })} />
          <TextField label="Prefix" value={f.prefix} onChange={(v) => setF({ ...f, prefix: v.toUpperCase() })} hint="2–10 capitals or digits" />
          <TextField label="Digits" type="number" value={f.digits} onChange={(v) => setF({ ...f, digits: v })} />
          <SelectField label="Separator" value={f.separator} onChange={(v) => setF({ ...f, separator: v })} options={[{ value: "-", label: "Hyphen (-)" }, { value: "/", label: "Slash (/)" }, { value: "", label: "None" }]} />
          <SelectField label="Allocation" value={f.allocation} onChange={(v) => setF({ ...f, allocation: v })} options={[{ value: "SEQUENTIAL", label: "Sequential" }, { value: "RANDOM", label: "Random (non-guessable)" }]} />
          <div className="pt-5"><Checkbox label="Append Luhn check digit" checked={f.check_digit} onChange={(v) => setF({ ...f, check_digit: v })} /></div>
        </div>
        <div className="mt-3 flex items-center gap-3">
          <span className="text-sm text-graphite-500">Example: <span className="child-id text-graphite-900">{example}</span></span>
          <Button variant="primary" disabled={act.busy || !f.name || f.prefix.length < 2} onClick={() => act.run(async () => { await api.post("/id-schemes", { ...f, digits: Number(f.digits) }); list.reload(); })}>Create scheme</Button>
        </div>
        <ErrorNote error={act.error} />
      </Card>
    </div>
  );
}

/* ------------------------------------------------------------------ reconciliation */

function Reconciliation() {
  const cases = useLoad<Row[]>(() => api.get<Row[]>("/identity/reconciliations"), []);
  const [open, setOpen] = useState<Row | null>(null);
  const act = useAction();
  const [scanResult, setScanResult] = useState<number | null>(null);
  return (
    <div>
      <div className="mb-3 flex items-center justify-between">
        <p className="text-sm text-graphite-500">Possible duplicate records awaiting a human decision. The system never merges records automatically.</p>
        <Button disabled={act.busy} onClick={() => act.run(async () => { const r = await api.post<Row>("/identity/scan"); setScanResult(r.opened); cases.reload(); })}>Scan for duplicates</Button>
      </div>
      {scanResult !== null && <Notice tone="success">Scan complete: {scanResult} new case(s) opened.</Notice>}
      <ErrorNote error={cases.error || act.error} />
      <DataTable
        rows={cases.data}
        loading={cases.loading}
        rowKey={(r) => r.id}
        onRowClick={setOpen}
        empty="No reconciliation cases."
        columns={[
          { key: "primary", header: "Record A", sortable: false, render: (r) => <span><ChildId id={r.primary.child_id} /> {r.primary.legal_name}</span> },
          { key: "candidate", header: "Record B", sortable: false, render: (r) => <span><ChildId id={r.candidate.child_id} /> {r.candidate.legal_name}</span> },
          { key: "score", header: "Match", align: "right", render: (r) => `${Math.round(r.score * 100)}%` },
          { key: "source", header: "Raised by", render: (r) => humanise(r.source) },
          { key: "status", header: "Status", render: (r) => <StatusPill value={r.status} /> },
          { key: "decision", header: "Decision", render: (r) => humanise(r.decision) },
        ]}
      />
      {open && <CaseDialog c={open} onClose={() => setOpen(null)} onDone={() => { cases.reload(); setOpen(null); }} />}
    </div>
  );
}

function CaseDialog({ c, onClose, onDone }: { c: Row; onClose: () => void; onDone: () => void }) {
  const [note, setNote] = useState("");
  const act = useAction();
  const side = (r: Row, label: string) => (
    <Card title={label}>
      <dl className="space-y-1 text-sm">
        {[
          ["Child ID", <ChildId id={r.child_id} studentId={r.student_id} />],
          ["Legal name", r.legal_name],
          ["Preferred name", r.preferred_name ?? "—"],
          ["Date of birth", fmtDate(r.date_of_birth)],
          ["Postcode", r.postcode ?? "—"],
          ["Status", <StatusPill value={r.status} />],
          ["School", r.school ?? "—"],
          ["Year group", r.year_group ?? "—"],
          ["Registered", fmtDate(r.registered)],
        ].map(([k, v]) => (
          <div key={String(k)} className="flex justify-between gap-3 border-b border-table-100 pb-1"><dt className="text-graphite-500">{k}</dt><dd>{v}</dd></div>
        ))}
      </dl>
    </Card>
  );
  return (
    <Modal open onClose={onClose} wide title="Identity reconciliation">
      <div className="space-y-3">
        <p className="text-sm">Why these were matched: {(c.reasons as string[]).join("; ")}</p>
        <div className="grid grid-cols-2 gap-3">
          {side(c.primary, "Record A (surviving record)")}
          {side(c.candidate, "Record B")}
        </div>
        {c.status === "OPEN" ? (
          <>
            <Notice tone="warning">
              Merging keeps the surviving record's Child ID. The other Child ID is retired, kept as a legacy identifier and permanently reserved — it will still find the child. All history from both records is preserved.
            </Notice>
            <Field label="Decision note and evidence *">{(id) => <Textarea id={id} value={note} onChange={(e) => setNote(e.target.value)} />}</Field>
            <div className="flex justify-end gap-2">
              <Button disabled={act.busy || note.trim().length < 3} onClick={() => act.run(async () => { await api.post(`/identity/reconciliations/${c.id}/decide`, { decision: "NOT_DUPLICATE", note }); onDone(); })}>Not the same child</Button>
              <Button
                variant="primary"
                disabled={act.busy || note.trim().length < 5}
                onClick={() => act.run(async () => { await api.post(`/identity/reconciliations/${c.id}/decide`, { decision: "MERGE", note }); onDone(); })}
              >
                Merge B into {c.primary.child_id}
              </Button>
            </div>
          </>
        ) : (
          <p className="text-sm">Decision: {humanise(c.decision)} — {c.decision_note}</p>
        )}
        <ErrorNote error={act.error} />
      </div>
    </Modal>
  );
}
