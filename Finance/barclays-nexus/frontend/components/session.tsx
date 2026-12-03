"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";

import { api, ApiError } from "@/lib/api";
import type { Me, Navigation, SystemInfo } from "@/lib/types";

interface SessionValue {
  me: Me;
  nav: Navigation;
  info: SystemInfo | null;
  can: (permission: string) => boolean;
  canAny: (...permissions: string[]) => boolean;
  refresh: () => Promise<void>;
  landing: string;
}

const SessionContext = createContext<SessionValue | null>(null);

export function useSession(): SessionValue {
  const value = useContext(SessionContext);
  if (!value) throw new Error("useSession must be used inside <SessionProvider>");
  return value;
}

export function SessionProvider({ children, fallback }: { children: React.ReactNode; fallback: React.ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [nav, setNav] = useState<Navigation | null>(null);
  const [info, setInfo] = useState<SystemInfo | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  const load = useCallback(
    () =>
      Promise.all([api<Me>("/api/v1/auth/me"), api<Navigation>("/api/v1/navigation")])
        .then(([m, n]) => {
          setMe(m);
          setNav(n);
          setError(null);
        })
        .catch((err: unknown) => {
          // A 401 already redirected to /login; anything else is shown with a retry.
          if (err instanceof ApiError && err.status !== 401) setError(err);
        })
        .finally(() => {
          api<SystemInfo>("/api/v1/system/info").then(setInfo, () => setInfo(null));
        }),
    [],
  );

  useEffect(() => {
    load();
  }, [load]);

  const value = useMemo<SessionValue | null>(() => {
    if (!me || !nav) return null;
    const perms = new Set(me.permissions);
    const first = nav.sections[0]?.path ?? nav.records[0]?.path ?? "/";
    return {
      me,
      nav,
      info,
      can: (p) => perms.has(p),
      canAny: (...ps) => ps.some((p) => perms.has(p)),
      refresh: load,
      landing: perms.has("dashboard.view") ? "/" : first,
    };
  }, [me, nav, info, load]);

  if (error) {
    return (
      <div className="flex h-screen items-center justify-center p-8 text-center">
        <div>
          <div className="text-[15px] font-semibold text-white">Unable to load your workspace</div>
          <div className="mt-1 text-steel">{error.message}</div>
          <button className="nx-link mt-3" onClick={() => void load()}>
            Retry
          </button>
        </div>
      </div>
    );
  }
  if (!value) return <>{fallback}</>;
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}
