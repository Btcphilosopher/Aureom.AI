import "@fontsource-variable/ibm-plex-sans/index.css";
import "@fontsource/ibm-plex-mono/latin-400.css";
import "@fontsource/ibm-plex-mono/latin-600.css";
import { Component, StrictMode, useCallback, useEffect, useState, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { api, blob, connect, token, useData, useEvents, type Installation, type Job, type LiveEvent, type Project } from "./api";
import { Code, type Target } from "./Code";
import { ACTIVE, Composer, Conversation, JobCard } from "./Conversation";
import { Dock, type DockTab } from "./Dock";
import { when } from "./format";
import type { Marker } from "./monaco";
import { Failure, Icon } from "./parts";
import "./styles.css";
import { Architecture, Changes, Overview, Team } from "./Views";

type Route = { slug: string; view: string } | null;
const route = (): Route => {
  const parts = location.hash.replace(/^#\//, "").split("/");
  return parts[0] === "p" && parts[1] ? { slug: decodeURIComponent(parts[1]), view: parts[2] || "overview" } : null;
};
const go = (slug: string | null, view = "overview") => void (location.hash = slug ? `#/p/${encodeURIComponent(slug)}/${view}` : "#/");

const EXAMPLES: [string, string][] = [
  ["Network frequency monitor", "Build an application for monitoring electricity network frequency. Use Python for the computational engine, Rust for high-performance data processing and Kotlin for the desktop dashboard. Include CSV ingestion, frequency filtering, FFT analysis, anomaly detection, historical charts and a reporting module."],
  ["Shipping company database", "Create a database system for a shipping company with vessels, voyages, cargo, customers, invoices and port calls."],
  ["Neural network in C", "Create a neural network in C from scratch."],
];

function Languages({ state }: { state: Installation }) {
  const [checking, setChecking] = useState(false);
  const [results, setResults] = useState<Record<string, Installation["languages"][number]>>({});
  const [error, setError] = useState("");
  useEvents((e) => {
    if (e.type === "language.checked") setResults((r) => ({ ...r, [e.data.id]: e.data as never }));
    if (e.type === "language.done") setChecking(false);
  });
  const rows = state.languages.map((l) => results[l.id] ?? l);
  const groups: [string, string, string][] = [["verified", "Verified here", "A small project was built, its test passed, and a planted fault was found"], ["failed", "Installed, but the check failed", ""], ["installed", "Installed, not checked yet", ""], ["missing", "Supported, not installed", ""], ["editor-only", "Editing only, cannot be built", ""]];
  return (
    <section className="languages">
      <h2>Languages on this machine</h2>
      {groups.map(([id, title, note]) => {
        const mine = rows.filter((l) => l.status === id);
        return mine.length > 0 && (
          <div key={id} title={note}>
            <h3><Icon state={id === "verified" ? "done" : id === "failed" ? "failed" : "none"} /> {title}</h3>
            <p>{mine.map((l) => l.name).join(", ")}</p>
          </div>
        );
      })}
      <button disabled={checking} onClick={() => (setChecking(true), api("POST", "/languages/verify").catch((e: Error) => (setError(e.message), setChecking(false))))}>{checking ? `Checking, ${Object.keys(results).length} done` : "Check them now"}</button>
      <Failure text={error} />
    </section>
  );
}

function Home({ state }: { state: Installation }) {
  const { data: projects, error } = useData<{ slug: string; title: string; updated_at: string }[]>("/projects", (e) => ["project.created", "job.finished"].includes(e.type));
  const [sent, setSent] = useState<string>();
  // A request that has no project yet is found again after the page was closed.
  const { data: jobs } = useData<Job[]>("/jobs", (e) => e.type === "job.created");
  const job = sent ?? jobs?.find((j) => !j.project && ACTIVE.includes(j.status))?.id;
  const [fill, setFill] = useState<{ text: string; n: number }>();
  const follow = useCallback((j: Job) => {
    if (j.project && j.status !== "queued") go(j.project);
  }, []);
  return (
    <main className="home">
      <div className="ask">
        <h1>Describe the software to build</h1>
        <Composer project={null} first fill={fill} onSent={(j) => setSent(j.id)} />
        {job ? <JobCard id={job} agents={state.agents} onOpen={() => undefined} onJob={follow} /> : (
          <ul className="examples">{EXAMPLES.map(([title, text]) => <li key={title}><button onClick={() => setFill({ text, n: Date.now() })}><b>{title}</b><span>{text}</span></button></li>)}</ul>
        )}
      </div>
      <div className="around">
        <section>
          <h2>Projects</h2>
          <Failure text={error} />
          {projects?.length === 0 && <p className="lead">Nothing here yet. Your first project appears as soon as you approve its plan.</p>}
          <ul className="projects">{projects?.map((p) => <li key={p.slug}><button onClick={() => go(p.slug)}><b>{p.title}</b><small>{when(p.updated_at)}</small></button></li>)}</ul>
        </section>
        <Languages state={state} />
        <section>
          <h2>Model</h2>
          <p className="lead">{state.model.available ? `${state.model.model} writes what the built-in blueprints do not cover.` : `${state.model.detail} Set GENII_PROVIDER to add Claude or Gemini.`}</p>
          <p className="lead">{state.isolation === "bubblewrap" ? "Project code runs isolated, without access to your files or, outside of downloads, the network." : state.isolation === "process" ? "Warning: project code runs without isolation, with resource limits only." : "Project code cannot run, because bubblewrap is not usable here."}</p>
        </section>
      </div>
    </main>
  );
}

/** Keeps a fault in one view from taking the conversation and the editor with it. */
class Guard extends Component<{ children: ReactNode }, { error: string }> {
  state = { error: "" };
  static getDerivedStateFromError = (error: Error) => ({ error: error.message });
  render() {
    return this.state.error ? <div className="page"><Failure text={`This view failed: ${this.state.error}`} /><button onClick={() => this.setState({ error: "" })}>Show it again</button></div> : this.props.children;
  }
}

const VIEWS: [string, string][] = [["overview", "Overview"], ["code", "Code"], ["architecture", "Architecture"], ["changes", "Changes"], ["team", "Agents and permissions"]];

function Workspace({ slug, view, state }: { slug: string; view: string; state: Installation }) {
  const mine = (e: LiveEvent) => e.project === slug && ["job.status", "job.finished", "changes.applied", "files.saved", "project.created", "tests.finished"].includes(e.type);
  const { data: project, error } = useData<Project>(`/projects/${slug}`, mine);
  const [target, setTarget] = useState<Target | null>(null);
  const [problems, setProblems] = useState<Marker[]>([]);
  const [dock, setDock] = useState<{ tab: DockTab; open: boolean }>({ tab: "output", open: false });
  const [run, setRun] = useState<string | null>(null);
  const [visited, setVisited] = useState(view === "code");
  const [exported, setExported] = useState("");
  const open = useCallback((path: string, line?: number, column?: number) => {
    setVisited(true);
    setTarget({ path, line, column, n: Date.now() });
    go(slug, "code");
  }, [slug]);
  const output = (id: string) => (setRun(id), setDock({ tab: "output", open: true }));
  useEffect(() => {
    if (view === "code") setVisited(true);
  }, [view]);
  useEffect(() => {
    document.title = project ? `${project.manifest.title}, GENII CODE` : "GENII CODE";
  }, [project?.manifest.title]);
  if (error && !project) return <main className="page"><Failure text={error} /><button onClick={() => go(null)}>All projects</button></main>;
  if (!project) return null;
  const download = () => blob(`/projects/${slug}/export`).then((data) => {
    const link = Object.assign(document.createElement("a"), { href: URL.createObjectURL(data), download: `${slug}.zip` });
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 10_000);
    setExported("");
  }, (e: Error) => setExported(e.message.startsWith("Nothing") ? "Ask for an export first, for example “Export the complete source repository.”" : e.message));
  return (
    <div className="workspace">
      <Conversation slug={slug} agents={state.agents} blueprint={project.memory.specification?.blueprint ?? null} onOpen={open} />
      <div className="stage">
        <header className="row title">
          <h1>{project.manifest.title}</h1>
          <nav className="views" aria-label="Views">{VIEWS.map(([id, title]) => <button key={id} aria-current={view === id ? "page" : undefined} onClick={() => go(slug, id)}>{title}{id === "changes" && project.git.files.length > 0 && <span className="badge">{project.git.files.length}</span>}</button>)}</nav>
          <button onClick={() => void download()} title={exported || "Download the last export"}>Download ZIP</button>
        </header>
        {exported && <div className="row bar"><p className="lead">{exported}</p></div>}
        <div className="view">
          {view !== "code" && (
            <Guard key={view}>
              {view === "overview" && <Overview project={project} onOutput={output} />}
              {view === "architecture" && <Architecture project={project} onOpen={open} />}
              {view === "changes" && <Changes project={project} />}
              {view === "team" && <Team project={project} state={state} />}
            </Guard>
          )}
          {visited && <Code slug={slug} target={target} visible={view === "code"} onProblems={setProblems} />}
        </div>
        <Dock slug={slug} tab={dock.tab} open={dock.open} onTab={(tab) => setDock({ tab, open: true })} onToggle={() => setDock((d) => ({ ...d, open: !d.open }))} selected={run} onSelect={setRun} problems={problems} onOpen={open} />
      </div>
    </div>
  );
}

function App() {
  const [where, setWhere] = useState(route);
  useEffect(() => {
    const change = () => setWhere(route());
    addEventListener("hashchange", change);
    return () => removeEventListener("hashchange", change);
  }, []);
  const { data: state, error } = useData<Installation>("/state");
  return (
    <>
      <header className="brand">
        <button onClick={() => go(null)}><img src="/icon.svg" alt="" width="22" height="22" />GENII CODE</button>
        {state && <small>{state.model.available ? state.model.model : "Built-in engine, no model"}</small>}
      </header>
      {error && !state && <main className="page"><h1>Not connected</h1><Failure text={error} />{!token && <p className="lead">Start GENII CODE with <code>genii-code serve</code> and open the address it prints. That address carries your access key.</p>}</main>}
      {state && <Guard key={where?.slug ?? ""}>{where ? <Workspace slug={where.slug} view={where.view} state={state} /> : <Home state={state} />}</Guard>}
    </>
  );
}

if (token) connect();
createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
