import { useEffect, useState, type FormEvent } from "react";
import { api } from "../api/client";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { Button, ErrorNote, Input } from "../components/ui";
import { useAuth } from "../lib/auth";

const DEMO_ACCOUNTS: [string, string][] = [
  ["admin@pcl-demo.example", "System administrator"],
  ["registrar@ngp.pcl-demo.example", "Registrar, Northgate Primary"],
  ["head@pca.pcl-demo.example", "Headteacher, Academy"],
  ["teacher@ngp.pcl-demo.example", "Class teacher, NGP Year 3 Oak"],
  ["senco@ngp.pcl-demo.example", "SENCO, Northgate Primary"],
  ["dsl@ngp.pcl-demo.example", "Designated safeguarding lead"],
  ["trust.admin@pcl-demo.example", "Trust administrator"],
  ["dpo@pcl-demo.example", "Data protection officer"],
  ["auditor@pcl-demo.example", "Auditor (read-only)"],
];

export function Login() {
  const { me, login, verifyMfa } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [challenge, setChallenge] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const nav = useNavigate();
  const loc = useLocation();
  const from = (loc.state as { from?: string } | null)?.from ?? "/";
  const [demo, setDemo] = useState(false);
  useEffect(() => {
    api.get<{ demo_mode: boolean }>("/health").then((h) => setDemo(h.demo_mode)).catch(() => setDemo(false));
  }, []);

  if (me) return <Navigate to={from} replace />;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (challenge) {
        await verifyMfa(challenge, code.trim());
        nav(from, { replace: true });
      } else {
        const r = await login(email.trim(), password);
        if (r.mfaChallenge) setChallenge(r.mfaChallenge);
        else nav(from, { replace: true });
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-full items-center justify-center bg-table-50 p-6">
      <div className="grid w-full max-w-4xl grid-cols-1 overflow-hidden rounded-md border border-rule bg-white shadow-sm md:grid-cols-2">
        <div className="flex flex-col justify-between bg-navy-900 p-8 text-white">
          <div>
            <div className="text-xs font-semibold tracking-[0.14em] text-steel-100 uppercase">Philosopher's College London</div>
            <h1 className="mt-2 text-2xl font-semibold">School Register</h1>
            <p className="mt-3 text-sm text-steel-100/90">Universal school register, child identity and educational records.</p>
          </div>
          <p className="mt-10 text-sm leading-relaxed text-steel-100/80">
            One child. One permanent identity.
            <br />
            One continuous educational record.
          </p>
        </div>
        <form onSubmit={submit} className="space-y-4 p-8" aria-label="Sign in">
          <h2 className="text-lg font-semibold">{challenge ? "Verification code" : "Sign in"}</h2>
          {!challenge ? (
            <>
              <div>
                <label htmlFor="email" className="text-xs font-medium text-graphite-700">
                  Email
                </label>
                <Input id="email" type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} />
              </div>
              <div>
                <label htmlFor="password" className="text-xs font-medium text-graphite-700">
                  Password
                </label>
                <Input id="password" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
              </div>
            </>
          ) : (
            <div>
              <label htmlFor="code" className="text-xs font-medium text-graphite-700">
                6-digit code from your authenticator app
              </label>
              <Input id="code" inputMode="numeric" pattern="\d{6}" autoComplete="one-time-code" required value={code} onChange={(e) => setCode(e.target.value)} />
            </div>
          )}
          <ErrorNote error={error} />
          <Button type="submit" variant="primary" disabled={busy} className="w-full justify-center">
            {busy ? "Signing in…" : challenge ? "Verify" : "Sign in"}
          </Button>
          {challenge && (
            <Button variant="ghost" onClick={() => { setChallenge(null); setCode(""); }}>
              Back
            </Button>
          )}
          {demo && (
          <details className="rounded border border-amber-600/30 bg-amber-50 p-3 text-xs text-amber-700">
            <summary className="cursor-pointer font-semibold">Demonstration accounts</summary>
            <p className="mt-2">
              Every demo account uses the password <code className="font-mono">Demo-Register-2026</code>. All data is fictional.
            </p>
            <ul className="mt-2 space-y-1">
              {DEMO_ACCOUNTS.map(([e, label]) => (
                <li key={e}>
                  <button
                    type="button"
                    className="text-left underline-offset-2 hover:underline"
                    onClick={() => {
                      setEmail(e);
                      setPassword("Demo-Register-2026");
                    }}
                  >
                    <span className="font-mono">{e}</span> — {label}
                  </button>
                </li>
              ))}
            </ul>
          </details>
          )}
        </form>
      </div>
    </div>
  );
}
