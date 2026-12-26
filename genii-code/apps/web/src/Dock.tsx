import { FitAddon } from "@xterm/addon-fit";
import { Terminal as Xterm } from "@xterm/xterm";
import "@xterm/xterm/css/xterm.css";
import { useEffect, useRef, useState } from "react";
import { socket, useData, useEvents, type Execution, type Report } from "./api";
import { duration, when } from "./format";
import type { Marker } from "./monaco";
import { Failure, Icon } from "./parts";

const PALETTE = {
  light: { background: "#ffffff", foreground: "#1b2530", cursor: "#1b2530", selectionBackground: "#cfe0f3", black: "#1b2530", red: "#b3262d", green: "#17752a", yellow: "#8a5a00", blue: "#1c5fb0", magenta: "#8a3a8f", cyan: "#0f6f7d", white: "#5b6875" },
  dark: { background: "#161c22", foreground: "#e3e8ed", cursor: "#e3e8ed", selectionBackground: "#2d4560", black: "#161c22", red: "#f08a8d", green: "#6fcf83", yellow: "#e8bd62", blue: "#7db4ee", magenta: "#d59be0", cyan: "#6cc9d6", white: "#aab4be" },
};

function Shell({ slug, visible }: { slug: string; visible: boolean }) {
  const host = useRef<HTMLDivElement>(null);
  const [network, setNetwork] = useState(false);
  const [round, setRound] = useState(0);
  const [ended, setEnded] = useState("");
  const fit = useRef<FitAddon>(undefined);
  const started = useRef(false);
  if (visible) started.current = true;
  const active = started.current;
  useEffect(() => {
    if (!active) return;
    const dark = matchMedia("(prefers-color-scheme: dark)");
    const terminal = new Xterm({ fontFamily: "'IBM Plex Mono', monospace", fontSize: 13, cursorBlink: true, theme: PALETTE[dark.matches ? "dark" : "light"], scrollback: 5000 });
    const recolor = () => (terminal.options.theme = PALETTE[dark.matches ? "dark" : "light"]);
    dark.addEventListener("change", recolor);
    const fitter = (fit.current = new FitAddon());
    terminal.loadAddon(fitter);
    terminal.open(host.current!);
    fitter.fit();
    const live = socket(`/projects/${slug}/terminal?network=${network}`);
    live.binaryType = "arraybuffer";
    const resize = () => live.readyState === WebSocket.OPEN && live.send(JSON.stringify({ columns: terminal.cols, rows: terminal.rows }));
    live.onopen = resize;
    live.onmessage = (m) => (typeof m.data === "string" ? setEnded(JSON.parse(m.data).exit) : terminal.write(new Uint8Array(m.data)));
    terminal.onData((text) => live.readyState === WebSocket.OPEN && live.send(new TextEncoder().encode(text)));
    terminal.onResize(resize);
    const observer = new ResizeObserver(() => host.current?.clientHeight && fitter.fit());
    observer.observe(host.current!);
    terminal.focus();
    setEnded("");
    return () => {
      dark.removeEventListener("change", recolor);
      observer.disconnect();
      live.close();
      terminal.dispose();
    };
  }, [slug, network, round, active]);
  return (
    <div className="shell" hidden={!visible}>
      <div className="host" ref={host} />
      <div className="row">
        <small>{ended || "Runs inside the sandbox. It can change the project, except .git, and cannot reach the rest of this computer."}</small>
        {ended && <button onClick={() => setRound(round + 1)}>Start again</button>}
        <label><input type="checkbox" checked={network} onChange={(e) => setNetwork(e.target.checked)} /> Allow network (restarts the shell)</label>
      </div>
    </div>
  );
}

function Output({ slug, selected, onSelect }: { slug: string; selected: string | null; onSelect: (id: string) => void }) {
  const { data: runs } = useData<Execution[]>(`/projects/${slug}/executions`, (e) => e.project === slug && e.type === "exec.finished");
  const [live, setLive] = useState<{ title: string; text: string } | null>(null);
  const box = useRef<HTMLPreElement>(null);
  const { data: shown } = useData<Execution>(selected ? `/executions/${selected}` : null);
  useEvents((e) => {
    if (e.project !== slug) return;
    if (e.type === "exec.started") setLive({ title: `${e.data.component} ${e.data.phase}`, text: `$ ${e.data.command}\n` });
    if (e.type === "exec.output") setLive((old) => ({ title: `${e.data.component} ${e.data.phase}`, text: ((old?.text ?? "") + e.data.text).slice(-100_000) }));
    if (e.type === "job.finished") setLive(null);
  });
  useEffect(() => void (live && box.current && (box.current.scrollTop = box.current.scrollHeight)), [live]);
  const text = live ? live.text : shown ? `$ ${shown.command}\n${shown.output || "(no output)"}\n${shown.truncated ? "[Output was cut]\n" : ""}` : "";
  return (
    <div className="split">
      <ul className="runs">
        {live && <li><button className="current"><Icon state="running" label="running" />{live.title}</button></li>}
        {runs?.map((r) => (
          <li key={r.id}>
            <button className={!live && r.id === selected ? "current" : ""} onClick={() => (setLive(null), onSelect(r.id))}>
              <Icon state={r.exit_code === 0 && !r.killed ? "done" : "failed"} label={r.exit_code === 0 ? "succeeded" : "failed"} />
              <span>{r.component} {r.phase}</span><small>{duration(r.seconds)}</small>
            </button>
          </li>
        ))}
      </ul>
      <div className="log">
        <pre ref={box} tabIndex={0}>{(text || "Choose a run to see its complete output.").replace(/\x1b\[[0-9;]*[A-Za-z]/g, "")}</pre>
        {!live && shown && <small>{shown.killed ? `Stopped: ${shown.killed}` : `Exit code ${shown.exit_code}`}, {when(shown.started_at)}, {duration(shown.seconds)}, up to {shown.peak_memory_mb.toFixed(0)} MB, {shown.isolation === "bubblewrap" ? "isolated" : "not isolated"}, {shown.network ? "with network" : "without network"}</small>}
      </div>
    </div>
  );
}

function Tests({ slug, onOpen }: { slug: string; onOpen: (path: string, line?: number) => void }) {
  const { data: reports, error } = useData<Report[]>(`/projects/${slug}/tests`, (e) => e.project === slug && ["tests.finished", "job.finished"].includes(e.type));
  const [component, setComponent] = useState("");
  const [only, setOnly] = useState("all");
  const report = reports?.find((r) => r.component === component) ?? reports?.find((r) => r.failed) ?? reports?.[0];
  const cases = report?.cases.filter((c) => only === "all" || (only === "failed" ? c.status === "failed" || c.status === "error" : c.status === only)) ?? [];
  return (
    <div className="split">
      <ul className="runs">
        <Failure text={error} />
        {reports?.map((r) => (
          <li key={r.component}>
            <button className={r === report ? "current" : ""} onClick={() => setComponent(r.component)}>
              <Icon state={!r.executed ? "none" : r.failed ? "failed" : "done"} label={!r.executed ? "not run" : r.failed ? "failed" : "passed"} />
              <span>{r.component}</span><small>{r.executed ? `${r.passed}/${r.passed + r.failed}` : "not run"}</small>
            </button>
          </li>
        ))}
      </ul>
      <div className="log">
        {!report ? <p className="empty">No tests have run yet.</p> : !report.executed ? <p className="empty">Not run. {report.reason}</p> : (
          <>
            <div className="row">
              <span>{report.passed} passed, {report.failed} failed, {report.skipped} skipped</span>
              <select aria-label="Which tests" value={only} onChange={(e) => setOnly(e.target.value)}><option value="all">All</option><option value="failed">Failed</option><option value="skipped">Skipped</option></select>
            </div>
            <ul className="cases">
              {cases.map((c, i) => (
                <li key={i}>
                  <Icon state={c.status} label={c.status} />
                  <div><span>{c.name}</span> <small>{c.suite}</small>{c.message && <details open={c.status !== "skipped"}><summary>{c.status === "skipped" ? "Why" : "Message"}</summary><pre>{c.message}</pre></details>}</div>
                  {c.file && <button className="link" onClick={() => onOpen(c.file!)}>Open</button>}
                  <small>{duration(c.seconds)}</small>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    </div>
  );
}

function Problems({ rows, onOpen }: { rows: Marker[]; onOpen: (path: string, line?: number, column?: number) => void }) {
  if (!rows.length) return <p className="empty">No problems in the files that are open. Whole-project errors appear after a build.</p>;
  return <ul className="problems wide">{rows.map((m, i) => <li key={i}><Icon state={m.severity === "error" ? "failed" : m.severity === "warning" ? "warning" : "none"} label={m.severity} /><span><button className="link mono" onClick={() => onOpen(m.path, m.line, m.column)}>{m.path}:{m.line}</button> {m.message} <small>{m.source}</small></span></li>)}</ul>;
}

export type DockTab = "output" | "tests" | "problems" | "terminal";
export function Dock({ slug, tab, onTab, open, onToggle, selected, onSelect, problems, onOpen }: {
  slug: string; tab: DockTab; onTab: (t: DockTab) => void; open: boolean; onToggle: () => void; selected: string | null; onSelect: (id: string) => void; problems: Marker[]; onOpen: (path: string, line?: number, column?: number) => void;
}) {
  const [height, setHeight] = useState(() => Math.round(innerHeight * 0.32));
  const drag = (e: React.PointerEvent) => {
    const start = e.clientY + height;
    const move = (m: PointerEvent) => setHeight(Math.min(innerHeight * 0.75, Math.max(120, start - m.clientY)));
    const up = () => (removeEventListener("pointermove", move), removeEventListener("pointerup", up));
    addEventListener("pointermove", move);
    addEventListener("pointerup", up);
  };
  const errors = problems.filter((p) => p.severity === "error").length;
  const tabs: [DockTab, string][] = [["output", "Build output"], ["tests", "Tests"], ["problems", errors ? `Problems (${errors})` : "Problems"], ["terminal", "Terminal"]];
  return (
    <section className="dock" style={{ height: open ? height : 34 }} aria-label="Output, tests and terminal">
      {open && <div className="grip" onPointerDown={drag} role="separator" aria-orientation="horizontal" />}
      <div className="row head" role="tablist">
        {tabs.map(([id, title]) => <button key={id} role="tab" aria-selected={open && tab === id} onClick={() => onTab(id)}>{title}</button>)}
        <span className="space" />
        <button onClick={onToggle} aria-expanded={open}>{open ? "Hide" : "Show"}</button>
      </div>
      <div className="content" hidden={!open}>
        {tab === "output" && <Output slug={slug} selected={selected} onSelect={onSelect} />}
        {tab === "tests" && <Tests slug={slug} onOpen={onOpen} />}
        {tab === "problems" && <Problems rows={problems} onOpen={onOpen} />}
        <Shell slug={slug} visible={open && tab === "terminal"} />
      </div>
    </section>
  );
}
