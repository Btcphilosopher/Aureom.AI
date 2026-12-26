import { useCallback, useEffect, useRef, useState } from "react";

// ---------------------------------------------------------------- access token

const KEY = "genii-token";

function takeToken(): string {
  const found = /[#&]token=([\w-]+)/.exec(location.hash);
  if (found) {
    sessionStorage.setItem(KEY, found[1]!);
    history.replaceState(null, "", location.pathname + "#/");
  }
  return sessionStorage.getItem(KEY) ?? "";
}
export const token = takeToken();

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

export async function api<T>(method: "GET" | "POST" | "PUT" | "DELETE", path: string, body?: unknown): Promise<T> {
  const response = await fetch(`/api${path}`, {
    method,
    headers: { Authorization: `Bearer ${token}`, ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
    body: body === undefined ? undefined : JSON.stringify(body),
  }).catch(() => {
    throw new ApiError("GENII CODE does not answer. Is `genii-code serve` still running?", 0);
  });
  if (!response.ok) {
    const detail = await response.json().then((j) => j.detail, () => response.statusText);
    throw new ApiError(typeof detail === "string" ? detail : "The request was not valid.", response.status);
  }
  return response.json();
}

export async function blob(path: string): Promise<Blob> {
  const response = await fetch(`/api${path}`, { headers: { Authorization: `Bearer ${token}` } });
  if (!response.ok) throw new ApiError(await response.json().then((j) => j.detail, () => response.statusText), response.status);
  return response.blob();
}

export function socket(path: string): WebSocket {
  return new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api${path}`, ["genii", token]);
}

// ---------------------------------------------------------------- types

export type State = "proven" | "failed" | "stale" | "none" | "not_applicable";
export type LevelName = "generated" | "compiled" | "tested" | "benchmarked" | "verified";
export interface Level { state: State; summary?: string; at?: string; execution_id?: string | null; data?: Record<string, unknown> }
export interface EvidenceRow { component: string; role: string; language: string; path: string; levels: Record<LevelName, Level> }
export interface Requirement { id: string; text: string; kind: string; status: "specified" | "not_implemented" | "implemented" | "tested" | "failing"; note: string | null; tests: string[] }
export interface Specification { title: string; slug: string; objective: string; application_type: string; languages: string[]; requirements: Requirement[]; assumptions: string[]; open_questions: string[]; blueprint: string | null; analysed_by: string; components: { name: string; role: string; language: string; path: string; agent: string }[] }
export interface Step { id: string; title: string; agent: string; state: "running" | "done" | "warning" | "failed" | "stopped"; detail: string; seconds?: number }
export interface DiffRow { path: string; action: "create" | "modify" | "delete"; agent: string; merge: "clean" | "merged"; reason: string; added: number; removed: number; diff: string }
export interface Approval { id: string; job_id: string; action: string; title: string; detail: string; status: "pending" | "approved" | "rejected" | "expired"; payload: { diff?: DiffRow[]; spec?: Specification; files?: string[]; message?: string } }
export interface Diagnostic { tool: string; severity: "error" | "warning" | "info"; message: string; code: string | null; path: string | null; line: number | null; column: number | null; suggestion: string | null }
export interface ComponentResult { component: string; status: "passed" | "failed" | "blocked" | "missing" | "unchanged"; phase: string | null; reason: string; seconds: number; executions: string[]; diagnostics: Diagnostic[]; tests: { executed: boolean; reason: string | null; passed: number; failed: number; skipped: number } | null }
export interface Hunk { path: string; line: number; removed: string; added: string }
export interface Benchmark { name: string; before: number | null; after: number | null; speedup: number | null; verdict: string }
export interface Finding { rule: string; severity: "critical" | "high" | "medium" | "low"; title: string; path: string; line: number; advice: string; excerpt: string }
export interface JobResult {
  steps?: Step[]; answer?: string; specification?: Specification; diff?: DiffRow[]; build?: { green: boolean; counts: { passed: number; failed: number; skipped: number }; components: ComponentResult[] };
  source?: { blueprint: { id: string; title: string; version: string }; model: string | null }; culprit?: { hunks: Hunk[]; experiments: number; candidates: number }; benchmark?: { component: string; target: string; rows: Benchmark[] };
  export?: { path: string; files: number; size: number; sha256: string; format: string }; security?: { findings: Finding[]; scope: string; dependencies?: { component: string; status: string; detail?: string; vulnerabilities?: { package: string; id: string; version: string }[] }[] };
  plan?: { steps: { id: string; title: string; agent: string; detail: string }[]; gaps: string[] }; unfinished?: string[]; findings?: { phase: string; component: string; text: string }[];
}
export type JobStatus = "queued" | "running" | "waiting" | "completed" | "failed" | "cancelled" | "needs_input" | "interrupted";
export interface Job { id: string; project: string | null; instruction: string; mode: string; intent: string | null; status: JobStatus; created_at: string; finished_at: string | null; summary: string; error: string | null; result: JobResult; approvals?: Approval[] }
export interface GitFile { path: string; state: string; staged: boolean }
export interface Checkpoint { ref: string; id: string; at: string; label: string; instruction: string | null }
export interface Project {
  slug: string; busy: boolean; policy: Record<string, string>; location: string; evidence: EvidenceRow[]; checkpoints: Checkpoint[];
  manifest: { title: string; components: { name: string; language: string; path: string; agent: string; role: string; commands: Record<string, string[]> }[]; toolchains: Record<string, string>; dependencies: Record<string, string[]> };
  memory: { specification: Specification | null; decisions: string[]; outstanding: string[]; limitations: string[]; history: { at: string; instruction: string; outcome: string }[] };
  git: { branch: string; head: string | null; branches: string[]; files: GitFile[] };
}
export interface FileRow { path: string; language: string | null; owner: string; origin: "generated" | "edited" | "added" | "maintained"; size: number }
export interface OpenFile { path: string; content: string; sha: string; language: string | null; symbols: { qualified: string; kind: string; line: number }[]; server: boolean }
export interface Execution { id: string; component: string | null; phase: string; command: string; started_at: string; seconds: number; exit_code: number | null; killed: string | null; network: boolean; isolation: string; peak_memory_mb: number; output?: string; truncated: boolean }
export interface Report { component: string; executed: boolean; reason: string | null; passed: number; failed: number; skipped: number; cases: { name: string; suite: string; file: string | null; status: "passed" | "failed" | "error" | "skipped"; seconds: number; message: string }[] }
export interface Installation {
  version: string; isolation: string; model: { provider: string | null; model: string | null; available: boolean; detail: string };
  languages: { id: string; name: string; status: "verified" | "failed" | "installed" | "missing" | "editor-only"; detail: string; versions: Record<string, string> }[];
  agents: { id: string; name: string; responsibility: string }[]; actions: { id: string; title: string; consequential: boolean; default: string }[]; limits: Record<string, number>;
}
export interface LiveEvent { seq: number; job_id: string | null; project: string | null; type: string; agent: string | null; message: string; at: string; data: Record<string, any> }

// ---------------------------------------------------------------- live events

type Listener = (event: LiveEvent) => void;
const listeners = new Set<Listener>();
let connected = false;

/** Keeps one connection open. After an interruption listeners get a `resync` event and load their data again. */
export function connect(): void {
  const live = socket("/events");
  live.onmessage = (message) => {
    const event: LiveEvent = JSON.parse(message.data);
    if ((event.type as string) === "hello") {
      if (connected) listeners.forEach((l) => l({ ...event, type: "resync", data: {} } as LiveEvent));
      connected = true;
      return;
    }
    listeners.forEach((l) => l(event));
  };
  live.onclose = (e) => {
    if (e.code !== 4401) setTimeout(connect, 1500);
  };
}

export function useEvents(listener: Listener): void {
  const current = useRef(listener);
  current.current = listener;
  useEffect(() => {
    const call: Listener = (e) => current.current(e);
    listeners.add(call);
    return () => void listeners.delete(call);
  }, []);
}

/** Data from one address, loaded again when a matching event arrives. */
export function useData<T>(path: string | null, matches?: (event: LiveEvent) => boolean): { data: T | undefined; error: string; reload: () => void } {
  const [state, setState] = useState<{ path: string | null; data?: T; error: string }>({ path, error: "" });
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const load = useCallback(() => {
    if (path === null) return;
    api<T>("GET", path).then(
      (data) => setState({ path, data, error: "" }),
      (e: Error) => setState((old) => ({ path, data: old.path === path ? old.data : undefined, error: e.message })),
    );
  }, [path]);
  const reload = useCallback(() => {
    clearTimeout(timer.current);
    timer.current = setTimeout(load, 120);
  }, [load]);
  useEffect(load, [load]);
  useEffect(() => () => clearTimeout(timer.current), [load]);
  useEvents((e) => {
    if (e.type === "resync" || matches?.(e)) reload();
  });
  return { data: state.path === path ? state.data : undefined, error: state.path === path ? state.error : "", reload };
}
