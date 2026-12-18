import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api, download, type Row } from "../api/client";
import { DataTable } from "../components/DataTable";
import { Button, Card, Checkbox, ChildId, DefList, ErrorNote, Field, FilterBar, Input, Modal, Notice, PageHeader, SelectField, StatusPill, Tabs, visibleTab, TextField, Textarea } from "../components/ui";
import { useAuth } from "../lib/auth";
import { fmtDate, fmtDateTime, humanise, today } from "../lib/format";
import { useAction, useDebounced, useLoad } from "../lib/hooks";
import { enumOpts } from "../lib/refdata";

type Tab = "account" | "audit" | "dsr" | "retention" | "access";

export function Security() {
  const { can } = useAuth();
  const [params, setParams] = useSearchParams();
  const tabs: { id: Tab; label: string; hidden?: boolean }[] = [
    { id: "account", label: "My account" },
    { id: "audit", label: "Audit log", hidden: !can("audit.read") },
    { id: "dsr", label: "Data subject requests", hidden: !can("governance.manage") },
    { id: "retention", label: "Retention", hidden: !can("governance.manage") },
    { id: "access", label: "Access review", hidden: !can("admin.users") },
  ];
  const tab = visibleTab(params.get("tab") ?? (can("audit.read") ? "audit" : "account"), tabs);
  return (
    <div>
      <PageHeader title="Security & Audit" subtitle="Multi-factor authentication, sessions, the tamper-evident audit trail, and UK GDPR / Data Protection Act 2018 governance." />
      <Tabs tabs={tabs} value={tab} onChange={(t) => setParams({ tab: t })} />
      {tab === "account" && <Account />}
      {tab === "audit" && <AuditLog />}
      {tab === "dsr" && <Dsr />}
      {tab === "retention" && <Retention />}
      {tab === "access" && <AccessReview />}
    </div>
  );
}

/* ------------------------------------------------------------------ account */

function Account() {
  const { me, refresh } = useAuth();
  const sessions = useLoad<Row[]>(() => api.get<Row[]>("/auth/sessions"), []);
  const [setup, setSetup] = useState<Row | null>(null);
  const [code, setCode] = useState("");
  const [pw, setPw] = useState({ current_password: "", new_password: "" });
  const [msg, setMsg] = useState<string | null>(null);
  const act = useAction();
  if (!me) return null;
  return (
    <div className="space-y-4">
      {msg && <Notice tone="success">{msg}</Notice>}
      <ErrorNote error={act.error} />
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        <Card title="Profile">
          <DefList
            items={[
              ["Name", me.full_name],
              ["Email", me.email],
              ["Job title", me.job_title ?? "—"],
              ["Roles", me.roles.map((r) => `${r.role_name}${r.institution ? ` @ ${r.institution}` : r.group ? ` @ ${r.group}` : ""}`).join("; ") || "None"],
              ["Scope", me.global_scope ? "Whole network" : `${me.institutions.length} institution(s)`],
              ["Multi-factor authentication", me.mfa_enabled ? "Enabled" : "Not enabled"],
            ]}
          />
        </Card>
        <Card title="Multi-factor authentication">
          {me.mfa_enabled ? (
            <div className="space-y-2">
              <p className="text-sm">An authenticator app code is required at each sign-in.</p>
              <div className="flex items-end gap-2">
                <TextField label="Current 6-digit code to disable" value={code} onChange={setCode} />
                <Button variant="danger" disabled={act.busy || code.length !== 6} onClick={() => act.run(async () => { await api.post("/auth/mfa/disable", { code }); setCode(""); setMsg("Multi-factor authentication disabled."); await refresh(); })}>Disable</Button>
              </div>
            </div>
          ) : setup ? (
            <div className="space-y-2">
              <p className="text-sm">Scan this code with an authenticator app, then enter the 6-digit code it shows.</p>
              {/* Server-generated SVG from the segno library; contains only the otpauth URI. */}
              <div className="h-44 w-44 rounded border border-rule bg-white p-2 [&>svg]:h-full [&>svg]:w-full" dangerouslySetInnerHTML={{ __html: setup.qr_svg }} />
              <p className="text-xs text-graphite-500">Or enter the key manually: <span className="child-id select-all">{setup.secret}</span></p>
              <div className="flex items-end gap-2">
                <TextField label="6-digit code" value={code} onChange={setCode} />
                <Button variant="primary" disabled={act.busy || code.length !== 6} onClick={() => act.run(async () => { await api.post("/auth/mfa/enable", { code }); setSetup(null); setCode(""); setMsg("Multi-factor authentication is now enabled."); await refresh(); })}>Confirm</Button>
              </div>
            </div>
          ) : (
            <div className="space-y-2">
              <p className="text-sm">Protect your account with a time-based one-time code (TOTP).{me.mfa_enrolment_required && " Your role requires it."}</p>
              <Button variant="primary" disabled={act.busy} onClick={() => act.run(async () => setSetup(await api.post<Row>("/auth/mfa/setup")))}>Set up MFA</Button>
            </div>
          )}
        </Card>
        <Card title="Change password">
          <div className="grid grid-cols-2 items-end gap-2">
            <TextField label="Current password" type="password" value={pw.current_password} onChange={(v) => setPw({ ...pw, current_password: v })} />
            <TextField label="New password" type="password" value={pw.new_password} onChange={(v) => setPw({ ...pw, new_password: v })} hint="At least 12 characters, not a common password" />
          </div>
          <Button className="mt-3" disabled={act.busy || pw.new_password.length < 12} onClick={() => act.run(async () => { await api.post("/auth/password", pw); setPw({ current_password: "", new_password: "" }); setMsg("Password changed. Other sessions have been signed out."); sessions.reload(); })}>Change password</Button>
        </Card>
        <Card title="Recent sessions" padded={false}>
          <DataTable
            dense
            rows={sessions.data}
            loading={sessions.loading}
            rowKey={(r) => r.id}
            columns={[
              { key: "created_at", header: "Started", render: (r) => fmtDateTime(r.created_at) },
              { key: "last_seen_at", header: "Last active", render: (r) => fmtDateTime(r.last_seen_at) },
              { key: "ip_address", header: "IP" },
              { key: "mfa_verified", header: "MFA", render: (r) => (r.mfa_verified ? "Yes" : "No") },
              { key: "state", header: "", sortable: false, render: (r) => (r.current ? <StatusPill value="ACTIVE" label="This session" /> : r.revoked ? <StatusPill value="CANCELLED" label="Ended" /> : null) },
            ]}
          />
        </Card>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ audit */

function AuditLog() {
  const [action, setAction] = useState("");
  const [user, setUser] = useState("");
  const da = useDebounced(action);
  const du = useDebounced(user);
  const log = useLoad<Row[]>(() => api.get<Row[]>("/audit", { action: da || undefined, user_email: du || undefined, limit: 300 }), [da, du]);
  const [verify, setVerify] = useState<Row | null>(null);
  const [detail, setDetail] = useState<Row | null>(null);
  const act = useAction();
  return (
    <div>
      <FilterBar>
        <Field label="Action starts with">{(id) => <Input id={id} value={action} onChange={(e) => setAction(e.target.value)} placeholder="e.g. student., export., transfer." />}</Field>
        <Field label="User email">{(id) => <Input id={id} value={user} onChange={(e) => setUser(e.target.value)} />}</Field>
        <div className="ml-auto pb-0.5">
          <Button disabled={act.busy} onClick={() => act.run(async () => setVerify(await api.get<Row>("/audit/verify")))}>Verify audit chain integrity</Button>
        </div>
      </FilterBar>
      {verify && (verify.valid ? <Notice tone="success">Audit chain intact: {verify.checked.toLocaleString("en-GB")} entries verified. No entry has been altered or removed.</Notice> : <ErrorNote error={`Audit chain broken at entry ${verify.broken_at_id}. Investigate immediately.`} />)}
      <ErrorNote error={log.error || act.error} />
      <DataTable
        dense
        rows={log.data}
        loading={log.loading}
        rowKey={(r) => String(r.id)}
        onRowClick={setDetail}
        columns={[
          { key: "id", header: "#", align: "right" },
          { key: "occurred_at", header: "When", render: (r) => fmtDateTime(r.occurred_at) },
          { key: "user", header: "Who", render: (r) => r.user ?? humanise(r.actor_type) },
          { key: "action", header: "Action", render: (r) => <code className="text-xs">{r.action}</code> },
          { key: "entity_type", header: "Record", render: (r) => humanise(r.entity_type) },
          { key: "purpose", header: "Purpose", render: (r) => r.purpose ?? "—" },
          { key: "ip_address", header: "IP", render: (r) => r.ip_address ?? "—" },
          { key: "entry_hash", header: "Hash", render: (r) => <span className="child-id text-xs text-graphite-500">{r.entry_hash}</span> },
        ]}
      />
      <Modal open={!!detail} onClose={() => setDetail(null)} title={`Audit entry #${detail?.id ?? ""}`}>
        {detail && <pre className="overflow-x-auto rounded bg-table-50 p-3 text-xs">{JSON.stringify(detail, null, 2)}</pre>}
      </Modal>
    </div>
  );
}

/* ------------------------------------------------------------------ DSR */

function Dsr() {
  const list = useLoad<Row[]>(() => api.get<Row[]>("/governance/dsr"), []);
  const [creating, setCreating] = useState(false);
  const [open, setOpen] = useState<Row | null>(null);
  return (
    <div>
      <div className="mb-3 flex items-center justify-between">
        <p className="text-sm text-graphite-500">Requests under UK GDPR Articles 15–22. Statutory deadline: one calendar month from receipt (extendable).</p>
        <Button variant="primary" onClick={() => setCreating(true)}>Log a request…</Button>
      </div>
      <ErrorNote error={list.error} />
      <DataTable
        rows={list.data}
        loading={list.loading}
        rowKey={(r) => r.id}
        onRowClick={setOpen}
        empty="No requests."
        columns={[
          { key: "reference", header: "Reference", render: (r) => <span className="child-id text-xs">{r.reference}</span> },
          { key: "request_type", header: "Type", render: (r) => humanise(r.request_type) },
          { key: "requester_name", header: "Requester" },
          { key: "child_id", header: "Child", render: (r) => (r.child_id ? <ChildId id={r.child_id} studentId={r.student_id} /> : "—") },
          { key: "received_on", header: "Received", render: (r) => fmtDate(r.received_on) },
          { key: "due_on", header: "Due", render: (r) => <span className={r.overdue ? "font-semibold text-alert-700" : ""}>{fmtDate(r.due_on)}{r.overdue && " ▲ overdue"}</span> },
          { key: "identity_verified", header: "ID verified", render: (r) => (r.identity_verified ? "Yes" : "No") },
          { key: "status", header: "Status", render: (r) => <StatusPill value={r.status} /> },
        ]}
      />
      <NewDsr open={creating} onClose={() => setCreating(false)} onDone={list.reload} />
      {open && <DsrDialog dsr={open} onClose={() => setOpen(null)} onDone={() => { list.reload(); setOpen(null); }} />}
    </div>
  );
}

function NewDsr({ open, onClose, onDone }: { open: boolean; onClose: () => void; onDone: () => void }) {
  const [f, setF] = useState({ request_type: "ACCESS", requester_name: "", requester_relationship: "Parent with parental responsibility", received_on: today(), description: "" });
  const [childQ, setChildQ] = useState("");
  const dq = useDebounced(childQ);
  const found = useLoad<Row[]>(dq.length >= 2 ? () => api.get<Row[]>("/students/search", { q: dq, limit: 8 }) : null, [dq]);
  const [student, setStudent] = useState<Row | null>(null);
  const act = useAction();
  return (
    <Modal open={open} onClose={onClose} wide title="Log a data subject request" footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" disabled={act.busy || !f.requester_name} onClick={() => act.run(async () => { await api.post("/governance/dsr", { ...f, student_id: student?.student_id ?? null, description: f.description || null }); onDone(); onClose(); })}>Log request</Button></>}>
      <div className="grid grid-cols-2 gap-3">
        <SelectField label="Type" value={f.request_type} onChange={(v) => setF({ ...f, request_type: v })} options={enumOpts(["ACCESS", "RECTIFICATION", "ERASURE", "RESTRICTION", "OBJECTION", "PORTABILITY"])} />
        <TextField label="Received" type="date" value={f.received_on} onChange={(v) => setF({ ...f, received_on: v })} />
        <TextField label="Requester name" value={f.requester_name} onChange={(v) => setF({ ...f, requester_name: v })} required />
        <TextField label="Relationship to child" value={f.requester_relationship} onChange={(v) => setF({ ...f, requester_relationship: v })} />
        <div>
          <TextField label="Child concerned" value={student ? `${student.child_id} ${student.name}` : childQ} onChange={(v) => { setStudent(null); setChildQ(v); }} placeholder="Child ID or name" />
          {!student && (found.data ?? []).length > 0 && (
            <ul className="mt-1 rounded border border-rule text-sm">
              {found.data!.map((r) => (
                <li key={r.student_id}><button type="button" className="w-full px-2 py-1 text-left hover:bg-table-50" onClick={() => setStudent(r)}><span className="child-id">{r.child_id}</span> {r.name}</button></li>
              ))}
            </ul>
          )}
        </div>
      </div>
      <div className="mt-3"><Field label="Description">{(id) => <Textarea id={id} value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} />}</Field></div>
      <ErrorNote error={act.error} />
    </Modal>
  );
}

function DsrDialog({ dsr, onClose, onDone }: { dsr: Row; onClose: () => void; onDone: () => void }) {
  const [f, setF] = useState({ status: dsr.status, identity_verified: !!dsr.identity_verified, outcome: dsr.outcome ?? "" });
  const act = useAction();
  return (
    <Modal open onClose={onClose} wide title={`${dsr.reference} · ${humanise(dsr.request_type)}`}>
      <div className="space-y-3">
        <DefList items={[["Requester", `${dsr.requester_name} (${dsr.requester_relationship})`], ["Child", dsr.child_id ?? "—"], ["Received", fmtDate(dsr.received_on)], ["Due", fmtDate(dsr.due_on)], ["Description", dsr.description ?? "—"]]} />
        {dsr.request_type === "ERASURE" && <Notice tone="warning">Statutory educational records are retained under the retention schedule. Erasure is assessed case by case; the permanent Child ID is never reissued.</Notice>}
        <div className="grid grid-cols-3 items-end gap-3">
          <SelectField label="Status" value={f.status} onChange={(v) => setF({ ...f, status: v })} options={enumOpts(["RECEIVED", "VERIFYING", "IN_PROGRESS", "COMPLETED", "REFUSED", "EXTENDED"])} />
          <div className="pb-1.5"><Checkbox label="Requester identity verified" checked={f.identity_verified} onChange={(v) => setF({ ...f, identity_verified: v })} /></div>
          <TextField label="Outcome" value={f.outcome} onChange={(v) => setF({ ...f, outcome: v })} />
        </div>
        <div className="flex justify-between">
          <Button
            disabled={act.busy || dsr.request_type !== "ACCESS" || !dsr.student_id}
            onClick={() => act.run(() => download(`/governance/dsr/${dsr.id}/subject-access-export`, undefined, `${dsr.reference}.json`))}
            title={dsr.identity_verified ? "" : "Verify the requester's identity first"}
          >
            Generate subject access export
          </Button>
          <Button variant="primary" disabled={act.busy} onClick={() => act.run(async () => { await api.patch(`/governance/dsr/${dsr.id}`, { ...f, outcome: f.outcome || null }); onDone(); })}>Save</Button>
        </div>
        <ErrorNote error={act.error} />
      </div>
    </Modal>
  );
}

/* ------------------------------------------------------------------ retention */

function Retention() {
  const r = useLoad<Row>(() => api.get("/governance/retention"), []);
  return (
    <div className="space-y-4">
      <ErrorNote error={r.error} />
      <Card title="Retention schedule" padded={false}>
        <DataTable
          rows={r.data?.policies}
          loading={r.loading}
          rowKey={(x) => x.id}
          columns={[
            { key: "description", header: "Record type" },
            { key: "trigger_event", header: "From", render: (x) => humanise(x.trigger_event) },
            { key: "retention_years", header: "Years", align: "right" },
            { key: "action", header: "Then", render: (x) => humanise(x.action) },
            { key: "legal_basis", header: "Basis" },
          ]}
        />
      </Card>
      <Card title="Records due for review" padded={false}>
        <p className="px-4 pt-3 text-xs text-graphite-500">Records are reviewed by a person before any action. Nothing is deleted automatically.</p>
        <DataTable
          rows={r.data?.due_for_review}
          loading={r.loading}
          rowKey={(x, i) => `${x.record_type}-${x.student_id ?? i}`}
          empty="Nothing due for review."
          columns={[
            { key: "record_type", header: "Record type", render: (x) => humanise(x.record_type) },
            { key: "child_id", header: "Child ID", render: (x) => (x.child_id ? <ChildId id={x.child_id} studentId={x.student_id} /> : "—") },
            { key: "reason", header: "Reason" },
            { key: "action", header: "Proposed", render: (x) => humanise(x.action) },
          ]}
        />
      </Card>
    </div>
  );
}

/* ------------------------------------------------------------------ access review */

function AccessReview() {
  const r = useLoad<Row[]>(() => api.get<Row[]>("/governance/access-review"), []);
  const [onlyDue, setOnlyDue] = useState(true);
  const act = useAction();
  const rows = (r.data ?? []).filter((x) => !onlyDue || x.review_due || x.sensitive_permissions.length > 0);
  return (
    <div>
      <div className="mb-3 flex items-center justify-between">
        <Checkbox label="Show only accounts due for review or holding sensitive permissions" checked={onlyDue} onChange={setOnlyDue} />
        <span className="text-xs text-graphite-500">{(r.data ?? []).filter((x) => x.dormant).length} dormant account(s)</span>
      </div>
      <ErrorNote error={r.error || act.error} />
      <DataTable
        rows={rows}
        loading={r.loading}
        rowKey={(x) => x.user_id}
        columns={[
          { key: "name", header: "Name" },
          { key: "email", header: "Email" },
          { key: "roles", header: "Roles", sortable: false, render: (x) => (x.roles as Row[]).map((y) => `${y.role} (${y.target ?? humanise(y.scope)})`).join("; ") },
          { key: "sensitive_permissions", header: "Sensitive permissions", sortable: false, render: (x) => <span className="text-xs">{(x.sensitive_permissions as string[]).join(", ") || "—"}</span> },
          { key: "mfa_enabled", header: "MFA", render: (x) => (x.mfa_enabled ? "On" : <span className="text-amber-700">Off</span>) },
          { key: "last_login_at", header: "Last sign-in", render: (x) => (x.dormant ? <span className="text-amber-700">Dormant</span> : fmtDateTime(x.last_login_at)) },
          { key: "last_access_review_at", header: "Last reviewed", render: (x) => fmtDate(x.last_access_review_at) },
          { key: "x", header: "", sortable: false, render: (x) => <Button variant="ghost" disabled={act.busy} onClick={() => act.run(async () => { await api.post(`/governance/access-review/${x.user_id}/confirm`); r.reload(); })}>Confirm access</Button> },
        ]}
      />
    </div>
  );
}
