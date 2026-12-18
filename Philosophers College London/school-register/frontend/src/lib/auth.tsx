import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, setUnauthorisedHandler, token, type Row } from "../api/client";

export interface Institution {
  id: string;
  name: string;
  code: string;
  type: string;
  is_demo: boolean;
}

export interface Me {
  id: string;
  email: string;
  full_name: string;
  job_title: string | null;
  mfa_enabled: boolean;
  roles: { role: string; role_name: string; scope_type: string; institution: string | null; group: string | null }[];
  permissions: string[];
  institutions: Institution[];
  global_scope: boolean;
  mfa_enrolment_required: boolean;
  demo_mode: boolean;
}

interface AuthState {
  me: Me | null;
  ready: boolean;
  login: (email: string, password: string) => Promise<{ mfaChallenge?: string }>;
  verifyMfa: (challenge: string, code: string) => Promise<void>;
  logout: () => Promise<void>;
  refresh: () => Promise<void>;
  can: (perm: string) => boolean;
  /** The institution the user is currently working in ("" = all in scope). */
  institutionId: string;
  setInstitutionId: (id: string) => void;
}

const AuthContext = createContext<AuthState | null>(null);
const INST_KEY = "pcl.register.institution";

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [ready, setReady] = useState(false);
  const [institutionId, setInst] = useState<string>(() => sessionStorage.getItem(INST_KEY) ?? "");

  const setInstitutionId = useCallback((id: string) => {
    sessionStorage.setItem(INST_KEY, id);
    setInst(id);
  }, []);

  const refresh = useCallback(async () => {
    if (!token.get()) {
      setMe(null);
      setReady(true);
      return;
    }
    try {
      const m = await api.get<Me>("/auth/me");
      setMe(m);
      // A single-school user always works in their own school.
      if (!m.global_scope && m.institutions.length === 1) setInstitutionId(m.institutions[0].id);
      else if (institutionId && !m.global_scope && !m.institutions.some((i) => i.id === institutionId)) setInstitutionId("");
    } catch {
      token.clear();
      setMe(null);
    } finally {
      setReady(true);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    setUnauthorisedHandler(() => {
      token.clear();
      setMe(null);
    });
    refresh();
    return () => setUnauthorisedHandler(null);
  }, [refresh]);

  const login = useCallback(
    async (email: string, password: string) => {
      const r = await api.post<Row>("/auth/login", { email, password });
      if (r.mfa_required) return { mfaChallenge: r.mfa_challenge as string };
      token.set(r.access_token);
      await refresh();
      return {};
    },
    [refresh],
  );

  const verifyMfa = useCallback(
    async (challenge: string, code: string) => {
      const r = await api.post<Row>("/auth/mfa/verify", { challenge, code });
      token.set(r.access_token);
      await refresh();
    },
    [refresh],
  );

  const logout = useCallback(async () => {
    try {
      await api.post("/auth/logout");
    } catch {
      /* session may already be gone */
    }
    token.clear();
    sessionStorage.removeItem(INST_KEY);
    setMe(null);
  }, []);

  const value = useMemo<AuthState>(() => {
    const perms = new Set(me?.permissions ?? []);
    return {
      me,
      ready,
      login,
      verifyMfa,
      logout,
      refresh,
      can: (p: string) => perms.has(p),
      institutionId,
      setInstitutionId,
    };
  }, [me, ready, login, verifyMfa, logout, refresh, institutionId, setInstitutionId]);

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth outside AuthProvider");
  return ctx;
}
