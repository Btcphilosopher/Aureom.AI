import { useState, type FormEvent, type ReactNode } from "react";
import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { api, type Row } from "../api/client";
import { useAuth } from "../lib/auth";
import { cls } from "../lib/format";
import { AssistantPanel } from "./AssistantPanel";

interface NavItem {
  to: string;
  label: string;
  perm?: string | string[];
  icon: ReactNode;
}

/* Minimal line icons (16px, currentColor). */
const I = (d: string) => (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
    <path d={d} />
  </svg>
);

export const NAV: NavItem[] = [
  { to: "/", label: "Dashboard", perm: "stats.read", icon: I("M2 9h4v5H2zM6 5h4v9H6zM10 2h4v12h-4z") },
  { to: "/register", label: "School Register", perm: "register.read", icon: I("M3 2h10v12H3zM5 5h6M5 8h6M5 11h4") },
  { to: "/search", label: "Child ID Search", perm: "student.read", icon: I("M7 12A5 5 0 1 0 7 2a5 5 0 0 0 0 10zM14 14l-3.5-3.5") },
  { to: "/admissions", label: "Admissions", perm: "admissions.read", icon: I("M8 3v10M3 8h10") },
  { to: "/journey", label: "Educational Journey", perm: "student.read", icon: I("M2 12c3 0 3-8 6-8s3 8 6 8M2 12h0M14 12h0") },
  { to: "/academic-years", label: "Academic Years", perm: "register.read", icon: I("M2 4h12v10H2zM2 7h12M5 2v3M11 2v3") },
  { to: "/classes", label: "Year Groups & Classes", perm: "register.read", icon: I("M2 3h5v5H2zM9 3h5v5H9zM2 10h5v4H2zM9 10h5v4H9z") },
  { to: "/attendance", label: "Attendance", perm: "attendance.read", icon: I("M3 8l3 3 7-7M3 14h10") },
  { to: "/academic", label: "Academic Records", perm: "academic.read", icon: I("M8 2l6 3-6 3-6-3zM4 6.5V10c0 1.5 8 1.5 8 0V6.5") },
  { to: "/guardians", label: "Parents & Guardians", perm: "guardian.read", icon: I("M5 7a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM11 7a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM1 14c0-3 8-3 8 0M8 14c0-3 7-3 7 0") },
  { to: "/transfers", label: "Transfers", perm: "transfer.read", icon: I("M2 5h10l-3-3M14 11H4l3 3") },
  { to: "/alumni", label: "Leaving & Alumni", perm: "alumni.read", icon: I("M8 2v8M4 6l4 4 4-4M2 14h12") },
  { to: "/reports", label: "Reports & Analytics", perm: "stats.read", icon: I("M2 14V2M2 14h12M5 10l3-3 2 2 4-5") },
  { to: "/documents", label: "Documents", perm: "documents.read", icon: I("M4 2h5l3 3v9H4zM9 2v3h3") },
  { to: "/admin", label: "Administration", perm: ["admin.institutions", "admin.users", "identity.reconcile", "academic_year.manage"], icon: I("M8 10a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM8 1v2M8 13v2M1 8h2M13 8h2M3 3l1.5 1.5M11.5 11.5L13 13M3 13l1.5-1.5M11.5 4.5L13 3") },
  { to: "/security", label: "Security & Audit", icon: I("M8 1l6 2v5c0 3.5-3 6-6 7-3-1-6-3.5-6-7V3z") },
];

export function navAllowed(item: NavItem, can: (p: string) => boolean): boolean {
  if (!item.perm) return true;
  return Array.isArray(item.perm) ? item.perm.some(can) : can(item.perm);
}

function QuickFind() {
  const [q, setQ] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const nav = useNavigate();
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const v = q.trim();
    if (!v) return;
    setErr(null);
    // An exact Child ID (including retired IDs) goes straight to the profile.
    if (/^[A-Za-z]{2,10}[-/ ]?\d{4,15}$/.test(v)) {
      try {
        const r = await api.get<Row>(`/students/lookup/${encodeURIComponent(v)}`);
        nav(`/students/${r.student_id}`);
        setQ("");
        return;
      } catch {
        /* fall through to search */
      }
    }
    nav(`/search?q=${encodeURIComponent(v)}`);
  };
  return (
    <form onSubmit={submit} role="search" className="relative">
      <label htmlFor="quickfind" className="sr-only">
        Find a child by Child ID or name
      </label>
      <input
        id="quickfind"
        value={q}
        onChange={(e) => setQ(e.target.value)}
        placeholder="Child ID or name…"
        className="h-8 w-72 rounded border border-graphite-300 bg-white px-2.5 text-sm placeholder:text-graphite-400 focus:border-steel-600 focus:outline-none"
      />
      {err && <span className="absolute top-9 left-0 text-xs text-alert-700">{err}</span>}
    </form>
  );
}

export function Layout() {
  const { me, can, logout, institutionId, setInstitutionId } = useAuth();
  const [assistantOpen, setAssistantOpen] = useState(false);
  const nav = useNavigate();
  if (!me) return null;
  const items = NAV.filter((n) => navAllowed(n, can));
  const showPicker = me.global_scope || me.institutions.length > 1;

  return (
    <div className="flex h-full flex-col">
      {me.demo_mode && (
        <div className="bg-amber-50 px-4 py-1 text-center text-xs font-medium text-amber-700" role="note">
          DEMONSTRATION ENVIRONMENT — all children, families, staff and schools shown are entirely fictional.
        </div>
      )}
      <div className="flex min-h-0 flex-1">
        <aside className="flex w-60 shrink-0 flex-col bg-navy-900 text-white">
          <div className="border-b border-navy-700 px-4 py-4">
            <div className="text-[11px] font-semibold tracking-[0.14em] text-steel-100 uppercase">Philosopher's College London</div>
            <div className="mt-0.5 text-base font-semibold">School Register</div>
          </div>
          <nav aria-label="Main" className="flex-1 overflow-y-auto py-2">
            {items.map((n) => (
              <NavLink
                key={n.to}
                to={n.to}
                end={n.to === "/"}
                className={({ isActive }) =>
                  cls(
                    "flex items-center gap-2.5 border-l-[3px] px-4 py-[7px] text-[13px]",
                    isActive ? "border-steel-100 bg-navy-800 font-semibold text-white" : "border-transparent text-steel-100/80 hover:bg-navy-800 hover:text-white",
                  )
                }
              >
                {n.icon}
                {n.label}
              </NavLink>
            ))}
          </nav>
          <div className="border-t border-navy-700 px-4 py-3 text-xs text-steel-100/70">
            One child. One permanent identity.
            <br />
            One continuous educational record.
          </div>
        </aside>

        <div className="flex min-w-0 flex-1 flex-col">
          <header className="flex h-12 shrink-0 items-center justify-between gap-3 border-b border-rule bg-white px-5">
            <div className="flex items-center gap-3">
              {can("student.read") && <QuickFind />}
              {showPicker && (
                <select
                  aria-label="Working institution"
                  value={institutionId}
                  onChange={(e) => setInstitutionId(e.target.value)}
                  className="h-8 max-w-64 rounded border border-graphite-300 bg-white px-2 text-sm"
                >
                  <option value="">{me.global_scope ? "All institutions" : "All my institutions"}</option>
                  {me.institutions.map((i) => (
                    <option key={i.id} value={i.id}>
                      {i.name}
                    </option>
                  ))}
                </select>
              )}
              {!showPicker && me.institutions[0] && <span className="text-sm text-graphite-700">{me.institutions[0].name}</span>}
            </div>
            <div className="flex items-center gap-3">
              {can("ai.use") && (
                <button
                  type="button"
                  onClick={() => setAssistantOpen((v) => !v)}
                  aria-pressed={assistantOpen}
                  className={cls("h-8 rounded border px-3 text-sm", assistantOpen ? "border-steel-700 bg-steel-50 text-steel-800" : "border-graphite-300 text-graphite-700 hover:bg-table-50")}
                >
                  Assistant
                </button>
              )}
              <div className="text-right leading-tight">
                <div className="text-sm font-medium">{me.full_name}</div>
                <div className="text-[11px] text-graphite-500">{me.roles.map((r) => r.role_name).join(", ") || me.job_title}</div>
              </div>
              <button
                type="button"
                onClick={async () => {
                  await logout();
                  nav("/login");
                }}
                className="h-8 rounded border border-graphite-300 px-3 text-sm text-graphite-700 hover:bg-table-50"
              >
                Sign out
              </button>
            </div>
          </header>
          {me.mfa_enrolment_required && (
            <div className="border-b border-amber-600/30 bg-amber-50 px-5 py-1.5 text-xs text-amber-700">
              ▲ Your role requires multi-factor authentication. Set it up under{" "}
              <NavLink to="/security?tab=account" className="underline">
                Security &amp; Audit → My account
              </NavLink>
              .
            </div>
          )}
          <div className="flex min-h-0 flex-1">
            <main className="min-w-0 flex-1 overflow-y-auto bg-white px-6 py-5">
              <Outlet />
            </main>
            {assistantOpen && <AssistantPanel onClose={() => setAssistantOpen(false)} />}
          </div>
        </div>
      </div>
    </div>
  );
}
