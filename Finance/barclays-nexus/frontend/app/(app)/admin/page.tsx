"use client";

import clsx from "clsx";
import { Fragment, useState } from "react";

import { useSession } from "@/components/session";
import { Button, Empty, ErrorBox, Field, Input, Loading, Modal, PageHeader, Panel, Pill, Select } from "@/components/ui";
import { api } from "@/lib/api";
import { label, relative } from "@/lib/format";
import type { Desk, PermissionOut, RoleOut, UserOut } from "@/lib/types";
import { useApi, useMutation } from "@/lib/useApi";

function isLocked(u: UserOut): boolean {
  return !!u.locked_until && new Date(u.locked_until).getTime() > Date.now();
}

function RolePicker({ roles, value, onChange }: { roles: RoleOut[]; value: string[]; onChange: (v: string[]) => void }) {
  return (
    <div className="grid grid-cols-2 gap-1">
      {roles.map((r) => (
        <label key={r.code} className="flex cursor-pointer items-start gap-2 rounded px-1.5 py-1 hover:bg-panel-2" title={r.description}>
          <input
            type="checkbox"
            className="mt-[3px] accent-brand"
            checked={value.includes(r.code)}
            onChange={(e) => onChange(e.target.checked ? [...value, r.code] : value.filter((c) => c !== r.code))}
          />
          <span>
            <span className="block text-fog">{r.name}</span>
            <span className="block text-[10.5px] text-steel-2">{r.permissions.length} permissions</span>
          </span>
        </label>
      ))}
    </div>
  );
}

function RolesModal({ user, roles, onClose, onDone }: { user: UserOut; roles: RoleOut[]; onClose: () => void; onDone: () => void }) {
  const [value, setValue] = useState<string[]>(user.roles);
  const m = useMutation();
  const submit = async () => {
    const res = await m.run(() => api<UserOut>(`/api/v1/admin/users/${user.id}/roles`, { method: "PUT", body: { roles: value } }));
    if (res) onDone();
  };
  return (
    <Modal
      open
      onClose={onClose}
      width={620}
      title={`Roles — ${user.full_name}`}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={m.pending || value.length === 0} onClick={() => void submit()}>
            Save roles
          </Button>
        </>
      }
    >
      <p className="text-[12px] text-steel">Role combinations are checked against segregation-of-duties rules. Changes revoke the user&apos;s active sessions.</p>
      <RolePicker roles={roles} value={value} onChange={setValue} />
      <ErrorBox error={m.error} />
    </Modal>
  );
}

function CreateUserModal({ roles, desks, onClose, onDone }: { roles: RoleOut[]; desks: Desk[]; onClose: () => void; onDone: () => void }) {
  const [f, setF] = useState({ username: "", email: "", full_name: "", password: "", job_title: "", desk_id: "", region: "" });
  const [userRoles, setUserRoles] = useState<string[]>([]);
  const m = useMutation();
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF((s) => ({ ...s, [k]: e.target.value }));
  const submit = async () => {
    const body: Record<string, unknown> = {
      username: f.username.trim().toLowerCase(),
      email: f.email.trim(),
      full_name: f.full_name.trim(),
      password: f.password,
      roles: userRoles,
    };
    if (f.job_title.trim()) body.job_title = f.job_title.trim();
    if (f.desk_id) body.desk_id = f.desk_id;
    if (f.region.trim()) body.region = f.region.trim().toUpperCase();
    const res = await m.run(() => api<UserOut>("/api/v1/admin/users", { method: "POST", body }));
    if (res) onDone();
  };
  return (
    <Modal
      open
      onClose={onClose}
      width={680}
      title="Create user"
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={m.pending || !f.username || !f.email || !f.full_name || !f.password || userRoles.length === 0} onClick={() => void submit()}>
            Create user
          </Button>
        </>
      }
    >
      <div className="grid grid-cols-2 gap-3">
        <Field label="Username" hint="Lowercase letters, digits, . _ -">
          <Input value={f.username} onChange={set("username")} autoComplete="off" />
        </Field>
        <Field label="Full name">
          <Input value={f.full_name} onChange={set("full_name")} />
        </Field>
        <Field label="Email">
          <Input type="email" value={f.email} onChange={set("email")} autoComplete="off" />
        </Field>
        <Field label="Initial password" hint="12+ characters, three character classes">
          <Input type="password" value={f.password} onChange={set("password")} autoComplete="new-password" />
        </Field>
        <Field label="Job title">
          <Input value={f.job_title} onChange={set("job_title")} />
        </Field>
        <div className="grid grid-cols-[1fr_80px] gap-2">
          <Field label="Desk">
            <Select value={f.desk_id} onChange={set("desk_id")}>
              <option value="">None</option>
              {desks.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.code}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Region">
            <Input value={f.region} onChange={set("region")} maxLength={8} placeholder="EMEA" />
          </Field>
        </div>
      </div>
      <div>
        <div className="nx-label mb-1">Roles</div>
        <RolePicker roles={roles} value={userRoles} onChange={setUserRoles} />
      </div>
      <ErrorBox error={m.error} />
    </Modal>
  );
}

function UsersTab() {
  const { me, can } = useSession();
  const [q, setQ] = useState("");
  const users = useApi<UserOut[]>("/api/v1/admin/users");
  const roles = useApi<RoleOut[]>(can("admin.roles.read") ? "/api/v1/admin/roles" : null);
  const desks = useApi<Desk[]>("/api/v1/refdata/desks");
  const [editing, setEditing] = useState<UserOut | null>(null);
  const [creating, setCreating] = useState(false);
  const toggle = useMutation();
  const manage = can("admin.users.manage");
  const deskCode = new Map((desks.data ?? []).map((d) => [d.id, d.code]));
  const roleName = new Map((roles.data ?? []).map((r) => [r.code, r.name]));

  const setActive = (u: UserOut, is_active: boolean) =>
    toggle.run(async () => {
      await api(`/api/v1/admin/users/${u.id}`, { method: "PATCH", body: { is_active } });
      users.refetch();
    });

  const needle = q.trim().toLowerCase();
  const rows = (users.data ?? []).filter(
    (u) => !needle || [u.username, u.full_name, u.email, u.job_title ?? "", ...u.roles].some((s) => s.toLowerCase().includes(needle)),
  );

  return (
    <Panel bodyClassName="p-0">
      <div className="flex items-center gap-2 border-b border-line px-3.5 py-3">
        <Input placeholder="Filter users…" value={q} onChange={(e) => setQ(e.target.value)} className="w-[280px]" aria-label="Filter users" />
        <span className="nx-num text-[12px] text-steel">{users.data ? `${rows.length} of ${users.data.length}` : ""}</span>
        {manage && roles.data && (
          <Button variant="primary" className="ml-auto" onClick={() => setCreating(true)}>
            Create user
          </Button>
        )}
      </div>
      <ErrorBox error={users.error ?? toggle.error} className="m-3" />
      {users.loading && !users.data ? (
        <Loading />
      ) : rows.length === 0 ? (
        <Empty>No users.</Empty>
      ) : (
        <table className="nx-table">
          <thead>
            <tr>
              <th>User</th>
              <th>Job title</th>
              <th>Desk</th>
              <th>Roles</th>
              <th>MFA</th>
              <th>Last sign-in</th>
              <th>Status</th>
              {manage && <th className="text-right">Actions</th>}
            </tr>
          </thead>
          <tbody>
            {rows.map((u) => (
              <tr key={u.id} className={clsx(!u.is_active && "opacity-55")}>
                <td>
                  <div className="text-white">{u.full_name}</div>
                  <div className="font-mono text-[11.5px] text-steel">{u.username}</div>
                </td>
                <td className="max-w-[220px] truncate">{u.job_title ?? "—"}</td>
                <td className="text-steel">{u.desk_id ? deskCode.get(u.desk_id) ?? "—" : "—"}</td>
                <td>
                  <div className="flex flex-wrap gap-1">
                    {u.roles.map((r) => (
                      <Pill key={r}>{roleName.get(r) ?? label(r)}</Pill>
                    ))}
                  </div>
                </td>
                <td>{u.mfa_enabled ? <Pill tone="good">On</Pill> : <span className="text-steel-2">Off</span>}</td>
                <td className="whitespace-nowrap text-steel">{u.last_login_at ? relative(u.last_login_at) : "Never"}</td>
                <td>
                  {u.is_active ? <Pill tone="good">Active</Pill> : <Pill tone="bad">Inactive</Pill>}
                  {isLocked(u) && (
                    <Pill tone="warn" className="ml-1">
                      Locked
                    </Pill>
                  )}
                </td>
                {manage && (
                  <td className="whitespace-nowrap text-right">
                    <span className="inline-flex gap-1.5">
                      <Button size="sm" disabled={!roles.data} onClick={() => setEditing(u)}>
                        Roles
                      </Button>
                      {u.id !== me.id &&
                        (u.is_active ? (
                          <Button size="sm" variant="ghost" className="text-[#e9a0a3] hover:text-[#f2b8ba]" disabled={toggle.pending} onClick={() => void setActive(u, false)}>
                            Deactivate
                          </Button>
                        ) : (
                          <Button size="sm" variant="approve" disabled={toggle.pending} onClick={() => void setActive(u, true)}>
                            Activate
                          </Button>
                        ))}
                    </span>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {editing && roles.data && (
        <RolesModal
          user={editing}
          roles={roles.data}
          onClose={() => setEditing(null)}
          onDone={() => {
            setEditing(null);
            users.refetch();
          }}
        />
      )}
      {creating && roles.data && (
        <CreateUserModal
          roles={roles.data}
          desks={desks.data ?? []}
          onClose={() => setCreating(false)}
          onDone={() => {
            setCreating(false);
            users.refetch();
          }}
        />
      )}
    </Panel>
  );
}

function MatrixTab() {
  const roles = useApi<RoleOut[]>("/api/v1/admin/roles");
  const perms = useApi<PermissionOut[]>("/api/v1/admin/permissions");
  if (roles.error || perms.error) return <ErrorBox error={roles.error ?? perms.error} />;
  if (!roles.data || !perms.data) return <Loading />;
  const roleList = roles.data;
  const byCategory = new Map<string, PermissionOut[]>();
  perms.data.forEach((p) => byCategory.set(p.category, [...(byCategory.get(p.category) ?? []), p]));
  const granted = new Map(roleList.map((r) => [r.code, new Set(r.permissions)]));
  return (
    <Panel title="Roles × permissions" note="Read-only view of the role catalogue. ● granted" bodyClassName="p-0">
      <div className="max-h-[calc(100vh-260px)] overflow-auto">
        <table className="nx-table">
          <thead>
            <tr>
              <th className="sticky left-0 z-20 bg-panel-2">Permission</th>
              {roleList.map((r) => (
                <th key={r.code} className="h-[118px] w-9 align-bottom" title={r.description}>
                  <span className="block whitespace-nowrap [writing-mode:vertical-rl] rotate-180">{r.name}</span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {[...byCategory.entries()].map(([cat, list]) => (
              <Fragment key={cat}>
                <tr>
                  <td colSpan={roleList.length + 1} className="sticky left-0 bg-ink-900 text-[10.5px] font-semibold uppercase tracking-wider text-steel">
                    {cat}
                  </td>
                </tr>
                {list.map((p) => (
                  <tr key={p.code}>
                    <td className="sticky left-0 z-10 bg-panel" title={p.description}>
                      <div className="font-mono text-[11.5px] text-fog">{p.code}</div>
                      <div className="max-w-[320px] truncate text-[10.5px] text-steel-2">{p.description}</div>
                    </td>
                    {roleList.map((r) => (
                      <td key={r.code} className="text-center">
                        {granted.get(r.code)?.has(p.code) ? <span className="text-brand" aria-label="granted">●</span> : <span className="text-line-2">·</span>}
                      </td>
                    ))}
                  </tr>
                ))}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

export default function AdminPage() {
  const { can } = useSession();
  const [tab, setTab] = useState<"users" | "roles">(can("admin.users.read") ? "users" : "roles");
  if (!can("admin.users.read") && !can("admin.roles.read")) return <Empty>Administration requires admin.users.read or admin.roles.read.</Empty>;
  return (
    <div>
      <PageHeader eyebrow="Governance" title="Administration" subtitle="Users, roles and segregation of duties. Every change is written to the audit log." />
      <div className="mb-3 flex gap-1 border-b border-line">
        {can("admin.users.read") && (
          <button onClick={() => setTab("users")} className={clsx("-mb-px border-b-2 px-3 py-2 text-[12.5px] font-medium", tab === "users" ? "border-brand text-white" : "border-transparent text-steel hover:text-fog")}>
            Users
          </button>
        )}
        {can("admin.roles.read") && (
          <button onClick={() => setTab("roles")} className={clsx("-mb-px border-b-2 px-3 py-2 text-[12.5px] font-medium", tab === "roles" ? "border-brand text-white" : "border-transparent text-steel hover:text-fog")}>
            Roles &amp; permissions
          </button>
        )}
      </div>
      {tab === "users" ? <UsersTab /> : <MatrixTab />}
    </div>
  );
}
