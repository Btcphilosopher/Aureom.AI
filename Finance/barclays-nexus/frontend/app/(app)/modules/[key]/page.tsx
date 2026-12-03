"use client";

import Link from "next/link";
import { useParams } from "next/navigation";

import { useSession } from "@/components/session";
import { Empty, PageHeader, Panel, Pill } from "@/components/ui";

/** Planned workspaces: the delivery plan only. Never sample or mock figures. */
export default function ModulePage() {
  const { key } = useParams<{ key: string }>();
  const { nav } = useSession();
  const section = nav.sections.find((s) => s.key === key);

  if (!section) {
    return <Empty>This workspace does not exist or is not available to your roles.</Empty>;
  }

  return (
    <div className="max-w-[860px]">
      <PageHeader eyebrow={section.group} title={section.label} subtitle={section.summary} actions={<Pill>Phase {section.phase}</Pill>} />
      <Panel>
        <div className="flex gap-4">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded border border-dashed border-line-2 text-steel-2">
            <svg viewBox="0 0 16 16" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden>
              <rect x="2.5" y="2.5" width="11" height="11" rx="1" />
              <path d="M5 8h6M8 5v6" />
            </svg>
          </div>
          <div>
            <div className="text-[15px] font-semibold text-white">Not built yet — Phase {section.phase}</div>
            <p className="mt-1 text-fog">
              {section.label} is part of the Phase {section.phase} delivery. Until then this workspace intentionally shows no figures: nothing here
              would be backed by real records, and Nexus does not display placeholder or sample data.
            </p>
            <p className="mt-2 text-[12px] text-steel">
              Access is already governed by the <span className="font-mono text-fog">{section.permission}</span> permission, so entitlements carry over
              when the module ships.
            </p>
            <div className="mt-3 flex gap-3 text-[12.5px]">
              <Link href="/transactions" className="nx-link">
                Transaction Records
              </Link>
              <Link href="/approvals" className="nx-link">
                Approvals
              </Link>
            </div>
          </div>
        </div>
      </Panel>
    </div>
  );
}
