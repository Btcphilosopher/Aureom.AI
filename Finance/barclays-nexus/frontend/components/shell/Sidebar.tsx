"use client";

import clsx from "clsx";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { useSession } from "@/components/session";
import type { NavSection } from "@/lib/types";

const GROUP_ORDER = ["Overview", "Commercial", "Quantitative", "Legal", "Operations", "Analytics", "Governance"];

function isActive(pathname: string, path: string): boolean {
  if (path === "/") return pathname === "/";
  return pathname === path || pathname.startsWith(`${path}/`);
}

function NavItem({ s, pathname }: { s: NavSection; pathname: string }) {
  // /admin should not stay highlighted while on /admin/audit (which has its own entry).
  const active = isActive(pathname, s.path) && !(s.path === "/admin" && pathname.startsWith("/admin/audit"));
  return (
    <Link
      href={s.path}
      title={s.summary}
      className={clsx(
        "group flex items-center justify-between gap-2 border-l-2 py-[5px] pl-3 pr-2 text-[12.5px] transition-colors",
        active
          ? "border-brand bg-brand/10 font-medium text-white"
          : "border-transparent text-fog/85 hover:bg-panel-2 hover:text-white",
      )}
    >
      <span className="truncate">{s.label}</span>
      {s.status === "planned" && (
        <span className="shrink-0 rounded-sm border border-line-2 px-1 text-[9.5px] font-semibold tracking-wider text-steel-2" title={`Delivered in Phase ${s.phase}`}>
          P{s.phase}
        </span>
      )}
      {s.status === "partial" && (
        <span className="shrink-0 text-[9.5px] font-semibold uppercase tracking-wider text-steel-2" title={`Core available; full scope in Phase ${s.phase}`}>
          core
        </span>
      )}
    </Link>
  );
}

export function Sidebar() {
  const { nav } = useSession();
  const pathname = usePathname();
  const groups = GROUP_ORDER.map((g) => ({ group: g, items: nav.sections.filter((s) => s.group === g) })).filter((g) => g.items.length);
  const ungrouped = nav.sections.filter((s) => !GROUP_ORDER.includes(s.group));

  return (
    <nav aria-label="Workspaces" className="flex h-full w-[232px] shrink-0 flex-col overflow-y-auto border-r border-line bg-ink-900 pb-4 pt-2">
      {[...groups, ...(ungrouped.length ? [{ group: "Other", items: ungrouped }] : [])].map(({ group, items }) => (
        <div key={group} className="mt-2.5">
          <div className="nx-label px-3.5 pb-1 text-[9.5px] text-steel-2">{group}</div>
          {items.map((s) => (
            <NavItem key={s.key} s={s} pathname={pathname} />
          ))}
        </div>
      ))}
      {nav.records.length > 0 && (
        <div className="mt-4 border-t border-line pt-2.5">
          <div className="nx-label px-3.5 pb-1 text-[9.5px] text-steel-2">Records</div>
          {nav.records.map((s) => (
            <NavItem key={s.key} s={s} pathname={pathname} />
          ))}
        </div>
      )}
    </nav>
  );
}
