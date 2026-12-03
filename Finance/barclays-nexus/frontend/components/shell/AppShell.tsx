"use client";

import clsx from "clsx";
import Link from "next/link";
import { useEffect, useState } from "react";

import { Wordmark } from "@/components/brand";
import { RealtimeProvider, useRealtime } from "@/components/realtime";
import { SessionProvider, useSession } from "@/components/session";
import { NotificationBell } from "@/components/shell/Notifications";
import { GlobalSearch } from "@/components/shell/Search";
import { Sidebar } from "@/components/shell/Sidebar";
import { UserMenu } from "@/components/shell/UserMenu";
import { label, londonClock } from "@/lib/format";

function LondonClock() {
  const [now, setNow] = useState<Date | null>(null);
  useEffect(() => {
    const tick = () => setNow(new Date());
    const first = setTimeout(tick, 0);
    const id = setInterval(tick, 1000);
    return () => {
      clearTimeout(first);
      clearInterval(id);
    };
  }, []);
  if (!now) return <span className="nx-num">--:--:--</span>;
  const c = londonClock(now);
  return (
    <span className="nx-num">
      {c.time} <span className="text-steel-2">{c.date} · London</span>
    </span>
  );
}

function StatusBar() {
  const { me, info } = useSession();
  const { state } = useRealtime();
  return (
    <footer className="flex h-7 shrink-0 items-center gap-5 border-t border-line bg-ink-900 px-3.5 text-[11px] text-steel">
      <span className="flex items-center gap-1.5" title="Realtime event stream">
        <span
          className={clsx(
            "h-2 w-2 rounded-full",
            state === "live" ? "bg-up shadow-[0_0_6px] shadow-up/70" : state === "connecting" ? "bg-warn" : "bg-down",
          )}
        />
        {state === "live" ? "Live" : state === "connecting" ? "Connecting" : "Offline — reconnecting"}
      </span>
      <span>
        Env: <span className="text-fog">{info?.environment ?? "—"}</span>
      </span>
      <span
        className="rounded-sm border border-warn/60 bg-warn/10 px-1.5 font-semibold tracking-wider text-warn"
        title={info?.notice ?? "Synthetic development data"}
      >
        {info?.data_mode ?? "SYNTHETIC"} DATA
      </span>
      <span className="hidden truncate text-steel-2 xl:inline">Not connected to markets, venues, payment systems or counterparties</span>
      <span className="ml-auto">
        <LondonClock />
      </span>
      <span>
        {me.full_name} <span className="text-steel-2">({me.roles.map(label).join(", ")})</span>
      </span>
      {info && <span className="text-steel-2">v{info.version}</span>}
    </footer>
  );
}

function TopBar() {
  const { landing } = useSession();
  return (
    <header className="flex h-12 shrink-0 items-center gap-4 border-b border-line bg-ink-900 px-3.5">
      <Link href={landing} className="flex w-[205px] shrink-0 items-center gap-2.5" aria-label="Home">
        <span className="h-5 w-[3px] rounded-full bg-brand" />
        <Wordmark />
      </Link>
      <GlobalSearch />
      <div className="ml-auto flex items-center gap-2">
        <NotificationBell />
        <div className="h-6 w-px bg-line" />
        <UserMenu />
      </div>
    </header>
  );
}

function Splash() {
  return (
    <div className="flex h-screen flex-col items-center justify-center gap-3">
      <Wordmark size="lg" />
      <span className="h-3 w-3 animate-spin rounded-full border-2 border-line-2 border-t-brand" />
    </div>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  return (
    <SessionProvider fallback={<Splash />}>
      <RealtimeProvider>
        <div className="flex h-screen flex-col overflow-hidden">
          <TopBar />
          <div className="flex min-h-0 flex-1">
            <Sidebar />
            <main className="min-w-0 flex-1 overflow-y-auto bg-ink-950 px-5 py-4">{children}</main>
          </div>
          <StatusBar />
        </div>
      </RealtimeProvider>
    </SessionProvider>
  );
}
