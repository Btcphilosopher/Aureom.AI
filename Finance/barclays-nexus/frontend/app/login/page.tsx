"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { Wordmark } from "@/components/brand";
import { Button, ErrorBox, Field, Input } from "@/components/ui";
import { api, ApiError } from "@/lib/api";
import type { LoginResponse, SystemInfo } from "@/lib/types";

// Seeded synthetic accounts (backend/nexus/seed). Shown only outside production.
const DEV_PASSWORD = "Nexus-Demo-2026!";
const DEV_ACCOUNTS: [string, string][] = [
  ["r.okafor", "Executive"],
  ["j.whitmore", "Relationship manager"],
  ["d.laurent", "Sales"],
  ["a.novak", "Structurer"],
  ["s.reyes", "Risk"],
  ["h.brandt", "Credit"],
  ["c.adeyemi", "Legal"],
  ["e.walsh", "Compliance"],
  ["l.fischer", "Commodities trader"],
  ["g.moreau", "Operations"],
  ["n.kowalski", "Auditor"],
  ["m.ellis", "Administrator"],
];

function safeNext(next: string | null): string {
  // Only same-origin relative paths; never protocol-relative or absolute URLs.
  return next && next.startsWith("/") && !next.startsWith("//") ? next : "/";
}

function LoginForm() {
  const router = useRouter();
  const params = useSearchParams();
  const next = safeNext(params.get("next"));
  const [step, setStep] = useState<"password" | "mfa">(params.get("mfa") === "1" ? "mfa" : "password");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<ApiError | undefined>();
  const [info, setInfo] = useState<SystemInfo | null>(null);
  const [showAccounts, setShowAccounts] = useState(false);

  useEffect(() => {
    api<SystemInfo>("/api/v1/system/info").then(setInfo).catch(() => setInfo(null));
  }, []);

  const finish = () => router.replace(next);

  const submitPassword = async (e: React.FormEvent) => {
    e.preventDefault();
    setPending(true);
    setError(undefined);
    try {
      const res = await api<LoginResponse>("/api/v1/auth/login", { method: "POST", body: { username, password } });
      if (res.mfa_required) setStep("mfa");
      else finish();
    } catch (err) {
      setError(err as ApiError);
    } finally {
      setPending(false);
    }
  };

  const submitCode = async (e: React.FormEvent) => {
    e.preventDefault();
    setPending(true);
    setError(undefined);
    try {
      await api("/api/v1/auth/mfa/verify", { method: "POST", body: { code } });
      finish();
    } catch (err) {
      setError(err as ApiError);
    } finally {
      setPending(false);
    }
  };

  // The seeded demo accounts exist only in development/test databases (the seed refuses other environments).
  const showDevAccounts = info?.environment === "development" || info?.environment === "test";

  return (
    <div className="flex min-h-screen flex-col bg-ink-950">
      <div className="flex flex-1 items-center justify-center p-6">
        <div className="w-[400px]">
          <div className="mb-7 flex items-center gap-3">
            <span className="h-7 w-[3px] rounded-full bg-brand" />
            <div>
              <Wordmark size="lg" />
              <div className="mt-0.5 text-[11.5px] tracking-wide text-steel">Derivatives transaction operating system</div>
            </div>
          </div>

          <div className="rounded-md border border-line bg-panel p-5">
            {step === "password" ? (
              <form onSubmit={submitPassword} className="space-y-3.5">
                <div className="text-[15px] font-semibold text-white">Sign in</div>
                <Field label="Username">
                  <Input autoFocus autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} required />
                </Field>
                <Field label="Password">
                  <Input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
                </Field>
                <ErrorBox error={error} />
                <Button type="submit" variant="primary" className="w-full" disabled={pending || !username || !password}>
                  {pending ? "Signing in…" : "Sign in"}
                </Button>
              </form>
            ) : (
              <form onSubmit={submitCode} className="space-y-3.5">
                <div className="text-[15px] font-semibold text-white">Two-factor verification</div>
                <p className="text-steel">Enter the 6-digit code from your authenticator app.</p>
                <Field label="Code">
                  <Input
                    autoFocus
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    maxLength={6}
                    value={code}
                    onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))}
                    className="nx-num text-center text-[18px] tracking-[0.5em]"
                  />
                </Field>
                <ErrorBox error={error} />
                <Button type="submit" variant="primary" className="w-full" disabled={pending || code.length !== 6}>
                  {pending ? "Verifying…" : "Verify"}
                </Button>
                <button type="button" className="nx-link block w-full text-center text-[12px]" onClick={() => setStep("password")}>
                  Use a different account
                </button>
              </form>
            )}
          </div>

          {info && (
            <div className="mt-3 rounded-md border border-warn/40 bg-warn/5 px-3.5 py-2.5 text-[11.5px] leading-relaxed text-[#e7cf9b]">
              <span className="mr-1.5 font-semibold tracking-wider text-warn">{info.data_mode} DATA</span>
              {info.notice}
            </div>
          )}

          {showDevAccounts && step === "password" && (
            <div className="mt-3 rounded-md border border-line bg-panel">
              <button
                type="button"
                onClick={() => setShowAccounts((s) => !s)}
                className="flex w-full items-center justify-between px-3.5 py-2.5 text-left"
                aria-expanded={showAccounts}
              >
                <span className="nx-label">Development accounts</span>
                <span className="text-steel">{showAccounts ? "−" : "+"}</span>
              </button>
              {showAccounts && (
                <div className="border-t border-line px-3.5 pb-3 pt-2">
                  <div className="mb-2 text-[11.5px] text-steel-2">
                    Synthetic users seeded for development. Password: <span className="whitespace-nowrap font-mono text-fog">{DEV_PASSWORD}</span>
                  </div>
                  <div className="grid grid-cols-2 gap-1">
                    {DEV_ACCOUNTS.map(([user, role]) => (
                      <button
                        key={user}
                        type="button"
                        onClick={() => {
                          setUsername(user);
                          setPassword(DEV_PASSWORD);
                        }}
                        className="rounded border border-transparent px-2 py-1 text-left hover:border-line-2 hover:bg-panel-2"
                      >
                        <span className="block font-mono text-[12px] text-fog">{user}</span>
                        <span className="block text-[10.5px] text-steel-2">{role}</span>
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
      <div className="pb-4 text-center text-[10.5px] text-steel-2">
        {info ? `${info.app_name} ${info.version} · ${info.environment}` : ""} · Authorised users only. Activity is recorded in a tamper-evident audit log.
      </div>
    </div>
  );
}

export default function LoginPage() {
  return (
    <Suspense fallback={null}>
      <LoginForm />
    </Suspense>
  );
}
