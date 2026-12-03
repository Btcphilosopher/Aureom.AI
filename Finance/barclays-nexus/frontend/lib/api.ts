import type { Problem } from "./types";

const CSRF_COOKIE = "nexus_csrf";
const CSRF_HEADER = "X-Nexus-CSRF";
const UNSAFE = new Set(["POST", "PUT", "PATCH", "DELETE"]);
// Endpoints whose 401 is an expected answer (not "session gone"), so they must not trigger a redirect.
const NO_REDIRECT = ["/api/v1/auth/login", "/api/v1/auth/mfa/verify", "/api/v1/system/info"];

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly problem: Problem;

  constructor(problem: Problem) {
    super(problem.detail || problem.title || `Request failed (${problem.status})`);
    this.status = problem.status;
    this.code = problem.code;
    this.problem = problem;
  }

  get blockers(): string[] {
    return this.problem.blockers ?? this.problem.conflicts ?? [];
  }
}

export function readCookie(name: string): string | null {
  if (typeof document === "undefined") return null;
  const match = document.cookie.split("; ").find((c) => c.startsWith(`${name}=`));
  return match ? decodeURIComponent(match.slice(name.length + 1)) : null;
}

function redirectToLogin(mfa: boolean) {
  if (typeof window === "undefined" || window.location.pathname.startsWith("/login")) return;
  const next = encodeURIComponent(window.location.pathname + window.location.search);
  // Full reload on purpose: the session is gone, so no client state should survive.
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  window.location.assign(`/login?next=${next}${mfa ? "&mfa=1" : ""}`);
}

export async function api<T>(path: string, init: { method?: string; body?: unknown; signal?: AbortSignal } = {}): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const headers: Record<string, string> = { Accept: "application/json" };
  if (init.body !== undefined) headers["Content-Type"] = "application/json";
  if (UNSAFE.has(method)) {
    const csrf = readCookie(CSRF_COOKIE);
    if (csrf) headers[CSRF_HEADER] = csrf;
  }
  let res: Response;
  try {
    res = await fetch(path, {
      method,
      headers,
      body: init.body !== undefined ? JSON.stringify(init.body) : undefined,
      credentials: "same-origin",
      cache: "no-store",
      signal: init.signal,
    });
  } catch (err) {
    if ((err as Error).name === "AbortError") throw err;
    throw new ApiError({ status: 0, code: "NETWORK_ERROR", detail: "The Nexus API is unreachable. Check your connection." });
  }

  if (res.status === 204) return undefined as T;
  const text = await res.text();
  let body: unknown = null;
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = null;
    }
  }
  if (!res.ok) {
    const problem: Problem =
      body && typeof body === "object" && "code" in (body as object)
        ? (body as Problem)
        : { status: res.status, code: "HTTP_ERROR", detail: res.statusText || `Request failed (${res.status})` };
    if (res.status === 401 && !NO_REDIRECT.some((p) => path.startsWith(p))) {
      redirectToLogin(problem.code === "MFA_REQUIRED");
    }
    throw new ApiError(problem);
  }
  return body as T;
}

export function qs(params: Record<string, string | number | boolean | string[] | null | undefined>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "" || v === false) continue;
    if (Array.isArray(v)) v.forEach((item) => sp.append(k, item));
    else sp.set(k, String(v));
  }
  const s = sp.toString();
  return s ? `?${s}` : "";
}
