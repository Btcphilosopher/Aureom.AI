"use client";

import { useEffect, useRef, useState } from "react";

import { useSession } from "@/components/session";
import { Button, ErrorBox, Field, Input, Modal } from "@/components/ui";
import { api } from "@/lib/api";
import { label } from "@/lib/format";
import { useMutation } from "@/lib/useApi";

function initials(name: string): string {
  return name
    .split(" ")
    .map((p) => p[0])
    .slice(0, 2)
    .join("")
    .toUpperCase();
}

function MfaModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { refresh } = useSession();
  const [enrolment, setEnrolment] = useState<{ secret: string; otpauth_uri: string } | null>(null);
  const [code, setCode] = useState("");
  const [done, setDone] = useState(false);
  const m = useMutation();

  const start = () =>
    m.run(async () => setEnrolment(await api<{ secret: string; otpauth_uri: string }>("/api/v1/auth/mfa/enrol", { method: "POST" })));
  const confirm = () =>
    m.run(async () => {
      await api("/api/v1/auth/mfa/confirm", { method: "POST", body: { code } });
      setDone(true);
      await refresh();
    });

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Two-factor authentication"
      width={560}
      footer={
        done ? (
          <Button variant="primary" onClick={onClose}>
            Done
          </Button>
        ) : enrolment ? (
          <Button variant="primary" disabled={!/^\d{6}$/.test(code) || m.pending} onClick={() => void confirm()}>
            Verify and enable
          </Button>
        ) : (
          <Button variant="primary" disabled={m.pending} onClick={() => void start()}>
            Generate secret
          </Button>
        )
      }
    >
      {done ? (
        <p className="text-fog">Two-factor authentication is enabled. Future sign-ins will ask for a 6-digit code.</p>
      ) : !enrolment ? (
        <p className="text-fog">
          Enrol a time-based one-time password (TOTP) authenticator. The secret is encrypted at rest; you will confirm with a first code.
        </p>
      ) : (
        <>
          <p className="text-fog">Add this account to your authenticator app using the URI or the secret below, then enter the current code.</p>
          <Field label="Secret (base32)">
            <Input readOnly value={enrolment.secret} className="font-mono" onFocus={(e) => e.currentTarget.select()} />
          </Field>
          <Field label="otpauth URI">
            <Input readOnly value={enrolment.otpauth_uri} className="font-mono text-[11px]" onFocus={(e) => e.currentTarget.select()} />
          </Field>
          <Field label="Verification code">
            <Input inputMode="numeric" maxLength={6} value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} placeholder="000000" />
          </Field>
        </>
      )}
      <ErrorBox error={m.error} />
    </Modal>
  );
}

function PasswordModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [done, setDone] = useState(false);
  const m = useMutation();
  const submit = () =>
    m.run(async () => {
      await api("/api/v1/auth/password", { method: "POST", body: { current_password: current, new_password: next } });
      setDone(true);
    });
  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Change password"
      footer={
        done ? (
          <Button variant="primary" onClick={onClose}>
            Close
          </Button>
        ) : (
          <Button variant="primary" disabled={!current || next.length < 12 || m.pending} onClick={() => void submit()}>
            Change password
          </Button>
        )
      }
    >
      {done ? (
        <p className="text-fog">Password changed. Your other sessions were signed out.</p>
      ) : (
        <>
          <Field label="Current password">
            <Input type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} />
          </Field>
          <Field label="New password" hint="At least 12 characters and three of: lowercase, uppercase, digit, symbol.">
            <Input type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} />
          </Field>
        </>
      )}
      <ErrorBox error={m.error} />
    </Modal>
  );
}

export function UserMenu() {
  const { me } = useSession();
  const [open, setOpen] = useState(false);
  const [modal, setModal] = useState<"mfa" | "password" | null>(null);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => ref.current && !ref.current.contains(e.target as Node) && setOpen(false);
    window.addEventListener("mousedown", onDown);
    return () => window.removeEventListener("mousedown", onDown);
  }, [open]);

  const signOut = async () => {
    await api("/api/v1/auth/logout", { method: "POST" }).catch(() => undefined);
    // Full reload on purpose: drops every in-memory record of the previous session.
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.assign("/login");
  };

  return (
    <div ref={ref} className="relative">
      <button onClick={() => setOpen((o) => !o)} className="flex items-center gap-2 rounded px-1.5 py-1 hover:bg-panel-2" aria-label="User menu">
        <span className="flex h-7 w-7 items-center justify-center rounded-full border border-line-2 bg-brand-deep text-[11px] font-semibold text-white">
          {initials(me.full_name)}
        </span>
        <span className="text-left leading-tight">
          <span className="block text-[12.5px] text-white">{me.full_name}</span>
          <span className="block text-[10.5px] text-steel">{me.roles.map(label).join(", ")}</span>
        </span>
        <span className="text-steel">▾</span>
      </button>
      {open && (
        <div className="absolute right-0 top-11 z-40 w-[280px] rounded-md border border-line-2 bg-panel/95 py-1 shadow-2xl shadow-black/50 backdrop-blur">
          <div className="border-b border-line px-3 py-2.5">
            <div className="font-medium text-white">{me.full_name}</div>
            <div className="text-[11.5px] text-steel">{me.job_title}</div>
            <div className="mt-1 text-[11px] text-steel-2">
              {me.username} · {me.desk_code ?? "No desk"} · {me.region ?? "—"}
            </div>
            <div className="mt-1.5 text-[11px] text-steel-2">
              MFA: <span className={me.mfa_enabled ? "text-up" : "text-warn"}>{me.mfa_enabled ? "enabled" : "not enrolled"}</span>
            </div>
          </div>
          {!me.mfa_enabled && (
            <button className="block w-full px-3 py-2 text-left hover:bg-panel-2" onClick={() => { setModal("mfa"); setOpen(false); }}>
              Enable two-factor authentication
            </button>
          )}
          <button className="block w-full px-3 py-2 text-left hover:bg-panel-2" onClick={() => { setModal("password"); setOpen(false); }}>
            Change password
          </button>
          <button className="block w-full border-t border-line px-3 py-2 text-left text-[#f2a3a6] hover:bg-panel-2" onClick={() => void signOut()}>
            Sign out
          </button>
        </div>
      )}
      {modal === "mfa" && <MfaModal open onClose={() => setModal(null)} />}
      {modal === "password" && <PasswordModal open onClose={() => setModal(null)} />}
    </div>
  );
}
