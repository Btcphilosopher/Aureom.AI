import { useEffect, useRef, useState } from "react";
import { api, useData, useEvents, type Approval, type Installation, type Job, type JobResult } from "./api";
import { count, duration, size, when, words } from "./format";
import { DiffList, Failure, Icon, Prose, Requirements, tone } from "./parts";

export const ACTIVE = ["queued", "running", "waiting"];
const MODES: Record<string, [string, string]> = {
  assisted: ["Assisted", "Shows every change and waits for your approval"],
  autonomous: ["Autonomous", "Changes files without asking. Deletions, commits and restores still need you"],
  plan: ["Plan only", "Works out what would change and writes nothing"],
  review: ["Review", "Only reads"],
  test: ["Test only", "Only builds and runs tests"],
  debug: ["Debug", "Reproduces a failure, finds its cause, proposes a correction"],
  refactor: ["Refactor", "Changes structure, checked by the tests before and after"],
  security: ["Security review", "Looks for credentials, dangerous code and vulnerable packages"],
};

export function Composer({ project, busy, onSent, first, fill }: { project: string | null; busy?: string; onSent?: (job: Job) => void; first?: boolean; fill?: { text: string; n: number } }) {
  const [text, setText] = useState("");
  const [mode, setMode] = useState("assisted");
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);
  const field = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    if (fill) {
      setText(fill.text);
      field.current?.focus();
    }
  }, [fill]);
  const send = async () => {
    if (!text.trim() || sending) return;
    setSending(true);
    try {
      const job = await api<Job>("POST", "/jobs", { instruction: text, project, mode });
      setText("");
      setError("");
      onSent?.(job);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSending(false);
    }
  };
  const modes = first ? ["assisted", "autonomous", "plan"] : Object.keys(MODES);
  return (
    <form className={`composer${first ? " first" : ""}`} onSubmit={(e) => (e.preventDefault(), void send())}>
      <label className="hidden" htmlFor="instruction">Instruction</label>
      <textarea
        id="instruction" ref={field} value={text} rows={first ? 5 : 3} onChange={(e) => setText(e.target.value)} autoFocus={first}
        placeholder={first ? "What it should do, and in which languages" : "Add, change, test, fix, explain or export something"}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.ctrlKey || e.metaKey || !e.shiftKey) && !e.nativeEvent.isComposing) {
            e.preventDefault();
            void send();
          }
        }}
      />
      <div className="row">
        <select aria-label="Mode" value={mode} onChange={(e) => setMode(e.target.value)} title={MODES[mode]![1]}>
          {modes.map((m) => <option key={m} value={m}>{MODES[m]![0]}</option>)}
        </select>
        <small>{MODES[mode]![1]}</small>
        {busy && <button type="button" onClick={() => void api("POST", `/jobs/${busy}/cancel`).catch((e: Error) => setError(e.message))}>Stop</button>}
        <button className="primary" disabled={!text.trim() || sending}>{first ? "Build it" : "Send"}</button>
      </div>
      <Failure text={error} />
    </form>
  );
}

function ApprovalCard({ item }: { item: Approval }) {
  const [error, setError] = useState("");
  const [sent, setSent] = useState(false);
  const answer = (approved: boolean) => {
    setSent(true);
    api("POST", `/approvals/${item.id}`, { approved }).catch((e: Error) => (setError(e.message), setSent(false)));
  };
  return (
    <section className="approval" aria-label="Your decision is needed">
      <h4>{item.title}</h4>
      {item.detail && <Prose text={item.detail} />}
      {item.payload.diff && <DiffList rows={item.payload.diff} />}
      {item.payload.spec && (
        <details>
          <summary>{count(item.payload.spec.requirements.length, "requirement")}</summary>
          <Requirements items={item.payload.spec.requirements} />
        </details>
      )}
      {item.payload.spec && item.payload.spec.assumptions.length > 0 && (
        <details>
          <summary>{count(item.payload.spec.assumptions.length, "assumption")}</summary>
          <ul className="plain">{item.payload.spec.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>
        </details>
      )}
      {!item.payload.diff && item.payload.files && (
        <details>
          <summary>{count(item.payload.files.length, "file")}</summary>
          <ul className="plain mono">{item.payload.files.map((f) => <li key={f}>{f}</li>)}</ul>
        </details>
      )}
      <div className="row">
        <button className="primary" disabled={sent} onClick={() => answer(true)}>Approve</button>
        <button disabled={sent} onClick={() => answer(false)}>Decline</button>
      </div>
      <Failure text={error} />
    </section>
  );
}

function Outcome({ result, onOpen }: { result: JobResult; onOpen: (path: string, line?: number) => void }) {
  const place = (path: string, line: number | null) => <button className="link mono" onClick={() => onOpen(path, line ?? 1)}>{path}{line ? `:${line}` : ""}</button>;
  const problems = result.build?.components.flatMap((c) => c.diagnostics.filter((d) => d.severity === "error").map((d) => ({ ...d, component: c.component }))) ?? [];
  return (
    <>
      {result.answer && <Prose text={result.answer} />}
      {result.culprit && (
        <div className="culprit">
          <p>This edit causes the failure. Found among {count(result.culprit.candidates, "edit")} with {count(result.culprit.experiments, "test run")}:</p>
          {result.culprit.hunks.map((h) => (
            <div key={h.path + h.line}>
              {place(h.path, h.line)}
              <pre className="diff">{h.removed.split("\n").filter(Boolean).map((l, i) => <span className="del" key={i}>-{l}{"\n"}</span>)}{h.added.split("\n").filter(Boolean).map((l, i) => <span className="add" key={i}>+{l}{"\n"}</span>)}</pre>
            </div>
          ))}
        </div>
      )}
      {problems.length > 0 && (
        <ul className="problems">{problems.slice(0, 8).map((d, i) => <li key={i}><Icon state="failed" /><span>{d.path && place(d.path, d.line)} {d.message}{d.suggestion && <small>{d.suggestion}</small>}</span></li>)}</ul>
      )}
      {result.benchmark && (
        <table className="numbers">
          <thead><tr><th>Measurement</th><th>Before</th><th>After</th><th>Speed</th></tr></thead>
          <tbody>
            {result.benchmark.rows.map((r) => <tr key={r.name}><td>{words(r.name)}</td><td>{duration(r.before)}</td><td>{duration(r.after)}</td><td>{r.speedup ? `${r.speedup.toFixed(r.speedup < 10 ? 1 : 0)}×` : r.verdict}</td></tr>)}
          </tbody>
        </table>
      )}
      {result.security && result.security.findings.length > 0 && (
        <ul className="problems">{result.security.findings.slice(0, 12).map((f, i) => <li key={i}><Icon state={tone(f.severity) === "bad" ? "failed" : "warning"} /><span>{place(f.path, f.line)} {f.title} <em>({f.severity})</em><small>{f.advice}</small></span></li>)}</ul>
      )}
      {result.export && <p className="exported"><code>{result.export.path}</code><small>{count(result.export.files, "file")}, {size(result.export.size)}, SHA-256 {result.export.sha256.slice(0, 16)}…</small></p>}
      {result.findings?.map((f, i) => (
        <details key={i}><summary>{{ lint: "Style check", verify: "Check against known answers", preview: "Previews" }[f.phase] ?? f.phase} of {f.component}: what it reported</summary><pre className="report">{f.text.trim()}</pre></details>
      ))}
      {result.unfinished?.map((u) => <p key={u} className="note"><Icon state="warning" /> {u}</p>)}
    </>
  );
}

export function JobCard({ id, agents, onOpen, onJob }: { id: string; agents: Installation["agents"]; onOpen: (path: string, line?: number) => void; onJob?: (job: Job) => void }) {
  const { data: job } = useData<Job>(`/jobs/${id}`, (e) => e.job_id === id && /^(step|job|approval|specification)/.test(e.type));
  const [live, setLive] = useState("");
  useEffect(() => {
    if (job) onJob?.(job);
  }, [job?.status, job?.project]);
  useEvents((e) => {
    if (e.job_id !== id) return;
    if (e.type === "exec.started") setLive(`${e.data.component}: ${e.data.command}`);
    if (e.type === "agent.tool" || e.type === "debug.experiment") setLive(e.message || `Experiment ${e.data.number}: ${e.data.edits} of ${e.data.of} edits, ${e.data.fails ? "fails" : "passes"}`);
    if (e.type.startsWith("step.")) setLive("");
  });
  if (!job) return null;
  const name = (agent: string) => agents.find((a) => a.id === agent)?.name ?? agent;
  const active = ACTIVE.includes(job.status);
  const gaps = job.result.specification?.requirements.some((r) => r.status === "not_implemented" || r.status === "failing") && job.result.build;
  const pending = job.approvals?.filter((a) => a.status === "pending") ?? [];
  return (
    <article className="job">
      <header>
        <p>{job.instruction}</p>
        <small>{when(job.created_at)}{job.mode !== "assisted" && `, ${MODES[job.mode]?.[0].toLowerCase()}`}</small>
      </header>
      <ol className="steps">
        {(job.result.steps ?? []).map((s, i) => (
          <li key={i} className={s.state}>
            <Icon state={s.state === "running" && job.status === "waiting" ? "warning" : s.state} label={s.state} />
            <div>
              <span title={`Responsible: ${name(s.agent)}`}>{s.title}</span>
              {s.detail && <small>{s.detail}</small>}
              {s.state === "running" && live && <small className="mono clip">{live}</small>}
            </div>
            <time>{s.seconds !== undefined && s.seconds >= 1 ? duration(s.seconds) : ""}</time>
          </li>
        ))}
      </ol>
      {pending.map((a) => <ApprovalCard key={a.id} item={a} />)}
      {!active && (
        <div className={`outcome ${tone(job.status)}`}>
          <p><Icon state={job.status === "completed" ? (gaps ? "warning" : "done") : job.status === "failed" ? "failed" : "stopped"} label={words(job.status)} /> <span>{job.result.answer ? "" : job.summary}{job.result.answer && "Answered from the project's files."}</span></p>
          <Outcome result={job.result} onOpen={onOpen} />
          {job.error && job.error !== job.summary && <details><summary>Technical details</summary><pre>{job.error}</pre></details>}
        </div>
      )}
    </article>
  );
}

const NEXT = ["Add a real-time data ingestion interface.", "Improve the FFT performance.", "Add an R statistical analysis module.", "Export the complete source repository."];

export function Conversation({ slug, agents, blueprint, onOpen }: { slug: string; agents: Installation["agents"]; blueprint: string | null; onOpen: (path: string, line?: number) => void }) {
  const { data: jobs, error } = useData<Job[]>(`/jobs?project=${slug}`, (e) => e.project === slug && /^job/.test(e.type));
  const list = useRef<HTMLDivElement>(null);
  const [fill, setFill] = useState<{ text: string; n: number }>();
  const ordered = [...(jobs ?? [])].reverse();
  const running = ordered.find((j) => ACTIVE.includes(j.status));
  // Stay at the newest entry while content arrives, unless the reader has scrolled up.
  useEffect(() => {
    const box = list.current!;
    const inner = box.firstElementChild!;
    let following = true;
    let last = 0;
    const scroll = () => {
      if (box.scrollHeight - box.scrollTop - box.clientHeight < 60) following = true;
      else if (box.scrollTop < last) following = false;
      last = box.scrollTop;
    };
    const observer = new ResizeObserver(() => following && (box.scrollTop = box.scrollHeight));
    box.addEventListener("scroll", scroll);
    observer.observe(inner);
    observer.observe(box);
    return () => {
      box.removeEventListener("scroll", scroll);
      observer.disconnect();
    };
  }, []);
  const said = new Set(ordered.map((j) => j.instruction));
  const next = blueprint === "signal_monitor" ? NEXT.filter((t) => !said.has(t)) : [];
  return (
    <aside className="conversation" aria-label="Conversation">
      <div className="jobs" ref={list}>
        <div>
          <Failure text={error} />
          {ordered.map((j) => <JobCard key={j.id} id={j.id} agents={agents} onOpen={onOpen} />)}
        </div>
      </div>
      {!running && next.length > 0 && <div className="next">{next.slice(0, 2).map((t) => <button key={t} onClick={() => setFill({ text: t, n: Date.now() })}>{t}</button>)}</div>}
      <Composer project={slug} busy={running?.id} fill={fill} />
    </aside>
  );
}
