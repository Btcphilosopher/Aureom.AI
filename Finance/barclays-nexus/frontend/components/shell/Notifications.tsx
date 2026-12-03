"use client";

import clsx from "clsx";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { api } from "@/lib/api";
import { isDomainEvent } from "@/lib/events";
import { relative } from "@/lib/format";
import type { NotificationList } from "@/lib/types";
import { useApi } from "@/lib/useApi";

const SEVERITY_DOT: Record<string, string> = {
  CRITICAL: "bg-down",
  WARNING: "bg-warn",
  ACTION: "bg-brand",
  INFO: "bg-steel",
};

export function NotificationBell() {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const { data, refetch } = useApi<NotificationList>("/api/v1/notifications", isDomainEvent);

  useEffect(() => {
    const id = setInterval(refetch, 60_000);
    return () => clearInterval(id);
  }, [refetch]);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => ref.current && !ref.current.contains(e.target as Node) && setOpen(false);
    window.addEventListener("mousedown", onDown);
    return () => window.removeEventListener("mousedown", onDown);
  }, [open]);

  const markRead = async (ids?: string[]) => {
    await api("/api/v1/notifications/read", { method: "POST", body: { ids: ids ?? null } }).catch(() => undefined);
    refetch();
  };

  const unread = data?.unread ?? 0;
  return (
    <div ref={ref} className="relative">
      <button
        aria-label={`Notifications (${unread} unread)`}
        onClick={() => setOpen((o) => !o)}
        className="relative flex h-8 w-8 items-center justify-center rounded text-steel hover:bg-panel-2 hover:text-white"
      >
        <svg viewBox="0 0 16 16" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="1.5">
          <path d="M4 11V7a4 4 0 0 1 8 0v4l1 1.5H3L4 11Z" />
          <path d="M6.5 14a1.5 1.5 0 0 0 3 0" />
        </svg>
        {unread > 0 && (
          <span className="nx-num absolute -right-0.5 -top-0.5 min-w-[16px] rounded-full bg-brand px-1 text-center text-[9.5px] font-bold leading-4 text-ink-950">
            {unread > 99 ? "99+" : unread}
          </span>
        )}
      </button>
      {open && (
        <div className="absolute right-0 top-10 z-40 w-[400px] rounded-md border border-line-2 bg-panel/95 shadow-2xl shadow-black/50 backdrop-blur">
          <div className="flex items-center justify-between border-b border-line px-3 py-2">
            <span className="nx-label">Notifications</span>
            {unread > 0 && (
              <button className="text-[11.5px] text-brand hover:underline" onClick={() => void markRead()}>
                Mark all read
              </button>
            )}
          </div>
          <div className="max-h-[440px] overflow-y-auto">
            {(data?.items ?? []).length === 0 && <div className="px-3 py-5 text-center text-steel-2">No notifications.</div>}
            {data?.items.map((n) => (
              <button
                key={n.id}
                onClick={() => {
                  setOpen(false);
                  if (!n.read_at) void markRead([n.id]);
                  if (n.link) router.push(n.link);
                }}
                className={clsx("flex w-full gap-2.5 border-b border-line/60 px-3 py-2 text-left hover:bg-panel-2", !n.read_at && "bg-brand/5")}
              >
                <span className={clsx("mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full", n.read_at ? "bg-line-2" : SEVERITY_DOT[n.severity])} />
                <span className="min-w-0 flex-1">
                  <span className={clsx("block truncate text-[12.5px]", n.read_at ? "text-fog/80" : "font-medium text-white")}>{n.title}</span>
                  {n.body && <span className="block truncate text-[11.5px] text-steel">{n.body}</span>}
                  <span className="mt-0.5 block text-[10.5px] text-steel-2">
                    {n.category} · {relative(n.created_at)}
                  </span>
                </span>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
